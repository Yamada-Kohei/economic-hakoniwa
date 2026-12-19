"""w279-food-share-1220 の集計: 取り分の上限で買えなかった食料・失業者の層の頼んだ栄養の不足・崩れ・実質 GDP と
人口・物価指数を切／入で並べ、合格線（tally.json）を判定する。層ごと・財ごとの内わけ、ほかの層の頼んだ栄養の
不足、飢えた層×ターン、失業者の層の栄養あたりの食費、飢えで亡くなった人は参考に並べる。"""

import argparse
import json
import os
import re
import statistics

NAME = re.compile(r"^fs-(?P<arm>off|on)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
PAIRS = 16
LAYERS = ("general", "jobless", "engineers", "owners")
LABELS = {"general": "一般", "jobless": "失業者", "engineers": "技術者", "owners": "資本家"}
GOODS = ("grain", "fish", "meat", "food")
GOOD_LABELS = {"grain": "穀物", "fish": "魚", "meat": "肉", "food": "食品"}
SUMS = (
    "turns",
    "household_food",
    "want",
    "stuck",
    "stuck_cells",
    "unsold_cheap",
    "jobless_cost",
    "jobless_nutrition",
    "starved",
    "real_gdp",
    "population",
)
DICTS = (
    "stuck_by_layer",
    "stuck_by_good",
    "need_by_layer",
    "ordered_by_layer",
    "short_by_layer",
    "short_turns_by_layer",
    "hungry_turns_by_layer",
    "layer_turns",
)


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def pct(part, whole):
    return f"{part / whole * 100:.2f}%" if whole else "-"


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
            if p.endswith(".food.json"):
                out["food"] = load(base, p)
            elif p.endswith(".json"):
                out["summary"] = load(base, p)
        data[name] = out

    def collapse(d):
        return sum(((d.get("summary") or {}).get("collapse") or {}).get("counts", {}).values())

    tot = {arm: {k: 0 for k in SUMS} | {k: {} for k in DICTS} | {"collapse": 0} for arm in ("off", "on")}
    cpi_ratios = []
    lines = [
        "## full の組（切 → 入）",
        "",
        "| 組 | 崩れ | 取り分の上限で買えなかった食料（家計の食料の注文に対する割合） "
        "| うち失業者の層 | 失業者の層の頼んだ栄養の不足（要る栄養に対する割合） "
        "| 失業者の層の栄養あたりの食費 | 飢えで亡くなった人 | 実質 GDP（最後の 50 ターン平均） "
        "| 人口（最後） | 物価指数（最後） |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    pairs = 0
    for name in sorted(data):
        m = NAME.match(name)
        if not m or m["arm"] != "off":
            continue
        on = name.replace("fs-off-", "fs-on-", 1)
        if "food" not in data[name] or "food" not in data.get(on, {}):
            continue
        pairs += 1
        fo, fn = data[name]["food"], data[on]["food"]
        for arm, d, f in (("off", data[name], fo), ("on", data[on], fn)):
            t = tot[arm]
            t["collapse"] += collapse(d)
            for k in SUMS:
                t[k] += f.get(k, 0)
            for k in DICTS:
                for key, v in (f.get(k) or {}).items():
                    t[k][key] = t[k].get(key, 0) + v
        if fo.get("cpi_mean"):
            cpi_ratios.append(fn.get("cpi_mean", 0) / fo["cpi_mean"])

        def stuck(f):
            return f"{f['stuck']:,}（{pct(f['stuck'], f['household_food'])}）"

        def jobless_stuck(f):
            return f"{(f.get('stuck_by_layer') or {}).get('jobless', 0):,.0f}"

        def short(f):
            s = (f.get("short_by_layer") or {}).get("jobless", 0)
            need = (f.get("need_by_layer") or {}).get("jobless", 0)
            return f"{s:,}（{pct(s, need)}）"

        def cost(f):
            n = f.get("jobless_nutrition", 0)
            return f"{f['jobless_cost'] / n:,.0f}" if n else "-"

        lines.append(
            f"| {m['scenario']}-s{m['seed']} | {collapse(data[name])} → {collapse(data[on])} | "
            f"{stuck(fo)} → {stuck(fn)} | {jobless_stuck(fo)} → {jobless_stuck(fn)} | "
            f"{short(fo)} → {short(fn)} | {cost(fo)} → {cost(fn)} | "
            f"{fo['starved']:,} → {fn['starved']:,} | "
            f"{fo['real_gdp']:,.0f} → {fn['real_gdp']:,.0f} | "
            f"{fo['population']:,} → {fn['population']:,} | "
            f"{fo.get('cpi_mean', 0):.1f} → {fn.get('cpi_mean', 0):.1f} |"
        )
    o, n = tot["off"], tot["on"]

    def ratio(k):
        return n[k] / o[k] if o[k] else 0.0

    cpi_mid = statistics.median(cpi_ratios) if cpi_ratios else 0.0
    jo = o["short_by_layer"].get("jobless", 0)
    jn = n["short_by_layer"].get("jobless", 0)
    lines += [
        "",
        f"合計: 崩れ 切 {o['collapse']}・入 {n['collapse']}、取り分の上限で買えなかった食料 切 {o['stuck']:,}"
        f"（{pct(o['stuck'], o['household_food'])}）・入 {n['stuck']:,}（{pct(n['stuck'], n['household_food'])}）"
        f"、失業者の層の頼んだ栄養の不足 切 {jo:,}・入 {jn:,}、実質 GDP {ratio('real_gdp'):.3f} 倍、"
        f"人口 {ratio('population'):.3f} 倍、物価指数の入÷切の中央値 {cpi_mid:.3f}",
        "",
        "## 参考（線の外）",
        "",
        "量は内部の値（1000 で割ると計算の単位、さらに 25 倍すると画面のトン）。",
        "",
        "| | 切 | 入 |",
        "|---|---|---|",
    ]
    for layer in LAYERS:
        lines.append(
            f"| 取り分の上限で買えなかった食料のうち {LABELS[layer]}の層 | "
            f"{o['stuck_by_layer'].get(layer, 0):,.0f} | {n['stuck_by_layer'].get(layer, 0):,.0f} |"
        )
    for good in GOODS:
        lines.append(
            f"| 取り分の上限で買えなかった食料のうち {GOOD_LABELS[good]} | "
            f"{o['stuck_by_good'].get(good, 0):,} | {n['stuck_by_good'].get(good, 0):,} |"
        )
    for layer in LAYERS:
        so, sn = o["short_by_layer"].get(layer, 0), n["short_by_layer"].get(layer, 0)
        lines.append(
            f"| {LABELS[layer]}の層の頼んだ栄養の不足（不足した層×ターン） | "
            f"{so:,}（{pct(so, o['need_by_layer'].get(layer, 0))}、{o['short_turns_by_layer'].get(layer, 0):,}）"
            f" | {sn:,}（{pct(sn, n['need_by_layer'].get(layer, 0))}、"
            f"{n['short_turns_by_layer'].get(layer, 0):,}） |"
        )
    for layer in LAYERS:
        lines.append(
            f"| {LABELS[layer]}の層の飢えた層×ターン（層×ターン） | "
            f"{o['hungry_turns_by_layer'].get(layer, 0):,}（{o['layer_turns'].get(layer, 0):,}） | "
            f"{n['hungry_turns_by_layer'].get(layer, 0):,}（{n['layer_turns'].get(layer, 0):,}） |"
        )

    def per(t):
        return f"{t['jobless_cost'] / t['jobless_nutrition']:,.0f}" if t["jobless_nutrition"] else "-"

    lines += [
        f"| 失業者の層の栄養あたりの食費（島ごとの通貨の合計なので目安） | {per(o)} | {per(n)} |",
        f"| 上限がなければ多く頼んだ量（売れ残りと重ならない分も） | {o['want']:,} | {n['want']:,} |",
        f"| 食料の 1 回目の板寄せで値段以下の売りが売れ残った量 | {o['unsold_cheap']:,} | {n['unsold_cheap']:,} |",
        f"| 飢えで亡くなった人 | {o['starved']:,} | {n['starved']:,} |",
        "",
    ]
    whole = pairs == PAIRS

    def verdict(ok):
        return "hold" if not whole else ("pass" if ok else "fail")

    if o["stuck"] > 0:
        stuck_ok = n["stuck"] <= 0.6 * o["stuck"]
        stuck_note = f"切 {o['stuck']:,} → 入 {n['stuck']:,}（{ratio('stuck'):.3f} 倍）"
    else:
        stuck_ok = n["stuck"] == 0
        stuck_note = f"切 0 → 入 {n['stuck']:,}"
    if jo > 0:
        jobless_ok = jn <= 1.05 * jo
        jobless_note = f"切 {jo:,} → 入 {jn:,}（{jn / jo:.3f} 倍）"
    else:
        jobless_ok = jn == 0
        jobless_note = f"切 0 → 入 {jn:,}"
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
            {"id": "stuck", "verdict": verdict(stuck_ok), "note": stuck_note},
            {"id": "jobless", "verdict": verdict(jobless_ok), "note": jobless_note},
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
