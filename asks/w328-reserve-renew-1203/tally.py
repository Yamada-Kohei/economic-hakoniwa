"""w328-reserve-renew-1203 の集計: 崩れ・備蓄が目安の半分を割った割合・餓死・穀物の買えなかった割合・
実質 GDP と人口を切／入で並べ、合格線（tally.json）を判定する。"""

import argparse
import json
import os
import re

NAME = re.compile(r"^w328-(?P<arm>off|on)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
PAIRS = 16
KEYS = ("island_turns", "low_turns", "ratio_sum", "famine_turns", "starved", "grain_unmet",
        "grain_demand", "real_gdp", "population")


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
            if p.endswith(".reserve.json"):
                out["reserve"] = load(base, p)
            elif p.endswith(".json"):
                out["summary"] = load(base, p)
        data[name] = out

    def collapse(d):
        return sum(((d.get("summary") or {}).get("collapse") or {}).get("counts", {}).values())

    tot = {arm: dict.fromkeys(KEYS, 0) | {"collapse": 0} for arm in ("off", "on")}
    lines = [
        "## full の組（切 → 入）",
        "",
        "| 組 | 崩れ | 備蓄が目安の半分を割った割合 | 備蓄 ÷ 目安の平均 | 餓死のあった島×ターン | 穀物の買えなかった割合 | 実質 GDP（最後） | 人口（最後） |",
        "|---|---|---|---|---|---|---|---|",
    ]
    pairs = 0
    for name in sorted(data):
        m = NAME.match(name)
        if not m or m["arm"] != "off":
            continue
        on = name.replace("w328-off-", "w328-on-", 1)
        if "reserve" not in data[name] or "reserve" not in data.get(on, {}):
            continue
        pairs += 1
        so, sn = data[name]["reserve"], data[on]["reserve"]
        co, cn = collapse(data[name]), collapse(data[on])
        tot["off"]["collapse"] += co
        tot["on"]["collapse"] += cn
        for arm, s in (("off", so), ("on", sn)):
            for k in KEYS:
                tot[arm][k] += s.get(k, 0)

        def low(s):
            return 100 * s["low_turns"] / s["island_turns"] if s["island_turns"] else 0

        def ratio(s):
            return s["ratio_sum"] / s["island_turns"] if s["island_turns"] else 0

        def unmet(s):
            return 100 * s["grain_unmet"] / s["grain_demand"] if s["grain_demand"] else 0

        lines.append(
            f"| {m['scenario']}-s{m['seed']} | {co} → {cn} | {low(so):.1f}% → {low(sn):.1f}% | "
            f"{ratio(so):.2f} → {ratio(sn):.2f} | {so['famine_turns']} → {sn['famine_turns']} | "
            f"{unmet(so):.2f}% → {unmet(sn):.2f}% | {so['real_gdp']:,.0f} → {sn['real_gdp']:,.0f} | "
            f"{so['population']:,} → {sn['population']:,} |"
        )
    o, n = tot["off"], tot["on"]

    def share(t, k, d):
        return t[k] / t[d] if t[d] else 0

    lo, ln = share(o, "low_turns", "island_turns"), share(n, "low_turns", "island_turns")
    uo, un = share(o, "grain_unmet", "grain_demand"), share(n, "grain_unmet", "grain_demand")
    lines += [
        "",
        f"合計: 崩れ 切 {o['collapse']}・入 {n['collapse']}、備蓄が目安の半分を割った割合 切 {100 * lo:.1f}%・入 {100 * ln:.1f}%、"
        f"餓死のあった島×ターン 切 {o['famine_turns']}・入 {n['famine_turns']}（人数 切 {o['starved']}・入 {n['starved']}）、"
        f"穀物の買えなかった割合 切 {100 * uo:.2f}%・入 {100 * un:.2f}%",
        "",
    ]
    whole = pairs == PAIRS

    def verdict(ok):
        return "hold" if not whole else ("pass" if ok else "fail")

    result = [
        {"id": "collapse", "verdict": verdict(n["collapse"] - o["collapse"] <= 30),
         "note": f"切 {o['collapse']} 入 {n['collapse']}（{pairs} 組）"},
        {"id": "reserve", "verdict": verdict(ln < lo),
         "note": f"備蓄が目安の半分を割った割合 切 {100 * lo:.1f}% 入 {100 * ln:.1f}%"},
        {"id": "famine", "verdict": verdict(n["famine_turns"] <= o["famine_turns"] + 5),
         "note": f"餓死のあった島×ターン 切 {o['famine_turns']} 入 {n['famine_turns']}"},
        {"id": "unmet", "verdict": verdict(un <= uo),
         "note": f"穀物の買えなかった割合 切 {100 * uo:.2f}% 入 {100 * un:.2f}%"},
        {"id": "growth", "verdict": verdict(n["real_gdp"] >= 0.98 * o["real_gdp"] and n["population"] >= 0.98 * o["population"]),
         "note": f"実質 GDP {n['real_gdp'] / o['real_gdp'] if o['real_gdp'] else 0:.3f} 倍、人口 {n['population'] / o['population'] if o['population'] else 0:.3f} 倍"},
    ]
    os.makedirs(a.out, exist_ok=True)
    open(os.path.join(a.out, "table.md"), "w", encoding="utf-8").write("\n".join(lines) + "\n")
    json.dump({"lines": result}, open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8"),
              ensure_ascii=False)


if __name__ == "__main__":
    main()
