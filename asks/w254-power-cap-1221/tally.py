"""w254-power-cap-1221 の集計: 標準の計画の電気料金の上限の見直し（autoplan.power_cap_review、GT-51）の切と
入の full 16 組を並べ、合格線（tally.json。回す前に決めた 4 本）を判定する。

- 線 1: 市場経済の島の電気の作れる量（市場に出た量）が買いたい量の 95% に届かない島×ターン（full 16 組の合計）が、
  入で切の半分以下（切が 0 なら判定しない）
- 線 2〜4: 崩れ +30 の内、実質 GDP と人口が 98% 以上、物価指数の入÷切 の中央値 1.05 以下（switches-on2-1221 と同じ
  数え方。台本の .w254.json と simulate の出力）
- 参考: 体制ごとの電気の不足・値段・上限、火力の参入と倒産、崩れとログの種類、買えなかった割合（会議 #9482 の
  結論 #9614）、飢えで亡くなった人"""

import argparse
import json
import os
import re
import statistics

RUN = re.compile(r"^w254-(?P<arm>off|on)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
PAIRS = 16
GROUPS = (("market", "市場経済"), ("mixed", "混合経済"), ("planned", "計画経済"))
CATS = (
    ("household", "家計の全部"),
    ("food", "　うち食料"),
    ("hh_other", "　うち食料の外"),
    ("factory", "工場の全部"),
    ("inputs", "　うち原料・燃料"),
    ("equipment", "　うち設備（建てる・直す）"),
    ("public", "学校と大学"),
)
UNMET_GROUPS = {"other": "計画経済でない島", "planned": "計画経済の島"}
KINDS_LIST = 30


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def values(summary, w):
    counts = (summary.get("collapse") or {}).get("counts") or {}
    return {
        "collapse": sum(counts.values()),
        "kinds": counts,
        "real_gdp": w["real_gdp"],
        "population": w["population"],
        "cpi": w["cpi_mean"],
        "starved": w.get("starved", 0),
        "market_short": (w.get("power") or {}).get("market|all", {}).get("cap_short", 0),
    }


def unmet(d, cat, grp=None):
    acc = {"n": 0, "sum": 0.0, "tail20": 0, "tail50": 0, "want": 0.0, "got": 0.0, "islands": 0}
    for k, cnt in (d.get("unmet_islands") or {}).items():
        g, _ = k.split("|")
        if grp is None or g == grp:
            acc["islands"] += cnt
    for k, cnt in (d.get("unmet_n") or {}).items():
        c, g, _ = k.split("|")
        if c != cat or (grp is not None and g != grp):
            continue
        acc["n"] += cnt
        acc["sum"] += d["unmet_sum"].get(k, 0)
        acc["tail20"] += (d.get("unmet_tail20") or {}).get(k, 0)
        acc["tail50"] += (d.get("unmet_tail50") or {}).get(k, 0)
        acc["want"] += (d.get("unmet_want_real") or {}).get(k, 0)
        acc["got"] += (d.get("unmet_got_real") or {}).get(k, 0)
    acc["zero"] = acc["islands"] - acc["n"]
    return acc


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
            if p.endswith(".w254.json"):
                got["w"] = load(base, p)
            elif p.endswith(".json"):
                got["summary"] = load(base, p)
        if "w" in got and "summary" in got:
            runs.setdefault(f"{m['scenario']}-s{m['seed']}", {})[m["arm"]] = got

    keys = ("collapse", "real_gdp", "population", "starved", "market_short")
    tot = {arm: dict.fromkeys(keys, 0) for arm in ("off", "on")}
    kinds = {"off": {}, "on": {}}
    logs = {"off": {}, "on": {}}
    power = {"off": {}, "on": {}}
    caps = {"off": {}, "on": {}}
    thermal = {"off": {}, "on": {}}
    ref = {"off": {}, "on": {}}
    cpi_ratios = []
    pairs = 0
    rows = [
        "## full の組（切 → 入）",
        "",
        "| 組 | 崩れ | 市場経済の島の作れる量の不足（島×ターン） | 実質 GDP（最後の 50 ターン平均） | 人口（最後） "
        "| 物価指数（最後） | 飢えで亡くなった人 |",
        "|---|---|---|---|---|---|---|",
    ]
    for pair in sorted(runs):
        arms = runs[pair]
        if "off" not in arms or "on" not in arms:
            continue
        pairs += 1
        v = {arm: values(arms[arm]["summary"], arms[arm]["w"]) for arm in ("off", "on")}
        for arm in ("off", "on"):
            w = arms[arm]["w"]
            for k in keys:
                tot[arm][k] += v[arm][k]
            for k2, n2 in v[arm]["kinds"].items():
                kinds[arm][k2] = kinds[arm].get(k2, 0) + n2
            for k2, n2 in (w.get("log_kinds") or {}).items():
                logs[arm][k2] = logs[arm].get(k2, 0) + n2
            for key, row in (w.get("power") or {}).items():
                acc = power[arm].setdefault(key, {})
                for k2, n2 in row.items():
                    acc[k2] = acc.get(k2, 0) + n2
            for grp, mx in (w.get("cap_max") or {}).items():
                caps[arm][grp] = max(caps[arm].get(grp, 0.0), mx)
            for k2, n2 in (w.get("thermal_end") or {}).items():
                thermal[arm][k2] = thermal[arm].get(k2, 0) + n2
            for k2, d2 in w.items():
                if k2.startswith("unmet_"):
                    acc = ref[arm].setdefault(k2, {})
                    for k3, n3 in d2.items():
                        acc[k3] = acc.get(k3, 0) + n3
        if v["off"]["cpi"]:
            cpi_ratios.append(v["on"]["cpi"] / v["off"]["cpi"])
        scen, seed = pair.rsplit("-s", 1)
        o, n = v["off"], v["on"]
        rows.append(
            f"| {scen} 種 {seed} | {o['collapse']} → {n['collapse']} | {o['market_short']:,} → {n['market_short']:,} "
            f"| {o['real_gdp']:.4g} → {n['real_gdp']:.4g} | {o['population']:,} → {n['population']:,} "
            f"| {o['cpi']:.1f} → {n['cpi']:.1f} | {o['starved']:,} → {n['starved']:,} |"
        )
    whole = pairs == PAIRS
    off, on = tot["off"], tot["on"]

    def ratio(k):
        return on[k] / off[k] if off[k] else (1.0 if on[k] == 0 else float("inf"))

    short_ok = bool(off["market_short"]) and on["market_short"] <= off["market_short"] * 0.5
    collapse_ok = on["collapse"] <= off["collapse"] + 30
    growth_ok = ratio("real_gdp") >= 0.98 and ratio("population") >= 0.98
    cpi_med = statistics.median(cpi_ratios) if cpi_ratios else float("nan")
    cpi_ok = bool(cpi_ratios) and cpi_med <= 1.05
    lines = [
        "# w254-power-cap-1221",
        "",
        f"組 {pairs} / {PAIRS}。",
        "",
        "## 合計（full 16 組）",
        "",
        "| | 切 | 入 | 入 ÷ 切 |",
        "|---|---|---|---|",
    ]
    for key, label in (
        ("market_short", "市場経済の島の電気の作れる量の不足（島×ターン。線 1）"),
        ("collapse", "崩れ（線 2）"),
        ("real_gdp", "実質 GDP（最後の 50 ターン平均。線 3）"),
        ("population", "人口（最後。線 3）"),
        ("starved", "飢えで亡くなった人（参考）"),
    ):
        shown = "－" if not off[key] and on[key] else f"{ratio(key):.3f}"
        lines.append(f"| {label} | {off[key]:,.0f} | {on[key]:,.0f} | {shown} |")
    lines.append(f"| 物価指数（最後）の入 ÷ 切 の中央値（線 4） | | | {cpi_med:.3f} |")
    lines += ["", *rows, ""]
    lines += [
        "## 電気（参考、full 16 組の合計。切 → 入）",
        "",
        ("作れる量の不足: 市場に出た量が買いたい量の 95% に届かない島×ターン。買えた量の不足: 売れた量が買いたい量の"
         " 95% に届かない島×ターン。値段と上限は初めの値段に対する比の平均。上げた上限: 初めの 2 倍より上の島×ターン。"
         "後半は各組の --turns の半分より後。"),
        "",
        "| 体制 | 期間 | 島×ターン | 作れる量の不足 | 買えた量の不足 | 値段の比の平均 | 上限のある島×ターン "
        "| 上限の比の平均 | 上げた上限 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for grp, label in GROUPS:
        for seg, slabel in (("all", "全部"), ("late", "後半")):
            key = f"{grp}|{seg}"
            x, y = power["off"].get(key, {}), power["on"].get(key, {})

            def mean(d, k):
                return f"{d.get(k, 0) / d['cells']:.2f}" if d.get("cells") else "-"

            def capmean(d):
                return f"{d.get('cap_ratio', 0) / d['capped']:.2f}" if d.get("capped") else "-"

            lines.append(
                f"| {label} | {slabel} | {x.get('cells', 0):,} | {x.get('cap_short', 0):,} → {y.get('cap_short', 0):,} "
                f"| {x.get('unmet', 0):,} → {y.get('unmet', 0):,} | {mean(x, 'price_ratio')} → {mean(y, 'price_ratio')} "
                f"| {x.get('capped', 0):,} → {y.get('capped', 0):,} | {capmean(x)} → {capmean(y)} "
                f"| {x.get('cap_raised', 0):,} → {y.get('cap_raised', 0):,} |"
            )
    lines += [
        "",
        "| 体制 | 上限の比の最大 | 上限を付けた・替えた回 | 民営の火力の参入 | 火力の倒産 | 火力の閉鎖の手続き "
        "| 火力の閉鎖 | 最後の火力（民営） | 最後の火力（国営） |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for grp, label in GROUPS:
        x, y = power["off"].get(f"{grp}|all", {}), power["on"].get(f"{grp}|all", {})

        def c(d, k):
            return d.get(k, 0)

        lines.append(
            f"| {label} | {caps['off'].get(grp, 0):.2f} → {caps['on'].get(grp, 0):.2f} "
            f"| {c(x, 'cap_set'):,} → {c(y, 'cap_set'):,} "
            f"| {c(x, 'thermal_private_entry'):,} → {c(y, 'thermal_private_entry'):,} "
            f"| {c(x, 'thermal_facility_bankrupt'):,} → {c(y, 'thermal_facility_bankrupt'):,} "
            f"| {c(x, 'thermal_facility_closing'):,} → {c(y, 'thermal_facility_closing'):,} "
            f"| {c(x, 'thermal_facility_closed'):,} → {c(y, 'thermal_facility_closed'):,} "
            f"| {thermal['off'].get(grp + '|private', 0):,} → {thermal['on'].get(grp + '|private', 0):,} "
            f"| {thermal['off'].get(grp + '|state', 0):,} → {thermal['on'].get(grp + '|state', 0):,} |"
        )
    k0, k1 = kinds["off"], kinds["on"]
    lines += ["", "## 崩れの種類（参考、full 16 組の合計。切 → 入）", "", "| 種類 | 切 | 入 |", "|---|---|---|"]
    for k in sorted(set(k0) | set(k1)):
        if k0.get(k, 0) or k1.get(k, 0):
            lines.append(f"| {k} | {k0.get(k, 0):,} | {k1.get(k, 0):,} |")
    g0, g1 = logs["off"], logs["on"]
    moved = sorted(set(g0) | set(g1), key=lambda k: (-abs(g1.get(k, 0) - g0.get(k, 0)), k))[:KINDS_LIST]
    lines += [
        "",
        f"## ログの種類（参考、full 16 組の合計。入で数の動きが大きい順に {KINDS_LIST} 行まで）",
        "",
        "| 種類 | 切 | 入 |",
        "|---|---|---|",
        *[f"| {k} | {g0.get(k, 0):,} | {g1.get(k, 0):,} |" for k in moved],
        "",
        "## 参考の欄（線の外。会議 #9482 の結論 #9614）",
        "",
        ("買いたい量のうち買えなかった割合（島×ターンごとに Σ(注文した量 − 約定した量) × 初めの値段 ÷ Σ注文した量 × "
         "初めの値段）の平均と、20% 以上・50% 以上の島×ターンの割合（裾。境目は仮）、買えた量の入÷切、買いたい量が"
         " 0 で平均に入れなかった島×ターン（zero）。数え方は部品 unmet_reference.py と同じ。"),
        "",
    ]
    head = "| 平均（切 → 入） | 20% 以上（切 → 入） | 50% 以上（切 → 入） | 買えた量 入÷切 | zero（切 → 入） |"
    for grp, label in UNMET_GROUPS.items():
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

    def verdict(ok, judged=True):
        return "hold" if not whole or not judged else ("pass" if ok else "fail")

    result = {
        "lines": [
            {"id": "market_short", "verdict": verdict(short_ok, bool(off["market_short"])),
             "note": f"{off['market_short']:,} → {on['market_short']:,}（{ratio('market_short'):.3f} 倍）"},
            {"id": "collapse", "verdict": verdict(collapse_ok),
             "note": f"{off['collapse']} → {on['collapse']}（{on['collapse'] - off['collapse']:+d}）"},
            {"id": "growth", "verdict": verdict(growth_ok),
             "note": f"実質 GDP {ratio('real_gdp'):.3f} 倍・人口 {ratio('population'):.3f} 倍"},
            {"id": "cpi", "verdict": verdict(cpi_ok), "note": f"中央値 {cpi_med:.3f}"},
        ],
    }
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
