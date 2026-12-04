"""reqb-bids-1204 の集計: 要望 B の買い手の側だけ（bids）を切（off）と並べ、合格線（tally.json・README と同じ文）を判定する。

実質 GDP は合計では見ない（物価指数の跳ねた島 1 つ・組 1 つで合計が壊れる。12-03 の gdp-reread-plan-1203 で
島ごとの比の中央値に替えると plan 種 2 の「3 割低い」は 1.016 だった）。同じ組・同じ島どうしの、最後の
100 ターンの平均の 入÷切 の中央値で見る。合計は参考の列に残す。"""

import argparse
import json
import os
import re
import statistics

NAME = re.compile(r"^rb-(?P<arm>off|bids)-(?P<set>long|full)-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
ARMS = ("off", "bids")


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def collapse_total(summary):
    c = (summary or {}).get("collapse") or {}
    return sum(c.get("counts", {}).values())


def per_run(dd):
    """組 1 本の、最後の 100 ターンの島ごとの実質 GDP の平均・合計の実質 GDP・最終の人口と物価。"""
    rows = dd["rows"]
    last = max(r["turn"] for r in rows)
    lo = last - 100
    isl, tot, pop, cpi, n = {}, {}, 0, 0.0, 0
    for r in rows:
        if r["turn"] >= lo:
            for k, v in r.get("island_real", {}).items():
                isl.setdefault(k, []).append(v)
            t = tot.setdefault(r["turn"], [0.0, 0.0, 0])
            t[0] += r["gdp"]
            t[1] += r["cpi_sum"]
            t[2] += r["islands"]
        if r["turn"] == last:
            pop += r["population"]
            cpi += r["cpi_sum"]
            n += r["islands"]
    real_sum = [g * 100 * k / c for g, c, k in tot.values() if c]
    return {
        "island": {k: statistics.mean(v) for k, v in isl.items()},
        "real_sum": statistics.mean(real_sum) if real_sum else 0.0,
        "pop": pop,
        "cpi": cpi / n if n else None,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest")
    ap.add_argument("--out")
    a = ap.parse_args()
    man = json.load(open(a.manifest, encoding="utf-8"))
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(a.manifest))
    acc = {arm: {"n": {"long": 0, "full": 0}, "collapse_full": 0, "short": 0, "long_all": 0,
                 "cloth_ev": 0, "cloth_long": 0, "sum": {"long": 0.0, "full": 0.0}} for arm in ARMS}
    runs = {}
    for name, info in sorted(man["runs"].items()):
        m = NAME.match(name)
        if not m:
            continue
        d = {}
        for p in info.get("artifacts", {}).values():
            if p.endswith(".dflt.json"):
                d["dflt"] = load(base, p)
            elif p.endswith(".json"):
                d["summary"] = load(base, p)
        if "dflt" not in d:
            continue
        arm, st = m["arm"], m["set"]
        x = acc[arm]
        x["n"][st] += 1
        if st == "full":
            x["collapse_full"] += collapse_total(d.get("summary"))
        s = d["dflt"]["short"]
        x["short"] += sum(s["turns"].values())
        x["long_all"] += sum(s["long_turns"].values())
        x["cloth_ev"] += s["long_events"].get("clothing", 0)
        x["cloth_long"] += s["long_turns"].get("clothing", 0)
        r = per_run(d["dflt"])
        x["sum"][st] += r["real_sum"]
        runs[(arm, st, m["scenario"], m["seed"])] = r

    def pairs(st):
        out = []
        for (arm, s, sc, sd), r in sorted(runs.items()):
            if arm == "bids" and s == st and ("off", s, sc, sd) in runs:
                out.append((runs[("off", s, sc, sd)], r))
        return out

    def med(vals):
        return statistics.median(vals) if vals else None

    growth = {}
    for st in ("long", "full"):
        ps = pairs(st)
        isl = [b["island"][k] / o["island"][k] for o, b in ps for k in o["island"]
               if k in b["island"] and o["island"][k] > 0 and b["island"][k] > 0]
        pop = [b["pop"] / o["pop"] for o, b in ps if o["pop"]]
        growth[st] = (med(isl), len(isl), med(pop), len(ps))
    cpis = [b["cpi"] / o["cpi"] for o, b in pairs("full") if o["cpi"] and b["cpi"]]
    price = med(cpis)

    off, bd = acc["off"], acc["bids"]

    def f(n):
        return f"{n:,.0f}"

    lines = ["## 組ごとの合計（長い = plan 種 17〜22 の 1200 ターン、full = full と同じ 16 組）", "",
             "| 数え方 | 切 | 買い手の側だけ |", "|---|---|---|"]
    def row(label, g):
        lines.append(f"| {label} | {g(off)} | {g(bd)} |")
    row("組の数（長い / full）", lambda x: f"{x['n']['long']} / {x['n']['full']}")
    row("崩れの合計（full 16 組）", lambda x: f(x["collapse_full"]))
    row("品切れの島×財×ターン（全組）", lambda x: f(x["short"]))
    row("長い品切れ（3 ターン以上、島×財×ターン、全組）", lambda x: f(x["long_all"]))
    row("衣料の長い品切れ 回数（参考）", lambda x: f(x["cloth_ev"]))
    row("衣料の長い品切れ 島×ターン（参考）", lambda x: f(x["cloth_long"]))
    row("実質 GDP 合計（長い、参考）", lambda x: f(x["sum"]["long"]))
    row("実質 GDP 合計（full、参考）", lambda x: f(x["sum"]["full"]))
    lines += ["", "## 同じ組・同じ島どうしの比（入÷切 の中央値）", ""]
    for st in ("long", "full"):
        gi, ni, gp, np_ = growth[st]
        lines.append(f"- {st}: 島の実質 GDP {'—' if gi is None else f'{gi:.3f}'}（{ni} 島）、人口 {'—' if gp is None else f'{gp:.3f}'}（{np_} 組）")
    lines.append(f"- full の最終ターンの物価指数: {'—' if price is None else f'{price:.3f}'}（{len(cpis)} 組）")

    def v(ok):
        return "hold" if ok is None else ("pass" if ok else "fail")

    full16 = off["n"]["full"] == 16 and bd["n"]["full"] == 16
    g_ok = None
    if all(growth[st][0] is not None and growth[st][2] is not None for st in ("long", "full")):
        g_ok = all(growth[st][0] >= 0.98 and growth[st][2] >= 0.98 for st in ("long", "full"))
    result = [
        {"id": "bids-shortage", "verdict": v(bd["short"] <= 1.02 * off["short"] if off["short"] else None),
         "note": f"切 {off['short']:,} 入 {bd['short']:,}"},
        {"id": "bids-long", "verdict": v(bd["long_all"] <= 1.05 * off["long_all"] if off["long_all"] else None),
         "note": f"切 {off['long_all']:,} 入 {bd['long_all']:,}"},
        {"id": "bids-price", "verdict": v(price <= 1.10 if price is not None else None),
         "note": f"中央値 {price}"},
        {"id": "bids-growth", "verdict": v(g_ok), "note": json.dumps(growth)},
        {"id": "bids-collapse", "verdict": v(bd["collapse_full"] - off["collapse_full"] <= 30 if full16 else None),
         "note": f"切 {off['collapse_full']} 入 {bd['collapse_full']}"},
    ]
    os.makedirs(a.out, exist_ok=True)
    open(os.path.join(a.out, "table.md"), "w", encoding="utf-8").write("\n".join(lines) + "\n")
    json.dump({"lines": result}, open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8"), ensure_ascii=False)


if __name__ == "__main__":
    main()
