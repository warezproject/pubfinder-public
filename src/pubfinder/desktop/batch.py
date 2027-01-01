"""여러 편 조사 화면: 파일 고르기 → 읽은 목록 확인 → 조사 중 → 끝. 줄을 누르면 그 논문의 결과가 열린다."""

from __future__ import annotations

import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, ttk
from typing import Any, Callable, NamedTuple

from ..runner import LEFT_RUNNING
from . import words as w
from .aside_note import AsideNote
from .entry import FINISHED, POLL_MS
from .jobs import LEFT
from .kit import (
    Deck,
    Note,
    Rows,
    Segments,
    Swap,
    button,
    card,
    frame,
    keep_focus,
    look_of,
    settled,
    shorten,
    text,
)
from .look import BODY, HINT, INK, SOFT, SUB, TONES, WARN, WHITE
from .result import Result
from .storage import MAX_BATCH_ROWS, batch_csv, parse_batch_csv, read_csv_file

CSV_TYPES = [("CSV 파일", "*.csv")]
SAMPLE = (("논문 제목", "학술대회", "저자", "연도"), ("첫 번째 논문 제목", "학술대회 이름 2026", "저자1; 저자2", "2026"),
          ("두 번째 논문 제목", "다른 학술대회 2026", "저자3", "2026"))
MAX_SHOWN = 4  # 뺀 줄의 까닭을 몇 개까지 보일까


class Paper(NamedTuple):
    """목록의 한 줄."""

    key: str
    number: str
    title: str
    place: str
    state: str = ""
    tone: str = ""
    date: str = ""
    look: int = 0  # 확인된 논문에 남은, 직접 볼 항목의 수


def state_and_date(rows: Rows, x1: int, middle: int, line: Any, wide: bool) -> int:
    """줄의 오른쪽 끝에 상태와 발표일을 그리고, 글을 쓸 수 있는 오른쪽 끝을 돌려준다. 날짜는 줄마다 같은 자리에 놓는다."""
    px, more = rows.look.px, w.look_text(line.look)
    used = rows.chip(x1, middle - px(11) if more else middle, line.state, line.tone) if line.state else 0
    if more:
        used = max(used, rows.words(x1 - px(2), middle + px(13), more, "small", WARN, px(120), "e") + px(2))
    used += px(14) if used else 0
    if not line.date or not wide:
        return x1 - used
    x1 -= max(used, px(116))
    return x1 - rows.words(x1, middle, f"{w.day_text(line.date)} 발표", "small", SUB, px(150), "e") - px(14)


def paint(rows: Rows, paper: Paper, x0: int, y0: int, x1: int, y1: int) -> None:
    """오른쪽 카드가 있어 자리가 좁다. 발표일은 제목 아래 줄의 맨 앞에 적어 제목을 덜 줄인다."""
    px, middle = rows.look.px, (y0 + y1) // 2
    wide = x1 - x0 > px(640)
    x1 = state_and_date(rows, x1, middle, paper, wide)
    rows.words(x0, middle - px(11), paper.number, "small", HINT, px(28))
    x0 += px(32)
    rows.words(x0, middle - px(11), paper.title, "strong", INK, x1 - x0)
    if paper.date and not wide:
        x0 += rows.words(x0, middle + px(12), f"{w.day_text(paper.date)} 발표", "smallb", SUB, x1 - x0) + px(8)
    rows.words(x0, middle + px(12), paper.place, "small", HINT, x1 - x0)


