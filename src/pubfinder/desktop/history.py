"""지난 결과 화면: 찾고, 걸러 보고, 눌러서 연다. 골라서 엑셀로 저장할 수 있다."""

from __future__ import annotations

import tkinter as tk
import unicodedata
from typing import Any, NamedTuple

from . import words as w
from .batch import state_and_date
from .ime import composing
from .kit import Deck, Field, Rows, Segments, Swap, button, card, frame, keep_focus, look_of, settled, text
from .look import BODY, HINT, INK
from .result import Result


class Line(NamedTuple):
    """목록의 한 줄. key가 비면 날짜 제목이다."""

    key: str
    title: str
    place: str = ""
    date: str = ""
    state: str = ""
    tone: str = ""
    look: int = 0
    tall: int = 0


def plain(words: str) -> str:
    """찾을 때 견주는 글. 띄어쓰기와 대소문자는 보지 않는다."""
    return "".join(unicodedata.normalize("NFKC", words).casefold().split())


def matches(row: dict, query: str) -> bool:
    """적은 낱말이 모두 들어 있으면 참. 조사한 때는 '11월', '2026-11', '2026-11-25'처럼 적는다('1월'이 11월에 맞지 않게 통째로 견준다)."""
    day = w.run_time(row["run_id"])[:10]
    dates = {day, day[:7], day[5:], f"{day[:4]}년", f"{day[5:7].lstrip('0')}월", f"{day[8:].lstrip('0')}일"}
    inside = plain(" ".join(map(str, (row["title"], row["venue"], row["venue_name"], row["year"], row["presentation_date"],
                                      *row.get("authors", ())))))
    return all(plain(word) in inside or word in dates for word in query.split())


class History(Swap):
    """탐색의 '지난 결과'."""

    def __init__(self, parent: tk.Misc, app: Any) -> None:
        super().__init__(parent)
        self.app = app
        self.list = Listing(self, app)
        self.result: Result | None = None

    def shown(self) -> None:
        if self.view is None:
            self.show(self.list)
        self.list.load()

    def open(self, run_id: str) -> None:
        self.result = self.result or Result(self, self.app, ("back", "목록으로", self.back), lambda step: self.list.rows_.near(step),
                                            lambda key: self.list.rows_.select(key))
        self.result.show_run(run_id)
        self.show(self.result)

    def back(self) -> None:
        self.show(self.list)
        self.list.focus_set()


