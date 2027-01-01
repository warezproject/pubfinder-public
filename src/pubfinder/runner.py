"""한 건 실행 흐름.

1. 입력으로 1차·2차 조사 지시문을 만든다. 본문은 Aside 계정 폴더의 `artifacts/cpf/<run_id>/<역할>/instructions.txt`에
   쓰고(실행 기록에도 사본), 세션에는 그 파일을 읽으라는 짧은 지시만 보낸다(설정 `instructions_file`, host가 local일 때).
   Aside 2.x 세션은 정해진 폴더(계정 폴더·문서·다운로드) 밖 파일을 읽지 못해 계정 폴더에 둔다. 세션이 끝나면 지운다.
   대조 지시문은 그대로 보낸다.
2. Aside 세션 두 개를 동시에 돌린다. 서로의 답은 보지 못한다. 결과는 세션 폴더의 JSON 파일로 받는다.
3. 2차 조사가 원문 근거를 하나도 남기지 않았으면 같은 지시로 한 번 다시 돌린다.
4. 두 결과의 근거 주소를 Aside 브라우저로 다시 열어 인용이 원문에 있는지 본다.
   그 전에, 한쪽 조사만 값을 낸 항목이 있으면(설정 `confirmation`) 근거 위치만 주고 값은 알려 주지 않는 세 번째 세션이
   같은 자리를 다시 읽는다. 이 세션이 실패해도 조사는 그대로 이어진다.
5. 웹을 쓰지 않는 Aside 세션 하나가 두 결과를 항목별로 대조한다. 답의 형식이 틀리면 한 번 다시 대조하고, 그래도 답을 못 얻으면 문자열 일치 정책으로 판정한다.
   확인 조사를 했으면 값을 낸 쪽 관찰과 확인 보고를 한 번 더 대조한다.
6. 판정해 결과 JSON을 돌려준다.

실행 기록은 `out_dir/<run_id>/`에 남는다(지시문, 세션 실행 기록, 세션 기록 사본, 결과 파일, 캡처 요약).
차단 화면 사본은 남기지 않고, 받은 원문 본문은 `keep_captures`일 때만 남긴다.
"""

from __future__ import annotations

import contextlib
import json
import re
import shutil
import threading
import time
import uuid
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator

from . import __version__
from .aside import transcript
from .aside.capture import Capturer
from .aside.client import AsideClient
from .aside.settings import AsideSettings
from .confirmation import confirmation_hints, confirmation_targets, has_targets, one_sided_composite
from .files import replace_file
from .output import build_result, failure_result
from .prompts import (
    INSTRUCTIONS_FILE,
    UNREADABLE_MARKER,
    build_confirmation_prompt,
    build_pointer_prompt,
    build_primary_prompt,
    build_review_prompt,
    with_common_rules,
)
from .query import Query
from .quotes import capture_summary
from .reconcile import build_reconcile_prompt, first_json_object, parse_reconcile
from .results import (
    evidence_urls,
    has_evidence,
    parse_confirmation_result,
    parse_primary_result,
    parse_review_result,
)
from .sources import DEFAULT_EXCLUDED_DOMAINS
from .verdict import judge, make_bundle, report

RECONCILE_MIN_SECONDS = 30.0
# 확인 조사에 줄 최소 시간과, 그 뒤의 다시 열기·대조에 남겨 둘 시간(초). 모자라면 확인 조사를 건너뛴다.
CONFIRM_MIN_SECONDS = 120.0
CONFIRM_RESERVE_SECONDS = 180.0
LEFT_RUNNING = "Aside 세션을 멈추지 못했을 수 있습니다. Aside 앱에 남은 작업이 있으면 직접 멈추세요."
RUN_ID = re.compile(r"\d{8}T\d{6}-[0-9a-f]{8}")
# 조사가 남긴 결과 파일을 읽지 못했을 때의 오류. 모델이 쓴 글이라 정한 꼴(`ResultError`)에서 어떻게든 벗어날 수 있다.
UNREADABLE = (OSError, ValueError, TypeError)


