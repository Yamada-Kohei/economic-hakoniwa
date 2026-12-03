"""規模の絵（@s2〜@s4）で背がどれだけ伸びているかの一覧（docs/map-art.md「複数パターン」の前の段落）。

12-04 本人「規模が上がったとき、意味もなく高くなってる建物が散見される」。規模の絵は背を高くせず、
敷地を埋める・棟や設備を増やすことで表す。この道具は theme.yaml の絵ごとに、基準点から絵の上端までの
高さ（ピクセル）を、名前のままの絵（規模 1）と規模の段ごとに並べ、
伸びが --limit を超える物に印を付ける。

    python tools/sprites/size_heights.py            # 全部
    python tools/sprites/size_heights.py --over     # 伸びすぎの物だけ
    python tools/sprites/size_heights.py --limit 6  # 許す伸び（既定 8 ピクセル = 地面 1 段）

高さは SVG の height（と theme.yaml の anchor の y）から読む。silhouette.py の絵は上の余白を詰めて
書き出すので、これが見た目の背の高さになる。
"""

from __future__ import annotations

import argparse
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import yaml

THEME = Path(__file__).resolve().parents[2] / "server" / "static" / "themes" / "default"
TIER = re.compile(r"^(?P<base>.+?)@s(?P<tier>\d)$")


def _height(spec: str | dict) -> float | None:
    """基準点から絵の上端までの高さ（ピクセル。倍率込み）。SVG 以外は None。"""
    s = spec if isinstance(spec, dict) else {"file": spec}
    path = THEME / s["file"]
    if path.suffix != ".svg":
        return None
    root = ET.parse(path).getroot()
    h = float(re.sub(r"px$", "", root.get("height", "0")))
    scale = s.get("scale", 1)
    return (s["anchor"][1] if "anchor" in s else h) * scale


def rows(sprites: dict) -> list[tuple[str, list[float | None]]]:
    """(名前のままの名前, [規模 1 の高さ, @s2, @s3, @s4]) の並び。規模の絵のある物だけ。"""
    tiers: dict[str, dict[int, float | None]] = {}
    for key, spec in sprites.items():
        m = TIER.match(key)
        if m and m["base"] in sprites:
            tiers.setdefault(m["base"], {})[int(m["tier"])] = _height(spec)
    out = []
    for base in sorted(tiers):
        heights = [_height(sprites[base])] + [tiers[base].get(t) for t in (2, 3, 4)]
        out.append((base, heights))
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--limit", type=float, default=8, help="許す背の伸び（ピクセル）")
    parser.add_argument("--over", action="store_true", help="伸びすぎの物だけ出す")
    args = parser.parse_args()
    with (THEME / "theme.yaml").open(encoding="utf-8") as fh:
        sprites = yaml.safe_load(fh)["sprites"]
    print(f"{'名前':<44} {'規模1':>6} {'@s2':>6} {'@s3':>6} {'@s4':>6} {'伸び':>6}")
    for base, heights in rows(sprites):
        known = [h for h in heights if h is not None]
        grow = max(known) - known[0] if known else 0
        over = grow > args.limit
        if args.over and not over:
            continue
        cells = " ".join(f"{h:>6.0f}" if h is not None else f"{'-':>6}" for h in heights)
        print(f"{base:<44} {cells} {grow:>+6.0f}{'  ← 伸びすぎ' if over else ''}")


if __name__ == "__main__":
    main()
