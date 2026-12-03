"""測りの集計で使う実質 GDP の数え方（読むだけ）。

12-02・12-03 の測りで、1200 ターンの組の「実質 GDP（GDP ÷ 物価指数 × 100 を島ごとに足す）」
の合計が、同じ種の切どうしでも 2.97 兆・2,950 億・マイナス 172 億と桁ごと跳ねた。
調べ（cpi-collapse-1203、plan 種 17〜22 × 1200 ターン）では、物価指数がゼロ近くに落ちる島は無く
（最小 72）、跳ねの元は名目 GDP の側だった: plan 種 17 の 1 島の名目 GDP が 1 ターンだけ
前後の 3 千〜3 万倍に跳ね（1040・1070・1160 ターン）、計画経済の 1 島の名目 GDP が終盤マイナスに
続いた。1 島の 1 ターンが窓の平均と合計を支配する。

この道具は、どの集計台本でも同じ数え方になるよう、次の 3 つをそろえる。

1. 島×ターンの実質 GDP は「名目 GDP ÷ 物価指数 × 100」（今までと同じ）。ただし、物価指数が
   `CPI_FLOOR`（建国の 100 の 1/20）より下か、人口が 0 の島×ターンは「数えられない」として足さず、
   除いた島と回数を必ず書き出す（黙って捨てない）。
2. 島ごとの窓の値は、窓の中のターンの平均ではなく中央値にする（1 ターンの跳ねに引っ張られない）。
   島ごとの中央値の `SPIKE` 倍を超えたターンは「跳ねたターン」として書き出す。窓の中央値が
   マイナスの島（GDP が続けてマイナスなのは数え方の穴で、現実には無い）は合計に足さず、書き出す。
   合計のほかに島ごとの値の中央値も出す。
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

SPIKE = 20.0  # 島の窓の中央値（絶対値）のこの倍を超えたターンを「跳ねた」と書き出す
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
    """最後の last ターンの、島ごとの実質 GDP の中央値と、その合計・中央値・除いた島・跳ねたターン。

    rows の 1 行は 1 島×1 ターン（"t"・"island"・"gdp"・"cpi"・"population"）。島ごとの値は、
    窓の中で数えられたターンだけの中央値。窓の中で 1 ターンも数えられなかった島は合計に入れない。
    """
    rows = list(rows)
    if not rows:
        return {
            "total": 0.0,
            "median": 0.0,
            "islands": {},
            "excluded": {},
            "spikes": [],
            "negative": {},
            "window": None,
        }
    end = max(r["t"] for r in rows)
    start = end - last + 1
    kept: dict[Any, list[tuple[int, float]]] = {}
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
        kept.setdefault(iid, []).append((r["t"], value))
    islands = {iid: statistics.median(x for _, x in v) for iid, v in kept.items() if v}
    spikes = []
    for iid, v in kept.items():
        if not v:
            continue
        base = statistics.median(abs(x) for _, x in v)
        spikes += [
            {"island": iid, "t": t, "value": x, "median": islands[iid]}
            for t, x in v
            if abs(x) > SPIKE * base
        ]
    return {
        "total": sum(x for x in islands.values() if x >= 0),
        "median": statistics.median(islands.values()) if islands else 0.0,
        "islands": islands,
        "excluded": excluded,
        "spikes": sorted(spikes, key=lambda e: (str(e["island"]), e["t"])),
        "negative": {iid: x for iid, x in islands.items() if x < 0},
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
    head = f"実質 GDP（最後の {last} ターンの島ごとの中央値。物価指数 {floor} 未満・人口 0 は除く）"
    lines = [head, ""]
    summaries = []
    for path in paths:
        s = summarize(read_series(path), last=last, floor=floor, min_population=min_population)
        summaries.append(s)
        lines.append(
            f"- {path.name}: 合計 {s['total']:,.0f}・島の中央値 {s['median']:,.0f}・"
            f"数えた島 {len(s['islands'])}・除いた島 {len(s['excluded'])}・"
            f"跳ねたターン {len(s['spikes'])}・マイナスの島 {len(s['negative'])}"
        )
        for e in s["spikes"]:
            lines.append(
                f"  - 跳ねた: 島 {e['island']} の {e['t']} ターン {e['value']:,.0f}"
                f"（島の中央値 {e['median']:,.0f}）"
            )
        for iid, x in sorted(s["negative"].items(), key=lambda kv: str(kv[0])):
            lines.append(f"  - マイナス: 島 {iid}（窓の中央値 {x:,.0f}）")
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