@dataclass(frozen=True)
class RunOptions:
    out_dir: Path = Path("pubfinder-runs")
    korean_place_as_korea: bool = True
    excluded_domains: tuple[str, ...] = DEFAULT_EXCLUDED_DOMAINS
    # 한 건 전체 상한(초). 세션 실행·재시도·다시 열기·대조가 모두 이 안에서 돈다.
    run_deadline: float = 3600.0
    keep_captures: bool = False
    # 한쪽 조사만 찾은 항목을 세 번째 세션으로 확인한다. 끄면 세션 두 개로만 조사한다.
    confirmation: bool = True
    extra: dict = field(default_factory=dict)


def _write(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=1, default=str), encoding="utf-8", errors="replace")


class _Halt:
    """세션과 다시 열기를 멈추는 신호. 사용자가 켜는 취소 신호와, 안에서 난 오류로 켜는 신호를 함께 본다.

    안에서 난 오류로 사용자의 취소 신호를 켜면, 그 신호를 함께 쓰는 여러 건 조사의 남은 논문까지 취소된다.
    """

    def __init__(self, cancel: threading.Event) -> None:
        self._cancel, self._error = cancel, threading.Event()

    def is_set(self) -> bool:
        return self._cancel.is_set() or self._error.is_set()

    def set(self) -> None:
        self._error.set()


