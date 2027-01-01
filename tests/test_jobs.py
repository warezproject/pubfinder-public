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
from pubfinder.desktop import storage as storage_module
from pubfinder.desktop.controller import Controller
from pubfinder.desktop.jobs import JobManager
from pubfinder.desktop.storage import Store, parse_batch_csv, recent_usage, summary
from pubfinder.desktop.words import (
    elapsed_text,
    file_problem,
    item_text,
    long_text,
    problem_of,
    problem_text,
    span_text,
    usage_text,
)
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
        self.run = {"model": settings.model, "effort": settings.effort,
                    "settings": {"confirmation": options.confirmation, "korean_place_as_korea": options.korean_place_as_korea}}
        self.warnings: list[str] = []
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
        return self._save(h.full_result(query=self.query, run=self.run))

    def abandon(self, reason: str) -> dict:
        return self._save(failure_result(self.query, reason="cancelled" if self.cancel.is_set() else reason, run={}, warnings=self.warnings))


def batch(count: int) -> str:
    return "title,venue,authors,year\n" + "".join(
        f'"논문 {number}, 쉼표",{h.VENUE},Alex Sample; Riley Fixture,2026\n' for number in range(1, count + 1))


@contextmanager
def running(steps: list, pause: float = 0.01):
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder, mock.patch.object(jobs_module, "Run", FakeRun):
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


def until_closed(run) -> str:
    """창을 닫을 때까지 끝나지 않는 조사."""
    run.cancel.wait(20)
    return "cancelled"


def left(store: Store) -> list[str]:
    """다시 켠 창이 읽을 남은 논문."""
    return [row["title"].split(",")[0] for row in Store(store.data_dir).leftover()]


