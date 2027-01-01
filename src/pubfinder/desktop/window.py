"""pubfinder Windows 창(tkinter). 화면은 `Controller`만 부르고, 조사는 작업 대기열 스레드에서 돈다.

창은 1초마다 작업 상태를 읽어 진행 단계와 결과를 그린다. 지난 결과 읽기와 엑셀 저장은 창이 멈추지 않게 뒤에서 한다.
창을 닫으면 진행 중인 조사의 Aside 세션을 멈추고 끝낸다.
"""

from __future__ import annotations

import os
import queue
import threading
import time
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from tkinter import font as tkfont
from typing import Any, Callable

from ..present import FieldView, Quote, field_views, notices, state_of
from ..runner import LEFT_RUNNING
from .controller import BatchError, Controller
from .labels import (
    CHECK_LABELS,
    EFFORT_LABELS,
    JOB_LABELS,
    elapsed_text,
    hint_for,
    item_text,
    lines_text,
    run_time,
    usage_text,
)
from .storage import DEFAULT_FALLBACK_MODEL, DEFAULT_MODEL

WINDOW_TITLE = "pubfinder"
POLL_MS = 1000
FINISHED = {"done", "failed", "cancelled", "stopped"}
# 창의 크기와 가장 작게 줄일 수 있는 크기(96dpi 기준). 화면이 작으면 화면에 맞춘다.
WINDOW_SIZE, LEAST_SIZE = (1180, 780), (960, 640)
SPI_GETWORKAREA = 48
SM_CYCAPTION, SM_CXSIZEFRAME, SM_CYSIZEFRAME, SM_CXPADDEDBORDER = 4, 32, 33, 92
COLORS = {"bad": "#b3261e", "warn": "#8a5a00", "ok": "#1e6b34", "muted": "#5f6368", "link": "#0b57d0"}
CONFIRMED_NOTE = ("'확인'은 따로 한 두 조사의 값이 같다는 뜻이고, '원문 확인'은 근거 주소를 다시 열어 그 문장을 찾았다는 뜻입니다.")
VENUE_ONLY = "학술대회에서 발표한 논문만 됩니다. 학술지 논문은 찾지 못합니다."
WITHOUT_YEAR = "연도를 모르면 개최국과 국내·국제 구분은 확인하지 않습니다."
DIFFERS = "입력과 다름 · "
ASIDE_BUSY = "조사하는 동안에는 Aside를 다른 일에 쓰지 마세요. 조사가 엉킬 수 있습니다."
SAVE_TYPES = [("엑셀 파일", "*.xlsx"), ("CSV 파일", "*.csv")]


# 공통 부품 ---------------------------------------------------------------------------------------------------------

def setup_style(root: tk.Tk) -> None:
    """맑은 고딕(있으면)과 Windows 기본 테마. 표 줄 높이를 글자 크기에 맞춘다."""
    families = set(tkfont.families(root))
    family = next((name for name in ("Malgun Gothic", "맑은 고딕") if name in families), "")
    for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont", "TkCaptionFont", "TkTooltipFont"):
        try:
            named = tkfont.nametofont(name)
        except tk.TclError:
            continue
        named.configure(size=10, **({"family": family} if family else {}))
    style = ttk.Style(root)
    if "vista" in style.theme_names():
        style.theme_use("vista")
    base = tkfont.nametofont("TkDefaultFont")
    heading, strong = base.copy(), base.copy()
    heading.configure(size=12, weight="bold")
    strong.configure(weight="bold")
    root._pubfinder_fonts = {"heading": heading, "strong": strong}  # type: ignore[attr-defined] - 글꼴이 사라지지 않게 잡아 둔다.
    style.configure("Heading.TLabel", font=heading)
    for name, color in COLORS.items():
        style.configure(f"{name.title()}.TLabel", foreground=color)
        style.configure(f"Heading{name.title()}.TLabel", foreground=color, font=heading)
    style.configure("Treeview", rowheight=base.metrics("linespace") + 8)


def scale_of(widget: tk.Misc) -> float:
    """화면 배율(96dpi = 1.0). 표 칸 폭처럼 픽셀로 정한 크기에 곱한다."""
    try:
        return max(1.0, float(widget.tk.call("tk", "scaling")) / (96 / 72))
    except (tk.TclError, ValueError):
        return 1.0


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


def set_columns(tree: ttk.Treeview, columns: tuple[tuple[str, str, int, bool], ...], fixed_min: bool = False) -> None:
    """표 칸 제목과 폭. 폭은 96dpi 기준 픽셀이라 화면 배율을 곱한다(150%에서 결과 칸의 글이 잘렸다)."""
    scale = scale_of(tree)
    for column, text, width, stretch in columns:
        width = round(width * scale)
        least = width if fixed_min and not stretch else round((120 if fixed_min else 40) * scale)
        tree.heading(column, text=text, anchor="w")
        tree.column(column, width=width, minwidth=least, stretch=stretch, anchor="w")


def shorten(text: str, width: int, measure: Callable[[str], int]) -> str:
    """칸에 다 들어가지 않는 글은 잘린 것을 알 수 있게 끝에 '…'를 붙인다."""
    text = " ".join(text.split())
    if measure(text) <= width:
        return text
    low, high = 0, len(text)
    while low < high:
        middle = (low + high + 1) // 2
        low, high = (middle, high) if measure(text[:middle] + "…") <= width else (low, middle - 1)
    return text[:low].rstrip() + "…"


def add_scrollbar(widget: Any, parent: tk.Misc) -> None:
    """표나 글 상자를 세로 스크롤 막대와 함께 놓는다."""
    scroll = ttk.Scrollbar(parent, orient="vertical", command=widget.yview)
    widget.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    widget.pack(side="left", fill="both", expand=True)


def select_on_focus(tree: ttk.Treeview) -> None:
    """키보드로 표에 들어오면 첫 줄을 골라 화살표로 바로 움직이게 한다. 마우스로 누른 줄은 그대로 둔다."""
    def pick() -> None:
        rows = tree.get_children()
        if rows and not tree.focus():
            tree.focus((tree.selection() or rows)[0])
        if rows and not tree.selection():
            tree.selection_set(tree.focus())

    tree.bind("<FocusIn>", lambda _event: tree.after_idle(pick), add="+")


def move_with_tab(box: tk.Text) -> None:
    """글 상자에서 탭 키로 다음 칸, Shift+탭으로 앞 칸에 가게 한다. Tk의 글 상자는 탭 글자를 넣거나 Shift+탭을 막는다."""
    box.bind("<Tab>", lambda event: (event.widget.tk_focusNext().focus_set(), "break")[1])
    box.bind("<Shift-Tab>", lambda event: (event.widget.tk_focusPrev().focus_set(), "break")[1])
    for keys in ("<Control-Tab>", "<Control-Shift-Tab>"):
        box.bind(keys, lambda _event: None)  # 위의 두 처리가 탭을 옮기는 키까지 가져가지 않게 한다.


