"""島の俯瞰図の海に浮かべる船の絵（ship/）を作る。標準ライブラリだけで動く。

案6（商船）と W-100（艦隊）の絵。形は港と軍港の絵に描いてある船と同じ物
（tools/sprites/silhouette.py の container_ship と warship）を使う（11-29 本人「港、軍港にある
船と同じやつがいいんじゃないの」）。商船は港のコンテナ船、フリゲートは軍港の護衛艦、
小さな軍艦は護衛艦を 0.8 倍、輸送船はコンテナ船を軍の色にした物、潜水艦は同じ作りの低い船体。

使い方: python tools/sprites/ship_sprites.py
server/static/themes/default/sprites/ship/ の下に SVG を書き、theme.yaml に書く
基準点（水面の船の真ん中）を標準出力に出す。
"""

from __future__ import annotations

from pathlib import Path

import silhouette as sil

OUT = Path(__file__).resolve().parents[2] / "server/static/themes/default/sprites/ship"

# 港の絵の船は u 0.78〜0.96・v 0.14〜0.9、軍港の護衛艦は u 0.77〜0.89・v 0.1〜0.8
MERCHANT_CENTER = (0.87, 0.52)
WARSHIP_CENTER = (0.83, 0.45)

# 輸送船は港のコンテナ船と同じ形で、色を軍の色にする
TRANSPORT_COLORS = {
    "RED": "MILITARY_DARK",
    "CONTAINER_BLUE": "MILITARY",
    "YELLOW": "MILITARY_DARK",
    "COPPER": "MILITARY",
    "HULL_DARK": "NAVY_GRAY",
}


def submarine(s: sil.Side, wz: float) -> list:
    """低く長い黒い船体と、中ほどの司令塔（軍港の護衛艦と同じ作り方）。"""
    return [
        s.ship(0.79, 0.16, 0.87, 0.78, wz, 2.4, 0.18, sil.COAL, sil.DARK, along="v"),
        s.box(0.805, 0.42, 0.855, 0.54, wz + 2.4, 4.6, sil.DARK, sil.COAL),
        s.cylinder(0.83, 0.46, 0.004, wz + 7, 3.5, c=sil.IRON),
    ]


def recolored(prims: list) -> list:
    """面の色を輸送船の色に替えた写し。"""
    table = {getattr(sil, a): getattr(sil, b) for a, b in TRANSPORT_COLORS.items()}
    for prim in prims:
        for face in prim.faces:
            face.color = table.get(face.color, face.color)
    return prims


def svg_of(prims: list, center: tuple[float, float], scale: float = 1.0) -> tuple[str, int, int]:
    """面の絵を作り、水面の船の真ん中を基準点にして返す。scale は基準点を中心に縮める。"""
    svg = sil.render(prims, sil.STYLES["color"])
    off = int(svg.split("translate(0 ", 1)[1].split(")", 1)[0])
    x, y = sil.iso(center[0], center[1], 0)
    ax, ay = round(x), round(y + off)
    if scale != 1.0:
        head, body = svg.split("\n", 1)
        body = body.rsplit("</svg>", 1)[0]
        svg = (
            f'{head}\n<g transform="translate({ax} {ay}) scale({scale}) translate({-ax} {-ay})">\n'
            f"{body}</g>\n</svg>\n"
        )
    return svg, ax, ay


def main() -> None:
    s = sil.Side("se")
    ships = {
        "merchant": svg_of(sil.container_ship(s, 0), MERCHANT_CENTER),
        "transport": svg_of(recolored(sil.container_ship(s, 0)), MERCHANT_CENTER),
        "frigate": svg_of(sil.warship(s, 0), WARSHIP_CENTER),
        "corvette": svg_of(sil.warship(s, 0), WARSHIP_CENTER, scale=0.8),
        "submarine": svg_of(submarine(s, 0), WARSHIP_CENTER),
    }
    OUT.mkdir(parents=True, exist_ok=True)
    for name, (svg, ax, ay) in ships.items():
        (OUT / f"{name}.svg").write_text(svg, encoding="utf-8")
        print(f"ship/{name}: anchor [{ax}, {ay}]")


if __name__ == "__main__":
    main()
