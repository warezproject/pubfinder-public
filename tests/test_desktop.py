"""창이 부르는 동작의 시험. 가짜 Aside CLI를 실제 하위 프로세스로 불러 조사부터 저장까지 본다. 화면은 `test_window.py`에서 본다."""

import gc
import os
import tempfile
import threading
import time
import unittest
import uuid
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

from pubfinder import app as app_module
from pubfinder.app import single_instance
from pubfinder.aside import client as aside_client
from pubfinder.aside.settings import SettingsError
from pubfinder.cli import build_parser, settings_from
from pubfinder.desktop import kit
from pubfinder.desktop.batch import read_csv_file
from pubfinder.desktop.controller import BatchError, Controller, split_authors
from pubfinder.desktop.export import csv_rows
from pubfinder.desktop.jobs import JobManager
from pubfinder.desktop.storage import DEFAULT_FALLBACK_MODEL, DEFAULT_MODEL, Store, parse_batch_csv
from pubfinder.desktop.words import problem_of, run_time
from pubfinder.query import QueryError
from tests import helpers as h
from tests.fakes import scenes
from tests.test_check_and_config import check_scene

FAKE_KEYS = ("launcher", "executable", "home", "launch_interval", "research_timeout", "reconcile_timeout",
             "capture_timeout", "stop_timeout")


@contextmanager
def running(scene: dict):
    with scenes.fake_aside(scene) as (settings, root, calls):
        store = Store(root / "data", settings_overrides={key: getattr(settings, key) for key in FAKE_KEYS})
        jobs = JobManager(store, resolve=scenes.fake_resolve)
        opened: list[Path] = []
        controller = Controller(store, jobs, opener=opened.append)
        try:
            yield controller, store, opened, calls
        finally:
            controller.shutdown(30)


def wait_job(controller: Controller, job_id: str, timeout: float = 90) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = controller.job(job_id)
        if job and job["state"] in {"done", "failed", "cancelled"}:
            return job
        time.sleep(0.3)
    raise AssertionError("작업이 끝나지 않았습니다")


def configure(controller: Controller) -> None:
    controller.save_settings({"model": "fake-provider/fake-model", "effort": "medium"})


