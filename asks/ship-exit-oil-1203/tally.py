"""ship-exit-oil-1202 の集計: 余った古い船の解体（exit）・製油所の化学品寄りの作り方（crack）・両方（both）を、
切（off）と並べ、合格線（tally.json・README と同じ文）を判定する。"""

import argparse
import json
import os
import re
import statistics

NAME = re.compile(
    r"^oe3-(?P<arm>off|exit|crack|both)-(?P<set>long|full)-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$"
)
ARMS = ("off", "exit", "crack", "both")
MIN_EXITS = 3  # 解体が長い 6 組の合計でこれより少なければ、効く場面が出ていないので保留


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def totals(rows):
    """ターンごとに経済の形を足し合わせる。"""
    by = {}
    for r in rows:
        t = by.setdefault(r["turn"], {"population": 0, "real_gdp": 0.0, "cpi_sum": 0.0, "islands": 0, "gdp": 0.0, "port_no_firm": 0, "refineries": 0, "cracking": 0, "fleet": 0})
        for k in t:
            t[k] += r[k]
    return by


def window(by, key, lo, hi):
    if key == "real_gdp":  # 合計の GDP ÷ 物価指数の島の平均 × 100（島ごとの割り算は、物価指数が 0 に近い島 1 つで壊れる）
        vals = [t["gdp"] * 100 * t["islands"] / t["cpi_sum"] for turn, t in by.items() if lo <= turn <= hi and t["cpi_sum"]]
        return statistics.mean(vals) if vals else 0.0
    vals = [t[key] for turn, t in by.items() if lo <= turn <= hi]
    return statistics.mean(vals) if vals else 0.0


