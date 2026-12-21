"""fm91-entry-spare-1221 の集計: MK-54（market.food_unmet_signal）と FM-91（firms.entry_spare）を両方入にした
世界（both）を、両方切の世界（off）と比べ、合格線（tally.json。回す前に決めた 7 本）を判定する。MK-54 だけ入の
世界（mk。w355-food-unmet-1220 の入と同じ形）は、FM-91 がどれだけ戻したかを見る参考として並べる。どの腕も
FX-102（fx.import_due_bid）を入にした土台（台本の BASE）。

- 線: 好みの食料が止まったのに値段が動かない・穀物が足りないのに値段が動かない（MK-54 の目当てが残るか）、
  食品工場の稼働率（FM-91 の目当て。建ちすぎると下がる）、食べられた割合 0.95 未満・崩れ・実質 GDP と人口・
  物価指数（世界の線）。数え方は w355-food-unmet-1220 の集計と同じ
- 参考: 好みの食料ごと・期間ごとの内わけ、食品工場の原料待ち、施設の種類ごとの施設×ターン・稼働率と民営の
  参入（FM-91 はどの施設の参入にも効く）、食料の産出と値段、実質の産出の内わけ、参考の欄「買いたい量のうち
  買えなかった割合」（会議 #9482 の結論 #9614）、ログの種類の数"""

import argparse
import json
import os
import re
import statistics