class ReadOnlyText(tk.Text):
    """줄바꿈되는 읽기 전용 글 상자. 글을 골라 복사할 수 있고, 주소는 누르면 웹 브라우저로 열린다."""

    def __init__(self, parent: tk.Misc, height: int) -> None:
        super().__init__(parent, height=height, wrap="word", relief="flat", borderwidth=0, padx=6, pady=4,
                         highlightthickness=1, highlightbackground="#d0d0d0", highlightcolor=COLORS["link"],
                         font="TkDefaultFont", cursor="arrow", takefocus=1)
        for name, color in COLORS.items():
            self.tag_configure(name, foreground=color)
        self.tag_configure("strong", font=getattr(self.winfo_toplevel(), "_pubfinder_fonts", {}).get("strong", "TkDefaultFont"))
        self.tag_configure("link", underline=True)
        self.tag_bind("link", "<Enter>", lambda _event: self.configure(cursor="hand2"))
        self.tag_bind("link", "<Leave>", lambda _event: self.configure(cursor="arrow"))
        # 글을 고칠 수 없는 상자라 화살표는 커서가 아니라 글을 옮긴다.
        for key, lines in (("<Up>", -1), ("<Down>", 1)):
            self.bind(key, lambda _event, lines=lines: (self.yview_scroll(lines, "units"), "break")[1])
        move_with_tab(self)
        self._links: list[str] = []
        self.configure(state="disabled")

    def set(self, parts: list[tuple[str, str]] | str) -> None:
        """(글, 모양) 조각들을 보인다. 모양 자리에 웹 주소를 넣으면 누르는 주소가 된다."""
        self.configure(state="normal")
        self.delete("1.0", "end")
        if self._links:
            self.tag_delete(*self._links)
            self._links = []
        for text, tag in ([(parts, "")] if isinstance(parts, str) else parts):
            tags: tuple[str, ...] = (tag,) if tag else ()
            if is_web_url(tag):
                tags = ("link", f"link-{len(self._links)}")
                self._links.append(tags[1])
                self.tag_bind(tags[1], "<ButtonRelease-1>", lambda _event, url=tag: self._open(url))
            self.insert("end", text, tags)
        self.configure(state="disabled")

    def _open(self, url: str) -> None:
        if not self.tag_ranges("sel"):  # 복사하려고 주소를 끌어서 고른 것은 누른 것이 아니다.
            webbrowser.open(url)

    def fit(self, max_lines: int = 6) -> None:
        """높이를 지금 폭에서 보이는 줄 수(줄바꿈 포함)에 맞춘다. 아직 그려지지 않았으면 그대로 둔다."""
        try:
            counted = self.count("1.0", "end-1c", "displaylines")
        except tk.TclError:
            return
        lines = counted[0] if isinstance(counted, tuple) else counted
        if not lines or self.winfo_width() <= 1:
            return
        lines = max(1, min(max_lines, int(lines)))
        if int(self.cget("height")) != lines:
            self.configure(height=lines)


def wrap_label(parent: tk.Misc, text: str = "", style: str = "TLabel") -> ttk.Label:
    """폭에 맞춰 줄바꿈되는 글. 처음 줄바꿈 폭을 정해 둬서, 그려지기 전 긴 글이 창 배치를 넓히지 않게 한다."""
    label = ttk.Label(parent, text=text, style=style, justify="left", wraplength=360)

    def rewrap(event: tk.Event) -> None:
        width = max(200, event.width - 8)
        if abs(width - int(float(str(label.cget("wraplength")) or 0))) > 4:
            label.configure(wraplength=width)

    label.bind("<Configure>", rewrap)
    return label


def place_sash(panes: ttk.PanedWindow, share: float, minimum: int) -> None:
    """나눔 막대를 비율로 놓고 창 크기가 바뀌어도 그 비율을 지킨다. 사용자가 막대를 옮기면 그 비율로 바꾼다.

    처음 그려질 때 한 번만 놓으면, 바깥 칸의 크기가 정해지기 전이라 작은 화면에서 아래 칸이 보이지 않았다.
    """
    horizontal = str(panes.cget("orient")) == "horizontal"
    least = round(minimum * scale_of(panes))

    def size() -> int:
        return panes.winfo_width() if horizontal else panes.winfo_height()

    def place() -> None:
        if size() > 1:
            panes.sashpos(0, max(least, int(size() * share)))

    def moved(_event: tk.Event) -> None:
        nonlocal share
        if size() > 1:
            share = panes.sashpos(0) / size()

    panes.bind("<Configure>", lambda _event: panes.after_idle(place))
    panes.bind("<ButtonRelease-1>", moved)


def run_loop(root: tk.Tk, interval: float = 0.04) -> None:
    """`root.mainloop()` 대신 쓰는 이벤트 고리.

    Windows에서 다른 프로그램이 창에 메시지를 보내 그려 가면(창 캡처로 재현, 6번에 1번꼴) Tk의 타이머 깨우기(WM_TIMER)가
    끊겨 `after()`로 건 일(조사 진행 표시)이 멈출 때가 있었다. 짧은 간격으로 update()를 직접 불러, 타이머가 메시지가 아니라
    시각으로 돌게 한다. 창이 닫히면(destroy) 끝난다.
    """
    while True:
        try:
            root.winfo_exists()
            root.update()
        except tk.TclError:
            return
        time.sleep(interval)


def is_web_url(url: str) -> bool:
    return str(url or "").lower().startswith(("http://", "https://"))


# 결과 보기 ---------------------------------------------------------------------------------------------------------

