"""창의 화면들: 무엇이 보이고, 단추를 누르면 무엇이 일어나는가. 조사는 하지 않는다."""

import os
import shutil
import threading
import time
import tkinter as tk
import unittest
from pathlib import Path
from unittest import mock

from pubfinder.app import bring_existing_window_to_front
from pubfinder.desktop import batch as batch_module
from pubfinder.desktop import history as history_module
from pubfinder.desktop import kit, window
from pubfinder.desktop import result as result_module
from pubfinder.desktop import settings as settings_module
from pubfinder.desktop.entry import Running, Setup
from pubfinder.desktop.history import matches
from pubfinder.desktop.look import Look
from pubfinder.desktop.storage import Store, summary
from pubfinder.desktop.words import brought_text, look_text, save_problem
from pubfinder.output import failure_result
from pubfinder.runner import LEFT_RUNNING
from tests import helpers as h
from tests.windows import (
    GONE,
    GOOD,
    LATE,
    NEW,
    OFF,
    STOPPED,
    WindowCase,
    buttons,
    inside,
    made_results,
    parts,
    press,
    words,
    write_result,
)


class PieceTests(unittest.TestCase):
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
        self.assertEqual(kit.shorten("짧은 글", 100, len), "짧은 글")
        self.assertEqual(kit.shorten("줄\n바꿈  글", 100, len), "줄 바꿈 글")
        self.assertEqual(kit.shorten("가나다라마바사", 5, len), "가나다라…")
        self.assertEqual(kit.shorten("가나다", 0, len), "…")

    @unittest.skipUnless(os.name == "nt", "Windows의 창 메시지를 본다")
    def test_window_is_woken_when_no_message_comes(self):
        # Tk가 본 창 메시지를 꺼내기 전에 다른 프로그램이 없애면 새 메시지가 올 때까지 잠든다. 그래서 때마다 깨운다.
        began = time.monotonic()
        with window.waking(50):
            window.wait_for_message(5000)
        self.assertLess(time.monotonic() - began, 3)

    @unittest.skipUnless(os.name == "nt", "Windows의 창을 찾는다")
    def test_second_start_does_not_shrink_a_maximized_window(self):
        user32 = mock.Mock()
        for folded in (0, 1):
            user32.IsIconic.return_value = folded
            with mock.patch("ctypes.WinDLL", return_value=user32):
                self.assertTrue(bring_existing_window_to_front("pubfinder"))
            self.assertEqual(user32.ShowWindow.call_count, folded)  # 최소화했을 때만 되돌린다.

    def test_letters_that_differ_are_marked(self):
        given, found = "지어낸 논문: 도서관 이용 연구", "지어낸 논문 : 도서관 대출 연구"
        marks = result_module.differences(given, found)
        self.assertEqual([[text[a:b] for a, b in side] for text, side in zip((given, found), marks, strict=True)], [["이용"], ["대출"]])
        # 띄어쓰기와 문장부호만 다르면 표시하지 않고, 아주 다르면 모두 칠하지 않는다.
        self.assertEqual(result_module.differences("가나다 라마", "가나다라마."), ([], []))
        self.assertEqual(result_module.differences("전혀 다른 제목", "Another paper"), ([], []))

    def test_finding_by_words_and_by_the_day_it_was_searched(self):
        row = {"run_id": "20261125T170512-adc343dc", "title": "지어낸 논문: 도서관 이용", "venue": h.VENUE, "venue_name": "", "year": "2026",
               "presentation_date": "2026-06-10", "authors": ["홍길동", "Alex Sample"]}
        for query in ("도서관이용", "imagconf 홍길동", "alexsample", "11월", "2026년 11월 25일", "2026-11", "2026-11-25", "2026-06-10"):
            self.assertTrue(matches(row, query), query)
        for query in ("1월", "5일", "12월", "대출", "홍길동 12월"):
            self.assertFalse(matches(row, query), query)


class FirstTimeTests(WindowCase):
    settings: dict = {}
    with_results = False

    def test_only_one_question_is_asked(self):
        search = self.app.screens["search"]
        self.assertIsInstance(search.view, Setup)
        self.assertEqual(self.app.side.winfo_manager(), "")  # 물음 하나만 보이게 탐색을 숨긴다.
        # 미리 골라 두거나 권하지 않는다. 고르기 전에는 시작할 수 없다.
        self.assertEqual(search.setup.effort.get(), "")
        self.assertTrue(search.setup.start_button.instate(["disabled"]))
        self.assertNotRegex(words(search), "권장|추천")
        search.setup.choices.pick("medium")
        press(search, "시작하기")
        self.assertIs(search.view, search.entry)
        self.assertTrue(self.app.side.winfo_manager())
        self.assertEqual(self.store.load_config()[0]["effort"], "medium")

    def test_arrow_keys_choose_right_away(self):
        self.root.deiconify()
        self.root.update()
        search = self.app.screens["search"]
        search.shown()  # 켤 때 창을 보인 다음에 하는 일
        self.assertIs(self.root.focus_lastfor(), search.setup.choices.first())
        self.screen("settings")
        self.assertIsNot(self.root.focus_lastfor(), search.setup.choices.first())
        self.screen("search")
        self.assertIs(self.root.focus_lastfor(), search.setup.choices.first())

    def test_choosing_in_the_settings_is_enough(self):
        press(self.app.screens["search"], "바꾸기")
        self.assertTrue(self.app.side.winfo_manager())
        self.assertEqual(words(self.app.screens["settings"]).count("하나를 골라 주세요."), 1)
        self.app.screens["settings"].efforts.choices["low"].invoke()
        search = self.screen("search")
        self.assertIs(search.view, search.entry)

    def test_what_was_chosen_elsewhere_is_shown(self):
        press(self.app.screens["search"], "바꾸기")
        self.app.screens["settings"].main_model.options.choices["anthropic/claude-sonnet-5-6"].invoke()
        search = self.screen("search")
        self.assertIn("Anthropic API로 쓰는 Claude Sonnet 5.6이에요.", words(search))
        search.setup.choices.pick("high")
        press(search, "시작하기")
        settings = self.screen("settings")
        self.assertEqual(settings.effort.get(), "high")
        self.assertNotIn("하나를 골라 주세요.", words(settings))

    def test_what_to_do_before_starting(self):
        search = self.app.screens["search"]
        self.assertIn("하나만 고르면 바로 시작할 수 있어요.", words(search))
        for state, told, name in (("closed", "Aside를 켜고 하나만 고르면", "Aside 켜기"), ("missing", "Aside를 설치하고 하나만", "Aside 받으러 가기"),
                                  ("no_cli", "Aside CLI를 설치하고 하나만", "설치 방법 보기")):
            self.controller.now = state
            self.app.refresh_aside()
            self.assertIn(told, words(search))
            self.assertIn(name, buttons(search))
        self.store.save_settings({"model": ""})  # 설정 파일에 모델을 비워 두었던 사람
        search = self.screen("search")
        search.setup.choices.pick("low")
        self.assertIn("AI 모델을 골라 주세요", words(search))
        self.assertTrue(search.setup.start_button.instate(["disabled"]))

    def test_result_list_is_empty(self):
        history = self.screen("history")
        self.until(lambda: "아직 조사한 논문이 없어요" in words(history))
        press(history, "한 편 조사하기")
        self.assertEqual(self.app.place_now, "search")


class OldRecordTests(WindowCase):
    """0.3까지는 설정과 결과를 exe 옆에 두었다."""

    settings: dict = {}
    with_results = False

    def start_window(self) -> None:
        self.old = Store(self.folder / "old")
        for run_id, result in made_results().items():
            write_result(self.old, run_id, result)
        self.old.save_settings({"model": "old/model", "effort": "high"})
        self.controller.old_folders = (self.folder / "nowhere", self.old.data_dir)
        super().start_window()
        self.before = self.files(self.old.data_dir)

    def files(self, folder: Path) -> dict[str, bytes]:
        return {str(path.relative_to(folder)): path.read_bytes() for path in folder.rglob("*") if path.is_file()}

    def test_settings_and_results_are_copied_when_wanted(self):
        self.until(self.asks)
        self.assertIn("설정과 지난 결과 3편이 있어요", words(self.asks()[0]))
        self.asks()[0].accept()
        self.until(lambda: self.app.toast.words == "설정과 지난 결과 3편을 가져왔어요.")
        self.assertEqual(self.files(self.store.data_dir), self.before)
        self.assertEqual(self.files(self.old.data_dir), self.before)  # 원래 파일은 그대로다.
        search = self.app.screens["search"]
        self.assertIs(search.view, search.entry)  # 추론 강도도 가져왔으므로 다시 묻지 않는다.
        self.assertIsNone(self.controller.old_records())  # 다음에 켤 때 또 묻지 않는다.

    def test_saying_later_copies_nothing(self):
        self.until(self.asks)
        self.asks()[0].refuse()
        self.assertIn("전에 쓰던 기록", self.app.toast.words)
        self.assertEqual(self.files(self.store.data_dir), {})

    def test_settings_already_chosen_are_kept(self):
        self.until(self.asks)
        self.asks()[0].refuse()
        self.store.save_settings({"effort": "low"})
        self.app.bring(self.old.data_dir)
        self.until(lambda: "가져왔어요" in self.app.toast.words)
        self.assertEqual(self.app.toast.words, "지난 결과 3편을 가져왔어요. 설정은 지금 것을 그대로 써요.")
        self.assertEqual(self.store.load_config()[0], {"effort": "low"})

    def test_settings_screen_stays_while_only_results_are_brought(self):
        self.store.save_settings({"effort": "low"})
        settings = self.screen("settings")
        settings.main_model.own.set("적는 중")
        self.app.bring(self.old.data_dir)
        self.until(lambda: "가져왔어요" in self.app.toast.words)
        self.assertIs(self.app.screens["settings"], settings)  # 적던 글과 점검하던 모습이 그대로다.

    def test_first_screen_can_bring_them_too(self):
        self.until(self.asks)
        self.asks()[0].refuse()
        search = self.app.screens["search"]
        with mock.patch.object(window.filedialog, "askdirectory", return_value=str(self.old.data_dir)):
            press(search, "전에 쓰던 기록 가져오기")
        self.until(lambda: self.app.toast.words == "설정과 지난 결과 3편을 가져왔어요.")
        self.assertIs(search.view, search.entry)
        self.assertEqual(self.store.load_config()[0]["model"], "old/model")

    def test_broken_settings_are_left_out(self):
        self.old.config_path.write_text("[aside\n", encoding="utf-8")
        self.app.bring(self.old.data_dir)
        self.until(lambda: "가져왔어요" in self.app.toast.words)
        self.assertEqual(self.app.toast.words, "지난 결과 3편을 가져왔어요. 설정 파일은 읽지 못해서 뺐어요.")
        self.assertFalse(self.store.config_path.exists())
        self.app.bring(self.old.data_dir)  # 이미 가져온 결과는 다시 세지 않는다.
        self.until(lambda: "새로 가져올 기록이 없어요" in self.app.toast.words)

    def test_one_record_that_cannot_be_copied_does_not_stop_the_rest(self):
        real = shutil.copytree

        def copy(source, target, *rest, **options):
            if LATE in str(source):
                raise PermissionError(13, "막힘")
            return real(source, target, *rest, **options)

        with mock.patch("shutil.copytree", copy):
            self.app.bring(self.old.data_dir)
            self.until(lambda: "가져왔어요" in self.app.toast.words)
        self.assertEqual(self.app.toast.words, "설정과 지난 결과 2편을 가져왔어요. 1편은 복사하지 못했어요. 디스크에 남은 공간이 있는지 보고 다시 가져와 주세요.")
        self.app.bring(self.old.data_dir)
        self.until(lambda: self.app.toast.words == "지난 결과 1편을 가져왔어요.")
        self.assertEqual(self.files(self.store.data_dir), self.before)
        self.assertEqual(brought_text(False, 0, failed=2), "2편은 복사하지 못했어요. 디스크에 남은 공간이 있는지 보고 다시 가져와 주세요.")

    def test_full_disk_is_told(self):
        with mock.patch("shutil.copyfile", side_effect=OSError(28, "No space left on device")):
            self.app.bring(self.old.data_dir)
            self.until(lambda: any("기록을 가져오지 못했어요" in words(ask) for ask in self.asks()))
        self.assertIn("디스크에 남은 공간이 없어요.", words(self.asks()[-1]))

    def test_choosing_a_folder_by_hand(self):
        with mock.patch.object(window.filedialog, "askdirectory", return_value=str(self.folder)):
            self.app.choose_old()
        self.assertIn("이 폴더에는 기록이 없어요", words(self.asks()[-1]))
        with mock.patch.object(window.filedialog, "askdirectory", return_value=str(self.old.data_dir)):
            self.app.choose_old()
        self.until(lambda: "가져왔어요" in self.app.toast.words)


