"""여러 건 조사와 취소. 조사 자체는 정해 둔 답을 내는 가짜 `Run`으로 바꿔, 대기열이 하는 일만 빠르게 본다."""

import json
import tempfile
import threading
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

from pubfinder import runner as runner_module
from pubfinder.desktop import jobs as jobs_module
from pubfinder.desktop.controller import Controller
from pubfinder.desktop.jobs import JobManager
from pubfinder.desktop.labels import elapsed_text, hint_for, item_text, lines_text, problem_text, usage_text
from pubfinder.desktop.storage import Store, parse_batch_csv, recent_usage, summary
from pubfinder.output import failure_result
from tests import helpers as h
from tests.fakes import scenes
from tests.test_desktop import configure, wait_job
from tests.test_desktop import running as running_aside

OFF = "aside_unavailable:aside_not_running"


class FakeRun:
    """`steps`에 적은 대로 차례로 끝나는 조사. 글이면 그 사유로 실패, 예외면 그 예외, 없으면 확인됨."""

    steps: list = []
    seen: list[str] = []

    def __init__(self, query, settings, options, *, resolve=None, cancel=None, progress=None) -> None:
        self.query, self.cancel, self.out_dir = query, cancel, Path(options.out_dir)
        self.index = len(self.seen)
        self.run_id = f"20270101T0000{self.index:02d}-{self.index:08x}"
        self.seen.append(query.title)

    def _save(self, result: dict) -> dict:
        folder = self.out_dir / self.run_id
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "result.json").write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
        return result

    def execute(self) -> dict:
        step = self.steps[self.index] if self.index < len(self.steps) else None
        if callable(step):
            step = step(self)
        if isinstance(step, Exception):
            raise step
        if isinstance(step, dict):
            return self._save(step)
        if step:
            return self._save(failure_result(self.query, reason=step, run={}))
        return self._save(h.full_result(query=self.query))

    def abandon(self, reason: str) -> dict:
        return self._save(failure_result(self.query, reason="cancelled" if self.cancel.is_set() else reason, run={}))


def batch(count: int) -> str:
    return "title,venue,authors,year\n" + "".join(
        f'"논문 {number}, 쉼표",{h.VENUE},Alex Sample; Riley Fixture,2026\n' for number in range(1, count + 1))


@contextmanager
def running(steps: list, pause: float = 0.01):
    with tempfile.TemporaryDirectory() as folder, mock.patch.object(jobs_module, "Run", FakeRun):
        FakeRun.steps, FakeRun.seen = steps, []
        store = Store(Path(folder))
        controller = Controller(store, JobManager(store, pause=pause), opener=lambda _path: None)
        controller.save_settings({"model": "fake-provider/fake-model", "effort": "medium"})
        try:
            yield controller, store
        finally:
            controller.shutdown(10)


def wait(controller: Controller, job_id: str, *states: str) -> dict:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        job = controller.job(job_id)
        if job["state"] in (states or ("done", "failed", "cancelled", "stopped")):
            return job
        time.sleep(0.02)
    raise AssertionError(job)


def states(job: dict) -> list[str]:
    return [item["state"] for item in job["items"]]


