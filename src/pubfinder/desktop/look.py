"""창의 모양: 색, 글꼴, 크기와 ttk 부품의 모양. 화면 코드는 여기 있는 이름만 쓴다.

옅은 회색 쪽 위에 흰 카드를 놓는다. 둥근 판은 `draw.panel`이 만든 그림을 늘려 쓴다. 크기는 모두 96dpi 기준으로 적고 화면 배율을
곱한다(`Look.px`). 창이 빨리 뜨도록 모양은 처음 쓸 때 만들고, 모서리 색이 달라지므로 놓이는 바탕마다 따로 만든다.
"""

from __future__ import annotations

import os
import tkinter as tk
from pathlib import Path
from tkinter import font as tkfont
from tkinter import ttk
from typing import Any, Callable

from . import draw

FONT_FILES = ("Pretendard-Medium.otf", "Pretendard-Bold.otf")
FR_PRIVATE = 0x10

WHITE = "#FFFFFF"  # 카드와 옆 탐색
PAGE = "#F2F4F6"  # 쪽의 바탕
SOFT = "#F2F4F6"  # 카드 안의 옅은 판
GRAY, GRAY_HOVER = "#E8EBEF", "#DBE0E6"  # 카드 안의 보통 단추
SOFT_HOVER = "#E5E8EB"
EDGE = "#818B98"  # 입력 칸의 테두리. 흰 바탕과 회색 바탕 모두에서 3:1이 넘는다.
INK = "#191F28"
BODY = "#333D4B"
SUB = "#4E5968"
HINT = "#616C7A"  # 가장 옅은 글. 흰 바탕과 회색 바탕 모두에서 4.5:1이 넘는다.
BLUE = "#1F6BEB"  # 칠하는 파랑
BLUE_HOVER = "#1858C6"
BLUE_TEXT = "#1A5FD3"  # 글에 쓰는 파랑. 옅은 바탕에서도 4.5:1이 넘는다.
BLUE_SOFT = "#E8F1FE"
PICKED = "#BBD6FB"  # 끌어서 고른 글
OK, OK_SOFT = "#0A7A4B", "#E6F6EE"
WARN, WARN_SOFT = "#A85400", "#FFF3E0"
BAD, BAD_SOFT = "#C92A2A", "#FDECEC"
MUTED, MUTED_SOFT = "#5B6674", "#EEF0F3"
DARK = "#2B3440"  # 알림 띠
TONES = {"ok": (OK, OK_SOFT), "warn": (WARN, WARN_SOFT), "bad": (BAD, BAD_SOFT), "muted": (MUTED, MUTED_SOFT),
         "blue": (BLUE_TEXT, BLUE_SOFT)}

# 이름: (크기, 굵게)
FONTS = {"hero": (28, True), "title": (24, True), "head": (18, True), "big": (16, True), "strong": (15, True), "body": (15, False),
         "small": (13, False), "smallb": (13, True)}

# 단추의 종류: (둥글기, 안쪽 여백, 글꼴, 바탕, 마우스를 올렸을 때, 글 색). 바탕이 빈 글이면 놓인 곳의 색이다.
BUTTONS = {"Main": (12, (24, 13), "big", BLUE, BLUE_HOVER, WHITE), "Soft": (10, (16, 9), "strong", GRAY, GRAY_HOVER, BODY),
           "Text": (8, (10, 6), "body", "", SOFT, SUB), "Small": (8, (8, 4), "smallb", "", SOFT_HOVER, BLUE_TEXT),
           "Icon": (8, (7, 7), "body", "", SOFT, SUB),
           "Danger": (12, (24, 13), "big", BAD, "#A82222", WHITE), "Calm": (12, (24, 13), "big", GRAY, GRAY_HOVER, BODY),
           "Toast": (8, (10, 5), "strong", "", "#3D4857", "#9CC4FF")}
RINGS = {"Main": INK, "Danger": INK, "Toast": "#9CC4FF"}  # 키보드로 왔을 때 두르는 테두리. 나머지는 파랑이다.