def collapse_total(summary):
    c = (summary or {}).get("collapse") or {}
    return sum(c.get("counts", {}).values())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest")
    ap.add_argument("--out")
    a = ap.parse_args()
    man = json.load(open(a.manifest, encoding="utf-8"))
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(a.manifest))
    data = {}
    for name, info in sorted(man["runs"].items()):
        out = {}
        for p in info.get("artifacts", {}).values():
            if p.endswith(".dflt.json"):
                out["dflt"] = load(base, p)
            elif p.endswith(".json"):
                out["summary"] = load(base, p)
        data[name] = out

    acc = {
        arm: {
            "n": {"long": 0, "full": 0},
            "collapse_full": 0,
            "gdp": {"long": 0.0, "full": 0.0},
            "pop": {"long": 0, "full": 0},
            "exits": 0,
            "exited_ships": 0,
            "carried_long": 0,
            "freight_long": 0,
            "ship_short": 0,
            "fleet_end": 0,
            "refinery_rows": 0,
            "cracking_rows": 0,
            "refine": {"island_turns": 0, "chem_short": 0, "fuel_short": 0},
            "short": {"chemicals": 0, "fuel": 0, "electronics": 0},
            "long_short": {"chemicals": 0, "fuel": 0, "electronics": 0},
        }
        for arm in ARMS
    }
    for name in sorted(data):
        m = NAME.match(name)
        d = data[name]
        if not m or "dflt" not in d:
            continue
        arm, st = m["arm"], m["set"]
        x = acc[arm]
        dd = d["dflt"]
        x["n"][st] += 1
        if st == "full":
            x["collapse_full"] += collapse_total(d.get("summary"))
        by = totals(dd["rows"])
        last = max(by)
        x["gdp"][st] += window(by, "real_gdp", last - 100, last)
        x["pop"][st] += by[last]["population"]
        x["fleet_end"] += by[last]["fleet"]
        x["refinery_rows"] += sum(t["refineries"] for t in by.values())
        x["cracking_rows"] += sum(t["cracking"] for t in by.values())
        s = dd["short"]
        for g in x["short"]:
            x["short"][g] += s["turns"].get(g, 0)
            x["long_short"][g] += s["long_turns"].get(g, 0)
        for k in x["refine"]:
            x["refine"][k] += dd["refine"][k]
        sh = dd["ship"]
        x["ship_short"] += sh["ship_short_turns"]
        x["freight_long"] += sh["freight_paid"] if st == "long" else 0
        if st == "long":
            x["carried_long"] += sh["carried"]
            x["exits"] += len(sh["exits"])
            x["exited_ships"] += sum(e["count"] or 0 for e in sh["exits"])

    def fmt(n):
        return f"{n:,.0f}"

    lines = ["## 組ごとの合計（長い = plan 種 17〜22 の 1200 ターン、full = full と同じ 16 組）", ""]
    lines.append("| 数え方 | 切 | 船の解体だけ | 製油所の化学品寄りだけ | 両方 |")
    lines.append("|---|---|---|---|---|")

    def row(label, getter):
        lines.append(f"| {label} | " + " | ".join(getter(acc[arm]) for arm in ARMS) + " |")

    row("組の数（長い / full）", lambda x: f"{x['n']['long']} / {x['n']['full']}")
    row("崩れの合計（full 16 組）", lambda x: fmt(x["collapse_full"]))
    row("実質 GDP 後半 100 ターン平均の合計（長い）", lambda x: fmt(x["gdp"]["long"]))
    row("人口 最終ターンの合計（長い）", lambda x: fmt(x["pop"]["long"]))
    row("実質 GDP 後半 100 ターン平均の合計（full）", lambda x: fmt(x["gdp"]["full"]))
    row("人口 最終ターンの合計（full）", lambda x: fmt(x["pop"]["full"]))
    row("船の解体の件数（長い 6 組）", lambda x: fmt(x["exits"]))
    row("解体した船の隻数（長い 6 組）", lambda x: f"{x['exited_ships']:,.1f}")
    row("最終ターンの船団の合計（隻）", lambda x: fmt(x["fleet_end"] / 1000))
    row("船が足りずに荷を残した島×ターン（151 ターン以降、全組）", lambda x: fmt(x["ship_short"]))
    row("地元の海運が運んだ量の合計（長い）", lambda x: fmt(x["carried_long"]))
    row("他国・借りの船に払った運賃の合計（長い）", lambda x: fmt(x["freight_long"]))
    row("製油所の数 × 10 ターンおきの行の合計（全組）", lambda x: fmt(x["refinery_rows"]))
    row("うち化学品寄りの作り方で動く製油所（全組）", lambda x: fmt(x["cracking_rows"]))
    row("製油所のある島×ターン（全組）", lambda x: fmt(x["refine"]["island_turns"]))
    row("そのうち化学品の品切れの率", lambda x: f"{x['refine']['chem_short'] / max(1, x['refine']['island_turns']):.4f}")
    row("そのうち燃料の品切れの率", lambda x: f"{x['refine']['fuel_short'] / max(1, x['refine']['island_turns']):.4f}")
    for g, label in (("chemicals", "化学品"), ("fuel", "燃料"), ("electronics", "電子機器")):
        row(f"{label}の品切れの島×ターン（全組）", lambda x, g=g: fmt(x["short"][g]))
        row(f"{label}の長い品切れ（3 ターン以上続いた島×ターン、全組）", lambda x, g=g: fmt(x["long_short"][g]))

    off = acc["off"]

    def growth_ok(arm):
        x = acc[arm]
        if not (off["gdp"]["long"] and off["pop"]["long"] and off["gdp"]["full"] and off["pop"]["full"]):
            return None
        return all(
            x[k][st] >= 0.98 * off[k][st] for k in ("gdp", "pop") for st in ("long", "full")
        )

    def collapse_ok(arm):
        x = acc[arm]
        if off["n"]["full"] != 16 or x["n"]["full"] != 16:
            return None
        return x["collapse_full"] - off["collapse_full"] <= 30

    def verdict(ok):
        return "hold" if ok is None else ("pass" if ok else "fail")

    result = []
    ex = acc["exit"]
    result.append({"id": "exit-works", "verdict": "pass" if ex["exits"] >= MIN_EXITS else "hold",
                   "note": f"解体の件数（長い 6 組）{ex['exits']}、隻数 {ex['exited_ships']:,.1f}"})
    result.append({"id": "exit-short", "verdict": verdict(ex["ship_short"] <= 1.1 * off["ship_short"] + 20 if off["n"]["long"] else None),
                   "note": f"船が足りずに荷を残した島×ターン 切 {off['ship_short']:,} 入 {ex['ship_short']:,}"})
    result.append({"id": "exit-growth", "verdict": verdict(growth_ok("exit")),
                   "note": f"実質 GDP（長い）切 {off['gdp']['long']:,.0f} 入 {ex['gdp']['long']:,.0f}、人口（長い）切 {off['pop']['long']:,} 入 {ex['pop']['long']:,}"})
    result.append({"id": "exit-collapse", "verdict": verdict(collapse_ok("exit")),
                   "note": f"切 {off['collapse_full']} 入 {ex['collapse_full']}"})
    cr = acc["crack"]
    result.append({"id": "crack-used", "verdict": "pass" if cr["cracking_rows"] > 0 else "hold",
                   "note": f"化学品寄りで動く製油所（10 ターンおきの行）{cr['cracking_rows']:,}（製油所 {cr['refinery_rows']:,}）"})
    def rate(x, k):
        return x["refine"][k] / x["refine"]["island_turns"] if x["refine"]["island_turns"] else None

    cr_c, of_c = rate(cr, "chem_short"), rate(off, "chem_short")
    cr_f, of_f = rate(cr, "fuel_short"), rate(off, "fuel_short")
    result.append({"id": "crack-chemicals", "verdict": verdict(cr_c <= of_c if cr_c is not None and of_c is not None else None),
                   "note": f"製油所のある島の化学品の品切れの率 切 {of_c if of_c is None else round(of_c, 4)} 入 {cr_c if cr_c is None else round(cr_c, 4)}"})
    result.append({"id": "crack-fuel", "verdict": verdict(cr_f <= 1.25 * of_f + 0.005 if cr_f is not None and of_f is not None else None),
                   "note": f"製油所のある島の燃料の品切れの率 切 {of_f if of_f is None else round(of_f, 4)} 入 {cr_f if cr_f is None else round(cr_f, 4)}"})
    result.append({"id": "crack-growth", "verdict": verdict(growth_ok("crack")),
                   "note": f"実質 GDP（長い）切 {off['gdp']['long']:,.0f} 入 {cr['gdp']['long']:,.0f}、実質 GDP（full）切 {off['gdp']['full']:,.0f} 入 {cr['gdp']['full']:,.0f}"})
    result.append({"id": "crack-collapse", "verdict": verdict(collapse_ok("crack")),
                   "note": f"切 {off['collapse_full']} 入 {cr['collapse_full']}"})
    bt = acc["both"]
    result.append({"id": "both-growth", "verdict": verdict(growth_ok("both")),
                   "note": f"実質 GDP（長い）切 {off['gdp']['long']:,.0f} 両方 {bt['gdp']['long']:,.0f}、実質 GDP（full）切 {off['gdp']['full']:,.0f} 両方 {bt['gdp']['full']:,.0f}"})
    result.append({"id": "both-collapse", "verdict": verdict(collapse_ok("both")),
                   "note": f"切 {off['collapse_full']} 両方 {bt['collapse_full']}"})

    os.makedirs(a.out, exist_ok=True)
    open(os.path.join(a.out, "table.md"), "w", encoding="utf-8").write("\n".join(lines) + "\n")
    json.dump({"lines": result}, open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8"), ensure_ascii=False)


if __name__ == "__main__":
    main()
