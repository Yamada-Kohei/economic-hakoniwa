"""島の俯瞰図に出す船の絵（ship/）を作る。標準ライブラリだけで動く。

案6（港の商船）と W-100（母港の艦隊）の絵。建物と同じ等角の立体で描く: 船の軸は右下
（2:1）、幅の向きは左下（2:1）、高さは上。見えるのは上面と、手前を向いた 2 つの側面。
舳先はとがらせ、海には影と舳先の小さな波だけを置く（停泊中なので航跡は描かない）。
岸壁に横付けして 2 隻が並ぶように、描いた形を SCALE 倍（長さは商船 21px・
フリゲートと輸送船 19px・潜水艦 17px・小さな軍艦 16px。マスの辺は約 36px）にする。

使い方: python tools/sprites/ship_sprites.py
server/static/themes/default/sprites/ship/ の下に SVG を書き、theme.yaml に書く
基準点（水面の船体の真ん中）を標準出力に出す。
"""

from __future__ import annotations

import math
from pathlib import Path

OUT = Path(__file__).resolve().parents[2] / "server/static/themes/default/sprites/ship"

# 船の軸（船尾→船首）は右下、幅の向きは左下。どちらも地面の等角の 2:1
U = (2 / math.sqrt(5), 1 / math.sqrt(5))
V = (-2 / math.sqrt(5), 1 / math.sqrt(5))

Point = tuple[float, float]

SCALE = 0.46  # 描いた形に掛ける大きさ（11-29 本人の指摘: 船が建物と同じ大きさでおかしい）


