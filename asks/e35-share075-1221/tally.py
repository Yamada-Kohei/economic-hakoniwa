"""e35-share075-1221 の集計: 鉄くずと都市鉱山（FM-88）の回収業者の参入の割合 recycling.entry_share を 0.75 に
した入 16 本を、1 回目の測り e35-recycling-1220 の切 16 本（prev-1221.json の off）と並べ、合格線（tally.json。
回す前に決めた 5 本）を判定する。線 1〜4 の数え方は e35-recycling2-1221 の tally.py と同じ。線 5 は回収業者の
入れ替わり（倒産と撤退の合計 ÷ 施設×ターン × 12）を、0.5 の版（測り直し e35-recycling2-1221 の入。prev-1221.json
の v2on）と比べる。

- 切の確かめ: この包みで切を 1 本だけ回す（s075-off-full-small-s2）。最後の指紋が 1 回目の切（prev の off の
  small-s2）と違うか、出力が無ければ、5 本とも保留（hold）にする。
- 入の 16 本が entry_share 0.75 で回ったか（.recycling.json の entry_share）も見て、違えば 5 本とも保留にする。
- 参考に、0.5 の版の入（prev-1221.json の v2on）を組ごとに並べる。"""

import argparse
import json
import os
import re
import statistics

ON = re.compile(r"^s075-on-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
CHECK = "s075-off-full-small-s2"
SHARE = 0.75
CHECK_PAIR = "small-s2"
PAIRS = 16
HERE = os.path.dirname(os.path.abspath(__file__))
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
}
MADE = ("steel", "copper", "iron_ore", "copper_ore")
DICTS = (
    "discarded",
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
)
SUMS = ("turns", "starved", "real_gdp", "population")


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def total(d, prefix="", suffix=""):
    return sum(v for k, v in (d or {}).items() if k.startswith(prefix) and k.endswith(suffix))


def recovery(f, grp="other", period="t121_end"):
    """回収業者が集めた鉄くず ÷ 都市鉱山に入った鉄くず（grp の島、period）。"""
    key = f"iron_scrap|{grp}|{period}"
    return (f.get("collected") or {}).get(key, 0), (f.get("discarded") or {}).get(key, 0)


def churn(f, kind="scrap_yard"):
    """施設の倒産と撤退の合計と、施設×ターン（全部の島と期間）。年の割合は 合計 ÷（施設×ターン ÷ 12）。"""
    fails = total(f.get("failures"), f"facility_bankrupt|{kind}|") + total(f.get("failures"), f"facility_closing|{kind}|")
    return fails, total(f.get("facilities"), f"{kind}/")


def per_year(fails, turns):
    return fails / (turns / 12) if turns else 0.0


