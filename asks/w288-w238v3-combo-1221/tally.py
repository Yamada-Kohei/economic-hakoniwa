"""w288-w238v3-combo-1221 の集計: 小さく建てる（W-288 の 5 版）と W-238 の 3 版の 3 つを一緒に入にした入 16 本を、
5 版の測り w288-small-entry5-1220 の切 16 本（prev-v5.json。版の切の計算と台本の切の側は同じ）と並べ、合格線
（tally.json。w288-w238-combo-1220 と同じ 5 本）を判定する。表と参考の欄は 5 版の tally.py と同じ数え方で、
5 版だけの入と、5 版＋W-238 の 2 版の入（w288-w238-combo-1220）とも並べる。切を 5 版の測りから借りるので、切の
確かめの回し（cb3-off-full-small-s1）の最後の指紋が 5 版の切と同じでなければ（または出力が無ければ）、判定は
保留にする。"""

import argparse
import json
import os
import re
import statistics

NAME = re.compile(r"^se-(?P<arm>off|on)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
RUN = re.compile(r"^cb3-on-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")  # この包みの入
OFFCHECK = re.compile(r"^cb3-off-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")  # 切が 5 版の切と同じかの確かめ
HERE = os.path.dirname(os.path.abspath(__file__))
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
    "unmet_sum",
    "unmet_n",
    "unmet_tail20",
    "unmet_tail50",
    "unmet_want_real",
    "unmet_got_real",
)
# 参考の欄の分け（台本の分けの名前 → 表の名前）
CATS = (
    ("household", "家計の全部"),
    ("food", "　家計の食料（穀物・魚・肉・加工食品）"),
    ("hh_other", "　家計の食料の外"),
    ("factory", "工場の全部（原料・燃料と設備）"),
    ("inputs", "　工場の原料・燃料"),
    ("equipment", "　工場の設備"),
    ("build", "　　建てる工事の資材"),
    ("repair", "　　直す資材"),
    ("public", "学校と大学の買い（工場の外）"),
    ("fac_other", "施設のそのほかの買い（工場の外）"),
)
PERIOD_CATS = ("household", "food", "hh_other", "factory", "inputs", "equipment")
PAIR_CATS = ("food", "hh_other", "inputs", "equipment")
SUMS = ("turns", "starved", "real_gdp", "population")


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def total(d, prefix=""):
    return sum(v for k, v in (d or {}).items() if k.startswith(prefix))


def unmet(d, cat, grp=None, p=None):
    """参考の欄の和（grp・p が None なら全部）: 島×ターンの数・割合の和・裾の数・注文と約定の額。"""
    acc = {"n": 0, "sum": 0.0, "tail20": 0, "tail50": 0, "want": 0.0, "got": 0.0}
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
    return acc


def share(acc, key="sum"):
    """島×ターンの平均（key が sum）か、裾の島×ターンの割合（key が tail20・tail50）。"""
    return acc[key] / acc["n"] if acc["n"] else None


def pct(x):
    return "-" if x is None else f"{x * 100:.2f}%"


def arrow(a, b, key="sum"):
    return f"{pct(share(a, key))} → {pct(share(b, key))}"