class SearchTests(WindowCase):
    def fill(self, title: str = h.TITLE) -> None:
        self.app.screens["search"].entry.fill({"title": title, "venue": h.VENUE, "year": "2026", "authors": h.AUTHORS})

    def begin(self, job=None):
        """적고 '조사 시작'을 누른다. 조사는 `job`으로 대신한다."""
        self.fill()
        job = job or self.job("running", kind="search", state="running")
        with mock.patch.object(self.controller, "submit_search", return_value=job) as asked:
            press(self.app.screens["search"].entry, "조사 시작")
        self.assertEqual(asked.call_args.args, (h.TITLE, h.VENUE, h.AUTHORS, "2026"))
        return job

    def test_what_to_know_before_starting(self):
        entry = self.app.screens["search"].entry
        self.until(lambda: "달러" in words(entry))
        for told in ("3분, 0.40달러쯤 들어요", "같은 설정으로 한 지난 1편으로 어림했어요.", "학술지 논문은 찾지 못해요", "Aside는 쓰지 말아 주세요"):
            self.assertIn(told, words(entry))
        entry.show_usage(None)
        self.assertNotRegex(words(entry.usage), r"\d")  # 이 PC에 기록이 없으면 숫자를 지어내지 않는다.

    def test_all_wrong_fields_are_told_at_once(self):
        entry = self.app.screens["search"].entry
        press(entry, "조사 시작")
        for told in ("논문 제목을 적어 주세요.", "학술대회 이름을 적어 주세요.", "저자를 한 명 이상 적어 주세요."):
            self.assertIn(told, words(entry))
        self.typed(entry.paper, h.TITLE)  # 고친 칸의 오류만 사라진다.
        self.assertNotIn("논문 제목을 적어 주세요.", words(entry))
        self.assertIn("학술대회 이름을 적어 주세요.", words(entry))
        self.typed(entry.year, "26")
        press(entry, "조사 시작")
        self.assertIn("4자리로 적어 주세요.", words(entry))
        self.assertEqual(self.controller.jobs.recent(), [])

    def test_what_was_typed_is_read_back(self):
        entry = self.app.screens["search"].entry
        self.typed(entry.authors, "홍길동; 김예시\nAlex Sample")
        self.assertIn("3명으로 읽었어요.", words(entry))
        self.typed(entry.venue, h.VENUE)
        self.assertIn("연도는 이름에서 2026년으로 읽었어요.", words(entry))
        press(entry, "모두 지우기")
        self.assertEqual([field.get() for field in entry.fields.values()], [""] * 4)
        self.assertNotIn("모두 지우기", buttons(entry))

    def test_keys_do_not_press_what_is_hidden(self):
        # 시작한 뒤에도 치워 둔 '조사 시작'이 초점을 쥐고 있으면, 결과를 보다가 누른 Enter마다 조사가 또 걸린다.
        self.root.deiconify()  # 숨긴 창에서는 초점이 옮겨지지 않는다.
        self.fill()
        search, job = self.app.screens["search"], self.job("running", kind="search", state="running")
        start = search.entry.start_button
        start.focus_set()
        enter = mock.Mock(widget=start, char="\r", state=0)
        with mock.patch.object(self.controller, "submit_search", return_value=job) as asked:
            kit.press_by_key(enter)
            self.root.update()
            self.assertIs(search.view, search.running)
            self.assertFalse(str(self.root.focus_lastfor()).startswith(str(search.entry)))
            kit.press_by_key(enter)
            search.entry._start_by_key()  # Ctrl+Enter를 두 번 누른 것
            job.items[0].run_id, job.items[0].state, job.state = GOOD, "done", "done"
            self.until(lambda: search.view is search.result)
            self.assertIs(self.root.focus_lastfor(), search.result.rows)  # 바로 화살표로 항목을 옮길 수 있다.
            kit.press_by_key(enter)
            self.assertEqual(asked.call_count, 1)
        for name in ("<Return>", "<Key-space>"):
            self.assertIn("press_by_key", self.root.bind_class("TButton", name))

    def test_search_that_ends_at_once_tells_why(self):
        job = self.job("failed", kind="search", state="done")  # 설정이 틀리면 시작하자마자 끝난다.
        job.items[0].error = "추론 강도를 정하세요"
        self.begin(job)
        search = self.app.screens["search"]
        self.assertEqual((search.view, search.running, search.job_id), (search.entry, None, ""))
        self.assertIn("얼마나 꼼꼼히 찾을지 먼저 정해 주세요. 설정에서 하나를 골라 주세요.", words(search.entry))

    def test_broken_settings_file_says_what_to_do(self):
        for line in ("daemon_guard = False", "daemon_gaurd = false"):
            self.store.config_path.write_text(f'[aside]\n{line}\neffort = "low"\n', encoding="utf-8")
            entry = self.app.screens["search"].entry
            entry.fill({"title": h.TITLE, "venue": h.VENUE, "authors": h.AUTHORS})
            press(entry, "조사 시작")
            self.assertIn("설정 파일을 읽지 못했어요. pubfinder를 껐다가 다시 켜 주세요.", words(entry))

    def test_waiting_search_leaves_the_progress_of_the_running_one(self):
        self.app.show_progress("batch", "1/3편 · 5초")
        self.begin(self.job("queued", kind="search"))
        self.screen("history")
        self.assertIn("1/3편 · 5초", words(self.app.work))

    def test_letter_being_composed_stays_in_its_field(self):
        # 한글은 마지막 글자가 입력기에 남아 있다. 그대로 칸을 떠나면 그 글자가 빠지거나 다음 칸에 들어간다.
        field = self.app.screens["search"].entry.venue
        self.typed(field, "한국컴퓨터종합학술대")
        field.box.icursor("end")
        with mock.patch.object(kit, "take_composing", return_value="회"):
            field._left()
            self.assertEqual(field.get(), "한국컴퓨터종합학술대")  # 초점이 없던 칸에는 넣지 않는다.
            field.shell.state(["focus"])
            field._left()
        self.assertEqual(field.get(), "한국컴퓨터종합학술대회")
        self.assertFalse(field.shell.instate(["focus"]))
        field.set("")
        field.shell.state(["focus"])
        for letter, shown in (("ㅎ", ""), ("", "place")):  # 첫 글자를 조합하는 동안에는 보기를 감춘다.
            with mock.patch.object(kit, "composing", return_value=letter):
                field._ghost()
            self.assertEqual(field.ghost.winfo_manager(), shown)

    def test_letter_sent_with_ctrl_or_alt_stays(self):
        # 입력기는 조합하던 글자를 Ctrl이나 Alt와 함께 보낸다. Tk는 '류'를 Ctrl+X로, '화'를 Ctrl+T로 읽는다.
        field = self.app.screens["search"].entry.venue
        for sequence in ("<Control-Key>", "<Alt-Key>", "<<Paste>>", "<<Cut>>", "<<Undo>>"):
            self.assertIn("_with_ctrl", field.box.bind(sequence))
        self.typed(field, "분")
        field.box.icursor("end")
        for letter in "류화":
            self.assertEqual(field._with_ctrl(mock.Mock(char=letter)), "break")
        self.assertIsNone(field._with_ctrl(mock.Mock(char="\x16")))  # Ctrl+V는 그대로 붙여 넣는다.
        self.assertEqual(field.get(), "분류화")

    def test_click_in_the_same_field_keeps_the_letter(self):
        self.root.deiconify()
        field = self.app.screens["search"].entry.venue
        self.until(field.box.winfo_viewable)
        self.typed(field, "지어낸 논문 제")
        field.box.icursor("end")
        field.shell.state(["focus"])
        with mock.patch.object(kit, "take_composing", side_effect=["목", ""]):
            field.box.event_generate("<ButtonPress-1>", x=1, y=5)  # 앞쪽을 눌러도 치던 자리에 들어간다.
        self.assertEqual(field.get(), "지어낸 논문 제목")

    def test_letters_do_not_press_a_button(self):
        start = self.app.screens["search"].entry.start_button
        pressed = mock.Mock()
        start.configure(command=pressed)
        for letter in "유선술될":  # Tk가 스페이스로 읽는 글자
            kit.press_by_key(mock.Mock(widget=start, char=letter, state=0))
        kit.press_by_key(mock.Mock(widget=start, char=" ", state=kit.ALT))  # Alt+스페이스는 창 메뉴를 연다.
        pressed.assert_not_called()
        for letter in (" ", "\r", ""):
            kit.press_by_key(mock.Mock(widget=start, char=letter, state=0))
        self.assertEqual(pressed.call_count, 3)

    def test_ring_goes_away_when_the_mouse_takes_over(self):
        start = self.app.screens["search"].entry.start_button
        start.state(["focus", "user1"])  # 탭 키로 와 있다.
        start.event_generate("<ButtonPress-1>", x=3, y=3)
        self.assertFalse(start.instate(["user1"]))

    def test_second_press_does_not_clear_what_was_brought(self):
        entry = self.app.screens["search"].entry
        with mock.patch.object(kit, "SETTLE", 60):
            self.app.edit({"title": h.TITLE, "venue": h.VENUE, "year": 2026, "authors": h.AUTHORS})
            press(entry, "모두 지우기")
            self.assertEqual(entry.paper.get(), h.TITLE)
        press(entry, "모두 지우기")
        self.assertEqual(entry.paper.get(), "")

    @unittest.skipUnless(os.name == "nt", "Windows의 창 메시지를 쓴다")
    def test_press_that_waited_in_line_counts_from_when_it_was_made(self):
        # PC가 바쁘면 두 번 누른 둘째를 화면이 다 바뀐 뒤에야 받는다. 받은 때로 재면 새로 나온 단추가 눌린다.
        import ctypes

        start, got, done = self.app.screens["search"].entry.start_button, [], mock.Mock()
        command = kit.settled(done)
        for name in ("<Enter>", "<Motion>"):  # 누르는 것은 마우스의 상태까지 흉내 내야 해서, 같은 길로 오는 움직임으로 본다.
            start.bind(name, lambda _event: (got.append(1), command()))

        def touch(x: int, seconds: float) -> None:
            WM_MOUSEMOVE = 0x0200
            ctypes.windll.user32.PostMessageW(ctypes.c_void_p(start.winfo_id()), WM_MOUSEMOVE, 0, 5 << 16 | x)
            time.sleep(seconds)
            self.root.update()

        with mock.patch.object(kit, "SETTLE", 0.4):
            touch(5, 0.6)
            self.assertTrue(got)
            done.assert_not_called()
            touch(6, 0)
            done.assert_called()

    def test_any_part_of_a_field_takes_the_letters(self):
        self.root.deiconify()
        entry = self.app.screens["search"].entry
        self.until(entry.venue.shell.winfo_viewable)
        for part in (entry.venue.shell, entry.venue.ghost):
            entry.paper.box.focus_set()
            part.event_generate("<ButtonPress-1>")
            self.assertIs(self.root.focus_lastfor(), entry.venue.box)

    def test_closed_aside_is_told_before_starting(self):
        entry = self.app.screens["search"].entry
        self.controller.now = "closed"
        self.fill()
        press(entry, "조사 시작")
        self.assertIn("Aside를 켠 뒤에 다시 눌러 주세요.", words(entry))
        self.assertEqual(self.controller.jobs.recent(), [])  # 시작하지 않아 사용료가 들지 않는다.
        press(entry, "Aside 켜기")
        self.assertEqual(self.opened, [Path("Aside.lnk")])
        self.assertIn("Aside를 켜고 있어요", words(entry))
        self.assertNotIn("Aside 켜기", buttons(entry))
        self.assertTrue(self.app.open_aside())  # 켜는 중에 또 눌러도 다시 켜지 않는다.
        self.assertEqual(len(self.opened), 1)
        self.controller.now = "open"
        self.app.refresh_aside()
        self.assertIn("Aside는 쓰지 말아 주세요", words(entry))
        self.assertNotIn("Aside를 켠 뒤에 다시 눌러 주세요.", words(entry))

    def test_open_aside_is_not_started_again(self):
        self.assertFalse(self.app.open_aside())  # 켜져 있는데 또 켜면 창이 하나 더 열린다.
        self.assertEqual(self.opened, [])

    def test_missing_aside_tells_where_to_get_it(self):
        self.controller.now = "missing"
        self.app.refresh_aside()
        entry = self.app.screens["search"].entry
        with mock.patch("webbrowser.open") as opened:
            press(entry, "Aside 받으러 가기")
        opened.assert_called_once_with("https://aside.com")
        self.controller.now = "no_cli"  # 브라우저만 설치한 사람
        self.app.refresh_aside()
        self.assertIn("Aside의 Settings > Developers에서 설치해 주세요.", words(entry))
        with mock.patch("webbrowser.open") as opened:
            press(entry, "설치 방법 보기")
        opened.assert_called_once_with("https://docs.aside.com/help/developers")
        with mock.patch.object(settings_module.filedialog, "askopenfilename", return_value="C:/Tools/aside.exe"):
            press(entry, "설치한 위치 고르기")
        self.assertEqual(self.app.place_now, "settings")
        self.assertEqual(Path(self.store.load_config()[0]["executable"]), Path("C:/Tools/aside.exe"))
        settings = self.app.screens["settings"]  # 이름이 같은 브라우저를 고르면 저장하지 않는다.
        with mock.patch.object(settings_module.filedialog, "askopenfilename", return_value="C:/Program Files/Aside/Application/Aside.exe"):
            settings.browse()
        self.assertIn("이건 Aside 브라우저예요.", words(settings))
        self.assertEqual(Path(self.store.load_config()[0]["executable"]), Path("C:/Tools/aside.exe"))
        with mock.patch.object(settings_module.filedialog, "askopenfilename", return_value="C:/Tools/aside.exe"):
            settings.browse()
        self.assertNotIn("이건 Aside 브라우저예요.", words(settings))

    def test_progress_and_the_end(self):
        search, job = self.app.screens["search"], self.begin()
        self.assertIsInstance(search.view, Running)
        job.items[0].stage = "1차·2차 조사 중"
        search.running.poll()
        self.assertIn("두 조사가 서로 모르게 찾고 있어요.", words(search.running))
        self.assertNotIn("한 조사에서만 찾은 것 한 번 더 찾기", words(search.running))  # 할 때만 나온다.
        job.items[0].stage = "한쪽만 찾은 항목 2개 확인 조사 중"
        search.running.poll()
        self.assertIn("한 조사에서만 찾은 것 한 번 더 찾기", words(search.running))
        self.assertIn("한 조사에서만 찾은 2개를 다시 찾고 있어요.", words(search.running))
        job.items[0].stage = "두 조사 대조 중"
        search.running.poll()
        self.assertEqual(search.running.step, 3)
        job.items[0].run_id, job.items[0].state, job.state = GOOD, "done", "done"
        self.until(lambda: search.view is search.result)
        self.assertEqual((search.result.run_id, search.running, search.job_id), (GOOD, None, ""))
        self.assertEqual(self.app.toast.words, "")  # 보고 있던 화면에 결과가 나왔으니 따로 알리지 않는다.

    def test_pressing_twice_does_not_stop_what_just_began(self):
        job = self.begin()
        with mock.patch.object(kit, "SETTLE", 60):
            press(self.app.screens["search"].running, "멈추기")
            self.assertFalse(job.cancel.is_set())
        press(self.app.screens["search"].running, "멈추기")
        self.assertTrue(job.cancel.is_set())
        self.assertIn("조사를 멈추고 있어요", words(self.app.screens["search"].running))
        self.assertTrue(buttons(self.app.screens["search"].running)["멈추는 중"].instate(["disabled"]))

    def test_progress_is_seen_from_other_screens(self):
        job = self.begin()
        self.assertEqual(self.app.work.winfo_manager(), "")
        self.screen("history")
        self.assertEqual(self.app.work.winfo_manager(), "pack")
        self.assertIn("Aside는 쓰지 말아 주세요", words(self.app.work))
        # 도는 동안에는 다른 논문을 그 화면에 채우지 않는다.
        self.assertFalse(self.app.edit({"title": "다른 논문"}))
        job.items[0].run_id, job.items[0].state, job.state = LATE, "failed", "done"
        self.until(lambda: self.app.toast.words == "조사를 끝내지 못했어요")
        self.screen("settings")  # 알림이 사라진 뒤에도, 볼 때까지 탐색에 남는다.
        for told in ("조사를 끝내지 못했어요", "눌러서 결과 보기"):
            self.assertIn(told, words(self.app.work))
        self.assertNotIn("Aside는 쓰지 말아 주세요", words(self.app.work))
        press(self.app.main, "보기")
        self.assertEqual((self.app.place_now, self.app.work.winfo_manager()), ("search", ""))
        self.screen("history")
        self.assertEqual(self.app.work.winfo_manager(), "")

    def test_work_that_ends_without_a_result_returns_to_the_form(self):
        search, job = self.app.screens["search"], self.begin()
        job.items[0].error, job.items[0].state, job.state = "추론 강도를 정하세요", "failed", "done"
        self.until(lambda: search.view is search.entry)
        self.assertIn("얼마나 꼼꼼히 찾을지 먼저 정해 주세요", words(search.entry))
        self.assertEqual(search.entry.paper.get(), h.TITLE)  # 적은 내용은 그대로 있다.


