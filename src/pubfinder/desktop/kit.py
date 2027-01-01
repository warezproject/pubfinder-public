"""여러 화면이 함께 쓰는 부품: 글, 단추, 카드, 입력 칸, 고르기, 목록, 스크롤되는 쪽, 화면의 틀, 알림 띠, 물음 창."""

from __future__ import annotations

import contextlib
import os
import time
import tkinter as tk
import webbrowser
from bisect import bisect_right
from tkinter import ttk
from typing import Any, Callable, Iterable

from . import draw
from .ime import composing, take_composing
from .look import (
    BAD,
    BLUE,
    BLUE_SOFT,
    BLUE_TEXT,
    BODY,
    DARK,
    HINT,
    INK,
    OK,
    PAGE,
    PICKED,
    SOFT,
    SUB,
    TONES,
    WARN,
    WHITE,
    Look,
)


def look_of(widget: tk.Misc) -> Look:
    return widget._root().look  # type: ignore[attr-defined] - App이 창에 붙여 둔다.


def back_of(widget: tk.Misc) -> str:
    """이 부품의 바탕색. ttk 틀은 모양에서 읽는다."""
    if isinstance(widget, ttk.Widget):
        return str(look_of(widget).style.lookup(widget.cget("style") or widget.winfo_class(), "background") or WHITE)
    return str(widget.cget("background"))


# 글과 단추 ----------------------------------------------------------------------------------------------------------

def text(parent: tk.Misc, words: str = "", font: str = "body", color: str = INK, *, wrap: bool = False, **options: Any) -> tk.Label:
    """글 한 덩이. `wrap`이면 놓인 폭에 맞춰 줄을 바꾼다(`fill="x"`로 놓는다). 글이 길어도 자리를 넓히지 않는다."""
    label = tk.Label(parent, text=words, font=look_of(parent).fonts[font], foreground=color, background=back_of(parent),
                     justify="left", anchor="w", borderwidth=0, padx=0, pady=0, **options)
    if wrap:
        label.configure(width=1, wraplength=look_of(parent).px(280))
        label.bind("<Configure>", lambda event: label.configure(wraplength=max(40, event.width)))
    return label


def frame(parent: tk.Misc, **options: Any) -> tk.Frame:
    return tk.Frame(parent, background=options.pop("background", back_of(parent)), **options)


def card(parent: tk.Misc, pad: tuple[int, int] = (24, 22), fill: str = WHITE, radius: int = 18) -> ttk.Frame:
    """둥근 판. 회색 쪽에는 흰 카드, 카드 안에는 옅은 판(`SOFT`)을 쓴다."""
    look = look_of(parent)
    return ttk.Frame(parent, style=look.slab(fill, back_of(parent), radius), padding=(look.px(pad[0]), look.px(pad[1])))


def button(parent: tk.Misc, words: str, command: Callable[[], Any], kind: str = "Soft", icon: str = "", **options: Any) -> ttk.Button:
    """kind: Main(화면에 하나), Soft(보통), Text(옅은 글), Small(작은 파란 글), Icon(그림만), Danger(빨강), Calm(Main 옆의 보통), Toast(알림 띠 안)."""
    look = look_of(parent)
    made = ttk.Button(parent, text=words, command=command, style=look.button(kind, back_of(parent)), **options)
    if icon:
        color = {"Main": WHITE, "Text": SUB, "Icon": SUB}.get(kind, BODY)
        made.configure(image=look.icon(icon, color, 18), compound="left" if words else "image", text=f" {words}" if words else "")
    return made


def showing(widget: tk.Misc) -> bool:
    """치워 둔 모습이나 치운 자리에 있지 않은가. 창을 최소화했는지는 보지 않는다."""
    while not isinstance(widget, (tk.Tk, tk.Toplevel)):
        if not widget.winfo_manager():
            return False
        widget = widget.master
    return True


ALT = 0x20000  # Windows의 Tk가 Alt를 누른 채일 때 켜는 비트


def press_by_key(event: tk.Event) -> str:
    """Enter나 스페이스로 단추를 누른다. 누르면 화면이 바뀌는 단추는 치운 뒤에도 초점을 쥐고 있을 수 있어, 보이는 단추만 누른다."""
    # Tk는 '선', '유' 같은 글자와 창 메뉴를 여는 Alt+스페이스도 스페이스로 읽는다.
    if not event.char.strip() and not event.state & ALT and showing(event.widget):
        event.widget.tk.call("ttk::button::activate", event.widget)
    return "break"


def keep_focus(view: tk.Misc) -> None:
    """초점을 쥔 부품을 치웠거나 없앴으면 새 모습이 초점을 받는다.

    그대로 두면 결과를 보다가 누른 Enter나 스페이스를 치워 둔 '조사 시작'이 받는다. 조사마다 사용료가 든다.
    """
    last = view.focus_lastfor()
    if (last in (None, view, view._root()) or not showing(last)) and showing(view) and view.grab_current() is None:
        view.focus_set()


SETTLE = 0.6


def pressed_at() -> float:
    """지금 처리하는 누름이 일어난 때(`time.monotonic()`의 값). PC가 바쁘면 누른 지 한참 뒤에야 처리한다."""
    now = time.monotonic()
    if os.name != "nt":
        return now
    import ctypes

    late = (ctypes.windll.kernel32.GetTickCount() - ctypes.windll.user32.GetMessageTime()) & 0xFFFFFFFF
    return now - late / 1000 if late < 10_000 else now  # 입력을 대신 보내는 프로그램은 때를 다르게 적기도 한다.


def settled(command: Callable[[], Any], since: float | None = None) -> Callable[[], Any]:
    """조사를 시작하거나 멈추는 단추의 할 일. 단추가 나온 지 `SETTLE`초가 안 됐을 때 누른 것이면 하지 않는다.

    '조사 시작', '멈추기', '이어서 조사'는 같은 자리에 번갈아 나온다. 두 번 누르거나 누르는 순간 조사가 끝나면 뒤에 나온 단추까지 눌린다.
    화면은 그대로인데 단추만 새로 만드는 곳에서는 화면이 나온 때(`time.monotonic()`)를 `since`로 준다.
    """
    since = time.monotonic() if since is None else since
    return lambda: command() if pressed_at() - since > SETTLE else None


class Note(tk.Frame):
    """그림 하나와 짧은 말(굵은 한 줄, 옅은 설명)."""

    def __init__(self, parent: tk.Misc, icon: str, title: str, words: str = "", tone: str = "blue", *, size: int = 32) -> None:
        super().__init__(parent, background=back_of(parent))
        look = look_of(self)
        self.size = size
        self.picture = tk.Label(self, background=back_of(self), borderwidth=0)
        self.picture.pack(side="left", anchor="n", padx=(0, look.px(12)))
        self.side = frame(self)
        self.side.pack(side="left", fill="x", expand=True)
        self.title = text(self.side, font="strong", wrap=True)
        self.title.pack(fill="x")
        self.words = text(self.side, font="small", color=SUB, wrap=True)
        self.set(icon, title, words, tone)

    def set(self, icon: str, title: str, words: str = "", tone: str = "blue") -> None:
        look = look_of(self)
        self.picture.configure(image=look.badge(icon, tone, self.size, soft=True))
        self.title.configure(text=title)
        self.words.configure(text=words)
        if words:
            self.words.pack(fill="x", pady=(look.px(3), 0), after=self.title)
        else:
            self.words.pack_forget()