class FlowTests(unittest.TestCase):
    def test_settings_roundtrip(self):
        with running(scenes.default_scene()) as (controller, store, _, __):
            self.assertFalse(controller.state()["settings"]["configured"])
            controller.save_settings({"model": "p/m", "effort": "low", "executable": "C:\\Tools\\Aside\\aside.exe",
                                      "research_timeout": 900, "korean_place_as_korea": False, "confirmation": False})
            saved = controller.state()["settings"]
            self.assertEqual(saved["executable"], "C:\\Tools\\Aside\\aside.exe")
            self.assertTrue(saved["configured"])
            self.assertFalse(store.options().korean_place_as_korea)
            self.assertFalse(store.options().confirmation)
            # 시험은 가짜 Aside용 제한 시간을 덮어쓰므로 저장된 파일 값을 본다.
            self.assertEqual(store.load_config()[0]["research_timeout"], 900.0)
            with self.assertRaises(ValueError):
                controller.save_settings({"research_timeout": -5})

    def test_search_job_end_to_end(self):
        with running(scenes.default_scene()) as (controller, store, opened, __):
            configure(controller)
            job = controller.submit_search(h.TITLE, h.VENUE, "Alex Sample\nRiley Fixture", "2026")
            done = wait_job(controller, job.id)
            item = done["items"][0]
            self.assertEqual((done["state"], item["state"]), ("done", "done"))
            self.assertEqual(item["authors"], h.AUTHORS)
            self.assertEqual(item["summary"]["status"], "verified")
            self.assertEqual(item["summary"]["presentation_date"], "2026-06-10")
            self.assertEqual([row["run_id"] for row in controller.results()], [item["run_id"]])
            self.assertEqual(controller.result(item["run_id"])["fields"]["host_country"]["country_code"], "KR")
            target = store.data_dir / "out.csv"
            self.assertEqual(controller.export([item["run_id"]], target), 1)
            raw = target.read_bytes()
            self.assertTrue(raw.startswith("\ufeff실행 ID,상태,입력 논문명".encode("utf-8")))
            self.assertIn("2026-06-10", raw.decode("utf-8"))
            self.assertNotIn(b"\r\r\n", raw)
            controller.open_folder(item["run_id"])
            self.assertEqual(opened[-1].name, item["run_id"])

    def test_search_input_error(self):
        with running(scenes.default_scene()) as (controller, _, __, ___):
            with self.assertRaises(QueryError) as caught:
                controller.submit_search(h.TITLE, h.VENUE, "")
            self.assertIn("저자명", str(caught.exception))

    def test_missing_model_is_refused_before_queueing(self):
        csv_text = f"title,venue,authors\n{h.TITLE},{h.VENUE},Alex Sample\n"
        with running(scenes.default_scene()) as (controller, _, __, calls):
            # 모델은 화면 기본값이 있고 추론 강도는 없다.
            with self.assertRaises(SettingsError) as caught:
                controller.submit_search(h.TITLE, h.VENUE, h.AUTHORS)
            self.assertIn("추론 강도를 정하세요", str(caught.exception))
            with self.assertRaises(SettingsError):
                controller.submit_batch(csv_text)
            self.assertEqual(controller.jobs.recent(), [])
            self.assertEqual(calls(), [])
            # 모델 칸을 비워 저장하면 기본값으로 되돌리지 않는다.
            controller.save_settings({"model": "", "effort": "medium"})
            with self.assertRaises(SettingsError) as caught:
                controller.submit_search(h.TITLE, h.VENUE, h.AUTHORS)
            self.assertIn("모델을 정하세요", str(caught.exception))

    def test_settings_cleared_after_queueing_fails_the_item_with_guidance(self):
        with running(scenes.default_scene()) as (controller, _, __, ___):
            job = controller.jobs.submit_queries([{"title": h.TITLE, "venue": h.VENUE, "authors": h.AUTHORS}], "search")
            item = wait_job(controller, job.id)["items"][0]
            self.assertEqual(item["state"], "failed")
            self.assertIn("추론 강도를 정하세요", item["error"])

    def test_batch_job_skips_bad_rows(self):
        csv_text = ("\ufeff논문명,학술대회명,저자,연도\n"
                    f"{h.TITLE},{h.VENUE},Alex Sample; Riley Fixture,2026\n"
                    f"{h.TITLE},,Alex Sample,2026\n")
        with running(scenes.default_scene()) as (controller, _, __, ___):
            configure(controller)
            job, errors = controller.submit_batch(csv_text)
            self.assertEqual(len(errors), 1)
            self.assertIn("3번째 줄", errors[0])
            done = wait_job(controller, job.id)
            self.assertEqual([item["state"] for item in done["items"]], ["done"])
            self.assertEqual(done["items"][0]["authors"], ["Alex Sample", "Riley Fixture"])
            with self.assertRaises(BatchError) as caught:
                controller.submit_batch("title,venue,authors\n")
            self.assertEqual(str(caught.exception), "조사할 줄이 없습니다")

    def test_check_job(self):
        with running(check_scene()) as (controller, _, __, ___):
            configure(controller)
            done = wait_job(controller, controller.submit_check(with_exec=False).id)
            self.assertTrue(done["report"]["ok"], done)
            # 점검 결과에 실제로 쓸 모델을 보여 준다.
            self.assertEqual(done["report"]["checks"][0],
                             {"name": "settings", "ok": True,
                              "detail": "fake-provider/fake-model · medium · 못 쓸 때 anthropic/claude-sonnet-5-6"})

    def test_check_without_saved_model_does_not_pass(self):
        # Aside가 준비돼 있어도 추론 강도가 없으면 조사를 못 하니 점검을 통과로 보이면 안 된다.
        with running(check_scene()) as (controller, _, __, calls):
            for with_exec in (False, True):
                done = wait_job(controller, controller.submit_check(with_exec=with_exec).id)
                self.assertEqual(done["error"], "")
                report = done["report"]
                self.assertFalse(report["ok"], report)
                first, rest = report["checks"][0], report["checks"][1:]
                self.assertEqual((first["name"], first["ok"]), ("settings", False))
                self.assertIn("추론 강도를 정하세요", first["detail"])
                self.assertTrue(rest and all(item["ok"] for item in rest), rest)
                self.assertFalse(report["with_exec"])
            # 모델을 부르는 점검은 설정이 갖춰질 때까지 세션을 띄우지 않는다.
            self.assertEqual([c for c in calls() if c[:1] == ["exec"]], [])

    def test_cancel_stops_the_running_search(self):
        scene = scenes.default_scene()
        scene["exec"]["primary"]["sleep"] = 30
        scene["exec"]["review"]["sleep"] = 30
        with running(scene) as (controller, _, __, calls):
            configure(controller)
            job = controller.submit_search(h.TITLE, h.VENUE, h.AUTHORS)
            for _ in range(60):
                if "조사 중" in (controller.job(job.id)["items"][0]["stage"] or ""):
                    break
                time.sleep(0.2)
            time.sleep(1.5)
            started = time.monotonic()
            self.assertTrue(controller.cancel(job.id))
            done = wait_job(controller, job.id, timeout=40)
            self.assertLess(time.monotonic() - started, 25)
            self.assertEqual((done["state"], done["items"][0]["state"]), ("cancelled", "cancelled"))
            self.assertTrue([c for c in calls() if c[:2] == ["session", "stop"]])

    def test_open_only_inside_run_folders(self):
        with running(scenes.default_scene()) as (controller, store, opened, _):
            with self.assertRaises(ValueError):
                controller.open_folder("..\\..\\Windows")
            controller.open_folder()
            self.assertEqual(opened, [store.runs_dir])
            # 지운 결과의 폴더를 빈 채로 다시 만들지 않는다.
            with self.assertRaisesRegex(ValueError, "결과 폴더가 없습니다"):
                controller.open_folder("20270101T101010-0000000a")
            self.assertEqual((list(store.runs_dir.iterdir()), len(opened)), ([], 1))

    def test_sample_csv(self):
        with running(scenes.default_scene()) as (controller, store, _, __):
            target = store.data_dir / "sample.csv"
            controller.save_sample_csv(target)
            rows, errors = parse_batch_csv(target.read_text(encoding="utf-8"))
            self.assertEqual((len(rows), errors), (2, []))


