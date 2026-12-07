"""stocks-s4-1207 の集計: 株式市場の段 1 を入にした腕（on）を、切（off）と並べ、合格線（tally.json・
README と同じ文）を判定する。元は w331b-1206 の集計。

実質 GDP は合計では見ず、同じ組・同じ島どうしの比の中央値で見る。"""

import argparse
import json
import os
import re
import statistics

NAME = re.compile(r"^st-(?P<arm>off|on)-(?P<set>found|full)-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
ARMS = ("off", "on")


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def collapse_total(summary):
    c = (summary or {}).get("collapse") or {}
    return sum(c.get("counts", {}).values())


def per_run(dd):
    """組 1 本の、最後の 100 ターンの島ごとの実質 GDP の平均・最終の人口と物価。"""
    rows = dd["rows"]
    last = max(r["turn"] for r in rows)
    lo = last - 100
    isl, pop, cpi, n = {}, 0, 0.0, 0
    for r in rows:
        if r["turn"] >= lo:
            for k, v in r.get("island_real", {}).items():
                isl.setdefault(k, []).append(v)
        if r["turn"] == last:
            pop += r["population"]
            cpi += r["cpi_sum"]
            n += r["islands"]
    return {
        "island": {k: statistics.mean(v) for k, v in isl.items()},
        "pop": pop,
        "cpi": cpi / n if n else None,
    }


def founding(dd):
    """建国の 10 年: 市場・混合の島ごとの 1〜3 年目の失業、2〜3 年目の年の純債務の増え ÷ GDP、
    最後のターンの実質 GDP。行は [ターン, 失業, GDP, 純公的債務, 物価, 経済の形]。"""
    out = {"U": [], "D": [], "real": {}}
    for k, rows in dd.get("found_rows", {}).items():
        rows = sorted(rows)
        if len(rows) < 36 or rows[0][5] == "planned":
            continue
        out["U"].append(statistics.mean(r[1] for r in rows[:36]))
        g = statistics.mean(r[2] for r in rows[12:36]) * 12
        if g:
            out["D"].append((rows[35][3] - rows[11][3]) / 2 / g)
        last = rows[-1]
        if last[4]:
            out["real"][k] = last[2] * 100 / last[4]
    return out


def quantiles(values, points=(0.05, 0.25, 0.5, 0.75, 0.95)):
    values = sorted(values)
    if not values:
        return None
    return [round(values[min(len(values) - 1, int(p * len(values)))], 3) for p in points] + [round(values[-1], 3)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest")
    ap.add_argument("--out")
    a = ap.parse_args()
    man = json.load(open(a.manifest, encoding="utf-8"))
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(a.manifest))
    acc = {arm: {"n": {"found": 0, "full": 0}, "collapse": 0, "short": 0, "long": 0, "over20": 0,
                 "jl_turns": 0, "jl_sum": 0.0, "owners_short": 0, "block_turns": 0, "blocks": {}, "gdp_gap": 0,
                 "share_problems": 0, "examples": [], "swing": {}, "inflation": []} for arm in ARMS}
    mk = {"open_turns": 0, "venue_turns": 0, "opened": 0, "closed": 0, "events": {}, "volume": 0,
          "turnover": 0, "fees": 0, "raised": 0, "seized": 0, "seized_turns": 0, "pledge_write_off": 0,
          "listed_last": 0, "cap_last": 0, "islands_listed": 0, "islands": 0, "offers": 0}
    act = {st: {"listed_turns": 0, "traded_turns": 0, "active_turns": 0, "turnover": 0, "raised": 0,
                "events": {}} for st in ("found", "full")}
    over_owner, over_general, pers, streaks, falls = [], [], [], [], []
    runs, found, per_set = {}, {}, {}
    for name, info in sorted(man["runs"].items()):
        m = NAME.match(name)
        if not m:
            continue
        d = {}
        for p in info.get("artifacts", {}).values():
            if p.endswith(".st.json"):
                d["st"] = load(base, p)
            elif p.endswith(".json"):
                d["summary"] = load(base, p)
        if "st" not in d:
            continue
        arm, st, dd = m["arm"], m["set"], d["st"]
        x = acc[arm]
        x["n"][st] += 1
        bw = dd.get("books_watch", {})
        x["gdp_gap"] += bw.get("gdp_gap", 0)
        x["share_problems"] += bw.get("share_problems", 0)
        x["examples"] += [[name, *e] for e in bw.get("examples", [])][:3]
        if arm == "on":
            mm = dd["market"]
            w = act[st]
            for k in ("listed_turns", "traded_turns", "active_turns", "turnover", "raised"):
                w[k] += mm.get(k, 0)
            for k, n in mm.get("events", {}).items():
                w["events"][k] = w["events"].get(k, 0) + n
        if st == "found":
            found[(arm, m["scenario"], m["seed"])] = founding(dd)
            continue
        x["collapse"] += collapse_total(d.get("summary"))
        x["short"] += sum(dd["short"]["turns"].values())
        x["long"] += sum(dd["short"]["long_turns"].values())
        x["over20"] += dd["jobless_watch"]["over20"]
        x["jl_turns"] += dd["jobless_watch"]["island_turns"]
        x["jl_sum"] += dd["jobless_watch"].get("sum", 0.0)
        pair = per_set.setdefault((m["scenario"], m["seed"]), {})
        turns = dd["jobless_watch"]["island_turns"]
        pair[arm] = {"short": dd["blocks"].get("owners_short", 0),
                     "jobless": dd["jobless_watch"].get("sum", 0.0) / turns if turns else None}
        x["owners_short"] += dd["blocks"].get("owners_short", 0)
        x["block_turns"] += dd["block_turns"]["island_turns"]
        for k, v in dd["blocks"].items():
            x["blocks"][k] = x["blocks"].get(k, 0) + v
        key = (m["scenario"], m["seed"])
        for k, v in dd.get("spend_swing", {}).items():
            if v is not None:
                x["swing"][(key, k)] = v
        x["inflation"] += [v for v in dd.get("inflation_max", {}).values() if v is not None]
        runs[(arm, m["scenario"], m["seed"])] = per_run(dd)
        if arm == "on":
            mm = dd["market"]
            for k in ("open_turns", "venue_turns", "opened", "closed", "volume", "turnover", "fees",
                      "raised", "seized", "seized_turns", "pledge_write_off"):
                mk[k] += mm.get(k, 0)
            for k, v in mm.get("events", {}).items():
                mk["events"][k] = mk["events"].get(k, 0) + v
            mk["offers"] += len(mm.get("offers", []))
            mk["listed_last"] += sum(mm.get("listed_last", {}).values())
            mk["cap_last"] += sum(mm.get("cap_last", {}).values())
            mk["islands"] += len(mm.get("listed_last", {}))
            mk["islands_listed"] += sum(1 for v in mm.get("listed_last", {}).values() if v > 0)
            for _, _, _, price, fo, fg, per in dd.get("quotes", []):
                if fo:
                    over_owner.append(price / fo)
                if fg:
                    over_general.append(price / fg)
                if per is not None:
                    pers.append(per)
            streaks += [[name, *s] for s in dd.get("streaks", [])]
            falls += [v[0] for v in dd.get("index_fall", {}).values() if v]

    def med(vals):
        return statistics.median(vals) if vals else None

    ps = [(runs[("off", sc, sd)], r) for (arm, sc, sd), r in sorted(runs.items())
          if arm == "on" and ("off", sc, sd) in runs]
    isl = [b["island"][k] / o["island"][k] for o, b in ps for k in o["island"]
           if k in b["island"] and o["island"][k] > 0 and b["island"][k] > 0]
    pop = [b["pop"] / o["pop"] for o, b in ps if o["pop"]]
    cpis = [b["cpi"] / o["cpi"] for o, b in ps if o["cpi"] and b["cpi"]]
    g_isl, g_pop, price = med(isl), med(pop), med(cpis)
    both_arms = [v for v in per_set.values() if "off" in v and "on" in v]
    short_ratio = med([v["on"]["short"] / v["off"]["short"] for v in both_arms if v["off"]["short"] > 0])
    jobless_gap = med([v["on"]["jobless"] - v["off"]["jobless"] for v in both_arms
                       if v["on"]["jobless"] is not None and v["off"]["jobless"] is not None])
    swing = [acc["on"]["swing"][k] / v for k, v in acc["off"]["swing"].items()
             if v > 0 and k in acc["on"]["swing"]]

    fd = {}
    for sc in ("none", "plan"):
        res = {}
        for arm in ARMS:
            keys = [k for k in found if k[0] == arm and k[1] == sc]
            res[arm] = {m_: med([v for k in keys for v in found[k][m_]]) for m_ in ("U", "D")}
            res[arm]["n"] = len(keys)
        ratios = []
        for (arm, s_, sd), r in found.items():
            o = found.get(("off", s_, sd))
            if arm == "on" and s_ == sc and o:
                ratios += [r["real"][k] / o["real"][k] for k in r["real"] if o["real"].get(k, 0) > 0]
        res["real"] = med(ratios)
        fd[sc] = res

    off, on = acc["off"], acc["on"]

    def f(n):
        return f"{n:,.0f}"

    def pc(v):
        return "—" if v is None else f"{v * 100:.1f}%"

    def r3(v):
        return "—" if v is None else f"{v:.3f}"

    lines = ["## 建国の 10 年（found: none・plan 種 1〜6、120 ターン。市場・混合の島ごとの値の中央値）", "",
             "| 場面 | 腕 | 組 | 失業 1〜3 年目 | 赤字 2〜3 年目（年の純債務の増え ÷ GDP） |", "|---|---|---|---|---|"]
    for sc in ("none", "plan"):
        for arm in ARMS:
            r = fd[sc][arm]
            lines.append(f"| {sc} | {arm} | {r['n']} | {pc(r['U'])} | {pc(r['D'])} |")
        lines.append(f"| {sc} | 最後の実質 GDP 入÷切（同じ島の中央値） | | {r3(fd[sc]['real'])} | |")
    lines += ["", "## full と同じ 16 組（切 / 入）", "", "| 数え方 | 切 | 入 |", "|---|---|---|"]

    def row(label, g):
        lines.append(f"| {label} | {g(off)} | {g(on)} |")
    row("組の数（found / full）", lambda x: f"{x['n']['found']} / {x['n']['full']}")
    row("参入が「資本家階級の預金が足りない」で止まった島×ターン", lambda x: f"{x['owners_short']:,} / {x['block_turns']:,}")
    row("失業率の平均（37 ターン目から、島×ターンの平均）", lambda x: pc(x["jl_sum"] / x["jl_turns"] if x["jl_turns"] else None))
    row("失業 20% 超えの島×ターン（37 ターン目から。記録だけ）", lambda x: f"{x['over20']:,} / {x['jl_turns']:,}")
    row("崩れの合計", lambda x: f(x["collapse"]))
    row("品切れの島×財×ターン", lambda x: f(x["short"]))
    row("長い品切れ（3 ターン以上、島×財×ターン）", lambda x: f(x["long"]))
    row("GDP の両側の差が 1 を超えた島×ターン（found も含む）", lambda x: f(x["gdp_gap"]))
    row("株主の名簿の壊れ（found も含む）", lambda x: f(x["share_problems"]))
    row("12 か月の物価上昇率の最大（島ごとの値の中央値）", lambda x: pc(med(x["inflation"])))
    lines += ["", f"- 「資本家階級の預金が足りない」の島×ターンの、組ごとの 入÷切 の中央値: {r3(short_ratio)}（{len(both_arms)} 組）",
              f"- 失業率の平均の、組ごとの 入−切 の中央値: {'—' if jobless_gap is None else f'{jobless_gap * 100:+.2f} ポイント'}",
              f"- 島の実質 GDP（最後の 100 ターンの平均）入÷切 の中央値: {r3(g_isl)}（{len(isl)} 島）",
              f"- 最終ターンの人口 入÷切 の中央値: {r3(g_pop)}（{len(pop)} 組）",
              f"- 最終ターンの物価指数 入÷切 の中央値: {r3(price)}（{len(cpis)} 組）",
              f"- 家計の実質の消費の月々の振れ（対数の差の標準偏差）入÷切 の中央値: {r3(med(swing))}（{len(swing)} 島。記録だけ）",
              "", "### 参入が止まったわけ（島×ターン、full 16 組）", "", "| わけ | 切 | 入 |", "|---|---|---|"]
    for k in sorted(set(off["blocks"]) | set(on["blocks"])):
        lines.append(f"| {k} | {off['blocks'].get(k, 0):,} | {on['blocks'].get(k, 0):,} |")
    ev = mk["events"]
    lines += ["", "## 株式市場（入の full 16 組。記録だけ）", "",
              f"- 取引所: 開いた {mk['opened']} 回、閉じた {mk['closed']} 回。取引所のある島×ターン {mk['venue_turns']:,}、動いた島×ターン {mk['open_turns']:,}",
              f"- 最後のターン: 上場企業 {mk['listed_last']} 社（{mk['islands_listed']} / {mk['islands']} 島）、時価総額の合計 {mk['cap_last']:,}",
              f"- 上場 {ev.get('stock_listed', 0)} 回、上場をやめた {ev.get('stock_delisted', 0)} 回",
              f"- 売り買い: 株数 {mk['volume']:,}、代金 {mk['turnover']:,}、手数料 {mk['fees']:,}",
              f"- 公募: 予告 {ev.get('stock_offering_announced', 0)}、全部売れた {ev.get('stock_offered', 0)}、一部売れた {ev.get('stock_offered_part', 0)}、"
              f"取りやめ {ev.get('stock_offering_cancelled', 0)}、売り出せず {ev.get('stock_offering_dropped', 0)}。集まった額 {mk['raised']:,}",
              f"- 株を担保にした借入: 銀行が株を取った額 {mk['seized']:,}（{mk['seized_turns']} 島×ターン）、計画経済に替えるときに消した額 {mk['pledge_write_off']:,}",
              f"- 値段 ÷ 資本家階級の値踏み（5%・25%・中央・75%・95%・最大）: {quantiles(over_owner)}（{len(over_owner)} 点）",
              f"- 値段 ÷ 一般の層の値踏み（同じ）: {quantiles(over_general)}",
              f"- PER（黒字の銘柄。同じ）: {quantiles(pers)}（{len(pers)} 点）",
              f"- 値幅いっぱいの動きが同じ向きに 6 か月以上続いた回数: {len(streaks)}（上げ {sum(1 for s in streaks if s[2] > 0)}、下げ {sum(1 for s in streaks if s[2] < 0)}）。"
              f"いちばん長い続き {max((s[3] for s in streaks), default=0)} か月",
              f"- 株価指数の山からのいちばん大きい下げ（島ごと。同じ分位）: {quantiles(falls)}（{len(falls)} 島）"]
    def share(st):
        w = act[st]
        return w["active_turns"] / w["listed_turns"] if w["listed_turns"] else None

    def sold(st):
        e = act[st]["events"]
        n = e.get("stock_offering_announced", 0)
        return (e.get("stock_offered", 0) + e.get("stock_offered_part", 0)) / n if n else None

    lines += ["", "## 売り買いと公募（入。線 13・14）", "",
              "| 組 | 上場企業のある島×ターン | 売り買いのあった月 | 売買代金が時価総額の 0.1% 以上の月 | 割合 | 公募の予告 | 全部売れた | 一部売れた | 取りやめ | 売れた割合 | 集まった額 |",
              "|---|---|---|---|---|---|---|---|---|---|---|"]
    for st in ("found", "full"):
        w, e = act[st], act[st]["events"]
        lines.append(f"| {st} | {w['listed_turns']:,} | {w['traded_turns']:,} | {w['active_turns']:,} | {r3(share(st))} | "
                     f"{e.get('stock_offering_announced', 0)} | {e.get('stock_offered', 0)} | {e.get('stock_offered_part', 0)} | "
                     f"{e.get('stock_offering_cancelled', 0)} | {r3(sold(st))} | {w['raised']:,} |")
    lines.append("")
    for s in sorted(streaks, key=lambda s: -s[3])[:10]:
        lines.append(f"  - {s[0]} 島:企業 {s[1]} 向き {s[2]} {s[3]} か月（{s[4]} ターン目から、{s[5]} → {s[6]}）")
    for e in (on["examples"] + off["examples"])[:10]:
        lines.append(f"  - 帳簿の例: {e}")

    def v(ok):
        return "hold" if ok is None else ("pass" if ok else "fail")

    def both(fn):
        try:
            return all(fn(fd[sc]) for sc in ("none", "plan"))
        except TypeError:
            return None

    full16 = off["n"]["full"] == 16 and on["n"]["full"] == 16
    all56 = full16 and off["n"]["found"] == 12 and on["n"]["found"] == 12
    result = [
        {"id": "st-complete", "verdict": v(all56),
         "note": f"切 {off['n']} 入 {on['n']}"},
        {"id": "st-books", "verdict": v(on["share_problems"] == 0 and on["gdp_gap"] <= off["gdp_gap"] if all56 else None),
         "note": f"名簿の壊れ 入 {on['share_problems']}、GDP の差 切 {off['gdp_gap']} 入 {on['gdp_gap']}"},
        {"id": "st-owners-short", "verdict": v(short_ratio <= 1.10 if full16 and short_ratio is not None else None),
         "note": f"組ごとの比の中央値 {short_ratio}。合計は切 {off['owners_short']:,} 入 {on['owners_short']:,}"},
        {"id": "st-collapse", "verdict": v(on["collapse"] - off["collapse"] <= 30 if full16 else None),
         "note": f"切 {off['collapse']} 入 {on['collapse']}"},
        {"id": "st-jobless", "verdict": v(jobless_gap <= 0.002 if full16 and jobless_gap is not None else None),
         "note": f"組ごとの差の中央値 {jobless_gap}。20% 超えは切 {off['over20']:,} 入 {on['over20']:,}"},
        {"id": "st-shortage", "verdict": v(on["short"] <= 1.05 * off["short"] if off["short"] and full16 else None),
         "note": f"切 {off['short']:,} 入 {on['short']:,}"},
        {"id": "st-long", "verdict": v(on["long"] <= 1.05 * off["long"] if off["long"] and full16 else None),
         "note": f"切 {off['long']:,} 入 {on['long']:,}"},
        {"id": "st-growth", "verdict": v(None if g_isl is None or g_pop is None or not full16 else g_isl >= 0.98 and g_pop >= 0.98),
         "note": f"島 {g_isl} 人口 {g_pop}"},
        {"id": "st-price", "verdict": v(None if price is None or not full16 else price <= 1.10), "note": f"{price}"},
        {"id": "st-found-unemployment", "verdict": v(both(lambda r: r["on"]["U"] <= r["off"]["U"] + 0.002)),
         "note": json.dumps({sc: [fd[sc]["off"]["U"], fd[sc]["on"]["U"]] for sc in fd})},
        {"id": "st-found-deficit", "verdict": v(both(lambda r: r["on"]["D"] <= r["off"]["D"] + 0.005)),
         "note": json.dumps({sc: [fd[sc]["off"]["D"], fd[sc]["on"]["D"]] for sc in fd})},
        {"id": "st-found-gdp", "verdict": v(both(lambda r: r["real"] >= 0.98)),
         "note": json.dumps({sc: fd[sc]["real"] for sc in fd})},
        {"id": "st-trading", "verdict": v(None if not all56 or share("found") is None or share("full") is None
                                          else share("found") >= 0.8 and share("full") >= 0.8),
         "note": f"found {share('found')} full {share('full')}"},
        {"id": "st-offering", "verdict": v(None if not all56 or sold("found") is None or sold("full") is None
                                           else sold("found") > 0.27 and sold("full") > 0.36),
         "note": f"found {sold('found')} full {sold('full')}"},
    ]
    os.makedirs(a.out, exist_ok=True)
    open(os.path.join(a.out, "table.md"), "w", encoding="utf-8").write("\n".join(lines) + "\n")
    json.dump({"lines": result}, open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8"), ensure_ascii=False)


if __name__ == "__main__":
    main()