class Run:
    def __init__(self, query: Query, settings: AsideSettings, options: RunOptions, *,
                 client: AsideClient | None = None, resolve: Callable[..., Any] | None = None,
                 cancel: threading.Event | None = None,
                 progress: Callable[[str], None] | None = None) -> None:
        self.query = query
        # 화면에 보일 진행 단계(한국어 한 줄). 화면 없이 돌릴 때는 아무것도 하지 않는다.
        self._progress_callback = progress
        self.settings = settings
        self.options = options
        self.client = client or AsideClient(settings)
        # 사용자가 켜는 취소 신호. 이 클래스는 읽기만 하고, 안에서 멈출 때는 `halt`를 켠다.
        self.cancel = cancel or threading.Event()
        self.halt = _Halt(self.cancel)
        self.capturer = Capturer(self.client, resolve=resolve, cancel=self.halt)
        self.run_id = f"{time.strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:8]}"
        self.review_run_id = str(uuid.uuid4())
        self.dir = Path(options.out_dir) / self.run_id
        self.clock = self.client.clock
        self.started = self.clock()
        self.deadline = self.started + float(options.run_deadline)
        self.sessions: dict[str, str] = {}
        self.records: dict[str, dict] = {}
        self.warnings: list[str] = []
        # 단계마다 걸린 시간(초). 결과의 run.stages에 남긴다.
        self.stages: dict[str, float] = {}
        self._lock = threading.Lock()

    def progress(self, stage: str) -> None:
        if self._progress_callback is not None:
            try:
                self._progress_callback(stage)
            except Exception:  # noqa: BLE001 - 진행 표시 오류가 조사를 멈추지 않게 한다.
                pass

    @contextmanager
    def _stage(self, name: str) -> Iterator[None]:
        began = self.clock()
        try:
            yield
        finally:
            self.stages[name] = round(self.stages.get(name, 0.0) + self.clock() - began, 1)

    # 세션 -----------------------------------------------------------------------------------------------------

    def result_relpath(self, role: str) -> str:
        return f"artifacts/cpf/{self.run_id}/{role}/result.json"

    def remaining(self) -> float:
        return self.deadline - self.clock()

    def instructions_path(self, role: str) -> Path:
        """세션이 읽을 지시 파일. Aside 2.x 세션이 읽을 수 있는 계정 폴더 아래, 이 실행·역할 전용 경로다."""
        return self.settings.account_directory() / "artifacts" / "cpf" / self.run_id / role / INSTRUCTIONS_FILE

    def _to_send(self, role: str, exec_dir: Path, prompt: str, from_file: bool) -> tuple[str, Path | None]:
        """세션에 보낼 지시와, 세션이 끝나면 지울 지시 파일.

        `from_file`이면 본문을 계정 폴더의 파일로 쓰고 그 파일을 읽으라는 짧은 지시를 돌려준다. 세션이 이 PC의 파일을
        읽어야 하므로 host가 local일 때만 그렇게 한다. 대체 모델로 다시 돌 때도 같은 파일을 읽는다.
        파일을 쓰지 못하면(계정 폴더가 없는 등) 지시문 전체를 보낸다.
        """
        full = with_common_rules(prompt)
        if not (from_file and self.settings.instructions_file and self.settings.host == "local"):
            return full, None
        exec_dir.mkdir(parents=True, exist_ok=True)
        (exec_dir / INSTRUCTIONS_FILE).write_text(full, encoding="utf-8")
        path = self.instructions_path(role)
        if not self.settings.account_directory().is_dir():
            return full, None
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(full, encoding="utf-8")
        except OSError:
            return full, None
        return build_pointer_prompt(self.query.source_input(), run_id=self.run_id,
                                    instructions_path=path.resolve().as_posix(),
                                    instructions_chars=len(full)), path

    @staticmethod
    def _remove_instructions(path: Path | None) -> None:
        """이 실행이 계정 폴더에 쓴 지시 파일 하나만 지우고, 비게 된 이 실행의 역할 폴더를 지운다."""
        if path is None:
            return
        try:
            path.unlink(missing_ok=True)
            path.parent.rmdir()
        except OSError:
            pass

    def _session(self, role: str, prompt: str, *, timeout: float, expect_result: bool = True,
                 from_file: bool = False) -> dict[str, Any]:
        """세션 하나를 돌리고 기록·결과 파일을 모은다. 대조 세션은 결과 파일 없이 마지막 답으로 끝난다."""
        exec_dir = self.dir / f"exec-{role}"
        timeout = min(timeout, self.remaining())
        if timeout <= 0 or self.halt.is_set():
            record = {"termination": "deadline" if timeout <= 0 else "cancelled", "session_id": ""}
            collected = {"transcript": transcript.summarize(None), "result_file": ""}
        else:
            def remember(session_id: str) -> None:
                with self._lock:
                    self.sessions[role] = session_id

            # 한도·잔액·연결 문제로 거절되면 설정의 대체 모델로 한 번 다시 돈다(record의 fallback_from에 처음 시도).
            to_send, instructions = self._to_send(role, exec_dir, prompt, from_file)
            try:
                record, collected = self.client.run_session(to_send, exec_dir, self.result_relpath(role),
                                                            timeout=timeout, on_session=remember, cancel=self.halt)
            finally:
                self._remove_instructions(instructions)
        summary = collected.get("transcript") or {}
        outcome = {"role": role, "record": record, "result_file": collected.get("result_file") or "",
                   "result_source": collected.get("result_source") or "", "transcript": summary,
                   "failure": transcript.failure_status(record, summary)}
        if expect_result and not outcome["failure"] and not outcome["result_file"]:
            unreadable = UNREADABLE_MARKER in str(summary.get("final_text") or "")
            outcome["failure"] = "instructions_unreadable" if unreadable else "result_missing"
        outcome["stdout"] = transcript.read_text(Path(record.get("exec_dir") or exec_dir) / "stdout.txt")[-20000:]
        with self._lock:
            self.records[role] = {
                "model": record.get("model", self.settings.model), "fallback_from": record.get("fallback_from"),
                "session_id": record.get("session_id", ""), "termination": record.get("termination"),
                "error_type": record.get("error_type", ""), "exit_code": record.get("exit_code"), "elapsed_seconds": record.get("elapsed_seconds"),
                "failure": outcome["failure"], "result_source": outcome["result_source"],
                "models": summary.get("models"), "providers": summary.get("providers"),
                "model_verification": summary.get("model_verification"), "usage": summary.get("usage"),
                "transcript_source": summary.get("source"),
                "errors": summary.get("errors"), "error_kind": summary.get("error_kind"),
                "tool_calls": len(summary.get("tool_calls") or []),
            }
            if record.get("left_running") and LEFT_RUNNING not in self.warnings:
                self.warnings.append(LEFT_RUNNING)
        _write(exec_dir / "record.json", record)
        return outcome

    def _sessions(self, steps: list[tuple[str, str]], timeout: float, *, expect_result: bool = True,
                  from_file: bool = False) -> dict[str, dict]:
        pool = ThreadPoolExecutor(max_workers=len(steps), thread_name_prefix="cpf-session")
        try:
            futures = {role: pool.submit(self._session, role, prompt, timeout=timeout, expect_result=expect_result,
                                         from_file=from_file)
                       for role, prompt in steps}
            pending = set(futures.values())
            while pending:
                # 짧게 끊어 기다린다. 끝까지 한 번에 기다리면 Windows에서 Ctrl+C를 세션이 끝난 뒤에야 듣는다.
                done, pending = wait(pending, timeout=0.5, return_when=FIRST_COMPLETED)
                if any(future.result()["role"] == "primary" and future.result()["failure"] for future in done):
                    self.halt.set()  # 1차 조사를 못 쓰면 2차 조사의 결과도 쓸 곳이 없다. 사용료가 더 들지 않게 멈춘다.
            return {role: future.result() for role, future in futures.items()}
        except BaseException:
            # Ctrl+C 등. 세션 감독 쪽이 1초 안에 보고 자기 세션을 멈추게 한 뒤 끝나기를 기다린다.
            self.halt.set()
            raise
        finally:
            pool.shutdown(wait=True)

    def stop_all(self) -> list[str]:
        stopped = []
        for session_id in list(self.sessions.values()):
            try:
                if self.client.stop_if_running(session_id):
                    stopped.append(session_id)
            except Exception:  # noqa: BLE001 - 정리 단계의 오류가 원래 오류를 가리지 않게 한다.
                continue
        return stopped

    # 흐름 -----------------------------------------------------------------------------------------------------

    def _run_info(self, preflight: dict | None = None) -> dict:
        return {
            "run_id": self.run_id, "program_version": __version__, "out_dir": str(self.dir),
            "aside_version": (preflight or {}).get("version", ""), "model": self.settings.model,
            # 대체 모델로 바꿨으면 {"from", "to", "reason", "message"}. 세션마다 쓴 모델은 sessions.<역할>.model.
            "model_fallback": self.client.fallback,
            "effort": self.settings.effort, "account": self.settings.account, "host": self.settings.host,
            "elapsed_seconds": round(self.clock() - self.started, 3), "stages": dict(self.stages),
            "sessions": dict(self.records),
            "settings": {"korean_place_as_korea": self.options.korean_place_as_korea,
                         "excluded_domains": list(self.options.excluded_domains),
                         "run_deadline": self.options.run_deadline, "confirmation": self.options.confirmation},
        }

    def _finish(self, result: dict) -> dict:
        # 다 쓴 뒤에 이름을 바꿔, 목록을 읽는 쪽이 쓰다 만 파일을 보지 않게 한다.
        path = self.dir / "result.json"
        temporary = path.with_suffix(".tmp")
        _write(temporary, result)
        try:
            replace_file(temporary, path)
        except PermissionError:
            # 다른 프로그램이 새 파일을 계속 열고 있다. 끝낸 조사를 잃지 않게 제자리에 바로 쓴다.
            _write(path, result)
            with contextlib.suppress(OSError):
                temporary.unlink()
        self._cleanup_account_artifacts()
        return result

    def abandon(self, reason: str) -> dict:
        """실행이 스스로 끝맺지 못했을 때(뜻밖의 오류, 프로그램을 닫음) 끝내지 못했다는 결과를 남긴다. 이미 쓴 결과는 그대로 둔다."""
        result = failure_result(self.query, reason="cancelled" if self.cancel.is_set() else reason, run=self._run_info(),
                                warnings=self.warnings)
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            with (self.dir / "result.json").open("x", encoding="utf-8", errors="replace") as file:
                json.dump(result, file, ensure_ascii=False, indent=1, default=str)
        except FileExistsError:
            pass
        except OSError:  # 디스크가 가득 차면 빈 파일만 생긴다. 남겨 두면 결과가 있는 줄 안다.
            with contextlib.suppress(OSError):
                (self.dir / "result.json").unlink()
        self._cleanup_account_artifacts()
        return result

    def _cleanup_account_artifacts(self) -> None:
        """계정 폴더의 이 실행 전용 폴더(`artifacts/cpf/<run_id>`)를 지운다.

        Aside 2.x 세션은 상대 경로(`./artifacts/…`)를 계정 폴더 기준으로 풀기도 해서 결과 파일·받은 PDF가 여기에 남는다.
        결과 파일은 이미 실행 기록(`exec-<역할>/session/result.json`)에 복사했다. 이 실행 ID 폴더 말고는 건드리지 않는다.
        """
        if not RUN_ID.fullmatch(self.run_id):
            return
        root = (self.settings.account_directory() / "artifacts" / "cpf").resolve()
        folder = root / self.run_id
        if folder.is_symlink() or not folder.is_dir() or folder.resolve().parent != root:
            return
        shutil.rmtree(folder, ignore_errors=True)

    def _note_fallback(self) -> None:
        fallback = self.client.fallback
        if fallback:
            why = transcript.REFUSAL_TEXT.get(fallback.get("reason", ""), "공급자 거절")
            note = (f"{fallback['from']} 모델을 쓸 수 없어({why}) 대체 모델 {fallback['to']}로 바꿔 조사했습니다"
                    f"({fallback['message']}).")
            if note not in self.warnings:
                self.warnings.append(note)

    def _fail(self, reason: str, preflight: dict | None = None, partial: dict | None = None) -> dict:
        if self.cancel.is_set():
            # 취소하면 세션이 덜 끝난 채 멈춰 시간 초과와 같은 사유가 된다. 사용자가 멈춘 것으로 적는다.
            reason = "cancelled"
        self._note_fallback()
        return self._finish(failure_result(self.query, reason=reason, run=self._run_info(preflight),
                                           warnings=self.warnings, partial=partial))

    def execute(self) -> dict:
        try:
            return self._execute()
        except BaseException:
            self.halt.set()
            self.stop_all()
            raise

    def _execute(self) -> dict:
        self.dir.mkdir(parents=True, exist_ok=True)
        source, fingerprint = self.query.source_input(), self.query.fingerprint()
        options = self.options
        _write(self.dir / "request.json", {"query": source, "input_fingerprint": fingerprint,
                                           "review_run_id": self.review_run_id, **self._run_info()})
        self.progress("앞에서 취소한 조사를 마무리하는 중" if self.client.finishing() else "Aside 준비 확인 중")
        with self._stage("prepare"):
            preflight = self.client.preflight(self.halt)
            _write(self.dir / "preflight.json", preflight)
            if preflight.get("status") != "ready":
                return self._fail(f"aside_unavailable:{preflight.get('reason', '')}", preflight)
            if not self.settings.profile:
                profile = self.client.discover_profile(self.halt)
                if profile:
                    self.client.settings = self.settings = _replace(self.settings, profile=profile)
        common = {"korean_place_as_korea": options.korean_place_as_korea,
                  "excluded_domains": options.excluded_domains}
        primary_prompt = build_primary_prompt(source, fingerprint, run_id=self.run_id,
                                              result_path="./" + self.result_relpath("primary"), **common)

        def review_prompt(role: str) -> str:
            return build_review_prompt(source, self.review_run_id, run_id=self.run_id,
                                       result_path="./" + self.result_relpath(role), **common)

        self.progress("1차·2차 조사 중")
        with self._stage("research"):
            outcomes = self._sessions([("primary", primary_prompt), ("review", review_prompt("review"))],
                                      self.settings.research_timeout, from_file=True)
        first = outcomes["primary"]
        if first["failure"]:
            return self._fail(f"primary:{first['failure']}", preflight)
        try:
            primary = parse_primary_result(Path(first["result_file"]).read_bytes(), run_id=self.run_id,
                                           input_fingerprint=fingerprint, excluded=options.excluded_domains)
        except UNREADABLE as exc:
            return self._fail(f"primary:invalid_result:{exc}", preflight)
        self.warnings += [f"1차 결과: {note}" for note in primary["notes"]]
        second = outcomes["review"]
        review, review_role, retry = self._review(second, review_prompt)
        if review is None:
            return self._fail(f"review:{retry.get('status') or second['failure']}", preflight,
                              partial={"primary": primary})
        primary_report = report("primary", primary["observations"], run_id=self.run_id,
                                session_id=self.sessions.get("primary", ""))
        review_report = report("review", review["observations"], run_id=self.run_id,
                               session_id=self.sessions.get(review_role, ""), review_run_id=self.review_run_id)
        with self._stage("confirm"):
            confirmation, confirm_note = self._confirm(source, primary["outcome"], primary_report, review_report)
        if self.cancel.is_set():
            return self._fail("cancelled", preflight, partial={"primary": primary})
        reports = [primary_report, review_report, *([confirmation["report"]] if confirmation else [])]
        urls = _capture_order(reports, confirmation)
        self.progress(f"근거 주소 {min(len(urls), 20)}개 다시 여는 중")
        with self._stage("reopen"):
            captures = self.capturer.capture_all(urls, deadline=self.deadline, clock=self.clock)
        if self.cancel.is_set():
            return self._fail("cancelled", preflight, partial={"primary": primary})
        summary = capture_summary(reports, captures)
        self._save_captures(captures, summary)
        self.progress("두 조사 대조 중")
        with self._stage("reconcile"):
            decisions, reconcile_status = self._reconcile(source, primary["outcome"], primary_report, review_report)
        if self.cancel.is_set() and (decisions is None or confirmation):
            # 대조를 끝내지 못하면 글자가 같은 값만 남아 덜 찾은 결과가 된다. 그런 결과를 남기지 않는다.
            return self._fail("cancelled", preflight, partial={"primary": primary})
        if confirmation and decisions is not None:
            self.progress("확인 조사 대조 중")
            composite = one_sided_composite(primary_report, review_report, confirmation["targets"],
                                            year=str(source.get("year") or ""))
            with self._stage("reconcile_confirm"):
                confirmation["reconcile"], confirm_note["reconcile_status"] = self._reconcile(
                    source, primary["outcome"], composite, confirmation["report"], role="reconcile-confirm")
            if self.cancel.is_set() and confirmation["reconcile"] is None:
                return self._fail("cancelled", preflight, partial={"primary": primary})
            if confirmation["reconcile"] is None:
                self.warnings.append("확인 조사의 대조 답을 쓰지 못해 한쪽만 찾은 항목은 채택하지 않았습니다"
                                     f"({confirm_note['reconcile_status']}).")
        bundle = make_bundle(source, outcome=primary["outcome"], review_run_id=self.review_run_id,
                             primary=primary_report, review=review_report, captures=summary, reconcile=decisions,
                             korean_place_as_korea=options.korean_place_as_korea,
                             excluded_domains=tuple(options.excluded_domains), confirmation=confirmation)
        verdict = judge(bundle)
        if reconcile_status != "parsed":
            self.warnings.append(f"대조 답을 쓰지 못해 문자열 일치 정책으로 판정했습니다({reconcile_status}).")
        blocked = [item["url"] for item in summary if item["status"] == "blocked"]
        if blocked:
            self.warnings.append(f"차단돼 다시 열지 못한 근거 주소 {len(blocked)}개가 있습니다.")
        self._note_fallback()
        run = {**self._run_info(preflight), "reconcile_status": reconcile_status, "review_retry": retry,
               "confirmation": confirm_note,
               "primary_outcome_reason": primary["reason"], "trail": primary["trail"]}
        return self._finish(build_result(self.query, bundle=bundle, verdict=verdict, run=run, captures=summary,
                                         warnings=self.warnings))

    def _review(self, second: dict, review_prompt: Callable[[str], str]) -> tuple[dict | None, str, dict]:
        """2차 결과를 읽는다. 원문 근거가 하나도 없으면 같은 입력으로 한 번 다시 조사한다."""
        retry: dict[str, Any] = {}
        review = None
        if not second["failure"]:
            try:
                review = parse_review_result(Path(second["result_file"]).read_bytes(), run_id=self.run_id,
                                             review_run_id=self.review_run_id,
                                             excluded=self.options.excluded_domains)
            except UNREADABLE as exc:
                retry["status"] = f"invalid_result:{exc}"
                return None, "review", retry
        else:
            return None, "review", {"status": second["failure"]}
        if has_evidence(review["observations"]):
            self.warnings += [f"2차 결과: {note}" for note in review["notes"]]
            return review, "review", retry
        # 원문을 하나도 열지 않고 끝난 확인은 1차가 확인한 값까지 막는다. 한 번만 다시 확인한다.
        retry = {"reason": "review_without_evidence"}
        self.progress("2차 조사를 다시 하는 중")
        with self._stage("review_retry"):
            outcome = self._sessions([("review-retry", review_prompt("review-retry"))],
                                     self.settings.research_timeout, from_file=True)["review-retry"]
        if outcome["failure"]:
            retry["status"] = outcome["failure"]
            return review, "review", retry
        try:
            retried = parse_review_result(Path(outcome["result_file"]).read_bytes(), run_id=self.run_id,
                                          review_run_id=self.review_run_id, excluded=self.options.excluded_domains)
        except UNREADABLE as exc:
            retry["status"] = f"invalid_result:{exc}"
            return review, "review", retry
        retry.update(status="completed", has_evidence=has_evidence(retried["observations"]))
        self.warnings += [f"2차 재조사 결과: {note}" for note in retried["notes"]]
        return retried, "review-retry", retry

    def _confirm(self, source: dict, outcome: str, primary: dict, review: dict) -> tuple[dict | None, dict]:
        """한쪽만 찾은 항목의 같은 자리 확인 조사. (판정 묶음에 넣을 확인 기록, 실행 기록에 남길 메모).

        실패하거나 건너뛰면 기록은 None이고, 조사는 두 보고만으로 이어진다.
        """
        targets = confirmation_targets(primary, review)
        note: dict[str, Any] = {"status": "not_needed", "targets": targets}
        timeout = min(self.settings.research_timeout, self.remaining() - CONFIRM_RESERVE_SECONDS)
        if not self.options.confirmation:
            note["status"] = "disabled"
        elif not has_targets(targets):
            pass
        elif outcome == "not_found":
            note["status"] = "skipped_not_found"
        elif self.halt.is_set():
            note["status"] = "cancelled"
        elif timeout < min(CONFIRM_MIN_SECONDS, self.settings.research_timeout):
            note["status"] = "skipped_deadline"
        else:
            count = len(targets["fields"]) + int(targets["identity"])
            self.progress(f"한쪽만 찾은 항목 {count}개 확인 조사 중")
            hints = confirmation_hints(primary, review, targets)
            confirmation_run_id = str(uuid.uuid4())
            prompt = build_confirmation_prompt(
                source, confirmation_run_id, run_id=self.run_id, result_path="./" + self.result_relpath("confirm"),
                targets=targets, hints=hints, korean_place_as_korea=self.options.korean_place_as_korea,
                excluded_domains=self.options.excluded_domains)
            done = self._sessions([("confirm", prompt)], timeout, from_file=True)["confirm"]
            note["status"] = done["failure"]
            if not done["failure"]:
                try:
                    parsed = parse_confirmation_result(
                        Path(done["result_file"]).read_bytes(), run_id=self.run_id,
                        confirmation_run_id=confirmation_run_id, excluded=self.options.excluded_domains)
                except UNREADABLE as exc:
                    note["status"] = f"invalid_result:{exc}"
                else:
                    note["status"] = "completed"
                    self.warnings += [f"확인 조사 결과: {item}" for item in parsed["notes"]]
                    return {"run_id": confirmation_run_id, "targets": targets, "hints": hints,
                            "report": report("confirm", parsed["observations"], run_id=self.run_id,
                                             session_id=self.sessions.get("confirm", "")),
                            "reconcile": None}, note
            if not self.cancel.is_set():  # 취소한 결과에는 확인한 값이 없다.
                self.warnings.append(f"확인 조사를 끝내지 못해 한쪽만 찾은 항목은 채택하지 않았습니다({note['status']}).")
        return None, note

    def _reconcile(self, source: dict, outcome: str, primary_report: dict, review_report: dict,
                   role: str = "reconcile") -> tuple[dict | None, str]:
        """두 보고의 대조. `role`이 reconcile-confirm이면 합성 보고와 확인 보고를 비교한다. 기록은 `<role>.json`."""
        try:
            prompt = build_reconcile_prompt(source, primary_report, review_report, primary_outcome=outcome,
                                            korean_place_as_korea=self.options.korean_place_as_korea,
                                            confirmation=role == "reconcile-confirm")
        except ValueError as exc:
            _write(self.dir / f"{role}.json", {"status": str(exc)})
            return None, str(exc)
        timeout = min(self.settings.reconcile_timeout, self.remaining())
        if timeout < RECONCILE_MIN_SECONDS:
            _write(self.dir / f"{role}.json", {"status": "skipped_deadline"})
            return None, "skipped_deadline"
        record: dict[str, Any] = {"timeout_seconds": timeout}
        decisions, status, text = self._reconcile_once(role, prompt, timeout)
        if status.startswith("invalid:"):
            record["final_text"] = text[:4000]
            timeout = min(self.settings.reconcile_timeout, self.remaining())
            if timeout >= RECONCILE_MIN_SECONDS and not self.halt.is_set():
                # 형식만 틀린 답은 같은 지시로 한 번 더 받는다. 또 틀리면 처음 사유로 문자열 일치 정책에 넘긴다.
                self.progress("두 조사를 다시 대조 중")
                record["first_failure"] = status
                decisions, retry_status, text = self._reconcile_once(f"{role}-retry", prompt, timeout)
                record["retry_status"] = retry_status
                if decisions is not None:
                    status = retry_status
                elif text:
                    record["retry_final_text"] = text[:4000]
        record.update(status=status, decisions=decisions)
        _write(self.dir / f"{role}.json", record)
        return decisions, status

    def _reconcile_once(self, role: str, prompt: str, timeout: float) -> tuple[dict | None, str, str]:
        """대조 세션 하나. (결정, 상태, 읽은 답). 상태는 parsed, invalid:<사유>, failed:<사유>."""
        outcome = self._sessions([(role, prompt)], timeout, expect_result=False)[role]
        if outcome["failure"]:
            return None, f"failed:{outcome['failure']}", ""
        # 마지막 답은 세션 기록(2.x는 session inspect)에서 읽고, 못 읽으면 `aside exec` 표준출력(답만 나온다)에서 읽는다.
        text = str((outcome["transcript"] or {}).get("final_text") or "") or outcome["stdout"]
        try:
            return parse_reconcile(first_json_object(text)), "parsed", text
        except ValueError as exc:
            return None, f"invalid:{exc}", text

    def _save_captures(self, captures: dict[str, dict], summary: list[dict]) -> None:
        folder = self.dir / "captures"
        _write(folder / "summary.json", summary)
        if not self.options.keep_captures:
            return
        for capture in captures.values():
            body = capture.get("body")
            if capture.get("status") == "fetched" and isinstance(body, bytes):
                suffix = ".pdf" if body.startswith(b"%PDF") else ".html"
                (folder / f"{capture['sha256']}{suffix}").write_bytes(body)


