"""pubfinder Windows 창(tkinter). 왼쪽은 탐색, 오른쪽은 화면 하나다. 화면은 `Controller`만 부르고, 조사는 작업 대기열 스레드에서 돈다.

창은 1초마다 작업 상태를 읽어 진행과 결과를 그린다. 지난 결과 읽기와 엑셀 저장은 창이 멈추지 않게 뒤에서 한다.
창을 닫으면 진행 중인 조사의 Aside 세션을 멈추고 끝낸다.
"""

from __future__ import annotations

import contextlib
import gc
import os
import queue
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, ttk
from typing import Any, Callable, Iterator

from ..runner import LEFT_RUNNING
from . import draw
from . import words as w
from .aside_note import OPENING_MS
from .batch import Batch
from .controller import Controller
from .entry import Search, Setup
from .history import History
from .kit import Ask, Swap, Toast, card, frame, keyboard_rings, scroll_anywhere, text
from .look import BLUE, HINT, INK, OK, PAGE, SOFT, SUB, WARN, WHITE, Look
from .result import Result
from .settings import Settings
from .storage import Brought

WINDOW_TITLE = "pubfinder"
# 창의 크기와 가장 작게 줄일 수 있는 크기(96dpi 기준). 화면이 작으면 화면에 맞춘다.
WINDOW_SIZE, LEAST_SIZE = (1180, 780), (960, 640)
SIDE_WIDTH = 208
SPI_GETWORKAREA = 48
SM_CYCAPTION, SM_CXSIZEFRAME, SM_CYSIZEFRAME, SM_CXPADDEDBORDER = 4, 32, 33, 92
SAVE_TYPES = [("엑셀 파일", "*.xlsx"), ("CSV 파일", "*.csv")]
SCREENS: tuple[tuple[str, str, str, Callable[..., Any]], ...] = (
    ("search", "한 편 조사", "search", Search), ("batch", "여러 편 조사", "list", Batch), ("history", "지난 결과", "clock", History),
    ("settings", "설정", "sliders", Settings))


def work_area(root: tk.Misc) -> tuple[int, int, int, int]:
    """작업 표시줄을 뺀 주 화면(왼쪽, 위, 너비, 높이). 읽지 못하면 화면 전체."""
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        area = wintypes.RECT()
        if ctypes.windll.user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(area), 0):
            return area.left, area.top, area.right - area.left, area.bottom - area.top
    return 0, 0, root.winfo_screenwidth(), root.winfo_screenheight()


def frame_size() -> tuple[int, int]:
    """창 안쪽 크기에 더해지는 테두리와 제목 줄의 크기."""
    if os.name != "nt":
        return 0, 0
    import ctypes

    metric = ctypes.windll.user32.GetSystemMetrics
    border = metric(SM_CXPADDEDBORDER)
    return 2 * (metric(SM_CXSIZEFRAME) + border), metric(SM_CYCAPTION) + 2 * (metric(SM_CYSIZEFRAME) + border)


def fitted(area: tuple[int, int, int, int], frame: tuple[int, int], scale: float) -> tuple[str, tuple[int, int]]:
    """화면 안에 다 들어오는 창의 자리와 크기, 가장 작은 크기. 1024×768이나 배율 150%인 1920×1080에서 아래가 화면 밖으로 나갔다."""
    left, top, room_width, room_height = area
    room = (room_width - frame[0], room_height - frame[1])
    width, height = (min(round(size * scale), space) for size, space in zip(WINDOW_SIZE, room, strict=True))
    least = (min(round(LEAST_SIZE[0] * scale), width), min(round(LEAST_SIZE[1] * scale), height))
    return f"{width}x{height}+{left + (room[0] - width) // 2}+{top + (room[1] - height) // 2}", least


