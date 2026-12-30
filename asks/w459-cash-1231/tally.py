"""w459-cash の読み: 国営の商社のお金の直し（FX-127）の 3 本の腕を、計画経済の国とほかの国に分けて比べる（調べ。合否は README の読み方だけ）。

python -I tally.py <結果の所>
"""

import json
import os
import statistics
import sys

PLAN = {"plan": (141, 142), "open": (141, 142), "small": (141, 142, 143, 144)}
ARMS = ("base", "price", "cash")
LATE = ("t121_180", "t181_300", "t301_end")
NAMES = ("gdp", "households", "construction", "inventory", "exports", "imports", "treasury", "debt",
         "subsidy", "holdings", "reserves", "sold", "furloughed", "seated")  # fmt: skip


def load(base, name):
    path = os.path.join(base, name)
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def part(table, first, regimes, periods):
    """「名前|体制|期間」か「体制|期間」の表の和。"""
    out = 0.0
    for key, value in table.items():
        cells = key.split("|")
        head = cells[0] if len(cells) == 3 else None
        if head == first and cells[-2] in regimes and cells[-1] in periods:
            out += value
    return out


def main(base):
    rows = {}
    for scene, seeds in PLAN.items():
        for seed in seeds:
            got = {a: load(base, f"w459-{a}-{scene}-s{seed}.cash.json") for a in ARMS}
            std = {a: load(base, f"w459-{a}-{scene}-s{seed}.w444.json") for a in ARMS}
            if (
                None in got.values()
                or None in std.values()
                or {g["turns"] for g in got.values()} != {500}
            ):
                print("そろっていない:", scene, seed, {a: g and g["turns"] for a, g in got.items()})
                continue
            rows[scene, seed] = (got, std)
    if not rows:
        return 1
    groups = {"計画経済の国": ("planned",), "ほかの国": ("market", "mixed")}

    def show(label, f, use):
        """腕ごとの、切との比（組ごとの和の比と、組ごとの比の揺れ）。"""
        cells = []
        for arm in ARMS[1:]:
            pairs = [(f(rows[k], "base"), f(rows[k], arm)) for k in use]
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
        print(f"\n== {title} {len(use)} 組（121 ターン目から終わりまでの和の、切との比）")
        for who, regimes in groups.items():
            print(f" {who}")
            show(
                "作った物（初めの値段）",
                lambda r, a, g=regimes: part(r[0][a]["made"], None, g, LATE),
                use,
            )
            for name in NAMES:
                show(name, lambda r, a, n=name, g=regimes: part(r[0][a]["money"], n, g, LATE), use)
        for arm in ARMS:
            asked, bought = (
                sum(part(rows[k][0][arm][t], None, ("planned",), LATE) for k in use)
                for t in ("asked", "got")
            )
            print(f"  {arm}: 国営の商社が買えた割合 {bought / asked if asked else 0:.3f}")
        goods = {}
        for k in use:
            for j, arm in enumerate(ARMS):
                for key, value in rows[k][0][arm]["made_by"].items():
                    good, when = key.split("|")
                    if when in LATE:
                        goods.setdefault(good, [0, 0, 0])[j] += value
        order = sorted(goods.items(), key=lambda x: -abs(x[1][2] - x[1][0]))[:14]
        whole = sum(v[0] for v in goods.values())
        print("  計画経済の国の、作った物の差（全体に対する %、cash − base）:",
              " ".join(f"{g} {100 * (v[2] - v[0]) / whole:+.2f}" for g, v in order))  # fmt: skip
        last = {}
        for k in use:
            for j, arm in enumerate(ARMS):
                for key, value in rows[k][0][arm]["kinds"].items():
                    kind, turn = key.split("|")
                    if int(turn) == 480:
                        last.setdefault(kind, [0, 0, 0])[j] += value
        order = sorted(last.items(), key=lambda x: -abs(x[1][2] - x[1][0]))[:14]
        print("  計画経済の国の施設の数（480 ターン目、base→price→cash）:",
              " ".join(f"{g} {'→'.join(map(str, v))}" for g, v in order))  # fmt: skip
        for label, f in (
            ("失業率 20% 超", lambda r, a: sum(v[1] for v in r[1][a]["jobless"].values())),
            ("停電", lambda r, a: sum(v["short"] for v in r[1][a]["power"].values())),
            ("人口（終わり）", lambda r, a: r[1][a]["population"]),
        ):
            show(label, f, use)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