class ResultView(ttk.Frame):
    """조사 한 건의 결과: 상태, 직접 볼 것, 항목 13개 표, 고른 항목의 근거 문장과 조사별로 찾은 값."""

    def __init__(self, parent: tk.Misc, app: "App") -> None:
        super().__init__(parent, padding=(8, 4))
        self.app = app
        self.run_id = ""
        self.views: dict[str, FieldView] = {}
        self.url = ""
        head = ttk.Frame(self)
        head.pack(fill="x")
        self.status = ttk.Label(head, style="Heading.TLabel")
        self.status.pack(side="left")
        self.open_button = ttk.Button(head, text="결과 폴더 열기", command=self._open)
        self.open_button.pack(side="right")
        self.export_button = ttk.Button(head, text="저장…", command=self._export)
        self.export_button.pack(side="right", padx=(0, 6))
        self.meaning = wrap_label(self)
        self.meaning.pack(fill="x", pady=(2, 0))
        self.input = wrap_label(self, style="Muted.TLabel")
        self.input.pack(fill="x", pady=(2, 4))
        self.notice = ReadOnlyText(self, height=3)
        # 글이 줄바꿈돼도 다 보이게, 폭이 바뀔 때마다 보이는 줄 수에 맞춰 높이를 고친다.
        self.notice.bind("<Configure>", lambda _event: self.notice.fit(), add="+")
        # 아래쪽 줄을 먼저 배치해 창이 작아도 늘 보이게 하고, 표와 근거 칸이 남은 자리를 나눠 쓴다.
        foot = ttk.Frame(self)
        foot.pack(side="bottom", fill="x", pady=(4, 0))
        self.link_button = ttk.Button(foot, text="근거 열기(웹 브라우저)", command=self._open_link, state="disabled")
        self.link_button.pack(side="left")
        wrap_label(foot, CONFIRMED_NOTE, "Muted.TLabel").pack(side="left", fill="x", expand=True, padx=8)
        self.body = ttk.PanedWindow(self, orient="vertical")
        self.body.pack(fill="both", expand=True)
        table, detail = ttk.Frame(self.body), ttk.Frame(self.body)
        self.body.add(table, weight=3)
        self.body.add(detail, weight=2)
        place_sash(self.body, 0.58, 90)
        self.tree = ttk.Treeview(table, columns=("result", "value", "source"), show="tree headings", selectmode="browse",
                                 height=4)
        # 값 칸만 늘고 줄어든다. 처음 폭의 합을 좁은 창(한 건 조사 탭 오른쪽)보다 작게 둬 원문 칸이 잘리지 않게 한다.
        set_columns(self.tree, (("#0", "항목", 128, False), ("result", "결과", 84, False),
                                ("value", "값 / 확인하지 못한 까닭", 220, True), ("source", "원문", 126, False)), fixed_min=True)
        for tone in ("ok", "warn", "muted"):
            self.tree.tag_configure(tone, foreground=COLORS[tone])
        add_scrollbar(self.tree, table)
        select_on_focus(self.tree)
        self.tree.bind("<<TreeviewSelect>>", lambda _event: self._show_detail())
        self.tree.bind("<Configure>", lambda _event: self._fit_values(), add="+")
        self.tree.bind("<ButtonRelease-1>", lambda _event: self._fit_values(), add="+")  # 칸 너비를 끌어서 바꾼 뒤
        self.detail = ReadOnlyText(detail, height=4)
        add_scrollbar(self.detail, detail)
        self.clear()

    def clear(self, text: str = "") -> None:
        self.run_id, self.views, self.url = "", {}, ""
        self.status.configure(text=text or "결과가 여기에 나옵니다", style="Muted.TLabel")
        self.meaning.configure(text="")
        self.input.configure(text="")
        self.notice.pack_forget()
        self.tree.delete(*self.tree.get_children())
        self.detail.set("")
        for button in (self.export_button, self.open_button, self.link_button):
            button.configure(state="disabled")

    def show_run(self, run_id: str) -> None:
        try:
            result = self.app.controller.result(run_id)
        except (OSError, ValueError) as exc:
            self.clear()
            gone = isinstance(exc, FileNotFoundError)
            self.status.configure(text="결과 파일이 없습니다. 지웠거나 옮겼습니다." if gone
                                  else f"결과를 읽지 못했습니다: {exc}", style="Bad.TLabel")
            return
        self.render(result, run_id)

    def render(self, result: dict, run_id: str) -> None:
        self.clear()
        self.run_id = run_id
        state = state_of(result)
        self.status.configure(text=state.label, style=f"Heading{state.tone.title()}.TLabel")
        self.meaning.configure(text=state.detail)
        query = result.get("query") or {}
        line = f"입력: {query.get('title', '')} / {query.get('venue', '')} / {', '.join(query.get('authors') or [])}"
        self.input.configure(text=line + (f" / {query['year']}" if query.get("year") else "")
                             + (f"    (조사 {run_time(run_id)})" if run_time(run_id) else ""))
        parts: list[tuple[str, str]] = []
        if state.key == "failed":
            reason = str(result.get("reason") or "")
            hint = hint_for(reason)
            parts.append((f"{hint or reason}\n", "bad"))
            if hint:
                parts.append((f"오류 코드: {reason}\n", "muted"))
        parts += [(f"• {note}\n", "warn") for note in notices(result)]
        if parts:
            self.notice.configure(height=min(6, sum(text.count("\n") for text, _ in parts)))
            self.notice.set(parts)
            self.notice.pack(fill="x", pady=(0, 6), before=self.body)
            self.notice.fit()
        for view in field_views(result):
            self.views[view.name] = view
            self.tree.insert("", "end", iid=view.name, text=view.label, tags=(view.tone,))
        self._fit_values()
        if self.views:
            self.detail.set([("줄을 고르면 그 항목의 근거 문장과 주소, 조사별로 찾은 값이 여기에 나옵니다.", "muted")])
        self.export_button.configure(state="normal")
        self.open_button.configure(state="normal")

    def _fit_values(self) -> None:
        """값 칸에 다 들어가지 않는 글은 '…'로 줄인다. 전체 글은 줄을 고르면 아래에 나온다."""
        if not self.views:
            return
        measure = tkfont.nametofont("TkDefaultFont").measure
        width = self.tree.column("value", "width") - round(12 * scale_of(self))
        for name, view in self.views.items():
            # '입력과 다름'은 '…'가 붙는 값 칸에 적는다. 좁은 원문 칸에 적으면 뒤의 '원문 확인'이 표시 없이 잘린다.
            value = (DIFFERS if view.differs else "") + (view.value if view.confirmed else view.reason)
            self.tree.item(name, values=(view.mark, shorten(value, width, measure), view.proof.removeprefix(DIFFERS)))

    @staticmethod
    def _quote_parts(quotes: tuple[Quote, ...], *, roles: bool = True) -> list[tuple[str, str]]:
        parts: list[tuple[str, str]] = []
        for quote in quotes:
            if quote.text:
                parts.append((f"“{quote.text}”\n", ""))
            line = ("원문 확인" if quote.ok else quote.why, quote.roles if roles else "", quote.locator)
            parts.append((" · ".join(part for part in line if part) + "\n", "ok" if quote.ok else "warn"))
            if quote.url:
                parts += [(quote.url, quote.url), ("\n", "")]
        return parts

    def _show_detail(self) -> None:
        selected = self.tree.selection()
        view = self.views.get(selected[0]) if selected else None
        if view is None:
            return
        parts = [(f"{view.label}  ", "strong"), (view.mark, view.tone)]
        if view.confirmed:
            how = " · 한 번 더 확인해 일치" if view.by_confirmation else ""
            parts += [(f" · {view.proof}{how}\n", view.tone), (f"{view.value}\n", "strong"), *self._quote_parts(view.quotes)]
        else:
            parts.append((f" · {view.reason}\n", view.tone))
        for found in view.found:
            parts.append((f"{found.role}: {found.value or '찾지 못함'}" + (f" ({found.memo})" if found.memo else "") + "\n",
                          "muted" if view.confirmed or not found.value else "strong"))
            if not view.confirmed:
                parts += self._quote_parts(found.quotes, roles=False)
        self.detail.set(parts)
        self.detail.yview_moveto(0)
        quotes = view.quotes or tuple(quote for found in view.found for quote in found.quotes)
        self.url = next((quote.url for quote in quotes if is_web_url(quote.url)), "")
        self.link_button.configure(state="normal" if self.url else "disabled")

    def _open_link(self) -> None:
        if self.url:
            webbrowser.open(self.url)

    def _export(self) -> None:
        if self.run_id:
            self.app.export([self.run_id], f"pubfinder-{self.run_id}")

    def _open(self) -> None:
        if self.run_id:
            self.app.open_folder(self.run_id)


# 한 건 조사 --------------------------------------------------------------------------------------------------------

