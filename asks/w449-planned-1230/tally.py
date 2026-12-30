"""w449-planned の集計: 止まる商社の直し（FX-124・FX-125）を入にした 32 組を、w444-planned-1230 の切の腕と比べる。

    python -I tally.py <w449 の結果の所> <w444-planned-1230 の結果の所>
"""

import json
import os
import re
import statistics
import sys

PLAN = {
    "plan": range(107, 115),
    "open": range(113, 117),
    "small": range(81, 89),
    "independent": range(123, 127),
    "none": range(33, 37),
    "war": range(39, 43),
}
PAIRS = [(s, n) for s, seeds in PLAN.items() for n in seeds]


def load(base, name):
    path = os.path.join(base, name)
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def total(table, *parts):
    """「a|b|c」の表の、部分が parts と合う数の和（None はどれでも）。"""
    out = 0
    for key, value in table.items():
        cells = key.split("|")
        if all(p is None or c == p for p, c in zip(parts, cells, strict=False)):
            out += value
    return out


def view(base, name):
    gate, probe = load(base, f"{name}.json"), load(base, f"{name}.w444.json")
    if gate is None or probe is None:
        return None
    power = {g: [0, 0] for g in ("other", "planned")}
    for key, row in probe["power"].items():
        g = key.split("|")[0]
        power[g][0] += row["cells"]
        power[g][1] += row["short"]
    jobless = [0, 0]
    for key, row in probe["jobless"].items():
        if key.startswith("other"):
            jobless[0] += row[0]
            jobless[1] += row[1]
    return {
        "turns": probe["turns"],
        "collapse": gate["collapse"]["counts"],
        "gdp": probe["real_gdp"],
        "people": probe["population"],
        "cpi": probe["cpi_mean"],
        "starved": probe["starved"],
        "power": power,
        "jobless": jobless,
        "busts": total(probe["events"], "facility_bankrupt", None, "other"),
        "trader_busts": total(probe["events"], "facility_bankrupt", "trading", "other"),
        "closed": total(probe["events"], "facility_closed", None, "other"),
        "underfed": total(probe["underfed"], "other"),
        "switch": probe["switch"],
    }


def main(on_dir, off_dir):
    rows = []
    for scene, seed in PAIRS:
        off = view(off_dir, f"w444-off-full-{scene}-s{seed}")
        on = view(on_dir, f"w449-on-full-{scene}-s{seed}")
        if off is None or on is None or off["turns"] != on["turns"]:
            print("そろっていない:", scene, seed, "切", off and off["turns"], "入", on and on["turns"])
            continue
        if any(off["switch"].values()) or any(on["switch"].values()):
            raise SystemExit(f"w444 の切り替えが入の腕: {scene} {seed}")
        trader = load(on_dir, f"w449-on-full-{scene}-s{seed}.trader.json")
        if [v[1] for v in trader["switches"].values()] != [True, True]:
            raise SystemExit(f"入の腕で切り替えが入になっていない: {scene} {seed}")
        rows.append((scene, seed, off, on, trader))
    if not rows:
        return 1
    n = len(rows)

    def both(f):
        return sum(f(r[2]) for r in rows), sum(f(r[3]) for r in rows)

    def line(mark, text, ok):
        print(f"{mark} {'内' if ok else '外'}  {text}")
        return ok

    print(f"{n} 組（32 組そろってから判定する）")
    ok = []
    a, b = both(lambda v: sum(v["collapse"].values()))
    ok.append(line("①", f"崩れ {a} → {b}（{b - a:+d}、線 +60 まで）", b <= a + 60))
    a, b = both(lambda v: v["gdp"])
    c, d = both(lambda v: v["people"])
    ok.append(
        line("②", f"実質 GDP {b / a:.4f}・人口 {d / c:.4f}（線 0.98 以上）", min(b / a, d / c) >= 0.98)
    )
    mid = statistics.median(r[3]["cpi"] / r[2]["cpi"] for r in rows)
    ok.append(line("③", f"物価の比の中央値 {mid:.4f}（線 1.05 まで）", mid <= 1.05))
    a, b = both(lambda v: v["starved"])
    ok.append(line("④", f"飢えで亡くなった人 {a} → {b}（線 1.1 倍まで）", b <= 1.1 * a))
    a, b = both(lambda v: v["power"]["other"][1])
    ok.append(
        line("⑤", f"停電の島×ターン（計画経済でない島） {a} → {b}（線 1.05 倍まで）", b <= 1.05 * a)
    )
    print("判定:", "保留（そろっていない）" if n < len(PAIRS) else "合格" if all(ok) else "不合格")

    print("\n並べるだけ（切 → 入）")
    kinds = sorted({k for r in rows for v in r[2:4] for k in v["collapse"]})
    for k in kinds:
        a, b = both(lambda v, k=k: v["collapse"].get(k, 0))
        if a or b:
            print(f"  崩れ {k}: {a} → {b}")
    for text, f in (
        ("停電の島×ターン（計画経済の島）", lambda v: v["power"]["planned"][1]),
        ("失業率 20% 超の島×ターン（計画経済でない島）", lambda v: v["jobless"][1]),
        ("食べられた割合 0.95 未満の島×ターン（同）", lambda v: v["underfed"]),
        ("施設の倒産（同）", lambda v: v["busts"]),
        ("商社の倒産（同）", lambda v: v["trader_busts"]),
        ("施設の閉鎖（同）", lambda v: v["closed"]),
    ):
        a, b = both(f)
        print(f"  {text}: {a} → {b}")
    print("\n入の腕だけの数え")
    refunds = [x for r in rows for x in [(r[0], r[1], *x) for x in r[4]["refunds"]]]
    shops = {}
    for x in refunds:
        shops[(x[0], x[1], *x[3:])] = shops.get((x[0], x[1], *x[3:]), 0) + 1
    print(f"  元手の出し直し {len(refunds)} 回、商社 {len(shops)} 社、1 社で多い順 {sorted(shops.values())[-5:]}")
    by = {}
    for r in rows:
        for name in ("by", "power"):
            for key, value in r[4][name].items():
                cell = by.setdefault((name, key.split("|")[0]), [0] * len(value))
                for i, v in enumerate(value):
                    cell[i] += v
    for (name, regime), v in sorted(by.items()):
        if name == "by":
            print(f"  {regime}: 島×ターン {v[0]}、動く商社の無い {v[1]}、商社×ターン {v[2]}、遅れ {v[3]}")
        else:
            print(f"  {regime}: 停電 {v[1]} / {v[0]}")
    print("\n場面ごと（実質 GDP の比・停電・崩れ）")
    for scene in PLAN:
        part = [r for r in rows if r[0] == scene]
        if part:
            g = sum(r[3]["gdp"] for r in part) / sum(r[2]["gdp"] for r in part)
            p = [sum(r[i]["power"]["other"][1] for r in part) for i in (2, 3)]
            c = [sum(sum(r[i]["collapse"].values()) for r in part) for i in (2, 3)]
            print(f"  {scene:12} {len(part)} 組  {g:.4f}  {p[0]} → {p[1]}  {c[0]} → {c[1]}")
    return 0 if n == len(PAIRS) and all(ok) else 1


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:3]))
