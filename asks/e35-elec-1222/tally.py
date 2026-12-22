"""e35-elec-1222 の集計: 台帳の 15 個の切り替えを入にした土台で、鉄くずと都市鉱山（FM-88、
recycling.enabled）の入と切を、ふつうの測りの世界（std）と電子機器が手に入る世界（elec）で 16 組ずつ並べ、
合格線（tally.json。回す前に決めた 13 本）を判定する。世界ごとの 4 本の数え方は e35-mi70-1221 の tally.py と
同じ。std では、切で回した世界を途中から入にする腕（mid）も切と並べる。

- 世界ごとに 4 本（回収・崩れ・実質 GDP と人口・物価）と、重なりの 1 本（elec で、アルミ版の自動化の施設×
  ターンが切と入の両方で 0 より多く、都市鉱山に入った銅くずも 0 より多い）。重なりの線が不合格なら、ほかが
  合格でも「MI-70 との重なりは未確認」として合格にしない。
- 途中から入（mid）に 4 本: 崩れ（見るターンが半分ほどなので +15）・実質 GDP と人口・物価（switches-on3-1222 の
  途中から入の線と同じ値）と、使われたかの 1 本（回収業者と電炉の施設×ターンと、集めた鉄くずが、どれも 0 より
  多い）。使われたかの線が不合格なら、ほかが合格でも「途中から入は確かめられていない」とする。
- どの回しも、MI-70・FX-102 が入、台帳の 15 個が入の値、recycling.enabled が腕のとおり（mid は決めたターンから
  入）、世界が名前のとおりかを .e35e.json で見て、違えばその世界と腕の線を保留（hold）にする。組が 16 に
  そろわなくても保留。"""

import argparse
import json
import os
import re
import statistics

