"""창용 저장소: 데이터 폴더, 설정 파일, 지난 결과 목록, 여러 건 조사의 CSV."""

from __future__ import annotations

import contextlib
import csv
import io
import json
import os
import re
import shutil
import sys
import threading
import time
import tomllib
from dataclasses import fields as dataclass_fields
from pathlib import Path
from typing import Any, Iterable, NamedTuple

from ..aside.settings import AsideSettings
from ..config import load
from ..fields import COUNTRY_CODE_KEY
from ..files import replace_file
from ..present import cost_of, field_views, state_of
from ..query import QueryError, make_query
from ..runner import LEFT_RUNNING, RunOptions

CONFIG_NAME = "pubfinder.local.toml"
RUNS_DIR = "pubfinder-runs"
REPORT_NAME = "last-check.json"
LEFT_NAME = "remaining.csv"  # 여러 편 조사에서 아직 결과가 없는 논문
RUN_ID = re.compile(r"^\d{8}T\d{6}-[0-9a-f]{8}$")
MAX_BATCH_ROWS = 200
# 화면에서 바꿀 수 있는 설정 키.
EDITABLE_ASIDE = {"model": str, "effort": str, "fallback_model": str, "executable": str, "research_timeout": float}
# 비우면 설정 파일에서 키를 지우는 칸. 대체 모델은 비워 저장하면 "바꾸지 않음"이라 키를 남긴다.
OPTIONAL_ASIDE = {"executable"}
# 화면의 모델 기본값. 설정 파일에 키가 없을 때만 쓴다.
# 주 모델은 Aside에 Claude 계정으로 연결한 모델, 대체 모델은 Anthropic API 모델이다. 명령줄에는 기본값이 없다.
DEFAULT_MODEL = "claude-code/claude-sonnet-5-6"
DEFAULT_FALLBACK_MODEL = "anthropic/claude-sonnet-5-6"
EDITABLE_RESEARCH = {"korean_place_as_korea": bool, "confirmation": bool}
SAME_SETTINGS = ("model", "effort", *EDITABLE_RESEARCH)  # 이 값이 같으면 다시 조사해도 같은 조사다.


def _writable(folder: Path) -> bool:
    probe = folder / ".pubfinder-write-test"
    try:
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError:
        return False
    return True


