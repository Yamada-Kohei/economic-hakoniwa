"""fm82-farm-fuel-1219 の集計: 崩れ・燃料の値段・国庫直轄の農場が買えた燃料・燃料を切らした機械化の
農場×ターン・実質 GDP と人口・物価指数を切／入で並べ、合格線（tally.json）を判定する。肥料・独立採算の
農場の買い・国庫直轄の買い上がり・食べ物の足りない島×ターンは参考に並べる。"""

import argparse
import json
import os
import re
import statistics

NAME = re.compile(r"^ff-(?P<arm>off|on)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
PAIRS = 16
SIDES = ("self", "treasury")


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def both(s, key):
    return sum(s[key][side] for side in SIDES)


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
            if p.endswith(".farm.json"):
                out["farm"] = load(base, p)
            elif p.endswith(".json"):
                out["summary"] = load(base, p)
        data[name] = out

    def collapse(d):
        return sum(((d.get("summary") or {}).get("collapse") or {}).get("counts", {}).values())

    keys = ("collapse", "mech", "fuel_out", "fuel_short", "fert", "fert_out", "food_short",
            "t_ordered", "t_bought", "t_paid", "t_orders", "t_stepped", "s_ordered", "s_bought",
            "real_gdp", "population")
    tot = {arm: dict.fromkeys(keys, 0) for arm in ("off", "on")}
    fuel_ratios, cpi_ratios = [], []
    lines = [
        "## full の組（切 → 入）",
        "",
        "| 組 | 崩れ | 機械化の農場×ターン | 燃料を全部切らした（独立／国庫） | 国庫直轄が買えた燃料 | 独立採算が買えた燃料 | 燃料の値段（最後の 50 ターン平均） | 実質 GDP（最後の 50 ターン平均） | 人口（最後） | 物価指数（最後） |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    pairs = 0
    for name in sorted(data):
        m = NAME.match(name)
        if not m or m["arm"] != "off":
            continue
        on = name.replace("ff-off-", "ff-on-", 1)
        if "farm" not in data[name] or "farm" not in data.get(on, {}):
            continue
        pairs += 1
        so, sn = data[name]["farm"], data[on]["farm"]
        for arm, d, s in (("off", data[name], so), ("on", data[on], sn)):
            t = tot[arm]
            fuel = s["orders"]["fuel"]
            t["collapse"] += collapse(d)
            t["mech"] += both(s, "mech_turns")
            t["fuel_out"] += both(s, "fuel_out_turns")
            t["fuel_short"] += both(s, "fuel_short_turns")
            t["fert"] += both(s, "fert_turns")
            t["fert_out"] += both(s, "fert_out_turns")
            t["food_short"] += s["food_short"]
            t["t_ordered"] += fuel["treasury"]["ordered"]
            t["t_bought"] += fuel["treasury"]["bought"]
            t["t_paid"] += fuel["treasury"]["paid"]
            t["t_orders"] += fuel["treasury"]["orders"]
            t["t_stepped"] += fuel["treasury"]["stepped"]
            t["s_ordered"] += fuel["self"]["ordered"]
            t["s_bought"] += fuel["self"]["bought"]
            t["real_gdp"] += s["real_gdp"]
            t["population"] += s["population"]
        if so.get("fuel_price"):
            fuel_ratios.append(sn.get("fuel_price", 0) / so["fuel_price"])
        if so.get("cpi_mean"):
            cpi_ratios.append(sn.get("cpi_mean", 0) / so["cpi_mean"])
        fo, fn = so["orders"]["fuel"], sn["orders"]["fuel"]
        lines.append(
            f"| {m['scenario']}-s{m['seed']} | {collapse(data[name])} → {collapse(data[on])} | "
            f"{both(so, 'mech_turns')} → {both(sn, 'mech_turns')} | "
            f"{so['fuel_out_turns']['self']}/{so['fuel_out_turns']['treasury']} → "
            f"{sn['fuel_out_turns']['self']}/{sn['fuel_out_turns']['treasury']} | "
            f"{fo['treasury']['bought']:,.0f} → {fn['treasury']['bought']:,.0f} | "
            f"{fo['self']['bought']:,.0f} → {fn['self']['bought']:,.0f} | "
            f"{so.get('fuel_price', 0):,.0f} → {sn.get('fuel_price', 0):,.0f} | "
            f"{so['real_gdp']:,.0f} → {sn['real_gdp']:,.0f} | {so['population']:,} → {sn['population']:,} | "
            f"{so.get('cpi_mean', 0):.1f} → {sn.get('cpi_mean', 0):.1f} |"
        )
    o, n = tot["off"], tot["on"]

    def ratio(k):
        return n[k] / o[k] if o[k] else 0.0

    fuel_mid = statistics.median(fuel_ratios) if fuel_ratios else 0.0
    cpi_mid = statistics.median(cpi_ratios) if cpi_ratios else 0.0

    def paid_price(t):
        return t["t_paid"] / t["t_bought"] if t["t_bought"] else 0.0

    lines += [
        "",
        f"合計: 崩れ 切 {o['collapse']}・入 {n['collapse']}、機械化の農場×ターン 切 {o['mech']}・入 {n['mech']}、"
        f"燃料を全部切らした農場×ターン 切 {o['fuel_out']}・入 {n['fuel_out']}（一部切らした 切 {o['fuel_short']}・入 {n['fuel_short']}）、"
        f"国庫直轄が買えた燃料 {ratio('t_bought'):.3f} 倍（切 {o['t_bought']:,.0f}・入 {n['t_bought']:,.0f}、注文 切 {o['t_ordered']:,.0f}・入 {n['t_ordered']:,.0f}）、"
        f"燃料の値段の入÷切の中央値 {fuel_mid:.3f}、実質 GDP {ratio('real_gdp'):.3f} 倍、人口 {ratio('population'):.3f} 倍、"
        f"物価指数の入÷切の中央値 {cpi_mid:.3f}",
        "",
        "## 参考（線の外）",
        "",
        f"- 国庫直轄の燃料の買い注文 切 {o['t_orders']}・入 {n['t_orders']}、そのうちふだんの指値（今の値段と運賃）より高い指値 "
        f"切 {o['t_stepped']}・入 {n['t_stepped']}。国庫直轄が払った燃料の平均の値段 切 {paid_price(o):,.0f}・入 {paid_price(n):,.0f}",
        f"- 独立採算の農場の燃料 注文 切 {o['s_ordered']:,.0f}・入 {n['s_ordered']:,.0f}、買えた 切 {o['s_bought']:,.0f}・入 {n['s_bought']:,.0f}",
        f"- 肥料ありの作り方の農場×ターン 切 {o['fert']}・入 {n['fert']}、肥料を全部切らした 切 {o['fert_out']}・入 {n['fert_out']}",
        f"- 食べ物の足りない島×ターン（food.ratio が 1 未満） 切 {o['food_short']}・入 {n['food_short']}",
        "",
    ]
    whole = pairs == PAIRS

    def verdict(ok):
        return "hold" if not whole else ("pass" if ok else "fail")

    t_ok = n["t_bought"] >= 0.95 * o["t_bought"]
    out_ok = n["fuel_out"] <= o["fuel_out"]
    result = [
        {"id": "collapse", "verdict": verdict(n["collapse"] - o["collapse"] <= 30),
         "note": f"切 {o['collapse']} 入 {n['collapse']}（{pairs} 組）"},
        {"id": "fuel_price", "verdict": verdict(bool(fuel_ratios) and fuel_mid <= 1.10),
         "note": f"中央値 {fuel_mid:.3f}（{len(fuel_ratios)} 組）"},
        {"id": "treasury_bought", "verdict": verdict(t_ok),
         "note": f"切 {o['t_bought']:,.0f} → 入 {n['t_bought']:,.0f}（{ratio('t_bought'):.3f} 倍）"
                 + ("。国庫直轄の機械化の農場の買いがない" if not o["t_bought"] and not n["t_bought"] else "")},
        {"id": "fuel_out", "verdict": verdict(out_ok),
         "note": f"切 {o['fuel_out']} → 入 {n['fuel_out']}"
                 + ("。切でも燃料を全部切らした農場がない（効き目を見る場面がなかった）" if not o["fuel_out"] else "")},
        {"id": "growth", "verdict": verdict(n["real_gdp"] >= 0.98 * o["real_gdp"] and n["population"] >= 0.98 * o["population"]),
         "note": f"実質 GDP {ratio('real_gdp'):.3f} 倍、人口 {ratio('population'):.3f} 倍"},
        {"id": "cpi", "verdict": verdict(bool(cpi_ratios) and cpi_mid <= 1.05),
         "note": f"中央値 {cpi_mid:.3f}（{len(cpi_ratios)} 組）"},
    ]
    os.makedirs(a.out, exist_ok=True)
    open(os.path.join(a.out, "table.md"), "w", encoding="utf-8").write("\n".join(lines) + "\n")
    json.dump({"lines": result}, open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8"),
              ensure_ascii=False)


if __name__ == "__main__":
    main()
