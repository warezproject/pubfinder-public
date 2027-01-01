"""창의 세부 동작: 화면 크기, 근거 보기, 여러 건 탭의 안내, 키보드, 뒤에서 하는 일. 조사는 하지 않는다."""

import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from pubfinder.desktop import window
from pubfinder.desktop.controller import Controller
from pubfinder.desktop.jobs import Item, Job, JobManager
from pubfinder.desktop.storage import Store, summary
from pubfinder.output import failure_result
from pubfinder.runner import LEFT_RUNNING
from tests import helpers as h

OFF = "aside_unavailable:aside_not_running"
IDS = [f"20270101T10000{number}-0000000{number}" for number in range(4)]


class SizeTests(unittest.TestCase):
    def test_window_fits_the_screen(self):
        frame = (16, 39)
        # 넉넉한 화면에서는 정한 크기 그대로 가운데에 놓는다.
        self.assertEqual(window.fitted((0, 0, 1920, 1032), frame, 1.0), ("1180x780+362+106", (960, 640)))
        # 1024×768, 배율 150%인 1920×1080. 작업 표시줄 위까지만 쓴다.
        for area, scale in (((0, 0, 1024, 728), 1.0), ((0, 0, 1920, 1020), 1.5), ((0, 40, 1366, 728), 1.25), ((-1280, 0, 800, 560), 1.0)):
            geometry, least = window.fitted(area, frame, scale)
            size, left, top = geometry.split("+")[0], *map(int, geometry.split("+")[1:])
            width, height = map(int, size.split("x"))
            self.assertLessEqual(width + frame[0], area[2])
            self.assertLessEqual(height + frame[1], area[3])
            self.assertGreaterEqual((left, top), (area[0], area[1]))
            self.assertLessEqual(top + height + frame[1], area[1] + area[3])
            self.assertTrue(least[0] <= width and least[1] <= height)

    def test_long_text_shows_that_it_was_cut(self):
        self.assertEqual(window.shorten("짧은 글", 100, len), "짧은 글")
        self.assertEqual(window.shorten("줄\n바꿈  글", 100, len), "줄 바꿈 글")
        self.assertEqual(window.shorten("가나다라마바사", 5, len), "가나다라…")
        self.assertEqual(window.shorten("가나다", 0, len), "…")


class AppTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = Store(Path(folder.name))
        observed = h.observations(with_time=False)
        long_place = "Busan " * 60 + "Republic of Korea"
        for observations in (observed, full := h.observations()):
            observations["fields"]["location"] = h.claim(long_place, "event", [
                h.ev(h.EVENT_URL, "This place sentence is not on the page", "official_event")])
        run = {"model": "m/m", "effort": "medium", "elapsed_seconds": 200.0, "sessions": {"primary": {"usage": {"cost_total": 0.4}}}}
        query = h.make_test_query()
        self.results = {IDS[0]: h.full_result(full, observed, run=run),
                        IDS[1]: failure_result(query, reason="primary:incomplete", run=run),
                        IDS[2]: failure_result(query, reason="cancelled", run=run)}
        for run_id, result in self.results.items():
            (self.store.runs_dir / run_id).mkdir(parents=True)
            (self.store.runs_dir / run_id / "result.json").write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
        self.store.save_settings({"model": "m/m", "effort": "medium"})
        self.controller = Controller(self.store, JobManager(self.store), opener=lambda _path: None)
        self.addCleanup(self.controller.shutdown, 10)
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"창을 띄울 수 없습니다: {exc}")
        self.root.withdraw()
        self.addCleanup(self._destroy)
        with mock.patch.object(window.tk.Text, "focus_set", autospec=True) as self.focused:
            self.app = window.App(self.root, self.controller)
        self.root.update()

    def _destroy(self):
        self.app.closing = True
        h.close_window(self.root)
        for thread in self.app._working:  # 결과 파일을 읽던 중이면 임시 폴더를 지우지 못한다.
            thread.join(10)

    def until(self, done, seconds: float = 15):
        deadline = time.monotonic() + seconds
        while not done() and time.monotonic() < deadline:
            self.root.update()
            time.sleep(0.01)
        self.assertTrue(done())

    def pick(self, view: window.ResultView, name: str) -> str:
        view.tree.selection_set(name)
        self.root.update()
        return view.detail.get("1.0", "end")

    # 결과 보기

    def test_result_shows_checked_sentences_and_unconfirmed_values(self):
        view = self.app.search_tab.result
        view.show_run(IDS[0])
        self.assertEqual(view.status.cget("text"), "확인됨")
        text = self.pick(view, "presentation_date")
        self.assertLess(text.index("원문 확인"), text.index("1차 조사: 2026-06-10"))
        self.assertIn("“Session B2: Probing Methods, Wednesday 10 June 2026”", text)
        # 원문에서 확인하지 못한 값은 주황색이고 까닭이 있다.
        self.assertEqual(view.tree.item("location", "tags"), ("warn",))
        self.assertEqual(view.tree.item("location", "values")[2], "원문에서 확인 못 함")
        self.assertTrue(view.tree.item("location", "values")[1].endswith("…"))  # 긴 값은 잘린 것을 알 수 있다.
        self.assertIn("다시 연 원문에서 이 문장을 찾지 못함", self.pick(view, "location"))
        # 확인하지 못한 항목에도 한쪽 조사가 찾은 값, 문장, 주소가 나온다.
        text = self.pick(view, "presentation_time")
        self.assertIn("확인 못 함 · 한쪽 조사만 찾음", text)
        self.assertIn("1차 조사: 14:00-15:30", text)
        self.assertIn(h.PROGRAM_URL, text)
        self.assertIn("2차 조사: 찾지 못함 (not found)", text)
        self.assertEqual((view.url, str(view.link_button.cget("state"))), (h.PROGRAM_URL, "normal"))
        self.pick(view, "title_ko")
        self.assertEqual(str(view.link_button.cget("state")), "disabled")

    def test_different_title_is_marked_where_it_can_be_read(self):
        view = self.app.search_tab.result
        view.render(h.full_result(query=h.make_test_query(title="A Different Made-up Paper")), IDS[0])
        _, value, proof = view.tree.item("title_en", "values")
        self.assertTrue(value.startswith("입력과 다름 · "), value)
        self.assertEqual(proof, "원문 확인")  # 좁은 칸에서 잘리지 않는다.
        self.assertIn("입력과 다름 · 원문 확인", self.pick(view, "title_en"))

    def test_result_whose_file_is_gone(self):
        view = self.app.results_tab.result
        view.show_run("20270101T235959-ffffffff")
        self.assertEqual(view.status.cget("text"), "결과 파일이 없습니다. 지웠거나 옮겼습니다.")

    def test_address_in_the_text_opens_the_browser(self):
        view = self.app.search_tab.result
        view.show_run(IDS[0])
        self.pick(view, "presentation_date")
        with mock.patch.object(window.webbrowser, "open") as opened:
            view.detail._open(h.PROGRAM_URL)
            view.link_button.invoke()
        self.assertEqual([call.args[0] for call in opened.call_args_list], [h.PROGRAM_URL] * 2)
        # 웹 주소가 아닌 것은 누르는 주소가 되지 않는다.
        view.detail.set([("file:///C:/a.exe", "file:///C:/a.exe")])
        self.assertEqual(view.detail._links, [])

    def test_failed_and_cancelled_results_say_what_to_do(self):
        view = self.app.search_tab.result
        view.show_run(IDS[1])
        text = view.notice.get("1.0", "end")
        self.assertEqual(view.status.cget("text"), "끝내지 못함")
        self.assertLess(text.index("조사 시간이 넘었습니다"), text.index("오류 코드: primary:incomplete"))
        # 취소한 조사에 시간 초과 안내가 나오지 않는다.
        view.show_run(IDS[2])
        self.assertEqual((view.status.cget("text"), view.notice.winfo_manager()), ("취소함", ""))

    # 여러 건

    def job(self, *states: str, **extra) -> dict:
        items = []
        for number, state in enumerate(states):
            done = state == "done"
            items.append(Item(number, f"논문 {number}", h.VENUE, h.AUTHORS, "2026", state=state, run_id=IDS[0] if done else "",
                              result=summary(self.results[IDS[0]], IDS[0]) if done else {}, error=OFF if state == "failed" else ""))
        job = Job("batch", "batch", 0.0, items, **extra)
        self.controller.jobs._jobs[job.id] = job
        return job.view()

    def finished(self, *states: str, **extra) -> str:
        tab = self.app.batch_tab
        tab.tree.delete(*tab.tree.get_children())
        tab.job = self.job(*states, **extra)
        tab.render(tab.job)
        tab.finish(tab.job)
        return tab.message.cget("text")

    def test_batch_says_how_it_ended(self):
        tab = self.app.batch_tab
        self.assertEqual(self.finished("done", "done", state="done"), "2건을 모두 조사했습니다.")
        self.assertEqual(str(tab.leftover_button.cget("state")), "disabled")
        text = self.finished("done", "failed", state="done")
        self.assertIn("2건 가운데 1건을 끝내지 못했습니다", text)
        self.assertEqual(str(tab.leftover_button.cget("state")), "normal")
        text = self.finished("done", "failed", "failed", "skipped", state="stopped", stopped=OFF)
        self.assertIn("Aside 브라우저가 꺼져 있습니다", text)
        self.assertIn("3건은 '남은 논문 저장'", text)
        self.assertEqual(tab.tree.item("1", "values")[2], "끝내지 못함 · Aside가 꺼져 있음")
        self.assertEqual(tab.tree.item("3", "values")[2], "조사 안 함")
        self.assertIn("취소했습니다", self.finished("done", "cancelled", state="cancelled"))

    def test_session_left_running_is_told_without_picking_the_paper(self):
        self.results[IDS[0]]["warnings"].append(LEFT_RUNNING)
        text = self.finished("done", "done", state="done")
        self.assertEqual(text, f"2건을 모두 조사했습니다. {LEFT_RUNNING}")
        self.assertEqual(str(self.app.batch_tab.message.cget("style")), "Warn.TLabel")

    def test_choosing_another_file_clears_the_old_message(self):
        tab = self.app.batch_tab
        tab.start()
        self.assertEqual(tab.message.cget("text"), "CSV 파일을 고르세요.")
        with mock.patch.object(window.filedialog, "askopenfilename", return_value=str(self.store.data_dir / "논문.csv")):
            tab.choose()
            self.assertEqual((tab.message.cget("text"), tab.file_label.cget("text")), ("", "논문.csv"))
            tab.job = self.job("running", state="running")
            tab._message("1건을 차례로 조사합니다.")
            tab.choose()
        self.assertEqual(tab.message.cget("text"), "1건을 차례로 조사합니다.")  # 조사하는 동안에는 지금 조사의 안내를 둔다.

    def test_selected_paper_shows_its_result_when_it_ends(self):
        tab = self.app.batch_tab
        tab.job = self.job("running", "queued", state="running")
        tab.render(tab.job)
        tab.tree.selection_set("0")
        self.root.update()
        self.assertEqual(tab.result.run_id, "")
        tab.job = self.job("done", "running", state="running")
        tab.render(tab.job)
        self.assertEqual(tab.result.run_id, IDS[0])

    def test_batch_list_follows_the_paper_being_checked(self):
        tab = self.app.batch_tab
        with mock.patch.object(tab.tree, "see") as shown:
            for states in (("running", "queued"), ("running", "queued"), ("done", "running")):
                tab.job = self.job(*states, state="running")
                tab.render(tab.job)
            self.assertEqual([call.args[0] for call in shown.call_args_list], ["0", "1"])  # 같은 줄은 다시 부르지 않는다.
            # 고른 줄을 보고 있으면 옮기지 않는다.
            tab.tree.selection_set("0")
            tab.job = self.job("running", "done", state="running")
            tab.render(tab.job)
            self.assertEqual(shown.call_count, 2)

    def test_skipped_lines_do_not_push_the_table_out(self):
        tab = self.app.batch_tab
        path = self.store.data_dir / "많이 틀린 표.csv"
        path.write_text("title,venue,authors,year\n" + "논문,학회 2026,홍길동,2026\n" + ",학회,홍길동,2026\n" * 60, encoding="utf-8")
        with mock.patch.object(window.filedialog, "askopenfilename", return_value=str(path)):
            tab.choose()
            with mock.patch.object(self.controller.jobs, "submit_queries", side_effect=lambda rows, kind: self.queued(rows)):
                tab.start()
            self.assertIn("1건을 차례로 조사합니다. 건너뛴 줄: 3번째 줄: ", tab.message.cget("text"))
            self.assertIn("외 57줄", tab.message.cget("text"))
            self.assertLess(len(tab.message.cget("text")), 200)
            # 조사하는 동안 다른 파일을 골라도 설명이 다시 펴지지 않는다.
            tab.choose()
            self.assertEqual(tab.guide.winfo_manager(), "")

    def queued(self, rows: list[dict]) -> Job:
        job = Job("rows", "batch", 0.0, [Item(0, rows[0]["title"], rows[0]["venue"], rows[0]["authors"], "2026", state="running")],
                  state="running")
        self.controller.jobs._jobs[job.id] = job
        return job

    def test_buttons_stay_in_sight_on_a_low_screen(self):
        # 배율 125%인 1366×768 화면. 설명이 먼저 잘리고 단추와 오류 글은 남는다.
        tab, settings = self.app.search_tab, self.app.settings_tab
        self.root.minsize(1, 1)
        for height, lines in ((780, ("3", "4")), (500, ("2", "2"))):
            self.root.geometry(f"1000x{height}")
            self.root.deiconify()
            self.until(lambda lines=lines: (str(tab.title.cget("height")), str(tab.authors.cget("height"))) == lines)
        tab.start()
        self.root.update()
        self.assertEqual(tab.message.cget("text"), "논문명이 필요합니다")
        for widget in (tab.start_button, tab.message):
            self.assertTrue(inside(widget, tab), widget)
        self.app.notebook.select(settings)
        self.root.update()
        self.assertTrue(inside(settings.save_button, settings))

    def test_cancel_button_stays_in_sight(self):
        # 진행 글과 취소 단추는 '조사 시작' 줄의 자리에 나온다. 맨 아래에 두면 작은 화면에서 잘린다.
        tab = self.app.search_tab
        before = tab.actions.master.pack_slaves()
        tab.title.insert("1.0", "논문")
        tab.venue.insert(0, h.VENUE)
        job = Job("one", "search", 0.0, [Item(0, "논문", h.VENUE, h.AUTHORS, "2026", state="running", stage="1차·2차 조사 중")],
                  state="running")
        self.controller.jobs._jobs[job.id] = job
        with mock.patch.object(self.controller, "submit_search", return_value=job):
            tab.start()
        self.assertEqual(tab.actions.master.pack_slaves(), [tab.progress if row is tab.actions else row for row in before])
        self.until(lambda: tab.stage.cget("text").startswith("1차·2차 조사 중 · "))
        job.items[0].run_id, job.items[0].state, job.state = IDS[0], "done", "done"
        self.until(lambda: tab.result.run_id == IDS[0])
        self.assertEqual(tab.actions.master.pack_slaves(), before)
        # 긴 알림이 오른쪽의 '조사 진행 중'과 판 번호를 밀어내지 않는다: 자리를 맨 나중에 받는다.
        self.assertIs(self.app.status.master.pack_slaves()[-1], self.app.status)

    # 목록과 저장

    def test_list_is_read_in_the_background_and_keeps_the_selection(self):
        tab = self.app.results_tab
        tab.load()
        self.until(lambda: len(tab.rows) == 3)
        self.assertEqual([tab.tree.item(row, "values")[3] for row in tab.tree.get_children()], ["취소함", "끝내지 못함", "확인됨"])
        tab.tree.selection_set(IDS[0])
        folder = self.store.runs_dir / IDS[3]
        folder.mkdir()
        (folder / "result.json").write_text(json.dumps(self.results[IDS[0]]), encoding="utf-8")
        tab.load()
        self.until(lambda: len(tab.rows) == 4)
        self.assertEqual((tab.tree.get_children()[0], tab.tree.selection()), (IDS[3], (IDS[0],)))
        self.assertEqual(tab.count.cget("text"), "4건")

    def test_window_keeps_moving_during_slow_work(self):
        release, answers, ticks = threading.Event(), [], []
        self.app.background(lambda: release.wait(10) and "끝", lambda value, error: answers.append((value, error)))
        for number in range(5):
            self.root.after(number * 20, ticks.append, number)
        self.until(lambda: len(ticks) == 5)
        self.assertEqual(answers, [])
        release.set()
        self.until(lambda: answers)
        self.assertEqual(answers, [("끝", None)])
        self.app.background(lambda: 1 // 0, lambda value, error: answers.append((value, type(error))))
        self.until(lambda: len(answers) == 2)
        self.assertEqual(answers[1], (None, ZeroDivisionError))

    def test_export_tells_how_many_were_saved(self):
        path = self.store.data_dir / "모두.xlsx"
        self.app.export_to([IDS[0], IDS[1], "20270101T235959-ffffffff"], str(path))
        self.until(lambda: "저장했습니다" in self.app.status.cget("text"))
        self.assertIn("2건을 저장했습니다. 읽지 못한 1건은 뺐습니다.", self.app.status.cget("text"))
        self.assertTrue(path.is_file())
        with mock.patch.object(window.messagebox, "showerror") as shown:
            self.app.export_to(["20270101T235959-ffffffff"], str(path))
            self.until(lambda: shown.called)
        self.assertIn("저장할 결과를 읽지 못했습니다", shown.call_args.args[1])

    # 안내와 키보드

    def test_notes_before_starting(self):
        self.until(lambda: "지난" in self.app.search_tab.usage.cget("text"))
        for tab in (self.app.search_tab, self.app.batch_tab):
            self.assertEqual(tab.usage.cget("text"), "지금 모델과 추론 강도로 한 지난 1건은 3분, 0.40달러였습니다(Aside 기록).")
            shown = " ".join(str(child.cget("text")) for child in walk(tab) if child.winfo_class() == "TLabel")
            self.assertIn("학술지 논문은 찾지 못합니다", shown)
            self.assertIn("Aside를 다른 일에 쓰지 마세요", shown)

    def test_effort_is_shown_in_korean_and_saved_as_is(self):
        tab = self.app.settings_tab
        self.assertEqual((tab.effort.get(), tab.effort_box.get()), ("medium", "보통"))
        tab.effort_box.set("높음")
        tab.effort_box.event_generate("<<ComboboxSelected>>")
        self.assertTrue(tab.save())
        self.assertEqual(self.store.load_config()[0]["effort"], "high")
        self.assertIn("추론 강도 높음", tab.current.cget("text"))

    def test_keyboard(self):
        # 창을 열면 바로 논문명을 적을 수 있다. 시험 창은 숨겨 두어 초점을 받지 못하므로 부르는지만 본다.
        tab = self.app.search_tab
        self.assertEqual([call.args[0] for call in self.focused.call_args_list], [tab.title])
        # 글 상자에서도 탭 키로 앞뒤 칸에 가고 Ctrl+Tab으로 탭을 옮긴다.
        for box in (tab.title, tab.authors, tab.result.notice, tab.result.detail):
            self.assertTrue(all(box.bind(key) for key in ("<Tab>", "<Shift-Tab>", "<Control-Tab>", "<Control-Shift-Tab>")))
        self.assertTrue(self.root.bind_class("TButton", "<Return>"))
        # 표에 들어오면 첫 줄이 골라져 화살표로 바로 움직일 수 있다.
        tab.result.show_run(IDS[0])
        tab.result.tree.event_generate("<FocusIn>")
        self.until(lambda: tab.result.tree.selection() == ("venue_name",))

    def test_closing_while_work_begins(self):
        real = threading.Thread.start

        def start(thread: threading.Thread) -> None:
            self.app._shutdown()  # 뒤에서 하는 일을 막 시작하는 순간에 창을 닫는다.
            real(thread)

        with mock.patch.object(threading.Thread, "start", start):
            self.app.background(lambda: None, lambda _value, _error: None)
        self.assertTrue(self.app._closed.is_set())

    def test_closing_can_be_called_off(self):
        self.job("running", state="running")
        with mock.patch.object(window.messagebox, "askyesno", return_value=False) as asked:
            self.app.close()
        self.assertTrue(asked.called)
        self.assertFalse(self.app.closing)
        self.assertFalse(self.controller.jobs._jobs["batch"].cancel.is_set())


def inside(widget, parent) -> bool:
    """위젯이 바라는 높이 그대로 `parent` 안에 놓였는가."""
    top, bottom = widget.winfo_rooty(), widget.winfo_rooty() + widget.winfo_height()
    return (bool(widget.winfo_ismapped()) and widget.winfo_height() >= widget.winfo_reqheight()
            and top >= parent.winfo_rooty() and bottom <= parent.winfo_rooty() + parent.winfo_height())


def walk(widget):
    for child in widget.winfo_children():
        yield child
        yield from walk(child)


if __name__ == "__main__":
    unittest.main()
