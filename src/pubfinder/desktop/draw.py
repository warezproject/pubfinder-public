"""화면에 쓰는 작은 그림(둥근 네모, 동그라미, 아이콘)을 만든다. 표준 라이브러리만 쓴다.

점마다 도형의 가장자리까지 거리를 재어 가장자리의 진하기를 정한다. 어느 화면 배율에서나 그 배율의 크기로 그려 번지지 않는다.
아이콘은 24×24 판에 선과 원으로 적어 두고(`ICONS`) 쓸 때 그린다.
"""

from __future__ import annotations

import functools
import math
import struct
import zlib
from typing import Callable

Shape = Callable[[float, float], float]  # 점에서 도형 가장자리까지의 거리. 안쪽이면 음수.
Layer = tuple[Shape, str, float]  # (도형, 색, 진하기)


def rgb(color: str) -> tuple[int, int, int]:
    return int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16)


def mix(top: str, bottom: str, amount: float) -> str:
    """`top`을 `amount`만큼 섞은 색."""
    return "#" + "".join(f"{round(a * amount + b * (1 - amount)):02X}" for a, b in zip(rgb(top), rgb(bottom), strict=True))


# 도형 -------------------------------------------------------------------------------------------------------------

def disc(cx: float, cy: float, r: float) -> Shape:
    return lambda x, y: math.hypot(x - cx, y - cy) - r


def box(x0: float, y0: float, x1: float, y1: float, r: float) -> Shape:
    cx, cy, hx, hy = (x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) / 2 - r, (y1 - y0) / 2 - r

    def distance(x: float, y: float) -> float:
        dx, dy = abs(x - cx) - hx, abs(y - cy) - hy
        return math.hypot(max(dx, 0), max(dy, 0)) + min(max(dx, dy), 0) - r
    return distance


def line(x0: float, y0: float, x1: float, y1: float, width: float) -> Shape:
    """끝이 둥근 선."""
    dx, dy = x1 - x0, y1 - y0
    length = dx * dx + dy * dy or 1.0

    def distance(x: float, y: float) -> float:
        along = max(0.0, min(1.0, ((x - x0) * dx + (y - y0) * dy) / length))
        return math.hypot(x - x0 - along * dx, y - y0 - along * dy) - width / 2
    return distance


def outline(shape: Shape, width: float) -> Shape:
    return lambda x, y: abs(shape(x, y)) - width / 2


def arc(cx: float, cy: float, r: float, start: float, sweep: float, width: float) -> Shape:
    """끝이 둥근 호. 각도는 12시에서 시계 방향으로 잰 도(°)."""
    half = math.radians(sweep) / 2
    middle = math.radians(start) + half
    ends = [(cx + r * math.sin(middle + side * half), cy - r * math.cos(middle + side * half)) for side in (-1, 1)]

    def distance(x: float, y: float) -> float:
        angle = math.atan2(x - cx, cy - y) - middle
        angle = (angle + math.pi) % (2 * math.pi) - math.pi
        if abs(angle) <= half:
            return abs(math.hypot(x - cx, y - cy) - r) - width / 2
        return min(math.hypot(x - ex, y - ey) for ex, ey in ends) - width / 2
    return distance


def both(first: Shape, second: Shape) -> Shape:
    return lambda x, y: max(first(x, y), second(x, y))


def everywhere(_x: float, _y: float) -> float:
    return -1e9


# 그림 -------------------------------------------------------------------------------------------------------------