class Batch(Swap):
    """탐색의 '여러 편 조사'."""

    def __init__(self, parent: tk.Misc, app: Any) -> None:
        super().__init__(parent)
        self.app = app
        self.pick = Pick(self, app)
        self.board: Board | None = None
        self.result: Result | None = None

    def shown(self) -> None:
        if self.view is None:
            self.show(self.pick)
        self.pick.show_left()

    def choose(self) -> None:
        name = filedialog.askopenfilename(parent=self, title="논문 목록 고르기", filetypes=[*CSV_TYPES, ("모든 파일", "*.*")])
        if name:
            self.load(Path(name))

    def load(self, path: Path) -> None:
        """파일을 읽어 조사할 논문을 먼저 보인다. 조사할 줄이 없으면 까닭을 알린다."""
        try:
            words, converted = read_csv_file(path)
        except OSError as exc:
            self.pick.tell("파일을 열지 못했어요", [w.open_problem(exc)])
            self.show(self.pick)
            return
        rows, errors = parse_batch_csv(words)
        problems = [w.file_problem(error) for error in errors]
        if not rows:
            self.pick.tell("조사할 논문을 찾지 못했어요", [f"{one.line}번째 줄: {one.words}" if one.line > 1 else one.words for one in problems]
                           or ["칸 이름 아래에 논문이 없어요. 한 줄에 한 편씩 적어 주세요."])
            self.show(self.pick)
            return
        self.open_board(Board(self, self.app, path.name, words, rows, problems, converted))

    def open_board(self, board: Board) -> None:
        before, self.board = self.board, board
        self.show(self.board)
        if before is not None:
            before.destroy()

    def again(self) -> None:
        """다른 파일을 고르러 간다."""
        self.pick.tell("", [])
        self.show(self.pick)

    def open(self, key: str) -> None:
        """끝난 논문의 결과를 연다."""
        if self.board is None or not (run_id := self.board.run_of(key)):
            return
        self.result = self.result or Result(self, self.app, ("back", "목록으로", self.back), self._near, self._move)
        self.result.show_run(run_id)
        self.show(self.result)

    def back(self) -> None:
        if self.board is not None:
            self.show(self.board)
            self.board.focus_set()
            self.app.show_work()

    watch = back

    @property
    def watching(self) -> bool:
        """진행이 보이는 모습인가. 끝난 논문의 결과를 열어 보는 동안에는 거짓이다."""
        return self.view is self.board

    def _near(self, step: int) -> str:
        """지금 보는 결과의 앞이나 뒤에 있는 결과."""
        assert self.board is not None and self.result is not None
        done = [run_id for paper in self.board.list.rows if (run_id := self.board.run_of(paper.key))]
        at = done.index(self.result.run_id) + step if self.result.run_id in done else -1
        return done[at] if 0 <= at < len(done) else ""

    def _move(self, run_id: str) -> None:
        assert self.board is not None
        self.board.list.select(next(str(item["index"]) for item in self.board.items if item.get("run_id") == run_id))


