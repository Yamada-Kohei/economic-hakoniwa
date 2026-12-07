"""w332-1207 の集計: W-332 の直し（on: MK-51 market.keep_estimate_when_short）を今のまま（off）と並べ、
合格線（tally.json・README と同じ文）を判定する。w331b-1206 の集計の写しで、線 1 だけ食品を全く作れなかった
島×ターンに替えた。"""

import argparse
import json
import os
import re
import statistics

NAME = re.compile(r"^fq-(?P<arm>off|on)-(?P<set>found|full)-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
ARMS = ("off", "on")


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


def founding(dd):
    """建国の 10 年: 市場・混合の島ごとの 1〜3 年目の失業、2〜3 年目と 4〜10 年目の年の純債務の増え ÷ GDP、
    36 か月目の物価、最後のターンの実質 GDP。行は [ターン, 失業, GDP, 純公的債務, 物価, 経済の形]。"""
    out = {"U": [], "U23": [], "D": [], "D10": [], "C": [], "real": {}}
    for k, rows in dd.get("found_rows", {}).items():
        rows = sorted(rows)
        if len(rows) < 36 or rows[0][5] == "planned":
            continue
        out["U"].append(statistics.mean(r[1] for r in rows[:36]))
        out["U23"].append(statistics.mean(r[1] for r in rows[12:36]))
        out["C"].append(rows[35][4])
        g = statistics.mean(r[2] for r in rows[12:36]) * 12
        if g:
            out["D"].append((rows[35][3] - rows[11][3]) / 2 / g)
        if len(rows) >= 120:
            g10 = statistics.mean(r[2] for r in rows[36:120]) * 12
            if g10:
                out["D10"].append((rows[119][3] - rows[35][3]) / 7 / g10)
        last = rows[-1]
        if last[4]:
            out["real"][k] = last[2] * 100 / last[4]
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest")
    ap.add_argument("--out")
    a = ap.parse_args()
    man = json.load(open(a.manifest, encoding="utf-8"))
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(a.manifest))
    acc = {arm: {"n": {"found": 0, "full": 0}, "collapse_full": 0, "short": 0, "long_all": 0,
                 "neg": 0, "isl_turns": 0, "isl_spikes": 0, "over20": 0, "jl_turns": 0,
                 "food_zero": 0, "food_turns": 0, "fq_sum": 0.0, "fq_n": 0} for arm in ARMS}
    runs, found = {}, {}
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
        if st == "found":
            found[(arm, m["scenario"], m["seed"])] = founding(d["dflt"])
            continue
        x["collapse_full"] += collapse_total(d.get("summary"))
        s = d["dflt"]["short"]
        x["short"] += sum(s["turns"].values())
        x["long_all"] += sum(s["long_turns"].values())
        fw = d["dflt"].get("food_watch", {})
        x["food_zero"] += fw.get("zero", 0)
        x["food_turns"] += fw.get("island_turns", 0)
        x["fq_sum"] += fw.get("quality_sum", 0.0)
        x["fq_n"] += fw.get("quality_n", 0)
        jw = d["dflt"].get("jobless_watch", {})
        x["over20"] += jw.get("over20", 0)
        x["jl_turns"] += jw.get("island_turns", 0)
        gw = d["dflt"].get("gdp_watch", {})
        x["neg"] += gw.get("negative", 0)
        x["isl_turns"] += gw.get("island_turns", 0)
        iw = d["dflt"].get("island_watch", {})
        for k, (_, peak) in iw.get("peak", {}).items():
            first = iw["first"].get(k)
            if first and first[1] > 0:
                x["isl_spikes"] += peak > 100 * first[1]
        runs[(arm, m["scenario"], m["seed"])] = per_run(d["dflt"])

    def med(vals):
        return statistics.median(vals) if vals else None

    ps = [(runs[("off", sc, sd)], r) for (arm, sc, sd), r in sorted(runs.items())
          if arm == "on" and ("off", sc, sd) in runs]
    isl = [b["island"][k] / o["island"][k] for o, b in ps for k in o["island"]
           if k in b["island"] and o["island"][k] > 0 and b["island"][k] > 0]
    pop = [b["pop"] / o["pop"] for o, b in ps if o["pop"]]
    cpis = [b["cpi"] / o["cpi"] for o, b in ps if o["cpi"] and b["cpi"]]
    g_isl, g_pop, price = med(isl), med(pop), med(cpis)

    fd = {}
    for sc in ("none", "plan"):
        res = {}
        for arm in ARMS:
            keys = [k for k in found if k[0] == arm and k[1] == sc]
            res[arm] = {m_: med([v for k in keys for v in found[k][m_]]) for m_ in ("U", "U23", "D", "D10", "C")}
            res[arm]["n"] = len(keys)
        ratios = []
        for (arm, s_, sd), r in found.items():
            o = found.get(("off", s_, sd))
            if arm == "on" and s_ == sc and o:
                ratios += [r["real"][k] / o["real"][k] for k in r["real"] if o["real"].get(k, 0) > 0]
        res["real"] = med(ratios)
        fd[sc] = res

    off, bd = acc["off"], acc["on"]

    def f(n):
        return f"{n:,.0f}"

    def pc(v):
        return "—" if v is None else f"{v * 100:.1f}%"

    lines = ["## 建国の 10 年（found: none・plan 種 1〜6、120 ターン。市場・混合の島ごとの値の中央値）", "",
             "| 場面 | 腕 | 組 | 失業 1〜3 年目 | 失業 2〜3 年目 | 赤字 2〜3 年目（年の純債務の増え ÷ GDP） | 赤字 4〜10 年目 | 36 か月目の物価 |",
             "|---|---|---|---|---|---|---|---|"]
    for sc in ("none", "plan"):
        for arm in ARMS:
            r = fd[sc][arm]
            lines.append(f"| {sc} | {arm} | {r['n']} | {pc(r['U'])} | {pc(r['U23'])} | {pc(r['D'])} | {pc(r['D10'])} | "
                         f"{'—' if r['C'] is None else round(r['C'], 1)} |")
        rr = fd[sc]["real"]
        lines.append(f"| {sc} | 最後の実質 GDP 入÷切（同じ島の中央値） | | {'—' if rr is None else f'{rr:.3f}'} | | | |")
    lines += ["", "## full と同じ 16 組（切 / 入）", "", "| 数え方 | 切 | 入 |", "|---|---|---|"]

    def row(label, g):
        lines.append(f"| {label} | {g(off)} | {g(bd)} |")
    row("組の数（found / full）", lambda x: f"{x['n']['found']} / {x['n']['full']}")
    row("失業 20% 超えの島×ターン（37 ターン目から）", lambda x: f"{x['over20']:,} / {x['jl_turns']:,}")
    row("食品を全く作れなかった島×ターン（食品工場のある市場・混合の島、37 ターン目から）", lambda x: f"{x['food_zero']:,} / {x['food_turns']:,}")
    row("食事の質の平均（市場・混合の島、37 ターン目から、参考）", lambda x: f"{x['fq_sum'] / max(1, x['fq_n']):.2f}")
    row("崩れの合計（full 16 組）", lambda x: f(x["collapse_full"]))
    row("品切れの島×財×ターン", lambda x: f(x["short"]))
    row("長い品切れ（3 ターン以上、島×財×ターン）", lambda x: f(x["long_all"]))
    row("名目 GDP がマイナスの島×ターン（151 以降、参考）", lambda x: f(x["neg"]))
    row("島の値段が 13 ターン目の 100 倍を超えた島×財（参考）", lambda x: f(x["isl_spikes"]))
    lines += ["", f"- 島の実質 GDP（最後の 100 ターンの平均）入÷切 の中央値: {'—' if g_isl is None else f'{g_isl:.3f}'}（{len(isl)} 島）",
              f"- 最終ターンの人口 入÷切 の中央値: {'—' if g_pop is None else f'{g_pop:.3f}'}（{len(pop)} 組）",
              f"- 最終ターンの物価指数 入÷切 の中央値: {'—' if price is None else f'{price:.3f}'}（{len(cpis)} 組）"]

    def v(ok):
        return "hold" if ok is None else ("pass" if ok else "fail")

    def both(fn):
        try:
            return all(fn(fd[sc]) for sc in ("none", "plan"))
        except TypeError:
            return None

    full16 = off["n"]["full"] == 16 and bd["n"]["full"] == 16
    def none_only(fn):
        try:
            return fn(fd["none"])
        except TypeError:
            return None

    result = [
        {"id": "fq-food", "verdict": v(bd["food_zero"] <= off["food_zero"] if off["food_zero"] and full16 else None),
         "note": f"切 {off['food_zero']:,} / {off['food_turns']:,} 入 {bd['food_zero']:,} / {bd['food_turns']:,}（食事の質の平均 切 {off['fq_sum'] / max(1, off['fq_n']):.2f} 入 {bd['fq_sum'] / max(1, bd['fq_n']):.2f}）"},
        {"id": "fq-unemployment-plan", "verdict": v(both(lambda r: r["on"]["U"] <= r["off"]["U"] + 0.002)),
         "note": json.dumps({sc: [fd[sc]["off"]["U"], fd[sc]["on"]["U"]] for sc in fd})},
        {"id": "fq-deficit", "verdict": v(both(lambda r: r["on"]["D"] <= r["off"]["D"] + 0.005)),
         "note": json.dumps({sc: [fd[sc]["off"]["D"], fd[sc]["on"]["D"]] for sc in fd})},
        {"id": "fq-found-gdp", "verdict": v(both(lambda r: r["real"] >= 0.98)),
         "note": json.dumps({sc: fd[sc]["real"] for sc in fd})},
        {"id": "fq-shortage", "verdict": v(bd["short"] <= 1.05 * off["short"] if off["short"] else None),
         "note": f"切 {off['short']:,} 入 {bd['short']:,}"},
        {"id": "fq-long", "verdict": v(bd["long_all"] <= 1.05 * off["long_all"] if off["long_all"] else None),
         "note": f"切 {off['long_all']:,} 入 {bd['long_all']:,}"},
        {"id": "fq-growth", "verdict": v(None if g_isl is None or g_pop is None else g_isl >= 0.98 and g_pop >= 0.98),
         "note": f"島 {g_isl} 人口 {g_pop}"},
        {"id": "fq-price", "verdict": v(None if price is None else price <= 1.10), "note": f"{price}"},
        {"id": "fq-collapse", "verdict": v(bd["collapse_full"] - off["collapse_full"] <= 30 if full16 else None),
         "note": f"切 {off['collapse_full']} 入 {bd['collapse_full']}"},
    ]
    os.makedirs(a.out, exist_ok=True)
    open(os.path.join(a.out, "table.md"), "w", encoding="utf-8").write("\n".join(lines) + "\n")
    json.dump({"lines": result}, open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8"), ensure_ascii=False)


if __name__ == "__main__":
    main()