class ResultTests(WindowCase):
    def line(self, view, name: str):
        return next(line for line in view.rows.rows if line.key == name)

    def detail(self, view, name: str) -> str:
        view.rows.select(name)
        self.root.update()
        return words(view.deck.side)

    def test_answer_comes_first_and_what_to_look_at_is_marked(self):
        view = self.result()
        self.assertEqual(view.deck.title.cget("text").strip(), "2026년 6월 10일에 발표했다고 나와요")
        heads = [line.name for line in view.rows.rows if not line.key]
        self.assertEqual([head.split("개", 1)[1] for head in heads], ["는 직접 봐 주세요", "는 답도 같고 근거도 있어요", "는 찾지 못했어요"])
        self.assertEqual(sum(int(head.split("개", 1)[0]) for head in heads), 13)
        # 원문에서 확인하지 못한 값은 주황색이고 까닭이 있다.
        place = self.line(view, "location")
        self.assertEqual((place.tone, place.remark), ("warn", "근거 문장을 페이지에서 확인하지 못했어요"))
        self.assertIn("페이지를 다시 열었지만 이 문장이 보이지 않았어요", self.detail(view, "location"))
        # 확인하지 못한 항목에도 한 조사가 찾은 값, 문장, 주소가 나온다.
        self.assertEqual(self.line(view, "presentation_time").value, "14:00-15:30")
        text = self.detail(view, "presentation_time")
        for told in ("한 조사에서만 찾았어요", "14:00-15:30", "페이지에 이 문장이 있어요", "찾지 못했어요. not found"):
            self.assertIn(told, text)
        self.assertEqual(view.addresses, [h.PROGRAM_URL])
        self.assertEqual(self.line(view, "title_ko").tone, "muted")
        self.detail(view, "title_ko")
        self.assertEqual((view.addresses, view.main.winfo_manager()), ([], ""))

    def test_checked_answer_says_why_it_can_be_trusted(self):
        text = self.detail(self.result(), "presentation_date")
        for told in ("2026년 6월 10일", "따로 두 번 찾은 답이 같아요", "근거 페이지에 이 문장이 있어요",
                     "“Session B2: Probing Methods, Wednesday 10 June 2026”"):
            self.assertIn(told, text)

    def test_different_title_is_shown_side_by_side(self):
        view = self.result(NEW, h.full_result(query=h.make_test_query(title="A Different Made-up Conference Paper for Offline Tests")))
        self.assertEqual(view.deck.title.cget("text").strip(), "찾은 제목이 입력과 달라요")
        self.assertEqual(view.field, "title_en")  # 가장 먼저 볼 것을 골라 둔다.
        self.assertEqual(self.line(view, "title_en").remark, "입력한 제목과 달라요")
        text = words(view.deck.side)
        for told in ("입력한 제목", "A Different Made-up Conference Paper for Offline Tests", "찾은 제목", h.TITLE, "저자 2명은 모두 같아요."):
            self.assertIn(told, text)

    def test_result_whose_file_is_gone(self):
        self.assertIn("결과 파일이 없어요", words(self.result(GONE)))

    def test_result_that_is_locked_for_a_moment_is_not_called_gone(self):
        with mock.patch.object(self.store, "load_result", side_effect=PermissionError(13, "막힘")):
            self.assertIn("결과를 읽지 못했어요", words(self.result(GOOD)))

    def test_error_while_drawing_does_not_leave_the_last_result(self):
        view = self.result()
        with mock.patch.object(result_module, "lines_of", side_effect=KeyError("input")), self.assertRaises(KeyError):
            view.show_run(GOOD)
        view.show_run(LATE)
        self.assertEqual([child for child in view.winfo_children() if isinstance(child, kit.Deck)], [view.deck])

    def test_second_press_does_not_land_on_the_new_result(self):
        # 지난 결과의 줄을 두 번 누르면 둘째는 새로 나온 결과의 줄에 떨어진다.
        with mock.patch.object(kit, "SETTLE", 60):
            view = self.result()
            first, last = view.field, mock.Mock(y=view.rows.tops[-2] + 5)
            view.rows._press(last)
            self.assertEqual(view.field, first)
        view.rows._press(last)
        self.assertNotEqual(view.field, first)

    def test_only_web_addresses_open(self):
        view = self.result()
        self.detail(view, "presentation_date")
        with mock.patch.object(result_module.webbrowser, "open") as opened:
            press(view.deck.side, "발표일 근거 열기")
        opened.assert_called_once_with(h.PROGRAM_URL)
        for url, cursor in ((h.PROGRAM_URL, "hand2"), ("file:///C:/a.exe", "")):
            self.assertEqual(str(kit.link(self.app.main, url).cget("cursor")), cursor)

    def test_each_answer_opens_its_own_page(self):
        # 두 조사의 답이 다르면 어느 쪽이 맞는지 보게 두 페이지를 모두 연다.
        first, second = h.observations(), h.observations()
        second["fields"]["organizer"] = h.claim("Another Society", "event", [h.ev(h.PROGRAM_URL, "Session B2: Probing Methods", "official_program")])
        view = self.result(NEW, h.full_result(first, second, reconcile=h.agree_all(disagree=("organizer",))))
        self.detail(view, "organizer")
        with mock.patch.object(result_module.webbrowser, "open") as opened:
            press(view.deck.side, "주관 근거 2곳 열기")
        self.assertEqual([call.args for call in opened.call_args_list], [(h.EVENT_URL,), (h.PROGRAM_URL,)])
        with mock.patch.object(self.app, "copy") as copied:
            press(view.deck.side, "주소 복사")  # 마지막 근거의 단추
        copied.assert_called_once_with(h.PROGRAM_URL)

    def test_date_is_copied_in_the_form_for_excel(self):
        view = self.result()
        self.detail(view, "presentation_date")
        with mock.patch.object(self.root, "clipboard_clear"), mock.patch.object(self.root, "clipboard_append") as put:
            press(view.deck.side, "값 복사")  # 시험하는 PC의 클립보드는 바꾸지 않는다.
        put.assert_called_once_with("2026-06-10")

    def test_copying_right_after_choosing_an_item(self):
        view = self.result()
        with mock.patch.object(kit, "SETTLE", 0.3), mock.patch.object(kit, "pressed_at", time.monotonic), \
                mock.patch.object(self.app, "copy") as copied:
            time.sleep(0.31)
            for name in ("값 복사", "문장 복사", "주소 복사"):  # 결과를 연 때부터 세고, 항목을 고를 때마다 다시 세지 않는다.
                view.rows.select("presentation_date")
                press(view.deck.side, name)
        self.assertEqual(copied.call_count, 3)

    def test_failed_result_says_why_and_what_to_do(self):
        text = words(self.result(LATE))
        for told in ("제한 시간이 지났어요", "이렇게 해 보세요", "자주 그러면 설정에서 제한 시간을 늘려 주세요.", "primary:incomplete", h.TITLE):
            self.assertIn(told, text)
        self.assertNotIn("사용료도 들지 않았어요", text)  # 세션을 시작한 조사에는 그렇게 말하지 않는다.
        # 멈춘 조사에 시간 초과 안내가 나오지 않는다.
        text = words(self.result(STOPPED))
        self.assertIn("조사를 멈췄어요", text)
        self.assertNotIn("이렇게 해 보세요", text)

    def test_result_that_never_began(self):
        self.controller.now = "closed"
        self.app.refresh_aside()
        view = self.result(NEW, failure_result(h.make_test_query(), reason=OFF, run={}))
        self.assertIn("사용료도 들지 않았어요", words(view))
        self.assertNotIn("다시 조사", buttons(view))  # 먼저 할 일이 큰 단추다.
        press(view, "Aside 켜기")
        self.assertEqual(self.opened, [Path("Aside.lnk")])
        self.assertIn("Aside를 켜고 있어요", words(view))
        self.assertTrue(view.main.instate(["disabled"]))
        self.controller.now = "open"
        self.app.refresh_aside()
        self.assertIn("Aside가 켜졌어요", words(view))
        self.assertTrue(buttons(view)["다시 조사"].instate(["!disabled"]))
        with mock.patch.object(self.controller, "submit_check", return_value=self.job(kind="check", state="running")) as asked:
            press(view, "점검하기")
        asked.assert_called_once_with(with_exec=False)  # 모델을 부르지 않는 점검이다.
        self.assertEqual(self.app.place_now, "settings")

    def test_paper_that_was_not_found(self):
        blank = h.observations()
        blank["fields"] = {name: h.unknown() for name in blank["fields"]}
        found = h.full_result(blank, blank, outcome="not_found")
        found["run"] = {"primary_outcome_reason": "프로그램에 이 제목이 없음",
                        "trail": [{"url": h.PROGRAM_URL, "purpose": "program", "result": "no_match"}] * 2
                        + [{"url": "javascript:alert(1)", "purpose": "program", "result": "no_match"}]}
        view = self.result(NEW, found)
        text = words(view)
        for told in ("이 논문을 찾지 못했어요", "발표하지 않았다는 뜻은 아니에요.", "찾아본 곳 1", "발표 일정표", "여기서는 찾지 못했어요",
                     "프로그램에 이 제목이 없음"):
            self.assertIn(told, text)
        self.assertEqual(text.count("고쳐서 다시 조사"), 1)  # 같은 단추를 두 곳에 두지 않는다.
        # 고치러 가면 무엇을 바꿔 볼지 칸 아래에 나온다.
        press(view.deck.side, "고쳐서 다시 조사")
        entry = self.app.screens["search"].entry
        self.assertEqual((entry.paper.get(), entry.authors.get()), (h.TITLE, "; ".join(h.AUTHORS)))
        self.assertIn("발표할 때 쓴 제목이나 영문 제목으로 바꿔 보세요.", words(entry))
        with mock.patch.object(kit, "SETTLE", 60), mock.patch.object(self.controller, "submit_search") as asked:
            press(entry, "조사 시작")  # 두 번 누른 둘째. 고치기 전의 내용으로 시작하지 않는다.
            press(entry, "모두 지우기")
        asked.assert_not_called()
        self.assertEqual(entry.paper.get(), h.TITLE)

    def test_searching_again_starts_at_once(self):
        view = self.result(LATE)
        with mock.patch.object(self.controller, "submit_search", return_value=self.job("running", kind="search", state="running")) as asked:
            press(view, "다시 조사")
        asked.assert_called_once_with(h.TITLE, h.VENUE, h.AUTHORS, "2026")
        self.assertIsInstance(self.app.screens["search"].view, Running)


