"""설정 화면. 바꾸면 바로 저장한다(글자 칸은 그 칸을 벗어날 때)."""

from __future__ import annotations

import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog
from typing import Any, Callable

from . import words as w
from .aside_note import AsideNote
from .entry import FINISHED, POLL_MS
from .kit import (
    Deck,
    Field,
    Note,
    Passage,
    Segments,
    button,
    card,
    frame,
    look_of,
    one_line,
    switch,
    text,
)
from .look import BAD, HINT, SUB
from .storage import DEFAULT_FALLBACK_MODEL, DEFAULT_MODEL

OWN, NONE = "own", "none"  # '직접 적기', '쓰지 않기'
MODELS = ((DEFAULT_MODEL, "Claude 계정"), (DEFAULT_FALLBACK_MODEL, "Anthropic API"), (OWN, "직접 적기"))
TIME_WORDS = "조사 하나가 이 시간을 넘으면 멈춰요. 보통은 20분이면 넉넉해요."
WIDTH = 720
RELEASES = "https://github.com/warezproject/pubfinder-public/releases/latest"


class Settings(Deck):
    """탐색의 '설정'."""

    def __init__(self, parent: tk.Misc, app: Any) -> None:
        super().__init__(parent, side=0)
        self.app, self.job_id = app, ""
        self.unsaved: set[str] = set()  # 저장하지 못한 것의 이름
        self.say("설정", "바꾸면 바로 저장돼요.")
        self.body = self.scrolled(WIDTH)
        now = app.controller.state()["settings"]
        self._check_card()
        self._search_card(now)
        self._model_card(now)
        self._place_card(now)
        self.show_check()

    def shown(self) -> None:
        self.show_check()
        if (now := self.app.controller.state()["settings"]["effort"]) != self.effort.get():  # 처음 준비에서 골랐다.
            self.effort.set(now)
            self.chosen = now
            self._show_effort()

    def leaving(self) -> None:
        """다른 화면으로 가거나 창을 닫기 전. 적던 글자 칸을 저장한다."""
        for commit in (self._save_time, self._save_models, self._save_place):
            commit()

    # 모양

    def _card(self, title: str) -> tk.Misc:
        px = look_of(self).px
        box = card(self.body, (26, 24))
        box.pack(fill="x", pady=(0, px(14)))
        if title:
            text(box, title, "big").pack(anchor="w", pady=(0, px(4)))
        return box

    def _line(self, box: tk.Misc, title: str, words: str = "", control: Callable[[tk.Misc], tk.Misc] | None = None) -> tk.Frame:
        """이름과 설명 한 줄. `control`은 오른쪽 끝에 놓는다. 글을 놓은 틀을 돌려준다(설명이 맨 뒤)."""
        px = look_of(self).px
        row = frame(box)
        row.pack(fill="x", pady=(px(18), 0))
        if control:
            control(row).pack(side="right", anchor="n", padx=(px(16), 0))
        side = frame(row)
        side.pack(side="left", fill="x", expand=True)
        text(side, title, "strong").pack(fill="x")
        if words:
            text(side, words, "small", HINT, wrap=True).pack(fill="x", pady=(px(3), 0))
        return side

    # 저장

    def save(self, values: dict, field: Field | None = None) -> bool:
        """바꾼 것만 저장한다. 저장하지 못하면 아래 알림에(글자 칸이면 그 칸에도) 까닭을 보인다."""
        try:
            self.app.controller.save_settings(values)
        except (OSError, ValueError) as exc:
            said = f"저장하지 못했어요. {w.write_problem(exc)}"
            self.unsaved |= values.keys()
            if field is not None:
                field.error(said)
            self.app.toast.show(said, seconds=8)  # 다른 화면으로 가는 중이면 칸의 오류는 보이지 않는다.
            return False
        if field is not None:
            field.error("")
        self.unsaved -= values.keys()
        if not self.unsaved and self.app.toast.words.startswith("저장하지 못했어요"):
            self.app.toast.hide()
        self.app.settings_changed()
        return True

    # 점검

    def _check_card(self) -> None:
        px = look_of(self).px
        box = self._card("")
        self.status = AsideNote(box, self.app, w.aside_status("open"))
        self.status.pack(fill="x")
        self.rows = frame(box)
        row = frame(box)
        row.pack(fill="x", pady=(px(18), 0))
        self.check_button = button(row, "점검하기", lambda: self.check(False))
        self.check_button.pack(side="left")
        self.model_button = button(row, "AI 모델까지 점검하기", lambda: self.check(True), "Text")
        self.model_button.pack(side="left", padx=(px(6), 0))
        text(box, "AI 모델까지 점검하면 사용료가 조금 들어요.", "small", HINT, wrap=True).pack(fill="x", pady=(px(10), 0))

    def show_check(self) -> None:
        """마지막 점검 결과. 점검한 적이 없거나 지금 조사할 수 없으면 Aside의 상태만 알린다."""
        if self.job_id:
            return
        px, report = look_of(self).px, self.app.controller.store.last_report()
        for child in self.rows.winfo_children():
            child.destroy()
        rows = w.check_rows(report)
        if not rows or self.app.aside in w.NOT_READY:
            self.rows.pack_forget()
            self.status.show()
            if self.app.aside == "unknown":
                self.status.say(*w.aside_status("unknown"))
            return
        when = f"{w.check_time(str(report.get('checked_at') or ''))}에 점검했어요."
        if not report.get("ok"):
            self.status.say("alert", "봐 주실 것이 있어요", when, "warn")
        elif any(check.tone == "warn" for check in rows):
            self.status.say("alert", "조사할 수 있지만 봐 주실 것이 있어요", when, "warn")
        else:
            self.status.say("check", "잘 준비돼 있어요", when, "ok")
        for check in rows:
            note = Note(self.rows, {"ok": "check", "warn": "alert"}.get(check.tone, "close"), check.title, "\n".join(check.steps), check.tone, size=22)
            note.pack(fill="x", pady=(px(12), 0))
            if check.code:
                Passage(note.side, check.code, "small", HINT).pack(fill="x", pady=(px(3), 0))
        self.rows.pack(fill="x", pady=(px(6), 0), after=self.status)

    show_aside = show_check

    def check(self, with_model: bool) -> None:
        self.leaving()
        self.job_id = self.app.controller.submit_check(with_exec=with_model).id
        for each in (self.check_button, self.model_button):
            each.state(["disabled"])
        self.rows.pack_forget()
        self._poll(with_model)

    def _poll(self, with_model: bool) -> None:
        if not self.winfo_exists():
            return
        view = self.app.controller.job(self.job_id)
        if view and view["state"] not in FINISHED:
            if view["state"] == "queued":
                self.status.say("clock", "앞 조사가 끝나면 점검해요", "", "blue")
            else:
                self.status.say("clock", "점검하고 있어요", "1~2분쯤 걸려요." if with_model else "30초쯤 걸려요.", "blue")
            self.app.later(POLL_MS, lambda: self._poll(with_model))
            return
        self.job_id = ""
        for each in (self.check_button, self.model_button):
            each.state(["!disabled"])
        self.show_check()
        if view and view["error"]:
            problem = w.problem_of(view["error"])
            told = f"{problem.title}." if problem.key else str(view["error"])
            self.status.say("close", "점검을 끝까지 하지 못했어요", " ".join((told, *problem.steps)), "bad")

    # 찾는 방법

    def _search_card(self, now: dict) -> None:
        px, box = look_of(self).px, self._card("찾는 방법")
        self._line(box, "얼마나 꼼꼼히 찾을까요?")
        self.effort = tk.StringVar(self, now["effort"])
        self.chosen = now["effort"]  # 저장돼 있는 것
        names = dict(w.EFFORT_LABELS)
        if now["effort"] and now["effort"] not in names:
            names[now["effort"]] = now["effort"]  # 설정 파일에 직접 적은 값
        self.efforts = Segments(box, self.effort, names.items(), self._save_effort)
        self.efforts.pack(fill="x", pady=(px(10), 0))
        self.effort_words = text(box, "", "small", HINT, wrap=True)
        self.effort_words.pack(fill="x", pady=(px(8), 0))
        self._show_effort()
        self.again = tk.BooleanVar(self, now["confirmation"])
        self._line(box, "한 조사에서만 찾은 것은 한 번 더 찾기", "더 많이 확인할 수 있지만 시간과 사용료가 더 들어요.",
                   lambda row: switch(row, self.again, lambda: self._flip("confirmation", self.again)))
        self.korea = tk.BooleanVar(self, now["korean_place_as_korea"])
        self._line(box, "한글 장소는 한국으로 보기", "장소가 한글로 적혀 있고 나라 이름이 없을 때 한국으로 봐요.",
                   lambda row: switch(row, self.korea, lambda: self._flip("korean_place_as_korea", self.korea)))
        self.minutes = now["research_timeout"] / 60
        self.longest = max(1, int(self.app.controller.store.options().run_deadline // 60))  # 한 편에 쓰는 시간은 모두 합쳐 이만큼까지다.

        def field(row: tk.Misc) -> tk.Misc:
            holder = frame(row)
            self.time = Field(holder, "")
            self.time.box.configure(width=5, justify="right")
            self.time.pack(side="left")
            text(holder, "분", "body", SUB).pack(side="left", padx=(px(8), 0))
            return holder

        # 틀리게 적으면 설명 대신 까닭을 보인다. 누르는 사이에 줄이 새로 생기면 아래 단추가 밀려 눌리지 않는다.
        self.time_words = self._line(box, "제한 시간", TIME_WORDS, field).winfo_children()[-1]
        self.time.set(f"{self.minutes:g}")
        self._commits(self.time, self._save_time)

    def _show_effort(self) -> None:
        self.effort_words.configure(text=w.EFFORT_WORDS.get(self.effort.get(), "" if self.effort.get() else "하나를 골라 주세요."))

    def _save_effort(self) -> None:
        if self.save({"effort": self.effort.get()}):
            self.chosen = self.effort.get()
        else:
            self.effort.set(self.chosen)  # 보이는 것과 저장된 것이 늘 같게 한다.
        self._show_effort()

    def _flip(self, key: str, wanted: tk.BooleanVar) -> None:
        if not self.save({key: wanted.get()}):
            wanted.set(not wanted.get())

    def _commits(self, field: Field, save: Callable[[], Any]) -> None:
        """글자 칸은 벗어나거나 Enter를 누를 때 저장한다."""
        for sequence in ("<FocusOut>", "<Return>"):
            field.box.bind(sequence, lambda _event: save(), add="+")

    def _save_time(self) -> None:
        """분으로 받아 초로 저장한다."""
        try:
            typed = self.time.get().strip() or "20"
            minutes = self.minutes if typed == f"{self.minutes:g}" else float(typed)  # 만지지 않은 값은 그대로 둔다.
            if not 1 <= minutes <= self.longest and minutes != self.minutes:
                raise ValueError
        except ValueError:
            self.time.shell.state(["invalid"])
            self.time_words.configure(text=f"1부터 {self.longest}까지의 숫자로 적어 주세요.", foreground=BAD)
            return
        self.time.shell.state(["!invalid"])
        self.time_words.configure(text=TIME_WORDS, foreground=HINT)
        self.time.set(f"{minutes:g}")
        if minutes != self.minutes and self.save({"research_timeout": minutes * 60}):
            self.minutes = minutes

    # AI 모델

    def _model_card(self, now: dict) -> None:
        box = self._card("AI 모델")
        self.main_model = ModelPick(self, box, "주로 쓸 모델", "", now["model"], MODELS, "model")
        self.other_model = ModelPick(self, box, "못 쓸 때 대신 쓸 모델", "한도, 잔액, 연결 문제로 못 쓸 때만 이 모델로 바꿔요.",
                                     now["fallback_model"], ((NONE, "쓰지 않기"), *MODELS), "fallback_model")

    def _save_models(self) -> None:
        self.main_model.commit()
        self.other_model.commit()

    # 이 PC

    def _place_card(self, now: dict) -> None:
        px, box = look_of(self).px, self._card("이 PC")
        self._line(box, "Aside 위치", "비워 두면 기본 위치에서 찾아요.")
        row = frame(box)
        row.pack(fill="x", pady=(px(10), 0))
        button(row, "찾아보기", self.browse).pack(side="right", fill="y", padx=(px(8), 0))
        self.place = Field(row, "", now["default_executable"])
        self.place.pack(side="left", fill="x", expand=True)
        self.place.set(now["executable"])
        self.placed = now["executable"]
        self._commits(self.place, self._save_place)
        data = self.app.controller.store.data_dir
        folder = self._line(box, "설정과 결과를 두는 곳", "", lambda row: button(row, "폴더 열기", lambda: self.app.open_path(data), icon="folder"))
        one_line(folder, str(data), "small", HINT).pack(fill="x", pady=(px(3), 0))
        self._line(box, "전에 쓰던 기록", "예전 pubfinder 폴더에서 지난 결과를 복사해 와요. 이미 정한 설정은 바꾸지 않아요.",
                   lambda row: button(row, "가져오기", self.app.choose_old))
        self._line(box, "버전", f"pubfinder {self.app.controller.state()['version']}",
                   lambda row: button(row, "새 버전 보기", lambda: webbrowser.open(RELEASES), icon="open"))

    def browse(self) -> None:
        """Aside CLI를 설치한 곳을 고른다. 이름이 같은 브라우저를 고르기 쉬워 그것은 저장하지 않는다."""
        usual = Path(self.app.controller.state()["settings"]["default_executable"])
        name = filedialog.askopenfilename(parent=self, title="Aside CLI(aside.exe) 고르기", initialdir=next(filter(Path.is_dir, usual.parents), None),
                                          filetypes=[("Aside CLI", "*.exe"), ("모든 파일", "*.*")])
        if name and Path(name).parent.name.casefold() == "application":
            self.place.error("이건 Aside 브라우저예요. Aside\\CLI\\current 폴더의 aside.exe를 골라 주세요.")
        elif name:
            self.place.set(str(Path(name)))
            self._save_place()

    def _save_place(self) -> None:
        place = self.place.get().strip().strip('"')
        if place == self.placed:
            self.place.error("")
        elif self.save({"executable": place}, self.place):
            self.placed = place
            self.app.refresh_aside()


class ModelPick:
    """모델 하나를 고르는 자리. '직접 적기'를 고르면 이름을 적는 칸이 나온다."""

    def __init__(self, owner: Settings, box: tk.Misc, title: str, words: str, now: str, options: tuple[tuple[str, str], ...], key: str) -> None:
        px = look_of(box).px
        self.owner, self.key, self.now = owner, key, now
        self.names = {value for value, _ in options}
        owner._line(box, title, words)
        self.choice = tk.StringVar(owner, self._choice_of(now))
        self.options = Segments(box, self.choice, options, self._picked)
        self.options.pack(fill="x", pady=(px(10), 0))
        self.words = text(box, "", "small", HINT, wrap=True)
        self.words.pack(fill="x", pady=(px(8), 0))
        self.own = Field(box, "", "예: openai/gpt-5.5", help_text="Aside에 나온 이름 그대로 적어 주세요.")
        self.own.set(now if self.choice.get() == OWN else "")
        owner._commits(self.own, self.commit)
        self._show()

    def _choice_of(self, name: str) -> str:
        """이 모델이면 골라져 있을 단추."""
        return name if name in self.names else OWN if name else NONE

    def _show(self) -> None:
        px = look_of(self.words).px
        words = w.MODEL_NAMES.get(self.choice.get(), "")
        self.words.configure(text=words)
        if self.choice.get() == OWN:
            self.words.pack_forget()
            self.own.pack(fill="x", pady=(px(8), 0), after=self.options)
        else:
            self.own.pack_forget()
            if words:
                self.words.pack(fill="x", pady=(px(8), 0), after=self.options)
            else:
                self.words.pack_forget()

    def _picked(self) -> None:
        self._show()
        if self.choice.get() == OWN:
            self.own.box.focus_set()  # 이름을 적은 뒤에 저장한다.
        else:
            self._save("" if self.choice.get() == NONE else self.choice.get())

    def commit(self) -> None:
        if self.choice.get() != OWN:
            return
        name = self.own.get().strip()
        if not name:
            if self.owner.focus_get() is not self.own.box:
                self.own.error("모델 이름을 적어 주세요." + " 그때까지는 앞에서 고른 모델을 써요." * bool(self.now))
            return
        self._save(name)

    def _save(self, name: str) -> None:
        own = self.choice.get() == OWN
        if name == self.now:
            return
        if self.owner.save({self.key: name}, self.own if own else None):
            self.now = name
        elif not own:
            self.choice.set(self._choice_of(self.now))  # 보이는 것과 저장된 것이 늘 같게 한다.
            self._show()
