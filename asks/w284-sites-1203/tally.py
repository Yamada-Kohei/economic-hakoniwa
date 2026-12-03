"""w284-sites-1203 の集計: 崩れ・失業の揺れ・建った施設・業者が消えた数・業者が施設の工事に届けた量を
切／入で並べ、合格線（tally.json）を判定する。"""

import argparse
import json
import os
import re

NAME = re.compile(r"^w284-(?P<arm>off|on)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
PAIRS = 16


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
            if p.endswith(".sites.json"):
                out["sites"] = load(base, p)
            elif p.endswith(".json"):
                out["summary"] = load(base, p)
        data[name] = out

    def collapse(d):
        return sum(((d.get("summary") or {}).get("collapse") or {}).get("counts", {}).values())

    keys = ("swing_sum", "swing_n", "built", "contractor_gone", "contracted_sites", "real_gdp",
            "population")
    tot = {arm: dict.fromkeys(keys, 0) | {"collapse": 0} for arm in ("off", "on")}
    lines = [
        "## full の組（切 → 入）",
        "",
        "| 組 | 崩れ | 失業率の揺れ（1 ターンの変化の平均、‰） | 失業率の平均 | 建った施設 | 業者が消えた数 | 業者が施設の工事に届けた量 | 実質 GDP（最後） | 人口（最後） |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    pairs, used = 0, 0
    for name in sorted(data):
        m = NAME.match(name)
        if not m or m["arm"] != "off":
            continue
        on = name.replace("w284-off-", "w284-on-", 1)
        if "sites" not in data[name] or "sites" not in data.get(on, {}):
            continue
        pairs += 1
        so, sn = data[name]["sites"], data[on]["sites"]
        co, cn = collapse(data[name]), collapse(data[on])
        tot["off"]["collapse"] += co
        tot["on"]["collapse"] += cn
        for arm, s in (("off", so), ("on", sn)):
            for k in keys:
                tot[arm][k] += s.get(k, 0)
        if sn.get("contracted_sites", 0) > 0:
            used += 1

        def sw(s):
            return 1000 * s["swing_sum"] / s["swing_n"] if s["swing_n"] else 0

        lines.append(
            f"| {m['scenario']}-s{m['seed']} | {co} → {cn} | {sw(so):.2f} → {sw(sn):.2f} | "
            f"{100 * so['unemployment_mean']:.1f}% → {100 * sn['unemployment_mean']:.1f}% | "
            f"{so['built']} → {sn['built']} | {so['contractor_gone']} → {sn['contractor_gone']} | "
            f"{so['contracted_sites']:,.0f} → {sn['contracted_sites']:,.0f} | "
            f"{so['real_gdp']:,.0f} → {sn['real_gdp']:,.0f} | {so['population']:,} → {sn['population']:,} |"
        )
    o, n = tot["off"], tot["on"]
    swo = o["swing_sum"] / o["swing_n"] if o["swing_n"] else 0
    swn = n["swing_sum"] / n["swing_n"] if n["swing_n"] else 0
    lines += [
        "",
        f"合計: 崩れ 切 {o['collapse']}・入 {n['collapse']}、失業率の揺れ 切 {1000 * swo:.3f}‰・入 {1000 * swn:.3f}‰、"
        f"建った施設 切 {o['built']}・入 {n['built']}、業者が消えた数 切 {o['contractor_gone']}・入 {n['contractor_gone']}",
        "",
    ]
    whole = pairs == PAIRS

    def verdict(ok):
        return "hold" if not whole else ("pass" if ok else "fail")

    result = [
        {"id": "collapse", "verdict": verdict(n["collapse"] - o["collapse"] <= 30),
         "note": f"切 {o['collapse']} 入 {n['collapse']}（{pairs} 組）"},
        {"id": "swing", "verdict": verdict(swn <= swo),
         "note": f"切 {1000 * swo:.3f}‰ 入 {1000 * swn:.3f}‰"},
        {"id": "built", "verdict": verdict(n["built"] >= 0.95 * o["built"]),
         "note": f"切 {o['built']} 入 {n['built']}"},
        {"id": "contractor", "verdict": verdict(n["contractor_gone"] <= max(o["contractor_gone"] * 1.2, o["contractor_gone"] + 5)),
         "note": f"切 {o['contractor_gone']} 入 {n['contractor_gone']}"},
        {"id": "growth", "verdict": verdict(n["real_gdp"] >= 0.98 * o["real_gdp"] and n["population"] >= 0.98 * o["population"]),
         "note": f"実質 GDP {n['real_gdp'] / o['real_gdp'] if o['real_gdp'] else 0:.3f} 倍、人口 {n['population'] / o['population'] if o['population'] else 0:.3f} 倍"},
        {"id": "used", "verdict": verdict(used >= 12),
         "note": f"入で業者が施設の工事に届けた組 {used}/{pairs}"},
    ]
    os.makedirs(a.out, exist_ok=True)
    open(os.path.join(a.out, "table.md"), "w", encoding="utf-8").write("\n".join(lines) + "\n")
    json.dump({"lines": result}, open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8"),
              ensure_ascii=False)


if __name__ == "__main__":
    main()