class BatchTests(WindowCase):
    def test_list_is_shown_before_anything_starts(self):
        batch = self.screen("batch")
        for told in ("논문 제목", "저자1; 저자2", "'CSV UTF-8'", "한 번에 200편까지"):
            self.assertIn(told, words(batch.pick))
        path = self.csv(f"첫 논문,{h.VENUE},홍길동,2026\n,{h.VENUE},홍길동,2026\n둘째 논문,{h.VENUE},김예시,2026\n")
        with mock.patch.object(batch_module.filedialog, "askopenfilename", return_value=str(path)):
            press(batch.pick, "파일 고르기")
        self.assertIs(batch.view, batch.board)
        for told in ("2편을 조사할까요?", "논문.csv", "첫 논문", "둘째 논문", "1줄은 뺐어요", "3번째 줄: 논문 제목을 적어 주세요."):
            self.assertIn(told, words(batch.board))
        self.assertEqual(self.controller.jobs.recent(), [])
        self.assertEqual(self.app.screens["batch"].board.main.cget("text"), "2편 조사 시작")

    def test_many_wrong_lines_stay_short(self):
        batch = self.screen("batch")
        batch.load(self.csv(f"논문,{h.VENUE},홍길동,2026\n" + f",{h.VENUE},홍길동,2026\n" * 60))
        text = words(batch.board.card)
        self.assertIn("60줄은 뺐어요", text)
        self.assertEqual(text.count("번째 줄: "), batch_module.MAX_SHOWN)
        self.assertIn("그 밖에 56줄", text)

    def test_papers_over_the_limit_are_counted(self):
        batch = self.screen("batch")
        # 틀린 줄이 많아도 가장 많이 뺀 까닭이 가려지지 않는다.
        batch.load(self.csv(f",{h.VENUE},홍길동,2026\n" * 5 + f"논문,{h.VENUE},홍길동,2026\n" * 350))
        text = words(batch.board.card)
        for told in ("155줄은 뺐어요", "207번째 줄: 한 번에 200편까지만 돼요."):
            self.assertIn(told, text)
        board = batch.board
        with mock.patch.object(self.controller, "submit_batch", return_value=(self.job(*["done"] * 200, state="done"), [])):
            press(board, "200편 조사 시작")
        for told in ("파일에서 5줄은 빼고 조사했어요.", "파일에 150편이 더 있어요. 다른 파일로 나눠 조사해 주세요."):
            self.assertIn(told, words(board.card))

    def test_file_without_papers_says_why(self):
        batch = self.screen("batch")
        for content, told in (("제목만\nx\n", "첫 줄에 칸 이름이 없어요"), ("PK\x03\x04", "엑셀 파일은 바로 읽지 못해요"), ("", "파일이 비어 있어요.")):
            path = self.folder / "틀림.csv"
            path.write_text(content, encoding="utf-8")
            batch.load(path)
            self.assertIn(told, words(batch.pick))
        batch.load(self.folder / "없는 파일.csv")
        self.assertIn("파일을 열지 못했어요", words(batch.pick))
        self.assertNotIn("앞 목록으로 돌아가기", buttons(batch.pick))  # 돌아갈 목록이 아직 없다.
        batch.load(self.csv(f"논문,{h.VENUE},홍길동,2026\n"))
        batch.again()
        self.assertEqual(batch.pick.problem.winfo_manager(), "")  # 앞 파일의 까닭은 남지 않는다.
        press(batch.pick, "앞 목록으로 돌아가기")
        self.assertIs(batch.view, batch.board)

    def test_file_saved_by_korean_excel(self):
        batch = self.screen("batch")
        batch.load(self.csv(f"한글 논문,{h.VENUE},홍길동,2026\n", encoding="cp949"))
        self.assertIn("한글 논문", words(batch.board.list.master))
        self.assertIn("한글이 제대로 보이나요?", words(batch.board.card))

    def test_how_it_ended(self):
        text = words(self.board(self.job("done", "done", state="done")))
        self.assertIn("2편을 모두 조사했어요", text)
        self.assertNotIn("이어서 조사", text)
        text = words(self.board(self.job("done", "failed", state="done")))
        self.assertIn("2편 가운데 1편의 결과가 나왔어요", text)
        self.assertIn("남은 1편 이어서 조사", text)
        self.controller.now = "closed"
        self.app.refresh_aside()
        board = self.board_when_closed(self.job("done", "failed", "failed", "skipped", state="stopped", stopped=OFF))
        text = words(board)
        for told in ("Aside가 꺼져 있었어요", "그래서 4편 가운데 1편까지 하고 멈췄어요.", "Aside가 꺼져 있음", "조사 안 함", "Aside 켜기"):
            self.assertIn(told, text)
        self.assertNotIn("이어서 조사", text)  # 켜기 전에는 할 수 없는 일이다.
        self.controller.now = "open"
        self.app.refresh_aside()
        self.assertIn("Aside가 켜졌어요", words(board.card))
        self.assertIn("남은 3편 이어서 조사", buttons(board))
        self.assertIn("조사를 멈췄어요", words(self.board(self.job("done", "cancelled", state="cancelled"))))

    def board_when_closed(self, job):
        """조사하다가 Aside가 꺼진 목록."""
        self.controller.now = "open"
        board = self.board(job)
        self.controller.now = "closed"
        self.app.refresh_aside()
        return board

    def test_aside_that_does_not_answer_is_not_called_ready(self):
        board = self.board(self.job("done", "failed", "failed", state="stopped", stopped="aside_unavailable:aside_daemon_unresponsive"))
        self.assertIn("Aside가 응답하지 않아요", words(board))
        self.assertNotIn("Aside가 켜졌어요", words(board))

    def test_unknown_aside_is_not_called_ready(self):
        self.controller.now = "unknown"  # 설정 파일에 daemon_guard = false를 적어 두었다.
        self.app.refresh_aside()
        board = self.board(self.job("done", "failed", "failed", state="stopped", stopped=OFF))
        for view in (board, self.result(NEW, failure_result(h.make_test_query(), reason=OFF, run={})), self.screen("settings")):
            self.assertNotRegex(words(view), "Aside가 (켜졌|켜져 있)어요")
        self.assertIn("아직 점검하지 않았어요", words(self.app.screens["settings"]))

    def test_time_and_cost_of_failed_tries_are_counted(self):
        job = self.job("done", "failed", state="done")
        job.items[1].result = summary(self.results[LATE], LATE)
        board = self.board(job)
        self.assertIn("6분 40초 걸렸어요", words(board.card))
        self.assertIn("기록된 사용료는 0.80달러예요.", words(board.card))
        again = self.job("done", "done", state="done")
        with mock.patch.object(self.controller, "retry", return_value=True), mock.patch.object(self.controller, "job", return_value=again.view()):
            press(board, "남은 1편 이어서 조사")
        # 앞에서 끝내지 못한 시도에 든 것도 합친다.
        self.assertIn("10분 0초 걸렸어요", words(board.card))
        self.assertIn("기록된 사용료는 1.20달러예요.", words(board.card))

    def test_session_left_running_is_told_without_opening_the_paper(self):
        self.results[GOOD]["warnings"].append(LEFT_RUNNING)
        self.assertIn("Aside에 아직 도는 작업이 있을 수 있어요.", words(self.board(self.job("done", "done", state="done")).card))

    def test_finished_paper_opens_and_the_next_one_follows_the_filter(self):
        write_result(self.store, NEW, self.results[LATE])
        job = self.job("done", "done", "done", state="done")
        job.items[1].run_id, job.items[1].state, job.items[1].result = NEW, "failed", summary(self.results[LATE], NEW)
        job.items[2].run_id = STOPPED
        board, batch = self.board(job), self.app.screens["batch"]
        board.list.on_open("0")
        self.assertEqual((batch.view, batch.result.run_id), (batch.result, GOOD))
        batch.result._step(1)
        self.assertEqual((batch.result.run_id, board.list.key), (NEW, "1"))
        press(batch.result, "목록으로")
        self.assertIs(batch.view, board)
        # 확인된 것만 보고 있으면 앞뒤도 그 안에서 움직인다.
        board.kinds.choices["ok"].invoke()
        self.assertEqual([row.key for row in board.list.rows], ["0", "2"])
        board.list.on_open("0")
        batch.result._step(1)
        self.assertEqual(batch.result.run_id, STOPPED)

    def test_waiting_paper_does_not_open(self):
        board = self.board(self.job("running", "queued", state="running"))
        board.list.on_open("1")
        self.assertIs(self.app.screens["batch"].view, board)

    def test_list_follows_the_paper_being_searched(self):
        job = self.job(*["done"] * 3, "running", *["queued"] * 40, state="running")
        board = self.board(job)
        with mock.patch.object(board.list, "reveal") as shown, mock.patch.object(board.list, "seen", return_value=True) as seen:
            board.poll()
            shown.assert_not_called()  # 같은 줄은 다시 부르지 않는다.
            job.items[3].state, job.items[4].state = "done", "running"
            board.poll()
            shown.assert_called_once_with("4")
            seen.return_value = False  # 다른 줄을 보고 있으면 옮기지 않는다.
            job.items[4].state, job.items[5].state = "done", "running"
            board.poll()
            self.assertEqual(shown.call_count, 1)
        self.assertIn("6번째 논문을 찾고 있어요", words(board))
        self.assertIn("44편 가운데 5편을 마쳤어요.", words(board))

    def test_end_is_told_on_other_screens(self):
        job = self.job("running", state="running")
        self.board(job)
        self.screen("settings")
        job.items[0].state, job.items[0].error, job.state, job.stopped = "failed", OFF, "stopped", OFF
        self.until(lambda: self.app.toast.words)
        self.assertEqual(self.app.toast.words, "여러 편 조사가 중간에 멈췄어요")
        press(self.app.main, "보기")
        self.assertEqual(self.app.place_now, "batch")

    def test_papers_left_from_last_time_can_be_continued(self):
        rows = [{"title": f"논문 {number}", "venue": h.VENUE, "authors": h.AUTHORS, "year": "2026"} for number in range(3)]
        batch = self.screen("batch")
        self.assertNotIn("남은 논문", words(batch.pick))
        self.store.change_leftover(add=rows)  # 조사하다가 창을 닫았거나 PC가 꺼졌다.
        self.screen("batch")
        for told in ("지난번에 남은 논문이 3편 있어요", "논문 0 외 2편"):
            self.assertIn(told, words(batch.pick))
        press(batch.pick, "목록 보기")
        for told in ("3편을 조사할까요?", "지난번에 남은 논문", "논문 2"):
            self.assertIn(told, words(batch.board))
        batch.load(self.folder / "없는 파일.csv")
        for told in ("파일을 열지 못했어요", "지난번에 남은 논문이 3편 있어요"):
            self.assertIn(told, words(batch.pick))
        press(batch.pick, "지우기")
        self.assertEqual((self.app.toast.words, self.store.leftover()), ("목록을 지웠어요", []))
        self.assertNotIn("남은 논문", words(batch.pick))
        press(self.app.main, "되돌리기")
        self.assertEqual(self.store.leftover(), rows)
        self.assertIn("지난번에 남은 논문이 3편 있어요", words(batch.pick))

    def test_screen_has_everything_before_it_shows(self):
        # 보이고 나서 넣으면 바쁜 PC에서는 빈 화면이나 빈 카드가 먼저 나온다.
        self.store.change_leftover(add=[{"title": "논문", "venue": h.VENUE, "authors": h.AUTHORS, "year": "2026"}])
        show, seen = self.app.main.show, []
        with mock.patch.object(self.app.main, "show", side_effect=lambda view: (seen.append((view.view, view.pick.rest.winfo_manager())), show(view))):
            batch = self.screen("batch")
        self.assertEqual(seen, [(batch.pick, "pack")])

    def test_list_of_papers_left_from_last_time_leads_back_to_the_first_page(self):
        rows = [{"title": f"논문 {number}", "venue": h.VENUE, "authors": h.AUTHORS, "year": "2026"} for number in range(201)]
        self.store.change_leftover(add=rows)
        batch = self.screen("batch")
        press(batch.pick, "목록 보기")
        self.assertIn("지난번에 남은 논문 201편 가운데 앞의 200편", words(batch.board))
        self.assertNotIn("다른 파일로 나눠 주세요", words(batch.board))  # 파일을 고른 적이 없다.
        press(batch.board, "다른 목록 조사하기")
        press(batch.pick, "지우기")
        self.assertEqual(self.store.leftover(), [])
        press(self.app.main, "되돌리기")
        self.store.change_leftover(drop=rows)  # 카드가 보이는 사이에 한 편 조사로 찾았다.
        press(batch.pick, "목록 보기")
        self.assertNotIn("파일을 열지 못했어요", words(batch.pick))
        self.assertNotIn("남은 논문", words(batch.pick))

    def test_file_with_only_column_names(self):
        batch = self.screen("batch")
        batch.load(self.csv(""))
        self.assertIn("칸 이름 아래에 논문이 없어요.", words(batch.pick))

    def test_closed_aside_stops_before_queueing(self):
        batch = self.screen("batch")
        batch.load(self.csv(f"논문,{h.VENUE},홍길동,2026\n"))
        self.controller.now = "closed"
        press(batch.board, "1편 조사 시작")
        self.assertIn("아직 시작할 수 없어요", words(batch.board))
        self.assertEqual(self.controller.jobs.recent(), [])

    def test_files_are_saved_where_chosen(self):
        batch, target = self.screen("batch"), self.folder / "받은 예시.csv"
        with mock.patch.object(batch_module.filedialog, "asksaveasfilename", return_value=str(target)):
            press(batch.pick, "예시 파일 받기")
            self.assertEqual(batch_module.parse_batch_csv(batch_module.read_csv_file(target)[0])[1], [])
            press(self.board(self.job("done", "failed", "skipped", state="stopped", stopped=OFF)), "남은 논문만 파일로 저장")
        self.assertEqual([row["title"] for row in batch_module.parse_batch_csv(batch_module.read_csv_file(target)[0])[0]], ["논문 1", "논문 2"])
        self.assertEqual(self.app.toast.words, "남은 논문을 저장했어요")