RUN = re.compile(
    r"^e35e-(?P<world>std|elec)-(?P<arm>off|on|mid)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$"
)
# 比べる物の名前 → （見出し、世界、入の側の腕）
COMPARE = {
    "std": ("ふつうの測りの世界", "std", "on"),
    "elec": ("電子機器が手に入る世界", "elec", "on"),
    "std_mid": ("ふつうの測りの世界を途中から入にした腕", "std", "mid"),
}
FLIP = {500: 301, 300: 151}  # mid の腕で入にするターン（回しのターン数 → ターン。台本の FLIP と同じ）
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
    "electronics_plant": "電子機器工場",
}
# どちらの腕でも入の台帳の切り替え（台本の SWITCHES と同じ）
SWITCHES = {
    "firms.receiver_awaits_cargo": True,
    "trade.bloc_average_buyers": True,
    "trade.order_funding": True,
    "loans.pledge_keep_food": True,
    "household.food_within_budget": True,
    "power.owners_keep_food": True,
    "firms.small_entry.enabled": True,
    "household.food_share_pass": True,
    "firms.closing_repay.enabled": True,
    "firms.grid_hookup": True,
    "founding.carried_inputs.chemicals": 30,
    "housing.eviction.enabled": True,
    "trade.reexport_unsold_imports": True,
    "market.food_unmet_signal": True,
    "firms.entry_spare": True,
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
    "sizes",
    "furnace_rate",
    "recipe_rate",
    "auto_all",
    "market",
    "copper_ratio_sum",
    "copper_ratio_n",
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
# 前の測り e35-mi70-1221（main c400a7e、15 個は切、直す前の版、ふつうの世界）の合計。表から写した
PREV = (
    "前の測り e35-mi70-1221（15 個は切、不具合を直す前の版、ふつうの測りの世界）: 崩れ 切 381・入 372、"
    "鉄くずの回収の割合 0.528、実質 GDP 1.014 倍、人口 0.997 倍、物価指数の入÷切の中央値 0.995"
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


def ratio_of(a_, b_, digits=3):
    return f"{b_ / a_:.{digits}f}" if a_ else "-"


def late_table(runs):
    """途中から入の腕が入にするターンから後だけの数（切・途中から入・1 ターン目から入）。崩れは、前の期間に
    当たった島も、後の期間に当たれば数える（switches-on3b-1222 の late_table と同じ数え方）。"""
    arms = ("off", "mid", "on")
    pairs = sorted(set(runs["off"]) & set(runs["mid"]) & set(runs["on"]))
    acc = {arm: {} for arm in arms}
    ratios = {arm: {"real_gdp": [], "cpi": []} for arm in ("mid", "on")}
    mids = {arm: {"steel_price": [], "scrap_ratio": [], "scrap_ratio_planned": []} for arm in arms}

    def put(arm, key, value):
        acc[arm][key] = acc[arm].get(key, 0) + value

    for pair in pairs:
        base = {}
        for arm in arms:
            run = runs[arm][pair]
            rec, after = run["rec"], run["rec"]["after"]
            names = rec["track_names"]
            rows = rec["track"][(after["start"] or 1) - 1 :]
            for kind in collapse_kinds(run):  # 崩れに数えない動き（技術の広まり）は外す
                for key in ("hits", "hit_turns"):
                    put(arm, key, after[key].get(kind, 0))
            for key in ("starved", "underfed"):
                for name, v in after[key].items():
                    if name.endswith("|post"):
                        put(arm, f"{key}_all", v)
            for i, name in enumerate(names):
                values = [row[i] for row in rows if row[i] is not None]
                if name in ("real_gdp", "cpi"):
                    mean = sum(values) / max(1, len(values))
                    if name == "real_gdp":
                        put(arm, name, mean)
                    if arm == "off":
                        base[name] = mean
                    elif base.get(name):
                        ratios[arm][name].append(mean / base[name])
                elif name in mids[arm]:
                    if values:
                        mids[arm][name].append(statistics.median(values))
                elif name not in ("population", "starved"):
                    put(arm, name, sum(values))
    labels = (
        ("hits", "崩れ（その後に当たった島×種類）"),
        ("hit_turns", "崩れの当たった島×種類×ターン"),
        ("starved_all", "飢えで亡くなった人"),
        ("underfed_all", "食べられた割合 0.95 未満の層×島×ターン"),
        ("real_gdp", "実質 GDP（その後の平均の、組の合計）"),
        ("entries", "民営の参入の全部"),
        ("yards", "　うち回収業者"),
        ("furnaces", "　うち電炉"),
        ("mills", "　うち製鉄所"),
        ("failures", "倒産と撤退の全部"),
        ("mill_failures", "　うち製鉄所"),
        ("steel", "鋼鉄の産出"),
        ("scrap_in", "都市鉱山に入った鉄くず"),
        ("scrap_got", "回収業者が集めた鉄くず"),
        ("scrap_used", "電炉が使った鉄くず"),
    )
    lines = [
        "",
        f"### 入にした後の期間だけの数（500 ターンの組は 301〜500、300 は 151〜300 ターン目。{len(pairs)} 組。線の外）",
        "",
        "| その後だけの数 | 切 | 途中から入 | ÷ 切 | 1 ターン目から入 | ÷ 切 |",
        "|---|---|---|---|---|---|",
    ]
    for key, label in labels:
        o, m, n = (acc[arm].get(key, 0) for arm in arms)
        lines.append(f"| {label} | {o:,.0f} | {m:,.0f} | {ratio_of(o, m)} | {n:,.0f} | {ratio_of(o, n)} |")
    for key, label in (("real_gdp", "実質 GDP の比の、組の中央値"), ("cpi", "物価指数の比の、組の中央値")):
        got = [ratios[arm][key] for arm in ("mid", "on")]
        cells = [f"{statistics.median(v):.3f}" if v else "-" for v in got]
        lines.append(f"| {label} | | | {cells[0]} | | {cells[1]} |")
    for key, label in (
        ("steel_price", "鋼鉄の値段 ÷ 初めの値段（市場・混合の島）"),
        ("scrap_ratio", "鉄くず ÷ 鋼鉄 の値段（市場・混合の島）"),
        ("scrap_ratio_planned", "鉄くず ÷ 鋼鉄 の値段（計画経済の島の公定価格）"),
    ):
        cells = [f"{statistics.median(mids[arm][key]):.3f}" if mids[arm][key] else "-" for arm in arms]
        lines.append(f"| {label}の中央値 | {cells[0]} | {cells[1]} | | {cells[2]} | |")
    return lines


def step_table(runs):
    """途中から入の腕の、入にした前後の動き（切 → 途中から入。組の合計）。直後の 12 ターンは 1 ターンずつ
    （ネオンの見直し #9741 の 1 と同じ見方）。"""
    spans = [("前の 12 ターン", -12, 0)]
    spans += [(f"{k} ターン目", k - 1, k) for k in range(1, 13)]
    spans += [("13〜24", 12, 24), ("25〜60", 24, 60), ("61〜120", 60, 120), ("121〜", 120, None)]
    pairs = sorted(set(runs["off"]) & set(runs["mid"]))
    lines = [
        "",
        f"### 入にした前後の動き（切 → 途中から入。{len(pairs)} 組の合計。線の外）",
        "",
        "実質 GDP と物価指数は 途中から入 ÷ 切 の、組の中央値（一番下〜一番上）。",
        "",
        "| 入にしてから | 実質 GDP | 物価指数 | 参入の全部 | 回収業者 | 電炉 | 製鉄所の参入 | 倒産と撤退 "
        "| 製鉄所の倒産と撤退 | 飢えで亡くなった人 | 鋼鉄の産出の比 | 鋼鉄の値段の比（中央値） "
        "| 鉄くず ÷ 鋼鉄（市場・混合） | 同（計画経済） |",
        "|" + "---|" * 14,
    ]
    for label, a, b in spans:
        sums = {"off": {}, "mid": {}}
        ratios = {"real_gdp": [], "cpi": [], "steel_price": []}
        scrap = {"scrap_ratio": [], "scrap_ratio_planned": []}
        for pair in pairs:
            means = {}
            for arm in ("off", "mid"):
                rec = runs[arm][pair]["rec"]
                k = rec["after"]["start"] - 1  # 入にした最初のターンの行
                part = rec["track"][max(0, k + a) : None if b is None else k + b]
                for i, name in enumerate(rec["track_names"]):
                    values = [row[i] for row in part if row[i] is not None]
                    if not values:
                        continue
                    sums[arm][name] = sums[arm].get(name, 0) + sum(values)
                    means[(arm, name)] = sum(values) / len(values)
            for name, got in ratios.items():
                if means.get(("off", name)) and ("mid", name) in means:
                    got.append(means[("mid", name)] / means[("off", name)])
            for name, got in scrap.items():
                if ("mid", name) in means:
                    got.append(means[("mid", name)])
        cells = [label]
        for name in ("real_gdp", "cpi"):
            v = ratios[name]
            cells.append(f"{statistics.median(v):.3f}（{min(v):.3f}〜{max(v):.3f}）" if v else "-")
        for name in ("entries", "yards", "furnaces", "mills", "failures", "mill_failures", "starved"):
            cells.append(f"{sums['off'].get(name, 0):,.0f} → {sums['mid'].get(name, 0):,.0f}")
        cells.append(ratio_of(sums["off"].get("steel", 0), sums["mid"].get("steel", 0)))
        for v in (ratios["steel_price"], scrap["scrap_ratio"], scrap["scrap_ratio_planned"]):
            cells.append(f"{statistics.median(v):.3f}" if v else "-")
        lines.append("| " + " | ".join(cells) + " |")
    return lines


def section(name, runs, wrong):
    """比べる物 1 つ（COMPARE の鍵 name）の表と、線の判定。runs の "on" は入の側（std_mid では mid の腕）。"""
    title, world, _ = COMPARE[name]
    mid = name == "std_mid"
    tot = {arm: {k: 0 for k in SUMS} | {k: {} for k in DICTS} | {"collapse": 0} for arm in runs}
    kinds = {arm: {} for arm in runs}
    cpi_ratios = []
    price_end = {"off": {}, "on": {}}
    ratio_end = []
    lines = [
        f"## {title}（full の組。切 → 入。どちらも MI-70 と台帳の 15 個は入、鉄くずと都市鉱山だけ切と入）",
        "",
        *(
            [
                "この節の「入」は、切で回した世界を途中から入にした腕（500 ターンの組は 301、300 ターンの組は "
                "151 ターン目から）。入にするまでの世界は切と同じ。",
                "",
            ]
            if mid
            else []
        ),
        (
            "| 組 | 崩れ | 鉄くずの回収の割合（入、市場・混合の島、121〜） | 電炉の施設×ターン（入、121〜） "
            "| アルミ版の自動化の施設×ターン（造船所・部品工場、全期間） | 銅くず: 入った・集めた（入、121〜） "
            "| 鋼鉄の産出（121〜） | 実質 GDP（最後の 50 ターン平均） | 人口（最後） | 物価指数（最後） |"
        ),
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    pairs = 0

    def made121(f, good):
        return total(f.get("made"), f"{good}|", "|t121_end")

    def alu_auto(f):
        return sum(
            total(f.get("facilities"), f"{kind}/aluminium_automated|")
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
            f"{total(sn.get('discarded'), 'copper_scrap|', '|t121_end'):,.0f}・"
            f"{total(sn.get('collected'), 'copper_scrap|', '|t121_end'):,.0f} | "
            f"{made121(so, 'steel'):,.0f} → {made121(sn, 'steel'):,.0f} | "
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
        (
            "回しの設定: どの回しも MI-70・FX-102・台帳の 15 個が入で、recycling.enabled が腕のとおり"
            + ("。" if not wrong else f"でない回しがある（{', '.join(wrong)}）。判定は保留")
        ),
        "",
        f"### {title}の参考（線の外）",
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
    for kind in ("scrap_yard", "electric_furnace"):
        for p in PERIODS:
            size = total(n["sizes"], f"{kind}/", f"|{p}")
            count = total(n["facilities"], f"{kind}/", f"|{p}")
            lines.append(
                f"| {KIND_LABELS[kind]}の大きさの平均（{PERIOD_LABELS[p]}。全力の 1 つ分が 1） | | "
                f"{(size / count if count else 0):.2f} | |"
            )
    autos = sorted({"|".join(k.split("|")[:2]) for side in (o, n) for k in side["auto_all"]})
    for rec in autos:
        a_, b_ = total(o["auto_all"], rec + "|"), total(n["auto_all"], rec + "|")
        made_by = rec.replace("|", "/")
        lines.append(f"| 電子機器で自動化した {made_by} の施設×ターン | {a_:,} | {b_:,} | {r(a_, b_)} |")
    for good in ("electronics", "copper", "copper_scrap", "iron_scrap"):
        for what, wlabel in (("demand", "買いたい量"), ("volume", "売買の量")):
            for p in PERIODS:
                a_, b_ = (total(side["market"], f"{what}|{good}|", f"|{p}") for side in (o, n))
                lines.append(
                    f"| 市場の {good} の{wlabel}（{PERIOD_LABELS[p]}） | {a_ / 1000:,.0f} | {b_ / 1000:,.0f} "
                    f"| {r(a_, b_)} |"
                )
    for rec in sorted({k.split("|")[0] for k in n["recipe_rate"]}):
        for p in PERIODS:
            count = total(n["facilities"], f"{rec}|", f"|{p}")
            rate = total(n["recipe_rate"], f"{rec}|", f"|{p}")
            lines.append(
                f"| {rec} の稼働（{PERIOD_LABELS[p]}） | | {(rate / count / 1000 if count else 0):.3f} | |"
            )
    for p in PERIODS:
        k = n["copper_ratio_n"].get(p, 0)
        mean = n["copper_ratio_sum"].get(p, 0) / k if k else 0
        lines.append(
            f"| 銅くずの精錬所のある島の 銅くず ÷ 銅 の値段の比の平均（{PERIOD_LABELS[p]}、{k:,} 島×ターン） "
            f"| | {mean:.3f} | |"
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
        f"#### {title}: 買いたい量のうち買えなかった割合（会議 #9482 の結論 #9614。線の外）",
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
    collapse_ok = n["collapse"] <= o["collapse"] + (15 if mid else 30)
    growth_ok = (
        o["real_gdp"] > 0
        and n["real_gdp"] >= 0.98 * o["real_gdp"]
        and o["population"] > 0
        and n["population"] >= 0.98 * o["population"]
    )
    cpi_ok = bool(cpi_ratios) and cpi_mid <= 1.05
    found = [
        {
            "id": f"{name}_recovery",
            "verdict": verdict(recovery_ok),
            "note": f"集めた {got:,.0f} ÷ 入った {put:,.0f} = {share:.3f}" + hold_note,
        },
        {
            "id": f"{name}_collapse",
            "verdict": verdict(collapse_ok),
            "note": f"切 {o['collapse']} → 入 {n['collapse']}（{n['collapse'] - o['collapse']:+d}）"
            + hold_note,
        },
        {
            "id": f"{name}_growth",
            "verdict": verdict(growth_ok),
            "note": f"実質 GDP {ratio('real_gdp'):.3f} 倍、人口 {ratio('population'):.3f} 倍" + hold_note,
        },
        {
            "id": f"{name}_cpi",
            "verdict": verdict(cpi_ok),
            "note": f"入÷切 の中央値 {cpi_mid:.3f}（{len(cpi_ratios)} 組）" + hold_note,
        },
    ]
    if mid:  # 回収の線の代わりに、使われたかの線（入にしてからのターンが組で違うので、割合は参考だけ）
        yards = total(n["facilities"], "scrap_yard/")
        furnaces = total(n["facilities"], "electric_furnace/")
        took = total(n["collected"], "iron_scrap|")
        found[0] = {
            "id": f"{name}_used",
            "verdict": verdict(yards > 0 and furnaces > 0 and took > 0),
            "note": f"回収業者 {yards:,}・電炉 {furnaces:,} 施設×ターン、集めた鉄くず {took:,.0f}" + hold_note,
        }
    if world == "elec":
        autos_off, autos_on = alu_auto(o), alu_auto(n)
        copper = total(n["discarded"], "copper_scrap|")
        found.append(
            {
                "id": "elec_overlap",
                "verdict": verdict(autos_off > 0 and autos_on > 0 and copper > 0),
                "note": f"アルミ版の自動化 切 {autos_off:,}・入 {autos_on:,} 施設×ターン、"
                f"都市鉱山に入った銅くず {copper:,.0f}" + hold_note,
            }
        )
    if wrong:
        lines.insert(0, f"（回しの設定が腕と合わない物があるので、判定は保留: {', '.join(wrong)}）\n")
    if pairs != PAIRS:
        lines.insert(
            0, f"（{title}は {pairs} / {PAIRS} 組しかそろっていないので、判定は保留）\n"
        )
    return lines, found


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest")
    ap.add_argument("--out")
    a = ap.parse_args()
    with open(a.manifest, encoding="utf-8") as fh:
        man = json.load(fh)
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(a.manifest))
    runs = {world: {"off": {}, "on": {}, "mid": {}} for world in ("std", "elec")}
    wrong = {world: {"off": [], "on": [], "mid": []} for world in ("std", "elec")}
    for name, info in sorted(man["runs"].items()):
        m = RUN.match(name)
        if not m:
            continue
        out = {}
        for p in info.get("artifacts", {}).values():
            if p.endswith(".e35e.json"):
                out["rec"] = load(base, p)
            elif p.endswith(".json"):
                out["summary"] = load(base, p)
        if "rec" not in out or "summary" not in out:
            continue
        rec = out["rec"]
        right = (
            rec.get("aluminium_versions") is True
            and rec.get("import_due_bid") is True
            and rec.get("recycling") == (m["arm"] != "off")
            and rec.get("flip") == (FLIP.get(rec.get("turns")) if m["arm"] == "mid" else None)
            and rec.get("flipped") == rec.get("flip")
            and rec.get("world") == m["world"]
            and rec.get("switches") == SWITCHES
        )
        if not right:
            wrong[m["world"]][m["arm"]].append(name)
        runs[m["world"]][m["arm"]][f"{m['scenario']}-s{m['seed']}"] = out
    lines, found = [], []
    for key, (_, world, arm) in COMPARE.items():
        bad = wrong[world]["off"] + wrong[world][arm]
        text, verdicts = section(key, {"off": runs[world]["off"], "on": runs[world][arm]}, bad)
        lines += [*text, ""]
        found += verdicts
    lines += [*late_table(runs["std"]), *step_table(runs["std"]), ""]
    head = ["## 線", "", "| 線 | 判定 | 数 |", "|---|---|---|"]
    head += [f"| {x['id']} | {x['verdict']} | {x['note']} |" for x in found]
    lines = [*head, "", PREV, "", *lines]
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump({"lines": found}, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
