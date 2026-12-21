"""switches-on2-1221 の集計: このスレッドの既定が切の切り替え 13 個を全部入にした世界（入）と全部切の世界（切）の
full 16 組を並べ、合格線（tally.json。回す前に決めた 4 本）を判定する。どちらの腕も FX-102（`fx.import_due_bid`）を
入にした土台（ネオンの見直し #9665 の 2 節。台本の BASE）。

- 崩れ: simulate の出力の collapse.counts の和（種類ごとの内訳も並べる）。実質 GDP・人口・物価指数・飢えで亡く
  なった人: 台本の .so.json（fx105-reexport-unsold2-1221・w238-keep-food3-1221 と同じ数え方）。
- 見張り（線の外。#9665 の「計画経済の島の届いた輸入 0.958 倍は線 0.95 に近い」）: 輸入の額 ÷ 物価指数の和の
  入 ÷ 切 を、計画経済の島とそうでない島、前半と後半で出す。計画経済の島の後半が 0.95 を割ったら「注意」と書く
  （そのときは貿易の切り替え FX-101・FX-103・FX-105 を入にする前に、組と島で分けて見る）。
- 参考: ログの種類ごとの数の切 → 入（入で大きく動いた物。切り替えが動いたかを見る）、参考の欄「買いたい量のうち
  買えなかった割合」（会議 #9482 の結論 #9614）、PO-73 のネオンの見直し #9583 の 2（綿の作り方の繊維工場が持つ
  化学品と、そのとき手元から減った量・そのときの島の化学品の値段の初めの値段に対する比）。
- W-279 の記録の回し（so-w279-rec-*。household.food_share_pass だけ入）: 同じ組の切（--records つき）と並べて
  崩れ・実質 GDP・物価指数を出す（わけは記録 .rec.json.gz を Claude が読む）。"""

import argparse
import json
import os
import re
import statistics

