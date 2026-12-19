"""fm82-farm-fuel2-1219 の集計: full 16 組（ふだんの世界）と tr 8 組（市場・混合経済の島の国営の
農場を国庫直轄にした世界）を、切／入で並べ、合格線（tally.json）を判定する。

燃料の値段の線は、燃料が約定した島×ターンだけを約定量で重み付けした値段で見る（1 回目の
fm82-farm-fuel-1219 は島の平均で、燃料の売り買いが 1 つもない島の気配まで混ぜていた）。
1 回目の物差し（島の平均）は参考に並べる。"""

import argparse
import json
import os
import re
import statistics

NAME = re.compile(r"^ff2-(?P<arm>off|on)-(?P<set>full|tr)-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
PAIRS = {"full": 16, "tr": 8}
# 燃料の約定の値段の線を判定するのに要る、両方の側で燃料が約定した組の数（これより少なければ保留）
MIN_PRICE_PAIRS = {"full": 8, "tr": 4}
SIDES = ("self", "treasury", "treasury_mkt")
KEYS = (
    "collapse",
    "mech",
    "fuel_out",
    "fuel_short",
    "fert",
    "fert_out",
    "food_short",
    "t_ordered",
    "t_bought",
    "t_paid",
    "t_orders",
    "m_ordered",
    "m_bought",
    "m_paid",
    "m_orders",
    "m_stepped",
    "m_mech",
    "m_fuel_out",
    "switched",
    "s_ordered",
    "s_bought",
    "real_gdp",
    "population",
    "rise_no_trade",
)


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def every(s, key):
    return sum(s[key].get(side, 0) for side in SIDES)


def traded(s, key):
    """燃料が約定した島×ターンの、約定量で重み付けした値段（約定がなければ None）。"""
    row = s.get(key) or {}
    return row["pv"] / row["v"] if row.get("v") else None


def collapse(d):
    return sum(((d.get("summary") or {}).get("collapse") or {}).get("counts", {}).values())


def median(values):
    return statistics.median(values) if values else 0.0


def fmt(value, digits=0):
    return "—" if value is None else f"{value:,.{digits}f}"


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

    tot = {group: {arm: dict.fromkeys(KEYS, 0) for arm in ("off", "on")} for group in PAIRS}
    pairs = dict.fromkeys(PAIRS, 0)
    traded_ratios = {group: [] for group in PAIRS}  # 全部の島の約定の値段
    traded_mkt_ratios = {group: [] for group in PAIRS}  # 市場・混合経済の島の約定の値段
    island_avg_ratios = {group: [] for group in PAIRS}  # 1 回目の物差し（島の平均）
    cpi_ratios = {group: [] for group in PAIRS}
    rows = {group: [] for group in PAIRS}
    for name in sorted(data):
        m = NAME.match(name)
        if not m or m["arm"] != "off":
            continue
        on = name.replace("ff2-off-", "ff2-on-", 1)
        if "farm" not in data[name] or "farm" not in data.get(on, {}):
            continue
        group = m["set"]
        pairs[group] += 1
        so, sn = data[name]["farm"], data[on]["farm"]
        for arm, d, s in (("off", data[name], so), ("on", data[on], sn)):
            t = tot[group][arm]
            fuel = s["orders"]["fuel"]
            t["collapse"] += collapse(d)
            t["mech"] += every(s, "mech_turns")
            t["fuel_out"] += every(s, "fuel_out_turns")
            t["fuel_short"] += every(s, "fuel_short_turns")
            t["fert"] += every(s, "fert_turns")
            t["fert_out"] += every(s, "fert_out_turns")
            t["food_short"] += s["food_short"]
            for prefix, side in (("t", "treasury"), ("m", "treasury_mkt")):
                t[f"{prefix}_ordered"] += fuel[side]["ordered"]
                t[f"{prefix}_bought"] += fuel[side]["bought"]
                t[f"{prefix}_paid"] += fuel[side]["paid"]
                t[f"{prefix}_orders"] += fuel[side]["orders"]
            t["m_stepped"] += fuel["treasury_mkt"]["stepped"]
            t["m_mech"] += s["mech_turns"]["treasury_mkt"]
            t["m_fuel_out"] += s["fuel_out_turns"]["treasury_mkt"]
            t["switched"] += s.get("switched", 0)
            t["s_ordered"] += fuel["self"]["ordered"]
            t["s_bought"] += fuel["self"]["bought"]
            t["real_gdp"] += s["real_gdp"]
            t["population"] += s["population"]
            t["rise_no_trade"] += s.get("fuel_quote_rise_no_trade", 0)
        po, pn = traded(so, "fuel_traded"), traded(sn, "fuel_traded")
        if po and pn:
            traded_ratios[group].append(pn / po)
        qo, qn = traded(so, "fuel_traded_mkt"), traded(sn, "fuel_traded_mkt")
        if qo and qn:
            traded_mkt_ratios[group].append(qn / qo)
        if so.get("fuel_price"):
            island_avg_ratios[group].append(sn.get("fuel_price", 0) / so["fuel_price"])
        if so.get("cpi_mean"):
            cpi_ratios[group].append(sn.get("cpi_mean", 0) / so["cpi_mean"])
        fo, fn = so["orders"]["fuel"], sn["orders"]["fuel"]
        rows[group].append(
            f"| {m['scenario']}-s{m['seed']} | {collapse(data[name])} → {collapse(data[on])} | "
            f"{every(so, 'mech_turns')} → {every(sn, 'mech_turns')} | "
            f"{so['fuel_out_turns']['self']}/{so['fuel_out_turns']['treasury']}"
            f"/{so['fuel_out_turns']['treasury_mkt']} → "
            f"{sn['fuel_out_turns']['self']}/{sn['fuel_out_turns']['treasury']}"
            f"/{sn['fuel_out_turns']['treasury_mkt']} | "
            f"{fo['treasury']['bought']:,.0f}/{fo['treasury_mkt']['bought']:,.0f} → "
            f"{fn['treasury']['bought']:,.0f}/{fn['treasury_mkt']['bought']:,.0f} | "
            f"{fo['self']['bought']:,.0f} → {fn['self']['bought']:,.0f} | "
            f"{fmt(po)}/{fmt(qo)} → {fmt(pn)}/{fmt(qn)} | "
            f"{so.get('fuel_price', 0):,.0f} → {sn.get('fuel_price', 0):,.0f} | "
            f"{so['real_gdp']:,.0f} → {sn['real_gdp']:,.0f} | "
            f"{so['population']:,} → {sn['population']:,} | "
            f"{so.get('cpi_mean', 0):.1f} → {sn.get('cpi_mean', 0):.1f} |"
        )

    def ratio(group, k):
        o, n = tot[group]["off"][k], tot[group]["on"][k]
        return n / o if o else 0.0

    def paid_price(t, prefix):
        return t[f"{prefix}_paid"] / t[f"{prefix}_bought"] if t[f"{prefix}_bought"] else 0.0

    head = (
        "| 組 | 崩れ | 機械化の農場×ターン"
        " | 燃料を全部切らした農場×ターン（独立／国庫・計画／国庫・市場）"
        " | 国庫直轄が買えた燃料（計画／市場） | 独立採算が買えた燃料"
        " | 燃料の約定の値段（全部の島／市場・混合の島、最後の 50 ターン）"
        " | 燃料の値段（島の平均、1 回目の物差し） | 実質 GDP（最後の 50 ターン平均）"
        " | 人口（最後） | 物価指数（最後） |"
    )
    lines = []
    for group, title in (
        ("full", "full の組（ふだんの世界、切 → 入）"),
        ("tr", "tr の組（市場・混合経済の島の国営の農場を国庫直轄にした世界、切 → 入）"),
    ):
        o, n = tot[group]["off"], tot[group]["on"]
        lines += [f"## {title}", "", head, "|---|---|---|---|---|---|---|---|---|---|---|"]
        lines += rows[group]
        lines += [
            "",
            f"合計（{pairs[group]} 組）: 崩れ 切 {o['collapse']}・入 {n['collapse']}、"
            f"機械化の農場×ターン 切 {o['mech']}・入 {n['mech']}、"
            f"燃料を全部切らした農場×ターン 切 {o['fuel_out']}・入 {n['fuel_out']}"
            f"（一部切らした 切 {o['fuel_short']}・入 {n['fuel_short']}）、"
            f"国庫直轄（計画経済の島）が買えた燃料 {ratio(group, 't_bought'):.3f} 倍"
            f"（切 {o['t_bought']:,.0f}・入 {n['t_bought']:,.0f}）、"
            f"国庫直轄（市場・混合経済の島）が買えた燃料 {ratio(group, 'm_bought'):.3f} 倍"
            f"（切 {o['m_bought']:,.0f}・入 {n['m_bought']:,.0f}）、"
            f"燃料の約定の値段の入÷切の中央値 全部の島 {median(traded_ratios[group]):.3f}"
            f"（{len(traded_ratios[group])} 組）・市場・混合の島 "
            f"{median(traded_mkt_ratios[group]):.3f}（{len(traded_mkt_ratios[group])} 組）、"
            f"実質 GDP {ratio(group, 'real_gdp'):.3f} 倍、"
            f"人口 {ratio(group, 'population'):.3f} 倍、"
            f"物価指数の入÷切の中央値 {median(cpi_ratios[group]):.3f}",
            "",
        ]
    lines += ["## 参考（線の外）", ""]
    for group in PAIRS:
        o, n = tot[group]["off"], tot[group]["on"]
        lines += [
            f"- {group}: 1 回目の物差し（燃料の値段の島の平均、最後の 50 ターンの平均）"
            f"の入÷切の中央値 "
            f"{median(island_avg_ratios[group]):.3f}（{len(island_avg_ratios[group])} 組）。"
            f"燃料の約定がないのに気配が前のターンより上がった島×ターン（最後の 50 ターン） "
            f"切 {o['rise_no_trade']}・入 {n['rise_no_trade']}",
            f"- {group}: 国庫直轄（市場・混合経済の島）: 国庫直轄に替えた農場 切 {o['switched']}・"
            f"入 {n['switched']}、機械化の農場×ターン 切 {o['m_mech']}・入 {n['m_mech']}、"
            f"燃料を全部切らした農場×ターン 切 {o['m_fuel_out']}・入 {n['m_fuel_out']}、"
            f"燃料の買い注文 切 {o['m_orders']}・入 {n['m_orders']}"
            f"（そのうちふだんの指値より高い指値 "
            f"切 {o['m_stepped']}・入 {n['m_stepped']}）、注文した量 切 {o['m_ordered']:,.0f}・"
            f"入 {n['m_ordered']:,.0f}、払った平均の値段 切 {paid_price(o, 'm'):,.0f}・"
            f"入 {paid_price(n, 'm'):,.0f}",
            f"- {group}: 国庫直轄（計画経済の島）の燃料の買い注文 切 {o['t_orders']}・"
            f"入 {n['t_orders']}、"
            f"払った平均の値段 切 {paid_price(o, 't'):,.0f}・入 {paid_price(n, 't'):,.0f}。"
            f"独立採算の農場の燃料 注文 切 {o['s_ordered']:,.0f}・入 {n['s_ordered']:,.0f}、"
            f"買えた 切 {o['s_bought']:,.0f}・入 {n['s_bought']:,.0f}",
            f"- {group}: 肥料ありの作り方の農場×ターン 切 {o['fert']}・入 {n['fert']}、"
            f"肥料を全部切らした 切 {o['fert_out']}・入 {n['fert_out']}、"
            f"肥料のあった（全部は切らしていない） 切 {o['fert'] - o['fert_out']}・"
            f"入 {n['fert'] - n['fert_out']}。"
            f"食べ物の足りない島×ターン（food.ratio が 1 未満） 切 {o['food_short']}・"
            f"入 {n['food_short']}",
        ]
    lines.append("")

    def verdict(group, ok):
        return "hold" if pairs[group] != PAIRS[group] else ("pass" if ok else "fail")

    def price_line(group, ratios, what):
        if pairs[group] != PAIRS[group]:
            return {"verdict": "hold", "note": f"組が揃っていない（{pairs[group]} 組）"}
        if len(ratios) < MIN_PRICE_PAIRS[group]:
            return {
                "verdict": "hold",
                "note": f"両方の側で燃料が約定した組が {len(ratios)} 組しかない"
                f"（{MIN_PRICE_PAIRS[group]} 組に届かない）",
            }
        mid = median(ratios)
        return {
            "verdict": "pass" if mid <= 1.10 else "fail",
            "note": f"{what}の中央値 {mid:.3f}（{len(ratios)} 組）",
        }

    def bought_line(group, prefixes):
        o = sum(tot[group]["off"][f"{p}_bought"] for p in prefixes)
        n = sum(tot[group]["on"][f"{p}_bought"] for p in prefixes)
        note = f"切 {o:,.0f} → 入 {n:,.0f}（{n / o if o else 0.0:.3f} 倍）"
        if not o and not n:
            note += "。国庫直轄の農場の燃料の買いがない（効き目を見る場面がなかった）"
        return {"verdict": verdict(group, n >= 0.95 * o), "note": note}

    f_o, f_n = tot["full"]["off"], tot["full"]["on"]
    r_o, r_n = tot["tr"]["off"], tot["tr"]["on"]
    result = [
        {
            "id": "collapse",
            "verdict": verdict("full", f_n["collapse"] - f_o["collapse"] <= 30),
            "note": f"切 {f_o['collapse']} 入 {f_n['collapse']}（{pairs['full']} 組）",
        },
        {
            "id": "fuel_traded_price",
            **price_line("full", traded_ratios["full"], "全部の島の燃料の約定の値段の入÷切"),
        },
        # 1 回目と同じく国庫直轄の全部（full では市場・混合経済の島の国庫直轄は、体制が替わった島の
        # 前からの農場だけ）
        {"id": "treasury_bought", **bought_line("full", ("t", "m"))},
        {
            "id": "fuel_out",
            "verdict": verdict("full", f_n["fuel_out"] <= f_o["fuel_out"]),
            "note": f"切 {f_o['fuel_out']} → 入 {f_n['fuel_out']}"
            + ("。切でも燃料を全部切らした農場がない" if not f_o["fuel_out"] else ""),
        },
        {
            "id": "growth",
            "verdict": verdict(
                "full",
                f_n["real_gdp"] >= 0.98 * f_o["real_gdp"]
                and f_n["population"] >= 0.98 * f_o["population"],
            ),
            "note": f"実質 GDP {ratio('full', 'real_gdp'):.3f} 倍、"
            f"人口 {ratio('full', 'population'):.3f} 倍",
        },
        {
            "id": "cpi",
            "verdict": verdict(
                "full", bool(cpi_ratios["full"]) and median(cpi_ratios["full"]) <= 1.05
            ),
            "note": f"中央値 {median(cpi_ratios['full']):.3f}（{len(cpi_ratios['full'])} 組）",
        },
        {"id": "tr_treasury_bought", **bought_line("tr", ("m",))},
        {
            "id": "tr_fuel_price",
            **price_line(
                "tr", traded_mkt_ratios["tr"], "市場・混合経済の島の燃料の約定の値段の入÷切"
            ),
        },
        {
            "id": "tr_collapse",
            "verdict": verdict("tr", r_n["collapse"] - r_o["collapse"] <= 20),
            "note": f"切 {r_o['collapse']} 入 {r_n['collapse']}（{pairs['tr']} 組）",
        },
    ]
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump({"lines": result}, fh, ensure_ascii=False)


if __name__ == "__main__":
    main()
