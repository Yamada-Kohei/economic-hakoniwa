"""fx99-ships-1208 の集計（mk52-cars-1208 の写し）: off は今の main（FX-99 切、輸送船は lot なし）、on は FX-99＋輸送船の
lot: 1。線 1 は輸送船・自動車・自動車部品の 1 単位に満たない端、線 13 を輸送船の手に入れた量（島の市場の約定＋他国の注文の
着いた船＋島の造船所の引き渡し）に替え、線 15（他国の注文が使われたか）を足した。"""

import argparse
import json
import os
import re
import statistics

NAME = re.compile(r"^mk-(?P<arm>off|on)-(?P<set>found|full)-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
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
                 "frac": 0, "lot_events": 0, "car_volume": 0.0, "ship_volume": 0.0, "parts_volume": 0.0,
                 "car_made": 0.0, "fleet": 0.0,
                 "arrivals": 0, "tiny": 0, "arrived": 0.0, "fleet_market": 0.0,
                 "abroad_events": {}, "abroad_ships": {}, "ships_got": 0.0} for arm in ARMS}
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
        cw = d["dflt"].get("cargo_watch", {})
        x["arrivals"] += cw.get("arrivals", 0)
        x["tiny"] += cw.get("tiny", 0)
        x["arrived"] += cw.get("volume", 0.0)
        if m["scenario"] != "plan":  # 標準の計画の組の外（造船所のない島が多い場面）の船団
            x["fleet_market"] += d["dflt"].get("lot_watch", {}).get("fleet", 0.0)
        lw = d["dflt"].get("lot_watch", {})
        x["frac"] += lw.get("frac_trades", 0) + lw.get("frac_cargo", 0)
        x["lot_events"] += lw.get("trades", 0) + lw.get("cargo", 0)
        vol = lw.get("volume", {})
        x["car_volume"] += vol.get("automobile", 0.0)
        x["ship_volume"] += vol.get("transport_ship", 0.0)
        x["parts_volume"] += vol.get("auto_parts", 0.0)
        x["car_made"] += lw.get("production", {}).get("automobile", 0.0)
        x["fleet"] += lw.get("fleet", 0.0)
        aw = d["dflt"].get("abroad_watch", {})
        for k_, n_ in aw.get("events", {}).items():
            x["abroad_events"][k_] = x["abroad_events"].get(k_, 0) + n_
        for k_, n_ in aw.get("ships", {}).items():
            x["abroad_ships"][k_] = x["abroad_ships"].get(k_, 0) + n_
        x["ships_got"] += (vol.get("transport_ship", 0.0) + aw.get("ships", {}).get("ship_order_abroad_arrived", 0)
                           + aw.get("ships", {}).get("ship_order_delivered", 0))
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
    row("着いた荷のうち見せる単位で 1 単位に満たない荷 / 着いた荷（37 ターン目から）", lambda x: f"{x['tiny']:,} / {x['arrivals']:,}")
    row("着いた量の合計（計算の量の千分の一、財を足した参考）", lambda x: f(x["arrived"]))
    row("最終ターンの船団（plan の外の 12 組）", lambda x: f"{x['fleet_market']:,.1f}")
    row("組の数（found / full）", lambda x: f"{x['n']['found']} / {x['n']['full']}")
    row("失業 20% 超えの島×ターン（37 ターン目から）", lambda x: f"{x['over20']:,} / {x['jl_turns']:,}")
    row("1 単位に満たない端のある約定・着いた荷（島×財×ターン、37 ターン目から）", lambda x: f"{x['frac']:,} / {x['lot_events']:,}")
    row("自動車の約定の量の合計（台）", lambda x: f(x["car_volume"]))
    row("自動車部品の約定の量の合計（組）", lambda x: f(x["parts_volume"]))
    row("輸送船の約定の量の合計（隻）", lambda x: f"{x['ship_volume']:,.1f}")
    row("自動車の生産の合計（台、参考）", lambda x: f(x["car_made"]))
    row("最終ターンの船団の合計（隻）", lambda x: f"{x['fleet']:,.1f}")
    row("輸送船の手に入れた量（島の市場の約定＋他国の注文の着いた船＋島の造船所の引き渡し、隻）", lambda x: f"{x['ships_got']:,.1f}")
    for k_ in ("ship_order_abroad_placed", "ship_order_abroad_arrived", "ship_order_abroad_cancelled",
               "ship_order_abroad_defaulted", "ship_order_delivered"):
        row(f"{k_}（回 / 隻。取り消しは両方の島に記録）", lambda x, k_=k_: f"{x['abroad_events'].get(k_, 0):,} / {x['abroad_ships'].get(k_, 0):,.0f}")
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
        {"id": "wu-whole", "verdict": v(bd["frac"] == 0 if full16 and bd["lot_events"] else None),
         "note": f"切 {off['frac']:,} / {off['lot_events']:,} 入 {bd['frac']:,} / {bd['lot_events']:,}"},
        {"id": "wu-unemployment-plan", "verdict": v(both(lambda r: r["on"]["U"] <= r["off"]["U"] + 0.002)),
         "note": json.dumps({sc: [fd[sc]["off"]["U"], fd[sc]["on"]["U"]] for sc in fd})},
        {"id": "wu-deficit", "verdict": v(both(lambda r: r["on"]["D"] <= r["off"]["D"] + 0.005)),
         "note": json.dumps({sc: [fd[sc]["off"]["D"], fd[sc]["on"]["D"]] for sc in fd})},
        {"id": "wu-found-gdp", "verdict": v(both(lambda r: r["real"] >= 0.98)),
         "note": json.dumps({sc: fd[sc]["real"] for sc in fd})},
        {"id": "wu-shortage", "verdict": v(bd["short"] <= 1.05 * off["short"] if off["short"] else None),
         "note": f"切 {off['short']:,} 入 {bd['short']:,}"},
        {"id": "wu-long", "verdict": v(bd["long_all"] <= 1.05 * off["long_all"] if off["long_all"] else None),
         "note": f"切 {off['long_all']:,} 入 {bd['long_all']:,}"},
        {"id": "wu-growth", "verdict": v(None if g_isl is None or g_pop is None else g_isl >= 0.98 and g_pop >= 0.98),
         "note": f"島 {g_isl} 人口 {g_pop}"},
        {"id": "wu-price", "verdict": v(None if price is None else price <= 1.10), "note": f"{price}"},
        {"id": "wu-collapse", "verdict": v(bd["collapse_full"] - off["collapse_full"] <= 30 if full16 else None),
         "note": f"切 {off['collapse_full']} 入 {bd['collapse_full']}"},
        {"id": "wu-cars", "verdict": v(bd["car_volume"] >= 0.9 * off["car_volume"] if off["car_volume"] and full16 else None),
         "note": f"切 {off['car_volume']:,.0f} 入 {bd['car_volume']:,.0f}"},
        {"id": "wu-fleet", "verdict": v(bd["fleet"] >= 0.95 * off["fleet"] if off["fleet"] and full16 else None),
         "note": f"切 {off['fleet']:,.1f} 入 {bd['fleet']:,.1f}"},
        {"id": "ms-volume", "verdict": v(bd["arrived"] >= 0.97 * off["arrived"] if full16 and off["arrived"] else None),
         "note": f"切 {off['arrived']:,.0f} 入 {bd['arrived']:,.0f}"},
        {"id": "fx99-ships-got", "verdict": v(bd["ships_got"] >= 0.9 * off["ships_got"] if full16 and off["ships_got"] else None),
         "note": f"切 {off['ships_got']:,.1f} 入 {bd['ships_got']:,.1f}（島の市場の約定 切 {off['ship_volume']:,.1f} 入 {bd['ship_volume']:,.1f}）"},
        {"id": "wu-fleet-market", "verdict": v(bd["fleet_market"] >= 0.95 * off["fleet_market"] if full16 and off["fleet_market"] else None),
         "note": f"切 {off['fleet_market']:,.1f} 入 {bd['fleet_market']:,.1f}"},
        {"id": "fx99-used", "verdict": v(bd["abroad_events"].get("ship_order_abroad_arrived", 0) > 0 if full16 else None),
         "note": json.dumps(bd["abroad_events"], ensure_ascii=False)},
    ]
    os.makedirs(a.out, exist_ok=True)
    open(os.path.join(a.out, "table.md"), "w", encoding="utf-8").write("\n".join(lines) + "\n")
    json.dump({"lines": result}, open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8"), ensure_ascii=False)


if __name__ == "__main__":
    main()
