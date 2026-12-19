"""w355-food-unmet-1220 の集計: 好みの食料が取り分で止まったのに値段が動かない島×財×ターン、穀物が足りないのに
値段が動かない島×ターン（W-355 の形）、食べられた割合が 0.95 未満の島×ターン、崩れ・実質 GDP と人口・物価指数を
切／入で並べ、合格線（tally.json）を判定する。食品工場の数と原料待ち、食料の産出と値段、実質の産出の内わけは参考に
並べる。"""

import argparse
import json
import os
import re
import statistics

NAME = re.compile(r"^fu-(?P<arm>off|on)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
PAIRS = 16
PERIODS = ("t1_60", "t61_120", "t121_end")
PERIOD_LABELS = {"t1_60": "1〜60", "t61_120": "61〜120", "t121_end": "121〜"}
GROUP_LABELS = {"planned": "計画経済の島", "other": "市場経済・混合経済の島"}
FOODS = ("food", "meat", "fish", "grain")
DICTS = (
    "pref_short",
    "pref_stuck",
    "pref_extra",
    "grain_short",
    "grain_stuck",
    "factory_turns",
    "factory_input",
    "factory_rate",
    "underfed",
    "food_production",
    "runaway",
    "real_output",
    "real_output_goods",
    "real_gdp_by",
)
SUMS = ("turns", "starved", "real_gdp", "population")


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def total(d, prefix=""):
    return sum(v for k, v in (d or {}).items() if k.startswith(prefix))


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
            if p.endswith(".food.json"):
                out["food"] = load(base, p)
            elif p.endswith(".json"):
                out["summary"] = load(base, p)
        data[name] = out

    def collapse(d):
        return sum(((d.get("summary") or {}).get("collapse") or {}).get("counts", {}).values())

    tot = {arm: {k: 0 for k in SUMS} | {k: {} for k in DICTS} | {"collapse": 0} for arm in ("off", "on")}
    cpi_ratios = []
    price_end = {arm: {g: [] for g in FOODS} for arm in ("off", "on")}
    lines = [
        "## full の組（切 → 入）",
        "",
        ("| 組 | 崩れ | 好みの食料が止まったのに値段が動かない島×財×ターン | 穀物が 15% 以上足りないのに値段が動かない"
        "島×ターン | 食べられた割合 0.95 未満の島×ターン | 食品工場の施設×ターン（原料待ち・割高） "
        "| 実質 GDP（最後の 50 ターン平均） | 人口（最後） | 物価指数（最後） |"),
        "|---|---|---|---|---|---|---|---|---|",
    ]
    pairs = 0
    for name in sorted(data):
        m = NAME.match(name)
        if not m or m["arm"] != "off":
            continue
        on = name.replace("fu-off-", "fu-on-", 1)
        if "food" not in data[name] or "food" not in data.get(on, {}):
            continue
        pairs += 1
        fo, fn = data[name]["food"], data[on]["food"]
        for arm, d, f in (("off", data[name], fo), ("on", data[on], fn)):
            t = tot[arm]
            t["collapse"] += collapse(d)
            for k in SUMS:
                t[k] += f.get(k, 0)
            for k in DICTS:
                for key, v in (f.get(k) or {}).items():
                    t[k][key] = t[k].get(key, 0) + v
            for g in FOODS:
                if g in (f.get("price_ratio_end") or {}):
                    price_end[arm][g].append(f["price_ratio_end"][g])
        if fo.get("cpi_mean"):
            cpi_ratios.append(fn.get("cpi_mean", 0) / fo["cpi_mean"])

        def factories(f):
            return f"{total(f.get('factory_turns')):,}（{total(f.get('factory_input')):,}）"

        lines.append(
            f"| {m['scenario']}-s{m['seed']} | {collapse(data[name])} → {collapse(data[on])} | "
            f"{total(fo.get('pref_stuck')):,} → {total(fn.get('pref_stuck')):,} | "
            f"{total(fo.get('grain_stuck')):,} → {total(fn.get('grain_stuck')):,} | "
            f"{total(fo.get('underfed')):,} → {total(fn.get('underfed')):,} | "
            f"{factories(fo)} → {factories(fn)} | "
            f"{fo['real_gdp']:,.0f} → {fn['real_gdp']:,.0f} | "
            f"{fo['population']:,} → {fn['population']:,} | "
            f"{fo.get('cpi_mean', 0):.1f} → {fn.get('cpi_mean', 0):.1f} |"
        )
    o, n = tot["off"], tot["on"]

    def ratio(k):
        return n[k] / o[k] if o[k] else 0.0

    def r(a_, b_):
        return f"{b_ / a_:.3f}" if a_ else "-"

    pref_o, pref_n = total(o["pref_stuck"]), total(n["pref_stuck"])
    grain_o, grain_n = total(o["grain_stuck"]), total(n["grain_stuck"])
    fed_o, fed_n = total(o["underfed"]), total(n["underfed"])
    cpi_mid = statistics.median(cpi_ratios) if cpi_ratios else 0.0
    lines += [
        "",
        (f"合計: 崩れ 切 {o['collapse']}・入 {n['collapse']}、好みの食料が止まったのに値段が動かない島×財×ターン "
        f"切 {pref_o:,}・入 {pref_n:,}、穀物が足りないのに値段が動かない島×ターン 切 {grain_o:,}・入 {grain_n:,}、"
        f"食べられた割合 0.95 未満の島×ターン 切 {fed_o:,}・入 {fed_n:,}、実質 GDP {ratio('real_gdp'):.3f} 倍、"
        f"人口 {ratio('population'):.3f} 倍、物価指数の入÷切の中央値 {cpi_mid:.3f}"),
        "",
        "## 参考（線の外）",
        "",
        ("量は内部の値（1000 で割ると計算の単位）。「止まった」は、家計が売りに出た量の層の取り分で止まって注文しなかった"
        "好みの食料（ほかの層の使い残しで埋まる分を除く。切でも同じ式で数え、市場には渡さない）。実質の産出は作った量を"
        "島の初めの値段で数えた額（中間財も含む総産出）。"),
        "",
        "| | 切 | 入 | 入÷切 |",
        "|---|---|---|---|",
    ]
    for g in FOODS:
        for p in PERIODS:
            a_ = total(o["pref_short"], f"{g}|{p}|")
            b_ = total(n["pref_short"], f"{g}|{p}|")
            c_ = total(o["pref_stuck"], f"{g}|{p}|")
            d_ = total(n["pref_stuck"], f"{g}|{p}|")
            lines.append(
                f"| {g} の止まった量が約定量の 1 割以上の島×ターン（{PERIOD_LABELS[p]}）・うち値段が動かない | "
                f"{a_:,}・{c_:,} | {b_:,}・{d_:,} | {r(c_, d_)} |"
            )
        a_, b_ = total(o["pref_extra"], f"{g}|"), total(n["pref_extra"], f"{g}|")
        lines.append(f"| {g} の止まった量の和 | {a_:,.0f} | {b_:,.0f} | {r(a_, b_)} |")
    for p in PERIODS:
        a_, b_ = o["grain_short"].get(p, 0), n["grain_short"].get(p, 0)
        c_, d_ = o["grain_stuck"].get(p, 0), n["grain_stuck"].get(p, 0)
        lines.append(
            f"| 穀物が 15% 以上足りない島×ターン（{PERIOD_LABELS[p]}）・うち値段が動かない | "
            f"{a_:,}・{c_:,} | {b_:,}・{d_:,} | {r(c_, d_)} |"
        )
    for grp, label in GROUP_LABELS.items():
        for p in PERIODS:
            key = f"{grp}|{p}"
            a_, b_ = o["factory_turns"].get(key, 0), n["factory_turns"].get(key, 0)
            lines.append(f"| 食品工場の施設×ターン（{label}、{PERIOD_LABELS[p]}） | {a_:,} | {b_:,} | {r(a_, b_)} |")
            ra = o["factory_rate"].get(key, 0) / a_ if a_ else 0
            rb = n["factory_rate"].get(key, 0) / b_ if b_ else 0
            lines.append(f"| 　稼働率の平均（1000 分の 1） | {ra:,.0f} | {rb:,.0f} | |")
            for st in sorted(
                {k.split("|", 2)[2] for k in set(o["factory_input"]) | set(n["factory_input"]) if k.startswith(key + "|")}
            ):
                a_, b_ = o["factory_input"].get(f"{key}|{st}", 0), n["factory_input"].get(f"{key}|{st}", 0)
                lines.append(f"| 　{st} | {a_:,} | {b_:,} | {r(a_, b_)} |")
            a_, b_ = o["underfed"].get(key, 0), n["underfed"].get(key, 0)
            lines.append(f"| 食べられた割合 0.95 未満の島×ターン（{label}、{PERIOD_LABELS[p]}） | {a_:,} | {b_:,} | {r(a_, b_)} |")
    for g in FOODS:
        for p in PERIODS:
            key = f"{g}|{p}"
            a_, b_ = o["food_production"].get(key, 0), n["food_production"].get(key, 0)
            lines.append(f"| {g} の産出（{PERIOD_LABELS[p]}） | {a_:,.0f} | {b_:,.0f} | {r(a_, b_)} |")
        a_, b_ = total(o["runaway"], f"{g}|"), total(n["runaway"], f"{g}|")
        lines.append(f"| {g} が初めの値段の 10 倍を超えた島×ターン | {a_:,} | {b_:,} | |")
        pa = statistics.median(price_end["off"][g]) if price_end["off"][g] else 0
        pb = statistics.median(price_end["on"][g]) if price_end["on"][g] else 0
        lines.append(f"| {g} の最後の値段 ÷ 初めの値段（島の中央値の、組の中央値） | {pa:.3f} | {pb:.3f} | |")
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
    lines += [f"| 飢えで亡くなった人 | {o['starved']:,} | {n['starved']:,} | |", ""]
    whole = pairs == PAIRS

    def verdict(ok):
        return "hold" if not whole else ("pass" if ok else "fail")

    if pref_o > 0:
        pref_ok = pref_n <= 0.5 * pref_o
        pref_note = f"切 {pref_o:,} → 入 {pref_n:,}（{pref_n / pref_o:.3f} 倍）"
    else:
        pref_ok = pref_n == 0
        pref_note = f"切 0 → 入 {pref_n:,}"
    grain_ok = grain_n <= grain_o
    grain_note = f"切 {grain_o:,} → 入 {grain_n:,}" + (f"（{grain_n / grain_o:.3f} 倍）" if grain_o else "")
    fed_limit = max(1.1 * fed_o, fed_o + 30)
    fed_ok = fed_n <= fed_limit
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
            {"id": "pref", "verdict": verdict(pref_ok), "note": pref_note},
            {"id": "grain", "verdict": verdict(grain_ok), "note": grain_note},
            {
                "id": "underfed",
                "verdict": verdict(fed_ok),
                "note": f"切 {fed_o:,} → 入 {fed_n:,}（内に収める上限 {fed_limit:,.0f}）",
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