def got_ratio(a, b):
    return f"{b['got'] / a['got']:.3f}" if a["got"] else "-"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest")
    ap.add_argument("--out")
    a = ap.parse_args()
    with open(a.manifest, encoding="utf-8") as fh:
        man = json.load(fh)
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(a.manifest))
    with open(os.path.join(HERE, "prev-v5.json"), encoding="utf-8") as fh:
        prev = json.load(fh)["pairs"]
    new_runs = {}
    checks = {}
    for name, info in sorted(man["runs"].items()):
        c = OFFCHECK.match(name)
        if c:
            for p in info.get("artifacts", {}).values():
                if p.endswith(".json") and not p.endswith(".small.json"):
                    checks[f"{c['scenario']}-s{c['seed']}"] = load(base, p)
            continue
        m = RUN.match(name)
        if not m:
            continue
        out = {}
        for p in info.get("artifacts", {}).values():
            if p.endswith(".small.json"):
                out["small"] = load(base, p)
            elif p.endswith(".json"):
                out["summary"] = load(base, p)
        new_runs[f"{m['scenario']}-s{m['seed']}"] = out
    # 切は 5 版の測りの切（prev-v5.json）、入はこの包みの入を、5 版の tally と同じ名前で並べる
    data = {}
    for key, pv in prev.items():
        scenario, seed = key.rsplit("-s", 1)
        data[f"se-off-full-{scenario}-s{seed}"] = {
            "small": pv["off"]["small"],
            "summary": {"collapse": {"counts": pv["off"]["collapse"]}},
        }
        if key in new_runs:
            data[f"se-on-full-{scenario}-s{seed}"] = new_runs[key]

    def collapse(d):
        return sum(((d.get("summary") or {}).get("collapse") or {}).get("counts", {}).values())

    tot = {arm: {k: 0 for k in SUMS} | {k: {} for k in DICTS} | {"collapse": 0} for arm in ("off", "on")}
    cpi_ratios = []
    price_end = {"off": [], "on": []}
    unmet_rows = []  # 組ごとの買えなかった割合（参考）
    same_off = bool(checks)
    lines = [
        "## 切が 5 版の測りの切と同じか（確かめの回し。違うか出力が無ければ判定は保留）",
        "",
        "| 回し | 同じ | 中身 |",
        "|---|---|---|",
    ]
    for key in sorted(checks):
        got = (checks[key] or {}).get("digest") or ""
        want = ((prev.get(key) or {}).get("off") or {}).get("digest") or ""
        same = bool(got) and got == want
        same_off = same_off and same
        lines.append(f"| cb3-off-full-{key} | {'はい' if same else 'いいえ'} | 指紋 {got[:8]}（5 版の切 {want[:8]}） |")
    if not checks:
        lines.append("| （無し） | いいえ | 確かめの回しの出力が無い |")
    lines += [
        "",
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
        unmet_rows.append((f"{m['scenario']}-s{m['seed']}", so, sn))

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
    lines += [
        "## 参考の欄（線の外。会議 #9482 の既定 2・むぎの意見 #9484）",
        "",
        ("買いたい量のうち買えなかった割合を、島×ターンごとに Σ(注文した量 − 約定した量) × 初めの値段 ÷ "
         "Σ注文した量 × 初めの値段 で出し（初めの値段は島の初めの値段。実質の産出と同じ）、その平均と、割合が "
         "20% 以上・50% 以上の島×ターンの割合（裾。境目は仮）、買えた量（約定した量 × 初めの値段の和）を切と入で"
         "並べる。家計の注文には値段の段（安ければ多く買う段）も入るので、値段が高くて買わなかった段も買えなかった"
         "量に入る（品切れだけではない）。火力発電所の燃料の買い足し・国の穀物の備蓄の買い足し・計画経済の商社の"
         "輸出の計画の分の買いは除く。"),
        "",
    ]
    head = "| 平均（切 → 入） | 20% 以上の島×ターン（切 → 入） | 50% 以上（切 → 入） | 買えた量 入÷切 |"
    for grp, label in GROUP_LABELS.items():
        lines += [f"### {label}（全部の期間）", "", "| 分け " + head, "|---|---|---|---|---|"]
        for cat, clabel in CATS:
            a_, b_ = unmet(o, cat, grp), unmet(n, cat, grp)
            if a_["n"] or b_["n"]:
                lines.append(
                    f"| {clabel} | {arrow(a_, b_)} | {arrow(a_, b_, 'tail20')} | {arrow(a_, b_, 'tail50')} | "
                    f"{got_ratio(a_, b_)} |"
                )
        lines.append("")
    lines += [f"### {GROUP_LABELS['other']}の期間ごと", "", "| 分け（期間） " + head, "|---|---|---|---|---|"]
    for cat, clabel in CATS:
        if cat not in PERIOD_CATS:
            continue
        for p in PERIODS:
            a_, b_ = unmet(o, cat, "other", p), unmet(n, cat, "other", p)
            if a_["n"] or b_["n"]:
                lines.append(
                    f"| {clabel.strip('　')}（{PERIOD_LABELS[p]}） | {arrow(a_, b_)} | {arrow(a_, b_, 'tail20')} | "
                    f"{arrow(a_, b_, 'tail50')} | {got_ratio(a_, b_)} |"
                )
    lines += [
        "",
        "## 参考: 組ごとの、買いたい量のうち買えなかった割合（全部の島×ターンの平均、切 → 入）",
        "",
        "| 組 | 家計の食料 | 家計の食料の外 | 工場の原料・燃料 | 工場の設備 |",
        "|---|---|---|---|---|",
    ]
    for label, so, sn in unmet_rows:
        cells = [arrow(unmet(so, c), unmet(sn, c)) for c in PAIR_CATS]
        lines.append(f"| {label} | " + " | ".join(cells) + " |")
    lines.append("")
    # 前の入 2 つ（prev-v5.json の on_v5 = 5 版だけ、on_v2combo = 5 版＋W-238 の 2 版）の組ごとの数と合計
    earlier = (("on_v5", "5 版だけの入"), ("on_v2combo", "5 版＋2 版の入"))
    acc = {k: {"collapse": 0, "starved": 0, "cloth": 0, "real_gdp": 0.0, "population": 0} for k, _ in earlier}
    lines += [
        (
            "## 参考: 5 版だけの入（w288-small-entry5-1220）／5 版＋W-238 の 2 版の入（w288-w238-combo-1220）"
            "→ 5 版＋W-238 の 3 版の入"
        ),
        "",
        "| 組 | 崩れ | 飢えで亡くなった人 | 衣料が買いたい量の 6 割未満の島×ターン（市場・混合） | 実質 GDP | 人口 |",
        "|---|---|---|---|---|---|",
    ]
    for key in sorted(prev):
        d = new_runs.get(key)
        if not d or "small" not in d:
            continue
        sn = d["small"]
        cells = {"collapse": [], "starved": [], "cloth": [], "real_gdp": [], "population": []}
        for k, _ in earlier:
            pv = prev[key].get(k) or {}
            vals = {
                "collapse": sum((pv.get("collapse") or {}).values()),
                "starved": pv.get("starved", 0),
                "cloth": pv.get("cloth_short_other", 0),
                "real_gdp": pv.get("real_gdp") or 0,
                "population": pv.get("population") or 0,
            }
            for f, v in vals.items():
                acc[k][f] += v
            cells["collapse"].append(f"{vals['collapse']}")
            cells["starved"].append(f"{vals['starved']:,}")
            cells["cloth"].append(f"{vals['cloth']:,}")
            cells["real_gdp"].append(f"{vals['real_gdp']:,.0f}")
            cells["population"].append(f"{vals['population']:,}")
        now = {
            "collapse": f"{collapse(d)}",
            "starved": f"{sn.get('starved', 0):,}",
            "cloth": f"{total(sn.get('cloth_short'), 'other|'):,}",
            "real_gdp": f"{sn.get('real_gdp', 0):,.0f}",
            "population": f"{sn.get('population', 0):,}",
        }
        row = [f"{' / '.join(cells[f])} → {now[f]}" for f in cells]
        lines.append(f"| {key} | " + " | ".join(row) + " |")
    lines += ["", "（どの欄も「5 版だけの入 / 5 版＋2 版の入 → 5 版＋3 版の入」）", ""]
    for k, label in earlier:
        a_ = acc[k]
        lines.append(
            f"{label}の合計（同じ切に対して）: 崩れ {a_['collapse']}、飢えで亡くなった人 {a_['starved']:,}、"
            f"衣料が 6 割未満の島×ターン {a_['cloth']:,}、実質 GDP {r(o['real_gdp'], a_['real_gdp'])} 倍、"
            f"人口 {r(o['population'], a_['population'])} 倍"
        )
        lines.append("")
    whole = pairs == PAIRS and same_off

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
    if o["starved"] > 0:
        starved_ok = n["starved"] <= 1.05 * o["starved"]
        starved_note = f"切 {o['starved']:,} → 入 {n['starved']:,}（{n['starved'] / o['starved']:.3f} 倍）"
    else:
        starved_ok = n["starved"] == 0
        starved_note = f"切 0 → 入 {n['starved']:,}"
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
            {
                "id": "starved",
                "verdict": verdict(starved_ok),
                "note": starved_note,
            },
        ]
    }
    if pairs != PAIRS:
        lines.insert(0, f"（{pairs} / {PAIRS} 組しかそろっていないので、判定は保留）\n")
    if not same_off:
        lines.insert(0, "（切の確かめの回しが 5 版の切と同じでないか、出力が無いので、判定は保留）\n")
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
