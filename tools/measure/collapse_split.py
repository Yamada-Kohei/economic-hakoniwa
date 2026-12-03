"""崩れの表を「ターンの前後」と「島の体制ごと」に分けて並べる（台帳 P1）。読むだけ。

`measure batch` の結果の JSON（1 つのファイルか、フォルダの中の全部）の `collapse.found` を読み、
崩れが始まったターン（`first`）が `--split`（初めは 240）以前か後か、島の体制（市場・混合・計画）で
組み分けして、種類ごとの崩れた島の数を並べます。数え方は変えません（`gate.py` の崩れの見張りの
結果をそのまま集計するだけ）。既存の `measure compare` の表（組・種類ごとの前後の版の比べ）には
触らず、別の表として出します。

    python tools/measure/collapse_split.py runs/main-full
    python tools/measure/collapse_split.py runs/main-full runs/new-full --split 240 --out split.md
    python tools/measure/collapse_split.py runs/main-full --by-scenario

- 島の体制は `島 N（market）` の行から取る。崩れの行に体制がなければ、関門の窓の行から補う。
  どこにもなければ「不明」の列に入れる。
- 後ろ（`--split` より後）に崩れが出うるのは、`--split` より長く回した結果だけ。短い結果だけ
  のときは「後」の列がすべて 0 になるので、表の頭に「後まで回した組の数」を出す。
- 同じ島が同じ種類で 1 回だけ数える（`found` は島ごと・種類ごとに 1 つ）。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

SPLIT = 240
REGIMES = ("market", "mixed", "planned")
REGIME_NAMES = {"market": "市場", "mixed": "混合", "planned": "計画", "?": "不明"}
# 日本語の体制の名前（packs/base/locale/ja/regimes.yaml）で書かれていても読めるようにする
REGIME_ALIAS = {"市場経済": "market", "混合経済": "mixed", "計画経済": "planned"}
ISLAND_REGIME = re.compile(r"島 (\d+)（([^）]+)）")


def regime_key(raw: str) -> str:
    raw = REGIME_ALIAS.get(raw, raw)
    return raw if raw in REGIMES else "?"


def read_results(paths: Iterable[Path]) -> list[dict[str, Any]]:
    """結果の JSON を読む（フォルダなら中の *.json 全部、読めないものは飛ばす）。"""
    out = []
    for path in paths:
        files = sorted(path.glob("*.json")) if path.is_dir() else [path]
        for f in files:
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(data, dict) and "collapse" in data:
                out.append(data)
    return out


def island_regimes(data: Mapping[str, Any]) -> dict[int, str]:
    """島 → 体制。崩れの行と関門の窓の行の「島 N（体制）」から集める。"""
    found: dict[int, str] = {}
    lines = [c.get("line", "") for c in data["collapse"].get("found", [])]
    for window in data.get("windows", {}).values():
        lines += window.get("gate", {}).get("lines", [])
    for line in lines:
        for m in ISLAND_REGIME.finditer(line):
            found.setdefault(int(m.group(1)), regime_key(m.group(2)))
    return found


def split_one(data: Mapping[str, Any], split: int = SPLIT) -> Counter[tuple[str, str, str]]:
    """(種類, 前か後, 体制) ごとの崩れの数。前は first <= split、後は first > split。"""
    regimes = island_regimes(data)
    out: Counter[tuple[str, str, str]] = Counter()
    for c in data["collapse"].get("found", []):
        m = ISLAND_REGIME.search(c.get("line", ""))
        regime = regime_key(m.group(2)) if m else regimes.get(c["island"], "?")
        when = "before" if c["first"] <= split else "after"
        out[(c["kind"], when, regime)] += 1
    return out


def table(
    results: list[Mapping[str, Any]], split: int = SPLIT, by_scenario: bool = False
) -> list[str]:
    """種類ごと（by_scenario なら場面×種類ごと）の、前後×体制の表の行。"""
    counts: dict[tuple[str, str], Counter[tuple[str, str]]] = {}
    for data in results:
        scene = data["scenario"] if by_scenario else "全場面"
        for (kind, when, regime), n in split_one(data, split).items():
            counts.setdefault((scene, kind), Counter())[(when, regime)] += n
    seen = {r for c in counts.values() for _, r in c}
    cols = [r for r in (*REGIMES, "?") if r in seen or r in REGIMES]
    head = ["場面", "種類"] if by_scenario else ["種類"]
    head += [
        f"{label}{REGIME_NAMES[r]}" for label in (f"{split}以前 ", f"{split}より後 ") for r in cols
    ]
    head.append("合計")
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    total: Counter[tuple[str, str]] = Counter()
    for (scene, kind), c in sorted(counts.items()):
        cells = [str(c[(w, r)]) for w in ("before", "after") for r in cols]
        lines.append(
            "| "
            + " | ".join([*([scene] if by_scenario else []), kind, *cells, str(sum(c.values()))])
            + " |"
        )
        total.update(c)
    if not counts:
        lines.append("| （崩れなし） |" + " |" * (len(head) - 1))
        return lines
    cells = [str(total[(w, r)]) for w in ("before", "after") for r in cols]
    lines.append(
        "| "
        + " | ".join(
            [*(["全場面"] if by_scenario else []), "**合計**", *cells, str(sum(total.values()))]
        )
        + " |"
    )
    return lines


def render(
    labelled: list[tuple[str, list[Mapping[str, Any]]]],
    split: int = SPLIT,
    by_scenario: bool = False,
) -> str:
    lines = [
        f"# 崩れの表（{split} ターンの前後 × 島の体制）",
        "",
        f"前 = 崩れが始まったターンが {split} 以前、後 = {split} より後。",
        "数は「崩れた島 × 種類」の件数。",
        "崩れに入れない動き（技術の広まりなど）は含めない。",
    ]
    for label, results in labelled:
        reach = sum(1 for r in results if r.get("turns", 0) > split)
        lines += [
            "",
            f"## {label}（{len(results)} 組、うち {split} ターンより後まで回した組 {reach}）",
            "",
            *table(results, split, by_scenario),
        ]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument(
        "paths", nargs="+", type=Path, help="結果の JSON のフォルダかファイル（複数なら別の表）"
    )
    ap.add_argument("--split", type=int, default=SPLIT, help="前後の境のターン（初めは 240）")
    ap.add_argument("--by-scenario", action="store_true", help="場面ごとの行にする")
    ap.add_argument("--out", type=Path, help="表を書くファイル（なければ標準出力）")
    args = ap.parse_args(argv)
    labelled = [(str(p), read_results([p])) for p in args.paths]
    if not any(results for _, results in labelled):
        print("結果の JSON（collapse の欄のあるもの）が見つかりません", file=sys.stderr)
        return 2
    text = render(labelled, args.split, args.by_scenario)
    if args.out:
        args.out.write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