class StorageTests(unittest.TestCase):
    def test_batch_csv_headers_and_errors(self):
        rows, errors = parse_batch_csv("title,venue,authors\nT1,V 2026,A; B\n")
        self.assertEqual(rows, [{"title": "T1", "venue": "V 2026", "authors": ["A", "B"], "year": ""}])
        self.assertEqual(errors, [])
        rows, errors = parse_batch_csv("제목만\nx\n")
        self.assertEqual(rows, [])
        self.assertIn("칸 이름", errors[0])
        rows, errors = parse_batch_csv("title,venue,authors,year\nT,V,A,26\n")
        self.assertEqual(rows, [])
        self.assertIn("2번째 줄", errors[0])
        # 엑셀 파일을 그대로 고른 때와, 따옴표가 닫히지 않은 아주 긴 칸.
        for text, hint in (("PK\x03\x04\x14\x00", "엑셀 파일은 바로 읽지 못합니다"), ('title\n"' + "가" * 200_000, "CSV의 꼴이 맞지 않습니다")):
            rows, errors = parse_batch_csv(text)
            self.assertEqual(rows, [])
            self.assertIn(hint, errors[0])
        # 쉼표로 나누지 않은 파일. 칸 이름은 맞으니 파일의 형식을 보라고 알린다.
        rows, errors = parse_batch_csv("논문명;학술대회명;저자;연도\nT;V;A;2026\n")
        self.assertEqual(rows, [])
        self.assertIn("'CSV UTF-8' 형식으로 저장한 파일인지", errors[0])

    def test_unclosed_quote_does_not_swallow_the_next_papers(self):
        head, line = "title,venue,authors,year\n", 'T{},V 2026,"A; B",2026\n'
        broken = head + line.format(1) + 'T2,V 2026,"C; D,2026\n' + "".join(map(line.format, range(3, 9)))
        self.assertEqual(parse_batch_csv(broken), ([], ['3번째 줄의 따옴표(")가 맞지 않습니다. 고친 뒤 다시 고르세요']))
        # 줄바꿈이 든 칸과 글 속의 따옴표는 그대로 읽는다.
        for title, written in (("두 줄\n제목", '"두 줄\n제목"'), ("주의가 필요한 연구", '"주의"가 필요한 연구'), ('"주의" 연구', '"""주의"" 연구"')):
            rows, errors = parse_batch_csv(f"{head}{written},V 2026,A,2026\n{line.format(2)}")
            self.assertEqual(([row["title"] for row in rows], errors), ([title, "T2"], []))

    def test_export_leaves_unadopted_blank(self):
        result = {"status": "partial", "status_text": "일부", "query": {"title": "T", "venue": "V", "authors": ["A"]},
                  "fields": {"presentation_date": {"status": "not_adopted", "value": ""},
                             "venue_name": {"status": "adopted", "value": "Venue 2026"}},
                  "summary": {"adopted_count": 1}, "warnings": ["주의 하나"]}
        header, row = csv_rows([("20261115T101500-1a2b3c4d", result)])
        cells = dict(zip(header, row, strict=True))
        self.assertEqual((cells["행사명"], cells["발표일"], cells["확인한 항목 수"]), ("Venue 2026", "", 1))
        self.assertIn("주의 하나", cells["직접 볼 것"])

    def test_save_keeps_other_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp))
            store.config_path.write_text('[aside]\nmodel = "a/b"\naccount = "u1"\n[research]\nrun_deadline = 600\n',
                                         encoding="utf-8")
            store.save_settings({"effort": "high"})
            aside, research = store.load_config()
            self.assertEqual((aside["model"], aside["account"], aside["effort"]), ("a/b", "u1", "high"))
            self.assertEqual(research["run_deadline"], 600.0)

    def test_model_defaults_and_fallback_can_be_cleared(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp))
            # 아무것도 저장하지 않으면 Claude 계정 모델을 쓰고, 못 쓰면 Anthropic API 모델로 넘어간다.
            self.assertEqual((store.settings().model, store.settings().fallback_model),
                             ("claude-code/claude-sonnet-5-6", "anthropic/claude-sonnet-5-6"))
            self.assertEqual(store.settings_view()["model"], "claude-code/claude-sonnet-5-6")
            self.assertFalse(store.settings_view()["configured"])
            store.save_settings({"model": "a/b", "effort": "low", "fallback_model": " c/d "})
            self.assertEqual(store.settings().fallback_model, "c/d")
            self.assertEqual(store.settings_view()["fallback_model"], "c/d")
            self.assertTrue(store.settings_view()["configured"])
            # 비워 저장하면 "바꾸지 않음"이다. 기본값으로 되돌아가지 않는다.
            store.save_settings({"fallback_model": ""})
            self.assertEqual(store.load_config()[0]["fallback_model"], "")
            self.assertEqual(store.settings().fallback_model, "")


