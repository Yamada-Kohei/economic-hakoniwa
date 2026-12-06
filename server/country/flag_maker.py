"""国旗を作る（12-06 本人「国旗は自分で作れた方がいいね」）。

絵を用意できない人も、模様・色・紋章を選ぶだけで国旗を作れるように、選んだ形から PNG を描く。
描いた PNG は上げた国旗と同じ道（services.set_flag）で国旗になる。ブラウザ版の国のページと
Steam 版の国の窓の両方が、同じ口（選べる物の一覧・下見の絵・国旗にする）を使う。

絵を描く道具（Pillow など）を足さないよう、ここで直に描く。旗は 90×60 の升目の座標で
形を決め、WIDTH×HEIGHT の画素に 2×2 の点を打って縁をなめらかにする。
"""

from __future__ import annotations

import math
import re
import struct
import zlib
from collections.abc import Callable
from typing import Any

from django.utils.translation import gettext, gettext_noop

WIDTH, HEIGHT = 240, 160  # 3:2
UNIT = WIDTH / 90  # 90×60 の升目 1 つの画素
SAMPLES = ((0.25, 0.25), (0.75, 0.25), (0.25, 0.75), (0.75, 0.75))

# 模様: id → (名前, 使う色の数)
PATTERNS: dict[str, tuple[str, int]] = {
    "plain": (gettext_noop("無地"), 1),
    "h2": (gettext_noop("横の二色"), 2),
    "h3": (gettext_noop("横の三色"), 3),
    "v3": (gettext_noop("縦の三色"), 3),
    "band": (gettext_noop("横の帯"), 2),
    "cross": (gettext_noop("十字"), 2),
    "center_cross": (gettext_noop("真ん中の十字"), 2),
    "diagonal": (gettext_noop("斜めの二色"), 2),
    "triangle": (gettext_noop("竿の側に三角"), 3),
    "border": (gettext_noop("縁取り"), 2),
    "canton": (gettext_noop("左上に四角"), 2),
    "saltire": (gettext_noop("斜めの十字"), 2),
}
# 紋章: id → 名前
EMBLEMS: dict[str, str] = {
    "none": gettext_noop("なし"),
    "circle": gettext_noop("円"),
    "star": gettext_noop("星"),
    "crescent": gettext_noop("三日月と星"),
    "shield": gettext_noop("盾"),
    "diamond": gettext_noop("菱形"),
    "sun": gettext_noop("日の光"),
    "mountain": gettext_noop("山並み"),
}
# 紋章の場所: id → 名前
PLACES: dict[str, str] = {
    "center": gettext_noop("真ん中"),
    "hoist": gettext_noop("竿の側"),
    "canton": gettext_noop("左上"),
}
# すぐ選べる色（ほかの色も #rrggbb で選べる）
COLORS: list[tuple[str, str]] = [
    ("#c0392b", gettext_noop("赤")),
    ("#e4572e", gettext_noop("朱")),
    ("#ca6f1e", gettext_noop("橙")),
    ("#f1c40f", gettext_noop("黄")),
    ("#1e8449", gettext_noop("緑")),
    ("#148f77", gettext_noop("青緑")),
    ("#5dade2", gettext_noop("水色")),
    ("#2874a6", gettext_noop("青")),
    ("#1b2a5c", gettext_noop("藍")),
    ("#7d3c98", gettext_noop("紫")),
    ("#f8f9f9", gettext_noop("白")),
    ("#17202a", gettext_noop("黒")),
]
DEFAULT: dict[str, Any] = {
    "pattern": "h3",
    "colors": ["#2874a6", "#f8f9f9", "#c0392b"],
    "emblem": "none",
    "emblem_color": "#f1c40f",
    "emblem_at": "center",
}
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


class DesignError(ValueError):
    def __init__(self, text: str):
        super().__init__(text)
        self.text = text


def choices() -> dict[str, Any]:
    """画面が並べる選べる物（模様・紋章・場所・色）と、初めに出す形。"""
    return {
        "patterns": [{"id": k, "name": gettext(n), "colors": c} for k, (n, c) in PATTERNS.items()],
        "emblems": [{"id": k, "name": gettext(n)} for k, n in EMBLEMS.items()],
        "places": [{"id": k, "name": gettext(n)} for k, n in PLACES.items()],
        "colors": [{"value": v, "name": gettext(n)} for v, n in COLORS],
        "default": DEFAULT,
    }


