"""한 편 조사 화면: 처음 준비 → 입력 → 조사 중 → 결과."""

from __future__ import annotations

import time
import tkinter as tk
from tkinter import ttk
from typing import Any

from ..query import resolve_year
from . import words as w
from .aside_note import AsideNote
from .controller import split_authors
from .kit import (
    Choices,
    Deck,
    Field,
    Note,
    Spin,
    Swap,
    button,
    card,
    frame,
    look_of,
    one_line,
    settled,
    text,
)
from .look import BAD, BODY, HINT, INK, PAGE, SUB, WHITE
from .result import Result

WAITING = "#C4CAD2"  # 아직 하지 않은 일의 동그라미
POLL_MS = 1000
FINISHED = {"done", "failed", "cancelled", "stopped"}


class Search(Swap):
    """탐색의 '한 편 조사'. 지금 할 일에 맞는 모습 하나를 보인다."""

    watching = True  # 이 화면을 열면 조사의 진행이 늘 보인다.

    def __init__(self, parent: tk.Misc, app: Any) -> None:
        super().__init__(parent)
        self.app = app
        self.job_id = ""
        self.entry = Entry(self, app)
        self.running: Running | None = None
        self.result: Result | None = None
        self.setup: Setup | None = None

    def shown(self) -> None:
        """탐색으로 왔을 때. 추론 강도를 정하지 않았으면 그것부터 묻는다."""
        if not self.app.configured():
            self.setup = self.setup or Setup(self, self.app)
            self.setup.show_aside()  # 그사이 설정에서 고른 모델을 다시 읽는다.
            self.show(self.setup)
            self.setup.focus_set()
        elif self.view in (None, self.setup):
            self.show(self.entry)
        if self.view is self.entry:
            self.entry.ready()

    def watch(self) -> None:
        """진행이나 결과를 보인다. 이 화면은 늘 그것을 보이므로 할 일이 없다."""

    def write(self) -> None:
        """입력을 연다. 적혀 있는 내용은 그대로 둔다."""
        self.show(self.entry)
        self.entry.ready()

    def new(self) -> None:
        """다른 논문을 빈 칸에 적는다. 같은 논문을 고치는 일은 '고쳐서 다시 조사'가 한다."""
        self.entry.reset()
        self.write()

    def start(self, title: str, venue: str, authors: str | list[str], year: str) -> None:
        """조사를 시작하고 진행을 보인다. 입력이나 설정이 틀리면 ValueError."""
        self.job_id = self.app.controller.submit_search(title, venue, authors, year).id
        self.running = Running(self, self.app, self.job_id, title)
        self.show(self.running)
        self.running.poll()  # 시작하자마자 끝나는 조사도 있어, 이 모습을 단 뒤에 처음 본다.

    def finished(self, view: dict | None) -> None:
        """조사가 끝났다. 결과가 있으면 결과를, 없으면(시작 전에 멈춤) 입력을 보인다."""
        item = ((view or {}).get("items") or [{}])[0]
        self.job_id = ""
        if item.get("run_id"):
            self.result = self.result or Result(self, self.app, ("back", "다른 논문 찾기", self.new))
            self.result.show_run(item["run_id"])
            self.show(self.result)
        else:
            self.write()
            error = item.get("error") or (view or {}).get("error")
            self.entry.tell("" if (view or {}).get("state") == "cancelled" or not error else w.problem_line(error))
        if self.running is not None:
            self.running.destroy()
            self.running = None
        self.app.job_ended("search", {"cancelled": "조사를 멈췄어요", "failed": "조사를 끝내지 못했어요"}.get(item.get("state", ""), "조사가 끝났어요"))