class HelperTests(unittest.TestCase):
    def test_split_authors_and_labels(self):
        self.assertEqual(split_authors("Alex Sample; Riley Fixture\n\n 홍길동 "), ["Alex Sample", "Riley Fixture", "홍길동"])
        self.assertEqual(split_authors([" A ", ""]), ["A"])
        self.assertEqual(run_time("20261125T170512-adc343dc"), "2026-11-25 17:05")
        self.assertEqual(run_time("x"), "")
        self.assertIn("잔액", problem_of("primary:research_unavailable:out_of_credit").title)
        self.assertIn("완전히 껐다가", " ".join(problem_of("primary:research_unavailable:session_connection").steps))
        self.assertIn("aside update", " ".join(problem_of("aside_unavailable:aside_daemon_version_mismatch:x").steps))
        self.assertEqual(problem_of("뭔지 모를 오류")[:2], ("", "뭔지 모를 오류"))

    @unittest.skipUnless(os.name == "nt", "Windows에서만 켜져 있는지 본다")
    def test_aside_state_is_read_without_calling_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            store, program = Store(Path(tmp)), Path(tmp) / "aside.exe"
            store.save_settings({"executable": str(program)})
            controller = Controller(store, JobManager(store), opener=lambda _path: None)
            try:
                with mock.patch.object(aside_client, "_browser_open", return_value=True) as opened, \
                        mock.patch.object(aside_client.subprocess, "run", side_effect=AssertionError):
                    for shortcut, state in ((None, "missing"), (Path("Aside.lnk"), "no_cli")):  # 브라우저만 설치했으면 CLI가 없다고 알린다.
                        with mock.patch.object(controller, "aside_app", return_value=shortcut):
                            self.assertEqual(controller.aside(), state)
                    with mock.patch("shutil.which", return_value=str(program)):  # 이름만 적어 PATH에서 찾는 것도 실행할 수 있다.
                        self.assertEqual(controller.aside(), "open")
                    program.write_bytes(b"MZ")
                    self.assertEqual(controller.aside(), "open")
                    opened.return_value = False
                    self.assertEqual(controller.aside(), "closed")
            finally:
                controller.shutdown(10)

    def test_cp949_csv_is_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            utf8, legacy = Path(tmp) / "a.csv", Path(tmp) / "b.csv"
            utf8.write_bytes("\ufeff논문명,학술대회명,저자\n".encode("utf-8"))
            legacy.write_bytes("논문명,학술대회명,저자\n".encode("cp949"))
            self.assertEqual(read_csv_file(utf8), ("논문명,학술대회명,저자\n", False))
            self.assertEqual(read_csv_file(legacy), ("논문명,학술대회명,저자\n", True))