def _capture_order(reports: list[dict], confirmation: dict | None) -> list[str]:
    """다시 열 주소의 순서. 한 건에 여는 주소 수에 상한이 있어, 확인 대상 항목과 같은 논문·행사연도 근거를 먼저 연다."""
    if not confirmation:
        return evidence_urls(*reports)
    names = set(confirmation["targets"]["fields"])
    first = [{**item, "fields": {k: v for k, v in item["fields"].items() if k in names}} for item in reports]
    return list(dict.fromkeys([*evidence_urls(*first), *evidence_urls(*reports)]))


def _replace(settings: AsideSettings, **changes: Any) -> AsideSettings:
    from dataclasses import replace

    return replace(settings, **changes)


def run_query(query: Query, settings: AsideSettings, options: RunOptions | None = None, **kwargs: Any) -> dict:
    """한 건 실행. 결과 JSON(dict)을 돌려주고 `out_dir/<run_id>/result.json`에도 남긴다."""
    run = Run(query, settings.check(), options or RunOptions(), **kwargs)
    try:
        return run.execute()
    except KeyboardInterrupt:
        run.abandon("cancelled")
        raise KeyboardInterrupt(*run.warnings) from None  # 세션을 멈추지 못했다는 주의를 부르는 쪽에 알린다.