class HistoryTests(WindowCase):
    def open_list(self):
        history = self.screen("history")
        self.until(lambda: len(history.list.data) == 3)
        return history.list

    def keys(self, listing) -> list[str]:
        return [line.key for line in listing.rows_.rows if line.key]

    def test_list_is_read_in_the_background_newest_first(self):
        listing = self.open_list()
        self.assertEqual(self.keys(listing), [STOPPED, LATE, GOOD])
        self.assertEqual([line.state for line in listing.rows_.rows if line.key], ["멈춤", "시간이 넘음", "확인됨"])
        self.assertEqual([look_text(line.look) for line in listing.rows_.rows if line.key], ["", "", "볼 항목 2개"])
        write_result(self.store, NEW, self.results[GOOD])
        listing.load()
        self.until(lambda: len(listing.data) == 4)
        self.assertEqual(self.keys(listing)[0], NEW)

    def test_finding_and_filtering(self):
        listing = self.open_list()
        self.assertEqual([str(choice.cget("text")) for choice in listing.kinds.choices.values()],
                         ["모두 3", "확인됨 1", "확인 필요 0", "찾지 못함 0", "끝내지 못함 2"])
        listing.kinds.choices["ok"].invoke()
        self.assertEqual(self.keys(listing), [GOOD])
        with mock.patch.object(self.app, "export") as saved:
            press(listing, "보이는 1편 저장")  # 걸러 보고 있으면 보이는 것만 저장하고, 단추에도 그렇게 적는다.
        saved.assert_called_once_with([GOOD], "pubfinder-results")
        self.typed(listing.query, "없는 낱말")
        self.assertEqual(self.keys(listing), [])
        self.assertTrue(buttons(listing)["보이는 0편 저장"].instate(["disabled"]))
        self.assertIn("맞는 결과가 없어요", words(listing))
        press(listing, "모두 보기")
        self.assertEqual(len(self.keys(listing)), 3)
        self.typed(listing.query, "made-up 1월")
        self.assertEqual(len(self.keys(listing)), 3)

    def test_finding_starts_from_the_top(self):
        listing = self.open_list()
        with mock.patch.object(listing.rows_, "yview", return_value=(0.0, 1.0)) as moved:
            listing.kinds.choices["bad"].invoke()
            self.assertIn(mock.call("moveto", 0), moved.call_args_list)
            moved.reset_mock()
            write_result(self.store, NEW, self.results[LATE])
            listing.load()  # 뒤에서 다시 읽을 때는 보던 자리에 둔다.
            self.until(lambda: len(listing.data) == 4)
            self.assertNotIn(mock.call("moveto", 0), moved.call_args_list)

    def test_finding_with_the_letter_being_composed(self):
        listing = self.open_list()
        self.typed(listing.query, "1")
        listing.query.shell.state(["focus"])
        for letter, sought in (("월", "1월"), ("괄", "1월")):  # 맞는 것이 없으면 덜 된 글자일 수 있어 그대로 둔다.
            with mock.patch.object(history_module, "composing", return_value=letter):
                listing._seek()
            self.assertEqual((len(self.keys(listing)), listing.sought), (3, sought), letter)
        write_result(self.store, NEW, self.results[GOOD])
        with mock.patch.object(listing.rows_, "yview", return_value=(0.0, 1.0)) as moved:
            listing.load()  # 치는 사이에 다른 조사가 끝났다. 찾던 말도 보던 자리도 그대로다.
            self.until(lambda: len(listing.data) == 4)
        self.assertEqual(listing.sought, "1월")
        self.assertNotIn(mock.call("moveto", 0), moved.call_args_list)

    def test_show_all_stays_while_the_last_letter_lands(self):
        listing = self.open_list()
        self.typed(listing.query, "없는 낱")
        show_all = buttons(listing)["모두 보기"]
        self.typed(listing.query, "없는 낱말")
        self.assertIs(buttons(listing)["모두 보기"], show_all)  # 누르는 사이에 없어지면 눌리지 않는다.

    def test_second_press_does_nothing_more(self):
        listing, history = self.open_list(), self.app.screens["history"]
        with mock.patch.object(kit, "SETTLE", 60), mock.patch.object(self.app, "copy") as copied:
            listing.pick()
            press(listing, "모두 고르기")
            self.assertEqual(listing.picked, set())
            listing.unpick()
            listing.open(LATE)
            press(history.result, "고쳐서 다시 조사")
            self.assertEqual(self.app.place_now, "history")
            listing.open(GOOD)
            history.result.rows.select("presentation_date")
            press(history.result, "값 복사")
            copied.assert_not_called()
        listing.pick()
        both = buttons(listing)["모두 고르기"]
        listing.open(GOOD)
        self.assertIs(buttons(listing)["모두 고르기"], both)  # 줄을 고를 때마다 새로 만들면 바로 눌리지 않는다.

    def test_first_visit_gives_the_list_the_keys(self):
        self.root.deiconify()  # 숨긴 창은 초점을 받지 못한다.
        self.screen("search")
        self.assertIs(self.screen("history").list.rows_, self.root.focus_lastfor())

    def test_saving_only_the_picked_ones(self):
        listing = self.open_list()
        press(listing, "골라서 저장")
        self.assertTrue(buttons(listing)["0편 저장"].instate(["disabled"]))
        listing.open(GOOD)
        listing.open(LATE)
        listing.open(LATE)  # 다시 누르면 뺀다.
        target = self.folder / "고른 것.xlsx"
        with mock.patch.object(window.filedialog, "asksaveasfilename", return_value=str(target)) as asked:
            press(listing, "1편 저장")
        self.assertEqual(asked.call_args.kwargs["initialfile"], "pubfinder-selected.xlsx")
        self.until(lambda: "저장했어요" in self.app.toast.words)
        self.assertEqual(self.app.toast.words, "1편을 저장했어요.")
        self.assertIn("골라서 저장", buttons(listing))  # 저장하면 고르기가 끝난다.

    def test_picked_ones_stay_while_finding_others(self):
        listing = self.open_list()
        press(listing, "골라서 저장")
        listing.kinds.choices["ok"].invoke()
        press(listing, "모두 고르기")
        listing.kinds.choices["bad"].invoke()
        listing.open(STOPPED)
        with mock.patch.object(self.app, "export") as saved:
            press(listing, "2편 저장")
        self.assertEqual(saved.call_args.args[0], [STOPPED, GOOD])

    def test_opening_and_coming_back(self):
        listing, history = self.open_list(), self.app.screens["history"]
        listing.rows_.select(LATE)
        listing.open(LATE)
        self.assertEqual((history.view, history.result.run_id), (history.result, LATE))
        history.result._step(1)
        self.assertEqual((history.result.run_id, listing.rows_.key), (GOOD, GOOD))
        self.app._leave()
        self.assertIs(history.view, listing)

    def test_step_button_can_be_pressed_again_by_key(self):
        self.root.deiconify()
        listing, history = self.open_list(), self.app.screens["history"]
        listing.rows_.select(STOPPED)
        listing.open(STOPPED)
        history.result._step(1)
        self.assertEqual(history.result.run_id, LATE)
        self.assertIs(self.root.focus_lastfor(), history.result.steps[1])
        history.result._step(1)  # 마지막 결과에서는 그 단추를 누를 수 없다. 항목을 옮길 수 있게 목록이 받는다.
        self.assertIs(self.root.focus_lastfor(), history.result.rows)