class Entry(Deck):
    """논문 정보를 적는 모습."""

    def __init__(self, parent: Search, app: Any) -> None:
        super().__init__(parent, big=True)
        self.app, self.search, px = app, parent, look_of(self).px
        self.say("어떤 논문을 찾아볼까요?", w.VENUE_ONLY)
        box = card(self.scrolled(), (26, 24))
        box.pack(fill="x")
        self.paper = Field(box, "논문 제목", "제목을 그대로 붙여 넣어 주세요", lines=2)
        self.paper.pack(fill="x")
        row = frame(box)
        row.pack(fill="x", pady=(px(20), 0))
        row.columnconfigure(0, weight=1)
        self.year = Field(row, "연도", "예: 2026", optional=True)
        self.year.grid(row=0, column=1, sticky="new", padx=(px(12), 0))
        row.columnconfigure(1, minsize=px(124))
        self.venue = Field(row, "학술대회", "예: 한국컴퓨터종합학술대회 2026")
        self.venue.grid(row=0, column=0, sticky="new")
        self.year.lower(self.venue)  # 탭 키가 학술대회 → 연도 차례로 가게 한다.
        self.venue.lower(self.year)
        self.authors = Field(box, "저자", "예: 홍길동; 김예시", lines=2, help_text="여러 명이면 세미콜론(;)이나 줄바꿈으로 나눠 주세요.")
        self.authors.pack(fill="x", pady=(px(20), 0))
        self.fields = {"title": self.paper, "venue": self.venue, "year": self.year, "authors": self.authors}
        self.hints: dict[str, str] = {}  # 찾지 못한 논문을 고칠 때 칸 아래에 보일 말
        for field, after in zip(self.fields.values(), (self.venue, self.year, self.authors, None), strict=True):
            field.changed = self._read_back
            field.box.bind("<Control-Return>", lambda _event: self._start_by_key())
            if after is not None:  # 저자 칸의 Enter는 줄을 바꿔 다음 사람을 적는다.
                field.box.bind("<Return>", lambda _event, after=after: self._go_to(after))
        self.usage = Note(self.card, "clock", "")
        self.usage.pack(fill="x")
        self.aside = AsideNote(self.card, app)
        self.aside.pack(fill="x", pady=(px(18), px(22)))
        self.start_button = button(self.foot, "조사 시작", self.start, "Main")
        self.start_button.pack(fill="x")
        self.clear = button(self.foot, "모두 지우기", self.reset, "Text")
        self.message = text(self.foot, "", "small", BAD, wrap=True)
        self.show_usage(None)

    def focus_set(self) -> None:
        self.paper.box.focus_set()

    def _go_to(self, field: Field) -> str:
        look_of(self).by_key = True
        field.box.focus_set()
        return "break"

    def _start_by_key(self) -> str:
        self.start()
        return "break"

    def ready(self) -> None:
        self.tell("")
        for made, command in ((self.clear, self.reset), (self.start_button, self.start)):
            made.configure(command=settled(command))  # '고쳐서 다시 조사'를 두 번 누르면 둘째가 여기에 떨어진다.
        self.show_aside()
        self._read_back()
        self.focus_set()

    def _read_back(self) -> None:
        """적은 것을 어떻게 읽었는지 바로 알린다."""
        names = split_authors(self.authors.get())
        self.authors.help(f"{len(names)}명으로 읽었어요." if len(names) > 1 else "여러 명이면 세미콜론(;)이나 줄바꿈으로 나눠 주세요.")
        help_text = ""
        if self.venue.get().strip() and not self.year.get().strip():
            try:
                year, _ = resolve_year("", self.venue.get())
                help_text = f"연도는 이름에서 {year}년으로 읽었어요." if year else "연도를 적으면 개최국과 국내·국제도 확인해요."
            except ValueError:
                pass
        self.paper.help(self.hints.get("title", ""), BODY)
        self.venue.help(self.hints.get("venue") or help_text, BODY if self.hints.get("venue") else HINT)
        if any(field.get().strip() for field in self.fields.values()):
            self.clear.pack(side="bottom", pady=(look_of(self).px(8), 0))
        else:
            self.clear.pack_forget()

    def fill(self, query: dict, hints: dict[str, str] | None = None) -> None:
        """지난 입력을 그대로 채운다."""
        self.hints = hints or {}
        self.paper.set(str(query.get("title") or ""))
        self.venue.set(str(query.get("venue") or ""))
        self.year.set(str(query.get("year") or ""))
        self.authors.set("; ".join(query.get("authors") or []))
        for field in self.fields.values():
            field.error("")
        self._read_back()

    def reset(self) -> None:
        self.fill({})
        self.tell("")
        self.focus_set()

    def tell(self, words: str) -> None:
        self.message.configure(text=words)
        if words:
            self.message.pack(side="top", fill="x", pady=(look_of(self).px(10), 0))
        else:
            self.message.pack_forget()

    def show_usage(self, usage: dict | None) -> None:
        self.usage.set("clock", *w.usage_text(usage))

    def show_aside(self) -> None:
        self.aside.show()
        if self.message.cget("text") in w.NOT_READY.values() and self.app.aside not in w.NOT_READY:
            self.tell("")  # '켠 뒤에 다시 눌러 주세요'는 켜면 지운다.

    def start(self) -> None:
        if self.search.view is not self:  # 시작하고 나서 Ctrl+Enter가 한 번 더 왔다.
            return
        self.tell("")
        for field in self.fields.values():
            field.finish()  # 한글을 조합하는 중에 Ctrl+Enter를 눌렀을 수 있다.
        values = [self.paper.get(), self.venue.get(), split_authors(self.authors.get()), self.year.get()]
        problems = w.field_problems(*values)
        for name, field in self.fields.items():
            field.error(problems.get(name, ""))
        if problems:
            self.fields[next(name for name in self.fields if name in problems)].box.focus_set()
            return
        if problem := self.app.not_ready():
            self.tell(problem)
            return
        try:
            self.search.start(*values)
        except (ValueError, OSError) as exc:
            self.tell(w.problem_line(str(exc)))
        else:
            self.hints = {}


