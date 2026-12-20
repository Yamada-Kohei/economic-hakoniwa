"""w208-grades-1220 の集計: 牧場・漁港・林業場の働き手 1 人あたりの産出、崩れ・実質 GDP と人口・物価指数を切／入で
並べ、合格線（tally.json）を判定する。段階の施設の数・燃料と機械・働き手・失業・食料・倒産と撤退・値段・実質の
産出の内わけは参考に並べる。"""

import argparse
import json
import os
import re
import statistics

NAME = re.compile(r"^gr-(?P<arm>off|on)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
PAIRS = 16
PERIODS = ("t1_60", "t61_120", "t121_end")
PERIOD_LABELS = {"t1_60": "1〜60", "t61_120": "61〜120", "t121_end": "121〜"}
GROUP_LABELS = {"planned": "計画経済の島", "other": "市場経済・混合経済の島"}
KINDS = ("farm", "ranch", "fishing_port", "lumber_camp")
PRIMARY = ("ranch", "fishing_port", "lumber_camp")
KIND_LABELS = {"farm": "農場", "ranch": "牧場", "fishing_port": "漁港", "lumber_camp": "林業場"}
DICTS = (
    "grades",
    "grade_logs",
    "fuel_short",
    "worn",
    "workers",
    "output_value",
    "unemployment",
    "island_turns",
    "food_short",
    "failures",
    "real_output",
    "real_output_goods",
    "real_gdp_by",
)
SUMS = ("turns", "starved", "real_gdp", "population")


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def total(d, prefix="", suffix=""):
    return sum(v for k, v in (d or {}).items() if k.startswith(prefix) and k.endswith(suffix))


def productivity(f, period="t121_end"):
    """3 施設の働き手 1 人あたりの産出（初めの値段で数えた額 ÷ 雇った働き手）。"""
    value = sum(total(f.get("output_value"), f"{k}|", f"|{period}") for k in PRIMARY)
    hands = sum(total(f.get("workers"), f"{k}|", f"|{period}") for k in PRIMARY)
    return value, hands


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest")
    ap.add_argument("--out")
    a = ap.parse_args()
    with open(a.manifest, encoding="utf-8") as fh:
        man = json.load(fh)
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(a.manifest))
    data = {}
    for name, info in sorted(man["runs"].items()):
        out = {}
        for p in info.get("artifacts", {}).values():
            if p.endswith(".grades.json"):
                out["grades"] = load(base, p)
            elif p.endswith(".json"):
                out["summary"] = load(base, p)
        data[name] = out

    def collapse(d):
        return sum(((d.get("summary") or {}).get("collapse") or {}).get("counts", {}).values())

    tot = {arm: {k: 0 for k in SUMS} | {k: {} for k in DICTS} | {"collapse": 0} for arm in ("off", "on")}
    cpi_ratios = []
    price_end = {"off": {}, "on": {}}
    lines = [
        "## full の組（切 → 入）",
        "",
        ("| 組 | 崩れ | 3 施設の働き手 1 人あたりの産出（121〜） | 3 施設の段階 1 以上の施設×ターン（121〜） "
        "| 失業率（121〜、島×ターンの平均） | 倒産（全部） | 実質 GDP（最後の 50 ターン平均） | 人口（最後） | 物価指数（最後） |"),
        "|---|---|---|---|---|---|---|---|---|",
    ]
    pairs = 0
    for name in sorted(data):
        m = NAME.match(name)
        if not m or m["arm"] != "off":
            continue
        on = name.replace("gr-off-", "gr-on-", 1)
        if "grades" not in data[name] or "grades" not in data.get(on, {}):
            continue
        pairs += 1
        so, sn = data[name]["grades"], data[on]["grades"]
        for arm, d, f in (("off", data[name], so), ("on", data[on], sn)):
            t = tot[arm]
            t["collapse"] += collapse(d)
            for k in SUMS:
                t[k] += f.get(k, 0)
            for k in DICTS:
                for key, v in (f.get(k) or {}).items():
                    t[k][key] = t[k].get(key, 0) + v
            for g, v in (f.get("price_end") or {}).items():
                price_end[arm].setdefault(g, []).append(v)
        if so.get("cpi_mean"):
            cpi_ratios.append(sn.get("cpi_mean", 0) / so["cpi_mean"])

        def per_hand(f):
            value, hands = productivity(f)
            return f"{value / hands:,.0f}" if hands else "-"

        def graded(f):
            return sum(
                v
                for k, v in (f.get("grades") or {}).items()
                if k.split("|")[0] in PRIMARY and k.split("|")[1] != "0" and k.endswith("|t121_end")
            )

        def unemp(f):
            n_ = total(f.get("island_turns"), "", "|t121_end")
            return f"{total(f.get('unemployment'), '', '|t121_end') / n_:.3f}" if n_ else "-"

        lines.append(
            f"| {m['scenario']}-s{m['seed']} | {collapse(data[name])} → {collapse(data[on])} | "
            f"{per_hand(so)} → {per_hand(sn)} | {graded(so):,} → {graded(sn):,} | {unemp(so)} → {unemp(sn)} | "
            f"{total(so.get('failures'), 'facility_bankrupt|all|'):,} → "
            f"{total(sn.get('failures'), 'facility_bankrupt|all|'):,} | "
            f"{so['real_gdp']:,.0f} → {sn['real_gdp']:,.0f} | "
            f"{so['population']:,} → {sn['population']:,} | "
            f"{so.get('cpi_mean', 0):.1f} → {sn.get('cpi_mean', 0):.1f} |"
        )
    o, n = tot["off"], tot["on"]

    def ratio(k):
        return n[k] / o[k] if o[k] else 0.0

    def r(a_, b_):
        return f"{b_ / a_:.3f}" if a_ else "-"

    value_o, hands_o = productivity(o)
    value_n, hands_n = productivity(n)
    prod_o = value_o / hands_o if hands_o else 0.0
    prod_n = value_n / hands_n if hands_n else 0.0
    cpi_mid = statistics.median(cpi_ratios) if cpi_ratios else 0.0
    lines += [
        "",
        (f"合計: 崩れ 切 {o['collapse']}・入 {n['collapse']}、3 施設の働き手 1 人あたりの産出（121〜）"
        f" 切 {prod_o:,.0f}・入 {prod_n:,.0f}（{prod_n / prod_o if prod_o else 0:.3f} 倍）、実質 GDP {ratio('real_gdp'):.3f} 倍、"
        f"人口 {ratio('population'):.3f} 倍、物価指数の入÷切の中央値 {cpi_mid:.3f}"),
        "",
        "## 参考（線の外）",
        "",
        ("量は内部の値（1000 で割ると計算の単位）。産出の額と実質の産出は、作った量を島の初めの値段で数えた額"
        "（中間財も含む総産出）。3 施設は牧場・漁港・林業場。段階は 0 手作業・1 機械化・2 近代化。"),
        "",
        "| | 切 | 入 | 入÷切 |",
        "|---|---|---|---|",
    ]
    for kind in KINDS:
        for grp, label in GROUP_LABELS.items():
            for p in PERIODS:
                cells = []
                for side in (o, n):
                    counts = [side["grades"].get(f"{kind}|{g}|{grp}|{p}", 0) for g in range(3)]
                    cells.append("・".join(f"{c:,}" for c in counts))
                lines.append(
                    f"| {KIND_LABELS[kind]}の施設×ターン 段階 0・1・2（{label}、{PERIOD_LABELS[p]}） | "
                    f"{cells[0]} | {cells[1]} | |"
                )
    for kind in KINDS:
        for log in ("grade_started", "grade_done"):
            a_, b_ = total(o["grade_logs"], f"{log}|{kind}|"), total(n["grade_logs"], f"{log}|{kind}|")
            lines.append(f"| {KIND_LABELS[kind]}の {log} | {a_:,} | {b_:,} | {r(a_, b_)} |")
        a_, b_ = total(o["fuel_short"], f"{kind}|"), total(n["fuel_short"], f"{kind}|")
        lines.append(f"| {KIND_LABELS[kind]}の燃料が手元に足りない段階の施設×ターン | {a_:,} | {b_:,} | |")
        a_, b_ = total(o["worn"], f"{kind}|"), total(n["worn"], f"{kind}|")
        lines.append(f"| {KIND_LABELS[kind]}の機械が 7 割を切った段階の施設×ターン | {a_:,} | {b_:,} | |")
    for kind in KINDS:
        for p in PERIODS:
            a_, b_ = total(o["workers"], f"{kind}|", f"|{p}"), total(n["workers"], f"{kind}|", f"|{p}")
            lines.append(f"| {KIND_LABELS[kind]}の雇った働き手の和（{PERIOD_LABELS[p]}） | {a_:,} | {b_:,} | {r(a_, b_)} |")
            a_, b_ = total(o["output_value"], f"{kind}|", f"|{p}"), total(n["output_value"], f"{kind}|", f"|{p}")
            lines.append(f"| {KIND_LABELS[kind]}の産出の額（{PERIOD_LABELS[p]}） | {a_:,.0f} | {b_:,.0f} | {r(a_, b_)} |")
    for grp, label in GROUP_LABELS.items():
        for p in PERIODS:
            key = f"{grp}|{p}"
            n_o, n_n = o["island_turns"].get(key, 0), n["island_turns"].get(key, 0)
            u_o = o["unemployment"].get(key, 0) / n_o if n_o else 0
            u_n = n["unemployment"].get(key, 0) / n_n if n_n else 0
            lines.append(f"| 失業率の平均（{label}、{PERIOD_LABELS[p]}） | {u_o:.4f} | {u_n:.4f} | |")
            a_, b_ = o["food_short"].get(key, 0), n["food_short"].get(key, 0)
            lines.append(f"| 食料の充足率 1 未満の島×ターン（{label}、{PERIOD_LABELS[p]}） | {a_:,} | {b_:,} | {r(a_, b_)} |")
    for log in ("facility_bankrupt", "facility_closing"):
        for kind in ("all", *KINDS):
            a_, b_ = total(o["failures"], f"{log}|{kind}|"), total(n["failures"], f"{log}|{kind}|")
            label = "全部の施設" if kind == "all" else KIND_LABELS[kind]
            lines.append(f"| {log}（{label}） | {a_:,} | {b_:,} | {r(a_, b_)} |")
    for grp, label in GROUP_LABELS.items():
        for p in PERIODS:
            key = f"{grp}|{p}"
            a_, b_ = o["real_output"].get(key, 0), n["real_output"].get(key, 0)
            lines.append(f"| {label}の実質の産出（{PERIOD_LABELS[p]}） | {a_:,.0f} | {b_:,.0f} | {r(a_, b_)} |")
            a_, b_ = o["real_gdp_by"].get(key, 0), n["real_gdp_by"].get(key, 0)
            lines.append(f"| {label}の実質 GDP の和（{PERIOD_LABELS[p]}） | {a_:,.0f} | {b_:,.0f} | {r(a_, b_)} |")
    for p in PERIODS:
        diffs = []
        for key in set(o["real_output_goods"]) | set(n["real_output_goods"]):
            pp, good = key.split("|", 1)
            if pp == p:
                a_, b_ = o["real_output_goods"].get(key, 0), n["real_output_goods"].get(key, 0)
                diffs.append((b_ - a_, good, a_, b_))
        diffs.sort(key=lambda x: -abs(x[0]))
        lines.append(f"| 実質の産出の切との差の合計（{PERIOD_LABELS[p]}） | | {sum(d[0] for d in diffs):+,.0f} | |")
        for d, good, a_, b_ in diffs[:8]:
            lines.append(f"| 　うち {good}（{PERIOD_LABELS[p]}、差の大きい順） | {a_:,.0f} | {b_:,.0f} | {r(a_, b_)} |")
    for g in sorted(set(price_end["off"]) | set(price_end["on"])):
        a_ = statistics.median(price_end["off"].get(g, [0]))
        b_ = statistics.median(price_end["on"].get(g, [0]))
        lines.append(f"| 最後の {g} の値段 ÷ 初めの値段（市場・混合の島の中央値の、組の中央値） | {a_:.3f} | {b_:.3f} | |")
    lines += [f"| 飢えで亡くなった人 | {o['starved']:,} | {n['starved']:,} | |", ""]
    whole = pairs == PAIRS

    def verdict(ok):
        return "hold" if not whole else ("pass" if ok else "fail")

    hands_ok = prod_o > 0 and prod_n >= 1.1 * prod_o
    collapse_ok = n["collapse"] <= o["collapse"] + 30
    growth_ok = (
        o["real_gdp"] > 0
        and n["real_gdp"] >= 0.98 * o["real_gdp"]
        and o["population"] > 0
        and n["population"] >= 0.98 * o["population"]
    )
    cpi_ok = bool(cpi_ratios) and cpi_mid <= 1.05
    result = {
        "lines": [
            {
                "id": "per_hand",
                "verdict": verdict(hands_ok),
                "note": f"切 {prod_o:,.0f} → 入 {prod_n:,.0f}（{prod_n / prod_o if prod_o else 0:.3f} 倍）",
            },
            {
                "id": "collapse",
                "verdict": verdict(collapse_ok),
                "note": f"切 {o['collapse']} → 入 {n['collapse']}（{n['collapse'] - o['collapse']:+d}）",
            },
            {
                "id": "growth",
                "verdict": verdict(growth_ok),
                "note": f"実質 GDP {ratio('real_gdp'):.3f} 倍、人口 {ratio('population'):.3f} 倍",
            },
            {
                "id": "cpi",
                "verdict": verdict(cpi_ok),
                "note": f"入÷切 の中央値 {cpi_mid:.3f}（{len(cpi_ratios)} 組）",
            },
        ]
    }
    if not whole:
        lines.insert(0, f"（{pairs} / {PAIRS} 組しかそろっていないので、判定は保留）\n")
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