class SearchTab(ttk.Frame):
    def __init__(self, parent: tk.Misc, app: "App") -> None:
        super().__init__(parent)
        self.app = app
        self.job_id = ""
        self.started = 0.0
        panes = ttk.PanedWindow(self, orient="horizontal")
        panes.pack(fill="both", expand=True)
        form = ttk.Frame(panes, padding=12)
        self.result = ResultView(panes, app)
        panes.add(form, weight=2)
        panes.add(self.result, weight=5)
        place_sash(panes, 0.34, 340)
        ttk.Label(form, text="논문 한 편 조사", style="Heading.TLabel").pack(anchor="w")
        self.title = self._text(form, "논문명", "한글 또는 영문", 3)
        self.venue = self._entry(form, "학술대회명", "예: 한국컴퓨터종합학술대회 2026")
        self.year = self._entry(form, "연도", "예: 2026 · 학술대회명에 있으면 비워도 됩니다", width=12)
        self.authors = self._text(form, "저자", "한 줄에 한 명, 또는 세미콜론(;)으로 구분", 4)
        form.bind("<Configure>", self._fit_boxes)
        self.actions = ttk.Frame(form)
        self.actions.pack(fill="x", pady=(10, 4))
        self.start_button = ttk.Button(self.actions, text="조사 시작", style="Accent.TButton", command=self.start)
        self.start_button.pack(side="left")
        ttk.Button(self.actions, text="입력 지우기", command=self.reset).pack(side="left", padx=6)
        self.message = wrap_label(form, style="Bad.TLabel")
        self.message.pack(fill="x")
        # 설명은 맨 아래에 둔다. 자리를 나중에 받으므로 작은 화면에서는 칸과 단추보다 먼저 잘린다.
        self.usage = wrap_label(form, usage_text(None), "Muted.TLabel")
        self.usage.pack(fill="x", pady=(4, 0))
        for text in (ASIDE_BUSY, VENUE_ONLY, WITHOUT_YEAR):
            wrap_label(form, text, "Muted.TLabel").pack(fill="x", pady=(2, 0))
        self.progress = ttk.Frame(form)
        self.bar = ttk.Progressbar(self.progress, mode="indeterminate")
        self.bar.pack(fill="x")
        line = ttk.Frame(self.progress)
        line.pack(fill="x", pady=(4, 0))
        self.cancel_button = ttk.Button(line, text="취소", command=self.cancel)
        self.cancel_button.pack(side="right")
        self.stage = wrap_label(line, "대기 중")
        self.stage.pack(side="left", fill="x", expand=True)

    def _fit_boxes(self, event: tk.Event) -> None:
        """창이 낮으면 글 상자를 두 줄로 줄여 단추와 오류 글이 보이게 한다. 이 칸의 높이는 창이 정해 되풀이되지 않는다."""
        line = tkfont.nametofont("TkDefaultFont").metrics("linespace")
        roomy = event.height >= 18 * line + 150  # 칸과 단추를 다 놓는 데 드는 글 줄 수와 여백(픽셀)
        for box, lines in ((self.title, 3 if roomy else 2), (self.authors, 4 if roomy else 2)):
            if int(box.cget("height")) != lines:
                box.configure(height=lines)

    def _label(self, parent: tk.Misc, text: str, hint: str) -> None:
        row = ttk.Frame(parent)
        row.pack(fill="x", pady=(8, 2))
        ttk.Label(row, text=text).pack(side="left")
        ttk.Label(row, text=hint, style="Muted.TLabel").pack(side="left", padx=6)

    def _text(self, parent: tk.Misc, text: str, hint: str, height: int) -> tk.Text:
        self._label(parent, text, hint)
        box = tk.Text(parent, height=height, width=40, wrap="word", font="TkDefaultFont", undo=True,
                      relief="flat", borderwidth=0, highlightthickness=1, highlightbackground="#adadad",
                      highlightcolor="#0078d4", padx=4, pady=3)
        box.pack(fill="x")
        move_with_tab(box)
        return box

    def _entry(self, parent: tk.Misc, text: str, hint: str, width: int = 40) -> ttk.Entry:
        self._label(parent, text, hint)
        entry = ttk.Entry(parent, width=width)
        entry.pack(anchor="w", fill="x" if width >= 40 else "none")
        return entry

    def reset(self) -> None:
        for box in (self.title, self.authors):
            box.delete("1.0", "end")
        for entry in (self.venue, self.year):
            entry.delete(0, "end")
        self.message.configure(text="")
        self.title.focus_set()

    def start(self) -> None:
        self.message.configure(text="")
        if not self.app.save_settings_if_dirty(self.message):
            return
        try:
            job = self.app.controller.submit_search(self.title.get("1.0", "end"), self.venue.get(),
                                                    self.authors.get("1.0", "end"), self.year.get())
        except ValueError as exc:
            self.message.configure(text=f"{exc} {hint_for(str(exc))}".strip())
            return
        self.job_id, self.started = job.id, time.monotonic()
        self.result.clear("조사 중입니다…")
        self.start_button.configure(state="disabled")
        self.cancel_button.configure(state="normal")
        self.stage.configure(text="대기 중")
        # '조사 시작' 줄의 자리에 놓는다. 맨 아래에 두었더니 작은 화면에서 취소 단추가 창 밖으로 잘렸다.
        self.progress.pack(fill="x", pady=(10, 4), after=self.actions)
        self.actions.pack_forget()
        self.bar.start(15)
        self.app.refresh_state()
        self.poll()

    def poll(self) -> None:
        view = self.app.controller.job(self.job_id)
        if view is None:
            self.finish(None)
            return
        item = (view.get("items") or [{}])[0]
        if view["state"] == "queued":
            stage = "앞 작업이 끝나기를 기다리는 중"
        else:
            stage = item.get("stage") or JOB_LABELS.get(item.get("state", ""), "")
        if self.cancel_button.instate(["disabled"]):
            stage = "취소하는 중"
        self.stage.configure(text=f"{stage} · {elapsed_text(time.monotonic() - self.started)}")
        if view["state"] in FINISHED:
            self.finish(view)
        else:
            self.app.later(POLL_MS, self.poll)

    def finish(self, view: dict | None) -> None:
        self.bar.stop()
        self.actions.pack(fill="x", pady=(10, 4), before=self.progress)
        self.progress.pack_forget()
        self.start_button.configure(state="normal")
        item = ((view or {}).get("items") or [{}])[0]
        if item.get("run_id"):
            self.result.show_run(item["run_id"])
        else:
            self.result.clear()
            error = item.get("error") or (view or {}).get("error") or "조사를 끝내지 못했습니다"
            if (view or {}).get("state") == "cancelled":
                error = "조사를 취소했습니다."
            self.message.configure(text=hint_for(error) or error)
        self.job_id = ""
        self.app.refresh_state()
        self.app.refresh_usage()

    def cancel(self) -> None:
        if self.job_id:
            self.app.controller.cancel(self.job_id)
            self.cancel_button.configure(state="disabled")
            self.stage.configure(text="취소하는 중")


# 여러 건 조사 ------------------------------------------------------------------------------------------------------

def read_csv_file(path: Path) -> tuple[str, str]:
    """CSV 글과 안내. 엑셀의 'CSV UTF-8'이 아니라 일반 'CSV'(한국어 Windows는 CP949)로 저장한 파일도 읽는다."""
    raw = path.read_bytes()
    try:
        return raw.decode("utf-8-sig"), ""
    except UnicodeDecodeError:
        return raw.decode("cp949", errors="replace"), "UTF-8이 아니어서 한국어 Windows 기본 인코딩(CP949)으로 읽었습니다."