def checked(parent: tk.Misc, words: str, tone: str) -> tk.Frame:
    """작은 표시와 짧은 말 한 줄. 답을 믿어도 되는지를 줄마다 하나씩 보인다."""
    look, row, ink = look_of(parent), frame(parent), {"ok": OK, "warn": WARN}.get(tone, HINT)
    tk.Label(row, image=look.icon({"ok": "check", "warn": "alert"}.get(tone, "minus"), ink, 16, 2.4), background=back_of(row), borderwidth=0).pack(
        side="left", anchor="n", padx=(0, look.px(6)), pady=(look.px(1), 0))
    text(row, words, "small", ink, wrap=True).pack(side="left", anchor="n", fill="x", expand=True)
    return row


class Spin:
    """라벨의 그림을 돌린다. 지금 하고 있는 일을 나타낸다."""

    def __init__(self, label: tk.Label, size: int = 24) -> None:
        look = look_of(label)
        behind = draw.mix(BLUE, str(label.cget("background")), 0.18)
        self.label, self.turn = label, 0
        self.images = [look.image(("spin", size, behind, step), lambda step=step: draw.spinner(look.px(size), step * 30, BLUE, behind))
                       for step in range(12)]
        self.timer = ""
        self._next()

    def _next(self) -> None:
        if self.label.winfo_exists():
            self.label.configure(image=self.images[self.turn % 12])
            self.turn += 1
            self.timer = self.label._root().after(90, self._next)  # 라벨에 걸면 라벨이 없어질 때 오류 글이 남는다.

    def stop(self) -> None:
        if self.timer:
            self.label._root().after_cancel(self.timer)
            self.timer = ""


def numbered(parent: tk.Misc, lines: Iterable[str]) -> tk.Frame:
    """차례가 있는 할 일."""
    look, holder = look_of(parent), frame(parent)
    side = look.px(24)
    for number, line in enumerate(lines, 1):
        row = frame(holder)
        row.pack(fill="x", pady=(0 if number == 1 else look.px(12), 0))
        back = look.image(("number", back_of(row)), lambda: draw.picture(side, side, [(draw.disc(side / 2, side / 2, side / 2), SOFT, 1.0)]))
        tk.Label(row, text=str(number), image=back, compound="center", font=look.fonts["smallb"], foreground=SUB, background=back_of(row),
                 borderwidth=0).pack(side="left", anchor="n", padx=(0, look.px(12)))
        text(row, line, wrap=True).pack(side="left", fill="x", expand=True, pady=(look.px(2), 0))
    return holder


def keyboard_rings(root: tk.Tk) -> None:
    """키보드로 옮겨 온 단추에만 테두리를 두르고, Enter와 스페이스로 누르게 한다. 다른 곳을 누르면 입력 칸에서 나온다(Tk는 그대로 둔다)."""
    look = look_of(root)
    watch_keys(root)

    def pressed(event: tk.Event) -> None:
        widget = event.widget
        if isinstance(widget, tk.Misc) and not isinstance(widget, (tk.Text, tk.Entry, Rows)):
            takes = isinstance(widget, (ttk.Button, ttk.Radiobutton, ttk.Checkbutton))
            if takes:
                widget.state(["!user1"])  # 탭 키로 와 있던 단추를 누르면 초점이 새로 오지 않는다.
            (widget if takes else getattr(widget, "lands", None) or widget.winfo_toplevel()).focus_set()

    for name in ("TButton", "TRadiobutton", "TCheckbutton", "Frame", "TFrame", "Label", "Canvas"):
        root.bind_class(name, "<ButtonPress-1>", pressed, add="+")
    for name in ("TButton", "TRadiobutton", "TCheckbutton"):
        root.bind_class(name, "<FocusIn>", lambda event: event.widget.state(["user1" if look.by_key else "!user1"]), add="+")
        root.bind_class(name, "<FocusOut>", lambda event: event.widget.state(["!user1"]), add="+")
        for key in ("<Return>", "<space>"):
            root.bind_class(name, key, press_by_key)
    for key, step in (("<Left>", -1), ("<Right>", 1)):
        root.bind_class("TRadiobutton", key, lambda event, step=step: root.tk.call("ttk::button::RadioTraverse", event.widget, step))


def watch_keys(window: tk.Tk | tk.Toplevel) -> None:
    """마지막으로 쓴 것이 키보드인지 마우스인지 적어 둔다. 모두에게 거는 묶음("all")에 걸면 탭 키는 오지 않는다."""
    look = look_of(window)
    window.bind("<KeyPress>", lambda _event: setattr(look, "by_key", True), add="+")
    window.bind("<ButtonPress>", lambda _event: setattr(look, "by_key", False), add="+")


def move_with_tab(box: tk.Text) -> None:
    """글 상자에서 탭 키로 다음 칸, Shift+탭으로 앞 칸에 간다. Tk의 글 상자는 탭 글자를 넣거나 Shift+탭을 막는다."""
    def move(find: Callable[[], Any]) -> str:
        look_of(box).by_key = True
        find().focus_set()
        return "break"

    box.bind("<Tab>", lambda _event: move(box.tk_focusNext))
    box.bind("<Shift-Tab>", lambda _event: move(box.tk_focusPrev))
    for keys in ("<Control-Tab>", "<Control-Shift-Tab>"):
        box.bind(keys, lambda _event: None)  # 화면을 바꾸는 단축키다. 위의 두 묶음이 가로채지 않게 한다.


def shorten(words: str, width: int, measure: Callable[[str], int]) -> str:
    """자리에 다 들어가지 않는 글은 끝에 '…'를 붙여 줄인다."""
    words = " ".join(words.split())
    if measure(words) <= width:
        return words
    low, high = 0, len(words)
    while low < high:
        middle = (low + high + 1) // 2
        low, high = (middle, high) if measure(words[:middle] + "…") <= width else (low, middle - 1)
    return words[:low].rstrip() + "…"


def one_line(parent: tk.Misc, words: str, font: str = "small", color: str = HINT) -> tk.Label:
    """한 줄로만 보이는 글. 폭이 모자라면 줄이고, 넓어지면 다시 편다."""
    face = look_of(parent).fonts[font]
    label = text(parent, words, font, color, width=1)
    label.full = words  # type: ignore[attr-defined]
    label.bind("<Configure>", lambda event: label.configure(text=shorten(label.full, event.width, face.measure)))
    return label


def is_web_url(url: str) -> bool:
    return str(url or "").lower().startswith(("http://", "https://"))


def short_url(url: str) -> str:
    """주소에서 앞의 https://와 www.를 뺀다."""
    return str(url or "").split("://", 1)[-1].removeprefix("www.").rstrip("/")


# 입력 ---------------------------------------------------------------------------------------------------------------

class Field(tk.Frame):
    """이름, 입력 칸, 아래의 도움말이나 오류."""

    def __init__(self, parent: tk.Misc, name: str, hint: str = "", *, lines: int = 1, optional: bool = False, help_text: str = "",
                 icon: str = "") -> None:
        super().__init__(parent, background=back_of(parent))
        look = look_of(self)
        if name:
            head = frame(self)
            head.pack(fill="x", pady=(0, look.px(7)))
            text(head, name, "smallb", BODY).pack(side="left")
            if optional:
                text(head, " (선택)", "small", HINT).pack(side="left")
        self.shell = ttk.Frame(self, style=look.outlined("Field", back_of(self), 10), padding=(look.px(14), look.px(11)), cursor="xterm")
        self.shell.pack(fill="x")
        common = {"font": look.fonts["body"], "foreground": INK, "background": WHITE, "relief": "flat", "borderwidth": 0,
                  "highlightthickness": 0, "insertbackground": INK, "selectbackground": PICKED, "selectforeground": INK}
        self.hint = hint
        self.box: tk.Text | tk.Entry
        if lines > 1:
            self.box = tk.Text(self.shell, height=lines, width=10, wrap="word", undo=True, padx=0, pady=0, spacing1=look.px(2),
                               spacing2=look.px(3), **common)
            move_with_tab(self.box)
        else:
            self.box = tk.Entry(self.shell, width=6, **common)
        if icon:
            tk.Label(self.shell, image=look.icon(icon, HINT, 18), background=WHITE, borderwidth=0).pack(side="left", padx=(0, look.px(9)))
        self.box.pack(side="left", fill="x", expand=True)
        self.ghost = text(self.box, hint, "body", HINT, cursor="xterm")
        for part in (self.shell, self.ghost, *self.shell.winfo_children()):
            part.lands = self.box  # type: ignore[attr-defined] - 칸의 어디를 눌러도 글을 적을 수 있다.
        self.note = text(self, help_text, "small", HINT, wrap=True)
        self.help_text, self.help_color = help_text, HINT
        if help_text:
            self.note.pack(fill="x", pady=(look.px(6), 0))
        self.box.bind("<FocusIn>", lambda _event: self.shell.state(["focus"]), add="+")
        self.box.bind("<FocusOut>", lambda _event: self._left(), add="+")
        self.box.bind("<ButtonPress-1>", lambda _event: self.finish(), add="+")  # 같은 칸의 다른 곳을 눌러도 조합하던 글자는 치던 자리에 둔다.
        self.box.bind("<KeyRelease>", lambda _event: self.after_idle(self._typed), add="+")
        for sequence in ("<<Paste>>", "<<Cut>>", "<<Undo>>", "<Control-Key>", "<Alt-Key>"):
            self.box.bind(sequence, self._with_ctrl, add="+")
        self.changed: Callable[[], Any] = lambda: None
        self._before = ""
        self._ghost()

    def _ghost(self) -> None:
        """빈 칸에는 적는 보기를 옅게 보인다."""
        if self.hint and not self.get() and not (self.shell.instate(["focus"]) and composing()):
            self.ghost.place(x=1, y=look_of(self).px(1) if isinstance(self.box, tk.Text) else 0)
        else:
            self.ghost.place_forget()

    def finish(self) -> None:
        """한글을 조합하는 중이면 그 글자까지 이 칸에 넣는다."""
        if self.shell.instate(["focus"]) and (last := take_composing()):
            self._put(last)

    def _with_ctrl(self, event: tk.Event) -> str | None:
        """Ctrl이나 Alt를 누르면 입력기가 조합하던 글자를 그 키와 함께 보낸다. Tk는 이 글자를 버리거나 단축키로 읽으므로('화'는 Ctrl+T) 여기서 넣는다."""
        if event.char > "\x7f":
            self._put(event.char)
            return "break"
        self.after_idle(self._typed)
        return None

    def _put(self, letter: str) -> None:
        with contextlib.suppress(tk.TclError):  # 골라 둔 글이 없을 때
            self.box.delete("sel.first", "sel.last")
        self.box.insert("insert", letter)
        self._typed()

    def _left(self) -> None:
        self.finish()
        self.shell.state(["!focus"])
        self._ghost()

    def _typed(self) -> None:
        if not self.winfo_exists():
            return
        self._ghost()
        if self.get() != self._before:
            self._before = self.get()
            self.error("")
            self.changed()

    def get(self) -> str:
        return self.box.get("1.0", "end-1c") if isinstance(self.box, tk.Text) else self.box.get()

    def set(self, words: str) -> None:
        self.box.delete("1.0" if isinstance(self.box, tk.Text) else 0, "end")
        self.box.insert("1.0" if isinstance(self.box, tk.Text) else 0, words)
        self._before = self.get()
        self._ghost()

    def help(self, words: str, color: str = HINT) -> None:
        self.help_text, self.help_color = words, color
        if not self.shell.instate(["invalid"]):
            self.error("")

    def error(self, words: str) -> None:
        """틀린 까닭을 칸 아래에 보인다. 빈 글이면 도움말로 되돌린다."""
        self.shell.state(["invalid" if words else "!invalid"])
        shown = words or self.help_text
        self.note.configure(text=shown, foreground=BAD if words else self.help_color)
        if shown and not self.note.winfo_manager():
            self.note.pack(fill="x", pady=(look_of(self).px(6), 0))
        elif not shown:
            self.note.pack_forget()


def switch(parent: tk.Misc, variable: tk.BooleanVar, command: Callable[[], Any]) -> ttk.Checkbutton:
    return ttk.Checkbutton(parent, style="Switch.TCheckbutton", variable=variable, command=command)


class Segments(tk.Frame):
    """하나를 고르는 짧은 단추들. 폭이 모자라면 다음 줄로 넘긴다."""

    def __init__(self, parent: tk.Misc, variable: tk.StringVar, options: Iterable[tuple[str, str]], command: Callable[[], Any],
                 style: str = "Choice") -> None:
        super().__init__(parent, background=back_of(parent), height=1, width=1)
        self.choices = {value: ttk.Radiobutton(self, text=name, value=value, variable=variable, command=command, style=f"{style}.TRadiobutton")
                        for value, name in options}
        self.bind("<Configure>", lambda _event: self.flow())
        self.flow()

    def flow(self) -> None:
        x = y = tall = 0
        gap, width = look_of(self).px(8), self.winfo_width()
        for choice in self.choices.values():
            wide, tall = choice.winfo_reqwidth(), choice.winfo_reqheight()
            if x and width > 1 and x + wide > width:
                x, y = 0, y + tall + gap
            choice.place(x=x, y=y)
            x += wide + gap
        if int(self.cget("height")) != y + tall:
            self.configure(height=y + tall)


