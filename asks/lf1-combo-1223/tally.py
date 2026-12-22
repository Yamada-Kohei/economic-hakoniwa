"""lf1-combo-1223 の集計: 運賃を荷の重さ × 道のりで数える形（freight.weight、設計書 18 の段 1）を、鉄くず・輸送船の
値段の上げ止め・荷の仕入れ値での数え方などがみな入の土台で、切と入で比べ、合格線（tally.json。回す前に決めた 5 本）を
判定する。線は、前の測り lf1-weight-1222 の「切 → 入」の 5 本と同じ。

- 切 → 入（full 16 組）: 目当て（財ごとの、払った運賃の割合と重さ × 道のりの割合の差）・崩れ・実質 GDP と人口・
  物価指数・食べられた割合 0.95 未満
- 参考: 鉄くずの回収の割合・GDP の跳ね・財ごとの割合・率の上限で止まった荷・運賃 ÷ GDP・体制と期間ごとの運送業・
  食べ物を作る施設・家計の食費と行列、実質 GDP、「買いたい量のうち買えなかった割合」（会議 #9482 の結論 #9614。
  重い財と軽い財にも分ける）、崩れとログの種類
"""

import argparse
import json
import os
import re
import statistics

RUN = re.compile(r"^lf1c-(?P<arm>off|on)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
PAIRS = {"on": 16}
LABELS = {"on": "入"}
# 前の測り lf1-weight-1222（鉄くず・輸送船などが切の土台、同じ 16 組）の「切 → 入」
BEFORE = "目当て 1.140 → 0.225、崩れ 326 → 344、実質 GDP 1.010 倍、人口 1.004 倍、物価の中央値 0.983、0.95 未満 1,087 → 1,104"
PERIODS = ("p1", "p2", "p3", "p4")
PERIOD_LABELS = {"p1": "1〜60", "p2": "61〜150", "p3": "151〜250", "p4": "251〜"}
GROUP_LABELS = {"other": "市場経済・混合経済の島", "planned": "計画経済の島"}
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
    "scrap",
    "jump",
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
    periods = PERIODS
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


def scrap_table(c):
    """鉄くずの集まり方と、GDP の跳ね（線の外）。"""
    o, n = c["tot"]["off"], c["tot"][c["arm"]]
    lines = [
        "### 鉄くずと GDP の跳ね（切 → 入）",
        "",
        "| 島 | 都市鉱山に入った鉄くず | 集めた鉄くず | 回収の割合 | 鋼鉄の産出 | GDP が跳ねた島×ターン |",
        "|---|---|---|---|---|---|",
    ]
    for grp, label in GROUP_LABELS.items():
        put, got, steel = ([d["scrap"].get(f"{k}|{grp}", 0) for d in (o, n)] for k in ("in", "got", "steel"))
        jumps = [sum(v for k, v in d["jump"].items() if k.startswith(f"{grp}|")) for d in (o, n)]
        cells = [
            " → ".join(f"{v:,.0f}" for v in put),
            " → ".join(f"{v:,.0f}" for v in got),
            " → ".join(f"{g / p:.3f}" if p else "-" for g, p in zip(got, put, strict=True)),
            " → ".join(f"{v:,.0f}" for v in steel),
            " → ".join(f"{v:,.0f}" for v in jumps),
        ]
        lines.append(f"| {label} | " + " | ".join(cells) + " |")
    return [
        *lines,
        "",
        "鉄くずと鋼鉄は 121 ターン目から（鉄くずの測り e35-recovery2-1223 の線は、市場経済・混合経済の島の回収の割合が "
        "0.5 以上で、結果は 0.576）。GDP の跳ねは、その月の GDP が前の 6 か月の中央値の 1.5 倍を越えた月。",
        "",
    ]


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
            if p.endswith(".lf1c.json"):
                out["probe"] = load(base, p)
            elif p.endswith(".json"):
                out["summary"] = load(base, p)
        if "probe" in out and "summary" in out:
            data.setdefault((m["scenario"], int(m["seed"])), {})[m["arm"]] = out
    on = compare(data, "on")
    switches = sorted({json.dumps(r["probe"].get("switches"), sort_keys=True) for runs in data.values() for r in runs.values()})
    lines = [
        *pair_table(on),
        f"前の測り（鉄くず・輸送船などが切の土台）の同じ欄: {BEFORE}",
        "",
        "## 参考（線の外）",
        "",
        *scrap_table(on),
        *goods_table(on),
        *summary_tables(on),
        *world_tables(on),
        f"土台の切り替え（どの回しも同じなら 1 行）: {'／'.join(switches)}",
    ]
    result = {"lines": verdicts(on)}
    if on["pairs"] != PAIRS["on"]:
        lines.insert(0, f"（{on['pairs']} / {PAIRS['on']} 組しかそろっていないので、判定は保留）\n")
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