class Ship:
    """船尾の真ん中・水面を原点に、軸 t・幅 s・高さ z で面を積んでいく。"""

    def __init__(self, length: float, width: float) -> None:
        self.length = length
        self.width = width
        self.shapes: list[str] = []
        self.points: list[Point] = []

    def p(self, t: float, s: float, z: float = 0.0) -> Point:
        x = (t * U[0] + s * V[0]) * SCALE
        y = (t * U[1] + s * V[1] - z) * SCALE
        self.points.append((x, y))
        return (x, y)

    def poly(self, pts: list[Point], fill: str, opacity: float = 1.0) -> None:
        extra = "" if opacity >= 1 else f' opacity="{opacity}"'
        self.shapes.append(("polygon", pts, f'fill="{fill}"{extra}'))

    def line(self, pts: list[Point], color: str, width: float, opacity: float = 1.0) -> None:
        extra = "" if opacity >= 1 else f' opacity="{opacity}"'
        self.shapes.append(
            (
                "polyline",
                pts,
                f'fill="none" stroke="{color}" stroke-width="{width * SCALE * 1.4:.2f}" '
                f'stroke-linecap="round" stroke-linejoin="round"{extra}',
            )
        )

    # --- 部品 ---

    def outline(self, z: float, shrink: float = 1.0, bow: float = 1.0) -> list[tuple]:
        """船体の輪郭（t, s, z）。左舷（+s、手前）を船尾から舳先、右舷を舳先から船尾の順。"""
        L, W = self.length, self.width * shrink / 2
        tip = L * bow
        return [
            (0.02 * L, 0.78 * W, z),
            (0.14 * L, W, z),
            (0.62 * L, W, z),
            (0.82 * L, 0.62 * W, z),
            (tip, 0.0, z),
            (0.82 * L, -0.62 * W, z),
            (0.62 * L, -W, z),
            (0.14 * L, -W, z),
            (0.02 * L, -0.78 * W, z),
        ]

    def hull(self, height: float, left: str, right: str, deck: str, keel: str) -> None:
        """影、舳先の波、側面（手前を向いた面だけ）、甲板。"""
        water = self.outline(0.0, shrink=0.86, bow=0.95)
        top = self.outline(height, bow=1.06)
        shadow = [(x + 1.4, y + 0.7) for x, y in (self.p(*q) for q in water)]
        self.points.extend(shadow)
        self.poly(shadow, "#163f6e", 0.55)
        n = len(top)
        faces = []
        for i in range(n):
            j = (i + 1) % n
            a, b = self.p(*water[i]), self.p(*water[j])
            c, d = self.p(*top[j]), self.p(*top[i])
            # 辺の外向き（地面の座標）が画面の手前（下）を向く面だけ描く
            (t0, s0, _), (t1, s1, _) = top[i], top[j]
            nt, ns = s1 - s0, -(t1 - t0)
            cx = (t0 + t1) / 2 - self.length / 2
            cs = (s0 + s1) / 2
            if nt * cx + ns * cs < 0:
                nt, ns = -nt, -ns
            if nt * U[1] + ns * V[1] <= 0:
                continue
            color = left if nt * U[0] + ns * V[0] < 0 else right
            faces.append(((a[1] + b[1]) / 2, [a, b, c, d], [a, b], color))
        for _, quad, edge, color in sorted(faces, key=lambda f: f[0]):
            self.poly(quad, color)
            self.line(edge, keel, 1.2)
        self.poly([self.p(*q) for q in top], deck)
        self.line([self.p(*q) for q in top] + [self.p(*top[0])], left, 0.7)
        # 舳先の小さな波
        L, W = self.length, self.width / 2
        self.line(
            [self.p(0.80 * L, 0.80 * W), self.p(0.99 * L, 0.10 * W), self.p(1.04 * L, -0.20 * W)],
            "#e8f4fa",
            0.9,
            0.8,
        )

    def box(
        self,
        t0: float,
        t1: float,
        half: float,
        z0: float,
        z1: float,
        top: str,
        left: str,
        right: str,
        offset: float = 0.0,
    ) -> None:
        """直方体（軸 t0〜t1、幅は中心から ±half、offset で横へずらす）。"""
        L = self.length
        a, b = t0 * L, t1 * L
        lo, hi = offset - half, offset + half
        self.poly([self.p(a, hi, z0), self.p(b, hi, z0), self.p(b, hi, z1), self.p(a, hi, z1)], left)
        self.poly([self.p(b, lo, z0), self.p(b, hi, z0), self.p(b, hi, z1), self.p(b, lo, z1)], right)
        self.poly([self.p(a, lo, z1), self.p(b, lo, z1), self.p(b, hi, z1), self.p(a, hi, z1)], top)

    def windows(self, t0: float, t1: float, half: float, z: float, color: str = "#27435a") -> None:
        """直方体の手前の 2 面に沿った窓の帯。"""
        L = self.length
        self.line([self.p(t0 * L, half, z), self.p(t1 * L, half, z)], color, 1.1)
        self.line([self.p(t1 * L, half, z), self.p(t1 * L, -half, z)], color, 1.1)

    def pole(self, t: float, z0: float, z1: float, color: str = "#3c444d", w: float = 0.9) -> None:
        self.line([self.p(t * self.length, 0, z0), self.p(t * self.length, 0, z1)], color, w)

    def gun(self, t: float, z: float, reach: float = 0.12) -> None:
        """砲塔と舳先を向く砲身。"""
        self.box(t - 0.04, t + 0.04, 2.0, z, z + 2.2, "#b3bdc5", "#8d99a3", "#727e88")
        L = self.length
        self.line(
            [self.p((t + 0.04) * L, 0, z + 1.5), self.p((t + 0.04 + reach) * L, 0, z + 2.0)],
            "#48515a",
            1.0,
        )

    def write(self, name: str) -> tuple[int, int, int, int]:
        xs = [x for x, _ in self.points]
        ys = [y for _, y in self.points]
        x0, y0 = math.floor(min(xs)) - 2, math.floor(min(ys)) - 2
        w = math.ceil(max(xs)) + 2 - x0
        h = math.ceil(max(ys)) + 2 - y0
        rows = []
        for tag, pts, attrs in self.shapes:
            coords = " ".join(f"{x - x0:.1f},{y - y0:.1f}" for x, y in pts)
            rows.append(f'<{tag} points="{coords}" {attrs}/>')
        svg = (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
            f'viewBox="0 0 {w} {h}">\n' + "\n".join(rows) + "\n</svg>\n"
        )
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / f"{name}.svg").write_text(svg, encoding="utf-8")
        mid = (self.length / 2 * U[0] * SCALE, self.length / 2 * U[1] * SCALE)
        return w, h, round(mid[0] - x0), round(mid[1] - y0)


