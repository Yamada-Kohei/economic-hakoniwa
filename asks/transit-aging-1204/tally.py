"""transit-aging-1204 の集計: 崩れ・傷んで捨てた食べ物（肉・魚・食品・穀物）・船で着いた傷みやすい荷・
実質 GDP と人口を切／入で並べ、合格線（tally.json）を判定する。"""

import argparse
import json
import os
import re

NAME = re.compile(r"^ta-(?P<arm>off|on)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
PAIRS = 16
FOOD = ("meat", "fish", "food", "grain")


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
            if p.endswith(".aging.json"):
                out["aging"] = load(base, p)
            elif p.endswith(".json"):
                out["summary"] = load(base, p)
        data[name] = out

    def collapse(d):
        return sum(((d.get("summary") or {}).get("collapse") or {}).get("counts", {}).values())

    def food(s):
        return sum(s.get("spoiled", {}).get(g, 0.0) for g in FOOD)

    tot = {arm: {"collapse": 0, "food_total": 0.0, "arrived": 0.0, "real_gdp": 0.0, "population": 0}
           | {g: 0.0 for g in FOOD} for arm in ("off", "on")}
    lines = [
        "## full の組（切 → 入）",
        "",
        "| 組 | 崩れ | 捨てた肉 | 捨てた魚 | 捨てた食品 | 捨てた穀物 | 船で着いた傷みやすい荷 | 実質 GDP（最後） | 人口（最後） |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    pairs = 0
    for name in sorted(data):
        m = NAME.match(name)
        if not m or m["arm"] != "off":
            continue
        on = name.replace("ta-off-", "ta-on-", 1)
        if "aging" not in data[name] or "aging" not in data.get(on, {}):
            continue
        pairs += 1
        so, sn = data[name]["aging"], data[on]["aging"]
        co, cn = collapse(data[name]), collapse(data[on])
        for arm, s, c in (("off", so, co), ("on", sn, cn)):
            t = tot[arm]
            t["collapse"] += c
            t["food_total"] += food(s)
            t["arrived"] += s.get("arrived_perishable", 0.0)
            t["real_gdp"] += s.get("real_gdp", 0.0)
            t["population"] += s.get("population", 0)
            for g in FOOD:
                t[g] += s.get("spoiled", {}).get(g, 0.0)
        cells = " | ".join(
            f"{so.get('spoiled', {}).get(g, 0.0):,.0f} → {sn.get('spoiled', {}).get(g, 0.0):,.0f}" for g in FOOD
        )
        lines.append(
            f"| {m['scenario']}-s{m['seed']} | {co} → {cn} | {cells} | "
            f"{so.get('arrived_perishable', 0.0):,.0f} → {sn.get('arrived_perishable', 0.0):,.0f} | "
            f"{so['real_gdp']:,.0f} → {sn['real_gdp']:,.0f} | {so['population']:,} → {sn['population']:,} |"
        )
    o, n = tot["off"], tot["on"]
    lines += [
        "",
        f"合計: 崩れ 切 {o['collapse']}・入 {n['collapse']}、捨てた食べ物（肉・魚・食品・穀物）切 "
        f"{o['food_total']:,.0f}・入 {n['food_total']:,.0f}、うち肉 {o['meat']:,.0f} → {n['meat']:,.0f}、"
        f"魚 {o['fish']:,.0f} → {n['fish']:,.0f}、食品 {o['food']:,.0f} → {n['food']:,.0f}",
        "",
    ]
    whole = pairs == PAIRS

    def verdict(ok):
        return "hold" if not whole else ("pass" if ok else "fail")

    result = [
        {"id": "collapse", "verdict": verdict(n["collapse"] - o["collapse"] <= 30),
         "note": f"切 {o['collapse']} 入 {n['collapse']}（{pairs} 組）"},
        {"id": "spoiled", "verdict": verdict(n["food_total"] <= o["food_total"]),
         "note": f"切 {o['food_total']:,.0f} → 入 {n['food_total']:,.0f}"},
        {"id": "growth", "verdict": verdict(n["real_gdp"] >= 0.98 * o["real_gdp"] and n["population"] >= 0.98 * o["population"]),
         "note": f"実質 GDP {n['real_gdp'] / o['real_gdp'] if o['real_gdp'] else 0:.3f} 倍、人口 {n['population'] / o['population'] if o['population'] else 0:.3f} 倍"},
    ]
    os.makedirs(a.out, exist_ok=True)
    open(os.path.join(a.out, "table.md"), "w", encoding="utf-8").write("\n".join(lines) + "\n")
    json.dump({"lines": result}, open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8"),
              ensure_ascii=False)


if __name__ == "__main__":
    main()