def check_line(check, got, want):
    """切の確かめの 1 本の最後の指紋を、1 回目の切と比べた 1 行（同じでも違っても出す）。"""
    head = f"切の確かめ（{CHECK}）の最後の指紋: "
    if check is None or got is None:
        return head + f"出力が無い（1 回目の切 {CHECK_PAIR} は {want[:8]}…）。判定は保留"
    if got == want:
        return head + f"1 回目の切 {CHECK_PAIR} と同じ（{got[:8]}…）"
    return head + f"1 回目の切 {CHECK_PAIR} と違う（{got[:8]}…、1 回目は {want[:8]}…）。判定は保留"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest")
    ap.add_argument("--out")
    a = ap.parse_args()
    with open(a.manifest, encoding="utf-8") as fh:
        man = json.load(fh)
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(a.manifest))
    with open(os.path.join(HERE, "prev-1221.json"), encoding="utf-8") as fh:
        prev = json.load(fh)
    new = {}
    check = None
    for name, info in sorted(man["runs"].items()):
        m = ON.match(name)
        if not m and name != CHECK:
            continue
        out = {}
        for p in info.get("artifacts", {}).values():
            if p.endswith(".recycling.json"):
                out["rec"] = load(base, p)
            elif p.endswith(".json"):
                out["summary"] = load(base, p)
        if "rec" not in out or "summary" not in out:
            continue
        if name == CHECK:
            check = out
        else:
            new[f"{m['scenario']}-s{m['seed']}"] = out
    want = prev["off"][CHECK_PAIR]["digest"]
    got_digest = (check or {}).get("summary", {}).get("digest")
    same_off = got_digest is not None and got_digest == want
    shares = sorted({(d.get("rec") or {}).get("entry_share") for d in new.values()}, key=str)
    same_share = shares == [SHARE]
    old = {
        pair: {"summary": {"collapse": {"counts": p["collapse_counts"]}}, "rec": p["rec"]}
        for pair, p in prev["off"].items()
    }

    def collapse(d):
        return sum(((d.get("summary") or {}).get("collapse") or {}).get("counts", {}).values())

    tot = {arm: {k: 0 for k in SUMS} | {k: {} for k in DICTS} | {"collapse": 0} for arm in ("off", "on")}
    cpi_ratios = []
    price_end = {"off": {}, "on": {}}
    ratio_end = []
    lines = [
        "## full の組（切 → 入。切は 1 回目の測り e35-recycling-1220 の切、入は entry_share 0.75 の版）",
        "",
        (
            "| 組 | 崩れ | 鉄くずの回収の割合（入、市場・混合の島、121〜） | 電炉の施設×ターン（入、121〜） "
            "| 鋼鉄の産出（121〜） | 鉄鉱石の産出（121〜） | 実質 GDP（最後の 50 ターン平均） | 人口（最後） "
            "| 物価指数（最後） |"
        ),
        "|---|---|---|---|---|---|---|---|---|",
    ]
    pairs = 0
    vs_v2 = [
        "## 0.5 の版の入（測り直し e35-recycling2-1221）→ 0.75 の版の入（参考）",
        "",
        "| 組 | 鉄くずの回収の割合（市場・混合の島、121〜） | 回収業者の施設×ターン（121〜） "
        "| 回収業者の倒産と撤退（全期間） | 回収業者の入れ替わり（年、全期間） "
        "| 電炉の施設×ターン（121〜） | 電炉の稼働（市場・混合の島、121〜） | 鋼鉄の産出（121〜） "
        "| 鉄鉱石の産出（121〜） | 崩れ | 実質 GDP（最後の 50 ターン平均） | 人口（最後） | 物価指数（最後） |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    v2tot = {"fails": 0, "turns": 0, "efails": 0, "eturns": 0}
    for pair in sorted(old):
        if pair not in new:
            continue
        m = re.match(r"^(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$", pair)
        pairs += 1
        d_off, d_on = old[pair], new[pair]
        so, sn = d_off["rec"], d_on["rec"]
        v2 = prev["v2on"][pair]["rec"]
        v2_collapse = sum(prev["v2on"][pair]["collapse_counts"].values())
        got2, put2 = recovery(v2)
        got1, put1 = recovery(sn)
        f2, t2 = churn(v2)
        f1, t1 = churn(sn)
        e2, et2 = churn(v2, "electric_furnace")
        v2tot["fails"] += f2
        v2tot["turns"] += t2
        v2tot["efails"] += e2
        v2tot["eturns"] += et2

        def furnace(f):
            rate = (f.get("furnace_rate") or {}).get("other|t121_end", 0)
            count = total(f.get("facilities"), "electric_furnace/", "|other|t121_end")
            return rate / count / 1000 if count else 0

        def made121(f, good):
            return total(f.get("made"), f"{good}|", "|t121_end")

        vs_v2.append(
            f"| {pair} | "
            f"{(got2 / put2 if put2 else 0):.3f} → {(got1 / put1 if put1 else 0):.3f} | "
            f"{total(v2.get('facilities'), 'scrap_yard/', '|t121_end'):,} → "
            f"{total(sn.get('facilities'), 'scrap_yard/', '|t121_end'):,} | "
            f"{f2:,} → {f1:,} | {per_year(f2, t2):.3f} → {per_year(f1, t1):.3f} | "
            f"{total(v2.get('facilities'), 'electric_furnace/', '|t121_end'):,} → "
            f"{total(sn.get('facilities'), 'electric_furnace/', '|t121_end'):,} | "
            f"{furnace(v2):.3f} → {furnace(sn):.3f} | "
            f"{made121(v2, 'steel'):,.0f} → {made121(sn, 'steel'):,.0f} | "
            f"{made121(v2, 'iron_ore'):,.0f} → {made121(sn, 'iron_ore'):,.0f} | "
            f"{v2_collapse} → {collapse(d_on)} | "
            f"{v2['real_gdp']:,.0f} → {sn['real_gdp']:,.0f} | "
            f"{v2['population']:,} → {sn['population']:,} | "
            f"{v2.get('cpi_mean', 0):.1f} → {sn.get('cpi_mean', 0):.1f} |"
        )
        for arm, d, f in (("off", d_off, so), ("on", d_on, sn)):
            t = tot[arm]
            t["collapse"] += collapse(d)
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

        def made(f, good):
            return total(f.get("made"), f"{good}|", "|t121_end")

        lines.append(
            f"| {m['scenario']}-s{m['seed']} | {collapse(d_off)} → {collapse(d_on)} | "
            f"{(got / put if put else 0):.3f} | {furnaces:,} | "
            f"{made(so, 'steel'):,.0f} → {made(sn, 'steel'):,.0f} | "
            f"{made(so, 'iron_ore'):,.0f} → {made(sn, 'iron_ore'):,.0f} | "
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
        check_line(check, got_digest, want),
        "",
        (
            f"入の 16 本の recycling.entry_share: {', '.join(str(x) for x in shares) or '出力が無い'}"
            + ("" if same_share else f"（{SHARE} でない回しがあるので、判定は保留）")
        ),
        "",
        "## 参考（線の外）",
        "",
        (
            "量は計算の単位（1 は 25 トン）。都市鉱山は捨てた物の金属のうちまだ集めていない量、回収の割合は"
            " 集めた量 ÷ 都市鉱山に入った量。電炉の稼働は稼働率の平均。実質の産出は、作った量を島の初めの"
            "値段で数えた額（中間財も含む総産出）。くずを除いた実質の産出は、集めたくずを産出に数えない。"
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
    for kind, label in KIND_LABELS.items():
        recipes = sorted({k.split("|")[0] for side in (o, n) for k in side["facilities"] if k.startswith(f"{kind}/")})
        for rec in recipes:
            for grp, glabel in GROUP_LABELS.items():
                for p in PERIODS:
                    key = f"{rec}|{grp}|{p}"
                    a_, b_ = o["facilities"].get(key, 0), n["facilities"].get(key, 0)
                    lines.append(f"| {label}（{rec}）の施設×ターン（{glabel}、{PERIOD_LABELS[p]}） | {a_:,} | {b_:,} | {r(a_, b_)} |")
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
        lines.append(f"| 電炉のある島の 鉄くず ÷ 鋼鉄 の値段の比の平均（{PERIOD_LABELS[p]}、{k:,} 島×ターン） | | {mean:.3f} | |")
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
                lines.append(f"| {good} の産出（{glabel}、{PERIOD_LABELS[p]}） | {a_:,.0f} | {b_:,.0f} | {r(a_, b_)} |")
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
            lines.append(f"| {glabel}の実質の産出（{PERIOD_LABELS[p]}） | {a_:,.0f} | {b_:,.0f} | {r(a_, b_)} |")
            a_, b_ = o["real_output_no_scrap"].get(key, 0), n["real_output_no_scrap"].get(key, 0)
            lines.append(f"| {glabel}のくずを除いた実質の産出（{PERIOD_LABELS[p]}） | {a_:,.0f} | {b_:,.0f} | {r(a_, b_)} |")
            a_, b_ = o["real_gdp_by"].get(key, 0), n["real_gdp_by"].get(key, 0)
            lines.append(f"| {glabel}の実質 GDP の和（{PERIOD_LABELS[p]}） | {a_:,.0f} | {b_:,.0f} | {r(a_, b_)} |")
    for g in sorted(set(price_end["off"]) | set(price_end["on"])):
        a_ = statistics.median(price_end["off"].get(g, [0]))
        b_ = statistics.median(price_end["on"].get(g, [0]))
        lines.append(f"| 最後の {g} の値段 ÷ 初めの値段（市場・混合の島の中央値の、組の中央値） | {a_:.3f} | {b_:.3f} | |")
    lines += [f"| 飢えで亡くなった人 | {o['starved']:,} | {n['starved']:,} | |", ""]
    lines += [""] + vs_v2 + [""]
    whole = pairs == PAIRS and same_off and same_share
    hold_note = "" if same_off and same_share else "（切の確かめの指紋か entry_share が合わないので保留）"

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
    fails_n, turns_n = churn(n)
    rate_n = per_year(fails_n, turns_n)
    rate_v2 = per_year(v2tot["fails"], v2tot["turns"])
    churn_ok = v2tot["turns"] > 0 and turns_n > 0 and rate_n < rate_v2
    efails_n, eturns_n = churn(n, "electric_furnace")
    lines[lines.index("## 参考（線の外）") : lines.index("## 参考（線の外）")] = [
        (
            f"回収業者の入れ替わり（倒産と撤退の合計 ÷ 施設×ターン × 12、full 16 組、全期間）: 0.5 の版 "
            f"{v2tot['fails']:,} ÷ {v2tot['turns']:,} → 年 {rate_v2:.3f}、0.75 の版 {fails_n:,} ÷ {turns_n:,} → 年 "
            f"{rate_n:.3f}。電炉は 0.5 の版 年 {per_year(v2tot['efails'], v2tot['eturns']):.3f}、"
            f"0.75 の版 年 {per_year(efails_n, eturns_n):.3f}"
        ),
        "",
    ]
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
            {
                "id": "churn",
                "verdict": verdict(churn_ok),
                "note": f"回収業者の倒産と撤退 年 {rate_v2:.3f}（0.5 の版）→ 年 {rate_n:.3f}（0.75 の版）" + hold_note,
            },
        ]
    }
    if not same_off:
        lines.insert(0, f"（切の確かめ {CHECK} の最後の指紋が 1 回目の切と違うか出力が無いので、判定は保留）\n")
    if not same_share:
        lines.insert(0, f"（入の回しの entry_share が {SHARE} でない物があるので、判定は保留）\n")
    if pairs != PAIRS:
        lines.insert(0, f"（{pairs} / {PAIRS} 組しかそろっていないので、判定は保留）\n")
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
