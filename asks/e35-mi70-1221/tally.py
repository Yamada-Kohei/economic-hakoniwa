"""e35-mi70-1221 の集計: アルミ版の自動化（MI-70、既定は入で main に入った）が入の土台で、鉄くずと都市
鉱山（FM-88、recycling.enabled）の入 16 本と切 16 本を並べ、合格線（tally.json。回す前に決めた 4 本）を
判定する。線の数え方は e35-recycling2-1221 の tally.py と同じ（切も入もこの包みで回す）。

- どの回しも MI-70 が入で、recycling.enabled が腕のとおりか（.mi70.json の aluminium_versions・recycling）を
  見て、違えば 4 本とも保留（hold）にする。組が 16 にそろわなくても保留。
- 参考に、MI-70 の無い版の測り直し e35-recycling2-1221 の合計を 1 行並べる（数は下の PREV。表から写した）。"""

import argparse
import json
import os
import re
import statistics

RUN = re.compile(r"^mi70-(?P<arm>off|on)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
PAIRS = 16
PERIODS = ("t1_60", "t61_120", "t121_end")
PERIOD_LABELS = {"t1_60": "1〜60", "t61_120": "61〜120", "t121_end": "121〜"}
GROUP_LABELS = {"planned": "計画経済の島", "other": "市場経済・混合経済の島"}
SCRAPS = ("iron_scrap", "copper_scrap")
SCRAP_LABELS = {"iron_scrap": "鉄くず", "copper_scrap": "銅くず"}
KIND_LABELS = {
    "scrap_yard": "回収業者",
    "electric_furnace": "電炉",
    "steel_mill": "製鉄所",
    "copper_smelter": "銅の精錬所",
    "shipyard": "造船所",
    "auto_parts_plant": "自動車部品工場",
}
MADE = ("steel", "copper", "iron_ore", "copper_ore", "aluminium", "electronics")
UNMET_CATS = (
    ("food", "家計の食料"),
    ("hh_other", "家計の食料の外"),
    ("household", "家計の全部"),
    ("inputs", "工場の原料と燃料"),
    ("equipment", "工場の設備（建てる・直す）"),
    ("factory", "工場の全部"),
    ("public", "学校と大学"),
)
DICTS = (
    "discarded",
    "discarded_from",
    "collected",
    "lost",
    "used",
    "mine_end",
    "facilities",
    "furnace_rate",
    "made",
    "scrap_ratio_sum",
    "scrap_ratio_n",
    "unemployment",
    "island_turns",
    "failures",
    "real_output",
    "real_output_no_scrap",
    "real_gdp_by",
    "unmet_sum",
    "unmet_n",
    "unmet_tail20",
    "unmet_tail50",
    "unmet_want_real",
    "unmet_got_real",
    "unmet_islands",
)
SUMS = ("turns", "starved", "real_gdp", "population")
# MI-70 の無い版（測り直し e35-recycling2-1221、main 68258bc4 ＋ 0ad6947 の差分）の合計。表から写した
PREV = (
    "MI-70 の無い版（測り直し e35-recycling2-1221）: 崩れ 切 381・入 372、鉄くずの回収の割合 0.528、"
    "実質 GDP 1.014 倍、人口 0.997 倍、物価指数の入÷切の中央値 0.995"
)


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def total(d, prefix="", suffix=""):
    return sum(v for k, v in (d or {}).items() if k.startswith(prefix) and k.endswith(suffix))


def recovery(f, grp="other", period="t121_end"):
    """回収業者が集めた鉄くず ÷ 都市鉱山に入った鉄くず（grp の島、period）。"""
    key = f"iron_scrap|{grp}|{period}"
    return (f.get("collected") or {}).get(key, 0), (f.get("discarded") or {}).get(key, 0)


def collapse(d):
    return sum(((d.get("summary") or {}).get("collapse") or {}).get("counts", {}).values())


def collapse_kinds(d):
    return ((d.get("summary") or {}).get("collapse") or {}).get("counts", {})


def unmet(d, cat, grp=None, p=None):
    """参考の欄の和（unmet_reference.unmet_summary と同じ形）。"""
    acc = {"n": 0, "sum": 0.0, "tail20": 0, "tail50": 0, "want": 0.0, "got": 0.0, "islands": 0}
    for k, cnt in (d.get("unmet_islands") or {}).items():
        g, pp = k.split("|")
        if (grp is None or g == grp) and (p is None or pp == p):
            acc["islands"] += cnt
    for k, cnt in (d.get("unmet_n") or {}).items():
        c, g, pp = k.split("|")
        if c != cat or (grp is not None and g != grp) or (p is not None and pp != p):
            continue
        acc["n"] += cnt
        acc["sum"] += d["unmet_sum"].get(k, 0)
        acc["tail20"] += (d.get("unmet_tail20") or {}).get(k, 0)
        acc["tail50"] += (d.get("unmet_tail50") or {}).get(k, 0)
        acc["want"] += (d.get("unmet_want_real") or {}).get(k, 0)
        acc["got"] += (d.get("unmet_got_real") or {}).get(k, 0)
    acc["zero"] = acc["islands"] - acc["n"]
    return acc


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest")
    ap.add_argument("--out")
    a = ap.parse_args()
    with open(a.manifest, encoding="utf-8") as fh:
        man = json.load(fh)
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(a.manifest))
    runs = {"off": {}, "on": {}}
    wrong = []
    for name, info in sorted(man["runs"].items()):
        m = RUN.match(name)
        if not m:
            continue
        out = {}
        for p in info.get("artifacts", {}).values():
            if p.endswith(".mi70.json"):
                out["rec"] = load(base, p)
            elif p.endswith(".json"):
                out["summary"] = load(base, p)
        if "rec" not in out or "summary" not in out:
            continue
        rec = out["rec"]
        if rec.get("aluminium_versions") is not True or rec.get("recycling") != (m["arm"] == "on"):
            wrong.append(name)
        runs[m["arm"]][f"{m['scenario']}-s{m['seed']}"] = out
    tot = {arm: {k: 0 for k in SUMS} | {k: {} for k in DICTS} | {"collapse": 0} for arm in runs}
    kinds = {arm: {} for arm in runs}
    cpi_ratios = []
    price_end = {"off": {}, "on": {}}
    ratio_end = []
    lines = [
        "## full の組（切 → 入。どちらも MI-70 は入、鉄くずと都市鉱山だけ切と入）",
        "",
        (
            "| 組 | 崩れ | 鉄くずの回収の割合（入、市場・混合の島、121〜） | 電炉の施設×ターン（入、121〜） "
            "| アルミ版の自動化の施設×ターン（造船所・部品工場、121〜） | 鋼鉄の産出（121〜） "
            "| アルミの産出（121〜） | 実質 GDP（最後の 50 ターン平均） | 人口（最後） | 物価指数（最後） |"
        ),
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    pairs = 0

    def made121(f, good):
        return total(f.get("made"), f"{good}|", "|t121_end")

    def alu_auto(f):
        return sum(
            total(f.get("facilities"), f"{kind}/aluminium_automated|", "|t121_end")
            for kind in ("shipyard", "auto_parts_plant")
        )

    for pair in sorted(set(runs["off"]) & set(runs["on"])):
        d_off, d_on = runs["off"][pair], runs["on"][pair]
        so, sn = d_off["rec"], d_on["rec"]
        pairs += 1
        for arm, d, f in (("off", d_off, so), ("on", d_on, sn)):
            t = tot[arm]
            t["collapse"] += collapse(d)
            for k, v in collapse_kinds(d).items():
                kinds[arm][k] = kinds[arm].get(k, 0) + v
            for k in SUMS:
                t[k] += f.get(k, 0)
            for k in DICTS:
                for key, v in (f.get(k) or {}).items():
                    t[k][key] = t[k].get(key, 0) + v
            for g, v in (f.get("price_end") or {}).items():
                price_end[arm].setdefault(g, []).append(v)
        if sn.get("scrap_ratio_end") is not None:
            ratio_end.append(sn["scrap_ratio_end"])
        if so.get("cpi_mean"):
            cpi_ratios.append(sn.get("cpi_mean", 0) / so["cpi_mean"])
        got, put = recovery(sn)
        furnaces = total(sn.get("facilities"), "electric_furnace/", "|t121_end")
        lines.append(
            f"| {pair} | {collapse(d_off)} → {collapse(d_on)} | "
            f"{(got / put if put else 0):.3f} | {furnaces:,} | "
            f"{alu_auto(so):,} → {alu_auto(sn):,} | "
            f"{made121(so, 'steel'):,.0f} → {made121(sn, 'steel'):,.0f} | "
            f"{made121(so, 'aluminium'):,.0f} → {made121(sn, 'aluminium'):,.0f} | "
            f"{so['real_gdp']:,.0f} → {sn['real_gdp']:,.0f} | "
            f"{so['population']:,} → {sn['population']:,} | "
            f"{so.get('cpi_mean', 0):.1f} → {sn.get('cpi_mean', 0):.1f} |"
        )
    o, n = tot["off"], tot["on"]

    def ratio(k):
        return n[k] / o[k] if o[k] else 0.0

    def r(a_, b_):
        return f"{b_ / a_:.3f}" if a_ else "-"

    got, put = recovery(n)
    share = got / put if put else 0.0
    cpi_mid = statistics.median(cpi_ratios) if cpi_ratios else 0.0
    lines += [
        "",
        (
            f"合計: 崩れ 切 {o['collapse']}・入 {n['collapse']}、鉄くずの回収の割合（入、市場・混合の島、121〜）"
            f" {share:.3f}、実質 GDP {ratio('real_gdp'):.3f} 倍、人口 {ratio('population'):.3f} 倍、"
            f"物価指数の入÷切の中央値 {cpi_mid:.3f}"
        ),
        "",
        PREV,
        "",
        (
            "回しの設定: どの回しも MI-70（automation.aluminium_versions）が入で、recycling.enabled が腕の"
            "とおり" + ("。" if not wrong else f"でない回しがある（{', '.join(wrong)}）。判定は保留")
        ),
        "",
        "## 参考（線の外）",
        "",
        (
            "量は計算の単位（1 は 25 トン）。都市鉱山は捨てた物の金属のうちまだ集めていない量、回収の割合は"
            " 集めた量 ÷ 都市鉱山に入った量。捨てた財ごとの量は、都市鉱山に入れるときに渡った財の量（金属に"
            "直す前。電子機器にはアルミ版の自動化で使い終えた分が入る）。実質の産出は、作った量を島の初めの"
            "値段で数えた額（中間財も含む総産出）。"
        ),
        "",
        "| | 切 | 入 | 入÷切 |",
        "|---|---|---|---|",
    ]
    for scrap in SCRAPS:
        for grp, label in GROUP_LABELS.items():
            for p in PERIODS:
                key = f"{scrap}|{grp}|{p}"
                cells = [
                    f"{n[d].get(key, 0):,.0f}"
                    for d in ("discarded", "collected", "used", "lost", "mine_end")
                ]
                lines.append(
                    f"| {SCRAP_LABELS[scrap]}: 入った・集めた・使った・失われた・期間の終わりの都市鉱山"
                    f"（{label}、{PERIOD_LABELS[p]}） | | {' ・ '.join(cells)} | |"
                )
    goods = sorted({k.split("|")[0] for k in n["discarded_from"]})
    for good in goods:
        for grp, glabel in GROUP_LABELS.items():
            cells = [f"{n['discarded_from'].get(f'{good}|{grp}|{p}', 0):,.1f}" for p in PERIODS]
            lines.append(
                f"| 都市鉱山に入れた {good}（{glabel}、1〜60・61〜120・121〜） | | {' ・ '.join(cells)} | |"
            )
    for kind, label in KIND_LABELS.items():
        recipes = sorted(
            {k.split("|")[0] for side in (o, n) for k in side["facilities"] if k.startswith(f"{kind}/")}
        )
        for rec in recipes:
            for grp, glabel in GROUP_LABELS.items():
                for p in PERIODS:
                    key = f"{rec}|{grp}|{p}"
                    a_, b_ = o["facilities"].get(key, 0), n["facilities"].get(key, 0)
                    lines.append(
                        f"| {label}（{rec}）の施設×ターン（{glabel}、{PERIOD_LABELS[p]}） "
                        f"| {a_:,} | {b_:,} | {r(a_, b_)} |"
                    )
    for grp, glabel in GROUP_LABELS.items():
        for p in PERIODS:
            count = total(n["facilities"], "electric_furnace/", f"|{grp}|{p}")
            rate = n["furnace_rate"].get(f"{grp}|{p}", 0)
            lines.append(
                f"| 電炉の稼働（{glabel}、{PERIOD_LABELS[p]}） | | "
                f"{(rate / count / 1000 if count else 0):.3f} | |"
            )
    for p in PERIODS:
        k = n["scrap_ratio_n"].get(p, 0)
        mean = n["scrap_ratio_sum"].get(p, 0) / k if k else 0
        lines.append(
            f"| 電炉のある島の 鉄くず ÷ 鋼鉄 の値段の比の平均（{PERIOD_LABELS[p]}、{k:,} 島×ターン） "
            f"| | {mean:.3f} | |"
        )
    if ratio_end:
        lines.append(
            f"| 最後のターンの 鉄くず ÷ 鋼鉄 の値段の比（電炉のある島の中央値の、組の中央値） | | "
            f"{statistics.median(ratio_end):.3f} | |"
        )
    for good in MADE:
        for grp, glabel in GROUP_LABELS.items():
            for p in PERIODS:
                key = f"{good}|{grp}|{p}"
                a_, b_ = o["made"].get(key, 0), n["made"].get(key, 0)
                lines.append(
                    f"| {good} の産出（{glabel}、{PERIOD_LABELS[p]}） | {a_:,.0f} | {b_:,.0f} | {r(a_, b_)} |"
                )
    for grp, glabel in GROUP_LABELS.items():
        for p in PERIODS:
            key = f"{grp}|{p}"
            n_o, n_n = o["island_turns"].get(key, 0), n["island_turns"].get(key, 0)
            u_o = o["unemployment"].get(key, 0) / n_o if n_o else 0
            u_n = n["unemployment"].get(key, 0) / n_n if n_n else 0
            lines.append(f"| 失業率の平均（{glabel}、{PERIOD_LABELS[p]}） | {u_o:.4f} | {u_n:.4f} | |")
    for log in ("facility_bankrupt", "facility_closing"):
        for kind in ("all", *KIND_LABELS):
            a_, b_ = total(o["failures"], f"{log}|{kind}|"), total(n["failures"], f"{log}|{kind}|")
            label = "全部の施設" if kind == "all" else KIND_LABELS[kind]
            lines.append(f"| {log}（{label}） | {a_:,} | {b_:,} | {r(a_, b_)} |")
    for grp, glabel in GROUP_LABELS.items():
        for p in PERIODS:
            key = f"{grp}|{p}"
            a_, b_ = o["real_output"].get(key, 0), n["real_output"].get(key, 0)
            lines.append(
                f"| {glabel}の実質の産出（{PERIOD_LABELS[p]}） | {a_:,.0f} | {b_:,.0f} | {r(a_, b_)} |"
            )
            a_, b_ = o["real_output_no_scrap"].get(key, 0), n["real_output_no_scrap"].get(key, 0)
            lines.append(
                f"| {glabel}のくずを除いた実質の産出（{PERIOD_LABELS[p]}） | {a_:,.0f} | {b_:,.0f} "
                f"| {r(a_, b_)} |"
            )
            a_, b_ = o["real_gdp_by"].get(key, 0), n["real_gdp_by"].get(key, 0)
            lines.append(
                f"| {glabel}の実質 GDP の和（{PERIOD_LABELS[p]}） | {a_:,.0f} | {b_:,.0f} | {r(a_, b_)} |"
            )
    for g in sorted(set(price_end["off"]) | set(price_end["on"])):
        a_ = statistics.median(price_end["off"].get(g, [0]))
        b_ = statistics.median(price_end["on"].get(g, [0]))
        lines.append(
            f"| 最後の {g} の値段 ÷ 初めの値段（市場・混合の島の中央値の、組の中央値） | {a_:.3f} | {b_:.3f} | |"
        )
    lines.append(f"| 飢えで亡くなった人 | {o['starved']:,} | {n['starved']:,} | |")
    for kind in sorted(set(kinds["off"]) | set(kinds["on"])):
        a_, b_ = kinds["off"].get(kind, 0), kinds["on"].get(kind, 0)
        lines.append(f"| 崩れの種類 {kind} | {a_:,} | {b_:,} | {b_ - a_:+,} |")
    lines += [
        "",
        "### 参考の欄: 買いたい量のうち買えなかった割合（会議 #9482 の結論 #9614。線の外）",
        "",
        (
            "島×ターンごとの 買えなかった額 ÷ 買いたい額（初めの値段で足す）の平均。n は買いたい量のあった島×"
            "ターン、zero は買いたい量が 0 で平均に入れなかった島×ターン、裾は割合が 20%・50% 以上の島×ターン。"
        ),
        "",
        "| 分け | 島 | 期間 | 切: 平均（n・zero・裾 20/50） | 入: 平均（n・zero・裾 20/50） |",
        "|---|---|---|---|---|",
    ]
    for cat, label in UNMET_CATS:
        for grp, glabel in GROUP_LABELS.items():
            for p in PERIODS:
                cells = []
                for side in (o, n):
                    u = unmet(side, cat, grp, p)
                    mean = u["sum"] / u["n"] if u["n"] else 0.0
                    cells.append(f"{mean:.4f}（{u['n']:,}・{u['zero']:,}・{u['tail20']:,}/{u['tail50']:,}）")
                lines.append(f"| {label} | {glabel} | {PERIOD_LABELS[p]} | {cells[0]} | {cells[1]} |")
    whole = pairs == PAIRS and not wrong
    hold_note = "" if not wrong else "（回しの設定が合わないので保留）"

    def verdict(ok):
        return "hold" if not whole else ("pass" if ok else "fail")

    recovery_ok = put > 0 and share >= 0.5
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
            {
                "id": "recovery",
                "verdict": verdict(recovery_ok),
                "note": f"集めた {got:,.0f} ÷ 入った {put:,.0f} = {share:.3f}" + hold_note,
            },
            {
                "id": "collapse",
                "verdict": verdict(collapse_ok),
                "note": f"切 {o['collapse']} → 入 {n['collapse']}（{n['collapse'] - o['collapse']:+d}）"
                + hold_note,
            },
            {
                "id": "growth",
                "verdict": verdict(growth_ok),
                "note": f"実質 GDP {ratio('real_gdp'):.3f} 倍、人口 {ratio('population'):.3f} 倍" + hold_note,
            },
            {
                "id": "cpi",
                "verdict": verdict(cpi_ok),
                "note": f"入÷切 の中央値 {cpi_mid:.3f}（{len(cpi_ratios)} 組）" + hold_note,
            },
        ]
    }
    if wrong:
        lines.insert(0, f"（回しの設定が腕と合わない物があるので、判定は保留: {', '.join(wrong)}）\n")
    if pairs != PAIRS:
        lines.insert(0, f"（{pairs} / {PAIRS} 組しかそろっていないので、判定は保留）\n")
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