class BatchTests(unittest.TestCase):
    def test_one_error_does_not_stop_the_rest(self):
        with running([None, RuntimeError("뜻밖의 오류"), "primary:incomplete"]) as (controller, store):
            job = wait(controller, controller.submit_batch(batch(4))[0].id)
            self.assertEqual((job["state"], states(job)), ("done", ["done", "failed", "failed", "done"]))
            self.assertEqual((job["done"], job["total"], job["stopped"]), (4, 4, ""))
            self.assertIn("unexpected_error:RuntimeError", job["items"][1]["error"])
            # 오류가 난 논문도 끝내지 못했다는 결과가 남아 지난 결과에서 볼 수 있다.
            self.assertEqual(store.load_result(job["items"][1]["run_id"])["status"], "failed")
            self.assertEqual(item_text(job["items"][1]), "끝내지 못함 · 프로그램 오류")
            self.assertEqual(item_text(job["items"][2]), "끝내지 못함 · 시간이 넘음")
            self.assertEqual(item_text(job["items"][3]), "확인됨")

    def test_a_short_outage_does_not_stop_the_batch(self):
        with running([OFF, None, OFF, None]) as (controller, _):
            job = wait(controller, controller.submit_batch(batch(5))[0].id)
            self.assertEqual((job["state"], states(job)), ("done", ["failed", "done", "failed", "done", "done"]))

    def test_two_outages_in_a_row_stop_the_batch(self):
        with running([None, OFF, OFF]) as (controller, store):
            job = wait(controller, controller.submit_batch(batch(5))[0].id)
            self.assertEqual((job["state"], job["stopped"]), ("stopped", OFF))
            self.assertEqual(states(job), ["done", "failed", "failed", "skipped", "skipped"])
            self.assertEqual(len(FakeRun.seen), 3)  # 나머지는 시작하지 않아 사용료가 들지 않는다.
            self.assertEqual(item_text(job["items"][4]), "조사 안 함")
            # 남은 논문만 저장한 파일을 그대로 다시 고를 수 있다.
            path = store.data_dir / "남은 논문.csv"
            self.assertEqual(controller.save_leftover(job["id"], path), 4)
            rows, errors = parse_batch_csv(path.read_text(encoding="utf-8"))
            self.assertEqual(([row["title"] for row in rows], errors), ([f"논문 {number}, 쉼표" for number in (2, 3, 4, 5)], []))
            self.assertEqual((rows[0]["venue"], rows[0]["authors"], rows[0]["year"]), (h.VENUE, h.AUTHORS, "2026"))

    def test_what_counts_as_an_outage(self):
        def ended(reason, **sessions):
            return {"status": "failed", "reason": reason, "run": {"sessions": sessions}}

        missing, stopped = {"failure": "result_missing", "termination": "normal"}, {"failure": "incomplete", "termination": "cancelled"}
        for result in (ended(OFF), ended("primary:research_unavailable:out_of_credit"), ended("primary:research_not_started"),
                       ended("review:research_unavailable"), ended("primary:instructions_unreadable"),
                       # 마친 세션이 모두 결과 파일을 남기지 않았으면 Aside 쪽 문제다. 프로그램이 멈춘 2차 조사는 세지 않는다.
                       ended("primary:result_missing", primary=missing, review=missing),
                       ended("primary:result_missing", primary=missing, review=stopped)):
            self.assertTrue(jobs_module._hits_the_next(result), result)
        fine = {"failure": "", "termination": "normal"}
        for result in (ended("primary:incomplete", primary={"failure": "incomplete", "termination": "timeout"}),
                       ended("review:result_missing", primary=fine, review=missing), ended("primary:invalid_result:x", primary=fine),
                       ended("unexpected_error:KeyError: 1"), {"status": "verified"}):
            self.assertFalse(jobs_module._hits_the_next(result), result)

    def test_error_while_judging_one_paper_does_not_stop_the_next(self):
        real, seen = runner_module.judge, []

        def judge(bundle):
            seen.append(bundle)
            if len(seen) == 1:
                raise RuntimeError("판정 오류")
            return real(bundle)

        with running_aside(scenes.default_scene()) as (controller, store, _, __), mock.patch.object(runner_module, "judge", judge):
            configure(controller)
            text = f"title,venue,authors,year\n{h.TITLE},{h.VENUE},Alex Sample; Riley Fixture,2026\n"
            job = wait_job(controller, controller.submit_batch(text + text.splitlines()[1] + "\n")[0].id)
            self.assertEqual((job["state"], states(job)), ("done", ["failed", "done"]))
            self.assertIn("unexpected_error:RuntimeError", store.load_result(job["items"][0]["run_id"])["reason"])

    def test_problem_of_one_paper_is_not_an_outage(self):
        def too_long(run):
            sessions = {"primary": {"error_type": "command_too_long"}}
            return failure_result(run.query, reason="primary:research_unavailable", run={"sessions": sessions})

        with running([too_long, too_long, None]) as (controller, _):
            job = wait(controller, controller.submit_batch(batch(3))[0].id)
            self.assertEqual((job["state"], states(job)), ("done", ["failed", "failed", "done"]))

    def test_broken_settings_stop_at_once(self):
        def spoil(run):
            (run.out_dir.parent / "pubfinder.local.toml").write_text("[aside\n", encoding="utf-8")

        with running([spoil]) as (controller, _):
            job = wait(controller, controller.submit_batch(batch(3))[0].id)
            self.assertEqual((job["state"], states(job)), ("stopped", ["done", "failed", "skipped"]))
            self.assertTrue(job["stopped"])
            self.assertEqual(job["items"][1]["run_id"], "")  # 시작하지 않은 논문에는 결과 번호가 없다.

    def test_cancel_while_waiting_after_an_outage(self):
        with running([OFF], pause=60) as (controller, _):
            job_id = controller.submit_batch(batch(3))[0].id
            deadline = time.monotonic() + 10
            while "기다리는" not in controller.job(job_id)["items"][1]["stage"] and time.monotonic() < deadline:
                time.sleep(0.02)
            began = time.monotonic()
            controller.cancel(job_id)
            job = wait(controller, job_id)
            self.assertLess(time.monotonic() - began, 5)
            self.assertEqual((job["state"], states(job)), ("cancelled", ["failed", "cancelled", "cancelled"]))
            self.assertEqual(len(controller.leftover(job_id)), 3)

    def test_closing_leaves_a_result_even_if_the_run_does_not_end(self):
        release, started = threading.Event(), threading.Event()

        def stuck(_run):
            started.set()
            release.wait(20)

        with running([stuck]) as (controller, store):
            controller.submit_search(h.TITLE, h.VENUE, h.AUTHORS, "2026")
            self.assertTrue(started.wait(10))
            controller.shutdown(0.3)
            result = store.load_result("20270101T000000-00000000")
            self.assertEqual((result["status"], result["reason"]), ("failed", "cancelled"))
            release.set()