class Choices(tk.Frame):
    """하나를 고르는 큰 판들. 이름 아래에 뜻을 적는다. 위아래 화살표로 옮기고 스페이스나 Enter로 고른다."""

    def __init__(self, parent: tk.Misc, variable: tk.StringVar, options: Iterable[tuple[str, str, str]], command: Callable[[], Any]) -> None:
        super().__init__(parent, background=back_of(parent))
        look = look_of(self)
        self.variable, self.command = variable, command
        self.boxes: dict[str, ttk.Frame] = {}
        for value, name, words in options:
            box = ttk.Frame(self, style=look.outlined("Option", back_of(self), 14, BLUE_SOFT), padding=(look.px(18), look.px(14)),
                            cursor="hand2", takefocus=1)
            box.pack(fill="x", pady=(look.px(8) if self.boxes else 0, 0))
            labels = [text(box, name, "strong"), text(box, words, "small", SUB, wrap=True)]
            labels[0].pack(fill="x")
            labels[1].pack(fill="x", pady=(look.px(3), 0))
            self.boxes[value] = box
            for part in (box, *labels):
                part.bind("<Button-1>", lambda _event, value=value: self.pick(value))
                part.lands = box  # type: ignore[attr-defined] - 고른 뒤에 화살표로 옮길 수 있게 한다.
            box.bind("<Enter>", lambda _event, box=box: self._paint(box, active=True))
            box.bind("<Leave>", lambda _event, box=box: self._paint(box, active=False))
            box.bind("<FocusIn>", lambda _event, box=box: box.state(["user1" if look.by_key else "!user1"]))
            box.bind("<FocusOut>", lambda _event, box=box: box.state(["!user1"]))
            for key in ("<space>", "<Return>"):
                box.bind(key, lambda _event, value=value: self.pick(value))
            for key, step in (("<Up>", -1), ("<Down>", 1)):
                box.bind(key, lambda _event, value=value, step=step: self._move(value, step))
        self.show()

    def first(self) -> ttk.Frame:
        """키보드로 고르기 시작할 판."""
        return self.boxes.get(self.variable.get()) or next(iter(self.boxes.values()))

    def pick(self, value: str) -> None:
        self.variable.set(value)
        self.boxes[value].focus_set()
        self.show()
        self.command()

    def show(self) -> None:
        for value, box in self.boxes.items():
            box.state(["selected" if value == self.variable.get() else "!selected"])
            self._paint(box, active=box.instate(["active"]))

    def _paint(self, box: ttk.Frame, *, active: bool) -> None:
        box.state(["active" if active else "!active"])
        fill = BLUE_SOFT if box.instate(["selected"]) else SOFT if active and not box.instate(["user1"]) else WHITE
        for label in box.winfo_children():
            label.configure(background=fill)

    def _move(self, value: str, step: int) -> str:
        values = list(self.boxes)
        self.pick(values[max(0, min(len(values) - 1, values.index(value) + step))])
        return "break"


# 목록 ---------------------------------------------------------------------------------------------------------------

