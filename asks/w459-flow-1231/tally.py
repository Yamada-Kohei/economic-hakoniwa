"""w459-flow の読み: 国営の商社のお金の直し（FX-127）の形 4 つを、計画経済の国とほかの国に分けて比べる（調べ。合否は README の読み方だけ）。

python -I tally.py <この測りの結果の所> [w459-cash-1231 の結果の所]

2 つ目の所を渡すと、base と cash の数（同じ版・同じ種）をそこから読む。
"""

import json
import os
import statistics
import sys

PLAN = {"plan": (141, 142), "open": (141, 142), "small": (141, 142, 143, 144)}
ARMS = ("base", "cash", "spare", "loan")
LATE = ("t121_180", "t181_300", "t301_end")
END = ("t181_300", "t301_end")
NAMES = ("gdp", "households", "construction", "inventory", "exports", "imports", "treasury", "debt",
         "holdings", "reserves", "sold", "furloughed")  # fmt: skip
FLOW = ("cash", "owed", "held", "reserve", "bill", "sold", "offer", "moved", "x_plan", "x_rest", "got1", "got2",
        "got3", "got4", "cb", "deposit", "lent", "borrowed", "late")  # fmt: skip


def load(bases, name):
    for base in bases:
        for path in (os.path.join(base, name), os.path.join(base, name.split(".")[0], name)):
            if os.path.exists(path):
                with open(path, encoding="utf-8") as fh:
                    return json.load(fh)
    return None


def run_of(bases, arm, scene, seed, kind):
    """新しい測りの名前（w459f-）が先、無ければ前の測り（w459-）。"""
    return load(bases, f"w459f-{arm}-{scene}-s{seed}.{kind}.json") or load(
        bases, f"w459-{arm}-{scene}-s{seed}.{kind}.json"
    )


def part(table, first, regimes, periods):
    """「名前|体制|期間」か「体制|期間」の表の和。"""
    out = 0.0
    for key, value in table.items():
        cells = key.split("|")
        head = cells[0] if len(cells) == 3 else None
        if head == first and cells[-2] in regimes and cells[-1] in periods:
            out += value
    return out


def main(bases):
    rows, flows = {}, {}
    for scene, seeds in PLAN.items():
        for seed in seeds:
            got = {a: run_of(bases, a, scene, seed, "cash") for a in ARMS}
            missing = [a for a, g in got.items() if g is None or g["turns"] != 500]
            if missing:
                print("そろっていない:", scene, seed, missing)
            if "base" in missing or len(missing) == len(ARMS):
                continue
            rows[scene, seed] = got
            flows[scene, seed] = {a: run_of(bases, a, scene, seed, "flow") for a in ARMS}
    if not rows:
        return 1
    groups = {"計画経済の国": ("planned",), "ほかの国": ("market", "mixed")}

    def show(label, name, regimes, use, periods):
        cells = []
        for arm in ARMS[1:]:
            pairs = [
                (part(rows[k]["base"][t], n, regimes, periods), part(rows[k][arm][t], n, regimes, periods))
                for k in use
                if rows[k][arm] is not None
                for t, n in (("made", None) if name == "made" else ("money", name),)
            ]  # fmt: skip
            a, b = sum(p[0] for p in pairs), sum(p[1] for p in pairs)
            if not a:
                cells.append(f"{arm} -（{b:.3g}）")
                continue
            each = [q / p for p, q in pairs if p]
            se = statistics.stdev(each) / len(each) ** 0.5 if len(each) > 1 else 0.0
            cells.append(f"{arm} {b / a:.4f} ± {se:.4f}")
        print(f"  {label:14} " + "  ".join(cells))

    for title, use in (
        ("50 島の世界", [k for k in rows if k[0] != "small"]),
        ("4 島の世界", [k for k in rows if k[0] == "small"]),
    ):
        if not use:
            continue
        for span, periods in (("121 ターン目から終わりまで", LATE), ("181 ターン目から終わりまで", END)):
            print(f"\n== {title} {len(use)} 組（{span}の和の、base との比）")
            for who, regimes in groups.items():
                print(f" {who}")
                show("作った物（初めの値段）", "made", regimes, use, periods)
                for name in NAMES:
                    show(name, name, regimes, use, periods)
        for arm in ARMS:
            have = [k for k in use if rows[k][arm] is not None]
            asked, bought = (
                sum(part(rows[k][arm][t], None, ("planned",), LATE) for k in have) for t in ("asked", "got")
            )
            print(f"  {arm}: 国営の商社が買えた割合 {bought / asked if asked else 0:.3f}")
    for k, by in flows.items():
        have = [a for a in ARMS if by[a] is not None]
        if not have:
            continue
        print(f"\n== {k[0]} 種 {k[1]}: 国営の商社の出入り（1 国 1 か月、100 万。前半 1〜180 ／ 後半 181〜）")
        print("".ljust(10), *[a.rjust(17) for a in have])
        for label in FLOW:
            cells = []
            for a in have:
                pair = []
                for lo, hi in ((0, 180), (180, 10**6)):
                    use = [(key.split("|")[0], v) for key, v in by[a].items() if lo < int(key.split("|")[1]) <= hi]
                    n = sum(v for x, v in use if x == "cells") or 1
                    whole = sum(v for x, v in use if x == label)
                    pair.append(f"{whole:.0f}" if label == "late" else f"{whole / n / 1e6:.2f}")
                cells.append("/".join(pair).rjust(17))
            print(label.ljust(10), *cells)
        if by["base"] is None:
            continue
        print("財ごと（181 ターン目から。1 か月あたり 100 万。売りに出した／売れた ｜ ほかの国が買いたかった／買えた）")
        tables = {a: {} for a in have}
        for a in have:
            months = 0
            for key, v in by[a].items():
                label, start = key.split("|")
                if int(start) > 180:
                    tables[a][label] = tables[a].get(label, 0) + v
                    months += 20 if label == "cells" else 0
            for label in tables[a]:
                tables[a][label] /= max(1, months) * 1e6
        goods = {x.split(":")[1] for a in have for x in tables[a] if x.startswith("moved:")}
        value = {g: [tables[a].get(f"moved:{g}", 0) for a in have] for g in goods}
        for g in sorted(goods, key=lambda x: -max(abs(v - value[x][0]) for v in value[x]))[:10]:
            cells = [
                "{:.0f}/{:.0f}|{:.0f}/{:.0f}".format(
                    *(tables[a].get(f"{t}:{g}", 0) for t in ("offer", "moved", "owant", "ogot"))
                ).rjust(21)
                for a in have
            ]
            print(f"  {g:20}", *cells)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