RUN = re.compile(r"^fm91-(?P<arm>off|mk|both)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
ARMS = ("off", "mk", "both")
PAIRS = 16
PERIODS = ("t1_60", "t61_120", "t121_end")
PERIOD_LABELS = {"t1_60": "1〜60", "t61_120": "61〜120", "t121_end": "121〜"}
GROUP_LABELS = {"other": "市場経済・混合経済の島", "planned": "計画経済の島"}
FOODS = ("food", "meat", "fish", "grain")
DICTS = (
    "pref_short",
    "pref_stuck",
    "pref_extra",
    "grain_short",
    "grain_stuck",
    "factory_turns",
    "factory_input",
    "factory_rate",
    "fac_turns",
    "fac_rate",
    "entries",
    "underfed",
    "food_production",
    "runaway",
    "real_output",
    "real_output_goods",
    "real_gdp_by",
    "log_kinds",
    "unmet_sum",
    "unmet_n",
    "unmet_tail20",
    "unmet_tail50",
    "unmet_want_real",
    "unmet_got_real",
    "unmet_islands",
)
SUMS = ("turns", "starved", "real_gdp", "population")
CATS = (
    ("household", "家計の全部"),
    ("food", "　うち食料"),
    ("hh_other", "　うち食料の外"),
    ("factory", "工場の全部"),
    ("inputs", "　うち原料・燃料"),
    ("equipment", "　うち設備（建てる・直す）"),
    ("public", "学校と大学"),
)
LATE = "t121_end"
KINDS_LIST = 20  # 施設の種類の表の行の上限（both と off の差の大きい順）
LOG_LIST = 20  # ログの種類の表の行の上限
RATE_LINE = 0.9  # 食品工場の稼働率の線（both ÷ off）


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def total(d, prefix=""):
    return sum(v for k, v in (d or {}).items() if k.startswith(prefix))


def r(a_, b_):
    return f"{b_ / a_:.3f}" if a_ else "-"


def unmet(d, cat, grp=None, p=None):
    """参考の欄の和（unmet_reference.unmet_summary と同じ形）: n・割合の和・裾・注文と約定の額・zero。"""
    acc = {"n": 0, "sum": 0.0, "tail20": 0, "tail50": 0, "want": 0.0, "got": 0.0, "islands": 0}
    for k, cnt in (d.get("unmet_islands") or {}).items():
        g, pp = k.split("|")
        if (grp is None or g == grp) and (p is None or pp == p):
            acc["islands"] += cnt
    for k, v in (d.get("unmet_n") or {}).items():
        c, g, pp = k.split("|")
        if c != cat or (grp is not None and g != grp) or (p is not None and pp != p):
            continue
        acc["n"] += v
        acc["sum"] += d["unmet_sum"].get(k, 0)
        acc["tail20"] += d["unmet_tail20"].get(k, 0)
        acc["tail50"] += d["unmet_tail50"].get(k, 0)
        acc["want"] += d["unmet_want_real"].get(k, 0)
        acc["got"] += d["unmet_got_real"].get(k, 0)
    acc["zero"] = acc["islands"] - acc["n"]
    return acc


def group_row(key, arms, f, collapse, late_rate):
    """full の組の表の 1 行（切 → MK-54 だけ → 両方）。"""

    def seq(values):
        return " → ".join(values)

    def count(name):
        return seq(format(total(f[x].get(name)), ",") for x in ARMS)

    def factory(x):
        turns = (f[x].get("factory_turns") or {}).get(f"other|{LATE}", 0)
        return f"{turns:,}（{late_rate(f[x]) / 1000:.3f}）"

    cells = [
        f"{key[0]}-s{key[1]}",
        seq(str(collapse(arms[x])) for x in ARMS),
        count("pref_stuck"),
        count("grain_stuck"),
        count("underfed"),
        seq(factory(x) for x in ARMS),
        seq(format(f[x]["real_gdp"], ",.0f") for x in ARMS),
        seq(format(f[x]["population"], ",") for x in ARMS),
        seq(format(f[x].get("cpi_mean", 0), ".1f") for x in ARMS),
    ]
    return "| " + " | ".join(cells) + " |"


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
        m = RUN.match(name)
        if not m:
            continue
        out = {}
        for p in info.get("artifacts", {}).values():
            if p.endswith(".fm91.json"):
                out["probe"] = load(base, p)
            elif p.endswith(".json"):
                out["summary"] = load(base, p)
        if "probe" in out and "summary" in out:
            data.setdefault((m["scenario"], int(m["seed"])), {})[m["arm"]] = out

    def collapse(d):
        return sum(((d.get("summary") or {}).get("collapse") or {}).get("counts", {}).values())

    def kinds(d):
        return ((d.get("summary") or {}).get("collapse") or {}).get("counts", {})

    tot = {arm: {k: 0 for k in SUMS} | {k: {} for k in DICTS} | {"collapse": 0, "kinds": {}} for arm in ARMS}
    cpi_ratios = {"mk": [], "both": []}
    price_end = {arm: {g: [] for g in FOODS} for arm in ARMS}

    def late_rate(f):
        key = f"other|{LATE}"
        n = (f.get("factory_turns") or {}).get(key, 0)
        return (f.get("factory_rate") or {}).get(key, 0) / n if n else 0.0

    lines = [
        "## full の組（切 → MK-54 だけ → 両方）",
        "",
        (
            "どの腕も FX-102（fx.import_due_bid）を入にした土台。「食品工場」は市場経済・混合経済の島の 121 ターン目からの、"
            "建った食品工場の施設×ターンと稼働率の平均（1000 分の 1）。"
        ),
        "",
        (
            "| 組 | 崩れ | 好みの食料が止まったのに値段が動かない島×財×ターン | 穀物が 15% 以上足りないのに値段が"
            "動かない島×ターン | 食べられた割合 0.95 未満の島×ターン | 食品工場の施設×ターン（稼働率） "
            "| 実質 GDP（最後の 50 ターン平均） | 人口（最後） | 物価指数（最後） |"
        ),
        "|---|---|---|---|---|---|---|---|---|",
    ]
    pairs = 0
    for key in sorted(data):
        arms = data[key]
        if any(arm not in arms for arm in ARMS):
            continue
        pairs += 1
        f = {arm: arms[arm]["probe"] for arm in ARMS}
        for arm in ARMS:
            t = tot[arm]
            t["collapse"] += collapse(arms[arm])
            for k, v in kinds(arms[arm]).items():
                t["kinds"][k] = t["kinds"].get(k, 0) + v
            for k in SUMS:
                t[k] += f[arm].get(k, 0)
            for k in DICTS:
                for kk, v in (f[arm].get(k) or {}).items():
                    t[k][kk] = t[k].get(kk, 0) + v
            for g in FOODS:
                if g in (f[arm].get("price_ratio_end") or {}):
                    price_end[arm][g].append(f[arm]["price_ratio_end"][g])
        for arm in ("mk", "both"):
            if f["off"].get("cpi_mean"):
                cpi_ratios[arm].append(f[arm].get("cpi_mean", 0) / f["off"]["cpi_mean"])

        lines.append(group_row(key, arms, f, collapse, late_rate))
    o, mk_, n = tot["off"], tot["mk"], tot["both"]

    def ratio(k, b=n):
        return b[k] / o[k] if o[k] else 0.0

    pref = {arm: total(tot[arm]["pref_stuck"]) for arm in ARMS}
    grain = {arm: total(tot[arm]["grain_stuck"]) for arm in ARMS}
    fed = {arm: total(tot[arm]["underfed"]) for arm in ARMS}
    key_late = f"other|{LATE}"
    ff = {arm: tot[arm]["factory_turns"].get(key_late, 0) for arm in ARMS}
    rate = {arm: (tot[arm]["factory_rate"].get(key_late, 0) / ff[arm] if ff[arm] else 0.0) for arm in ARMS}
    cpi_mid = {arm: (statistics.median(v) if v else 0.0) for arm, v in cpi_ratios.items()}
    lines += [
        "",
        (
            f"合計（切 → MK-54 だけ → 両方）: 崩れ {o['collapse']} → {mk_['collapse']} → {n['collapse']}、"
            f"好みの食料が止まったのに値段が動かない島×財×ターン {pref['off']:,} → {pref['mk']:,} → {pref['both']:,}、"
            f"穀物が足りないのに値段が動かない島×ターン {grain['off']:,} → {grain['mk']:,} → {grain['both']:,}、"
            f"食べられた割合 0.95 未満の島×ターン {fed['off']:,} → {fed['mk']:,} → {fed['both']:,}、"
            f"食品工場（市場・混合、121〜）の施設×ターン {ff['off']:,} → {ff['mk']:,} → {ff['both']:,}・"
            f"稼働率 {rate['off'] / 1000:.3f} → {rate['mk'] / 1000:.3f} → {rate['both'] / 1000:.3f}、"
            f"実質 GDP {ratio('real_gdp', mk_):.3f} 倍・{ratio('real_gdp'):.3f} 倍、"
            f"人口 {ratio('population', mk_):.3f} 倍・{ratio('population'):.3f} 倍、"
            f"物価指数の ÷切 の中央値 {cpi_mid['mk']:.3f}・{cpi_mid['both']:.3f}"
        ),
        "",
        "## 参考（線の外）",
        "",
        (
            "量は内部の値（1000 で割ると計算の単位）。「止まった」は、家計が売りに出た量の層の取り分で止まって注文しなかった"
            "好みの食料（ほかの層の使い残しで埋まる分を除く。切でも同じ式で数え、市場には渡さない）。実質の産出は作った量を"
            "島の初めの値段で数えた額（中間財も含む総産出）。比は ÷切。"
        ),
        "",
        "| | 切 | MK-54 だけ | 両方 | MK-54 だけ÷切 | 両方÷切 |",
        "|---|---|---|---|---|---|",
    ]

    def row(label, vals, fmt="{:,.0f}", ratios=True):
        o_, m_, b_ = vals
        tail = f" {r(o_, m_)} | {r(o_, b_)} |" if ratios else " | |"
        lines.append(f"| {label} | {fmt.format(o_)} | {fmt.format(m_)} | {fmt.format(b_)} |{tail}")

    for g in FOODS:
        for p in PERIODS:
            row(
                f"{g} の止まった量が約定量の 1 割以上の島×ターン（{PERIOD_LABELS[p]}）",
                [total(tot[arm]["pref_short"], f"{g}|{p}|") for arm in ARMS],
            )
            row(
                "　うち次のターンの値段が 1% 以上上がらなかった物",
                [total(tot[arm]["pref_stuck"], f"{g}|{p}|") for arm in ARMS],
            )
        row(f"{g} の止まった量の和", [total(tot[arm]["pref_extra"], f"{g}|") for arm in ARMS])
    for p in PERIODS:
        row(
            f"穀物が 15% 以上足りない島×ターン（{PERIOD_LABELS[p]}）",
            [tot[arm]["grain_short"].get(p, 0) for arm in ARMS],
        )
        row("　うち値段が動かない", [tot[arm]["grain_stuck"].get(p, 0) for arm in ARMS])
    for grp, label in GROUP_LABELS.items():
        for p in PERIODS:
            key = f"{grp}|{p}"
            turns = [tot[arm]["factory_turns"].get(key, 0) for arm in ARMS]
            row(f"食品工場の施設×ターン（{label}、{PERIOD_LABELS[p]}）", turns)
            rates = [tot[arm]["factory_rate"].get(key, 0) / t if t else 0 for arm, t in zip(ARMS, turns, strict=True)]
            row("　稼働率の平均（1000 分の 1）", rates)
            statuses = set()
            for arm in ARMS:
                statuses |= {k.split("|", 2)[2] for k in tot[arm]["factory_input"] if k.startswith(key + "|")}
            for st in sorted(statuses):
                row(f"　{st}", [tot[arm]["factory_input"].get(f"{key}|{st}", 0) for arm in ARMS])
            row(
                f"食べられた割合 0.95 未満の島×ターン（{label}、{PERIOD_LABELS[p]}）",
                [tot[arm]["underfed"].get(key, 0) for arm in ARMS],
            )
    lines += [
        "",
        (
            f"### 施設の種類ごと（市場経済・混合経済の島、{PERIOD_LABELS[LATE]}、両方と切の施設×ターンの差の大きい順に "
            f"{KINDS_LIST} 行）"
        ),
        "",
        (
            "| 種類 | 施設×ターン 切 / MK-54 だけ / 両方 | 両方÷切 | 稼働率（1000 分の 1）切 / MK-54 だけ / 両方 "
            "| 民営の参入（全期間）切 / MK-54 だけ / 両方 |"
        ),
        "|---|---|---|---|---|",
    ]
    kinds_all = set()
    for arm in ARMS:
        kinds_all |= {k.split("|")[0] for k in tot[arm]["fac_turns"]}
    krows = []
    for kind in kinds_all:
        k3 = f"{kind}|other|{LATE}"
        turns = [tot[arm]["fac_turns"].get(k3, 0) for arm in ARMS]
        rates = [tot[arm]["fac_rate"].get(k3, 0) / t if t else 0 for arm, t in zip(ARMS, turns, strict=True)]
        ent = [total(tot[arm]["entries"], f"{kind}|other|") for arm in ARMS]
        if not any(turns) and not any(ent):
            continue
        krows.append((abs(turns[2] - turns[0]), kind, turns, rates, ent))
    krows.sort(key=lambda x: (-x[0], x[1]))
    for _, kind, turns, rates, ent in krows[:KINDS_LIST]:
        lines.append(
            f"| {kind} | {' / '.join(f'{v:,}' for v in turns)} | {r(turns[0], turns[2])} | "
            f"{' / '.join(f'{v:,.0f}' for v in rates)} | {' / '.join(f'{v:,}' for v in ent)} |"
        )
    ent_tot = [total(tot[arm]["entries"]) for arm in ARMS]
    ent_other = [sum(v for k, v in tot[arm]["entries"].items() if k.split("|")[1] == "other") for arm in ARMS]
    lines += [
        "",
        (
            "民営の参入の合計（全部の島）切 / MK-54 だけ / 両方: "
            + " / ".join(format(v, ",") for v in ent_tot)
            + "（市場経済・混合経済の島 "
            + " / ".join(format(v, ",") for v in ent_other)
            + "）"
        ),
        "",
        "| | 切 | MK-54 だけ | 両方 | MK-54 だけ÷切 | 両方÷切 |",
        "|---|---|---|---|---|---|",
    ]
    for g in FOODS:
        for p in PERIODS:
            row(f"{g} の産出（{PERIOD_LABELS[p]}）", [tot[arm]["food_production"].get(f"{g}|{p}", 0) for arm in ARMS])
        row(f"{g} が初めの値段の 10 倍を超えた島×ターン", [total(tot[arm]["runaway"], f"{g}|") for arm in ARMS])
        row(
            f"{g} の最後の値段 ÷ 初めの値段（島の中央値の、組の中央値）",
            [statistics.median(price_end[arm][g]) if price_end[arm][g] else 0 for arm in ARMS],
            fmt="{:.3f}",
            ratios=False,
        )
    for grp, label in GROUP_LABELS.items():
        for p in PERIODS:
            key = f"{grp}|{p}"
            row(f"{label}の実質の産出（{PERIOD_LABELS[p]}）", [tot[arm]["real_output"].get(key, 0) for arm in ARMS])
            row(f"{label}の実質 GDP の和（{PERIOD_LABELS[p]}）", [tot[arm]["real_gdp_by"].get(key, 0) for arm in ARMS])
    for p in PERIODS:
        diffs = []
        for key in set(o["real_output_goods"]) | set(n["real_output_goods"]):
            pp, good = key.split("|", 1)
            if pp == p:
                vals = [tot[arm]["real_output_goods"].get(key, 0) for arm in ARMS]
                diffs.append((vals[2] - vals[0], good, vals))
        diffs.sort(key=lambda x: (-abs(x[0]), x[1]))
        lines.append(
            f"| 実質の産出の切との差の合計（{PERIOD_LABELS[p]}、両方） | | | {sum(d[0] for d in diffs):+,.0f} | | |"
        )
        for _, good, vals in diffs[:8]:
            row(f"　うち {good}（{PERIOD_LABELS[p]}、差の大きい順）", vals)
    row("飢えで亡くなった人", [tot[arm]["starved"] for arm in ARMS], ratios=False)
    lines += [
        "",
        "### 参考の欄「買いたい量のうち買えなかった割合」（会議 #9482 の結論 #9614）",
        "",
        (
            "島×ターンごとに、買いたい量（初めの値段で数えた額）のうち買えなかった割合。平均は割合の平均、裾は 20% 以上・50% "
            "以上の島×ターン、買えた額の割合は和の比、0 は買いたい量のなかった島×ターン。分けは計画経済の島とそうでない島、"
            "期間は 121〜。"
        ),
        "",
        "| 分け | 腕 | 平均 | 20% 以上 | 50% 以上 | 買えた額の割合 | 0 |",
        "|---|---|---|---|---|---|---|",
    ]
    for grp, label in GROUP_LABELS.items():
        for cat, clabel in CATS:
            for arm, alabel in zip(ARMS, ("切", "MK-54 だけ", "両方"), strict=True):
                u = unmet(tot[arm], cat, grp, LATE)
                mean = u["sum"] / u["n"] if u["n"] else 0.0
                got = u["got"] / u["want"] if u["want"] else 0.0
                lines.append(
                    f"| {label}・{clabel} | {alabel} | {mean:.4f} | {u['tail20']:,} | {u['tail50']:,} | "
                    f"{got:.4f} | {u['zero']:,} |"
                )
    lines += [
        "",
        f"### ログの種類（両方と切の差の大きい順に {LOG_LIST} 行）",
        "",
        "| 種類 | 切 | MK-54 だけ | 両方 | 両方÷切 |",
        "|---|---|---|---|---|",
    ]
    logs = set()
    for arm in ARMS:
        logs |= set(tot[arm]["log_kinds"])
    lrows = sorted(
        ((abs(n["log_kinds"].get(k, 0) - o["log_kinds"].get(k, 0)), k) for k in logs), key=lambda x: (-x[0], x[1])
    )
    for _, k in lrows[:LOG_LIST]:
        vals = [tot[arm]["log_kinds"].get(k, 0) for arm in ARMS]
        lines.append(f"| {k} | {vals[0]:,} | {vals[1]:,} | {vals[2]:,} | {r(vals[0], vals[2])} |")
    lines += [
        "",
        "### 崩れの種類（切 → MK-54 だけ → 両方）",
        "",
    ]
    ckinds = sorted(set(o["kinds"]) | set(mk_["kinds"]) | set(n["kinds"]))
    lines.append(
        "、".join(f"{k} {o['kinds'].get(k, 0)} → {mk_['kinds'].get(k, 0)} → {n['kinds'].get(k, 0)}" for k in ckinds)
        or "なし"
    )
    lines.append("")
    whole = pairs == PAIRS

    def verdict(ok):
        return "hold" if not whole else ("pass" if ok else "fail")

    if pref["off"] > 0:
        pref_ok = pref["both"] <= 0.5 * pref["off"]
        pref_note = f"切 {pref['off']:,} → 両方 {pref['both']:,}（{pref['both'] / pref['off']:.3f} 倍。MK-54 だけ {pref['mk']:,}）"
    else:
        pref_ok = pref["both"] == 0
        pref_note = f"切 0 → 両方 {pref['both']:,}"
    grain_ok = grain["both"] <= grain["off"]
    grain_note = f"切 {grain['off']:,} → 両方 {grain['both']:,}" + (
        f"（{grain['both'] / grain['off']:.3f} 倍。MK-54 だけ {grain['mk']:,}）" if grain["off"] else ""
    )
    rate_ok = rate["off"] <= 0 or rate["both"] >= RATE_LINE * rate["off"]
    rate_note = (
        f"切 {rate['off'] / 1000:.3f} → 両方 {rate['both'] / 1000:.3f}"
        + (f"（{rate['both'] / rate['off']:.3f} 倍" if rate["off"] else "（")
        + f"。MK-54 だけ {rate['mk'] / 1000:.3f}。施設×ターン {ff['off']:,} → {ff['mk']:,} → {ff['both']:,}）"
    )
    fed_limit = max(1.1 * fed["off"], fed["off"] + 30)
    fed_ok = fed["both"] <= fed_limit
    collapse_ok = n["collapse"] <= o["collapse"] + 30
    growth_ok = (
        o["real_gdp"] > 0
        and n["real_gdp"] >= 0.98 * o["real_gdp"]
        and o["population"] > 0
        and n["population"] >= 0.98 * o["population"]
    )
    cpi_ok = bool(cpi_ratios["both"]) and cpi_mid["both"] <= 1.05
    result = {
        "lines": [
            {"id": "pref", "verdict": verdict(pref_ok), "note": pref_note},
            {"id": "grain", "verdict": verdict(grain_ok), "note": grain_note},
            {"id": "factory_rate", "verdict": verdict(rate_ok), "note": rate_note},
            {
                "id": "underfed",
                "verdict": verdict(fed_ok),
                "note": f"切 {fed['off']:,} → 両方 {fed['both']:,}（内に収める上限 {fed_limit:,.0f}。MK-54 だけ {fed['mk']:,}）",
            },
            {
                "id": "collapse",
                "verdict": verdict(collapse_ok),
                "note": f"切 {o['collapse']} → 両方 {n['collapse']}（{n['collapse'] - o['collapse']:+d}。MK-54 だけ {mk_['collapse']}）",
            },
            {
                "id": "growth",
                "verdict": verdict(growth_ok),
                "note": f"実質 GDP {ratio('real_gdp'):.3f} 倍、人口 {ratio('population'):.3f} 倍（MK-54 だけ "
                f"{ratio('real_gdp', mk_):.3f}・{ratio('population', mk_):.3f}）",
            },
            {
                "id": "cpi",
                "verdict": verdict(cpi_ok),
                "note": f"両方÷切 の中央値 {cpi_mid['both']:.3f}（{len(cpi_ratios['both'])} 組。MK-54 だけ {cpi_mid['mk']:.3f}）",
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
