"""세션이 끝난 뒤의 단계에서 취소하기. 가짜 Aside의 느린 화면·파일·대조를 기다리는 사이에 멈춘다."""

import contextlib
import io
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from pubfinder import cli
from pubfinder.aside import client
from pubfinder.aside.pages import pdf_text
from pubfinder.aside.settings import AsideSettings
from pubfinder.files import replace_file
from pubfinder.present import state_of
from pubfinder.query import make_query
from pubfinder.runner import LEFT_RUNNING, Run, RunOptions, run_query
from tests import helpers as h
from tests.fakes import scenes


class CancelTests(unittest.TestCase):
    def cancel_at(self, scene: dict, stage: str) -> tuple[dict, float]:
        """진행 글에 `stage`가 나오고 0.5초 뒤에 취소한다. (결과, 취소하고 끝날 때까지 걸린 초)."""
        pressed: list[float] = []

        def press() -> None:
            pressed.append(time.monotonic())
            runner.cancel.set()

        def progress(text: str) -> None:
            if stage in text and not pressed and not timers:
                timers.append(threading.Timer(0.5, press))
                timers[0].start()

        timers: list[threading.Timer] = []
        with scenes.fake_aside(scene) as (settings, root, _):
            runner = Run(h.make_test_query(), settings, RunOptions(out_dir=root / "runs"), resolve=scenes.fake_resolve,
                         progress=progress)
            result = runner.execute()
            took = time.monotonic() - pressed[0] if pressed else -1.0
            saved = json.loads((root / "runs" / runner.run_id / "result.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["reason"], result["reason"])
            # 뒤에서 마저 끝나는 가짜 프로세스가 임시 폴더를 쓰는 동안 지우지 않게 기다린다.
            runner.client._wait_leftovers()
        return result, took

    def check(self, scene: dict, stage: str) -> None:
        result, took = self.cancel_at(scene, stage)
        self.assertEqual((result["status"], result["reason"]), ("failed", "cancelled"), stage)
        self.assertTrue(0 <= took < 4, f"{stage}: {took}초")

    def test_while_a_page_is_reopened(self):
        scene = scenes.default_scene()
        for page in scene["pages"].values():
            page["sleep"] = 8
        self.check(scene, "근거")

    def test_while_a_pdf_is_downloaded(self):
        url = "https://imagconf.example.org/2026/program.pdf"
        scene = scenes.default_scene()
        text = json.dumps(scene).replace(h.PROGRAM_URL, url)
        scene = json.loads(text)
        scene["files"][url] = {**scenes.pdf_entry(h.PAGES[h.PROGRAM_URL]), "sleep": 8}
        scene["pages"].pop(url, None)
        self.check(scene, "근거")

    def test_while_the_third_session_runs(self):
        scene = scenes.default_scene()
        observed = h.observations()
        observed["fields"]["organizer"] = h.unknown()
        scene["exec"]["review"]["result"] = scenes.review_result(observed)
        scene["exec"]["confirm"] = {"result": scenes.confirm_result(h.observations()), "sleep": 30}
        result, _ = self.cancel_at(scene, "확인 조사 중")
        self.assertEqual(result["reason"], "cancelled")
        self.assertNotIn("확인 조사를 끝내지 못해", " ".join(result["warnings"]))  # 취소한 결과에는 확인한 값이 없다.

    def test_while_the_two_answers_are_compared(self):
        scene = scenes.default_scene()
        scene["exec"]["reconcile"]["sleep"] = 30
        self.check(scene, "대조")

    def test_large_pdf_stops_between_pages(self):
        content = scenes.tiny_pdf("a line of text")
        self.assertIn("a line of text", pdf_text(content))
        with self.assertRaisesRegex(ValueError, "InterruptedError"):
            pdf_text(content, stopped=lambda: True)


class StopTests(unittest.TestCase):
    """조사를 취소한 뒤 Aside 세션이 혼자 남아 사용료를 쓰지 않는지."""

    def cancelled(self, *, session_delay: float = 0.0, stop_failures: int = 0) -> tuple[dict, list[str], int]:
        """세션 두 개가 뜬 뒤에 취소한다. (결과, 중지한 세션 번호, 띄운 세션 수)."""
        scene = {**scenes.default_scene(), "stop_failures": stop_failures}
        for role in ("primary", "review"):
            scene["exec"][role].update(sleep=30, session_delay=session_delay)

        def press() -> None:
            deadline = time.monotonic() + 20  # 바쁜 컴퓨터에서는 가짜 Aside가 뜨는 데도 몇 초가 걸린다.
            launched = 0
            while launched < 2 and time.monotonic() < deadline:
                time.sleep(0.05)
                with contextlib.suppress(ValueError):  # 아직 다 적지 않은 기록
                    launched = sum(call[:1] == ["exec"] for call in calls())
            time.sleep(0.3)
            runner.cancel.set()

        def progress(text: str) -> None:
            if "1차·2차" in text:
                threading.Thread(target=press, daemon=True).start()

        with scenes.fake_aside(scene) as (settings, root, calls), mock.patch.object(client, "CANCEL_EXIT_SECONDS", 0.5):
            runner = Run(h.make_test_query(), settings, RunOptions(out_dir=root / "runs"), resolve=scenes.fake_resolve,
                         progress=progress)
            result = runner.execute()
            stops = [call[-1] for call in calls() if call[:2] == ["session", "stop"]]
            started = sum(call[:1] == ["exec"] for call in calls())
        self.assertEqual(result["reason"], "cancelled")
        return result, stops, started

    def test_sessions_whose_number_comes_late_are_stopped(self):
        # 번호를 기다리는 사이에 나온 때와, 기다리기를 그만둔 뒤에 나온 때.
        for patience in (10.0, 0.2):
            with self.subTest(patience), mock.patch.object(client, "SESSION_ID_WAIT_SECONDS", patience):
                result, stops, started = self.cancelled(session_delay=1.0)
                self.assertEqual((started, len(set(stops))), (2, 2))
                self.assertNotIn(LEFT_RUNNING, result["warnings"])

    def test_failed_stop_is_tried_once_more_and_then_told(self):
        result, stops, _ = self.cancelled(stop_failures=1)
        self.assertEqual(sorted(stops.count(number) for number in set(stops)), [2, 2])
        self.assertNotIn(LEFT_RUNNING, result["warnings"])
        result, stops, _ = self.cancelled(stop_failures=9)
        self.assertEqual((len(stops), result["warnings"].count(LEFT_RUNNING)), (4, 1))

    def test_second_session_stops_when_the_first_cannot_be_used(self):
        scene = scenes.default_scene()
        scene["exec"]["primary"] = {"errors": ["429 You have hit your usage limit"], "work": False, "final_text": ""}
        scene["exec"]["review"]["sleep"] = 30
        with scenes.fake_aside(scene) as (settings, root, calls):
            began = time.monotonic()
            result = Run(h.make_test_query(), settings, RunOptions(out_dir=root / "runs"), resolve=scenes.fake_resolve).execute()
            self.assertLess(time.monotonic() - began, 20)
            self.assertEqual(result["reason"], "primary:research_unavailable")
            self.assertEqual(state_of(result).label, "끝내지 못함")  # 프로그램이 멈춘 것을 사용자가 취소한 것으로 적지 않는다.
            self.assertEqual([call[-1] for call in calls() if call[:2] == ["session", "stop"]],
                             [result["run"]["sessions"]["review"]["session_id"]])


class NextRunTests(unittest.TestCase):
    def test_next_run_waits_for_the_cancelled_one(self):
        busy = threading.Thread(target=time.sleep, args=(1.5,), daemon=True)
        busy.start()
        stages, still_busy = [], []
        real = client.AsideClient.version

        def version(self, cancel=None):
            still_busy.append(busy.is_alive())
            return real(self, cancel)

        with mock.patch.object(client, "_leftovers", [busy]), mock.patch.object(client.AsideClient, "version", version), \
                scenes.fake_aside(scenes.default_scene()) as (settings, root, _):
            runner = Run(h.make_test_query(), settings, RunOptions(out_dir=root / "runs"), resolve=scenes.fake_resolve,
                         progress=stages.append)
            self.assertEqual(runner.execute()["status"], "verified")
        self.assertEqual(stages[0], "앞에서 취소한 조사를 마무리하는 중")
        self.assertFalse(still_busy[0])  # Aside는 한 번에 한 건만 쓴다.


class AbandonTests(unittest.TestCase):
    def test_result_is_left_once(self):
        with scenes.fake_aside(scenes.default_scene()) as (settings, root, _):
            runner = Run(h.make_test_query(), settings, RunOptions(out_dir=root / "runs"), resolve=scenes.fake_resolve)
            first = runner.abandon("unexpected_error:RuntimeError: 시험")
            self.assertEqual((first["status"], first["reason"]), ("failed", "unexpected_error:RuntimeError: 시험"))
            runner.cancel.set()
            self.assertEqual(runner.abandon("다른 까닭")["reason"], "cancelled")
            saved = json.loads((runner.dir / "result.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["reason"], first["reason"])  # 이미 남긴 결과는 바꾸지 않는다.
            path = runner.dir / "result.json"
            path.unlink()
            with mock.patch("pubfinder.runner.json.dump", side_effect=OSError(28, "No space left on device")):
                runner.abandon("다른 까닭")
            self.assertFalse(path.exists())  # 디스크가 가득 차면 빈 파일을 남기지 않는다.

    def test_ctrl_c_leaves_a_cancelled_result(self):
        with scenes.fake_aside(scenes.default_scene()) as (settings, root, _), \
                mock.patch.object(Run, "_execute", autospec=True, side_effect=self.interrupted):
            with self.assertRaises(KeyboardInterrupt) as stopped:
                run_query(h.make_test_query(), settings, RunOptions(out_dir=root / "runs"))
            self.assertEqual(stopped.exception.args, (LEFT_RUNNING,))
            saved = json.loads(next((root / "runs").glob("*/result.json")).read_text(encoding="utf-8"))
            self.assertEqual((saved["status"], saved["reason"]), ("failed", "cancelled"))
            self.assertFalse(list(settings.account_directory().glob("artifacts/cpf/*")))  # Aside 계정 폴더에 남기지 않는다.

    @staticmethod
    def interrupted(run: Run) -> None:
        folder = run.instructions_path("primary").parent
        folder.mkdir(parents=True)
        (folder / "instructions.txt").write_text("지시", encoding="utf-8")
        run.warnings.append(LEFT_RUNNING)
        raise KeyboardInterrupt

    def test_ctrl_c_says_when_sessions_could_not_be_stopped(self):
        command = ["search", "--title", h.TITLE, "--venue", h.VENUE, "--author", h.AUTHORS[0], "--model", "m/m", "--effort", "low"]
        for notes, told in (((), "이 프로그램이 띄운 Aside 세션은 멈추게 했습니다."), (("다른 주의", LEFT_RUNNING), LEFT_RUNNING)):
            with mock.patch.object(cli, "run_query", side_effect=KeyboardInterrupt(*notes)), \
                    contextlib.redirect_stderr(io.StringIO()) as text:
                self.assertEqual(cli.main(command), 1)
            self.assertEqual(text.getvalue().strip(), f"중단했습니다. {told}")


class ResultFileTests(unittest.TestCase):
    def finish(self, root, **patches) -> tuple[dict, list[str]]:
        runner = Run(h.make_test_query(), AsideSettings(model="m/m", effort="low", home=str(root)), RunOptions(out_dir=root / "runs"))
        with mock.patch.multiple("pubfinder.runner", **patches):
            runner._finish({"status": "failed", "reason": "시험"})
        files = sorted(path.name for path in runner.dir.iterdir())
        return json.loads((runner.dir / "result.json").read_text(encoding="utf-8")), files

    def test_result_is_kept_when_another_program_holds_the_new_file(self):
        with tempfile.TemporaryDirectory() as folder:
            held = mock.Mock(side_effect=PermissionError(13, "다른 프로세스가 파일을 사용 중"))
            result, files = self.finish(Path(folder), replace_file=held)
            self.assertEqual((result["reason"], files), ("시험", ["result.json"]))

    def test_replace_waits_for_a_short_lock(self):
        with tempfile.TemporaryDirectory() as folder:
            new, old = Path(folder) / "new.tmp", Path(folder) / "old.json"
            new.write_text("새 글", encoding="utf-8")
            old.write_text("예전 글", encoding="utf-8")
            with new.open("rb"), self.assertRaises(PermissionError):
                replace_file(new, old, wait=0.2)
            self.assertEqual(old.read_text(encoding="utf-8"), "예전 글")
            held = new.open("rb")
            threading.Timer(0.3, held.close).start()
            replace_file(new, old)
            self.assertEqual((old.read_text(encoding="utf-8"), new.exists()), ("새 글", False))


class BrokenTextTests(unittest.TestCase):
    def test_half_characters_do_not_break_the_run(self):
        # 이모지의 반쪽만 남은 글은 파일에도 명령줄에도 쓸 수 없어 조사가 통째로 실패했다.
        scene = scenes.default_scene()
        observed = h.observations()
        observed["fields"]["session"] = h.claim("B2 \ud83d 세션", "paper_metadata", [
            h.ev(h.PROGRAM_URL, "Session B2: Probing Methods \ud83d", "official_program")])
        scene["exec"]["primary"]["result"] = json.loads(json.dumps(scenes.primary_result(observed)))
        with scenes.fake_aside(scene) as (settings, root, _):
            query = make_query(h.TITLE + " \ud83d", h.VENUE, h.AUTHORS, "2026")
            runner = Run(query, settings, RunOptions(out_dir=root / "runs"), resolve=scenes.fake_resolve)
            result = runner.execute()
            self.assertEqual(result["status"], "verified", result.get("reason"))
            json.dumps(result, ensure_ascii=False).encode("utf-8")
            self.assertEqual(result["run"]["stages"].keys() & {"prepare", "research", "reopen", "reconcile"},
                             {"prepare", "research", "reopen", "reconcile"})
            self.assertTrue(all(row["size"] and row["seconds"] is not None for row in result["captures"]))


if __name__ == "__main__":
    unittest.main()