class Pick(Deck):
    """파일을 고르기 전. 어떤 표가 필요한지 보인다."""

    def __init__(self, parent: Batch, app: Any) -> None:
        super().__init__(parent, big=True)
        self.app, self.batch, px = app, parent, look_of(self).px
        self.say("논문 목록을 골라 주세요", f"한 번에 {MAX_BATCH_ROWS}편까지, 한 편씩 차례로 찾아요.")
        body = self.scrolled()
        self.problem = card(body, (22, 18), TONES["warn"][1], 14)
        self.rest = card(body, (26, 22))  # 앞 조사에서 결과가 나오지 않은 논문. 있을 때만 보인다.
        self.rest_note = Note(self.rest, "clock", "")
        self.rest_note.pack(fill="x")
        line = frame(self.rest_note.side)
        line.pack(anchor="w", pady=(px(12), 0))
        button(line, "목록 보기", self.open_rest).pack(side="left")
        button(line, "지우기", self.clear_rest, "Text").pack(side="left", padx=(px(6), 0))
        self.sheet = card(body, (26, 24))
        self.sheet.pack(fill="x")
        text(self.sheet, "엑셀에 이렇게 적어 주세요", "big").pack(anchor="w")
        table = card(self.sheet, (4, 4), SOFT, 12)
        table.pack(fill="x", pady=(px(14), px(18)))
        for column, weight in enumerate((5, 5, 3)):  # 연도는 글자만큼만 차지하고, 나머지가 남은 폭을 나눈다.
            table.columnconfigure(column, weight=weight, uniform="sheet")
        for row, cells in enumerate(SAMPLE):
            for column, cell in enumerate(cells):
                label = text(table, cell, "small" if row else "smallb", SUB if row else BODY, wrap=column < 3)
                label.grid(row=row, column=column, sticky="new", padx=px(10), pady=px(8))
        for icon, line in (("save", "저장할 때 파일 형식을 'CSV UTF-8'로 골라 주세요."), ("list", "저자가 여러 명이면 세미콜론(;)으로 나눠 주세요."),
                           ("ban", w.VENUE_ONLY)):
            row_ = frame(self.sheet)
            row_.pack(fill="x", pady=(px(10), 0))
            tk.Label(row_, image=look_of(self).icon(icon, SUB, 18), background=WHITE, borderwidth=0).pack(side="left", anchor="n", padx=(0, px(10)))
            text(row_, line, "body", BODY, wrap=True).pack(side="left", fill="x", expand=True)
        Note(self.card, "file", "목록부터 보여 드려요", "파일을 골라도 바로 조사하지 않아요.\n표는 예시 파일을 받아 고치면 쉬워요.").pack(fill="x", pady=(0, px(22)))
        self.main = button(self.foot, "파일 고르기", parent.choose, "Main")
        self.main.pack(fill="x")
        button(self.foot, "예시 파일 받기", self.save_sample).pack(fill="x", pady=(px(8), 0))
        self.leave = button(self.foot, "앞 목록으로 돌아가기", parent.back, "Text")

    def tell(self, title: str, lines: list[str]) -> None:
        """고른 파일의 문제를 알린다. 앞에 보던 목록이 있으면 돌아갈 단추도 보인다."""
        self.show_left()
        if self.batch.board is not None:
            self.leave.pack(pady=(look_of(self).px(8), 0))
        for child in self.problem.winfo_children():
            child.destroy()
        px = look_of(self).px
        if not title:
            self.problem.pack_forget()
            return
        text(self.problem, title, "strong", wrap=True).pack(fill="x")
        for line in [*lines[:MAX_SHOWN], *([f"그 밖에 {len(lines) - MAX_SHOWN}줄이 더 있어요."] if len(lines) > MAX_SHOWN else [])]:
            text(self.problem, line, "small", BODY, wrap=True).pack(fill="x", pady=(px(6), 0))
        self.problem.pack(fill="x", pady=(0, px(16)), before=self.rest if self.rest.winfo_manager() else self.sheet)

    def show_left(self) -> list[dict]:
        """지난번에 결과가 나오지 않은 논문이 있으면 이어서 할 수 있게 먼저 보인다."""
        papers = self.app.controller.store.leftover()
        if not papers:
            self.rest.pack_forget()
            return papers
        more = f" 외 {len(papers) - 1}편" if len(papers) > 1 else ""
        self.rest_note.set("clock", f"지난번에 남은 논문이 {len(papers)}편 있어요", shorten(papers[0]["title"], 60, len) + more)
        self.rest.pack(fill="x", pady=(0, look_of(self).px(16)), before=self.sheet)
        return papers

    def open_rest(self) -> None:
        """지금 남아 있는 논문으로 목록을 연다. 카드가 보이는 사이에 한 편 조사로 모두 찾았으면 카드만 사라진다."""
        papers = self.show_left()
        if not papers:
            keep_focus(self)
            return
        many = f" {len(papers)}편 가운데 앞의 {MAX_BATCH_ROWS}편" if len(papers) > MAX_BATCH_ROWS else ""
        papers = papers[:MAX_BATCH_ROWS]
        self.batch.open_board(Board(self.batch, self.app, f"지난번에 남은 논문{many}", batch_csv(papers), papers, [], False, rest=True))

    def clear_rest(self) -> None:
        """남은 목록만 지운다. 묻지 않는 대신 되돌릴 수 있다."""
        store = self.app.controller.store
        papers = store.leftover()
        cleared = store.change_leftover(drop=papers)
        self.show_left()
        keep_focus(self)
        if cleared:
            self.app.toast.show("목록을 지웠어요", "되돌리기", lambda: (store.change_leftover(add=papers), self.show_left()), 8)
        else:
            self.app.toast.show("목록을 지우지 못했어요. 잠시 뒤에 다시 해 주세요.")

    def save_sample(self) -> None:
        name = filedialog.asksaveasfilename(parent=self, title="예시 파일 받기", initialfile="pubfinder-sample.csv",
                                            defaultextension=".csv", filetypes=CSV_TYPES)
        if name:
            self.app.write(lambda: self.app.controller.save_sample_csv(name), "예시 파일을 저장했어요", Path(name))


