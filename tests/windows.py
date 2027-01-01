"""창 시험의 바탕: 지어낸 결과 셋, 시험용 창, 적힌 글 읽기, 단추를 이름으로 누르기. 조사는 하지 않는다."""

from __future__ import annotations

import gc
import json
import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path
from tkinter import ttk
from typing import Any, Callable, Iterator
from unittest import mock

from pubfinder.desktop import kit, window
from pubfinder.desktop.controller import Controller
from pubfinder.desktop.jobs import Item, Job, JobManager
from pubfinder.desktop.look import Look
from pubfinder.desktop.storage import Store, summary
from pubfinder.output import failure_result
from tests import helpers as h

OFF = "aside_unavailable:aside_not_running"
GOOD, LATE, STOPPED, NEW = (f"20270101T10000{number}-0000000{number}" for number in range(4))
GONE = "20270101T235959-ffffffff"
RUN = {"model": "m/m", "effort": "medium", "elapsed_seconds": 200.0, "sessions": {"primary": {"usage": {"cost_total": 0.4}}}}


_PICTURES: dict[tuple, bytes] = {}
_image = Look.image


def _shared_image(self: Look, key: tuple, make: Callable[[], bytes]) -> tk.PhotoImage:
    """시험마다 창을 새로 만든다. 한 번 계산한 그림은 다음 창에서도 쓴다."""
    def made() -> bytes:
        return _PICTURES.get((self.scale, key)) or _PICTURES.setdefault((self.scale, key), make())

    return _image(self, key, made)


Look.image = _shared_image  # type: ignore[method-assign]


class StillController(Controller):
    """Aside가 켜져 있는지를 시험이 정한다. 이 PC에서 도는 Aside를 보거나 켜지 않는다."""

    now = "open"

    def aside(self) -> str:
        return self.now

    def aside_app(self) -> Path | None:
        return Path("Aside.lnk")


def made_results() -> dict[str, dict]:
    """확인됨(장소는 원문에서 못 찾음, 시각은 한 조사만 찾음), 시간이 넘음, 멈춤."""
    full, without_time = h.observations(), h.observations(with_time=False)
    for observed in (full, without_time):
        observed["fields"]["location"] = h.claim("Busan " * 60 + "Republic of Korea", "event", [
            h.ev(h.EVENT_URL, "This place sentence is not on the page", "official_event")])
    query = h.make_test_query()
    return {GOOD: h.full_result(full, without_time, run=RUN), LATE: failure_result(query, reason="primary:incomplete", run=RUN),
            STOPPED: failure_result(query, reason="cancelled", run=RUN)}


def write_result(store: Store, run_id: str, result: dict) -> None:
    (store.runs_dir / run_id).mkdir(parents=True)
    (store.runs_dir / run_id / "result.json").write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")


def parts(widget: tk.Misc) -> Iterator[Any]:
    """이 안에 지금 놓여 있는 부품 모두."""
    for child in widget.winfo_children():
        if child.winfo_manager():
            yield child
            yield from parts(child)


def words(widget: tk.Misc) -> str:
    """이 안에 적힌 글 모두. 줄인 글은 줄이기 전의 글로 읽는다."""
    shown: list[str] = []
    for part in parts(widget):
        if isinstance(part, tk.Text):
            shown.append(part.get("1.0", "end-1c"))
        elif isinstance(part, tk.Entry):
            shown.append(part.get())
        elif isinstance(part, kit.Rows):
            shown += [cell for row in part.rows for cell in row if isinstance(cell, str)]
        elif isinstance(part, (tk.Label, ttk.Button, ttk.Radiobutton)):
            shown.append(getattr(part, "full", "") or str(part.cget("text")))
    return "\n".join(filter(None, shown))


def buttons(widget: tk.Misc) -> dict[str, ttk.Button]:
    """보이는 단추와 그 이름."""
    return {str(part.cget("text")).strip(): part for part in parts(widget) if isinstance(part, ttk.Button)}


def press(widget: tk.Misc, name: str) -> None:
    buttons(widget)[name].invoke()


def inside(widget: tk.Misc, holder: tk.Misc) -> bool:
    """부품이 바라는 높이 그대로 `holder` 안에 보이는가."""
    top, bottom = widget.winfo_rooty(), widget.winfo_rooty() + widget.winfo_height()
    return (bool(widget.winfo_ismapped()) and widget.winfo_height() >= widget.winfo_reqheight()
            and top >= holder.winfo_rooty() and bottom <= holder.winfo_rooty() + holder.winfo_height())


