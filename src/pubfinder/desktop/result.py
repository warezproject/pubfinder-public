"""결과 화면. 위에는 결론 한 문장, 왼쪽에는 항목, 오른쪽에는 고른 항목의 근거를 보인다.

끝내지 못한 조사에는 까닭과 할 일을, 찾지 못한 논문에는 찾아본 곳을 먼저 보인다.
"""

from __future__ import annotations

import time
import tkinter as tk
import unicodedata
import webbrowser
from difflib import SequenceMatcher
from typing import Any, Callable, NamedTuple

from ..present import FieldView, Found, Quote, comparison, cost_of, field_views, notices, state_of
from . import words as w
from .aside_note import AsideNote
from .kit import (
    Deck,
    Page,
    Passage,
    Rows,
    behind,
    button,
    card,
    checked,
    frame,
    is_web_url,
    keep_focus,
    link,
    look_of,
    numbered,
    one_line,
    settled,
    text,
)
from .look import BODY, HINT, INK, SOFT, SUB, TONES, WARN

BADGES = {"ok": "check", "warn": "alert", "bad": "close", "muted": "minus"}
GROUPS = (("warn", "개는 직접 봐 주세요", ""), ("ok", "개는 답도 같고 근거도 있어요", "누르면 근거가 나와요"), ("muted", "개는 찾지 못했어요", ""))
TRAIL = {"confirmed": "열어 봤어요", "no_match": "여기서는 찾지 못했어요", "access_failed": "열지 못했어요", "unknown": "확인하지 못했어요"}
MAX_TRAIL = 8


class Line(NamedTuple):
    """목록의 한 줄. key가 비면 묶음의 제목이다."""

    key: str
    name: str
    value: str = ""
    remark: str = ""
    tone: str = ""
    tall: int = 0


Marks = list[tuple[int, int]]


def differences(given: str, found: str) -> tuple[Marks, Marks]:
    """두 제목에서 서로 다른 글자의 자리. 띄어쓰기와 문장부호는 보지 않는다. 반 넘게 다르면 표시하지 않는다."""
    sides = [[(at, char.casefold()) for at, char in enumerate(words) if unicodedata.category(char)[0] not in "PZC"] for words in (given, found)]
    match = SequenceMatcher(None, *([char for _, char in side] for side in sides), autojunk=False)
    marks: tuple[Marks, Marks] = ([], [])
    if match.ratio() < 0.5:
        return marks
    for kind, *spans in match.get_opcodes():
        for side, out, (first, last) in zip(sides, marks, (spans[:2], spans[2:]), strict=True):
            if kind != "equal" and last > first:
                out.append((side[first][0], side[last - 1][0] + 1))
    return marks


def lines_of(result: dict, views: list[FieldView]) -> list[Line]:
    lines = []
    for tone, name, note in GROUPS:
        inside = [view for view in views if view.tone == tone]
        if inside:
            lines.append(Line("", f"{len(inside)}{name}", note, tall=46 if lines else 34))
        for view in sorted(inside, key=_order):
            remark, value = w.remark(view, result), w.value_line(view, result)
            lines.append(Line(view.name, w.FIELD_NAMES.get(view.name, view.label), value, remark, tone, 62 if remark and value else 44))
    return lines


def _order(view: FieldView) -> int:
    """직접 볼 것은 제목이 다른 것과 발표일부터. 나머지는 적힌 차례 그대로."""
    return 2 if view.tone != "warn" else 0 if view.differs else 1 if view.name == "presentation_date" else 2


def first_of(views: list[FieldView]) -> str:
    """처음에 골라 둘 항목. 제목이 다르면 그 제목, 아니면 발표일, 그것도 없으면 직접 볼 것."""
    date = [view.name for view in views if view.name == "presentation_date" and view.found_something]
    return next(iter([view.name for view in views if view.differs] + date + [view.name for view in views if view.tone == "warn"]
                     + [view.name for view in views if view.confirmed]), "")


