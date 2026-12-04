"""地図の止まった印（overlay/stop_<組>）を SVG にする。

使い方: python tools/sprites/stop_marks.py server/static/themes/default/sprites
標準ライブラリだけで動く。

12-05 本人「停止時に建物に上書きされる赤い点。これをもっといい形にしたい」に、比べの絵から
案 1「朱の丸札」を選んだ（共有フォルダ art/stop-mark-20261205/compare.png）。白い縁の朱の丸に、
止まった理由の組（hakoniwa_core/stops.py の GROUPS）ごとの白い記号を描く。建物の右上に小さく置く。
記号は 16 の箱で書き、丸の中に縮めて入れる。
"""

from __future__ import annotations

import argparse
import math
from pathlib import Path

SIZE = 15  # 絵の幅と高さ（地図のピクセル。白い縁を含む）
RED = "#c0392b"  # 朱の丸
RIM = "#ffffff"  # 建物の色と分ける白い縁
INK = "#ffffff"  # 記号
STROKE = 1.7  # 線の記号の太さ（16 の箱で）
GLYPH = 0.634  # 16 の箱を丸の中に縮める倍率


def _gear() -> str:
    """歯車（設備の傷み）: 8 枚の歯と真ん中の穴。"""
    pts = []
    teeth = 8
    for i in range(teeth * 4):
        a = math.pi * 2 * i / (teeth * 4)
        r = 6.4 if i % 4 in (1, 2) else 4.7
        pts.append(f"{8 + r * math.cos(a):.2f} {8 + r * math.sin(a):.2f}")
    outer = "M" + " L".join(pts) + " Z"
    hole = "M10.1 8 A2.1 2.1 0 1 0 5.9 8 A2.1 2.1 0 1 0 10.1 8 Z"
    return f'<path d="{outer} {hole}" fill="{INK}" fill-rule="evenodd"/>'


def _line(d: str) -> str:
    return (
        f'<path d="{d}" fill="none" stroke="{INK}" stroke-width="{STROKE}" '
        'stroke-linecap="round" stroke-linejoin="round"/>'
    )


def _fill(d: str) -> str:
    return f'<path d="{d}" fill="{INK}"/>'


# 組ごとの記号（16 の箱）。組の名前は hakoniwa_core/stops.py の GROUPS と同じ
# （準備中は印を出さない）
MARKS: dict[str, str] = {
    # 売れ行き・注文が足りない: 下向きの矢印
    "sales": _line("M8 3 L8 12.5 M4.5 9 L8 12.5 L11.5 9"),
    # 原料が足りない: 箱
    "inputs": _line(
        "M3.5 6 L8 3.5 L12.5 6 L12.5 11 L8 13.5 L3.5 11 Z M3.5 6 L8 8.5 L12.5 6 M8 8.5 L8 13.5"
    ),
    # 電力: 稲妻
    "power": _fill("M9.5 2 L4.5 9 L8 9 L6.5 14 L11.5 7 L8 7 Z"),
    # お金（賃金・原料・予算を払えない）: 円の記号
    "funds": _line("M4.5 3 L8 8 L11.5 3 M8 8 L8 13.5 M5 8.6 L11 8.6 M5 11 L11 11"),
    # 人手: 人の姿
    "workers": _fill(
        "M10.2 4.8 A2.2 2.2 0 1 0 5.8 4.8 A2.2 2.2 0 1 0 10.2 4.8 Z "
        "M4 13.5 C4 9 5.8 7.6 8 7.6 C10.2 7.6 12 9 12 13.5 Z"
    ),
    # 技術者: 角帽
    "engineers": _fill(
        "M8 3.5 L14.5 6.6 L8 9.7 L1.5 6.6 Z "
        "M4.6 8.4 L4.6 11.2 C6.4 12.9 9.6 12.9 11.4 11.2 L11.4 8.4 L8 10.1 Z"
    )
    + _line("M13.4 7.2 L13.4 11"),
    # 設備の傷み: 歯車
    "equipment": _gear(),
    # 災害: 注意の三角
    "halted": _fill("M8 2.2 L14.6 13.4 L1.4 13.4 Z")
    + f'<path d="M8 6.2 L8 9.6" stroke="{RED}" stroke-width="1.8" stroke-linecap="round"/>'
    + f'<circle cx="8" cy="11.6" r="1" fill="{RED}"/>',
    # 戦争・ミサイル・占領・暴動: 交わる 2 本の剣
    "war": _line("M3.5 3.5 L11.5 11.5 M12.5 3.5 L4.5 11.5 M9.2 12.6 L12.6 9.2 M3.4 9.2 L6.8 12.6"),
    # その他（作り方を替えたターンなど）: 一時停止
    "other": _fill("M4.8 4 h2.4 v8 h-2.4 Z M8.8 4 h2.4 v8 h-2.4 Z"),
}


def svg(group: str) -> str:
    c = SIZE / 2
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{SIZE}" height="{SIZE}" '
        f'viewBox="0 0 {SIZE} {SIZE}">\n'
        f'<circle cx="{c}" cy="{c}" r="{c}" fill="{RIM}"/>\n'
        f'<circle cx="{c}" cy="{c}" r="{c - 1}" fill="{RED}"/>\n'
        f'<g transform="translate({c} {c}) scale({GLYPH}) translate(-8 -8.2)">{MARKS[group]}</g>\n'
        "</svg>\n"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("out", type=Path, help="テーマの sprites のフォルダ")
    args = parser.parse_args()
    folder = args.out / "overlay"
    folder.mkdir(parents=True, exist_ok=True)
    for group in MARKS:
        (folder / f"stop_{group}.svg").write_text(svg(group), encoding="utf-8")
    print(f"{len(MARKS)} 枚を {folder} に書きました")


if __name__ == "__main__":
    main()