class Running(Deck):
    """조사하는 동안의 모습. 지금 무엇을 하는지와 얼마나 지났는지를 보인다."""

    def __init__(self, parent: Search, app: Any, job_id: str, title: str) -> None:
        super().__init__(parent, big=True)
        self.app, self.search, self.job_id = app, parent, job_id
        self.started = time.monotonic()
        self.usage, look, px = app.usage, look_of(self), look_of(self).px
        self.say("논문을 찾고 있어요")
        one_line(self.head, title, "body", SUB).pack(fill="x", pady=(px(8), 0))
        box = card(self.scrolled(), (26, 26))
        box.pack(fill="x")
        self.step = -1
        self.spin: Spin | None = None
        self.lines: list[tuple[tk.Frame, tk.Label, tk.Label, tk.Label]] = []
        for name in w.STEPS:
            row = frame(box)
            mark = tk.Label(row, background=WHITE, borderwidth=0)
            mark.pack(side="left", anchor="n", padx=(0, px(14)))
            side = frame(row)
            side.pack(side="left", fill="x", expand=True, pady=(px(1), 0))
            label, note = text(side, name, "big", HINT), text(side, "", "small", SUB, wrap=True)
            label.pack(fill="x")
            self.lines.append((row, mark, label, note))
        self.time = text(self.card, "0초", "title")
        self.time.pack(anchor="w")
        self.guess = text(self.card, "", "small", SUB, wrap=True)
        self.guess.pack(fill="x", pady=(px(4), 0))
        self.meter = ttk.Progressbar(self.card, style=look.meter(WHITE), maximum=1000)
        frame(self.card, height=px(20)).pack(fill="x")
        Note(self.card, "ban", *w.ASIDE_BUSY, tone="warn").pack(fill="x")
        Note(self.card, "bell", *w.KEEP_OPEN).pack(fill="x", pady=(px(18), px(22)))
        self.stop_button = button(self.foot, "멈추기", settled(self.stop))
        self.stop_button.pack(fill="x")
        self.show_step(-1, "")

    def show_step(self, step: int, words: str) -> None:
        """끝난 일, 지금 하는 일, 남은 일을 나눠 보인다. 한 번 더 찾기는 할 때만 나온다."""
        look, px, before = look_of(self), look_of(self).px, self.step
        self.step = max(self.step, step)
        for index, (row, mark, label, note) in enumerate(self.lines):
            if index == 1 and self.step != 1 and not row.winfo_manager():
                continue
            if not row.winfo_manager():
                after = next((self.lines[before][0] for before in range(index - 1, -1, -1) if self.lines[before][0].winfo_manager()), None)
                row.pack(fill="x", pady=(px(22) if index else 0, 0), **({"after": after} if after else {}))
            now = index == max(0, self.step)
            if now and self.step >= 0:
                if self.spin is None or self.step != before:
                    if self.spin:
                        self.spin.stop()
                    self.spin = Spin(mark)
            else:
                mark.configure(image=look.badge("check", "blue", 24) if index < self.step else look.icon("ring", WAITING, 24, 2.0))
            label.configure(foreground=INK if now or index < self.step else HINT)
            if now and words:
                note.configure(text=f"{words}.")
                note.pack(fill="x", pady=(px(4), 0))
            else:
                note.pack_forget()

    def poll(self) -> None:
        if not self.winfo_exists():
            return
        view = self.app.controller.job(self.job_id)
        if view is None or view["state"] in FINISHED:
            self.search.finished(view)
            return
        item = (view.get("items") or [{}])[0]
        if view["state"] == "queued":
            self.started = time.monotonic()  # 앞 작업을 기다린 시간은 세지 않는다.
        seconds = time.monotonic() - self.started
        self.time.configure(text=w.elapsed_text(seconds))
        if view["state"] == "queued":
            self.say("앞 조사가 끝나면 시작해요")
            self.show_step(-1, "")
        elif self.stop_button.instate(["disabled"]):
            self.say(*w.STOPPING)
        else:
            step, words, _ = w.stage_of(item.get("stage") or "")
            self.say("논문을 찾고 있어요")
            self.show_step(step, words)
        self._guess(seconds)
        if view["state"] != "queued":  # 기다리는 동안에는 지금 도는 조사의 진행을 탐색에 둔다.
            self.app.show_progress("search", w.elapsed_text(seconds))
        self.app.later(POLL_MS, self.poll)

    def _guess(self, seconds: float) -> None:
        """지난 조사가 걸린 시간과 견준다. 기록이 없으면 막대를 보이지 않는다."""
        if not self.usage or not self.usage.get("count"):
            self.guess.configure(text="보통 몇 분 걸려요.")
            return
        low, high = self.usage["seconds"]
        over = seconds > high * 1.1
        self.guess.configure(text="평소보다 오래 걸리고 있어요." if over else f"보통 {w.span_text(low, high)} 걸려요.")
        self.meter.configure(value=min(960, 1000 * seconds / max(1, high)))
        if not self.meter.winfo_manager():
            self.meter.pack(fill="x", pady=(look_of(self).px(14), 0), after=self.guess)

    def stop(self) -> None:
        self.stop_button.state(["disabled"])
        self.stop_button.configure(text="멈추는 중")
        self.app.controller.cancel(self.job_id)
        self.say(*w.STOPPING)