class BatchTab(ttk.Frame):
    def __init__(self, parent: tk.Misc, app: "App") -> None:
        super().__init__(parent)
        self.app = app
        self.job: dict = {}
        self.path: Path | None = None
        self.notes = ""  # 파일을 읽을 때 나온 안내(건너뛴 줄 등). 끝난 뒤에도 함께 보인다.
        self.running = ""  # 지금 조사하는 줄
        panes = ttk.PanedWindow(self, orient="vertical")
        panes.pack(fill="both", expand=True)
        top = ttk.Frame(panes, padding=12)
        self.result = ResultView(panes, app)
        panes.add(top, weight=2)
        panes.add(self.result, weight=5)
        place_sash(panes, 0.42, 240)
        self.heading = ttk.Label(top, text="여러 건 조사", style="Heading.TLabel")
        self.heading.pack(anchor="w")
        # 시작하기 전에만 필요한 글이다. 조사를 시작하면 치워 표에 자리를 준다.
        self.guide = ttk.Frame(top)
        self.guide.pack(fill="x", pady=(2, 6))
        wrap_label(self.guide, "엑셀에서 논문명, 학술대회명, 저자, 연도 칸으로 표를 만들어 CSV UTF-8 형식으로 저장해 고르세요(칸 이름은 title, "
                               "venue, authors, year도 됩니다). 저자가 여러 명이면 세미콜론(;)으로 나눕니다. 한 번에 200건까지 받고, 한 건씩 "
                               f"차례로 조사합니다. {VENUE_ONLY}", "Muted.TLabel").pack(fill="x")
        self.usage = wrap_label(self.guide, usage_text(None), "Muted.TLabel")
        self.usage.pack(fill="x")
        wrap_label(self.guide, ASIDE_BUSY, "Muted.TLabel").pack(fill="x")
        actions = ttk.Frame(top)
        actions.pack(fill="x")
        ttk.Button(actions, text="CSV 파일 고르기…", command=self.choose).pack(side="left")
        self.file_label = ttk.Label(actions, text="고른 파일 없음", style="Muted.TLabel")
        self.file_label.pack(side="left", padx=8)
        self.start_button = ttk.Button(actions, text="조사 시작", style="Accent.TButton", command=self.start)
        self.start_button.pack(side="right")
        ttk.Button(actions, text="예시 CSV 저장…", command=self.save_sample).pack(side="right", padx=6)
        self.message = wrap_label(top)
        self.message.pack(fill="x", pady=(6, 0))
        bar = ttk.Frame(top)
        bar.pack(fill="x", pady=(6, 4))
        self.status = ttk.Label(bar, text="")
        self.status.pack(side="left")
        self.cancel_button = ttk.Button(bar, text="취소", command=self.cancel, state="disabled")
        self.cancel_button.pack(side="right")
        self.leftover_button = ttk.Button(bar, text="남은 논문 저장…", command=self.save_leftover, state="disabled")
        self.leftover_button.pack(side="right", padx=6)
        self.export_button = ttk.Button(bar, text="결과 저장…", command=self.export, state="disabled")
        self.export_button.pack(side="right")
        ttk.Label(top, text="줄을 고르면 아래에 결과가 나옵니다.", style="Muted.TLabel").pack(side="bottom", anchor="w", pady=(4, 0))
        body = ttk.Frame(top)
        body.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(body, columns=("title", "venue", "state", "date", "count"), show="tree headings",
                                 selectmode="browse", height=3)
        set_columns(self.tree, (("#0", "#", 46, False), ("title", "논문명", 310, True),
                                ("venue", "학술대회", 150, True), ("state", "진행", 230, True),
                                ("date", "발표일", 92, False), ("count", "확인", 60, False)))
        for tone in ("bad", "warn", "muted"):
            self.tree.tag_configure(tone, foreground=COLORS[tone])
        add_scrollbar(self.tree, body)
        select_on_focus(self.tree)
        self.tree.bind("<<TreeviewSelect>>", lambda _event: self._select())

    def choose(self) -> None:
        name = filedialog.askopenfilename(parent=self, title="조사할 CSV 고르기",
                                          filetypes=[("CSV 파일", "*.csv"), ("모든 파일", "*.*")])
        if name:
            self.path = Path(name)
            self.file_label.configure(text=self.path.name, style="TLabel")
            if self.job.get("state") in {"queued", "running"}:
                return  # 조사하는 동안에는 설명을 펴지 않는다. 표와 취소 단추를 밀어낸다.
            self._message("")  # 앞 파일의 안내가 새 파일의 것으로 보이지 않게 한다.
            if not self.guide.winfo_manager():
                self.guide.pack(fill="x", pady=(2, 6), after=self.heading)

    def save_sample(self) -> None:
        name = filedialog.asksaveasfilename(parent=self, title="예시 CSV 저장", initialfile="pubfinder-sample.csv",
                                            defaultextension=".csv", filetypes=[("CSV 파일", "*.csv")])
        if name:
            self.app.saved_now(lambda: self.app.controller.save_sample_csv(name), f"예시 CSV를 저장했습니다: {Path(name)}")

    def _message(self, text: str, kind: str = "") -> None:
        self.message.configure(text=text, style=f"{kind.title()}.TLabel" if kind else "TLabel")

    def start(self) -> None:
        if self.path is None:
            self._message("CSV 파일을 고르세요.", "bad")
            return
        try:
            text, note = read_csv_file(self.path)
        except OSError as exc:
            self._message(f"파일을 읽지 못했습니다: {exc}", "bad")
            return
        if not self.app.save_settings_if_dirty(self.message):
            return
        try:
            job, errors = self.app.controller.submit_batch(text)
        except BatchError as exc:
            self._message(" · ".join(filter(None, (str(exc), lines_text(exc.errors)))), "bad")
            return
        except ValueError as exc:
            self._message(f"{exc} {hint_for(str(exc))}".strip(), "bad")
            return
        self.notes = " ".join(filter(None, (note, f"건너뛴 줄: {lines_text(errors)}" if errors else "")))
        self._message(f"{len(job.items)}건을 차례로 조사합니다. {self.notes}".strip(), "warn" if errors else "")
        self.guide.pack_forget()
        self.tree.delete(*self.tree.get_children())
        self.result.clear()
        self.start_button.configure(state="disabled")
        self.cancel_button.configure(state="normal")
        self.leftover_button.configure(state="disabled")
        self.job = job.view()
        self.app.refresh_state()
        self.poll()

    def poll(self) -> None:
        view = self.app.controller.job(self.job.get("id", ""))
        if view is None:
            self.start_button.configure(state="normal")
            return
        self.job = view
        self.render(view)
        if view["state"] in FINISHED:
            self.finish(view)
        else:
            self.app.later(POLL_MS, self.poll)

    def finish(self, view: dict) -> None:
        self.start_button.configure(state="normal")
        self.cancel_button.configure(state="disabled")
        left = len(self.app.controller.leftover(view["id"]))
        self.leftover_button.configure(state="normal" if left else "disabled")
        save = f"결과를 얻지 못한 {left}건은 '남은 논문 저장'으로 저장해 그 파일로 다시 조사할 수 있습니다."
        if view["state"] == "cancelled":
            text, kind = f"취소했습니다. {save}" if left else "취소했습니다.", "warn"
        elif view["stopped"] or view["error"]:
            reason = view["stopped"] or view["error"]
            text, kind = f"{hint_for(reason) or reason} {save if left else ''}".strip(), "bad"
        elif left:
            text, kind = f"{view['total']}건 가운데 {left}건을 끝내지 못했습니다. {save}", "warn"
        else:
            text, kind = f"{view['total']}건을 모두 조사했습니다.", "ok"
        # 멈추지 못한 세션은 사용료를 계속 쓸 수 있다. 줄을 고르지 않아도 보이게 한다.
        left_running = any((item.get("summary") or {}).get("left_running") for item in view["items"])
        self._message(" ".join(filter(None, (text, LEFT_RUNNING if left_running else "", self.notes))),
                      "warn" if left_running and kind == "ok" else kind)
        self.app.refresh_state()
        self.app.refresh_usage()

    def render(self, job: dict) -> None:
        state = JOB_LABELS.get(job["state"], job["state"])
        self.status.configure(text=f"{state} · {job['done']}/{job['total']}건")
        for item in job["items"]:
            summary = item.get("summary") or {}
            count = f"{summary['adopted_count']}/13" if summary and summary["status"] != "failed" else ""
            values = (item["title"], item["venue"], item_text(item), summary.get("presentation_date", ""), count)
            tone = summary.get("tone") or ("bad" if item["state"] == "failed" else
                                           "muted" if item["state"] in {"cancelled", "skipped"} else "")
            iid = str(item["index"])
            if self.tree.exists(iid):
                self.tree.item(iid, values=values, tags=(tone,))
            else:
                self.tree.insert("", "end", iid=iid, text=str(item["index"] + 1), values=values, tags=(tone,))
        self.export_button.configure(state="normal" if self._run_ids() else "disabled")
        running = next((str(item["index"]) for item in job["items"] if item["state"] == "running"), "")
        if running and running != self.running and not self.tree.selection():
            self.tree.see(running)  # 줄이 많아도 지금 조사하는 논문이 보이게 한다. 고른 줄이 있으면 옮기지 않는다.
        self.running = running
        if self.tree.selection() and not self.result.run_id:
            self._select()  # 고른 논문의 조사가 그사이 끝났으면 결과를 보인다.

    def _run_ids(self) -> list[str]:
        return [item["run_id"] for item in self.job.get("items") or [] if item.get("run_id")]

    def _select(self) -> None:
        selected = self.tree.selection()
        if not selected:
            return
        item = next((item for item in self.job.get("items") or [] if str(item["index"]) == selected[0]), {})
        if item.get("run_id"):
            self.result.show_run(item["run_id"])
        elif item.get("state") in {"queued", "running"}:
            self.result.clear("아직 결과가 없습니다")
        else:
            self.result.clear(item_text(item))

    def export(self) -> None:
        if self._run_ids():
            self.app.export(self._run_ids(), "pubfinder-batch")

    def save_leftover(self) -> None:
        name = filedialog.asksaveasfilename(parent=self, title="남은 논문 저장", initialfile="pubfinder-remaining.csv",
                                            defaultextension=".csv", filetypes=[("CSV 파일", "*.csv")])
        if name:
            job_id = self.job["id"]
            self.app.saved_now(lambda: self.app.controller.save_leftover(job_id, name),
                               f"{Path(name).name}에 저장했습니다. 'CSV 파일 고르기'로 이 파일을 골라 다시 조사하세요.")

    def cancel(self) -> None:
        if self.job.get("id"):
            self.app.controller.cancel(self.job["id"])
            self.cancel_button.configure(state="disabled")
            self._message("취소하는 중입니다. 나머지는 조사하지 않습니다.", "warn")


# 지난 결과 ---------------------------------------------------------------------------------------------------------

