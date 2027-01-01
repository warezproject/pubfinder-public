"""조사 작업 대기열. 작업은 한 번에 하나씩 차례로 돌고, 취소하면 이 프로그램이 띄운 Aside 세션을 멈춘다.

여러 건 조사는 한 편에서 오류가 나도 다음 편으로 넘어간다. Aside가 꺼졌거나 모델을 쓸 수 없는 것처럼 다음 편도 못 할 문제가 두 편
잇달아 나면 거기서 멈추고, 나머지는 조사하지 않은 것으로 남긴다.
"""

from __future__ import annotations

import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field, replace
from typing import Any, Callable

from ..aside.settings import SettingsError
from ..check import check_aside
from ..query import QueryError, make_query
from ..runner import Run
from .storage import Store, summary

MAX_KEPT_JOBS = 50
# 다음 편도 못 할 문제가 났을 때 다음 편을 시작하기 전에 기다리는 시간. 잠깐 끊긴 것이면 그사이 풀린다.
PAUSE_SECONDS = 60.0
# 다음 편도 못 할 문제의 이름(실패 사유에 들어 있다).
NEXT_TOO = ("aside_unavailable", "research_unavailable", "research_not_started", "instructions_unreadable")


@dataclass
class Item:
    index: int
    title: str
    venue: str
    authors: list[str]
    year: str
    state: str = "queued"  # queued, running, done, failed, cancelled, skipped(앞에서 멈춰 조사하지 않음)
    stage: str = ""
    run_id: str = ""
    result: dict = field(default_factory=dict)
    error: str = ""

    def view(self) -> dict:
        return {"index": self.index, "title": self.title, "venue": self.venue, "authors": self.authors,
                "year": self.year, "state": self.state, "stage": self.stage, "run_id": self.run_id,
                "error": self.error, "summary": self.result}


@dataclass
class Job:
    id: str
    kind: str  # search, batch, check
    created: float
    items: list[Item] = field(default_factory=list)
    state: str = "queued"  # queued, running, done, failed, cancelled, stopped(skipped가 있음)
    stopped: str = ""  # 나머지를 조사하지 않고 멈춘 까닭
    with_exec: bool = False
    report: dict = field(default_factory=dict)
    error: str = ""
    cancel: threading.Event = field(default_factory=threading.Event)

    def view(self) -> dict:
        done = sum(item.state in {"done", "failed"} for item in self.items)
        return {"id": self.id, "kind": self.kind, "created": self.created, "state": self.state, "stopped": self.stopped,
                "total": len(self.items), "done": done, "items": [item.view() for item in self.items],
                "report": self.report, "error": self.error}


def _hits_the_next(result: dict) -> bool:
    """다음 논문도 같은 까닭으로 못 할 실패인가. Aside나 모델을 쓸 수 없으면 참이고, 그 논문만의 문제면 거짓이다."""
    if result.get("status") != "failed":
        return False
    sessions = ((result.get("run") or {}).get("sessions") or {}).values()
    if any(item.get("error_type") == "command_too_long" for item in sessions):
        return False  # 저자가 아주 많아 명령줄이 길이 한도를 넘은 논문.
    if any(name in str(result.get("reason") or "") for name in NEXT_TOO):
        return True
    # 조사를 마친 세션이 하나도 결과 파일을 남기지 않았다. 프로그램이 스스로 멈춘 세션은 빼고 본다.
    ended = [item for item in sessions if item.get("termination") != "cancelled"]
    return bool(ended) and all(item.get("failure") == "result_missing" for item in ended)


