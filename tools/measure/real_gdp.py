"""測りの集計で使う実質 GDP の数え方（読むだけ）。

12-02・12-03 の測りで、1200 ターンの組の「実質 GDP（GDP ÷ 物価指数 × 100 を島ごとに足す）」
の合計が、同じ種の切どうしでも 2.97 兆・2,950 億・マイナス 172 億と桁ごと跳ねた。
物価指数がゼロ近くの島が 1 つでもあると、その島の割り算（名目 ÷ ほぼ 0）が合計を支配するため。

この道具は、どの集計台本でも同じ数え方になるよう、次の 3 つをそろえる。

1. 島×ターンの実質 GDP は「名目 GDP ÷ 物価指数 × 100」（今までと同じ）。ただし、物価指数が
   `CPI_FLOOR`（建国の 100 の 1/20）より下か、人口が 0 の島×ターンは「数えられない」として足さず、
   除いた島と回数を必ず書き出す（黙って捨てない）。
2. 合計のほかに、島ごとの実質 GDP の中央値を出す。1 島の外れ値に引っ張られない。
3. 切と入の比べは、同じ種・同じ島どうしの比（入 ÷ 切）の中央値も出す。合計の比は 1 島で動くため。

    python tools/measure/real_gdp.py runs/a.jsonl                     # simulate --series の出力
    python tools/measure/real_gdp.py runs/off.jsonl runs/on.jsonl --last 100
    python tools/measure/real_gdp.py runs/off.jsonl.gz --floor 5 --min-population 1

集計台本からは関数を使う（台本は作業ツリーの直下で回るので、`sys.path` に `tools/measure` を足して
`import real_gdp`）:

    rows = [{"t": 1200, "island": 3, "gdp": 1.2e9, "cpi": 140.0, "population": 7e5}, ...]
    s = real_gdp.summarize(rows, last=100)
    s["total"], s["median"], s["excluded"]
"""

from __future__ import annotations

import argparse
import gzip
import json
import statistics
import sys
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

CPI_FLOOR = 5.0  # 建国の物価指数 100 の 1/20。これより下は割り算が合計を支配するので数えない
MIN_POPULATION = 1


def island_real_gdp(
    gdp: float,
    cpi: float,
    population: float,
    *,
    floor: float = CPI_FLOOR,
    min_population: float = MIN_POPULATION,
) -> float | None:
    """島×ターンの実質 GDP（名目 ÷ 物価指数 × 100）。数えられない時は None。"""
    if population < min_population or not cpi or cpi < floor:
        return None
    return gdp * 100.0 / cpi


def read_series(path: Path) -> list[dict[str, Any]]:
    """simulate --series の JSON Lines（.gz も可）を読む。"""
    opener = gzip.open if path.suffix == ".gz" else open
    out = []
    with opener(path, "rt", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def summarize(
    rows: Iterable[Mapping[str, Any]],
    *,
    last: int = 100,
    floor: float = CPI_FLOOR,
    min_population: float = MIN_POPULATION,
) -> dict[str, Any]:
    """最後の last ターンの、島ごとの実質 GDP の平均と、その合計・中央値・除いた島。

    rows の 1 行は 1 島×1 ターン（"t"・"island"・"gdp"・"cpi"・"population"）。島ごとの平均は、
    窓の中で数えられたターンだけの平均。窓の中で 1 ターンも数えられなかった島は合計に入れない。
    """
    rows = list(rows)
    if not rows:
        return {"total": 0.0, "median": 0.0, "islands": {}, "excluded": {}, "window": None}
    end = max(r["t"] for r in rows)
    start = end - last + 1
    kept: dict[Any, list[float]] = {}
    excluded: dict[Any, dict[str, Any]] = {}
    for r in rows:
        if not start <= r["t"] <= end:
            continue
        iid = r["island"]
        value = island_real_gdp(
            r.get("gdp", 0) or 0,
            r.get("cpi", 0) or 0,
            r.get("population", 0) or 0,
            floor=floor,
            min_population=min_population,
        )
        if value is None:
            e = excluded.setdefault(iid, {"turns": 0, "min_cpi": None, "first": r["t"]})
            e["turns"] += 1
            cpi = r.get("cpi", 0) or 0
            e["min_cpi"] = cpi if e["min_cpi"] is None else min(e["min_cpi"], cpi)
            e["first"] = min(e["first"], r["t"])
            kept.setdefault(iid, [])
            continue
        kept.setdefault(iid, []).append(value)
    islands = {iid: sum(v) / len(v) for iid, v in kept.items() if v}
    return {
        "total": sum(islands.values()),
        "median": statistics.median(islands.values()) if islands else 0.0,
        "islands": islands,
        "excluded": excluded,
        "window": (start, end),
    }


def paired_ratio(off: Mapping[Any, float], on: Mapping[Any, float]) -> dict[str, Any]:
    """同じ島どうしの比（入 ÷ 切）の中央値。切が 0 以下の島と、片方にしかない島は数えない。"""
    ratios = [on[i] / off[i] for i in sorted(off, key=str) if i in on and off[i] > 0]
    return {
        "median": statistics.median(ratios) if ratios else None,
        "islands": len(ratios),
        "total_ratio": (sum(on.values()) / sum(off.values())) if sum(off.values()) > 0 else None,
    }


def report(paths: list[Path], last: int, floor: float, min_population: float) -> str:
    head = f"実質 GDP（最後の {last} ターンの島ごとの平均。物価指数 {floor} 未満・人口 0 は除く）"
    lines = [head, ""]
    summaries = []
    for path in paths:
        s = summarize(read_series(path), last=last, floor=floor, min_population=min_population)
        summaries.append(s)
        lines.append(
            f"- {path.name}: 合計 {s['total']:,.0f}・島の中央値 {s['median']:,.0f}・"
            f"数えた島 {len(s['islands'])}・除いた島 {len(s['excluded'])}"
        )
        for iid, e in sorted(s["excluded"].items(), key=lambda kv: str(kv[0])):
            lines.append(
                f"  - 除いた: 島 {iid}（{e['turns']} ターン、{e['first']} ターン目から、"
                f"物価指数の最小 {e['min_cpi']:.4g}）"
            )
    if len(summaries) == 2:
        p = paired_ratio(summaries[0]["islands"], summaries[1]["islands"])
        if p["median"] is not None:
            lines.append("")
            lines.append(
                f"2 つ目 ÷ 1 つ目: 同じ島どうしの比の中央値 {p['median']:.4f}"
                f"（{p['islands']} 島）、"
                f"合計の比 {p['total_ratio']:.4f}"
            )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "series", nargs="+", type=Path, help="simulate --series の出力（1 つか 2 つ）"
    )
    parser.add_argument("--last", type=int, default=100, help="最後の何ターンを平均するか")
    parser.add_argument("--floor", type=float, default=CPI_FLOOR, help="これより低い物価指数は除く")
    parser.add_argument("--min-population", type=float, default=MIN_POPULATION)
    args = parser.parse_args(argv)
    print(report(args.series, args.last, args.floor, args.min_population))
    return 0


if __name__ == "__main__":
    sys.exit(main())