class ResultsTab(ttk.Frame):
    def __init__(self, parent: tk.Misc, app: "App") -> None:
        super().__init__(parent)
        self.app = app
        self.rows: list[dict] = []
        self.loading = False
        panes = ttk.PanedWindow(self, orient="vertical")
        panes.pack(fill="both", expand=True)
        top = ttk.Frame(panes, padding=12)
        self.result = ResultView(panes, app)
        panes.add(top, weight=2)
        panes.add(self.result, weight=5)
        place_sash(panes, 0.38, 180)
        bar = ttk.Frame(top)
        bar.pack(fill="x")
        ttk.Label(bar, text="지난 결과", style="Heading.TLabel").pack(side="left")
        self.count = ttk.Label(bar, style="Muted.TLabel")
        self.count.pack(side="left", padx=8)
        ttk.Button(bar, text="결과 폴더 열기", command=lambda: self.app.open_folder()).pack(side="right")
        ttk.Button(bar, text="모두 저장…", command=self.export_all).pack(side="right", padx=6)
        ttk.Button(bar, text="고른 것 저장…", command=self.export_selected).pack(side="right")
        ttk.Button(bar, text="새로고침", command=self.load).pack(side="right", padx=6)
        ttk.Label(top, text="줄을 고르면 아래에 결과가 나옵니다. Ctrl이나 Shift를 누른 채 누르면 여러 줄을 고릅니다.",
                  style="Muted.TLabel").pack(side="bottom", anchor="w", pady=(4, 0))
        body = ttk.Frame(top)
        body.pack(fill="both", expand=True, pady=(8, 0))
        self.tree = ttk.Treeview(body, columns=("time", "title", "venue", "status", "date", "count"), show="headings",
                                 selectmode="extended", height=3)
        set_columns(self.tree, (("time", "조사한 때", 124, False), ("title", "논문명", 310, True),
                                ("venue", "학술대회", 170, True), ("status", "상태", 130, False),
                                ("date", "발표일", 92, False), ("count", "확인", 60, False)))
        for tone in ("bad", "warn", "muted"):
            self.tree.tag_configure(tone, foreground=COLORS[tone])
        add_scrollbar(self.tree, body)
        select_on_focus(self.tree)
        self.tree.bind("<<TreeviewSelect>>", lambda _event: self._select())

    def load(self) -> None:
        """목록을 뒤에서 읽는다. 이미 보이는 줄은 그대로 두고 달라진 줄만 고쳐, 고른 줄과 보던 자리가 바뀌지 않게 한다."""
        if self.loading:
            return
        self.loading = True
        if not self.rows:
            self.count.configure(text="읽는 중…")
        self.app.background(self.app.controller.results, self._loaded)

    def _loaded(self, rows: list[dict] | None, error: Exception | None) -> None:
        self.loading = False
        if rows is None:
            self.count.configure(text="")
            self.app.flash(f"지난 결과를 읽지 못했습니다: {error}")
            return
        before = {row["run_id"]: row for row in self.rows}
        self.tree.delete(*(before.keys() - {row["run_id"] for row in rows}))
        for index, row in enumerate(rows):
            if before.get(row["run_id"]) == row:
                continue
            count = "" if row["status"] == "failed" else f"{row['adopted_count']}/13"
            values = (run_time(row["run_id"]), row["title"], row["venue"], row["label"], row["presentation_date"], count)
            if row["run_id"] in before:
                self.tree.item(row["run_id"], values=values, tags=(row["tone"],))
            else:
                self.tree.insert("", index, iid=row["run_id"], values=values, tags=(row["tone"],))
        self.rows = rows
        self.count.configure(text=f"{len(rows)}건" if rows else "")
        if not rows:
            self.result.clear("아직 조사한 결과가 없습니다")

    def _select(self) -> None:
        selected = self.tree.selection()
        if selected:
            focus = self.tree.focus()
            self.result.show_run(focus if focus in selected else selected[0])

    def export_selected(self) -> None:
        selected = list(self.tree.selection())
        if not selected:
            self.app.flash("저장할 줄을 먼저 고르세요.")
            return
        self.app.export(selected, "pubfinder-selected")

    def export_all(self) -> None:
        if self.rows:
            self.app.export([row["run_id"] for row in self.rows], "pubfinder-all")


# 설정·점검 ---------------------------------------------------------------------------------------------------------

