"""lf1-weight-1222 の集計: 運賃を荷の重さ × 道のりで数える形（freight.weight、設計書 18 の段 1）の切・入・途中から
入を比べ、合格線（tally.json。回す前に決めた 9 本）を判定する。

- 切 → 入（full 16 組）: 目当て（財ごとの、払った運賃の割合と重さ × 道のりの割合の差）・崩れ・実質 GDP と人口・
  物価指数・食べられた割合 0.95 未満
- 切 → 途中から入（full 16 組。150 ターン目まで切）: 崩れ・実質 GDP と人口・物価指数・食べられた割合
- 参考: 財ごとの割合、率の上限で止まった荷、運賃 ÷ GDP、途中から入にした島を運賃の増え方で 3 つに分けた窓ごとの
  動き、体制と期間ごとの運送業・食べ物を作る施設・家計の食費と行列、実質 GDP、「買いたい量のうち買えなかった割合」
  （会議 #9482 の結論 #9614。重い財と軽い財にも分ける）、崩れとログの種類
"""

import argparse
import json
import os
import re
import statistics

RUN = re.compile(r"^lf1-(?P<arm>off|on|mid)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
PAIRS = {"on": 16, "mid": 16}
LABELS = {"on": "入", "mid": "途中から入"}
PERIODS = ("p1", "p2", "p3", "p4")
PERIOD_LABELS = {"p1": "1〜60", "p2": "61〜150", "p3": "151〜250", "p4": "251〜"}
AFTER = ("p3", "p4")  # 途中から入の腕で、切り替えの後
GROUP_LABELS = {"other": "市場経済・混合経済の島", "planned": "計画経済の島"}
WINDOWS = (
    ("pre", "前の 12 ターン"),
    ("w1", "1〜6"),
    ("w2", "7〜24"),
    ("w3", "25〜60"),
    ("w4", "61〜100"),
    ("w5", "101〜"),
)
SPLITS = ((0.0, 1.0, "減った島"), (1.0, 2.0, "1〜2 倍の島"), (2.0, 1e9, "2 倍以上の島"))
CATS = (
    ("food", "家計の食料"),
    ("hh_other", "家計の食料の外"),
    ("hh_heavy", "家計の重い財（穀物・魚・肉など）"),
    ("hh_light", "家計の軽い財（加工食品・衣料・消費財など）"),
    ("factory", "工場（原料・燃料・設備）"),
    ("in_heavy", "工場の重い原料（石炭・鉱石・木材・穀物など）"),
    ("in_light", "工場の軽い原料（鋼鉄・化学品・部品など）"),
)
BANDS = (("near", "拠点から 4 マス未満"), ("middle", "4〜8 マス"), ("far", "8 マス以上"), ("none", "陸で行けない"))
DICTS = (
    "gap",
    "gap_n",
    "share_paid",
    "share_load",
    "load",
    "load_cap",
    "cap_islands",
    "fee_gdp",
    "carrier",
    "makers",
    "home",
    "underfed",
    "real_output",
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
GOODS_SHOWN = 14
LOG_LIST = 20
TOP_ISLANDS = 15


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def ratio(a_, b_, fmt="{:.3f}"):
    return fmt.format(b_ / a_) if a_ else "-"


def collapse(d):
    return (d["summary"].get("collapse") or {}).get("counts", {})


def shares(d, periods=PERIODS):
    """財ごとの（払った運賃の割合, 重さ × 道のりの割合）。島×ターンごとの割合の平均。"""
    n = sum(d["gap_n"].get(p, 0) for p in periods)
    if not n:
        return {}
    goods = {k.split("|")[1] for k in d["share_load"]} | {k.split("|")[1] for k in d["share_paid"]}
    return {g: tuple(sum(d[k].get(f"{p}|{g}", 0) for p in periods) / n for k in ("share_paid", "share_load")) for g in goods}


def mismatch(d, periods=PERIODS):
    """目当ての数: 財ごとの 2 つの割合の差の絶対値の和（0〜2）。"""
    return sum(abs(a - b) for a, b in shares(d, periods).values())


def fed_count(d, periods=PERIODS):
    return sum(v for k, v in d.items() if k.split("|")[1] in periods)


def unmet(d, cat, grp, p):
    """参考の欄の和（unmet_reference.unmet_summary と同じ形）: n・割合の和・裾・注文と約定の額・zero。"""
    key = f"{cat}|{grp}|{p}"
    acc = {
        name: (d.get(f"unmet_{name}") or {}).get(key, 0) for name in ("n", "sum", "tail20", "tail50", "want_real", "got_real")
    }
    acc["zero"] = (d.get("unmet_islands") or {}).get(f"{grp}|{p}", 0) - acc["n"]
    return acc


def empty():
    return {k: 0 for k in SUMS} | {k: {} for k in DICTS} | {"collapse": 0, "kinds": {}}


def gather(t, run):
    probe, counts = run["probe"], collapse(run)
    t["collapse"] += sum(counts.values())
    for k, v in counts.items():
        t["kinds"][k] = t["kinds"].get(k, 0) + v
    for k in SUMS:
        t[k] += probe.get(k, 0)
    for k in DICTS:
        for kk, v in (probe.get(k) or {}).items():
            t[k][kk] = t[k].get(kk, 0) + v


def compare(data, arm):
    """切と arm がそろった組の、組ごとの表と合計。"""
    tot = {"off": empty(), arm: empty()}
    cpi, gaps, rows, keys = [], {"off": [], arm: []}, [], []
    periods = PERIODS if arm == "on" else AFTER
    for key in sorted(data):
        runs = data[key]
        if "off" not in runs or arm not in runs:
            continue
        keys.append(key)
        pair = [("off", runs["off"]), (arm, runs[arm])]
        f = [r["probe"] for _, r in pair]
        for a, r in pair:
            gather(tot[a], r)
            gaps[a].append(mismatch(r["probe"], periods))
        if f[0].get("cpi_mean"):
            cpi.append(f[1].get("cpi_mean", 0) / f[0]["cpi_mean"])

        def seq(values):
            return " → ".join(values)

        def rate(d, a, b, periods=periods):
            bottom = sum(d[b].get(p, 0) for p in periods)
            return sum(d[a].get(p, 0) for p in periods) / bottom if bottom else 0.0

        cells = [
            f"{key[0]}-s{key[1]}",
            seq(f"{mismatch(d, periods):.3f}" for d in f),
            seq(f"{rate(d, 'fee_gdp', 'gap_n'):.2%}" for d in f),
            seq(f"{rate(d, 'load_cap', 'load'):.1%}" for d in f),
            seq(format(fed_count(d["underfed"], periods), ",") for d in f),
            seq(str(sum(collapse(r).values())) for _, r in pair),
            seq(format(d["real_gdp"], ",.0f") for d in f),
            seq(format(d["population"], ",") for d in f),
            seq(format(d.get("cpi_mean", 0), ".1f") for d in f),
        ]
        rows.append("| " + " | ".join(cells) + " |")
    o, n = tot["off"], tot[arm]
    return {
        "arm": arm,
        "periods": periods,
        "pairs": len(rows),
        "keys": keys,
        "rows": rows,
        "tot": tot,
        "gap": {a: statistics.mean(v) if v else 0.0 for a, v in gaps.items()},
        "fed": {a: fed_count(tot[a]["underfed"], periods) for a in tot},
        "gdp": n["real_gdp"] / o["real_gdp"] if o["real_gdp"] else 0.0,
        "people": n["population"] / o["population"] if o["population"] else 0.0,
        "cpi": cpi,
        "cpi_mid": statistics.median(cpi) if cpi else 0.0,
    }


def pair_table(c):
    label = LABELS[c["arm"]]
    note = "" if c["arm"] == "on" else "。目当ての数・運賃 ÷ GDP・上限・食べられた割合は切り替えの後だけ"
    o, n = c["tot"]["off"], c["tot"][c["arm"]]
    return [
        f"## 切 → {label}（{c['pairs']} / {PAIRS[c['arm']]} 組）",
        "",
        "「目当ての数」は、財ごとの払った運賃の割合と、重さ × 道のりの割合（どちらも島×ターンの割合の平均）の差の絶対値を"
        f"全部の財で足した数（0 なら運んだとおりに払っている）{note}。",
        "",
        "| 組 | 目当ての数 | 運賃 ÷ GDP | 率の上限で止まった荷 | 食べられた割合 0.95 未満の島×ターン | 崩れ "
        "| 実質 GDP（最後の 50 ターン平均） | 人口（最後） | 物価指数（最後） |",
        "|---|---|---|---|---|---|---|---|---|",
        *c["rows"],
        "",
        f"合計: 目当ての数の平均 {c['gap']['off']:.3f} → {c['gap'][c['arm']]:.3f}、食べられた割合 0.95 未満 "
        f"{c['fed']['off']:,} → {c['fed'][c['arm']]:,}、崩れ {o['collapse']} → {n['collapse']}、実質 GDP {c['gdp']:.4f} 倍、"
        f"人口 {c['people']:.4f} 倍、物価指数の比の中央値 {c['cpi_mid']:.3f}、飢えで亡くなった人 {o['starved']:,} → "
        f"{n['starved']:,}",
        "",
    ]


def goods_table(c):
    arm, periods = c["arm"], c["periods"]
    got = {a: shares(c["tot"][a], periods) for a in ("off", arm)}
    order = sorted(got["off"], key=lambda g: -got["off"][g][1])[:GOODS_SHOWN]
    order += [g for g in ("consumer_goods", "clothing", "electronics", "automobile") if g in got["off"] and g not in order]
    lines = [
        f"### 財ごとの割合（切 → {LABELS[arm]}、荷の多い順）",
        "",
        "| 財 | 払った運賃の割合 | 重さ × 道のりの割合 |",
        "|---|---|---|",
    ]
    for g in order:
        off, new = got["off"][g], got[arm].get(g, (0.0, 0.0))
        lines.append(f"| {g} | {off[0]:.1%} → {new[0]:.1%} | {off[1]:.1%} → {new[1]:.1%} |")
    return [*lines, ""]


def island_rows(data):
    """途中から入の腕と切の、島ごとの窓の数。r は切り替えの直後（w1）の運賃の比。"""
    out = []
    for key in sorted(data):
        runs = data[key]
        if "off" not in runs or "mid" not in runs:
            continue
        off, mid = runs["off"]["probe"]["islands"], runs["mid"]["probe"]["islands"]
        for i in sorted(set(off) & set(mid), key=int):
            a, b = off[i].get("w1"), mid[i].get("w1")
            if a and b and a["fee"] > 0:
                out.append((b["fee"] / a["fee"], key, i, off[i], mid[i]))
    return out


def window_tables(data):
    rows = island_rows(data)
    lines = [
        "### 途中から入にした島の動き（切 → 途中から入、同じ窓どうし）",
        "",
        "島を、切り替えの直後の 6 ターンの運賃が切の何倍になったかで分けた。窓は切り替えからのターン数。値段は島の初めの"
        "値段に対する食べ物 4 つの倍率の平均、赤字は食べ物を作る施設（農場・牧場・漁港）のうち損益が赤字の割合。",
    ]
    if not rows:
        return [*lines, "", "（組がない）", ""]
    for low, high, label in SPLITS:
        group = [r for r in rows if low <= r[0] < high]
        lines += ["", f"**{label}: {len(group)} 島**", ""]
        if not group:
            continue
        lines += [
            "| 窓 | 運賃 ÷ GDP | 割り増し | 食べ物の値段 | 穀物の値段 | 0.95 未満の割合 | 食べ物を作る施設 | その赤字の割合 "
            "| 飢えで亡くなった人 | 実質 GDP | 実質の産出 | 人口 |",
            "|---|---|---|---|---|---|---|---|---|---|---|---|",
        ]
        for w, wlabel in WINDOWS:
            both = [(a[w], b[w]) for _, _, _, a, b in group if w in a and w in b]
            if not both:
                continue

            def mean(k, side, per="turns", both=both):
                """島ごとの割合（k ÷ per）の平均。"""
                vals = [x[side][k] / x[side][per] for x in both if x[side].get(per)]
                return statistics.mean(vals) if vals else 0.0

            def total(k, side, both=both):
                return sum(x[side][k] for x in both)

            def change(k, both=both):
                """島ごとの比の中央値。"""
                vals = [x[1][k] / x[0][k] for x in both if x[0][k]]
                return f"{statistics.median(vals):.3f}" if vals else "-"

            cells = [
                wlabel,
                f"{mean('fee', 0, 'gdp'):.2%} → {mean('fee', 1, 'gdp'):.2%}",
                f"{mean('surcharge', 0):.3f} → {mean('surcharge', 1):.3f}",
                f"{mean('food_price', 0):.2f} → {mean('food_price', 1):.2f}",
                f"{mean('grain_price', 0):.2f} → {mean('grain_price', 1):.2f}",
                f"{mean('underfed', 0):.1%} → {mean('underfed', 1):.1%}",
                f"{mean('makers', 0):.1f} → {mean('makers', 1):.1f}",
                f"{mean('losers', 0, 'makers'):.1%} → {mean('losers', 1, 'makers'):.1%}",
                f"{total('starved', 0):,} → {total('starved', 1):,}",
                change("real"),
                change("output"),
                change("people"),
            ]
            lines.append("| " + " | ".join(cells) + " |")
    lines += [
        "",
        f"運賃の増え方の大きい島（上から {TOP_ISLANDS}）。運賃 ÷ GDP・赤字・0.95 未満は切り替えの後の全部の窓の和から。",
        "",
        "| 島 | 直後の運賃の比 | 運賃 ÷ GDP | 食べ物を作る施設の赤字の割合 | 0.95 未満のターン | 実質 GDP の和の比 |",
        "|---|---|---|---|---|---|",
    ]
    after = [w for w, _ in WINDOWS if w != "pre"]
    for r, key, i, a, b in sorted(rows, key=lambda x: -x[0])[:TOP_ISLANDS]:

        def whole(d, k, after=after):
            return sum(d[w][k] for w in after if w in d)

        cells = [
            f"{key[0]}-s{key[1]} 島 {i}",
            f"{r:.2f}",
            " → ".join(f"{whole(d, 'fee') / max(1, whole(d, 'gdp')):.2%}" for d in (a, b)),
            " → ".join(f"{whole(d, 'losers') / max(1, whole(d, 'makers')):.1%}" for d in (a, b)),
            " → ".join(str(whole(d, "underfed")) for d in (a, b)),
            ratio(whole(a, "real"), whole(b, "real")),
        ]
        lines.append("| " + " | ".join(cells) + " |")
    return [*lines, ""]


def world_tables(c):
    arm = c["arm"]
    o, n = c["tot"]["off"], c["tot"][arm]
    lines = [f"### 世界（切 → {LABELS[arm]}）", "", f"| | 切 | {LABELS[arm]} | 比 |", "|---|---|---|---|"]

    def row(label, a, b, fmt="{:,.0f}"):
        lines.append(f"| {label} | {fmt.format(a)} | {fmt.format(b)} | {ratio(a, b)} |")

    for grp, label in GROUP_LABELS.items():
        for p in PERIODS:
            for k, klabel in (
                ("underfed", "食べられた割合 0.95 未満の島×ターン"),
                ("real_output", "実質の産出"),
                ("real_gdp_by", "実質 GDP の和"),
            ):
                key = f"{grp}|{p}"
                row(f"{label}の{klabel}（{PERIOD_LABELS[p]}）", o[k].get(key, 0), n[k].get(key, 0))
    row("飢えで亡くなった人", o["starved"], n["starved"])
    lines += [
        "",
        f"### 参考の欄「買いたい量のうち買えなかった割合」（会議 #9482 の結論 #9614。切 → {LABELS[arm]}）",
        "",
        "島×ターンごとに、買いたい量（初めの値段で数えた額）のうち買えなかった割合。平均は割合の平均、裾は 20% 以上・50% "
        "以上の島×ターン、買えた額の割合は和の比、0 は買いたい量のなかった島×ターン。",
        "",
        "| 分け・期間 | 平均 | 20% 以上 | 50% 以上 | 買えた額の割合 | 0 |",
        "|---|---|---|---|---|---|",
    ]
    for grp, label in GROUP_LABELS.items():
        for cat, clabel in CATS:
            for p in PERIODS:
                u = [unmet(t, cat, grp, p) for t in (o, n)]
                cells = [
                    " → ".join(f"{v['sum'] / v['n']:.4f}" if v["n"] else "-" for v in u),
                    " → ".join(f"{v['tail20']:,}" for v in u),
                    " → ".join(f"{v['tail50']:,}" for v in u),
                    " → ".join(f"{v['got_real'] / v['want_real']:.4f}" if v["want_real"] else "-" for v in u),
                    " → ".join(f"{v['zero']:,}" for v in u),
                ]
                lines.append(f"| {label}・{clabel}（{PERIOD_LABELS[p]}） | " + " | ".join(cells) + " |")
    lines += [
        "",
        f"### ログの種類（差の大きい順に {LOG_LIST} 行）",
        "",
        f"| 種類 | 切 | {LABELS[arm]} | 比 |",
        "|---|---|---|---|",
    ]
    logs = set(o["log_kinds"]) | set(n["log_kinds"])
    for k in sorted(logs, key=lambda k: (-abs(n["log_kinds"].get(k, 0) - o["log_kinds"].get(k, 0)), k))[:LOG_LIST]:
        row(k, o["log_kinds"].get(k, 0), n["log_kinds"].get(k, 0))
    kinds = sorted(set(o["kinds"]) | set(n["kinds"]))
    lines += [
        "",
        f"### 崩れの種類（切 → {LABELS[arm]}）",
        "",
        "、".join(f"{k} {o['kinds'].get(k, 0)} → {n['kinds'].get(k, 0)}" for k in kinds) or "なし",
        "",
    ]
    return lines


def summary_tables(c):
    """運送業・食べ物を作る施設・家計の食費と行列（体制と期間ごと。ネオンの見直し #9751 の参考の 3 つ）。"""
    arm = c["arm"]
    pair = [c["tot"]["off"], c["tot"][arm]]

    def seq(name, a, b, key, fmt="{:.1%}"):
        """名前 a の和 ÷ 名前 b の和の、切 → 入。"""
        cells = []
        for t in pair:
            bottom = t[name].get(f"{b}|{key}", 0)
            cells.append(fmt.format(t[name].get(f"{a}|{key}", 0) / bottom) if bottom else "-")
        return " → ".join(cells)

    lines = [
        f"### 運送業（切 → {LABELS[arm]}）",
        "",
        "| 体制・期間 | 割り増しが出た島×ターン | 割り増しの平均（倍） | 運転手の足りた割合 | 赤字の島×ターン |",
        "|---|---|---|---|---|",
    ]
    keys = [(f"{grp}|{p}", f"{label}（{PERIOD_LABELS[p]}）") for grp, label in GROUP_LABELS.items() for p in PERIODS]
    for key, label in keys:
        cells = [
            label,
            seq("carrier", "surcharged", "n", key),
            seq("carrier", "surcharge", "n", key, "{:.3f}"),
            seq("carrier", "staffed", "wanted_n", key),
            seq("carrier", "loss", "n", key),
        ]
        lines.append("| " + " | ".join(cells) + " |")
    lines += [
        "",
        f"### 食べ物を作る施設（農場・牧場・漁港。切 → {LABELS[arm]}）",
        "",
        "拠点からの道のりで分けた、施設の数（施設×ターン ÷ 島×ターン）と、なくなった施設の数（100 施設×ターンあたり）。",
        "",
        "| 体制・期間 | " + " | ".join(f"{label}: 数・なくなった" for _, label in BANDS) + " |",
        "|---|" + "---|" * len(BANDS),
    ]
    for key, label in keys:
        cells = [label]
        for band, _ in BANDS:
            each, gone = [], []
            for t in pair:
                n, days = t["makers"].get(f"{band}|n|{key}", 0), t["home"].get(f"n|{key}", 0)
                each.append(f"{n / days:.2f}" if days else "-")
                gone.append(f"{100 * t['makers'].get(f'{band}|gone|{key}', 0) / n:.2f}" if n else "-")
            cells.append(" → ".join(each) + "・" + " → ".join(gone))
        lines.append("| " + " | ".join(cells) + " |")
    lines += [
        "",
        f"### 家計の食費と行列（切 → {LABELS[arm]}）",
        "",
        "食費の割合は、家計が市場で払った額（運賃・税込み。サービスと家賃は入らない）のうち食料（6 ターンごと）。行列は"
        "計画経済の島で、買いたかった額のうち買えなかった割合。",
        "",
        "| 体制・期間 | 食費の割合 | 食べられた割合 | 行列 | 強制貯蓄 ÷ GDP |",
        "|---|---|---|---|---|",
    ]
    for key, label in keys:
        cells = [
            label,
            seq("home", "food_share", "food_n", key),
            seq("home", "fed", "n", key, "{:.4f}"),
            seq("home", "queue", "n", key),
            seq("home", "forced", "n", key, "{:.2%}"),
        ]
        lines.append("| " + " | ".join(cells) + " |")
    return [*lines, ""]


def verdicts(c, prefix=""):
    arm = c["arm"]
    o, n = c["tot"]["off"], c["tot"][arm]
    whole = c["pairs"] == PAIRS[arm]

    def line(name, ok, note):
        return {"id": prefix + name, "verdict": "hold" if not whole else ("pass" if ok else "fail"), "note": note}

    fed = c["fed"]
    limit = max(1.1 * fed["off"], fed["off"] + 30)
    out = []
    if arm == "on":
        a, b = c["gap"]["off"], c["gap"]["on"]
        out.append(line("who_pays", a > 0 and b <= a / 3, f"切 {a:.3f} → 入 {b:.3f}（{ratio(a, b)} 倍）"))
    out += [
        line(
            "collapse",
            n["collapse"] <= o["collapse"] + 30,
            f"切 {o['collapse']} → {n['collapse']}（{n['collapse'] - o['collapse']:+d}）",
        ),
        line(
            "growth",
            c["gdp"] >= 0.98 and c["people"] >= 0.98,
            f"実質 GDP {c['gdp']:.4f} 倍、人口 {c['people']:.4f} 倍",
        ),
        line("cpi", bool(c["cpi"]) and c["cpi_mid"] <= 1.05, f"比の中央値 {c['cpi_mid']:.3f}（{len(c['cpi'])} 組）"),
        line(
            "underfed",
            fed[arm] <= limit,
            f"切 {fed['off']:,} → {fed[arm]:,}（内に収める上限 {limit:,.0f}）",
        ),
    ]
    return out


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
            if p.endswith(".lf1.json"):
                out["probe"] = load(base, p)
            elif p.endswith(".json"):
                out["summary"] = load(base, p)
        if "probe" in out and "summary" in out:
            data.setdefault((m["scenario"], int(m["seed"])), {})[m["arm"]] = out
    on, mid = compare(data, "on"), compare(data, "mid")
    lines = [
        *pair_table(on),
        *pair_table(mid),
        "## 参考（線の外）",
        "",
        *goods_table(on),
        *goods_table(mid),
        *window_tables(data),
        *summary_tables(on),
        *summary_tables(mid),
        *world_tables(on),
        *world_tables(mid),
    ]
    result = {"lines": verdicts(on) + verdicts(mid, "mid_")}
    short = [f"{LABELS[c['arm']]} {c['pairs']} / {PAIRS[c['arm']]}" for c in (on, mid) if c["pairs"] != PAIRS[c["arm"]]]
    if short:
        lines.insert(0, f"（{'、'.join(short)} 組しかそろっていないので、その線の判定は保留）\n")
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