def default_data_dir() -> Path:
    """설정과 결과를 두는 폴더. exe면 %LOCALAPPDATA%\\pubfinder(새 판을 어디에 풀어도 이어진다), 소스로 돌리면 현재 폴더.

    현재 폴더에 쓸 수 없으면 소스로 돌려도 exe와 같은 곳을 쓴다.
    """
    if not getattr(sys, "frozen", False) and _writable(Path.cwd()):
        return Path.cwd()
    return Path(os.getenv("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "pubfinder"


def old_folders() -> tuple[Path, ...]:
    """0.3까지는 설정과 결과를 exe 옆에 두었다. 새 판을 그 폴더에 풀었으면 exe 옆이나 한 칸 위에 남아 있다."""
    if not getattr(sys, "frozen", False):
        return ()
    here = Path(sys.executable).resolve().parent
    return here, here.parent


class OldRecords(NamedTuple):
    folder: Path
    settings: bool
    results: int


class Brought(NamedTuple):
    """가져온 것."""

    settings: bool
    results: int
    unread: bool = False  # 설정 파일이 있지만 읽히지 않아 뺐다.
    kept: bool = False  # 이미 정한 설정이 있어, 그와 다른 예전 설정은 가져오지 않았다.
    failed: int = 0  # 복사하지 못한 결과의 수


def old_records(folder: Path) -> OldRecords | None:
    """이 폴더에 남은 설정과 결과. 없으면 None."""
    found = OldRecords(folder, (folder / CONFIG_NAME).is_file(), len(_runs_in(folder)))
    return found if found.settings or found.results else None


def _runs_in(folder: Path) -> list[str]:
    try:
        names = os.listdir(folder / RUNS_DIR)
    except OSError:
        return []
    return [name for name in names if RUN_ID.fullmatch(name) and (folder / RUNS_DIR / name / "result.json").is_file()]


def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(float(value)) if isinstance(value, float) else str(value)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_toml_value(item) for item in value) + "]"
    return json.dumps(str(value), ensure_ascii=False)


class Store:
    def __init__(self, data_dir: Path, *, settings_overrides: dict | None = None) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.config_path = self.data_dir / CONFIG_NAME
        self.runs_dir = self.data_dir / RUNS_DIR
        self.leftover_path = self.runs_dir / LEFT_NAME
        # 시험에서 가짜 Aside를 쓰려고 덮어쓰는 값. 화면 설정보다 먼저다.
        self.settings_overrides = dict(settings_overrides or {})
        # 결과마다 (파일의 수정 시각·크기, 요약). 목록을 열 때마다 모든 결과를 다시 읽지 않게 한다.
        self._rows: dict[str, tuple[tuple[int, int], dict | None]] = {}
        self._rows_lock = threading.Lock()
        self._left_lock = threading.Lock()
        self._report: dict = {}  # 켜 둔 동안의 마지막 점검 결과. 파일로 남기지 못해도 보인다.

    # 설정 -----------------------------------------------------------------------------------------------------

    def load_config(self) -> tuple[dict, dict]:
        return load(self.config_path) if self.config_path.is_file() else ({}, {})

    def settings(self) -> AsideSettings:
        """저장된 설정으로 만든 Aside 설정. 추론 강도가 비어 있을 수 있어 check()는 부르는 쪽이 한다."""
        aside, _ = self.load_config()
        known = {item.name for item in dataclass_fields(AsideSettings)}
        values = {"model": DEFAULT_MODEL, "effort": "", "fallback_model": DEFAULT_FALLBACK_MODEL,
                  **{k: v for k, v in aside.items() if k in known}}
        values.update(self.settings_overrides)
        return AsideSettings(**values)

    def options(self) -> RunOptions:
        _, research = self.load_config()
        defaults = RunOptions()
        return RunOptions(
            out_dir=self.runs_dir,
            korean_place_as_korea=bool(research.get("korean_place_as_korea", defaults.korean_place_as_korea)),
            excluded_domains=tuple(research.get("excluded_domains", defaults.excluded_domains)),
            run_deadline=float(research.get("run_deadline", defaults.run_deadline)),
            keep_captures=bool(research.get("keep_captures", defaults.keep_captures)),
            confirmation=bool(research.get("confirmation", defaults.confirmation)),
        )

    def settings_view(self) -> dict:
        aside, research = self.load_config()
        settings = self.settings()
        return {
            "model": settings.model,
            "effort": settings.effort,
            "fallback_model": settings.fallback_model,
            "executable": aside.get("executable", ""),
            "default_executable": str(AsideSettings(model="", effort="").executable),
            "research_timeout": float(aside.get("research_timeout", settings.research_timeout)),
            "korean_place_as_korea": bool(research.get("korean_place_as_korea", True)),
            "confirmation": bool(research.get("confirmation", True)),
            "configured": bool(settings.model and settings.effort),
        }

    def save_settings(self, values: dict) -> None:
        """화면에서 바꾼 값만 고치고 설정 파일의 다른 키는 그대로 둔다."""
        self.load_config()  # 읽히지 않는 파일에는 적지 않고 까닭을 알린다.
        raw: dict[str, dict] = {"aside": {}, "research": {}}
        if self.config_path.is_file():
            raw = tomllib.loads(self.config_path.read_text(encoding="utf-8-sig"))
            raw.setdefault("aside", {})
            raw.setdefault("research", {})
        for key, kind in EDITABLE_ASIDE.items():
            if key not in values:
                continue
            value = values[key]
            if kind is str:
                value = str(value or "").strip()
                if key in OPTIONAL_ASIDE and not value:
                    raw["aside"].pop(key, None)
                    continue
            else:
                value = float(value)
                if value <= 0:
                    raise ValueError(f"{key}는 0보다 커야 합니다")
            raw["aside"][key] = value
        for key in EDITABLE_RESEARCH:
            if key in values:
                raw["research"][key] = bool(values[key])
        lines = ["# pubfinder 설정. 창의 '설정'에서 고칠 수 있다.", "[aside]"]
        lines += [f"{key} = {_toml_value(value)}" for key, value in raw["aside"].items()]
        lines += ["", "[research]"]
        lines += [f"{key} = {_toml_value(value)}" for key, value in raw["research"].items()]
        text = "\n".join(lines) + "\n"
        tomllib.loads(text)  # 쓰기 전에 다시 읽혀야 한다.
        temporary = self.config_path.with_suffix(".tmp")
        temporary.write_text(text, encoding="utf-8")
        replace_file(temporary, self.config_path)

    # 예전 기록 -------------------------------------------------------------------------------------------------

    def bring(self, folder: Path) -> Brought:
        """다른 폴더의 설정과 지난 결과를 복사해 온다. 이미 있는 것은 그대로 두고, 원래 파일은 건드리지 않는다."""
        settings, count, failed = self._bring_settings(folder / CONFIG_NAME), 0, 0
        for name in _runs_in(folder):
            target, part = self.runs_dir / name, self.runs_dir / f"{name}.part"
            if target.exists():
                continue
            shutil.rmtree(part, ignore_errors=True)
            try:
                shutil.copytree(folder / RUNS_DIR / name, part)
                replace_file(part, target)  # 다 복사한 것만 목록에 나온다.
                count += 1
            except OSError:  # 잠긴 파일 하나 때문에 나머지를 못 가져오지 않게 한다. 다시 가져오면 빠진 것만 가져온다.
                shutil.rmtree(part, ignore_errors=True)
                failed += 1
        return settings._replace(results=count, failed=failed)

    def _bring_settings(self, old: Path) -> Brought:
        """설정을 먼저 가져온다. 결과를 복사하는 동안 사용자가 설정을 정하기 시작할 수 있다."""
        if not old.is_file():
            return Brought(False, 0)
        try:
            values = load(old)
        except (OSError, ValueError, TypeError):
            return Brought(False, 0, unread=True)
        if self.config_path.is_file():
            return Brought(False, 0, kept=values != self.load_config())
        temporary = self.config_path.with_suffix(".tmp")
        shutil.copyfile(old, temporary)
        replace_file(temporary, self.config_path)
        return Brought(True, 0)

    # 남은 논문 -------------------------------------------------------------------------------------------------

    def leftover(self) -> list[dict]:
        """여러 편 조사에서 아직 결과가 없는 논문. 창을 닫거나 PC가 꺼져도 남는다."""
        try:
            return self._unfound(*self._left())
        except OSError:
            return []

    def _left(self) -> tuple[list[dict], float]:
        """파일에 적힌 논문과, 그것을 적은 때. 있는 파일을 읽지 못하면 OSError를 낸다. 없는 것으로 보면 앞에서 남은 논문을 덮어쓴다."""
        if not self.leftover_path.exists():
            return [], 0.0
        return parse_batch_csv(read_csv_file(self.leftover_path)[0], limit=10**6)[0], self.leftover_path.stat().st_mtime

    def _unfound(self, rows: Iterable[dict], since: float, *, same: bool = False) -> list[dict]:
        """그때 뒤로 결과가 나온 논문을 뺀다. 파일이 잠겨 빼지 못한 논문을 남은 것으로 보지 않게 한다."""
        found = self.found(since, same=same) if (rows := list(rows)) else {}
        return [row for row in rows if paper_key(row) not in found]

    def change_leftover(self, add: Iterable[dict] = (), drop: Iterable[dict] = (), opened: float | None = None) -> bool:
        """시작할 때 목록을 모두 적고, 결과가 나온 논문을 하나씩 뺀다. 적지 못하면 거짓이다. 그래도 조사는 계속한다.

        `opened`는 더할 목록을 연 때다. 그 뒤에 한 편 조사로 먼저 찾아 다시 조사하지 않을 논문은 더하지 않는다.
        """
        with self._left_lock, contextlib.suppress(OSError):
            now = time.time()  # 적은 때. 이 뒤에 결과가 나온 논문은 읽을 때 뺀다.
            written, since = self._left()
            before = self._unfound(written, since)
            added = add if opened is None else self._unfound(add, opened, same=True)
            rows = {paper_key(row): row for row in [*before, *added]}
            for row in drop:
                rows.pop(paper_key(row), None)
            if not rows:
                self.leftover_path.unlink(missing_ok=True)
            elif list(rows) != [paper_key(row) for row in written] or len(before) < len(written):
                self.runs_dir.mkdir(parents=True, exist_ok=True)
                temporary = self.leftover_path.with_suffix(".tmp")
                temporary.write_text(batch_csv(list(rows.values())), encoding="utf-8", newline="")
                os.utime(temporary, (now, now))
                replace_file(temporary, self.leftover_path)
            return True
        return False

    # 점검 -----------------------------------------------------------------------------------------------------

    def save_report(self, report: dict) -> None:
        """마지막 점검 결과를 남긴다. 창을 다시 켜도 언제 어떻게 됐는지 보인다."""
        self._report, path = report, self.runs_dir / "check" / REPORT_NAME
        with contextlib.suppress(OSError):  # 남기지 못해도 점검은 끝난 것이다.
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    def last_report(self) -> dict:
        """마지막 점검 결과. 없거나 읽을 수 없으면 빈 것."""
        if self._report:
            return self._report
        try:
            report = json.loads((self.runs_dir / "check" / REPORT_NAME).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return report if isinstance(report, dict) and isinstance(report.get("checks"), list) else {}

    # 결과 -----------------------------------------------------------------------------------------------------

    def run_folder(self, run_id: str) -> Path:
        if not RUN_ID.fullmatch(run_id or ""):
            raise ValueError("실행 ID가 올바르지 않습니다")
        return self.runs_dir / run_id

    def load_result(self, run_id: str) -> dict:
        return json.loads((self.run_folder(run_id) / "result.json").read_text(encoding="utf-8"))

    def list_results(self, since: float = 0.0) -> list[dict]:
        """지난 결과의 요약을 새것부터. `since`를 주면 그 뒤에 나온 것만. 한 번 읽은 결과는 파일이 바뀌었을 때만 다시 읽는다."""
        with self._rows_lock:
            kept: dict[str, tuple[tuple[int, int], dict | None]] = {}
            rows = []
            try:
                names = sorted((name for name in os.listdir(self.runs_dir) if RUN_ID.fullmatch(name)), reverse=True)
            except OSError:
                names = []
            for name in names:
                try:
                    stat = os.stat(self.runs_dir / name / "result.json")
                except OSError:
                    continue
                stamp = (stat.st_mtime_ns, stat.st_size)
                known = self._rows.get(name)
                if stat.st_mtime <= since:  # 앞의 것은 읽지 않는다. 지난 결과가 많으면 창이 멈춘다.
                    if known is not None:
                        kept[name] = known
                    continue
                if known is None or known[0] != stamp or known[1] is None:  # 잠깐 잠겨 읽지 못한 것은 다시 읽는다.
                    try:
                        known = (stamp, summary(self.load_result(name), name))
                    except Exception:  # noqa: BLE001 - 읽을 수 없는 파일 하나 때문에 목록 전체가 비지 않게 한다.
                        known = (stamp, None)
                kept[name] = known
                rows.append(known[1])
            self._rows = kept
            return [row for row in rows if row is not None]

    def found(self, since: float, *, same: bool = False) -> dict[tuple, dict]:
        """그때 뒤로 결과가 나온 논문과 그 요약. `same`이면 지금 설정과 같은 설정으로 조사한 것만."""
        rows = [row for row in reversed(self.list_results(since)) if row["status"] != "failed"]
        if same:
            now = None
            with contextlib.suppress(OSError, ValueError, TypeError):  # 설정 파일이 깨졌으면 같은지 알 수 없다.
                view = self.settings_view()
                now = [view[key] for key in SAME_SETTINGS]
            rows = [row for row in rows if [row[key] for key in SAME_SETTINGS] == now]
        return {(row["title"], row["venue"], tuple(row["authors"]), row["year"]): row for row in rows}


def summary(result: dict, run_id: str) -> dict:
    """목록과 여러 건 표에 쓰는 한 줄 요약."""
    query, run, fields = result.get("query") or {}, result.get("run") or {}, result.get("fields") or {}
    asked, state = run.get("settings") or {}, state_of(result)

    def confirmed(name: str, key: str = "value") -> str:
        item = fields.get(name) or {}
        return str(item.get(key) or "") if item.get("status") == "adopted" else ""

    return {
        "run_id": run_id,
        "status": result.get("status", ""),
        "state": state.key,
        "label": state.label,
        "tone": state.tone,
        "title": query.get("title", ""),
        "authors": list(query.get("authors") or []),
        "venue": query.get("venue", ""),
        "year": query.get("year", ""),
        "adopted_count": (result.get("summary") or {}).get("adopted_count", 0),
        "presentation_date": confirmed("presentation_date"),
        "venue_name": confirmed("venue_name"),
        "host_country": confirmed("host_country", COUNTRY_CODE_KEY),
        "reason": result.get("reason", ""),
        "model": run.get("model", ""),
        "effort": run.get("effort", ""),
        **{key: asked.get(key, True) for key in EDITABLE_RESEARCH},
        "model_changed": bool(run.get("model_fallback")),
        "elapsed_seconds": run.get("elapsed_seconds"),
        "cost": cost_of(result),
        "left_running": LEFT_RUNNING in (result.get("warnings") or []),
        "look": sum(view.tone == "warn" for view in field_views(result)),  # 사람이 직접 볼 항목의 수
    }


def recent_usage(rows: list[dict], model: str, effort: str, limit: int = 5) -> dict:
    """같은 모델·추론 강도로 끝낸 최근 조사의 시간(초)과 사용료(달러)의 범위.

    끝내지 못한 조사와 대체 모델로 바꾼 조사는 뺀다. 사용료를 모르는 조사가 섞였으면 사용료는 내지 않는다.
    """
    same = [row for row in rows if row["status"] != "failed" and not row["model_changed"]
            and (row["model"], row["effort"]) == (model, effort)
            and isinstance(row["elapsed_seconds"], (int, float))][:limit]
    if not same:
        return {"count": 0}
    seconds, costs = [row["elapsed_seconds"] for row in same], [row["cost"] for row in same]
    known = all(cost is not None for cost in costs)
    return {"count": len(same), "seconds": (min(seconds), max(seconds)), "cost": (min(costs), max(costs)) if known else None}


_HEADERS = {
    "title": {"title", "논문명", "제목", "논문 제목"},
    "venue": {"venue", "학술대회명", "학술대회", "출처명", "행사명"},
    "authors": {"authors", "author", "저자", "저자명"},
    "year": {"year", "연도", "날짜", "발표연도"},
}
CSV_HEAD = ("논문 제목", "학술대회", "저자", "연도")  # 창의 칸 이름과 같게 적는다. 읽을 때는 `_HEADERS`의 다른 이름도 받는다.
SAMPLE_CSV = (f"﻿{','.join(CSV_HEAD)}\n"
              "첫 번째 논문 제목,학술대회 이름 2026,저자1; 저자2,2026\n"
              "두 번째 논문 제목,다른 학술대회 2026,저자3,2026\n")


def _broken_quote(text: str) -> int:
    """따옴표가 맞지 않는 줄의 번호. 없으면 0."""
    number = 0
    try:
        for _ in csv.reader(io.StringIO(text, newline=""), strict=True):
            number += 1
    except csv.Error:
        return number + 1
    return 0


def read_csv_file(path: Path) -> tuple[str, bool]:
    """CSV 글과, UTF-8이 아니어서 CP949로 읽었는지. 엑셀의 일반 'CSV'(한국어 Windows는 CP949)로 저장한 파일도 읽는다."""
    raw = path.read_bytes()
    try:
        return raw.decode("utf-8-sig"), False
    except UnicodeDecodeError:
        return raw.decode("cp949", errors="replace"), True


def paper_key(row: dict) -> tuple:
    """같은 논문인지 가리는 값. 제목과 학술대회가 같아도 저자나 연도가 다르면 다른 줄이다."""
    query = make_query(row["title"], row["venue"], row["authors"], row["year"])
    return query.title, query.venue, query.authors, query.year


def parse_batch_csv(text: str, limit: int = MAX_BATCH_ROWS) -> tuple[list[dict], list[str]]:
    """CSV 글을 조사 입력 목록으로. 칸 이름은 영어(title, venue, authors, year)나 한국어(논문 제목, 학술대회, 저자, 연도)."""
    text = (text or "").lstrip("﻿")
    if text.startswith("PK\x03\x04"):
        return [], ["엑셀 파일은 바로 읽지 못합니다. 엑셀에서 'CSV UTF-8' 형식으로 저장해 고르세요"]
    try:
        lines = list(csv.reader(io.StringIO(text, newline="")))
    except csv.Error:
        return [], ["CSV의 꼴이 맞지 않습니다. 엑셀에서 'CSV UTF-8' 형식으로 다시 저장해 고르세요"]
    if not lines:
        return [], ["CSV가 비어 있습니다"]
    # 닫지 않은 따옴표가 있으면 뒤의 논문들이 그 칸에 들어간다. 여러 줄에 걸친 칸이 있을 때만 엄격히 다시 본다.
    if any("\n" in cell or "\r" in cell for row in lines for cell in row) and (number := _broken_quote(text)):
        return [], [f"{number}번째 줄의 따옴표(\")가 맞지 않습니다. 고친 뒤 다시 고르세요"]
    header = lines[0]
    columns: dict[str, int] = {}
    for index, name in enumerate(header):
        key = name.strip().lower()
        for field, aliases in _HEADERS.items():
            if key in aliases and field not in columns:
                columns[field] = index
    missing = [label for label, field in zip(CSV_HEAD, ("title", "venue", "authors"), strict=False) if field not in columns]
    if missing:
        return [], [f"첫 줄에서 칸 이름을 찾지 못했습니다: {', '.join(missing)}. 엑셀에서 'CSV UTF-8' 형식으로 저장한 파일인지도 확인하세요"]
    rows, errors = [], []
    for line_no, row in enumerate(lines[1:], start=2):
        if not any(cell.strip() for cell in row):
            continue
        if len(rows) >= limit:
            over = sum(any(cell.strip() for cell in rest) for rest in lines[line_no - 1:])
            errors.insert(0, f"{limit}건까지만 받습니다. {line_no}번째 줄부터 {over}건을 뺐습니다")  # 가장 많이 뺀 까닭을 먼저 보인다.
            break

        def cell(field: str, row: list[str] = row) -> str:
            index = columns.get(field)
            return row[index].strip() if index is not None and index < len(row) else ""

        authors = [name.strip() for name in re.split(r"[;；]", cell("authors")) if name.strip()]
        values = {"title": cell("title"), "venue": cell("venue"), "authors": authors, "year": cell("year")}
        try:
            make_query(values["title"], values["venue"], authors, values["year"])
        except QueryError as exc:
            errors.append(f"{line_no}번째 줄: {exc}")
            continue
        rows.append(values)
    return rows, errors


def batch_csv(rows: list[dict]) -> str:
    """조사 입력을 `parse_batch_csv`가 다시 읽는 CSV로. 끝내지 못한 논문만 따로 저장할 때 쓴다."""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(CSV_HEAD)
    writer.writerows([row["title"], row["venue"], "; ".join(row["authors"]), row["year"]] for row in rows)
    return "\ufeff" + buffer.getvalue()
