"""地形・施設・住宅のシルエットの絵（SVG）を、箱・円柱・屋根などの形の組み合わせから作る。

使い方: python tools/sprites/silhouette.py <出力フォルダ> [--style color|clay|flat]
          [--spare <別の案のフォルダ>]
  例: python tools/sprites/silhouette.py server/static/themes/default/sprites
  color: 部品ごとの色で塗り、面の向きで濃淡を付ける（上面が明るく、左の側面・右の側面の順に暗い）
  clay: 色を付けず、白い模型のように 1 色の濃淡で面を分ける
  flat: 1 色で塗りつぶす（輪郭だけ）

形は下の SHAPES に、マスの中の位置（u, v は 0〜1。u が増えると右下、v が増えると左下）と
高さ（ピクセル）で書く。決まり（幅 64、絵の下の真ん中がマスの下の頂点）は docs/map-art.md のとおり。
標準ライブラリだけで動く。
"""

from __future__ import annotations

import argparse
import math
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

TILE_W = 64
TILE_H = 32

# 部品の色
WALL = "#ebe5d8"  # 明るい壁
CONCRETE = "#c9c3b8"
WHITE = "#f4f1ea"
CREAM = "#efe3c8"
SAND = "#dccb98"  # 砂岩
BRICK = "#a8604a"
ROOF_TILE = "#b9573b"  # 瓦（赤茶）
ROOF_BROWN = "#8b5a44"
ROOF_SLATE = "#5f6d7c"
ROOF_STEEL = "#6c7a89"
METAL = "#aab0b6"
IRON = "#55514d"
RUST = "#8a4b3c"
DARK = "#555b63"
COAL = "#34363a"
RED = "#c8473a"
YELLOW = "#d9a62a"
TREE = "#3f7d3a"
TRUNK = "#6b4a2b"
WOOD = "#9a7347"
SOIL = "#9b7a4c"
CROP = "#d9bf5a"
CROP_GREEN = "#7fa84a"  # 育ち途中の作物
CROP_LUSH = "#4f9a3c"  # 近代化した農場の青々とした作物
STRAW = "#e2c77a"  # 干し草
GRAIN_BIN = "#c3c8cc"  # 金属の穀物ビン
ROCK = "#9c917f"
STONE = "#c4bcad"
GLASS = "#9db6c7"
GLASS2 = "#b7c4cc"
COPPER = "#6fa98f"
COPPER_ROOF = "#b57850"  # 赤みのある銅板（緑青の COPPER とは別）
WATER = "#3d7ea6"
PAVEMENT = "#d9d4c8"  # 岸壁・屋上などの床
CONTAINER_BLUE = "#4f8fb8"
CAR_COLORS = (RED, WHITE, CONTAINER_BLUE, METAL, YELLOW, COAL)
POLICE_BLUE = "#2f4f96"
POLICE_GLASS = "#5d7ea0"  # 庁舎の窓
GOV_GLASS = "#8aa0b2"  # 中央省庁の窓
GOLD = "#d9a62a"
GOTHIC_STONE = "#d6c08a"  # 議事堂の砂岩
GOTHIC_ROOF = "#55646a"
BAROQUE_YELLOW = "#e8c25c"  # 王宮の黄色い壁
PALACE_ROOF = "#868c94"
GRAVEL = "#e4ddcc"  # 王宮の前の砂利
LEAD = "#5f6d78"  # 鉛ぶきの丸屋根
KREMLIN_RED = "#a8483a"
TOWER_GREEN = "#3d7a5c"
PARTY_STONE = "#d4ccb8"
PLAZA = "#d6d0c2"  # 広場の石畳
STORE_STONE = "#e6dac0"  # 百貨店の石張りの壁
PARTS_BLUE = "#5b7fb0"  # 部品工場の屋根（小さな地図の色）
TIRE = "#2b2c2f"
MILITARY = "#7d8466"  # 軍の壁・部隊の服
MILITARY_DARK = "#5c6249"  # 軍の屋根
NAVY_GRAY = "#8a96a0"  # 軍艦の船体
STRIPES = (RED, WHITE)  # 縞の日よけ（赤白）
STORE_PINK = "#d9668f"  # 百貨店の屋上の看板のピンク
STORE_WINDOW = "#7f9bb3"

# 基の色と、面ごとの明るさ（上面・屋根の左向き・左の側面・屋根の右向き・右の側面）。
# color は部品の色を使い、base は色のない部品にだけ使う
STYLES = {
    "color": {
        "base": (233, 229, 220),
        **{"top": 1.0, "slope_l": 0.92, "left": 0.82, "slope_r": 0.74, "right": 0.66},
    },
    "clay": {
        "base": (233, 229, 220),
        **{"top": 1.0, "slope_l": 0.94, "left": 0.84, "slope_r": 0.76, "right": 0.68},
    },
    "flat": {
        "base": (52, 60, 72),
        **{"top": 1.0, "slope_l": 1.0, "left": 1.0, "slope_r": 1.0, "right": 1.0},
    },
}


def iso(u: float, v: float, z: float) -> tuple[float, float]:
    """マスの中の位置と高さ → 絵の中の位置（下の頂点が (32, 32) になる仮の座標）。"""
    return 32 + (u - v) * TILE_W / 2, (u + v) * TILE_H / 2 - z


@dataclass
class Face:
    shade: str
    color: str
    points: list[tuple[float, float]] = field(default_factory=list)
    path: str | None = None  # 曲線を含む面（円柱など）
    ymin: float = 0.0  # path の面のいちばん上の y
    bleed: float = 0.0  # 縁を外へにじませる幅（地形の継ぎ目を目立たせないため）
    k: float | None = (
        None  # 明るさ（なければ shade で決まる。岩山の面のように向きが自由な面に使う）
    )


@dataclass
class Prim:
    """形 1 つ。bounds はマスの中の足元の範囲 (u0, v0, u1, v1)、z0 は下の端の高さ。"""

    bounds: tuple[float, float, float, float]
    z0: float
    faces: list[Face]
    tier: int = 1  # 描く段: 0 は地面と水面、1 はふつうの形、2 はクレーンの腕のように上を渡るもの


def _before(a: Prim, b: Prim) -> bool:
    """a を b より先に（奥に）描かなければならないか。

    足元が u の向きに離れていて v の範囲が重なれば u の小さい方、v の向きも同じ。
    足元が重なれば低い方。斜めに離れているものどうしは決めない。
    """
    au0, av0, au1, av1 = a.bounds
    bu0, bv0, bu1, bv1 = b.bounds
    u_apart = au1 <= bu0 or bu1 <= au0
    v_apart = av1 <= bv0 or bv1 <= av0
    if u_apart and v_apart:
        return au1 <= bu0 and av1 <= bv0
    if u_apart:
        return au1 <= bu0
    if v_apart:
        return av1 <= bv0
    return a.z0 < b.z0


def _depth(p: Prim) -> tuple[float, float]:
    u0, v0, u1, v1 = p.bounds
    return (u0 + u1 + v0 + v1, p.z0)


def _cyclic_groups(after: list[list[int]]) -> list[list[int]]:
    """有向グラフ（after[i] は i より後に描くものの番号）の、2 つ以上でつながった循環の組。"""
    index: dict[int, int] = {}
    low: dict[int, int] = {}
    stack: list[int] = []
    on_stack: set[int] = set()
    groups: list[list[int]] = []

    def visit(v: int) -> None:
        index[v] = low[v] = len(index)
        stack.append(v)
        on_stack.add(v)
        for w in after[v]:
            if w not in index:
                visit(w)
                low[v] = min(low[v], low[w])
            elif w in on_stack:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            group = []
            while True:
                w = stack.pop()
                on_stack.discard(w)
                group.append(w)
                if w == v:
                    break
            if len(group) > 1:
                groups.append(group)

    for v in range(len(after)):
        if v not in index:
            visit(v)
    return groups


def order_cycles(prims: list[Prim]) -> list[list[Prim]]:
    """描く順が決まらない（前後が循環する）部品の組。段（tier）ごとに調べる。

    循環があると足元の位置の近似で並べ直すため、窓や縁が壁の中へ突き抜けて見えることがある。
    絵を直したら、この結果が空であることを確かめる。
    """
    found: list[list[Prim]] = []
    for tier in sorted({p.tier for p in prims}):
        ps = [p for p in prims if p.tier == tier]
        after = [[j for j, q in enumerate(ps) if q is not p and _before(p, q)] for p in ps]
        found += [[ps[i] for i in group] for group in _cyclic_groups(after)]
    return found


def order(prims: list[Prim]) -> list[Prim]:
    """段（tier）ごとに、低い段から並べる。"""
    return [
        p
        for t in sorted({p.tier for p in prims})
        for p in _order([q for q in prims if q.tier == t])
    ]


def tiered(tier: int, *prims: Prim) -> list[Prim]:
    """形を描く段に置く。足元が長い形（岸壁の床や、上を渡るクレーンの腕）が、ほかの形と
    奥と手前の順を循環させて崩さないように、先か後にまとめて描く。"""
    for p in prims:
        p.tier = tier
    return list(prims)


def _order(prims: list[Prim]) -> list[Prim]:
    """奥から手前・下から上の順に並べる。決まらないものは足元の中心が奥のものから。"""
    rest = list(prims)
    out: list[Prim] = []
    while rest:
        free = [p for p in rest if not any(_before(q, p) for q in rest if q is not p)]
        p = min(free or rest, key=_depth)  # 循環したら奥のものから
        rest.remove(p)
        out.append(p)
    return out


def box(
    u0: float,
    v0: float,
    u1: float,
    v1: float,
    z0: float,
    h: float,
    c: str = WALL,
    top: str | None = None,
) -> Prim:
    """直方体。c は側面の色、top は上面の色（なければ c）。"""
    zt = z0 + h
    t = top or c
    return Prim(
        (u0, v0, u1, v1),
        z0,
        [
            Face("left", c, [iso(u0, v1, z0), iso(u1, v1, z0), iso(u1, v1, zt), iso(u0, v1, zt)]),
            Face("right", c, [iso(u1, v0, z0), iso(u1, v1, z0), iso(u1, v1, zt), iso(u1, v0, zt)]),
            Face("top", t, [iso(u0, v0, zt), iso(u1, v0, zt), iso(u1, v1, zt), iso(u0, v1, zt)]),
        ],
    )


def gable(
    u0: float,
    v0: float,
    u1: float,
    v1: float,
    z0: float,
    r: float,
    along: str = "u",
    c: str = ROOF_TILE,
    wall: str = WALL,
) -> Prim:
    """切妻屋根。along の向きに棟が通る。c は屋根、wall は妻壁（三角の壁）の色。"""
    if along == "u":
        vm = (v0 + v1) / 2
        a, b = iso(u0, vm, z0 + r), iso(u1, vm, z0 + r)
        faces = [
            Face("slope_r", c, [iso(u0, v0, z0), iso(u1, v0, z0), b, a]),
            Face("slope_l", c, [iso(u0, v1, z0), iso(u1, v1, z0), b, a]),
            Face("right", wall, [iso(u1, v0, z0), iso(u1, v1, z0), b]),
        ]
    else:
        um = (u0 + u1) / 2
        a, b = iso(um, v0, z0 + r), iso(um, v1, z0 + r)
        faces = [
            Face("slope_l", c, [iso(u0, v0, z0), iso(u0, v1, z0), b, a]),
            Face("slope_r", c, [iso(u1, v0, z0), iso(u1, v1, z0), b, a]),
            Face("left", wall, [iso(u0, v1, z0), iso(u1, v1, z0), b]),
        ]
    return Prim((u0, v0, u1, v1), z0 + 0.1, faces)


def hip(
    u0: float, v0: float, u1: float, v1: float, z0: float, r: float, c: str = ROOF_SLATE
) -> Prim:
    """四角すいの屋根。"""
    apex = iso((u0 + u1) / 2, (v0 + v1) / 2, z0 + r)
    return Prim(
        (u0, v0, u1, v1),
        z0 + 0.1,
        [
            Face("slope_l", c, [iso(u0, v1, z0), iso(u1, v1, z0), apex]),
            Face("slope_r", c, [iso(u1, v0, z0), iso(u1, v1, z0), apex]),
        ],
    )


def hipped(
    u0: float, v0: float, u1: float, v1: float, z0: float, r: float, c: str = ROOF_SLATE
) -> Prim:
    """寄棟屋根: 長い向きに棟が通り、四方へ下がる。"""
    if u1 - u0 >= v1 - v0:
        d, vm = (v1 - v0) / 2, (v0 + v1) / 2
        a, b = iso(u0 + d, vm, z0 + r), iso(u1 - d, vm, z0 + r)
        faces = [
            Face("slope_r", c, [iso(u0, v0, z0), iso(u1, v0, z0), b, a]),
            Face("slope_l", c, [iso(u0, v0, z0), iso(u0, v1, z0), a]),
            Face("slope_l", c, [iso(u0, v1, z0), iso(u1, v1, z0), b, a]),
            Face("slope_r", c, [iso(u1, v0, z0), iso(u1, v1, z0), b]),
        ]
    else:
        d, um = (u1 - u0) / 2, (u0 + u1) / 2
        a, b = iso(um, v0 + d, z0 + r), iso(um, v1 - d, z0 + r)
        faces = [
            Face("slope_l", c, [iso(u0, v0, z0), iso(u0, v1, z0), b, a]),
            Face("slope_r", c, [iso(u0, v0, z0), iso(u1, v0, z0), a]),
            Face("slope_r", c, [iso(u1, v0, z0), iso(u1, v1, z0), b, a]),
            Face("slope_l", c, [iso(u0, v1, z0), iso(u1, v1, z0), b]),
        ]
    return Prim((u0, v0, u1, v1), z0 + 0.1, faces)


def _d(*items: object) -> str:
    """SVG のパスの文字列。数は小数 2 桁にする。"""
    return " ".join(f"{x:.2f}" if isinstance(x, float) else str(x) for x in items)


def _ellipse(uc: float, vc: float, r: float, z: float) -> tuple[float, float, float, float]:
    cx, cy = iso(uc, vc, z)
    return cx, cy, r * TILE_W / 2 * math.sqrt(2), r * TILE_H / 2 * math.sqrt(2)


def cylinder(
    uc: float,
    vc: float,
    r: float,
    z0: float,
    h: float,
    r_top: float | None = None,
    cap: str = "flat",
    c: str = METAL,
    cap_c: str | None = None,
) -> Prim:
    """円柱。r_top で上を細く（円すい台に）する。

    cap は上の端の形: flat（平ら）・dome（丸屋根）・cone（とがり屋根）。
    cap_c はその色（なければ c）。
    """
    r_top = r if r_top is None else r_top
    cc = cap_c or c
    cx, yb, rxb, ryb = _ellipse(uc, vc, r, z0)
    _, yt, rxt, ryt = _ellipse(uc, vc, r_top, z0 + h)

    faces = []
    for sign, shade, sweep in ((-1, "left", 1), (1, "right", 0)):
        d = _d("M", cx, yb + ryb, "A", rxb, ryb, 0, 0, sweep, cx + sign * rxb, yb)
        d += " " + _d("L", cx + sign * rxt, yt, "L", cx, yt, "Z")
        faces.append(Face(shade, c, path=d, ymin=yt))
    if cap == "dome":
        top = yt - rxt * 0.75
        for sign, shade, sweep in ((-1, "slope_l", 1), (1, "slope_r", 0)):
            x = cx + sign * rxt
            d = _d("M", x, yt, "Q", x, top, cx, top, "L", cx, yt + ryt)
            d += " " + _d("A", rxt, ryt, 0, 0, sweep, x, yt, "Z")
            faces.append(Face(shade, cc, path=d, ymin=top))
    elif cap == "cone":
        top = yt - rxt * 1.2
        faces += [
            Face("slope_l", cc, [(cx - rxt, yt), (cx, top), (cx, yt + ryt)]),
            Face("slope_r", cc, [(cx + rxt, yt), (cx, top), (cx, yt + ryt)]),
        ]
    else:
        arc = ("A", rxt, ryt, 0, 1, 0)
        d = _d("M", cx - rxt, yt, *arc, cx + rxt, yt, *arc, cx - rxt, yt, "Z")
        faces.append(Face("top", cc, path=d, ymin=yt - ryt))
    return Prim((uc - r, vc - r, uc + r, vc + r), z0, faces)


def cone(uc: float, vc: float, r: float, h: float, z0: float = 0, c: str = TREE) -> Prim:
    """円すい（木の葉の部分や、砂利・石炭の山）。"""
    cx, yb, rx, ry = _ellipse(uc, vc, r, z0)
    _, ya, _, _ = _ellipse(uc, vc, r, z0 + h)
    faces = []
    for sign, shade, sweep in ((-1, "left", 1), (1, "right", 0)):
        x = cx + sign * rx
        d = _d("M", x, yb, "L", cx, ya, "L", cx, yb + ry, "A", rx, ry, 0, 0, sweep, x, yb, "Z")
        faces.append(Face(shade, c, path=d, ymin=ya))
    return Prim((uc - r, vc - r, uc + r, vc + r), z0 + 0.2, faces)


def tree(uc: float, vc: float, r: float, h: float, z0: float = 0) -> list[Prim]:
    """針葉樹: 細い幹と円すい。"""
    return [
        cylinder(uc, vc, r * 0.18, z0, h * 0.25, c=TRUNK),
        cone(uc, vc, r, h * 0.8, z0 + h * 0.2),
    ]


def house(
    u0: float,
    v0: float,
    u1: float,
    v1: float,
    h: float,
    r: float,
    along: str = "u",
    wall: str = CREAM,
    roof: str = ROOF_TILE,
) -> list[Prim]:
    """切妻屋根の家。"""
    return [box(u0, v0, u1, v1, 0, h, wall), gable(u0, v0, u1, v1, h, r, along, roof, wall)]


def hull(
    u0: float,
    v0: float,
    u1: float,
    v1: float,
    z0: float,
    h: float,
    bow: float,
    c: str = METAL,
    top: str | None = None,
) -> Prim:
    """船体（の一段）。u の向きに長く、u1 の側がとがった船首（長さ bow）。

    見えるのは左の側面・船首の左の面・上面だけ（右の面は船首にさえぎられる）。
    """
    zt = z0 + h
    vm = (v0 + v1) / 2
    ub = u1 - bow
    side = [iso(u0, v1, z0), iso(ub, v1, z0), iso(ub, v1, zt), iso(u0, v1, zt)]
    bow_l = [iso(ub, v1, z0), iso(u1, vm, z0), iso(u1, vm, zt), iso(ub, v1, zt)]
    deck = [iso(u0, v0, zt), iso(ub, v0, zt), iso(u1, vm, zt), iso(ub, v1, zt), iso(u0, v1, zt)]
    return Prim(
        (u0, v0, u1, v1),
        z0,
        [Face("left", c, side), Face("slope_r", c, bow_l), Face("top", top or c, deck)],
    )


def _band(cx: float, cy: float, rx: float, ry: float, w: float, vertical: bool) -> str:
    """球の表面の線（手前の半分の楕円の弧を、幅 w の帯にしたもの）。"""
    if vertical:  # 経線: 上の端から右を回って下の端へ
        return (
            _d("M", cx, cy - ry, "A", rx, ry, 0, 0, 1, cx, cy + ry)
            + " "
            + _d("A", max(rx - w, 0.1), ry, 0, 0, 0, cx, cy - ry, "Z")
        )
    # 赤道: 左の端から下を回って右の端へ
    return (
        _d("M", cx - rx, cy, "A", rx, ry, 0, 0, 0, cx + rx, cy)
        + " "
        + _d("A", rx, max(ry - w, 0.1), 0, 0, 1, cx - rx, cy, "Z")
    )


def globe(uc: float, vc: float, z0: float, r: float, c: str = "#4f8fb8", line: str = WHITE) -> Prim:
    """地球儀の球（半径 r ピクセル）。下の端が (uc, vc, z0)。赤道と経線を 1 本ずつ描く。"""
    x, yb = iso(uc, vc, z0)
    cy = yb - r
    faces = []
    for shade, sweep in (("slope_l", 0), ("slope_r", 1)):  # 左の半分・右の半分
        d = _d("M", x, cy - r, "A", r, r, 0, 0, sweep, x, cy + r, "Z")
        faces.append(Face(shade, c, path=d, ymin=cy - r))
    w = r * 0.18
    faces.append(Face("top", line, path=_band(x, cy, r, r / 2, w, False), ymin=cy))
    faces.append(Face("top", line, path=_band(x, cy, r * 0.45, r, w, True), ymin=cy - r))
    ru = r / (TILE_W / 2 * math.sqrt(2))
    return Prim((uc - ru, vc - ru, uc + ru, vc + ru), z0, faces)


def sawtooth(
    u0: float,
    v0: float,
    u1: float,
    v1: float,
    z0: float,
    r: float,
    along: str = "u",
    c: str = ROOF_SLATE,
    glass: str = GLASS,
    wall: str = WALL,
) -> list[Prim]:
    """のこぎり屋根の歯 1 つ。along の向きに棟が通り、奥の側の縁が高い。

    手前を向いた斜面と、端の三角の壁が見える。縦の窓は奥を向くので、棟の近くの明かり取り
    （斜面の上の 3 割）を glass の色で描く。
    """
    zt = z0 + r
    zg = z0 + r * 0.65
    if along == "u":  # 歯は v の向きに並ぶ。斜面は手前左を向く
        vg = v0 + (v1 - v0) * 0.35
        roof = [iso(u0, v1, z0), iso(u1, v1, z0), iso(u1, vg, zg), iso(u0, vg, zg)]
        sky = [iso(u0, vg, zg), iso(u1, vg, zg), iso(u1, v0, zt), iso(u0, v0, zt)]
        end = Face("right", wall, [iso(u1, v0, z0), iso(u1, v1, z0), iso(u1, v0, zt)])
        slope = "slope_l"
    else:  # 歯は u の向きに並ぶ。斜面は手前右を向く
        ug = u0 + (u1 - u0) * 0.35
        roof = [iso(u1, v0, z0), iso(u1, v1, z0), iso(ug, v1, zg), iso(ug, v0, zg)]
        sky = [iso(ug, v0, zg), iso(ug, v1, zg), iso(u0, v1, zt), iso(u0, v0, zt)]
        end = Face("left", wall, [iso(u0, v1, z0), iso(u1, v1, z0), iso(u0, v1, zt)])
        slope = "slope_r"
    return [Prim((u0, v0, u1, v1), z0 + 0.1, [Face(slope, c, roof), Face(slope, glass, sky), end])]


def haystack(u: float, v: float, r: float, h: float) -> list[Prim]:
    """手で積んだ干し草の山: 低い円柱の上に円すい。"""
    return [cylinder(u, v, r, 0, h * 0.3, c=STRAW), cone(u, v, r, h * 0.38, h * 0.3, c=STRAW)]


def tractor(u: float, v: float, k: float = 1.6) -> list[Prim]:
    """トラクター（u の向きに長い）: 大きな後輪・小さな前輪、赤い車体、運転台。

    (u, v) は足元の奥の角、k は大きさの倍。"""

    def part(a0: float, b0: float, a1: float, b1: float, z0: float, h: float, c: str, top=None):
        return box(u + a0 * k, v + b0 * k, u + a1 * k, v + b1 * k, z0, h, c, top)

    return [
        part(0.0, 0.0, 0.05, 0.014, 0, 3.6, TIRE),
        part(0.075, 0.01, 0.11, 0.022, 0, 2.2, TIRE),
        part(0.0, 0.014, 0.12, 0.066, 1.2, 2.4, RED),
        part(0.005, 0.02, 0.05, 0.06, 3.6, 3.6, GLASS2, RED),
        part(0.0, 0.066, 0.05, 0.08, 0, 3.6, TIRE),
        part(0.075, 0.058, 0.11, 0.07, 0, 2.2, TIRE),
    ]


def pivot(v: float, u0: float, u1: float, z: float = 6) -> list[Prim]:
    """畑をまたぐ散水管（センターピボット）: 細い管と、二本脚の塔 4 つ（u の向きに通る）。"""
    out = [box(u0, v - 0.006, u1, v + 0.006, z, 0.8, WHITE)]
    for u in [u0 + (u1 - u0) * i / 3 for i in range(4)]:
        out.append(box(u - 0.006, v - 0.03, u + 0.006, v - 0.018, 0.8, z - 0.8, METAL))
        out.append(box(u - 0.006, v + 0.018, u + 0.006, v + 0.03, 0.8, z - 0.8, METAL))
    return out


# 農場の作物ごとの畝の色: (段階 0・1 の畝, 上面, 近代化の畝, 上面, 畝の高さ,
#   段階 0 の小さい区画の畝, 上面)
FARM_CROPS = {
    "grain": (CROP, None, CROP_LUSH, None, 1.2, CROP_GREEN, None),
    "cotton": ("#6f9a48", "#d9dcc6", "#5c9442", "#dfe1cc", 1.4, "#6f9a48", "#d9dcc6"),
    "luxury_crop": ("#3d6e35", "#4f8a40", "#356a2f", "#4a8a3c", 2.4, "#3d6e35", "#4f8a40"),
}


def field(
    u0: float,
    v0: float,
    u1: float,
    v1: float,
    n: int,
    c: str,
    along: str = "u",
    h: float = 1.2,
    top: str | None = None,
) -> list[Prim]:
    """畑: 土の板と、その上の作物の畝 n 本（along の向きに通る）。top は畝の上面の色。"""
    out = [box(u0, v0, u1, v1, 0, 0.8, SOIL)]
    if along == "u":
        w = (v1 - v0) / n
        out += [
            box(u0 + 0.01, v0 + i * w + w * 0.2, u1 - 0.01, v0 + i * w + w * 0.75, 0.8, h, c, top)
            for i in range(n)
        ]
    else:
        w = (u1 - u0) / n
        out += [
            box(u0 + i * w + w * 0.2, v0 + 0.01, u0 + i * w + w * 0.75, v1 - 0.01, 0.8, h, c, top)
            for i in range(n)
        ]
    return out


def farm_yard(crop: str) -> list[Prim]:
    """手作業の農場の庭: 穀物は干し草の山、綿は摘んだ綿の袋、嗜好品は茶葉などを干す小屋。"""
    if crop == "grain":
        return [
            *haystack(0.14, 0.76, 0.06, 9),
            *haystack(0.3, 0.86, 0.06, 9),
            *haystack(0.36, 0.72, 0.05, 7),
        ]
    if crop == "cotton":
        return [
            box(u, v, u + 0.07, v + 0.06, 0, 3, "#efede4")
            for u, v in ((0.1, 0.74), (0.2, 0.8), (0.12, 0.86), (0.3, 0.72))
        ]
    return house(0.1, 0.7, 0.4, 0.9, 4, 4, "u", WOOD, ROOF_BROWN)


def farm_store(crop: str, grade: int) -> list[Prim]:
    """作物をしまう建物: 穀物はサイロ（機械化）と穀物ビン 3 基（近代化）、
    ほかは作業の建屋（綿繰り・加工）。"""
    if crop == "grain" and grade == 1:
        return [cylinder(0.14, 0.8, 0.075, 0, 20, cap="dome", cap_c=ROOF_SLATE)]
    if crop == "grain":
        return [
            prim
            for u, v in ((0.14, 0.72), (0.14, 0.88), (0.32, 0.8))
            for prim in (
                cylinder(u, v, 0.085, 0, 9, c=GRAIN_BIN),
                cone(u, v, 0.085, 3.5, 9, c=METAL),
            )
        ]
    if grade == 1:
        return [
            box(0.06, 0.64, 0.24, 0.94, 0, 9, WALL),
            gable(0.06, 0.64, 0.24, 0.94, 9, 4, "v", ROOF_TILE, WALL),
        ]
    return [
        box(0.06, 0.66, 0.42, 0.94, 0, 8, WALL),
        gable(0.06, 0.66, 0.42, 0.94, 8, 4, "u", ROOF_TILE, WALL),
    ]


def farm(grade: int, crop: str) -> list[Prim]:
    """農場（FM-50 の段階 grade、作物 crop）。

    手作業: 小さく区切った畑（作物の色がまちまち）、耕しただけの区画、庭（farm_yard）、木の家。
    機械化: 1 枚の大きな畑、トラクター（嗜好品は手で摘むのでなし）、作物の建物、鉄の農機庫、
    れんがの家。
    近代化（灌漑・改良品種）: 奥の用水路、青々とした畑、畑をまたぐ散水管（嗜好品は点滴の灌漑なので
    なし）、作物の建物、肥料のタンク、農機庫。
    """
    c, top, c2, top2, h, alt, alt_top = FARM_CROPS[crop]
    if grade == 0:
        return [
            *field(0.08, 0.08, 0.36, 0.34, 3, alt, h=h, top=alt_top),
            *field(0.4, 0.08, 0.66, 0.34, 3, c, "v", h, top),
            *field(0.7, 0.08, 0.92, 0.34, 2, alt, "v", h, alt_top),
            *field(0.08, 0.38, 0.36, 0.62, 3, c, "v", h, top),
            box(0.4, 0.38, 0.6, 0.6, 0, 0.8, SOIL),
            *farm_yard(crop),
            *house(0.66, 0.66, 0.86, 0.86, 5, 5, "v", WOOD, ROOF_BROWN),
        ]
    if grade == 1:
        return [
            *field(0.06, 0.06, 0.94, 0.56, 7, c, h=h, top=top),
            *(tractor(0.66, 0.2) if crop != "luxury_crop" else []),
            *farm_store(crop, 1),
            box(0.3, 0.64, 0.62, 0.9, 0, 6, METAL),
            gable(0.3, 0.64, 0.62, 0.9, 6, 4, "u", ROOF_STEEL, METAL),
            *house(0.72, 0.7, 0.9, 0.88, 5, 5, "v", BRICK, DARK),
        ]
    return [
        box(0.04, 0.04, 0.96, 0.1, 0, 0.6, CONCRETE, WATER),
        *field(0.06, 0.12, 0.94, 0.6, 8, c2, h=max(h, 1.6), top=top2),
        *(tiered(2, *pivot(0.36, 0.1, 0.9)) if crop != "luxury_crop" else []),
        *farm_store(crop, 2),
        cylinder(0.52, 0.78, 0.05, 0, 7, c=WHITE),
        box(0.66, 0.68, 0.92, 0.9, 0, 6, WALL),
        gable(0.66, 0.68, 0.92, 0.9, 6, 4, "u", ROOF_STEEL, WALL),
    ]


def car(u: float, v: float, c: str, z0: float = 0, along: str = "u") -> list[Prim]:
    """乗用車: 車体と、一回り小さい客室。(u, v) は足元の奥の角。"""
    du, dv = (0.09, 0.045) if along == "u" else (0.045, 0.09)
    cu, cv = (0.025, 0.006) if along == "u" else (0.006, 0.025)
    return [
        box(u, v, u + du, v + dv, z0, 2.2, c),
        box(u + cu, v + cv, u + du - cu, v + dv - cv, z0 + 2.2, 1.6, GLASS2, c),
    ]


def patrol_car(u: float, v: float, z0: float = 0) -> list[Prim]:
    """パトロールカー: 下が黒・上が白の車体、客室、屋根の赤い灯（u の向きに長い）。"""
    return [
        box(u, v, u + 0.13, v + 0.06, z0, 1.4, COAL),
        box(u, v, u + 0.13, v + 0.06, z0 + 1.4, 1.2, WHITE),
        box(u + 0.035, v + 0.008, u + 0.095, v + 0.052, z0 + 2.6, 1.8, GLASS2, WHITE),
        box(u + 0.055, v + 0.012, u + 0.075, v + 0.048, z0 + 4.4, 0.9, RED),
    ]


def windows(
    u0: float,
    v0: float,
    u1: float,
    v1: float,
    zs: list[float],
    h: float,
    counts: tuple[int, int],
    w: float = 0.045,
    c: str = "#6f8aa3",
) -> list[Prim]:
    """建物 (u0, v0)〜(u1, v1) の見える 2 面（左の側面と右の側面）に並べた窓。

    zs は窓の下の端の高さ（階ごと）、h は窓の高さ、
    counts は左の側面と右の側面の 1 階あたりの窓の数。
    """
    prims = []
    n_left, n_right = counts
    for z in zs:
        for i in range(n_left):
            uc = u0 + (i + 0.5) * (u1 - u0) / n_left
            prims.append(box(uc - w / 2, v1, uc + w / 2, v1 + 0.005, z, h, c))
        for i in range(n_right):
            vc = v0 + (i + 0.5) * (v1 - v0) / n_right
            prims.append(box(u1, vc - w / 2, u1 + 0.005, vc + w / 2, z, h, c))
    return prims


def pane_row(
    wall: str,
    fixed: float,
    a0: float,
    a1: float,
    zs: list[float],
    h: float,
    count: int,
    w: float,
    c: str,
) -> list[Prim]:
    """壁にぴったり貼った窓。壁の面と同じ平面の板 1 枚ずつで、厚みも上面もない。

    wall "v" は左の面（v = fixed、u の向きに並べる）、"u" は右の面（u = fixed、v の向きに並べる）。
    """
    prims = []
    f = fixed + 0.003
    for z in zs:
        for i in range(count):
            mid = a0 + (i + 0.5) * (a1 - a0) / count
            lo, hi = mid - w / 2, mid + w / 2
            if wall == "v":
                pts = [iso(lo, f, z), iso(hi, f, z), iso(hi, f, z + h), iso(lo, f, z + h)]
                prims.append(Prim((lo, fixed, hi, fixed + 0.004), z, [Face("left", c, pts)]))
            else:
                pts = [iso(f, lo, z), iso(f, hi, z), iso(f, hi, z + h), iso(f, lo, z + h)]
                prims.append(Prim((fixed, lo, fixed + 0.004, hi), z, [Face("right", c, pts)]))
    return prims


def awning(
    wall: str, fixed: float, a0: float, a1: float, z_wall: float, z_edge: float, out: float
) -> list[Prim]:
    """赤白の縞の日よけ。壁（fixed）の高さ z_wall から外へ out だけ張り出し、
    先が z_edge に下がる斜めの布と、先の縁の垂れ。壁に沿って a0〜a1 を 2 色の縞で分ける。"""
    n = max(1, round((a1 - a0) / 0.07))
    step = (a1 - a0) / n
    prims = []
    for i in range(n):
        x0, x1 = a0 + i * step, a0 + (i + 1) * step
        c = STRIPES[i % 2]
        if wall == "v":
            cloth = [iso(x0, fixed, z_wall), iso(x1, fixed, z_wall)]
            cloth += [iso(x1, fixed + out, z_edge), iso(x0, fixed + out, z_edge)]
            drop = [iso(x0, fixed + out, z_edge), iso(x1, fixed + out, z_edge)]
            drop += [iso(x1, fixed + out, z_edge - 1.3), iso(x0, fixed + out, z_edge - 1.3)]
            b = (x0, fixed, x1, fixed + out)
            slope, front = "slope_l", "left"
        else:
            cloth = [iso(fixed, x0, z_wall), iso(fixed, x1, z_wall)]
            cloth += [iso(fixed + out, x1, z_edge), iso(fixed + out, x0, z_edge)]
            drop = [iso(fixed + out, x0, z_edge), iso(fixed + out, x1, z_edge)]
            drop += [iso(fixed + out, x1, z_edge - 1.3), iso(fixed + out, x0, z_edge - 1.3)]
            b = (fixed, x0, fixed + out, x1)
            slope, front = "slope_r", "right"
        prims.append(Prim(b, z_edge - 1.3, [Face(slope, c, cloth), Face(front, c, drop)]))
    return prims


def plane_poly(
    wall: str,
    fixed: float,
    pts: list[tuple[float, float]],
    c: str,
    layer: int = 0,
    k: float | None = None,
) -> Prim:
    """壁の面に貼った平らな多角形。pts は (壁に沿った位置, 高さ)。layer が大きいほど上に重ねる。

    wall "v" は左の面（v = fixed、u に沿う）、"u" は右の面（u = fixed、v に沿う）。
    pane_row と同じ平面。k は明るさ（なければ面の向きで決まる。白い鳩のように、
    陰にしたくない絵に使う）。
    """
    f = fixed + 0.003
    along = [a for a, _ in pts]
    z0 = min(z for _, z in pts) + layer * 1000  # 重なる面は layer の順に描く
    if wall == "v":
        face = Face("left", c, [iso(a, f, z) for a, z in pts], k=k)
        return Prim((min(along), fixed, max(along), fixed + 0.004), z0, [face])
    face = Face("right", c, [iso(f, a, z) for a, z in pts], k=k)
    return Prim((fixed, min(along), fixed + 0.004, max(along)), z0, [face])


# 壁の面（斜めに見える面）に描く円の横幅: 面の上の 1 ピクセルは u・v の 1 / 32 / 1.12
PLANE_PX = 1 / 32 / 1.12


def px_poly(
    wall: str,
    fixed: float,
    a: float,
    z: float,
    pts: list[tuple[float, float]],
    c: str,
    layer: int = 0,
    s: float = 1.0,
    k: float | None = None,
) -> Prim:
    """壁の面の (a, z) を中心に、ピクセル単位の点列 pts（右が +x、上が +y）を s 倍して貼る。"""
    return plane_poly(wall, fixed, [(a + x * s * PLANE_PX, z + y * s) for x, y in pts], c, layer, k)


def ellipse_pts(
    a: float, z: float, r: float, n: int = 16, start: float = 0, end: float = 360
) -> list[tuple[float, float]]:
    """壁の面の (a, z) を中心にした半径 r ピクセルの円周の点（start〜end 度）。"""
    return [
        (a + r * PLANE_PX * math.cos(t), z + r * math.sin(t))
        for t in (math.radians(start + (end - start) * i / n) for i in range(n + 1))
    ]


def ring_plane(
    wall: str, fixed: float, a: float, z: float, r_out: float, r_in: float, c: str, n: int = 20
) -> list[Prim]:
    """壁の面に立つ輪（外の半径 r_out、内の半径 r_in、ピクセル）。台形に分けた板をつなぐ。"""
    prims = []
    for i in range(n):
        o0, o1 = ellipse_pts(a, z, r_out, 1, 360 * i / n, 360 * (i + 1) / n)
        i0, i1 = ellipse_pts(a, z, r_in, 1, 360 * i / n, 360 * (i + 1) / n)
        prims.append(plane_poly(wall, fixed, [o0, o1, i1, i0], c, 1))
    return prims


def arc_pts(
    ac: float, half: float, z_spring: float, z_crown: float, n: int = 10
) -> list[tuple[float, float]]:
    """アーチの輪郭の点: 中心 ac、半分の幅 half、起点の高さ z_spring、頂の高さ z_crown。"""
    return [
        (
            ac - half * math.cos(math.pi * i / n),
            z_spring + (z_crown - z_spring) * math.sin(math.pi * i / n),
        )
        for i in range(n + 1)
    ]


def holed_face(
    wall: str,
    fixed: float,
    a0: float,
    a1: float,
    z0: float,
    z1: float,
    hole: list[tuple[float, float]],
    c: str,
    shade: str,
) -> Face:
    """壁の面（a0〜a1、z0〜z1）の下の縁に、アーチの穴（hole の点列）をあけた 1 つの多角形。
    穴からは向こうが見える。"""
    pts = [(a0, z0), (hole[0][0], z0), *hole, (hole[-1][0], z0), (a1, z0), (a1, z1), (a0, z1)]
    if wall == "v":
        return Face(shade, c, [iso(a, fixed, z) for a, z in pts])
    return Face(shade, c, [iso(fixed, a, z) for a, z in pts])


def cog(wall: str, fixed: float, a: float, z: float, r: float, c: str, teeth: int = 8) -> Prim:
    """壁の面に貼った歯車（歯が teeth 個）。"""
    pts = []
    for i in range(teeth * 4):
        rr = r if (i // 2) % 2 == 0 else r * 0.74
        t = math.radians(360 * i / (teeth * 4))
        pts.append((a + rr * PLANE_PX * math.cos(t), z + rr * math.sin(t)))
    return plane_poly(wall, fixed, pts, c, 1)


def person(
    u: float,
    v: float,
    z0: float,
    h: float,
    c: str,
    legs_c: str | None = None,
    skin: str | None = None,
    coat: bool = False,
    cap: str | None = None,
    belt: str | None = None,
    boots: str | None = None,
) -> list[Prim]:
    """全身の像（v の増える向き、手前の左の面へ向かって立つ）。h は高さ（ピクセル）。

    丸い頭・首・肩の張った胸・細い腰・2 本の脚と足がそろう。skin は頭の色。
    腕は arm_down などで足す。
    coat は裾の長い外套（脚は裾の下に少しだけ見える）。
    """
    legs_c = legs_c or c
    skin = skin or c
    boots = boots or legs_c
    zl = z0 + h * 0.45  # 腰
    zw = z0 + h * 0.58  # 胸の下端
    zs = z0 + h * 0.8  # 肩
    if coat:
        parts = [
            box(u - 0.07, v - 0.036, u + 0.07, v + 0.036, z0 + h * 0.1, h * 0.4, c),
            box(u - 0.04, v - 0.03, u - 0.002, v + 0.03, z0 + 0.4, h * 0.1, legs_c),
            box(u + 0.002, v - 0.03, u + 0.04, v + 0.03, z0 + 0.4, h * 0.1, legs_c),
            box(u - 0.042, v - 0.03, u, v + 0.05, z0, 0.6, boots),
            box(u, v - 0.03, u + 0.042, v + 0.05, z0, 0.6, boots),
        ]
    else:
        parts = [
            box(u - 0.072, v - 0.03, u - 0.006, v + 0.03, z0 + 0.8, h * 0.45 - 0.8, legs_c),
            box(u + 0.006, v - 0.03, u + 0.072, v + 0.03, z0 + 0.8, h * 0.45 - 0.8, legs_c),
            box(u - 0.076, v - 0.03, u - 0.004, v + 0.052, z0, 0.9, boots),
            box(u + 0.004, v - 0.03, u + 0.076, v + 0.052, z0, 0.9, boots),
        ]
    parts += [
        box(u - 0.08, v - 0.036, u + 0.08, v + 0.036, zl, zw - zl, c),
        box(u - 0.108, v - 0.046, u + 0.108, v + 0.046, zw, zs - zw, c),
        box(u - 0.026, v - 0.022, u + 0.026, v + 0.022, zs, h * 0.04, skin),
        crown(u, v, zs + h * 0.03, h * 0.095, skin),
    ]
    if belt:
        parts.append(box(u - 0.083, v - 0.039, u + 0.083, v + 0.039, zl - 0.2, 1.1, belt))
    if cap:
        parts.append(
            box(u - 0.058, v - 0.048, u + 0.058, v + 0.058, zs + h * 0.185, h * 0.035, cap)
        )
        parts.append(box(u - 0.05, v - 0.04, u + 0.05, v + 0.04, zs + h * 0.22, h * 0.03, cap))
    return parts


def arm_down(
    u: float, v: float, z_sh: float, h: float, c: str, side: int, hand: str | None = None
) -> list[Prim]:
    """肩から垂らした腕と手。side は -1（u の小さい側）か 1。"""
    x = u + side * 0.128
    return [
        box(x - 0.02, v - 0.024, x + 0.02, v + 0.024, z_sh - h * 0.34, h * 0.36, c),
        box(x - 0.018, v - 0.02, x + 0.018, v + 0.02, z_sh - h * 0.4, h * 0.07, hand or c),
    ]


def facade(
    u0: float,
    v0: float,
    u1: float,
    v1: float,
    z_from: float,
    z_to: float,
    pitch: float,
    hh: float,
    nl: int,
    nr: int,
    c: str,
    w: float = 0.045,
    m: float = 0.035,
) -> list[Prim]:
    """建物の見える 2 面に、階ごとの窓の列（板）を貼る。z_from〜z_to は窓を置く高さの範囲で、
    建物の足元（または段の下の端）より下に出さない。
    nl・nr は左の面・右の面の 1 階あたりの窓の数。"""
    zs = [z_from + pitch * i for i in range(int((z_to - z_from - hh) / pitch) + 1)]
    # 窓どうしが重ならないよう、幅は 1 つぶんの間隔の 7 割まで
    wl = min(w, 0.7 * (u1 - u0 - 2 * m) / nl)
    wr = min(w, 0.7 * (v1 - v0 - 2 * m) / nr)
    return [
        *pane_row("v", v1, u0 + m, u1 - m, zs, hh, nl, wl, c),
        *pane_row("u", u1, v0 + m, v1 - m, zs, hh, nr, wr, c),
    ]


def band_facade(
    u0: float,
    v0: float,
    u1: float,
    v1: float,
    z_from: float,
    z_to: float,
    pitch: float,
    hh: float,
    c: str,
    m: float = 0.02,
) -> list[Prim]:
    """ガラス張りの高層の窓: 階ごとに 1 本の横長の板。"""
    zs = [z_from + pitch * i for i in range(int((z_to - z_from - hh) / pitch) + 1)]
    return [
        *pane_row("v", v1, u0 + m, u1 - m, zs, hh, 1, (u1 - u0) - 2 * m, c),
        *pane_row("u", u1, v0 + m, v1 - m, zs, hh, 1, (v1 - v0) - 2 * m, c),
    ]


def strut(
    a: tuple[float, float, float], b: tuple[float, float, float], w: float = 1.2, c: str = RED
) -> Prim:
    """斜めの細い部材（クレーンの控えなど）。

    a, b は両端の (u, v, z)、w は絵の上の太さ（ピクセル）。
    """
    (xa, ya), (xb, yb) = iso(*a), iso(*b)
    n = math.hypot(xb - xa, yb - ya) or 1.0
    dx, dy = -(yb - ya) / n * w / 2, (xb - xa) / n * w / 2
    pts = [(xa + dx, ya + dy), (xb + dx, yb + dy), (xb - dx, yb - dy), (xa - dx, ya - dy)]
    bounds = (min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))
    return Prim(bounds, min(a[2], b[2]), [Face("left", c, pts)])


def derrick(uc: float, vc: float, half: float, h: float, c: str = IRON) -> list[Prim]:
    """油井のやぐら: 4 本の脚が上ですぼまる鉄骨の塔と、途中の横の梁。"""

    def leg(su: int, sv: int, t: float) -> tuple[float, float, float]:
        k = half * (1 - 0.8 * t)
        return (uc + su * k, vc + sv * k, 1 + (h - 1) * t)

    corners = ((-1, -1), (1, -1), (1, 1), (-1, 1))
    prims = [strut(leg(su, sv, 0), leg(su, sv, 1), 1.0, c) for su, sv in corners]
    for t in (0.3, 0.6):
        for (su, sv), (tu, tv) in zip(corners, corners[1:] + corners[:1], strict=True):
            prims.append(strut(leg(su, sv, t), leg(tu, tv, t), 0.7, c))
    prims.append(box(uc - half * 0.3, vc - half * 0.3, uc + half * 0.3, vc + half * 0.3, h, 2, c))
    return prims


def pumpjack(u: float, v: float, c: str = COAL, weight: str = RED) -> list[Prim]:
    """首を振るポンプ（ポンプジャック）。u の向きに長く、u の大きい側に馬の頭の形の先。"""
    vm = v + 0.035
    return [
        box(u, v, u + 0.36, v + 0.07, 1, 1.5, IRON),
        box(u + 0.01, v + 0.01, u + 0.07, v + 0.06, 2.5, 7, weight),
        strut((u + 0.16, v + 0.005, 2.5), (u + 0.17, vm, 15), 1.0, c),
        strut((u + 0.16, v + 0.065, 2.5), (u + 0.17, vm, 15), 1.0, c),
        strut((u + 0.27, vm, 2.5), (u + 0.18, vm, 14), 0.8, c),
        strut((u + 0.02, vm, 13), (u + 0.32, vm, 16.5), 2.0, c),
        box(u + 0.3, v + 0.015, u + 0.36, v + 0.055, 10.5, 8, c),
        cylinder(u + 0.34, vm, 0.012, 2.5, 8, c=METAL),
    ]


def column(uc: float, vc: float, r: float, h: float, c: str = METAL) -> list[Prim]:
    """製油所の蒸留塔: 細長い円柱と、途中の足場の輪。"""
    rings = [cylinder(uc, vc, r * 1.45, 1 + h * t, 1.2, c=YELLOW) for t in (0.35, 0.7)]
    return [cylinder(uc, vc, r, 1, h, cap="dome", c=c), *rings]


def flame(uc: float, vc: float, z0: float, h: float, c: str = "#f08a24") -> Prim:
    """フレアスタックの先の炎（しずくの形）。"""
    x, y = iso(uc, vc, z0)
    pts = [(x, y), (x - 1.6, y - h * 0.35), (x - 0.3, y - h), (x + 1.6, y - h * 0.4)]
    return Prim((uc - 0.01, vc - 0.01, uc + 0.01, vc + 0.01), z0, [Face("top", c, pts)])


def cow(u: float, v: float, c: str, top: str | None = None) -> list[Prim]:
    """牛: 胴と頭の箱（u の向きを向く）。"""
    return [
        box(u, v, u + 0.09, v + 0.045, 1, 3, c, top),
        box(u + 0.09, v + 0.008, u + 0.12, v + 0.037, 2.5, 2.5, c, top),
    ]


def fence(u0: float, v0: float, u1: float, v1: float, z0: float = 1, c: str = WHITE) -> list[Prim]:
    """四角い囲いの柵: 角と途中の杭、横木 1 本。"""
    prims = []
    n = 6
    for i in range(n + 1):
        t = i / n
        u, v = u0 + (u1 - u0) * t, v0 + (v1 - v0) * t
        for pu, pv in ((u, v0), (u, v1), (u0, v), (u1, v)):
            prims.append(box(pu - 0.01, pv - 0.01, pu + 0.01, pv + 0.01, z0, 4, c))
    for a, b in (
        ((u0, v0), (u1, v0)),
        ((u0, v1), (u1, v1)),
        ((u0, v0), (u0, v1)),
        ((u1, v0), (u1, v1)),
    ):
        prims.append(strut((*a, z0 + 3), (*b, z0 + 3), 0.8, c))
    return prims


def dome(
    uc: float, vc: float, r: float, z0: float, h: float, c: str = COPPER, onion: bool = False
) -> Prim:
    """丸屋根: 足元の半径 r、高さ h ピクセル。

    onion で玉ねぎ形（足元より太くふくらみ、先がとがる）。
    """
    cx, yb, rx, ry = _ellipse(uc, vc, r, z0)
    top = yb - h
    faces = []
    for sign, shade, sweep in ((-1, "slope_l", 1), (1, "slope_r", 0)):
        x = cx + sign * rx
        if onion:
            c1, c2 = (cx + sign * rx * 1.6, yb - h * 0.4), (cx + sign * rx * 0.5, yb - h * 0.7)
        else:
            c1, c2 = (x, yb - h * 0.55), (cx + sign * rx * 0.55, top)
        d = _d("M", x, yb, "C", *c1, *c2, cx, top, "L", cx, yb + ry)
        d += " " + _d("A", rx, ry, 0, 0, sweep, x, yb, "Z")
        faces.append(Face(shade, c, path=d, ymin=top))
    return Prim((uc - r, vc - r, uc + r, vc + r), z0 + 0.1, faces)


def spire(uc: float, vc: float, r: float, z0: float, h: float, c: str = ROOF_SLATE) -> Prim:
    """細くとがった塔の先（円すい）。"""
    return cylinder(uc, vc, r, z0, h, r_top=0.002, c=c)


def flag(u: float, v: float, z0: float, h: float, c: str = RED, length: float = 0.07) -> list[Prim]:
    """旗: 細い旗ざおと、u の向きにはためく布（左の側面が見える）。"""
    return [
        cylinder(u, v, 0.005, z0, h, c=METAL),
        box(u + 0.005, v - 0.003, u + 0.005 + length, v + 0.003, z0 + h - 4.5, 4, c),
    ]


def statue(u: float, v: float, z0: float, h: float, c: str = "#7a6640") -> list[Prim]:
    """人の像: 胴（上が細い円柱）と頭、上げた右腕。h は像の高さ（台座は別）。"""
    return [
        cylinder(u, v, 0.03, z0, h * 0.84, r_top=0.021, c=c),
        box(u + 0.016, v - 0.006, u + 0.032, v + 0.006, z0 + h * 0.55, h * 0.45, c),
        crown(u, v, z0 + h * 0.82, h * 0.08, c),
    ]


def crenels(u0: float, v0: float, u1: float, v1: float, z0: float, c: str) -> list[Prim]:
    """城壁の上の凸凹（狭間）。(u0, v0)〜(u1, v1) の細長い壁の上に、長い向きに並べる。"""
    along_u = (u1 - u0) >= (v1 - v0)
    a0, a1 = (u0, u1) if along_u else (v0, v1)
    n = max(1, round((a1 - a0) / 0.06))
    step = (a1 - a0) / n
    prims = []
    for i in range(n):
        a = a0 + i * step + step * 0.2
        if along_u:
            prims.append(box(a, v0, a + step * 0.5, v1, z0, 1.6, c))
        else:
            prims.append(box(u0, a, u1, a + step * 0.5, z0, 1.6, c))
    return prims


def banners(
    u0: float, u1: float, v: float, z0: float, h: float, n: int, c: str = RED
) -> list[Prim]:
    """建物の正面（左の側面、v の位置）に縦に垂らした布を n 枚。"""
    step = (u1 - u0) / n
    return [
        box(u0 + (i + 0.3) * step, v, u0 + (i + 0.7) * step, v + 0.005, z0, h, c) for i in range(n)
    ]


def ground(c: str) -> Prim:
    """地形の上面: マスのひし形いっぱいの平らな面。縁は隣のマスへ少しにじませる。"""
    pts = [iso(0, 0, 0), iso(1, 0, 0), iso(1, 1, 0), iso(0, 1, 0)]
    return Prim((0, 0, 1, 1), -2, [Face("top", c, pts, bleed=0.6)])


def patch(points: list[tuple[float, float]], c: str, z: float = 0) -> Prim:
    """地面の上の模様（草むら・砂・波など）や、高さ z の水面。points はマスの中の (u, v) の並び。"""
    us, vs = [u for u, _ in points], [v for _, v in points]
    pts = [iso(u, v, z) for u, v in points]
    return Prim((min(us), min(vs), max(us), max(vs)), -1 if z == 0 else 0, [Face("top", c, pts)])


def wave(u: float, v: float, length: float, c: str, w: float = 0.022) -> Prim:
    """波の筋: u の向きの細い帯で、両端を細くする。"""
    return patch(
        [(u, v), (u + length * 0.3, v - w / 2), (u + length, v), (u + length * 0.7, v + w / 2)], c
    )


def crown(uc: float, vc: float, z0: float, r: float, c: str = "#4f9a42") -> Prim:
    """広葉樹の丸い葉のかたまり（半径 r ピクセルの円を左右で塗り分ける）。下の端が (uc, vc, z0)。"""
    x, yb = iso(uc, vc, z0)
    cy = yb - r
    faces = []
    for shade, sweep in (("slope_l", 0), ("slope_r", 1)):
        d = _d("M", x, cy - r, "A", r, r, 0, 0, sweep, x, cy + r, "Z")
        faces.append(Face(shade, c, path=d, ymin=cy - r))
    ru = r / (TILE_W / 2 * math.sqrt(2))
    return Prim((uc - ru, vc - ru, uc + ru, vc + ru), z0 + 0.3, faces)


def broadleaf(uc: float, vc: float, r: float, h: float, z: float = 0) -> list[Prim]:
    """広葉樹: 短い幹と丸い葉。r は葉の半径（ピクセル）、h は木の高さ（ピクセル）、
    z は根元の高さ（台の上に植えるとき）。"""
    return [cylinder(uc, vc, 0.015, z, h - 2 * r + 1, c=TRUNK), crown(uc, vc, z + h - 2 * r, r)]


# 山の帯の色（足元から上へ）。雪をかぶるのは高い峰だけ
MOUNTAIN_ROCK = ["#a29279", "#aa9c88", "#b0a493"]
# 緑の山: 裾は森、中ほどは草地、頂の近くだけ岩
MOUNTAIN_GREEN = ["#4f8c3e", "#5d9a4a", "#86a062", "#a89e88"]
GREEN_PROFILE = [(1.0, 0.0), (0.76, 0.24), (0.5, 0.54), (0.22, 0.83)]

# 岩山の面の明るさ: 0.6 + 0.47 × (光の向き・面の向き)。光は左上から来るので、
# 左を向いた斜面が明るく、右を向いた斜面が暗い（平らな面 1.0、急な斜面で左 0.94・右 0.67 ほど）
LIGHT = (-0.45, 0.25, 0.86)
VIEW = (0.612, 0.612, 0.5)  # 見る人のほうの向き（u, v, z）


def _world(u: float, v: float, z: float) -> tuple[float, float, float]:
    """マスの中の位置と高さ → 長さをそろえた3次元の位置（マスの一辺がおよそ 45 ピクセル）。"""
    return u * 45.25, v * 45.25, z / 0.866


def _normal(pts: list[tuple[float, float, float]]) -> tuple[float, float, float]:
    a, b, c = (_world(*p) for p in pts[:3])
    ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
    vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
    n = (uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx)
    length = math.sqrt(sum(x * x for x in n)) or 1.0
    return n[0] / length, n[1] / length, n[2] / length


def massif(
    rings: list[list[tuple[float, float, float]]],
    apex: tuple[float, float, float],
    bands: list[str],
) -> Prim:
    """岩山: 足元から上へ重ねた輪と頂をつないだ多面体。

    rings は下から順の輪で、どれも同じ数の点 (u, v, z) を、上から見て同じ向きに並べる
    （ring で作る）。bands は輪と輪のあいだの帯の色で、最後は頂までの色（雪など）。
    面ごとに向きで明るさを変え、見えない向きの面は描かない。
    """
    tris = []
    n = len(rings[0])
    for k, color in enumerate(bands):
        lo = rings[k]
        for i in range(n):
            j = (i + 1) % n
            if k + 1 < len(rings):
                hi = rings[k + 1]
                tris += [((lo[i], lo[j], hi[j]), color), ((lo[i], hi[j], hi[i]), color)]
            else:
                tris.append(((lo[i], lo[j], apex), color))
    cu = sum(p[0] for p in rings[0]) / n
    cv = sum(p[1] for p in rings[0]) / n
    faces = []
    for pts, color in tris:
        nu, nv, nz = _normal(list(pts))
        mu = sum(p[0] for p in pts) / 3 - cu
        mv = sum(p[1] for p in pts) / 3 - cv
        if nu * mu + nv * mv + nz * 0.3 < 0:  # 外を向くようにそろえる
            nu, nv, nz = -nu, -nv, -nz
        if nu * VIEW[0] + nv * VIEW[1] + nz * VIEW[2] <= 0:
            continue
        k = min(1.0, 0.6 + 0.47 * max(0.0, nu * LIGHT[0] + nv * LIGHT[1] + nz * LIGHT[2]))
        depth = sum(sum(a * b for a, b in zip(_world(*p), VIEW, strict=True)) for p in pts)
        faces.append((depth, Face("top", color, [iso(*p) for p in pts], k=round(k, 3))))
    faces.sort(key=lambda f: f[0])
    us, vs = [p[0] for p in rings[0]], [p[1] for p in rings[0]]
    z0 = min(p[2] for p in rings[0])
    return Prim((min(us), min(vs), max(us), max(vs)), z0, [f for _, f in faces])


# 峰の輪の大きさと高さ（足元を 1 とした割合）。裾は広くゆるく、頂に近いほど急にする
PEAK_PROFILE = [(1.0, 0.0), (0.58, 0.4), (0.25, 0.76)]


def peak(
    uc: float,
    vc: float,
    h: float,
    r: float,
    shape: list[float],
    bands: list[str],
    lean: tuple[float, float] = (0.0, 0.0),
    turn: float = 0.0,
    z0: float = 0.0,
    profile: list[tuple[float, float]] | None = None,
) -> Prim:
    """山の峰 1 つ: 足元の半径 r（マスの一辺に対する割合）、高さ h ピクセル。

    shape は角ごとの出っ張り（1 がふつう）で、その数が輪の角の数になる。bands は下から順の帯の色で、
    数は PEAK_PROFILE の輪の数まで（少なければ下の輪だけ使う）。頂は lean の向きへ寄せる。
    z0 は足元の高さ（水面から出る岩など）。profile は輪の大きさと高さ（なければ PEAK_PROFILE）。
    """
    rings = []
    for k, (rk, zk) in enumerate((profile or PEAK_PROFILE)[: len(bands)]):
        t = 1 - rk
        rr = [r * rk * s for s in shape]
        zs = [z0 + h * zk * (0.85 + 0.15 * s) for s in shape]
        rings.append(ring(uc + lean[0] * t, vc + lean[1] * t, rr, zs, turn + 0.3 * k))
    return massif(rings, (uc + lean[0], vc + lean[1], z0 + h), bands)


def ring(
    uc: float, vc: float, radii: list[float], z: float | list[float] = 0.0, turn: float = 0.0
) -> list[tuple[float, float, float]]:
    """(uc, vc) のまわりに、上から見て時計回りに並べた点 (u, v, z)。radii の数だけ点を置く。"""
    n = len(radii)
    zs = z if isinstance(z, list) else [z] * n
    pts = []
    for i, r in enumerate(radii):
        a = turn + 2 * math.pi * i / n
        pts.append((uc + r * math.cos(a), vc + r * math.sin(a), zs[i]))
    return pts


def arch_dam(
    cu: float, cv: float, r: float, a0: float, a1: float, h: float, n: int = 10
) -> list[Prim]:
    """アーチダム: 手前（下流）の (cu, cv) を中心に半径 r の弧を、角度 a0〜a1（度。0 が u の向き、
    90 が v の向き）で描く高さ h の壁と、天端の道、真ん中の放流の白い筋。
    壁は奥の湖のほうへふくらむ。
    """

    def at(a: float, rr: float, z: float) -> tuple[float, float]:
        t = math.radians(a)
        return iso(cu + rr * math.cos(t), cv + rr * math.sin(t), z)

    step = (a1 - a0) / n
    faces = []
    for i in range(n):
        b0, b1 = a0 + i * step, a0 + (i + 1) * step
        # 壁は中心を向く。明るさは u の向き（右の側面）0.66 から v の向き（左の側面）0.82 へ
        k = 0.66 + 0.16 * min(1.0, max(0.0, ((b0 + b1) / 2 - 180) / 90))
        wall = [at(b0, r, 0), at(b1, r, 0), at(b1, r, h), at(b0, r, h)]
        faces.append(Face("top", CONCRETE, wall, k=round(k, 3)))
    crest = [at(a0 + i * step, r, h) for i in range(n + 1)]
    crest += [at(a1 - i * step, r + 0.04, h) for i in range(n + 1)]
    faces.append(Face("top", PAVEMENT, crest))
    mid = (a0 + a1) / 2
    spill = [at(mid - 3, r - 0.004, 0), at(mid + 3, r - 0.004, 0)]
    spill += [at(mid + 3, r - 0.004, h - 1), at(mid - 3, r - 0.004, h - 1)]
    faces.append(Face("top", "#dbe9f1", spill, k=0.95))
    us = [
        cu + rr * math.cos(math.radians(a0 + i * step))
        for i in range(n + 1)
        for rr in (r, r + 0.04)
    ]
    vs = [
        cv + rr * math.sin(math.radians(a0 + i * step))
        for i in range(n + 1)
        for rr in (r, r + 0.04)
    ]
    return [Prim((min(us), min(vs), max(us), max(vs)), 0, faces)]


def cliff(a: tuple[float, float], b: tuple[float, float], h: float, c: str = ROCK) -> Prim:
    """a から b への線に立つ高さ h の崖（手前を向く面）。左の側面ほど明るく、右の側面ほど暗い。"""
    du, dv = b[0] - a[0], b[1] - a[1]
    nu, nv = dv, -du  # 線の右手（手前）の向き
    length = math.hypot(nu, nv) or 1.0
    k = 0.66 + 0.16 * max(0.0, nv / length) if nu >= 0 else 0.82
    pts = [iso(*a, 0), iso(*b, 0), iso(*b, h), iso(*a, h)]
    us, vs = (a[0], b[0]), (a[1], b[1])
    return Prim((min(us), min(vs), max(us), max(vs)), 0, [Face("top", c, pts, k=round(k, 3))])


def crag(u0: float, v0: float, u1: float, v1: float, h: float, c: str = ROCK) -> Prim:
    """岩山の峰: 四角すい（手前の 2 面だけ見える）。"""
    return hip(u0, v0, u1, v1, 0, h, c)


# 水力発電所のアーチダム（手前の (0.96, 0.96) を中心に半径 0.58 の弧）と、その奥のダム湖
DAM = (0.96, 0.96, 0.58, 186, 264)
LAKE = [
    *[
        (0.96 + 0.6 * math.cos(math.radians(a)), 0.96 + 0.6 * math.sin(math.radians(a)))
        for a in range(186, 265, 13)
    ],
    (0.86, 0.0),
    (0.0, 0.0),
    (0.0, 0.86),
]

# --- 形の一覧 ----------------------------------------------------------------

SHAPES: dict[str, list[Prim]] = {
    # 地形。上面のひし形と、そこから上に出る木や岩だけを描く（側面の崖はコードが色で描く）。
    # 地の色は theme.yaml の terrain の top と同じにして、小さな地図や隣のマスとそろえる
    "terrain/sea": [
        ground("#2f6db5"),
        wave(0.18, 0.3, 0.2, "#4580c2"),
        wave(0.55, 0.22, 0.16, "#4580c2"),
        wave(0.42, 0.58, 0.22, "#4580c2"),
        wave(0.2, 0.78, 0.14, "#4580c2"),
        wave(0.7, 0.72, 0.16, "#4580c2"),
    ],
    "terrain/shallows": [
        # 透けて見える砂の底（明るい斑）と、さざ波
        ground("#5b9bd5"),
        patch([(0.24, 0.3), (0.42, 0.2), (0.58, 0.26), (0.5, 0.38), (0.3, 0.42)], "#63a2d9"),
        patch([(0.52, 0.66), (0.7, 0.58), (0.82, 0.66), (0.7, 0.78), (0.56, 0.76)], "#63a2d9"),
        wave(0.16, 0.62, 0.18, "#7ab3e1"),
        wave(0.62, 0.38, 0.16, "#7ab3e1"),
        wave(0.36, 0.84, 0.12, "#7ab3e1"),
    ],
    "terrain/plain": [
        ground("#8cc163"),
        patch([(0.2, 0.3), (0.34, 0.24), (0.44, 0.34), (0.32, 0.42)], "#93c76b"),
        patch([(0.58, 0.62), (0.72, 0.56), (0.8, 0.68), (0.66, 0.74)], "#93c76b"),
        patch([(0.62, 0.22), (0.7, 0.2), (0.74, 0.28), (0.66, 0.3)], "#84b85c"),
        patch([(0.24, 0.7), (0.32, 0.66), (0.36, 0.74), (0.28, 0.78)], "#84b85c"),
    ],
    "terrain/forest": [
        ground("#3f8a3a"),
        patch([(0.3, 0.4), (0.5, 0.32), (0.66, 0.5), (0.46, 0.62)], "#38803a"),
        *tree(0.22, 0.24, 0.09, 18),
        *broadleaf(0.55, 0.18, 4.5, 13),
        *tree(0.42, 0.42, 0.1, 20),
        *broadleaf(0.2, 0.56, 4.5, 13),
        *tree(0.75, 0.42, 0.09, 17),
        *broadleaf(0.58, 0.66, 5, 14),
        *tree(0.36, 0.76, 0.09, 17),
        *tree(0.8, 0.78, 0.08, 15),
    ],
    "terrain/mountain": [
        # 裾が森の緑の山。高い峰と、右手前へ下る低い峰。頂の近くだけ岩が出る。
        # 地面は平地と同じ高さで、隣の平地とつながる草の色
        ground("#8cc163"),
        patch([(0.62, 0.84), (0.8, 0.78), (0.9, 0.9), (0.74, 0.96)], "#84b85c"),
        peak(
            0.44,
            0.42,
            36,
            0.44,
            [1, 0.9, 1, 0.86, 1.04, 0.9, 1, 0.88, 1.02, 0.92],
            MOUNTAIN_GREEN,
            (-0.02, -0.03),
            0.2,
            profile=GREEN_PROFILE,
        ),
        peak(
            0.74,
            0.66,
            19,
            0.24,
            [1, 0.88, 1.04, 0.9, 1, 0.92, 0.96, 0.9],
            MOUNTAIN_GREEN[:3],
            (0.0, -0.01),
            0.5,
            profile=GREEN_PROFILE,
        ),
        peak(
            0.24,
            0.78,
            12,
            0.18,
            [1, 0.9, 1.04, 0.88, 1, 0.92, 0.96],
            MOUNTAIN_GREEN[:3],
            (0.0, 0.0),
            0.1,
            profile=GREEN_PROFILE,
        ),
        *tree(0.9, 0.42, 0.06, 11),
        *tree(0.56, 0.9, 0.06, 10),
    ],
    # 地形の差分絵（terrain/<地形>@v<番号>）。地図はマスの座標から決定的に 1 つ選ぶ
    # （renderer.js の terrainSprite）。地の色と部品は名前のままの絵とそろえ、模様の置き方や
    # 木・峰の組み合わせだけを変える。番号は 2 からで、@v3 まで（上限）
    "terrain/plain@v2": [
        ground("#8cc163"),
        patch([(0.3, 0.18), (0.44, 0.12), (0.52, 0.22), (0.4, 0.3)], "#93c76b"),
        patch([(0.12, 0.44), (0.24, 0.38), (0.3, 0.48), (0.2, 0.54)], "#84b85c"),
        patch([(0.56, 0.44), (0.68, 0.38), (0.76, 0.48), (0.64, 0.54)], "#93c76b"),
        patch([(0.36, 0.66), (0.48, 0.6), (0.54, 0.7), (0.42, 0.76)], "#84b85c"),
        patch([(0.7, 0.76), (0.78, 0.72), (0.82, 0.79), (0.74, 0.83)], "#93c76b"),
    ],
    "terrain/plain@v3": [
        ground("#8cc163"),
        patch([(0.16, 0.24), (0.36, 0.16), (0.46, 0.3), (0.28, 0.4)], "#84b85c"),
        patch([(0.5, 0.52), (0.68, 0.46), (0.78, 0.6), (0.6, 0.68)], "#93c76b"),
        patch([(0.22, 0.64), (0.34, 0.6), (0.38, 0.7), (0.28, 0.75)], "#93c76b"),
    ],
    "terrain/forest@v2": [
        # 針葉樹の多い森
        ground("#3f8a3a"),
        patch([(0.36, 0.36), (0.56, 0.3), (0.68, 0.46), (0.5, 0.56)], "#38803a"),
        *tree(0.3, 0.2, 0.09, 17),
        *tree(0.62, 0.26, 0.1, 19),
        *broadleaf(0.82, 0.34, 4.5, 13),
        *tree(0.18, 0.48, 0.1, 20),
        *tree(0.48, 0.52, 0.09, 16),
        *broadleaf(0.3, 0.7, 5, 14),
        *tree(0.68, 0.72, 0.09, 18),
        *tree(0.86, 0.62, 0.08, 14),
    ],
    "terrain/forest@v3": [
        # 広葉樹の多い森
        ground("#3f8a3a"),
        patch([(0.24, 0.44), (0.44, 0.36), (0.58, 0.52), (0.4, 0.62)], "#38803a"),
        *broadleaf(0.26, 0.22, 5, 14),
        *tree(0.58, 0.2, 0.09, 17),
        *broadleaf(0.8, 0.4, 4.5, 13),
        *tree(0.34, 0.48, 0.1, 19),
        *broadleaf(0.62, 0.58, 5, 15),
        *broadleaf(0.18, 0.74, 4.5, 13),
        *tree(0.82, 0.8, 0.08, 15),
    ],
    "terrain/mountain@v2": [
        # 峰が 2 つ並ぶ山。主峰は左寄りで、右手前に少し低い峰
        ground("#8cc163"),
        patch([(0.14, 0.82), (0.3, 0.76), (0.38, 0.88), (0.22, 0.94)], "#84b85c"),
        peak(
            0.36,
            0.44,
            33,
            0.42,
            [1, 0.92, 1.02, 0.88, 1, 0.94, 1, 0.9, 1.04, 0.92],
            MOUNTAIN_GREEN,
            (-0.02, -0.02),
            0.35,
            profile=GREEN_PROFILE,
        ),
        peak(
            0.72,
            0.6,
            21,
            0.26,
            [1, 0.9, 1, 0.94, 0.88, 1.02, 0.92, 1],
            MOUNTAIN_GREEN[:3],
            (0.01, -0.01),
            0.15,
            profile=GREEN_PROFILE,
        ),
        *tree(0.88, 0.36, 0.06, 10),
        *tree(0.14, 0.6, 0.06, 11),
    ],
    "terrain/mountain@v3": [
        # 高い峰が 1 つそびえる山。左の手前に低い前山
        ground("#8cc163"),
        patch([(0.66, 0.86), (0.82, 0.8), (0.9, 0.9), (0.76, 0.96)], "#84b85c"),
        peak(
            0.52,
            0.46,
            40,
            0.48,
            [1, 0.9, 1.04, 0.92, 1, 0.88, 1.02, 0.94, 1, 0.9],
            MOUNTAIN_GREEN,
            (0.02, -0.03),
            0.55,
            profile=GREEN_PROFILE,
        ),
        peak(
            0.18,
            0.72,
            11,
            0.16,
            [1, 0.94, 0.9, 1.02, 0.92, 1, 0.88],
            MOUNTAIN_GREEN[:3],
            (0.0, 0.0),
            0.3,
            profile=GREEN_PROFILE,
        ),
        *tree(0.84, 0.5, 0.06, 10),
        *tree(0.4, 0.92, 0.06, 10),
    ],
    "facility/lumber_camp": [
        *tree(0.25, 0.22, 0.1, 30),
        *tree(0.5, 0.15, 0.09, 26),
        *tree(0.18, 0.5, 0.09, 24),
        *house(0.5, 0.45, 0.85, 0.8, 9, 6, "u", WOOD, ROOF_SLATE),
        *[box(0.15, 0.68 + i * 0.07, 0.42, 0.74 + i * 0.07, 0, 4, "#b08350") for i in range(3)],
    ],
    "facility/quarry": [
        # 奥から手前へ段々に切り下げた石の崖と、切り出した石・砂利の山・砕石の小屋
        box(0.08, 0.08, 0.92, 0.3, 0, 24, ROCK, STONE),
        box(0.08, 0.3, 0.92, 0.46, 0, 14, ROCK, STONE),
        box(0.08, 0.46, 0.55, 0.6, 0, 6, ROCK, STONE),
        *[box(u, 0.7, u + 0.1, 0.8, 0, 4, STONE, WHITE) for u in (0.12, 0.26)],
        box(0.18, 0.8, 0.28, 0.9, 0, 4, STONE, WHITE),
        cone(0.48, 0.78, 0.1, 8, c="#b3ab9d"),
        box(0.66, 0.55, 0.9, 0.76, 0, 12, METAL, ROOF_STEEL),
        box(0.66, 0.76, 0.9, 0.9, 0, 3, CONCRETE),
    ],
    "facility/hydro_power_plant": [
        # 岩山の谷をせき止めたアーチダム。奥に崖に囲まれたダム湖、ダムの正面に放流の白い筋、
        # 足元に発電所と川
        patch(LAKE, WATER, 17),
        cliff((0.0, 0.86), LAKE[0], 17, "#8e7f6a"),
        cliff(LAKE[len(LAKE) - 4], (0.86, 0.0), 17, "#8e7f6a"),
        peak(
            0.2, 0.2, 9, 0.2, [1, 0.7, 1.05, 0.75, 1, 0.8, 0.9], MOUNTAIN_ROCK, (0.0, 0.0), 0.2, 17
        ),
        *arch_dam(*DAM, 20),
        peak(
            0.88,
            0.36,
            22,
            0.16,
            [1, 0.7, 1.05, 0.75, 1, 0.8, 0.95],
            MOUNTAIN_ROCK,
            (0.03, -0.04),
            0.5,
            0.5,
        ),
        peak(
            0.36,
            0.88,
            20,
            0.16,
            [1, 0.75, 1.05, 0.7, 1, 0.8],
            MOUNTAIN_ROCK,
            (-0.04, 0.03),
            0.1,
            0.5,
        ),
        patch([(0.58, 0.62), (0.62, 0.58), (1.0, 0.94), (0.94, 1.0)], WATER),
        box(0.8, 0.62, 0.94, 0.76, 0, 8, WALL, ROOF_SLATE),
        *[box(u, 0.86, u + 0.025, 0.885, 0, 8, METAL) for u in (0.62, 0.72)],
        box(0.61, 0.86, 0.755, 0.885, 8, 1, METAL),
    ],
    "facility/government_office": [
        # 白い石の庁舎: 窓の列、前の柱廊（4 本の柱と三角の破風）、軒の帯、銅の丸屋根の中央棟
        box(0.1, 0.25, 0.9, 0.75, 0, 17, WHITE, "#d9d4c8"),
        *pane_row("v", 0.75, 0.12, 0.3, [3.8, 9, 13.4], 2.8, 2, 0.05, GOV_GLASS),
        *pane_row("v", 0.75, 0.7, 0.88, [3.8, 9, 13.4], 2.8, 2, 0.05, GOV_GLASS),
        *pane_row("u", 0.9, 0.27, 0.73, [3.8, 9, 13.4], 2.8, 5, 0.05, GOV_GLASS),
        box(0.09, 0.24, 0.91, 0.76, 17, 1.4, CREAM, "#f1e9d6"),
        box(0.35, 0.3, 0.65, 0.7, 18.4, 5.6, WHITE),
        *pane_row("v", 0.7, 0.4, 0.6, [20], 2.4, 3, 0.04, GOV_GLASS),
        cylinder(0.5, 0.5, 0.13, 24, 6, cap="dome", c=WHITE, cap_c=COPPER),
        box(0.1, 0.75, 0.9, 0.86, 0, 3, CONCRETE),
        box(0.3, 0.86, 0.7, 0.92, 0, 1.4, CONCRETE, PAVEMENT),
        *[cylinder(u, 0.82, 0.022, 3, 12.4, c=WHITE) for u in (0.34, 0.447, 0.553, 0.66)],
        box(0.3, 0.76, 0.7, 0.88, 15.4, 1.6, CREAM, "#f1e9d6"),
        gable(0.3, 0.76, 0.7, 0.88, 17, 4, "v", CONCRETE, WHITE),
    ],
    # フェーズ3-2 の油井・製油所・アルミ精錬所・繊維工場・牧場・自動車工場
    "facility/oil_well": [
        # 砂利の敷地、鉄骨のやぐら、首を振るポンプ、原油のタンク 2 基
        box(0.08, 0.08, 0.92, 0.92, 0, 1, "#a99d84"),
        *derrick(0.3, 0.3, 0.15, 46),
        box(0.18, 0.18, 0.42, 0.42, 1, 3, IRON, "#6b655e"),
        *pumpjack(0.5, 0.56),
        *[cylinder(u, v, 0.09, 1, 10, c="#d7d2c6") for u, v in ((0.2, 0.62), (0.22, 0.82))],
    ],
    "facility/aluminium_smelter": [
        # 電解炉の長い建屋 2 棟（屋根に換気の越屋根）、アルミナのサイロ 2 基、変電所、地金の山
        box(0.06, 0.06, 0.94, 0.94, 0, 1, CONCRETE, PAVEMENT),
        *[
            prim
            for v in (0.1, 0.34)
            for prim in (
                box(0.08, v, 0.92, v + 0.18, 1, 14, "#cfd5da", ROOF_STEEL),
                box(0.08, v + 0.06, 0.92, v + 0.12, 15, 4, "#e4e8eb", "#8f9aa4"),
            )
        ],
        *[cylinder(u, 0.74, 0.075, 1, 28, c="#e2e5e8") for u in (0.18, 0.36)],
        *[box(u, 0.64, u + 0.08, 0.72, 1, 6, DARK) for u in (0.58, 0.74)],
        *[box(u, 0.84, u + 0.02, 0.86, 1, 22, METAL) for u in (0.56, 0.86)],
        box(0.56, 0.84, 0.88, 0.86, 21, 2, METAL),
        *[
            box(u, 0.84, u + 0.1, 0.92, z, 2, "#e8ecef", WHITE)
            for u in (0.12, 0.26)
            for z in (1, 3)
        ],
    ],
    "facility/ranch": [
        # 柵で囲った牧草地、赤い牛舎、干し草のロール、牛
        box(0.06, 0.06, 0.94, 0.94, 0, 1, "#a8c46a"),
        *house(0.12, 0.12, 0.42, 0.4, 10, 7, "v", "#b4483a", ROOF_SLATE),
        *[
            cylinder(u, v, 0.035, 1, 3.5, c=CROP)
            for u, v in ((0.56, 0.16), (0.64, 0.16), (0.6, 0.24))
        ],
        *cow(0.5, 0.42, "#7a4a2b"),
        *cow(0.24, 0.58, WHITE, "#2d2b29"),
        *cow(0.6, 0.66, "#2d2b29"),
        *cow(0.36, 0.76, "#7a4a2b"),
        *fence(0.08, 0.08, 0.92, 0.92),
    ],
    # 回7 後半の自動車部品工場
    # フェーズ3-4 の警察署
    "facility/police": [
        # 3 階建ての白い庁舎に青い帯と金の記章、入口のひさしに赤い灯、屋上の無線のアンテナ、
        # 右の駐車場にパトロールカー 3 台、前の広場に木
        box(0.08, 0.08, 0.62, 0.92, 0, 0.6, CONCRETE, PAVEMENT),
        box(0.62, 0.08, 0.92, 0.92, 0, 0.6, "#6d7177"),
        box(0.14, 0.12, 0.58, 0.56, 0.6, 1.6, POLICE_BLUE),
        box(0.14, 0.12, 0.58, 0.56, 2.2, 19.8, "#eceae4", "#cfd3d8"),
        # 窓は壁にぴったり貼った板。1 階の正面は入口のひさしをよけて両端の 2 つだけ
        *pane_row("v", 0.56, 0.14, 0.228, [4], 3.2, 1, 0.05, POLICE_GLASS),
        *pane_row("v", 0.56, 0.492, 0.58, [4], 3.2, 1, 0.05, POLICE_GLASS),
        *pane_row("v", 0.56, 0.14, 0.58, [10.5, 17], 3.2, 5, 0.05, POLICE_GLASS),
        *pane_row("u", 0.58, 0.12, 0.56, [4, 10.5, 17], 3.2, 5, 0.05, POLICE_GLASS),
        box(0.135, 0.115, 0.585, 0.565, 21.5, 3, POLICE_BLUE, "#cfd3d8"),
        box(0.35, 0.565, 0.38, 0.57, 22, 2, YELLOW),
        box(0.36, 0.16, 0.52, 0.3, 24.5, 4, "#eceae4", "#cfd3d8"),
        cylinder(0.22, 0.22, 0.01, 24.5, 12, c=METAL),
        box(0.18, 0.215, 0.26, 0.225, 32, 0.8, METAL),
        cylinder(0.22, 0.22, 0.013, 36.5, 1.4, c=RED),
        box(0.3, 0.56, 0.42, 0.565, 0.6, 5, "#4a5866"),
        *[cylinder(u, 0.66, 0.008, 0.6, 6, c=WHITE) for u in (0.28, 0.44)],
        box(0.26, 0.56, 0.46, 0.68, 6.6, 1.2, POLICE_BLUE, WHITE),
        cylinder(0.36, 0.675, 0.016, 7.8, 2, cap="dome", c=RED),
        *patrol_car(0.72, 0.34, 0.6),
        *patrol_car(0.72, 0.5, 0.6),
        *patrol_car(0.72, 0.66, 0.6),
        *broadleaf(0.16, 0.8, 3.5, 10),
        *broadleaf(0.52, 0.84, 3.5, 10),
    ],
    # 首都の建物。政治の仕組みの建物（議事堂・首相官邸・党本部）と元首の建物（王宮・大統領府）の
    # 組み合わせごとに 1 枚。実在の建物の雰囲気だけを借り、そっくりには描かない
    "capital/parliament-palace": [
        # 民主制 × 君主制: 縦の筋の多い石の議事堂、端に時計塔、反対の端に四角い塔
        # （国旗は描画側で塔の上に立てる。絵の中の赤い旗は 12-04 にやめた）
        box(0.06, 0.06, 0.94, 0.94, 0, 0.6, CONCRETE, PAVEMENT),
        box(0.1, 0.7, 0.62, 0.92, 0.6, 0.3, "#7fb35a"),
        box(0.14, 0.28, 0.84, 0.6, 0.6, 14, GOTHIC_STONE, GOTHIC_STONE),
        gable(0.14, 0.28, 0.84, 0.6, 14.6, 6, "u", GOTHIC_ROOF, GOTHIC_STONE),
        *[
            box(u, 0.6, u + 0.014, 0.606, 0.6, 15.5, "#c4a96c")
            for u in (0.18, 0.26, 0.34, 0.42, 0.5, 0.58, 0.66)
        ],
        box(0.46, 0.41, 0.52, 0.47, 14.6, 9, GOTHIC_STONE),
        spire(0.49, 0.44, 0.03, 23.6, 9, GOTHIC_ROOF),
        box(0.08, 0.22, 0.24, 0.38, 0.6, 36, GOTHIC_STONE, "#c4a96c"),
        *[spire(u, v, 0.014, 36.6, 6, GOTHIC_STONE) for u in (0.09, 0.23) for v in (0.23, 0.37)],
        box(0.72, 0.6, 0.84, 0.72, 0.6, 34, GOTHIC_STONE),
        box(0.75, 0.72, 0.81, 0.725, 27, 5, "#f3ecd4"),
        box(0.84, 0.63, 0.845, 0.69, 27, 5, "#f3ecd4"),
        box(0.73, 0.61, 0.83, 0.71, 34.6, 3, GOTHIC_STONE),
        hip(0.73, 0.61, 0.83, 0.71, 37.6, 12, GOTHIC_ROOF),
        spire(0.78, 0.66, 0.008, 49.6, 4, YELLOW),
    ],
    "capital/parliament-presidential_office": [
        # 民主制 × 共和制: 白い議事堂の真ん中に、列柱の胴の上の高い丸屋根。左右に翼、正面に芝生
        box(0.06, 0.06, 0.94, 0.94, 0, 0.6, CONCRETE, PAVEMENT),
        box(0.12, 0.72, 0.88, 0.94, 0.6, 0.3, "#7fb35a"),
        box(0.08, 0.3, 0.36, 0.56, 0.6, 12, WHITE, "#dcd8ce"),
        box(0.64, 0.3, 0.92, 0.56, 0.6, 12, WHITE, "#dcd8ce"),
        box(0.36, 0.24, 0.64, 0.62, 0.6, 15, WHITE, "#dcd8ce"),
        *[cylinder(u, 0.67, 0.013, 0.6, 12, c=WHITE) for u in (0.4, 0.455, 0.51, 0.565, 0.62)],
        box(0.37, 0.62, 0.63, 0.7, 12.6, 2.4, WHITE),
        gable(0.37, 0.62, 0.63, 0.7, 15, 3.5, "v", "#e3dfd6", WHITE),
        cylinder(0.5, 0.42, 0.12, 15.6, 7, c=WHITE),
        cylinder(0.5, 0.42, 0.124, 17.2, 3.6, c="#bcb9b1"),
        cylinder(0.5, 0.42, 0.1, 22.6, 4, c=WHITE),
        dome(0.5, 0.42, 0.1, 26.6, 10, WHITE),
        cylinder(0.5, 0.42, 0.022, 36, 3.5, cap="dome", c=WHITE),
        spire(0.5, 0.42, 0.008, 41, 3, "#7a6640"),
    ],
    "capital/official_residence-palace": [
        # 権威主義 × 君主制: 黄色い壁の長い王宮。真ん中の張り出しに白い付け柱と三角の破風、
        # 前に生け垣で区切った幾何学の庭と噴水
        box(0.04, 0.04, 0.96, 0.96, 0, 0.6, GRAVEL, GRAVEL),
        box(0.1, 0.52, 0.9, 0.94, 0.6, 0.3, "#7fb35a"),
        *[
            box(u0, v0, u0 + 0.32, v0 + 0.16, 0.9, 1.2, "#4f8a3c", "#5f9a48")
            for u0 in (0.14, 0.54)
            for v0 in (0.55, 0.75)
        ],
        box(0.47, 0.52, 0.53, 0.94, 0.9, 0.1, GRAVEL),
        box(0.1, 0.71, 0.9, 0.75, 0.9, 0.1, GRAVEL),
        cylinder(0.5, 0.73, 0.06, 1, 1.5, c=WHITE, cap_c=WATER),
        # 左右の棟は真ん中の張り出しで切り、屋根が張り出しを突き抜けないようにする。窓は壁に貼った板
        box(0.06, 0.1, 0.36, 0.44, 0.6, 13, BAROQUE_YELLOW),
        box(0.64, 0.1, 0.94, 0.44, 0.6, 13, BAROQUE_YELLOW),
        *pane_row("v", 0.44, 0.06, 0.36, [3, 8.5], 3.4, 5, 0.024, "#5f7f73"),
        *pane_row("v", 0.44, 0.64, 0.94, [3, 8.5], 3.4, 5, 0.024, "#5f7f73"),
        *pane_row("u", 0.94, 0.1, 0.44, [3, 8.5], 3.4, 5, 0.024, "#5f7f73"),
        hipped(0.05, 0.09, 0.36, 0.45, 13.6, 4, PALACE_ROOF),
        hipped(0.64, 0.09, 0.95, 0.45, 13.6, 4, PALACE_ROOF),
        box(0.36, 0.08, 0.64, 0.48, 0.6, 16, BAROQUE_YELLOW),
        *pane_row("v", 0.48, 0.36, 0.64, [3, 9.5], 4.2, 3, 0.03, "#5f7f73"),
        # 白い付け柱は壁に貼った板（窓と重ならない位置）
        *[
            Prim(
                (u, 0.48, u + 0.012, 0.484),
                0.6,
                [
                    Face(
                        "left",
                        "#f6efd8",
                        [
                            iso(u, 0.4835, 0.6),
                            iso(u + 0.012, 0.4835, 0.6),
                            iso(u + 0.012, 0.4835, 16.6),
                            iso(u, 0.4835, 16.6),
                        ],
                    )
                ],
            )
            for u in (0.365, 0.44, 0.548, 0.623)
        ],
        gable(0.36, 0.08, 0.64, 0.48, 16.6, 5, "v", PALACE_ROOF, "#f6efd8"),
        # 正面の石段（付け柱の手前に離して置く）
        box(0.42, 0.49, 0.58, 0.53, 0.6, 1.6, "#d8d2c4"),
    ],
    "capital/official_residence-presidential_office": [
        # 権威主義 × 共和制: 狭間のある赤れんがの城壁と緑のとがり屋根の塔、
        # 正面の門の塔の先に赤い星、中に黄色い大統領府と、金の玉ねぎ形の丸屋根の聖堂。
        # 城壁は塔と塔の間で切り、塔や門の塔に突き抜けないようにする
        box(0.04, 0.04, 0.96, 0.96, 0, 0.6, CONCRETE, PAVEMENT),
        *[
            prim
            for u0, v0, u1, v1 in (
                (0.17, 0.08, 0.83, 0.12),  # 奥の右
                (0.08, 0.17, 0.12, 0.83),  # 奥の左
                (0.17, 0.88, 0.44, 0.92),  # 手前の左（門の塔まで）
                (0.56, 0.88, 0.83, 0.92),  # 手前の左（門の塔から）
                (0.88, 0.17, 0.92, 0.83),  # 手前の右
            )
            for prim in (
                box(u0, v0, u1, v1, 0.6, 8, KREMLIN_RED),
                *crenels(u0, v0, u1, v1, 8.6, KREMLIN_RED),
            )
        ],
        box(0.2, 0.2, 0.58, 0.5, 0.6, 13, "#e3c76a", "#5f8f6a"),
        *pane_row("v", 0.5, 0.2, 0.58, [3, 8], 3, 6, 0.03, "#5f7f73"),
        dome(0.39, 0.35, 0.07, 13.6, 6, "#5f8f6a"),
        box(0.62, 0.22, 0.8, 0.42, 0.6, 12, WHITE, "#d8d4ca"),
        cylinder(0.71, 0.32, 0.04, 12.6, 5, c=WHITE),
        dome(0.71, 0.32, 0.045, 17.6, 9, GOLD, onion=True),
        # 小さな玉ねぎの丸屋根は、真ん中の大きな丸屋根と画面で重ならない屋根の角に置く
        *[dome(u, v, 0.03, 12.6, 6, GOLD, onion=True) for u, v in ((0.655, 0.385), (0.765, 0.255))],
        *[
            prim
            for u0, v0, h in (
                (0.05, 0.05, 13),
                (0.05, 0.83, 13),
                (0.83, 0.05, 13),
                (0.83, 0.83, 15),
            )
            for prim in (
                box(u0, v0, u0 + 0.12, v0 + 0.12, 0.6, h, KREMLIN_RED),
                hip(u0, v0, u0 + 0.12, v0 + 0.12, h + 0.6, 9, TOWER_GREEN),
            )
        ],
        box(0.44, 0.85, 0.56, 0.95, 0.6, 20, KREMLIN_RED),
        # 門の塔の時計は壁に貼った板
        *pane_row("v", 0.95, 0.47, 0.53, [15], 4, 1, 0.06, "#f3ecd4"),
        box(0.46, 0.865, 0.54, 0.935, 20.6, 6, KREMLIN_RED),
        hip(0.46, 0.865, 0.54, 0.935, 26.6, 11, TOWER_GREEN),
        box(0.493, 0.893, 0.507, 0.907, 37.4, 3, RED),
    ],
    "capital/party_headquarters-palace": [
        # 全体主義 × 君主制: 奥に鉛ぶきの低い丸屋根、両端に寄棟の棟を持つ王宮、
        # 正面に赤い垂れ幕、王宮へ続く赤い道と、広場の真ん中の大きな金の像、広場のまわりに赤い旗
        # （丸屋根の上の赤い旗だけ 12-04 にやめた。国旗は描画側で丸屋根の上に立てる）
        box(0.04, 0.04, 0.96, 0.96, 0, 0.6, PLAZA, PLAZA),
        box(0.46, 0.38, 0.56, 0.58, 0.6, 0.3, "#b03a2e"),
        box(0.22, 0.12, 0.78, 0.38, 0.6, 14, "#e8dcc0"),
        gable(0.22, 0.12, 0.78, 0.38, 14.6, 5, "u", ROOF_SLATE, "#e8dcc0"),
        *banners(0.24, 0.76, 0.38, 3, 10, 5),
        *[
            prim
            for u0 in (0.08, 0.78)
            for prim in (
                box(u0, 0.1, u0 + 0.14, 0.4, 0.6, 18, "#e8dcc0", ROOF_SLATE),
                hipped(u0 - 0.005, 0.095, u0 + 0.145, 0.405, 18.6, 6, LEAD),
            )
        ],
        box(0.4, 0.16, 0.6, 0.36, 14.6, 11, "#e8dcc0"),
        cylinder(0.5, 0.26, 0.085, 25.6, 3, c="#e8dcc0"),
        dome(0.5, 0.26, 0.085, 28.6, 7, LEAD),
        cylinder(0.5, 0.26, 0.018, 34.6, 3, cap="dome", c="#e8dcc0", cap_c=LEAD),
        box(0.4, 0.58, 0.62, 0.78, 0.6, 6, "#bdb5a5", "#cfc8b9"),
        *statue(0.51, 0.68, 6.6, 20, GOLD),
        *[
            prim
            for u, v in ((0.1, 0.6), (0.14, 0.8), (0.86, 0.56), (0.9, 0.76))
            for prim in flag(u, v, 0.6, 16)
        ],
    ],
    "capital/party_headquarters-presidential_office": [
        # 全体主義 × 共和制: 段々に細くなる高い党本部の塔の先に赤い星、正面に赤い垂れ幕、
        # 広場に大きな像と赤い旗の列
        box(0.04, 0.04, 0.96, 0.96, 0, 0.6, PLAZA, PLAZA),
        box(0.62, 0.14, 0.9, 0.4, 0.6, 10, PARTY_STONE, "#bdb5a5"),
        box(0.1, 0.1, 0.62, 0.44, 0.6, 14, PARTY_STONE, "#bdb5a5"),
        *banners(0.12, 0.6, 0.44, 3, 10, 4),
        box(0.2, 0.16, 0.52, 0.38, 14.6, 12, PARTY_STONE, "#bdb5a5"),
        box(0.28, 0.2, 0.44, 0.34, 26.6, 10, PARTY_STONE, "#bdb5a5"),
        box(0.32, 0.23, 0.4, 0.31, 36.6, 6, PARTY_STONE),
        spire(0.36, 0.27, 0.03, 42.6, 12, GOLD),
        box(0.35, 0.26, 0.37, 0.28, 54.4, 3, RED),
        box(0.6, 0.6, 0.76, 0.76, 0.6, 5, "#bdb5a5", "#cfc8b9"),
        *statue(0.68, 0.68, 5.6, 17, "#6f6a5e"),
        *[prim for u in (0.12, 0.24, 0.36) for prim in flag(u, 0.86, 0.6, 15)],
        *[prim for v in (0.5, 0.64) for prim in flag(0.9, v, 0.6, 15)],
    ],
}


# 海沿いの施設（漁港・港・造船所）。マスの縁の 1 つが海に面していて、そこを岸壁と水面にする。
# 水面は海と同じ高さ（平地の 1 段下）まで下げ、海のマスとつながって見えるようにする。
# 形は海が右下（u = 1 の縁、マスの x + 1）にある向きで書き、Side で 4 つの向きに回す
SEA_Z = -8  # 海の水面の高さ（平地の高さ 1 段 = theme.yaml の step_height 8 ピクセル下）
SEA_TOP = "#2f6db5"  # 海の上面（theme.yaml の terrain の sea）
SEA_WAVE = "#4580c2"
PLAIN_TOP = "#8cc163"  # 平地の上面と側面（theme.yaml の terrain の plain）
PLAIN_LEFT = "#6f9a4e"
PLAIN_RIGHT = "#5c8040"
QUAY = "#b3ada2"  # 岸壁の石
HULL_DARK = "#3a4654"

# 海のある向き（画面の上で）。se: 右下（x + 1）、sw: 左下（y + 1）、
# ne: 右上（y - 1）、nw: 左上（x - 1）。
# se の絵は名前に向きを付けず、ほかは「facility/port@sw」のように付ける（renderer.js が選ぶ）
SIDES = ("se", "sw", "ne", "nw")


class Side:
    """海のある向き。海が右下にある形の位置 (u, v) を、その向きの位置に移す。"""

    def __init__(self, name: str) -> None:
        self.name = name
        self.swap = name in ("sw", "ne")  # u と v が入れ替わる
        self.front = name in ("se", "sw")  # 海が手前（水面と岸壁が見える）
        # 水の上のもの（船・桟橋の脚）の下の端。奥の海は陸の縁に隠れて見えないので、
        # 水面を陸の高さに描く
        self.water_z = SEA_Z if self.front else 0.2

    def pt(self, u: float, v: float) -> tuple[float, float]:
        return {"se": (u, v), "sw": (v, u), "nw": (1 - u, v), "ne": (v, 1 - u)}[self.name]

    def rect(self, u0: float, v0: float, u1: float, v1: float) -> tuple[float, float, float, float]:
        a, b = self.pt(u0, v0), self.pt(u1, v1)
        return min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])

    def along(self, a: str) -> str:
        return {"u": "v", "v": "u"}[a] if self.swap else a

    def box(self, u0: float, v0: float, u1: float, v1: float, *a: object, **k: object) -> Prim:
        return box(*self.rect(u0, v0, u1, v1), *a, **k)

    def gable(
        self,
        u0: float,
        v0: float,
        u1: float,
        v1: float,
        z0: float,
        r: float,
        along: str,
        *a: object,
    ) -> Prim:
        return gable(*self.rect(u0, v0, u1, v1), z0, r, self.along(along), *a)

    def house(
        self,
        u0: float,
        v0: float,
        u1: float,
        v1: float,
        h: float,
        r: float,
        along: str,
        wall: str,
        roof: str,
    ) -> list[Prim]:
        return [
            self.box(u0, v0, u1, v1, 0, h, wall),
            self.gable(u0, v0, u1, v1, h, r, along, roof, wall),
        ]

    def cylinder(self, uc: float, vc: float, *a: object, **k: object) -> Prim:
        return cylinder(*self.pt(uc, vc), *a, **k)

    def strut(
        self, a: tuple[float, float, float], b: tuple[float, float, float], *x: object
    ) -> Prim:
        return strut((*self.pt(a[0], a[1]), a[2]), (*self.pt(b[0], b[1]), b[2]), *x)

    def prism(
        self, points: list[tuple[float, float]], z0: float, h: float, c: str, top: str | None = None
    ) -> Prim:
        return prism([self.pt(u, v) for u, v in points], z0, h, c, top)

    def ship(
        self,
        u0: float,
        v0: float,
        u1: float,
        v1: float,
        z0: float,
        h: float,
        bow: float,
        c: str,
        top: str | None = None,
        along: str = "u",
    ) -> Prim:
        """船体（の一段）。along の向きに長く、u1（v1）の側がとがった船首。"""
        if along == "u":
            vm = (v0 + v1) / 2
            pts = [(u0, v0), (u1 - bow, v0), (u1, vm), (u1 - bow, v1), (u0, v1)]
        else:
            um = (u0 + u1) / 2
            pts = [(u0, v0), (u1, v0), (u1, v1 - bow), (um, v1), (u0, v1 - bow)]
        return self.prism(pts, z0, h, c, top)


def prism(
    points: list[tuple[float, float]],
    z0: float,
    h: float,
    c: str,
    top: str | None = None,
    side_color: object = None,
) -> Prim:
    """足元が凸の多角形 points の柱。見えるのは上面と、手前（u か v の増える向き）を向いた側面。

    side_color は側面ごとの色を返す関数 (a, b, (nu, nv)) -> (色, 明るさ)。None を返した側面は
    描かない。なければ c を面の向きで陰影する。
    """
    zt = z0 + h
    cu = sum(u for u, _ in points) / len(points)
    cv = sum(v for _, v in points) / len(points)
    faces = []
    for a, b in zip(points, points[1:] + points[:1], strict=True):
        nu, nv = b[1] - a[1], a[0] - b[0]
        if nu * ((a[0] + b[0]) / 2 - cu) + nv * ((a[1] + b[1]) / 2 - cv) < 0:
            nu, nv = -nu, -nv
        if nu + nv <= 1e-9:
            continue
        if abs(nu) < 1e-9:
            shade = "left"
        elif abs(nv) < 1e-9:
            shade = "right"
        else:
            shade = "slope_l" if nv > nu else "slope_r"
        pts = [iso(*a, z0), iso(*b, z0), iso(*b, zt), iso(*a, zt)]
        if side_color:
            colored = side_color(a, b, (nu, nv))
            if colored is None:
                continue
            color, k = colored
            faces.append(Face(shade, color, pts, k=k))
        else:
            faces.append(Face(shade, c, pts))
    faces.append(Face("top", top or c, [iso(u, v, zt) for u, v in points]))
    us, vs = [u for u, _ in points], [v for _, v in points]
    return Prim((min(us), min(vs), max(us), max(vs)), z0, faces)


def basin(s: Side, w: float, a: float = 0.08, b: float = 0.92) -> list[Prim]:
    """海側の縁から幅 w の水面と岸壁。

    海が手前なら、水面を海の高さまで下げ、陸の側に岸壁の石の壁を立てる。縁の両端（v < a と v > b）は
    陸のまま残し、その切り口も描く（崖の色は theme.yaml の平地の側面）。海が奥なら、陸の縁に隠れて
    岸壁は見えないので、水面だけを陸の高さに描く。

    手前の隣のマス（海が右下なら左下の隣）の上には何も描かない。マスの下の頂点より下に伸びる絵は、
    地形を全部描いてから建物を描く地図（Steam 版）だと隣の陸の上に載って見えるので（12-05 本人の写真
    「船の横に緑の出っ張り」）、手前の角の、隣を向いた側面は描かず、手前の角と隣に隠れる水面と岸壁は
    切り落とす。隣が海の時は、地図が描くこのマスの崖がそのまま見える。
    """
    u0 = 1 - w
    if not s.front:
        pts = [s.pt(u, v) for u, v in ((u0, 0), (1, 0), (1, 1), (u0, 1))]
        us, vs = [u for u, _ in pts], [v for _, v in pts]
        surface = [iso(u, v, 0.2) for u, v in pts]
        return tiered(
            0,
            Prim((min(us), min(vs), max(us), max(vs)), 0.1, [Face("top", SEA_TOP, surface, k=1.0)]),
        )

    sea_axis = 1 if s.swap else 0  # 海側の縁は、向きを移した後の u = 1（海が左下なら v = 1）

    def edge_color(
        p: tuple[float, float], q: tuple[float, float], n: tuple[float, float]
    ) -> tuple[str, float | None] | None:
        if p[sea_axis] == q[sea_axis] == 1:
            return (PLAIN_LEFT if n[1] > n[0] else PLAIN_RIGHT), 1.0
        if p[1 - sea_axis] == q[1 - sea_axis] == 1:
            return None  # 手前の隣のマスを向いた側面
        return QUAY, None

    # 海の高さの点は、陸の高さでは (u + d, v + d) の位置に見える。v + d > 1 で u <= v の所は
    # 手前の角か手前の隣のマスに隠れる
    d = -SEA_Z / TILE_H
    c = 1 - d
    cut = [(b, b), (c, c), (u0, c)] if u0 < c else [(b, b), (u0, u0)] if u0 < b else [(u0, b)]
    pts = [s.pt(u, v) for u, v in ((u0, a), (1, a), (1, b), *cut)]
    us, vs = [u for u, _ in pts], [v for _, v in pts]
    water = Prim(
        (min(us), min(vs), max(us), max(vs)),
        SEA_Z - 0.01,
        [Face("top", SEA_TOP, [iso(u, v, SEA_Z) for u, v in pts], k=1.0)],
    )
    waves = [
        Prim(
            water.bounds,
            SEA_Z - 0.005,
            [Face("top", SEA_WAVE, [iso(*s.pt(u, v), SEA_Z) for u, v in q], k=1.0)],
        )
        for q in (
            [
                (u0 + w * 0.55, a + 0.1),
                (u0 + w * 0.62, a + 0.14),
                (u0 + w * 0.55, a + 0.2),
                (u0 + w * 0.5, a + 0.14),
            ],
            [
                (u0 + w * 0.7, b - 0.22),
                (u0 + w * 0.77, b - 0.17),
                (u0 + w * 0.7, b - 0.12),
                (u0 + w * 0.65, b - 0.17),
            ],
        )
    ]
    wall_pts = [s.pt(u0, a), s.pt(u0, b)]
    (wu0, wv0), (wu1, wv1) = wall_pts
    wall_face = [
        iso(wu0, wv0, SEA_Z),
        iso(*s.pt(u0, min(b, c)), SEA_Z),
        iso(wu1, wv1, SEA_Z * min(1.0, (1 - b) / d)),
        iso(wu1, wv1, 0),
        iso(wu0, wv0, 0),
    ]
    wall = Prim(
        (min(wu0, wu1), min(wv0, wv1), max(wu0, wu1), max(wv0, wv1)),
        SEA_Z,
        [Face("right" if not s.swap else "left", QUAY, wall_face)],
    )
    corners = [
        prism(
            [s.pt(u, v) for u, v in ((u0, v0), (1, v0), (1, v1), (u0, v1))],
            SEA_Z,
            -SEA_Z,
            PLAIN_TOP,
            PLAIN_TOP,
            edge_color,
        )
        for v0, v1 in ((0, a), (b, 1))
    ]
    for c in corners:
        c.faces[-1].k = 1.0
    # 手前の角の崖は、下の頂点より下（斜め手前のマスに重なる所）を描かない。斜め手前が海なら、
    # 地図が描くこのマスの崖が同じ色でそこに見える
    _, above = _front_edge(s)
    front = corners[1]
    for f in front.faces[:-1]:
        f.points = _clip(f.points, above)
    front.faces = [f for f in front.faces if len(f.points) >= 3]
    return [*tiered(0, water, *waves, wall), *corners]


def _clip(
    pts: list[tuple[float, float]], inside: Callable[[tuple[float, float]], float]
) -> list[tuple[float, float]]:
    """多角形 pts の、inside(p) >= 0 の側だけを残す（inside は p の 1 次式）。"""
    out = []
    for p, q in zip(pts, pts[1:] + pts[:1], strict=True):
        fp, fq = inside(p), inside(q)
        if fp >= 0:
            out.append(p)
        if (fp >= 0) != (fq >= 0):
            k = fp / (fp - fq)
            out.append((p[0] + (q[0] - p[0]) * k, p[1] + (q[1] - p[1]) * k))
    return out


def _front_edge(s: Side) -> tuple[Callable, Callable]:
    """海が手前の絵の中の位置 p を測る 2 つの式。

    下の頂点より海の側か（sea）、手前の隣との境の辺より上か（above）。どちらも 0 以上がその側。
    """
    mid = TILE_W / 2

    def sea(p: tuple[float, float]) -> float:
        return mid - p[0] if s.swap else p[0] - mid

    def above(p: tuple[float, float]) -> float:
        return TILE_H + sea(p) * TILE_H / TILE_W - p[1]

    return sea, above


def hide_front(s: Side, prims: list[Prim]) -> list[Prim]:
    """海が手前の絵の、手前の隣のマス（海が右下なら左下の隣）に重なる所を切り落とす。

    陸の高さより上の物はマスのひし形の下の 2 辺より下に出ないので、切り落とされるのは海の高さの物
    （船の先など）の、手前の角か隣の陸に隠れるはずの所だけ。basin の説明を参照。
    """
    if not s.front:
        return prims
    sea, above = _front_edge(s)

    def land(p: tuple[float, float]) -> float:
        return -sea(p)

    for prim in prims:
        faces = []
        for f in prim.faces:
            if f.path or all(sea(p) >= -0.01 or above(p) >= -0.01 for p in f.points):
                faces.append(f)
                continue
            parts = [_clip(f.points, sea), _clip(_clip(f.points, land), above)]
            faces += [replace(f, points=part) for part in parts if len(part) >= 3]
        prim.faces = faces
    return prims


def fishing_port(s: Side) -> list[Prim]:
    # 青い屋根の漁協の建物と魚の市場、岸壁、水の上に突き出た木の桟橋 2 本と、つないだ漁船、
    # 荷揚げの小さなクレーン
    wz = s.water_z
    return hide_front(
        s,
        [
            *basin(s, 0.36),
            *tiered(0, s.box(0.06, 0.06, 0.64, 0.94, 0, 0.6, CONCRETE, PAVEMENT)),
            *s.house(0.1, 0.12, 0.4, 0.5, 10, 7, "v", WALL, "#4f8fb8"),
            s.box(0.12, 0.58, 0.4, 0.86, 0.6, 7, WALL, "#4fa3c7"),
            *[
                prim
                for v in (0.26, 0.66)
                for prim in (
                    *[s.cylinder(u, v + 0.04, 0.012, wz, -wz + 0.2, c=TRUNK) for u in (0.78, 0.92)],
                    s.box(0.64, v, 0.96, v + 0.08, 0.2, 0.8, WOOD),
                )
            ],
            s.ship(0.7, 0.4, 0.94, 0.52, wz, 2.5, 0.07, WHITE, "#d8dde0"),
            s.box(0.74, 0.42, 0.8, 0.5, wz + 2.5, 3, "#4f8fb8", WHITE),
            # 赤い漁船は奥の桟橋の向こう。手前の端（v > 0.75）の水面は手前の角に隠れる
            s.ship(0.68, 0.13, 0.9, 0.23, wz, 2.2, 0.06, "#c8473a", "#e8e2d6"),
            s.box(0.72, 0.15, 0.77, 0.21, wz + 2.2, 2.6, WHITE),
            s.box(0.58, 0.16, 0.62, 0.2, 0.6, 24, YELLOW),
            *tiered(2, s.box(0.58, 0.16, 0.82, 0.2, 24.6, 2, YELLOW)),
        ],
    )


def container_ship(s: Side, wz: float) -> list[Prim]:
    """港に横付けしたコンテナ船（港の絵と、海に浮かべる商船の絵 tools/sprites/ship_sprites.py で
    同じ形を使う）。黒い船体に赤い船底の線、甲板にコンテナ、後ろに白い船橋と煙突。"""
    return [
        # 船: 黒い船体に赤い船底の線、甲板にコンテナ、後ろに白い船橋
        s.ship(0.78, 0.14, 0.96, 0.9, wz, 2, 0.14, RED, along="v"),
        s.ship(0.78, 0.14, 0.96, 0.9, wz + 2, 5, 0.14, HULL_DARK, "#7c8794", along="v"),
        # 船尾の船橋: 白い居住区の上に窓の帯と張り出した操舵室、後ろに煙突
        s.box(0.8, 0.15, 0.94, 0.25, wz + 7, 6, WHITE),
        s.box(0.795, 0.145, 0.945, 0.255, wz + 13, 2, "#3e5a73", WHITE),
        s.box(0.79, 0.17, 0.95, 0.23, wz + 15, 1, WHITE),
        s.box(0.84, 0.15, 0.9, 0.19, wz + 13, 5, RED, COAL),
        *[
            s.box(0.81, v, 0.93, v + 0.1, wz + 7 + 3.5 * k, 3.5, col)
            for v, k, col in (
                (0.3, 0, CONTAINER_BLUE),
                (0.42, 0, RED),
                (0.42, 1, YELLOW),
                (0.54, 0, COPPER),
                (0.66, 0, CONTAINER_BLUE),
                (0.66, 1, RED),
            )
        ],
    ]


def container_crane(s: Side, v: float) -> list[Prim]:
    """岸のコンテナクレーン: 4 本の脚の上に、船の上まで張り出す腕。腕の根元に機械室、柱から腕の
    両端へ控え。v は手前側の脚の位置。"""
    return [
        *[s.box(u, w, u + 0.04, w + 0.04, 4, 24, RED) for u in (0.48, 0.66) for w in (v, v + 0.16)],
        *tiered(
            2,
            s.box(0.28, v + 0.02, 1.0, v + 0.18, 28, 3, RED),
            s.box(0.3, v + 0.04, 0.44, v + 0.16, 31, 6, WHITE),
            s.box(0.57, v + 0.08, 0.61, v + 0.12, 31, 11, RED),
            s.strut((0.59, v + 0.1, 42), (0.98, v + 0.1, 31)),
            s.strut((0.59, v + 0.1, 42), (0.44, v + 0.1, 37)),
        ),
    ]


def port(s: Side, tier: int = 1) -> list[Prim]:
    # 岸壁（コンクリートの床）、横付けしたコンテナ船、赤いコンテナクレーン、積んだコンテナ、
    # 倉庫、係船柱。建て増すと（段 2）クレーンが岸の両端の 2 基になり、コンテナが高く積まれ、
    # 事務所が建つ（ST-26・W-310。船と水際は変えない）
    wz = s.water_z
    stacks = [
        (0.1, 0.56, 0, RED),
        (0.1, 0.56, 1, CONTAINER_BLUE),
        (0.1, 0.66, 0, YELLOW),
        (0.1, 0.76, 0, CONTAINER_BLUE),
        (0.1, 0.76, 1, COPPER),
        (0.1, 0.86, 0, RED),
    ]
    if tier == 1:
        stacks += [(0.42, 0.72, 0, COPPER), (0.42, 0.82, 0, YELLOW)]
        cranes = container_crane(s, 0.34)
        office = []
    else:
        stacks += [
            (0.1, 0.56, 2, YELLOW),
            (0.1, 0.66, 1, RED),
            (0.1, 0.76, 2, CONTAINER_BLUE),
            (0.1, 0.86, 1, YELLOW),
        ]
        cranes = [*container_crane(s, 0.1), *container_crane(s, 0.68)]
        office = [
            s.box(0.1, 0.42, 0.3, 0.52, 4, 13, WHITE),
            s.box(0.09, 0.41, 0.31, 0.53, 17, 1.5, ROOF_STEEL),
        ]
    return hide_front(
        s,
        [
            *basin(s, 0.26),
            *tiered(0, s.box(0.06, 0.06, 0.74, 0.94, 0, 4, CONCRETE, PAVEMENT)),
            s.box(0.1, 0.1, 0.36, 0.38, 4, 9, WALL),
            s.gable(0.1, 0.1, 0.36, 0.38, 13, 5, "u", ROOF_STEEL, WALL),
            *office,
            *[s.box(u, v, u + 0.22, v + 0.08, 4 + 4 * k, 4, col) for u, v, k, col in stacks],
            *container_ship(s, wz),
            *cranes,
            *[s.cylinder(0.71, v, 0.02, 4, 2.5, c=IRON) for v in (0.14, 0.42, 0.66, 0.88)],
        ],
    )


def shipyard(s: Side, tier: int = 1) -> list[Prim]:
    # 地面を掘り下げた乾ドックで組み立て中の船体（赤い船底・とがった船首）、海との間の扉船、
    # それをまたぐ黄色い門形クレーンが吊った船体の部品、奥に加工の建屋、手前に鋼材。
    # 段が上がると建屋が伸びて高くなり、鋼材が増え、奥の置き場にもう 1 つの船体が乗り、
    # クレーンが伸びる（ドックと水際は変えない。グラフィック強化 案17・案A）
    lift = (0, 0, 0, 6)[tier - 1]  # クレーンの伸び（段 4）
    if tier == 1:
        shed = [
            s.box(0.08, 0.08, 0.38, 0.32, 3, 10, WALL),
            s.gable(0.08, 0.08, 0.38, 0.32, 13, 5, "u", ROOF_STEEL, WALL),
        ]
    elif tier == 2:
        shed = [
            s.box(0.08, 0.08, 0.38, 0.32, 3, 12, WALL),
            s.gable(0.08, 0.08, 0.38, 0.32, 15, 5, "u", ROOF_STEEL, WALL),
        ]
    elif tier == 3:
        shed = [
            s.box(0.08, 0.08, 0.46, 0.32, 3, 12, WALL),
            s.gable(0.08, 0.08, 0.46, 0.32, 15, 5, "u", ROOF_STEEL, WALL),
        ]
    else:
        shed = [
            s.box(0.08, 0.08, 0.46, 0.32, 3, 14, WALL),
            s.gable(0.08, 0.08, 0.46, 0.32, 17, 5, "u", ROOF_STEEL, WALL),
        ]
    plate_us = (0.6, 0.7) if tier == 1 else (0.5, 0.6, 0.7)
    second_hull = (
        [
            s.ship(0.14, 0.7, 0.44, 0.88, 3, 5, 0.16, RED),
            s.ship(0.14, 0.7, 0.44, 0.88, 8, 3, 0.16, METAL, "#c3c8cc"),
            s.box(0.18, 0.74, 0.26, 0.84, 11, 3.5, WHITE),
        ]
        if tier >= 3
        else []
    )
    if tier == 1:
        hanging = s.box(0.47, 0.44, 0.59, 0.56, 19, 6, METAL, "#c3c8cc")
    else:
        hanging = s.box(0.46, 0.43, 0.6, 0.57, 18 + lift, 7, METAL, "#c3c8cc")
    # 乾ドックの穴（地面より下）は、穴の口から見える所だけを描く。海が奥の絵では、穴の壁の外側の面が
    # 手前を向き、そのまま描くと手前の隣のマスの上まで岸壁の側面が伸びる（12-05 の点検）。
    # 海が手前の絵は、その面が水面に向くので今のまま
    _, _, pit_u, pit_v = s.rect(0.14, 0.36, 0.79, 0.64)

    def in_pit(prim: Prim) -> Prim:
        if s.front:
            return prim

        def inside_u(q: tuple[float, float]) -> float:
            return pit_u - ((q[0] - TILE_W / 2) / TILE_W + q[1] / TILE_H)

        def inside_v(q: tuple[float, float]) -> float:
            return pit_v - (q[1] / TILE_H - (q[0] - TILE_W / 2) / TILE_W)

        for f in prim.faces:
            f.points = _clip(_clip(f.points, inside_u), inside_v)
        prim.faces = [f for f in prim.faces if len(f.points) >= 3]
        return prim

    def dock_wall(u0: float, v0: float, u1: float, v1: float) -> list[Prim]:
        if s.front:
            return [s.box(u0, v0, u1, v1, -6, 9, CONCRETE, PAVEMENT)]
        below = in_pit(s.box(u0, v0, u1, v1, -6, 6, CONCRETE, PAVEMENT))
        below.faces = [f for f in below.faces if f.shade != "top"]
        return [below, s.box(u0, v0, u1, v1, 0, 3, CONCRETE, PAVEMENT)]

    return hide_front(
        s,
        [
            *basin(s, 0.18),
            *dock_wall(0.06, 0.06, 0.82, 0.36),
            s.box(0.06, 0.64, 0.82, 0.94, 0, 3, CONCRETE, PAVEMENT),
            *dock_wall(0.06, 0.36, 0.14, 0.64),
            in_pit(s.box(0.14, 0.36, 0.79, 0.64, -6, 0.3, "#8d8a84")),
            in_pit(
                s.box(
                    0.79,
                    0.36,
                    0.82,
                    0.64,
                    SEA_Z if s.front else -6,
                    (-SEA_Z if s.front else 6) + 2,
                    "#6d7177",
                )
            ),
            *shed,
            in_pit(s.ship(0.2, 0.4, 0.78, 0.6, -5.7, 8, 0.16, RED)),
            s.ship(0.2, 0.4, 0.78, 0.6, 2.3, 5.5, 0.16, METAL, "#c3c8cc"),
            s.box(0.22, 0.43, 0.34, 0.57, 7.8, 6, WHITE),
            *([s.box(0.38, 0.44, 0.48, 0.56, 7.8, 5, METAL, "#c3c8cc")] if tier >= 2 else []),
            *second_hull,
            *[s.box(u, 0.12, u + 0.1, 0.3, 3, 2 + k, ROOF_STEEL) for k, u in enumerate(plate_us)],
            *[s.box(0.5, v, 0.56, v + 0.06, 3, 31 + lift, YELLOW) for v in (0.12, 0.82)],
            s.strut((0.53, 0.5, 34 + lift), (0.53, 0.5, 25 + lift), 0.6, IRON),
            hanging,
            *tiered(
                2,
                s.box(0.48, 0.08, 0.58, 0.92, 34 + lift, 6, YELLOW),
                s.box(0.47, 0.44, 0.59, 0.56, 40 + lift, 4, WHITE),
            ),
        ],
    )


def naval_base(s: Side, tier: int = 1) -> list[Prim]:
    """軍港: 広い水面の軍艦 1 隻、細長い桟橋、陸上の管制塔。
    段が上がると管制塔が高くなってレーダーが乗り、陸に庁舎と燃料タンクが増え、
    もう 1 本の桟橋が伸びる（軍艦と水際は変えない。グラフィック強化 案17・案A）"""
    wz = s.water_z
    shaft = 14 + (tier - 1) * 2  # 管制塔の幹の高さ
    roof_top = 0.6 + shaft + 4 + 1.4
    hq = (
        [s.box(0.12, 0.52, 0.34, 0.78, 0.6, 5, MILITARY, MILITARY_DARK)]
        if tier == 2
        else ([s.box(0.12, 0.52, 0.4, 0.82, 0.6, 7, MILITARY, MILITARY_DARK)] if tier >= 3 else [])
    )
    mast = (
        [
            s.cylinder(0.31, 0.26, 0.012, roof_top, 5, c=IRON),
            s.box(0.26, 0.235, 0.36, 0.285, roof_top + 3.4, 0.8, METAL),
        ]
        if tier >= 3
        else []
    )
    tanks = (
        [
            s.cylinder(0.49, 0.58, 0.045, 0.6, 4, c=METAL),
            s.cylinder(0.49, 0.76, 0.045, 0.6, 4, c=METAL),
        ]
        if tier >= 3
        else []
    )
    second_pier = (
        [
            *[s.cylinder(0.95, v, 0.016, wz, 1 - wz, c=IRON) for v in (0.28, 0.62)],
            s.box(0.92, 0.2, 0.98, 0.7, 1, 1.2, CONCRETE, PAVEMENT),
        ]
        if tier >= 4
        else []
    )
    return hide_front(
        s,
        [
            *basin(s, 0.44),
            *tiered(0, s.box(0.08, 0.08, 0.56, 0.92, 0, 0.6, CONCRETE, PAVEMENT)),
            s.box(0.22, 0.16, 0.4, 0.36, 0.6, shaft, MILITARY),
            s.box(0.2, 0.14, 0.42, 0.38, 0.6 + shaft, 4, GLASS, MILITARY_DARK),
            s.box(0.18, 0.12, 0.44, 0.4, 0.6 + shaft + 4, 1.4, MILITARY_DARK),
            *hq,
            *mast,
            *tanks,
            *[s.cylinder(0.64, v, 0.016, wz, 1 - wz, c=IRON) for v in (0.16, 0.44, 0.72)],
            s.box(0.54, 0.1, 0.7, 0.88, 1, 1.2, CONCRETE, PAVEMENT),
            *[s.cylinder(0.68, v, 0.014, 2.2, 1.2, c=IRON) for v in (0.2, 0.72)],
            *warship(s, wz),
            *[s.strut((0.68, v, 3), (0.77, v + 0.03, wz + 3.2), 0.5, IRON) for v in (0.2, 0.72)],
            *second_pier,
        ],
    )


def warship(s: Side, wz: float) -> list[Prim]:
    """直線だけの船体の護衛艦（フリゲートの絵と同じ作り）。
    細長い船体の船首（v の大きい側）をとがらせ、艦尾に格納庫、中ほどに箱を重ねた艦橋と
    細いマスト、船首の側に発射機の蓋と砲を置く。船の下端は水面。
    """
    deck = wz + 4.2
    return [
        s.ship(0.775, 0.1, 0.885, 0.8, wz, 1.6, 0.2, HULL_DARK, HULL_DARK, along="v"),
        s.ship(0.77, 0.1, 0.89, 0.8, wz + 1.6, 2.6, 0.2, NAVY_GRAY, "#a3adb6", along="v"),
        # 艦尾の格納庫とヘリの甲板の線
        s.box(0.79, 0.117, 0.87, 0.275, deck, 3.0, NAVY_GRAY, DARK),
        s.box(0.8, 0.275, 0.86, 0.279, deck, 2.2, COAL),
        # 艦橋: 下の段・上の段（窓の帯）・屋根
        s.box(0.785, 0.345, 0.875, 0.52, deck, 3.4, NAVY_GRAY, ROOF_STEEL),
        s.box(0.8, 0.38, 0.86, 0.468, deck + 3.4, 2.2, GLASS, NAVY_GRAY),
        s.box(0.795, 0.376, 0.865, 0.472, deck + 5.6, 0.5, DARK),
        # マスト・レーダーの板・先の細い棒
        s.cylinder(0.83, 0.424, 0.008, deck + 6.1, 6, c=IRON),
        s.box(0.8, 0.406, 0.86, 0.441, deck + 8.5, 0.8, METAL),
        s.cylinder(0.83, 0.424, 0.004, deck + 12.1, 3, c=METAL),
        # 煙突
        s.box(0.8, 0.485, 0.86, 0.52, deck + 3.4, 1.8, DARK, COAL),
        # 垂直発射機の蓋と、前の主砲
        s.box(0.8, 0.564, 0.86, 0.651, deck, 0.6, DARK, COAL),
        s.box(0.805, 0.686, 0.855, 0.73, deck, 1.6, METAL, "#c0c7ce"),
        s.box(0.825, 0.73, 0.835, 0.782, deck + 0.8, 0.5, IRON),
    ]


for _name, _shape in (
    ("fishing_port", fishing_port),
    ("port", port),
    ("shipyard", shipyard),
    ("naval_base", naval_base),
):
    for _side in SIDES:
        _suffix = "" if _side == "se" else f"@{_side}"
        SHAPES[f"facility/{_name}{_suffix}"] = _shape(Side(_side))

# 海沿い施設の規模段（グラフィック強化 案17・案A）: 向き×段の組み合わせ。
# 段絵は施設ごとに足す（造船所と軍港は 4 段まで。港は規模 3 までなので 2 段目だけ。W-310）
for _t in (2, 3, 4):
    for _side in SIDES:
        _suffix = "" if _side == "se" else f"@{_side}"
        SHAPES[f"facility/shipyard{_suffix}@s{_t}"] = shipyard(Side(_side), _t)
        SHAPES[f"facility/naval_base{_suffix}@s{_t}"] = naval_base(Side(_side), _t)
        if _t == 2:
            SHAPES[f"facility/port{_suffix}@s{_t}"] = port(Side(_side), _t)


# --- 軍事のサンプル（第1部。theme.yaml への登録は施設の実装時に行う）----------------------


def radar_dish(uc: float, vc: float, z: float, k: float = 1.0) -> Prim:
    """斜めに傾いた皿。楕円の縁と浅い内面を、平らな多角形だけで描く。
    k は皿の大きさの倍率（建て増しの段で大きな皿を描くときに使う）。"""
    cx, cy = iso(uc, vc, z)
    angle = math.radians(-32)

    def ellipse(rx: float, ry: float, dx: float, dy: float) -> list[tuple[float, float]]:
        return [
            (
                cx + dx + rx * math.cos(t) * math.cos(angle) - ry * math.sin(t) * math.sin(angle),
                cy + dy + rx * math.cos(t) * math.sin(angle) + ry * math.sin(t) * math.cos(angle),
            )
            for t in (i * math.tau / 32 for i in range(32))
        ]

    return Prim(
        (uc - 0.12 * k, vc - 0.12 * k, uc + 0.12 * k, vc + 0.12 * k),
        z,
        [
            Face("right", ROOF_STEEL, ellipse(11 * k, 6 * k, 1 * k, 1.6 * k)),
            Face("top", METAL, ellipse(11 * k, 6 * k, 0, 0)),
            Face("left", CONCRETE, ellipse(8.6 * k, 4.3 * k, -0.5 * k, -0.3 * k)),
        ],
    )


def radar() -> list[Prim]:
    """低い岩の台と、交差した梁の塔。塔の高さは約 3 段、皿だけ上へ出す。"""
    return [
        crag(0.16, 0.18, 0.84, 0.84, 6, ROCK),
        box(0.32, 0.32, 0.68, 0.68, 3, 2, CONCRETE),
        *[
            strut((u, v, 5), (0.5 + (u - 0.5) * 0.42, 0.5 + (v - 0.5) * 0.42, 29), 1.4, IRON)
            for u, v in ((0.34, 0.34), (0.66, 0.34), (0.66, 0.66), (0.34, 0.66))
        ],
        *[
            strut(a, b, 0.8, METAL)
            for z, lo, hi in ((5, 0.34, 0.66), (16, 0.4, 0.6))
            for a, b in (
                ((lo, hi, z), (hi - 0.05, hi - 0.05, z + 11)),
                ((hi, hi, z), (lo + 0.05, hi - 0.05, z + 11)),
                ((hi, lo, z), (hi - 0.05, hi - 0.05, z + 11)),
                ((hi, hi, z), (hi - 0.05, lo + 0.05, z + 11)),
            )
        ],
        box(0.41, 0.41, 0.59, 0.59, 28, 2, ROOF_STEEL),
        strut((0.5, 0.5, 30), (0.5, 0.5, 34), 2, IRON),
        *tiered(2, radar_dish(0.5, 0.5, 36)),
        *tiered(3, strut((0.5, 0.5, 36), (0.38, 0.52, 40), 0.9, IRON)),
    ]


def infantry_soldier(u: float, v: float, step: float) -> list[Prim]:
    """斜め上から見た全身。足の前後をずらし、顔の細部は描かない。"""
    rifle = box(u + 0.02, v + 0.045, u + 0.17, v + 0.063, 4.8, 0.65, DARK)
    # 細い箱を持ち上げる向きに傾け、胴の手前に斜めの小銃を置く。
    x0, _ = iso(u, v, 0)
    for face in rifle.faces:
        face.points = [(x, y - (x - x0) * 0.9) for x, y in face.points]
    rifle.tier = 2
    return [
        box(u - 0.035 + step, v - 0.03, u + 0.005 + step, v + 0.025, 0, 4, DARK),
        box(u + 0.025 - step, v - 0.03, u + 0.065 - step, v + 0.025, 0, 4, DARK),
        box(u - 0.045, v - 0.04, u + 0.075, v + 0.045, 4, 4.1, MILITARY),
        box(u - 0.018, v - 0.028, u + 0.05, v + 0.035, 8.1, 1.9, SAND),
        box(u - 0.035, v - 0.045, u + 0.065, v + 0.055, 10, 1, MILITARY_DARK),
        rifle,
    ]


def trench(sides: tuple[str, str]) -> list[Prim]:
    """奥か手前の2辺。角で続く溝と、高さ1.4pxの低い土嚢を置く。"""
    prims = []
    for side in sides:
        s = Side(side)
        # 各辺の端を同じ内周の角に合わせ、2枚を重ねても継ぎ目を空けない。
        outer = [(0.94, 0.06), (0.94, 0.94)]
        inner = [(0.885, 0.885), (0.885, 0.115)]
        prims.extend(tiered(0, patch([s.pt(u, v) for u, v in outer + inner], COAL)))
        for i in range(8):
            v = 0.065 + i * 0.11
            prims.append(s.box(0.94, v, 0.975, v + 0.095, 0, 1.4, SOIL, STONE))
    return prims


SHAPES.update(
    {
        "facility/barracks": [
            *tiered(0, box(0.1, 0.08, 0.9, 0.92, 0, 0.4, CONCRETE, PAVEMENT)),
            *[
                p
                for u in (0.15, 0.59)
                for p in (
                    box(u, 0.12, u + 0.25, 0.64, 0.4, 12, MILITARY),
                    gable(u, 0.12, u + 0.25, 0.64, 12.4, 3, "v", MILITARY_DARK, MILITARY),
                    # 窓は壁にぴったり貼った板。妻面は入口の両わきに 1 つずつ、長い面は 2 段
                    *pane_row("v", 0.64, u + 0.01, u + 0.08, [5.5], 2.6, 1, 0.05, GLASS),
                    *pane_row("v", 0.64, u + 0.17, u + 0.24, [5.5], 2.6, 1, 0.05, GLASS),
                    *pane_row("v", 0.64, u + 0.085, u + 0.165, [0.4], 4.6, 1, 0.07, DARK),
                    *pane_row("u", u + 0.25, 0.12, 0.64, [1.8, 6.8], 2.6, 4, 0.06, GLASS),
                )
            ],
            # 手前に平らな練兵場を確保。旗や目立つ色は足さない。
            box(0.15, 0.73, 0.85, 0.88, 0.4, 0.2, CONCRETE),
        ],
        "facility/radar": radar(),
        "overlay/trench_back": trench(("nw", "ne")),
        "overlay/trench_front": trench(("sw", "se")),
        "unit/infantry": [
            *infantry_soldier(0.609, 0.828, 0.012),
            *infantry_soldier(0.828, 0.609, -0.012),
            *infantry_soldier(0.9375, 0.9375, 0.008),
        ],
    }
)


# --- 軍事第2部（第1部の形・描画関数は変更しない）-------------------------------------------


def military_pad() -> list[Prim]:
    """平地・山のどちらにも置ける、レーダーと同じ低い岩盤と整地面。"""
    return tiered(
        0,
        crag(0.12, 0.12, 0.88, 0.88, 4, ROCK),
        box(0.2, 0.2, 0.8, 0.8, 3, 0.7, CONCRETE, PAVEMENT),
    )


def rebel_soldier(u: float, v: float, step: float) -> list[Prim]:
    """歩兵と同じ全身の箱。赤いベレー帽、茶色の服、背中の斜めの小銃で区別。"""
    rifle = strut((u - 0.045, v - 0.035, 4), (u + 0.085, v - 0.035, 10.5), 0.8, COAL)
    return [
        box(u - 0.035 + step, v - 0.03, u + 0.005 + step, v + 0.025, 0, 4, IRON),
        box(u + 0.025 - step, v - 0.03, u + 0.065 - step, v + 0.025, 0, 4, IRON),
        box(u - 0.045, v - 0.04, u + 0.075, v + 0.045, 4, 4.1, WOOD),
        box(u - 0.018, v - 0.028, u + 0.05, v + 0.035, 8.1, 1.9, SAND),
        box(u - 0.03, v - 0.04, u + 0.06, v + 0.05, 9.9, 0.9, RED),
        box(u + 0.04, v - 0.04, u + 0.085, v + 0.02, 9.6, 0.5, RED),
        *tiered(2, rifle),
    ]


def broken_wall(u: float, v: float, length: float, h: float) -> Prim:
    """崩れた壁の断面。上端に欠けを作り、整った箱のままにしない。"""
    edge = [
        (u, h),
        (u + length * 0.2, h - 0.8),
        (u + length * 0.31, h - 3),
        (u + length * 0.5, h - 1.8),
        (u + length * 0.66, h - 3.4),
        (u + length * 0.81, h - 2.4),
        (u + length, h - 3.8),
    ]
    faces = []
    for side, shade in ((v, "right"), (v + 0.06, "left")):
        faces.append(
            Face(
                shade,
                CONCRETE,
                [
                    iso(u, side, 0),
                    iso(u + length, side, 0),
                    *[iso(x, side, z) for x, z in reversed(edge)],
                ],
            )
        )
    faces += [
        Face(
            "top", STONE, [iso(a, v, za), iso(b, v, zb), iso(b, v + 0.06, zb), iso(a, v + 0.06, za)]
        )
        for (a, za), (b, zb) in zip(edge, edge[1:], strict=False)
    ]
    return Prim((u, v, u + length, v + 0.06), 0, faces)


SHAPES.update(
    {
        "unit/rebels": [
            *rebel_soldier(0.609, 0.828, 0.012),
            *rebel_soldier(0.828, 0.609, -0.012),
            *rebel_soldier(0.9375, 0.9375, 0.008),
        ],
        "overlay/ruined": [
            # 施設画像を置き換える。地面全体を塗らず、低い壁と崩れた石だけを残す。
            broken_wall(0.24, 0.24, 0.38, 7),
            box(0.24, 0.3, 0.3, 0.6, 0, 4, CONCRETE),
            box(0.6, 0.3, 0.67, 0.48, 0, 5.5, CONCRETE),
            broken_wall(0.44, 0.67, 0.28, 4),
            *[
                crag(u, v, u + 0.15, v + 0.14, h, STONE)
                for u, v, h in (
                    (0.32, 0.43, 3),
                    (0.5, 0.48, 3.5),
                    (0.65, 0.54, 2),
                    (0.22, 0.65, 2.5),
                )
            ],
        ],
    }
)


# --- 軍事第2部の施設・戦車・重ねる印（Claude が作り直した分）-----------------------


def wall_slab(
    a: tuple[float, float],
    b: tuple[float, float],
    t: float,
    z0: float,
    h: float,
    c: str,
    top: str | None = None,
) -> Prim:
    """線 a→b に沿う厚さ t の壁（向きは自由）。両端は t/2 のばして隣の壁と重ねる。"""
    (au, av), (bu, bv) = a, b
    n = math.hypot(bu - au, bv - av)
    du, dv = (bu - au) / n, (bv - av) / n
    nu, nv = -dv, du  # 左の法線
    e = t / 2
    p0 = (au - du * e, av - dv * e)
    p1 = (bu + du * e, bv + dv * e)
    q = [
        (p0[0] + nu * e, p0[1] + nv * e),
        (p1[0] + nu * e, p1[1] + nv * e),
        (p1[0] - nu * e, p1[1] - nv * e),
        (p0[0] - nu * e, p0[1] - nv * e),
    ]
    faces = []
    for s, side in ((0, 1.0), (2, -1.0)):  # q[s]→q[s+1] が法線 ±(nu, nv) の長い面
        gu, gv = nu * side, nv * side
        if gu + gv <= 0.02:
            continue  # 奥を向く面は見えない
        k = 0.66 + 0.16 * (0.5 + 0.5 * (gv - gu) / (abs(gu) + abs(gv)))
        pts = [
            iso(*q[s], z0),
            iso(*q[(s + 1) % 4], z0),
            iso(*q[(s + 1) % 4], z0 + h),
            iso(*q[s], z0 + h),
        ]
        faces.append(Face("left", c, pts, k=k))
    faces.append(Face("top", top or c, [iso(*p, z0 + h) for p in q]))
    us, vs = [p[0] for p in q], [p[1] for p in q]
    return Prim((min(us), min(vs), max(us), max(vs)), z0, faces)


def octagon(
    r: float = 0.4, cu: float = 0.5, cv: float = 0.5, cut: float = 0.38
) -> list[tuple[float, float]]:
    """角を落とした四角（八角形）の頂点。cut は辺の長さの割合。"""
    k = r * cut
    return [
        (cu - r + k, cv - r),
        (cu + r - k, cv - r),
        (cu + r, cv - r + k),
        (cu + r, cv + r - k),
        (cu + r - k, cv + r),
        (cu - r + k, cv + r),
        (cu - r, cv + r - k),
        (cu - r, cv - r + k),
    ]


def launcher(u: float, v: float, tubes: int = 4) -> list[Prim]:
    """防空の発射機: 台車に斜めに並んだ細い筒（奥へ上がる）。"""
    parts = [
        box(u, v, u + 0.26, v + 0.24, 0, 1.4, COAL),
        box(u + 0.02, v + 0.02, u + 0.24, v + 0.22, 1.4, 2.4, MILITARY, MILITARY_DARK),
    ]
    for i in range(tubes):
        vv = v + 0.045 + i * 0.045
        parts.append(tiered(2, strut((u + 0.2, vv, 4), (u + 0.02, vv, 13), 2.3, MILITARY_DARK))[0])
    return parts


def dead_tree(u: float, v: float, h: float) -> list[Prim]:
    return [
        cylinder(u, v, 0.014, 0, h, r_top=0.008, c=WOOD),
        strut((u, v, h * 0.6), (u + 0.05, v - 0.03, h * 0.95), 0.7, WOOD),
        strut((u, v, h * 0.7), (u - 0.045, v + 0.035, h * 1.0), 0.7, WOOD),
    ]


def blob(cu: float, cv: float, ru: float, rv: float, c: str, seed: int) -> Prim:
    """地面の不規則な斑（ふちを少し崩した楕円）。"""
    pts = []
    for i in range(12):
        a = i * math.pi / 6
        j = 0.78 + 0.22 * ((seed * 7 + i * 5) % 6) / 5
        pts.append((cu + math.cos(a) * ru * j, cv + math.sin(a) * rv * j))
    return patch(pts, c)


SCORCH = "#4a3a2c"
SCORCH_LIGHT = "#6b5440"
FALLOUT = "#7d8470"
FALLOUT_LIGHT = "#98a08a"


def plinth(top: float = 2.4) -> list[Prim]:
    """平地にも山にも置ける、地面まで届く一続きのコンクリートの台。"""
    return [
        box(0.08, 0.08, 0.92, 0.92, 0, top, CONCRETE, PAVEMENT),
        box(0.14, 0.14, 0.86, 0.86, top, 0.35, STONE, PAVEMENT),
    ]


def earth_bunker(u0: float, v0: float, u1: float, v1: float) -> list[Prim]:
    """土を盛った細長い弾薬庫（かまぼこ形）。奥行き方向の端に黒い扉。"""
    return [
        box(u0, v0, u1, v1, 0.5, 2.6, SOIL),
        gable(u0, v0, u1, v1, 3.1, 2.8, "u", SOIL, SOIL),
        *pane_row("u", u1, v0 + 0.02, v1 - 0.02, [0.5], 3.4, 1, v1 - v0 - 0.04, COAL),
    ]


def gantry_tower(u: float, v: float, h: float) -> list[Prim]:
    """組み立ての塔: 4 本の柱と、段ごとの渡し板だけの細い格子（中は空けておく）。"""
    w = 0.05
    parts = [
        box(u - w, v - w, u + w, v + w, 0.5, 1.0, CONCRETE),
    ]
    for du, dv in ((-w, -w), (w, -w), (-w, w), (w, w)):
        parts.append(
            box(u + du - 0.007, v + dv - 0.007, u + du + 0.007, v + dv + 0.007, 1.5, h, IRON)
        )
    for k in range(1, 5):
        z = 1.5 + h * k / 5
        parts.append(
            box(u - w - 0.007, v - w - 0.007, u + w + 0.007, v + w + 0.007, z, 0.7, IRON, METAL)
        )
    return parts


def standing_missile(u: float, v: float, z0: float, h: float) -> list[Prim]:
    """発射台に立った白いミサイル（先の赤は小さく 1 か所）。"""
    return [
        cylinder(u, v, 0.05, z0, h, c=WHITE),
        cone(u, v, 0.05, 7, z0 + h, c=RED),
    ]


def fortress_walls() -> list[Prim]:
    pts = octagon(0.4)
    parts = [patch(octagon(0.37), PAVEMENT)]
    parts += tiered(0, box(0.08, 0.08, 0.92, 0.92, 0, 0.4, SOIL, SOIL))
    for i, p in enumerate(pts):
        parts.append(wall_slab(p, pts[(i + 1) % 8], 0.085, 0.4, 10, CONCRETE, STONE))
    # 斜めの角の砲塔: 丸い台に載せた角ばった砲室と、軸に沿った短い砲身
    for i, d in ((1, (1, 0)), (3, (1, 0)), (5, (0, 1)), (7, (-1, 0))):
        a, b = pts[i], pts[(i + 1) % 8]
        u, v = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
        parts.append(cylinder(u, v, 0.075, 10.4, 2.4, c=CONCRETE, cap_c=STONE))
        parts.append(
            box(u - 0.045, v - 0.045, u + 0.045, v + 0.045, 12.8, 2.6, MILITARY, MILITARY_DARK)
        )
        du, dv = d
        if du:
            parts.append(
                box(
                    u + (0.045 if du > 0 else -0.14),
                    v - 0.016,
                    u + (0.14 if du > 0 else -0.045),
                    v + 0.016,
                    13.7,
                    1.0,
                    COAL,
                )
            )
        else:
            parts.append(box(u - 0.016, v + 0.045, u + 0.016, v + 0.14, 13.7, 1.0, COAL))
    # 中央の司令棟
    parts += [
        box(0.4, 0.4, 0.6, 0.6, 0.4, 11, CONCRETE, STONE),
        *pane_row("v", 0.6, 0.44, 0.56, [3.2], 2.4, 1, 0.1, COAL),
        box(0.385, 0.385, 0.615, 0.615, 11.4, 1.4, MILITARY_DARK),
    ]
    return parts


SHAPES.update(
    {
        "facility/arms_plant": [
            *tiered(0, box(0.06, 0.06, 0.94, 0.94, 0, 0.5, CONCRETE, PAVEMENT)),
            # 窓のない低く長い組み立て棟（平らな屋根と換気の箱）と、引き込み線の扉
            box(0.1, 0.1, 0.7, 0.44, 0.5, 9, MILITARY, MILITARY_DARK),
            *[box(0.16 + i * 0.17, 0.2, 0.26 + i * 0.17, 0.34, 9.5, 1.8, METAL) for i in range(3)],
            *pane_row("v", 0.44, 0.16, 0.64, [0.5], 6.4, 2, 0.17, COAL),
            *pane_row("u", 0.7, 0.16, 0.38, [5.2], 1.8, 3, 0.05, GLASS),
            cylinder(0.78, 0.2, 0.045, 0.5, 18, c=IRON, cap_c=COAL),
            # 土を盛った細長い弾薬庫 2 つと、積んだ木箱、トラック
            *earth_bunker(0.1, 0.52, 0.5, 0.68),
            *earth_bunker(0.1, 0.76, 0.5, 0.92),
            box(0.58, 0.54, 0.7, 0.66, 0.5, 1.8, WOOD),
            box(0.6, 0.56, 0.68, 0.64, 2.3, 1.8, WOOD),
            box(0.74, 0.52, 0.88, 0.62, 0.5, 2.0, MILITARY_DARK),
            box(0.74, 0.62, 0.88, 0.66, 0.5, 2.0, COAL),
            box(0.58, 0.74, 0.7, 0.78, 0.5, 1.2, IRON),
        ],
        "facility/electronics_plant": [
            *tiered(0, box(0.06, 0.06, 0.94, 0.94, 0, 0.5, CONCRETE, PAVEMENT)),
            box(0.1, 0.1, 0.9, 0.52, 0.5, 13, WHITE, PAVEMENT),
            # 壁にそろえた大きな窓の面（2 階分）
            *pane_row("u", 0.9, 0.14, 0.48, [2.8, 7.8], 4, 4, 0.07, "#7fb3d1"),
            *pane_row("v", 0.52, 0.5, 0.86, [2.8, 7.8], 4, 4, 0.075, "#7fb3d1"),
            *[box(0.2 + i * 0.16, 0.2, 0.3 + i * 0.16, 0.36, 13.5, 2.4, METAL) for i in range(4)],
            # 窓で囲んだ立方体の清浄室
            box(0.1, 0.58, 0.42, 0.9, 0.5, 20, "#a9cde0", WHITE),
            *pane_row("v", 0.9, 0.14, 0.38, [3, 10], 5.4, 3, 0.06, WHITE),
            *pane_row("u", 0.42, 0.62, 0.86, [3, 10], 5.4, 3, 0.06, WHITE),
            cylinder(0.68, 0.76, 0.07, 0.5, 11, c=METAL, cap_c=PAVEMENT),
            cylinder(0.82, 0.7, 0.05, 0.5, 8, c=METAL, cap_c=PAVEMENT),
            *car(0.54, 0.62, "#4f8fb8"),
            *car(0.54, 0.72, WHITE),
        ],
        "facility/fortress": fortress_walls(),
        "facility/missile_base": [
            *plinth(),
            # 起き上がった発射機の上の白いミサイル
            box(0.32, 0.34, 0.58, 0.6, 2.75, 2.6, MILITARY, MILITARY_DARK),
            *standing_missile(0.45, 0.47, 5.35, 21),
            # 丸い格納の蓋が 2 つと、土を盛った管理の壕
            *[
                cylinder(u, v, 0.075, 2.75, 0.7, c=IRON, cap_c=METAL)
                for u, v in ((0.72, 0.3), (0.3, 0.72))
            ],
            box(0.6, 0.6, 0.82, 0.82, 2.75, 3.0, CONCRETE, STONE),
            gable(0.6, 0.6, 0.82, 0.82, 5.75, 1.6, "u", SOIL, SOIL),
            *pane_row("u", 0.82, 0.66, 0.76, [2.75], 2.0, 1, 0.1, COAL),
        ],
        "facility/air_defense": [
            *tiered(0, box(0.06, 0.06, 0.94, 0.94, 0, 0.5, SOIL, SOIL)),
            *launcher(0.14, 0.14),
            *launcher(0.5, 0.52),
            box(0.58, 0.14, 0.72, 0.28, 0.5, 5, MILITARY, MILITARY_DARK),
            dome(0.65, 0.21, 0.07, 5.5, 5, WHITE),
            *[
                box(0.06 + i * 0.075, 0.06, 0.12 + i * 0.075, 0.1, 0.5, 2, SOIL, STONE)
                for i in range(11)
            ],
            *[
                box(0.06, 0.06 + i * 0.075, 0.1, 0.12 + i * 0.075, 0.5, 2, SOIL, STONE)
                for i in range(11)
            ],
        ],
        "facility/nuclear_facility": [
            *plinth(),
            cylinder(0.36, 0.4, 0.22, 2.75, 12, c=CONCRETE, cap_c=STONE),
            dome(0.36, 0.4, 0.22, 14.75, 10, "#d8d3c8"),
            box(0.62, 0.16, 0.86, 0.84, 2.75, 8, CONCRETE, ROOF_STEEL),
            *pane_row("u", 0.86, 0.2, 0.8, [6.2], 1.8, 7, 0.045, GLASS),
            box(0.18, 0.66, 0.36, 0.84, 2.75, 4, CONCRETE, STONE),
            *pane_row("v", 0.84, 0.21, 0.33, [3.8], 1.6, 1, 0.07, COAL),
            cylinder(0.5, 0.78, 0.028, 2.75, 18, r_top=0.022, c=WHITE),
        ],
        "overlay/battlefield": [
            # 焼けた地面（大きな斑 4 つ）に、えぐれた穴と折れた杭
            blob(0.5, 0.5, 0.44, 0.36, SCORCH, 1),
            blob(0.26, 0.74, 0.3, 0.22, SCORCH, 3),
            blob(0.76, 0.28, 0.28, 0.22, SCORCH, 5),
            blob(0.74, 0.74, 0.24, 0.2, SCORCH, 2),
            *[
                p
                for u, v, r in (
                    (0.42, 0.4, 0.14),
                    (0.68, 0.6, 0.11),
                    (0.24, 0.62, 0.1),
                    (0.78, 0.26, 0.09),
                )
                for p in (
                    blob(u, v, r * 1.35, r, SCORCH_LIGHT, 2),
                    blob(u, v, r, r * 0.72, COAL, 4),
                )
            ],
            *[
                box(u, v, u + 0.025, v + 0.025, 0, h, WOOD)
                for u, v, h in ((0.56, 0.3, 5), (0.34, 0.48, 3.5), (0.62, 0.78, 4))
            ],
        ],
        "overlay/occupied": [
            # 左の隅に建つ見張り台（町の屋根と重ならない）と、手前の 2 辺に沿う柵、土嚢の検問
            *[
                box(0.03 + du, 0.84 + dv, 0.05 + du, 0.86 + dv, 0, 13, WOOD)
                for du, dv in ((0, 0), (0.1, 0), (0, 0.1), (0.1, 0.1))
            ],
            box(0.02, 0.83, 0.16, 0.97, 6, 0.5, WOOD),
            box(0.0, 0.81, 0.18, 0.99, 13, 0.7, WOOD),
            box(0.015, 0.825, 0.165, 0.975, 13.7, 3.8, MILITARY, MILITARY_DARK),
            *pane_row("v", 0.975, 0.04, 0.14, [14.9], 1.4, 1, 0.1, DARK),
            *pane_row("u", 0.165, 0.86, 0.96, [14.9], 1.4, 1, 0.1, DARK),
            box(-0.01, 0.8, 0.19, 1.0, 17.5, 0.9, MILITARY_DARK),
            # 柵: 左前の辺（v = 0.96）と右前の辺（u = 0.96）に沿って、通り口の手前まで
            *[
                p
                for i in range(7)
                for p in (box(0.24 + i * 0.06, 0.95, 0.26 + i * 0.06, 0.97, 0, 4.4, WOOD),)
            ],
            box(0.24, 0.955, 0.62, 0.965, 3.3, 0.5, IRON),
            *[box(0.95, 0.04 + i * 0.1, 0.97, 0.06 + i * 0.1, 0, 4.4, WOOD) for i in range(7)],
            box(0.955, 0.04, 0.965, 0.72, 3.3, 0.5, IRON),
            # 検問: 開けた通り口の両わきの土嚢と、赤白の遮断棒
            *[
                box(0.64 + i * 0.05, 0.9, 0.69 + i * 0.05, 0.98, 0, 1.6, SAND, STONE)
                for i in range(2)
            ],
            *[
                box(0.64 + i * 0.05, 0.9, 0.69 + i * 0.05, 0.98, 1.6, 1.6, SAND, STONE)
                for i in range(1)
            ],
            *[
                box(0.82 + i * 0.05, 0.9, 0.87 + i * 0.05, 0.98, 0, 1.6, SAND, STONE)
                for i in range(2)
            ],
            box(0.62, 0.935, 0.62 + 0.026, 0.965, 0, 5.2, IRON),
            box(0.62, 0.944, 0.88, 0.956, 5.2, 0.9, WHITE),
            *[box(0.68 + k * 0.1, 0.944, 0.72 + k * 0.1, 0.956, 5.2, 0.9, RED) for k in range(2)],
        ],
        "overlay/contaminated": [
            # 灰黄色に変わった地面の斑、枯れ木、白く枯れた草
            blob(0.5, 0.5, 0.46, 0.38, FALLOUT, 2),
            blob(0.26, 0.74, 0.3, 0.22, FALLOUT, 4),
            blob(0.76, 0.28, 0.28, 0.22, FALLOUT, 1),
            blob(0.74, 0.74, 0.22, 0.18, FALLOUT, 3),
            blob(0.5, 0.52, 0.26, 0.2, FALLOUT_LIGHT, 3),
            blob(0.3, 0.3, 0.1, 0.08, FALLOUT_LIGHT, 5),
            blob(0.7, 0.62, 0.09, 0.07, FALLOUT_LIGHT, 1),
            *dead_tree(0.2, 0.32, 13),
            *dead_tree(0.84, 0.66, 11),
            *dead_tree(0.6, 0.88, 9),
            *dead_tree(0.44, 0.14, 8),
        ],
    }
)


# --- 記念碑（フェーズ4-1。設計書 タブ 2 の PO-47）--------------------------------------------

BLACK_STONE = "#2f3236"
GRANITE = "#8a8d91"
BRONZE = "#7a6640"
OBELISK = "#efeae0"
STEEL_SILVER = "#b8bec4"
MONUMENT_PLAZA = "#d9d4c8"


def _plaza(r: float = 0.86) -> Prim:
    """記念碑の足元の石畳（どの碑も共通）。"""
    return box(1 - r, 1 - r, r, r, 0, 0.6, CONCRETE, MONUMENT_PLAZA)


TOWER_RED = "#d1432c"  # 展望塔の赤（鉄骨と、大展望台の帯）
LEADER_COAT = "#6b5a38"  # 元首の像の外套（青銅の暗い面）
LEADER_FACE = "#9c8454"  # 元首の像の顔と手（磨いた青銅）
WORKER_BLUE = "#7f8f9e"  # 労働者の像の作業ズボン
SKY_BLUE = "#7fb2d6"  # 平和の碑の青い板
OLIVE = "#6f8a3c"
TICK_GREEN = "#3f9a52"  # 検証の碑のチェック


def triumphal_arch() -> list[Prim]:
    """戦いの碑: 凱旋門。4 本の脚の上に、門の穴をあけた厚い壁がのる（凱旋門の雰囲気だけ）。

    手前の左の面に大きな門、右の面に小さな門があり、脚のあいだから向こうが見える。
    門の上は彫刻の帯（暗い帯に明るい縦の刻み）、脚には上が丸い彫刻の板。下に火は置かない。
    """
    zs, zt = 10.0, 30.0
    u0, u1, v0, v1 = 0.1, 0.9, 0.27, 0.73
    big = arc_pts(0.5, 0.17, zs, 21.5)
    small = arc_pts(0.5, 0.1, zs, 17.0)
    parts = [_plaza(0.94), box(0.07, 0.24, 0.93, 0.76, 0.6, 1.6, CREAM, "#f1e9d6")]
    zb = 2.2
    for pu0, pu1 in ((u0, 0.33), (0.67, u1)):
        for pv0, pv1 in ((v0, 0.4), (0.6, v1)):
            parts.append(box(pu0, pv0, pu1, pv1, zb, zs - zb, SAND, CREAM))
    parts.append(
        Prim(
            (u0, v0, u1, v1),
            zs,
            [
                Face(
                    "top",
                    CREAM,
                    [iso(u0, v0, zt), iso(u1, v0, zt), iso(u1, v1, zt), iso(u0, v1, zt)],
                ),
                holed_face("v", v1, u0, u1, zs, zt, big, SAND, "left"),
                holed_face("u", u1, v0, v1, zs, zt, small, SAND, "right"),
            ],
        )
    )
    parts.append(box(0.085, 0.255, 0.915, 0.745, zt - 0.4, 2.2, CREAM, "#f1e9d6"))  # 主軒
    relief, band, tick = "#b9a877", "#a08f5c", "#cdbd8d"
    parts.append(plane_poly("v", v1, [(0.11, 25), (0.89, 25), (0.89, 29), (0.11, 29)], band, 1))
    parts.append(plane_poly("u", u1, [(0.29, 25), (0.71, 25), (0.71, 29), (0.29, 29)], band, 1))
    for wall, fixed, a0, n, step in (("v", v1, 0.14, 13, 0.06), ("u", u1, 0.32, 5, 0.08)):
        for i in range(n):
            a = a0 + i * step
            pts = [(a, 25.8), (a + 0.022, 25.8), (a + 0.022, 28.2), (a, 28.2)]
            parts.append(plane_poly(wall, fixed, pts, tick, 2))

    def panel(wall: str, fixed: float, a0: float, a1: float, z0: float, z1: float) -> Prim:
        """脚の彫刻の板（上が丸い）。"""
        am, w = (a0 + a1) / 2, (a1 - a0) / 2
        top = [
            (am - w * math.cos(math.pi * i / 8), z1 + w * 28 * math.sin(math.pi * i / 8))
            for i in range(9)
        ]
        return plane_poly(wall, fixed, [(a0, z0), (a1, z0), *top[::-1]], relief, 1)

    for a0, a1 in ((0.145, 0.295), (0.705, 0.855)):
        parts.append(panel("v", v1, a0, a1, 4.6, 16.0))
    for b0, b1 in ((0.315, 0.385), (0.615, 0.685)):
        parts.append(panel("u", u1, b0, b1, 4.6, 10.0))
    return parts


def leader_statue(z0: float = 13.0, h: float = 28) -> list[Prim]:
    """元首の像: 外套に帽子の全身。右手を高く上げ、左手は下げる。"""
    u, v = 0.5, 0.5
    zs = z0 + h * 0.8
    parts = person(
        u, v, z0, h, LEADER_COAT, "#52452b", LEADER_FACE, True, LEADER_COAT, "#4a3f26", "#3f351f"
    )
    parts += arm_down(u, v, zs, h, LEADER_COAT, -1, LEADER_FACE)
    parts.append(strut((u + 0.1, v, zs - 1.2), (u + 0.215, v + 0.01, zs + 5.0), 2.6, LEADER_COAT))
    parts.append(box(u + 0.2, v - 0.02, u + 0.24, v + 0.02, zs + 4.6, 2.2, LEADER_FACE))
    return parts


def worker_statue(z0: float = 13.0, h: float = 28) -> list[Prim]:
    """労働者の像: 帽子・前かけ・作業ズボンの全身。右手に金づちを高くかかげ、左手は下げる。"""
    u, v = 0.5, 0.5
    zs = z0 + h * 0.8
    hand = "#d4d9dd"
    parts = person(
        u, v, z0, h, STEEL_SILVER, WORKER_BLUE, hand, False, "#8a949c", "#6e747a", "#5c6268"
    )
    parts += arm_down(u, v, zs, h, STEEL_SILVER, -1, hand)
    apron = [(u - 0.06, z0 + h * 0.3), (u + 0.06, z0 + h * 0.3)]
    apron += [(u + 0.07, z0 + h * 0.6), (u - 0.07, z0 + h * 0.6)]
    parts.append(plane_poly("v", v + 0.036, apron, "#8c6b43", 1))
    parts.append(strut((u + 0.105, v, zs - 1.0), (u + 0.14, v, zs + 8.0), 2.6, STEEL_SILVER))
    parts.append(box(u + 0.125, v - 0.02, u + 0.16, v + 0.02, zs + 7.4, 2.0, hand))
    parts.append(strut((u + 0.143, v, zs + 8.2), (u + 0.143, v, zs + 15.5), 1.2, WOOD))
    parts.append(box(u + 0.1, v - 0.026, u + 0.186, v + 0.026, zs + 14.0, 3.0, IRON, "#6d6a66"))
    return parts


# 白い鳩（右向き、中心からのピクセル）と、チェック
DOVE = [
    (-8.5, -1.6), (-5, -2.7), (-1, -3.3), (2.5, -2.3), (4.2, -0.5), (4.7, 1.4), (5.7, 2.4),
    (7.4, 2.0), (5.9, 3.3), (4.7, 4.2), (3.4, 3.8), (2.4, 2.2), (1.2, 1.4), (1.6, 4.8),
    (-0.4, 7.2), (-3.2, 8.4), (-3.6, 5.0), (-4.0, 2.2), (-6.4, 1.4), (-9, 0.4),
]  # fmt: skip
CHECK = [(-6.2, 0.3), (-4.4, 2.0), (-2.6, 0.0), (3.8, 6.6), (6.0, 4.7), (-2.5, -4.6)]


def dove_wall() -> list[Prim]:
    """平和の碑: 青い板に白い鳩の浮き彫りがある、白い石の壁。両わきにオリーブの木。"""
    return [
        _plaza(),
        box(0.14, 0.4, 0.86, 0.6, 0.6, 2.0, GRANITE, "#a4a7ab"),
        box(0.18, 0.44, 0.82, 0.56, 2.6, 17, WHITE, "#e6e2d8"),
        box(0.16, 0.42, 0.84, 0.58, 19.6, 1.4, WHITE, "#f1eee6"),
        plane_poly("v", 0.56, [(0.24, 5), (0.76, 5), (0.76, 18.5), (0.24, 18.5)], SKY_BLUE, 1),
        px_poly("v", 0.56, 0.5, 9.2, DOVE, "#fbfbf7", 2, 1.0, k=1.0),
        *broadleaf(0.14, 0.8, 3.4, 9),
        *broadleaf(0.84, 0.8, 3.4, 9),
    ]


def peace_ring() -> list[Prim]:
    """平和の碑（別案）: 白い石の輪の中に鳩。"""
    return [
        _plaza(),
        box(0.3, 0.38, 0.7, 0.62, 0.6, 2.4, GRANITE, "#a4a7ab"),
        box(0.4, 0.44, 0.6, 0.56, 3.0, 4.6, WHITE, "#e6e2d8"),
        plane_poly("v", 0.5, ellipse_pts(0.5, 19.0, 8.2, 20)[:-1], SKY_BLUE),
        *ring_plane("v", 0.5, 0.5, 19.0, 11.5, 7.4, WHITE, 24),
        px_poly("v", 0.5, 0.5, 19.0, DOVE, "#fbfbf7", 2, 0.7, k=1.0),
        *broadleaf(0.2, 0.78, 3.4, 9),
        *broadleaf(0.8, 0.8, 3.4, 9),
    ]


def peace_fountain() -> list[Prim]:
    """平和の碑（別案）: 円い水盤の真ん中の柱に、小さな平和の灯。"""
    return [
        _plaza(),
        cylinder(0.5, 0.5, 0.32, 0.6, 1.8, c=GRANITE, cap_c="#a4a7ab"),
        cylinder(0.5, 0.5, 0.27, 2.4, 0.6, c=WHITE, cap_c=SKY_BLUE),
        cylinder(0.5, 0.5, 0.075, 3.0, 10, c=WHITE),
        cylinder(0.5, 0.5, 0.1, 13, 2.2, c=GRANITE, cap_c="#a4a7ab"),
        cylinder(0.5, 0.5, 0.05, 15.2, 1.2, c=IRON),
        flame(0.5, 0.5, 16.4, 6),
        *broadleaf(0.2, 0.78, 3.4, 9),
        *broadleaf(0.8, 0.8, 3.4, 9),
    ]


def balance_scale() -> list[Prim]:
    """帳簿の碑（別案）: 金の天秤。借方と貸方がいつも等しいことを、釣り合った二つの皿で表す。"""
    zb = 28.0
    parts = [
        _plaza(),
        box(0.3, 0.38, 0.7, 0.62, 0.6, 2.4, GRANITE, "#a4a7ab"),
        box(0.4, 0.44, 0.6, 0.56, 3.0, 2.0, CONCRETE, "#d7d2c6"),
        box(0.465, 0.465, 0.535, 0.535, 5.0, 19, WHITE, "#e6e2d8"),
        box(0.45, 0.45, 0.55, 0.55, 24, 1.2, GRANITE, "#a4a7ab"),
        cylinder(0.5, 0.5, 0.03, 25.2, 3.0, c=GOLD),
        box(0.2, 0.485, 0.8, 0.515, zb, 1.4, GOLD, "#e8c25c"),
    ]
    for u in (0.2, 0.8):
        parts.append(strut((u, 0.5, zb), (u - 0.1, 0.5, 18), 0.7, IRON))
        parts.append(strut((u, 0.5, zb), (u + 0.1, 0.5, 18), 0.7, IRON))
        parts.append(cylinder(u, 0.5, 0.12, 17, 1.4, c=GOLD))
        for k in range(3):
            parts.append(cylinder(u, 0.5, 0.045, 18.4 + 1.1 * k, 1.0, c="#f0d060", cap_c="#f7e28a"))
    return parts


def open_ledger() -> list[Prim]:
    """帳簿の碑: 立てた開き帳簿。罫線と、真ん中の赤い線で左右に分かれる。"""
    parts = [
        _plaza(),
        box(0.14, 0.36, 0.86, 0.64, 0.6, 2.6, GRANITE, "#a4a7ab"),
        box(0.18, 0.42, 0.82, 0.5, 3.2, 24, "#6b4a3a", "#7d5a48"),
        box(0.21, 0.5, 0.495, 0.52, 4.6, 21, CREAM, "#f3ead6"),
        box(0.505, 0.5, 0.79, 0.52, 4.6, 21, CREAM, "#f3ead6"),
        box(0.495, 0.5, 0.505, 0.525, 4.6, 21, "#a8483a"),
    ]
    for a0, a1 in ((0.235, 0.47), (0.53, 0.765)):
        for k in range(8):
            z = 8.0 + 2.2 * k
            parts.append(
                plane_poly(
                    "v", 0.52, [(a0, z), (a1, z), (a1, z + 0.55), (a0, z + 0.55)], "#7b6f5b", 1
                )
            )
        a = a0 + (a1 - a0) * 0.62
        parts.append(
            plane_poly(
                "v", 0.52, [(a, 7.6), (a + 0.006, 7.6), (a + 0.006, 25.2), (a, 25.2)], "#a8483a", 1
            )
        )
    return parts


def check_slab() -> list[Prim]:
    """検証の碑: 黒い石板の白い面に、緑のチェック（確かめた印）。"""
    return [
        _plaza(),
        box(0.24, 0.38, 0.76, 0.62, 0.6, 2.4, GRANITE, "#a4a7ab"),
        box(0.3, 0.45, 0.7, 0.55, 3.0, 25, "#3d4044", "#55595e"),
        plane_poly("v", 0.55, [(0.32, 7), (0.68, 7), (0.68, 25), (0.32, 25)], "#f1eee6", 1),
        px_poly("v", 0.55, 0.5, 16, CHECK, TICK_GREEN, 2, 1.0),
    ]


def magnifier() -> list[Prim]:
    """検証の碑（別案）: 台に立てた虫眼鏡。レンズの中に緑のチェック。"""
    r_out, r_in = 8.5, 6.6
    a, z = 0.5, 24.0
    return [
        _plaza(),
        box(0.24, 0.38, 0.76, 0.62, 0.6, 2.4, GRANITE, "#a4a7ab"),
        box(0.34, 0.44, 0.66, 0.56, 3.0, 2.4, "#3d4044", "#55595e"),
        strut((a - 0.07, 0.5, z - 6.2), (a - 0.17, 0.5, 5.4), 2.4, "#3d4044"),
        plane_poly("v", 0.5, ellipse_pts(a, z, r_in, 18)[:-1], "#cfe6f3"),
        *ring_plane("v", 0.5, a, z, r_out, r_in - 0.4, STEEL_SILVER, 22),
        px_poly("v", 0.5, a, z, CHECK, TICK_GREEN, 2, 0.85),
    ]


# 数案を出すときの別の案（theme.yaml には載せない。--spare で別のフォルダに書き出す）
ALTERNATES: dict[str, list[Prim]] = {
    "facility/monument_peace_ring": peace_ring(),
    "facility/monument_peace_fountain": peace_fountain(),
    "facility/monument_ledger_scale": balance_scale(),
    "facility/monument_verification_magnifier": magnifier(),
}

SHAPES.update(
    {
        # モノリス: 何も刻まれていない黒い石板（箱庭の原点）。低い台の上に立つ
        "facility/monument_monolith": [
            _plaza(),
            box(0.3, 0.3, 0.7, 0.7, 0.6, 1.6, GRANITE, "#a4a7ab"),
            box(0.43, 0.36, 0.55, 0.64, 2.2, 28, BLACK_STONE, "#4a4e53"),
        ],
        # 自作の記念碑: 低い台に、絵を入れる額（白い板に木の枠）が立つ
        "facility/monument_custom": [
            _plaza(),
            box(0.28, 0.28, 0.72, 0.72, 0.6, 3, GRANITE, "#a4a7ab"),
            box(0.3, 0.46, 0.7, 0.54, 3.6, 22, WOOD),
            box(0.33, 0.54, 0.67, 0.545, 5.6, 18, WHITE),
            *flag(0.7, 0.62, 3.6, 8, YELLOW, 0.06),
        ],
        # 建国記念碑: 白いオベリスク（細い四角い柱が、先へすぼまってとがる）
        "facility/monument_founding": [
            _plaza(),
            box(0.3, 0.3, 0.7, 0.7, 0.6, 3.0, GRANITE, "#a4a7ab"),
            box(0.36, 0.36, 0.64, 0.64, 3.6, 3.0, "#c9c3b8", "#d7d2c6"),
            box(0.42, 0.42, 0.58, 0.58, 6.6, 3.4, OBELISK),
            box(0.44, 0.44, 0.56, 0.56, 10, 24, OBELISK),
            hip(0.44, 0.44, 0.56, 0.56, 34, 6, "#d9d2c0"),
        ],
        "facility/monument_peace": dove_wall(),
        "facility/monument_battle": triumphal_arch(),
        # 慰霊碑: 低い黒御影の台と、白い花、小さな灯
        "facility/monument_cenotaph": [
            _plaza(),
            box(0.22, 0.32, 0.78, 0.68, 0.6, 5, BLACK_STONE, "#4a4e53"),
            box(0.3, 0.38, 0.7, 0.62, 5.6, 2.4, GRANITE, "#a4a7ab"),
            *[
                box(u, 0.24, u + 0.05, 0.29, 0.6, 2.2, WHITE, "#f4f1ea")
                for u in (0.28, 0.4, 0.52, 0.64)
            ],
            *[box(u, 0.71, u + 0.05, 0.76, 0.6, 2.2, YELLOW) for u in (0.34, 0.5, 0.66)],
            cylinder(0.5, 0.5, 0.05, 8, 3, c=IRON),
            flame(0.5, 0.5, 11, 5),
        ],
        # 元首の像: 低い台座の上の青銅の像
        "facility/monument_leader": [
            _plaza(),
            box(0.3, 0.3, 0.7, 0.7, 0.6, 2.6, GRANITE, "#a4a7ab"),
            box(0.38, 0.38, 0.62, 0.62, 3.2, 8.4, CONCRETE, "#d7d2c6"),
            box(0.36, 0.36, 0.64, 0.64, 11.6, 1.4, GRANITE, "#a4a7ab"),
            *leader_statue(),
        ],
        # 労働者の像: 煉瓦の台座の上に、金づちをかかげる像。台座には歯車と、前の赤い旗
        "facility/monument_worker": [
            _plaza(),
            box(0.28, 0.32, 0.72, 0.68, 0.6, 3.4, "#8c4a3c", "#a8604a"),
            box(0.36, 0.38, 0.64, 0.62, 4.0, 8.6, CONCRETE, "#d7d2c6"),
            box(0.345, 0.365, 0.655, 0.635, 12.6, 0.4, GRANITE, "#a4a7ab"),
            cog("v", 0.62, 0.5, 8.4, 3.2, "#8c4a3c"),
            *worker_statue(),
            *flag(0.74, 0.3, 4.0, 14, RED, 0.08),
        ],
        "facility/monument_ledger": open_ledger(),
        "facility/monument_verification": check_slab(),
    }
)


# --- 都市と大都市（採用は細長い棟と双子の塔。ほかは ALTERNATES） ----------------------

WIN = "#6f8aa3"
WIN_DARK = "#4f6c86"
WIN_LIGHT = "#8aa5ba"
SIDE_GRAY = "#8f969c"  # 屋上の面の色（高層の側面でない部分）
ROOF_CAP = "#eee8da"  # 屋根の縁
ROOF_CAP_SIDE = "#cfc8b8"
LAWN = "#84b36a"
LAWN_SIDE = "#6f9a4e"
ROAD = "#6d7177"


def mast(uc: float, vc: float, z: float, h: float, c: str = METAL, tip: str = RED) -> list[Prim]:
    """高層の屋上の細いアンテナ（先の小さな灯）。"""
    return [
        cylinder(uc, vc, 0.014, z, h, r_top=0.004, c=c),
        cylinder(uc, vc, 0.006, z + h, 1.6, c=tip),
    ]


def block_ground(z: float = 0.6) -> list[Prim]:
    """街区の足元の舗装。ほかの形より先に描く。"""
    return tiered(0, box(0.05, 0.05, 0.95, 0.95, 0, z, CONCRETE, PAVEMENT))


def capped(
    u0: float, v0: float, u1: float, v1: float, z0: float, h: float, wall: str, side: str
) -> list[Prim]:
    """壁・屋根の縁がそろった棟（窓は呼び出しで足す）。"""
    return [
        box(u0, v0, u1, v1, z0, h, wall, side),
        box(u0, v0, u1, v1, z0 + h, 1.0, ROOF_CAP, ROOF_CAP_SIDE),
    ]


def banded(
    u0: float, v0: float, u1: float, v1: float, h: float, wall: str, win: str, z0: float = 0.6
) -> list[Prim]:
    """横長の窓の帯（階ごと）に屋根の縁の棟。1 階は石のまま。"""
    return [
        *capped(u0, v0, u1, v1, z0, h, wall, SIDE_GRAY),
        *band_facade(u0, v0, u1, v1, z0 + 4.0, z0 + h - 1.6, 4.2, 2.4, win, 0.03),
    ]


def city_bands() -> list[Prim]:
    """都市（案 1）: 前の 4 つの棟の形のまま、窓の帯と屋根の縁を足しただけ。"""
    return [
        *block_ground(),
        *banded(0.12, 0.12, 0.45, 0.45, 36, "#d9cfbf", WIN_LIGHT),
        *banded(0.55, 0.12, 0.88, 0.42, 26, "#e3dccd", WIN_LIGHT),
        *banded(0.12, 0.55, 0.42, 0.88, 22, "#cfc8bd", WIN_LIGHT),
        *banded(0.52, 0.52, 0.88, 0.88, 42, "#e3dccd", WIN),
        box(0.62, 0.62, 0.78, 0.78, 43.6, 3.0, "#d9cfbf", SIDE_GRAY),
    ]


def pilasters(
    u0: float, v0: float, u1: float, v1: float, z0: float, z1: float, nl: int, nr: int, m: float
) -> list[Prim]:
    """facade の窓の列のあいだに、縦の筋（明るい石の柱形）を貼る。nl・nr は窓の列の数。"""
    parts = []
    for wall, fixed, a0, a1, n in (("v", v1, u0 + m, u1 - m, nl), ("u", u1, v0 + m, v1 - m, nr)):
        step = (a1 - a0) / n
        for i in range(1, n):
            if i % 3:
                continue
            a = a0 + i * step
            pts = [(a - 0.007, z0), (a + 0.007, z0), (a + 0.007, z1), (a - 0.007, z1)]
            parts.append(plane_poly(wall, fixed, pts, "#efe9db", 1))
    return parts


def city_slabs() -> list[Prim]:
    """都市: 平行に並ぶ 2 本の細長い棟（奥が高く、頭に塔屋）と、手前の 2 階建ての店の列
    （赤白の日よけ）。棟のあいだは芝と並木。"""
    z0 = 0.6
    parts = block_ground()
    for u0, v0, u1, v1, h, nl, nr, wall, side in (
        (0.08, 0.08, 0.92, 0.3, 38, 9, 3, "#e3dccd", "#a79e8e"),
        (0.08, 0.4, 0.72, 0.6, 24, 7, 3, "#d6bfa2", "#a58f74"),
    ):
        parts += [
            *capped(u0, v0, u1, v1, z0, h, wall, side),
            *facade(
                u0, v0, u1, v1, z0 + 5.0, z0 + h - 1.2, 4.4, 2.6, nl, nr, WIN_LIGHT, 0.05, 0.04
            ),
            *band_facade(u0, v0, u1, v1, z0 + 0.6, z0 + 4.2, 4.0, 3.0, WIN_DARK, 0.03),
            *pilasters(u0, v0, u1, v1, z0 + 4.6, z0 + h - 0.6, nl, nr, 0.04),
        ]
    parts += [
        # 奥の棟の塔屋と屋上の空調、中の棟の屋上の空調とアンテナ
        box(0.5, 0.12, 0.8, 0.26, 39.6, 5.0, "#d6cdbb", "#a79e8e"),
        box(0.5, 0.12, 0.8, 0.26, 44.6, 0.8, ROOF_CAP, ROOF_CAP_SIDE),
        *mast(0.65, 0.19, 45.4, 9),
        box(0.14, 0.44, 0.3, 0.56, 25.2, 1.8, METAL, "#c0c7ce"),
        box(0.36, 0.45, 0.52, 0.55, 25.2, 1.2, METAL, "#c0c7ce"),
        # 手前の店の列（2 階建て）: 1 階に大きな窓と赤白の日よけ、2 階に窓の列
        box(0.08, 0.72, 0.92, 0.92, z0, 11, STORE_STONE, ROOF_CAP_SIDE),
        *pane_row("v", 0.92, 0.1, 0.9, [z0 + 0.6], 2.6, 7, 0.07, GLASS),
        *pane_row("u", 0.92, 0.74, 0.9, [z0 + 0.6], 2.6, 2, 0.07, GLASS),
        *pane_row("v", 0.92, 0.1, 0.9, [z0 + 6.4], 2.8, 7, 0.07, WIN_LIGHT),
        *pane_row("u", 0.92, 0.74, 0.9, [z0 + 6.4], 2.8, 2, 0.07, WIN_LIGHT),
        *tiered(
            2,
            *awning("v", 0.92, 0.1, 0.9, z0 + 4.6, z0 + 3.4, 0.05),
            *awning("u", 0.92, 0.72, 0.9, z0 + 4.6, z0 + 3.4, 0.05),
        ),
        box(0.08, 0.72, 0.92, 0.92, z0 + 11, 0.8, ROOF_CAP, ROOF_CAP_SIDE),
        box(0.76, 0.38, 0.92, 0.62, z0, 0.3, LAWN, LAWN_SIDE),
        *broadleaf(0.84, 0.46, 2.6, 7, 0.9),
        *broadleaf(0.84, 0.56, 2.6, 7, 0.9),
        *broadleaf(0.2, 0.66, 2.2, 6, 0.6),
        *broadleaf(0.5, 0.66, 2.2, 6, 0.6),
    ]
    return parts


def city_green() -> list[Prim]:
    """都市（案 3）: 屋上が緑の低い住宅棟 2 つと、その手前の高い白い塔 1 本。"""
    z0 = 0.6
    brick, side = "#c9a98c", "#9a8168"
    parts = block_ground()
    for u0, v0, u1, v1, h, nl, nr in (
        (0.08, 0.08, 0.92, 0.38, 12, 10, 5),
        (0.08, 0.5, 0.38, 0.92, 16, 4, 5),
    ):
        parts += [
            box(u0, v0, u1, v1, z0, h, brick, side),
            *facade(u0, v0, u1, v1, z0 + 2.2, z0 + h - 1.0, 4.2, 2.4, nl, nr, WIN, 0.04, 0.04),
            box(u0, v0, u1, v1, z0 + h, 0.5, LAWN, LAWN_SIDE),
        ]
    parts += banded(0.5, 0.5, 0.9, 0.9, 40, "#e6e0d2", WIN)
    return parts


def lobby(u0: float, v0: float, u1: float, v1: float, z: float, h: float = 3.2) -> Prim:
    """塔の足元の暗い石の台（1 階）。壁より少し出ている。"""
    return box(u0 - 0.012, v0 - 0.012, u1 + 0.012, v1 + 0.012, z, h, "#8b949b", "#a3abb1")


def tower(
    u0: float, v0: float, u1: float, v1: float, z: float, h: float, c: str, win: str
) -> list[Prim]:
    """ガラスの塔: 足元の台、窓の帯、屋根の縁（上は 2 段の頭へ続けて呼び出す）。"""
    return [
        lobby(u0, v0, u1, v1, z),
        box(u0, v0, u1, v1, z + 3.2, h - 3.2, c, "#7e8f9a"),
        *band_facade(u0, v0, u1, v1, z + 4.6, z + h - 1.0, 3.6, 2.2, win, 0.03),
        box(u0, v0, u1, v1, z + h, 0.9, ROOF_CAP, ROOF_CAP_SIDE),
    ]


def plaza_trees(z: float) -> list[Prim]:
    """足元の広場の並木（左右の縁と手前）。"""
    return [
        *[p for u, v in ((0.14, 0.94), (0.5, 0.94), (0.86, 0.94)) for p in broadleaf(u, v, 2.2, 6)],
        *[p for v in (0.5, 0.74) for p in broadleaf(0.94, v, 2.2, 6)],
    ]


def metropolis_bands() -> list[Prim]:
    """大都市（案 1）: 青いガラスの高い塔 2 本（段のある頭とアンテナ）と、色の違う低い棟 2 つ。
    塔の足元は暗い石の台、広場に並木。"""
    zb = 5.6
    parts = [*block_ground(), box(0.1, 0.1, 0.9, 0.9, 0.6, 5, CONCRETE, "#bdb8ac")]
    parts += [
        *banded(0.58, 0.15, 0.85, 0.4, 40, "#d9cfbf", WIN_LIGHT, zb),
        *banded(0.15, 0.58, 0.4, 0.85, 34, "#e3dccd", WIN_LIGHT, zb),
        *tower(0.15, 0.15, 0.42, 0.42, zb, 58, GLASS2, WIN_DARK),
        box(0.18, 0.18, 0.39, 0.39, zb + 58.9, 3.0, GLASS2, "#7e8f9a"),
        box(0.22, 0.22, 0.35, 0.35, zb + 61.9, 3.0, GLASS2, "#7e8f9a"),
        *tower(0.52, 0.52, 0.85, 0.85, zb, 66, GLASS, WIN_DARK),
        box(0.56, 0.56, 0.81, 0.81, zb + 66.9, 3.0, GLASS, "#7e8f9a"),
        box(0.62, 0.62, 0.75, 0.75, zb + 69.9, 4.0, METAL),
        *mast(0.685, 0.685, zb + 73.9, 10),
        *mast(0.285, 0.285, zb + 64.9, 8),
        *plaza_trees(zb),
    ]
    return parts


def metropolis_twin() -> list[Prim]:
    """大都市（案 3）: 背の違う青いガラスの塔 2 本が奥に並び、
    手前に低い棟 2 つと並木。塔の頭は 2 段に細くなる。"""
    zb = 5.6
    parts = [*block_ground(), box(0.08, 0.08, 0.92, 0.92, 0.6, 5, "#d8d4c8", "#b4afa2")]
    for u0, u1, h, c in ((0.1, 0.42, 64, GLASS2), (0.56, 0.9, 50, GLASS)):
        v0, v1 = 0.1, 0.4
        parts += [
            *tower(u0, v0, u1, v1, zb, h, c, WIN_DARK),
            box(u0 + 0.04, v0 + 0.04, u1 - 0.04, v1 - 0.04, zb + h + 0.9, 3.0, c, "#7e8f9a"),
            box(u0 + 0.09, v0 + 0.09, u1 - 0.09, v1 - 0.09, zb + h + 3.9, 3.0, c, "#7e8f9a"),
        ]
    parts += [
        *mast(0.26, 0.25, zb + 71, 10),
        box(0.1, 0.56, 0.4, 0.88, zb, 25, "#d9cfbf", SIDE_GRAY),
        *facade(0.1, 0.56, 0.4, 0.88, zb + 2.5, zb + 24, 4.2, 2.6, 4, 5, WIN, 0.04, 0.04),
        box(0.56, 0.56, 0.88, 0.88, zb, 17, "#e3dccd", SIDE_GRAY),
        *facade(0.56, 0.56, 0.88, 0.88, zb + 2.5, zb + 16, 4.2, 2.6, 5, 5, WIN, 0.04, 0.04),
        *broadleaf(0.46, 0.68, 2.4, 6, zb),
        *broadleaf(0.46, 0.84, 2.4, 6, zb),
    ]
    return parts


def metropolis_tiers() -> list[Prim]:
    """大都市（案 2）: 段を重ねて細くなる石の高層。縦に並ぶ窓の列とアンテナ。"""
    stone, side = "#d6cdbb", "#9d9585"
    parts = block_ground()
    for u0, v0, u1, v1, za, h in (
        (0.12, 0.12, 0.88, 0.88, 0.0, 18),
        (0.2, 0.2, 0.8, 0.8, 18, 22),
        (0.28, 0.28, 0.72, 0.72, 40, 22),
        (0.36, 0.36, 0.64, 0.64, 62, 16),
    ):
        z = 0.6 + za
        parts += [
            *capped(u0, v0, u1, v1, z, h, stone, side),
            *facade(u0, v0, u1, v1, z + 2.2, z + h - 1.2, 4.0, 2.6, 8, 8, WIN, 0.03, 0.04),
        ]
    parts += [box(0.44, 0.44, 0.56, 0.56, 79.6, 8, stone, side), *mast(0.5, 0.5, 87.6, 12)]
    return parts


def dense_tower(
    u0: float, v0: float, u1: float, v1: float, z: float, h: float, c: str
) -> list[Prim]:
    """大都市と同じ窓帯と、二段に細くなる屋上を持つ塔。"""
    return [
        *tower(u0, v0, u1, v1, z, h, c, WIN_DARK),
        box(u0 + 0.03, v0 + 0.03, u1 - 0.03, v1 - 0.03, z + h + 0.9, 3, c, "#7e8f9a"),
        box(u0 + 0.07, v0 + 0.07, u1 - 0.07, v1 - 0.07, z + h + 3.9, 3, c, "#7e8f9a"),
    ]


def curtain(
    u0: float,
    v0: float,
    u1: float,
    v1: float,
    z: float,
    h: float,
    steps: int = 1,
    c: str = "#cfdcdc",
) -> list[Prim]:
    """ガラスの格子の棟: 浅い緑みの銀色の壁に、細かい格子の窓。屋上は steps 段だけ細くなる。"""
    parts = [
        lobby(u0, v0, u1, v1, z, 2.6),
        box(u0, v0, u1, v1, z + 2.6, h - 2.6, c, "#98a9aa"),
        *facade(u0, v0, u1, v1, z + 3.6, z + h - 0.6, 3.2, 2.2, 5, 5, "#4f7478", 0.03, 0.03),
        box(u0, v0, u1, v1, z + h, 0.9, ROOF_CAP, ROOF_CAP_SIDE),
    ]
    inset = (0.05, 0.04, 0.03)[steps - 1]  # 段が多いほど細かく（頂きの幅が 0 にならない）
    for i in range(steps):
        m = inset * (i + 1)
        parts.append(box(u0 + m, v0 + m, u1 - m, v1 - m, z + h + 0.9 + 3 * i, 3, c, "#98a9aa"))
    return parts


def glass_block() -> list[Prim]:
    """高層・超高層の足元（広場の台と舗装）。ほかの形より先に描く。"""
    return [*block_ground(), box(0.08, 0.08, 0.92, 0.92, 0.6, 5, "#d8d4c8", "#b4afa2")]


def high_rise() -> list[Prim]:
    """高層都市: 奥に青いガラスの塔 3 本（アンテナ 1 本）、手前に銀緑のガラスの格子の棟 3 本。"""
    zb = 5.6
    parts = glass_block()
    for u0, h, c in ((0.1, 78, GLASS2), (0.38, 96, GLASS), (0.66, 70, GLASS2)):
        parts += dense_tower(u0, 0.1, u0 + 0.24, 0.4, zb, h, c)
    parts += mast(0.5, 0.25, zb + 102.9, 10)
    for u0, h in ((0.1, 42), (0.38, 34), (0.66, 46)):
        parts += curtain(u0, 0.53, u0 + 0.24, 0.89, zb, h)
    return parts


def skyscraper() -> list[Prim]:
    """超高層都市: 高層都市と同じ形のまま、真ん中の銀緑のガラスの塔（頭は 3 段）を高くそびえさせ、
    両脇は青い塔、手前は頭が 2 段の棟にする。"""
    zb = 5.6
    parts = glass_block()
    parts += dense_tower(0.1, 0.1, 0.34, 0.4, zb, 114, GLASS2)
    parts += dense_tower(0.66, 0.1, 0.9, 0.4, zb, 104, GLASS2)
    parts += curtain(0.38, 0.1, 0.62, 0.4, zb, 140, steps=3)
    parts += mast(0.5, 0.25, zb + 149.9, 10)
    for u0, h in ((0.1, 60), (0.38, 48), (0.66, 68)):
        parts += curtain(u0, 0.53, u0 + 0.24, 0.89, zb, h, steps=2)
    return parts


# 農場は段階（FM-50）と作物ごとに絵を分ける。名前のままは穀物の手作業、@g1 は機械化、@g2 は近代化、
# +cotton・+luxury_crop は綿・嗜好品の畑（theme.yaml の sprite_looks）
for _crop in FARM_CROPS:
    for _grade in range(3):
        _look = "" if _crop == "grain" else f"+{_crop}"
        _suffix = f"@g{_grade}" if _grade else ""
        SHAPES[f"facility/farm{_look}{_suffix}"] = farm(_grade, _crop)

# 鉱山は掘る物ごとに鉱石の山の色を変える（名前のままは石炭。theme.yaml の sprite_looks）
MINE_ORES = {
    "iron_ore": "#7a4434",
    "bauxite": "#c27848",
    "copper_ore": "#5f8a72",
    "uranium_ore": "#8f8b7c",
}
SHAPES["housing/high_rise"] = high_rise()
SHAPES["housing/skyscraper"] = skyscraper()
SHAPES["housing/city"] = city_slabs()
SHAPES["housing/metropolis"] = metropolis_twin()
# 別の案（案 1: 窓の帯、など）はゲームで使わない。--spare で別のフォルダに書き出せる
ALTERNATES.update(
    {
        "housing/city_bands": city_bands(),
        "housing/city_green": city_green(),
        "housing/metropolis_bands": metropolis_bands(),
        "housing/metropolis_tiers": metropolis_tiers(),
    }
)


# ---- 建て増しの規模の絵（FM-47）----
# 工場は規模（1〜10）を 4 段に分けて描く: 段 1 は名前のままの絵、@s2 は規模 2〜4、
# @s3 は 5〜7、@s4 は 8〜10（区切りは theme.yaml の size_tiers）。マスの広さは変わらないので、
# 段が上がるほど空き地を建物で埋め、炉・塔・煙突の数を増やし、背を高くする。
BM_WALL, BM_ROOF = "#d8c7a8", "#c49a6c"
FOOD_ROOF = "#e08e5a"
CG_ROOF, CG_WALL = "#b57fb3", "#e6dde6"
TP_WALL, TP_ROOF = "#7a8088", "#7d838b"


REF_GREEN = "#8c8f6a"
AL_WALL, AL_TOP = "#cfd5da", "#e4e8eb"
TEX_WALL = "#d8aab5"
AUTO_ROOF = "#4a6fa5"


def pad():
    return box(0.04, 0.04, 0.96, 0.96, 0, 1, CONCRETE, PAVEMENT)


def ftank(u, v, r=0.12, h=11):
    return cylinder(u, v, r, 1, h, c=WHITE, cap_c="#cfcac0")


def flare(u, v, h=48):
    return [
        cylinder(u, v, 0.018, 1, h, c=METAL),
        cylinder(u, v, 0.022, h + 1, 4, c=RED),
        flame(u, v, h + 5, 9),
    ]


def potline(v, h, u0=0.06, u1=0.94, w=0.18):
    return [
        box(u0, v, u1, v + w, 1, h, AL_WALL, ROOF_STEEL),
        box(u0, v + w / 3, u1, v + 2 * w / 3, 1 + h, 4, AL_TOP, "#8f9aa4"),
    ]


def aluminium_smelter(t):
    """アルミ精錬所の建て増し。規模が上がっても建屋とサイロの背は変えず、電解炉の建屋と
    サイロの数を増やす。"""

    def silo(u, v, h):
        return cylinder(u, v, 0.075, 1, h, c="#e2e5e8")

    if t == 2:
        return [
            pad(),
            *potline(0.06, 14),
            *potline(0.28, 14),
            *potline(0.5, 14, 0.06, 0.6),
            *[silo(u, 0.82, 28) for u in (0.16, 0.34)],
            *[box(u, 0.74, u + 0.08, 0.82, 1, 6, DARK) for u in (0.68, 0.82)],
        ]
    if t == 3:
        return [
            pad(),
            *potline(0.06, 14),
            *potline(0.26, 14),
            *potline(0.46, 14),
            *[silo(u, 0.8, 28) for u in (0.12, 0.28, 0.44)],
            *[box(u, 0.72, u + 0.08, 0.8, 1, 6, DARK) for u in (0.66, 0.8)],
            *[box(u, 0.86, u + 0.02, 0.88, 1, 22, METAL) for u in (0.62, 0.9)],
            box(0.62, 0.86, 0.92, 0.88, 21, 2, METAL),
        ]
    return [
        pad(),
        *[p for v in (0.05, 0.23, 0.41, 0.59) for p in potline(v, 14, w=0.16)],
        *[silo(u, 0.86, 28) for u in (0.12, 0.28, 0.44)],
        *[box(u, 0.8, u + 0.08, 0.88, 1, 6, DARK) for u in (0.64, 0.78)],
    ]


def mpad(c=CONCRETE, top=PAVEMENT):
    return tiered(0, box(0.04, 0.04, 0.96, 0.96, 0, 0.5, c, top))


def arms_plant(t):
    """兵器工場の建て増し。規模が上がっても組み立て棟と煙突の背は変えず、棟と弾薬庫を増やす。"""

    def hall(u0, v0, u1, v1, h):
        n = max(2, round((u1 - u0) / 0.17))
        w = (u1 - u0) / n
        return [
            box(u0, v0, u1, v1, 0.5, h, MILITARY, MILITARY_DARK),
            *[
                box(
                    u0 + 0.05 + i * w,
                    v0 + 0.08,
                    u0 + 0.05 + i * w + 0.08,
                    v1 - 0.08,
                    0.5 + h,
                    1.8,
                    METAL,
                )
                for i in range(n)
            ],
            *pane_row("v", v1, u0 + 0.06, u1 - 0.06, [0.5], h * 0.7, 2, 0.17, COAL),
        ]

    crates = [
        box(0.62, 0.86, 0.74, 0.94, 0.5, 1.8, WOOD),
        box(0.64, 0.88, 0.72, 0.92, 2.3, 1.8, WOOD),
    ]
    if t == 2:
        return [
            *mpad(),
            *hall(0.06, 0.06, 0.8, 0.42, 9),
            cylinder(0.88, 0.16, 0.045, 0.5, 18, c=IRON, cap_c=COAL),
            *earth_bunker(0.06, 0.5, 0.52, 0.66),
            *earth_bunker(0.06, 0.72, 0.52, 0.88),
            box(0.6, 0.5, 0.92, 0.78, 0.5, 7, MILITARY, MILITARY_DARK),
            *crates,
        ]
    if t == 3:
        return [
            *mpad(),
            *hall(0.06, 0.06, 0.94, 0.38, 9),
            *[cylinder(u, 0.46, 0.045, 0.5, 18, c=IRON, cap_c=COAL) for u in (0.86,)],
            box(0.56, 0.44, 0.78, 0.74, 0.5, 7, MILITARY, MILITARY_DARK),
            *earth_bunker(0.06, 0.44, 0.48, 0.58),
            *earth_bunker(0.06, 0.62, 0.48, 0.76),
            *earth_bunker(0.06, 0.8, 0.48, 0.94),
            *crates,
        ]
    return [
        *mpad(),
        *hall(0.12, 0.04, 0.96, 0.34, 9),
        *hall(0.5, 0.4, 0.96, 0.7, 9),
        cylinder(0.06, 0.1, 0.035, 0.5, 18, c=IRON, cap_c=COAL),
        *earth_bunker(0.04, 0.4, 0.44, 0.53),
        *earth_bunker(0.04, 0.57, 0.44, 0.7),
        *earth_bunker(0.04, 0.74, 0.44, 0.87),
        box(0.52, 0.78, 0.64, 0.9, 0.5, 1.8, WOOD),
        box(0.66, 0.78, 0.78, 0.9, 0.5, 1.8, WOOD),
    ]


def electronics_plant(t):
    """電子部品工場の建て増し。規模が上がっても棟の背は変えず（白い棟 13、清浄室 20）、
    清浄室とタンクを増やして敷地を埋める。"""

    def wing(u0, v0, u1, v1, h):
        return [
            box(u0, v0, u1, v1, 0.5, h, WHITE, PAVEMENT),
            *pane_row(
                "u",
                u1,
                v0 + 0.04,
                v1 - 0.04,
                [h * 0.2, h * 0.6],
                4,
                max(2, round((v1 - v0) / 0.1)),
                0.07,
                "#7fb3d1",
            ),
            *pane_row(
                "v",
                v1,
                u0 + 0.04,
                u1 - 0.04,
                [h * 0.2, h * 0.6],
                4,
                max(2, round((u1 - u0) / 0.1)),
                0.075,
                "#7fb3d1",
            ),
        ]

    def clean(u0, v0, u1, v1, h):
        return [
            box(u0, v0, u1, v1, 0.5, h, "#a9cde0", WHITE),
            *pane_row("v", v1, u0 + 0.04, u1 - 0.04, [3, h * 0.5], 5.4, 3, 0.06, WHITE),
            *pane_row("u", u1, v0 + 0.04, v1 - 0.04, [3, h * 0.5], 5.4, 3, 0.06, WHITE),
        ]

    if t == 2:
        return [
            *mpad(),
            *wing(0.06, 0.06, 0.94, 0.5, 13),
            *clean(0.06, 0.56, 0.44, 0.94, 20),
            cylinder(0.66, 0.76, 0.07, 0.5, 11, c=METAL, cap_c=PAVEMENT),
            cylinder(0.84, 0.66, 0.05, 0.5, 8, c=METAL, cap_c=PAVEMENT),
            *car(0.56, 0.86, "#4f8fb8"),
        ]
    if t == 3:
        return [
            *mpad(),
            *wing(0.06, 0.06, 0.94, 0.46, 13),
            *clean(0.06, 0.52, 0.42, 0.94, 20),
            *clean(0.48, 0.52, 0.76, 0.8, 14),
            cylinder(0.86, 0.66, 0.06, 0.5, 11, c=METAL, cap_c=PAVEMENT),
            cylinder(0.86, 0.86, 0.06, 0.5, 11, c=METAL, cap_c=PAVEMENT),
        ]
    return [
        *mpad(),
        *wing(0.04, 0.04, 0.96, 0.4, 13),
        *clean(0.04, 0.46, 0.4, 0.96, 20),
        *clean(0.46, 0.46, 0.78, 0.78, 14),
        *[
            cylinder(u, v, 0.055, 0.5, 11, c=METAL, cap_c=PAVEMENT)
            for u, v in ((0.88, 0.56), (0.88, 0.74), (0.88, 0.9), (0.62, 0.9))
        ],
    ]


def air_defense_tiers(t):
    """防空陣地の建て増し（FM-47）。名前のままの絵の姿（土の台に、斜めの筒が並んだ
    発射機 2 基と、白い丸屋根の管制小屋、2 辺の土嚢の列）を保ちながら、段が上がるほど
    発射機と対空砲が増え、管制小屋が大きくなってレーダー連動のアンテナが育ち、
    格が上がって見えるようにする。大きな皿は持たせない（皿が主役のレーダーの絵とは
    輪郭で見分けられるように）。
    段 2 は発射機が 3 基になり、主の発射機の筒が 5 本に増え、管制小屋に
    アンテナのマストが立つ。
    段 3 は対空砲が 1 門増え、発射機の筒も増え、マストの上に小さい横棒の
    アンテナが付く。
    段 4 は対空砲が 2 門になり、管制小屋が一番大きく、マストも一番高く、
    弾薬の箱も並ぶ。"""

    def bags():
        # 基本絵と同じ土嚢の列（2 辺）
        return [
            *[
                box(0.06 + i * 0.075, 0.06, 0.12 + i * 0.075, 0.1, 0.5, 2, SOIL, STONE)
                for i in range(11)
            ],
            *[
                box(0.06, 0.06 + i * 0.075, 0.1, 0.12 + i * 0.075, 0.5, 2, SOIL, STONE)
                for i in range(11)
            ],
        ]

    def hut(u0, v0, u1, v1, h, dome_r, mast_top=0, bar_half=0.0):
        # 管制小屋: 軍事色の箱＋白い丸屋根。段が上がると屋根の端にマストが立ち、
        # 横棒のアンテナと先の赤（小さく 1 か所）が付く
        cu, cv = (u0 + u1) / 2, (v0 + v1) / 2
        parts = [
            box(u0, v0, u1, v1, 0.5, h, MILITARY, MILITARY_DARK),
            dome(cu, cv, dome_r, 0.5 + h, 5.5, WHITE),
        ]
        if mast_top:
            mu, mv = cu + 0.055, cv + 0.055
            parts.append(strut((mu, mv, 0.5 + h), (mu, mv, mast_top), 1.1, IRON))
            if bar_half:
                parts.append(
                    box(
                        mu - bar_half,
                        mv - 0.016,
                        mu + bar_half,
                        mv + 0.016,
                        mast_top - 1.2,
                        1.2,
                        METAL,
                    )
                )
            parts.append(cylinder(mu, mv, 0.011, mast_top, 1.3, c=RED))
        return parts

    def aa_gun(uc, vc, barrels=2):
        # 対空砲: 丸い台座＋防盾に、斜め上を向いた太い砲身（発射機の細い筒とは
        # 太さと台座の形で見分ける）
        parts = [
            cylinder(uc, vc, 0.088, 0.5, 2.0, c=IRON, cap_c=METAL),
            box(uc - 0.075, vc - 0.03, uc + 0.075, vc + 0.09, 2.5, 2.4, MILITARY, MILITARY_DARK),
        ]
        for i in range(barrels):
            vv = vc - 0.015 + i * 0.055
            parts.append(
                tiered(2, strut((uc + 0.03, vv, 4.6), (uc - 0.14, vv, 15), 2.8, MILITARY_DARK))[0]
            )
        return parts

    def ground():
        # 基本絵と同じ土の台
        return tiered(0, box(0.06, 0.06, 0.94, 0.94, 0, 0.5, SOIL, SOIL))

    if t == 2:
        return [
            *ground(),
            *launcher(0.14, 0.14, tubes=5),
            *launcher(0.5, 0.52),
            *launcher(0.14, 0.52),
            *hut(0.58, 0.14, 0.72, 0.28, 5, 0.07, mast_top=14),
            *bags(),
        ]
    if t == 3:
        return [
            *ground(),
            *launcher(0.14, 0.14, tubes=5),
            *launcher(0.5, 0.52, tubes=5),
            *launcher(0.14, 0.52),
            *aa_gun(0.85, 0.42),
            *hut(0.56, 0.12, 0.74, 0.30, 6, 0.08, mast_top=17, bar_half=0.07),
            *bags(),
        ]
    # 段 4: 発射機 3 基（筒は全部 5 本）、対空砲 2 門、管制小屋とマストは一番大きく
    return [
        *ground(),
        *launcher(0.14, 0.14, tubes=5),
        *launcher(0.5, 0.52, tubes=5),
        *launcher(0.14, 0.52, tubes=5),
        *aa_gun(0.85, 0.42),
        *aa_gun(0.30, 0.86),
        *hut(0.54, 0.10, 0.78, 0.34, 7, 0.09, mast_top=20, bar_half=0.09),
        # 弾薬の箱（発射機と管制小屋の間の低い木箱）
        box(0.44, 0.18, 0.52, 0.26, 0.5, 2.2, WOOD),
        box(0.44, 0.30, 0.52, 0.38, 0.5, 1.6, WOOD),
        *bags(),
    ]


# --- 土木業者・工事中・区域の指定（W-270・FM-47・フェーズ2）----------------------------------

YARD = "#cfc6b0"  # 資材置き場の砂利敷き
YARD_SIDE = "#b5ab93"
MACHINE_YELLOW = "#e0a92a"  # 建設機械の黄色（派手な色はこの 1 か所）
DIRT = "#a8865a"  # 掘り返した土
DIRT_TOP = "#b8966a"
HOARDING = "#e8e6df"  # 仮囲いの白い板
SITE_HUT = "#6f8fb0"  # 現場事務所（プレハブ）の壁
FENCE_GRAY = "#c4c6c2"  # 区域の柵
# 区域の看板の色（theme.yaml の industrial・office・commercial の色相を、くすませて落ち着かせた色）
ZONE_SIGNS = {
    "industrial": "#b88a56",
    "office": "#6f82a3",
    "commercial": "#a87a8e",
}


def excavator(u: float, v: float, z0: float = 0.8) -> list[Prim]:
    """油圧ショベル: v の向きに長い履帯、旋回する車体と運転席、手前の左（v の向き）へ伸びて
    下がる腕とバケット。(u, v) は足元の奥の角。"""
    return [
        box(u, v, u + 0.025, v + 0.15, z0, 1.6, TIRE),
        box(u + 0.065, v, u + 0.09, v + 0.15, z0, 1.6, TIRE),
        box(u + 0.025, v + 0.01, u + 0.065, v + 0.14, z0, 1.0, IRON),
        box(u + 0.005, v + 0.015, u + 0.085, v + 0.125, z0 + 1.6, 3.0, MACHINE_YELLOW),
        box(u + 0.045, v + 0.075, u + 0.085, v + 0.125, z0 + 4.6, 3.6, MACHINE_YELLOW),
        *pane_row("v", v + 0.125, u + 0.05, u + 0.08, [z0 + 5.4], 2.4, 1, 0.026, GLASS2),
        *pane_row("u", u + 0.085, v + 0.08, v + 0.12, [z0 + 5.4], 2.4, 1, 0.034, GLASS2),
        *tiered(
            2,
            strut(
                (u + 0.025, v + 0.12, z0 + 4.4), (u + 0.025, v + 0.24, z0 + 12), 1.6, MACHINE_YELLOW
            ),
            strut(
                (u + 0.025, v + 0.24, z0 + 12), (u + 0.025, v + 0.29, z0 + 4), 1.3, MACHINE_YELLOW
            ),
        ),
        box(u + 0.005, v + 0.27, u + 0.045, v + 0.31, z0 + 1.2, 2.8, IRON),
    ]


def dump_truck(u: float, v: float, z0: float = 0.8) -> list[Prim]:
    """ダンプカー: 黒い車台、灰色の荷台（土を積む）、u の向きの先に白い運転台。"""
    return [
        box(u, v, u + 0.24, v + 0.09, z0, 1.4, TIRE),
        box(u, v, u + 0.16, v + 0.09, z0 + 1.4, 3.6, "#8c877e"),
        box(u + 0.01, v + 0.01, u + 0.15, v + 0.08, z0 + 5.0, 0.6, DIRT, DIRT_TOP),
        box(u + 0.17, v + 0.005, u + 0.24, v + 0.085, z0 + 1.4, 4.6, WHITE),
        *pane_row("u", u + 0.24, v + 0.015, v + 0.075, [z0 + 3.6], 1.8, 1, 0.05, GLASS2),
    ]


def contractor() -> list[Prim]:
    """土木業者の事業所: 砂利敷きの置き場に 2 階建ての事務所と車庫、黄色い油圧ショベル、
    ダンプカー、砂利の山、積んだ鋼材とコンクリートのブロック。"""
    return [
        *tiered(0, box(0.05, 0.05, 0.95, 0.95, 0, 0.8, YARD_SIDE, YARD)),
        # 事務所（奥の左）: 2 階建ての平屋根、窓の列
        box(0.08, 0.08, 0.4, 0.3, 0.8, 13, WALL),
        box(0.08, 0.08, 0.4, 0.3, 13.8, 0.8, ROOF_CAP_SIDE, ROOF_CAP),
        *pane_row("v", 0.3, 0.1, 0.38, [3.2, 8.6], 3.0, 4, 0.05, WIN),
        *pane_row("u", 0.4, 0.1, 0.28, [3.2, 8.6], 3.0, 2, 0.05, WIN),
        # 車庫（奥の右）: 鉄板の切妻屋根と大きな戸口
        box(0.5, 0.08, 0.92, 0.36, 0.8, 10, METAL),
        gable(0.5, 0.08, 0.92, 0.36, 10.8, 4, "u", ROOF_STEEL, METAL),
        *pane_row("v", 0.36, 0.54, 0.88, [0.8], 7.5, 2, 0.13, DARK),
        # 置き場: 砂利の山、鋼材、ブロック、ショベル、ダンプカー
        cone(0.24, 0.82, 0.1, 7, z0=0.8, c="#b9b1a0"),
        *[
            box(0.62 + 0.012 * k, 0.46, 0.9 - 0.012 * k, 0.56, 0.8 + 1.3 * k, 1.3, RUST)
            for k in range(3)
        ],
        *[box(0.1, v, 0.18, v + 0.07, 0.8, 3.2, CONCRETE) for v in (0.42, 0.52)],
        box(0.1, 0.44, 0.18, 0.51, 4.0, 3.2, CONCRETE),
        *excavator(0.4, 0.42),
        *dump_truck(0.62, 0.72),
    ]


SERVICE_TEAL = "#3f8f88"  # サービス事業所の看板の帯と、作業車の線（派手な色はこの 1 か所）


def service_van(u: float, v: float, z0: float = 0.8) -> list[Prim]:
    """サービス事業所の作業車: 手前の左を向いた白い箱形の車体、横に会社の色の線、屋根にはしご。"""
    u1, v1 = u + 0.1, v + 0.24
    return [
        box(u, v + 0.01, u1, v1 - 0.01, z0, 1.2, TIRE),
        box(u, v, u1, v1, z0 + 1.2, 5.0, WHITE),
        *pane_row("u", u1, v, v1, [z0 + 2.2], 1.1, 1, 0.24, SERVICE_TEAL),
        *pane_row("u", u1, v + 0.15, v1 - 0.01, [z0 + 3.8], 1.7, 1, 0.07, WIN_DARK),
        *pane_row("v", v1, u, u1, [z0 + 3.5], 2.0, 1, 0.08, WIN_DARK),
        *[
            box(a, v + 0.02, a + 0.012, v1 - 0.06, z0 + 6.2, 0.7, METAL)
            for a in (u + 0.02, u + 0.068)
        ],
    ]


def service_office() -> list[Prim]:
    """サービス事業所（企業向けサービス。設計書 17）: 1 階が車庫と部品置き場、上 2 階が事務所の
    横に長い建物。1 階の上に会社の色の看板の帯、左の端に歯車の印の階段室、前の庭に作業車と、
    直す機械（台に載せた電動機）。"""
    wall = "#efebe2"
    return [
        *tiered(0, box(0.05, 0.05, 0.95, 0.95, 0, 0.8, CONCRETE, PAVEMENT)),
        *tiered(0, patch([(0.3, 0.56), (0.93, 0.56), (0.93, 0.93), (0.3, 0.93)], ROAD, 0.8)),
        # 階段室（左の端。1 段高い）: 入口、縦長の窓、歯車の印
        box(0.08, 0.12, 0.232, 0.54, 0.8, 26, wall),
        box(0.076, 0.116, 0.236, 0.544, 26.8, 0.9, ROOF_CAP_SIDE, ROOF_CAP),
        *pane_row("v", 0.54, 0.08, 0.232, [0.8], 5.4, 1, 0.08, WIN_DARK),
        *pane_row("v", 0.54, 0.08, 0.232, [8.4], 8.6, 1, 0.045, WIN),
        cog("v", 0.54, 0.156, 21.6, 2.1, SERVICE_TEAL),
        # 1 階（車庫のシャッター。真ん中は開いている）、看板の帯、2 階と 3 階（事務所の窓）、屋根
        box(0.24, 0.12, 0.92, 0.5, 0.8, 7.6, CONCRETE),
        *pane_row("v", 0.5, 0.27, 0.48, [0.8], 6.0, 1, 0.17, WHITE),
        *pane_row("v", 0.5, 0.48, 0.69, [0.8], 6.0, 1, 0.17, DARK),
        *pane_row("v", 0.5, 0.69, 0.9, [0.8], 6.0, 1, 0.17, WHITE),
        *pane_row("u", 0.92, 0.14, 0.48, [3.4], 3.0, 3, 0.08, WIN),
        box(0.24, 0.12, 0.92, 0.5, 8.4, 1.8, SERVICE_TEAL),
        box(0.24, 0.12, 0.92, 0.5, 10.2, 11.4, wall),
        *pane_row("v", 0.5, 0.26, 0.9, [11.4, 16.6], 3.2, 5, 0.09, WIN),
        *pane_row("u", 0.92, 0.14, 0.48, [11.4, 16.6], 3.2, 3, 0.08, WIN),
        box(0.236, 0.116, 0.924, 0.504, 21.6, 0.9, ROOF_CAP_SIDE, ROOF_CAP),
        # 屋上の空調の箱（窓と描く順が循環しないよう、後の段に描く。手前に高い物はない）
        *tiered(2, box(0.64, 0.2, 0.8, 0.32, 22.5, 2.6, METAL)),
        # 前の庭: 作業車 2 台、台に載せた電動機、木
        *service_van(0.38, 0.64),
        *service_van(0.56, 0.64),
        box(0.75, 0.66, 0.89, 0.8, 0.8, 0.9, WOOD),
        cylinder(0.82, 0.73, 0.056, 1.7, 3.6, c=ROOF_STEEL),
        cylinder(0.82, 0.73, 0.036, 5.3, 0.9, c=ROOF_STEEL),
        cylinder(0.82, 0.73, 0.014, 6.2, 1.4, c=METAL),
        *broadleaf(0.15, 0.78, 3.4, 10, 0.8),
    ]


def construction_site() -> list[Prim]:
    """工事中（どの施設にも共通）: 掘り返した土の上に、柱と床だけの建てかけの骨組み、
    黄色いタワークレーン、プレハブの現場事務所、積んだ資材、手前の低い仮囲い。"""
    prims = [*tiered(0, box(0.05, 0.05, 0.95, 0.95, 0, 0.6, DIRT, DIRT_TOP))]
    # 建てかけの骨組み: 1 階の床、柱、2 階の床、2 階の柱（一部だけ）
    u0, v0, u1, v1 = 0.14, 0.14, 0.62, 0.58
    prims.append(box(u0, v0, u1, v1, 0.6, 1.2, CONCRETE, PAVEMENT))
    cols = [
        (u, v)
        for u in (u0, (u0 + u1) / 2 - 0.02, u1 - 0.04)
        for v in (v0, (v0 + v1) / 2 - 0.02, v1 - 0.04)
    ]
    prims += [box(u, v, u + 0.04, v + 0.04, 1.8, 9, CONCRETE) for u, v in cols]
    # 上の階は下の階の柱と前後が循環するので、階ごとに描く段を分ける（下の階から順に描く）
    prims += tiered(2, box(u0, v0, u1, v1, 10.8, 1.2, CONCRETE, PAVEMENT))
    prims += tiered(
        2, *[box(u, v, u + 0.04, v + 0.04, 12, 9, CONCRETE) for u, v in cols if u < u1 - 0.05]
    )
    prims += tiered(3, box(u0, v0, (u0 + u1) / 2 + 0.02, v1, 21, 1.2, CONCRETE, PAVEMENT))
    # タワークレーン（奥の右）: 細い柱、運転室、骨組みの上を渡る腕と、反対側の重り
    cu, cv = 0.8, 0.2
    prims += [
        box(cu - 0.025, cv - 0.025, cu + 0.025, cv + 0.025, 0.6, 42, MACHINE_YELLOW),
        # 運転室と重り → 腕 → 柱の先 → 控えの順に描く（骨組みより上の段）
        *tiered(
            4,
            box(cu - 0.03, cv - 0.03, cu + 0.03, cv + 0.03, 42.6, 3, MACHINE_YELLOW, WHITE),
            box(cu + 0.04, cv - 0.03, cu + 0.1, cv + 0.03, 41.6, 4, CONCRETE),
        ),
        *tiered(5, box(0.18, cv - 0.015, cu + 0.1, cv + 0.015, 45.6, 2, MACHINE_YELLOW)),
        *tiered(6, box(cu - 0.008, cv - 0.008, cu + 0.008, cv + 0.008, 47.6, 4.4, MACHINE_YELLOW)),
        *tiered(
            7,
            strut((cu, cv, 52), (0.24, cv, 47.6), 0.7, MACHINE_YELLOW),
            strut((cu, cv, 52), (cu + 0.09, cv, 47.6), 0.7, MACHINE_YELLOW),
        ),
    ]
    # 現場事務所（手前の右）と、積んだ鉄筋・鋼材・木材（クレーンの柱と画面で重ならない位置）
    prims += [
        box(0.66, 0.64, 0.88, 0.8, 0.6, 5.5, SITE_HUT),
        box(0.66, 0.64, 0.88, 0.8, 6.1, 0.6, WHITE),
        *pane_row("v", 0.8, 0.68, 0.86, [2.4], 2.2, 2, 0.05, GLASS2),
        *pane_row("u", 0.88, 0.66, 0.78, [2.4], 2.2, 1, 0.06, GLASS2),
        *[
            box(0.3 + 0.012 * k, 0.68, 0.56 - 0.012 * k, 0.76, 0.6 + 1.2 * k, 1.2, RUST)
            for k in range(2)
        ],
        box(0.72, 0.4, 0.88, 0.52, 0.6, 2.4, "#c49a6c", "#d8c7a8"),
    ]
    # 仮囲い: 奥の 2 辺は高く、手前の 2 辺は低く（中が見えるように）
    t = 0.012
    prims += [
        box(0.05, 0.05, 0.95, 0.05 + t, 0.6, 5, HOARDING),
        box(0.05, 0.05, 0.05 + t, 0.95, 0.6, 5, HOARDING),
        box(0.05, 0.95 - t, 0.95, 0.95, 0.6, 2.4, HOARDING),
        box(0.95 - t, 0.05, 0.95, 0.95 - t, 0.6, 2.4, HOARDING),
    ]
    return prims


def lot_fence(a: float, b: float, n: int = 2, h: float = 2.6) -> list[Prim]:
    """マス (a, a)〜(b, b) の縁を囲む簡単な柵: 角と辺の中ほどの細い杭と、上を通る細い横木 1 本。
    横木は杭と足元が重ならない長さに切って、描く順が循環しないようにする。"""
    t = 0.01
    step = (b - a) / n
    prims = []
    for i in range(n + 1):
        c = a + i * step
        for pu, pv in ((c, a), (c, b), (a, c), (b, c)):
            prims.append(box(pu - t / 2, pv - t / 2, pu + t / 2, pv + t / 2, 0, h, FENCE_GRAY))
    for i in range(n):
        c0, c1 = a + i * step + t / 2, a + (i + 1) * step - t / 2
        r = 0.002
        prims += [
            box(c0, a - r, c1, a + r, h - 0.9, 0.6, FENCE_GRAY),
            box(c0, b - r, c1, b + r, h - 0.9, 0.6, FENCE_GRAY),
            box(a - r, c0, a + r, c1, h - 0.9, 0.6, FENCE_GRAY),
            box(b - r, c0, b + r, c1, h - 0.9, 0.6, FENCE_GRAY),
        ]
    return prims


def site_hut(u0: float, v0: float, u1: float, v1: float, z0: float = 0.6) -> list[Prim]:
    """プレハブの現場事務所: 青い壁、白い屋根、壁に貼った窓。"""
    return [
        box(u0, v0, u1, v1, z0, 5.5, SITE_HUT),
        box(u0, v0, u1, v1, z0 + 5.5, 0.6, WHITE),
        *pane_row("v", v1, u0 + 0.02, u1 - 0.02, [z0 + 1.8], 2.2, 2, 0.05, GLASS2),
        *pane_row("u", u1, v0 + 0.02, v1 - 0.02, [z0 + 1.8], 2.2, 1, 0.06, GLASS2),
    ]


def construction_field() -> list[Prim]:
    """工事中（農場・牧場・林業場）: 耕し始めた畑の畝、木の骨組みだけの納屋、積んだ杭と板、
    土を運ぶダンプカー。ビルの骨組みやクレーンは描かない。"""
    furrow = "#8a6a42"
    prims = [*tiered(0, box(0.05, 0.05, 0.95, 0.95, 0, 0.5, DIRT, DIRT_TOP))]
    prims += tiered(
        0,
        *[
            patch([(0.08, v), (0.92, v), (0.92, v + 0.025), (0.08, v + 0.025)], furrow, 0.55)
            for v in (0.52, 0.6, 0.68, 0.76, 0.84)
        ],
    )
    # 木の骨組みの納屋（奥の右）: 柱と、上の縁の梁だけ
    u0, v0, u1, v1 = 0.5, 0.12, 0.86, 0.38
    t = 0.02
    prims += [
        box(u, v, u + t, v + t, 0.5, 9, WOOD)
        for u in (u0, (u0 + u1) / 2 - t / 2, u1 - t)
        for v in (v0, v1 - t)
    ]
    prims += [
        box(u0, v0, u1, v0 + t, 9.5, 1, WOOD),
        box(u0, v1 - t, u1, v1, 9.5, 1, WOOD),
        box(u0, v0 + t, u0 + t, v1 - t, 9.5, 1, WOOD),
        box(u1 - t, v0 + t, u1, v1 - t, 9.5, 1, WOOD),
    ]
    # 積んだ杭と板（奥の左）、トラクター（手前）
    prims += [
        *[box(0.12, 0.14 + 0.06 * k, 0.4, 0.18 + 0.06 * k, 0.5, 1.4, "#b08350") for k in range(3)],
        box(0.14, 0.32, 0.38, 0.4, 0.5, 2.2, "#c49a6c", "#d8c7a8"),
        *dump_truck(0.56, 0.6, 0.5),
    ]
    return prims


def construction_dig() -> list[Prim]:
    """工事中（鉱山・採石場・油井・水力発電所。山にも建つ）: 段々に切り崩した岩の斜面、
    油圧ショベル、ダンプカー、砂利の山、現場事務所。"""
    return [
        *tiered(0, box(0.05, 0.05, 0.95, 0.95, 0, 0.6, ROCK, "#ada290")),
        box(0.08, 0.08, 0.92, 0.26, 0.6, 16, ROCK, STONE),
        box(0.08, 0.26, 0.6, 0.4, 0.6, 8, ROCK, STONE),
        cone(0.22, 0.84, 0.1, 7, z0=0.6, c="#b3ab9d"),
        *excavator(0.18, 0.44, 0.6),
        *dump_truck(0.5, 0.56, 0.6),
        *site_hut(0.7, 0.3, 0.9, 0.46),
    ]


def construction_harbor() -> list[Prim]:
    """工事中（港・漁港・造船所・軍港）: 岸壁に沈めるコンクリートの函（ケーソン）と消波ブロック、
    積んだ鋼の杭、杭を打つクローラークレーン、現場事務所。"""
    return [
        *tiered(0, box(0.05, 0.05, 0.95, 0.95, 0, 0.6, CONCRETE, PAVEMENT)),
        box(0.1, 0.1, 0.34, 0.3, 0.6, 9, CONCRETE, "#d5d0c6"),
        box(0.1, 0.36, 0.34, 0.56, 0.6, 9, CONCRETE, "#d5d0c6"),
        *[
            box(u, v, u + 0.05, v + 0.05, 0.6, 2.4, "#bdb7ac")
            for u, v in ((0.12, 0.66), (0.2, 0.68), (0.14, 0.76), (0.24, 0.78), (0.18, 0.86))
        ],
        *[box(0.42, 0.7 + 0.04 * k, 0.7, 0.73 + 0.04 * k, 0.6, 1.6, RUST) for k in range(3)],
        # クローラークレーン（奥の右）: 履帯、黄色い車体、空へ伸びる腕
        box(0.56, 0.16, 0.76, 0.19, 0.6, 2, TIRE),
        box(0.56, 0.28, 0.76, 0.31, 0.6, 2, TIRE),
        box(0.58, 0.19, 0.74, 0.28, 0.6, 1.2, IRON),
        box(0.6, 0.19, 0.74, 0.28, 2.6, 4, MACHINE_YELLOW),
        *pane_row("u", 0.74, 0.2, 0.25, [3.6], 2.2, 1, 0.04, GLASS2),
        *tiered(2, strut((0.64, 0.235, 6.6), (0.4, 0.235, 34), 1.2, MACHINE_YELLOW)),
        *site_hut(0.42, 0.42, 0.62, 0.58),
    ]


def zone_lot(zone: str) -> list[Prim]:
    """区域の指定（まだ何も建っていないマス）: マスの縁の簡単な柵と、手前の看板 1 枚。
    区域の種類は看板の色だけで見分ける（文字は書かない）。"""
    sign = ZONE_SIGNS[zone]
    return [
        *lot_fence(0.06, 0.94),
        # 看板は画面で見てマスの真ん中に来るよう、少し手前に低く立て、手前の左を向ける
        box(0.59, 0.66, 0.605, 0.675, 0, 4.5, IRON),
        box(0.715, 0.66, 0.73, 0.675, 0, 4.5, IRON),
        box(0.545, 0.675, 0.775, 0.69, 3.5, 5, sign),
    ]


SHAPES.update(
    {
        "facility/contractor": contractor(),
        "facility/service_office": service_office(),
        "construction": construction_site(),
        "construction@field": construction_field(),
        "construction@dig": construction_dig(),
        "construction@harbor": construction_harbor(),
        **{f"overlay/zone_{z}": zone_lot(z) for z in ZONE_SIGNS},
    }
)


def radar_tiers(t):
    """レーダーの建て増し（FM-47）。名前のままの絵の姿（岩の台に交差した梁の塔と頂部の皿）を
    保ちながら、段が上がるほど皿が大きく数が増え、探知施設としての格が上がって見えるようにする。
    主役は皿と大型アンテナで、警察署の段 3・4 にある丸屋根（ドーム）とは輪郭で見分ける
    （掲示板 #5933 の合意）。
    段 2 は塔が高くなって皿が一回り大きくなり、むちアンテナが 2 本になる。
    段 3 は皿がさらに大きくなり、塔の脇に小さい皿と、岩の上にアンテナの副マストが増える。
    段 4 は足元を広げた一番高い塔に一番大きな皿が乗り、両脇に小さい皿が並び、
    副マストも高くなって横桟が増える。"""

    def tower(top, c0, levels):
        # 岩の台と土台、交差した梁の塔、頂部の台。top は頂部の台の下端、c0 は脚の下の角。
        # 交差した梁は高さの段ごとに描く段を分ける（梁どうし・脚・頂部の台と描く順が
        # 循環しないようにするため）。戻り値は (部品, 皿を描く段) 。
        c1 = 1 - c0

        def at(c, z):
            # 高さ z での脚の位置（脚は上へすぼまる）
            return c + (0.5 + (c - 0.5) * 0.42 - c) * (z - 5) / (top + 1 - 5)

        prims = [
            crag(0.16, 0.18, 0.84, 0.84, 6, ROCK),
            box(c0 - 0.02, c0 - 0.02, c1 + 0.02, c1 + 0.02, 3, 2, CONCRETE),
            *[
                strut(
                    (u, v, 5),
                    (0.5 + (u - 0.5) * 0.42, 0.5 + (v - 0.5) * 0.42, top + 1),
                    1.4,
                    IRON,
                )
                for u, v in ((c0, c0), (c1, c0), (c1, c1), (c0, c1))
            ],
            box(0.41, 0.41, 0.59, 0.59, top, 2, ROOF_STEEL),
        ]
        for i, z in enumerate(levels):
            lo, hi = at(c0, z + 5.5), at(c1, z + 5.5)
            prims += tiered(
                2 + i,
                *[
                    strut(a, b, 0.8, METAL)
                    for a, b in (
                        ((lo, hi, z), (hi - 0.05, hi - 0.05, z + 11)),
                        ((hi, hi, z), (lo + 0.05, hi - 0.05, z + 11)),
                        ((hi, lo, z), (hi - 0.05, hi - 0.05, z + 11)),
                        ((hi, hi, z), (hi - 0.05, lo + 0.05, z + 11)),
                    )
                ],
            )
        return prims, 2 + len(levels)

    if t == 2:
        prims, dt = tower(32, 0.34, [5, 19])
        return [
            *prims,
            # マストは皿と一緒に、梁よりあとの段に描く
            *tiered(
                dt,
                strut((0.5, 0.5, 34), (0.5, 0.5, 38), 2, IRON),
                radar_dish(0.5, 0.5, 40, 1.3),
            ),
            *tiered(
                dt + 1,
                strut((0.5, 0.5, 40), (0.38, 0.52, 44), 0.9, IRON),
                strut((0.5, 0.5, 40), (0.62, 0.48, 44), 0.9, IRON),
            ),
        ]
    if t == 3:
        prims, dt = tower(36, 0.34, [5, 21])
        return [
            *prims,
            # 岩の上のアンテナの副マスト（横桟 2 本）
            strut((0.78, 0.30, 2), (0.78, 0.30, 24), 1.6, IRON),
            box(0.71, 0.294, 0.85, 0.306, 17, 0.7, METAL),
            box(0.73, 0.294, 0.83, 0.306, 21, 0.7, METAL),
            cylinder(0.78, 0.30, 0.011, 24, 1.4, c=RED),
            # マストと小さい皿の腕は、皿と一緒に梁よりあとの段に描く
            *tiered(
                dt,
                strut((0.42, 0.54, 34), (0.24, 0.60, 35), 1.2, IRON),
                strut((0.5, 0.5, 38), (0.5, 0.5, 43), 2.2, IRON),
                radar_dish(0.20, 0.62, 36, 0.75),
                radar_dish(0.5, 0.5, 45, 1.55),
            ),
            *tiered(dt + 1, strut((0.5, 0.5, 45), (0.38, 0.52, 49), 0.9, IRON)),
        ]
    # 段 4: 足元を広げた一番高い塔に一番大きな皿、両脇に小さい皿
    prims, dt = tower(40, 0.30, [5, 17, 29])
    return [
        *prims,
        # 岩の上のアンテナの副マスト（段 3 より高く、横桟 3 本）
        strut((0.78, 0.30, 2), (0.78, 0.30, 29), 1.8, IRON),
        box(0.70, 0.294, 0.86, 0.306, 19, 0.7, METAL),
        box(0.72, 0.294, 0.84, 0.306, 23.5, 0.7, METAL),
        box(0.74, 0.294, 0.82, 0.306, 27.5, 0.7, METAL),
        cylinder(0.78, 0.30, 0.011, 29, 1.6, c=RED),
        # マストと小さい皿の腕は、皿と一緒に梁よりあとの段に描く
        *tiered(
            dt,
            strut((0.42, 0.55, 34), (0.27, 0.59, 34.5), 1.2, IRON),
            strut((0.55, 0.42, 34), (0.59, 0.27, 34.5), 1.2, IRON),
            strut((0.5, 0.5, 42), (0.5, 0.5, 48), 2.4, IRON),
            radar_dish(0.24, 0.61, 35, 0.7),
            radar_dish(0.61, 0.24, 35, 0.7),
            radar_dish(0.5, 0.5, 50, 1.8),
        ),
        *tiered(
            dt + 1,
            strut((0.5, 0.5, 50), (0.36, 0.54, 54), 0.9, IRON),
            strut((0.5, 0.5, 50), (0.64, 0.46, 54), 0.9, IRON),
            cylinder(0.36, 0.54, 0.011, 54, 1.4, c=RED),
            cylinder(0.64, 0.46, 0.011, 54, 1.4, c=RED),
        ),
    ]


def barracks(t):
    """兵舎の建て増し（FM-47）。名前のままの絵の姿（軍色の長い兵舎と手前の練兵場）を保ち、
    規模が上がっても兵舎の背は変えない（2 階建てのまま）。
    段 2 は棟の間に見張り塔が立つ。段 3 は兵舎が 3 棟になり、見張り塔にガラスの見張り室が付く。
    段 4 は見張り塔の屋上にアンテナが立ち、練兵場の両脇に衛兵所が付く。
    練兵場の真ん中は旗（国旗を描画側で立てる）のために空けておく。"""

    def block(u, w=0.25):
        k = w / 0.25
        return [
            box(u, 0.12, u + w, 0.64, 0.4, 12, MILITARY),
            gable(u, 0.12, u + w, 0.64, 12.4, 3, "v", MILITARY_DARK, MILITARY),
            # 妻面の窓と入口は名前のままの絵と同じ割り付け
            *pane_row("v", 0.64, u + 0.01 * k, u + 0.08 * k, [5.5], 2.6, 1, 0.05 * k, GLASS),
            *pane_row("v", 0.64, u + 0.17 * k, u + 0.24 * k, [5.5], 2.6, 1, 0.05 * k, GLASS),
            *pane_row("v", 0.64, u + 0.085 * k, u + 0.165 * k, [0.4], 4.6, 1, 0.07 * k, DARK),
            *pane_row("u", u + w, 0.12, 0.64, [1.8, 6.8], 2.6, 4, 0.06, GLASS),
        ]

    def watchtower(u, room, antenna):
        parts = [box(u, 0.15, u + 0.08, 0.23, 0.4, 19, MILITARY)]
        if room:  # 上にガラスの見張り室
            parts += [
                box(u - 0.014, 0.136, u + 0.094, 0.244, 19.4, 4, MILITARY),
                *pane_row("u", u + 0.094, 0.136, 0.244, [20.2], 2.6, 2, 0.036, GLASS),
                *pane_row("v", 0.244, u - 0.014, u + 0.094, [20.2], 2.6, 2, 0.036, GLASS),
                hip(u - 0.014, 0.136, u + 0.094, 0.244, 23.4, 3.5, MILITARY_DARK),
            ]
        else:
            parts += [
                *pane_row("u", u + 0.08, 0.15, 0.23, [15.8], 2.6, 1, 0.05, GLASS),
                *pane_row("v", 0.23, u, u + 0.08, [15.8], 2.6, 1, 0.05, GLASS),
                hip(u, 0.15, u + 0.08, 0.23, 19.4, 3, MILITARY_DARK),
            ]
        if antenna:
            parts += [
                cylinder(u + 0.04, 0.19, 0.006, 26.9, 7, c=METAL),
                cylinder(u + 0.04, 0.19, 0.009, 33.9, 1.2, c=RED),
            ]
        return tiered(2, *parts)

    parts = [box(0.1, 0.08, 0.9, 0.92, 0, 0.4, CONCRETE, PAVEMENT)]
    if t == 2:
        parts += [*block(0.15), *block(0.59), *watchtower(0.455, False, False)]
    else:
        for u in (0.12, 0.4, 0.68):
            parts += block(u, 0.2)
        parts += watchtower(0.61, True, t == 4)
    parts.append(box(0.15, 0.73, 0.85, 0.88, 0.4, 0.2, CONCRETE))
    if t == 4:  # 衛兵所は練兵場の両脇に小さく
        for u in (0.18, 0.74):
            parts += [
                box(u, 0.755, u + 0.08, 0.835, 0.6, 4.6, MILITARY),
                *pane_row("v", 0.835, u, u + 0.08, [2.2], 2.2, 1, 0.05, GLASS),
                hip(u, 0.755, u + 0.08, 0.835, 5.2, 2, MILITARY_DARK),
            ]
    return parts


def fortress_tiers(t):
    """要塞の建て増し（FM-47）。名前のままの絵の姿（八角形の城壁に、斜めの角の
    砲塔 4 基と、中央の司令棟）を保ちながら、段が上がるほど壁が高く厚くなり、
    砲塔が増えて大きくなり、司令棟が育って堅固に見えるようにする。
    段 2 は壁が高くなり、司令棟も高くなって窓の列が 2 段になり、屋根に
    アンテナのマストが立つ。
    段 3 は角の砲塔が大きくなり、まっすぐな辺にも小さい砲塔が 4 基増え、
    マストに横棒のアンテナが付く。
    段 4 は壁が一番高く厚く、辺の砲塔も角と同じ大きさになり、司令棟の
    屋根に櫓が載って、マストも一番高く先に赤が付く。"""

    def turret(u, v, d, r, half, blen, top):
        # 基本絵と同じ作り: 丸い台＋角ばった砲室＋軸に沿った短い砲身。
        # top は壁の上端で、台・砲室・砲身の置き方は基本絵の相対位置のまま。
        # 砲塔は丸ごと描く段を分ける: 長い辺の壁と向かいの砲塔が前後を
        # 循環させるため（名前のままの絵にはその循環が残っている）。
        # 辺の砲塔はマスの端まで 0.1 しかないので、砲身の先がマスの外へ
        # 出ないよう短くする
        parts = [
            cylinder(u, v, r, top, 2.4, c=CONCRETE, cap_c=STONE),
            box(u - half, v - half, u + half, v + half, top + 2.4, 2.6, MILITARY, MILITARY_DARK),
        ]
        du, dv = d
        if du:
            parts.append(
                box(
                    u + (half if du > 0 else -blen),
                    v - 0.016,
                    u + (blen if du > 0 else -half),
                    v + 0.016,
                    top + 3.3,
                    1.0,
                    COAL,
                )
            )
        else:
            parts.append(
                box(
                    u - 0.016,
                    v + (half if dv > 0 else -blen),
                    u + 0.016,
                    v + (blen if dv > 0 else -half),
                    top + 3.3,
                    1.0,
                    COAL,
                )
            )
        return tiered(2, *parts)

    def fort(wall_h, wall_t, corner, edge, hall_h, win_zs, mast_top, keep=False):
        pts = octagon(0.4)
        top = 0.4 + wall_h
        parts = [patch(octagon(0.37), PAVEMENT)]
        parts += tiered(0, box(0.08, 0.08, 0.92, 0.92, 0, 0.4, SOIL, SOIL))
        for i, p in enumerate(pts):
            parts.append(wall_slab(p, pts[(i + 1) % 8], wall_t, 0.4, wall_h, CONCRETE, STONE))
        # 斜めの角の砲塔（基本絵と同じ 4 基）
        for i, d in ((1, (1, 0)), (3, (1, 0)), (5, (0, 1)), (7, (-1, 0))):
            a, b = pts[i], pts[(i + 1) % 8]
            parts += turret((a[0] + b[0]) / 2, (a[1] + b[1]) / 2, d, *corner, top)
        # まっすぐな辺の砲塔（段 3 から。外向きに砲身を出す）
        if edge:
            for i, d in ((0, (0, -1)), (2, (1, 0)), (4, (0, 1)), (6, (-1, 0))):
                a, b = pts[i], pts[(i + 1) % 8]
                parts += turret((a[0] + b[0]) / 2, (a[1] + b[1]) / 2, d, *edge, top)
        # 中央の司令棟
        roof = 0.4 + hall_h
        parts += [
            box(0.4, 0.4, 0.6, 0.6, 0.4, hall_h, CONCRETE, STONE),
            *pane_row("v", 0.6, 0.44, 0.56, win_zs, 2.4, 1, 0.1, COAL),
            box(0.385, 0.385, 0.615, 0.615, roof, 1.4, MILITARY_DARK),
        ]
        mast_base = roof + 1.4
        if keep:
            # 屋根の櫓: 小さい棟とその蓋。マストは櫓の上から立つ。
            # 櫓も描く段を分ける: 蓋が窓の列より奥に収まり、前後が循環するため
            parts += tiered(
                2,
                box(0.44, 0.44, 0.56, 0.56, mast_base, 3.6, CONCRETE, STONE),
                box(0.425, 0.425, 0.575, 0.575, mast_base + 3.6, 1.2, MILITARY_DARK),
            )
            mast_base += 4.8
        if mast_top:
            # マストも描く段を分ける: 屋根の蓋と窓の列と前後が循環するため
            mast = [strut((0.5, 0.5, mast_base), (0.5, 0.5, mast_top), 1.1, IRON)]
            if t >= 3:
                mast.append(box(0.43, 0.484, 0.57, 0.516, mast_top - 1.2, 1.2, METAL))
            if t >= 4:
                mast.append(cylinder(0.5, 0.5, 0.011, mast_top, 1.3, c=RED))
            parts += tiered(2, *mast)
        return parts

    if t == 2:
        # 角の砲塔は基本絵と同じ大きさ (r, half, blen)。辺の砲塔はまだ無い
        return fort(12, 0.10, (0.075, 0.045, 0.14), None, 13, [3.2, 8.2], 20)
    if t == 3:
        return fort(14, 0.11, (0.085, 0.052, 0.16), (0.06, 0.034, 0.095), 15, [3.2, 8.2], 23)
    # 段 4: 辺の砲塔は基本絵の角の砲塔とほぼ同じ大きさ、角はそれより大きい
    return fort(
        16, 0.12, (0.095, 0.058, 0.17), (0.07, 0.04, 0.095), 17, [3.2, 8.2, 13.2], 29, keep=True
    )


def missile_base_tiers(t):
    """ミサイル基地の建て増し（FM-47）。名前のままの絵の姿（コンクリートの台に
    起き上がった発射機と白いミサイル、丸い格納の蓋、土を盛った管理の壕）を保ちながら、
    段が上がるほど発射設備が増え、ミサイルが長くなって格が上がって見えるようにする。
    段 2 は発射機が大きくなってミサイルが長くなり、格納の蓋が 3 つに増え、
    管理の壕の屋根にアンテナのマストが立つ。
    段 3 は左手前に小さい発射機がもう 1 基増え、蓋は 4 つ、マストも高くなる。
    段 4 は発射機が 3 基になり（右の蓋の場所にも 1 基立つ）、主のミサイルが一番長く、
    管理の壕も大きくなって窓が 2 つになる。"""

    def lid(u, v):
        # 丸い格納の蓋（基本絵と同じ形）
        return cylinder(u, v, 0.075, 2.75, 0.7, c=IRON, cap_c=METAL)

    def bunker(u0, v0, u1, v1, h, mast_top):
        # 土を盛った管理の壕と、屋根のアンテナのマスト（先の赤は小さく 1 か所）
        cu, cv = (u0 + u1) / 2, (v0 + v1) / 2
        return [
            box(u0, v0, u1, v1, 2.75, h, CONCRETE, STONE),
            gable(u0, v0, u1, v1, 2.75 + h, 1.6, "u", SOIL, SOIL),
            *pane_row("u", u1, v0 + 0.06, v1 - 0.06, [2.75], 2.0, 1, 0.1, COAL),
            strut((cu, cv, 2.75 + h + 1.2), (cu, cv, mast_top), 1.2, IRON),
            cylinder(cu, cv, 0.011, mast_top, 1.4, c=RED),
        ]

    if t == 2:
        return [
            *plinth(),
            # 大きくなった発射機と、長くなった主のミサイル
            box(0.30, 0.32, 0.60, 0.62, 2.75, 3.2, MILITARY, MILITARY_DARK),
            *standing_missile(0.45, 0.47, 5.95, 24),
            # 格納の蓋は 3 つ
            *[lid(u, v) for u, v in ((0.72, 0.30), (0.26, 0.78), (0.74, 0.50))],
            *bunker(0.60, 0.60, 0.82, 0.82, 3.0, 13.5),
        ]
    if t == 3:
        return [
            *plinth(),
            box(0.30, 0.32, 0.60, 0.62, 2.75, 3.4, MILITARY, MILITARY_DARK),
            *standing_missile(0.45, 0.47, 6.15, 27),
            # 左手前に小さい発射機がもう 1 基（主のミサイルの陰に隠れない場所）
            box(0.13, 0.52, 0.30, 0.69, 2.75, 2.2, MILITARY, MILITARY_DARK),
            *standing_missile(0.215, 0.605, 4.95, 16),
            # 格納の蓋は 4 つ
            *[lid(u, v) for u, v in ((0.72, 0.30), (0.26, 0.78), (0.74, 0.50), (0.50, 0.78))],
            *bunker(0.60, 0.60, 0.82, 0.82, 3.0, 15.5),
        ]
    # 段 4: 発射機 3 基、主のミサイルは一番長く、管理の壕も大きい
    return [
        *plinth(),
        box(0.29, 0.31, 0.61, 0.63, 2.75, 3.8, MILITARY, MILITARY_DARK),
        *standing_missile(0.45, 0.47, 6.55, 30),
        box(0.13, 0.52, 0.30, 0.69, 2.75, 2.6, MILITARY, MILITARY_DARK),
        *standing_missile(0.215, 0.605, 5.35, 19),
        # 右の蓋の場所にも発射機が立つ
        box(0.64, 0.38, 0.84, 0.56, 2.75, 1.8, MILITARY, MILITARY_DARK),
        *standing_missile(0.74, 0.47, 4.55, 13),
        *[lid(u, v) for u, v in ((0.72, 0.30), (0.26, 0.78), (0.50, 0.78))],
        box(0.58, 0.58, 0.84, 0.84, 2.75, 3.6, CONCRETE, STONE),
        gable(0.58, 0.58, 0.84, 0.84, 6.35, 1.8, "u", SOIL, SOIL),
        *pane_row("u", 0.84, 0.64, 0.80, [2.75], 2.4, 2, 0.09, COAL),
        strut((0.71, 0.71, 7.6), (0.71, 0.71, 17), 1.4, IRON),
        cylinder(0.71, 0.71, 0.011, 17, 1.6, c=RED),
    ]


def police(t):
    """警察署の建て増し（FM-47）。名前のままの絵の姿（白い庁舎に青い帯と金の記章、
    屋上のアンテナ、入口のひさしと赤い灯、駐車場のパトロールカー）を保ちながら、
    段が上がるほどふつうの警察署から地域を統括する警察本部へ格が上がって見えるようにする
    （セビーリャさんの指示。学校・大学のような「棟が増えて背が高くなる」だけにはしない）。
    段 2 は庁舎が 4 階建てになり、屋上に司令室の塔屋とアンテナが増える。
    段 3 は 5 階建ての本館に司令塔とレーダーの丸屋根が立つ。
    段 4 は広い基壇の上に司令塔が高くそびえる本部の威容にする。
    屋上の一群と入口の一群は、窓や柱と描く順が循環しないよう tiered で最後にまとめて描く
    （百貨店の屋上の看板と同じ手）。入口の柱は看板の梁の前面に寄せてある。"""
    if t == 2:
        return [
            # 敷地と駐車場（名前のままの絵と同じ割り方）
            box(0.08, 0.08, 0.62, 0.92, 0, 0.6, CONCRETE, PAVEMENT),
            box(0.62, 0.08, 0.92, 0.92, 0, 0.6, "#6d7177"),
            # 4 階建ての庁舎
            box(0.13, 0.11, 0.59, 0.57, 0.6, 1.6, POLICE_BLUE),
            box(0.13, 0.11, 0.59, 0.57, 2.2, 25.8, "#eceae4", "#cfd3d8"),
            *pane_row("v", 0.57, 0.13, 0.218, [4], 3.2, 1, 0.05, POLICE_GLASS),
            *pane_row("v", 0.57, 0.502, 0.59, [4], 3.2, 1, 0.05, POLICE_GLASS),
            *pane_row("v", 0.57, 0.13, 0.59, [10.5, 17, 23.5], 3.2, 5, 0.05, POLICE_GLASS),
            *pane_row("u", 0.59, 0.11, 0.57, [4, 10.5, 17, 23.5], 3.2, 5, 0.05, POLICE_GLASS),
            box(0.125, 0.105, 0.595, 0.575, 27.5, 3, POLICE_BLUE, "#cfd3d8"),
            box(0.345, 0.575, 0.375, 0.58, 28, 2, YELLOW),
            *patrol_car(0.72, 0.16, 0.6),
            *patrol_car(0.72, 0.34, 0.6),
            *patrol_car(0.72, 0.52, 0.6),
            *patrol_car(0.72, 0.70, 0.6),
            *broadleaf(0.16, 0.8, 3.5, 10),
            *broadleaf(0.52, 0.84, 3.5, 10),
            # 屋上の司令室の塔屋とアンテナ 2 本、入口まわり（最後にまとめて描く）
            *tiered(
                2,
                box(0.27, 0.24, 0.45, 0.42, 30.5, 7, "#eceae4", "#cfd3d8"),
                box(0.265, 0.235, 0.455, 0.425, 37.5, 1.5, POLICE_BLUE),
                cylinder(0.36, 0.33, 0.01, 39, 11, c=METAL),
                box(0.32, 0.325, 0.40, 0.335, 46, 0.8, METAL),
                cylinder(0.36, 0.33, 0.013, 50, 1.4, c=RED),
                cylinder(0.19, 0.19, 0.008, 30.5, 8, c=METAL),
                cylinder(0.19, 0.19, 0.011, 38.5, 1.2, c=RED),
                box(0.3, 0.57, 0.42, 0.575, 0.6, 5, "#4a5866"),
                *[cylinder(u, 0.70, 0.008, 0.6, 6, c=WHITE) for u in (0.28, 0.44)],
                box(0.26, 0.57, 0.46, 0.69, 6.6, 1.2, POLICE_BLUE, WHITE),
                cylinder(0.36, 0.685, 0.016, 7.8, 2, cap="dome", c=RED),
            ),
        ]
    if t == 3:
        return [
            box(0.08, 0.08, 0.62, 0.92, 0, 0.6, CONCRETE, PAVEMENT),
            box(0.62, 0.08, 0.92, 0.92, 0, 0.6, "#6d7177"),
            # 5 階建ての本館
            box(0.11, 0.09, 0.61, 0.59, 0.6, 1.6, POLICE_BLUE),
            box(0.11, 0.09, 0.61, 0.59, 2.2, 32, "#eceae4", "#cfd3d8"),
            *pane_row("v", 0.59, 0.11, 0.198, [4], 3.2, 1, 0.05, POLICE_GLASS),
            *pane_row("v", 0.59, 0.522, 0.61, [4], 3.2, 1, 0.05, POLICE_GLASS),
            *pane_row("v", 0.59, 0.11, 0.61, [10.5, 17, 23.5, 30], 3.2, 6, 0.05, POLICE_GLASS),
            *pane_row("u", 0.61, 0.09, 0.59, [4, 10.5, 17, 23.5, 30], 3.2, 5, 0.05, POLICE_GLASS),
            box(0.105, 0.085, 0.615, 0.595, 33.7, 3, POLICE_BLUE, "#cfd3d8"),
            box(0.345, 0.595, 0.375, 0.60, 34.2, 2, YELLOW),
            *patrol_car(0.72, 0.14, 0.6),
            *patrol_car(0.72, 0.32, 0.6),
            *patrol_car(0.72, 0.50, 0.6),
            *patrol_car(0.72, 0.68, 0.6),
            *patrol_car(0.72, 0.84, 0.6),
            *broadleaf(0.15, 0.82, 3.5, 10),
            *broadleaf(0.53, 0.85, 3.5, 10),
            # 司令塔（ガラスの見張り窓つき）とアンテナ群、レーダーの丸屋根、入口まわり
            *tiered(
                2,
                box(0.25, 0.21, 0.47, 0.43, 36.7, 10, "#eceae4", "#cfd3d8"),
                *pane_row("v", 0.43, 0.25, 0.47, [43], 3, 2, 0.06, POLICE_GLASS),
                *pane_row("u", 0.47, 0.21, 0.43, [43], 3, 2, 0.06, POLICE_GLASS),
                box(0.245, 0.205, 0.475, 0.435, 46.7, 1.8, POLICE_BLUE),
                cylinder(0.17, 0.17, 0.008, 36.7, 9, c=METAL),
                cylinder(0.17, 0.17, 0.011, 45.7, 1.2, c=RED),
                cylinder(0.53, 0.17, 0.045, 36.7, 2.5, cap="dome", c=WHITE),
                box(0.3, 0.59, 0.42, 0.595, 0.6, 5, "#4a5866"),
                *[cylinder(u, 0.72, 0.008, 0.6, 6, c=WHITE) for u in (0.28, 0.44)],
                box(0.26, 0.59, 0.46, 0.71, 6.6, 1.2, POLICE_BLUE, WHITE),
                cylinder(0.36, 0.705, 0.016, 7.8, 2, cap="dome", c=RED),
            ),
            # 司令塔のアンテナは、見張り窓と描く順が循環しないよう一段あとに描く
            *tiered(
                3,
                cylinder(0.36, 0.32, 0.011, 48.5, 13, c=METAL),
                box(0.315, 0.315, 0.405, 0.325, 55, 0.8, METAL),
                box(0.33, 0.315, 0.39, 0.325, 59, 0.8, METAL),
                cylinder(0.36, 0.32, 0.014, 61.5, 1.5, c=RED),
            ),
        ]
    # 段 4: 広い基壇の上に司令塔が高くそびえる警察本部
    return [
        box(0.08, 0.08, 0.62, 0.92, 0, 0.6, CONCRETE, PAVEMENT),
        box(0.62, 0.08, 0.92, 0.92, 0, 0.6, "#6d7177"),
        # 基壇（2 階建て）
        box(0.09, 0.07, 0.61, 0.61, 0.6, 1.6, POLICE_BLUE),
        box(0.09, 0.07, 0.61, 0.61, 2.2, 13, "#eceae4", "#cfd3d8"),
        *pane_row("v", 0.61, 0.09, 0.178, [4], 3.2, 1, 0.05, POLICE_GLASS),
        *pane_row("v", 0.61, 0.522, 0.61, [4], 3.2, 1, 0.05, POLICE_GLASS),
        *pane_row("v", 0.61, 0.09, 0.61, [10.5], 3.2, 6, 0.05, POLICE_GLASS),
        *pane_row("u", 0.61, 0.07, 0.61, [4, 10.5], 3.2, 5, 0.05, POLICE_GLASS),
        # 司令塔
        box(0.21, 0.15, 0.51, 0.49, 15.2, 26, "#eceae4", "#cfd3d8"),
        *pane_row("v", 0.49, 0.21, 0.51, [18, 24.5, 31, 37.5], 3.2, 4, 0.05, POLICE_GLASS),
        *pane_row("u", 0.51, 0.15, 0.49, [18, 24.5, 31, 37.5], 3.2, 4, 0.05, POLICE_GLASS),
        box(0.205, 0.145, 0.515, 0.495, 40.7, 3, POLICE_BLUE, "#cfd3d8"),
        box(0.345, 0.495, 0.375, 0.50, 41.2, 2, YELLOW),
        *patrol_car(0.64, 0.20, 0.6),
        *patrol_car(0.64, 0.44, 0.6),
        *patrol_car(0.64, 0.68, 0.6),
        *patrol_car(0.78, 0.20, 0.6),
        *patrol_car(0.78, 0.44, 0.6),
        *patrol_car(0.78, 0.68, 0.6),
        *broadleaf(0.14, 0.84, 3.5, 10),
        *broadleaf(0.54, 0.86, 3.5, 10),
        # 司令室（ガラスの見張り窓）とアンテナ、基壇の屋上のレーダーと副アンテナ、入口まわり
        *tiered(
            2,
            box(0.27, 0.23, 0.45, 0.41, 43.7, 5.5, "#eceae4", "#cfd3d8"),
            *pane_row("v", 0.41, 0.27, 0.45, [45], 3, 2, 0.06, POLICE_GLASS),
            *pane_row("u", 0.45, 0.23, 0.41, [45], 3, 2, 0.06, POLICE_GLASS),
            box(0.265, 0.225, 0.455, 0.415, 49.2, 1.6, POLICE_BLUE),
            cylinder(0.56, 0.14, 0.05, 15.2, 3, cap="dome", c=WHITE),
            cylinder(0.15, 0.55, 0.008, 15.2, 9, c=METAL),
            cylinder(0.15, 0.55, 0.011, 24.2, 1.2, c=RED),
            box(0.3, 0.61, 0.42, 0.615, 0.6, 5, "#4a5866"),
            *[cylinder(u, 0.74, 0.008, 0.6, 6, c=WHITE) for u in (0.28, 0.44)],
            box(0.26, 0.61, 0.46, 0.73, 6.6, 1.2, POLICE_BLUE, WHITE),
            cylinder(0.36, 0.725, 0.016, 7.8, 2, cap="dome", c=RED),
        ),
        # 司令室のアンテナは、見張り窓と描く順が循環しないよう一段あとに描く
        *tiered(
            3,
            cylinder(0.36, 0.32, 0.012, 50.8, 14, c=METAL),
            box(0.315, 0.315, 0.405, 0.325, 58, 0.8, METAL),
            box(0.33, 0.315, 0.39, 0.325, 62.5, 0.8, METAL),
            cylinder(0.36, 0.32, 0.015, 64.8, 1.6, c=RED),
        ),
    ]


# ---- 絵の手直し（2026-12-04 持ち主の指示）----
# 規模が上がっても背を高くしない（敷地を建物と設備で埋める）、工場の壁に少しの窓、
# 鉱山・火力・製油所・製鉄所・村・町・戦車・軍の輸送船・探鉱隊・送電の鉄塔の描き直し。
# 規模 1（名前のままの絵）も同じ関数の段 1 から作る。
# ==== 工場: 規模が上がっても背を高くしない（敷地を建物と設備で埋める）。壁に少しだけ窓 ====
TEX_GLASS = "#d4e4ee"
FOOD_WALL = "#f3eee4"
STAINLESS = "#d5dade"


def wall_panes(u0, v0, u1, v1, z, h, nl, nr, c=WIN, w=0.055, m=0.05):
    """箱 (u0, v0)〜(u1, v1) の見える 2 面に、高さ z の小さな窓を 1 列ずつ。
    左の面に nl 個、右の面に nr 個。"""
    out = []
    if nl:
        out += pane_row(
            "v", v1, u0 + m, u1 - m, [z], h, nl, min(w, 0.6 * (u1 - u0 - 2 * m) / nl), c
        )
    if nr:
        out += pane_row(
            "u", u1, v0 + m, v1 - m, [z], h, nr, min(w, 0.6 * (v1 - v0 - 2 * m) / nr), c
        )
    return out


def merged(prims, z0=None):
    """いくつかの形を、書いた順に描く 1 つの形にまとめる（鉄骨のやぐらのように、
    部材どうしの前後が決まらず循環する組み立てに使う）。"""
    b = [p.bounds for p in prims]
    bounds = (
        min(x[0] for x in b),
        min(x[1] for x in b),
        max(x[2] for x in b),
        max(x[3] for x in b),
    )
    return Prim(
        bounds, min(p.z0 for p in prims) if z0 is None else z0, [f for p in prims for f in p.faces]
    )


def door_l(v1, a0, a1, z, h, c=COAL):
    """左の面（v = v1）の扉・シャッター 1 枚。"""
    return pane_row("v", v1, a0, a1, [z], h, 1, a1 - a0, c)


def door_r(u1, a0, a1, z, h, c=COAL):
    """右の面（u = u1）の扉・シャッター 1 枚。"""
    return pane_row("u", u1, a0, a1, [z], h, 1, a1 - a0, c)


def brick_chimney(u, v, h=40, r=0.04):
    """レンガの煙突: 少しすぼまる筒と、先の暗い縁。"""
    return [
        cylinder(u, v, r, 0, h, r_top=r * 0.8, c=BRICK),
        cylinder(u, v, r * 0.9, h, 1.6, c="#7d4636", cap_c=COAL),
    ]


def truck(u, v, cab=RED, body=WHITE, z0=0.0):
    """箱の荷台のトラック（u の向きに長く、運転台が u の大きい側）。"""
    return [
        box(u, v + 0.005, u + 0.2, v + 0.07, z0, 1.0, TIRE),
        box(u, v, u + 0.14, v + 0.075, z0 + 1.0, 4.6, body, "#e3e6ea"),
        box(u + 0.15, v + 0.006, u + 0.2, v + 0.069, z0 + 1.0, 3.4, cab),
        *pane_row("u", u + 0.2, v + 0.012, v + 0.063, [z0 + 2.6], 1.5, 1, 0.045, GLASS2),
    ]


def pallet(u, v, c=WOOD, z0=0.0, n=2):
    """積んだ箱（荷）の山。"""
    out = [box(u, v, u + 0.09, v + 0.09, z0, 3, c)]
    if n > 1:
        out.append(box(u + 0.012, v + 0.012, u + 0.078, v + 0.078, z0 + 3, 2.6, c))
    return out


# ---- 繊維工場 ----
def tex_hall(u0, v0, u1, v1, n, h=11):
    """のこぎり屋根の織物の建屋。左の面は歯ごとに窓 1 つ、右の面にも少し。"""
    w = (u1 - u0) / n
    return [
        box(u0, v0, u1, v1, 0, h, TEX_WALL),
        *[
            p
            for i in range(n)
            for p in sawtooth(
                u0 + i * w, v0, u0 + (i + 1) * w, v1, h, 8, "v", ROOF_SLATE, TEX_GLASS, TEX_WALL
            )
        ],
        *pane_row("v", v1, u0, u1, [4], 4, n, 0.06, WIN),
        *pane_row("u", u1, v0 + 0.05, v1 - 0.05, [4], 4, max(2, round((v1 - v0) / 0.2)), 0.06, WIN),
    ]


def bales(pts, z0=0.0):
    """綿の俵。"""
    return [box(u, v, u + 0.08, v + 0.1, z0 + 4 * k, 4, WHITE) for u, v, n in pts for k in range(n)]


def textile_mill(t):
    def boiler(u0, v0, u1, v1):
        return [
            box(u0, v0, u1, v1, 0, 12, BRICK, ROOF_SLATE),
            *wall_panes(u0, v0, u1, v1, 5.5, 3.6, 2, 1, TEX_GLASS),
        ]

    if t == 1:
        return [
            *brick_chimney(0.16, 0.16),
            *boiler(0.3, 0.08, 0.62, 0.26),
            *bales(((0.7, 0.12, 1), (0.8, 0.12, 2))),
            *tex_hall(0.1, 0.32, 0.9, 0.9, 4),
        ]
    if t == 2:
        return [
            *brick_chimney(0.14, 0.14),
            *boiler(0.26, 0.06, 0.6, 0.24),
            *bales(((0.66, 0.1, 2), (0.76, 0.1, 2), (0.86, 0.1, 1))),
            *tex_hall(0.06, 0.3, 0.94, 0.94, 5),
        ]
    if t == 3:
        return [
            *brick_chimney(0.12, 0.1),
            *boiler(0.06, 0.2, 0.26, 0.5),
            *tex_hall(0.32, 0.06, 0.94, 0.5, 3),
            *tex_hall(0.06, 0.56, 0.94, 0.94, 5),
        ]
    return [
        *brick_chimney(0.1, 0.08),
        *brick_chimney(0.22, 0.08),
        *boiler(0.04, 0.16, 0.26, 0.34),
        *bales(((0.05, 0.4, 2), (0.15, 0.4, 2))),
        *tex_hall(0.3, 0.04, 0.96, 0.52, 4),
        *tex_hall(0.04, 0.58, 0.96, 0.96, 6),
    ]


# ---- 食品工場 ----
def food_block(u0, v0, u1, v1, h=12, nl=3, nr=0, docks=0, units=()):
    """白い断熱パネルの建屋: 軒の下にオレンジの帯、オレンジの屋根。
    docks は右の面の荷さばきの口の数。"""
    out = [
        box(u0, v0, u1, v1, 0, h, FOOD_WALL, FOOD_ROOF),
        *pane_row("v", v1, u0, u1, [h - 3], 2.2, 1, u1 - u0, FOOD_ROOF),
        *pane_row("u", u1, v0, v1, [h - 3], 2.2, 1, v1 - v0, FOOD_ROOF),
        *wall_panes(u0, v0, u1, v1, 3.6, 3.2, nl, nr),
    ]
    if docks:
        out += pane_row("u", u1, v0 + 0.04, v1 - 0.04, [0.8], 5, docks, 0.075, DARK)
    out += [box(a, b, a + 0.1, b + 0.1, h, 2.4, METAL) for a, b in units]
    return out


def food_silos(pts, h=22):
    """粉・砂糖のステンレスのサイロ（細長く、先がとがる）。"""
    return [cylinder(u, v, 0.055, 0, h, cap="dome", c=STAINLESS) for u, v in pts]


def food_tank(u, v, r=0.09, h=10):
    return cylinder(u, v, r, 0, h, cap="dome", c=WHITE)


def food_factory(t):
    if t == 1:
        return [
            *food_silos(((0.18, 0.22), (0.31, 0.22), (0.44, 0.22))),
            food_tank(0.66, 0.24),
            *food_block(0.12, 0.42, 0.66, 0.9, nl=3, docks=3, units=((0.2, 0.52), (0.36, 0.52))),
            *truck(0.7, 0.62, FOOD_ROOF),
        ]
    if t == 2:
        return [
            *food_silos(((0.14, 0.2), (0.27, 0.2), (0.4, 0.2), (0.53, 0.2))),
            food_tank(0.72, 0.22),
            *food_block(
                0.08, 0.4, 0.68, 0.94, nl=4, docks=4, units=((0.16, 0.5), (0.32, 0.5), (0.48, 0.5))
            ),
            *truck(0.72, 0.5, FOOD_ROOF),
            *truck(0.72, 0.74, FOOD_ROOF),
        ]
    if t == 3:
        return [
            *food_silos(((0.1, 0.14), (0.22, 0.14), (0.34, 0.14), (0.1, 0.28), (0.22, 0.28))),
            *food_block(
                0.46, 0.06, 0.94, 0.36, nl=0, units=((0.56, 0.14), (0.74, 0.14))
            ),  # 冷蔵の倉庫
            *food_block(
                0.06,
                0.44,
                0.68,
                0.94,
                nl=4,
                docks=4,
                units=((0.14, 0.54), (0.3, 0.54), (0.46, 0.54)),
            ),
            *truck(0.72, 0.5, FOOD_ROOF),
            *truck(0.72, 0.74, FOOD_ROOF),
        ]
    return [
        *food_silos([(u, v) for v in (0.1, 0.24) for u in (0.08, 0.2, 0.32)]),
        food_tank(0.1, 0.4, 0.07, 9),
        food_tank(0.26, 0.4, 0.07, 9),
        *food_block(0.42, 0.04, 0.96, 0.4, nl=2, units=((0.5, 0.12), (0.66, 0.12), (0.82, 0.12))),
        *food_block(
            0.04,
            0.5,
            0.7,
            0.96,
            nl=5,
            docks=4,
            units=((0.1, 0.58), (0.24, 0.58), (0.38, 0.58), (0.52, 0.58)),
        ),
        *truck(0.74, 0.48, FOOD_ROOF),
        *truck(0.74, 0.64, FOOD_ROOF),
        *truck(0.74, 0.8, FOOD_ROOF),
    ]


# ---- 消費財工場 ----
def cg_block(u0, v0, u1, v1, h, floors=1, nl=3, nr=2, units=()):
    """薄紫の屋根の軽工業の建屋。階ごとに少しの窓。"""
    out = [box(u0, v0, u1, v1, 0, h, CG_WALL, CG_ROOF)]
    for k in range(floors):
        out += wall_panes(u0, v0, u1, v1, 3 + 5.2 * k, 3, nl, nr)
    out += [box(a, b, a + 0.1, b + 0.1, h, 3, METAL) for a, b in units]
    return out


CG_BOX = "#c9a36a"


def consumer_goods_factory(t):
    if t == 1:
        return [
            *cg_block(0.15, 0.12, 0.6, 0.4, 13, 2, 3, 2),
            *cg_block(0.15, 0.46, 0.88, 0.88, 9, 1, 4, 0, units=((0.28, 0.58), (0.48, 0.58))),
            *door_r(0.88, 0.56, 0.78, 0, 6, DARK),
            *pallet(0.7, 0.16, CG_BOX),
            *pallet(0.7, 0.28, CG_BOX, n=1),
        ]
    if t == 2:
        return [
            *cg_block(0.08, 0.08, 0.62, 0.38, 13, 2, 4, 2),
            *cg_block(
                0.08, 0.44, 0.92, 0.92, 9, 1, 5, 0, units=((0.2, 0.56), (0.4, 0.56), (0.6, 0.56))
            ),
            *door_r(0.92, 0.56, 0.8, 0, 6, DARK),
            *pallet(0.7, 0.1, CG_BOX),
            *pallet(0.82, 0.1, CG_BOX),
            *pallet(0.7, 0.24, CG_BOX, n=1),
        ]
    if t == 3:
        return [
            *cg_block(0.06, 0.06, 0.56, 0.36, 13, 2, 4, 2),
            *cg_block(0.62, 0.06, 0.94, 0.36, 9, 1, 2, 0),  # 倉庫
            *door_r(0.94, 0.12, 0.3, 0, 6, DARK),
            *cg_block(
                0.06,
                0.44,
                0.94,
                0.94,
                9,
                1,
                5,
                0,
                units=((0.16, 0.56), (0.36, 0.56), (0.56, 0.56), (0.76, 0.56)),
            ),
            *door_r(0.94, 0.56, 0.82, 0, 6, DARK),
        ]
    return [
        *cg_block(0.04, 0.04, 0.5, 0.3, 13, 2, 4, 2),
        *cg_block(0.56, 0.04, 0.96, 0.3, 9, 1, 3, 0, units=((0.64, 0.1), (0.8, 0.1))),
        *door_r(0.96, 0.08, 0.26, 0, 6, DARK),
        *cg_block(0.04, 0.36, 0.42, 0.6, 9, 1, 0, 0),
        *cg_block(
            0.04,
            0.66,
            0.96,
            0.96,
            9,
            1,
            6,
            0,
            units=((0.12, 0.74), (0.3, 0.74), (0.48, 0.74), (0.66, 0.74)),
        ),
        *cg_block(0.48, 0.36, 0.96, 0.6, 9, 1, 0, 0, units=((0.56, 0.42), (0.74, 0.42))),
        *door_r(0.96, 0.4, 0.56, 0, 6, DARK),
        *door_r(0.96, 0.72, 0.9, 0, 6, DARK),
    ]


# ---- 建材工場 ----
BLOCK_GRAY = "#b9b4aa"


def bm_silo(u, v, h=26):
    return cylinder(u, v, 0.07, 0, h, cap="cone", c=METAL)


def bm_shed(u0, v0, u1, v1, h=11, nl=3, door=False):
    """低い建屋。door は左の面の端の搬入口。"""
    a = u0 + (0.14 if door else 0.0)
    out = [
        box(u0, v0, u1, v1, 0, h, BM_WALL, BM_ROOF),
        *pane_row("v", v1, a + 0.05, u1 - 0.05, [5.5], 3, nl, 0.05, WIN),
    ]
    if door:
        out += door_l(v1, u0 + 0.03, u0 + 0.14, 0, 6.5, DARK)
    return out


def conveyor(a, b, legs=1):
    """斜めのコンベヤ: 地面の受け口、細い橋、途中の脚。"""
    out = [
        box(a[0] - 0.035, a[1] - 0.035, a[0] + 0.035, a[1] + 0.035, 0, a[2] + 1, METAL, DARK),
        *tiered(2, strut((a[0], a[1], a[2] + 1), b, 1.3, "#7f868d")),
    ]
    for k in range(1, legs + 1):
        f = k / (legs + 1)
        u, v, z = (a[i] + (b[i] - a[i]) * f for i in range(3))
        out.append(box(u - 0.007, v - 0.007, u + 0.007, v + 0.007, 0, z - 0.6, "#7f868d"))
    return out


def blocks(u, v, c=BLOCK_GRAY, n=2):
    """積んだブロック・れんがの山。"""
    return [box(u, v, u + 0.12, v + 0.08, 2.4 * k, 2.4, c) for k in range(n)]


def building_materials_plant(t):
    # コンベヤは建屋の右の地面の受け口から、屋上の一段高い棟へ上がる。積んだブロックは
    # コンベヤと画面で重ならないよう、手前へ離して置く
    if t == 1:
        return [
            *[bm_silo(u, 0.2) for u in (0.22, 0.37, 0.52)],
            *bm_shed(0.14, 0.42, 0.66, 0.86, nl=3, door=True),
            box(0.42, 0.46, 0.62, 0.66, 11, 6, BM_WALL, BM_ROOF),
            cone(0.84, 0.3, 0.1, 7, c="#d6c9a4"),
            *conveyor((0.9, 0.5, 1.5), (0.64, 0.5, 15.5)),
            *blocks(0.74, 0.74, BRICK),
            *blocks(0.74, 0.86),
        ]
    if t == 2:
        return [
            *[bm_silo(u, 0.18) for u in (0.14, 0.29, 0.44, 0.59)],
            *bm_shed(0.08, 0.4, 0.66, 0.92, nl=4, door=True),
            box(0.4, 0.46, 0.62, 0.68, 11, 6, BM_WALL, BM_ROOF),
            cone(0.84, 0.2, 0.1, 7, c="#d6c9a4"),
            cone(0.86, 0.36, 0.08, 5.5, c="#a9a59b"),
            *conveyor((0.9, 0.5, 1.5), (0.64, 0.5, 15.5)),
            *blocks(0.74, 0.74, BRICK, 3),
            *blocks(0.74, 0.86),
        ]
    if t == 3:
        return [
            *[bm_silo(u, 0.14) for u in (0.12, 0.27, 0.42)],
            *[bm_silo(u, 0.3) for u in (0.12, 0.27)],
            *bm_shed(0.54, 0.06, 0.94, 0.34, nl=2),  # 焼成の建屋
            *bm_shed(0.06, 0.46, 0.66, 0.94, nl=4, door=True),
            box(0.38, 0.52, 0.62, 0.74, 11, 6, BM_WALL, BM_ROOF),
            cone(0.84, 0.44, 0.07, 5, c="#d6c9a4"),
            *conveyor((0.9, 0.56, 1.5), (0.64, 0.56, 15.5)),
            *blocks(0.74, 0.78, BRICK, 3),
            *blocks(0.74, 0.89, n=3),
        ]
    return [
        *[bm_silo(u, v) for v in (0.12, 0.28) for u in (0.1, 0.25, 0.4)],
        *bm_shed(0.52, 0.04, 0.96, 0.34, nl=3, door=True),
        *bm_shed(0.04, 0.46, 0.66, 0.96, nl=5, door=True),
        box(0.14, 0.52, 0.38, 0.74, 11, 6, BM_WALL, BM_ROOF),
        box(0.42, 0.52, 0.62, 0.74, 11, 6, BM_WALL, BM_ROOF),
        cone(0.84, 0.44, 0.07, 5, c="#d6c9a4"),
        *conveyor((0.9, 0.56, 1.5), (0.64, 0.56, 15.5)),
        *blocks(0.72, 0.76, BRICK, 3),
        *blocks(0.84, 0.82, BRICK, 2),
        *blocks(0.72, 0.88, n=3),
    ]


# ---- 機械工場 ----
def mach_hall(u0, v0, u1, v1, n, h=13, nl=4, door=0):
    """切妻の屋根が並ぶ組立の建屋。左の面に窓を少し、右の面は棟ごとに窓 1 つ。
    右の面の door 番目の棟は搬入口にする。"""
    w = (v1 - v0) / n
    out = [
        box(u0, v0, u1, v1, 0, h, WALL),
        *[gable(u0, v0 + i * w, u1, v0 + (i + 1) * w, h, 7, "u", ROOF_STEEL) for i in range(n)],
        *wall_panes(u0, v0, u1, v1, 5.5, 3.6, nl, 0),
    ]
    for i in range(n):
        mid = v0 + (i + 0.5) * w
        if i == door:
            out += door_r(u1, mid - w * 0.32, mid + w * 0.32, 0, 8, DARK)
        else:
            out += door_r(u1, mid - 0.028, mid + 0.028, 5.5, 3.6, WIN)
    return out


def gantry_crane(u0, u1, v0, v1, h=13):
    """門形のクレーン: v の向きに渡る梁を 2 組の脚で支え、黄色い巻き上げ機を 1 つ。"""
    legs = [
        box(u - 0.008, v - 0.008, u + 0.008, v + 0.008, 0, h, IRON)
        for u in (u0, u1)
        for v in (v0, v1)
    ]
    um = (u0 + u1) / 2
    vm = (v0 + v1) / 2
    return [
        *legs,
        *[box(u - 0.012, v0 - 0.012, u + 0.012, v1 + 0.012, h, 1.4, IRON) for u in (u0, u1)],
        # 梁を渡る桁と巻き上げ機は、脚・梁との前後が循環しないよう後の段で描く
        *tiered(
            2,
            box(um - 0.02, vm - 0.015, um + 0.02, vm + 0.015, h - 3.5, 3.5, COAL),
            box(u0 - 0.012, vm - 0.02, u1 + 0.012, vm + 0.02, h + 1.4, 1.6, YELLOW),
        ),
    ]


def steel_stock(u, v, n=2):
    """積んだ鋼材（板と棒）。"""
    return [box(u, v, u + 0.14, v + 0.07, 1.6 * k, 1.6, METAL, "#c9ced3") for k in range(n)]


def machinery_plant(t):
    if t == 1:
        return [
            *brick_chimney(0.2, 0.18, 36),
            *mach_hall(0.12, 0.3, 0.88, 0.88, 4, door=2),
        ]
    if t == 2:
        return [
            *brick_chimney(0.16, 0.12, 36),
            *steel_stock(0.5, 0.08, 3),
            *steel_stock(0.7, 0.08, 2),
            *mach_hall(0.06, 0.24, 0.94, 0.94, 5, nl=5, door=3),
        ]
    if t == 3:
        return [
            *brick_chimney(0.12, 0.12, 36),
            *mach_hall(0.3, 0.05, 0.66, 0.37, 2, nl=2, door=9),
            *mach_hall(0.06, 0.42, 0.66, 0.94, 4, nl=4, door=2),
            *steel_stock(0.76, 0.12, 2),
            *steel_stock(0.76, 0.26, 3),
            *gantry_crane(0.74, 0.92, 0.46, 0.92),
            *steel_stock(0.76, 0.52, 2),
            *steel_stock(0.76, 0.76, 3),
        ]
    return [
        *brick_chimney(0.1, 0.1, 36),
        *brick_chimney(0.1, 0.26, 36),
        *mach_hall(0.22, 0.04, 0.68, 0.38, 3, nl=3, door=9),
        *mach_hall(0.04, 0.44, 0.68, 0.96, 4, nl=5, door=2),
        *steel_stock(0.77, 0.08, 3),
        *steel_stock(0.77, 0.2, 2),
        *steel_stock(0.77, 0.32, 3),
        *gantry_crane(0.75, 0.94, 0.48, 0.94),
        *steel_stock(0.77, 0.54, 3),
        *steel_stock(0.77, 0.8, 2),
    ]


# ---- 自動車部品工場 ----
def ap_hall(u0, v0, u1, v1, n, h=12, nl=3):
    w = (v1 - v0) / n
    return [
        box(u0, v0, u1, v1, 1, h, WALL),
        *[
            p
            for i in range(n)
            for p in sawtooth(
                u0, v0 + i * w, u1, v0 + (i + 1) * w, h + 1, 7, "u", PARTS_BLUE, GLASS, WALL
            )
        ],
        *pane_row("v", v1, u0 + 0.05, u1 - 0.05, [5.5], 3.6, nl, 0.055, WIN),
        *pane_row("u", u1, v0, v1, [5.5], 3.6, n, 0.05, WIN),
    ]


def tires(pts):
    return [cylinder(u, v, 0.04, 1 + 1.8 * k, 1.5, c=TIRE) for u, v, n in pts for k in range(n)]


def auto_parts_plant(t):
    van = [
        box(0.72, 0.16, 0.86, 0.4, 1, 9, WHITE, "#dfe3e8"),
        box(0.86, 0.2, 0.92, 0.36, 1, 6, PARTS_BLUE, GLASS2),
    ]
    if t == 1:
        return [
            pad(),
            *ap_hall(0.1, 0.1, 0.62, 0.9, 4),
            *van,
            *tires(((0.72, 0.58, 4), (0.82, 0.58, 3), (0.72, 0.7, 3), (0.82, 0.7, 2))),
            *[box(u, 0.8, u + 0.08, 0.88, 1, 4, WOOD) for u in (0.68, 0.78)],
            box(0.68, 0.8, 0.76, 0.88, 5, 4, WOOD),
        ]
    if t == 2:
        return [
            pad(),
            *ap_hall(0.06, 0.06, 0.66, 0.94, 5, nl=4),
            *[box(0.74, v, 0.9, v + 0.2, 1, 8, WHITE, "#dfe3e8") for v in (0.1, 0.36)],
            *tires(((0.74, 0.66, 4), (0.84, 0.66, 3), (0.74, 0.78, 3), (0.84, 0.78, 2))),
            *[box(u, 0.88, u + 0.08, 0.95, 1, 4, WOOD) for u in (0.72, 0.82)],
        ]
    if t == 3:
        return [
            pad(),
            *ap_hall(0.06, 0.06, 0.6, 0.94, 5, nl=4),
            *ap_hall(0.66, 0.06, 0.94, 0.5, 2, nl=2),
            box(0.7, 0.58, 0.84, 0.8, 1, 8, WHITE, "#dfe3e8"),
            *tires(((0.9, 0.62, 4), (0.9, 0.74, 3), (0.74, 0.88, 3), (0.86, 0.88, 2))),
        ]
    return [
        pad(),
        *ap_hall(0.04, 0.04, 0.6, 0.96, 6, nl=4),
        *ap_hall(0.66, 0.04, 0.96, 0.64, 3, nl=2),
        box(0.68, 0.72, 0.82, 0.94, 1, 8, WHITE, "#dfe3e8"),
        *tires(((0.9, 0.76, 4), (0.9, 0.88, 3))),
    ]


# ---- 自動車工場 ----
def auto_hall(u0, v0, u1, v1, h=16, nl=4, nr=3, lights=3):
    """組立の大きな建屋: 青い屋根に明かり取りの帯、壁に少しの窓。"""
    dv = (v1 - v0 - 0.08) / lights
    return [
        box(u0, v0, u1, v1, 1, h, WALL, AUTO_ROOF),
        *[
            box(u0 + 0.06, v0 + 0.05 + i * dv, u1 - 0.03, v0 + 0.09 + i * dv, h + 1, 1.5, GLASS)
            for i in range(lights)
        ],
        *wall_panes(u0, v0, u1, v1, 7.5, 3.6, nl, nr),
    ]


def auto_cars(us, vs):
    return [
        p
        for i, u in enumerate(us)
        for j, v in enumerate(vs)
        for p in car(u, v, CAR_COLORS[(i * 2 + j) % len(CAR_COLORS)], 1)
    ]


def auto_office(u0, v0, u1, v1, h=12):
    return [box(u0, v0, u1, v1, 1, h, GLASS, WHITE)]


def automobile_plant(t):
    if t == 1:
        return [
            pad(),
            *auto_hall(0.08, 0.08, 0.92, 0.54),
            *auto_office(0.1, 0.62, 0.3, 0.9),
            *auto_cars((0.4, 0.52, 0.64, 0.76), (0.62, 0.72, 0.82)),
        ]
    if t == 2:
        return [
            pad(),
            *auto_hall(0.06, 0.06, 0.94, 0.6, nl=5, lights=4),
            *auto_office(0.08, 0.66, 0.3, 0.92),
            *auto_cars((0.38, 0.5, 0.62, 0.74, 0.84), (0.68, 0.78, 0.88)),
        ]
    if t == 3:
        return [
            pad(),
            *auto_hall(0.06, 0.06, 0.94, 0.5, nl=5, lights=3),
            *auto_hall(0.4, 0.56, 0.7, 0.94, 11, nl=2, nr=3, lights=2),  # 塗装の建屋
            *auto_office(0.08, 0.6, 0.34, 0.94),
            *auto_cars((0.75, 0.86), (0.56, 0.65, 0.74, 0.83, 0.92)),
        ]
    return [
        pad(),
        *auto_hall(0.04, 0.04, 0.96, 0.44, nl=6, lights=3),
        *auto_hall(0.34, 0.5, 0.72, 0.96, 12, nl=3, nr=3, lights=3),
        *auto_hall(0.04, 0.5, 0.3, 0.72, 10, nl=2, nr=0, lights=1),
        *auto_office(0.04, 0.76, 0.3, 0.96),
        *auto_cars((0.76, 0.87), (0.5, 0.58, 0.66, 0.74, 0.82, 0.9)),
    ]


# ---- 銅の精錬所 ----
def cu_hall(u0, v0, u1, v1, h=14, nl=4, nr=0, door=True):
    out = [
        box(u0, v0, u1, v1, 0.5, h, CONCRETE, "#cfc7b9"),
        gable(u0, v0, u1, v1, h + 0.5, 5, "u", COPPER_ROOF, CONCRETE),
        *pane_row("v", v1, u0 + (0.16 if door else 0.05), u1 - 0.05, [8], 3.6, nl, 0.05, GLASS),
    ]
    if nr:
        out += pane_row("u", u1, v0 + 0.05, v1 - 0.05, [8], 3.6, nr, 0.05, GLASS)
    if door:
        out += door_l(v1, u0 + 0.04, u0 + 0.14, 0.5, 7, COAL)
    return out


def cu_stack(u, v, h=34):
    return [
        box(u - 0.08, v - 0.08, u + 0.08, v + 0.08, 0.5, 4, CONCRETE, STONE),
        cylinder(u, v, 0.065, 4.5, h, r_top=0.05, c="#8f8a82", cap_c=COAL),
    ]


def cu_ingots(pts):
    return [
        p
        for u, v in pts
        for p in (
            box(u, v, u + 0.15, v + 0.07, 0.5, 2.2, COPPER_ROOF, "#d49a72"),
            box(u + 0.01, v + 0.005, u + 0.14, v + 0.065, 2.7, 2.2, COPPER_ROOF, "#d49a72"),
        )
    ]


def cu_furnace(u, v, r=0.12):
    return cylinder(u, v, r, 0.5, 11, cap="dome", c=IRON, cap_c=COPPER_ROOF)


def copper_smelter(t):
    if t == 1:
        return [
            *mpad(),
            *cu_hall(0.12, 0.2, 0.55, 0.72, nr=4),
            *cu_stack(0.8, 0.22),
            cu_furnace(0.74, 0.55, 0.13),
            *cu_ingots(((0.12, 0.8), (0.3, 0.8), (0.12, 0.89), (0.3, 0.89))),
            cone(0.74, 0.86, 0.1, 6, 0.5, "#5a4a42"),
        ]
    if t == 2:
        return [
            *mpad(),
            *cu_hall(0.08, 0.14, 0.6, 0.74, nr=5),
            *cu_stack(0.8, 0.2),
            cu_furnace(0.78, 0.5),
            cu_furnace(0.78, 0.76),
            *cu_ingots(((0.1, 0.82), (0.28, 0.82), (0.1, 0.9), (0.28, 0.9))),
        ]
    if t == 3:
        return [
            *mpad(),
            *cu_hall(0.06, 0.08, 0.58, 0.44, nr=3),
            *cu_hall(0.06, 0.5, 0.58, 0.82, nr=3),
            *cu_stack(0.8, 0.16),
            cu_furnace(0.78, 0.44),
            cu_furnace(0.78, 0.7),
            *cu_ingots(((0.08, 0.87), (0.26, 0.87), (0.44, 0.87))),
            cone(0.8, 0.9, 0.08, 5, 0.5, "#5a4a42"),
        ]
    return [
        *mpad(),
        *cu_hall(0.04, 0.05, 0.56, 0.36, nr=3),
        *cu_hall(0.04, 0.4, 0.56, 0.68, nr=3),
        *cu_hall(0.04, 0.72, 0.4, 0.96, nl=2, nr=2, door=False),
        *cu_stack(0.68, 0.14),
        *cu_stack(0.88, 0.14),
        cu_furnace(0.72, 0.4, 0.11),
        cu_furnace(0.72, 0.64, 0.11),
        cu_furnace(0.9, 0.52, 0.09),
        *cu_ingots(((0.46, 0.8), (0.64, 0.8), (0.46, 0.89), (0.64, 0.89), (0.82, 0.84))),
    ]


# ---- ミサイル工場 ----
def ms_hall(u0, v0, u1, v1, h=24, door=True, nl=4, nr=0):
    out = [
        box(u0, v0, u1, v1, 0.5, h, MILITARY, MILITARY_DARK),
        gable(u0, v0, u1, v1, h + 0.5, 3, "v", MILITARY_DARK, MILITARY),
        *pane_row("v", v1, u0 + 0.04, u1 - 0.04, [h * 0.7], 3.6, nl, 0.05, GLASS),
    ]
    if nr:
        out += pane_row("u", u1, v0 + 0.04, v1 - 0.04, [h * 0.7], 3.6, nr, 0.05, GLASS)
    if door:
        out += pane_row("v", v1, u0 + 0.1, u0 + 0.3, [0.5], h * 0.62, 1, 0.16, COAL)
    return out


def ms_shop(u0, v0, u1, v1, h=9, nl=3, nr=0):
    """背の低い部品の建屋・倉庫。"""
    return [
        box(u0, v0, u1, v1, 0.5, h, MILITARY, MILITARY_DARK),
        *wall_panes(u0, v0, u1, v1, 4.5, 3, nl, nr, GLASS),
    ]


def missile_plant(t):
    if t == 1:
        return [
            *mpad(),
            *ms_hall(0.1, 0.14, 0.5, 0.72, nr=5),
            box(0.58, 0.3, 0.92, 0.8, 0.5, 1.0, CONCRETE, PAVEMENT),
            *gantry_tower(0.82, 0.38, 30),
            *standing_missile(0.68, 0.66, 1.5, 22),
        ]
    if t == 2:
        return [
            *mpad(),
            *ms_hall(0.06, 0.1, 0.5, 0.74, nr=5),
            *ms_shop(0.56, 0.08, 0.92, 0.3),
            box(0.56, 0.36, 0.94, 0.9, 0.5, 1.0, CONCRETE, PAVEMENT),
            *gantry_tower(0.84, 0.46, 30),
            *standing_missile(0.66, 0.6, 1.5, 22),
            *standing_missile(0.7, 0.82, 1.5, 22),
        ]
    if t == 3:
        return [
            *mpad(),
            *ms_hall(0.06, 0.06, 0.46, 0.6, nr=4),
            *ms_shop(0.06, 0.66, 0.46, 0.94),
            *ms_shop(0.52, 0.06, 0.94, 0.3),
            box(0.52, 0.36, 0.94, 0.94, 0.5, 1.0, CONCRETE, PAVEMENT),
            *gantry_tower(0.86, 0.46, 30),
            *standing_missile(0.6, 0.5, 1.5, 22),
            *standing_missile(0.66, 0.82, 1.5, 22),
        ]
    return [
        *mpad(),
        *ms_hall(0.04, 0.04, 0.44, 0.52, nr=4),
        *ms_shop(0.04, 0.58, 0.44, 0.76),
        *ms_shop(0.04, 0.8, 0.44, 0.96, 7, 3),
        *ms_shop(0.5, 0.04, 0.96, 0.3, nl=4),
        box(0.5, 0.36, 0.96, 0.96, 0.5, 1.0, CONCRETE, PAVEMENT),
        *gantry_tower(0.88, 0.44, 30),
        *standing_missile(0.58, 0.46, 1.5, 22),
        *standing_missile(0.62, 0.84, 1.5, 22),
        *standing_missile(0.86, 0.8, 1.5, 22),
    ]


# ==== 鉱山: 背の高いやぐらをやめ、岩のふもとの坑口・軌道と鉱車・低い巻き上げやぐら ====
BALLAST = "#8d8371"


def sheave(u, v, z, r=3.0, c=IRON):
    """巻き上げの滑車（v = 一定の面に立つ輪と、軸）。"""
    return [
        *ring_plane("v", v, u, z, r, r - 1.0, c, 14),
        px_poly("v", v, u, z, [(-0.7, -0.7), (0.7, -0.7), (0.7, 0.7), (-0.7, 0.7)], c, 1),
    ]


def mine(ore=COAL, drums=False):
    rail = [
        patch([(0.54, 0.5), (0.62, 0.5), (0.62, 0.94), (0.54, 0.94)], BALLAST),
        *[box(u, 0.5, u + 0.008, 0.94, 0, 0.5, IRON) for u in (0.556, 0.596)],
    ]
    carts = [
        p
        for v in (0.58, 0.69)
        for p in (
            box(0.548, v, 0.612, v + 0.085, 0.5, 2.6, IRON),
            box(0.556, v + 0.008, 0.604, v + 0.077, 3.1, 1.2, ore),
        )
    ]
    out = [
        peak(
            0.72, 0.24, 18, 0.27, [1, 0.72, 1.05, 0.78, 1, 0.82, 0.95], MOUNTAIN_ROCK, (0.02, -0.02)
        ),
        # 坑口: 岩のふもとに木の枠
        box(0.48, 0.38, 0.68, 0.5, 0, 9, ROCK, "#aa9c88"),
        plane_poly("v", 0.5, [(0.5, 0), (0.66, 0), (0.66, 8), (0.5, 8)], WOOD),
        plane_poly("v", 0.5, [(0.525, 0), (0.635, 0), (0.635, 6.4), (0.525, 6.4)], COAL, 1),
        *tiered(0, *rail),
        *carts,
        # 立て坑の低いやぐらと滑車、巻き上げ機の小屋
        box(0.16, 0.2, 0.36, 0.4, 0, 1.5, CONCRETE, PAVEMENT),
        merged([*derrick(0.26, 0.3, 0.085, 16), *sheave(0.26, 0.3, 21.2)], 1.5),
        *tiered(2, strut((0.26, 0.3, 21), (0.2, 0.6, 9), 0.6, IRON)),
        *house(0.08, 0.56, 0.3, 0.74, 6, 4, "u", WALL, ROOF_SLATE),
        *door_r(0.3, 0.61, 0.69, 0, 4.2, DARK),
        *pane_row("v", 0.74, 0.12, 0.26, [2.4], 2.6, 2, 0.04, WIN),
        # 掘り出した鉱石の山
        cone(0.85, 0.62, 0.12, 8.5, c=ore),
        cone(0.8, 0.86, 0.08, 5.5, c=ore),
    ]
    if drums:
        out += [cylinder(0.42, v, 0.025, 0, 4, c=YELLOW) for v in (0.66, 0.73, 0.8)]
    return out


# ==== 火力発電所: ボイラー・タービン建屋・帯の入った煙突・石炭のコンベヤ・変圧器 ====
# 規模はボイラーの基数で表す（背は変えない）
TP_BAND = "#a3a9b0"


def tp_boiler(u0, v0, u1, v1, h=26):
    """ボイラー棟: 鋼板張りの背の高い箱。
    軒の下に明るい帯、足元に細い通気の口、屋上に小さな機械室。"""
    um = (u0 + u1) / 2
    return [
        box(u0, v0, u1, v1, 0, h, TP_WALL, DARK),
        *pane_row("v", v1, u0, u1, [h - 6], 2.4, 1, u1 - u0, TP_BAND),
        *pane_row("u", u1, v0, v1, [h - 6], 2.4, 1, v1 - v0, TP_BAND),
        *pane_row("v", v1, u0 + 0.03, u1 - 0.03, [3], 11, 3, 0.022, COAL),
        *pane_row("u", u1, v0 + 0.04, v1 - 0.04, [3], 11, 3, 0.022, COAL),
        box(um - 0.06, v0 + 0.05, um + 0.06, v0 + 0.17, h, 3.5, TP_WALL, DARK),
    ]


def tp_hall(u0, v0, u1, v1, h=12):
    """タービン建屋: 低く長い箱に、横に並ぶ窓と搬入口。"""
    n = max(3, round((u1 - u0) / 0.11))
    return [
        box(u0, v0, u1, v1, 0, h, WALL, TP_ROOF),
        *pane_row("v", v1, u0 + 0.04, u1 - 0.04, [6], 3.4, n, 0.07, WIN),
        *pane_row("u", u1, v0 + 0.03, v1 - 0.03, [0], 7.5, 1, min(0.1, v1 - v0 - 0.06), DARK),
        box(u0 + 0.05, v0 + 0.05, u1 - 0.05, v0 + 0.09, h, 1.4, METAL),
    ]


def tp_stack(u, v, h=44):
    """コンクリートの煙突: 少しすぼまり、上のほうに赤の帯を 2 本。"""
    segs = (
        (0, 28, WHITE),
        (28, 4, RED),
        (32, 4, WHITE),
        (36, 4, RED),
        (40, 3, WHITE),
        (43, 1.2, COAL),
    )
    r0, r1 = 0.05, 0.036

    def r(z):
        return r0 + (r1 - r0) * z / h

    return [
        box(u - 0.065, v - 0.065, u + 0.065, v + 0.065, 0, 2.5, CONCRETE, STONE),
        *[cylinder(u, v, r(z), z + 2.5, dz, r_top=r(z + dz), c=c) for z, dz, c in segs],
    ]


def transformers(u, v, n=2, gantry=True):
    """変圧器の列と、送り出しの門形の鉄構。"""
    out = []
    for i in range(n):
        a = u + i * 0.1
        out += [
            box(a, v, a + 0.07, v + 0.09, 0, 4, DARK, "#6b7078"),
            *[cylinder(a + 0.035, v + 0.02 + k * 0.025, 0.006, 4, 2.4, c=WHITE) for k in range(3)],
        ]
    if gantry:
        w = n * 0.1
        out += [
            *[
                box(a - 0.006, v + 0.2, a + 0.006, v + 0.212, 0, 12, METAL)
                for a in (u, u + w - 0.03)
            ],
            box(u - 0.006, v + 0.2, u + w - 0.024, v + 0.212, 12, 1, METAL),
        ]
    return out


def thermal_power_plant(t, fuel=False):
    n = t  # ボイラーの基数
    bw = {1: 0.28, 2: 0.24, 3: 0.2, 4: 0.17}[t]
    gap = 0.025
    u_first = {1: 0.1, 2: 0.07, 3: 0.05, 4: 0.04}[t]
    u_end = u_first + n * bw + (n - 1) * gap
    boilers = [
        p
        for i in range(n)
        for p in tp_boiler(u_first + i * (bw + gap), 0.08, u_first + i * (bw + gap) + bw, 0.38)
    ]
    # 石炭を運ぶ通路（ボイラーの屋上を渡る細い箱）
    gallery = (
        [box(u_first + 0.02, 0.3, u_end - 0.02, 0.35, 26, 2.2, TP_BAND, DARK)] if n > 1 else []
    )
    hall = tp_hall(u_first, 0.42, max(u_end, 0.6), 0.6)
    stacks_at = {
        1: ((0.66, 0.2),),
        2: ((0.74, 0.16),),
        3: ((0.82, 0.12), (0.92, 0.26)),
        4: ((0.86, 0.1), (0.92, 0.26)),
    }[t]
    stacks = [p for u, v in stacks_at for p in tp_stack(u, v)]
    duct = [box(u_end, 0.18, stacks_at[0][0] - 0.066, 0.25, 9, 4, TP_BAND, DARK)]
    uc = u_first + 0.09  # コンベヤの位置
    if fuel:
        tanks = {
            1: ((0.2, 0.8),),
            2: ((0.18, 0.8), (0.4, 0.82)),
            3: ((0.16, 0.8), (0.36, 0.82), (0.56, 0.82)),
            4: ((0.14, 0.78), (0.32, 0.84), (0.5, 0.78), (0.66, 0.86)),
        }[t]
        yard = [
            *[cylinder(u, v, 0.08, 0, 9, c=WHITE, cap_c="#cfcac0") for u, v in tanks],
            box(uc - 0.012, 0.6, uc + 0.012, tanks[0][1] - 0.08, 0, 1.6, METAL),
        ]
    else:
        piles = {
            1: ((0.34, 0.82, 0.14),),
            2: ((0.3, 0.8, 0.14), (0.52, 0.84, 0.11)),
            3: ((0.28, 0.8, 0.14), (0.5, 0.84, 0.12), (0.68, 0.8, 0.09)),
            4: ((0.26, 0.8, 0.14), (0.46, 0.84, 0.12), (0.64, 0.8, 0.11)),
        }[t]
        yard = [
            *[cone(u, v, r, r * 62, c=COAL) for u, v, r in piles],
            box(uc - 0.03, 0.88, uc + 0.03, 0.95, 0, 3, METAL, DARK),
            *tiered(2, strut((uc, 0.9, 3), (uc, 0.385, 23.5), 1.5, DARK)),
        ]
    tu = {1: 0.74, 2: 0.74, 3: 0.78, 4: 0.8}[t]
    return [
        *boilers,
        *gallery,
        *hall,
        *stacks,
        *duct,
        *yard,
        *transformers(tu, 0.56 if t < 3 else 0.5, 2 if t < 4 else 2),
    ]


# ==== 製油所: 塔の高さは規模で変えない。規模はタンク・塔の本数・球形タンク・配管の架台で表す ====
def lpg_sphere(u, v, r=4.2):
    """球形のガスタンク: 4 本の脚の上の白い球。"""
    d = r / 45
    return [
        *[
            box(u + a - 0.006, v + b - 0.006, u + a + 0.006, v + b + 0.006, 1, 3.4, METAL)
            for a, b in ((-d, -d), (d, -d), (-d, d), (d, d))
        ],
        globe(u, v, 2.6, r, c=WHITE, line="#cfcac0"),
    ]


def pipe_rack(u0, u1, v, z=6):
    """配管の架台: 門形の脚の上を u の向きに渡る 2 本の管。"""
    n = max(2, round((u1 - u0) / 0.16) + 1)
    out = []
    for i in range(n):
        u = u0 + (u1 - u0) * i / (n - 1)
        out += [box(u - 0.006, b, u + 0.006, b + 0.012, 1, z - 1, IRON) for b in (v, v + 0.05)]
    out += [
        box(u0, v + 0.004, u1, v + 0.022, z, 1.1, METAL),
        box(u0, v + 0.036, u1, v + 0.054, z, 1.1, REF_GREEN),
    ]
    return [merged(out)]


def ref_unit(u0, v0, u1, v1, h=15):
    """加工の装置の建屋: 2 段の箱と、壁の小さな窓。"""
    return [
        box(u0, v0, u1, v1, 1, h, REF_GREEN, DARK),
        box(u0 + 0.04, v0 + 0.04, u1 - 0.04, v1 - 0.04, h + 1, 5, REF_GREEN, DARK),
        *wall_panes(u0, v0, u1, v1, 7, 3, 2, 2, GLASS),
    ]


def refinery(t):
    flare1 = flare(0.88, 0.1, 44)
    if t == 1:
        return [
            box(0.06, 0.06, 0.94, 0.94, 0, 1, CONCRETE, PAVEMENT),
            *column(0.2, 0.24, 0.05, 44),
            *column(0.36, 0.15, 0.04, 36),
            *column(0.15, 0.44, 0.035, 28),
            *ref_unit(0.46, 0.12, 0.72, 0.4),
            *pipe_rack(0.22, 0.62, 0.5),
            *flare1,
            *[ftank(u, v) for u, v in ((0.3, 0.78), (0.62, 0.8), (0.82, 0.56))],
        ]
    if t == 2:
        return [
            pad(),
            *column(0.16, 0.22, 0.05, 44),
            *column(0.32, 0.14, 0.04, 36),
            *column(0.12, 0.42, 0.035, 28),
            *column(0.44, 0.1, 0.035, 30),
            *ref_unit(0.5, 0.16, 0.76, 0.44),
            *pipe_rack(0.2, 0.7, 0.5),
            *flare1,
            *[ftank(u, v) for u, v in ((0.2, 0.78), (0.46, 0.82), (0.72, 0.82), (0.84, 0.58))],
        ]
    if t == 3:
        return [
            pad(),
            *column(0.14, 0.2, 0.05, 44),
            *column(0.29, 0.12, 0.045, 40),
            *column(0.1, 0.4, 0.04, 32),
            *column(0.43, 0.08, 0.035, 30),
            *column(0.28, 0.3, 0.035, 26),
            *ref_unit(0.52, 0.14, 0.78, 0.42),
            *pipe_rack(0.14, 0.86, 0.48),
            *flare1,
            *lpg_sphere(0.9, 0.34),
            *[
                ftank(u, v, 0.1)
                for u, v in (
                    (0.16, 0.68),
                    (0.16, 0.88),
                    (0.38, 0.72),
                    (0.38, 0.9),
                    (0.6, 0.76),
                    (0.82, 0.76),
                )
            ],
        ]
    return [
        pad(),
        *column(0.12, 0.18, 0.05, 44),
        *column(0.26, 0.1, 0.045, 40),
        *column(0.08, 0.36, 0.04, 34),
        *column(0.4, 0.08, 0.04, 36),
        *column(0.25, 0.28, 0.035, 28),
        *column(0.52, 0.07, 0.035, 30),
        *ref_unit(0.5, 0.18, 0.76, 0.44),
        *pipe_rack(0.1, 0.8, 0.5),
        *flare1,
        *lpg_sphere(0.86, 0.36),
        *lpg_sphere(0.86, 0.56),
        *[ftank(u, v, 0.09, 11) for u in (0.14, 0.34, 0.54) for v in (0.68, 0.87)],
        ftank(0.78, 0.84, 0.09, 11),
    ]


# ==== 製鉄所: 鉄骨のやぐらに納まった高炉・斜めの装入コンベヤ・熱風炉・近代的な圧延の建屋 ====
SM_WALL = "#b88672"  # 建屋の鋼板の壁（鉄さびで少し赤茶けた色）
SM_BLUE = "#6f4336"  # 壁の帯（濃いさび色）
SM_ROOF = "#7d5145"  # 建屋の屋根（さびた鋼板）
SM_FRAME = "#5a6068"
GLOW = "#f08a24"  # 溶けた鉄の光（派手な色はこの 1 か所）


def sm_blast_furnace(u, v, bridge=(-0.06, 0.4), catcher=(0.25, -0.1)):
    """高炉: 鋳床の建屋の上に、床ごとに区切られた鉄骨のやぐらと、中のすぼまる炉体。
    bridge は装入コンベヤの足元（炉からのずれ）、
    catcher は除じん器（炉からのずれ。None なら描かない）。"""
    a = 0.135  # やぐらの半分の幅
    levels = (8, 17, 26, 35)  # 床の高さ

    def rad(z):
        return 0.115 - 0.05 * (z - 8) / 27

    def post(du, dv, z, z1):
        return box(
            u + du - 0.008, v + dv - 0.008, u + du + 0.008, v + dv + 0.008, z, z1 - z, SM_FRAME
        )

    out = [
        # 鋳床の建屋と、出銑口の光
        box(u - 0.17, v - 0.16, u + 0.17, v + 0.17, 0, 8, SM_WALL, SM_FRAME),
        *pane_row("v", v + 0.17, u - 0.13, u + 0.13, [0], 5, 1, 0.12, COAL),
        *pane_row("v", v + 0.17, u - 0.13, u + 0.13, [0.6], 2.2, 1, 0.07, GLOW),
        *pane_row("u", u + 0.17, v - 0.12, v + 0.13, [3], 3, 2, 0.05, WIN),
    ]
    c = a - 0.008
    for k, z in enumerate(levels[:-1]):
        z1 = levels[k + 1]
        # 1 階ぶん: 床、左右の柱、炉体、手前の柱の順（書いた順に描く）
        out.append(
            merged(
                [
                    box(u - a, v - a, u + a, v + a, z, 0.8, SM_FRAME, METAL),
                    post(-c, c, z + 0.8, z1),
                    post(c, -c, z + 0.8, z1),
                    cylinder(u, v, rad(z), z + 0.8, z1 - z - 0.8, r_top=rad(z1), c=RUST),
                    post(c, c, z + 0.8, z1),
                ],
                z,
            )
        )
    zt = levels[-1]
    out += [
        box(u - a, v - a, u + a, v + a, zt, 0.8, SM_FRAME, METAL),
        cylinder(u, v, 0.05, zt + 0.8, 5, c=IRON),
        box(u - 0.06, v - 0.06, u + 0.06, v + 0.06, zt + 5.8, 2.2, SM_FRAME, METAL),
        # 装入コンベヤ（足元の受け口から炉頂へ）
        box(
            u + bridge[0] - 0.04,
            v + bridge[1] - 0.04,
            u + bridge[0] + 0.04,
            v + bridge[1] + 0.04,
            0,
            3.5,
            SM_WALL,
            SM_FRAME,
        ),
        *tiered(
            2,
            strut(
                (u + bridge[0], v + bridge[1], 3),
                (u + (a if bridge[0] > a else 0), v + (a if bridge[1] > a else 0), zt + 2.5),
                2.0,
                SM_FRAME,
            ),
        ),
    ]
    if catcher:
        cu, cv = u + catcher[0], v + catcher[1]
        out += [
            # 除じん器と、炉頂からの下り管
            merged(
                [
                    *[
                        box(cu + d - 0.006, cv - 0.006, cu + d + 0.006, cv + 0.006, 0, 3, SM_FRAME)
                        for d in (-0.03, 0.03)
                    ],
                    cylinder(cu, cv, 0.045, 3, 11, cap="dome", c=IRON),
                ]
            ),
            *tiered(2, strut((u, v, zt + 7), (cu, cv, 15), 1.7, IRON)),
        ]
    return out


def sm_stoves(pts, h=24):
    """熱風炉: 丸屋根の銀色の筒。"""
    return [cylinder(u, v, 0.055, 0, h, cap="dome", c=METAL) for u, v in pts]


def sm_stack(u, v, h=40):
    return [
        cylinder(u, v, 0.034, 0, h, r_top=0.026, c=WHITE),
        cylinder(u, v, 0.027, h, 1.4, c=COAL),
    ]


def sm_mill(u0, v0, u1, v1, h=13, along="v"):
    """圧延の建屋: 鋼板張りの長い建屋。ゆるい切妻の屋根と棟の換気、青い帯、少しの窓、端に搬入口。"""
    out = [
        box(u0, v0, u1, v1, 0, h, SM_WALL),
        gable(u0, v0, u1, v1, h, 3.5, along, SM_ROOF, SM_WALL),
        *pane_row("v", v1, u0, u1, [h - 3.2], 1.8, 1, u1 - u0, SM_BLUE),
        *pane_row("u", u1, v0, v1, [h - 3.2], 1.8, 1, v1 - v0, SM_BLUE),
    ]
    if along == "v":
        um = (u0 + u1) / 2
        out += [
            box(um - 0.03, v0 + 0.04, um + 0.03, v1 - 0.04, h + 3.4, 1.4, METAL, "#c9ced3"),
            *pane_row(
                "u", u1, v0 + 0.05, v1 - 0.05, [4], 3, max(2, round((v1 - v0) / 0.13)), 0.055, WIN
            ),
            *door_l(v1, um - 0.07, um + 0.07, 0, 7.5, DARK),
        ]
    else:
        vm = (v0 + v1) / 2
        out += [
            box(u0 + 0.04, vm - 0.03, u1 - 0.04, vm + 0.03, h + 3.4, 1.4, METAL, "#c9ced3"),
            *pane_row(
                "v", v1, u0 + 0.05, u1 - 0.05, [4], 3, max(2, round((u1 - u0) / 0.13)), 0.055, WIN
            ),
            *door_r(u1, vm - 0.07, vm + 0.07, 0, 7.5, DARK),
        ]
    return out


def sm_coils(pts):
    """巻いた鋼板（コイル）。"""
    return [cylinder(u, v, 0.035, 0, 3.2, c=METAL, cap_c="#8f969c") for u, v in pts]


def steel_mill(t):
    if t == 1:
        return [
            *sm_stoves(((0.1, 0.14), (0.22, 0.14), (0.34, 0.14))),
            *sm_stack(0.45, 0.1),
            *sm_mill(0.6, 0.08, 0.92, 0.6),
            *sm_blast_furnace(0.3, 0.5),
            *sm_coils(((0.66, 0.74), (0.76, 0.74), (0.86, 0.74), (0.71, 0.86), (0.81, 0.86))),
        ]
    if t == 2:
        return [
            *sm_stoves(((0.08, 0.12), (0.2, 0.12), (0.32, 0.12))),
            *sm_stack(0.43, 0.08),
            *sm_mill(0.58, 0.06, 0.94, 0.7),
            *sm_blast_furnace(0.28, 0.48),
            *sm_coils(
                (
                    (0.62, 0.8),
                    (0.72, 0.8),
                    (0.82, 0.8),
                    (0.92, 0.8),
                    (0.67, 0.91),
                    (0.77, 0.91),
                    (0.87, 0.91),
                )
            ),
        ]
    if t == 3:
        return [
            *sm_stoves(((0.08, 0.08), (0.19, 0.08), (0.3, 0.08), (0.41, 0.08))),
            *sm_stack(0.52, 0.06),
            *sm_blast_furnace(0.21, 0.36, bridge=(-0.1, 0.42), catcher=None),
            *sm_blast_furnace(0.58, 0.36, bridge=(0.36, 0.1), catcher=None),
            *sm_mill(0.3, 0.64, 0.95, 0.94, along="u"),
            *sm_coils(((0.84, 0.28), (0.92, 0.2))),
        ]
    return [
        *sm_stoves(((0.07, 0.07), (0.17, 0.07), (0.27, 0.07), (0.37, 0.07), (0.47, 0.07))),
        *sm_stack(0.57, 0.05),
        *sm_stack(0.66, 0.05),
        *sm_blast_furnace(0.21, 0.34, bridge=(-0.1, 0.4), catcher=None),
        *sm_blast_furnace(0.58, 0.34, bridge=(0.36, 0.08), catcher=None),
        *sm_mill(0.26, 0.56, 0.96, 0.76, 12, along="u"),
        *sm_mill(0.26, 0.8, 0.96, 0.97, 10, along="u"),
        *sm_coils(((0.84, 0.24), (0.92, 0.16), (0.1, 0.9), (0.18, 0.84))),
    ]


# ==== 回収業者（鉄くずと都市鉱山。設計書 5 の FM-88）: 踏み固めた土の置き場に、さびたくずの山、
# 丸い磁石を吊るした荷役の機械、押しつぶした車の塊、くずを積んだコンテナ、計量台と小さな事務所。
# 土木業者（明るい砂利敷き・砂利の山・腕を下げた油圧ショベル）と見分けられるよう、地面とくずの山を
# 暗い色にし、機械は腕を高く上げて先から磁石を吊るす ====
SCRAP_GROUND = "#aaa08c"  # 置き場の踏み固めた土
SCRAP_GROUND_SIDE = "#8f8673"
SCRAP_RUST = "#8a5440"  # 鉄くずの山（さびた鉄）
SCRAP_DARK = "#5e5853"  # 黒っぽいくず（さびの少ない鉄・機械の部品）
SCRAP_COPPER = "#b5734a"  # 銅くずの山（銅線・銅管）
SCRAP_COPPER_DARK = "#7d5b45"  # 銅くずに混じる被覆やほかの金属
SCRAP_BIN = "#5f6e64"  # くずを入れるコンテナ（くすんだ緑）
# 押しつぶした車の塊（色はくすませる。派手な色は荷役の機械の黄色の 1 か所）
BALE_COLORS = ("#71805c", "#cdc8bb", "#8f7f5f", "#5d6166")  # 下の段
BALE_TOP_COLORS = ("#a3584b", "#5e7a99", "#cdc8bb")  # 上の段（よく見えるので色を分ける）
# くずの山の斜面に載る切れ端（鋼板・部品・塗った板）。山の手前の見える側に、斜面に沿って貼る
HEAP_BITS = ((-20, 0.55), (8, 0.78), (28, 0.42), (58, 0.68), (84, 0.5), (108, 0.8), (46, 0.88))
BIT_COLORS = ("#a3a8ad", "#4a4643", "#6f8297", "#c9c3b5")
COPPER_BIT_COLORS = ("#d6a070", "#5e4a3e", "#9fa5aa", "#e0b48a")


def heap_cone(u, v, r, h, z0, c, bits=()):
    """くずの山 1 つ: 円すいと、その斜面に沿って貼った切れ端（bits の色を順に使う）。
    切れ端は山の手前の見える側（真上から見て +u と +v の間）にだけ置く。"""
    heap = cone(u, v, r, h, z0, c)
    for k, (deg, t) in enumerate(HEAP_BITS if bits else ()):
        th, d, dt = math.radians(deg), 0.13 / t, 0.07  # 切れ端の幅は山の大きさに比べて決める
        corners = ((th - d, t - dt), (th + d, t - dt), (th + d, t + dt), (th - d, t + dt))
        pts = [
            iso(u + r * b * math.cos(a), v + r * b * math.sin(a), z0 + h * (1 - b))
            for a, b in corners
        ]
        # 円すいの右の面（手前の右）と左の面（手前の左）の境は、真上から見て +u と +v の真ん中
        heap.faces.append(Face("right" if deg < 45 else "left", bits[k % len(bits)], pts))
    return heap


def scrap_heap(u, v, r, h, copper=False, z0=0.8):
    """くずの山: 切れ端の載った大きな山と、右に寄せた低い黒っぽい山（でこぼこに見せる）。"""
    c, dark = (SCRAP_COPPER, SCRAP_COPPER_DARK) if copper else (SCRAP_RUST, SCRAP_DARK)
    return [
        heap_cone(u, v, r, h, z0, c, COPPER_BIT_COLORS if copper else BIT_COLORS),
        cone(u + r * 0.45, v - r * 0.4, r * 0.6, h * 0.6, z0, dark),
    ]


def scrap_bales(pts, copper=False, z0=0.8):
    """押しつぶした車の塊（銅は巻いた銅線の束）を 2 段に積む。pts は下の段の塊の奥の角で、
    1 つおきに上の段を載せる。"""
    if copper:
        coil = {"c": SCRAP_COPPER, "cap_c": "#c98d63"}
        return [
            *[cylinder(u + 0.035, v + 0.03, 0.03, z0, 2.2, **coil) for u, v in pts],
            *[cylinder(u + 0.035, v + 0.03, 0.03, z0 + 2.2, 2.2, **coil) for u, v in pts[1::2]],
        ]
    out = []
    for i, (u, v) in enumerate(pts):
        out.append(box(u, v, u + 0.07, v + 0.06, z0, 2.4, BALE_COLORS[i % len(BALE_COLORS)]))
    for i, (u, v) in enumerate(pts[1::2]):
        c = BALE_TOP_COLORS[i % len(BALE_TOP_COLORS)]
        out.append(box(u + 0.005, v + 0.005, u + 0.065, v + 0.055, z0 + 2.4, 2.4, c))
    return out


def scrap_bin(u, v, along="u", copper=False, z0=0.8):
    """くずを積んだ口の開いたコンテナ（上から見えるのは中のくず）。(u, v) は奥の角。"""
    du, dv = (0.17, 0.08) if along == "u" else (0.08, 0.17)
    load = SCRAP_COPPER if copper else SCRAP_RUST
    return [box(u, v, u + du, v + dv, z0, 3.0, SCRAP_BIN, load)]


def grapple(u, v, z):
    """つかみ具（花びらの形の爪）: 真ん中の筒と、下へ開いた 4 本の爪。奥の爪・筒・手前の爪の順に
    描く 1 つの形。z は爪の先の高さ。"""
    claws = {
        (du, dv): strut((u, v, z + 1.6), (u + du, v + dv, z), 0.9, IRON)
        for du, dv in ((-0.035, 0), (0, -0.035), (0.035, 0), (0, 0.035))
    }
    return merged(
        [
            claws[(-0.035, 0)],
            claws[(0, -0.035)],
            cylinder(u, v, 0.022, z + 1.4, 1.6, c=IRON, cap_c="#6d6964"),
            claws[(0.035, 0)],
            claws[(0, 0.035)],
        ]
    )


def material_handler(u, v, heap, copper=False, z0=0.8):
    """荷役の機械（くずを吊って運ぶ）: 履帯の足回り、旋回する車体と、右の奥に高く上げた運転席。
    車体から斜め上へ伸ばした腕と、その先から下ろした短い腕の先に、鉄くずなら丸い磁石を、銅くず
    （磁石に付かない）ならつかみ具を吊るす。(u, v) は足回りの奥の角、heap は吊るす物を下ろすくずの
    山の頂（u, v, 高さ）。腕は運転席の左の手前から出す（運転席に隠れる所を描かないため）。"""
    hu, hv, hz = heap
    ru, rv, rz = u + 0.035, v + 0.06, z0 + 4.8  # 腕の付け根
    eu, ev, ez = ru + (hu - ru) * 0.55, rv + (hv - rv) * 0.55, hz + 15  # 腕の曲がり目
    tz, mz = hz + 6.2, hz + 1.8  # 短い腕の先と、磁石の下の端
    return [
        # 足回り（奥と手前の履帯）と車体は、書いた順に描く 1 つの形にする（手前の履帯と運転席の窓の
        # 前後が循環するため）
        merged(
            [
                box(u, v, u + 0.13, v + 0.03, z0, 1.6, TIRE),
                box(u + 0.01, v + 0.03, u + 0.12, v + 0.07, z0, 1.0, IRON),
                box(u, v + 0.07, u + 0.13, v + 0.1, z0, 1.6, TIRE),
                box(u + 0.005, v + 0.005, u + 0.125, v + 0.095, z0 + 1.6, 3.2, MACHINE_YELLOW),
            ]
        ),
        box(u + 0.075, v + 0.01, u + 0.12, v + 0.05, z0 + 4.8, 5.4, MACHINE_YELLOW),
        *pane_row("v", v + 0.05, u + 0.08, u + 0.115, [z0 + 7.0], 2.6, 1, 0.03, GLASS2),
        *pane_row("u", u + 0.12, v + 0.015, v + 0.045, [z0 + 7.0], 2.6, 1, 0.026, GLASS2),
        # 腕は足元が車体から磁石まで長く、車体・磁石との前後が循環するので、後の段で描く。
        # 吊り下げの鎖（足元が点）はさらに後の段
        *tiered(
            2,
            grapple(hu, hv, mz)
            if copper
            else cylinder(hu, hv, 0.045, mz, 2.2, c=IRON, cap_c="#6d6964"),
            strut((eu, ev, ez), (hu, hv, tz), 1.5, MACHINE_YELLOW),
            strut((ru, rv, rz), (eu, ev, ez), 1.9, MACHINE_YELLOW),
        ),
        *tiered(3, strut((hu, hv, tz), (hu, hv, mz + (3.0 if copper else 2.2)), 0.5, COAL)),
    ]


def weighbridge(u, v, z0=0.8):
    """入口の計量台（鋼板の低い台）。(u, v) は奥の角、u の向きに長い。"""
    return [box(u, v, u + 0.24, v + 0.1, z0, 0.5, "#7d8287", "#a3a8ad")]


def scrap_office(u0, v0, u1, v1, z0=0.8, h=6.0):
    """小さな事務所（平屋根の箱と窓）。"""
    return [
        box(u0, v0, u1, v1, z0, h, WALL),
        box(u0, v0, u1, v1, z0 + h, 0.6, ROOF_CAP_SIDE, ROOF_CAP),
        *pane_row("v", v1, u0 + 0.03, u1 - 0.03, [z0 + 2.4], 2.2, 2, 0.04, WIN),
        *pane_row("u", u1, v0 + 0.02, v1 - 0.02, [z0 + 2.4], 2.2, 1, 0.04, WIN),
    ]


def scrap_shed(u0, v0, u1, v1, h=10.0, z0=0.8):
    """くずを分ける屋根付きの置き場: 鋼板の壁の切妻の建屋と、左の面の大きな開口。"""
    return [
        box(u0, v0, u1, v1, z0, h, METAL),
        gable(u0, v0, u1, v1, z0 + h, 3.5, "u", ROOF_STEEL, METAL),
        *pane_row("v", v1, u0 + 0.04, u1 - 0.04, [z0], h - 2.0, 1, u1 - u0 - 0.08, DARK),
    ]


def scrap_yard(t, copper=False):
    """回収業者の置き場。規模が上がっても山と機械の背は変えず、くずの山・機械・塊の数を増やし、
    規模 5 からは屋根付きの置き場を足す。copper は銅くずを集める作り方（くず山を銅の色に替え、
    磁石の代わりに 4 本爪のつかみ具と、銅線の束を描く）。"""
    ground = tiered(0, box(0.05, 0.05, 0.95, 0.95, 0, 0.8, SCRAP_GROUND_SIDE, SCRAP_GROUND))
    if t == 1:
        return [
            *ground,
            *scrap_heap(0.26, 0.38, 0.19, 9, copper),
            *scrap_heap(0.76, 0.2, 0.1, 5.5, copper),
            *material_handler(0.52, 0.34, (0.26, 0.38, 9.8), copper),
            *scrap_bales(((0.12, 0.7), (0.2, 0.7), (0.12, 0.77), (0.2, 0.77)), copper),
            *scrap_bin(0.38, 0.7, copper=copper),
            *weighbridge(0.66, 0.6),
            *scrap_office(0.7, 0.8, 0.9, 0.92),
        ]
    if t == 2:
        return [
            *ground,
            *scrap_heap(0.24, 0.26, 0.17, 9, copper),
            *scrap_heap(0.22, 0.6, 0.15, 8, copper),
            *scrap_heap(0.78, 0.3, 0.1, 5.5, copper),
            *material_handler(0.5, 0.36, (0.24, 0.26, 9.8), copper),
            *scrap_bales(
                ((0.1, 0.82), (0.18, 0.82), (0.26, 0.82), (0.34, 0.82), (0.1, 0.89), (0.18, 0.89)),
                copper,
            ),
            *scrap_bin(0.5, 0.58, along="v", copper=copper),
            *scrap_bin(0.62, 0.58, along="v", copper=copper),
            *weighbridge(0.66, 0.08),
            *scrap_office(0.74, 0.78, 0.92, 0.9),
        ]
    if t == 3:
        return [
            *ground,
            *scrap_shed(0.62, 0.08, 0.92, 0.4),
            *scrap_heap(0.22, 0.22, 0.16, 9, copper),
            *scrap_heap(0.2, 0.56, 0.15, 8, copper),
            *material_handler(0.44, 0.3, (0.22, 0.22, 9.8), copper),
            *scrap_bales(
                (
                    (0.08, 0.82),
                    (0.16, 0.82),
                    (0.24, 0.82),
                    (0.32, 0.82),
                    (0.08, 0.89),
                    (0.16, 0.89),
                    (0.24, 0.89),
                    (0.32, 0.89),
                ),
                copper,
            ),
            *scrap_bin(0.46, 0.58, along="v", copper=copper),
            *scrap_bin(0.58, 0.58, along="v", copper=copper),
            *weighbridge(0.66, 0.48),
            *scrap_office(0.74, 0.78, 0.92, 0.9),
        ]
    return [
        *ground,
        *scrap_shed(0.58, 0.06, 0.94, 0.38),
        *scrap_heap(0.2, 0.2, 0.15, 9, copper),
        *scrap_heap(0.18, 0.52, 0.14, 8, copper),
        *scrap_heap(0.5, 0.82, 0.11, 6.5, copper),
        *material_handler(0.4, 0.26, (0.2, 0.2, 9.8), copper),
        *material_handler(0.4, 0.5, (0.18, 0.52, 8.8), copper),
        *scrap_bales(
            (
                (0.06, 0.8),
                (0.14, 0.8),
                (0.22, 0.8),
                (0.06, 0.87),
                (0.14, 0.87),
                (0.22, 0.87),
                (0.62, 0.44),
                (0.7, 0.44),
            ),
            copper,
        ),
        *scrap_bin(0.82, 0.44, along="v", copper=copper),
        *weighbridge(0.66, 0.66),
        *scrap_office(0.74, 0.8, 0.92, 0.93),
    ]


# ==== 電炉（鉄くずと都市鉱山。FM-88）: 鉄くずを電気で溶かす。高炉の製鉄所（鉄骨のやぐらの高炉と
# 熱風炉）と見分けられるよう、やぐらも熱風炉も描かず、背の高い溶かす棟（鉄さびの色）、その壁から出る
# 太いダクトと集じん機、白い煙突、変電所（大きな電気を引く）、くずの山と鋼片の山を並べる。
# 製鉄所の 5 分の 1 の大きさなので、規模 1 は空き地を残す ====
BAGHOUSE = "#a9b0b6"  # 集じん機の鋼板
BILLET = "#6f757b"  # 鋼片（細長い角の鋼）


def eaf_shop(u0, v0, u1, v1, h=18.0, glow=True):
    """溶かす棟: 背の高い鋼板張りの棟、ゆるい切妻と棟の換気の箱、壁の帯、右の面の窓、左の面の
    戸口と、奥の溶けた鋼の光（派手な色はこの 1 か所）。"""
    um = (u0 + u1) / 2
    vm = (v0 + v1) / 2
    n = max(2, round((v1 - v0) / 0.12))
    out = [
        box(u0, v0, u1, v1, 0.5, h, SM_WALL),
        gable(u0, v0, u1, v1, h + 0.5, 4, "u", SM_ROOF, SM_WALL),
        box(u0 + 0.05, vm - 0.035, u1 - 0.05, vm + 0.035, h + 4.1, 1.6, METAL, "#c9ced3"),
        *pane_row("v", v1, u0, u1, [h - 3.0], 1.8, 1, u1 - u0, SM_BLUE),
        *pane_row("u", u1, v0, v1, [h - 3.0], 1.8, 1, v1 - v0, SM_BLUE),
        *pane_row("u", u1, v0 + 0.05, v1 - 0.05, [h - 8.0], 3, n, 0.05, WIN),
        *door_l(v1, um - 0.08, um + 0.08, 0.5, 8, COAL),
    ]
    if glow:
        out += pane_row("v", v1, um - 0.055, um + 0.055, [1.0], 2.4, 1, 0.11, GLOW)
    return out


def eaf_baghouse(u0, v0, u1, v1, h=8.0):
    """集じん機: 下の漏斗の列の上に載る銀色の箱と、ろ布の部屋の継ぎ目。漏斗は箱の下に隠れる
    所が多く、ダクトとの前後が循環するので、書いた順に描く 1 つの形にまとめる。"""
    n = max(2, round((u1 - u0) / 0.08))
    w = (u1 - u0) / n
    return [
        merged(
            [
                *[
                    box(
                        u0 + k * w + 0.012,
                        v0 + 0.03,
                        u0 + (k + 1) * w - 0.012,
                        v1 - 0.03,
                        0.5,
                        3.0,
                        DARK,
                    )
                    for k in range(n)
                ],
                box(u0, v0, u1, v1, 3.5, h, BAGHOUSE, "#c6ccd1"),
                *pane_row("v", v1, u0, u1, [3.5], h, n - 1 or 1, 0.008, "#868e95"),
            ]
        )
    ]


def eaf_duct(u0, u1, v, z, w=0.06):
    """溶かす棟の右の壁（u0）から、集じん機の上（u1）までの太いダクトと、下りの管。壁の窓や帯
    （壁の面から 0.004 の厚み）と足元を重ねないよう、壁から少し離して始める。"""
    return [
        box(u1 - w, v - w / 2, u1, v + w / 2, z - 4.5, 4.5 + 3.0, METAL, "#c9ced3"),
        box(u0 + 0.004, v - w / 2, u1 - w, v + w / 2, z, 3.0, METAL, "#c9ced3"),
    ]


def eaf_stack(u, v, h=30):
    """白い煙突（製鉄所の煙突より低い）。"""
    return [
        box(u - 0.05, v - 0.05, u + 0.05, v + 0.05, 0.5, 2.0, CONCRETE, STONE),
        cylinder(u, v, 0.03, 2.5, h, r_top=0.024, c=WHITE),
        cylinder(u, v, 0.025, h + 2.5, 1.2, c=COAL),
    ]


def billets(u, v, n=3, along="u"):
    """鋼片の山: 細長い角の鋼を n 段に積む。(u, v) は奥の角。"""
    du, dv = (0.22, 0.07) if along == "u" else (0.07, 0.22)
    return [
        box(
            u + 0.008 * k,
            v + 0.004 * k,
            u + du - 0.008 * k,
            v + dv - 0.004 * k,
            0.5 + 1.4 * k,
            1.4,
            BILLET,
            "#8d9399",
        )
        for k in range(n)
    ]


def electric_furnace(t):
    """電炉の建て増し。規模が上がっても溶かす棟と煙突の背は変えず、棟を長くし、圧延の建屋・
    集じん機・変圧器・くずの山を増やす。"""
    if t == 1:
        return [
            *mpad(),
            *eaf_stack(0.88, 0.12),
            *eaf_shop(0.28, 0.14, 0.6, 0.48),
            *eaf_duct(0.6, 0.84, 0.3, 13.5),
            *eaf_baghouse(0.68, 0.22, 0.9, 0.4),
            *transformers(0.07, 0.6, 2),
            *scrap_heap(0.44, 0.74, 0.1, 5.5, z0=0.5),
            *billets(0.66, 0.64),
            *billets(0.66, 0.78, 2),
        ]
    if t == 2:
        return [
            *mpad(),
            *eaf_stack(0.9, 0.1),
            *eaf_shop(0.2, 0.1, 0.62, 0.44),
            *eaf_duct(0.62, 0.86, 0.26, 13.5),
            *eaf_baghouse(0.7, 0.18, 0.92, 0.38),
            *transformers(0.05, 0.56, 2),
            *scrap_heap(0.36, 0.62, 0.09, 5.5, z0=0.5),
            *sm_mill(0.3, 0.72, 0.94, 0.92, 10, along="u"),
            *billets(0.72, 0.48, 2),
        ]
    if t == 3:
        return [
            *mpad(),
            *eaf_stack(0.9, 0.1),
            *eaf_shop(0.14, 0.08, 0.62, 0.42),
            *eaf_duct(0.62, 0.86, 0.24, 13.5),
            *eaf_baghouse(0.7, 0.16, 0.92, 0.36),
            *transformers(0.04, 0.5, 3),
            *scrap_heap(0.44, 0.56, 0.08, 5, z0=0.5),
            *sm_mill(0.22, 0.68, 0.94, 0.94, 11, along="u"),
            *billets(0.72, 0.44, 2),
            *billets(0.72, 0.54, 2),
        ]
    return [
        *mpad(),
        *eaf_stack(0.92, 0.08),
        *eaf_stack(0.92, 0.22),
        *eaf_shop(0.1, 0.06, 0.48, 0.38),
        *eaf_shop(0.1, 0.42, 0.48, 0.62, 16, glow=False),
        *eaf_duct(0.48, 0.78, 0.2, 13.5),
        *eaf_baghouse(0.6, 0.12, 0.84, 0.3),
        *eaf_baghouse(0.6, 0.36, 0.84, 0.52),
        *sm_mill(0.1, 0.7, 0.94, 0.94, 11, along="u"),
        *transformers(0.6, 0.56, 3, gantry=False),
    ]


# ==== 村・町: 壁に少しの窓。村は小さな畑、町は少し近代的な棟を混ぜる ====
def cottage(u0, v0, u1, v1, h, r, along="u", wall=CREAM, roof=ROOF_TILE, door="v"):
    """切妻屋根の家に、窓と扉。door は扉のある面（"v" は左の面、"u" は右の面）。"""
    um, vm = (u0 + u1) / 2, (v0 + v1) / 2
    out = house(u0, v0, u1, v1, h, r, along, wall, roof)
    zw, hw = h * 0.42, min(2.6, h * 0.36)
    if door == "v":
        out += [
            *door_l(v1, um - 0.025, um + 0.025, 0, min(4, h * 0.55), "#6b4a2b"),
            *pane_row("v", v1, u0 + 0.02, um - 0.04, [zw], hw, 1, 0.04, WIN),
            *pane_row("v", v1, um + 0.04, u1 - 0.02, [zw], hw, 1, 0.04, WIN),
            *pane_row("u", u1, v0 + 0.03, v1 - 0.03, [zw], hw, 2, 0.04, WIN),
        ]
    else:
        out += [
            *door_r(u1, vm - 0.025, vm + 0.025, 0, min(4, h * 0.55), "#6b4a2b"),
            *pane_row("u", u1, v0 + 0.02, vm - 0.04, [zw], hw, 1, 0.04, WIN),
            *pane_row("u", u1, vm + 0.04, v1 - 0.02, [zw], hw, 1, 0.04, WIN),
            *pane_row("v", v1, u0 + 0.03, u1 - 0.03, [zw], hw, 2, 0.04, WIN),
        ]
    return out


def village():
    return [
        *cottage(0.14, 0.12, 0.42, 0.36, 7, 6, "u"),
        *cottage(0.56, 0.16, 0.82, 0.42, 7, 6, "v", roof=ROOF_BROWN, door="u"),
        *cottage(0.56, 0.58, 0.82, 0.84, 7, 6, "v", door="u"),
        # 家の前の小さな畑（麦の畝と、青菜の畝）と干し草
        *field(0.1, 0.5, 0.44, 0.74, 3, CROP, "u", 1.0),
        *field(0.1, 0.8, 0.44, 0.94, 2, CROP_GREEN, "u", 0.8),
        *haystack(0.9, 0.5, 0.035, 3),
    ]


TOWN_WHITE = "#ece7db"
TOWN_SIDE = "#b9b2a2"


def town_flat(u0, v0, u1, v1, h, nl, nr, wall=TOWN_WHITE):
    """陸屋根の低い集合住宅: 階ごとの窓と、屋根の縁。"""
    return [
        box(u0, v0, u1, v1, 0, h, wall, TOWN_SIDE),
        *facade(u0, v0, u1, v1, 1.6, h - 0.4, 4.4, 2.6, nl, nr, WIN, 0.05, 0.035),
        box(u0, v0, u1, v1, h, 0.8, ROOF_CAP, ROOF_CAP_SIDE),
    ]


def town():
    return [
        # 奥に 3 階建ての集合住宅、右に瓦屋根の家、手前に店（大きな窓と日よけ）と家
        *town_flat(0.1, 0.1, 0.46, 0.36, 14, 4, 2),
        box(0.16, 0.16, 0.26, 0.26, 14.8, 2, METAL),
        *cottage(0.58, 0.12, 0.86, 0.4, 9, 6, "v", roof=ROOF_BROWN, door="u"),
        *cottage(0.1, 0.56, 0.36, 0.86, 9, 6, "v", "#e2d5bd", door="u"),
        box(0.5, 0.56, 0.88, 0.86, 0, 10, "#e2d5bd", TOWN_SIDE),
        *pane_row("v", 0.86, 0.53, 0.85, [0.6], 3.2, 3, 0.075, GLASS),
        *pane_row("v", 0.86, 0.53, 0.85, [6], 2.6, 3, 0.05, WIN),
        *pane_row("u", 0.88, 0.59, 0.83, [0.6], 3.2, 2, 0.075, GLASS),
        *pane_row("u", 0.88, 0.59, 0.83, [6], 2.6, 2, 0.05, WIN),
        box(0.5, 0.56, 0.88, 0.86, 10, 0.8, ROOF_CAP, ROOF_CAP_SIDE),
        *broadleaf(0.44, 0.9, 2.0, 5.5),
    ]


# ==== 戦車: 迷彩の縞をやめ、車体・砲塔・長い砲身・履帯の転輪を色で分ける ====
# 28 ピクセルの実寸でも戦車と読めるように
TANK_HULL, TANK_HULL_TOP = "#6f7d49", "#93a364"
TANK_TURRET, TANK_TURRET_TOP = "#56633c", "#7f8f58"
TANK_GUN, TANK_GUN_TOP = "#3f4630", "#b4bd8c"
TANK_WHEEL = "#9a9f88"


def battle_tank(u0=0.6):
    """主力戦車（u の大きい側が前）: 左右の履帯と転輪、前が一段下がる車体、後ろ寄りの角ばった砲塔、
    前へ長く突き出た砲身と先の太い砲口。"""
    # 部品どうしの前後が決まらない所があるので、奥から手前へ書いた順に描く 1 つの形にまとめる
    return [
        merged(
            [
                box(u0, 0.64, 1.0, 0.71, 0, 2.8, COAL, IRON),
                box(u0 + 0.02, 0.7, 0.9, 0.93, 1.4, 3.6, TANK_HULL, TANK_HULL_TOP),
                box(0.9, 0.7, 1.0, 0.93, 1.4, 2.0, TANK_HULL, TANK_HULL_TOP),
                box(u0, 0.92, 1.0, 0.99, 0, 2.8, COAL, IRON),
                *pane_row("v", 0.99, u0 + 0.02, 0.98, [0.55], 1.7, 5, 0.045, TANK_WHEEL),
                box(u0 + 0.08, 0.74, 0.86, 0.9, 5.0, 3.6, TANK_TURRET, TANK_TURRET_TOP),
                cylinder(u0 + 0.17, 0.85, 0.03, 8.6, 0.9, c=COAL, cap_c=IRON),
                box(1.14, 0.786, 1.19, 0.854, 5.9, 2.1, COAL, IRON),
                box(0.86, 0.798, 1.15, 0.842, 6.2, 1.5, TANK_GUN, TANK_GUN_TOP),
            ]
        )
    ]


# ==== 強襲揚陸艦（軍の輸送船）: 全通の平らな甲板、右舷の島形の艦橋、甲板のヘリ、艦尾のドック ====
DECK_GRAY = "#6b747d"


def helicopter(s, u, v, z):
    """甲板の上のヘリ（胴と、十字の回転翼）。"""
    return [
        s.box(u - 0.012, v - 0.03, u + 0.012, v + 0.03, z, 1.2, MILITARY_DARK),
        s.box(u - 0.035, v - 0.004, u + 0.035, v + 0.004, z + 1.2, 0.3, COAL),
        s.box(u - 0.004, v - 0.04, u + 0.004, v + 0.04, z + 1.2, 0.3, COAL),
    ]


def assault_ship(s, wz):
    """強襲揚陸艦。v の大きい側が船首。船の下端は水面。"""
    deck = wz + 6.2
    return [
        s.ship(0.775, 0.1, 0.945, 0.9, wz, 1.6, 0.12, HULL_DARK, HULL_DARK, along="v"),
        s.ship(0.77, 0.1, 0.95, 0.9, wz + 1.6, 4.6, 0.12, NAVY_GRAY, DECK_GRAY, along="v"),
        # 艦尾のドックの口
        s.box(0.81, 0.096, 0.91, 0.1, wz + 1.0, 3.4, COAL),
        # 甲板の線（発着の位置の印）
        s.box(0.826, 0.16, 0.832, 0.74, deck, 0.05, WHITE),
        # 右舷（u の大きい側）の島形の艦橋・マスト・煙突
        s.box(0.9, 0.36, 0.945, 0.6, deck, 4.2, NAVY_GRAY, ROOF_STEEL),
        s.box(0.905, 0.5, 0.945, 0.585, deck + 4.2, 2.0, GLASS, NAVY_GRAY),
        s.box(0.905, 0.38, 0.94, 0.44, deck + 4.2, 2.6, DARK, COAL),
        s.cylinder(0.922, 0.47, 0.007, deck + 4.2, 7, c=IRON),
        s.box(0.905, 0.455, 0.94, 0.485, deck + 8.4, 0.7, METAL),
        *helicopter(s, 0.83, 0.24, deck),
        *helicopter(s, 0.83, 0.44, deck),
        *helicopter(s, 0.83, 0.64, deck),
    ]


# ==== 探鉱隊: 地質を調べる隊のキャンプ ====
# 天幕・小さな試掘のやぐら・四輪駆動車・試料の箱・測量の標
TENT = "#d8cfa8"
TENT_SIDE = "#b7ad84"
CAMP_GROUND = "#b79b6c"


def tent(u0, v0, u1, v1, r=5.5, along="u"):
    """三角の天幕（切妻だけの形）と、入口の暗い三角。"""
    g = gable(u0, v0, u1, v1, 0.3, r, along, TENT, TENT_SIDE)
    if along == "u":
        vm = (v0 + v1) / 2
        flap = plane_poly("u", u1, [(vm - 0.035, 0.3), (vm + 0.035, 0.3), (vm, r * 0.72)], COAL, 1)
    else:
        um = (u0 + u1) / 2
        flap = plane_poly("v", v1, [(um - 0.035, 0.3), (um + 0.035, 0.3), (um, r * 0.72)], COAL, 1)
    return [g, flap]


def survey_pole(u, v, h=9):
    """測量の標（紅白でなく、黄と黒の細い棒）。"""
    return [
        cylinder(u, v, 0.008, 0.3, h * 0.5, c=COAL),
        cylinder(u, v, 0.008, 0.3 + h * 0.5, h * 0.5, c=YELLOW),
    ]


def exploration_team():
    return [
        *tiered(
            0, patch([(0.14, 0.2), (0.8, 0.1), (0.92, 0.7), (0.5, 0.94), (0.1, 0.72)], CAMP_GROUND)
        ),
        # 試掘のやぐら（小さなボーリングの機械）と、掘り出した土
        box(0.2, 0.2, 0.4, 0.4, 0, 1.2, IRON, "#6b655e"),
        merged([*derrick(0.3, 0.3, 0.07, 16)], 1.2),
        box(0.292, 0.292, 0.308, 0.308, 1.2, 12, METAL),
        cone(0.46, 0.26, 0.06, 4, c=DIRT),
        # 天幕 2 張り
        *tent(0.52, 0.18, 0.8, 0.36, 6, "u"),
        *tent(0.14, 0.52, 0.34, 0.76, 5.5, "v"),
        # 四輪駆動車
        box(0.56, 0.52, 0.76, 0.62, 0.3, 1.0, TIRE),
        box(0.56, 0.515, 0.76, 0.625, 1.3, 2.4, "#c9c2a8", "#ddd7c0"),
        box(0.58, 0.523, 0.69, 0.617, 3.7, 2.0, GLASS2, "#c9c2a8"),
        # 試料（岩の芯）の箱と、測量の標
        *[box(u, 0.74, u + 0.09, 0.8, 0.3, 1.8, WOOD) for u in (0.46, 0.57)],
        box(0.5, 0.745, 0.59, 0.795, 2.1, 1.8, WOOD),
        *survey_pole(0.82, 0.66),
        *survey_pole(0.4, 0.88, 7),
    ]


# ==== 送電線の鉄塔: マスの真ん中に立つ鉄骨の塔。腕の向きで 2 種 ====
# 線は描画側で塔の腕の先どうしを結ぶ
PYLON = "#7d858c"
INSULATOR = "#e8ecef"


def pylon(arms="u", h=30.0):
    """送電の鉄塔。arms は腕木の向き（"u" なら u の向きに腕が出る = 線は v の向きに通る）。"""
    uc = vc = 0.5
    half = 0.085

    def leg(su, sv, t):
        k = half * (1 - 0.82 * t)
        return (uc + su * k, vc + sv * k, h * t)

    corners = ((-1, -1), (1, -1), (1, 1), (-1, 1))
    parts = [strut(leg(su, sv, 0), leg(su, sv, 1), 0.9, PYLON) for su, sv in corners]
    for t in (0.22, 0.45, 0.66):
        for (su, sv), (tu, tv) in zip(corners, corners[1:] + corners[:1], strict=True):
            parts.append(strut(leg(su, sv, t), leg(tu, tv, t), 0.55, PYLON))
    # 斜めの筋交い（見える 2 面）
    for a, b in ((0.0, 0.22), (0.22, 0.45), (0.45, 0.66)):
        parts.append(strut(leg(-1, 1, a), leg(1, 1, b), 0.45, PYLON))
        parts.append(strut(leg(1, 1, a), leg(1, -1, b), 0.45, PYLON))
    for z, w in ((h * 0.7, 0.2), (h * 0.9, 0.14)):
        ends = (
            [(uc - w, vc, z), (uc + w, vc, z)]
            if arms == "u"
            else [(uc, vc - w, z), (uc, vc + w, z)]
        )
        parts.append(strut(ends[0], ends[1], 0.9, PYLON))
        for e in ends:
            parts.append(strut(e, (e[0], e[1], z - 2.2), 0.8, INSULATOR))
    parts.append(strut((uc, vc, h), (uc, vc, h + 2), 0.6, PYLON))
    return [
        box(uc - 0.1, vc - 0.1, uc + 0.1, vc + 0.1, 0, 0.6, CONCRETE, PAVEMENT),
        merged(parts, 0.6),
    ]


# ---- 絵の手直し（2）: 複数パターンの建物と、背を伸ばさない学校・大学・百貨店 ----
# ==== 商社: 高層のビル 3 つと、計画経済の庁舎 ====
TR_BLUE = "#8fb0c9"  # 青いガラスの壁
TR_BLUE_TOP = "#7790a3"
TR_STONE = "#e4dccb"
TR_STONE_SIDE = "#a9a08f"
TR_TEAL = "#a9c9c4"  # 丸い塔のガラス
TR_TEAL_DARK = "#4f7f86"
PLAN_GRAY = "#bdb7ab"  # 計画経済の庁舎のコンクリート
PLAN_SIDE = "#8f897e"


def tr_ground():
    """商社の足元: 舗装と、前の小さな広場。"""
    return tiered(0, box(0.06, 0.06, 0.94, 0.94, 0, 0.6, CONCRETE, PAVEMENT))


def trading_glass():
    """商社（1）: 低い白い基壇の上に、青いガラスの細い塔。頭は 2 段に細くなり、アンテナ。"""
    z = 0.6
    u0, v0, u1, v1 = 0.3, 0.24, 0.72, 0.66
    H = 37.6
    return [
        *tr_ground(),
        # 基壇（2 階ぶん）: 白い石に大きなガラス
        box(0.14, 0.14, 0.84, 0.78, z, 7, WHITE, PAVEMENT),
        *pane_row("v", 0.78, 0.18, 0.8, [z + 1.0], 4.2, 5, 0.09, WIN_DARK),
        *pane_row("u", 0.84, 0.18, 0.74, [z + 1.0], 4.2, 4, 0.09, WIN_DARK),
        box(0.14, 0.14, 0.84, 0.78, z + 7, 0.8, ROOF_CAP, ROOF_CAP_SIDE),
        # 塔
        box(u0, v0, u1, v1, z + 7.8, H, TR_BLUE, TR_BLUE_TOP),
        *band_facade(u0, v0, u1, v1, z + 9.2, z + 7 + H, 3.6, 2.2, WIN_DARK, 0.025),
        box(u0, v0, u1, v1, z + 7.8 + H, 0.9, ROOF_CAP, ROOF_CAP_SIDE),
        box(u0 + 0.05, v0 + 0.05, u1 - 0.05, v1 - 0.05, z + 8.7 + H, 3.2, TR_BLUE, TR_BLUE_TOP),
        box(u0 + 0.12, v0 + 0.12, u1 - 0.12, v1 - 0.12, z + 11.9 + H, 2.6, METAL, "#c0c7ce"),
        *mast(0.51, 0.45, z + 14.5 + H, 8),
        *broadleaf(0.2, 0.88, 2.4, 7, z),
        *broadleaf(0.5, 0.88, 2.4, 7, z),
        *broadleaf(0.9, 0.5, 2.4, 7, z),
    ]


def trading_twin():
    """商社（2）: 明るい石の板のような棟が 2 本、背をずらして並ぶ。縦に通る窓の列。
    低いほうの屋上にヘリポート。"""
    z = 0.6
    parts = [*tr_ground()]
    for u0, v0, u1, v1, h, nl, nr in (
        (0.14, 0.14, 0.5, 0.6, 47, 4, 5),
        (0.535, 0.28, 0.87, 0.76, 33, 4, 5),
    ):
        parts += [
            box(u0, v0, u1, v1, z, 4.4, "#8b949b", "#a3abb1"),
            box(u0, v0, u1, v1, z + 4.4, h - 4.4, TR_STONE, TR_STONE_SIDE),
            *band_facade(u0, v0, u1, v1, z + 0.8, z + 4.2, 4.0, 2.8, WIN_DARK, 0.03),
        ]
        # 縦に通る窓の帯（階ごとに切らず、細い板を上まで）
        for wall, fixed, a0, a1, n in (("v", v1, u0, u1, nl), ("u", u1, v0, v1, nr)):
            step = (a1 - a0 - 0.06) / n
            for i in range(n):
                a = a0 + 0.03 + (i + 0.5) * step
                pts = [
                    (a - step * 0.3, z + 6),
                    (a + step * 0.3, z + 6),
                    (a + step * 0.3, z + h - 1.6),
                    (a - step * 0.3, z + h - 1.6),
                ]
                parts.append(plane_poly(wall, fixed, pts, WIN))
        parts.append(box(u0, v0, u1, v1, z + h, 1.0, ROOF_CAP, ROOF_CAP_SIDE))
    parts += [
        # 高いほうの屋上: 機械室
        box(0.2, 0.2, 0.44, 0.5, z + 48, 3.4, TR_STONE, TR_STONE_SIDE),
        *mast(0.32, 0.35, z + 51.4, 8),
        # 低いほうの屋上: ヘリポートの丸
        *tiered(
            2,
            cylinder(0.7, 0.52, 0.11, z + 34, 0.5, c="#8f969c", cap_c="#a9b0b6"),
            cylinder(0.7, 0.52, 0.07, z + 34.5, 0.15, c=WHITE, cap_c="#a9b0b6"),
        ),
        *broadleaf(0.2, 0.86, 2.4, 7, z),
        *broadleaf(0.38, 0.86, 2.4, 7, z),
    ]
    return parts


def trading_round():
    """商社（3）: 丸いガラスの塔。階ごとに白い帯と窓の帯が交互に巻き、頭に小さな丸い冠。"""
    z = 0.6
    uc, vc, r = 0.5, 0.46, 0.25
    parts = [
        *tr_ground(),
        # 足元の低い棟（エントランス）
        box(0.16, 0.2, 0.84, 0.76, z, 5, TR_STONE, PAVEMENT),
        *pane_row("v", 0.76, 0.2, 0.8, [z + 0.8], 3.2, 5, 0.08, WIN_DARK),
        *pane_row("u", 0.84, 0.24, 0.72, [z + 0.8], 3.2, 4, 0.08, WIN_DARK),
    ]
    zz = z + 5
    floors = 11
    for _ in range(floors):
        parts.append(cylinder(uc, vc, r, zz, 1.3, c=WHITE))
        parts.append(cylinder(uc, vc, r - 0.004, zz + 1.3, 2.3, c=TR_TEAL_DARK))
        zz += 3.6
    parts += [
        cylinder(uc, vc, r, zz, 1.6, c=WHITE, cap_c="#cfd6d8"),
        cylinder(uc, vc, r * 0.62, zz + 1.6, 3.0, c=TR_TEAL, cap_c="#cfd6d8"),
        cylinder(uc, vc, r * 0.3, zz + 4.6, 1.6, c=METAL),
        *mast(uc, vc, zz + 6.2, 7),
        *broadleaf(0.16, 0.9, 2.4, 7, z),
        *broadleaf(0.9, 0.86, 2.4, 7, z),
    ]
    return parts


def trading_planned():
    """商社（計画経済）: 対外貿易の公団の庁舎。灰色のコンクリートの重い棟が左右対称に
    広がり、真ん中だけ少し高い。小さな窓が並び、正面に柱の並ぶ入口。ガラスの塔にしない。"""
    z = 0.6
    parts = [*tr_ground(), box(0.1, 0.1, 0.9, 0.8, z, 1.2, PLAN_GRAY, PAVEMENT)]
    z += 1.2
    # 両翼（5 階）と中央の棟（7 階）。3 つの棟は重ねず、隣り合わせに置く
    cap, cap_side = "#d2ccc0", "#a9a396"
    for u0, u1 in ((0.12, 0.36), (0.64, 0.88)):
        parts += [
            box(u0, 0.14, u1, 0.62, z, 24, PLAN_GRAY, PLAN_SIDE),
            *pane_row(
                "v",
                0.62,
                u0 + 0.03,
                u1 - 0.03,
                [z + 2.4 + 4.4 * i for i in range(5)],
                2.4,
                3,
                0.04,
                WIN_DARK,
            ),
            box(
                u0 - 0.01 * (u0 < 0.5),
                0.13,
                u1 + 0.01 * (u1 > 0.5),
                0.63,
                z + 24,
                1.4,
                cap,
                cap_side,
            ),
        ]
    parts += pane_row(
        "u", 0.88, 0.18, 0.58, [z + 2.4 + 4.4 * i for i in range(5)], 2.4, 5, 0.04, WIN_DARK
    )
    parts += [
        box(0.36, 0.14, 0.64, 0.7, z, 34, "#c6c0b4", PLAN_SIDE),
        *pane_row(
            "v", 0.7, 0.39, 0.61, [z + 9.6 + 4.4 * i for i in range(6)], 2.6, 4, 0.035, WIN_DARK
        ),
        *tiered(2, *pane_row("u", 0.64, 0.18, 0.66, [z + 27.2, z + 31.0], 2.2, 6, 0.04, WIN_DARK)),
        box(0.36, 0.13, 0.64, 0.7, z + 34, 1.6, cap, cap_side),
        box(0.42, 0.28, 0.58, 0.58, z + 35.6, 3, PLAN_GRAY, PLAN_SIDE),
        *mast(0.5, 0.43, z + 38.6, 8, tip=METAL),
        # 正面の入口: 暗い扉と、柱 4 本、ひさし
        *pane_row("v", 0.7, 0.44, 0.56, [z], 5.4, 1, 0.1, COAL),
        *[cylinder(u, 0.76, 0.016, z, 7, c="#d8d2c6") for u in (0.39, 0.463, 0.537, 0.61)],
        box(0.36, 0.705, 0.64, 0.79, z + 7, 1.4, "#d2ccc0", "#a9a396"),
        *broadleaf(0.2, 0.88, 2.4, 7, 0.6),
        *broadleaf(0.8, 0.88, 2.4, 7, 0.6),
    ]
    return parts


# ==== 展望塔: もっと高く、3 つの形 ====
TV_CONCRETE = "#d5d0c6"
DIAGRID = "#8ea3b4"  # 銀青の塔の胴
DECK_WIN = "#5f7f99"


def _antenna(uc, vc, z, n, seg=5.0, r=0.012, colors=(TOWER_RED, WHITE)):
    """赤白に塗り分けた細いアンテナ（n 節）。上ほど細い。"""
    return [
        cylinder(uc, vc, r * (1 - 0.6 * i / n), z + seg * i, seg, c=colors[i % 2]) for i in range(n)
    ] + [cylinder(uc, vc, 0.005, z + seg * n, 1.4, c=RED)]


def tower_lattice():
    """展望塔（1）: 赤い鉄骨の 4 本の脚が、裾を広げて弧を描きながら上へすぼまる。
    大展望台と、その上の特別展望台、赤白のアンテナ。"""
    cx = 0.5
    z_a, z_b = 1.4, 40.0  # 下の脚: 足元から大展望台の下
    z_c, z_d = 45.0, 82.0  # 上の脚: 大展望台の上から特別展望台の下
    corners = ((-1, -1), (1, -1), (1, 1), (-1, 1))
    ring = list(zip(corners, corners[1:] + corners[:1], strict=True))

    def low(t, su, sv):  # 裾が広がる弧（下ほど急に広がる）
        h = 0.085 + (0.3 - 0.085) * (1 - t) ** 2.2
        return (cx + su * h, cx + sv * h, z_a + (z_b - z_a) * t)

    def high(t, su, sv):
        h = 0.066 + (0.03 - 0.066) * t
        return (cx + su * h, cx + sv * h, z_c + (z_d - z_c) * t)

    def lattice(pt, levels, w_leg, w_beam, w_diag, steps=8):
        back, front = [], []
        for su, sv in corners:
            dest = front if (su, sv) != (-1, -1) else back
            for i in range(steps):
                dest.append(
                    strut(pt(i / steps, su, sv), pt((i + 1) / steps, su, sv), w_leg, TOWER_RED)
                )
        beams, diags = [], []
        for t in levels[1:]:
            for a, b in ring:
                (back if (-1, -1) in (a, b) else beams).append(
                    strut(pt(t, *a), pt(t, *b), w_beam, WHITE)
                )
        for t0, t1 in zip(levels, levels[1:], strict=False):  # 手前の 2 面の斜め材
            for a, b in (((-1, 1), (1, 1)), ((1, -1), (1, 1))):
                diags.append(strut(pt(t0, *a), pt(t1, *b), w_diag, TOWER_RED))
                diags.append(strut(pt(t0, *b), pt(t1, *a), w_diag, TOWER_RED))
        return back + diags + beams + front

    # 脚を受ける沓は、鉄骨と同じ 1 つの形にまとめる（奥の 3 つを先に、手前の 1 つは脚の前）
    pads = {
        (su, sv): box(
            cx + su * 0.3 - 0.03,
            cx + sv * 0.3 - 0.03,
            cx + su * 0.3 + 0.03,
            cx + sv * 0.3 + 0.03,
            0.6,
            1.4,
            CONCRETE,
            PAVEMENT,
        )
        for su, sv in corners
    }
    low_parts = [pads[c] for c in corners] + lattice(
        low, (0.0, 0.2, 0.4, 0.58, 0.76, 0.92), 1.6, 0.8, 0.6
    )
    prims = [
        _plaza(0.92),
        merged(low_parts, 0.6),
        # 大展望台（赤い帯と、窓のある白い帯の 2 階）
        box(0.4, 0.4, 0.6, 0.6, z_b, 1.6, TOWER_RED),
        box(0.385, 0.385, 0.615, 0.615, z_b + 1.6, 3.4, WHITE, "#cfd3d8"),
        *pane_row("v", 0.615, 0.395, 0.605, [z_b + 2.4], 1.8, 5, 0.03, DECK_WIN),
        *pane_row("u", 0.615, 0.395, 0.605, [z_b + 2.4], 1.8, 5, 0.03, DECK_WIN),
        merged(lattice(high, (0.0, 0.25, 0.5, 0.75, 1.0), 1.2, 0.7, 0.5, 4), z_c),
        box(0.455, 0.455, 0.545, 0.545, z_d, 1.2, TOWER_RED),
        box(0.445, 0.445, 0.555, 0.555, z_d + 1.2, 2.4, WHITE, "#cfd3d8"),
        *pane_row("v", 0.555, 0.45, 0.55, [z_d + 1.7], 1.4, 3, 0.022, DECK_WIN),
        *pane_row("u", 0.555, 0.45, 0.55, [z_d + 1.7], 1.4, 3, 0.022, DECK_WIN),
        *_antenna(cx, cx, z_d + 3.6, 5, 5.0, 0.014),
    ]
    return prims


def tower_needle():
    """展望塔（2）: コンクリートの細い柱の上に、丸い展望台（下がすぼまるお椀の形に
    窓の帯）、その上に赤白のアンテナ。足元は丸い建物。"""
    uc = vc = 0.5
    return [
        _plaza(0.9),
        # 足元の丸い建物（2 階）
        cylinder(uc, vc, 0.24, 0.6, 2.2, c=WHITE),
        cylinder(uc, vc, 0.236, 2.8, 2.4, c=DECK_WIN),
        cylinder(uc, vc, 0.25, 5.2, 1.2, c=WHITE, cap_c="#cfd3d8"),
        # 柱（上ほど細い）
        cylinder(uc, vc, 0.085, 6.4, 62, r_top=0.045, c=TV_CONCRETE),
        # 展望台: お椀・窓の帯・白い帯・窓の帯・屋根
        cylinder(uc, vc, 0.05, 68.4, 5, r_top=0.15, c=TV_CONCRETE),
        cylinder(uc, vc, 0.146, 73.4, 2.0, c=DECK_WIN),
        cylinder(uc, vc, 0.155, 75.4, 1.2, c=WHITE),
        cylinder(uc, vc, 0.146, 76.6, 2.0, c=DECK_WIN),
        cylinder(uc, vc, 0.155, 78.6, 1.0, c=WHITE),
        cylinder(uc, vc, 0.15, 79.6, 3.4, r_top=0.06, c="#b9c0c6", cap_c="#cfd3d8"),
        # 上の細い柱と小さな輪、アンテナ
        cylinder(uc, vc, 0.036, 83.0, 9, r_top=0.026, c=TV_CONCRETE),
        cylinder(uc, vc, 0.05, 92.0, 1.4, c=WHITE, cap_c="#cfd3d8"),
        *_antenna(uc, vc, 93.4, 5, 5.0, 0.016),
    ]


def tower_diagrid():
    """展望塔（3）: 銀青の、上へすぼまる丸い塔。表面に白い斜めの格子（鉄骨）。
    上のほうに大小 2 つの円盤の展望台、頂きに白いアンテナ。"""
    uc = vc = 0.5
    z0, z1, r0, r1 = 0.6, 74.0, 0.2, 0.062

    def rad(z):  # 裾がゆるく広がる
        t = (z - z0) / (z1 - z0)
        return r1 + (r0 - r1) * (1 - t) ** 1.6

    body = []
    n = 12
    for i in range(n):  # 胴は輪切りの円すい台を積む
        za, zb = z0 + (z1 - z0) * i / n, z0 + (z1 - z0) * (i + 1) / n
        body.append(cylinder(uc, vc, rad(za), za, zb - za, r_top=rad(zb), c=DIAGRID))
    # 表面の斜めの格子: 見える側（-60〜150 度）を回る 2 向きのらせん
    grid = []
    levels = [z0 + (z1 - z0) * (1 - (1 - k / 9) ** 1.25) for k in range(10)]
    cols = 9

    def surf(col, z):
        a = math.radians(-75 + col * 240 / cols)
        r = rad(z) + 0.002
        return (uc + r * math.cos(a), vc + r * math.sin(a), z)

    for za, zb in zip(levels, levels[1:], strict=False):
        for col in range(cols):
            grid.append(strut(surf(col, za), surf(col + 1, zb), 0.5, "#eef2f4"))
            grid.append(strut(surf(col + 1, za), surf(col, zb), 0.5, "#eef2f4"))
    return [
        _plaza(0.9),
        merged(body + grid, z0),
        # 展望台（大）
        cylinder(uc, vc, 0.07, z1, 2.0, r_top=0.135, c="#b9c0c6"),
        cylinder(uc, vc, 0.131, z1 + 2.0, 2.2, c=DECK_WIN),
        cylinder(uc, vc, 0.14, z1 + 4.2, 1.2, c=WHITE, cap_c="#cfd3d8"),
        # つなぎの胴と、展望台（小）
        cylinder(uc, vc, 0.055, z1 + 5.4, 5.6, c=DIAGRID),
        cylinder(uc, vc, 0.055, z1 + 11.0, 1.6, r_top=0.1, c="#b9c0c6"),
        cylinder(uc, vc, 0.097, z1 + 12.6, 2.0, c=DECK_WIN),
        cylinder(uc, vc, 0.105, z1 + 14.6, 1.0, c=WHITE, cap_c="#cfd3d8"),
        cylinder(uc, vc, 0.05, z1 + 15.6, 3.0, r_top=0.03, c="#b9c0c6", cap_c="#cfd3d8"),
        *_antenna(uc, vc, z1 + 18.6, 4, 5.5, 0.016, (WHITE, "#c9ced3")),
    ]


# ==== 百貨店: 3 つの形。屋上の広告はピンクの直方体。規模が上がっても背はほぼそのまま、
# 売り場を横へ広げて別館を足す ====
DS_SIDE = "#cfc8b8"
DS_CAP = "#f1e9d6"
DS_WHITE = "#f1efe9"
DS_WHITE_SIDE = "#c5c9cd"
DS_GLASS = "#86a9c4"
DS_BRICK = "#b06a50"
DS_BRICK_SIDE = "#7f4a3a"
DS_GREEN = "#3f6b52"  # れんがの店の日よけ


def ds_ground():
    return tiered(0, box(0.04, 0.04, 0.96, 0.96, 0, 0.6, CONCRETE, PAVEMENT))


def ds_ad(u0, v0, u1, v1, z, h=7.0):
    """屋上の広告: ピンクの直方体（低い台にのる）。"""
    return [
        box(u0 + 0.02, v0 + 0.02, u1 - 0.02, v1 - 0.02, z, 1.0, METAL),
        box(u0, v0, u1, v1, z + 1.0, h, STORE_PINK, "#e48aab"),
    ]


def ds_counts(u0, v0, u1, v1, pitch=0.11):
    return max(2, round((u1 - u0) / pitch)), max(2, round((v1 - v0) / pitch))


def ds_layout(t):
    """百貨店（1）の棟の置き方: 本館 (u0, v0, u1, v1) と、規模 5 からの別館。別館は本館より低く、
    本館の手前の左に置く（奥や横に置くと、屋上が本館に隠れて見えない）。"""
    if t == 1:
        return (0.17, 0.17, 0.75, 0.75), None
    if t == 2:
        return (0.1, 0.1, 0.82, 0.82), None
    if t == 3:
        return (0.1, 0.08, 0.88, 0.6), (0.1, 0.6, 0.5, 0.88)
    return (0.07, 0.06, 0.92, 0.6), (0.07, 0.6, 0.56, 0.92)


def ds_left_rows(v1, u0, u1, zs, cut, pitch, row):
    """本館の左の面の窓の列。cut = (別館の右の端 u, 別館の屋上の高さ) があれば、別館に隠れる
    ところ（u が cut より左で、別館の屋上より低い段）には窓を置かない。
    row(a0, a1, zs, n) が列を返す。"""
    if not cut:
        return row(u0, u1, zs, max(2, round((u1 - u0) / pitch)))
    ua, za = cut
    low = [z for z in zs if z < za + 1.5]
    high = [z for z in zs if z >= za + 1.5]
    parts = row(ua, u1, low, max(2, round((u1 - ua) / pitch))) if low else []
    if high:
        parts += row(u0, u1, high, max(2, round((u1 - u0) / pitch)))
    return parts


def ds_stone_body(u0, v0, u1, v1, floors, cut=None):
    """石張りの棟: 1 階はショーウィンドウ、上の階は窓の列、軒の帯。高さを返す。"""
    z = 0.6
    h = 10 + 5 * (floors - 1)
    zs = [11 + 5 * i for i in range(floors - 1)]
    nr = max(2, round((v1 - v0) / 0.11))
    s0 = cut[0] if cut else u0  # 1 階のショーウィンドウの左の端
    parts = [
        box(u0, v0, u1, v1, z, h, STORE_STONE, DS_SIDE),
        *pane_row(
            "v", v1, s0 + 0.01, u1 - 0.01, [1.4], 5.4, max(2, round((u1 - s0) / 0.13)), 0.1, GLASS
        ),
        *ds_left_rows(
            v1,
            u0 + 0.02,
            u1 - 0.02,
            zs,
            cut and (cut[0] + 0.02, cut[1]),
            0.11,
            lambda a0, a1, rows, n: pane_row("v", v1, a0, a1, rows, 2.6, n, 0.06, STORE_WINDOW),
        ),
        box(u0, v0, u1, v1, z + h, 1.6, DS_CAP, DS_SIDE),
        *pane_row("u", u1, v0 + 0.01, v1 - 0.01, [1.4], 5.4, max(2, nr - 1), 0.1, GLASS),
        *pane_row("u", u1, v0 + 0.02, v1 - 0.02, zs, 2.6, nr, 0.06, STORE_WINDOW),
    ]
    return parts, z + h + 1.6


RIDE_COLORS = (RED, "#f0c23a", "#f4f1ea", "#e0569a")


def ds_rides(u0, v0, u1, v1, z):
    """百貨店の屋上遊園（昔のデパートの屋上にあった遊具）: 小さな観覧車と、とんがり屋根の
    回転木馬。別館は本館の手前にあるので、屋上は全部見える。"""
    vm = (v0 + v1) / 2
    # 観覧車: 輪は左の面と同じ向き（v = vm の面）に立つ。部材の前後が決まらないので 1 つにまとめる
    uc = u0 + (u1 - u0) * 0.3
    r = 4.2
    zc = z + 1.4 + r
    rim = [
        (uc + r * PLANE_PX * math.cos(t), vm, zc + r * math.sin(t))
        for t in (math.radians(22.5 + 45 * i) for i in range(8))
    ]
    wheel = [
        strut((uc - r * PLANE_PX * 0.75, vm, z), (uc, vm, zc), 0.8, "#6f7b88"),
        strut((uc + r * PLANE_PX * 0.75, vm, z), (uc, vm, zc), 0.8, "#6f7b88"),
        *[strut((uc, vm, zc), p, 0.3, "#6f8fc0") for p in rim],
        *[strut(rim[i], rim[(i + 1) % 8], 0.75, "#3f6fae") for i in range(8)],
        *[
            px_poly(
                "v",
                vm,
                p[0],
                p[2] - 0.5,
                [(-0.55, -0.55), (0.55, -0.55), (0.55, 0.55), (-0.55, 0.55)],
                RIDE_COLORS[i % 4],
                k=1.0,
            )
            for i, p in enumerate(rim)
        ],
    ]
    # 回転木馬: 丸い台と金の柱、赤いとんがり屋根
    uk = u0 + (u1 - u0) * 0.79
    return [
        merged(wheel, z),
        cylinder(uk, vm, 0.058, z, 0.7, c="#e8ddc8"),
        cylinder(uk, vm, 0.008, z + 0.7, 3.0, c=GOLD),
        cylinder(uk, vm, 0.064, z + 3.4, 0.9, c=WHITE),
        cylinder(uk, vm, 0.064, z + 4.3, 2.6, r_top=0.006, c=RED),
        cylinder(uk, vm, 0.008, z + 6.9, 1.0, c=GOLD),
    ]


def ds_parking(u0, v0, u1, v1, floors, cars=True):
    """立体駐車場の別館: 床の板と暗いすきまを交互に積む。屋上に車。"""
    z = 0.6
    parts = []
    for _ in range(floors):
        parts.append(box(u0 + 0.012, v0 + 0.012, u1 - 0.012, v1 - 0.012, z, 2.8, "#4a5058"))
        parts.append(box(u0, v0, u1, v1, z + 2.8, 1.5, "#dedbd2", "#b9b6ad"))
        z += 4.3
    if cars:
        n = max(1, int((v1 - v0 - 0.08) / 0.11))
        for i in range(n):
            parts += car(u0 + 0.04, v0 + 0.05 + i * 0.11, CAR_COLORS[(i * 2 + 1) % 5], z)
    return parts, z


def ds_modern(t):
    """百貨店（2）: 白いパネルの今ふうの店。階ごとの横長の窓と、角を上まで通したガラスの
    吹き抜け。屋上の角にピンクの直方体。大きくなると立体駐車場の別館が付く。"""
    main = {
        1: (0.17, 0.17, 0.75, 0.75, 5),
        2: (0.1, 0.1, 0.82, 0.82, 5),
        3: (0.34, 0.1, 0.88, 0.86, 5),
        4: (0.32, 0.07, 0.92, 0.9, 5),
    }[t]
    annex = {3: (0.08, 0.3, 0.34, 0.86, 4), 4: (0.06, 0.16, 0.32, 0.9, 5)}.get(t)
    u0, v0, u1, v1, floors = main
    z = 0.6
    h = 10 + 5 * (floors - 1)
    g = 0.2  # 角のガラスの幅
    parts = ds_ground()
    if annex:
        body, _ = ds_parking(*annex, cars=False)
        parts += body
    zs = [11.2 + 5 * i for i in range(floors - 1)]
    parts += [
        box(u0, v0, u1, v1, z, h, DS_WHITE, DS_WHITE_SIDE),
        # 1 階: 暗いガラスの帯
        *pane_row("v", v1, u0 + 0.02, u1 - g - 0.02, [1.4], 5.6, 1, u1 - g - u0 - 0.04, WIN),
        *pane_row("u", u1, v0 + 0.02, v1 - g - 0.02, [1.4], 5.6, 1, v1 - g - v0 - 0.04, WIN),
        # 上の階: 横長の窓
        *pane_row("v", v1, u0 + 0.03, u1 - g - 0.03, zs, 2.2, 1, u1 - g - u0 - 0.06, STORE_WINDOW),
        *pane_row("u", u1, v0 + 0.03, v1 - g - 0.03, zs, 2.2, 1, v1 - g - v0 - 0.06, STORE_WINDOW),
        # 角のガラスの吹き抜け（壁と同じ面の大きな板に、階ごとの細い桟）
        plane_poly(
            "v",
            v1,
            [
                (u1 - g, z + 0.6),
                (u1 - 0.008, z + 0.6),
                (u1 - 0.008, z + h - 0.8),
                (u1 - g, z + h - 0.8),
            ],
            DS_GLASS,
            1,
        ),
        plane_poly(
            "u",
            u1,
            [
                (v1 - g, z + 0.6),
                (v1 - 0.008, z + 0.6),
                (v1 - 0.008, z + h - 0.8),
                (v1 - g, z + h - 0.8),
            ],
            DS_GLASS,
            1,
        ),
    ]
    for zz in [9.4 + 5 * i for i in range(floors - 1)]:
        parts.append(
            plane_poly(
                "v",
                v1,
                [(u1 - g, zz), (u1 - 0.008, zz), (u1 - 0.008, zz + 0.7), (u1 - g, zz + 0.7)],
                "#dfe7ec",
                2,
            )
        )
        parts.append(
            plane_poly(
                "u",
                u1,
                [(v1 - g, zz), (v1 - 0.008, zz), (v1 - 0.008, zz + 0.7), (v1 - g, zz + 0.7)],
                "#dfe7ec",
                2,
            )
        )
    zr = z + h
    parts.append(box(u0, v0, u1, v1, zr, 1.2, "#fbfaf6", DS_WHITE_SIDE))
    zr += 1.2
    w = u1 - u0
    roof = [
        # 空調の箱と塔屋、角の上にピンクの直方体
        box(u0 + 0.06, v0 + 0.06, u0 + 0.06 + w * 0.28, v0 + 0.2, zr, 3.6, DS_WHITE, DS_WHITE_SIDE),
        box(u0 + 0.08, v0 + 0.3, u0 + 0.2, v0 + 0.4, zr, 1.6, METAL, "#c0c7ce"),
        *ds_ad(u1 - 0.27, v1 - 0.27, u1 - 0.04, v1 - 0.04, zr, 6.5 + 0.5 * t),
    ]
    if t >= 2:
        roof.append(box(u0 + 0.08, v0 + 0.46, u0 + 0.2, v0 + 0.56, zr, 1.6, METAL, "#c0c7ce"))
    # 入口のひさし（角の両側）
    canopy = [
        box(u1 - g - 0.02, v1, u1, v1 + 0.05, z + 6.4, 0.8, "#fbfaf6", DS_WHITE_SIDE),
        box(u1, v1 - g - 0.02, u1 + 0.05, v1 + 0.05, z + 6.4, 0.8, "#fbfaf6", DS_WHITE_SIDE),
    ]
    parts += tiered(2, *roof) + tiered(2, *canopy)
    parts += tiered(3, *broadleaf(0.95, 0.24, 2.6, 8, 0.6), *broadleaf(0.4, 0.955, 2.6, 8, 0.6))
    return parts


def framed_row(wall, fixed, a0, a1, zs, n, c=WIN_DARK, frame="#e9dfc6"):
    """石の枠の付いた窓の列（枠と窓を 1 つの形にまとめる）。"""
    frames = pane_row(wall, fixed, a0, a1, zs, 3.0, n, 0.05, frame)
    panes = pane_row(wall, fixed, a0, a1, [z + 0.4 for z in zs], 2.2, n, 0.034, c)
    return [merged([f, p]) for f, p in zip(frames, panes, strict=True)]


def ds_brick_body(u0, v0, u1, v1, floors, r, right=True):
    """れんがの棟: 1 階は石張りにショーウィンドウ、上の階は窓の列、石の軒。
    手前の角（丸い塔が立つ）から r だけ窓を空ける。"""
    z = 0.6
    h = 10 + 5 * (floors - 1)
    nl, nr = ds_counts(u0, v0, u1 - r, v1 - r, 0.1)
    zs = [11.4 + 5 * i for i in range(floors - 1)]
    parts = [
        box(u0, v0, u1, v1, z, 8.4, STORE_STONE, DS_SIDE),
        box(u0, v0, u1, v1, z + 8.4, h - 8.4, DS_BRICK, DS_BRICK_SIDE),
        *pane_row("v", v1, u0 + 0.02, u1 - r, [1.4], 5.0, max(2, nl - 1), 0.085, GLASS),
        *framed_row("v", v1, u0 + 0.02, u1 - r, zs, nl),
        box(u0, v0, u1, v1, z + h, 1.6, DS_CAP, DS_SIDE),
    ]
    if right:
        parts += [
            *pane_row("u", u1, v0 + 0.02, v1 - r, [1.4], 5.0, max(2, nr - 1), 0.085, GLASS),
            *framed_row("u", u1, v0 + 0.02, v1 - r, zs, nr),
        ]
    return parts, z + h + 1.6


def ds_turret(uc, vc, r, z_top, dome_h=7.0):
    """角の丸い塔: 石の胴に階ごとの暗い窓の帯、銅の丸屋根と先の飾り。"""
    parts = [cylinder(uc, vc, r, 0.6, 9.0, c=STORE_STONE)]
    z = 9.6
    while z + 5 <= z_top + 0.1:
        parts.append(cylinder(uc, vc, r - 0.003, z, 1.6, c=DS_CAP))
        parts.append(cylinder(uc, vc, r - 0.006, z + 1.6, 2.6, c=STORE_WINDOW))
        parts.append(cylinder(uc, vc, r - 0.003, z + 4.2, 0.8, c=DS_CAP))
        z += 5
    parts += [
        cylinder(uc, vc, r + 0.008, z, 3.6, c=DS_CAP),
        dome(uc, vc, r + 0.004, z + 3.6, dome_h, COPPER),
        cylinder(uc, vc, 0.008, z + 3.6 + dome_h - 0.6, 3.4, c=GOLD),
    ]
    return parts


def ds_brick(t):
    """百貨店（3）: れんが造りの古い店。1 階は石張りで緑の日よけ、角に銅の丸屋根の塔。
    屋上にピンクの直方体。大きくなると同じ造りの別館が付き、丸屋根が増える。"""
    main = {
        1: (0.17, 0.17, 0.75, 0.75, 5),
        2: (0.1, 0.1, 0.82, 0.82, 5),
        3: (0.32, 0.1, 0.88, 0.86, 5),
        4: (0.3, 0.07, 0.92, 0.9, 5),
    }[t]
    annex = {3: (0.08, 0.34, 0.32, 0.86, 4), 4: (0.06, 0.22, 0.3, 0.9, 4)}.get(t)
    u0, v0, u1, v1, floors = main
    r = 0.085
    parts = ds_ground()
    shades = []

    def shade(wall, fixed, a0, a1):
        if wall == "v":
            return box(a0, fixed, a1, fixed + 0.045, 7.4, 0.9, DS_GREEN, "#4f8266")
        return box(fixed, a0, fixed + 0.045, a1, 7.4, 0.9, DS_GREEN, "#4f8266")

    if annex:
        a0, b0, a1, b1, fl = annex
        body, za = ds_brick_body(a0, b0, a1, b1, fl, 0.02, right=False)
        parts += body
        shades.append(shade("v", b1, a0 + 0.01, a1 - 0.01))
        if t == 4:  # 別館の屋上に小さな丸屋根
            um, vm = (a0 + a1) / 2, (b0 + b1) / 2
            parts += tiered(
                2,
                cylinder(um, vm, 0.07, za, 2.4, c=DS_CAP),
                dome(um, vm, 0.066, za + 2.4, 5.0, COPPER),
            )
    body, zr = ds_brick_body(u0, v0, u1, v1, floors, r + 0.03)
    parts += body
    shades += [shade("v", v1, u0 + 0.01, u1 - r - 0.02), shade("u", u1, v0 + 0.01, v1 - r - 0.02)]
    w = u1 - u0
    roof = [
        box(
            u0 + 0.06,
            v0 + 0.06,
            u0 + 0.06 + w * 0.3,
            v0 + 0.06 + w * 0.26,
            zr,
            4.0,
            DS_BRICK,
            DS_BRICK_SIDE,
        ),
        *ds_ad(
            u0 + w * 0.3,
            v0 + w * 0.52,
            u0 + w * 0.3 + 0.24,
            v0 + w * 0.52 + 0.17,
            zr,
            6.5 + 0.5 * t,
        ),
    ]
    parts += tiered(2, *roof) + tiered(2, *shades)
    parts += tiered(3, *ds_turret(u1 - r + 0.012, v1 - r + 0.012, r, zr - 1.6))
    parts += tiered(4, *broadleaf(0.95, 0.26, 2.6, 8, 0.6), *broadleaf(0.42, 0.955, 2.6, 8, 0.6))
    return parts


def department_store(t, look=1):
    """百貨店。1 は石張りの店（赤白の縞の日よけ）。屋上にピンクの直方体の広告。規模が上がっても
    背は変えず、横へ広げ、規模 5 からは手前に低い別館を足す。別館の屋上は、昔のデパートに
    あった屋上遊園（観覧車と回転木馬）。"""
    if look == 2:
        return ds_modern(t)
    if look == 3:
        return ds_brick(t)
    (u0, v0, u1, v1), annex = ds_layout(t)
    parts = ds_ground()
    shades = []
    garden = []
    cut = None
    if annex:
        a0, b0, a1, b1 = annex
        body, za = ds_stone_body(a0, b0, a1, b1, 3)
        parts += body
        cut = (a1, za)
        garden = ds_rides(a0, b0, a1, b1, za)
        shades += awning("v", b1, a0, a1, 9.0, 7.0, 0.06)
        shades += awning("u", a1, b0 + 0.07, b1, 9.0, 7.0, 0.06)
    body, zr = ds_stone_body(u0, v0, u1, v1, 5, cut)
    parts += body
    s0 = cut[0] + 0.01 if cut else u0
    um = (s0 + u1) / 2
    parts += tiered(2, *pane_row("v", v1, um - 0.05, um + 0.05, [1.41], 5.4, 1, 0.07, COAL))
    shades += awning("v", v1, s0, u1, 9.0, 7.0, 0.06) + awning("u", u1, v0, v1, 9.0, 7.0, 0.06)
    # 屋上: 塔屋と、ピンクの直方体の広告（最後にまとめて描く）
    w, d = u1 - u0, v1 - v0
    roof = [
        box(
            u0 + 0.06,
            v0 + 0.05,
            u0 + 0.06 + w * 0.3,
            v0 + 0.05 + d * 0.32,
            zr,
            4.5,
            STORE_STONE,
            DS_SIDE,
        ),
        *ds_ad(u0 + w * 0.44, v0 + d * 0.48, u1 - 0.07, v0 + d * 0.48 + 0.17, zr, 6.5 + 0.5 * t),
    ]
    if t == 4:  # 旗艦店: 塔屋がもう 1 つ
        roof.append(box(u1 - 0.24, v0 + 0.05, u1 - 0.07, v0 + 0.19, zr, 3.4, STORE_STONE, DS_SIDE))
    parts += tiered(2, *roof, *garden) + tiered(2, *shades)
    parts += tiered(3, *broadleaf(0.95, 0.3, 2.6, 8, 0.6), *broadleaf(0.74, 0.955, 2.6, 8, 0.6))
    return parts


# ==== 銀行: 3 つの形。前の神殿よりは小さいが、格のある造り（柱・破風・丸屋根・金の飾り） ====
BANK_STONE = "#ddd6c6"
BANK_SIDE = "#b3ad9f"
BANK_TOP = "#ddd5c3"
BANK_FRAME = "#efe6c4"


def tall_windows(wall, fixed, a0, a1, z, h, n, c=WIN_DARK, frame=BANK_FRAME):
    """石の枠の付いた縦長の窓の列（枠と窓を 1 つの形にまとめる）。"""
    frames = pane_row(wall, fixed, a0, a1, [z], h, n, 0.056, frame)
    panes = pane_row(wall, fixed, a0, a1, [z + 0.6], h - 1.2, n, 0.036, c)
    return [merged([f, p]) for f, p in zip(frames, panes, strict=True)]


def street_lamp(u, v, z=0.0):
    """玄関の脇の街灯。"""
    return [
        cylinder(u, v, 0.006, z, 6.4, c=COAL),
        box(u - 0.012, v - 0.012, u + 0.012, v + 0.012, z + 6.4, 1.6, "#f6e7a8", "#fff6cf"),
    ]


def bank_temple():
    """銀行（1）: 神殿風。石の基壇と正面の石段、6 本の円柱の柱廊、金の字の入った梁、
    金の円い飾りのある三角の破風。横の壁には石の枠の縦長の窓。"""
    return [
        box(0.13, 0.1, 0.87, 0.78, 0, 3.0, STONE, BANK_TOP),
        box(0.2, 0.78, 0.8, 0.83, 0, 2.0, STONE, BANK_TOP),
        box(0.2, 0.83, 0.8, 0.88, 0, 1.0, STONE, BANK_TOP),
        box(0.17, 0.13, 0.83, 0.6, 3.0, 17.4, SAND, "#c9b680"),
        *pane_row("v", 0.6, 0.44, 0.56, [3.0], 9.5, 1, 0.1, "#5c4a36"),
        *tall_windows("u", 0.83, 0.15, 0.58, 7.0, 10.0, 4),
        *[cylinder(0.21 + 0.116 * i, 0.71, 0.021, 3.0, 15.4, c=WHITE) for i in range(6)],
        box(0.17, 0.61, 0.83, 0.75, 18.4, 2.6, "#e6d9ae"),
        *pane_row("v", 0.75, 0.36, 0.64, [19.1], 1.2, 1, 0.26, GOLD),
        box(0.16, 0.12, 0.84, 0.76, 21.0, 1.2, BANK_FRAME),
        gable(0.16, 0.12, 0.84, 0.76, 22.2, 8.0, "v", "#b9a676", BANK_FRAME),
        *tiered(2, plane_poly("v", 0.76, ellipse_pts(0.5, 24.9, 1.7), GOLD, 1)),
        *street_lamp(0.14, 0.86),
        *street_lamp(0.86, 0.86),
        *broadleaf(0.06, 0.94, 2.4, 7),
        *broadleaf(0.95, 0.3, 2.4, 7),
    ]


def bank_modern():
    """銀行（2）: 今ふうの本店。ガラスのロビーのある低い基壇の上に、石張りの棟が立ち、
    縦に細長い暗い窓が並ぶ。正面に金色の看板とひさし、基壇の屋上に植え込み。"""
    z = 1.0
    zp = z + 8.0  # 基壇の屋上
    u0, v0, u1, v1 = 0.24, 0.18, 0.78, 0.62  # 上の棟
    h = 23.0
    return [
        box(0.08, 0.08, 0.92, 0.92, 0, z, CONCRETE, PAVEMENT),
        # 基壇（1〜2 階）: ガラスのロビー
        box(0.15, 0.14, 0.85, 0.8, z, 8.0, BANK_STONE, BANK_SIDE),
        *pane_row("v", 0.8, 0.17, 0.42, [z + 0.8], 4.6, 1, 0.23, GLASS),
        *pane_row("v", 0.8, 0.58, 0.83, [z + 0.8], 4.6, 1, 0.23, GLASS),
        merged(
            [
                *pane_row("v", 0.8, 0.43, 0.57, [z], 5.6, 1, 0.13, GLASS),
                *pane_row("v", 0.8, 0.47, 0.53, [z], 4.6, 1, 0.05, WIN_DARK),
            ]
        ),
        *pane_row("v", 0.8, 0.4, 0.6, [z + 6.0], 1.5, 1, 0.18, GOLD),
        *pane_row("u", 0.85, 0.17, 0.77, [z + 0.8], 4.6, 3, 0.17, GLASS),
        # 上の棟: 縦に細長い窓
        box(u0, v0, u1, v1, zp, h, BANK_STONE, BANK_SIDE),
        *pane_row("v", v1, u0 + 0.03, u1 - 0.03, [zp + 2.0], h - 4.0, 6, 0.042, WIN_DARK),
        *pane_row("u", u1, v0 + 0.03, v1 - 0.03, [zp + 2.0], h - 4.0, 5, 0.042, WIN_DARK),
        box(u0 - 0.02, v0 - 0.02, u1 + 0.02, v1 + 0.02, zp + h, 1.4, WHITE, "#d6d2c8"),
        *tiered(
            2,
            # 屋上の機械室と、金色の印
            box(0.34, 0.26, 0.56, 0.44, zp + h + 1.4, 2.6, METAL, "#c0c7ce"),
            box(0.6, 0.3, 0.68, 0.38, zp + h + 1.4, 3.6, GOLD, "#e9c54a"),
            # 基壇の屋上の植え込み（棟の手前）と、玄関のひさし
            box(0.2, 0.67, 0.4, 0.75, zp, 0.9, LAWN, LAWN_SIDE),
            box(0.6, 0.67, 0.8, 0.75, zp, 0.9, LAWN, LAWN_SIDE),
            box(0.41, 0.8, 0.59, 0.87, z + 5.6, 0.7, WHITE, "#d6d2c8"),
        ),
        *street_lamp(0.3, 0.88, z),
        *street_lamp(0.7, 0.88, z),
        *broadleaf(0.1, 0.9, 2.4, 7, z),
        *broadleaf(0.92, 0.26, 2.4, 7, z),
    ]


def bank_dome():
    """銀行（3）: 丸屋根の古い銀行。石の腰と明るい壁、2 階ぶんの枠のある窓、軒の上に
    窓の帯のある胴と大きな銅の丸屋根。正面に 4 本の柱と破風の玄関。"""
    u0, v0, u1, v1 = 0.18, 0.16, 0.82, 0.7
    uc, vc = 0.5, 0.43
    return [
        box(u0 - 0.04, v0 - 0.04, u1 + 0.04, v1 + 0.04, 0, 2.0, STONE, BANK_TOP),
        box(0.36, v1 + 0.04, 0.64, 0.81, 0, 2.0, STONE, BANK_TOP),
        box(0.38, 0.81, 0.62, 0.85, 0, 1.0, STONE, BANK_TOP),
        box(u0, v0, u1, v1, 2.0, 4.0, STONE, BANK_TOP),
        box(u0, v0, u1, v1, 6.0, 13.0, "#eadfc8", "#c9bfa8"),
        *framed_row("v", v1, u0 + 0.02, 0.36, [8.0, 13.6], 2, c=WIN_DARK, frame=WHITE),
        *framed_row("v", v1, 0.64, u1 - 0.02, [8.0, 13.6], 2, c=WIN_DARK, frame=WHITE),
        *framed_row("u", u1, v0 + 0.03, v1 - 0.03, [8.0, 13.6], 5, c=WIN_DARK, frame=WHITE),
        *pane_row("v", v1, 0.45, 0.55, [2.0], 8.4, 1, 0.08, "#5c4a36"),
        box(u0 - 0.015, v0 - 0.015, u1 + 0.015, v1 + 0.015, 19.0, 1.6, WHITE, "#d6d2c8"),
        *tiered(
            2,
            # 丸屋根: 窓の帯のある胴、銅の屋根、明かり取りと金の飾り
            cylinder(uc, vc, 0.18, 20.6, 1.2, c=WHITE),
            cylinder(uc, vc, 0.168, 21.8, 2.6, c=WIN_DARK),
            cylinder(uc, vc, 0.18, 24.4, 1.0, c=WHITE),
            dome(uc, vc, 0.172, 25.4, 10.0, COPPER),
            cylinder(uc, vc, 0.022, 34.6, 2.4, c=WHITE),
            cylinder(uc, vc, 0.008, 37.0, 3.0, c=GOLD),
            # 玄関: 柱 4 本と小さな破風
            *[cylinder(u, 0.775, 0.015, 2.0, 10.4, c=WHITE) for u in (0.39, 0.463, 0.537, 0.61)],
            box(0.37, v1 + 0.005, 0.63, 0.8, 12.4, 1.4, WHITE, "#d6d2c8"),
            gable(0.37, v1 + 0.005, 0.63, 0.8, 13.8, 3.4, "v", "#c9bfa8", WHITE),
        ),
        *street_lamp(0.26, 0.86),
        *street_lamp(0.74, 0.86),
        *broadleaf(0.07, 0.93, 2.4, 7),
        *broadleaf(0.95, 0.28, 2.4, 7),
    ]


# ==== 証券取引所（設計書 16 SM-04）: 2 つの形。銀行（破風・丸屋根）とは輪郭で見分ける ====
# 1 は灰色の石張りの取引所（縦長のガラスの入口の上に石の段が張り出す重い箱と、奥の高層の棟）、
# 2 は古典様式の取引所（高い基壇の上に 6 本の円柱と三角の破風、奥に屋階）。
# 実在の建物の雰囲気だけを借り、そっくりには描かない
EXCHANGE_WALL = "#d9c9a3"  # 砂岩の壁（小さな地図の色 #b9a37c に寄せる）
EXCHANGE_TOP = "#cdbd97"
EXCHANGE_GRANITE = "#d6cbb2"  # 今ふうの取引所の石張り
EXCHANGE_GRANITE_TOP = "#c4b99f"
EXCHANGE_MARBLE = "#e4dccb"  # 古典様式の取引所の白い石
EXCHANGE_MARBLE_TOP = "#d2cab8"
EXCHANGE_BASE = "#cfc6b2"  # その 1 階（粗い石積み）
TICKER_GREEN = "#58b86a"
TICKER_RED = "#d2594c"
TICKER_AMBER = "#e6b84c"


def vault(u0, v0, u1, v1, z0, r, c, end=None, ribs=(), rib=WHITE, n=10):
    """かまぼこ形の屋根。u の向きに棟が通り、v0〜v1 に半円（高さ r）を掛ける。end は右の妻
    （u = u1 の半円の壁）の色、ribs は骨を入れる u の位置。面は奥から手前の順に並べ、
    向こうを向いた面は描かない。"""
    vm, half = (v0 + v1) / 2, (v1 - v0) / 2
    arc = [
        (vm - half * math.cos(math.pi * i / n), z0 + r * math.sin(math.pi * i / n))
        for i in range(n + 1)
    ]

    def area(pts):
        return sum(
            x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(pts, pts[1:] + pts[:1], strict=True)
        )

    def quad(a, b, i):
        (va, za), (vb, zb) = arc[i], arc[i + 1]
        return [iso(a, va, za), iso(b, va, za), iso(b, vb, zb), iso(a, vb, zb)]

    front = area(quad(u0, u1, n - 1))  # いちばん手前の面は必ずこちらを向く

    def strips(a, b, color):
        out = []
        for i in range(n):
            pts = quad(a, b, i)
            if area(pts) * front <= 0:  # 向こうを向いた面（手前の面と回る向きが逆）
                continue
            up = math.sin(math.pi * (i + 0.5) / n)
            side = 0.82 if i >= n / 2 else 0.7
            out.append(Face("slope_l", color, pts, k=side + (1.0 - side) * up))
        return out

    faces = strips(u0, u1, c)
    for a in ribs:
        faces += strips(a - 0.008, a + 0.008, rib)
    if end:
        faces.append(Face("right", end, [iso(u1, v, z) for v, z in arc]))
    return Prim((u0, v0, u1, v1), z0 + 0.1, faces)


def drum_panes(uc, vc, r, z, h, spans, c=WHITE, n=6):
    """円柱の面にぴったり貼った板（桟・扉・灯り）。spans は (始めの角度, 終わりの角度) か
    (始め, 終わり, 色) の並び。角度は度で、0 が u の向き、90 が v の向き。こちらから見えるのは
    -45〜135 で、45 より大きい側が左の面（明るい面）。まとめて 1 つの形で返す。"""
    faces = []

    def pane(a0, a1, color):
        ts = [math.radians(a0 + (a1 - a0) * i / n) for i in range(n + 1)]
        ring_pts = [(uc + r * math.cos(t), vc + r * math.sin(t)) for t in ts]
        pts = [iso(u, v, z) for u, v in ring_pts] + [iso(u, v, z + h) for u, v in ring_pts[::-1]]
        faces.append(Face("left" if (a0 + a1) / 2 > 45 else "right", color, pts))

    for span in spans:
        a0, a1 = max(span[0], -45.0), min(span[1], 135.0)
        color = span[2] if len(span) > 2 else c
        if a0 < 45 < a1:  # 左右の面をまたぐ板は、面ごとに分けて陰を付ける
            pane(a0, 45, color)
            pane(45, a1, color)
        elif a0 < a1:
            pane(a0, a1, color)
    return Prim((uc - r, vc - r, uc + r, vc + r), z + 0.05, faces)


def ticker_drum(uc, vc, r, z, h):
    """ガラスの円筒（立会場の吹き抜け）: 白い桟のガラスの胴と玄関、頭に株価の表示の輪
    （暗い帯に緑・赤・黄の小さな灯り）、その上に浅いガラスの丸屋根。"""
    zr = z + h  # 表示の輪の下の端
    colors = [TICKER_GREEN, TICKER_RED, TICKER_GREEN, TICKER_AMBER, TICKER_GREEN, TICKER_RED]
    lights = [(-39 + 17 * i, -39 + 17 * i + 11, colors[i % len(colors)]) for i in range(10)]
    rails = [z + h * k / 3 - 0.3 for k in (1, 2)]
    return [
        merged(
            [
                cylinder(uc, vc, r, z, h, c=GLASS),
                *[drum_panes(uc, vc, r, zz, 0.6, [(-42, 132)]) for zz in rails],
                drum_panes(uc, vc, r, z, h, [(a - 1.3, a + 1.3) for a in range(-30, 135, 30)]),
                drum_panes(uc, vc, r, z, 4.8, [(33, 57)]),
                drum_panes(uc, vc, r, z, 4.2, [(36, 54)], WIN_DARK),
            ]
        ),
        merged(
            [
                cylinder(uc, vc, r + 0.012, zr, 3.8, c=COAL),
                drum_panes(uc, vc, r + 0.012, zr + 1.1, 1.6, lights),
            ]
        ),
        cylinder(uc, vc, r + 0.012, zr + 3.8, 0.9, c=WHITE, cap_c="#d6d2c8"),
        dome(uc, vc, r - 0.025, zr + 4.7, 6.4, GLASS),
    ]


EXCHANGE_GRAY = "#cfcdc7"  # 石張りの取引所の灰色の石
EXCHANGE_GRAY_TOP = "#c1bfb8"
EXCHANGE_JOINT = "#bfbdb6"  # 石の目地
EXCHANGE_CAP = "#6f6259"  # 屋根の縁の暗い笠木
EXCHANGE_BRONZE = "#3b3e44"  # 入口の暗い枠


def stone_courses(wall, fixed, a0, a1, z0, z1, pitch=3.4, c=EXCHANGE_JOINT):
    """石張りの壁の横の目地（細い線）。z0〜z1 のあいだに pitch ごと。まとめて 1 つの形で返す。"""
    zs = [z0 + pitch * (i + 1) for i in range(int((z1 - z0 - 0.6) / pitch))]
    return merged(pane_row(wall, fixed, a0, a1, zs, 0.1, 1, a1 - a0, c), z0=z0)


def stock_exchange_modern():
    """証券取引所（1）: 灰色の石張りの重い箱。正面の真ん中に、暗い枠の縦長のガラスの入口
    （上は明るいガラス、下は扉とひさし）。入口の上に厚い石の段が張り出し、その上のすきまに
    短い丸い石の柱が 4 つ並んで、いちばん上の石の箱を受ける。屋根の縁は暗い笠木。奥に
    窓の帯の高層の棟と低い棟。入口の両脇に大きな木。"""
    z = 1.0
    stone, top = EXCHANGE_GRAY, EXCHANGE_GRAY_TOP
    # 正面の箱
    u0, v0, u1, v1 = 0.2, 0.37, 0.9, 0.82
    h = 22.0
    zt = z + h
    e0, e1 = 0.44, 0.66  # 入口のガラス（正面の面の u の範囲）
    ze = z + 16.6  # 入口の上の端
    o0, o1, ov = 0.38, 0.72, 0.885  # 張り出す段（u の範囲と、手前の面）
    zv = ze + 0.4  # 張り出す石の段の下の端
    zg = zv + 3.6  # 丸い柱の並ぶすきま
    zb = zg + 3.0  # いちばん上の石の箱の下の端
    hb = 6.0
    # 奥の高層の棟と、左の低い棟
    t0, tv0, t1, tv1 = 0.1, 0.08, 0.54, v0 - 0.01
    th = 37.0
    w0, w1, wv0 = t1 + 0.01, 0.9, 0.13  # 奥の右の低い棟
    wh = 13.0
    panes = [e0 + 0.012 + (e1 - e0 - 0.024) * (i + 0.5) / 3 for i in range(3)]
    pw = (e1 - e0 - 0.024) / 3 - 0.014
    return [
        *tiered(0, box(0.06, 0.06, 0.94, 0.94, 0, z, CONCRETE, PAVEMENT)),
        # 奥の高層の棟: 階ごとの窓の帯
        box(t0, tv0, t1, tv1, z, th, "#d9d8d2", "#c9c8c1"),
        *band_facade(t0, tv0, t1, tv1, z + 3.0, z + th - 1.2, 3.3, 1.7, WIN, 0.025),
        box(t0, tv0, t1, tv1, z + th, 0.8, EXCHANGE_CAP, "#c9c8c1"),
        box(t0 + 0.1, tv0 + 0.07, t1 - 0.1, tv1 - 0.07, z + th + 0.8, 2.4, METAL, "#c0c7ce"),
        # 奥の右の低い棟: 石の壁に、横に長い窓の溝が 1 本
        box(w0, wv0, w1, tv1, z, wh, stone, top),
        stone_courses("u", w1, wv0, tv1, z, z + wh),
        *pane_row("u", w1, wv0 + 0.02, tv1 - 0.02, [z + 7.6], 2.0, 1, tv1 - wv0 - 0.04, WIN_DARK),
        box(w0, wv0, w1, tv1, z + wh, 0.8, EXCHANGE_CAP, top),
        # 正面の箱: 石の目地、横の壁の細い窓
        box(u0, v0, u1, v1, z, h, stone, top),
        stone_courses("v", v1, u0, e0 - 0.02, z, zt),
        stone_courses("v", v1, e1 + 0.02, u1, z, zt),
        stone_courses("u", u1, v0, v1, z, zt),
        box(u0, v0, u1, v1, zt, 0.8, EXCHANGE_CAP, top),
        # 入口: 暗い枠の中に、上は明るいガラス 3 枚、下は扉
        merged(
            [
                *pane_row("v", v1, e0, e1, [z], ze - z, 1, e1 - e0, EXCHANGE_BRONZE),
                *[
                    p
                    for a in panes
                    for p in pane_row("v", v1, a, a, [z + 6.6], 9.2, 1, pw, "#dde6ea")
                ],
                *[
                    p
                    for a in panes
                    for p in pane_row("v", v1, a, a, [z + 0.4], 4.2, 1, pw, WIN_DARK)
                ],
            ],
            z0=z,
        ),
        box(e0 + 0.01, v1, e1 - 0.01, v1 + 0.04, z + 5.0, 0.8, EXCHANGE_BRONZE, "#55585e"),
        box(e0 - 0.01, v1, e1 + 0.01, v1 + 0.06, z, 0.6, STONE, BANK_TOP),
        # 入口の上に張り出す石の段、丸い柱 4 つ、いちばん上の石の箱
        box(o0, v1, o1, ov, zv, zg - zv, stone, top),
        merged(
            [
                box(o0 + 0.02, v1, o1 - 0.02, ov - 0.03, zg, zb - zg, "#5b5852", "#5b5852"),
                *[
                    cylinder(
                        o0 + 0.05 + (o1 - o0 - 0.1) * i / 3,
                        ov - 0.017,
                        0.016,
                        zg,
                        zb - zg,
                        c="#e2e0da",
                    )
                    for i in range(4)
                ],
            ]
        ),
        box(o0, v0 + 0.06, o1, ov, zb, hb, stone, top),
        stone_courses("v", ov, o0, o1, zb, zb + hb, 2.2),
        stone_courses("u", o1, v0 + 0.06, ov, zb, zb + hb, 2.2),
        box(o0, v0 + 0.06, o1, ov, zb + hb, 0.8, EXCHANGE_CAP, top),
        # 入口の両脇の大きな木と、奥の木
        *broadleaf(0.31, 0.92, 2.6, 8.0, z),
        *broadleaf(0.84, 0.92, 2.6, 8.0, z),
    ]


def stock_exchange_drum():
    """証券取引所（採用しなかった案。ALTERNATES）: 石張りの 2 棟が直角に並び（窓は階ごとの
    横長の帯）、
    その内側の角に、ガラスの円筒が立つ。円筒の頭を株価の表示の輪（暗い帯に緑・赤・黄の灯り）が
    ぐるりと巻き、浅いガラスの丸屋根が載る。"""
    z = 1.0
    h = 25.0
    m = 0.4  # 2 棟の内側の面（奥の棟は v = m、左の棟は u = m）
    zs = [z + 6.6 + 4.6 * i for i in range(4)]
    wall, top = EXCHANGE_GRANITE, EXCHANGE_GRANITE_TOP
    return [
        *tiered(0, box(0.06, 0.06, 0.94, 0.94, 0, z, CONCRETE, PAVEMENT)),
        # 奥の棟（右上の縁に沿う）
        box(0.12, 0.1, 0.88, m, z, h, wall, top),
        *pane_row("v", m, m + 0.03, 0.86, [z + 1.0], 3.8, 1, 0.4, WIN_DARK),
        *pane_row("v", m, m + 0.03, 0.86, zs, 2.6, 1, 0.4, WIN),
        *pane_row("u", 0.88, 0.12, m - 0.02, [z + 1.0], 3.8, 1, 0.22, WIN_DARK),
        *pane_row("u", 0.88, 0.12, m - 0.02, zs, 2.6, 1, 0.22, WIN),
        box(0.12, 0.1, 0.88, m, z + h, 1.0, ROOF_CAP, ROOF_CAP_SIDE),
        box(0.5, 0.15, 0.74, 0.31, z + h + 1.0, 2.4, METAL, "#c0c7ce"),
        # 左の棟（左上の縁に沿う）
        box(0.12, m, m, 0.88, z, h, wall, top),
        *pane_row("u", m, m + 0.03, 0.86, [z + 1.0], 3.8, 1, 0.4, WIN_DARK),
        *pane_row("u", m, m + 0.03, 0.86, zs, 2.6, 1, 0.4, WIN),
        *pane_row("v", 0.88, 0.14, m - 0.02, [z + 1.0], 3.8, 1, 0.22, WIN_DARK),
        *pane_row("v", 0.88, 0.14, m - 0.02, zs, 2.6, 1, 0.22, WIN),
        box(0.12, m, m, 0.88, z + h, 1.0, ROOF_CAP, ROOF_CAP_SIDE),
        box(0.18, 0.52, 0.32, 0.74, z + h + 1.0, 2.4, METAL, "#c0c7ce"),
        # 角のガラスの円筒と、株価の表示の輪
        *ticker_drum(0.64, 0.64, 0.2, z, 14.0),
        *broadleaf(0.52, 0.92, 2.2, 6.4, z),
        *broadleaf(0.92, 0.52, 2.2, 6.4, z),
    ]


def arched_windows(wall, fixed, a0, a1, z, h, n, w, c=WIN_DARK, frame=WHITE):
    """上が半円の縦長の窓の列（石の枠と窓を 1 つの形にまとめる）。h は頂までの高さ。"""
    out = []
    for i in range(n):
        mid = a0 + (i + 0.5) * (a1 - a0) / n
        parts = []
        for half, zz, top, color, layer in (
            (w / 2 + 0.01, z - 0.5, z + h + 0.6, frame, 0),
            (w / 2, z, z + h, c, 1),
        ):
            rise = half / PLANE_PX  # 半円になる高さ（壁の面のピクセル）
            arch = arc_pts(mid, half, top - rise, top, 8)
            pts = [(mid - half, zz), *arch, (mid + half, zz)]
            parts.append(plane_poly(wall, fixed, pts, color, layer))
        out.append(merged(parts, z0=z - 0.5))
    return out


def stock_exchange_classic():
    """証券取引所（2）: 古典様式の取引所。粗い石積みの 1 階（基壇）に玄関の扉が並び、その上に
    6 本の高い円柱が立って、後ろは大きなガラスの壁。柱の上に梁と、彫刻のある三角の破風。
    白い石の本館は平らな屋根で、奥に 1 段高い屋階。横の壁には上が半円の縦長の窓。"""
    u0, v0, u1, v1 = 0.14, 0.1, 0.86, 0.68  # 本館
    pu0, pu1, pv1 = 0.23, 0.77, 0.79  # 正面の真ん中に張り出す柱廊
    um = (pu0 + pu1) / 2
    z = 1.6  # 敷地の石の台の上
    zp = z + 7.0  # 1 階（基壇）の上 = 柱の足元
    zc = zp + 13.8  # 柱の上
    zt = zc + 3.2  # 梁の上 = 本館の壁の上
    zr = zt + 1.4  # 軒の上（平らな屋根）
    rise = 6.0  # 破風の高さ
    za = zr + rise + 0.6  # 屋階の壁の上
    stone, top = EXCHANGE_MARBLE, EXCHANGE_MARBLE_TOP
    zf = zr + 0.9  # 破風の彫刻の足元
    # 破風の彫刻: 真ん中がいちばん高い、5 体の立像（淡い浮き彫り）
    figures = [(0.0, 3.2), (-0.055, 2.3), (0.055, 2.3), (-0.11, 1.3), (0.11, 1.3)]
    return [
        box(0.09, 0.06, 0.91, 0.83, 0, z, STONE, BANK_TOP),
        box(0.3, 0.83, 0.7, 0.88, 0, 0.8, STONE, BANK_TOP),
        # 本館: 粗い石積みの 1 階と、白い石の上の階
        box(u0, v0, u1, v1, z, 7.0, EXCHANGE_BASE, top),
        box(u0, v0, u1, v1, zp, zt - zp, stone, top),
        *arched_windows("u", u1, v0 + 0.03, v1 - 0.03, zp + 2.2, 11.0, 4, 0.062),
        *pane_row("u", u1, v0 + 0.03, v1 - 0.03, [z + 1.6], 3.4, 4, 0.062, WIN_DARK),
        *arched_windows("v", v1, pu1, u1, zp + 2.2, 11.0, 1, 0.042),
        box(u0, v0, u1, v1, zt, 1.4, WHITE, "#d6d2c8"),
        # 奥の屋階と、明かり取り
        box(0.2, 0.14, 0.8, 0.46, zr, za - zr, stone, top),
        *pane_row("u", 0.8, 0.17, 0.43, [zr + 1.6], 3.0, 3, 0.05, WIN_DARK),
        box(0.2, 0.14, 0.8, 0.46, za, 1.0, WHITE, "#d6d2c8"),
        box(0.32, 0.2, 0.68, 0.4, za + 1.0, 1.2, GLASS, "#b9cedb"),
        # 柱廊: 扉の並ぶ基壇、ガラスの壁の前の 6 本の円柱、梁、破風
        box(pu0, v1, pu1, pv1, z, 7.0, EXCHANGE_BASE, top),
        *pane_row("v", pv1, pu0 + 0.03, pu1 - 0.03, [z], 4.6, 5, 0.052, "#5c4a36"),
        *pane_row("v", v1, pu0 + 0.02, pu1 - 0.02, [zp], zc - zp, 1, pu1 - pu0 - 0.04, WIN_DARK),
        *[
            merged(
                [
                    cylinder(u, 0.745, 0.026, zp, 0.7, c=WHITE, cap_c="#d6d2c8"),
                    cylinder(u, 0.745, 0.02, zp + 0.7, zc - zp - 1.8, c=WHITE),
                    cylinder(u, 0.745, 0.027, zc - 1.1, 1.1, c=WHITE),
                ]
            )
            for u in (pu0 + 0.04 + 0.092 * i for i in range(6))
        ],
        box(pu0, v1, pu1, pv1, zc, zt - zc, stone, top),
        box(pu0, v1, pu1, pv1, zt, 1.4, WHITE, "#d6d2c8"),
        gable(pu0, 0.57, pu1, pv1, zr, rise, "v", "#b7b3a7", WHITE),
        *tiered(
            2,
            plane_poly(
                "v",
                pv1,
                [(pu0 + 0.05, zr + 0.5), (pu1 - 0.05, zr + 0.5), (um, zr + rise - 1.0)],
                "#bdb5a3",
                1,
            ),
            *[
                plane_poly(
                    "v",
                    pv1,
                    [
                        (um + d - 0.014, zf),
                        (um + d + 0.014, zf),
                        (um + d + 0.014, zf + fh),
                        (um + d - 0.014, zf + fh),
                    ],
                    WHITE,
                    2,
                )
                for d, fh in figures
            ],
        ),
        *street_lamp(0.2, 0.88),
        *street_lamp(0.8, 0.88),
        *broadleaf(0.05, 0.94, 2.4, 7),
        *broadleaf(0.95, 0.3, 2.4, 7),
    ]


def stock_exchange_vault():
    """証券取引所（採用しなかった案。ALTERNATES）: 石の基壇と正面の石段、6 本の円柱の柱廊、その上に
    株価の表示板の帯（暗い板に緑と赤の小さな灯り）。広間の上には骨の入ったガラスのかまぼこ屋根。"""
    u0, v0, u1, v1 = 0.16, 0.11, 0.84, 0.62  # 広間
    zb = 2.6  # 基壇の上
    h = 15.0  # 広間の壁
    zr = zb + h + 1.4  # 屋根の付け根（軒の上）
    zc = zb + 12.6  # 柱の上
    lights = [TICKER_GREEN, TICKER_RED, TICKER_GREEN, TICKER_GREEN, TICKER_RED, TICKER_GREEN]
    return [
        box(0.11, 0.07, 0.89, 0.79, 0, zb, STONE, BANK_TOP),
        box(0.22, 0.79, 0.78, 0.84, 0, 1.7, STONE, BANK_TOP),
        box(0.22, 0.84, 0.78, 0.89, 0, 0.85, STONE, BANK_TOP),
        box(u0, v0, u1, v1, zb, h, EXCHANGE_WALL, EXCHANGE_TOP),
        *pane_row("v", v1, 0.44, 0.56, [zb], 8.6, 1, 0.1, "#5c4a36"),
        *tall_windows("u", u1, v0 + 0.03, v1 - 0.03, zb + 3.4, 9.2, 4),
        box(u0 - 0.015, v0 - 0.015, u1 + 0.015, v1 + 0.015, zb + h, 1.4, WHITE, "#d6d2c8"),
        vault(
            u0 + 0.05,
            v0 + 0.045,
            u1 - 0.035,
            v1 - 0.045,
            zr,
            10.0,
            GLASS,
            end="#8fa9bd",
            ribs=(0.3, 0.41, 0.52, 0.63, 0.74),
        ),
        # 柱廊: 6 本の円柱と、表示板の帯の載った梁
        *[cylinder(0.215 + 0.114 * i, 0.715, 0.021, zb, zc - zb, c=WHITE) for i in range(6)],
        box(0.17, 0.64, 0.83, 0.765, zc, 3.4, "#e6d9ae", "#d6d2c8"),
        merged(
            [
                *pane_row("v", 0.765, 0.2, 0.8, [zc + 0.8], 1.8, 1, 0.56, COAL),
                *[
                    pane
                    for i, color in enumerate(lights)
                    for pane in pane_row(
                        "v",
                        0.765,
                        0.235 + 0.09 * i,
                        0.315 + 0.09 * i,
                        [zc + 1.3],
                        0.8,
                        1,
                        0.05,
                        color,
                    )
                ],
            ]
        ),
        box(0.16, 0.64, 0.84, 0.775, zc + 3.4, 1.0, WHITE, "#d6d2c8"),
        *street_lamp(0.15, 0.87),
        *street_lamp(0.85, 0.87),
        *broadleaf(0.06, 0.94, 2.4, 7),
        *broadleaf(0.95, 0.3, 2.4, 7),
    ]


# ==== 都市: 3 つの形（1 は今の絵のまま。2 は歓楽街、3 は住宅の街） ====
NEON_PINK = "#e0569a"
NEON_YELLOW = "#f0c23a"
NEON_CYAN = "#45bcd0"


def vsign(wall, fixed, a, z, h, c, w=0.026):
    """壁に付けた縦長の袖看板（壁と同じ面の板）。"""
    return plane_poly(
        wall, fixed, [(a - w / 2, z), (a + w / 2, z), (a + w / 2, z + h), (a - w / 2, z + h)], c, 1
    )


def city_block(u0, v0, u1, v1, h, wall, side, nl, nr, win=WIN, shop=WIN_DARK, z0=0.6):
    """雑居ビル 1 棟: 1 階は店の暗いガラス、上は窓の列、屋根の縁。"""
    parts = [
        *capped(u0, v0, u1, v1, z0, h, wall, side),
        *band_facade(u0, v0, u1, v1, z0 + 0.6, z0 + 4.0, 4.0, 2.8, shop, 0.025),
    ]
    zs = [z0 + 5.2 + 4.2 * i for i in range(int((h - 6.6) / 4.2) + 1)]
    for wall_, fixed, a0, a1, n in (
        ("v", v1, u0 + 0.03, u1 - 0.03, nl),
        ("u", u1, v0 + 0.03, v1 - 0.03, nr),
    ):
        w = min(0.045, 0.62 * (a1 - a0) / n)
        parts += pane_row(wall_, fixed, a0, a1, zs, 2.4, n, w, win)
    return parts


def city_nightlife():
    """都市（2）: 歓楽街。背のまちまちな雑居ビルがすきまなく並び、壁に縦の袖看板、屋上に
    広告の板、手前に映画館のひさし。窓はふつうの色（灯りの黄色にはしない）。"""
    parts = block_ground()
    # 奥の列
    for u0, u1, h, wall, side in (
        (0.08, 0.3, 30, "#cfc3b2", "#9f9484"),
        (0.31, 0.5, 38, "#b9b2ae", "#8d8782"),
        (0.51, 0.72, 26, "#d9cdb8", "#a79c8a"),
        (0.73, 0.92, 34, "#c2b5ab", "#93877e"),
    ):
        parts += city_block(u0, 0.08, u1, 0.36, h, wall, side, 3, 4)
    # 手前の列: 映画館・細い高いビル・角の店
    # 背は窓のいちばん上の段と屋根の縁のあいだに 1.4 のすきまが残る高さ（17.4・21.6）。
    # 16・20 だと上の段の窓が屋根の縁にくっつき、縁に食い込んで見えた（12-05 本人の写真）
    parts += city_block(0.08, 0.5, 0.36, 0.9, 17.4, "#d6c7b0", "#a39681", 4, 5)
    parts += city_block(0.38, 0.52, 0.6, 0.9, 30, "#aeb0b6", "#84868c", 3, 5)
    parts += city_block(0.62, 0.5, 0.92, 0.9, 21.6, "#cdbfae", "#9a8d7d", 4, 5)
    signs = [
        # 袖看板（左の面）と、帯の看板
        vsign("v", 0.36, 0.115, 12, 12, NEON_PINK),
        vsign("v", 0.36, 0.895, 14, 14, NEON_YELLOW),
        vsign("v", 0.9, 0.405, 8, 16, NEON_PINK),
        vsign("v", 0.9, 0.645, 6, 10, NEON_CYAN),
        vsign("u", 0.92, 0.535, 7, 9, NEON_YELLOW),
        vsign("u", 0.6, 0.555, 21, 7, NEON_CYAN),
        plane_poly("v", 0.9, [(0.1, 5.2), (0.34, 5.2), (0.34, 7.6), (0.1, 7.6)], NEON_YELLOW, 1),
    ]
    roof = [
        # 屋上の広告の板（細い柱の上）と、給水のタンク
        *[box(u, 0.7, u + 0.012, 0.712, 23.2, 3, METAL) for u in (0.68, 0.84)],
        box(0.65, 0.7, 0.89, 0.72, 26.2, 6, NEON_PINK),
        cylinder(0.4, 0.2, 0.035, 39.6, 3.6, c="#b9b2ae"),
        *mast(0.82, 0.2, 35.6, 7),
        box(0.44, 0.6, 0.54, 0.76, 31.6, 2.4, "#aeb0b6", "#84868c"),
    ]
    # 映画館のひさし（赤）と、歩道の木
    canopy = [box(0.1, 0.9, 0.34, 0.95, 4.4, 1.0, RED, "#d9685c")]
    # 奥の左の棟（背 30）の屋上の箱: 右隣の高い棟（背 38）の陰にならない左の手前に置き、
    # 段 1 のまま描く（段 2 にすると高い棟の壁の前に浮いて見えた。12-05 本人の写真）
    roof_low = [box(0.09, 0.25, 0.18, 0.34, 31.6, 2.4, METAL, "#c0c7ce")]
    parts += signs + roof_low + tiered(2, *roof) + tiered(2, *canopy)
    parts += tiered(3, *broadleaf(0.96, 0.44, 2.2, 6, 0.6))
    return parts


RES_CREAM = "#ece4d2"
RES_CREAM_SIDE = "#b7ae9a"
RES_SALMON = "#e3c7ae"
RES_SALMON_SIDE = "#b0957d"


def res_slab(u0, v0, u1, v1, h, wall, side, units, z0=0.6):
    """集合住宅の棟: 長い面（左）は階ごとのベランダ（白い手すりと窓の帯）、短い面（右）は
    小さな窓。屋上に塔屋。"""
    parts = [*capped(u0, v0, u1, v1, z0, h, wall, side)]
    zs = [z0 + 1.6 + 4.2 * i for i in range(int((h - 3.4) / 4.2) + 1)]
    # ベランダ: 白い手すりの帯と、その上の窓（同じ面の板なので 1 つの形にまとめる）
    rails = pane_row("v", v1, u0 + 0.015, u1 - 0.015, zs, 1.3, 1, u1 - u0 - 0.03, "#fbfaf6")
    wins = pane_row(
        "v",
        v1,
        u0 + 0.02,
        u1 - 0.02,
        [z + 1.5 for z in zs],
        2.0,
        units,
        (u1 - u0 - 0.04) / units * 0.8,
        WIN_DARK,
    )
    parts.append(merged(rails + wins))
    parts += pane_row("u", u1, v0 + 0.03, v1 - 0.03, [z + 1.0 for z in zs], 2.2, 2, 0.04, WIN)
    parts += [box(u0 + 0.04, v0 + 0.03, u0 + 0.14, v1 - 0.03, z0 + h + 1.0, 2.6, wall, side)]
    return parts


def city_residential():
    """都市（3）: 住宅の街。ベランダの並ぶ集合住宅が 3 棟と、高い 1 棟。あいだは芝と並木、
    手前に瓦屋根の家が並ぶ。"""
    parts = block_ground()
    parts += [
        box(0.07, 0.07, 0.93, 0.93, 0.6, 0.3, LAWN, LAWN_SIDE),
        *res_slab(0.1, 0.09, 0.62, 0.25, 30, RES_CREAM, RES_CREAM_SIDE, 6, 0.9),
        *res_slab(0.1, 0.38, 0.62, 0.54, 22, RES_SALMON, RES_SALMON_SIDE, 6, 0.9),
        # 高い棟（塔のような 1 棟）
        *capped(0.7, 0.1, 0.9, 0.34, 0.9, 38, "#e9e6dc", "#aeb1ad"),
        *facade(0.7, 0.1, 0.9, 0.34, 3.4, 38, 4.2, 2.4, 3, 3, WIN, 0.04, 0.03),
        box(0.74, 0.14, 0.86, 0.26, 39.9, 2.8, "#e9e6dc", "#aeb1ad"),
        *res_slab(0.68, 0.46, 0.9, 0.66, 18, RES_CREAM, RES_CREAM_SIDE, 3, 0.9),
    ]
    # 手前の家並み（瓦屋根）
    for i, u in enumerate((0.1, 0.27, 0.44)):
        roof = (ROOF_TILE, ROOF_SLATE, ROOF_BROWN)[i]
        parts += [
            box(u, 0.72, u + 0.13, 0.88, 0.9, 5.6, WHITE if i != 1 else CREAM),
            gable(u, 0.72, u + 0.13, 0.88, 6.5, 3.4, "v", roof, WHITE if i != 1 else CREAM),
            *pane_row("v", 0.88, u + 0.015, u + 0.115, [2.6], 2.2, 2, 0.03, WIN),
        ]
    parts += [
        *broadleaf(0.2, 0.63, 2.4, 7, 0.9),
        *broadleaf(0.4, 0.63, 2.4, 7, 0.9),
        *broadleaf(0.58, 0.64, 2.4, 7, 0.9),
        *broadleaf(0.66, 0.8, 2.6, 8, 0.9),
        *broadleaf(0.82, 0.82, 2.6, 8, 0.9),
        *broadleaf(0.3, 0.31, 2.2, 6, 0.9),
        *broadleaf(0.5, 0.31, 2.2, 6, 0.9),
    ]
    return parts


# ==== 学校: 規模が上がっても校舎の背はそのまま。校庭・体育館・プール・講堂で敷地を埋める ====
SCHOOL_ROOF = "#7f97ad"  # 校舎の屋根
SCHOOL_BLUE = "#4f6f8f"  # 時計塔と体育館の屋根
YARD_SAND = "#dccfae"  # 校庭の土
TRACK = "#c98f6a"
POOL = "#5fb0d8"
COURT = "#6f9f78"


def stadium(uc, vc, a, b, n=8):
    """校庭のトラックの形（両端が丸い長円）。a は u の向きの半分の長さ、b は v の向きの半分の幅。"""
    pts = []
    for i in range(n + 1):
        t = math.radians(-90 + 180 * i / n)
        pts.append((uc + (a - b) + b * math.cos(t), vc + b * math.sin(t)))
    for i in range(n + 1):
        t = math.radians(90 + 180 * i / n)
        pts.append((uc - (a - b) + b * math.cos(t), vc + b * math.sin(t)))
    return pts


def school_yard(u0, v0, u1, v1, track=True):
    """校庭: 土の地面と、赤茶のトラック（中は芝）。"""
    uc, vc = (u0 + u1) / 2, (v0 + v1) / 2
    a, b = (u1 - u0) / 2 - 0.03, (v1 - v0) / 2 - 0.03
    parts = [patch([(u0, v0), (u1, v0), (u1, v1), (u0, v1)], YARD_SAND)]
    if track:
        ring = patch(stadium(uc, vc, a, b), TRACK)
        inner = patch(stadium(uc, vc, a - 0.035, b - 0.035), LAWN)
        parts.append(merged([ring, inner], -0.5))
    return parts


def pool(u0, v0, u1, v1):
    """プール: 白い縁と水面、コースの線。"""
    lanes = [
        patch(
            [(u0 + 0.02, v), (u1 - 0.02, v), (u1 - 0.02, v + 0.006), (u0 + 0.02, v + 0.006)],
            "#d8eef8",
            1.0,
        )
        for v in (v0 + (v1 - v0) * k / 3 for k in (1, 2))
    ]
    return [
        box(u0, v0, u1, v1, 0, 1.0, WHITE, "#eef3f4"),
        merged(
            [
                patch(
                    [
                        (u0 + 0.015, v0 + 0.015),
                        (u1 - 0.015, v0 + 0.015),
                        (u1 - 0.015, v1 - 0.015),
                        (u0 + 0.015, v1 - 0.015),
                    ],
                    POOL,
                    1.0,
                ),
                *lanes,
            ],
            1.0,
        ),
    ]


def court(u0, v0, u1, v1):
    """テニスコート: 緑の面に白い線。"""
    um = (u0 + u1) / 2
    line = [
        patch(
            [
                (um - 0.004, v0 + 0.01),
                (um + 0.004, v0 + 0.01),
                (um + 0.004, v1 - 0.01),
                (um - 0.004, v1 - 0.01),
            ],
            WHITE,
        )
    ]
    return [merged([patch([(u0, v0), (u1, v0), (u1, v1), (u0, v1)], COURT), *line], -0.5)]


def gym(u0, v0, u1, v1, h=8.0, r=5.0, along="u", wall=WHITE, roof=SCHOOL_BLUE):
    """体育館: 切妻の大きな屋根。壁の高い所に窓の列。"""
    return [
        box(u0, v0, u1, v1, 0, h, wall),
        gable(u0, v0, u1, v1, h, r, along, roof, wall),
        *hall_windows(u0, v0, u1, v1, h - 4.6),
    ]


def hall_windows(u0, v0, u1, v1, z, h=2.8):
    """体育館・講堂の壁の窓の列（見える 2 つの面）。"""
    nl, nr = max(2, round((u1 - u0) / 0.09)), max(2, round((v1 - v0) / 0.09))
    return [
        *pane_row("v", v1, u0 + 0.02, u1 - 0.02, [z], h, nl, 0.04, WIN),
        *pane_row("u", u1, v0 + 0.02, v1 - 0.02, [z], h, nr, 0.04, WIN),
    ]


def school_rows(wall, fixed, a0, a1, zs=(2.4, 8.4)):
    """クリームの校舎の窓の列（2 階ぶん）。"""
    n = max(2, round((a1 - a0) / 0.085))
    w = (a1 - a0 - 0.04) / n * 0.62
    return pane_row(wall, fixed, a0 + 0.02, a1 - 0.02, list(zs), 3.0, n, w, WIN)


def school_tower(u0, v0, u1, v1):
    """クリームの校舎の白い塔（とがった青い屋根）。上のほうに細長い窓。"""
    um, vm = (u0 + u1) / 2, (v0 + v1) / 2
    return [
        box(u0, v0, u1, v1, 14, 12, WHITE),
        *pane_row("v", v1, um - 0.025, um + 0.025, [18.4], 4.6, 1, 0.04, WIN),
        *pane_row("u", u1, vm - 0.025, vm + 0.025, [18.4], 4.6, 1, 0.04, WIN),
        hip(u0, v0, u1, v1, 26, 7, SCHOOL_BLUE),
    ]


def school(t, look=1):
    """学校。1 はクリームの校舎（2 階ぶんの窓の列）と白い塔。規模が上がると、校舎を奥へ回して
    手前に校庭、体育館、プール、講堂とコートを足す（校舎の背は変えない）。"""
    if look == 2:
        return school_modern(t)
    if t == 1:
        return [
            box(0.12, 0.15, 0.45, 0.85, 0, 14, CREAM, SCHOOL_ROOF),
            box(0.45, 0.55, 0.88, 0.85, 0, 14, CREAM, SCHOOL_ROOF),
            *school_rows("v", 0.85, 0.12, 0.45),
            *school_rows("v", 0.85, 0.45, 0.88),
            *school_rows("u", 0.45, 0.15, 0.55),
            *school_rows("u", 0.88, 0.55, 0.85),
            *school_tower(0.25, 0.4, 0.35, 0.5),
        ]
    a1 = {2: 0.4, 3: 0.38, 4: 0.36}[t]  # 左の校舎の幅
    lo = {2: 0.1, 3: 0.08, 4: 0.06}[t]
    hi = 1 - lo
    parts = [
        box(lo, lo, a1, hi, 0, 14, CREAM, SCHOOL_ROOF),
        box(a1, lo, hi, lo + 0.26, 0, 14, CREAM, SCHOOL_ROOF),
        *school_rows("v", hi, lo, a1),
        *school_rows("u", a1, lo + 0.26, hi),
        *school_rows("v", lo + 0.26, a1, hi),
        *school_rows("u", hi, lo, lo + 0.26),
        *school_tower(a1 - 0.14, 0.4, a1 - 0.03, 0.51),
    ]
    if t == 2:
        parts += school_yard(0.46, 0.46, 0.9, 0.9)
    elif t == 3:
        parts += [
            *school_yard(0.44, 0.44, 0.92, 0.92, track=False),
            *gym(0.5, 0.42, 0.9, 0.68),
            *pool(0.5, 0.76, 0.86, 0.9),
        ]
    else:
        parts += [
            *school_yard(0.42, 0.4, 0.94, 0.94, track=False),
            *gym(0.42, 0.4, 0.7, 0.68),
            # 講堂（丸い屋根）
            box(0.74, 0.4, 0.94, 0.68, 0, 8, WHITE),
            hipped(0.74, 0.4, 0.94, 0.68, 8, 5, SCHOOL_BLUE),
            *hall_windows(0.74, 0.4, 0.94, 0.68, 3.4),
            *pool(0.42, 0.78, 0.7, 0.92),
            *court(0.76, 0.76, 0.92, 0.92),
        ]
    return parts


SCH_WHITE = "#f1efe8"
SCH_SIDE = "#c2c5c4"
SCH_ROOF = "#d9dbd6"


def sm_block(u0, v0, u1, v1, floors=3, left=True, right=True, left_to=None):
    """今ふうの校舎: 白い壁に、階ごとの横長の窓。平らな屋根。"""
    h = 1.6 + 4.0 * floors
    parts = [box(u0, v0, u1, v1, 0, h, SCH_WHITE, SCH_ROOF)]
    zs = [1.6 + 4.0 * i for i in range(floors)]
    if left:  # left_to: 手前に別の棟が付くとき、そこから先には窓を置かない
        ue = u1 if left_to is None else left_to
        n = max(2, round((ue - u0) / 0.12))
        parts += pane_row(
            "v", v1, u0 + 0.02, ue - 0.02, zs, 2.2, n, (ue - u0 - 0.04) / n * 0.8, WIN
        )
    if right:
        n = max(2, round((v1 - v0) / 0.12))
        parts += pane_row(
            "u", u1, v0 + 0.02, v1 - 0.02, zs, 2.2, n, (v1 - v0 - 0.04) / n * 0.8, WIN
        )
    parts.append(box(u0, v0, u1, v1, h, 0.7, WHITE, SCH_ROOF))
    return parts


def clock_face(wall, fixed, a, z, r=1.9):
    """壁の時計: 壁になじむ淡い丸（細い灰色の縁に白い文字盤）。針は描かない。濃い縁や針を
    描くと、小さな絵では壁から浮いて見える。縁まで入れた幅が壁の幅に収まるように置くこと。"""
    return [
        plane_poly(wall, fixed, ellipse_pts(a, z, r + 0.45), "#a9b0b4", 1),
        plane_poly(wall, fixed, ellipse_pts(a, z, r), "#f7f7f3", 2, k=1.0),
    ]


def school_modern(t):
    """学校（2）: 今ふうの学校。白い 3 階建ての校舎に横長の窓、校舎より高い太い時計塔、
    手前にトラックのある校庭。規模が上がると体育館（青い屋根）、右の校舎、プールが増える。"""
    lo = {1: 0.1, 2: 0.1, 3: 0.08, 4: 0.06}[t]
    hi = 1 - lo
    vb = lo + 0.24  # 奥の校舎の手前の面
    tu = 0.38 if t < 3 else 0.29  # 時計塔の左の端
    tw, th = 0.24, 23.0  # 時計塔の幅と高さ（時計が壁の幅に収まる太さ）
    tv0, tv1 = vb + 0.004, vb + 0.1
    tm = tu + tw / 2
    wing_u = {3: 0.72, 4: 0.7}.get(t)
    parts = [
        *sm_block(lo, lo, hi, vb, left_to=wing_u),
        # 時計塔（校舎の屋根より高く、時計は屋根の線より上）
        box(tu, tv0, tu + tw, tv1, 0, th, "#e3e6e4", SCH_ROOF),
        box(tu, tv0, tu + tw, tv1, th, 0.9, WHITE, SCH_ROOF),
        *pane_row("v", tv1, tm - 0.04, tm + 0.04, [0], 4.4, 1, 0.08, WIN_DARK),
        *pane_row("v", tv1, tm - 0.04, tm + 0.04, [6.4], 5.4, 1, 0.06, WIN),
        *pane_row("u", tu + tw, tv0, tv1, [6.4], 5.4, 1, 0.04, WIN),
        *clock_face("v", tv1, tm, 18.2),
    ]
    if t == 1:
        parts += school_yard(0.14, 0.5, 0.86, 0.9)
    elif t == 2:
        parts += [
            *school_yard(0.46, 0.5, 0.9, 0.9),
            *gym(0.1, 0.5, 0.4, 0.88, 8, 4.6, "v", SCH_WHITE),
        ]
    else:
        parts += sm_block(wing_u, vb, hi, hi - 0.02, left=True)
        parts += gym(lo, 0.5, lo + 0.26, hi - 0.02, 8, 4.6, "v", SCH_WHITE)
        if t == 3:
            parts += school_yard(0.38, 0.52, 0.68, 0.9)
        else:
            parts += [
                *school_yard(0.36, 0.46, 0.66, 0.74, track=False),
                *pool(0.38, 0.78, 0.64, 0.92),
                *court(0.4, 0.5, 0.62, 0.7),
                # 屋上の太陽光パネル（時計塔の陰になる所には置かない）
                *tiered(
                    2,
                    *[
                        box(u, lo + 0.05, u + 0.12, lo + 0.19, 14.3, 0.5, "#3f5f8a", "#4f77a8")
                        for u in (0.56, 0.74)
                    ],
                    *[
                        box(0.76, v, 0.9, v + 0.11, 14.3, 0.5, "#3f5f8a", "#4f77a8")
                        for v in (0.38, 0.54, 0.7)
                    ],
                ),
            ]
    if t == 1:
        parts += broadleaf(0.93, 0.95, 2.2, 6)
    elif t == 2:
        parts += [*broadleaf(0.05, 0.95, 2.2, 6), *broadleaf(0.95, 0.95, 2.2, 6)]
    else:
        parts += broadleaf(0.03, 0.97, 2.0, 6)
    return parts


# ==== 大学: 規模が上がっても本館と塔の背はそのまま。講堂・図書館・丸屋根で敷地を埋める ====
UNI_CONCRETE = "#dcd8ce"
UNI_SIDE = "#aaa69b"


def university(t, look=1):
    """大学。1 はレンガの本館と高い塔（スレートの屋根）。棟の壁に縦長の窓を 1 段（塔に窓は
    付けない）。規模が上がると講堂、前の棟の屋根、丸屋根の図書館と天文台が増える（本館と塔の
    背は変えない）。"""
    if look == 2:
        return university_modern(t)
    lo = {1: 0.1, 2: 0.08, 3: 0.06, 4: 0.05}[t]
    hi = 1 - lo
    parts = [
        box(lo, 0.12, hi, 0.42, 0, 18, BRICK),
        gable(lo, 0.12, hi, 0.42, 18, 7, "u", ROOF_SLATE, BRICK),
        *uni_rows("v", 0.42, lo, hi, 5.0, 9.0),
        *uni_rows("u", hi, 0.12, 0.42, 5.0, 9.0),
        box(0.42, 0.5, 0.58, 0.66, 0, 40, BRICK),
        hip(0.42, 0.5, 0.58, 0.66, 40, 12, ROOF_SLATE),
    ]
    w = 0.25 if t == 1 else 0.28 if t < 4 else 0.31
    v0, v1 = 0.55, (0.88 if t == 1 else 0.9 if t < 4 else 0.93)
    for u0 in (lo, hi - w):
        if t >= 3:  # 前の棟にスレートの屋根
            parts += [
                box(u0, v0, u0 + w, v1, 0, 12, BRICK),
                hipped(u0, v0, u0 + w, v1, 12, 4.5, ROOF_SLATE),
            ]
        else:
            parts.append(box(u0, v0, u0 + w, v1, 0, 12, BRICK, CONCRETE))
        parts += uni_rows("v", v1, u0, u0 + w, 3.6, 5.6)
        parts += uni_rows("u", u0 + w, v0, v1, 3.6, 5.6)
    if t in (2, 3):  # 講堂（前の棟のあいだ）
        parts += [
            box(0.39, 0.7, 0.61, 0.92, 0, 8, BRICK),
            gable(0.39, 0.7, 0.61, 0.92, 8, 4, "v", ROOF_SLATE, BRICK),
            *uni_rows("v", 0.92, 0.39, 0.61, 2.6, 4.0),
            *uni_rows("u", 0.61, 0.7, 0.92, 2.6, 4.0),
        ]
    if t == 4:  # 丸屋根の図書館と、右の棟の天文台
        parts += [
            cylinder(0.5, 0.81, 0.115, 0, 3.2, c=BRICK),
            cylinder(0.5, 0.81, 0.111, 3.2, 2.8, c=UNI_WIN),  # ぐるりと回る窓の帯
            cylinder(0.5, 0.81, 0.115, 6.0, 2.5, c=BRICK),
            cylinder(0.5, 0.81, 0.122, 8.5, 1.2, c=CREAM),
            dome(0.5, 0.81, 0.115, 9.7, 6.5, COPPER),
        ]
    if t >= 3:
        uc = hi - w / 2
        parts += tiered(
            2,
            cylinder(uc, 0.66, 0.05, 14.4, 2.2, c=WHITE),
            dome(uc, 0.66, 0.05, 16.6, 3.6, "#e9edf0"),
        )
    return parts


UNI_WIN = "#3d4a5c"  # レンガの壁の窓（暗い青灰。白い枠は付けない）


def uni_rows(wall, fixed, a0, a1, z, h):
    """レンガの棟の窓の列: 縦長の窓を 1 段だけ、間を空けて並べる（小さな窓を何段も並べると、
    つぶつぶに見えて気持ち悪い）。"""
    n = max(2, round((a1 - a0) / 0.14))
    return pane_row(wall, fixed, a0 + 0.02, a1 - 0.02, [z], h, n, 0.05, UNI_WIN)


def uni_slab(u0, v0, u1, v1, h, z0=0.0):
    """講義棟: コンクリートの長い棟に、階ごとの窓の帯。"""
    return [
        box(u0, v0, u1, v1, z0, h, UNI_CONCRETE, UNI_SIDE),
        *band_facade(u0, v0, u1, v1, z0 + 1.6, z0 + h - 0.4, 4.4, 2.4, WIN, 0.03),
        box(u0, v0, u1, v1, z0 + h, 0.8, WHITE, UNI_SIDE),
    ]


def university_modern(t):
    """大学（2）: 今ふうのキャンパス。コンクリートの長い講義棟（窓の帯）と、手前の白い丸い
    講堂（浅い丸屋根）、芝の広場と並木。規模が上がるとガラスの図書館、屋上の天文台、研究棟が
    増える。"""
    lo = {1: 0.1, 2: 0.08, 3: 0.06, 4: 0.05}[t]
    hi = 1 - lo
    parts = [
        *tiered(0, box(lo - 0.02, 0.06, hi + 0.02, 0.96, 0, 0.5, LAWN, LAWN_SIDE)),
        *uni_slab(lo, 0.09, hi, 0.31, 23.2, 0.5),
        # 丸い講堂
        cylinder(0.3, 0.68, 0.17, 0.5, 2.4, c=WHITE),
        cylinder(0.3, 0.68, 0.166, 2.9, 3.0, c=WIN),
        cylinder(0.3, 0.68, 0.175, 5.9, 1.6, c=WHITE),
        dome(0.3, 0.68, 0.168, 7.5, 5.0, "#cdd6da"),
    ]
    roof = [box(0.16, 0.14, 0.3, 0.26, 24.5, 2.6, UNI_CONCRETE, UNI_SIDE)]
    if t >= 2:  # ガラスの図書館
        u0, v0, u1, v1 = (0.62, 0.52, hi, 0.86) if t < 4 else (0.64, 0.5, hi, 0.9)
        parts += [
            box(u0, v0, u1, v1, 0.5, 12, "#a9c4d4", "#8ea0aa"),
            *facade(u0, v0, u1, v1, 1.8, 12.5, 3.8, 2.6, 4, 5, WIN_DARK, 0.05, 0.02),
            box(u0 - 0.012, v0 - 0.012, u1 + 0.012, v1 + 0.012, 12.5, 1.0, WHITE, UNI_SIDE),
        ]
    if t >= 3:  # 屋上の天文台
        roof += [
            cylinder(0.72, 0.2, 0.065, 24.5, 2.4, c=WHITE),
            dome(0.72, 0.2, 0.065, 26.9, 4.6, "#e9edf0"),
        ]
    if t == 4:  # 研究棟（講義棟の前）
        parts += [
            *uni_slab(0.46, 0.33, 0.6, 0.6, 16.2, 0.5),
        ]
        roof += [box(0.4, 0.14, 0.54, 0.26, 24.5, 1.6, METAL, "#c0c7ce")]
    parts += tiered(2, *roof)
    trees = [(0.56, 0.9), (0.08, 0.93)] if t < 4 else [(0.56, 0.93), (0.08, 0.95)]
    if t == 1:
        trees += [(0.68, 0.6), (0.84, 0.72), (0.74, 0.86)]
    for u, v in trees:
        parts += broadleaf(u, v, 2.4, 7, 0.5)
    return parts


# ==== 病院（人口がもう少し増えるようにする W-510。設計書 2 の PO-76）: 2 つの形。どちらも、階段室の
# 上のほうの緑の印（白い十字）と、車寄せの救急車で見分ける。規模が上がっても病棟の背はそのまま、
# 棟を足し、屋上にヘリの降りる所を作る ====
HOSPITAL_GREEN = "#3a9563"  # 印の地。緑に白い十字は救護の標識（国際規格）の形。赤十字の印は使わない
HOSPITAL_WALL = "#f3efe6"
HOSPITAL_ROOF = "#d7dbd8"
HOSPITAL_BEIGE = "#f4e4ce"  # 丸い病棟の壁
HOSPITAL_BEIGE_CAP = "#d8c4a8"
HELIPAD = "#7d868d"


def medical_sign(wall, fixed, a, z, r):
    """壁の印: 緑の四角に白い十字。r は四角の半分の幅（ピクセル）。壁の幅に収まるように置くこと。"""
    s = r * PLANE_PX
    panel = [(a - s, z - r), (a + s, z - r), (a + s, z + r), (a - s, z + r)]
    w, n = 0.25, 0.7  # 十字の腕の太さの半分と長さ（四角の半分の幅を 1 とする）
    cross = [
        *[(-w, -n), (w, -n), (w, -w), (n, -w), (n, w), (w, w)],
        *[(w, n), (-w, n), (-w, w), (-n, w), (-n, -w), (-w, -w)],
    ]
    return [
        plane_poly(wall, fixed, panel, HOSPITAL_GREEN, 1, k=1.0),
        plane_poly(wall, fixed, [(a + x * s, z + y * r) for x, y in cross], "#ffffff", 2, k=1.0),
    ]


def ambulance(u, v, z0=0.8):
    """救急車: 手前の右を向いた白い車体、横に赤い線、屋根に赤い灯。"""
    u1, v1 = u + 0.2, v + 0.09
    return [
        box(u + 0.01, v + 0.005, u1 - 0.01, v1 - 0.005, z0, 1.1, TIRE),
        box(u, v, u1, v1, z0 + 1.1, 4.6, WHITE),
        *pane_row("v", v1, u, u1, [z0 + 2.0], 0.9, 1, 0.2, RED),
        *pane_row("v", v1, u + 0.12, u1, [z0 + 3.5], 1.5, 1, 0.055, WIN_DARK),
        *pane_row("u", u1, v, v1, [z0 + 3.1], 1.9, 1, 0.075, WIN_DARK),
        box(u + 0.13, v + 0.015, u + 0.155, v1 - 0.015, z0 + 5.7, 0.8, RED),
    ]


def ward(u0, v0, u1, v1, z, floors, left=(0, 9), right=(0, 9), left_to=None, wall=HOSPITAL_WALL):
    """病棟: 階ごとに横長の窓が並ぶ平らな屋根の棟。left・right は、その面で窓を付ける階の範囲
    （手前の低い棟に隠れる階には置かない）、left_to は手前に別の棟が付くとき窓を置く右の端。
    1 階の高さは 5.2 で、屋根の縁の下に壁を残す。"""
    h = 5.2 * floors + 1.6
    zs = [z + 1.9 + 5.2 * i for i in range(floors)]
    ue = u1 if left_to is None else left_to
    nl, nr = max(1, round((ue - u0) / 0.14)), max(2, round((v1 - v0) / 0.14))
    return [
        box(u0, v0, u1, v1, z, h, wall),
        *pane_row(
            "v", v1, u0 + 0.01, ue - 0.01, zs[slice(*left)], 2.6, nl, (ue - u0) / nl * 0.74, WIN
        ),
        *pane_row(
            "u", u1, v0 + 0.01, v1 - 0.01, zs[slice(*right)], 2.6, nr, (v1 - v0) / nr * 0.74, WIN
        ),
        box(u0, v0, u1, v1, z + h, 0.9, ROOF_CAP_SIDE, HOSPITAL_ROOF),
    ]


def helipad(uc, vc, r, z, round_pad=False):
    """屋上のヘリの降りる所: 四角か丸の台と、白い輪と十字（文字は書かない）。"""
    e = r * 1.12
    w, n = r * 0.16, r * 0.62
    cross = [
        *[(-w, -n), (w, -n), (w, -w), (n, -w), (n, w), (w, w)],
        *[(w, n), (-w, n), (-w, w), (-n, w), (-n, -w), (-w, -w)],
    ]
    marks = [
        patch(circle_uv(uc, vc, r * 0.92), WHITE, z + 1.3),
        patch(circle_uv(uc, vc, r * 0.78), HELIPAD, z + 1.3),
        patch([(uc + x, vc + y) for x, y in cross], WHITE, z + 1.3),
    ]
    if round_pad:
        pad = cylinder(uc, vc, e, z, 1.3, c=METAL, cap_c=HELIPAD)
    else:
        pad = box(uc - e, vc - e, uc + e, vc + e, z, 1.3, METAL, HELIPAD)
    return [merged([pad, *marks], z)]


def circle_uv(uc, vc, r, n=24):
    """水平な面の円（マスの中の位置の点の並び）。"""
    return [
        (uc + r * math.cos(math.tau * i / n), vc + r * math.sin(math.tau * i / n)) for i in range(n)
    ]


def porch(u0, u1, vf, z0, h=6.2, out=0.12):
    """玄関の車寄せ: 外来の棟の手前の面（v = vf）から張り出す屋根と、2 本の柱。"""
    v1 = vf + out
    return [
        *[cylinder(u, v1 - 0.02, 0.008, z0, h, c=WHITE) for u in (u0 + 0.02, u1 - 0.02)],
        box(u0, vf + 0.005, u1, v1, z0 + h, 1.0, ROOF_CAP_SIDE, WHITE),
    ]


def clinic(u0, v0, u1, v1, z, floors, left=0, right=0, wall=HOSPITAL_WALL):
    """低い棟（外来・救急など）: 階ごとに大きなガラス。left・right は各面の 1 階あたりの窓の数。"""
    h = 7.0 * floors + 1.6
    zs = [z + 1.8 + 7.0 * i for i in range(floors)]
    parts = [
        box(u0, v0, u1, v1, z, h, wall),
        box(u0, v0, u1, v1, z + h, 0.8, ROOF_CAP_SIDE, HOSPITAL_ROOF),
    ]
    if left:
        w = (u1 - u0 - 0.02) / left * 0.74
        parts += pane_row("v", v1, u0 + 0.01, u1 - 0.01, zs, 4.4, left, w, WIN)
    if right:
        w = (v1 - v0 - 0.02) / right * 0.74
        parts += pane_row("u", u1, v0 + 0.01, v1 - 0.01, zs, 4.4, right, w, WIN)
    return parts


def hospital(t, look=1):
    """病院。1 は白い箱形の病棟: 奥に 5 階建ての病棟、左の端に印の付いた階段室、手前に低い外来の棟と
    車寄せ、救急車、庭の木。規模が上がると、右の病棟、屋上のヘリの降りる所、救急の棟を足す
    （病棟の背は変えない）。"""
    if look == 2:
        return hospital_round(t)
    z = 0.8
    lo = {1: 0.12, 2: 0.1, 3: 0.08, 4: 0.07}[t]
    hi = 1 - lo
    tw = lo + 0.21  # 階段室の右の端
    vb = lo + 0.26  # 奥の病棟の手前の面
    vt = vb + 0.02  # 階段室の手前の面
    uw = hi - 0.24  # 右の病棟の左の端（規模 2 から）
    uf = 0.68 if t == 1 else uw  # 外来の棟の右の端
    vf = 0.66  # 外来の棟の手前の面
    roof = z + 5.2 * 5 + 1.6 + 0.9  # 病棟の屋上
    parts = [
        *tiered(0, box(0.04, 0.04, 0.96, 0.96, 0, z, CONCRETE, PAVEMENT)),
        *tiered(0, patch([(0.07, 0.72), (0.93, 0.72), (0.93, 0.93), (0.07, 0.93)], ROAD, z)),
        # 階段室（病棟より 1 段高い）と印
        box(lo, lo, tw, vt, z, 33.4, HOSPITAL_WALL),
        box(lo, lo, tw, vt, z + 33.4, 0.9, ROOF_CAP_SIDE, HOSPITAL_ROOF),
        *medical_sign("v", vt, (lo + tw) / 2, z + 28.4, 2.9),
        *pane_row("v", vt, lo, tw, [z + 13.5], 9.6, 1, 0.055, WIN),
        # 奥の病棟（下の 2 階は外来の棟に隠れる）
        *ward(tw, lo, hi, vb, z, 5, left=(2, 5), left_to=None if t == 1 else uw),
        # 外来の棟
        *clinic(lo, vt, uf, vf, z, 1 if t < 4 else 2, right=2 if t == 1 else 0),
        *pane_row("v", vf, lo + 0.02, lo + 0.2, [z + 1.8], 4.4, 2, 0.07, WIN),
        *pane_row("v", vf, lo + 0.24, lo + 0.36, [z], 5.4, 1, 0.1, WIN_DARK),
        *pane_row("v", vf, lo + 0.4, uf - 0.02, [z + 1.8], 4.4, 2, 0.07, WIN),
        *porch(lo + 0.22, lo + 0.38, vf, z),
        # 奥の病棟の屋上の空調の箱（病棟の屋上がいちばん高く、手前に高い物はない）
        *tiered(2, box(tw + 0.12, lo + 0.06, tw + 0.28, vb - 0.06, roof, 2.2, METAL)),
    ]
    if t == 1:
        parts += [
            *tiered(0, patch([(0.7, 0.42), (0.93, 0.42), (0.93, 0.7), (0.7, 0.7)], LAWN, z)),
            *broadleaf(0.87, 0.5, 2.6, 8, z),
            *broadleaf(0.76, 0.6, 2.6, 8, z),
            *ambulance(0.62, 0.77, z),
        ]
        return parts
    vr = {2: 0.62, 3: 0.62, 4: 0.62}[t]  # 右の病棟の手前の面
    parts += ward(uw, vb, hi, vr, z, 5)
    if t == 2:
        parts += [
            *ambulance(0.56, 0.77, z),
            *broadleaf(0.12, 0.93, 2.2, 6.5, z),
            *broadleaf(0.86, 0.7, 2.4, 7, z),
        ]
        return parts
    parts += helipad((uw + hi) / 2, vr - 0.13, 0.095, roof)
    if t == 3:
        parts += [
            *clinic(0.66, 0.68, hi, 0.92, z, 1, left=0, right=2),
            *pane_row("v", 0.92, 0.68, hi - 0.02, [z], 5.8, 2, 0.095, "#8f9aa3"),
            *ambulance(0.34, 0.81, z),
            *broadleaf(0.12, 0.93, 2.2, 6.5, z),
        ]
    else:
        parts += [
            *pane_row("v", vf, lo + 0.02, uf - 0.02, [z + 8.8], 4.4, 5, 0.09, WIN),
            *clinic(0.67, 0.68, hi, 0.93, z, 2, left=2, right=2),
            *clinic(lo, 0.72, 0.25, 0.93, z, 2, left=2, right=2),
            *ambulance(0.37, 0.82, z),
        ]
    return parts


def round_ward(uc, vc, r, z, floors):
    """丸い病棟: 階ごとに壁の帯と窓の帯が交互に巻く。返すのは形の並びと屋上の高さ。"""
    parts = []
    for i in range(floors):
        zi = z + 4.9 * i
        parts.append(cylinder(uc, vc, r, zi, 2.4, c=HOSPITAL_BEIGE))
        parts.append(cylinder(uc, vc, r - 0.004, zi + 2.4, 2.5, c=WIN))
    top = z + 4.9 * floors
    parts.append(cylinder(uc, vc, r, top, 2.2, c=HOSPITAL_BEIGE, cap_c=HOSPITAL_ROOF))
    return parts, top + 2.2


def hospital_round(t):
    """病院（2）: 丸い病棟。低い外来の棟の上に、窓の帯が巻いた丸い病棟と、印の付いた階段室。
    規模が上がると、右に箱形の病棟、丸い病棟の屋上にヘリの降りる所、手前に救急の棟を足す。"""
    z = 0.8
    lo = {1: 0.1, 2: 0.09, 3: 0.08, 4: 0.07}[t]
    hi = 1 - lo
    vf = 0.66  # 外来の棟の手前の面
    base = z + 9.4  # 外来の棟の屋上
    uc, vc, r = (0.36, 0.36, 0.22) if t == 1 else (lo + 0.21, 0.32, 0.2)
    us = uc + r + 0.01  # 階段室の左の端
    round_parts, roof = round_ward(uc, vc, r, base, 4)
    beige = HOSPITAL_BEIGE
    parts = [
        *tiered(0, box(0.04, 0.04, 0.96, 0.96, 0, z, CONCRETE, PAVEMENT)),
        *tiered(0, patch([(0.07, 0.72), (0.93, 0.72), (0.93, 0.93), (0.07, 0.93)], ROAD, z)),
        # 外来の棟（1 階）
        box(lo, lo, hi, vf, z, 8.6, beige),
        box(lo, lo, hi, vf, z + 8.6, 0.8, HOSPITAL_BEIGE_CAP, HOSPITAL_ROOF),
        *pane_row("v", vf, lo + 0.02, 0.44, [z + 1.8], 4.4, 3, 0.08, WIN),
        *pane_row("v", vf, 0.46, 0.6, [z], 5.4, 1, 0.1, WIN_DARK),
        *pane_row("v", vf, 0.62, hi - 0.02, [z + 1.8], 4.4, 2, 0.09, WIN),
        *pane_row("u", hi, lo + 0.02, vf - 0.02, [z + 1.8], 4.4, 4, 0.1, WIN),
        *porch(0.45, 0.61, vf, z),
        *round_parts,
        # 階段室（丸い病棟より 1 段高い）と印
        box(us, vc - 0.12, us + 0.19, vc + 0.12, base, 27.4, beige),
        box(
            us, vc - 0.12, us + 0.19, vc + 0.12, base + 27.4, 0.9, HOSPITAL_BEIGE_CAP, HOSPITAL_ROOF
        ),
        *medical_sign("v", vc + 0.12, us + 0.095, base + 22.4, 2.7),
        *pane_row("v", vc + 0.12, us, us + 0.19, [base + 2.4], 14.6, 1, 0.055, WIN),
    ]
    if t == 1:
        return [
            *parts,
            *pane_row("u", us + 0.19, vc - 0.12, vc + 0.12, [base + 2.4], 21.6, 1, 0.06, WIN),
            *ambulance(0.64, 0.79, z),
            *broadleaf(0.12, 0.93, 2.2, 6.5, z),
        ]
    uw = us + 0.19
    parts += ward(uw, lo + 0.02, hi - 0.02, vc + 0.1, base, 4, wall=beige)
    if t == 2:
        return [
            *parts,
            *ambulance(0.64, 0.79, z),
            *broadleaf(0.12, 0.93, 2.2, 6.5, z),
        ]
    parts += helipad(uc, vc, 0.14, roof, round_pad=True)
    if t == 3:
        return [
            *parts,
            *clinic(0.66, 0.68, hi, 0.92, z, 1, left=0, right=2, wall=beige),
            *pane_row("v", 0.92, 0.68, hi - 0.02, [z], 5.8, 2, 0.095, "#8f9aa3"),
            *ambulance(0.34, 0.81, z),
            *broadleaf(0.12, 0.93, 2.2, 6.5, z),
        ]
    return [
        *parts,
        *clinic(0.67, 0.68, hi, 0.93, z, 2, left=2, right=2, wall=beige),
        *clinic(lo, 0.72, 0.25, 0.93, z, 2, left=2, right=2, wall=beige),
        *ambulance(0.37, 0.82, z),
    ]


SIZE_TIERS = {
    "steel_mill": steel_mill,
    "machinery_plant": machinery_plant,
    "building_materials_plant": building_materials_plant,
    "food_factory": food_factory,
    "consumer_goods_factory": consumer_goods_factory,
    "thermal_power_plant": thermal_power_plant,
    "refinery": refinery,
    "aluminium_smelter": aluminium_smelter,
    "textile_mill": textile_mill,
    "automobile_plant": automobile_plant,
    "auto_parts_plant": auto_parts_plant,
    "arms_plant": arms_plant,
    "copper_smelter": copper_smelter,
    "scrap_yard": scrap_yard,
    "electric_furnace": electric_furnace,
    "electronics_plant": electronics_plant,
    "missile_plant": missile_plant,
    "radar": radar_tiers,
    "air_defense": air_defense_tiers,
    "barracks": barracks,
    "department_store": department_store,
    "school": school,
    "fortress": fortress_tiers,
    "missile_base": missile_base_tiers,
    "police": police,
    "university": university,
    "hospital": hospital,
}
for _name, _tiers in SIZE_TIERS.items():
    for _t in (2, 3, 4):
        SHAPES[f"facility/{_name}@s{_t}"] = _tiers(_t)
for _t in (2, 3, 4):
    SHAPES[f"facility/thermal_power_plant+fuel@s{_t}"] = thermal_power_plant(_t, fuel=True)

for _name in (
    "steel_mill",
    "machinery_plant",
    "building_materials_plant",
    "food_factory",
    "consumer_goods_factory",
    "thermal_power_plant",
    "refinery",
    "textile_mill",
    "automobile_plant",
    "auto_parts_plant",
    "copper_smelter",
    "missile_plant",
    "scrap_yard",
    "electric_furnace",
):
    SHAPES[f"facility/{_name}"] = SIZE_TIERS[_name](1)  # 規模 1 も同じ関数から
SHAPES["facility/thermal_power_plant+fuel"] = thermal_power_plant(1, fuel=True)
# 銅くずを集める回収業者（作り方 copper。theme.yaml の sprite_looks）: くずの山と塊を銅の色に
SHAPES["facility/scrap_yard+copper_scrap"] = scrap_yard(1, copper=True)
for _t in (2, 3, 4):
    SHAPES[f"facility/scrap_yard+copper_scrap@s{_t}"] = scrap_yard(_t, copper=True)
SHAPES["facility/mine"] = mine()
for _ore, _c in MINE_ORES.items():
    SHAPES[f"facility/mine+{_ore}"] = mine(_c, drums=_ore == "uranium_ore")
SHAPES["housing/village"] = village()
SHAPES["housing/town"] = town()
SHAPES["unit/armor"] = battle_tank()
SHAPES["facility/exploration_team"] = exploration_team()
SHAPES["overlay/pylon"] = pylon("u")
SHAPES["overlay/pylon@y"] = pylon("v")

# 複数パターンの絵（建てた時に 1 つに決まる。theme.yaml の sprite_variants）。名前のままが 1 つ目、
# ~2・~3 が 2 つ目・3 つ目（ファイル名は -v2・-v3。sprite_file）。
# 規模の段がある施設は、パターンごとに全部の段を描く
SHAPES["facility/trading"] = trading_glass()
SHAPES["facility/trading~2"] = trading_twin()
SHAPES["facility/trading~3"] = trading_round()
SHAPES["facility/trading=planned"] = trading_planned()  # 計画経済の国の商社
SHAPES["facility/monument_tower"] = tower_lattice()
SHAPES["facility/monument_tower~2"] = tower_needle()
SHAPES["facility/monument_tower~3"] = tower_diagrid()
SHAPES["facility/bank"] = bank_temple()
SHAPES["facility/bank~2"] = bank_modern()
SHAPES["facility/bank~3"] = bank_dome()
SHAPES["facility/stock_exchange"] = stock_exchange_modern()
SHAPES["facility/stock_exchange~2"] = stock_exchange_classic()
ALTERNATES["facility/stock_exchange_vault"] = stock_exchange_vault()
ALTERNATES["facility/stock_exchange_drum"] = stock_exchange_drum()
SHAPES["housing/city~2"] = city_nightlife()
SHAPES["housing/city~3"] = city_residential()
for _name, _tiers, _looks in (
    ("department_store", department_store, 3),
    ("school", school, 2),
    ("university", university, 2),
    ("hospital", hospital, 2),
):
    SHAPES[f"facility/{_name}"] = _tiers(1)
    for _look in range(2, _looks + 1):
        SHAPES[f"facility/{_name}~{_look}"] = _tiers(1, _look)
        for _t in (2, 3, 4):
            SHAPES[f"facility/{_name}~{_look}@s{_t}"] = _tiers(_t, _look)


def render(
    prims: list[Prim],
    style: dict,
    *,
    canvas: tuple[int, int, int, int] | None = None,
    group: bool = False,
) -> str:
    """面の陰影を付けて描く。小さな印の canvas は幅・高さ・x移動・y移動。
    group は、同じ色の面が続くとき色の指定を <g> にまとめる（見た目は同じで、窓の多い大きな絵の
    ファイルを小さくする）。"""
    prims = order(prims)
    faces = [f for p in prims for f in p.faces]
    # 縦の大きさ: いちばん上の点が絵の上の端に来るよう、全体を下へずらす
    ys = [y for f in faces for _, y in f.points]
    ys += [f.ymin for f in faces if f.path]
    top = min(min(ys), 0.0)
    off = math.ceil(-top) + 1
    # 下の頂点より下に出るもの（海の高さまで下げた水面）があれば、そのぶん下へ伸ばす。
    # そのときは theme.yaml の anchor を [32, TILE_H + off] にする（main が書き出す）
    below = max(ys) - TILE_H
    height = TILE_H + off + (math.ceil(below) if below > 0.01 else 0)
    width, dx = TILE_W, 0
    if canvas:
        width, height, dx, off = canvas
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}">',
        f'<g transform="translate({dx} {off})" stroke-linejoin="round" stroke-width="0.4">',
    ]
    if canvas:
        # 面を塗る前に各部品の外縁だけを暗く広げる。内側の面の境界は塗り戻す。
        # 離れた兵をまとめる枠は作らない。
        for f in faces:
            pts = " ".join(f"{x:.2f},{y:.2f}" for x, y in f.points)
            out.append(
                f'<polygon points="{pts}" fill="{COAL}" stroke="{COAL}" stroke-width="1.1"/>'
            )
    open_color = None  # group のとき、今開いている <g> の色
    for f in faces:
        color = _color(style, f)
        width = f' stroke-width="{2 * f.bleed:g}"' if f.bleed else ""
        grouped = group and not width
        if open_color is not None and (not grouped or color != open_color):
            out.append("</g>")
            open_color = None
        if grouped and open_color is None:
            out.append(f'<g fill="{color}" stroke="{color}">')
            open_color = color
        paint = "" if grouped else f' fill="{color}" stroke="{color}"{width}'
        if f.path:
            out.append(f'<path d="{f.path}"{paint}/>')
        else:
            pts = " ".join(f"{x:.2f},{y:.2f}" for x, y in f.points)
            out.append(f'<polygon points="{pts}"{paint}/>')
    if open_color is not None:
        out.append("</g>")
    out += ["</g>", "</svg>"]
    return "\n".join(out) + "\n"


def _color(style: dict, face: Face) -> str:
    k = style[face.shade] if face.k is None or style is STYLES["flat"] else face.k
    base = style["base"]
    if style is STYLES["color"]:
        base = tuple(int(face.color[i : i + 2], 16) for i in (1, 3, 5))
    r, g, b = (round(c * k) for c in base)
    return f"#{r:02x}{g:02x}{b:02x}"


MAX_PLAIN_BYTES = (
    95_000  # これを超える絵は render(group=True) で書く（テーマの絵は 1 枚 100KB まで）
)


def sprite_file(name: str) -> str:
    """絵の名前（theme.yaml の名前）からファイル名（拡張子なし）。パターンの印 ~ は -v に替える。

    Windows はファイルに短い名前（8.3 形式。school@s3.svg → SCHOOL~2.SVG）を付けるので、
    名前に ~数字 の入ったファイル（school~2.svg）を置くと、先に置いたファイルの短い名前と
    ぶつかって置けないことがある（12-04 Steam 版の包みの展開で起きた）。
    """
    return name.replace("~", "-v")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("out", type=Path)
    parser.add_argument("--style", choices=list(STYLES), default="color")
    parser.add_argument(
        "--spare", type=Path, help="ゲームで使わない別の案（ALTERNATES）を書き出すフォルダ"
    )
    args = parser.parse_args()
    if args.spare:
        for name, prims in ALTERNATES.items():
            path = args.spare / f"{sprite_file(name)}.svg"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(render(prims, STYLES[args.style]), encoding="utf-8")
        print(f"別の案 {len(ALTERNATES)} 枚を {args.spare} に書きました")
    for name, prims in SHAPES.items():
        path = args.out / f"{sprite_file(name)}.svg"
        path.parent.mkdir(parents=True, exist_ok=True)
        canvas = (28, 28, -18, -4) if name.startswith("unit/") else None
        svg = render(prims, STYLES[args.style], canvas=canvas)
        if len(svg.encode()) > MAX_PLAIN_BYTES:  # 窓の多い絵は色をまとめて 100KB に収める
            svg = render(prims, STYLES[args.style], canvas=canvas, group=True)
        path.write_text(svg, encoding="utf-8")
        if canvas:
            continue
        height = int(svg.split('height="', 1)[1].split('"', 1)[0])
        off = int(svg.split("translate(0 ", 1)[1].split(")", 1)[0])
        if height > TILE_H + off:
            print(f"  {name}: theme.yaml に anchor: [{TILE_W // 2}, {TILE_H + off}]")
    print(f"{len(SHAPES)} 枚を {args.out} に書きました")


if __name__ == "__main__":
    main()
