"""autoplan-restrain-1202 の集計: 1 工場あたりの生産・止まりの内訳・実質 GDP・人口・化学品の品切れ・崩れを
切／入で並べ、合格線（tally.json）を判定する。"""

import argparse
import json
import os
import re
import statistics

NAME = re.compile(r"^rs-(?P<arm>off|on)-(?P<set>long|full)-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
CHAIN = ("machinery", "auto_parts", "automobile")
SHOW = ("machinery", "steel", "auto_parts", "automobile", "chemicals", "aluminium")


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def totals(rows):
    """ターンごとに経済の形を足し合わせる。"""
    by = {}
    for r in rows:
        t = by.setdefault(r["turn"], {"population": 0, "real_gdp": 0.0, "chem": 0, "goods": {}})
        t["population"] += r["population"]
        t["real_gdp"] += r["real_gdp"]
        t["chem"] += r["chem_short_islands"]
        for g, v in r["goods"].items():
            x = t["goods"].setdefault(g, {"plants": 0, "production": 0.0, "idle": {}, "waiting": {}})
            x["plants"] += v["plants"]
            x["production"] += v["production"]
            for k in ("idle", "waiting"):
                for kk, vv in v[k].items():
                    x[k][kk] = x[k].get(kk, 0) + vv
    return by


def per_plant(by, good, lo, hi):
    vals = [
        t["goods"][good]["production"] / t["goods"][good]["plants"]
        for turn, t in by.items()
        if lo <= turn <= hi and t["goods"].get(good, {}).get("plants")
    ]
    return statistics.mean(vals) if vals else None


def window(by, key, lo, hi):
    vals = [t[key] for turn, t in by.items() if lo <= turn <= hi]
    return statistics.mean(vals) if vals else 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest")
    ap.add_argument("--out")
    a = ap.parse_args()
    man = json.load(open(a.manifest, encoding="utf-8"))
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(a.manifest))
    data = {}
    for name, info in sorted(man["runs"].items()):
        out = {}
        for p in info.get("artifacts", {}).values():
            if p.endswith(".plants.json"):
                out["plants"] = load(base, p)
            elif p.endswith(".json"):
                out["summary"] = load(base, p)
        data[name] = out

    lines = ["## 1200 ターンの組（全部の島の合計）", ""]
    lines.append("| 組 | 財 | 作り手 T500 切→入 | 作り手 T1200 切→入 | 1 工場の生産 T300〜500 切→入 | 1 工場の生産 T1000〜1200 切→入 | 後半の止まり（作り手あたり、組: 割合）切 / 入 |")
    lines.append("|---|---|---|---|---|---|---|")
    keep_wins, growth = [], {"off": [0.0, 0], "on": [0.0, 0]}
    collapse = {"off": 0, "on": 0}
    chem = {"off": 0, "on": 0}
    extra = []
    for name in sorted(data):
        m = NAME.match(name)
        if not m:
            continue
        d = data[name]
        c = (d.get("summary") or {}).get("collapse") or {}
        if m["set"] == "full":
            collapse[m["arm"]] += sum(c.get("counts", {}).values())
        if "plants" in d:
            chem[m["arm"]] += sum(r["chem_short_islands"] for r in d["plants"]["rows"])
    for name in sorted(data):
        m = NAME.match(name)
        if not m or m["arm"] != "off" or m["set"] != "long":
            continue
        key = f"{m['scenario']}-s{m['seed']}"
        on_name = name.replace("rs-off-", "rs-on-", 1)
        if "plants" not in data[name] or "plants" not in data.get(on_name, {}):
            continue
        bo, bn = totals(data[name]["plants"]["rows"]), totals(data[on_name]["plants"]["rows"])
        last = max(bo)
        ratios = {"off": [], "on": []}
        for g in SHOW:
            cells = []
            for arm, by in (("off", bo), ("on", bn)):
                early = per_plant(by, g, 300, 500)
                late = per_plant(by, g, last - 200, last)
                if g in CHAIN and early and late is not None:
                    ratios[arm].append(late / early)
                cells.append((by.get(500, {}).get("goods", {}).get(g, {}).get("plants", 0),
                              by[last]["goods"].get(g, {}).get("plants", 0), early, late))
            def f(x):
                return "—" if x is None else f"{x:,.1f}"
            def idle(by):
                t = by[last]["goods"].get(g, {})
                n = max(1, t.get("plants", 0))
                top = sorted(t.get("idle", {}).items(), key=lambda kv: -kv[1])[:3]
                wait = sorted(t.get("waiting", {}).items(), key=lambda kv: -kv[1])[:2]
                s = ", ".join(f"{k} {v / n:.0%}" for k, v in top)
                if wait:
                    s += "（原料: " + ", ".join(f"{k} {v / n:.0%}" for k, v in wait) + "）"
                return s or "なし"
            (p5o, p12o, eo, lo_), (p5n, p12n, en, ln) = cells
            lines.append(f"| {key} | {g} | {p5o}→{p5n} | {p12o}→{p12n} | {f(eo)}→{f(en)} | {f(lo_)}→{f(ln)} | {idle(bo)} / {idle(bn)} |")
        ro = statistics.mean(ratios["off"]) if ratios["off"] else None
        rn = statistics.mean(ratios["on"]) if ratios["on"] else None
        if ro is not None and rn is not None:
            keep_wins.append(rn > ro)
        extra.append(f"- {key}: 後半÷前半（機械・部品・自動車の平均）切 {ro if ro is None else round(ro, 3)} → 入 {rn if rn is None else round(rn, 3)}、"
                     f"実質 GDP（T{last - 100}〜{last}）{window(bo, 'real_gdp', last - 100, last):,.0f} → {window(bn, 'real_gdp', last - 100, last):,.0f}、"
                     f"人口 T{last} {bo[last]['population']:,} → {bn[last]['population']:,}")
        growth["off"][0] += window(bo, "real_gdp", last - 100, last)
        growth["on"][0] += window(bn, "real_gdp", last - 100, last)
        growth["off"][1] += bo[last]["population"]
        growth["on"][1] += bn[last]["population"]
    lines += ["", *extra, ""]
    lines.append(f"崩れの数の合計（full 16 組）: 切 {collapse['off']}、入 {collapse['on']}")
    lines.append(f"化学品の品切れ（島×10 ターンおきの数え、全部の組）: 切 {chem['off']}、入 {chem['on']}")

    # 切り分け（rsx-<switch>-long-<scenario>-s<seed>）
    sx = [n for n in data if n.startswith("rsx-") and "plants" in data[n]]
    if sx:
        lines += ["", "## 切り分け（1 つずつ入）", "", "| 組 | 実質 GDP（後半 100 ターン） | 人口 | 機械・部品・自動車の 1 工場の生産 後半÷前半 |", "|---|---|---|---|"]
        for n in sorted(sx):
            by = totals(data[n]["plants"]["rows"])
            last = max(by)
            rs = [per_plant(by, g, last - 200, last) / e for g in CHAIN if (e := per_plant(by, g, 300, 500)) and per_plant(by, g, last - 200, last) is not None]
            lines.append(f"| {n} | {window(by, 'real_gdp', last - 100, last):,.0f} | {by[last]['population']:,} | {statistics.mean(rs) if rs else '—'} |")

    def v(oks, need=4, at_least=3):
        if len(oks) < need:
            return "hold"
        return "pass" if sum(oks) >= at_least else "fail"

    go, gn = growth["off"], growth["on"]
    grow_ok = gn[0] >= 0.98 * go[0] and gn[1] >= 0.98 * go[1] if go[1] else None
    result = [
        {"id": "per-plant", "verdict": v(keep_wins), "note": str(keep_wins)},
        {"id": "growth", "verdict": "hold" if grow_ok is None else ("pass" if grow_ok else "fail"),
         "note": f"実質 GDP 切 {go[0]:,.0f} 入 {gn[0]:,.0f}、人口 切 {go[1]:,} 入 {gn[1]:,}"},
        {"id": "collapse", "verdict": "pass" if collapse["on"] - collapse["off"] <= 30 else "fail",
         "note": f"切 {collapse['off']} 入 {collapse['on']}"},
        {"id": "chemicals", "verdict": "pass" if chem["on"] <= 1.1 * chem["off"] else "fail",
         "note": f"切 {chem['off']} 入 {chem['on']}"},
    ]
    os.makedirs(a.out, exist_ok=True)
    open(os.path.join(a.out, "table.md"), "w", encoding="utf-8").write("\n".join(lines) + "\n")
    json.dump({"lines": result}, open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8"), ensure_ascii=False)


if __name__ == "__main__":
    main()
