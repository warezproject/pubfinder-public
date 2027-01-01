"""앱은 켜져 있는데 데몬이 준비되지 않은 동안 Aside CLI·앱을 부르지 않는지 보는 시험."""

import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from pubfinder.aside import client as module
from pubfinder.aside import transcript
from pubfinder.aside.client import AsideClient
from pubfinder.aside.settings import AsideSettings
from pubfinder.desktop.words import problem_of

STUCK = "aside_daemon_unresponsive"


class _Result:
    def __init__(self, stdout="", returncode=0):
        self.stdout, self.returncode, self.stderr = stdout, returncode, ""


@unittest.skipUnless(os.name == "nt", "Windows에서만 켜지는 보호")
class DaemonGuardTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.now, self.calls, self.spawned = 0.0, [], []
        self.opened, self.ready, self.browser = True, lambda: True, lambda: True
        for name, value in (("_browser_open", lambda: self.opened), ("_daemon_ready", lambda: self.ready())):
            patcher = patch.object(module, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def client(self, **changes) -> AsideClient:
        for name in ("aside.exe", "app.exe"):
            (self.root / name).write_bytes(b"MZ")
        settings = AsideSettings(**{"model": "p/m", "effort": "low", "executable": str(self.root / "aside.exe"),
                                    "app_path": str(self.root / "app.exe"), "autostart_wait": 20.0,
                                    "launch_interval": 0.0, "home": str(self.root / "home"), **changes})

        def sleep(seconds):
            self.now += seconds

        def run(argv, **kwargs):
            if argv[0] == "powershell.exe":
                return _Result()
            self.calls.append(argv[1])
            if argv[1] == "account":
                return _Result("u0  sample@example.invalid  signed in")
            if argv[1] == "repl":
                return _Result('{"cpf_ready": true}') if self.browser() else _Result("", 1)
            return _Result("2.26.1220.1820")

        return AsideClient(settings, run=run, popen=lambda argv, **kwargs: self.spawned.append(argv),
                           clock=lambda: self.now, sleep=sleep)

    def test_stuck_only_when_the_app_is_open_and_the_daemon_is_not_ready(self):
        self.ready = lambda: False
        self.assertTrue(self.client().daemon_stuck())
        self.assertFalse(self.client(daemon_guard=False).daemon_stuck())
        self.assertFalse(self.client(host="cloud").daemon_stuck())
        self.opened = False
        self.assertFalse(self.client().daemon_stuck())
        self.opened, self.ready = True, lambda: True
        self.assertFalse(self.client().daemon_stuck())

    def test_no_cli_call_while_stuck(self):
        self.ready = lambda: False
        client = self.client()
        self.assertEqual(client.preflight()["reason"], STUCK)
        self.assertEqual(client.repl("1")["error"], STUCK)
        self.assertEqual(client.discover_profile(), "")
        self.assertEqual(client.stop("abcd1234")["status"], "stop_failed")
        self.assertEqual(client.session_status("abcd1234"), "unknown")
        self.assertIsNone(client.inspect("abcd1234"))
        record = client.exec_session("x", self.root / "exec", timeout=60)
        self.assertEqual((record["termination"], record["error_type"]), ("launch_failed", STUCK))
        reason = transcript.failure_status(record, transcript.summarize(None))
        self.assertEqual(reason, f"research_unavailable:{STUCK}")
        self.assertIn("응답하지 않아요", problem_of(reason).title)
        self.assertEqual((self.calls, self.spawned), (["--version"], []))

    def test_failed_wait_is_not_repeated_for_every_address(self):
        self.ready = lambda: False
        client = self.client()
        client.repl("1")
        waited = self.now
        client.repl("1")
        self.assertEqual(self.now, waited)

    def test_preflight_waits_for_the_daemon_to_recover(self):
        self.ready = lambda: self.now >= 10
        self.assertEqual(self.client().preflight()["status"], "ready")
        self.assertEqual(self.calls, ["--version", "account", "repl"])

    def test_open_app_is_never_started_again(self):
        for recovers in (True, False):
            with self.subTest(recovers=recovers):
                self.now = 0.0
                self.browser = lambda recovers=recovers: recovers and self.now >= 10
                result = self.client(autostart=True).preflight()
                self.assertEqual(result["status"], "ready" if recovers else "unavailable")
                self.assertFalse(result["app_started"])
                self.assertEqual(self.spawned, [])

    def test_closed_app_is_started_once_and_waited_for(self):
        self.opened, self.browser = False, lambda: self.now >= 12
        result = self.client(autostart=True).preflight()
        self.assertEqual((result["status"], result["app_started"], len(self.spawned)), ("ready", True, 1))

    def test_cancel_ends_the_wait(self):
        self.ready, cancel = lambda: False, threading.Event()
        cancel.set()
        record = self.client().exec_session("x", self.root / "exec", timeout=60, cancel=cancel)
        self.assertEqual((record["termination"], self.now), ("cancelled", 0.0))


class ProbeTests(unittest.TestCase):
    def test_browser_open_reads_the_profile_lock(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"LOCALAPPDATA": tmp}):
            self.assertFalse(module._browser_open())
            lock = Path(tmp) / "Aside" / "User Data" / "lockfile"
            lock.parent.mkdir(parents=True)
            lock.write_bytes(b"")
            self.assertFalse(module._browser_open(), "비정상 종료로 파일만 남았다")
            with patch.object(Path, "open", side_effect=PermissionError):
                self.assertTrue(module._browser_open())

    def test_daemon_is_ready_only_when_it_says_so(self):
        for body, expected in ((b'{"ready": true}', True), (b'{"ready": false}', False), (b"[]", False), (b"<", False)):
            with patch.object(module.http.client, "HTTPConnection") as connection:
                connection.return_value.getresponse.return_value.read.return_value = body
                self.assertEqual(module._daemon_ready(), expected, body)
        with patch.object(module.http.client, "HTTPConnection") as connection:
            connection.return_value.request.side_effect = ConnectionRefusedError
            self.assertFalse(module._daemon_ready())

    def test_secret_looking_variables_are_not_passed_on(self):
        values = {"SAMPLE_API_KEY": "x", "SAMPLE_PASSWORD": "x", "GITHUB_TOKEN": "x", "ASIDE_TOKEN": "x",
                  "HTTPS_PROXY": "x", "KEYBOARD": "x"}
        with patch.dict(os.environ, values):
            passed = module.child_environment()
        self.assertEqual({key for key in values if key in passed}, {"ASIDE_TOKEN", "HTTPS_PROXY", "KEYBOARD"})


if __name__ == "__main__":
    unittest.main()