class SettingsTab(ttk.Frame):
    def __init__(self, parent: tk.Misc, app: "App") -> None:
        super().__init__(parent, padding=12)
        self.app = app
        self.dirty = False
        self._loading = False
        self.model = tk.StringVar()
        self.fallback = tk.StringVar()
        self.effort = tk.StringVar()  # 저장하는 값(low 등). 화면에는 `EFFORT_LABELS`의 이름으로 보인다.
        self.timeout = tk.StringVar()
        self.executable = tk.StringVar()
        self.korean = tk.BooleanVar(value=True)
        self.confirmation = tk.BooleanVar(value=True)
        self.columnconfigure(0, weight=1, uniform="half")
        self.columnconfigure(1, weight=1, uniform="half")
        self.rowconfigure(0, weight=1)
        side = ttk.Frame(self, padding=(0, 0, 12, 0))
        side.grid(row=0, column=0, sticky="nsew")
        # 자리가 모자라면 맨 아래 글과 칸들이 먼저 줄고 '저장'은 늘 보인다. 남는 자리는 맨 아래 줄이 받는다.
        side.columnconfigure(0, weight=1)
        side.rowconfigure(0, weight=1)
        side.rowconfigure(2, weight=1000)
        form = ttk.Frame(side)
        form.grid(row=0, column=0, sticky="new")
        check = ttk.Frame(self, padding=(12, 0, 0, 0))
        check.grid(row=0, column=1, sticky="nsew")
        ttk.Label(form, text="조사 설정", style="Heading.TLabel").pack(anchor="w")
        models = (DEFAULT_MODEL, DEFAULT_FALLBACK_MODEL)
        self._field(form, "Aside 모델", "공급자/모델 이름. Aside 앱 설정에서 연결한 모델. 기본: "
                    f"{DEFAULT_MODEL}(Claude 계정)", ttk.Combobox(form, textvariable=self.model, values=models))
        self._field(form, "주 모델을 못 쓸 때 쓸 모델", "사용량 한도·잔액 부족·공급자 연결 문제로 위 모델이 거절되면 이 모델로 "
                    f"그 세션을 다시 합니다. 비우면 바꾸지 않습니다. 기본: {DEFAULT_FALLBACK_MODEL}(Anthropic API)",
                    ttk.Combobox(form, textvariable=self.fallback, values=models))
        row = ttk.Frame(form)
        row.pack(fill="x", pady=(10, 0))
        left = ttk.Frame(row)
        left.pack(side="left")
        ttk.Label(left, text="추론 강도").pack(anchor="w")
        effort_row = ttk.Frame(left)
        effort_row.pack(anchor="w")
        self.effort_box = ttk.Combobox(effort_row, values=list(EFFORT_LABELS.values()), state="readonly", width=10)
        self.effort_box.pack(side="left")
        self.effort_box.bind("<<ComboboxSelected>>", lambda _event: self.effort.set(
            next(key for key, label in EFFORT_LABELS.items() if label == self.effort_box.get())))
        self.effort.trace_add("write", lambda *_args: self.effort_box.set(
            EFFORT_LABELS.get(self.effort.get(), self.effort.get())))
        self.effort_missing = ttk.Label(effort_row, text="← 고르세요", style="Bad.TLabel")
        right = ttk.Frame(row)
        right.pack(side="left", padx=24)
        ttk.Label(right, text="조사 제한 시간(초)").pack(anchor="w")
        ttk.Spinbox(right, textvariable=self.timeout, from_=60, to=86400, increment=60, width=8).pack(anchor="w")
        ttk.Label(form, text="Aside CLI 경로").pack(anchor="w", pady=(10, 0))
        exe_row = ttk.Frame(form)
        exe_row.pack(fill="x")
        ttk.Entry(exe_row, textvariable=self.executable).pack(side="left", fill="x", expand=True)
        ttk.Button(exe_row, text="찾아보기…", command=self.browse).pack(side="left", padx=(6, 0))
        self.exe_hint = wrap_label(form, style="Muted.TLabel")
        self.exe_hint.pack(fill="x")
        ttk.Checkbutton(form, text="국가명 없는 한글 장소를 한국 개최로 본다", variable=self.korean).pack(anchor="w", pady=(10, 0))
        ttk.Checkbutton(form, text="한쪽 조사만 찾은 항목을 한 번 더 확인한다(시간과 사용료가 더 듭니다)",
                        variable=self.confirmation).pack(anchor="w")
        actions = ttk.Frame(side)
        actions.grid(row=1, column=0, sticky="ew", pady=(12, 0))
        self.save_button = ttk.Button(actions, text="저장", style="Accent.TButton", command=self.save)
        self.save_button.pack(side="left")
        self.saved = wrap_label(actions, style="Muted.TLabel")
        self.saved.pack(side="left", fill="x", expand=True, padx=8)
        self.current = wrap_label(side, style="Muted.TLabel")
        self.current.grid(row=2, column=0, sticky="new", pady=(8, 0))
        ttk.Label(check, text="Aside 점검", style="Heading.TLabel").pack(anchor="w")
        wrap_label(check, "Aside가 설치·로그인돼 있고 브라우저가 연결됐는지 봅니다. 기본 점검은 모델을 부르지 않습니다.",
                   "Muted.TLabel").pack(fill="x")
        buttons = ttk.Frame(check)
        buttons.pack(fill="x", pady=(8, 4))
        self.check_button = ttk.Button(buttons, text="점검", style="Accent.TButton", command=lambda: self.run_check(False))
        self.check_button.pack(side="left")
        self.exec_button = ttk.Button(buttons, text="모델까지 점검(사용료 조금)", command=lambda: self.run_check(True))
        self.exec_button.pack(side="left", padx=6)
        self.check_stage = wrap_label(check)
        self.check_stage.pack(fill="x")
        self.report = ReadOnlyText(check, height=14)
        self.report.pack(fill="both", expand=True, pady=(4, 0))
        self.folder = ttk.Frame(self)
        self.folder.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(12, 0))
        self.folder_label = wrap_label(self.folder, style="Muted.TLabel")
        self.folder_label.pack(side="left", fill="x", expand=True)
        ttk.Button(self.folder, text="데이터 폴더 열기", command=self.open_data_dir).pack(side="right")
        for variable in (self.model, self.fallback, self.effort, self.timeout, self.executable, self.korean,
                         self.confirmation):
            variable.trace_add("write", self._changed)

    def _field(self, parent: tk.Misc, text: str, hint: str, widget: tk.Widget) -> None:
        ttk.Label(parent, text=text).pack(anchor="w", pady=(10, 0))
        widget.pack(fill="x")
        wrap_label(parent, hint, "Muted.TLabel").pack(fill="x")

    def _changed(self, *_args: Any) -> None:
        if self._loading:
            return
        self.dirty = True
        self.saved.configure(text="저장하지 않은 변경이 있습니다. 점검이나 조사를 시작하면 먼저 저장합니다.", style="Warn.TLabel")
        self._mark_missing()

    def _mark_missing(self) -> None:
        if self.effort.get():
            self.effort_missing.pack_forget()
        else:
            self.effort_missing.pack(side="left", padx=6)

    def load(self) -> None:
        state = self.app.controller.state()
        settings = state["settings"]
        self.show_current(settings)
        self.folder_label.configure(text=f"데이터 폴더: {state['data_dir']} · 설정은 이 폴더의 pubfinder.local.toml, "
                                         "결과는 pubfinder-runs 폴더에 남습니다.")
        if self.dirty:
            return
        self._loading = True
        try:
            self.model.set(settings["model"])
            self.fallback.set(settings.get("fallback_model") or "")
            self.effort.set(settings["effort"])
            self.timeout.set(str(int(float(settings["research_timeout"]))))
            self.executable.set(settings["executable"])
            self.korean.set(bool(settings["korean_place_as_korea"]))
            self.confirmation.set(bool(settings["confirmation"]))
        finally:
            self._loading = False
        self.exe_hint.configure(text=f"비우면 기본 경로: {settings['default_executable']}")
        self._mark_missing()

    def show_current(self, settings: dict) -> None:
        # 화면 칸이 아니라 설정 파일에 저장된 값. 점검과 조사는 이 값으로 돈다.
        effort = EFFORT_LABELS.get(settings["effort"], settings["effort"])
        self.current.configure(text=f"점검·조사에 쓰는 설정: 모델 {settings['model'] or '(비어 있음)'} · 추론 강도 "
                                    f"{effort or '(비어 있음)'} · 못 쓸 때 "
                                    f"{settings.get('fallback_model') or '(바꾸지 않음)'}")

    def values(self) -> dict:
        try:
            timeout = float(self.timeout.get() or 1200)
        except ValueError as exc:
            raise ValueError("조사 제한 시간은 초 단위 숫자로 적으세요") from exc
        return {"model": self.model.get(), "fallback_model": self.fallback.get(), "effort": self.effort.get(),
                "executable": self.executable.get(), "research_timeout": timeout,
                "korean_place_as_korea": bool(self.korean.get()),
                "confirmation": bool(self.confirmation.get())}

    def save(self) -> bool:
        try:
            settings = self.app.controller.save_settings(self.values())
        except (ValueError, OSError) as exc:
            self.saved.configure(text=f"저장하지 못했습니다: {exc}", style="Bad.TLabel")
            return False
        self.dirty = False
        self.saved.configure(text="저장했습니다.", style="Ok.TLabel")
        self.show_current(settings)
        self.app.refresh_state()
        self.app.refresh_usage()
        return True

    def browse(self) -> None:
        name = filedialog.askopenfilename(parent=self, title="Aside CLI(aside.exe) 고르기",
                                          filetypes=[("프로그램", "*.exe"), ("모든 파일", "*.*")])
        if name:
            self.executable.set(name)

    def open_data_dir(self) -> None:
        self.app.open_path(Path(self.app.controller.store.data_dir))

    def run_check(self, with_exec: bool) -> None:
        self.report.set("")
        if self.dirty and not self.save():
            self.check_stage.configure(text="설정을 저장하지 못해 점검하지 않았습니다.", style="Bad.TLabel")
            return
        job = self.app.controller.submit_check(with_exec=with_exec)
        for button in (self.check_button, self.exec_button):
            button.configure(state="disabled")
        self.check_stage.configure(text="점검 중…", style="TLabel")
        self.app.refresh_state()
        self._poll_check(job.id)

    def _poll_check(self, job_id: str) -> None:
        view = self.app.controller.job(job_id)
        if view is not None and view["state"] not in FINISHED:
            self.check_stage.configure(text="앞 작업이 끝나기를 기다리는 중" if view["state"] == "queued" else "점검 중…")
            self.app.later(POLL_MS, lambda: self._poll_check(job_id))
            return
        for button in (self.check_button, self.exec_button):
            button.configure(state="normal")
        self.app.refresh_state()
        if view is None or view.get("error"):
            error = (view or {}).get("error") or "점검을 끝내지 못했습니다"
            self.check_stage.configure(text=hint_for(error) or error, style="Bad.TLabel")
            return
        report = view.get("report") or {}
        if report.get("ok"):
            self.check_stage.configure(text=f"모두 통과했습니다. Aside 판 {report.get('aside_version') or ''}".strip(),
                                       style="Ok.TLabel")
        else:
            self.check_stage.configure(text="통과하지 못한 항목이 있습니다.", style="Bad.TLabel")
        self.report.set(self.report_parts(report))

    @staticmethod
    def report_parts(report: dict) -> list[tuple[str, str]]:
        parts: list[tuple[str, str]] = []
        for check in report.get("checks") or []:
            detail_value = check.get("detail")
            is_object = isinstance(detail_value, dict)
            detail = str((detail_value.get("reason") or detail_value.get("status") or "") if is_object
                         else (detail_value or ""))
            # 안내는 종류(kind)로 고른다. 공급자 오류 문구 속 낱말이 엉뚱한 안내와 맞지 않게 한다.
            hint = hint_for(detail_value.get("kind") if is_object and detail_value.get("kind") else detail)
            name = CHECK_LABELS.get(check.get("name", ""), check.get("name", ""))
            parts.append(("통과  " if check.get("ok") else "실패  ", "ok" if check.get("ok") else "bad"))
            parts.append((name + "\n", ""))
            if check.get("ok") and check.get("name") in {"settings", "model_fallback"} and detail:
                shown = " · ".join(EFFORT_LABELS.get(part, part) for part in detail.split(" · "))
                parts.append((f"      {shown}\n", "muted"))
            elif not check.get("ok"):
                if detail:
                    parts.append((f"      {detail}\n", "bad"))
                if hint:
                    parts.append((f"      {hint}\n", "warn"))
        return parts