def merchant() -> Ship:
    s = Ship(46, 13)
    s.hull(5.0, "#2f3b52", "#232d40", "#9a958b", "#9c3b2c")
    # 船尾の船橋（2 段）と煙突
    s.box(0.07, 0.23, 4.6, 5, 10, "#f2efe7", "#dcd8cd", "#bcb8ad")
    s.windows(0.07, 0.23, 4.6, 8.4)
    s.box(0.09, 0.19, 3.6, 10, 13, "#f7f5ee", "#e2ded3", "#c3bfb4")
    s.windows(0.09, 0.19, 3.6, 11.8)
    s.box(0.09, 0.13, 1.4, 13, 17, "#2d2d2d", "#b4432f", "#8d3323")
    # 積んだコンテナ（奥から手前へ）
    for t, colors, high in [
        (0.27, ("#5aa0ad", "#3e7d8a", "#316570"), 2),
        (0.42, ("#e08a48", "#c2692c", "#9c5322"), 2),
        (0.57, ("#93a0aa", "#77828c", "#5f6971"), 1),
    ]:
        for k in range(high):
            z = 5 + k * 3.4
            s.box(t, t + 0.13, 4.2, z, z + 3.2, *colors)
    s.pole(0.80, 5, 11)
    return s


def transport() -> Ship:
    s = Ship(42, 13)
    s.hull(4.6, "#5f6c55", "#4b5643", "#8b9480", "#3b2e28")
    s.box(0.07, 0.24, 4.4, 4.6, 9.6, "#d9d5c8", "#bdb9ac", "#a09c90")
    s.windows(0.07, 0.24, 4.4, 8.0)
    s.box(0.10, 0.15, 1.3, 9.6, 13, "#3a3f36", "#56604c", "#454d3d")
    s.box(0.32, 0.48, 4.0, 4.6, 7.6, "#a79a6e", "#8c8058", "#726848")
    s.box(0.54, 0.70, 4.0, 4.6, 7.6, "#a79a6e", "#8c8058", "#726848")
    s.pole(0.51, 4.6, 15)
    s.line([s.p(0.51 * s.length, 0, 15), s.p(0.68 * s.length, 0, 10)], "#3c444d", 0.8)
    return s


def frigate() -> Ship:
    s = Ship(42, 11)
    s.hull(4.4, "#7c8b97", "#64727d", "#a9b4bc", "#4a2a26")
    # 船尾のヘリの甲板
    L = s.length
    s.line(
        [s.p(0.06 * L, 0, 4.5), s.p(0.17 * L, 0, 4.5)],
        "#e7ebee",
        0.8,
    )
    s.box(0.24, 0.36, 3.2, 4.4, 8.0, "#bac4cb", "#93a0aa", "#788590")
    s.box(0.40, 0.58, 3.6, 4.4, 9.0, "#c3ccd2", "#9aa7b1", "#7f8c97")
    s.windows(0.40, 0.58, 3.6, 7.8)
    s.box(0.43, 0.51, 2.4, 9.0, 11.4, "#cbd3d8", "#a3afb8", "#87949e")
    s.pole(0.47, 11.4, 18)
    s.line([s.p(0.47 * L, 2.6, 15.6), s.p(0.47 * L, -2.6, 15.6)], "#3c444d", 0.9)
    s.box(0.28, 0.32, 1.4, 8.0, 11, "#3a4249", "#6b7782", "#565f69")
    s.gun(0.70, 4.4)
    return s


def corvette() -> Ship:
    s = Ship(34, 10)
    s.hull(3.8, "#7c8b97", "#64727d", "#a9b4bc", "#4a2a26")
    s.box(0.24, 0.52, 3.0, 3.8, 7.6, "#c3ccd2", "#9aa7b1", "#7f8c97")
    s.windows(0.24, 0.52, 3.0, 6.4)
    s.box(0.34, 0.44, 2.0, 7.6, 9.6, "#cbd3d8", "#a3afb8", "#87949e")
    s.pole(0.38, 9.6, 15)
    s.line([s.p(0.38 * s.length, 2.2, 13), s.p(0.38 * s.length, -2.2, 13)], "#3c444d", 0.8)
    s.gun(0.68, 3.8)
    return s


def submarine() -> Ship:
    s = Ship(38, 9)
    s.hull(2.6, "#323d47", "#252e36", "#47545f", "#1b2228")
    L = s.length
    s.line([s.p(0.10 * L, 0, 2.7), s.p(0.92 * L, 0, 2.7)], "#66737e", 0.8)
    s.box(0.46, 0.62, 2.0, 2.6, 8.4, "#55636f", "#3f4b55", "#303a43")
    s.pole(0.52, 8.4, 12.5)
    s.pole(0.56, 8.4, 11)
    return s


def main() -> None:
    for name, make in [
        ("merchant", merchant),
        ("transport", transport),
        ("frigate", frigate),
        ("corvette", corvette),
        ("submarine", submarine),
    ]:
        w, h, ax, ay = make().write(name)
        print(f"ship/{name}: {w}x{h} anchor [{ax}, {ay}]")


if __name__ == "__main__":
    main()
