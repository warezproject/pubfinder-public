"""Aside가 켜져 있는지에 따른 안내. 입력, 여러 편, 결과, 설정 화면이 함께 쓴다."""

from __future__ import annotations

import tkinter as tk
import webbrowser
from tkinter import ttk
from typing import Any, Callable

from . import words as w
from .kit import Note, button, look_of, settled

OPENING_MS = 30_000  # Aside가 켜지기를 기다리는 시간


class AsideNote(Note):
    """Aside의 상태와, 지금 할 수 있는 일의 단추(켜기, 받기, 위치 고르기). `ready`는 켜져 있을 때의 말이다.

    켜는 일이 먼저인 화면은 `main`(주 단추, 켜져 있을 때의 글, 할 일)을 준다. 꺼져 있으면 그 단추가 'Aside 켜기'가 된다.
    """

    def __init__(self, parent: tk.Misc, app: Any, ready: tuple[str, str, str, str] | None = None,
                 main: tuple[ttk.Button, str, Callable[[], Any]] | None = None) -> None:
        super().__init__(parent, *w.aside_note(app.aside))
        self.app, self.ready, self.main, self.opening = app, ready, main, False
        self.open_button = button(self.side, "Aside 켜기", self.open)
        self.place_button = button(self.side, "설치한 위치 고르기", app.choose_aside, "Small")
        self.show()

    def show(self) -> None:
        """지금 상태를 보인다."""
        state, px = self.app.aside, look_of(self).px
        here = state == "closed" and self.app.controller.aside_app() is not None
        self.say(*(self.ready if self.ready and state == "open" else w.aside_note(state)))
        if here:
            self.words.configure(text="켜야 조사할 수 있어요.")
        todo = {"closed": ("Aside 켜기", self.open), "missing": ("Aside 받으러 가기", lambda: webbrowser.open(w.ASIDE_SITE)),
                "no_cli": ("설치 방법 보기", lambda: webbrowser.open(w.ASIDE_CLI_SITE))}.get(state)
        if todo and (state != "closed" or (here and not self.main)):
            self.open_button.configure(text=todo[0], command=todo[1])
            self.open_button.pack(anchor="w", pady=(px(10), 0))
        if state in {"missing", "no_cli"}:
            self.place_button.pack(anchor="w", pady=(px(6), 0))
        self._turn(here)

    def say(self, *said: str) -> None:
        """상태 대신 다른 말을 적는다. 그동안 단추는 감춘다."""
        self.opening = False
        self.set(*said)
        self.open_button.pack_forget()
        self.place_button.pack_forget()

    def open(self) -> None:
        if not self.app.open_aside():
            return
        self.say(*w.ASIDE_OPENING)
        self.opening = True
        self._turn(True)
        self.app.later(OPENING_MS, lambda: self.opening and self.winfo_exists() and self.show())  # 그때까지 켜지지 않았으면 단추를 다시 보인다.

    def _turn(self, off: bool) -> None:
        if self.main:
            made, words, command = self.main
            made.configure(text="Aside 켜기" if off else words, command=settled(self.open if off else command))
            made.state(["disabled" if self.opening else "!disabled"])