class Rows(tk.Canvas):
    """줄 목록. 이어진 줄을 흰 카드 하나로 묶고, 보이는 줄만 그려 수천 줄이어도 빠르다.

    줄의 모양은 화면마다 `paint(목록, 줄, x0, y0, x1, y1)`로 정한다. 줄마다 `key`가 있고, key가 빈 줄은 카드 사이의 제목이라 고르지 못한다.
    줄에 `tall`이 있으면 그 높이로 그린다. 위아래 화살표로 옮기고 Enter로 연다. `tap`이면 한 번 눌러 연다.
    `whole`이면 모든 줄을 펴 놓고, 스크롤은 바깥 쪽(`Page`)이 한다.
    """

    HEAD = 46

    def __init__(self, parent: tk.Misc, paint: Callable[..., None], tall: int, *, selected: Callable[[str], Any] | None = None,
                 opened: Callable[[str], Any] | None = None, tap: bool = False, whole: bool = False, pad: int = 20) -> None:
        self.look = look_of(parent)
        super().__init__(parent, background=back_of(parent), highlightthickness=0, borderwidth=0, takefocus=1, width=1, height=1,
                         yscrollincrement=1)
        self.paint, self.tall, self.pad = paint, tall, self.look.px(pad)
        self.on_select, self.on_open, self.tap, self.whole = selected, opened, tap, whole
        self.since = time.monotonic()
        self.foot = 0 if whole else self.look.px(28)
        self.rows: list[Any] = []
        self.tops: list[int] = [0]
        self.key = ""
        self.over = -1
        self.scrolled: Callable[..., Any] = lambda *_args: None
        self._at: dict[str, int] = {}  # 줄의 key가 몇 번째인가
        self._drawn: set[int] = set()
        self._tag = ""
        self._short: dict[tuple[str, str, int], tuple[str, int]] = {}  # 줄인 글과 그 폭
        self.bind("<Configure>", lambda _event: self.redraw())
        self.bind("<Motion>", lambda event: self._hover(self.at(event.y)))
        self.bind("<Leave>", lambda _event: self._hover(-1))
        self.bind("<Button-1>", self._press)
        if not tap:
            self.bind("<Double-Button-1>", lambda event: self._open(self.at(event.y)))
        self.bind("<Return>", lambda _event: self._open(self.index))
        self.bind("<FocusIn>", lambda _event: self._focus(True))
        self.bind("<FocusOut>", lambda _event: self._focus(False))
        for key, move in (("<Up>", -1), ("<Down>", 1), ("<Prior>", -8), ("<Next>", 8), ("<Home>", -10**6), ("<End>", 10**6)):
            self.bind(key, lambda _event, move=move: self._move(move))

    # 자료

    def set(self, rows: Iterable[Any]) -> None:
        self.rows = list(rows)
        self.tops = [0]
        for row in self.rows:
            self.tops.append(self.tops[-1] + self.look.px(getattr(row, "tall", 0) or (self.tall if row.key else self.HEAD)))
        self._at = {row.key: index for index, row in enumerate(self.rows) if row.key}
        if self.index < 0:
            self.key = ""
        self.over = -1
        if self.whole:
            self.configure(height=max(1, self.tops[-1]))
        self.redraw()

    @property
    def index(self) -> int:
        return self._at.get(self.key, -1)

    def select(self, key: str, *, show: bool = True) -> None:
        if key not in self._at:
            return
        before, self.key = self.index, key
        if show:
            self._see(self.index)
        self._again(before, self.index)
        if self.on_select:
            self.on_select(key)

    def seen(self, key: str) -> bool:
        """이 줄이 지금 보이는가."""
        index, top = self._at.get(key, -1), self.canvasy(0)
        return index >= 0 and self.tops[index + 1] > top and self.tops[index] < top + self.winfo_height()

    def reveal(self, key: str) -> None:
        """고르지 않고 보이게만 한다."""
        if key in self._at:
            self._see(self._at[key])

    def again(self, key: str) -> None:
        """이 줄만 다시 그린다."""
        self._again(self._at.get(key, -1))

    def near(self, step: int) -> str:
        """고른 줄의 앞(-1)이나 뒤(1) 줄의 key. 없으면 빈 글."""
        keys = list(self._at)
        at = keys.index(self.key) + step if self.key in self._at else -1
        return keys[at] if 0 <= at < len(keys) else ""

    # 스크롤

    @property
    def scrolls(self) -> bool:
        return not self.whole and self.tops[-1] + self.foot > self.winfo_height()

    def yview(self, *args: Any) -> Any:  # type: ignore[override]
        """스크롤 막대가 부른다. 내용이 짧으면 움직이지 않는다."""
        whole, seen = max(1, self.tops[-1] + self.foot), self.winfo_height()
        top = self.canvasy(0)
        if not args:
            return top / whole, min(1.0, (top + seen) / whole)
        line = self.look.px(self.tall)
        self._to(float(args[1]) * whole if args[0] == "moveto" else top + int(args[1]) * (seen - line if args[2] == "pages" else line // 2))
        return None

    def wheel(self, steps: float) -> None:
        self._to(self.canvasy(0) - steps * self.look.px(72))

    def _to(self, top: float) -> None:
        top = max(0, min(int(top), self.tops[-1] + self.foot - self.winfo_height()))
        self.yview_scroll(top - int(self.canvasy(0)), "units")
        self._show()

    def yview_scroll(self, number: int, what: str) -> None:  # type: ignore[override]
        self.tk.call(self._w, "yview", "scroll", number, what)

    def _see(self, index: int) -> None:
        above = self.tops[index - 1] if index and not self.rows[index - 1].key else self.tops[index]
        if not self.whole:
            self._to(min(above, max(self.canvasy(0), self.tops[index + 1] - self.winfo_height())))
        elif (page := holder_of(self.master)) is not None:
            page.see(self, above, self.tops[index + 1])

    # 마우스와 키보드

    def at(self, y: int) -> int:
        index = bisect_right(self.tops, self.canvasy(y)) - 1
        return index if 0 <= index < len(self.rows) and self.rows[index].key else -1

    def _hover(self, index: int) -> None:
        if index != self.over:
            before, self.over = self.over, index
            self.configure(cursor="hand2" if index >= 0 else "")
            self._again(before, index)

    def _press(self, event: tk.Event) -> None:
        if self.whole and pressed_at() - self.since < SETTLE:  # 지난 결과의 줄을 두 번 누르면 둘째가 새로 나온 결과에 떨어진다.
            return
        self.focus_set()
        if (index := self.at(event.y)) >= 0:
            self.select(self.rows[index].key, show=False)
            if self.tap:
                self._open(index)

    def _open(self, index: int) -> None:
        if index >= 0 and self.on_open:
            self.on_open(self.rows[index].key)

    def _focus(self, entered: bool) -> None:
        if entered and self.look.by_key and self.index < 0:
            self._move(1)
        self._again(self.index)

    def _move(self, step: int) -> str:
        self.look.by_key = True  # "break"로 끝나 창의 `watch_keys`까지 가지 않는다.
        choices = list(self._at.values())
        if choices:
            now = choices.index(self.index) if self.index in choices else -1 if step > 0 else len(choices)
            self.select(self.rows[choices[max(0, min(len(choices) - 1, now + step))]].key)
        return "break"

    # 그리기

    def redraw(self) -> None:
        """자료나 크기가 바뀌었을 때 모두 다시 그린다."""
        self.delete("all")
        self._drawn.clear()
        self.configure(scrollregion=(0, 0, self.winfo_width(), max(self.tops[-1] + self.foot, self.winfo_height())))
        self._to(self.canvasy(0))

    def _again(self, *indexes: int) -> None:
        for index in {index for index in indexes if index in self._drawn}:
            self.delete(f"row{index}")
            self._draw(index)

    def _show(self) -> None:
        """보이는 줄을 그리고, 벗어난 줄은 지운다."""
        top = self.canvasy(0)
        first, last = max(0, bisect_right(self.tops, top) - 1), min(len(self.rows), bisect_right(self.tops, top + self.winfo_height()))
        for index in [index for index in self._drawn if not first <= index < last]:
            self.delete(f"row{index}")
            self._drawn.discard(index)
        for index in range(first, last):
            if index not in self._drawn:
                self._draw(index)
        self.scrolled(*self.yview())

    def _draw(self, index: int) -> None:
        row, y0, y1, width = self.rows[index], self.tops[index], self.tops[index + 1], self.winfo_width()
        self._drawn.add(index)
        self._tag = f"row{index}"
        if row.key:
            first = not index or not self.rows[index - 1].key
            last = index + 1 == len(self.rows) or not self.rows[index + 1].key
            self.slab(0, y0, width, y1, WHITE, 16, str(self.cget("background")), first, last)
            chosen = row.key == self.key and (not self.tap or self.look.by_key)  # 눌러 여는 목록에서는 키보드로 고를 때만 칠한다.
            if chosen or index == self.over:
                gap, thin = self.look.px(6), self.look.px(3)
                place = [gap, y0 + (gap if first else thin), width - gap, y1 - (gap if last else thin)]
                if chosen and self.look.by_key and self.focus_displayof() is self:
                    self.slab(*place, BLUE, 11, WHITE)
                    ring = self.look.px(2)
                    place = [place[0] + ring, place[1] + ring, place[2] - ring, place[3] - ring]
                    self.slab(*place, BLUE_SOFT, 9, BLUE)
                else:
                    self.slab(*place, BLUE_SOFT if chosen else SOFT, 11, WHITE)
        self.paint(self, row, self.pad if row.key else self.look.px(4), y0, width - self.pad, y1)

    def slab(self, x0: int, y0: int, x1: int, y1: int, fill: str, radius: int, behind: str, top: bool = True, bottom: bool = True) -> None:
        """둥근 판. 모서리만 그림이다. `top`·`bottom`이 거짓이면 그쪽 모서리는 각지게 둔다."""
        r = self.look.px(radius)
        self.create_rectangle(x0, y0 + (r if top else 0), x1, y1 - (r if bottom else 0), fill=fill, width=0, tags=self._tag)
        for shown, y, at in ((top, y0, 0), (bottom, y1 - r, 2)):
            if shown:
                self.create_rectangle(x0 + r, y, x1 - r, y + r, fill=fill, width=0, tags=self._tag)
                for image, x in zip(self.look.corners(radius, fill, behind)[at:at + 2], (x0, x1 - r), strict=True):
                    self.create_image(x, y, image=image, anchor="nw", tags=self._tag)

    def words(self, x: int, y: int, words: str, font: str, color: str, width: int, anchor: str = "w") -> int:
        """글 한 줄. 폭을 넘으면 줄인다. 그린 폭을 돌려준다."""
        face = self.look.fonts[font]
        if (key := (words, font, width)) not in self._short:
            if len(self._short) > 4000:
                self._short.clear()
            shown = shorten(words, width, face.measure)
            self._short[key] = shown, face.measure(shown)
        shown, drawn = self._short[key]
        self.create_text(x, y, text=shown, font=face, fill=color, anchor=anchor, tags=self._tag)
        return drawn

    def picture(self, x: int, y: int, image: tk.PhotoImage, anchor: str = "w") -> None:
        self.create_image(x, y, image=image, anchor=anchor, tags=self._tag)

    def chip(self, x1: int, y: int, words: str, tone: str) -> int:
        """오른쪽 끝이 x1인 상태 표시. 그린 폭을 돌려준다."""
        ink, fill = TONES[tone]
        face, half = self.look.fonts["smallb"], self.look.px(12)
        width = face.measure(words) + self.look.px(20)
        back = self.look.image(("chip", fill, width), lambda: draw.picture(width, 2 * half, [(draw.box(0, 0, width, 2 * half, half), fill, 1.0)]))
        self.create_image(x1, y, image=back, anchor="e", tags=self._tag)
        self.create_text(x1 - width // 2, y, text=words, font=face, fill=ink, tags=self._tag)
        return width


def with_bar(widget: Any, parent: tk.Misc) -> ttk.Scrollbar:
    """오른쪽 끝에 가는 스크롤 막대를 둔다. 다 보이면 숨긴다."""
    look = look_of(parent)
    bar = ttk.Scrollbar(parent, orient="vertical", command=widget.yview, style=look.bar(back_of(parent)), takefocus=0)

    def moved(first: float, last: float) -> None:
        bar.set(first, last)
        if float(first) <= 0 and float(last) >= 1:
            bar.place_forget()
        elif not bar.winfo_manager():
            bar.place(relx=1.0, x=-look.px(6), rely=0, relheight=1.0, anchor="ne")

    if isinstance(widget, Rows):
        widget.scrolled = moved
    else:
        widget.configure(yscrollcommand=moved)
    return bar


class Page(tk.Frame):
    """내용이 길면 스크롤되는 자리. 내용은 `body`에 넣는다. 여백은 (왼쪽, 위, 오른쪽, 아래)이고 스크롤 막대는 오른쪽 여백에 나온다.

    `most`를 주면 창이 넓어도 내용은 그 폭까지만 넓어진다.
    """

    def __init__(self, parent: tk.Misc, pad: tuple[int, int, int, int] = (0, 0, 0, 0), most: int = 0) -> None:
        super().__init__(parent, background=back_of(parent))
        self.pad, self.most = pad, most
        self.canvas = tk.Canvas(self, background=back_of(self), highlightthickness=0, borderwidth=0, width=1, height=1)
        self.canvas.pack(fill="both", expand=True)
        self.body = frame(self.canvas)
        self.window = self.canvas.create_window(0, 0, window=self.body, anchor="nw")
        self.bar = with_bar(self.canvas, self)
        self.canvas.bind("<Configure>", lambda _event: self.fit())
        self.body.bind("<Configure>", lambda _event: self.fit())

    def fit(self, pad: tuple[int, int, int, int] | None = None) -> None:
        self.pad = pad or self.pad
        left, top, right, bottom = (look_of(self).px(size) for size in self.pad)
        room, high = self.canvas.winfo_width(), self.canvas.winfo_height()
        width = max(1, room - left - right)
        self.canvas.itemconfigure(self.window, width=min(width, look_of(self).px(self.most)) if self.most else width)
        self.canvas.coords(self.window, left, top)
        self.canvas.configure(scrollregion=(0, 0, room, max(high, self.body.winfo_reqheight() + top + bottom)))

    @property
    def whole(self) -> float:
        return max(1.0, float(str(self.canvas.cget("scrollregion") or "0 0 0 1").split()[3]))

    @property
    def scrolls(self) -> bool:
        return self.canvas.yview() != (0.0, 1.0)

    def wheel(self, steps: float) -> None:
        self.canvas.yview_moveto(self.canvas.yview()[0] - steps * look_of(self).px(72) / self.whole)

    def to_top(self) -> None:
        self.canvas.yview_moveto(0)

    def see(self, widget: tk.Misc, first: int = 0, last: int = 0) -> None:
        """이 부품(또는 그 안의 `first`~`last`)이 보이게 스크롤한다."""
        gap = look_of(self).px(16)
        base = widget.winfo_rooty() - self.canvas.winfo_rooty() + self.canvas.canvasy(0)
        top, bottom = base + first, base + (last or widget.winfo_height())
        seen, high = self.canvas.canvasy(0), self.canvas.winfo_height()
        if top - gap < seen:
            self.canvas.yview_moveto((top - gap) / self.whole)
        elif bottom + gap > seen + high:
            self.canvas.yview_moveto(min(top - gap, bottom + gap - high) / self.whole)


def holder_of(widget: Any) -> Any:
    """이 부품이 든, 스크롤되는 목록이나 쪽. 없으면 None."""
    while widget is not None and not getattr(widget, "scrolls", False):
        widget = getattr(widget, "master", None)
    return widget


def scroll_anywhere(root: tk.Tk) -> None:
    """마우스 아래에 있는 목록이나 쪽이 바퀴로 움직이게 하고, 키보드로 옮겨 간 칸이 보이게 한다."""
    def turned(event: tk.Event) -> None:
        under = root.winfo_containing(event.x_root, event.y_root)
        if isinstance(under, tk.Text) and under.yview() != (0.0, 1.0):
            return  # 글 상자가 스스로 움직인다.
        if (target := holder_of(under)) is not None:
            target.wheel(event.delta / 120)

    def focused(event: tk.Event) -> None:
        widget = event.widget
        if not isinstance(widget, tk.Misc) or isinstance(widget, Rows) or widget is not root.focus_get():
            return  # 초점을 받은 부품이 든 틀에도 이 사건이 온다.
        if not look_of(root).by_key and root.winfo_containing(*root.winfo_pointerxy()) is widget:
            return  # 누르는 사이에 쪽이 움직이면 누르던 단추가 달아난다.
        if isinstance(target := holder_of(widget), Page):
            root.after_idle(lambda: target.see(widget) if widget.winfo_exists() and target.winfo_exists() else None)

    root.bind_all("<MouseWheel>", turned, add="+")
    root.bind_all("<FocusIn>", focused, add="+")


# 읽기만 하는 글 -------------------------------------------------------------------------------------------------------

class Passage(tk.Frame):
    """끌어서 고르고 복사할 수 있는 글. 높이는 글에 맞춘다. `marks`는 눈에 띄게 할 (시작, 끝) 자리다."""

    def __init__(self, parent: tk.Misc, words: str, font: str = "body", color: str = INK, marks: Iterable[tuple[int, int]] = (),
                 mark_color: str = BAD) -> None:
        look = look_of(parent)
        super().__init__(parent, background=back_of(parent), height=look.fonts[font].metrics("linespace"), width=1)
        self.pack_propagate(False)
        box = self.box = tk.Text(self, height=1, width=1, wrap="word", relief="flat", borderwidth=0, highlightthickness=0, padx=0, pady=0,
                                 font=look.fonts[font], foreground=color, background=back_of(parent), cursor="xterm", spacing2=look.px(4),
                                 selectbackground=PICKED, selectforeground=INK, takefocus=0)
        box.pack(fill="both", expand=True)
        box.insert("1.0", words)
        box.tag_configure("mark", foreground=mark_color, underline=True)
        for first, last in marks:
            box.tag_add("mark", f"1.0+{first}c", f"1.0+{last}c")
        box.configure(state="disabled")
        self.width = 0
        box.bind("<Configure>", lambda event: self.fit(event.width))

    def fit(self, width: int) -> None:
        """폭이 바뀌면 글이 차지하는 높이를 다시 잰다. 글 상자의 높이는 줄 수로만 정할 수 있어 줄 사이를 넣으면 아래가 잘린다."""
        if width <= 1 or width == self.width:
            return
        self.width = width
        counted = self.box.count("1.0", "end", "update", "ypixels")
        high = counted[-1] if isinstance(counted, tuple) else counted
        if high:
            self.configure(height=int(high))


def link(parent: tk.Misc, url: str, since: float | None = None) -> tk.Label:
    """누르면 웹 브라우저로 열리는 주소. `since`는 `settled`와 같다."""
    made = one_line(parent, short_url(url), "small", BLUE_TEXT if is_web_url(url) else SUB)
    if is_web_url(url):
        opened = settled(lambda: webbrowser.open(url), since)
        made.configure(cursor="hand2")
        made.bind("<Button-1>", lambda _event: opened())
    return made


# 화면의 틀 -----------------------------------------------------------------------------------------------------------

class Deck(tk.Frame):
    """화면의 틀. 위에는 큰 제목과 설명, 왼쪽에는 내용, 오른쪽 카드에는 지금 할 일을 둔다.

    내용은 `left`에 넣는다(길면 `Page`나 `Rows`). 카드의 단추는 `foot`에 넣어, 창이 낮아 자리가 모자라도 보이게 한다.
    """

    MOST = 1240  # 창이 아주 넓어도 내용은 이 폭까지만 넓히고 가운데에 둔다.
    TOP = 28  # 제목 위의 여백

    def __init__(self, parent: tk.Misc, *, big: bool = False, side: int = 340, tall: bool = False) -> None:
        super().__init__(parent, background=PAGE)
        look = look_of(self)
        self.wide = side
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)
        self.tools = frame(self)  # 위의 단추 줄. 쓰는 화면만 `grid`한다.
        self.head = frame(self)
        self.head.grid(row=1, column=0, columnspan=2, sticky="ew")
        self.title = text(self.head, font="hero" if big else "title", wrap=True)
        self.title.pack(fill="x")
        self.words = text(self.head, color=SUB, wrap=True)
        self.left = frame(self)
        self.left.grid(row=2, column=0, sticky="nsew")
        self.left.pack_propagate(False)
        if side:
            self.side = frame(self, width=look.px(side))
            self.side.grid(row=2, column=1, sticky="ns")
            self.side.pack_propagate(False)
            self.card = card(self.side, (22, 22))
            self.card.pack(fill="both" if tall else "x", expand=tall)
            self.foot = frame(self.card)
            self.foot.pack(side="bottom", fill="x")
        self.page: Page | None = None
        self.rows: Rows | None = None
        self.margin = self.top = 0
        self.room = (0, 0)
        self.bind("<Configure>", lambda event: self._fit(event.width, event.height) if event.widget is self else None)
        self._fit(look.px(900), look.px(700))

    def say(self, title: str, words: str = "") -> None:
        self.title.configure(text=title)
        self.words.configure(text=words)
        if words:
            self.words.pack(fill="x", pady=(look_of(self).px(6), 0))
        else:
            self.words.pack_forget()

    def scrolled(self, most: int = 0) -> tk.Frame:
        """왼쪽을 길면 스크롤되는 쪽으로 쓴다. 내용을 넣을 틀을 돌려준다."""
        self.page = Page(self.left, most=most)
        self.page.pack(fill="both", expand=True)
        self._pad()
        return self.page.body

    def listed(self, rows: Rows) -> None:
        """왼쪽을 목록으로 쓴다."""
        self.rows = rows
        rows.pack(fill="both", expand=True)
        with_bar(rows, self.left)
        self._pad()

    def empty_card(self, *, page: bool = False) -> Page | None:
        """오른쪽 카드를 비운다. `page`면 길 때 스크롤되는 쪽을 깔아 돌려준다. 스크롤 막대는 카드의 오른쪽 여백에 나온다."""
        pad = look_of(self).px(22)
        for child in [*self.foot.winfo_children(), *(child for child in self.card.winfo_children() if child is not self.foot)]:
            child.destroy()
        self.card.configure(padding=(pad, pad, 0 if page else pad, pad))
        self.card.pack_configure(fill="both" if page else "x", expand=page)
        self.foot.pack_configure(padx=(0, pad if page else 0))
        if not page:
            return None
        made = Page(self.card, (0, 0, 22, 8))
        made.pack(fill="both", expand=True)
        return made

    def _fit(self, width: int, height: int) -> None:
        """창이 좁으면 여백과 오른쪽 카드를 줄이고, 아주 넓으면 여백을 늘린다. 창이 낮으면 제목 위의 여백을 줄인다."""
        look = look_of(self)
        self.room = (width, height)
        room = round(width / look.scale)
        margin = 20 if room < 880 else 32 + max(0, room - self.MOST) // 2
        top = self.TOP if height >= look.px(560) else min(self.TOP, 20)
        if (margin, top) == (self.margin, self.top):
            return
        self.margin, self.top, m = margin, top, look.px(margin)
        with_tools = bool(self.tools.winfo_manager())
        self.head.grid_configure(padx=m, pady=(look.px(10 if with_tools else top), look.px(18)))
        if with_tools:  # 단추의 글이 아래 글과 나란하게, 단추 안쪽 여백만큼 밖으로 낸다.
            self.tools.grid_configure(padx=m - look.px(10), pady=(look.px(16), 0))
        if self.wide:
            self.side.configure(width=look.px(self.wide if margin >= 32 else min(self.wide, 320)))
            self.side.grid_configure(padx=(0, m), pady=(0, look.px(24)))
        self._pad()

    def _pad(self) -> None:
        gap = 20 if self.wide else self.margin
        if self.page is not None:
            self.page.fit((self.margin, 0, gap, 24))
        if self.rows is not None:
            self.rows.pack_configure(padx=(look_of(self).px(self.margin), look_of(self).px(gap)))

    def with_tools(self) -> tk.Frame:
        self.tools.grid(row=0, column=0, columnspan=2, sticky="ew")
        self.rowconfigure(0, minsize=look_of(self).px(16 + 36))  # 높은 단추가 있든 없든 아래 제목의 자리가 같게 한다.
        self.margin = 0
        self._fit(*self.room)
        return self.tools


def behind(view: tk.Misc) -> None:
    """새 모습을 지금 보이는 것 뒤에 깔고 자리를 다 잡는다. 앞의 것을 치우면 한 번에 나온다. 보이는 데서 자리를 잡으면 0.4초쯤 비어 보인다."""
    view.place_configure(relwidth=1, relheight=1)  # 설정 화면은 `place`라는 이름을 입력 칸에 쓴다.
    view.lower()
    view.update_idletasks()


class Swap(tk.Frame):
    """여러 모습 가운데 하나만 보이는 자리."""

    def __init__(self, parent: tk.Misc) -> None:
        super().__init__(parent, background=PAGE)
        self.view: Any = None

    def show(self, view: Any) -> None:
        if self.view is not view:
            before, self.view = self.view, view
            behind(view)
            if before is not None and before.winfo_exists():  # 새로 만들려고 이미 없앤 모습일 수 있다.
                before.place_forget()
            keep_focus(self)

    def focus_set(self) -> None:
        """보이는 모습이 받는다."""
        (super() if self.view is None else self.view).focus_set()


# 알림과 물음 ----------------------------------------------------------------------------------------------------------

class Toast:
    """아래 가운데에 잠깐 나오는 알림. 할 일이 있으면 단추 하나를 함께 둔다."""

    def __init__(self, parent: tk.Misc) -> None:
        self.parent = parent
        self.box: ttk.Frame | None = None
        self.timer = ""

    def show(self, words: str, action: str = "", command: Callable[[], Any] | None = None, seconds: float = 4.0) -> None:
        self.hide()
        look = look_of(self.parent)
        self.box = card(self.parent, (20, 13), DARK, 12)
        label = text(self.box, words, "body", WHITE)
        label.configure(wraplength=look.px(520))
        label.pack(side="left")
        if action and command:
            button(self.box, action, lambda: (self.hide(), command())[0], "Toast").pack(side="left", padx=(look.px(12), 0))
        self.box.place(relx=0.5, rely=1.0, y=-look.px(28), anchor="s")
        self.timer = self.parent.after(round(seconds * 1000), self.hide)

    def raise_(self) -> None:
        """화면을 바꿔도 위에 보이게 한다."""
        if self.box is not None:
            self.box.lift()

    @property
    def words(self) -> str:
        return str(self.box.winfo_children()[0].cget("text")) if self.box is not None else ""

    def hide(self) -> None:
        if self.timer:
            self.parent.after_cancel(self.timer)
            self.timer = ""
        if self.box is not None:
            self.box.destroy()
            self.box = None


class Ask(tk.Toplevel):
    """짧은 물음 창. 단추에는 '예'가 아니라 할 일을 적는다. 닫거나 Esc를 누르면 `command`를 부르지 않는다. `no`가 비면 알리기만 한다."""

    def __init__(self, root: tk.Tk, title: str, words: str = "", yes: str = "알겠어요", command: Callable[[], Any] | None = None,
                 no: str = "", *, danger: bool = False, refused: Callable[[], Any] | None = None) -> None:
        super().__init__(root, background=WHITE)
        look = look_of(root)
        self.withdraw()
        self.title("pubfinder 알림")  # 창의 제목과 다르게 둔다. 두 번째로 켠 pubfinder가 제목으로 창을 찾는다.
        self.transient(root)
        self.resizable(False, False)
        body = frame(self)
        body.pack(fill="both", expand=True, padx=look.px(28), pady=look.px(24))
        self.heading = text(body, title, "head")
        self.heading.configure(wraplength=look.px(380))
        self.heading.pack(anchor="w")
        if words:
            label = text(body, words, "body", SUB)
            label.configure(wraplength=look.px(380))
            label.pack(anchor="w", pady=(look.px(8), 0))
        row = frame(body)
        row.pack(fill="x", pady=(look.px(24), 0))
        self.command, self.refused = command, refused
        self.yes = button(row, yes, self.accept, "Danger" if danger else "Main")
        self.yes.pack(side="right")
        self.no = button(row, no, self.refuse, "Calm") if no else self.yes
        if no:
            self.no.pack(side="right", padx=(0, look.px(8)), fill="y")
        self.bind("<Escape>", lambda _event: self.refuse())
        self.protocol("WM_DELETE_WINDOW", self.refuse)
        watch_keys(self)
        self.update_idletasks()
        width, height = max(look.px(420), self.winfo_reqwidth()), self.winfo_reqheight()
        x = root.winfo_rootx() + (root.winfo_width() - width) // 2
        y = root.winfo_rooty() + (root.winfo_height() - height) // 3
        left, top = (0, 0) if root.state() == "iconic" else (root.winfo_vrootx(), root.winfo_vrooty())  # 왼쪽이나 위에 둔 모니터의 자리는 음수다.
        right = root.winfo_vrootx() + root.winfo_vrootwidth() - width - look.px(16)
        bottom = root.winfo_vrooty() + root.winfo_vrootheight() - height - look.px(90)  # 제목 줄과 작업 표시줄의 자리
        self.geometry(f"{width}x{height}+{max(left, min(x, right))}+{max(top, min(y, bottom))}")
        self.deiconify()
        self.first = self.no if danger else self.yes
        self.bind("<Map>", lambda _event: self._hold(), add="+")
        self.bind("<Unmap>", lambda _event: self.grab_release(), add="+")
        self._hold()

    def _hold(self) -> None:
        """이 물음에 먼저 답하게 한다. 최소화한 채 잡으면 창을 다시 펴거나 닫을 수 없다(Tk는 잡힌 동안 다른 창에 온 시스템 명령을 버린다)."""
        asked = [child for child in self.master.winfo_children() if isinstance(child, Ask)]
        if self.master.state() != "iconic" and asked[-1] is self:  # 물음이 둘이면 위에 보이는 나중 것이 잡는다.
            self.first.focus_set()
            with contextlib.suppress(tk.TclError):
                self.grab_set()

    def accept(self) -> None:
        self.destroy()
        if self.command:
            self.command()

    def refuse(self) -> None:
        self.destroy()
        if self.refused:
            self.refused()