def normalize(design: Any) -> dict[str, Any]:
    """送られた形を確かめて、足りない所を既定で埋めた写し（おかしければ DesignError）。"""
    if not isinstance(design, dict):
        raise DesignError(
            gettext("旗の形は {pattern, colors, emblem, emblem_color, emblem_at} で送ってください")
        )
    out = {**DEFAULT, **{k: v for k, v in design.items() if v is not None}}
    if out["pattern"] not in PATTERNS:
        raise DesignError(gettext("模様は {ids} のどれかです").format(ids=", ".join(PATTERNS)))
    if out["emblem"] not in EMBLEMS:
        raise DesignError(gettext("紋章は {ids} のどれかです").format(ids=", ".join(EMBLEMS)))
    if out["emblem_at"] not in PLACES:
        raise DesignError(gettext("紋章の場所は {ids} のどれかです").format(ids=", ".join(PLACES)))
    colors = out["colors"]
    if isinstance(colors, str):
        colors = colors.split(",")
    if not isinstance(colors, list) or not colors or len(colors) > 3:
        raise DesignError(gettext("色は 1〜3 つ（#rrggbb）で送ってください"))
    colors = [str(c).strip() for c in colors]
    for c in [*colors, str(out["emblem_color"])]:
        if not _HEX.match(c):
            raise DesignError(gettext("色は #rrggbb の形で送ってください（{c}）").format(c=c))
    # 色が足りない時は既定の色で埋める
    colors = (colors + [c for c in DEFAULT["colors"] if c not in colors])[:3]
    out["colors"] = [c.lower() for c in colors]
    out["emblem_color"] = str(out["emblem_color"]).lower()
    return {k: out[k] for k in DEFAULT}


# --- 形（90×60 の升目の座標で、点が中にあるか） ----------------------------------------------

Shape = Callable[[float, float], bool]


def _rect(x0: float, y0: float, x1: float, y1: float) -> Shape:
    return lambda x, y: x0 <= x < x1 and y0 <= y < y1


def _circle(cx: float, cy: float, r: float) -> Shape:
    return lambda x, y: (x - cx) ** 2 + (y - cy) ** 2 <= r * r


def _polygon(points: list[tuple[float, float]]) -> Shape:
    def inside(x: float, y: float) -> bool:
        hit = False
        j = len(points) - 1
        for i, (xi, yi) in enumerate(points):
            xj, yj = points[j]
            if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
                hit = not hit
            j = i
        return hit

    return inside


def _star(cx: float, cy: float, r: float) -> Shape:
    points = []
    for i in range(10):
        a = -math.pi / 2 + i * math.pi / 5
        rr = r if i % 2 == 0 else r * 0.4
        points.append((cx + rr * math.cos(a), cy + rr * math.sin(a)))
    return _polygon(points)


def _line(x0: float, y0: float, x1: float, y1: float, half: float) -> Shape:
    dx, dy = x1 - x0, y1 - y0
    length = math.hypot(dx, dy)
    return lambda x, y: abs((x - x0) * dy - (y - y0) * dx) / length <= half


def _pattern_layers(pattern: str, a: str, b: str, c: str) -> list[tuple[Shape, str]]:
    full = _rect(0, 0, 90, 60)
    layers: list[tuple[Shape, str]] = [(full, a)]
    if pattern == "h2":
        layers.append((_rect(0, 30, 90, 60), b))
    elif pattern == "h3":
        layers += [(_rect(0, 20, 90, 40), b), (_rect(0, 40, 90, 60), c)]
    elif pattern == "v3":
        layers += [(_rect(30, 0, 60, 60), b), (_rect(60, 0, 90, 60), c)]
    elif pattern == "band":
        layers.append((_rect(0, 21, 90, 39), b))
    elif pattern == "cross":
        layers += [(_rect(24, 0, 38, 60), b), (_rect(0, 23, 90, 37), b)]
    elif pattern == "center_cross":
        layers += [(_rect(38, 0, 52, 60), b), (_rect(0, 23, 90, 37), b)]
    elif pattern == "diagonal":
        layers.append((_polygon([(0, 60), (90, 0), (90, 60)]), b))
    elif pattern == "triangle":
        layers += [(_rect(0, 30, 90, 60), b), (_polygon([(0, 0), (39, 30), (0, 60)]), c)]
    elif pattern == "border":
        layers.append((_rect(8, 8, 82, 52), b))
    elif pattern == "canton":
        layers.append((_rect(0, 0, 40, 30), b))
    elif pattern == "saltire":
        layers += [(_line(0, 0, 90, 60, 6), b), (_line(0, 60, 90, 0, 6), b)]
    return layers