class ExeCommandLineTests(unittest.TestCase):
    def test_cli_commands_run_without_window_and_use_saved_settings(self):
        app = app_module
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            (data / "pubfinder.local.toml").write_text('[aside]\neffort = "low"\n', encoding="utf-8")  # 처음 준비만 마친 파일
            like_the_window = ["--config", str(data / "pubfinder.local.toml"), "--model", DEFAULT_MODEL, "--fallback-model", DEFAULT_FALLBACK_MODEL,
                               "--out", str(data / "pubfinder-runs")]
            with mock.patch("pubfinder.cli.main", return_value=0) as cli_main, \
                    mock.patch.object(app, "default_data_dir", return_value=data), \
                    mock.patch.object(app, "run_window") as window:
                self.assertEqual(app.main(["check-aside", "--with-exec"]), 0)
                self.assertEqual(cli_main.call_args.args[0], ["check-aside", *like_the_window, "--with-exec"])
                settings, research = settings_from(build_parser().parse_args(cli_main.call_args.args[0]))
                settings.check()
                self.assertEqual((settings.effort, research), ("low", {}))
                # 사용자가 적은 옵션이 먼저다. 설정 파일에 결과 폴더가 있으면 그것을 쓴다.
                app.main(["check-aside", "--model", "p/m"])
                self.assertEqual(settings_from(build_parser().parse_args(cli_main.call_args.args[0]))[0].model, "p/m")
                (data / "pubfinder.local.toml").write_text('[research]\nout_dir = "따로"\n', encoding="utf-8")
                app.main(["check-aside"])
                self.assertNotIn("--out", cli_main.call_args.args[0])
                (data / "pubfinder.local.toml").write_text("[aside\n", encoding="utf-8")  # 깨진 파일은 명령줄이 까닭을 알린다.
                app.main(["check-aside"])
                self.assertEqual(cli_main.call_args.args[0], ["check-aside", *like_the_window[:2]])
                app.main(["search", "--config", "other.toml", "--title", "t"])
                self.assertEqual(cli_main.call_args.args[0], ["search", "--config", "other.toml", "--title", "t"])
                app.main(["verify", "r.json"])
                self.assertEqual(cli_main.call_args.args[0], ["verify", "r.json"])
                window.assert_not_called()

    def test_old_settings_next_to_the_exe_are_used_until_they_are_brought(self):
        # 0.3까지는 설정을 exe 옆에 두었다. 새 판을 그 자리에 풀고 명령줄만 쓰는 사람의 설정이 갑자기 사라지면 안 된다.
        with tempfile.TemporaryDirectory() as tmp:
            data, here, above = (Path(tmp) / name for name in ("data", "old/pubfinder", "old"))
            here.mkdir(parents=True)
            with mock.patch("pubfinder.cli.main", return_value=0) as cli_main, \
                    mock.patch.object(app_module, "default_data_dir", return_value=data), \
                    mock.patch.object(app_module, "old_folders", return_value=(here, above)):
                app_module.main(["check-aside"])
                self.assertEqual(cli_main.call_args.args[0], ["check-aside"])
                for folder in (above, here, data):  # 뒤로 갈수록 먼저 쓰는 것이다.
                    folder.mkdir(exist_ok=True)
                    (folder / "pubfinder.local.toml").write_text("[aside]\n", encoding="utf-8")
                    app_module.main(["check-aside"])
                    self.assertEqual(cli_main.call_args.args[0][:3], ["check-aside", "--config", str(folder / "pubfinder.local.toml")])
                    self.assertEqual(cli_main.call_args.args[0][-2:], ["--out", str(folder / "pubfinder-runs")])

    def test_data_folder_of_the_exe(self):
        from pubfinder.desktop import storage

        with mock.patch.object(storage.sys, "frozen", True, create=True), mock.patch.object(storage.sys, "executable", "C:\\새 폴더\\pubfinder\\pubfinder.exe"), \
                mock.patch.dict(os.environ, {"LOCALAPPDATA": "C:\\Local"}):
            self.assertEqual(storage.default_data_dir(), Path("C:\\Local\\pubfinder"))
            self.assertEqual(storage.old_folders(), (Path("C:\\새 폴더\\pubfinder"), Path("C:\\새 폴더")))
        self.assertEqual((storage.default_data_dir(), storage.old_folders()), (Path.cwd(), ()))
        with mock.patch.object(storage, "_writable", return_value=False), mock.patch.dict(os.environ, {"LOCALAPPDATA": "C:\\Local"}):
            self.assertEqual(storage.default_data_dir(), Path("C:\\Local\\pubfinder"))  # 소스를 쓸 수 없는 폴더에서 켰을 때

    def test_broken_settings_are_asked_about_before_the_window_opens(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp))
            store.config_path.write_text("[aside\n", encoding="utf-8")
            for again in (False, True):
                with mock.patch("tkinter.messagebox.askyesno", return_value=again) as asked:
                    self.assertEqual(app_module._settings_read(store), again)
                self.assertIn(str(store.config_path), asked.call_args.args[1])
                self.assertEqual(store.config_path.exists(), not again)  # 고르기 전에는 건드리지 않는다.
            self.assertEqual(store.config_path.with_suffix(".bad").read_text(encoding="utf-8"), "[aside\n")
            store.config_path.write_text("[aside\n", encoding="utf-8")
            with mock.patch("tkinter.messagebox.askyesno", return_value=True), mock.patch("tkinter.messagebox.showerror") as told, \
                    mock.patch.object(app_module, "replace_file", side_effect=PermissionError(13, "막힘")):
                self.assertFalse(app_module._settings_read(store))  # 다른 프로그램이 잡고 있다.
            self.assertIn("잠시 뒤에 다시 켜 주세요.", told.call_args.args[1])
            store.config_path.unlink()
            with mock.patch("tkinter.messagebox.askyesno", side_effect=AssertionError):
                self.assertTrue(app_module._settings_read(store))


