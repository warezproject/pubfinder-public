"""Aside CLI 호출. 세션 실행·감독·중지, 세션 기록 수집, REPL 실행, 사전 확인을 맡는다.

알아 둘 것
- 지시문은 표준 입력이 아니라 명령줄 인자로 넘긴다(Windows 명령줄 상한 32,767자). 모든 CLI 호출은 표준 입력을 닫는다
  (물려받은 표준 입력 파이프 때문에 CLI가 데몬에 닿기 전에 멈춘 기록이 있다, 2026-11-16).
- 세션 ID는 표준오류의 `created new session: <ID>` 줄에서 읽는다(2.x도 같다. `--json`을 쓰면 이 줄이 없어 쓰지 않는다).
- 결과는 표준출력이 아니라 세션 폴더(`artifacts/…`)에서 읽는다. 세션 폴더에 없으면 계정 폴더 아래 같은 경로를 본다.
- 세션을 띄우지 못해도 종료 코드가 0일 수 있다. 결과 파일이 없으면 세션 기록과 표준출력으로 사유를 가린다.
- 앱은 켜져 있는데 데몬이 준비되지 않은 동안에는 CLI를 부르지 않는다(`daemon_stuck`). 이때 CLI는 앱이 꺼진 줄 알고 이미 열린
  Aside를 또 열어 창이 쌓인다(2026-12-24~28 관측).
- 세션 기록: 1.x는 세션 폴더의 `messages.jsonl`, 2.x는 `aside session inspect --json`과 계정 DB(`state.db`)의 턴 기록.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import re
import shutil
import sqlite3
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable

from ..textutil import mend
from . import transcript
from .settings import AsideSettings

SESSION_LINE = re.compile(r"created new session:\s*([A-Za-z0-9_-]{4,64})")
SESSION_ID = re.compile(r"[A-Za-z0-9_-]{4,64}")
_NOT_RUNNING_MARKERS = ("isn't running", "is not running", "Start Aside Browser", "is not connected to the daemon")
_IDLE_STATES = {"idle", "interrupted", "errored", "absent", "unknown", "stopped", "completed", "archived"}
MAX_RESULT_BYTES = 5 * 1024 * 1024
# Windows 명령줄 상한은 32,767자다(따옴표 이스케이프 포함).
MAX_COMMAND_CHARS = 32000
READY_SCRIPT = "await listBrowserTabs(); console.log(JSON.stringify({cpf_ready: true}))"
# 데몬이 REPL 스크립트를 실행하면 표준오류(1.x는 표준출력)에 `[ok | 5ms]`·`[error | 5ms]` 꼬리표가 붙는다.
_DAEMON_REPLY = re.compile(r"\[(?:ok|error)\s*\|\s*\d+\s*ms\]")
# 데몬에 닿지 못하고 끝난 REPL은 잠시 뒤 한 번 더 한다(2026-11-16 관측: 앱 프로세스가 다시 뜨는 사이 11초 실패, 15초 뒤 정상).
NO_REPLY_RETRY_SECONDS = 15.0
_VERSION = re.compile(r"(\d+)\.\d+")
# 실행 중인 데몬의 판을 읽는다(Windows, 이 PC의 Aside만).
_DAEMON_VERSION_SCRIPT = (
    "$d=@(Get-Process -Name aside-daemon -ErrorAction SilentlyContinue);"
    "if($d.Count -eq 1 -and $d[0].Path){(Get-Item -LiteralPath $d[0].Path).VersionInfo.ProductVersion}"
)

# 데몬이 듣는 포트. `/health`가 {"ready": true}면 준비된 것이다(2026-12-31 확인).
DAEMON_PORT = 21420
# 회복을 기다리다 실패하면 이 시간 동안은 근거 주소마다 다시 기다리지 않는다.
STUCK_RETRY_SECONDS = 120.0
# 세션이 끝났는지 보는 간격(초).
POLL_SECONDS = 1.0
# 세션 번호가 나오기 전에 멈추면 이 시간까지 번호를 기다린다. 번호를 모르면 세션을 멈추지 못해 사용료가 계속 들 수 있다.
SESSION_ID_WAIT_SECONDS = 10.0
# 취소한 세션의 CLI가 스스로 끝나기를 기다리는 시간(초). 시간 초과일 때는 `stop_timeout`을 쓴다.
CANCEL_EXIT_SECONDS = 5.0
# 중지가 실패해 한 번 더 할 때 기다리는 시간(초). 창을 닫을 때 기다리는 시간 안에 끝나게 짧게 둔다.
STOP_AGAIN_SECONDS = 5.0
# 비밀값으로 보이는 환경 변수 이름. Aside CLI·앱에 물려주지 않는다.
_SECRET_ENV_NAME = re.compile(r"(?:^|_)(?:PW|PWD|PASS|PASSWD|PASSWORD|SECRET|TOKEN|API_KEYS?|KEY)$", re.IGNORECASE)


class AsideDaemonStuck(OSError):
    """데몬이 준비되지 않아 CLI를 부르지 않았다. 부르는 쪽은 실행 실패(OSError)와 같게 다룬다."""


class AsideCancelled(OSError):
    """취소돼 답을 기다리지 않는다. 부르는 쪽은 실행 실패(OSError)와 같게 다룬다."""


# 취소한 뒤에도 뒤에서 끝나고 있는 일. 다음 조사는 이것이 끝난 뒤에 Aside를 쓴다.
_leftovers: list[threading.Thread] = []


def cancelled(cancel: Any) -> bool:
    return cancel is not None and cancel.is_set()


def interruptible(work: Callable[[], Any], cancel: Any = None) -> Any:
    """`work()`의 답을 기다리되 취소되면 바로 AsideCancelled를 낸다. `cancel`이 없으면 그대로 부른다.

    하던 일은 뒤에서 스스로 끝나게 둔다. 부른 Aside CLI를 죽이면 다시 열기 스크립트가 연 탭이 닫히지 않고 남는다.
    """
    if cancel is None:
        return work()
    if cancel.is_set():
        raise AsideCancelled("cancelled")
    answer: dict[str, Any] = {}

    def run() -> None:
        try:
            answer["value"] = work()
        except BaseException as exc:  # noqa: BLE001 - 기다리는 쪽에서 그대로 다시 낸다.
            answer["error"] = exc

    thread = threading.Thread(target=run, name="pubfinder-wait", daemon=True)
    thread.start()
    while thread.is_alive():
        thread.join(0.1)
        if cancel.is_set() and thread.is_alive():
            _leftovers.append(thread)
            raise AsideCancelled("cancelled")
    if "error" in answer:
        raise answer["error"]
    return answer["value"]


def child_environment() -> dict[str, str]:
    """Aside 프로세스에 물려줄 환경 변수. 이름이 비밀값 꼴인 것은 뺀다(Aside 자신의 `ASIDE_…`는 둔다)."""
    return {key: value for key, value in os.environ.items()
            if key.upper().startswith("ASIDE_") or not _SECRET_ENV_NAME.search(key)}


def _daemon_ready() -> bool:
    connection = http.client.HTTPConnection("127.0.0.1", DAEMON_PORT, timeout=5)
    try:
        connection.request("GET", "/health")
        return json.loads(connection.getresponse().read()).get("ready") is True
    except (OSError, http.client.HTTPException, ValueError, AttributeError):
        return False
    finally:
        connection.close()


def _browser_open() -> bool:
    """Aside 앱이 켜져 있으면 참. 켜져 있는 동안 프로필의 lockfile을 잡고 있어 다른 프로그램이 열지 못한다.

    프로세스 이름(CLI도 aside.exe다)이나 데몬 유무(앱이 데몬을 다시 띄우는 사이에는 없다)로는 알 수 없다.
    """
    local = os.getenv("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    try:
        with (Path(local) / "Aside" / "User Data" / "lockfile").open("rb"):
            return False  # 비정상 종료로 파일만 남았다
    except PermissionError:
        return True
    except OSError:
        return False


def _ready_reply(stdout: str) -> bool:
    for line in (stdout or "").split("\n"):
        line = line.strip()
        if line.startswith("{"):
            try:
                if json.loads(line).get("cpf_ready") is True:
                    return True
            except (ValueError, AttributeError):
                continue
    return False


def major(version: str) -> int | None:
    found = _VERSION.search(version or "")
    return int(found.group(1)) if found else None


def _not_running(result: Any) -> bool:
    text = transcript.clean(str(getattr(result, "stdout", "") or "") + "\n" + str(getattr(result, "stderr", "") or ""))
    return any(marker in text for marker in _NOT_RUNNING_MARKERS)


def _daemon_replied(result: Any) -> bool:
    text = transcript.clean(str(getattr(result, "stdout", "") or "") + "\n" + str(getattr(result, "stderr", "") or ""))
    return bool(_DAEMON_REPLY.search(text))


class AsideClient:
    def __init__(self, settings: AsideSettings, *, run: Callable[..., Any] = subprocess.run,
                 popen: Callable[..., Any] = subprocess.Popen, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], Any] = time.sleep) -> None:
        self.settings = settings
        self._run_process = run
        self._popen = popen
        self.clock = clock
        self.sleep = sleep
        self._launch_lock = threading.Lock()
        self._last_launch: float | None = None
        self._stuck_until = 0.0
        self._model_lock = threading.Lock()
        # 주 모델을 쓸 수 없어 대체 모델로 바꿨으면 {"from", "to", "reason", "message"}.
        # 이 클라이언트가 띄우는 다음 세션은 처음부터 대체 모델로 돈다.
        self.fallback: dict[str, str] | None = None

    def current_model(self) -> str:
        """새 세션에 쓸 모델. 대체 모델로 바꾼 뒤에는 대체 모델."""
        with self._model_lock:
            return self.fallback["to"] if self.fallback else self.settings.model

    def _fallback_for(self, failed_model: str, summary: dict[str, Any]) -> str:
        """공급자가 `failed_model`을 한도·잔액·연결 문제로 거절했으면 다시 돌릴 대체 모델. 아니면 빈 문자열."""
        wanted = self.settings.fallback_model.strip()
        reason = transcript.provider_refusal(summary)
        if not wanted or failed_model == wanted or not reason:
            return ""
        with self._model_lock:
            if self.fallback is None:
                errors = summary.get("errors") or [""]
                self.fallback = {"from": failed_model, "to": wanted, "reason": reason,
                                 "message": transcript.provider_message(errors[0])}
            return self.fallback["to"]

    # 짧은 명령 -------------------------------------------------------------------------------------------------

    def _run(self, args: list[str], timeout: float, cancel: Any = None) -> Any:
        def call() -> Any:
            # 판 읽기는 데몬에 닿지 않는다. 나머지는 데몬이 준비되지 않았으면 부르지 않는다.
            if args != ["--version"] and self.daemon_stuck():
                raise AsideDaemonStuck(transcript.DAEMON_UNRESPONSIVE)
            # 창 없는 exe에서 부를 때 콘솔 창이 깜빡이지 않게 한다(Windows가 아니면 0).
            return self._run_process(self.settings.command(*args), stdin=subprocess.DEVNULL, capture_output=True,
                                     text=True, encoding="utf-8", errors="replace", timeout=max(1.0, timeout),
                                     env=child_environment(), shell=False, check=False,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

        return interruptible(call, cancel)

    def _pause(self, seconds: float, cancel: Any = None) -> None:
        """`seconds`초 쉰다. 취소되면 0.5초 안에 돌아온다."""
        if cancel is None:
            self.sleep(seconds)
            return
        while seconds > 0 and not cancel.is_set():
            step = min(0.5, seconds)
            self.sleep(step)
            seconds -= step

    def finishing(self) -> bool:
        """앞에서 취소한 조사의 다시 열기가 아직 뒤에서 끝나고 있는가."""
        return any(thread.is_alive() for thread in _leftovers)

    def _wait_leftovers(self, cancel: Any = None) -> None:
        """앞에서 취소한 조사의 다시 열기가 아직 돌고 있으면 끝나기를 기다린다. Aside는 한 번에 한 건만 쓴다."""
        deadline = time.monotonic() + float(self.settings.capture_timeout)
        while self.finishing() and time.monotonic() < deadline and not cancelled(cancel):
            time.sleep(0.2)
        _leftovers[:] = [thread for thread in _leftovers if thread.is_alive()]

    def installed(self) -> bool:
        """실행할 수 있는 CLI가 있으면 참. 경로를 적었거나, 이름만 적어 PATH에서 찾는다."""
        return Path(self.settings.executable).is_file() or shutil.which(self.settings.executable) is not None

    def app_already_open(self) -> bool:
        """이 PC의 Aside 앱이 이미 켜져 있으면 참. 이때 앱을 또 실행하면 새 창이 열린다."""
        settings = self.settings
        return (settings.daemon_guard and os.name == "nt" and settings.host == "local" and not settings.launcher
                and self.installed() and _browser_open())

    def daemon_stuck(self) -> bool:
        """앱은 켜져 있는데 데몬이 준비되지 않았으면 참. 앱이 꺼져 있으면 막지 않는다."""
        return self.app_already_open() and not _daemon_ready()

    def wait_daemon(self, cancel: Any = None) -> bool:
        """데몬이 준비될 때까지 `autostart_wait`초까지 기다린다. CLI는 부르지 않는다. 준비되지 않으면 거짓."""
        if not self.daemon_stuck():
            return True
        if self.clock() < self._stuck_until:
            return False
        deadline = self.clock() + float(self.settings.autostart_wait)
        while self.clock() < deadline:
            if cancelled(cancel):
                return False
            self._pause(2.0, cancel)
            if not self.daemon_stuck():
                return True
        self._stuck_until = self.clock() + STUCK_RETRY_SECONDS
        return False

    def version(self, cancel: Any = None) -> str:
        try:
            result = self._run(["--version"], self.settings.preflight_timeout, cancel)
        except (OSError, subprocess.TimeoutExpired):
            return ""
        text = transcript.clean(result.stdout).strip()
        return text.splitlines()[0][:100] if result.returncode == 0 and text else ""

    def daemon_version(self, cancel: Any = None) -> str:
        """이 PC에서 돌고 있는 Aside 데몬의 판. 읽지 못하면(다른 PC의 Aside, 시험용 가짜 CLI 포함) 빈 문자열."""
        if os.name != "nt" or self.settings.host != "local" or self.settings.launcher:
            return ""
        try:
            result = interruptible(lambda: self._run_process(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _DAEMON_VERSION_SCRIPT],
                stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=15, shell=False, check=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)), cancel)
        except (OSError, subprocess.TimeoutExpired):
            return ""
        text = transcript.clean(str(result.stdout or "")).strip()
        return text.splitlines()[0][:100] if result.returncode == 0 and text else ""

    def discover_profile(self, cancel: Any = None) -> str:
        """연결된 브라우저 프로필이 정확히 하나일 때만 그 ID. 이름으로 추측하지 않는다."""
        if self.settings.profile:
            return self.settings.profile
        try:
            reply = self._run(["host", "profiles", "--host", self.settings.host], self.settings.preflight_timeout,
                              cancel)
        except (OSError, subprocess.TimeoutExpired):
            return ""
        ids = re.findall(r"^([a-f0-9-]{36})\s+.+\s+connected\s*$", transcript.clean(reply.stdout), re.MULTILINE)
        return ids[0] if reply.returncode == 0 and len(ids) == 1 else ""

    def _start_app(self) -> bool:
        app = Path(self.settings.app_path) if self.settings.app_path else None
        if app is None or not app.is_file():
            return False
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        try:
            self._popen([str(app)], env=child_environment(), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        close_fds=True, creationflags=flags)
        except OSError:
            return False
        return True

    def preflight(self, cancel: Any = None) -> dict[str, Any]:
        """CLI·계정 로그인·브라우저 연결을 확인한다. 설정에서 켠 경우에만 꺼진 Aside 앱을 한 번 시작한다.

        이미 켜진 앱은 새로 시작하지 않고 연결만 기다린다. 데몬이 준비되지 않았으면 CLI를 부르지 않고 회복을 기다린다.
        기다리는 동안 취소되면 사유가 `cancelled`다.
        """
        self._wait_leftovers(cancel)
        result = self._preflight(cancel)
        return {**result, "status": "unavailable", "reason": "cancelled"} if cancelled(cancel) else result

    def _preflight(self, cancel: Any) -> dict[str, Any]:
        settings = self.settings
        if not settings.launcher and not self.installed():
            return {"status": "unavailable", "reason": "aside_executable_missing"}
        version = self.version(cancel)
        if not version:
            return {"status": "unavailable", "reason": "aside_version_failed"}
        app_started = waiting = False
        self._stuck_until = 0.0
        deadline = self.clock() + settings.preflight_timeout
        while True:
            reason = ""
            before = self.clock()
            if not self.wait_daemon(cancel):
                return {"status": "unavailable", "reason": transcript.DAEMON_UNRESPONSIVE, "version": version,
                        "app_started": app_started}
            deadline += self.clock() - before
            try:
                account = self._run(["account", "status", "--account", settings.account],
                                    max(1.0, deadline - self.clock()), cancel)
            except subprocess.TimeoutExpired:
                reason = "aside_preflight_timeout"
            except AsideDaemonStuck:
                reason = transcript.DAEMON_UNRESPONSIVE
            except OSError as exc:
                return {"status": "unavailable", "reason": f"aside_launch_failed:{type(exc).__name__}"}
            else:
                if _not_running(account):
                    reason = "aside_not_running"
                elif account.returncode != 0 or not any(
                        settings.account in line.split() and "signed in" in line
                        for line in transcript.clean(account.stdout).splitlines()):
                    return {"status": "unavailable", "reason": "aside_account_not_signed_in", "version": version}
                else:
                    ready = self.repl(READY_SCRIPT, timeout=max(1.0, deadline - self.clock()), recover=False,
                                      cancel=cancel)
                    if _ready_reply(ready["stdout"]):
                        daemon = self.daemon_version(cancel)
                        if daemon and major(daemon) != major(version):
                            # CLI 2.x와 1.x 데몬이면 탭은 열려도 조사 세션이 브라우저에 붙지 못한다(2026-12-07 관측).
                            return {"status": "unavailable", "version": version, "daemon_version": daemon,
                                    "reason": "aside_daemon_version_mismatch:Aside 앱을 완전히 끄고 다시 켜세요"}
                        return {"status": "ready", "version": version, "daemon_version": daemon,
                                "account": settings.account, "host": settings.host, "app_started": app_started}
                    reason = ready["error"] or "aside_browser_unavailable"
            give_up = cancelled(cancel) or (
                self.clock() >= deadline if waiting else settings.host != "local" or not settings.autostart)
            if not give_up and not waiting:
                if not self.app_already_open():
                    app_started = self._start_app()
                    give_up = not app_started
                waiting = True
                deadline = self.clock() + settings.autostart_wait
            if give_up:
                if reason == "aside_not_running":
                    reason += ":Aside 브라우저를 켜고 다시 실행하세요"
                return {"status": "unavailable", "reason": reason, "version": version, "app_started": app_started}
            self._pause(5.0, cancel)

    # REPL -----------------------------------------------------------------------------------------------------

    def repl(self, script: str, *, timeout: float | None = None, recover: bool = True,
             cancel: Any = None) -> dict[str, Any]:
        """`aside repl` 한 번. {"stdout", "returncode", "error"}. 앱이 꺼진 것으로 보이면 사전 확인 뒤 한 번 더 한다."""
        timeout = float(timeout or self.settings.capture_timeout)
        retried = False
        if recover and not self.wait_daemon(cancel):
            return {"stdout": "", "returncode": None, "error": transcript.DAEMON_UNRESPONSIVE}
        for attempt in range(2):
            try:
                result = self._run(["repl", *self.settings.target_args(), script], timeout, cancel)
            except AsideCancelled:
                return {"stdout": "", "returncode": None, "error": "cancelled"}
            except subprocess.TimeoutExpired:
                return {"stdout": "", "returncode": None, "error": "aside_repl_timeout"}
            except AsideDaemonStuck:
                return {"stdout": "", "returncode": None, "error": transcript.DAEMON_UNRESPONSIVE}
            except OSError:
                return {"stdout": "", "returncode": None, "error": "aside_repl_launch_failed"}
            if attempt == 0 and result.returncode != 0:
                if recover and self.settings.autostart and _not_running(result):
                    if self.preflight(cancel).get("status") == "ready":
                        continue
                elif recover and not _not_running(result) and not _daemon_replied(result):
                    # 데몬이 스크립트를 받지 못했다(꼬리표 없음). 일시 실패로 보고 한 번만 더 한다.
                    retried = True
                    self._pause(NO_REPLY_RETRY_SECONDS, cancel)
                    continue
            break
        error = "" if result.returncode == 0 else ("aside_not_running" if _not_running(result) else "aside_repl_failed")
        out = {"stdout": transcript.clean(result.stdout), "returncode": result.returncode, "error": error}
        if retried:
            out["retried"] = "no_daemon_reply"
        return out

    # 세션 -----------------------------------------------------------------------------------------------------

    def _wait_launch_turn(self) -> float:
        interval = float(self.settings.launch_interval)
        if interval <= 0:
            return 0.0
        with self._launch_lock:
            now = self.clock()
            waited = 0.0
            if self._last_launch is not None and 0 <= now - self._last_launch < interval:
                waited = interval - (now - self._last_launch)
                self.sleep(waited)
                now = self.clock()
            self._last_launch = now
            return waited

    def exec_argv(self, prompt: str, model: str | None = None) -> list[str]:
        s = self.settings
        return s.command("exec", *s.target_args(), "--model", model or s.model, "--effort", s.effort,
                         "--speed", s.speed, prompt)

    def run_session(self, prompt: str, exec_dir: Path, result_relpath: str, *, timeout: float,
                    on_session: Callable[[str], None] | None = None,
                    cancel: Any = None) -> tuple[dict[str, Any], dict[str, Any]]:
        """세션 하나를 돌리고 기록·결과 파일을 모은다(record, collected).

        공급자가 한도·잔액·연결 문제로 모델을 거절했고 설정에 대체 모델이 있으면, 남은 시간 안에서 대체 모델로 한 번 다시 돌린다.
        다시 돌린 기록은 `exec_dir/fallback/`에 남고, record의 `fallback_from`에 처음 시도가 남는다.
        """
        started = self.clock()
        model = self.current_model()
        record = self.exec_session(prompt, exec_dir, timeout=timeout, on_session=on_session, cancel=cancel,
                                   model=model)
        collected = self.collect(record, exec_dir, result_relpath)
        if cancelled(cancel):
            return record, collected
        fallback = self._fallback_for(model, collected.get("transcript") or {})
        left = float(timeout) - (self.clock() - started)
        if not fallback or left <= 0:
            return record, collected
        first = {"model": model, "session_id": record.get("session_id", ""),
                 "errors": (collected.get("transcript") or {}).get("errors") or []}
        retry_dir = Path(exec_dir) / "fallback"
        record = self.exec_session(prompt, retry_dir, timeout=left, on_session=on_session, cancel=cancel,
                                   model=fallback)
        record["fallback_from"] = first
        return record, self.collect(record, retry_dir, result_relpath)

    def exec_session(self, prompt: str, run_dir: Path, *, timeout: float,
                     on_session: Callable[[str], None] | None = None,
                     cancel: Any = None, model: str | None = None) -> dict[str, Any]:
        """`aside exec` 하나를 실행하고 세션 ID·종료 상태를 기록한다. 시간 초과·취소면 이 세션만 멈춘다."""
        run_dir = Path(run_dir)
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "prompt.txt").write_text(prompt, encoding="utf-8")
        model = model or self.settings.model
        argv = self.exec_argv(prompt, model)
        command_chars = len(subprocess.list2cmdline(argv))
        record: dict[str, Any] = {
            "model": model,
            "exec_dir": str(run_dir),
            "command_chars": command_chars,
            "argv": argv[:-1] + ["<prompt.txt>"],
            "prompt_sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
            "prompt_chars": len(prompt),
            "started_at": time.time(),
            "session_id": "",
            "exit_code": None,
            "termination": "",
            "stop": None,
        }
        if os.name == "nt" and command_chars > MAX_COMMAND_CHARS:
            # 지시문은 명령줄 인자로만 넘길 수 있다. 상한을 넘으면 세션을 띄우지 않는다.
            record.update(termination="launch_failed", error_type="command_too_long", ended_at=time.time())
            return record
        started = self.clock()
        deadline = started + max(1.0, float(timeout))
        record["launch_wait_seconds"] = round(self._wait_launch_turn(), 3)
        ready = self.wait_daemon(cancel)
        if not ready or cancelled(cancel):
            # 기다리는 사이에 취소됐으면 세션을 띄우지 않는다.
            record.update(termination="cancelled" if cancelled(cancel) else "launch_failed", ended_at=time.time(),
                          error_type="" if ready else transcript.DAEMON_UNRESPONSIVE)
            return record
        stdout_path, stderr_path = run_dir / "stdout.txt", run_dir / "stderr.txt"

        def find_session() -> None:
            if not record["session_id"]:
                found = SESSION_LINE.search(transcript.clean(transcript.read_text(stderr_path)))
                if found:
                    record["session_id"] = found.group(1)
                    if on_session is not None:
                        on_session(record["session_id"])

        with stdout_path.open("wb") as stdout, stderr_path.open("wb") as stderr:
            try:
                process = self._popen(argv, stdout=stdout, stderr=stderr, stdin=subprocess.DEVNULL, shell=False,
                                      env=child_environment(),
                                      creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except OSError as exc:
                record.update(termination="launch_failed", error_type=type(exc).__name__, ended_at=time.time())
                return record
            reason, forced = "", False
            while True:
                find_session()
                code = process.poll()
                if code is not None:
                    record["exit_code"] = code
                    break
                if cancelled(cancel):
                    reason = "cancelled"
                    break
                if self.clock() >= deadline:
                    reason = "timeout"
                    break
                self._pause(POLL_SECONDS, cancel)
            if reason:
                patience = self.clock() + SESSION_ID_WAIT_SECONDS
                find_session()
                while not record["session_id"] and process.poll() is None and self.clock() < patience:
                    self.sleep(0.5)
                    find_session()
                if record["session_id"]:
                    record["stop"] = self.stop(record["session_id"])
                grace = self.settings.stop_timeout
                if reason == "cancelled":
                    grace = min(grace, CANCEL_EXIT_SECONDS)
                try:
                    record["exit_code"] = process.wait(timeout=grace)
                except subprocess.TimeoutExpired:
                    forced = True
                    process.terminate()
                    try:
                        record["exit_code"] = process.wait(timeout=grace)
                    except subprocess.TimeoutExpired:
                        process.kill()
                record["termination"] = reason
            else:
                record["termination"] = "normal" if record["exit_code"] == 0 else "error"
        find_session()
        if reason and record["session_id"] and (record["stop"] or {}).get("status") != "stopped":
            # 번호가 뒤늦게 나왔거나 중지가 실패했다. 세션이 혼자 계속 돌며 사용료를 쓰지 않게 한 번 더 멈춘다.
            again = record["stop"] is not None
            if again:
                self.sleep(1.0)
            record["stop"] = self.stop(record["session_id"], timeout=STOP_AGAIN_SECONDS if again else None)
        if reason and (record["session_id"] or forced) and (record["stop"] or {}).get("status") != "stopped":
            record["left_running"] = True
        record["ended_at"] = time.time()
        record["elapsed_seconds"] = round(self.clock() - started, 3)
        return record

    def stop(self, session_id: str, timeout: float | None = None) -> dict[str, Any]:
        """이 프로그램이 띄운 세션 하나만 멈춘다."""
        if not SESSION_ID.fullmatch(session_id or ""):
            return {"status": "invalid_session_id"}
        try:
            result = self._run(["session", "stop", "--account", self.settings.account, session_id],
                               timeout or self.settings.stop_timeout)
        except subprocess.TimeoutExpired:
            return {"status": "stop_timeout"}
        except OSError as exc:
            return {"status": "stop_failed", "error_type": type(exc).__name__}
        return {"status": "stopped" if result.returncode == 0 else "stop_failed", "exit_code": result.returncode}

    def session_status(self, session_id: str) -> str:
        if not SESSION_ID.fullmatch(session_id or ""):
            return "unknown"
        try:
            result = self._run(["session", "list", "--account", self.settings.account], self.settings.preflight_timeout)
        except (OSError, subprocess.TimeoutExpired):
            return "unknown"
        for line in transcript.clean(result.stdout).splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[0] == session_id:
                return parts[1]
        return "absent"

    def stop_if_running(self, session_id: str) -> bool:
        if session_id and self.session_status(session_id) not in _IDLE_STATES:
            self.stop(session_id)
            return True
        return False

    def inspect(self, session_id: str) -> dict[str, Any] | None:
        """`aside session inspect --json`(2.x). 상태·모델·마지막 답·오류. 명령이 없거나(1.x) 실패하면 None."""
        if not SESSION_ID.fullmatch(session_id or ""):
            return None
        try:
            result = self._run(["session", "inspect", "--account", self.settings.account, "--host", self.settings.host,
                                session_id, "--json"], self.settings.preflight_timeout)
        except (OSError, subprocess.TimeoutExpired):
            return None
        if result.returncode != 0:
            return None
        try:
            value = json.loads(transcript.clean(result.stdout).strip() or "null")
        except ValueError:
            return None
        return value if isinstance(value, dict) and isinstance(value.get("session"), dict) else None

    def turns(self, session_id: str) -> list[dict[str, Any]] | None:
        """계정 DB(`<계정 폴더>/state.db`)에서 이 세션의 턴 기록을 읽기 전용으로 읽는다(2.x). 못 읽으면 None.

        공개 문서에 없는 접점이다. 사용량·실제 응답 모델을 보려고만 쓰고, 못 읽어도 조사는 그대로 돈다.
        """
        if not SESSION_ID.fullmatch(session_id or "") or self.settings.host != "local":
            return None
        database = self.settings.account_directory() / "state.db"
        if not database.is_file():
            return None
        try:
            connection = sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True, timeout=2.0)
        except (sqlite3.Error, ValueError):
            return None
        try:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                "SELECT final_assistant_message, token_usage, aborted_at, abort_reason FROM session_turns "
                "WHERE session_id = ? ORDER BY id", (session_id,)).fetchall()
            return [dict(row) for row in rows]
        except sqlite3.Error:
            return None
        finally:
            connection.close()

    def session_folder(self, session_id: str) -> Path | None:
        """세션 ID로 끝나는 폴더가 정확히 하나일 때만."""
        if not SESSION_ID.fullmatch(session_id or ""):
            return None
        root = self.settings.account_directory() / "sessions"
        if not root.is_dir():
            return None
        matches = [path for path in root.iterdir() if path.is_dir() and path.name.endswith("_" + session_id)]
        return matches[0] if len(matches) == 1 else None

    def collect(self, record: dict[str, Any], exec_dir: Path, result_relpath: str) -> dict[str, Any]:
        """세션 기록과 이 역할의 결과 파일만 `exec_dir/session/`으로 복사한다. 원래 세션 폴더는 바꾸지 않는다."""
        exec_dir = Path(exec_dir)
        destination = exec_dir / "session"
        destination.mkdir(parents=True, exist_ok=True)
        session_id = str(record.get("session_id") or "")
        folder = self.session_folder(session_id) if session_id else None
        collected: dict[str, Any] = {"session_id": session_id, "session_folder": folder.name if folder else "",
                                     "result_file": "", "result_source": ""}
        messages = None
        if folder is not None:
            source = folder / "messages.jsonl"
            if source.is_file() and not source.is_symlink():
                messages = destination / "messages.jsonl"
                shutil.copyfile(source, messages)
        info: dict[str, Any] | None = None
        turns: list[dict[str, Any]] | None = None
        if messages is None and session_id:
            # Aside 2.x: 세션 기록 파일이 없다. 세션 상태와 턴 기록을 읽어 같은 꼴로 요약한다.
            # 취소한 세션은 상태를 묻지 않고(최대 `preflight_timeout`) 쓴 만큼만 계정 DB에서 읽는다.
            info = self.inspect(session_id) if record.get("termination") != "cancelled" else None
            turns = self.turns(session_id)
            if info is not None:
                session = info.get("session") or {}
                kept = {key: session.get(key) for key in ("id", "title", "status", "model", "ephemeral",
                                                          "permissionMode", "createdAt", "updatedAt")}
                (destination / "session.json").write_text(
                    json.dumps({"session": kept, "answer": info.get("answer"), "error": info.get("error"),
                                "turns": turns}, ensure_ascii=False, indent=1), encoding="utf-8", errors="replace")
        target = destination / "result.json"
        candidates = ([("session_folder", folder / result_relpath)] if folder is not None else []) + [
            ("account_folder", self.settings.account_directory() / result_relpath)]
        for label, path in candidates:
            try:
                if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_RESULT_BYTES:
                    continue
                if label == "account_folder" and path.stat().st_mtime < float(record.get("started_at") or 0) - 1:
                    continue
                shutil.copyfile(path, target)
            except OSError:
                continue
            collected.update(result_file=str(target), result_source=label)
            break
        summary = transcript.summarize(messages) if messages is not None or not session_id else \
            transcript.summarize_session(info, turns)
        summary["model_verification"] = transcript.model_verification(summary,
                                                                      record.get("model") or self.settings.model)
        if record.get("termination") in {"normal", "error"} and not collected["result_file"]:
            summary = transcript.adopt_exec_errors(summary, transcript.read_text(exec_dir / "stdout.txt"),
                                                   transcript.read_text(exec_dir / "stderr.txt"))
        collected["transcript"] = summary = mend(summary)
        (destination / "collect.json").write_text(
            json.dumps({k: v for k, v in collected.items() if k != "transcript"}
                       | {"transcript": {k: v for k, v in summary.items() if k != "final_text"}},
                       ensure_ascii=False, indent=1), encoding="utf-8", errors="replace")
        return collected
