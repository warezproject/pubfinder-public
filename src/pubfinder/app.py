"""창 실행 진입점. exe를 더블클릭하면 이 함수가 돈다.

- Windows 창(tkinter)을 연다. 네트워크 서버나 웹 브라우저는 쓰지 않는다.
- 이미 떠 있는 pubfinder가 있으면 새로 띄우지 않고 그 창을 앞으로 가져온다(같은 Aside를 함께 쓰므로 하나만 돈다).
- 창을 닫으면 진행 중인 조사의 Aside 세션을 멈추고 끝난다.
- 설정과 결과는 데이터 폴더(exe면 %LOCALAPPDATA%\\pubfinder, 소스로 돌리면 현재 폴더)에 둔다.
- 창 없는 exe는 표준출력이 없어서 로그를 데이터 폴더의 pubfinder.log에 남긴다.
- 첫 인자가 명령줄 명령(`search`, `check-aside`, `verify`)이면 창을 열지 않고 명령줄로 돈다(exe 점검·자동화용).
  출력은 exe를 부른 콘솔에 붙이고, 콘솔이 없으면 데이터 폴더의 pubfinder-cli.log에 남긴다.
  `--config`를 주지 않으면 창에서 정한 설정(데이터 폴더의 pubfinder.local.toml과 창의 기본 모델)을 쓰고, 결과도 창과 같은 폴더에 둔다.
"""

from __future__ import annotations

import argparse
import os
import sys
import traceback
from pathlib import Path
from typing import Any

from .desktop.controller import Controller
from .desktop.jobs import JobManager
from .desktop.storage import CONFIG_NAME, Store, default_data_dir, old_folders
from .files import replace_file

MUTEX_NAME = "Local\\pubfinder-desktop"
CLI_COMMANDS = {"search", "check-aside", "verify"}
ATTACH_PARENT_PROCESS = -1
ERROR_ALREADY_EXISTS = 183
SW_RESTORE = 9
TK_WINDOW_CLASS = "TkTopLevel"  # 제목이 같은 다른 창(탐색기의 pubfinder 폴더)과 가린다.


def _redirect_output(data_dir: Path) -> None:
    if sys.stdout is None or sys.stderr is None:
        log = open(data_dir / "pubfinder.log", "a", encoding="utf-8", buffering=1)  # noqa: SIM115 - 프로세스 끝까지 연다
        sys.stdout = sys.stdout or log
        sys.stderr = sys.stderr or log