def wait_for_message(milliseconds: int) -> None:
    """창 메시지(마우스, 키보드, 다시 그리기)가 오거나 시간이 지날 때까지 쉰다."""
    if os.name == "nt":
        import ctypes

        QS_ALLINPUT, MWMO_INPUTAVAILABLE = 0x04FF, 0x0004
        ctypes.windll.user32.MsgWaitForMultipleObjectsEx(0, None, milliseconds, QS_ALLINPUT, MWMO_INPUTAVAILABLE)
    else:
        time.sleep(milliseconds / 1000)


@contextlib.contextmanager
def waking(milliseconds: int = 250) -> Iterator[None]:
    """이 시간마다 빈 타이머 메시지가 이 스레드에 오게 한다."""
    if os.name != "nt":
        yield
        return
    import ctypes

    user32 = ctypes.WinDLL("user32")
    user32.SetTimer.restype = ctypes.c_size_t
    user32.SetTimer.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint, ctypes.c_void_p]
    user32.KillTimer.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
    timer = user32.SetTimer(None, 0, milliseconds, None)
    try:
        yield
    finally:
        user32.KillTimer(None, timer)


def tidy() -> None:
    """쓰지 않는 객체를 치울 때가 됐으면 치운다. 때는 파이썬이 정해 둔 그대로다."""
    for generation, (count, most) in reversed(list(enumerate(zip(gc.get_count(), gc.get_threshold(), strict=True)))):
        if count > most:
            gc.collect(generation)
            return


def run_loop(root: tk.Tk, wait: Callable[[int], None] = wait_for_message, interval: int = 40) -> None:
    """창이 닫힐 때까지 창 사건과 타이머를 돌린다.

    Tk는 창 메시지가 있는지 본 다음 꺼낸다. 그사이 다른 프로그램이 창을 캡처하면 본 메시지가 없어져, 마우스를 움직이는 등
    새 메시지가 올 때까지 Tk 안에서 잠든다(진행이 멈추고 끝난 결과도 나오지 않는다). `mainloop`와 `update` 모두 그렇다.
    그래서 `waking`이 때마다 메시지를 보내 깨운다.

    쓰지 않는 객체도 여기서만 치운다. 조사하는 스레드가 치우면 닫은 화면의 변수와 그림을 지우려다 하나마다 1초씩 멈춘다(tkinter).
    """
    gc.disable()
    try:
        with waking():
            while True:
                try:
                    root.winfo_exists()
                    root.update()
                except tk.TclError:
                    return  # 창이 닫혔다.
                tidy()
                wait(interval)
    finally:
        gc.enable()


def notify_taskbar(root: tk.Tk) -> None:
    """다른 창을 쓰고 있으면 작업 표시줄의 단추를 깜빡여 끝난 것을 알린다."""
    if os.name != "nt" or root.focus_displayof() is not None:
        return
    import ctypes
    from ctypes import wintypes

    class FlashInfo(ctypes.Structure):
        _fields_ = [("size", wintypes.UINT), ("window", wintypes.HWND), ("flags", wintypes.DWORD), ("count", wintypes.UINT),
                    ("timeout", wintypes.DWORD)]

    FLASHW_TRAY, FLASHW_TIMERNOFG, GA_ROOT = 2, 12, 2
    window = ctypes.windll.user32.GetAncestor(root.winfo_id(), GA_ROOT)
    info = FlashInfo(ctypes.sizeof(FlashInfo), window, FLASHW_TRAY | FLASHW_TIMERNOFG, 3, 0)
    ctypes.windll.user32.FlashWindowEx(ctypes.byref(info))


