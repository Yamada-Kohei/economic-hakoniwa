"""w351-receiver-cargo-1219 の集計: 取り壊した商社に宛てて着き代金なしで国の倉庫に入った荷・崩れ・
実質 GDP と人口・物価指数を切／入で並べ、合格線（tally.json）を判定する。商社の差し押さえ・取り壊し・
待った商社・動いている商社のない島×ターン・商社の開き直しは参考に並べる。"""

import argparse
import json
import os
import re
import statistics

NAME = re.compile(r"^rc-(?P<arm>off|on)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
PAIRS = 16
KEYS = (
    "collapse",
    "cargo_lost_value",
    "cargo_lost_qty",
    "cargo_lost_shipments",
    "trader_seizures",
    "trader_seized_turns",
    "trader_demolished",
    "demolished_with_cargo",
    "demolished_cargo_qty",
    "awaiting_started",
    "awaiting_turns",
    "awaiting_capped",
    "no_trader_turns",
    "trader_reopened",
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
            if p.endswith(".cargo.json"):
                out["cargo"] = load(base, p)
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
        "| 組 | 崩れ | 代金なしで国へ入った荷（便・トン・値打ち） | 差し押さえ（商社） | 取り壊し（うち荷が運ぶ途中） "
        "| 待ち始め・待った商社×ターン・上限で取り壊し | 動いている商社のない島×ターン | 実質 GDP（最後の 50 ターン平均） "
        "| 人口（最後） | 物価指数（最後） |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    pairs = 0
    for name in sorted(data):
        m = NAME.match(name)
        if not m or m["arm"] != "off":
            continue
        on = name.replace("rc-off-", "rc-on-", 1)
        if "cargo" not in data[name] or "cargo" not in data.get(on, {}):
            continue
        pairs += 1
        so, sn = data[name]["cargo"], data[on]["cargo"]
        for arm, d, s in (("off", data[name], so), ("on", data[on], sn)):
            t = tot[arm]
            t["collapse"] += collapse(d)
            for k in KEYS[1:]:
                t[k] += s.get(k, 0)
        if so.get("cpi_mean"):
            cpi_ratios.append(sn.get("cpi_mean", 0) / so["cpi_mean"])

        def lost(s):
            return (
                f"{s['cargo_lost_shipments']}・{s['cargo_lost_qty']:,.1f}・"
                f"{s['cargo_lost_value']:,.0f}"
            )

        def wait(s):
            return f"{s['awaiting_started']}・{s['awaiting_turns']}・{s['awaiting_capped']}"

        lines.append(
            f"| {m['scenario']}-s{m['seed']} | {collapse(data[name])} → {collapse(data[on])} | "
            f"{lost(so)} → {lost(sn)} | {so['trader_seizures']} → {sn['trader_seizures']} | "
            f"{so['trader_demolished']}（{so['demolished_with_cargo']}） → "
            f"{sn['trader_demolished']}（{sn['demolished_with_cargo']}） | "
            f"{wait(so)} → {wait(sn)} | {so['no_trader_turns']} → {sn['no_trader_turns']} | "
            f"{so['real_gdp']:,.0f} → {sn['real_gdp']:,.0f} | "
            f"{so['population']:,} → {sn['population']:,} | "
            f"{so.get('cpi_mean', 0):.1f} → {sn.get('cpi_mean', 0):.1f} |"
        )
    o, n = tot["off"], tot["on"]

    def ratio(k):
        return n[k] / o[k] if o[k] else 0.0

    cpi_mid = statistics.median(cpi_ratios) if cpi_ratios else 0.0
    lines += [
        "",
        f"合計: 崩れ 切 {o['collapse']}・入 {n['collapse']}、"
        f"代金なしで国の倉庫に入った荷 切 {o['cargo_lost_shipments']} 便・{o['cargo_lost_qty']:,.1f} トン・"
        f"{o['cargo_lost_value']:,.0f}、入 {n['cargo_lost_shipments']} 便・{n['cargo_lost_qty']:,.1f} トン・"
        f"{n['cargo_lost_value']:,.0f}、実質 GDP {ratio('real_gdp'):.3f} 倍、人口 {ratio('population'):.3f} 倍、"
        f"物価指数の入÷切の中央値 {cpi_mid:.3f}",
        "",
        "## 参考（線の外）",
        "",
        f"- 差し押さえられた商社 切 {o['trader_seizures']}・入 {n['trader_seizures']}"
        f"（管財人のもとの商社×ターン 切 {o['trader_seized_turns']}・入 {n['trader_seized_turns']}）",
        f"- 取り壊した商社 切 {o['trader_demolished']}・入 {n['trader_demolished']}、そのうち運ぶ途中の荷が"
        f"あった 切 {o['demolished_with_cargo']}（{o['demolished_cargo_qty']:,.1f} トン）・"
        f"入 {n['demolished_with_cargo']}（{n['demolished_cargo_qty']:,.1f} トン）",
        f"- 入で取り壊しを待ち始めた商社 {n['awaiting_started']}、待った商社×ターン {n['awaiting_turns']}、"
        f"上限（firms.sale_turns）まで待っても荷が残っていて取り壊した商社 {n['awaiting_capped']}",
        f"- 港のある島で動いている商社（取り壊しを待つ商社を除く）のない島×ターン 切 {o['no_trader_turns']}・"
        f"入 {n['no_trader_turns']}、商社の開き直し 切 {o['trader_reopened']}・入 {n['trader_reopened']}"
        "（取り壊し 1 回で 20 ターンほど動くので、種のゆらぎが大きい）",
        "",
    ]
    whole = pairs == PAIRS

    def verdict(ok):
        return "hold" if not whole else ("pass" if ok else "fail")

    if o["cargo_lost_value"] > 0:
        cargo_ok = n["cargo_lost_value"] <= 0.10 * o["cargo_lost_value"]
        cargo_note = (
            f"切 {o['cargo_lost_value']:,.0f} → 入 {n['cargo_lost_value']:,.0f}"
            f"（{ratio('cargo_lost_value'):.3f} 倍、{pairs} 組）"
        )
    else:
        cargo_ok = n["cargo_lost_value"] <= 0
        cargo_note = (
            f"切 0 → 入 {n['cargo_lost_value']:,.0f}（{pairs} 組）"
            + ("。切でも起きなかった（効き目を見る場面がなかった）" if cargo_ok else "")
        )
    result = [
        {"id": "cargo", "verdict": verdict(cargo_ok), "note": cargo_note},
        {
            "id": "collapse",
            "verdict": verdict(n["collapse"] - o["collapse"] <= 30),
            "note": f"切 {o['collapse']} 入 {n['collapse']}（{pairs} 組）",
        },
        {
            "id": "growth",
            "verdict": verdict(
                n["real_gdp"] >= 0.98 * o["real_gdp"] and n["population"] >= 0.98 * o["population"]
            ),
            "note": f"実質 GDP {ratio('real_gdp'):.3f} 倍、人口 {ratio('population'):.3f} 倍",
        },
        {
            "id": "cpi",
            "verdict": verdict(bool(cpi_ratios) and cpi_mid <= 1.05),
            "note": f"中央値 {cpi_mid:.3f}（{len(cpi_ratios)} 組）",
        },
    ]
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump({"lines": result}, fh, ensure_ascii=False)


if __name__ == "__main__":
    main()