def _attach_console_output(data_dir: Path) -> None:
    """창 없는 exe를 콘솔에서 불렀으면 그 콘솔에 출력한다. 콘솔이 없으면 pubfinder-cli.log에 쓴다."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    stream = None
    if os.name == "nt":
        import ctypes

        try:
            if ctypes.windll.kernel32.AttachConsole(ATTACH_PARENT_PROCESS):
                stream = open("CONOUT$", "w", encoding="utf-8", buffering=1)  # noqa: SIM115 - 프로세스 끝까지 연다
        except (AttributeError, OSError):
            stream = None
    if stream is None:
        data_dir.mkdir(parents=True, exist_ok=True)
        stream = open(data_dir / "pubfinder-cli.log", "a", encoding="utf-8", buffering=1)  # noqa: SIM115
    sys.stdout = sys.stdout or stream
    sys.stderr = sys.stderr or stream


def _like_the_window(data_dir: Path) -> list[str]:
    """창에서 정한 설정과 결과 폴더를 명령줄 옵션으로. 아직 가져오지 않았으면 exe 옆에 있는 예전 설정을 쓴다."""
    config = next((folder / CONFIG_NAME for folder in (data_dir, *old_folders()) if (folder / CONFIG_NAME).is_file()), None)
    if config is None:
        return []
    options = ["--config", str(config)]
    try:
        store = Store(config.parent)
        now, research = store.settings(), store.load_config()[1]
    except (OSError, ValueError, TypeError):
        return options  # 설정 파일의 문제는 명령줄이 까닭과 함께 알린다.
    options += ["--model", now.model, "--fallback-model", now.fallback_model]  # 창의 기본 모델은 설정 파일에 적혀 있지 않다.
    return options if research.get("out_dir") else [*options, "--out", str(store.runs_dir)]


def run_cli(argv: list[str], data_dir: Path) -> int:
    """명령줄 명령을 창 없이 돌린다. `--config`를 주지 않으면 창과 같은 설정을 쓴다. 적은 옵션이 늘 먼저다."""
    from .cli import main as cli_main

    argv = list(argv)
    if argv[0] in {"search", "check-aside"} and not any(word.split("=")[0] == "--config" for word in argv):
        argv[1:1] = _like_the_window(data_dir)
    _attach_console_output(data_dir)
    try:
        return cli_main(argv)
    except SystemExit as exc:  # argparse 오류·도움말
        return int(exc.code or 0) if isinstance(exc.code, int) else 2


def single_instance(name: str = MUTEX_NAME) -> Any:
    """이 사용자 세션에서 처음 뜬 pubfinder면 뮤텍스 핸들(프로세스가 끝날 때까지 잡아 둔다), 이미 떠 있으면 None.

    Windows가 아니거나 뮤텍스를 만들 수 없으면 막지 않는다(참 값을 돌려준다).
    """
    if os.name != "nt":
        return True
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
    handle = kernel32.CreateMutexW(None, False, name)
    if not handle:
        return True
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(handle)
        return None
    return handle


def bring_existing_window_to_front(title: str) -> bool:
    """제목이 같은 tkinter 창을 찾아 앞으로 가져온다. 찾으면 True."""
    if os.name != "nt":
        return False
    import ctypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    hwnd = user32.FindWindowW(TK_WINDOW_CLASS, title)
    if not hwnd:
        return False
    if user32.IsIconic(hwnd):  # 최대화한 창까지 되돌리면 작아진다.
        user32.ShowWindow(hwnd, SW_RESTORE)
    user32.SetForegroundWindow(hwnd)
    return True


def _dpi_aware() -> None:
    """고해상도 화면에서 글자가 흐리지 않게 한다. 실패해도 그대로 연다."""
    if os.name != "nt":
        return
    import ctypes

    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except (AttributeError, OSError):
            pass


def _settings_read(store: Store) -> bool:
    """설정 파일이 읽히는가. 읽히지 않으면 까닭을 알리고, 사용자가 고르면 그 파일을 치워 처음부터 다시 정하게 한다."""
    from tkinter import messagebox

    try:
        store.settings_view()
        return True
    except (OSError, ValueError, TypeError) as exc:
        again = messagebox.askyesno("pubfinder", "설정 파일을 읽지 못했어요. 설정을 처음부터 다시 정할까요?\n\n"
                                    "'예'를 누르면 지금 파일은 이름을 바꿔 두고 새로 시작해요. 지난 결과는 그대로예요.\n"
                                    f"'아니요'를 누르면 끝내요. 파일을 고친 뒤에 다시 켜 주세요.\n\n{store.config_path}\n{exc}", icon="warning")
        if again:
            try:
                replace_file(store.config_path, store.config_path.with_suffix(".bad"))
            except OSError:
                messagebox.showerror("pubfinder", "다른 프로그램이 설정 파일을 쓰고 있어요. 잠시 뒤에 다시 켜 주세요.")
                return False
        return again


def run_window(data_dir: Path, old: tuple[Path, ...] = ()) -> int:
    """창을 열고 닫힐 때까지 돈다. `old`는 예전 판의 설정과 결과가 있을 수 있는 폴더다."""
    import tkinter as tk

    from .desktop.window import WINDOW_TITLE, App, run_loop

    data_dir.mkdir(parents=True, exist_ok=True)
    lock = single_instance()
    if lock is None:
        if not bring_existing_window_to_front(WINDOW_TITLE):
            print("pubfinder가 이미 실행 중입니다.")
        return 0
    store = Store(data_dir)
    _dpi_aware()
    root = tk.Tk()
    root.withdraw()  # 다 그린 뒤에 보인다.
    if not _settings_read(store):
        root.destroy()
        return 2
    controller = Controller(store, JobManager(store), old_folders=old)
    app = App(root, controller)

    def report_error(kind: type, value: BaseException, trace: Any) -> None:
        traceback.print_exception(kind, value, trace)
        app.crashed(kind, value)

    root.report_callback_exception = report_error  # type: ignore[assignment]
    root.update_idletasks()
    root.deiconify()
    app.screens["search"].shown()  # 창을 보이면 초점이 창으로 돌아간다. 켜자마자 적을 수 있게 첫 칸에 둔다.
    try:
        run_loop(root)
    except KeyboardInterrupt:
        pass
    finally:
        if not app.closing:
            # 창을 거치지 않고 끝나는 경우(Ctrl+C 등)에도 진행 중인 조사의 Aside 세션을 멈춘다.
            controller.shutdown()
    del lock
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv and argv[0] in CLI_COMMANDS:
        return run_cli(argv, default_data_dir())
    parser = argparse.ArgumentParser(prog="pubfinder-app", description="pubfinder 창을 연다")
    parser.add_argument("--data-dir", help="설정과 결과를 둘 폴더(기본: exe면 %%LOCALAPPDATA%%\\pubfinder, 소스로 돌리면 현재 폴더)")
    args = parser.parse_args(argv)
    data_dir = Path(args.data_dir).resolve() if args.data_dir else default_data_dir()
    data_dir.mkdir(parents=True, exist_ok=True)
    _redirect_output(data_dir)
    return run_window(data_dir, () if args.data_dir else old_folders())


if __name__ == "__main__":
    raise SystemExit(main())