def _emblem_layers(emblem: str, at: str, color: str, back: str) -> list[tuple[Shape, str]]:
    cx, cy, r = {"center": (45, 30, 15), "hoist": (17, 30, 11), "canton": (20, 15, 9)}[at]
    if emblem == "circle":
        return [(_circle(cx, cy, r), color)]
    if emblem == "star":
        return [(_star(cx, cy, r * 1.1), color)]
    if emblem == "crescent":
        return [
            (_circle(cx - r * 0.15, cy, r), color),
            (_circle(cx + r * 0.2, cy - r * 0.05, r * 0.82), back),
            (_star(cx + r * 0.45, cy, r * 0.38), color),
        ]
    if emblem == "shield":
        w, h = r * 0.85, r * 1.1
        return [
            (
                _polygon(
                    [(cx - w, cy - h), (cx + w, cy - h), (cx + w, cy), (cx, cy + h), (cx - w, cy)]
                ),
                color,
            )
        ]
    if emblem == "diamond":
        return [(_polygon([(cx, cy - r), (cx + r, cy), (cx, cy + r), (cx - r, cy)]), color)]
    if emblem == "sun":
        ray_cut = _circle(cx, cy, r * 1.25)

        def ray(angle: float) -> Shape:
            line = _line(cx, cy, cx + r * math.cos(angle), cy + r * math.sin(angle), 0.9)
            return lambda x, y: line(x, y) and ray_cut(x, y)

        rays = [(ray(i * math.pi / 6), color) for i in range(12)]
        return [*rays, (_circle(cx, cy, r * 0.6), color)]
    if emblem == "mountain":
        base = cy + r * 0.7
        left = [(cx - r * 1.3, base), (cx - r * 0.35, cy - r * 0.7), (cx + r * 0.5, base)]
        right = [(cx - r * 0.1, base), (cx + r * 0.6, cy - r * 0.3), (cx + r * 1.3, base)]
        return [(_polygon(left), color), (_polygon(right), color)]
    return []


def _rgb(hex_color: str) -> tuple[int, int, int]:
    return int(hex_color[1:3], 16), int(hex_color[3:5], 16), int(hex_color[5:7], 16)


def render(design: Any) -> bytes:
    """形から国旗の PNG（WIDTH×HEIGHT、RGB）を描く。"""
    d = normalize(design)
    a, b, c = d["colors"]
    layers = _pattern_layers(d["pattern"], a, b, c)
    # 三日月の欠けは、紋章の下の地の色で塗る
    back = a
    probe = {"center": (45, 30), "hoist": (17, 30), "canton": (20, 15)}[d["emblem_at"]]
    for shape, color in layers:
        if shape(*probe):
            back = color
    layers += _emblem_layers(d["emblem"], d["emblem_at"], d["emblem_color"], back)
    colors = [_rgb(col) for _, col in layers]
    shapes = [s for s, _ in layers]
    rows = bytearray()
    for py in range(HEIGHT):
        rows.append(0)  # 行の前置き（フィルタなし）
        for px in range(WIDTH):
            r = g = bl = 0
            for sx, sy in SAMPLES:
                x, y = (px + sx) / UNIT, (py + sy) / UNIT
                top = 0
                for i in range(len(shapes) - 1, 0, -1):
                    if shapes[i](x, y):
                        top = i
                        break
                cr, cg, cb = colors[top]
                r, g, bl = r + cr, g + cg, bl + cb
            rows += bytes((r // 4, g // 4, bl // 4))
    return _png(WIDTH, HEIGHT, bytes(rows))


def _png(width: int, height: int, raw: bytes) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )
