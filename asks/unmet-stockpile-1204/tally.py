"""unmet-stockpile-1204 の集計: 崩れ・食べ物の本当の買えなかった量・穀物と食品の生産・実質 GDP と人口・
物価指数・見込みがマイナスの施設を切／入で並べ、合格線（tally.json）を判定する。"""

import argparse
import json
import os
import re
import statistics

NAME = re.compile(r"^us-(?P<arm>off|on)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
PAIRS = 16
KEYS = (
    "food_short",
    "negative_records",
    "grain_made",
    "food_made",
    "real_gdp",
    "population",
    "negative_estimates",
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
            if p.endswith(".unmet.json"):
                out["unmet"] = load(base, p)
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
        "| 組 | 崩れ | 食べ物の買えなかった量 | 穀物の生産 | 食品の生産 | 実質 GDP（最後の 50 ターン平均） | 人口（最後） | 物価指数（最後） | 見込みがマイナス（最後） |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    pairs = 0
    for name in sorted(data):
        m = NAME.match(name)
        if not m or m["arm"] != "off":
            continue
        on = name.replace("us-off-", "us-on-", 1)
        if "unmet" not in data[name] or "unmet" not in data.get(on, {}):
            continue
        pairs += 1
        so, sn = data[name]["unmet"], data[on]["unmet"]
        co, cn = collapse(data[name]), collapse(data[on])
        tot["off"]["collapse"] += co
        tot["on"]["collapse"] += cn
        for arm, s in (("off", so), ("on", sn)):
            for k in KEYS:
                tot[arm][k] += s.get(k, 0)
        if so.get("cpi_mean"):
            cpi_ratios.append(sn.get("cpi_mean", 0) / so["cpi_mean"])
        lines.append(
            f"| {m['scenario']}-s{m['seed']} | {co} → {cn} | "
            f"{so['food_short']:,.0f} → {sn['food_short']:,.0f} | "
            f"{so['grain_made']:,.0f} → {sn['grain_made']:,.0f} | "
            f"{so['food_made']:,.0f} → {sn['food_made']:,.0f} | "
            f"{so['real_gdp']:,.0f} → {sn['real_gdp']:,.0f} | {so['population']:,} → {sn['population']:,} | "
            f"{so.get('cpi_mean', 0):.1f} → {sn.get('cpi_mean', 0):.1f} | "
            f"{so['negative_estimates']} → {sn['negative_estimates']} |"
        )
    o, n = tot["off"], tot["on"]

    def ratio(k):
        return n[k] / o[k] if o[k] else 0.0

    cpi_mid = statistics.median(cpi_ratios) if cpi_ratios else 0.0
    lines += [
        "",
        f"合計: 崩れ 切 {o['collapse']}・入 {n['collapse']}、食べ物の買えなかった量 {ratio('food_short'):.3f} 倍、"
        f"穀物の生産 {ratio('grain_made'):.3f} 倍、食品の生産 {ratio('food_made'):.3f} 倍、"
        f"実質 GDP {ratio('real_gdp'):.3f} 倍、人口 {ratio('population'):.3f} 倍、"
        f"物価指数の入÷切の中央値 {cpi_mid:.3f}、見込みがマイナスの施設×財（最後）"
        f" 切 {o['negative_estimates']}・入 {n['negative_estimates']}、"
        f"記録の差がマイナスの島×財×ターン 切 {o['negative_records']:,}・入 {n['negative_records']:,}",
        "",
    ]
    whole = pairs == PAIRS

    def verdict(ok):
        return "hold" if not whole else ("pass" if ok else "fail")

    result = [
        {"id": "collapse", "verdict": verdict(n["collapse"] - o["collapse"] <= 30),
         "note": f"切 {o['collapse']} 入 {n['collapse']}（{pairs} 組）"},
        {"id": "food", "verdict": verdict(n["food_short"] <= 1.02 * o["food_short"]),
         "note": f"切 {o['food_short']:,.0f} → 入 {n['food_short']:,.0f}（{ratio('food_short'):.3f} 倍）"},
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