def paint(rows: Rows, line: Line, x0: int, y0: int, x1: int, y1: int) -> None:
    px, middle = rows.look.px, (y0 + y1) // 2
    if not line.key:
        used = rows.words(x0, y1 - px(16), line.name, "smallb", BODY, x1 - x0)
        rows.words(x0 + used + px(8), y1 - px(16), line.value, "small", HINT, x1 - x0 - used - px(8))
        return
    left, tone = x0 + px(88), WARN if line.tone == "warn" else HINT
    rows.words(x0, middle - px(11) if line.value and line.remark else middle, line.name, "small", SUB, px(80))
    if line.value:
        rows.words(left, middle - px(11) if line.remark else middle, line.value, "strong" if line.tone != "muted" else "body", INK, x1 - left)
    if line.remark:
        rows.words(left, middle + px(12) if line.value else middle, line.remark, "small", tone, x1 - left)


class Result(tk.Frame):
    """결과 한 건. `leave`는 (단추의 그림, 이름, 할 일)이다.

    `near`(앞 -1, 뒤 1 → 그 결과의 실행 ID나 빈 글)가 있으면 목록으로 돌아가지 않고 앞뒤 결과로 옮기고, 옮긴 것을 `moved`로 알린다.
    """

    def __init__(self, parent: tk.Misc, app: Any, leave: tuple[str, str, Callable[[], Any]], near: Callable[[int], str] | None = None,
                 moved: Callable[[str], Any] = lambda _run_id: None) -> None:
        super().__init__(parent, background=parent.cget("background"))
        self.app, self.leave, self.near, self.moved = app, leave, near, moved
        self.run_id = ""
        self.result: dict = {}
        self.gone = False  # 결과 파일이 없어서 읽지 못했다.
        self.views: dict[str, FieldView] = {}
        self.deck: Deck | None = None
        self.rows: Rows | None = None
        self.detail: Page | None = None
        self.field = ""
        self.addresses: list[str] = []  # '근거 열기'가 여는 주소
        self.aside: AsideNote | None = None
        self.steps: dict[int, Any] = {}  # 앞뒤 결과로 옮기는 단추
        behind(self)  # 제 크기로 먼저 깔아 둔다. 크기가 정해지기 전에 채우면 자리를 두 번 잡는다.

    # 그리기 ------------------------------------------------------------------------------------------------------

    def show_run(self, run_id: str) -> None:
        self.run_id, self.gone = run_id, False
        try:
            self.result = self.app.controller.result(run_id)
        except (OSError, ValueError) as exc:
            self.result, self.gone = {}, isinstance(exc, FileNotFoundError)
        self.build()

    def build(self) -> None:
        before = self.deck
        try:
            self._fill()
            self.update_idletasks()
        finally:  # 그리다 오류가 나도 앞의 결과는 치운다. 남으면 다음에 여는 결과마다 앞 논문이 보인다.
            if before is not None:
                before.destroy()
        keep_focus(self)

    def focus_set(self) -> None:
        """나오면 바로 화살표로 항목을 옮길 수 있게 목록이 받는다."""
        (super() if self.rows is None else self.rows).focus_set()

    def _fill(self) -> None:
        result, look, self.since = self.result, look_of(self), time.monotonic()  # 항목을 고를 때마다 새로 만드는 단추도 결과를 연 때부터 센다.
        views, state = field_views(result), state_of(result)
        self.views, self.rows, self.detail, self.field, self.aside = {view.name: view for view in views}, None, None, "", None
        wide = any(view.found_something for view in views)
        first = first_of(views) if wide and state.key not in {"not_found", "blocked"} else ""  # 처음에 골라 둘 항목
        deck = self.deck = Deck(self, side=392 if wide else 340, tall=wide)
        behind(deck)
        self._tools(deck.with_tools(), bool(first))
        if not result:
            deck.say(*(("결과 파일이 없어요", "지웠거나 다른 곳으로 옮긴 것 같아요.") if self.gone else
                       ("결과를 읽지 못했어요", "다른 프로그램이 파일을 쓰고 있을 수 있어요. 잠시 뒤에 다시 열어 주세요.")))
            deck.side.grid_remove()
            return
        head, query = w.head_of(result), result.get("query") or {}
        paper = " · ".join(filter(None, (str(query.get("title") or ""), str(query.get("venue") or ""), ", ".join(query.get("authors") or []))))
        one_line(deck.head, paper, "small", SUB).pack(fill="x", pady=(0, look.px(10)), before=deck.title)
        deck.say(head.title, head.words)
        deck.title.configure(text=f"  {head.title}", compound="left", image=look.badge(BADGES[state.tone], state.tone, 28))
        body = deck.scrolled()
        self._notes(body)
        if state.key == "failed":
            self._problem(body)
        elif state.key in {"not_found", "blocked"}:
            self._trail(body)
        if wide:  # 아무것도 찾지 못했으면 같은 말이 항목마다 되풀이될 뿐이다.
            self.rows = Rows(body, paint, 44, selected=self.show_field, whole=True, pad=20)
            self.rows.pack(fill="x")
            self.rows.set(lines_of(result, views))
            self.rows.bind("<Control-c>", lambda _event: self.copy_value())
        self._footnote(body)
        if first and self.rows is not None:
            self.rows.key = first
            self.show_field(first)
        else:
            self._paper(state.key)

    def _tools(self, bar: tk.Frame, edit: bool) -> None:
        """위의 단추. `edit`가 거짓이면 '고쳐서 다시 조사'는 오른쪽 카드에 크게 있으므로 여기서는 뺀다."""
        px = look_of(self).px
        icon, name, leave = self.leave
        self.back = button(bar, name, leave, "Text", icon)
        self.back.pack(side="left")
        self.steps = {}
        if self.near:
            for icon, step in (("left", -1), ("right", 1)):
                move = self.steps[step] = button(bar, "", lambda step=step: self._step(step), "Icon", icon)
                move.pack(side="left", padx=(px(4), 0))
                if not self.near(step):
                    move.state(["disabled"])
        if self.result:
            button(bar, "기록 폴더", lambda: self.app.open_folder(self.run_id), "Text", "folder").pack(side="right")
            if field_views(self.result):
                button(bar, "엑셀로 저장", lambda: self.app.export([self.run_id], f"pubfinder-{self.run_id}"), "Soft", "save").pack(
                    side="right", padx=(px(6), px(4)))
                if edit:
                    button(bar, "고쳐서 다시 조사", self.edit, "Text", "again").pack(side="right")

    def _step(self, step: int) -> None:
        if self.near and (run_id := self.near(step)):
            self.moved(run_id)
            self.show_run(run_id)
            (self if self.steps[step].instate(["disabled"]) else self.steps[step]).focus_set()  # 단추를 새로 만들었다. 이어서 또 누를 수 있게 한다.

    def _notes(self, body: tk.Frame) -> None:
        """사람이 알아야 할 글. 입력과 다른 항목은 목록의 그 줄에 적으므로 여기서는 뺀다."""
        blocked = w.blocked_text(self.views.values())
        notes = [blocked if blocked and note.startswith("접근이 막혀 다시 열지 못한") else w.say(note)
                 for note in notices(self.result) if not note.startswith("입력과 다른 항목:")]
        if notes:
            box = card(body, (18, 16), TONES["warn"][1], 14)
            box.pack(fill="x", pady=(0, look_of(self).px(16)))
            for index, note in enumerate(notes):
                text(box, note, "body", BODY, wrap=True).pack(fill="x", pady=(look_of(self).px(8) if index else 0, 0))

    def _problem(self, body: tk.Frame) -> None:
        px, reason = look_of(self).px, str(self.result.get("reason") or "")
        problem = w.problem_of(reason)
        box = card(body)
        box.pack(fill="x")
        text(box, "이렇게 해 보세요", "big").pack(anchor="w", pady=(0, px(14)))
        if len(problem.steps) > 1:
            numbered(box, problem.steps).pack(fill="x")
        else:
            text(box, problem.steps[0], wrap=True).pack(fill="x")
        if w.not_started(reason):
            button(box, "점검하기", settled(self.app.check)).pack(anchor="w", pady=(px(18), 0))
        if reason:
            Passage(body, f"오류 코드  {reason}", "small", HINT).pack(fill="x", pady=(px(14), 0), padx=px(4))

    def _trail(self, body: tk.Frame) -> None:
        """찾지 못했을 때 어디를 찾아봤는지. 같은 주소는 한 번만 적는다."""
        px, run = look_of(self).px, self.result.get("run") or {}
        rows = {str(row.get("url")): row for row in reversed(run.get("trail") or [])
                if isinstance(row, dict) and is_web_url(str(row.get("url") or ""))}
        if reason := str(run.get("primary_outcome_reason") or "").strip():
            box = card(body)
            box.pack(fill="x", pady=(0, px(14)))
            text(box, "조사가 남긴 말", "smallb", HINT).pack(anchor="w", pady=(0, px(6)))
            Passage(box, reason, "body", BODY).pack(fill="x")
        if not rows:
            return
        box = card(body)
        box.pack(fill="x", pady=(0, px(6)))
        text(box, f"찾아본 곳 {len(rows)}", "big").pack(anchor="w", pady=(0, px(6)))
        for url, row in list(reversed(rows.items()))[:MAX_TRAIL]:
            line = frame(box)
            line.pack(fill="x", pady=(px(10), 0))
            top = frame(line)
            top.pack(fill="x")
            text(top, w.PLACES.get(str(row.get("purpose")), "살펴본 페이지"), "strong").pack(side="left")
            text(top, TRAIL.get(str(row.get("result")), ""), "small", HINT).pack(side="right")
            link(line, url).pack(fill="x", pady=(px(2), 0))
        if len(rows) > MAX_TRAIL:
            text(box, f"그 밖에 {len(rows) - MAX_TRAIL}곳은 기록 폴더에 있어요.", "small", HINT).pack(anchor="w", pady=(px(12), 0))

    def _footnote(self, body: tk.Frame) -> None:
        run, cost = self.result.get("run") or {}, cost_of(self.result)
        seconds = run.get("elapsed_seconds")
        parts = (f"{w.run_day(self.run_id)} {w.run_clock(self.run_id)}".strip(),
                 w.elapsed_text(seconds) if isinstance(seconds, (int, float)) else "", f"{cost:.2f}달러" if cost else "",
                 w.with_model_names(str(run.get("model") or "")))
        text(body, " · ".join(filter(None, parts)), "small", HINT, wrap=True).pack(fill="x", pady=(look_of(self).px(14), 0), padx=look_of(self).px(4))

    # 오른쪽: 적은 내용 ------------------------------------------------------------------------------------------------

    def _paper(self, state: str) -> None:
        """고른 항목이 없을 때. 적은 내용과 다시 조사하는 단추를 보인다."""
        deck, query, px = self.deck, self.result.get("query") or {}, look_of(self).px
        assert deck is not None
        deck.empty_card()
        text(deck.card, "적은 내용", "smallb", HINT).pack(anchor="w")
        text(deck.card, str(query.get("title") or ""), "strong", wrap=True).pack(fill="x", pady=(px(8), 0))
        year, venue = str(query.get("year") or ""), str(query.get("venue") or "")
        place = venue if year in venue else f"{venue} · {year}"
        for line in (place, ", ".join(query.get("authors") or [])):
            text(deck.card, line, "small", SUB, wrap=True).pack(fill="x", pady=(px(6), 0))
        if state == "not_found":
            text(deck.card, "발표할 때 쓴 제목이나 영문 제목, 줄이지 않은 학술대회 이름으로 바꾸면 찾을 수도 있어요.", "small", BODY, wrap=True).pack(
                fill="x", pady=(px(16), 0))
        frame(deck.card, height=px(18)).pack(fill="x")
        if state == "not_found":
            self.main = button(deck.foot, "고쳐서 다시 조사", settled(self.edit), "Main")
        else:
            self.main = button(deck.foot, "다시 조사", settled(self.again), "Main")
            button(deck.foot, "고쳐서 다시 조사", settled(self.edit)).pack(side="bottom", fill="x", pady=(px(8), 0))
        self.main.pack(side="top", fill="x")
        if w.aside_was_closed(str(self.result.get("reason") or "")):
            self.aside = AsideNote(deck.card, self.app, w.ASIDE_BACK, (self.main, "다시 조사", self.again))
            self.aside.pack(fill="x", pady=(0, px(18)))

    def show_aside(self) -> None:
        if self.aside is not None and self.aside.winfo_exists():
            self.aside.show()

    # 오른쪽: 고른 항목 ------------------------------------------------------------------------------------------------

    def show_field(self, name: str) -> None:
        """고른 항목의 값, 근거 문장, 조사마다 낸 답."""
        deck, view, px = self.deck, self.views[name], look_of(self).px
        assert deck is not None
        self.field = name
        if self.detail is None:
            self.detail = deck.empty_card(page=True)
            self.main = button(deck.foot, "근거 페이지 열기", settled(self.open_source), "Main", "open")
        assert self.detail is not None
        body = self.detail.body
        for child in body.winfo_children():
            child.destroy()
        self.detail.to_top()
        self._summary(body, view)
        if view.confirmed:
            self._quotes(body, view.quotes, all_shown=False)
            self._answers(body, view)
        else:
            for one in view.found:
                self._answer(body, view, one)
        # 확인하지 못한 항목은 조사마다 다른 답을 견주게 조사마다 하나씩 연다.
        groups = [view.quotes] if view.confirmed else [one.quotes for one in view.found]
        self.addresses = list(dict.fromkeys(filter(None, (next((quote.url for quote in quotes if is_web_url(quote.url)), "") for quotes in groups))))
        if self.addresses:
            many = f" {len(self.addresses)}곳" if len(self.addresses) > 1 else ""
            self.main.configure(text=f" {w.FIELD_NAMES.get(name, view.label)} 근거{many} 열기")
            self.main.pack(fill="x", pady=(px(14), 0))
        else:
            self.main.pack_forget()

    def _summary(self, body: tk.Frame, view: FieldView) -> None:
        """값과, 그 값을 믿어도 되는지를 한 줄에 하나씩."""
        px = look_of(self).px
        text(body, w.FIELD_NAMES.get(view.name, view.label), "smallb", HINT).pack(fill="x")
        row = comparison(self.result).get(view.name)
        if view.differs and row:
            for title, words, marks in zip(("입력한 제목", "찾은 제목"), (str(row["input"]), str(row["found"])),
                                           differences(str(row["input"]), str(row["found"])), strict=True):
                text(body, title, "small", HINT).pack(anchor="w", pady=(px(14), px(4)))
                Passage(body, words, "strong", INK, marks, WARN).pack(fill="x")
        elif view.value:
            line = frame(body)
            line.pack(fill="x", pady=(px(8), 0))
            button(line, "값 복사", settled(self.copy_value, self.since), "Small").pack(side="right", anchor="n", padx=(px(8), 0))
            Passage(line, w.shown(view, view.value), "head").pack(side="left", fill="x", expand=True)
        notes = [w.answer_note(view, self.result)]
        if same := w.same_note(view, self.result):
            notes.insert(0, (same, "ok"))
        if spelling := w.spelling_note(view, self.result):
            notes.append((spelling, "muted"))
        if view.confirmed:
            notes.append(w.source_note(view))
        for index, (words, tone) in enumerate(notes):
            checked(body, words, tone).pack(fill="x", pady=(px(4) if index else px(10), 0))
        if spelling and row:
            text(body, f"입력한 것: {row['input']}", "small", HINT, wrap=True).pack(fill="x", pady=(px(8), 0))
        if view.differs:
            clue = w.same_people(self.result)
            text(body, f"{clue} 같은 논문이면 그대로 쓰고, 다른 논문이면 고쳐서 다시 조사해 주세요.".strip(), "small", BODY, wrap=True).pack(fill="x", pady=(px(12), 0))

    def _quotes(self, body: tk.Frame, quotes: tuple[Quote, ...], *, all_shown: bool) -> None:
        """근거 문장들. 위에서 이미 말한 것(문장이 페이지에 있다)은 되풀이하지 않고, `all_shown`이면 문장마다 적는다."""
        px = look_of(self).px
        for index, quote in enumerate(quotes):
            box = card(body, (16, 14), SOFT, 12)
            box.pack(fill="x", pady=(px(8) if index or all_shown else px(16), 0))
            if quote.text:
                Passage(box, f"“{quote.text}”").pack(fill="x", pady=(0, px(6)))
            if quote.locator:
                text(box, quote.locator, "small", HINT, wrap=True).pack(fill="x", pady=(0, px(4)))
            if all_shown or not quote.ok:
                checked(box, "페이지에 이 문장이 있어요" if quote.ok else w.say(quote.why), "ok" if quote.ok else "warn").pack(fill="x", pady=(0, px(2)))
            if quote.url:
                link(box, quote.url, self.since).pack(fill="x")
            line = frame(box)
            line.pack(fill="x", pady=(px(4), 0))
            for words, value in (("문장 복사", quote.text), ("주소 복사", quote.url)):
                if value:
                    button(line, words, settled(lambda value=value: self.app.copy(value), self.since), "Small").pack(side="left", padx=(0, px(10)))

    def _answers(self, body: tk.Frame, view: FieldView) -> None:
        """조사마다 낸 답을 짧게. 글자까지 같으면 적지 않는다."""
        px = look_of(self).px
        if len({one.value for one in view.found}) < 2:
            return
        text(body, "조사마다 낸 답", "smallb", BODY).pack(anchor="w", pady=(px(20), 0))
        for one in view.found:
            text(body, w.ROLE_NAMES.get(one.role, one.role), "small", HINT).pack(anchor="w", pady=(px(10), px(2)))
            text(body, w.shown(view, one.value) or " ".join(filter(None, ("찾지 못했어요.", one.memo))), "body", INK if one.value else SUB,
                 wrap=True).pack(fill="x")

    def _answer(self, body: tk.Frame, view: FieldView, one: Found) -> None:
        """확인하지 못한 항목은 조사마다 낸 답과 그 근거를 함께 보인다."""
        px = look_of(self).px
        text(body, w.ROLE_NAMES.get(one.role, one.role), "smallb", BODY).pack(anchor="w", pady=(px(20), px(4)))
        if one.value:
            Passage(body, w.shown(view, one.value), "strong").pack(fill="x")
            self._quotes(body, one.quotes, all_shown=True)
        else:
            text(body, " ".join(filter(None, ("찾지 못했어요.", one.memo))), "small", SUB, wrap=True).pack(fill="x")

    # 할 일 -------------------------------------------------------------------------------------------------------

    def copy_value(self) -> None:
        """적힌 값을 복사한다. 날짜는 엑셀에 넣기 좋게 2026-06-25로 복사한다."""
        view = self.views.get(self.field)
        if value := view and (view.value or " / ".join(dict.fromkeys(one.value for one in view.found if one.value))):
            self.app.copy(value)

    def open_source(self) -> None:
        for address in self.addresses:
            webbrowser.open(address)

    def edit(self) -> None:
        self.app.edit(self.result.get("query") or {}, w.RETRY_HINTS if state_of(self.result).key == "not_found" else {})

    def again(self) -> None:
        self.app.again(self.result.get("query") or {})
