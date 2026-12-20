"""w288-small-entry-1220 の集計: 衣料が買いたい量の 6 割未満しか約定しなかった島×ターン（市場経済・混合経済の島）、
崩れ・実質 GDP と人口・物価指数を切／入で並べ、合格線（tally.json）を判定する。小さく建てた施設の数と状態・倒産と
撤退・衣料の産出と値段・実質の産出の内わけは参考に並べる。"""

import argparse
import json
import os
import re
import statistics

NAME = re.compile(r"^se-(?P<arm>off|on)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
PAIRS = 16
PERIODS = ("t1_60", "t61_120", "t121_end")
PERIOD_LABELS = {"t1_60": "1〜60", "t61_120": "61〜120", "t121_end": "121〜"}
GROUP_LABELS = {"planned": "計画経済の島", "other": "市場経済・混合経済の島"}
DICTS = (
    "cloth_turns",
    "cloth_short",
    "cloth_zero",
    "cloth_demand",
    "cloth_volume",
    "cloth_production",
    "small_turns",
    "small_status",
    "small_logs",
    "failures",
    "real_output",
    "real_output_goods",
    "real_gdp_by",
)
SUMS = ("turns", "starved", "real_gdp", "population")


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def total(d, prefix=""):
    return sum(v for k, v in (d or {}).items() if k.startswith(prefix))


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
            if p.endswith(".small.json"):
                out["small"] = load(base, p)
            elif p.endswith(".json"):
                out["summary"] = load(base, p)
        data[name] = out

    def collapse(d):
        return sum(((d.get("summary") or {}).get("collapse") or {}).get("counts", {}).values())

    tot = {arm: {k: 0 for k in SUMS} | {k: {} for k in DICTS} | {"collapse": 0} for arm in ("off", "on")}
    cpi_ratios = []
    price_end = {"off": [], "on": []}
    lines = [
        "## full の組（切 → 入）",
        "",
        ("| 組 | 崩れ | 衣料が買いたい量の 6 割未満の島×ターン（市場・混合） | うち約定 0 | 小さく建てた参入（倒産・撤退） "
        "| 倒産（全部） | 実質 GDP（最後の 50 ターン平均） | 人口（最後） | 物価指数（最後） |"),
        "|---|---|---|---|---|---|---|---|---|",
    ]
    pairs = 0
    for name in sorted(data):
        m = NAME.match(name)
        if not m or m["arm"] != "off":
            continue
        on = name.replace("se-off-", "se-on-", 1)
        if "small" not in data[name] or "small" not in data.get(on, {}):
            continue
        pairs += 1
        so, sn = data[name]["small"], data[on]["small"]
        for arm, d, f in (("off", data[name], so), ("on", data[on], sn)):
            t = tot[arm]
            t["collapse"] += collapse(d)
            for k in SUMS:
                t[k] += f.get(k, 0)
            for k in DICTS:
                for key, v in (f.get(k) or {}).items():
                    t[k][key] = t[k].get(key, 0) + v
            if f.get("cloth_price_end"):
                price_end[arm].append(f["cloth_price_end"])
        if so.get("cpi_mean"):
            cpi_ratios.append(sn.get("cpi_mean", 0) / so["cpi_mean"])

        def entries(f):
            logs = f.get("small_logs") or {}
            fails = total(logs, "facility_closing|") + total(logs, "facility_bankrupt|")
            return f"{total(logs, 'private_entry_small|'):,}（{fails:,}）"

        lines.append(
            f"| {m['scenario']}-s{m['seed']} | {collapse(data[name])} → {collapse(data[on])} | "
            f"{total(so.get('cloth_short'), 'other|'):,} → {total(sn.get('cloth_short'), 'other|'):,} | "
            f"{total(so.get('cloth_zero'), 'other|'):,} → {total(sn.get('cloth_zero'), 'other|'):,} | "
            f"{entries(so)} → {entries(sn)} | "
            f"{total(so.get('failures'), 'facility_bankrupt|'):,} → "
            f"{total(sn.get('failures'), 'facility_bankrupt|'):,} | "
            f"{so['real_gdp']:,.0f} → {sn['real_gdp']:,.0f} | "
            f"{so['population']:,} → {sn['population']:,} | "
            f"{so.get('cpi_mean', 0):.1f} → {sn.get('cpi_mean', 0):.1f} |"
        )
    o, n = tot["off"], tot["on"]

    def ratio(k):
        return n[k] / o[k] if o[k] else 0.0

    def r(a_, b_):
        return f"{b_ / a_:.3f}" if a_ else "-"

    cloth_o, cloth_n = total(o["cloth_short"], "other|"), total(n["cloth_short"], "other|")
    cpi_mid = statistics.median(cpi_ratios) if cpi_ratios else 0.0
    lines += [
        "",
        (f"合計: 崩れ 切 {o['collapse']}・入 {n['collapse']}、衣料が買いたい量の 6 割未満の島×ターン（市場・混合）"
        f" 切 {cloth_o:,}・入 {cloth_n:,}、実質 GDP {ratio('real_gdp'):.3f} 倍、人口 {ratio('population'):.3f} 倍、"
        f"物価指数の入÷切の中央値 {cpi_mid:.3f}"),
        "",
        "## 参考（線の外）",
        "",
        ("量は内部の値（1000 で割ると計算の単位）。実質の産出は作った量を島の初めの値段で数えた額（中間財も含む総産出）。"
        "小さく建てた施設は ext の part を持つ施設（全力の 1 つ分に届くと part が消え、数えない）。"),
        "",
        "| | 切 | 入 | 入÷切 |",
        "|---|---|---|---|",
    ]
    for grp, label in GROUP_LABELS.items():
        for p in PERIODS:
            key = f"{grp}|{p}"
            a_, b_ = o["cloth_turns"].get(key, 0), n["cloth_turns"].get(key, 0)
            c_, d_ = o["cloth_short"].get(key, 0), n["cloth_short"].get(key, 0)
            e_, f_ = o["cloth_zero"].get(key, 0), n["cloth_zero"].get(key, 0)
            lines.append(
                f"| 衣料の買いたい量がある島×ターン・うち 6 割未満・うち約定 0（{label}、{PERIOD_LABELS[p]}） | "
                f"{a_:,}・{c_:,}・{e_:,} | {b_:,}・{d_:,}・{f_:,} | {r(c_, d_)} |"
            )
            dm_o, dm_n = o["cloth_demand"].get(key, 0), n["cloth_demand"].get(key, 0)
            vo_o, vo_n = o["cloth_volume"].get(key, 0), n["cloth_volume"].get(key, 0)
            fo_ = vo_o / dm_o if dm_o else 0
            fn_ = vo_n / dm_n if dm_n else 0
            lines.append(f"| 　約定 ÷ 買いたい量（和の比） | {fo_:.3f} | {fn_:.3f} | |")
    for p in PERIODS:
        a_, b_ = o["cloth_production"].get(p, 0), n["cloth_production"].get(p, 0)
        lines.append(f"| 衣料の産出（{PERIOD_LABELS[p]}） | {a_:,.0f} | {b_:,.0f} | {r(a_, b_)} |")
    pa = statistics.median(price_end["off"]) if price_end["off"] else 0
    pb = statistics.median(price_end["on"]) if price_end["on"] else 0
    lines.append(f"| 衣料の最後の値段 ÷ 初めの値段（市場・混合の島の中央値の、組の中央値） | {pa:.3f} | {pb:.3f} | |")
    for log in ("private_entry_small", "private_growth", "facility_grown", "facility_closing", "facility_bankrupt"):
        kinds = sorted({k.split("|", 1)[1] for k in set(o["small_logs"]) | set(n["small_logs"]) if k.startswith(log + "|")})
        a_, b_ = total(o["small_logs"], log + "|"), total(n["small_logs"], log + "|")
        detail = "、".join(f"{k} {n['small_logs'].get(f'{log}|{k}', 0):,}" for k in kinds)
        lines.append(f"| 小さく建てた施設の {log}（入の内わけ: {detail or '-'}） | {a_:,} | {b_:,} | |")
    for kind in sorted({k.split("|", 1)[0] for k in n["small_turns"]}):
        a_ = total(n["small_turns"], kind + "|")
        stat = sorted(
            ((v, k.split("|", 1)[1]) for k, v in n["small_status"].items() if k.startswith(kind + "|")),
            reverse=True,
        )[:5]
        detail = "、".join(f"{s} {v * 100 // max(1, a_)}%" for v, s in stat)
        lines.append(f"| 入の小さく建てた {kind} の施設×ターン（状態: {detail}） | | {a_:,} | |")
    for log in ("facility_bankrupt", "facility_closing"):
        for grp, label in GROUP_LABELS.items():
            for p in PERIODS:
                key = f"{log}|{grp}|{p}"
                a_, b_ = o["failures"].get(key, 0), n["failures"].get(key, 0)
                lines.append(f"| {log}（全部の施設、{label}、{PERIOD_LABELS[p]}） | {a_:,} | {b_:,} | {r(a_, b_)} |")
    for grp, label in GROUP_LABELS.items():
        for p in PERIODS:
            key = f"{grp}|{p}"
            a_, b_ = o["real_output"].get(key, 0), n["real_output"].get(key, 0)
            lines.append(f"| {label}の実質の産出（{PERIOD_LABELS[p]}） | {a_:,.0f} | {b_:,.0f} | {r(a_, b_)} |")
            a_, b_ = o["real_gdp_by"].get(key, 0), n["real_gdp_by"].get(key, 0)
            lines.append(f"| {label}の実質 GDP の和（{PERIOD_LABELS[p]}） | {a_:,.0f} | {b_:,.0f} | {r(a_, b_)} |")
    for p in PERIODS:
        diffs = []
        for key in set(o["real_output_goods"]) | set(n["real_output_goods"]):
            pp, good = key.split("|", 1)
            if pp == p:
                a_, b_ = o["real_output_goods"].get(key, 0), n["real_output_goods"].get(key, 0)
                diffs.append((b_ - a_, good, a_, b_))
        diffs.sort(key=lambda x: -abs(x[0]))
        lines.append(f"| 実質の産出の切との差の合計（{PERIOD_LABELS[p]}） | | {sum(d[0] for d in diffs):+,.0f} | |")
        for d, good, a_, b_ in diffs[:8]:
            lines.append(f"| 　うち {good}（{PERIOD_LABELS[p]}、差の大きい順） | {a_:,.0f} | {b_:,.0f} | {r(a_, b_)} |")
    lines += [f"| 飢えで亡くなった人 | {o['starved']:,} | {n['starved']:,} | |", ""]
    whole = pairs == PAIRS

    def verdict(ok):
        return "hold" if not whole else ("pass" if ok else "fail")

    if cloth_o > 0:
        cloth_ok = cloth_n <= 0.5 * cloth_o
        cloth_note = f"切 {cloth_o:,} → 入 {cloth_n:,}（{cloth_n / cloth_o:.3f} 倍）"
    else:
        cloth_ok = cloth_n == 0
        cloth_note = f"切 0 → 入 {cloth_n:,}"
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
            {"id": "clothing", "verdict": verdict(cloth_ok), "note": cloth_note},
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
