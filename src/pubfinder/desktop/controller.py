"""창이 부르는 동작. tkinter 없이 시험할 수 있게 화면과 나눠 둔다.

입력이 틀렸거나 모델·추론 강도가 비었으면 대기열에 넣기 전에 오류(`QueryError`, `SettingsError`,
`BatchError`)를 낸다. 창은 그 문구를 그대로 보여 준다.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Callable, Iterator

from .. import __version__
from ..aside.client import AsideClient
from ..query import make_query
from .export import save
from .jobs import LEFT, Job, JobManager
from .storage import (
    SAMPLE_CSV,
    Brought,
    OldRecords,
    Store,
    batch_csv,
    old_records,
    parse_batch_csv,
    recent_usage,
)


class BatchError(ValueError):
    """CSV에 조사할 줄이 없다. `errors`에 줄마다 까닭이 있다."""

    def __init__(self, message: str, errors: list[str]) -> None:
        super().__init__(message)
        self.errors = errors


def _default_opener(path: Path) -> None:
    if hasattr(os, "startfile"):
        os.startfile(str(path))  # noqa: S606 - 사용자가 누른 버튼으로 결과 폴더를 연다.


def split_authors(text: str | list[str]) -> list[str]:
    """한 줄에 한 명, 또는 세미콜론으로 나눈 저자 이름."""
    parts = text if isinstance(text, list) else re.split(r"[\n;；]", text or "")
    return [str(name).strip() for name in parts if str(name).strip()]


class Controller:
    def __init__(self, store: Store, jobs: JobManager, *, opener: Callable[[Path], None] = _default_opener,
                 old_folders: tuple[Path, ...] = ()) -> None:
        self.store = store
        self.jobs = jobs
        self.opener = opener
        self.old_folders = old_folders  # 예전 판의 설정과 결과가 있을 수 있는 폴더

    # 상태·설정 -------------------------------------------------------------------------------------------------

    def state(self) -> dict:
        return {"version": __version__, "data_dir": str(self.store.data_dir), "runs_dir": str(self.store.runs_dir),
                "settings": self.store.settings_view(), "busy": self.jobs.busy()}

    def save_settings(self, values: dict) -> None:
        self.store.save_settings(values)

    def old_records(self, folder: Path | None = None) -> OldRecords | None:
        """가져올 예전 기록. 폴더를 주지 않으면 처음 켰을 때만(설정도 결과도 없을 때) 정해 둔 폴더에서 찾는다."""
        if folder is not None:
            return old_records(folder)
        if self.store.config_path.is_file() or self.store.list_results():
            return None
        return next(filter(None, map(old_records, self.old_folders)), None)

    def bring(self, folder: Path) -> Brought:
        return self.store.bring(folder)

    def aside(self) -> str:
        """Aside가 켜져 있으면 open, 꺼져 있으면 closed, 없으면 missing, 브라우저만 있고 CLI가 없으면 no_cli, 알 수 없으면 unknown.

        CLI를 부르지 않아 가볍다.
        """
        settings = self.store.settings()
        if os.name != "nt" or settings.launcher or settings.host != "local" or settings.autostart or not settings.daemon_guard:
            return "unknown"
        client = AsideClient(settings)
        if not client.installed():
            return "no_cli" if self.aside_app() is not None else "missing"
        return "open" if client.app_already_open() else "closed"

    def aside_app(self) -> Path | None:
        """시작 메뉴에 있는 Aside의 바로 가기. 없으면 None."""
        folders = (Path(os.environ[name]) / "Microsoft/Windows/Start Menu/Programs" for name in ("APPDATA", "ProgramData") if os.environ.get(name))
        return next((folder / "Aside.lnk" for folder in folders if (folder / "Aside.lnk").is_file()), None)

    def open_aside(self) -> None:
        """시작 메뉴에서 누른 것처럼 Aside를 켠다. 사용자가 단추를 눌렀을 때만 부른다."""
        if (app := self.aside_app()) is not None:
            self.opener(app)

    # 작업 -----------------------------------------------------------------------------------------------------

    def submit_search(self, title: str, venue: str, authors: str | list[str], year: str = "") -> Job:
        names = split_authors(authors)
        make_query(str(title or ""), str(venue or ""), names, str(year or ""))
        self.store.settings().check()  # 모델·추론 강도가 비었으면 대기열에 넣지 않고 바로 알린다.
        row = {"title": str(title).strip(), "venue": str(venue).strip(), "authors": names,
               "year": str(year or "").strip()}
        return self.jobs.submit_queries([row], "search")

    def submit_batch(self, csv_text: str, opened: float = 0.0) -> tuple[Job, list[str]]:
        rows, errors = parse_batch_csv(csv_text)
        if not rows:
            raise BatchError("조사할 줄이 없습니다", errors)
        self.store.settings().check()
        return self.jobs.submit_queries(rows, "batch", opened), errors

    def submit_check(self, *, with_exec: bool) -> Job:
        return self.jobs.submit_check(with_exec=with_exec)

    def job(self, job_id: str) -> dict | None:
        job = self.jobs.get(job_id)
        return job.view() if job else None

    def cancel(self, job_id: str) -> bool:
        return self.jobs.cancel(job_id)

    def retry(self, job_id: str) -> bool:
        """여러 건 조사에서 결과를 얻지 못한 논문만 이어서 조사한다."""
        self.store.settings().check()
        return self.jobs.retry(job_id)

    def unfinished(self) -> set[str]:
        """끝나지 않은 작업의 종류(search, batch, check)."""
        return self.jobs.unfinished()

    def shutdown(self, timeout: float = 60.0) -> None:
        """대기열을 멈추고, 진행 중이던 조사가 자기 Aside 세션을 멈추고 끝날 때까지 기다린다.

        보통 몇 초면 끝난다. 길어야 세션 번호를 기다리는 10초, 세션 중지 30초, CLI 종료 10초쯤이다.
        """
        self.jobs.stop()
        self.jobs.join(timeout)

    def left_running(self) -> bool:
        """`shutdown`을 부른 뒤에도 Aside 세션이 남아 있을 수 있는가."""
        return self.jobs.left_running()

    # 결과 -----------------------------------------------------------------------------------------------------

    def results(self) -> list[dict]:
        return self.store.list_results()

    def usage(self) -> dict:
        """저장된 모델·추론 강도로 끝낸 최근 조사의 시간과 사용료(`recent_usage`)."""
        settings = self.store.settings()
        return recent_usage(self.store.list_results(), settings.model, settings.effort)

    def result(self, run_id: str) -> dict:
        return self.store.load_result(run_id)

    def export(self, run_ids: list[str], path: str | Path) -> int:
        """고른 결과를 엑셀 파일(.xlsx)이나 엑셀용 CSV로 쓰고 쓴 건수를 돌려준다. 읽지 못한 결과는 뺀다."""
        def results() -> Iterator[tuple[str, dict]]:
            for run_id in run_ids:
                try:
                    yield run_id, self.store.load_result(run_id)
                except (OSError, ValueError):
                    continue

        return save(path, results())

    def leftover(self, job_id: str) -> list[dict]:
        """여러 건 조사에서 결과를 얻지 못한 논문(끝내지 못함, 취소함, 조사 안 함)."""
        job = self.jobs.get(job_id)
        return [{"title": item.title, "venue": item.venue, "authors": item.authors, "year": item.year}
                for item in (job.items if job else []) if item.state in LEFT]

    def save_leftover(self, job_id: str, path: str | Path) -> int:
        """결과를 얻지 못한 논문만 담은 CSV. 여러 건 조사에서 그대로 다시 고를 수 있다."""
        rows = self.leftover(job_id)
        Path(path).write_text(batch_csv(rows), encoding="utf-8", newline="")
        return len(rows)

    def save_sample_csv(self, path: str | Path) -> None:
        Path(path).write_text(SAMPLE_CSV, encoding="utf-8", newline="")

    def open_folder(self, run_id: str = "") -> Path:
        """결과 폴더(실행 ID를 주면 그 실행 폴더)를 연다. 실행 ID가 틀리거나 그 폴더가 없으면 ValueError."""
        target = self.store.run_folder(run_id) if run_id else self.store.runs_dir
        if not run_id:
            target.mkdir(parents=True, exist_ok=True)
        elif not target.is_dir():
            raise ValueError("결과 폴더가 없습니다. 지웠거나 옮겼습니다.")
        self.opener(target)
        return target
