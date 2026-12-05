"""lighter-1206 の集計: 港のない島のはしけ（on）を今の既定（off）と並べ、合格線（tally.json・README と同じ文）を判定する。元は merchant-buy-1206 の集計。

noport の組（港を取り除いた島）は、取り除いた島ごとに同じ組・同じ島どうしで比べる。full の 16 組は前の測りと同じ
数え（品切れ・長い品切れ・同じ島どうしの実質 GDP の比の中央値・人口・物価・崩れ）。"""

import argparse
import json
import os
import re
import statistics

NAME = re.compile(r"^lt2-(?P<arm>off|on)-(?P<set>noport|full)-(?P<scenario>plan|small)-s(?P<seed>[0-9]+)$")
ARMS = ("off", "on")
CAPACITY = 10_000  # trade.lighter.capacity（10 トン）の 1000 分の 1 トン
# noport_rows の列: [ターン, 港の有無, 失業, GDP, 物価, 輸入, 運んでいる重さ, 浜で待つ重さ, 経済の形]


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
    return {"island": {k: statistics.mean(v) for k, v in isl.items()}, "pop": pop, "cpi": cpi / n if n else None}


def noport(dd):
    """港を取り除いた島ごと: 輸入の合計、61〜120 ターンの実質 GDP の平均、13〜120 ターンの失業の平均、
    最後のターンの浜で待つ重さ、運んだ荷の最大、港が戻ったか。"""
    out = {}
    for k, rows in dd.get("noport_rows", {}).items():
        rows = sorted(rows, key=lambda r: r[0])
        if len(rows) < 60:
            continue
        tail = [r for r in rows if r[0] > 60]
        real = [r[3] * 100 / r[4] for r in tail if r[4]]
        out[k] = {
            "imports": sum(r[5] for r in rows),
            "real": statistics.mean(real) if real else None,
            "U": statistics.mean(r[2] for r in rows if r[0] > 12),
            "beach_last": rows[-1][7],
            "moving_max": max(r[6] for r in rows),
            "port_back": next((r[0] for r in rows if r[1]), None),
        }
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest")
    ap.add_argument("--out")
    a = ap.parse_args()
    man = json.load(open(a.manifest, encoding="utf-8"))
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(a.manifest))
    acc = {arm: {"n": {"noport": 0, "full": 0}, "collapse_full": 0, "collapse_noport": 0, "short": 0,
                 "long_all": 0, "neg": 0, "isl_spikes": 0} for arm in ARMS}
    runs, nps = {}, {}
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
        if st == "noport":
            nps[(arm, m["scenario"], m["seed"])] = noport(d["dflt"])
            x["collapse_noport"] += collapse_total(d.get("summary"))
            continue
        x["collapse_full"] += collapse_total(d.get("summary"))
        s = d["dflt"]["short"]
        x["short"] += sum(s["turns"].values())
        x["long_all"] += sum(s["long_turns"].values())
        x["neg"] += d["dflt"].get("gdp_watch", {}).get("negative", 0)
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

    # noport: 同じ組・同じ島どうし
    imp, real, du, beach, back = [], [], [], [], {"off": 0, "on": 0}
    moved = {}
    n_islands = {"off": 0, "on": 0}
    for (arm, sc, sd), r in nps.items():
        n_islands[arm] += len(r)
        back[arm] += sum(1 for v in r.values() if v["port_back"] is not None)
        if arm == "on":
            moved[sc] = moved.get(sc, 0) + sum(v["moving_max"] for v in r.values())
            beach += [v["beach_last"] for v in r.values()]
        o = nps.get(("off", sc, sd))
        if arm != "on" or o is None:
            continue
        for k, v in r.items():
            w = o.get(k)
            if w is None:
                continue
            if w["imports"] > 0:
                imp.append(v["imports"] / w["imports"])
            if v["real"] and w["real"]:
                real.append(v["real"] / w["real"])
            du.append(v["U"] - w["U"])
    off, bd = acc["off"], acc["on"]

    def f(n):
        return f"{n:,.0f}"

    def r3(v):
        return "—" if v is None else f"{v:.3f}"

    lines = ["## 港を取り除いた島（noport: plan・small × 種 1〜4、120 ターン。同じ組・同じ島どうし）", "",
             f"- 港を取り除いた島の数（切 / 入）: {n_islands['off']} / {n_islands['on']}",
             f"- 輸入の合計 入÷切 の中央値: {r3(med(imp))}（{len(imp)} 島）",
             f"- 実質 GDP（61〜120 ターンの平均）入÷切 の中央値: {r3(med(real))}（{len(real)} 島）",
             f"- 失業（13〜120 ターンの平均）入−切 の中央値: {'—' if not du else f'{med(du) * 100:+.2f} ポイント'}",
             f"- 入で運んだ荷の重さの最大の合計（場面ごと、1000 分の 1 トン）: {json.dumps(moved)}",
             f"- 最後のターンに浜で待つ重さ（入、1000 分の 1 トン）: 最大 {max(beach) if beach else '—'}",
             f"- 港が戻った島（参考、切 / 入）: {back['off']} / {back['on']}",
             f"- 崩れの合計（noport、参考、切 / 入）: {off['collapse_noport']} / {bd['collapse_noport']}",
             "", "## full と同じ 16 組（切 / 入）", "", "| 数え方 | 切 | 入 |", "|---|---|---|"]

    def row(label, g):
        lines.append(f"| {label} | {g(off)} | {g(bd)} |")
    row("組の数（noport / full）", lambda x: f"{x['n']['noport']} / {x['n']['full']}")
    row("崩れの合計（full 16 組）", lambda x: f(x["collapse_full"]))
    row("品切れの島×財×ターン", lambda x: f(x["short"]))
    row("長い品切れ（3 ターン以上、島×財×ターン）", lambda x: f(x["long_all"]))
    row("名目 GDP がマイナスの島×ターン（151 以降、参考）", lambda x: f(x["neg"]))
    row("島の値段が 13 ターン目の 100 倍を超えた島×財（参考）", lambda x: f(x["isl_spikes"]))
    lines += ["", f"- 島の実質 GDP（最後の 100 ターンの平均）入÷切 の中央値: {r3(g_isl)}（{len(isl)} 島）",
              f"- 最終ターンの人口 入÷切 の中央値: {r3(g_pop)}（{len(pop)} 組）",
              f"- 最終ターンの物価指数 入÷切 の中央値: {r3(price)}（{len(cpis)} 組）"]

    def v(ok):
        return "hold" if ok is None else ("pass" if ok else "fail")

    np12 = off["n"]["noport"] == 8 and bd["n"]["noport"] == 8
    full16 = off["n"]["full"] == 16 and bd["n"]["full"] == 16
    result = [
        {"id": "lt-landed", "verdict": v(None if not np12 or not imp else
                                         med(imp) > 1.0 and all(moved.get(sc, 0) > 0 for sc in ("plan", "small"))),
         "note": json.dumps({"imports": med(imp), "moved": moved})},
        {"id": "lt-beach", "verdict": v(None if not beach else max(beach) <= 3 * CAPACITY), "note": f"最大 {max(beach) if beach else None}"},
        {"id": "lt-noport-gdp", "verdict": v(None if not real else med(real) >= 0.99), "note": f"{med(real)}"},
        {"id": "lt-noport-unemployment", "verdict": v(None if not du else med(du) <= 0.005), "note": f"{med(du)}"},
        {"id": "lt-shortage", "verdict": v(bd["short"] <= 1.05 * off["short"] if off["short"] and full16 else None),
         "note": f"切 {off['short']:,} 入 {bd['short']:,}"},
        {"id": "lt-long", "verdict": v(bd["long_all"] <= 1.05 * off["long_all"] if off["long_all"] and full16 else None),
         "note": f"切 {off['long_all']:,} 入 {bd['long_all']:,}"},
        {"id": "lt-growth", "verdict": v(None if g_isl is None or g_pop is None else g_isl >= 0.98 and g_pop >= 0.98),
         "note": f"島 {g_isl} 人口 {g_pop}"},
        {"id": "lt-price", "verdict": v(None if price is None else 0.90 <= price <= 1.10), "note": f"{price}"},
        {"id": "lt-collapse", "verdict": v(bd["collapse_full"] - off["collapse_full"] <= 30 if full16 else None),
         "note": f"切 {off['collapse_full']} 入 {bd['collapse_full']}"},
    ]
    # lighter2-1206: full は 1 回目で切と入が完全に一致した（港の無い島が無い）ので組に入れず、noport の 4 本だけ
    result = [r for r in result if r["id"] in ("lt-landed", "lt-beach", "lt-noport-gdp", "lt-noport-unemployment")]
    os.makedirs(a.out, exist_ok=True)
    open(os.path.join(a.out, "table.md"), "w", encoding="utf-8").write("\n".join(lines) + "\n")
    json.dump({"lines": result}, open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8"), ensure_ascii=False)


if __name__ == "__main__":
    main()