@unittest.skipUnless(os.name == "nt", "Windows 뮤텍스 시험")
class SingleInstanceTests(unittest.TestCase):
    def test_second_launch_is_refused(self):
        name = f"Local\\pubfinder-test-{uuid.uuid4().hex}"
        first = single_instance(name)
        self.assertIsNotNone(first)
        self.assertIsNone(single_instance(name))
        import ctypes

        ctypes.WinDLL("kernel32").CloseHandle(first)
        again = single_instance(name)
        self.assertIsNotNone(again)
        ctypes.WinDLL("kernel32").CloseHandle(again)


class WindowTests(unittest.TestCase):
    """시작부터 결과까지 창으로 한 번 돈다. 화면이 없는 환경이면 건너뛴다."""

    def setUp(self):
        import tkinter as tk

        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"창을 띄울 수 없습니다: {exc}")
        self.root.withdraw()

    def tearDown(self):
        h.close_window(self.root)
        del self.root
        gc.collect()

    def test_search_through_window_with_run_loop(self):
        """처음 켠 창에서 추론 강도를 고르고 논문을 적어 결과를 보기까지. 이벤트 고리는 실제 창과 같은 run_loop다."""
        from pubfinder.desktop.window import App, run_loop

        scene = scenes.default_scene()
        scene["exec"]["primary"]["sleep"] = 1.5  # 창은 0.5초쯤마다 단계를 읽는다.
        with running(scene) as (controller, _, __, ___), mock.patch.object(kit, "SETTLE", float("-inf")):
            controller.save_settings({"model": "fake-provider/fake-model"})
            app = App(self.root, controller)
            search = app.screens["search"]
            seen: dict = {"first": search.view is search.setup, "said": set()}

            def watch():
                if search.job_id:
                    if search.running is not None:
                        seen["said"].add((search.running.step, search.running.title.cget("text")))
                    self.root.after(100, watch)
                    return
                view = search.view
                seen.update(run_id=getattr(view, "run_id", ""), title=getattr(view, "deck", view).title.cget("text").strip(), rows=[])
                if seen["run_id"]:
                    seen["rows"] = [(line.key, line.value) for line in view.rows.rows if line.key]
                app.close(ask=False)

            def start():
                search.setup.choices.pick("medium")
                search.setup.start_button.invoke()
                search.entry.fill({"title": h.TITLE, "venue": h.VENUE, "year": "2026", "authors": h.AUTHORS})
                search.entry.start_button.invoke()
                seen["queued"] = bool(search.job_id)
                self.root.after(100, watch)

            def broken(_kind, value, _trace):
                seen["error"] = value
                self.root.destroy()

            self.root.report_callback_exception = broken  # 오류가 나면 바로 끝낸다.
            self.root.after(100, start)
            self.root.after(120000, self.root.destroy)  # 끝나지 않으면 시험이 멈추지 않게 한다.
            run_loop(self.root)  # 창이 닫혀야 끝난다.
            self.assertIsNone(seen.get("error"))
            self.assertTrue(seen["first"])
            self.assertTrue(seen.get("queued"), search.entry.message.cget("text") if seen.get("queued") is False else seen)
            self.assertTrue(seen.get("run_id"), seen)
            self.assertEqual(seen["title"], "2026년 6월 10일에 발표했다고 나와요")
            self.assertEqual((len(seen["rows"]), dict(seen["rows"])["presentation_date"]), (13, "2026년 6월 10일"))
            self.assertIn(0, {step for step, _ in seen["said"]})
            self.assertEqual(controller.results()[0]["run_id"], seen["run_id"])

    def test_run_loop_runs_timers_and_returns_on_destroy(self):
        from pubfinder.desktop.window import run_loop

        fired = []
        self.root.after(50, lambda: fired.append("a"))
        self.root.after(150, lambda: (fired.append("b"), self.root.destroy()))
        started = time.monotonic()
        run_loop(self.root)
        self.assertEqual(fired, ["a", "b"])
        self.assertLess(time.monotonic() - started, 5)

    def test_unused_objects_are_cleared_only_in_the_window_thread(self):
        """조사하는 스레드가 치우면 닫은 화면의 변수를 지우려다 하나마다 1초씩 멈춘다."""
        from pubfinder.desktop.window import run_loop

        where: set[str] = set()

        def seen(phase: str, _info: dict) -> None:
            where.add(threading.current_thread().name)

        kept: list[list] = []
        worker = threading.Thread(target=lambda: kept.extend([number] for number in range(50000)), name="worker")
        gc.callbacks.append(seen)
        self.addCleanup(gc.callbacks.remove, seen)
        self.root.after(1, worker.start)
        self.root.after(400, self.root.destroy)
        run_loop(self.root)
        worker.join()
        self.assertEqual(where, {threading.current_thread().name})
        self.assertTrue(gc.isenabled())


if __name__ == "__main__":
    unittest.main()
