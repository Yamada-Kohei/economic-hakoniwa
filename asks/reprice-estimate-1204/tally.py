"""reprice-estimate-1204 の集計: 崩れ・積算の値段の工事の買いが値段で買えなかった量・建材の生産・
実質 GDP と人口・物価指数を切／入で並べ、合格線（tally.json）を判定する。"""

import argparse
import json
import os
import re
import statistics

NAME = re.compile(r"^re-(?P<arm>off|on)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
PAIRS = 16
KEYS = ("est_ordered", "est_bought", "blocked", "blocked_turns", "bm_made", "real_gdp", "population")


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
            if p.endswith(".reprice.json"):
                out["reprice"] = load(base, p)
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
        "| 組 | 崩れ | 値段で買えなかった量 | その島×財×ターン | 買えた割合 | 建材の生産 | 実質 GDP（最後の 50 ターン平均） | 人口（最後） | 物価指数（最後） |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    pairs = 0
    for name in sorted(data):
        m = NAME.match(name)
        if not m or m["arm"] != "off":
            continue
        on = name.replace("re-off-", "re-on-", 1)
        if "reprice" not in data[name] or "reprice" not in data.get(on, {}):
            continue
        pairs += 1
        so, sn = data[name]["reprice"], data[on]["reprice"]
        co, cn = collapse(data[name]), collapse(data[on])
        tot["off"]["collapse"] += co
        tot["on"]["collapse"] += cn
        for arm, s in (("off", so), ("on", sn)):
            for k in KEYS:
                tot[arm][k] += s.get(k, 0)
        if so.get("cpi_mean"):
            cpi_ratios.append(sn.get("cpi_mean", 0) / so["cpi_mean"])

        def share(s):
            return s["est_bought"] / s["est_ordered"] * 100 if s["est_ordered"] else 0.0

        lines.append(
            f"| {m['scenario']}-s{m['seed']} | {co} → {cn} | {so['blocked']:,.0f} → {sn['blocked']:,.0f} | "
            f"{so['blocked_turns']} → {sn['blocked_turns']} | {share(so):.1f}% → {share(sn):.1f}% | "
            f"{so['bm_made']:,.0f} → {sn['bm_made']:,.0f} | "
            f"{so['real_gdp']:,.0f} → {sn['real_gdp']:,.0f} | {so['population']:,} → {sn['population']:,} | "
            f"{so.get('cpi_mean', 0):.1f} → {sn.get('cpi_mean', 0):.1f} |"
        )
    o, n = tot["off"], tot["on"]

    def ratio(k):
        return n[k] / o[k] if o[k] else 0.0

    cpi_mid = statistics.median(cpi_ratios) if cpi_ratios else 0.0
    lines += [
        "",
        f"合計: 崩れ 切 {o['collapse']}・入 {n['collapse']}、値段で買えなかった量 {ratio('blocked'):.3f} 倍、"
        f"建材の生産 {ratio('bm_made'):.3f} 倍、実質 GDP {ratio('real_gdp'):.3f} 倍、人口 {ratio('population'):.3f} 倍、"
        f"物価指数の入÷切の中央値 {cpi_mid:.3f}",
        "",
    ]
    whole = pairs == PAIRS

    def verdict(ok):
        return "hold" if not whole else ("pass" if ok else "fail")

    result = [
        {"id": "collapse", "verdict": verdict(n["collapse"] - o["collapse"] <= 30),
         "note": f"切 {o['collapse']} 入 {n['collapse']}（{pairs} 組）"},
        {"id": "blocked", "verdict": verdict(o["blocked"] > 0 and n["blocked"] <= 0.9 * o["blocked"]),
         "note": f"切 {o['blocked']:,.0f} → 入 {n['blocked']:,.0f}（{ratio('blocked'):.3f} 倍）"},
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