# 창 ---------------------------------------------------------------------------------------------------------------

class App:
    def __init__(self, root: tk.Tk, controller: Controller) -> None:
        self.root = root
        self.controller = controller
        self.closing = False
        self._closed = threading.Event()
        self._working: list[threading.Thread] = []
        root.title(WINDOW_TITLE)
        geometry, least = fitted(work_area(root), frame_size(), scale_of(root))
        root.geometry(geometry)
        root.minsize(*least)
        setup_style(root)
        # Windows 프로그램처럼 탭 키로 고른 단추를 Enter로도 누르게 한다(Tk는 스페이스바만 받는다).
        root.bind_class("TButton", "<Return>", lambda event: event.widget.invoke())
        outer = ttk.Frame(root)
        outer.pack(fill="both", expand=True)
        # 상태 표시줄을 먼저 아래에 붙인다. 나중에 붙이면 창보다 내용이 클 때 밀려나 안 보인다.
        status = ttk.Frame(outer, padding=(10, 4))
        status.pack(side="bottom", fill="x")
        ttk.Label(status, text=f"pubfinder {controller.state()['version']}", style="Muted.TLabel").pack(side="right")
        self.busy = ttk.Label(status, text="", style="Warn.TLabel")
        self.busy.pack(side="right", padx=12)
        # 자리를 맨 나중에 받아, 긴 알림이 오른쪽의 두 글을 밀어내지 않게 한다.
        self.status = ttk.Label(status, text="")
        self.status.pack(side="left", fill="x", expand=True)
        self.banner = ttk.Frame(outer, padding=(12, 8))
        wrap_label(self.banner, "추론 강도가 아직 정해지지 않았습니다. 설정 탭에서 모델을 확인하고 추론 강도를 고른 뒤 저장하세요. "
                                "설정은 exe가 있는 폴더에 남으므로 exe를 새 폴더에 두면 다시 정해야 합니다.",
                   "Warn.TLabel").pack(side="left", fill="x", expand=True)
        ttk.Button(self.banner, text="설정 열기", command=lambda: self.notebook.select(self.settings_tab)).pack(side="right")
        self.notebook = ttk.Notebook(outer)
        self.notebook.enable_traversal()  # Ctrl+Tab으로 탭을 옮긴다.
        self.notebook.pack(fill="both", expand=True, padx=8, pady=(4, 0))
        self.search_tab = SearchTab(self.notebook, self)
        self.batch_tab = BatchTab(self.notebook, self)
        self.results_tab = ResultsTab(self.notebook, self)
        self.settings_tab = SettingsTab(self.notebook, self)
        for tab, text in ((self.search_tab, "한 건 조사"), (self.batch_tab, "여러 건 조사"),
                          (self.results_tab, "지난 결과"), (self.settings_tab, "설정")):
            self.notebook.add(tab, text=f"  {text}  ")
        self.notebook.bind("<<NotebookTabChanged>>", lambda _event: self._tab_changed())
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.settings_tab.load()
        self.refresh_state()
        self.search_tab.title.focus_set()
        self.later(200, self.refresh_usage)
        self.later(2000, self._tick)

    # 공통 동작 ---------------------------------------------------------------------------------------------------

    def later(self, ms: int, callback: Any) -> None:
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

    def flash(self, text: str) -> None:
        self.status.configure(text=text, style="TLabel")

    def refresh_usage(self) -> None:
        """지금 설정으로 한 지난 조사에서 시간과 사용료를 읽어 두 조사 탭의 안내를 고친다."""
        def done(usage: dict | None, _error: Exception | None) -> None:
            for tab in (self.search_tab, self.batch_tab):
                tab.usage.configure(text=usage_text(usage))

        self.background(self.controller.usage, done)

    def refresh_state(self) -> None:
        state = self.controller.state()
        if state["settings"]["configured"]:
            self.banner.pack_forget()
        elif not self.banner.winfo_manager():
            self.banner.pack(fill="x", before=self.notebook)
        self.settings_tab.show_current(state["settings"])
        self.busy.configure(text="조사 진행 중" if state["busy"] else "")

    def _tick(self) -> None:
        self.busy.configure(text="조사 진행 중" if self.controller.busy() else "")
        self.later(2000, self._tick)

    def _tab_changed(self) -> None:
        if self.notebook.select() == str(self.results_tab):
            self.results_tab.load()

    def save_settings_if_dirty(self, message: ttk.Label) -> bool:
        """점검과 조사는 저장된 설정으로 돈다. 저장하지 않은 변경이 있으면 먼저 저장한다."""
        if self.settings_tab.dirty and not self.settings_tab.save():
            message.configure(text="설정을 저장하지 못했습니다. 설정 탭을 확인하세요.", style="Bad.TLabel")
            return False
        return True

    def export(self, run_ids: list[str], stem: str) -> None:
        name = filedialog.asksaveasfilename(parent=self.root, title="결과 저장", initialfile=f"{stem}.xlsx",
                                            defaultextension=".xlsx", filetypes=SAVE_TYPES)
        if name:
            self.export_to(run_ids, name)

    def export_to(self, run_ids: list[str], name: str) -> None:
        def done(count: int | None, error: Exception | None) -> None:
            if count is None:
                self.flash("")
                messagebox.showerror("pubfinder", f"저장하지 못했습니다: {error}", parent=self.root)
                return
            missed = f" 읽지 못한 {len(run_ids) - count}건은 뺐습니다." if count < len(run_ids) else ""
            self.flash(f"{count}건을 저장했습니다.{missed} {Path(name)}")

        self.flash("저장하는 중…")
        self.background(lambda: self.controller.export(run_ids, name), done)

    def saved_now(self, write: Callable[[], Any], text: str) -> None:
        """작은 파일을 바로 쓰고 알린다."""
        try:
            write()
        except OSError as exc:
            messagebox.showerror("pubfinder", f"저장하지 못했습니다: {exc}", parent=self.root)
            return
        self.flash(text)

    def open_folder(self, run_id: str = "") -> None:
        try:
            self.controller.open_folder(run_id)
        except (OSError, ValueError) as exc:
            messagebox.showerror("pubfinder", f"폴더를 열지 못했습니다: {exc}", parent=self.root)

    def open_path(self, path: Path) -> None:
        try:
            self.controller.opener(path)
        except OSError as exc:
            messagebox.showerror("pubfinder", f"폴더를 열지 못했습니다: {exc}", parent=self.root)

    # 닫기 --------------------------------------------------------------------------------------------------------

    def close(self, *, ask: bool = True) -> None:
        if self.closing:
            return
        if ask and self.controller.busy() and not messagebox.askyesno(
                "pubfinder", "조사가 진행 중입니다. 종료하면 조사를 멈춥니다. 종료할까요?", parent=self.root):
            return
        self.closing = True
        self.status.configure(text="종료하는 중… 진행 중인 조사의 Aside 세션을 멈추고 있습니다.", style="Warn.TLabel")
        for index in range(len(self.notebook.tabs())):
            self.notebook.tab(index, state="disabled")
        worker = threading.Thread(target=self._shutdown, name="pubfinder-shutdown", daemon=True)
        worker.start()
        self.root.after(200, self._wait_closed)

    def _shutdown(self) -> None:
        try:
            self.controller.shutdown()
            for thread in self._working:  # 엑셀로 저장하던 중이면 마저 쓴다.
                thread.join(30)
        finally:
            self._closed.set()

    def _wait_closed(self) -> None:
        if self._closed.is_set():
            self.root.destroy()
        else:
            self.root.after(200, self._wait_closed)
