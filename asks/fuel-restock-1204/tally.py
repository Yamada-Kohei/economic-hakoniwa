"""fuel-restock-1204 の集計: 崩れ・燃料が細った発電所×ターン・燃料と採算で止まった発電所×ターン・
電力不足・実質 GDP と人口・物価指数を切／入で並べ、合格線（tally.json）を判定する。"""

import argparse
import json
import os
import re
import statistics

NAME = re.compile(r"^fr-(?P<arm>off|on)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
PAIRS = 16
KEYS = (
    "plant_turns",
    "months_sum",
    "low_turns",
    "reserve_ordered",
    "reserve_bought",
    "fuel_stops",
    "price_stops",
    "power_shortage",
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
    man = json.load(open(a.manifest, encoding="utf-8"))
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(a.manifest))
    data = {}
    for name, info in sorted(man["runs"].items()):
        out = {}
        for p in info.get("artifacts", {}).values():
            if p.endswith(".fuel.json"):
                out["fuel"] = load(base, p)
            elif p.endswith(".json"):
                out["summary"] = load(base, p)
        data[name] = out

    def collapse(d):
        return sum(((d.get("summary") or {}).get("collapse") or {}).get("counts", {}).values())

    tot = {arm: dict.fromkeys(KEYS, 0) | {"collapse": 0} for arm in ("off", "on")}
    cpi_ratios = []
    lines = [
        "## full の組（切 → 入）",
        "",
        "| 組 | 崩れ | 燃料の月数の平均 | 1.5 か月を切った発電所×ターン | 止まった（燃料／採算） | 買い足しの買えた量 | 電力不足 | 実質 GDP（最後の 50 ターン平均） | 人口（最後） | 物価指数（最後） |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    pairs = 0
    for name in sorted(data):
        m = NAME.match(name)
        if not m or m["arm"] != "off":
            continue
        on = name.replace("fr-off-", "fr-on-", 1)
        if "fuel" not in data[name] or "fuel" not in data.get(on, {}):
            continue
        pairs += 1
        so, sn = data[name]["fuel"], data[on]["fuel"]
        co, cn = collapse(data[name]), collapse(data[on])
        tot["off"]["collapse"] += co
        tot["on"]["collapse"] += cn
        for arm, s in (("off", so), ("on", sn)):
            for k in KEYS:
                tot[arm][k] += s.get(k, 0)
        if so.get("cpi_mean"):
            cpi_ratios.append(sn.get("cpi_mean", 0) / so["cpi_mean"])

        def months(s):
            return s["months_sum"] / s["plant_turns"] if s["plant_turns"] else 0.0

        lines.append(
            f"| {m['scenario']}-s{m['seed']} | {co} → {cn} | {months(so):.2f} → {months(sn):.2f} | "
            f"{so['low_turns']} → {sn['low_turns']} | "
            f"{so['fuel_stops']}/{so['price_stops']} → {sn['fuel_stops']}/{sn['price_stops']} | "
            f"{so['reserve_bought']:,.0f} → {sn['reserve_bought']:,.0f} | "
            f"{so['power_shortage']:.2f} → {sn['power_shortage']:.2f} | "
            f"{so['real_gdp']:,.0f} → {sn['real_gdp']:,.0f} | {so['population']:,} → {sn['population']:,} | "
            f"{so.get('cpi_mean', 0):.1f} → {sn.get('cpi_mean', 0):.1f} |"
        )
    o, n = tot["off"], tot["on"]

    def ratio(k):
        return n[k] / o[k] if o[k] else 0.0

    def stops(t):
        return t["fuel_stops"] + t["price_stops"]

    stop_ratio = stops(n) / stops(o) if stops(o) else 0.0
    cpi_mid = statistics.median(cpi_ratios) if cpi_ratios else 0.0
    lines += [
        "",
        f"合計: 崩れ 切 {o['collapse']}・入 {n['collapse']}、1.5 か月を切った発電所×ターン {ratio('low_turns'):.3f} 倍、"
        f"止まった発電所×ターン {stop_ratio:.3f} 倍（燃料 {o['fuel_stops']}→{n['fuel_stops']}、採算 {o['price_stops']}→{n['price_stops']}）、"
        f"買い足しの買えた量 {ratio('reserve_bought'):.3f} 倍、電力不足 {ratio('power_shortage'):.3f} 倍、"
        f"実質 GDP {ratio('real_gdp'):.3f} 倍、人口 {ratio('population'):.3f} 倍、物価指数の入÷切の中央値 {cpi_mid:.3f}",
        "",
    ]
    whole = pairs == PAIRS

    def verdict(ok):
        return "hold" if not whole else ("pass" if ok else "fail")

    result = [
        {"id": "collapse", "verdict": verdict(n["collapse"] - o["collapse"] <= 30),
         "note": f"切 {o['collapse']} 入 {n['collapse']}（{pairs} 組）"},
        {"id": "low", "verdict": verdict(o["low_turns"] > 0 and n["low_turns"] <= 0.9 * o["low_turns"]),
         "note": f"切 {o['low_turns']} → 入 {n['low_turns']}（{ratio('low_turns'):.3f} 倍）"},
        {"id": "stops", "verdict": verdict(stops(n) <= 1.1 * stops(o)),
         "note": f"切 {stops(o)} → 入 {stops(n)}（{stop_ratio:.3f} 倍）"},
        {"id": "power", "verdict": verdict(n["power_shortage"] <= 1.05 * o["power_shortage"]),
         "note": f"切 {o['power_shortage']:.2f} → 入 {n['power_shortage']:.2f}（{ratio('power_shortage'):.3f} 倍）"},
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