RUN = re.compile(r"^so2-(?P<arm>off|on|w279)-(?:full|rec)-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
PAIRS = 16
CATS = (
    ("household", "家計の全部"),
    ("food", "　うち食料"),
    ("hh_other", "　うち食料の外"),
    ("factory", "工場の全部"),
    ("inputs", "　うち原料・燃料"),
    ("equipment", "　うち設備（建てる・直す）"),
    ("public", "学校と大学"),
)
GROUP_LABELS = {"other": "計画経済でない島", "planned": "計画経済の島"}
PERIODS = (("t1_60", "1〜60"), ("t61_120", "61〜120"), ("t121_end", "121〜"))
KINDS_LIST = 30  # ログの種類の表の行の上限


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def values(summary, so):
    counts = (summary.get("collapse") or {}).get("counts") or {}
    return {
        "collapse": sum(counts.values()),
        "kinds": counts,
        "real_gdp": so["real_gdp"],
        "population": so["population"],
        "cpi": so["cpi_mean"],
        "starved": so.get("starved", 0),
    }


def unmet(d, cat, grp=None, p=None):
    """参考の欄の和（unmet_reference.unmet_summary と同じ形）: n・割合の和・裾・注文と約定の額・zero。"""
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


def merge(into, d):
    for k, v in d.items():
        if isinstance(v, dict):
            into.setdefault(k, {})
            for k2, v2 in v.items():
                into[k][k2] = into[k].get(k2, 0) + v2


def pct(acc, key="sum"):
    return f"{acc[key] / acc['n'] * 100:.2f}%" if acc["n"] else "-"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest")
    ap.add_argument("--out")
    a = ap.parse_args()
    with open(a.manifest, encoding="utf-8") as fh:
        man = json.load(fh)
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(a.manifest))
    runs = {}
    for name, info in sorted(man["runs"].items()):
        m = RUN.match(name)
        if not m:
            continue
        got = {}
        for p in info.get("artifacts", {}).values():
            if p.endswith(".so.json"):
                got["so"] = load(base, p)
            elif p.endswith(".json"):
                got["summary"] = load(base, p)
            elif p.endswith(".rec.json.gz"):
                got["rec"] = p
        if "so" in got and "summary" in got:
            runs.setdefault(f"{m['scenario']}-s{m['seed']}", {})[m["arm"]] = got

    keys = ("collapse", "real_gdp", "population", "starved")
    tot = {arm: dict.fromkeys(keys, 0) for arm in ("off", "on")}
    kinds = {"off": {}, "on": {}}
    logs = {"off": {}, "on": {}}
    ref = {"off": {}, "on": {}}
    chem = {"off": {}, "on": {}}
    imp = {"off": {}, "on": {}}
    cpi_ratios = []
    pairs = 0
    rows = [
        "## full の組（切 → 入）",
        "",
        "| 組 | 崩れ | 実質 GDP（最後の 50 ターン平均） | 人口（最後） | 物価指数（最後） | 飢えで亡くなった人 |",
        "|---|---|---|---|---|---|",
    ]
    w279_rows = []
    for pair in sorted(runs):
        arms = runs[pair]
        if "off" in arms and "w279" in arms:
            o = values(arms["off"]["summary"], arms["off"]["so"])
            w = values(arms["w279"]["summary"], arms["w279"]["so"])
            scen, seed = pair.rsplit("-s", 1)
            w279_rows.append(
                f"| {scen} 種 {seed} | {o['collapse']} → {w['collapse']} | {w['real_gdp'] / o['real_gdp']:.3f} "
                f"| {w['cpi'] / o['cpi']:.3f} | {'あり' if 'rec' in arms['off'] and 'rec' in arms['w279'] else 'なし'} |"
            )
        if "off" not in arms or "on" not in arms:
            continue
        pairs += 1
        v = {arm: values(arms[arm]["summary"], arms[arm]["so"]) for arm in ("off", "on")}
        for arm in ("off", "on"):
            for k in keys:
                tot[arm][k] += v[arm][k]
            merge(kinds[arm], {"k": v[arm]["kinds"]})
            merge(logs[arm], {"k": arms[arm]["so"].get("log_kinds") or {}})
            merge(ref[arm], {k: v2 for k, v2 in arms[arm]["so"].items() if k.startswith("unmet_")})
            merge(chem[arm], {k: v2 for k, v2 in arms[arm]["so"].items() if k.startswith("chem_")})
            merge(imp[arm], {k: v2 for k, v2 in arms[arm]["so"].items() if k.startswith("imp_")})
        if v["off"]["cpi"]:
            cpi_ratios.append(v["on"]["cpi"] / v["off"]["cpi"])
        scen, seed = pair.rsplit("-s", 1)
        o, n = v["off"], v["on"]
        rows.append(
            f"| {scen} 種 {seed} | {o['collapse']} → {n['collapse']} | {o['real_gdp']:.4g} → {n['real_gdp']:.4g} "
            f"| {o['population']:,} → {n['population']:,} | {o['cpi']:.1f} → {n['cpi']:.1f} "
            f"| {o['starved']:,} → {n['starved']:,} |"
        )
    whole = pairs == PAIRS
    off, on = tot["off"], tot["on"]

    def ratio(k):
        return on[k] / off[k] if off[k] else (1.0 if on[k] == 0 else float("inf"))

    collapse_ok = on["collapse"] <= off["collapse"] + 30
    growth_ok = ratio("real_gdp") >= 0.98 and ratio("population") >= 0.98
    cpi_med = statistics.median(cpi_ratios) if cpi_ratios else float("nan")
    cpi_ok = bool(cpi_ratios) and cpi_med <= 1.05
    starved_ok = on["starved"] <= off["starved"]
    lines = [
        "# switches-on2-1221",
        "",
        f"組 {pairs} / {PAIRS}。どちらの腕も FX-102（fx.import_due_bid）は入。",
        "",
        "## 合計（full 16 組）",
        "",
        "| | 切 | 入 | 入 ÷ 切 |",
        "|---|---|---|---|",
    ]
    for key, label in (
        ("collapse", "崩れ（線 1）"),
        ("real_gdp", "実質 GDP（最後の 50 ターン平均。線 2）"),
        ("population", "人口（最後。線 2）"),
        ("starved", "飢えで亡くなった人（線 4）"),
    ):
        shown = "－" if not off[key] and on[key] else f"{ratio(key):.3f}"
        lines.append(f"| {label} | {off[key]:,.0f} | {on[key]:,.0f} | {shown} |")
    lines.append(f"| 物価指数（最後）の入 ÷ 切 の中央値（線 3） | | | {cpi_med:.3f} |")
    lines += ["", *rows, ""]
    k0, k1 = kinds["off"].get("k", {}), kinds["on"].get("k", {})
    lines += ["## 崩れの種類（参考、full 16 組の合計。切 → 入）", "", "| 種類 | 切 | 入 |", "|---|---|---|"]
    for k in sorted(set(k0) | set(k1)):
        if k0.get(k, 0) or k1.get(k, 0):
            lines.append(f"| {k} | {k0.get(k, 0):,} | {k1.get(k, 0):,} |")
    g0, g1 = logs["off"].get("k", {}), logs["on"].get("k", {})
    imp_rows = []
    imp_watch = {}
    for grp, label in GROUP_LABELS.items():
        for seg, slabel in (("early", "前半"), ("late", "後半")):
            key = f"{grp}|{seg}"
            x = (imp["off"].get("imp_real") or {}).get(key, 0.0)
            y = (imp["on"].get("imp_real") or {}).get(key, 0.0)
            r = y / x if x else float("nan")
            imp_watch[key] = r
            mark = "（注意: 0.95 を割った）" if grp == "planned" and seg == "late" and x and r < 0.95 else ""
            imp_rows.append(f"| {label} | {slabel} | {x:,.4g} | {y:,.4g} | {r:.3f}{mark} |")
    moved = sorted(set(g0) | set(g1), key=lambda k: (-abs(g1.get(k, 0) - g0.get(k, 0)), k))[:KINDS_LIST]
    lines += [
        "",
        f"## ログの種類（参考、full 16 組の合計。入で数の動きが大きい順に {KINDS_LIST} 行まで）",
        "",
        "| 種類 | 切 | 入 |",
        "|---|---|---|",
        *[f"| {k} | {g0.get(k, 0):,} | {g1.get(k, 0):,} |" for k in moved],
        "",
        "## 見張り: 輸入（線の外。ネオンの見直し #9665。full 16 組の合計）",
        "",
        ("島の輸入の額（trade.imports）を島の物価指数で割った値の和。前半と後半は各組の --turns の半分で分ける。"
         "W-352 の測りの「届いた輸入」（決まった値段で重みづけた量）とは数え方が違う。"),
        "",
        "| 分け | 期間 | 切 | 入 | 入 ÷ 切 |",
        "|---|---|---|---|---|",
        *imp_rows,
        "",
        "## PO-73 の 2（参考。ネオンの見直し #9583。full 16 組の合計）",
        "",
        ("繊維工場（textile_mill）が化学品を使わない作り方（綿）のとき: 化学品を持っていた施設×ターンと手元の化学品の"
         "和、前のターンより手元が減った量（売ったか、ほかへ出た量）と、その量で重みを付けた島の化学品の値段の初めの"
         "値段に対する比、化学繊維から綿へ替えた回とそのときの手元。"),
        "",
        "| 分け | 期間 | 持っていた施設×ターン | 手元の和 | 減った量 | 減ったときの値段の比 | 替えた回 | 替えたときの手元 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for grp, label in GROUP_LABELS.items():
        for p, plabel in PERIODS:
            key = f"{grp}|{p}"

            def c(arm, k, key=key):
                return (chem[arm].get(k) or {}).get(key, 0)

            outq = (c("off", "chem_idle_out"), c("on", "chem_idle_out"))
            price = [
                f"{c(arm, 'chem_idle_out_price') / q:.2f}" if q else "-" for arm, q in zip(("off", "on"), outq, strict=True)
            ]
            lines.append(
                f"| {label} | {plabel} | {c('off', 'chem_idle_cells'):,} → {c('on', 'chem_idle_cells'):,} "
                f"| {c('off', 'chem_idle_qty'):,.0f} → {c('on', 'chem_idle_qty'):,.0f} "
                f"| {outq[0]:,.0f} → {outq[1]:,.0f} | {price[0]} → {price[1]} "
                f"| {c('off', 'chem_switch'):,} → {c('on', 'chem_switch'):,} "
                f"| {c('off', 'chem_switch_qty'):,.0f} → {c('on', 'chem_switch_qty'):,.0f} |"
            )
    lines += [
        "",
        "## W-279 の記録の回し（参考。household.food_share_pass だけ入。切は同じ組の切）",
        "",
        "| 組 | 崩れ（切 → W-279 だけ入） | 実質 GDP の比 | 物価指数（最後）の比 | 記録 |",
        "|---|---|---|---|---|",
        *(w279_rows or ["| （なし） | | | | |"]),
        "",
        "## 参考の欄（線の外。会議 #9482 の結論 #9614）",
        "",
        ("買いたい量のうち買えなかった割合（島×ターンごとに Σ(注文した量 − 約定した量) × 初めの値段 ÷ Σ注文した量 × "
         "初めの値段）の平均と、20% 以上・50% 以上の島×ターンの割合（裾。境目は仮）、買えた量の入÷切、買いたい量が"
         " 0 で平均に入れなかった島×ターン（zero）。数え方は部品 unmet_reference.py と同じ。"),
        "",
    ]
    head = "| 平均（切 → 入） | 20% 以上（切 → 入） | 50% 以上（切 → 入） | 買えた量 入÷切 | zero（切 → 入） |"
    for grp, label in GROUP_LABELS.items():
        lines += [f"### {label}", "", "| 分け " + head, "|---|---|---|---|---|---|"]
        for cat, clabel in CATS:
            x, y = unmet(ref["off"], cat, grp), unmet(ref["on"], cat, grp)
            if not (x["n"] or y["n"]):
                continue
            got = f"{y['got'] / x['got']:.3f}" if x["got"] else "-"
            lines.append(
                f"| {clabel} | {pct(x)} → {pct(y)} | {pct(x, 'tail20')} → {pct(y, 'tail20')} "
                f"| {pct(x, 'tail50')} → {pct(y, 'tail50')} | {got} | {x['zero']:,} → {y['zero']:,} |"
            )
        lines.append("")

    def verdict(ok):
        return "hold" if not whole else ("pass" if ok else "fail")

    result = {
        "lines": [
            {"id": "collapse", "verdict": verdict(collapse_ok),
             "note": f"{off['collapse']} → {on['collapse']}（{on['collapse'] - off['collapse']:+d}）"},
            {"id": "growth", "verdict": verdict(growth_ok),
             "note": f"実質 GDP {ratio('real_gdp'):.3f} 倍・人口 {ratio('population'):.3f} 倍"},
            {"id": "cpi", "verdict": verdict(cpi_ok), "note": f"中央値 {cpi_med:.3f}"},
            {"id": "starved", "verdict": verdict(starved_ok), "note": f"{off['starved']:,} → {on['starved']:,}"},
        ],
        "imports_watch": {k: (round(v, 4) if v == v else None) for k, v in imp_watch.items()},
    }
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