def _pixels(width: int, height: int, layers: list[Layer]) -> list[bytearray]:
    """줄마다 RGBA 점. 가장자리까지의 거리는 한 칸에 1보다 많이 바뀌지 않으므로, 가장자리에서 먼 만큼은 세지 않고 같은 색으로 채운다."""
    colored = [(shape, *rgb(color), alpha) for shape, color, alpha in layers]
    rows = []
    for row in range(height):
        out, y = bytearray(), row + 0.5
        while (column := len(out) // 4) < width:
            red = green = blue = cover = 0.0
            same = float(width - column - 1)
            for shape, r, g, b, alpha in colored:
                away = shape(column + 0.5, y)
                same = min(same, abs(away) - 0.5)
                if away >= 0.5:
                    continue
                part = alpha if away <= -0.5 else alpha * (0.5 - away)
                rest = 1 - part
                red, green, blue, cover = r * part + red * rest, g * part + green * rest, b * part + blue * rest, part + cover * rest
            point = bytes((round(red / cover), round(green / cover), round(blue / cover), round(cover * 255))) if cover else b"\0\0\0\0"
            out += point * (int(max(0.0, same)) + 1)
        rows.append(out)
    return rows


def png(rows: list[bytearray] | list[bytes]) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    head = struct.pack(">IIBBBBB", len(rows[0]) // 4, len(rows), 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head)
            + chunk(b"IDAT", zlib.compress(b"".join(b"\0" + bytes(row) for row in rows), 1)) + chunk(b"IEND", b""))


def picture(width: int, height: int, layers: list[Layer]) -> bytes:
    return png(_pixels(width, height, layers))


@functools.lru_cache(maxsize=None)
def _corner(radius: int, edge_width: float) -> tuple[tuple[tuple[float, float], ...], ...]:
    """왼쪽 위 모서리의 점마다 (판이 덮는 만큼, 테두리 안쪽이 덮는 만큼). 색만 다른 판이 많아 한 번만 센다."""
    size = radius * 4 + 8
    outer = box(0, 0, size, size, radius)
    inner = box(edge_width, edge_width, size - edge_width, size - edge_width, max(0.0, radius - edge_width))
    return tuple(tuple((min(1.0, max(0.0, 0.5 - outer(x + 0.5, y + 0.5))), min(1.0, max(0.0, 0.5 - inner(x + 0.5, y + 0.5))))
                       for x in range(radius + 3)) for y in range(radius + 3))


def panel(radius: int, fill: str, edge: str, edge_width: float, behind: str, middle: int) -> bytes:
    """늘려 쓰는 둥근 판. 왼쪽 위 모서리만 세고 나머지는 뒤집어 채운다. 가운데 조각(`middle`)이 작으면 큰 판을 그릴 때 느리다."""
    corner = radius + 2
    points: dict[tuple[float, float], bytes] = {}
    inside, border, outside = rgb(fill), rgb(edge), rgb(behind)
    rows = []
    for line_ in _corner(radius, edge_width if edge != fill else 0.0):
        for pair in line_:
            if pair not in points:
                whole, core = pair
                points[pair] = bytes([round((o * (1 - whole) + b * whole) * (1 - core) + i * core)
                                      for i, b, o in zip(inside, border, outside, strict=True)] + [255])
        left = [points[pair] for pair in line_[:corner]]
        rows.append(b"".join(left) + points[line_[corner]] * middle + b"".join(reversed(left)))
    return png(rows[:corner] + [rows[corner]] * middle + rows[:corner][::-1])


# 아이콘 ------------------------------------------------------------------------------------------------------------
# 24×24 판 위의 선과 원. ("line", x0, y0, x1, y1), ("ring", cx, cy, r), ("dot", cx, cy, r), ("box", x0, y0, x1, y1, r), ("arc", cx, cy, r, 시작, 각도)

ICONS: dict[str, tuple[tuple, ...]] = {
    "search": (("ring", 10.5, 10.5, 6.5), ("line", 15.4, 15.4, 20, 20)),
    "list": (("dot", 4.8, 6, 1.3), ("line", 9, 6, 20, 6), ("dot", 4.8, 12, 1.3), ("line", 9, 12, 20, 12),
             ("dot", 4.8, 18, 1.3), ("line", 9, 18, 20, 18)),
    "clock": (("ring", 12, 12, 8.6), ("line", 12, 7.2, 12, 12.2), ("line", 12, 12.2, 15.4, 14.2)),
    "sliders": (("line", 4, 8, 7.2, 8), ("ring", 10, 8, 2.6), ("line", 12.8, 8, 20, 8),
                ("line", 4, 16, 11.2, 16), ("ring", 14, 16, 2.6), ("line", 16.8, 16, 20, 16)),
    "check": (("line", 5.5, 12.6, 10, 17), ("line", 10, 17, 18.6, 7.6)),
    "close": (("line", 6.5, 6.5, 17.5, 17.5), ("line", 17.5, 6.5, 6.5, 17.5)),
    "minus": (("line", 6.5, 12, 17.5, 12),),
    "plus": (("line", 5.5, 12, 18.5, 12), ("line", 12, 5.5, 12, 18.5)),
    "alert": (("line", 12, 6, 12, 13), ("dot", 12, 17.4, 1.35)),
    "right": (("line", 9.5, 6, 15.5, 12), ("line", 15.5, 12, 9.5, 18)),
    "left": (("line", 14.5, 6, 8.5, 12), ("line", 8.5, 12, 14.5, 18)),
    "down": (("line", 6, 9.5, 12, 15.5), ("line", 12, 15.5, 18, 9.5)),
    "back": (("line", 4.5, 12, 19.5, 12), ("line", 4.5, 12, 10.6, 5.9), ("line", 4.5, 12, 10.6, 18.1)),
    "open": (("line", 8, 16, 17.4, 6.6), ("line", 9.6, 6.4, 17.6, 6.4), ("line", 17.6, 6.4, 17.6, 14.4)),
    "copy": (("box", 8.6, 8.6, 19.6, 19.6, 2.6), ("line", 5.4, 14.6, 4.9, 14.6), ("line", 4.4, 14, 4.4, 7),
             ("arc", 7, 7, 2.6, 270, 90), ("line", 7, 4.4, 14, 4.4), ("line", 14.6, 4.9, 14.6, 5.4)),
    "folder": (("line", 3.9, 7.4, 3.9, 17.4), ("arc", 5.9, 17.4, 2, 180, 90), ("line", 5.9, 19.4, 18.1, 19.4),
               ("arc", 18.1, 17.4, 2, 90, 90), ("line", 20.1, 17.4, 20.1, 9.6), ("arc", 18.1, 9.6, 2, 0, 90),
               ("line", 18.1, 7.6, 11.8, 7.6), ("line", 11.8, 7.6, 9.6, 5.2), ("line", 9.6, 5.2, 5.9, 5.2),
               ("arc", 5.9, 7.2, 2, 270, 90)),
    "save": (("line", 12, 4.4, 12, 14.6), ("line", 7.6, 10.4, 12, 14.8), ("line", 16.4, 10.4, 12, 14.8),
             ("line", 4.8, 19.4, 19.2, 19.4)),
    "file": (("line", 6, 5.6, 6, 18.4), ("arc", 8, 18.4, 2, 180, 90), ("line", 8, 20.4, 16, 20.4), ("arc", 16, 18.4, 2, 90, 90),
             ("line", 18, 18.4, 18, 8.8), ("line", 18, 8.8, 12.8, 3.6), ("line", 12.8, 3.6, 8, 3.6), ("arc", 8, 5.6, 2, 270, 90),
             ("line", 12.8, 3.9, 12.8, 8.8), ("line", 12.8, 8.8, 17.7, 8.8)),
    "again": (("arc", 12, 12, 7.6, 60, 285), ("line", 18.6, 4.2, 18.6, 8.4), ("line", 18.6, 8.4, 14.4, 8.4)),
    "stop": (("box", 7, 7, 17, 17, 2.2),),
    "bell": (("arc", 12, 10.4, 5.6, 270, 180), ("line", 6.4, 10.4, 6.4, 13.6), ("line", 6.4, 13.6, 4.8, 16.8), ("line", 17.6, 10.4, 17.6, 13.6),
             ("line", 17.6, 13.6, 19.2, 16.8), ("line", 4.8, 16.8, 19.2, 16.8), ("line", 10.4, 20, 13.6, 20)),
    "ban": (("ring", 12, 12, 8.6), ("line", 6.1, 6.1, 17.9, 17.9)),
    "ring": (("ring", 12, 12, 10.6),),
    "dot": (("dot", 12, 12, 9.0),),
}


def icon(name: str, size: int, color: str, weight: float = 1.9, extra: list[Layer] | None = None, inset: float = 0.0) -> bytes:
    """아이콘 하나. `extra`는 뒤에 까는 도형이고, `inset`만큼 안쪽으로 줄여 그린다(둘 다 그림의 점 단위)."""
    scale = (size - 2 * inset) / 24
    width = weight * scale
    layers = list(extra or [])
    shapes: list[Shape] = []
    for kind, *numbers in ICONS[name]:
        if kind == "arc":
            cx, cy, r, start, sweep = numbers
            shapes.append(arc(cx * scale + inset, cy * scale + inset, r * scale, start, sweep, width))
            continue
        at = [number * scale + inset for number in numbers[:4]] if kind in {"line", "box"} else \
            [numbers[0] * scale + inset, numbers[1] * scale + inset, numbers[2] * scale]
        if kind == "line":
            shapes.append(line(*at, width))
        elif kind == "ring":
            shapes.append(outline(disc(*at), width))
        elif kind == "dot":
            shapes.append(disc(*at))
        else:
            shapes.append(outline(box(*at, numbers[4] * scale), width))
    # 선이 만나는 곳이 겹쳐 진해지지 않게 하나의 도형으로 합친다.
    layers.append((lambda x, y: min(shape(x, y) for shape in shapes), color, 1.0))
    return picture(size, size, layers)


def badge(name: str, size: int, fill: str, ink: str) -> bytes:
    """동그라미 안의 아이콘. 결과의 상태(확인, 직접 볼 것, 끝내지 못함)를 보인다."""
    return icon(name, size, ink, 2.9, [(disc(size / 2, size / 2, size / 2), fill, 1.0)], inset=size * 0.16)


def spinner(size: int, turn: float, color: str, pale: str) -> bytes:
    """도는 동그라미의 한 장면. `turn`은 돌아간 각도(°)다."""
    middle, r, width = size / 2, size * 0.4, size * 0.13
    return picture(size, size, [(outline(disc(middle, middle, r), width), pale, 1.0), (arc(middle, middle, r, turn, 100, width), color, 1.0)])


def logo(size: int, color: str) -> bytes:
    """프로그램 아이콘. 둥근 네모 위의 겹친 두 원."""
    k = size / 32
    left, right = disc(12.4 * k, 16 * k, 7.4 * k), disc(19.6 * k, 16 * k, 7.4 * k)
    return picture(size, size, [(box(0, 0, size, size, 7.6 * k), color, 1.0), (left, "#FFFFFF", 0.45), (right, "#FFFFFF", 0.45),
                                (both(left, right), "#FFFFFF", 1.0)])


def switch(width: int, height: int, on: bool, fill: str, knob: str, behind: str, ring: str | None = None) -> bytes:
    """켬·끔 단추. `ring`은 키보드로 왔을 때 두르는 테두리의 색이다."""
    r = height / 2
    gap = max(2.0, height * 0.11)
    layers: list[Layer] = [(everywhere, behind, 1.0), (box(0, 0, width, height, r), ring or fill, 1.0)]
    if ring:
        layers.append((box(gap * 0.7, gap * 0.7, width - gap * 0.7, height - gap * 0.7, r - gap * 0.7), fill, 1.0))
    return picture(width, height, [*layers, (disc(width - r if on else r, r, r - gap), knob, 1.0)])


def ico(sizes: tuple[int, ...], color: str) -> bytes:
    """창과 exe에 쓰는 .ico(그림마다 PNG로 넣는다)."""
    images = [logo(size, color) for size in sizes]
    head, offset = struct.pack("<HHH", 0, 1, len(images)), 6 + 16 * len(images)
    for size, data in zip(sizes, images, strict=True):
        side = 0 if size >= 256 else size
        head += struct.pack("<BBBBHHII", side, side, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
    return head + b"".join(images)