class WindowCase(unittest.TestCase):
    """창 하나와 지어낸 결과 셋. 창은 숨겨 둔다(크기를 보는 시험만 `self.root.deiconify()`로 보인다)."""

    settings: dict = {"model": "m/m", "effort": "medium"}
    with_results = True

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.store = Store(self.folder / "data")
        self.results = made_results() if self.with_results else {}
        for run_id, result in self.results.items():
            write_result(self.store, run_id, result)
        if self.settings:
            self.store.save_settings(self.settings)
        self.opened: list[Path] = []
        self.controller = StillController(self.store, JobManager(self.store), opener=self.opened.append)
        self.addCleanup(self.controller.shutdown, 10)
        # 방금 나온 단추도 바로 누를 수 있게 한다. 두 번 누르기를 막는지는 따로 본다.
        settle = mock.patch.object(kit, "SETTLE", float("-inf"))
        settle.start()
        self.addCleanup(settle.stop)
        self.start_window()

    def start_window(self) -> None:
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"창을 띄울 수 없습니다: {exc}")
        self.errors: list[BaseException] = []
        self.root.report_callback_exception = lambda _kind, value, _trace: self.errors.append(value)
        self.root.withdraw()
        self.addCleanup(self._close_window)
        self.app = window.App(self.root, self.controller)
        self.root.update()

    def _close_window(self) -> None:
        self.app.closing = True
        h.close_window(self.root)
        for thread in self.app._working:  # 결과 파일을 읽던 중이면 임시 폴더를 지우지 못한다.
            thread.join(10)
        errors = self.errors
        del self.app, self.root, self.errors
        gc.collect()  # 닫은 창의 그림을 다음 시험의 다른 스레드가 지우려 하면 하나마다 1초씩 멈춘다.
        self.assertEqual(errors, [])

    def until(self, done: Callable[[], Any], seconds: float = 15) -> None:
        deadline = time.monotonic() + seconds
        while not done() and time.monotonic() < deadline:
            self.root.update()
            time.sleep(0.01)
        self.assertTrue(done())

    def screen(self, name: str) -> Any:
        self.app.go(name)
        self.root.update()
        return self.app.screens[name]

    def asks(self) -> list[kit.Ask]:
        """떠 있는 물음 창."""
        return [child for child in self.root.winfo_children() if isinstance(child, kit.Ask)]

    def typed(self, field: kit.Field, text: str) -> None:
        """칸에 글을 적는다."""
        field.set("")
        field._before = ""
        field.box.insert("1.0" if isinstance(field.box, tk.Text) else 0, text)
        field._typed()

    def result(self, run_id: str = GOOD, result: dict | None = None) -> Any:
        """한 편 조사가 끝난 것처럼 결과를 연다."""
        if result is not None:
            write_result(self.store, run_id, result)
        search = self.screen("search")
        search.finished({"state": "done", "items": [{"state": "done", "run_id": run_id}]})
        self.root.update()
        return search.result

    def job(self, *states: str, kind: str = "batch", **extra: Any) -> Job:
        """정해 둔 상태의 작업. 대기열에 넣지 않아 실제로 돌지는 않는다."""
        items = []
        for number, state in enumerate(states):
            done = state == "done"
            items.append(Item(number, f"논문 {number}", h.VENUE, h.AUTHORS, "2026", state=state, run_id=GOOD if done else "",
                              result=summary(self.results[GOOD], GOOD) if done else {}, error=OFF if state == "failed" else ""))
        job = Job(f"{kind}-{len(self.controller.jobs._jobs)}", kind, 0.0, items, **extra)
        self.controller.jobs._jobs[job.id] = job
        return job

    def csv(self, rows: str, name: str = "논문.csv", encoding: str = "utf-8") -> Path:
        path = self.folder / name
        path.write_text("title,venue,authors,year\n" + rows, encoding=encoding)
        return path

    def board(self, job: Job) -> Any:
        """논문 목록을 고르고 `job`으로 조사를 시작한 화면."""
        batch, count = self.screen("batch"), len(job.items)
        batch.load(self.csv("".join(f"논문 {number},{h.VENUE},Alex Sample; Riley Fixture,2026\n" for number in range(count))))
        with mock.patch.object(self.controller, "submit_batch", return_value=(job, [])):
            press(batch.board, f"{count}편 조사 시작")
        self.root.update()
        return batch.board