class SettingsTests(WindowCase):
    def test_effort_is_shown_in_korean_and_saved_as_is(self):
        settings = self.screen("settings")
        self.assertEqual((settings.effort.get(), [str(one.cget("text")) for one in settings.efforts.choices.values()]),
                         ("medium", ["낮음", "보통", "높음"]))
        settings.efforts.choices["high"].invoke()
        self.assertEqual(self.store.load_config()[0]["effort"], "high")
        self.assertNotRegex(words(settings), "권장|추천")

    def test_time_is_in_minutes(self):
        settings = self.screen("settings")
        self.assertEqual(settings.time.get(), "20")
        for typed, told in (("0", True), ("가", True), ("61", True), ("30", False)):  # 한 편에 쓰는 시간은 모두 합쳐 60분까지다.
            settings.time.set(typed)
            settings._save_time()
            self.assertEqual("숫자로 적어 주세요" in settings.time_words.cget("text"), told, typed)
        self.assertEqual(self.store.load_config()[0]["research_timeout"], 1800)

    def test_time_written_in_seconds_is_left_alone(self):
        self.store.save_settings({"research_timeout": 5000})  # 0.3의 설정 화면은 초로 받았다.
        settings = self.screen("settings")
        settings._save_time()
        self.assertFalse(settings.time.shell.instate(["invalid"]))
        self.assertEqual(self.store.load_config()[0]["research_timeout"], 5000)

    def test_models(self):
        settings = self.screen("settings")
        self.assertEqual((settings.main_model.choice.get(), settings.main_model.own.get()), ("own", "m/m"))  # 목록에 없는 이름
        settings.main_model.own.set("")
        settings.main_model.commit()
        self.assertEqual(self.store.settings().model, "m/m")  # 비우면 앞에서 고른 것을 그대로 쓴다.
        settings.other_model.options.choices["own"].invoke()
        settings.other_model.commit()
        self.assertEqual(self.store.settings().fallback_model, "anthropic/claude-sonnet-5-6")  # 이름을 적기 전에는 바꾸지 않는다.
        settings.main_model.options.choices["claude-code/claude-sonnet-5-6"].invoke()
        settings.other_model.options.choices["none"].invoke()
        saved = self.store.load_config()[0]
        self.assertEqual((saved["model"], saved["fallback_model"]), ("claude-code/claude-sonnet-5-6", ""))
        settings.other_model.options.choices["own"].invoke()  # '쓰지 않기'에서 바꾸고 이름을 적지 않았다.
        settings.other_model.commit()
        self.assertIn("모델 이름을 적어 주세요.", words(settings))

    def test_what_was_typed_is_saved_on_leaving(self):
        settings = self.screen("settings")
        settings.place.set('"C:\\Tools\\aside.exe"')
        self.screen("search")
        self.assertEqual(self.store.load_config()[0]["executable"], "C:\\Tools\\aside.exe")

    def test_name_that_could_not_be_saved_is_told_on_the_next_screen(self):
        settings = self.screen("settings")
        settings.main_model.own.set("openai/gpt-5.5")
        with mock.patch.object(self.store, "save_settings", side_effect=PermissionError(13, "막힘")):
            self.screen("search")
        self.assertIn("저장하지 못했어요.", self.app.toast.words)
        self.screen("settings")
        self.assertIn("저장하지 못했어요.", words(settings))
        settings.save({"research_timeout": 600})  # 다른 것을 저장했다고 알림이 사라지지는 않는다.
        self.assertIn("저장하지 못했어요.", self.app.toast.words)
        settings.main_model.commit()
        self.assertNotIn("저장하지 못했어요.", words(settings) + self.app.toast.words)
        self.assertEqual(self.store.settings().model, "openai/gpt-5.5")

    def test_check_is_shown_even_if_it_could_not_be_written(self):
        settings = self.screen("settings")
        with mock.patch.object(Path, "write_text", side_effect=OSError(28, "가득 참")):
            self.store.save_report({"ok": True, "checked_at": "2027-01-01T21:10:05", "checks": [{"name": "settings", "ok": True}]})
        settings.show_check()
        self.assertIn("1월 1일 21:10에 점검했어요.", words(settings))

    def test_check_says_what_to_do(self):
        settings, job = self.screen("settings"), self.job(kind="check", state="running")
        with mock.patch.object(self.controller, "submit_check", return_value=job):
            press(settings, "점검하기")
        self.assertIn("점검하고 있어요", words(settings))
        self.store.save_report({"ok": False, "checked_at": "2027-01-01T21:10:05", "checks": [
            {"name": "settings", "ok": True}, {"name": "preflight", "ok": False, "detail": {"status": "unavailable", "reason": "aside_account_not_signed_in"}},
            {"name": "version", "ok": False}]})
        job.state = "done"
        self.until(lambda: "봐 주실 것이 있어요" in words(settings))
        for told in ("1월 1일 21:10에 점검했어요.", "모델과 꼼꼼한 정도를 정했어요", "Aside에 로그인해 주세요", "aside login",
                     "오류 코드  preflight:aside_account_not_signed_in\n"):
            self.assertIn(told, words(settings) + "\n")
        self.assertNotIn("Aside의 버전", words(settings))  # Aside가 준비되지 않아 못 읽은 것이라 따로 적지 않는다.
        self.assertFalse(settings.check_button.instate(["disabled"]))

    def test_check_tells_when_the_other_model_answered(self):
        settings = self.screen("settings")
        checks = [{"name": "exec_session_id", "ok": True}, {"name": "model_fallback", "ok": True, "detail": {"reason": "잔액 부족"}}]
        self.store.save_report({"ok": True, "checked_at": "2027-01-01T21:10:05", "checks": checks})
        settings.show_check()
        for told in ("조사할 수 있지만 봐 주실 것이 있어요", "AI 모델이 답해요", "대신 쓸 모델이 답했어요", "그동안은 대신 쓸 모델의 사용료가 들어요."):
            self.assertIn(told, words(settings))
        # 모르는 문제는 오류 코드와 공급자가 보낸 말로 물어볼 수 있다.
        failed = {"name": "exec_session_id", "ok": False, "detail": {"kind": "model_error", "reason": "모델 오류: overloaded", "error_type": "x"}}
        self.store.save_report({"ok": False, "checked_at": "2027-01-01T21:10:05", "checks": [failed]})
        settings.show_check()
        for told in ("잠시 뒤에 다시 시도해 주세요.", "오류 코드  exec_session_id:model_error:x", "공급자가 보낸 말  overloaded"):
            self.assertIn(told, words(settings))
        self.controller.now = "closed"  # 지금 조사할 수 없으면 지난 점검보다 그것을 먼저 알린다.
        self.app.refresh_aside()
        self.assertIn("Aside가 꺼져 있어요", words(settings))
        self.assertNotIn("overloaded", words(settings))

    def test_failure_to_save_is_told_and_undone(self):
        settings, before = self.screen("settings"), self.store.load_config()
        switches = [part for part in parts(settings) if part.winfo_class() == "TCheckbutton"]
        for error, told in ((PermissionError(13, "막힘"), "잠시 뒤에 다시 해 주세요."), (OSError(28, "가득 참"), "디스크에 남은 공간이 없어요.")):
            with mock.patch.object(self.store, "save_settings", side_effect=error):
                for choice in (settings.efforts.choices["low"], switches[0], settings.main_model.options.choices["anthropic/claude-sonnet-5-6"]):
                    self.app.toast.hide()
                    choice.invoke()
                    self.assertIn("저장하지 못했어요. ", self.app.toast.words)
                    self.assertIn(told, self.app.toast.words)
            # 저장하지 못한 것이 골라진 것처럼 보이지 않는다.
            self.assertEqual((settings.effort.get(), settings.again.get(), settings.main_model.choice.get()), ("medium", True, "own"))
        self.assertEqual(self.store.load_config(), before)