class BatchTests(unittest.TestCase):
    def test_one_error_does_not_stop_the_rest(self):
        with running([None, RuntimeError("뜻밖의 오류"), "primary:incomplete"]) as (controller, store):
            job = wait(controller, controller.submit_batch(batch(4))[0].id)
            self.assertEqual((job["state"], states(job)), ("done", ["done", "failed", "failed", "done"]))
            self.assertEqual((job["done"], job["total"], job["stopped"]), (4, 4, ""))
            self.assertIn("unexpected_error:RuntimeError", job["items"][1]["error"])
            # 오류가 난 논문도 끝내지 못했다는 결과가 남아 지난 결과에서 볼 수 있다.
            self.assertEqual(store.load_result(job["items"][1]["run_id"])["status"], "failed")
            self.assertEqual(item_text(job["items"][1]), "프로그램 오류")
            self.assertEqual(item_text(job["items"][2]), "시간이 넘음")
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
            self.assertEqual(store.leftover(), rows)  # 저장하지 않고 닫아도 다음에 이어서 할 수 있다.

    def test_the_rest_can_be_searched_in_the_same_list(self):
        with running([None, OFF, OFF]) as (controller, store):
            job_id = controller.submit_batch(batch(5))[0].id
            first = wait(controller, job_id)
            self.assertTrue(controller.retry(job_id))
            job = wait(controller, job_id)
            self.assertEqual((job["state"], job["stopped"], states(job)), ("done", "", ["done"] * 5))
            # 끝난 논문은 다시 조사하지 않고, 앞에서 실패한 논문은 뒤로 미룬다(늘 실패하는 논문이 앞에서 또 멈추게 하지 않는다).
            self.assertEqual(FakeRun.seen[3:], [f"논문 {number}, 쉼표" for number in (4, 5, 2, 3)])
            self.assertEqual(job["items"][0]["run_id"], first["items"][0]["run_id"])
            self.assertFalse(controller.retry(job_id))  # 남은 것이 없으면 다시 돌지 않는다.
            self.assertFalse(store.leftover_path.exists())

    def test_stopped_list_is_kept_after_many_other_jobs(self):
        with running([None, OFF, OFF]) as (controller, store), mock.patch.object(jobs_module, "MAX_KEPT_JOBS", 2):
            job_id = controller.submit_batch(batch(4))[0].id
            wait(controller, job_id)
            for _ in range(3):
                wait(controller, controller.submit_search(h.TITLE, h.VENUE, h.AUTHORS, "2026").id)
            self.assertEqual((len(controller.leftover(job_id)), len(controller.jobs.recent())), (3, 2))

    def test_what_counts_as_an_outage(self):
        def ended(reason, **sessions):
            return {"status": "failed", "reason": reason, "run": {"sessions": sessions}}

        missing, stopped = {"failure": "result_missing", "termination": "normal"}, {"failure": "incomplete", "termination": "cancelled"}
        for result in (ended(OFF), ended("primary:research_unavailable:out_of_credit"), ended("primary:research_not_started"),
                       ended("review:research_unavailable"), ended("primary:instructions_unreadable"),
                       ended("unexpected_error:OSError: [Errno 28] No space left on device"),
                       ended("unexpected_error:OSError: [WinError 112] 디스크 공간이 부족합니다"),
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

    def test_cancelling_a_waiting_retry_keeps_what_was_done(self):
        release = threading.Event()
        with running([None, OFF, OFF, lambda _run: release.wait(20) and None]) as (controller, _):
            job_id = controller.submit_batch(batch(4))[0].id
            wait(controller, job_id)
            other = controller.submit_search(h.TITLE, h.VENUE, h.AUTHORS, "2026").id  # 다른 조사가 도는 동안 이어서 조사하면 기다린다.
            self.assertTrue(controller.retry(job_id))
            controller.cancel(job_id)
            self.assertEqual(states(controller.job(job_id)), ["done", "cancelled", "cancelled", "cancelled"])
            release.set()
            wait(controller, other)
            controller.shutdown(10)
            self.assertFalse(controller.left_running())  # 모두 끝난 뒤에 닫으면 알릴 것이 없다.

    def test_papers_without_a_result_are_kept_for_next_time(self):
        release, started = threading.Event(), threading.Event()

        def stuck(_run):
            started.set()
            release.wait(20)

        with running([None, stuck]) as (controller, store):
            controller.submit_batch(batch(3))
            self.assertTrue(started.wait(10))
            rows = Store(store.data_dir).leftover()  # 이때 PC가 꺼지면 다시 켠 창이 읽을 것
            self.assertEqual([row["title"] for row in rows], [f"논문 {number}, 쉼표" for number in (2, 3)])
            self.assertEqual((rows[0]["venue"], rows[0]["authors"], rows[0]["year"]), (h.VENUE, h.AUTHORS, "2026"))
            release.set()

    def test_found_papers_are_not_left_even_if_the_file_was_locked(self):
        locked = PermissionError(13, "엑셀로 열어 둠")
        with running([]) as (controller, store):
            store.change_leftover(add=parse_batch_csv(batch(3))[0])
            with mock.patch.object(storage_module, "replace_file", side_effect=locked), mock.patch.object(Path, "unlink", side_effect=locked):
                wait(controller, controller.submit_batch(batch(3))[0].id)
            self.assertTrue(store.leftover_path.exists())
            self.assertEqual(left(store), [])

    def test_list_started_while_the_file_was_locked_is_kept_later(self):
        released = threading.Event()
        with running([lambda _run: None if released.wait(20) else "", until_closed]) as (controller, store):
            store.change_leftover(add=[{"title": "지난 논문", "venue": h.VENUE, "authors": ["홍길동"], "year": ""}])
            with mock.patch.object(storage_module, "replace_file", side_effect=PermissionError(13, "엑셀로 열어 둠")):
                job_id = controller.submit_batch(batch(3))[0].id
            self.assertEqual(left(store), ["지난 논문"])
            released.set()
            while controller.job(job_id)["done"] < 1:
                time.sleep(0.01)
            controller.shutdown(10)
            self.assertEqual(left(store), ["지난 논문", "논문 2", "논문 3"])

    def test_papers_searched_again_on_purpose_are_kept_too(self):
        others = [{"title": "지난 논문", "venue": h.VENUE, "authors": ["홍길동"], "year": ""}]
        for before in ([], others):  # 앞에서 남은 논문이 있어도 같다.
            with self.subTest(before=len(before)), running([None, None, None, None, until_closed]) as (controller, store):
                store.change_leftover(add=before)
                wait(controller, controller.submit_batch(batch(3))[0].id)
                self.assertEqual(left(store), [row["title"] for row in before])
                time.sleep(0.05)  # Windows의 시계는 15ms씩 간다.
                job_id = controller.submit_batch(batch(3))[0].id  # 한 달 뒤에 처음부터 다시 본다.
                while controller.job(job_id)["done"] < 1:
                    time.sleep(0.01)
                controller.shutdown(10)
                self.assertEqual(left(store), [*(row["title"] for row in before), "논문 2", "논문 3"])

    def test_found_paper_is_left_again_only_when_it_will_be_searched_again(self):
        again = ["논문 1", "논문 2"], ["논문 1, 쉼표"]
        for changed, kept, seen in (({"effort": "medium"}, ["논문 2"], ["논문 2, 쉼표"]), ({"effort": "high"}, *again),
                                    ({"confirmation": False}, *again), ({"korean_place_as_korea": False}, *again)):
            with self.subTest(changed), running([None, until_closed]) as (controller, store):
                opened = time.time()  # 목록을 열어 둔 채 첫 논문을 한 편 조사로 먼저 찾았다.
                time.sleep(0.05)
                wait(controller, controller.submit_search("논문 1, 쉼표", h.VENUE, h.AUTHORS, "2026").id)
                controller.save_settings(changed)  # 설정을 바꿨으면 그 설정으로 다시 찾는다.
                controller.submit_batch(batch(2), opened)
                self.assertEqual(left(store), kept)  # 이때 PC가 꺼져도
                while len(FakeRun.seen) < 2:
                    time.sleep(0.01)
                controller.shutdown(10)
                self.assertEqual((left(store), FakeRun.seen[1:]), (kept, seen))

    def test_paper_left_twice_is_kept_even_if_the_file_was_locked_when_it_was_found(self):
        with running([None, until_closed]) as (controller, store):
            store.change_leftover(add=parse_batch_csv(batch(2))[0])
            time.sleep(0.05)
            locked = PermissionError(13, "엑셀로 열어 둠")
            with mock.patch.object(storage_module, "replace_file", side_effect=locked):
                wait(controller, controller.submit_search("논문 2, 쉼표", h.VENUE, h.AUTHORS, "2026").id)
            self.assertEqual(left(store), ["논문 1"])
            time.sleep(0.05)
            controller.submit_batch(batch(2))  # 처음부터 다시 본다. 적힌 것은 그대로지만 적은 때가 바뀐다.
            controller.shutdown(10)
            self.assertEqual(left(store), ["논문 1", "논문 2"])

    def test_list_that_cannot_be_read_is_not_written_over(self):
        with running([]) as (_, store):
            rows = parse_batch_csv(batch(2))[0]
            store.change_leftover(add=rows[:1])
            store.leftover_path.write_bytes(store.leftover_path.read_text(encoding="utf-8-sig").encode("cp949"))  # 엑셀의 일반 'CSV'
            self.assertEqual(left(store), ["논문 1"])
            with mock.patch.object(Path, "read_bytes", side_effect=PermissionError(13, "잠김")):
                self.assertFalse(store.change_leftover(add=rows[1:]))
            self.assertEqual(left(store), ["논문 1"])
            self.assertTrue(store.change_leftover(add=rows[1:]))
            self.assertEqual(left(store), ["논문 1", "논문 2"])

    def test_same_title_by_other_authors_is_another_paper(self):
        with running([None, until_closed]) as (controller, store):
            rows = "".join(f"기조 강연,{h.VENUE},{name},2026\n" for name in ("홍길동", "김예시"))
            job_id = controller.submit_batch("title,venue,authors,year\n" + rows)[0].id
            while controller.job(job_id)["done"] < 1:
                time.sleep(0.01)
            controller.shutdown(10)
            self.assertEqual([row["authors"] for row in Store(store.data_dir).leftover()], [["김예시"]])

    def test_paper_found_on_its_own_is_not_searched_again(self):
        with running([None, "primary:incomplete", "primary:incomplete"]) as (controller, _):
            job_id = controller.submit_batch(batch(3))[0].id
            wait(controller, job_id)
            one = wait(controller, controller.submit_search("논문 2, 쉼표", h.VENUE, h.AUTHORS, "2026").id)
            controller.retry(job_id)
            job = wait(controller, job_id)
            self.assertEqual((states(job), FakeRun.seen[4:]), (["done"] * 3, ["논문 3, 쉼표"]))
            self.assertEqual(job["items"][1]["run_id"], one["items"][0]["run_id"])

    def test_list_cleared_on_the_first_page_is_kept_again_when_continued(self):
        with running(["primary:incomplete", "primary:incomplete", until_closed]) as (controller, store):
            job_id = controller.submit_batch(batch(2))[0].id
            wait(controller, job_id)
            store.change_leftover(drop=store.leftover())
            controller.retry(job_id)
            controller.shutdown(10)
            self.assertEqual(left(store), ["논문 1", "논문 2"])

    def test_result_that_could_not_be_written_has_no_number(self):
        with running([OSError(28, "No space left on device")]) as (controller, _), \
                mock.patch.object(FakeRun, "abandon", lambda run, reason: failure_result(run.query, reason=reason, run={})):
            item = wait(controller, controller.submit_search(h.TITLE, h.VENUE, h.AUTHORS, "2026").id)["items"][0]
            self.assertEqual((item["state"], item["run_id"], item_text(item)), ("failed", "", "디스크가 가득 참"))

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
            self.assertIn(runner_module.LEFT_RUNNING, result["warnings"])
            self.assertTrue(controller.left_running())  # 창은 닫기 전에 Aside를 봐 달라고 알린다.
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
        self.assertEqual(usage_text(usage), ("2~4분, 0.30~0.50달러쯤 들어요", "같은 설정으로 한 지난 2편으로 어림했어요."))
        self.assertEqual(usage_text(usage, 30)[0], "1시간 20분~2시간, 9~15달러쯤 들어요")  # 여러 편이면 곱한다.
        unknown = recent_usage([*rows, row(200, None)], "m", "medium")
        self.assertIsNone(unknown["cost"])
        self.assertEqual(usage_text(unknown), ("2~4분쯤 들어요", "AI 모델의 사용료도 들어요.\n시간은 같은 설정으로 한 지난 3편으로 어림했어요."))
        for empty in (None, recent_usage(rows, "다른 모델", "medium")):
            self.assertNotRegex(" ".join(usage_text(empty)), r"\d")  # 기록이 없으면 숫자를 지어내지 않는다.

    def test_list_counts_what_a_person_should_look_at(self):
        good = h.full_result()
        self.assertEqual(summary(good, "x")["look"], 0)
        # 확인한 발표일의 근거 문장이 다시 연 페이지에 없으면 직접 볼 것이 하나 는다.
        seen = h.observations()
        seen["fields"]["location"] = h.claim("Busan", "event", [h.ev(h.EVENT_URL, "This sentence is not on the page", "official_event")])
        self.assertEqual(summary(h.full_result(seen, seen), "x")["look"], 1)

    def test_short_texts(self):
        self.assertEqual((elapsed_text(59.9), elapsed_text(61)), ("59초", "1분 1초"))
        self.assertEqual((problem_text("primary:out_of_credit"), problem_text("새로운 오류")), ("모델 잔액 부족", "새로운 오류"))
        self.assertEqual(item_text({"state": "running", "stage": "1차·2차 조사 중"}), "찾는 중")
        self.assertEqual((long_text(61), long_text(5400)), ("1분 1초", "1시간 30분"))
        self.assertEqual((span_text(20, 50), span_text(200, 200), span_text(600, 4000)), ("1분", "3분", "10분~1시간 10분"))
        # Aside를 쓸 수 없는 까닭마다 할 일이 다르다.
        self.assertIn("aside --version", " ".join(problem_of("aside_unavailable:aside_version_failed").steps))
        for code in ("aside_preflight_timeout", "aside_repl_failed", "aside_repl_timeout"):
            self.assertIn("껐다가 다시 켜", " ".join(problem_of(f"aside_unavailable:{code}").steps))

    def test_skipped_lines_stay_short(self):
        head, good = "title,venue,authors,year\n", "논문,학회 2026,홍길동,2026\n"
        for line, told in ((",학회 2026,홍길동,2026\n", "논문 제목을 적어 주세요."), ("논문,,홍길동,2026\n", "학술대회 이름을 적어 주세요."),
                           ("논문,학회,,2026\n", "저자를 한 명 이상 적어 주세요."),
                           (f"논문,학회,홍길동,{'가' * 300}\n", "연도를 4자리로 적어 주세요."),  # 칸이 밀려 연도 칸에 긴 글이 든 줄
                           ("논문,학회,홍길동,2025 2026\n", "연도를 하나만 적어 주세요.")):
            self.assertEqual([file_problem(error) for error in parse_batch_csv(head + good + line)[1]], [(3, told, 0)])
        errors = parse_batch_csv(head + good * 350 + "\n")[1]
        self.assertEqual([file_problem(error) for error in errors], [(202, "한 번에 200편까지만 돼요. 이 줄부터는 다른 파일로 나눠 주세요.", 150)])
        for text, told in (("제목만\nx\n", (1, "첫 줄에 칸 이름이 없어요")), ("PK\x03\x04", (0, "엑셀 파일은 바로 읽지 못해요")), ("", (0, "파일이 비어 있어요."))):
            number, said, _ = file_problem(parse_batch_csv(text)[1][0])
            self.assertEqual((number, said[:len(told[1])]), told)


if __name__ == "__main__":
    unittest.main()