class Board(Deck):
    """고른 목록. 시작하기 전, 조사하는 동안, 끝난 뒤에 오른쪽 카드만 바뀐다."""

    def __init__(self, parent: Batch, app: Any, name: str, words: str, papers: list[dict], problems: list[w.Dropped], converted: bool,
                 *, rest: bool = False) -> None:
        super().__init__(parent)
        self.rest, self.opened = rest, time.time()  # 지난번에 남은 논문인지와, 목록을 연 때
        self.app, self.batch, self.name, self.csv, self.problems, self.converted = app, parent, name, words, problems, converted
        self.items: list[dict] = [{**paper, "index": index, "state": ""} for index, paper in enumerate(papers)]
        self.job: dict = {}
        self.started = 0.0
        self.running = ""
        self.stopping = False
        self.said, self.blocked = ("", ""), False  # 시작하기 전이나 끝난 뒤의 머리말과, 지금은 시작할 수 없다는 말로 덮었는지
        self.before: list[dict] = []  # 이어서 조사하기 전에 끝내지 못한 조사의 요약. 시간과 사용료를 합칠 때 넣는다.
        self.kind = tk.StringVar(self, "all")  # 끝난 뒤에 걸러 보는 것
        self.kinds: Segments | None = None
        self.list = Rows(self.left, paint, 68, opened=parent.open, tap=True)
        self.listed(self.list)
        self.show_rows()
        self.show_ready()

    def focus_set(self) -> None:
        self.list.focus_set()

    # 목록

    def show_rows(self) -> None:
        papers, kind = [], self.kind.get()
        for item in self.items:
            if kind not in {"all", self._kind_of(item)}:
                continue
            summary = item.get("summary") or {}
            tone = summary.get("tone") or {"running": "blue", "failed": "bad"}.get(item["state"], "muted")
            state = w.item_text(item) if item["state"] else ""
            year = str(item.get("year") or "")
            place = item["venue"] if year in item["venue"] else f"{item['venue']} · {year}"
            papers.append(Paper(str(item["index"]), str(item["index"] + 1), item["title"], f"{place} · {', '.join(item['authors'])}", state,
                                tone, summary.get("presentation_date", ""), summary.get("look", 0) if tone == "ok" else 0))
        if papers != self.list.rows:
            self.list.set(papers)

    def find(self) -> None:
        """걸러 보면 맨 위부터 보인다."""
        self.show_rows()
        self.list.yview("moveto", 0)

    @staticmethod
    def _kind_of(item: dict) -> str:
        """끝난 논문이 드는 거르기 단추."""
        return "bad" if item["state"] in LEFT else w.filter_of((item.get("summary") or {}).get("state", ""))

    def _show_kinds(self, shown: bool) -> dict[str, int]:
        """끝난 뒤에 상태마다 몇 편인지 보이고, 누르면 그것만 보이는 단추. 한 가지뿐이면 두지 않는다."""
        if self.kinds is not None:
            self.kinds.destroy()
            self.kinds = None
        self.kind.set("all")
        every = [self._kind_of(item) for item in self.items]
        counts = {"all": len(every), **{key: every.count(key) for key, _ in w.FILTERS[1:] if key in every}}
        if shown and len(counts) > 2:
            self.kinds = Segments(self.head, self.kind, [(key, f"{name} {counts[key]}") for key, name in w.FILTERS if key in counts],
                                  self.find, "Chip")
            self.kinds.pack(fill="x", pady=(look_of(self).px(18), 0))
        self.show_rows()
        return counts

    def run_of(self, key: str) -> str:
        return next((item.get("run_id") or "" for item in self.items if str(item["index"]) == key), "")

    # 오른쪽 카드

    def _space(self, height: int = 22) -> None:
        frame(self.card, height=look_of(self).px(height)).pack(fill="x")

    def _announce(self, title: str, words: str) -> None:
        self.said, self.blocked = (title, words), False
        self.say(title, words)

    def show_ready(self) -> None:
        count, px = len(self.items), look_of(self).px
        self._announce(f"{count}편을 조사할까요?", f"{self.name} · 학술지 논문은 찾지 못해요")
        self.empty_card()
        self.usage = Note(self.card, "clock", *w.usage_text(self.app.usage, count))
        self.usage.pack(fill="x")
        self.aside = AsideNote(self.card, self.app)
        self.aside.pack(fill="x", pady=(px(18), 0))
        if self.problems:
            shown = [f"{one.line}번째 줄: {one.words}" for one in self.problems[:MAX_SHOWN]]
            more = sum(one.over or 1 for one in self.problems[MAX_SHOWN:])
            Note(self.card, "alert", f"{sum(one.over or 1 for one in self.problems)}줄은 뺐어요", "\n".join(shown + ([f"그 밖에 {more}줄"] if more else [])),
                 "warn").pack(fill="x", pady=(px(18), 0))
        if self.converted:
            Note(self.card, "alert", "한글이 제대로 보이나요?", "깨져 보이면 엑셀에서 'CSV UTF-8' 형식으로 다시 저장해 골라 주세요.", "warn").pack(
                fill="x", pady=(px(18), 0))
        self._space()
        self.main = button(self.foot, f"{count}편 조사 시작", self.start, "Main")
        self.main.pack(fill="x")
        words, command = ("다른 목록 조사하기", self.batch.again) if self.rest else ("다른 파일 고르기", self.batch.choose)
        button(self.foot, words, command).pack(fill="x", pady=(px(8), 0))  # 남은 논문은 첫 화면으로 돌아가야 지울 수 있다.

    def show_usage(self, usage: dict | None) -> None:
        if not self.job:
            self.usage.set("clock", *w.usage_text(usage, len(self.items)))

    def show_aside(self) -> None:
        if self.aside.winfo_exists():
            self.aside.show()
        if self.blocked and self.app.aside not in w.NOT_READY:
            self._announce(*self.said)  # '켠 뒤에 다시 눌러 주세요'는 켜면 지운다.

    def _show_running(self) -> None:
        px = look_of(self).px
        self.empty_card()
        self.time = text(self.card, "0초", "title")
        self.time.pack(anchor="w")
        self.guess = text(self.card, "", "small", SUB, wrap=True)
        self.guess.pack(fill="x", pady=(px(4), px(14)))
        self.meter = ttk.Progressbar(self.card, style=look_of(self).meter(WHITE), maximum=len(self.items))
        self.meter.pack(fill="x")
        self._space(20)
        Note(self.card, "ban", *w.ASIDE_BUSY, tone="warn").pack(fill="x")
        Note(self.card, "bell", *w.KEEP_DONE).pack(fill="x", pady=(px(18), 0))
        self._space()
        self.main = button(self.foot, "멈추기", settled(self.stop))
        self.main.pack(fill="x")

    # 조사

    def start(self) -> None:
        if view := self._begin(lambda: self.app.controller.submit_batch(self.csv, self.opened)[0].view()):
            self._follow(view)

    def again(self) -> None:
        """끝내지 못한 논문만 같은 목록에서 이어서 조사한다."""
        job_id, before = self.job["id"], [item["summary"] for item in self.items if item["state"] in LEFT and item.get("summary")]
        if view := self._begin(lambda: self.app.controller.job(job_id) if self.app.controller.retry(job_id) else {}):
            self.before += before
            self._follow(view)
        elif view == {}:
            self.say("이어서 조사할 수 없어요", "논문 목록 파일을 다시 골라 주세요.")

    def _begin(self, submit: Callable[[], dict | None]) -> dict | None:
        """시작할 수 없으면 까닭을 제목 자리에 알리고 None을 돌려준다."""
        if words := self.app.not_ready():
            self.say("아직 시작할 수 없어요", words)
            self.blocked = True
            return None
        try:
            return submit()
        except (ValueError, OSError) as exc:
            problem = w.problem_of(str(exc))
            self.say(problem.title, " ".join(problem.steps))
            return None

    def _follow(self, view: dict) -> None:
        self.job, self.stopping, self.running, self.blocked = view, False, "", False
        self.started = time.monotonic()
        self._show_kinds(False)
        self._show_running()
        keep_focus(self)
        self.poll()

    def poll(self) -> None:
        if not self.winfo_exists():
            return
        view = self.app.controller.job(self.job["id"])
        if view is None:
            self.show_ready()
            return
        self.job, self.items = view, view["items"]
        self.show_rows()
        if view["state"] in FINISHED:
            self.finish()
            return
        if view["state"] == "queued":
            self.started = time.monotonic()  # 앞 작업을 기다린 시간은 세지 않는다.
        seconds = time.monotonic() - self.started
        now = next((item for item in self.items if item["state"] == "running"), None)
        done, total = sum(item["state"] in {"done", "failed"} for item in self.items), view["total"]
        if self.stopping:
            self.say(*w.STOPPING)
        elif now is None:
            self.say("앞 조사가 끝나면 시작해요" if view["state"] == "queued" else "곧 시작해요")
        else:
            self.say(f"{now['index'] + 1}번째 논문을 찾고 있어요", f"{w.stage_of(now.get('stage') or '')[1]}.")
        self.time.configure(text=w.elapsed_text(seconds))
        self.meter.configure(value=done)
        left = f" 앞으로 {w.span_text(*(value * (total - done) for value in self.app.usage['seconds']))}쯤 걸려요." \
            if (self.app.usage or {}).get("count") and done < total else ""
        self.guess.configure(text=f"{total}편 가운데 {done}편을 마쳤어요.{left}")
        if now and str(now["index"]) != self.running:
            # 줄이 많아도 지금 조사하는 논문이 보이게 따라간다. 다른 줄을 보고 있으면 그대로 둔다.
            if not self.running or self.list.seen(self.running):
                self.list.reveal(str(now["index"]))
            self.running = str(now["index"])
        if view["state"] != "queued":  # 기다리는 동안에는 지금 도는 조사의 진행을 탐색에 둔다.
            self.app.show_progress("batch", f"{min(done + 1, total)}/{total}편 · {w.elapsed_text(seconds)}")
        self.app.later(POLL_MS, self.poll)

    def stop(self) -> None:
        self.stopping = True
        self.main.state(["disabled"])
        self.main.configure(text="멈추는 중")
        self.app.controller.cancel(self.job["id"])
        self.say(*w.STOPPING)

    def finish(self) -> None:
        view, px = self.job, look_of(self).px
        total, left = view["total"], len(self.app.controller.leftover(view["id"]))
        reason, counts = view["stopped"] or view["error"], self._show_kinds(True)
        summaries = [item.get("summary") or {} for item in self.items]
        self._announce(*w.batch_text(total, total - left, reason, cancelled=view["state"] == "cancelled", look=counts.get("look", 0),
                                     rest=sum(one.get("tone") == "ok" and bool(one.get("look")) for one in summaries)))
        self.empty_card()
        if left:
            self.main = button(self.foot, f"남은 {left}편 이어서 조사", settled(self.again), "Main")
            self.main.pack(fill="x")
        seconds = sum(one.get("elapsed_seconds") or 0 for one in self.before + summaries)
        costs = [one["cost"] for one in self.before + summaries if one.get("cost")]
        if left and w.aside_was_closed(reason):
            self.aside = AsideNote(self.card, self.app, w.ASIDE_BACK, (self.main, f"남은 {left}편 이어서 조사", self.again))
            self.aside.pack(fill="x", pady=(0, px(18)))
        if seconds:
            Note(self.card, "clock", f"{w.long_text(seconds)} 걸렸어요", f"기록된 사용료는 {sum(costs):.2f}달러예요." if costs else "").pack(
                fill="x", pady=(0, px(18)))
        if any(one.get("left_running") for one in summaries):
            # 멈추지 못한 세션은 사용료를 계속 쓸 수 있다. 줄을 열어 보지 않아도 보이게 한다.
            Note(self.card, "alert", "Aside를 한번 봐 주세요", w.say(LEFT_RUNNING), "warn").pack(fill="x", pady=(0, px(18)))
        over = sum(one.over for one in self.problems)
        for many, words in ((sum(not one.over for one in self.problems), "파일에서 {}줄은 빼고 조사했어요."),
                            (over, "파일에 {}편이 더 있어요. 다른 파일로 나눠 조사해 주세요.")):
            if many:
                text(self.card, words.format(many), "small", HINT, wrap=True).pack(fill="x", pady=(0, px(18)))
        done = [item["run_id"] for item in self.items if item.get("run_id")]
        if done:
            export = button(self.foot, "엑셀로 저장", lambda: self.app.export(done, "pubfinder-batch"), "Soft" if left else "Main")
            export.pack(fill="x", pady=(px(8) if left else 0, 0))
            self.main = self.main if left else export
        if left:
            button(self.foot, "남은 논문만 파일로 저장", self.save_leftover, "Text").pack(pady=(px(8), 0))
        button(self.foot, "다른 목록 조사하기", self.batch.again, "Text").pack(pady=(px(4), 0))
        keep_focus(self)
        self.app.job_ended("batch", "여러 편 조사를 멈췄어요" if view["state"] == "cancelled" else "여러 편 조사가 중간에 멈췄어요" if reason else
                           "여러 편 조사가 끝났어요")

    def save_leftover(self) -> None:
        name = filedialog.asksaveasfilename(parent=self, title="남은 논문 저장", initialfile="pubfinder-remaining.csv",
                                            defaultextension=".csv", filetypes=CSV_TYPES)
        if name:
            self.app.write(lambda: self.app.controller.save_leftover(self.job["id"], name), "남은 논문을 저장했어요", Path(name))
