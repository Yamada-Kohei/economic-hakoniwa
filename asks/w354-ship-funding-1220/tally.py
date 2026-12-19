"""w354-ship-funding-1220 の集計: 買い手が払えずに取り消した船の前注文・船が足りずに荷を残した島×ターン・
海運業の差し押さえ・崩れ・実質 GDP と人口・物価指数を切／入で並べ、合格線（tally.json）を判定する。
注文の数・払えずに注文しなかったターン・引き渡し・造船所の遅れの取り消し・海運業の運転資金と持ち主の出資・
船団の隻数・港があるのに海運業のない島×ターンは参考に並べる。"""

import argparse
import json
import os
import re
import statistics

NAME = re.compile(r"^sf-(?P<arm>off|on)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
PAIRS = 16
KEYS = (
    "collapse",
    "orders_private",
    "orders_state",
    "ordered_ships",
    "delivered_ships",
    "defaulted",
    "defaulted_ships",
    "defaulted_paid_share",
    "late_cancelled",
    "refused_private_turns",
    "refused_state_turns",
    "seized_private",
    "seized_state",
    "working_loans",
    "working_lent",
    "owner_injected",
    "ship_short_turns",
    "no_shipping_turns",
    "fleet_sum",
    "fleet_end",
    "turns",
    "real_gdp",
    "population",
)


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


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
            if p.endswith(".ships.json"):
                out["ships"] = load(base, p)
            elif p.endswith(".json"):
                out["summary"] = load(base, p)
        data[name] = out

    def collapse(d):
        return sum(((d.get("summary") or {}).get("collapse") or {}).get("counts", {}).values())

    tot = {arm: dict.fromkeys(KEYS, 0) for arm in ("off", "on")}
    cpi_ratios = []
    lines = [
        "## full の組（切 → 入）",
        "",
        "| 組 | 崩れ | 注文（民営・国営） | 払えずに注文しなかったターン（民営・国営） | 引き渡した隻数 "
        "| 買い手の不履行の取り消し（隻・払っていた割合の平均） | 海運業の差し押さえ（民営・国営） "
        "| 船が足りずに荷を残した島×ターン | 船団（最後） | 実質 GDP（最後の 50 ターン平均） "
        "| 人口（最後） | 物価指数（最後） |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    pairs = 0
    for name in sorted(data):
        m = NAME.match(name)
        if not m or m["arm"] != "off":
            continue
        on = name.replace("sf-off-", "sf-on-", 1)
        if "ships" not in data[name] or "ships" not in data.get(on, {}):
            continue
        pairs += 1
        so, sn = data[name]["ships"], data[on]["ships"]
        for arm, d, s in (("off", data[name], so), ("on", data[on], sn)):
            t = tot[arm]
            t["collapse"] += collapse(d)
            for k in KEYS[1:]:
                t[k] += s.get(k, 0)
        if so.get("cpi_mean"):
            cpi_ratios.append(sn.get("cpi_mean", 0) / so["cpi_mean"])

        def orders(s):
            return f"{s['orders_private']}・{s['orders_state']}"

        def refused(s):
            return f"{s['refused_private_turns']}・{s['refused_state_turns']}"

        def default(s):
            share = s["defaulted_paid_share"] / s["defaulted"] if s["defaulted"] else 0.0
            return f"{s['defaulted']}（{s['defaulted_ships']:g} 隻・{share:.2f}）"

        def seized(s):
            return f"{s['seized_private']}・{s['seized_state']}"

        lines.append(
            f"| {m['scenario']}-s{m['seed']} | {collapse(data[name])} → {collapse(data[on])} | "
            f"{orders(so)} → {orders(sn)} | {refused(so)} → {refused(sn)} | "
            f"{so['delivered_ships']:g} → {sn['delivered_ships']:g} | {default(so)} → {default(sn)} | "
            f"{seized(so)} → {seized(sn)} | {so['ship_short_turns']:,} → {sn['ship_short_turns']:,} | "
            f"{so['fleet_end']:g} → {sn['fleet_end']:g} | "
            f"{so['real_gdp']:,.0f} → {sn['real_gdp']:,.0f} | "
            f"{so['population']:,} → {sn['population']:,} | "
            f"{so.get('cpi_mean', 0):.1f} → {sn.get('cpi_mean', 0):.1f} |"
        )
    o, n = tot["off"], tot["on"]

    def ratio(k):
        return n[k] / o[k] if o[k] else 0.0

    def avg_share(t):
        return t["defaulted_paid_share"] / t["defaulted"] if t["defaulted"] else 0.0

    def fleet_avg(t):
        return t["fleet_sum"] / t["turns"] if t["turns"] else 0.0

    cpi_mid = statistics.median(cpi_ratios) if cpi_ratios else 0.0
    seized_o = o["seized_private"] + o["seized_state"]
    seized_n = n["seized_private"] + n["seized_state"]
    lines += [
        "",
        f"合計: 崩れ 切 {o['collapse']}・入 {n['collapse']}、買い手が払えずに取り消した前注文 切 {o['defaulted']}・"
        f"入 {n['defaulted']}、船が足りずに荷を残した島×ターン 切 {o['ship_short_turns']:,}・"
        f"入 {n['ship_short_turns']:,}、海運業の差し押さえ 切 {seized_o}・入 {seized_n}、"
        f"実質 GDP {ratio('real_gdp'):.3f} 倍、人口 {ratio('population'):.3f} 倍、"
        f"物価指数の入÷切の中央値 {cpi_mid:.3f}",
        "",
        "## 参考（線の外）",
        "",
        f"- 出した前注文 切 民営 {o['orders_private']}・国営 {o['orders_state']}（{o['ordered_ships']:g} 隻）、"
        f"入 民営 {n['orders_private']}・国営 {n['orders_state']}（{n['ordered_ships']:g} 隻）。"
        f"引き渡した隻数 切 {o['delivered_ships']:g}・入 {n['delivered_ships']:g}",
        f"- 足りない船があり島に造船所があるのに注文しなかった（払えない）ターン 切 民営 "
        f"{o['refused_private_turns']}・国営 {o['refused_state_turns']}、入 民営 {n['refused_private_turns']}・"
        f"国営 {n['refused_state_turns']}（切は手付けが払えないとき、入の民営は全額が払えないとき）",
        f"- 買い手の不履行の取り消しで、払っていた額の代金に対する割合の平均 切 {avg_share(o):.2f}・"
        f"入 {avg_share(n):.2f}（払った分は返らない）。造船所の遅れの取り消し 切 {o['late_cancelled']}・"
        f"入 {n['late_cancelled']}",
        f"- 海運業の差し押さえ 切 民営 {o['seized_private']}・国営 {o['seized_state']}、"
        f"入 民営 {n['seized_private']}・国営 {n['seized_state']}",
        f"- 海運業に貸した運転資金 切 {o['working_loans']} 件・入 {n['working_loans']} 件"
        f"（額は島ごとの通貨の合計で、比べの目安だけ: 切 {o['working_lent']:,}・入 {n['working_lent']:,}）、"
        f"持ち主の出資（同じく目安）切 {o['owner_injected']:,}・入 {n['owner_injected']:,}",
        f"- 船団の隻数 ターンの平均 切 {fleet_avg(o):,.1f}・入 {fleet_avg(n):,.1f}、最後 切 {o['fleet_end']:g}・"
        f"入 {n['fleet_end']:g}。港があるのに海運業のない島×ターン 切 {o['no_shipping_turns']}・"
        f"入 {n['no_shipping_turns']}",
        "",
    ]
    whole = pairs == PAIRS

    def verdict(ok):
        return "hold" if not whole else ("pass" if ok else "fail")

    if o["defaulted"] > 0:
        default_ok = n["defaulted"] * 2 <= o["defaulted"]
        default_note = f"切 {o['defaulted']} → 入 {n['defaulted']}（{pairs} 組）"
    else:
        default_ok = n["defaulted"] == 0
        default_note = f"切 0 → 入 {n['defaulted']}（{pairs} 組）" + (
            "。切でも起きなかった（効き目を見る場面がなかった）" if default_ok else ""
        )
    if o["ship_short_turns"] > 0:
        short_ok = n["ship_short_turns"] <= 1.05 * o["ship_short_turns"]
        short_note = (
            f"切 {o['ship_short_turns']:,} → 入 {n['ship_short_turns']:,}"
            f"（{ratio('ship_short_turns'):.3f} 倍）"
        )
    else:
        short_ok = n["ship_short_turns"] == 0
        short_note = f"切 0 → 入 {n['ship_short_turns']:,}"
    seized_ok = seized_n <= seized_o + 2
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
            {"id": "default", "verdict": verdict(default_ok), "note": default_note},
            {"id": "short", "verdict": verdict(short_ok), "note": short_note},
            {
                "id": "seized",
                "verdict": verdict(seized_ok),
                "note": f"切 {seized_o}（民営 {o['seized_private']}）→ 入 {seized_n}（民営 {n['seized_private']}）",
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