class App:
    """창 전체. 화면들은 처음 갈 때 만든다."""

    def __init__(self, root: tk.Tk, controller: Controller) -> None:
        self.root, self.controller = root, controller
        self.closing = False
        self._closed = threading.Event()
        self._working: list[threading.Thread] = []
        self._unsaved: Exception | None = None  # 결과를 저장하지 못한 까닭. 창을 닫는 중이면 닫기 전에 알린다.
        self.usage: dict | None = None
        self.aside = controller.aside()
        self.opening_until = 0.0  # Aside를 켰으면 이때까지 기다린다.
        root.title(WINDOW_TITLE)
        self.look = root.look = Look(root)  # type: ignore[attr-defined] - 부품이 창에서 찾아 쓴다.
        geometry, least = fitted(work_area(root), frame_size(), self.look.scale)
        root.geometry(geometry)
        root.minsize(*least)
        self.icons = [tk.PhotoImage(master=root, data=draw.logo(size, BLUE)) for size in (self.look.px(32), self.look.px(16))]
        root.iconphoto(True, *self.icons)
        keyboard_rings(root)
        scroll_anywhere(root)
        self.place = tk.StringVar(root, "search")
        self._side()
        self.main = Swap(root)
        self.main.pack(side="left", fill="both", expand=True)
        self.toast = Toast(self.main)
        self.screens: dict[str, Any] = {}
        root.protocol("WM_DELETE_WINDOW", self.close)
        for number, (key, *_rest) in enumerate(SCREENS, 1):
            root.bind(f"<Control-Key-{number}>", lambda _event, key=key: self.go(key))
        root.bind("<Control-Tab>", lambda _event: self._turn(1))
        root.bind("<Control-Shift-Tab>", lambda _event: self._turn(-1))
        root.bind("<Control-f>", lambda _event: self._find())
        root.bind("<Alt-Left>", lambda _event: self._leave())
        self.go("search")
        self.later(200, self.refresh_usage)
        self.later(300, self._offer_old)
        self.later(2000, self._tick)

    # 탐색 --------------------------------------------------------------------------------------------------------

    def _side(self) -> None:
        look, px = self.look, self.look.px
        side = self.side = frame(self.root, background=WHITE, width=px(SIDE_WIDTH))
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        name = frame(side)
        name.pack(fill="x", padx=px(22), pady=(px(26), px(22)))
        self.logo = tk.PhotoImage(master=self.root, data=draw.logo(px(26), BLUE))
        tk.Label(name, image=self.logo, background=WHITE, borderwidth=0).pack(side="left")
        text(name, "pubfinder", "big").pack(side="left", padx=(px(9), 0))
        self.tabs = {}
        for key, words, icon, _ in SCREENS:
            self.tabs[key] = ttk.Radiobutton(side, text=f"  {words}", value=key, variable=self.place, style="Nav.TRadiobutton", compound="left",
                                             image=(look.icon(icon, SUB), "selected", look.icon(icon, BLUE)), command=lambda key=key: self.go(key))
            self.tabs[key].pack(fill="x", padx=px(12), pady=(0, px(4)))
        foot = frame(side)
        foot.pack(side="bottom", fill="x", padx=px(22), pady=px(20))
        self.aside_icon = tk.Label(foot, background=WHITE, borderwidth=0)
        self.aside_icon.pack(side="left", padx=(0, px(8)))
        self.aside_text = text(foot, "", "small", HINT)
        self.aside_text.pack(side="left")
        self.work = card(side, (16, 14), SOFT, 14)  # 다른 화면을 보는 동안의 진행과, 아직 보지 않은 끝난 조사
        self.work_title = text(self.work, "", "smallb", INK, wrap=True)
        self.work_title.pack(fill="x")
        self.work_text = text(self.work, "", "small", SUB)
        self.work_text.pack(fill="x", pady=(px(3), 0))
        self.work_busy = text(self.work, w.ASIDE_BUSY[0], "small", WARN)
        for part in (self.work, *self.work.winfo_children()):
            part.configure(cursor="hand2")
            part.bind("<Button-1>", lambda _event: self.watch(self.working))
        self.working, self.ended = "search", False
        self.show_aside()

    def go(self, key: str) -> None:
        """화면을 연다."""
        if self.closing:
            return
        before = self.screens.get(self.place_now) if hasattr(self, "place_now") else None
        if before is not None and hasattr(before, "leaving"):
            before.leaving()
        self.place_now = key
        self.place.set(key)
        if key not in self.screens:
            self.screens[key] = next(make for name, _, _, make in SCREENS if name == key)(self.main, self)
        self.screens[key].shown()  # 내용을 다 갖춘 뒤에 보인다. 보이고 나서 넣으면 바쁜 PC에서는 빈 카드가 먼저 나온다.
        self._show_side()
        self.main.show(self.screens[key])
        self.show_work()
        self.toast.raise_()

    def _show_side(self) -> None:
        """처음 준비할 때는 물음 하나만 보이게 탐색을 숨긴다."""
        setup = self.place_now == "search" and isinstance(self.screens["search"].view, Setup)
        if setup:
            self.side.pack_forget()
        elif not self.side.winfo_manager():
            self.side.pack(side="left", fill="y", before=self.main)

    def _turn(self, step: int) -> str:
        keys = [key for key, *_ in SCREENS]
        self.go(keys[(keys.index(self.place_now) + step) % len(keys)])
        return "break"

    def watch(self, kind: str) -> None:
        """조사의 진행이나 끝난 모습을 연다."""
        self.go(kind)
        self.screens[kind].watch()
        self.show_work()

    def _find(self) -> None:
        """지난 결과에서 찾기 칸으로 간다."""
        if self.place_now == "history" and self.screens["history"].view is self.screens["history"].list:
            self.screens["history"].list.query.box.focus_set()

    def _leave(self) -> None:
        """결과를 보고 있으면 앞 모습으로 돌아간다."""
        if isinstance(view := getattr(self.screens[self.place_now], "view", None), Result):
            view.leave[2]()

    # 상태 --------------------------------------------------------------------------------------------------------

    def configured(self) -> bool:
        return bool(self.controller.state()["settings"]["configured"])

    def settings_changed(self) -> None:
        self.refresh_usage()

    def refresh_usage(self) -> None:
        """지금 설정으로 한 지난 조사에서 시간과 사용료를 읽어 시작 전의 안내를 고친다."""
        def done(usage: dict | None, _error: Exception | None) -> None:
            self.usage = usage
            for screen in (getattr(self.screens.get("search"), "entry", None), getattr(self.screens.get("batch"), "board", None)):
                if screen is not None:
                    screen.show_usage(usage)

        self.background(self.controller.usage, done)

    def not_ready(self) -> str:
        """지금 시작하면 바로 실패할 때 그 까닭(Aside가 꺼져 있음). 시작해도 되면 빈 글."""
        self.refresh_aside()
        return w.NOT_READY.get(self.aside, "")

    def refresh_aside(self) -> None:
        try:
            now = self.controller.aside()
        except (OSError, ValueError, TypeError):  # 켜 둔 동안 설정 파일이 잠기거나 깨졌다. 다음에 다시 본다.
            return
        if now != self.aside:
            self.aside, self.opening_until = now, 0.0
            self.show_aside()

    def show_aside(self) -> None:
        """Aside가 켜져 있는지를 탐색 아래와 시작 전 안내에 보인다."""
        name, tone = {"open": ("Aside 켜짐", OK), "closed": ("Aside 꺼짐", WARN), "missing": ("Aside 없음", WARN),
                      "no_cli": ("Aside CLI 없음", WARN)}.get(self.aside, ("", HINT))
        self.aside_icon.configure(image=self.look.icon("dot", tone, 10) if name else "")
        self.aside_text.configure(text=name, foreground=HINT if self.aside == "open" else tone)
        for screen in getattr(self, "screens", {}).values():
            for view in (screen, *(getattr(screen, name, None) for name in ("entry", "setup", "board", "result"))):
                if hasattr(view, "show_aside"):
                    view.show_aside()

    def _tick(self) -> None:
        self.refresh_aside()
        self.later(2000, self._tick)

    def show_progress(self, kind: str, words: str) -> None:
        """조사하는 동안의 짧은 진행. 그 화면을 보고 있지 않을 때만 탐색에 나온다."""
        if not (self.ended and self._watching(kind)):  # 지금 화면에 보이는 진행이 아직 보지 않은 끝난 조사를 지우지 않게 한다.
            self._tell_work(kind, "찾고 있어요", words)

    def _tell_work(self, kind: str, title: str, words: str, *, ended: bool = False) -> None:
        self.working, self.ended = kind, ended
        self.work_title.configure(text=title)
        self.work_text.configure(text=words)
        if ended:
            self.work_busy.pack_forget()
        elif not self.work_busy.winfo_manager():
            self.work_busy.pack(fill="x", pady=(self.look.px(3), 0))
        self.show_work()

    def show_work(self) -> None:
        """진행이나 끝난 조사를 탐색에 보인다. 그 화면을 보고 있으면 감추고, 끝난 조사는 한번 보면 지운다."""
        seen = self._watching(self.working)
        if seen and self.ended:
            self.work_text.configure(text="")
            self.ended = False
        if seen or not self.work_text.cget("text"):
            self.work.pack_forget()
        elif not self.work.winfo_manager():
            self.work.pack(side="bottom", fill="x", padx=self.look.px(12))

    def _watching(self, kind: str) -> bool:
        return self.place_now == kind and self.screens[kind].watching

    def job_ended(self, kind: str, words: str) -> None:
        """조사가 끝났다. 다른 화면이나 다른 창을 보고 있으면 알리고, 탐색에도 볼 때까지 남긴다."""
        self._tell_work(kind, words, "눌러서 결과 보기", ended=True)
        self.refresh_usage()
        if self.ended:
            self.toast.show(words, "보기", lambda: self.watch(kind), 8)
        if self.place_now == "history":
            self.screens["history"].list.load()
        notify_taskbar(self.root)

    # 여러 화면이 부르는 일 ---------------------------------------------------------------------------------------------

    def edit(self, query: dict, hints: dict[str, str] | None = None) -> bool:
        """지난 입력을 채워 입력 화면을 연다. `hints`는 칸 아래에 보일 고칠 점이다. 한 편 조사가 도는 중이면 열지 않는다."""
        search = self.screens["search"]
        if search.job_id:
            self.toast.show("지금 찾고 있는 논문이 끝나면 할 수 있어요")
            return False
        search.entry.fill(query, hints)
        search.write()
        self.go("search")
        return True

    def again(self, query: dict) -> None:
        """같은 입력으로 바로 다시 조사한다. 시작할 수 없으면 입력 화면에 까닭이 보인다."""
        if self.edit(query):
            self.screens["search"].entry.start()

    def choose_aside(self) -> None:
        """설정으로 가서 Aside를 설치한 곳을 고르게 한다."""
        self.go("settings")
        settings = self.screens["settings"]
        settings.page.see(settings.place)
        settings.browse()

    def open_aside(self) -> bool:
        """Aside를 켠다. 이미 켜져 있거나 켜는 중이면 다시 켜지 않는다(창이 하나 더 열린다). 켜는 중이면 참."""
        self.refresh_aside()
        if self.aside != "closed":
            self.toast.show("Aside가 이미 켜져 있어요")
            return False
        if time.monotonic() < self.opening_until:
            return True
        try:
            self.controller.open_aside()
        except OSError as exc:
            self.alert("Aside를 켜지 못했어요", f"시작 메뉴에서 켜 주세요. {exc}")
            return False
        self.opening_until = time.monotonic() + OPENING_MS / 1000
        return True

    def check(self) -> None:
        """설정을 열고 Aside를 점검한다(모델은 부르지 않는다)."""
        self.go("settings")
        if not self.screens["settings"].job_id:
            self.screens["settings"].check(False)

    # 전에 쓰던 기록 -------------------------------------------------------------------------------------------------

    def _offer_old(self) -> None:
        """처음 켰는데 exe 옆에 예전 판의 설정이나 결과가 있으면 가져올지 묻는다."""
        if (old := self.controller.old_records()) is not None:
            Ask(self.root, "전에 쓰던 기록을 가져올까요?", f"pubfinder 폴더에 {w.records_text(old)} 있어요. 복사해 오고, 원래 파일은 그대로 둬요.", "가져오기",
                lambda: self.bring(old.folder), "나중에",
                refused=lambda: self.toast.show("지난 결과는 설정의 '전에 쓰던 기록'에서 언제든 가져올 수 있어요"))

    def choose_old(self) -> None:
        """예전 pubfinder 폴더를 골라 기록을 가져온다."""
        name = filedialog.askdirectory(parent=self.root, title="전에 쓰던 pubfinder 폴더 고르기", mustexist=True)
        if name and self.controller.old_records(Path(name)) is None:
            self.alert("이 폴더에는 기록이 없어요", "예전 pubfinder.exe가 있던 폴더를 골라 주세요.")
        elif name:
            self.bring(Path(name))

    def bring(self, folder: Path) -> None:
        def done(brought: Brought | None, error: Exception | None) -> None:
            if brought is None:
                self.toast.hide()
                self.alert("기록을 가져오지 못했어요", w.open_problem(error))
                return
            self.toast.show(w.brought_text(*brought), seconds=8 if brought.failed else 4)
            if brought.settings and "settings" in self.screens:  # 가져온 설정이 보이게 다시 만든다.
                self.screens["settings"].leaving()  # 그사이 적던 것을 먼저 저장한다.
                self.screens.pop("settings").destroy()
            self.settings_changed()
            self.go(self.place_now)

        self.toast.show("가져오고 있어요", seconds=600)
        self.background(lambda: self.controller.bring(folder), done)

    def copy(self, words: str) -> None:
        self.root.clipboard_clear()
        self.root.clipboard_append(words)
        self.toast.show("복사했어요", seconds=1.6)

    def later(self, ms: int, callback: Callable[[], Any]) -> None:
        """창이 닫히는 중이면 다음 작업을 걸지 않는다."""
        if not self.closing:
            self.root.after(ms, callback)

    def background(self, work: Callable[[], Any], done: Callable[[Any, Exception | None], None]) -> None:
        """파일을 많이 읽고 쓰는 일을 뒤에서 하고, 끝나면 창 스레드에서 `done(답, 오류)`를 부른다."""
        answers: queue.SimpleQueue = queue.SimpleQueue()

        def run() -> None:
            try:
                answers.put((work(), None))
            except Exception as exc:  # noqa: BLE001 - 창 스레드에서 알린다.
                answers.put((None, exc))

        def check() -> None:
            if answers.empty():
                self.later(50, check)
            else:
                done(*answers.get())

        thread = threading.Thread(target=run, name="pubfinder-work", daemon=True)
        thread.start()  # 시작한 뒤에 목록에 넣는다. 창을 닫는 쪽은 시작하지 않은 일을 기다릴 수 없다.
        self._working = [other for other in self._working if other.is_alive()] + [thread]
        thread.join(0.05)  # 금방 끝나는 일이면 바로 보여 화면이 깜빡이지 않게 한다.
        check()

    def alert(self, title: str, words: str) -> None:
        Ask(self.root, title, words)

    def crashed(self, kind: type, value: BaseException) -> None:
        """뜻밖의 오류를 알린다. 1초마다 되풀이되는 일에서 나도 창은 하나만 띄운다."""
        if not self.closing and not any(isinstance(child, Ask) for child in self.root.winfo_children()):
            self.alert("프로그램에 문제가 생겼어요", f"껐다가 다시 켜 주세요. 자세한 내용은 pubfinder.log에 있어요(설정의 '폴더 열기').\n\n{kind.__name__}: {value}")

    def export(self, run_ids: list[str], stem: str, after: Callable[[], Any] = lambda: None) -> None:
        name = filedialog.asksaveasfilename(parent=self.root, title="결과 저장", initialfile=f"{stem}.xlsx",
                                            defaultextension=".xlsx", filetypes=SAVE_TYPES)
        if name:
            self.export_to(run_ids, name, after)

    def export_to(self, run_ids: list[str], name: str, after: Callable[[], Any] = lambda: None) -> None:
        def work() -> int:
            try:
                return self.controller.export(run_ids, name)
            except Exception as exc:
                self._unsaved = exc
                raise

        def done(count: int | None, error: Exception | None) -> None:
            if self.closing:
                return  # 여기서 띄운 물음은 창과 함께 사라진다. 닫기 전에 `_wait_closed`가 알린다.
            self._unsaved = None
            if count is None:
                self.toast.hide()
                self.alert("저장하지 못했어요", w.save_problem(error))
                return
            missed = f" 읽지 못한 {len(run_ids) - count}편은 뺐어요." if count < len(run_ids) else ""
            self.toast.show(f"{count}편을 저장했어요.{missed}", "열기", lambda: self.open_path(Path(name)), 8)
            after()

        self.toast.show("저장하고 있어요", seconds=60)
        self.background(work, done)

    def write(self, work: Callable[[], Any], words: str, path: Path) -> None:
        """작은 파일을 바로 쓰고 알린다."""
        try:
            work()
        except OSError as exc:
            self.alert("저장하지 못했어요", w.save_problem(exc))
            return
        self.toast.show(words, "열기", lambda: self.open_path(path), 8)

    def open_folder(self, run_id: str = "") -> None:
        try:
            self.controller.open_folder(run_id)
        except (OSError, ValueError) as exc:
            self.alert("폴더를 열지 못했어요", w.folder_problem(exc))

    def open_path(self, path: Path) -> None:
        try:
            self.controller.opener(path)
        except OSError as exc:
            self.alert("파일을 열지 못했어요", str(exc))

    # 닫기 --------------------------------------------------------------------------------------------------------

    def close(self, *, ask: bool = True) -> None:
        if self.closing:
            return
        if "settings" in self.screens:
            self.screens["settings"].leaving()
        if ask and (kinds := self.controller.unfinished()):
            self._unfold()
            if asked := [child for child in self.root.winfo_children() if isinstance(child, Ask)]:
                asked[-1].lift()  # 이미 떠 있는 물음에 먼저 답한다.
                return
            title, words, stay = w.closing_text(kinds)
            Ask(self.root, title, words, "멈추고 끝내기", lambda: self.close(ask=False), stay, danger=True)
            return
        self.closing = True
        self.toast.hide()
        cover = frame(self.root, background=PAGE)
        cover.place(relwidth=1, relheight=1)
        text(cover, "하던 일을 마무리하고 있어요. 곧 닫혀요.", "big").place(relx=0.5, rely=0.45, anchor="center")
        threading.Thread(target=self._shutdown, name="pubfinder-shutdown", daemon=True).start()
        self.root.after(50, self._wait_closed)

    def _unfold(self) -> None:
        """작업 표시줄에서 닫았을 수 있다. 물음이 최소화한 창과 함께 숨지 않게 편다."""
        if self.root.state() == "iconic":
            self.root.deiconify()

    def _shutdown(self) -> None:
        try:
            self.controller.shutdown()
            for thread in self._working:  # 엑셀로 저장하던 중이면 마저 쓴다.
                thread.join(30)
        finally:
            self._closed.set()

    def _wait_closed(self) -> None:
        if not self._closed.is_set():
            self.root.after(100, self._wait_closed)
        elif self._unsaved is not None:
            said, self._unsaved = w.save_problem(self._unsaved), None
            self._unfold()
            Ask(self.root, "결과를 저장하지 못했어요", said, command=self._wait_closed, refused=self._wait_closed)
        elif self.controller.left_running():  # 멈추지 못한 세션은 사용료를 계속 쓸 수 있다.
            self._unfold()
            Ask(self.root, "Aside를 한번 봐 주세요", w.say(LEFT_RUNNING), command=self.root.destroy, refused=self.root.destroy)
        else:
            self.root.destroy()