class AppTests(WindowCase):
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
        path = self.folder / "모두.xlsx"
        self.app.export_to([GOOD, LATE, GONE], str(path))
        self.until(lambda: "저장했어요" in self.app.toast.words)
        self.assertEqual(self.app.toast.words, "2편을 저장했어요. 읽지 못한 1편은 뺐어요.")
        press(self.app.main, "열기")
        self.assertEqual(self.opened, [path])
        with mock.patch.object(self.controller, "export", side_effect=PermissionError(13, "막힘")):
            self.app.export_to([GOOD], str(path))
            self.until(self.asks)
        self.assertIn("다른 프로그램(엑셀 등)에서 열려 있으면 닫고", words(self.asks()[0]))
        for error, told in (("이 폴더에는 저장할 수 없습니다", "다른 폴더를 골라 주세요."), ("저장할 결과를 읽지 못했습니다", "지웠거나 다른 곳으로 옮긴 것")):
            self.assertIn(told, save_problem(PermissionError(error)))
        for problem, told in ((OSError(28, "가득 참"), "디스크에 남은 공간이 없어요."), (FileNotFoundError(2, "없음"), "저장할 폴더가 없어요."),
                              (PermissionError(13, "막힘"), "다른 폴더에 저장해 주세요.")):
            self.assertIn(told, save_problem(problem))

    @unittest.skipUnless(os.name == "nt", "글꼴은 Windows에서만 함께 싣는다")
    def test_own_font_is_used(self):
        self.assertEqual(self.app.look.fonts["body"].actual("family"), "Pretendard Medium")

    def test_buttons_stay_in_sight_on_a_low_screen(self):
        # 배율 125%인 1366×768 화면쯤. 내용은 스크롤되고 오른쪽의 단추와 오류 글은 남는다.
        self.root.minsize(1, 1)
        self.root.geometry("900x440")
        self.root.deiconify()
        search = self.app.screens["search"]
        self.until(lambda: search.entry.side.winfo_height() < 440 and search.entry.start_button.winfo_ismapped())
        self.controller.now = "closed"
        self.app.refresh_aside()
        search.entry.fill({"title": h.TITLE, "venue": h.VENUE, "year": "2026", "authors": h.AUTHORS})
        press(search.entry, "조사 시작")
        self.root.update()
        self.assertTrue(search.entry.message.cget("text"))
        for widget in (search.entry.start_button, search.entry.message):
            self.assertTrue(inside(widget, search.entry), widget)
        self.controller.now = "open"
        with mock.patch.object(self.controller, "submit_search", return_value=self.job("running", kind="search", state="running")):
            press(search.entry, "조사 시작")
        self.until(lambda: inside(search.running.stop_button, search.running))
        batch = self.screen("batch")
        batch.load(self.csv("".join(f"논문 {number},{h.VENUE},홍길동,2026\n" for number in range(30))))
        self.until(lambda: inside(batch.board.main, batch.board))

    def test_list_scrolls_to_the_row_and_draws_only_what_is_seen(self):
        self.root.deiconify()
        batch = self.screen("batch")
        batch.load(self.csv("".join(f"논문 {number},{h.VENUE},홍길동,2026\n" for number in range(200))))
        rows = batch.board.list
        self.until(lambda: rows.winfo_height() > 200 and rows._drawn)
        self.assertLess(len(rows._drawn), 20)
        self.assertFalse(rows.seen("150"))
        rows.reveal("150")
        self.assertTrue(rows.seen("150"))
        self.assertIn(150, rows._drawn)
        self.assertNotIn(0, rows._drawn)

    def test_keyboard(self):
        entry = self.app.screens["search"].entry
        # 글 상자에서도 탭 키로 앞뒤 칸에 가고, Enter로 다음 칸에 간다.
        for box in (entry.paper.box, entry.authors.box):
            self.assertTrue(all(box.bind(key) for key in ("<Tab>", "<Shift-Tab>")))
        for name in ("TButton", "TRadiobutton", "TCheckbutton"):
            self.assertTrue(self.root.bind_class(name, "<Return>"))
        self.root.deiconify()  # 보이지 않는 칸은 탭 키가 건너뛴다.
        self.until(entry.authors.box.winfo_viewable)
        order, box = [], entry.paper.box
        for _ in range(3):
            box = box.tk_focusNext()
            order.append(box)
        self.assertEqual(order, [entry.venue.box, entry.year.box, entry.authors.box])
        # 표에서는 화살표로 움직이고, 묶음의 제목은 건너뛴다.
        view = self.result()
        keys = [line.key for line in view.rows.rows if line.key]
        view.rows._move(-10**6)
        self.assertEqual(view.field, keys[0])
        view.rows._move(1)
        self.assertEqual(view.field, keys[1])
        view.rows._move(10**6)
        self.assertEqual(view.field, keys[-1])

    def test_screens_turn_and_the_shortcut_goes_back(self):
        self.app._turn(1)
        self.assertEqual(self.app.place_now, "batch")
        self.app._turn(-1)
        self.app._turn(-1)
        self.assertEqual(self.app.place_now, "settings")
        self.result()
        self.app._leave()
        self.assertIs(self.app.screens["search"].view, self.app.screens["search"].entry)

    def test_unexpected_error_opens_one_notice(self):
        for _ in range(3):  # 1초마다 되풀이되는 일에서 난 오류
            self.app.crashed(ValueError, ValueError("뜻밖"))
        self.assertEqual(len(self.asks()), 1)
        self.assertIn("ValueError: 뜻밖", words(self.asks()[0]))

    def test_closing_while_work_begins(self):
        real = threading.Thread.start

        def start(thread: threading.Thread) -> None:
            self.app._shutdown()  # 뒤에서 하는 일을 막 시작하는 순간에 창을 닫는다.
            real(thread)

        with mock.patch.object(threading.Thread, "start", start):
            self.app.background(lambda: None, lambda _value, _error: None)
        self.assertTrue(self.app._closed.is_set())

    def test_closing_can_be_called_off(self):
        job = self.job("running", state="running")
        self.app.close()
        self.assertIn("조사를 멈추고 끝낼까요?", words(self.asks()[0]))
        self.asks()[0].refuse()
        self.assertFalse(self.app.closing)
        self.assertFalse(job.cancel.is_set())
        self.app.close()
        self.asks()[0].accept()
        self.assertTrue(self.app.closing)
        self.until(job.cancel.is_set)

    def test_closing_tells_what_will_be_lost(self):
        for kinds, title, told in (({"batch", "check"}, "조사를 멈추고 끝낼까요?", "남은 논문은 다음에 '여러 편 조사'에서 이어서 할 수 있어요."),
                                   ({"batch", "search"}, "조사를 멈추고 끝낼까요?", "'한 편 조사'로 찾던 논문은 결과가 남지 않아요."),
                                   ({"search"}, "조사를 멈추고 끝낼까요?", "지금 찾고 있는 논문은 결과가 남지 않아요."),
                                   ({"check"}, "점검을 멈추고 끝낼까요?", "계속 점검하기")):
            with mock.patch.object(self.controller, "unfinished", return_value=kinds):
                self.app.close()
            self.assertIn(title, words(self.asks()[0]))
            self.assertIn(told, words(self.asks()[0]))
            self.asks()[0].refuse()
        self.assertFalse(self.app.closing)

    def test_closing_twice_asks_once(self):
        self.job("running", state="running")
        self.app.close()
        with mock.patch.object(self.root, "state", return_value="iconic"), mock.patch.object(self.root, "deiconify") as unfolded:
            self.app.close()  # 최소화한 창을 작업 표시줄에서 닫으면 물음이 함께 숨는다. 그래서 편다.
        unfolded.assert_called_once_with()
        self.assertEqual(len(self.asks()), 1)

    def test_question_opens_on_the_screen_of_the_window(self):
        # 왼쪽에 둔 모니터의 자리는 음수이고, 최소화한 창의 자리는 -32000이다.
        for state, left, top, told in (("normal", -1200, 40, r"\+-\d+\+\d+"), ("iconic", -32000, -32000, r"\+0\+0")):
            seen = {"state": state, "winfo_vrootx": -1280, "winfo_vrooty": 0, "winfo_rootx": left, "winfo_rooty": top}
            with mock.patch.multiple(self.root, **{name: mock.Mock(return_value=value) for name, value in seen.items()}), \
                    mock.patch.object(kit.Ask, "geometry") as placed:
                kit.Ask(self.root, "물음").refuse()
            self.assertRegex(placed.call_args.args[0], rf"^\d+x\d+{told}$")

    def test_question_stays_inside_the_screen(self):
        seen = {"winfo_vrootx": 0, "winfo_vrooty": 0, "winfo_vrootwidth": 1920, "winfo_vrootheight": 1080, "winfo_rootx": 1700, "winfo_rooty": 1000}
        with mock.patch.multiple(self.root, **{name: mock.Mock(return_value=value) for name, value in seen.items()}), \
                mock.patch.object(kit.Ask, "geometry") as placed:
            kit.Ask(self.root, "물음").refuse()
        size, left, top = placed.call_args.args[0].split("+")
        width, height = map(int, size.split("x"))
        self.assertLess(int(left) + width, 1920)
        self.assertLess(int(top) + height, 1080)

    def test_folded_window_can_be_opened_while_it_asks(self):
        # 최소화한 창의 물음이 입력을 잡으면, 작업 표시줄에서 창을 펴거나 닫을 수 없다.
        self.root.deiconify()
        self.root.update()
        self.app.alert("첫 알림", "글")
        self.app.alert("둘째 알림", "글")
        self.until(lambda: self.root.grab_current() is self.asks()[-1])
        self.root.iconify()
        self.until(lambda: self.root.grab_current() is None)
        self.root.deiconify()
        self.until(lambda: self.root.grab_current() is self.asks()[-1])  # 둘이면 위에 보이는 나중 것이 먼저다.

    def test_failure_to_save_is_told_before_the_window_closes(self):
        release = threading.Event()

        def refuse(_run_ids: list[str], _name: str) -> int:
            release.wait(10)  # 엑셀이 파일을 잡고 있으면 2초쯤 다시 해 본다. 그사이에 창을 닫았다.
            raise PermissionError(13, "막힘")

        with mock.patch.object(self.controller, "export", refuse), mock.patch.object(self.root, "destroy") as closed:
            self.app.export_to([GOOD], str(self.folder / "결과.xlsx"))
            self.app.closing = True
            release.set()
            self.app._shutdown()
            time.sleep(0.1)
            self.root.update()  # 저장 쪽의 답이 닫는 쪽보다 먼저 온다.
            self.app._wait_closed()
            self.assertIn("결과를 저장하지 못했어요", words(self.asks()[0]))
            closed.assert_not_called()
            self.asks()[0].accept()
            closed.assert_called_once_with()

    def test_session_left_running_is_told_before_the_window_closes(self):
        self.app._closed.set()
        with mock.patch.object(self.root, "destroy") as closed:
            with mock.patch.object(self.controller, "left_running", return_value=True):
                self.app._wait_closed()
            self.assertIn("Aside에 아직 도는 작업이 있을 수 있어요.", words(self.asks()[0]))
            closed.assert_not_called()
            self.asks()[0].accept()
            closed.assert_called_once_with()

    def test_settings_locked_for_a_moment_do_not_stop_the_window(self):
        with mock.patch.object(self.controller, "aside", side_effect=PermissionError(13, "막힘")):
            self.app.refresh_aside()
        self.assertEqual(self.app.aside, "open")

    def test_page_does_not_move_under_the_mouse(self):
        # 누르는 사이에 쪽이 움직이면 누르던 단추가 달아나 눌리지 않는다.
        made = self.screen("settings").check_button
        with mock.patch.object(kit.Page, "see") as moved, mock.patch.object(self.root, "focus_get", return_value=made), \
                mock.patch.object(self.root, "winfo_containing", return_value=made):
            for by_key, times in ((False, 0), (True, 1)):
                self.app.look.by_key = by_key
                made.event_generate("<FocusIn>")
                self.root.update()
                self.assertEqual(moved.call_count, times)

    def test_no_button_is_cut_or_empty(self):
        """모든 화면의 단추에 이름이나 그림이 있다."""
        for name in ("search", "batch", "history", "settings"):
            for part in parts(self.screen(name)):
                if part.winfo_class() in {"TButton", "TRadiobutton"}:
                    self.assertTrue(str(part.cget("text")).strip() or part.cget("image"), part)


class ScaleTests(unittest.TestCase):
    def test_sizes_follow_display_scaling(self):
        # 150% 배율에서 글과 단추가 잘렸던 적이 있다(0.2.0). 모든 크기에 화면 배율을 곱한다.
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"창을 띄울 수 없습니다: {exc}")
        self.addCleanup(h.close_window, root)
        root.withdraw()
        before = root.tk.call("tk", "scaling")  # 창을 닫아도 남는 값이라 되돌려 놓는다. 뒤의 창 점검까지 바뀐다.
        try:
            root.tk.call("tk", "scaling", 1.5 * 96 / 72)
            look = root.look = Look(root)
            self.assertEqual((look.px(100), look.fonts["body"].cget("size")), (150, -22))
            self.assertEqual(look.icon("search", size=20).width(), 30)
        finally:
            root.tk.call("tk", "scaling", before)


if __name__ == "__main__":
    unittest.main()