def load_fonts() -> bool:
    """함께 넣은 글꼴(Pretendard)을 이 프로그램 안에서만 쓰게 싣는다. 못 실으면 맑은 고딕으로 보인다."""
    if os.name != "nt":
        return False
    import ctypes

    folder = Path(__file__).with_name("fonts")
    return all([ctypes.windll.gdi32.AddFontResourceExW(str(folder / name), FR_PRIVATE, None) for name in FONT_FILES])


def scale_of(widget: tk.Misc) -> float:
    """화면 배율(96dpi = 1.0)."""
    try:
        return max(1.0, float(widget.tk.call("tk", "scaling")) / (96 / 72))
    except (tk.TclError, ValueError):
        return 1.0


class Look:
    """한 창의 글꼴·그림·ttk 모양. 그림은 처음 쓸 때 만들어 잡아 둔다."""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.scale = scale_of(root)
        self.by_key = False  # 마지막으로 쓴 것이 키보드인가. 참일 때만 초점 테두리를 두른다.
        self._images: dict[tuple, tk.PhotoImage] = {}
        load_fonts()
        families = set(tkfont.families(root))
        regular = "Pretendard Medium" if "Pretendard Medium" in families else "Malgun Gothic"
        bold = "Pretendard" if "Pretendard" in families else "Malgun Gothic"
        self.fonts = {name: tkfont.Font(root, family=bold if strong else regular, size=-self.px(size),
                                        weight="bold" if strong else "normal") for name, (size, strong) in FONTS.items()}
        for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkTooltipFont"):
            tkfont.nametofont(name, root).configure(family=regular, size=-self.px(14))
        self.style = ttk.Style(root)
        if "pubfinder" not in self.style.theme_names():
            self.style.theme_create("pubfinder", parent="default")
        self.style.theme_use("pubfinder")
        self.style.configure(".", background=WHITE, foreground=INK, font=self.fonts["body"], borderwidth=0, focuscolor=BLUE)
        root.configure(background=PAGE)
        self._radios()
        self._switch()

    def px(self, size: float) -> int:
        return round(size * self.scale)

    # 그림 -------------------------------------------------------------------------------------------------------

    def image(self, key: tuple, make: Callable[[], bytes]) -> tk.PhotoImage:
        if key not in self._images:
            self._images[key] = tk.PhotoImage(master=self.root, data=make())
        return self._images[key]

    def icon(self, name: str, color: str = BODY, size: int = 20, weight: float = 1.9) -> tk.PhotoImage:
        return self.image(("icon", name, color, size, weight), lambda: draw.icon(name, self.px(size), color, weight))

    def badge(self, name: str, tone: str, size: int = 22, soft: bool = False) -> tk.PhotoImage:
        strong, pale = TONES[tone]
        fill, ink = (pale, strong) if soft else (strong, WHITE)
        return self.image(("badge", name, fill, ink, size), lambda: draw.badge(name, self.px(size), fill, ink))

    def panel(self, radius: int, fill: str, edge: str, behind: str, width: float = 1.0, middle: int = 48) -> tk.PhotoImage:
        return self.image(("panel", radius, fill, edge, behind, width, middle), lambda: draw.panel(
            self.px(radius), fill, edge, max(1.0, width * self.scale), behind, middle))

    def corners(self, radius: int, fill: str, behind: str) -> tuple[tk.PhotoImage, ...]:
        """캔버스에 둥근 판을 그릴 때 쓰는 네 모서리(왼쪽 위, 오른쪽 위, 왼쪽 아래, 오른쪽 아래)."""
        r = self.px(radius)

        def corner(cx: int, cy: int) -> Callable[[], bytes]:
            return lambda: draw.picture(r, r, [(draw.everywhere, behind, 1.0), (draw.disc(cx, cy, r), fill, 1.0)])

        return tuple(self.image(("corner", radius, fill, behind, index), corner(*at))
                     for index, at in enumerate(((r, r), (0, r), (r, 0), (0, 0))))

    # ttk 모양 ---------------------------------------------------------------------------------------------------

    def element(self, name: str, *images: Any, **options: Any) -> None:
        """그림 부품. 크기는 그림이 아니라 내용을 따르게 한다."""
        for key in ("width", "height"):
            options.setdefault(key, 1)
        options.setdefault("padding", 0)
        if name not in self.style.element_names():
            self.style.element_create(name, "image", *images, **options)

    def slab(self, fill: str, behind: str, radius: int = 14, edge: str = "", width: float = 1.0) -> str:
        """둥근 판 모양의 틀(ttk.Frame). 모양 이름을 돌려준다."""
        style = f"{fill[1:]}{(edge or fill)[1:]}{behind[1:]}{radius}.Slab.TFrame"
        if not self.style.layout(style) or not self.style.configure(style):
            self.element(f"{style}.slab", self.panel(radius, fill, edge or fill, behind, width, 160), border=self.px(radius), sticky="nsew")
            self.style.layout(style, [(f"{style}.slab", {"sticky": "nsew"})])
            self.style.configure(style, background=fill)
        return style

    def button(self, kind: str, behind: str) -> str:
        """단추의 모양 이름. 놓이는 바탕마다 모서리 색이 달라 따로 만든다."""
        style = f"{kind}{behind[1:]}.TButton"
        if not self.style.configure(style):
            radius, pad, font, fill, hover, ink = BUTTONS[kind]
            if kind == "Soft" and behind != WHITE:
                fill, hover = WHITE, SOFT_HOVER  # 회색 쪽에 바로 놓는 보통 단추
            if not fill:
                fill, hover = behind, SOFT_HOVER if hover == behind else hover
            self._button(style, radius, pad, font, (fill, fill), hover, ink, RINGS.get(kind, BLUE), behind=behind)
        return style

    def _button(self, style: str, radius: int, pad: tuple[int, int], font: str, normal: tuple[str, str], hover: str, ink: str,
                ring: str, *, behind: str = WHITE, chosen: tuple[str, str, str] | None = None, anchor: str = "center") -> None:
        """단추 하나의 모양. 키보드로 왔을 때만(`user1`) 테두리를 두른다."""
        fill, edge = normal
        off = SOFT_HOVER if fill != behind else behind
        states = [("disabled", self.panel(radius, off, off, behind))]
        if chosen:
            states += [(("selected", "user1"), self.panel(radius, chosen[0], ring, behind, 2.0)),
                       ("selected", self.panel(radius, chosen[0], chosen[1], behind, 1.5))]
        states += [("user1", self.panel(radius, fill, ring, behind, 2.0)), ("pressed", self.panel(radius, hover, hover, behind)),
                   ("active", self.panel(radius, hover, hover if edge == fill else edge, behind))]
        self.element(f"{style}.slab", self.panel(radius, fill, edge, behind), *states, border=self.px(radius), sticky="nsew")
        self.style.layout(style, [(f"{style}.slab", {"sticky": "nsew", "children": [
            ("Button.padding", {"sticky": "nsew", "children": [("Button.label", {"sticky": "nsew" if anchor == "center" else "w"})]})]})])
        self.style.configure(style, background=behind, foreground=ink, font=self.fonts[font], anchor=anchor,
                             padding=(self.px(pad[0]), self.px(pad[1])))
        self.style.map(style, background=[], foreground=[("disabled", EDGE), *([("selected", chosen[2])] if chosen else [])])

    def _radios(self) -> None:
        self._button("Nav.TRadiobutton", 10, (12, 11), "body", (WHITE, WHITE), SOFT, SUB, BLUE, chosen=(SOFT, SOFT, INK), anchor="w")
        self.style.map("Nav.TRadiobutton", font=[("selected", self.fonts["strong"])])
        self._button("Chip.TRadiobutton", 16, (14, 8), "smallb", (WHITE, WHITE), SOFT_HOVER, SUB, BLUE, behind=PAGE, chosen=(INK, INK, WHITE))
        self._button("Choice.TRadiobutton", 10, (16, 10), "strong", (WHITE, EDGE), SOFT, BODY, BLUE, chosen=(BLUE_SOFT, BLUE, BLUE_TEXT))

    def _switch(self) -> None:
        width, height = self.px(46), self.px(28)

        def shape(on: bool, fill: str, ring: bool = False) -> tk.PhotoImage:
            return self.image(("switch", on, fill, ring), lambda: draw.switch(width, height, on, fill, WHITE, WHITE, INK if ring else None))

        self.element("Switch.knob", shape(False, EDGE), (("selected", "user1"), shape(True, BLUE, True)), ("user1", shape(False, EDGE, True)),
                     ("selected", shape(True, BLUE)), width=width, height=height, sticky="")
        self.style.layout("Switch.TCheckbutton", [("Switch.knob", {"sticky": ""})])
        self.style.configure("Switch.TCheckbutton", background=WHITE)

    def outlined(self, name: str, behind: str, radius: int, chosen: str = WHITE) -> str:
        """테두리가 있는 틀. 입력 칸(`Field`)과 설명이 있는 고르기(`Option`)가 쓴다."""
        style = f"{name}{behind[1:]}.TFrame"
        if not self.style.configure(style):
            def panel(fill: str, color: str, width: float) -> tk.PhotoImage:
                return self.panel(radius, fill, color, behind, width)

            # 고르는 판에는 초점만으로 파란 테두리를 두르지 않는다. 고르지 않은 것이 골라졌거나 권하는 것처럼 보인다.
            states = [("invalid", panel(WHITE, BAD, 1.6)), ("focus", panel(WHITE, BLUE, 2.0))] if name == "Field" else [
                ("user1", panel(chosen, INK, 2.0)), ("selected", panel(chosen, BLUE, 2.0)), ("active", panel(SOFT, EDGE, 1.0))]
            self.element(f"{style}.slab", panel(WHITE, EDGE, 1.0), *states, border=self.px(radius), sticky="nsew")
            self.style.layout(style, [(f"{style}.slab", {"sticky": "nsew"})])
            self.style.configure(style, background=WHITE)
        return style

    def bar(self, behind: str) -> str:
        """가는 스크롤 막대."""
        style = f"{behind[1:]}.Vertical.TScrollbar"
        if not self.style.configure(style):
            thumb, active = self.panel(4, "#C4CAD2", "#C4CAD2", behind), self.panel(4, EDGE, EDGE, behind)
            self.element(f"{style}.thumb", thumb, ("active", active), ("pressed", active), border=self.px(4), width=self.px(8),
                         height=self.px(36), sticky="ns")
            self.style.layout(style, [("Vertical.Scrollbar.trough", {"sticky": "ns", "children": [
                (f"{style}.thumb", {"expand": "1", "sticky": "ns"})]})])
            self.style.configure(style, troughcolor=behind, background=behind, borderwidth=0, width=self.px(8))
        return style

    def meter(self, behind: str) -> str:
        """얼마나 왔는지 보이는 막대."""
        style = f"{behind[1:]}.Horizontal.TProgressbar"
        if not self.style.configure(style):
            track, fill = self.panel(3, SOFT_HOVER, SOFT_HOVER, behind), self.panel(3, BLUE, BLUE, SOFT_HOVER)
            self.element(f"{style}.trough", track, border=self.px(3), height=self.px(6), sticky="ew")
            self.element(f"{style}.pbar", fill, border=self.px(3), height=self.px(6), sticky="ew")
            self.style.layout(style, [(f"{style}.trough", {"sticky": "ew", "children": [
                (f"{style}.pbar", {"side": "left", "sticky": "ew"})]})])
            self.style.configure(style, background=behind)
        return style