class RecordTests(unittest.TestCase):
    def test_list_has_no_limit_and_notices_changes(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder))
            self.assertEqual(store.list_results(), [])
            text = json.dumps(h.full_result(run={"model": "m", "effort": "low"}), ensure_ascii=False)
            for number in range(350):
                target = store.runs_dir / f"20270101T{number // 60:02d}{number % 60:02d}00-{number:08x}"
                target.mkdir(parents=True)
                (target / "result.json").write_text(text, encoding="utf-8")
            rows = store.list_results()
            self.assertEqual((len(rows), rows[0]["run_id"]), (350, target.name))  # 최근 것이 앞이다.
            self.assertEqual((rows[0]["label"], rows[0]["model"], rows[0]["cost"]), ("확인됨", "m", None))
            (target / "result.json").write_text(json.dumps({"status": "failed", "reason": "cancelled"}), encoding="utf-8")
            (store.runs_dir / rows[1]["run_id"] / "result.json").write_text("{깨진 파일", encoding="utf-8")
            rows = store.list_results()
            self.assertEqual((len(rows), rows[0]["label"]), (349, "취소함"))

    def test_result_that_was_locked_for_a_moment_comes_back(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder))
            target = store.runs_dir / "20270101T000000-00000001"
            target.mkdir(parents=True)
            (target / "result.json").write_text(json.dumps(h.full_result()), encoding="utf-8")
            with mock.patch.object(store, "load_result", side_effect=PermissionError(13, "다른 프로세스가 파일을 사용 중")):
                self.assertEqual(store.list_results(), [])
            self.assertEqual([row["run_id"] for row in store.list_results()], [target.name])

    def test_usage_uses_only_finished_runs_of_the_same_settings(self):
        def row(seconds, cost, **extra):
            result = h.full_result(run={"model": "m", "effort": "medium", "elapsed_seconds": seconds,
                                        "sessions": {"primary": {"usage": {"cost_total": cost}}}, **extra})
            return summary(result, "20270101T000000-00000001")

        rows = [row(150, 0.3), row(999, 9.9, effort="high"), row(999, 9.9, model_fallback={"to": "b"}), row(250, 0.5)]
        usage = recent_usage(rows, "m", "medium")
        self.assertEqual(usage, {"count": 2, "seconds": (150, 250), "cost": (0.3, 0.5)})
        self.assertEqual(usage_text(usage), "지금 모델과 추론 강도로 한 지난 2건은 한 건에 2~4분, 0.30~0.50달러였습니다(Aside 기록).")
        unknown = recent_usage([*rows, row(200, None)], "m", "medium")
        self.assertIsNone(unknown["cost"])
        self.assertEqual(usage_text(unknown), "지금 모델과 추론 강도로 한 지난 3건은 한 건에 2~4분 걸렸습니다.")
        for empty in (None, recent_usage(rows, "다른 모델", "medium")):
            self.assertNotRegex(usage_text(empty), r"\d")  # 기록이 없으면 숫자를 지어내지 않는다.

    def test_short_texts(self):
        self.assertEqual((elapsed_text(59.9), elapsed_text(61)), ("59초", "1분 1초"))
        self.assertEqual((problem_text("primary:out_of_credit"), problem_text("새로운 오류")), ("모델 잔액 부족", "새로운 오류"))
        self.assertEqual(item_text({"state": "running", "stage": "1차·2차 조사 중"}), "1차·2차 조사 중")
        # Aside를 쓸 수 없는 까닭마다 할 일이 다르다.
        self.assertIn("aside --version", hint_for("aside_unavailable:aside_version_failed"))
        for code in ("aside_preflight_timeout", "aside_repl_failed", "aside_repl_timeout"):
            self.assertIn("껐다 켜고", hint_for(f"aside_unavailable:{code}"))

    def test_skipped_lines_stay_short(self):
        lines = [f"{number}번째 줄: 논문명이 필요합니다" for number in range(2, 40)]
        self.assertEqual(lines_text([]), "")
        self.assertEqual(lines_text(lines[:3]), " · ".join(lines[:3]))
        limit = "200건까지만 받습니다. 250번째 줄부터 뺐습니다"  # 몇 줄을 줄여도 이 안내는 남는다.
        self.assertEqual(lines_text([*lines, limit]), " · ".join([*lines[:3], "외 35줄", limit]))
        long = lines_text([f"2번째 줄: 연도를 알 수 없습니다: {'가' * 300}"])  # 칸이 밀려 연도 칸에 긴 글이 든 줄.
        self.assertEqual((len(long), long[-1]), (80, "…"))


if __name__ == "__main__":
    unittest.main()