class JobManager:
    def __init__(self, store: Store, *, resolve: Callable[..., Any] | None = None, pause: float = PAUSE_SECONDS) -> None:
        self.store = store
        self.resolve = resolve
        self.pause = pause
        self._run: Run | None = None
        self._jobs: dict[str, Job] = {}
        self._order: deque[str] = deque()
        self._queue: deque[str] = deque()
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stopping = threading.Event()
        self._worker = threading.Thread(target=self._loop, name="pubfinder-jobs", daemon=True)
        self._worker.start()

    # 등록 -----------------------------------------------------------------------------------------------------

    def _add(self, job: Job) -> Job:
        with self._lock:
            self._jobs[job.id] = job
            self._order.append(job.id)
            self._queue.append(job.id)
            while len(self._order) > MAX_KEPT_JOBS:
                old = self._order.popleft()
                if old not in self._queue and self._jobs.get(old) and self._jobs[old].state != "running":
                    self._jobs.pop(old, None)
        self._wake.set()
        return job

    def submit_queries(self, rows: list[dict], kind: str) -> Job:
        job = Job(id=uuid.uuid4().hex[:12], kind=kind, created=time.time())
        job.items = [Item(index=i, title=row["title"], venue=row["venue"], authors=list(row["authors"]),
                          year=row.get("year", "")) for i, row in enumerate(rows)]
        return self._add(job)

    def submit_check(self, *, with_exec: bool) -> Job:
        return self._add(Job(id=uuid.uuid4().hex[:12], kind="check", created=time.time(), with_exec=with_exec))

    # 조회·취소 -------------------------------------------------------------------------------------------------

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def recent(self, limit: int = 10) -> list[dict]:
        with self._lock:
            ids = list(self._order)[-limit:]
            return [self._jobs[i].view() for i in reversed(ids) if i in self._jobs]

    def cancel(self, job_id: str) -> bool:
        job = self.get(job_id)
        if job is None:
            return False
        job.cancel.set()
        with self._lock:
            if job_id in self._queue:
                self._queue.remove(job_id)
                job.state = "cancelled"
                for item in job.items:
                    item.state = "cancelled"
        return True

    def cancel_all(self) -> None:
        with self._lock:
            ids = list(self._jobs)
        for job_id in ids:
            self.cancel(job_id)

    def busy(self) -> bool:
        with self._lock:
            return bool(self._queue) or any(job.state == "running" for job in self._jobs.values())

    def stop(self) -> None:
        self._stopping.set()
        self.cancel_all()
        self._wake.set()

    def join(self, timeout: float) -> None:
        """진행 중이던 조사가 Aside 세션을 멈추고 끝나기를 기다린다. 그 안에 끝나지 않으면 취소했다는 결과를 대신 남긴다."""
        self._worker.join(timeout)
        run = self._run
        if self._worker.is_alive() and run is not None:
            run.abandon("cancelled")

    # 실행 -----------------------------------------------------------------------------------------------------

    def _loop(self) -> None:
        while not self._stopping.is_set():
            self._wake.wait(1.0)
            self._wake.clear()
            while not self._stopping.is_set():
                with self._lock:
                    job_id = self._queue.popleft() if self._queue else ""
                    job = self._jobs.get(job_id)
                    if job is not None:
                        job.state = "running"
                if job is None:
                    break
                try:
                    self._run_check(job) if job.kind == "check" else self._run_queries(job)
                except Exception as exc:  # noqa: BLE001 - 작업 하나의 오류가 대기열을 멈추지 않게 한다.
                    job.error = f"{type(exc).__name__}: {exc}"[:500]
                skipped = any(item.state == "skipped" for item in job.items)
                job.state = ("cancelled" if job.cancel.is_set() else "failed" if job.error
                             else "stopped" if skipped else "done")

    def _run_check(self, job: Job) -> None:
        settings = self.store.settings()
        try:
            settings = settings.check()
            problem = ""
        except SettingsError as exc:
            problem = str(exc)
            # Aside 접점은 모델 없이도 본다. 모델을 부르는 점검은 설정이 갖춰질 때까지 건너뛴다.
            settings = replace(settings, model=settings.model or "-", effort=settings.effort or "-")
        report = check_aside(settings, with_exec=job.with_exec and not problem,
                             out_dir=self.store.runs_dir / "check", resolve=self.resolve, cancel=job.cancel)
        # 조사는 저장된 모델·추론 강도로만 돈다. 이것이 비면 Aside가 준비돼도 점검을 통과로 보이지 않게 한다.
        fallback = f" · 못 쓸 때 {settings.fallback_model}" if settings.fallback_model else ""
        report["checks"].insert(0, {"name": "settings", "ok": not problem,
                                    "detail": problem or f"{settings.model} · {settings.effort}{fallback}"})
        report["ok"] = bool(report["ok"]) and not problem
        job.report = report

    def _run_queries(self, job: Job) -> None:
        trouble = ""  # 바로 앞 편이 못 끝난 까닭. 다음 편도 못 할 문제일 때만 남는다.
        for item in job.items:
            if trouble and not (job.stopped or job.cancel.is_set()):
                item.state, item.stage = "running", "앞 논문이 실패해 잠시 기다리는 중"
                job.cancel.wait(self.pause)
            if job.cancel.is_set() or job.stopped:
                item.state, item.stage = "cancelled" if job.cancel.is_set() else "skipped", ""
                continue
            item.state = "running"
            try:
                state, problem = self._run_item(job, item)
            except Exception as exc:  # noqa: BLE001 - 한 편의 오류가 다음 편을 막지 않게 한다.
                item.error, state, problem = f"unexpected_error:{type(exc).__name__}: {exc}"[:500], "failed", ""
            if problem and trouble:
                job.stopped = problem
            trouble = problem
            item.stage, item.state = "", state

    def _run_item(self, job: Job, item: Item) -> tuple[str, str]:
        """논문 한 편을 조사한다. (끝난 상태, 다음 편도 못 할 문제면 그 까닭)을 돌려준다."""
        try:
            settings, options = self.store.settings().check(), self.store.options()
        except (ValueError, TypeError, OSError) as exc:  # SettingsError, 설정 파일의 문법·값 오류
            job.stopped = item.error = str(exc)
            return "failed", ""
        try:
            query = make_query(item.title, item.venue, item.authors, item.year)
        except QueryError as exc:
            item.error = str(exc)
            return "failed", ""

        def progress(stage: str) -> None:
            item.stage = stage

        run = self._run = Run(query, settings, options, resolve=self.resolve, cancel=job.cancel, progress=progress)
        try:
            result = run.execute()
        except Exception as exc:  # noqa: BLE001 - 뜻밖의 오류도 끝내지 못한 결과로 남긴다.
            result = run.abandon(f"unexpected_error:{type(exc).__name__}: {exc}"[:500])
        finally:
            self._run = None
        item.result = summary(result, run.run_id)
        item.run_id = run.run_id
        if result.get("status") != "failed":
            return "done", ""
        if result.get("reason") == "cancelled":
            return "cancelled", ""
        item.error = str(result.get("reason") or "")
        return "failed", item.error if _hits_the_next(result) else ""