class Setup(Deck):
    """처음 켰을 때. 추론 강도 하나만 정하면 시작할 수 있다. 이것만 보이게 탐색을 숨기고 가운데에 놓는다."""

    MOST = 900
    TOP = 56

    def __init__(self, parent: Search, app: Any) -> None:
        super().__init__(parent, big=True)
        self.app, self.search, px = app, parent, look_of(self).px
        name = frame(self.head)
        name.pack(fill="x", pady=(0, px(16)), before=self.title)
        tk.Label(name, image=app.logo, background=PAGE, borderwidth=0).pack(side="left")
        text(name, w.WELCOME, "strong", SUB).pack(side="left", padx=(px(10), 0))
        self.effort = tk.StringVar(self)
        self.choices = Choices(self.scrolled(), self.effort, [(key, name, w.EFFORT_WORDS[key]) for key, name in w.EFFORT_LABELS.items()],
                               self.show_aside)
        self.choices.pack(fill="x", padx=px(1), pady=px(1))
        self.aside = AsideNote(self.card, app, w.ASIDE_ON)
        self.aside.pack(fill="x")
        self.model = Note(self.card, "check", "AI 모델", "")
        self.model.pack(fill="x", pady=(px(18), px(22)))
        button(self.model, "바꾸기", lambda: app.go("settings"), "Small").pack(side="right", anchor="n", padx=(px(8), 0), before=self.model.side)
        self.start_button = button(self.foot, "시작하기", self.start, "Main")
        self.start_button.pack(fill="x")
        button(self.foot, "전에 쓰던 기록 가져오기", app.choose_old, "Text").pack(pady=(px(8), 0))
        self.show_aside()

    def focus_set(self) -> None:
        self.choices.first().focus_set()

    def show_aside(self) -> None:
        """Aside와 모델의 상태. 꼼꼼한 정도와 모델이 모두 정해져야 시작할 수 있다."""
        self.say("얼마나 꼼꼼히 찾을까요?", w.setup_words(self.app.aside))
        self.aside.show()
        model = self.app.controller.state()["settings"]["model"]
        self.model.set(*(("check", "AI 모델이 정해져 있어요", w.MODEL_NAMES.get(model, model), "ok") if model else
                         ("alert", "AI 모델을 골라 주세요", "'바꾸기'를 누르면 고를 수 있어요.", "warn")))
        self.start_button.state(["!disabled" if model and self.effort.get() else "disabled"])

    def start(self) -> None:
        try:
            self.app.controller.save_settings({"effort": self.effort.get()})
        except (ValueError, OSError) as exc:
            self.say("설정을 저장하지 못했어요", w.write_problem(exc))
            return
        self.app.settings_changed()
        self.app.go("search")