class Listing(Deck):
    def __init__(self, parent: History, app: Any) -> None:
        super().__init__(parent, side=0)
        self.app, self.history, px = app, parent, look_of(self).px
        self.data: list[dict] = []
        self.loading = False
        self.picked: set[str] | None = None  # 골라서 저장하는 중이면 고른 것
        self.bar = frame(self.head)
        self.bar.place(relx=1.0, y=0, anchor="ne")
        self.filters = frame(self.head)
        self.filters.pack(fill="x", pady=(px(18), 0))
        self.query = Field(self.filters, "", "제목, 학술대회, 저자, 조사한 달로 찾기", icon="search")
        self.query.pack(fill="x")
        self.query.changed = self.find
        self.query.box.bind("<KeyRelease>", lambda _event: self.after_idle(self._seek), add="+")
        self.sought = ""
        self.query.box.bind("<Escape>", lambda _event: (self.query.set(""), self.find())[0])
        self.kind = tk.StringVar(self, "all")
        self.kinds = Segments(self.filters, self.kind, w.FILTERS, self.find, "Chip")
        self.kinds.pack(fill="x", pady=(px(12), 0))
        self.rows_ = Rows(self.left, self.paint, 68, opened=self.open, tap=True)
        self.listed(self.rows_)
        self.empty = card(self, (28, 26))
        self.say("지난 결과", "읽고 있어요.")
        self._tools()

    def focus_set(self) -> None:
        self.rows_.focus_set()

    # 위의 단추

    def _tools(self) -> None:
        for child in self.bar.winfo_children():
            child.destroy()
        if not self.data:
            return
        px = look_of(self).px
        self.saving = button(self.bar, "엑셀로 저장", self.export, "Soft", "save")
        self.saving.pack(side="right", padx=(px(6), 0))
        buttons = (("골라서 저장", self.pick, "check"), ("기록 폴더", lambda: self.app.open_folder(), "folder"))
        if self.picked is not None:
            buttons = (("모두 고르기", self.pick_all, "check"), ("그만두기", self.unpick, "close"))
        for name, command, icon in buttons:
            button(self.bar, name, settled(command), "Text", icon).pack(side="right", padx=(px(6), 0))
        self._show_saving()
        keep_focus(self)

    def _show_saving(self) -> None:
        """저장 단추에 무엇을 저장하는지 적는다. 골랐거나 걸러 보고 있으면 편수가 나온다."""
        if not self.data:
            return
        shown, words = sum(bool(line.key) for line in self.rows_.rows), "엑셀로 저장"
        if self.picked is not None:
            shown = len(self.chosen())
            words = f"{shown}편 저장"
        elif shown < len(self.data):
            words = f"보이는 {shown}편 저장"
        self.saving.configure(text=f" {words}")
        self.saving.state(["!disabled" if shown else "disabled"])

    def pick(self) -> None:
        self.picked = set()
        self._tools()
        self.rows_.redraw()

    def chosen(self) -> list[str]:
        """고른 결과. 고른 뒤에 다른 것을 찾거나 걸러도 그대로 남는다."""
        return [row["run_id"] for row in self.data if row["run_id"] in (self.picked or ())]

    def pick_all(self) -> None:
        """지금 보이는 것을 모두 더한다."""
        self.picked = (self.picked or set()) | {line.key for line in self.rows_.rows if line.key}
        self._show_saving()
        self.rows_.redraw()

    def unpick(self) -> None:
        self.picked = None
        self._tools()
        self.rows_.redraw()

    def export(self) -> None:
        """골라 두었으면 고른 것만, 아니면 지금 보이는 것을 모두 저장한다."""
        shown = [line.key for line in self.rows_.rows if line.key]
        if self.picked is not None:
            self.app.export(self.chosen(), "pubfinder-selected", self.unpick)
        elif shown:
            self.app.export(shown, "pubfinder-all" if len(shown) == len(self.data) else "pubfinder-results")

    def open(self, key: str) -> None:
        self.query.finish()  # 조합하던 글자까지 찾은 목록으로 앞뒤 결과를 정한다.
        if self.picked is None:
            self.history.open(key)
            return
        self.picked ^= {key}
        self._show_saving()
        self.rows_.again(key)

    # 자료

    def load(self) -> None:
        """뒤에서 읽는다. 이미 보이는 목록은 다 읽을 때까지 그대로 둔다."""
        if not self.loading:
            self.loading = True
            self.app.background(self.app.controller.results, self._loaded)

    def _loaded(self, rows: list[dict] | None, _error: Exception | None) -> None:
        self.loading = False
        if rows is None:
            self.app.toast.show("지난 결과를 읽지 못했어요. 잠시 뒤에 다시 열어 주세요.")
            return
        if rows != self.data or not rows:
            self.data = rows
            self._tools()
            self.show_rows(self.sought[len(self.query.get()):])  # 조합하고 있는 글자까지 찾던 목록이면 그 글자까지 다시 찾는다.

    def _seek(self) -> None:
        """한글은 조합하고 있는 마지막 글자까지 찾는다. 맞는 것이 없으면 'ㄷ'이나 '징'처럼 덜 된 글자일 수 있어 그대로 둔다."""
        held = composing() if self.query.shell.instate(["focus"]) else ""
        words = self.query.get() + held
        if words != self.sought and (not held or any(matches(row, words) for row in self.data)):
            self.find(held)

    def find(self, held: str = "") -> None:
        """찾거나 걸러 보면 맨 위부터 보인다."""
        self.show_rows(held)
        self.rows_.yview("moveto", 0)

    def show_rows(self, held: str = "") -> None:
        self.sought = self.query.get() + held
        query, kind = self.sought.strip(), self.kind.get()
        found = [row for row in self.data if matches(row, query)] if query else self.data
        counts = {key: sum(w.filter_of(row["state"]) == key for row in found) for key, _ in w.FILTERS[1:]}
        for key, name in w.FILTERS:
            self.kinds.choices[key].configure(text=f"{name} {len(found) if key == 'all' else counts[key]}")
        self.kinds.flow()
        lines: list[Line] = []
        day = ""
        for row in found:
            if kind != "all" and w.filter_of(row["state"]) != kind:
                continue
            if (now := w.run_day(row["run_id"])) != day:
                day = now
                lines.append(Line("", day, tall=46 if lines else 30))
            lines.append(Line(row["run_id"], row["title"], f"{row['venue']} · {w.run_clock(row['run_id'])}", row["presentation_date"],
                              w.row_text(row), row["tone"], row["look"] if row["tone"] == "ok" else 0))
        if lines != self.rows_.rows:
            self.rows_.set(lines)
        self._show_saving()
        self.say("지난 결과")
        self._show_empty(bool(lines))

    def _show_empty(self, some: bool) -> None:
        """보일 것이 없을 때 까닭과 할 일을 보인다."""
        if not some and self.data and self.filters.winfo_manager() and self.empty.winfo_manager():
            return  # 이미 보인다. 다시 만들면 '모두 보기'를 누르는 사이에 단추가 없어져 눌리지 않는다.
        px = look_of(self).px
        for child in self.empty.winfo_children():
            child.destroy()
        if some:
            self.empty.place_forget()
        else:
            title, name, command = ("맞는 결과가 없어요", "모두 보기", self.reset) if self.data else ("아직 조사한 논문이 없어요", "한 편 조사하기",
                                                                                                 lambda: self.app.go("search"))
            text(self.empty, title, "big").pack(pady=(0, px(14)))
            button(self.empty, name, command).pack()
            if not self.data:
                button(self.empty, "전에 쓰던 기록 가져오기", self.app.choose_old, "Text").pack(pady=(px(8), 0))
            self.empty.place(in_=self.left, relx=0.5, rely=0.32, anchor="center")
        if self.data:
            self.filters.pack(fill="x", pady=(px(18), 0))
        else:
            self.filters.pack_forget()

    def reset(self) -> None:
        self.query.set("")
        self.kind.set("all")
        self.find()

    def paint(self, rows: Rows, line: Line, x0: int, y0: int, x1: int, y1: int) -> None:
        px, middle = rows.look.px, (y0 + y1) // 2
        if not line.key:
            rows.words(x0, y1 - px(16), line.title, "smallb", BODY, x1 - x0)
            return
        if self.picked is not None:
            on = line.key in self.picked
            rows.picture(x0, middle, rows.look.badge("check", "blue", 22) if on else rows.look.icon("ring", HINT, 22, 1.8))
            x0 += px(36)
        x1 = state_and_date(rows, x1, middle, line, x1 - x0 > px(560))
        rows.words(x0, middle - px(11), line.title, "strong", INK, x1 - x0)
        rows.words(x0, middle + px(12), line.place, "small", HINT, x1 - x0)
