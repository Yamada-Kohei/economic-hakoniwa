"""w333b-1207 の集計（W-333、買いだけの気配に国営の独立採算の施設の買いを数えない market.quote_without_state_firms）。
w330-ship-bid-1205 の集計の写しで、線 8（中央銀行の国債の持ち高が名目 GDP の 120 か月分を超えた島×ターン）を足した。

実質 GDP は合計では見ない（物価指数の跳ねた島 1 つ・組 1 つで合計が壊れる）。同じ組・同じ島どうしの、最後の
100 ターンの平均の 入÷切 の中央値で見る。合計は参考の列に残す。"""

import argparse
import json
import os
import re
import statistics

NAME = re.compile(r"^sb-(?P<arm>off|on)-(?P<set>long|full)-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest")
    ap.add_argument("--out")
    a = ap.parse_args()
    man = json.load(open(a.manifest, encoding="utf-8"))
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(a.manifest))
    acc = {arm: {"n": {"long": 0, "full": 0}, "collapse_full": 0, "short": 0, "long_all": 0,
                 "cloth_ev": 0, "cloth_long": 0, "sum": {"long": 0.0, "full": 0.0},
                 "neg": 0, "isl_turns": 0, "spikes": 0, "isl_spikes": 0, "isl_spikes10": 0,
                 "ratchets": 0, "ratchet_long": 0, "ship_ratchets": 0, "cb_heavy": 0, "cb_peak": 0.0} for arm in ARMS}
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
        gw = d["dflt"].get("gdp_watch", {})
        x["neg"] += gw.get("negative", 0)
        x["isl_turns"] += gw.get("island_turns", 0)
        x["cb_heavy"] += gw.get("cb_heavy", 0)
        x["cb_peak"] = max(x["cb_peak"], gw.get("cb_peak", 0.0))
        pw = d["dflt"].get("price_watch", {})
        x["spikes"] += sum(
            1 for k, (_, peak) in pw.get("peak", {}).items()
            if pw["first"].get(k) and peak > 100 * pw["first"][k][1]
        )
        iw = d["dflt"].get("island_watch", {})
        for k, (_, peak) in iw.get("peak", {}).items():
            first = iw["first"].get(k)
            if first and first[1] > 0:
                x["isl_spikes"] += peak > 100 * first[1]
                x["isl_spikes10"] += peak > 10 * first[1]
        rt = d["dflt"].get("ratchets", {})
        x["ratchets"] += len(rt)
        x["ship_ratchets"] += sum(1 for k in rt if k.endswith(":transport_ship"))
        x["ratchet_long"] += sum(v[1] for v in rt.values())
        r = per_run(d["dflt"])
        x["sum"][st] += r["real_sum"]
        runs[(arm, st, m["scenario"], m["seed"])] = r

    def pairs(st):
        out = []
        for (arm, s, sc, sd), r in sorted(runs.items()):
            if arm == "on" and s == st and ("off", s, sc, sd) in runs:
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

    off, bd = acc["off"], acc["on"]

    def f(n):
        return f"{n:,.0f}"

    lines = ["## 組ごとの合計（長い = plan 種 17〜19・small 種 1〜3 の 1200 ターン、full = full と同じ 16 組）", "",
             "| 数え方 | 切 | 入（国営の施設を気配に数えない） |", "|---|---|---|"]
    def row(label, g):
        lines.append(f"| {label} | {g(off)} | {g(bd)} |")
    row("組の数（長い / full）", lambda x: f"{x['n']['long']} / {x['n']['full']}")
    row("崩れの合計（full 16 組）", lambda x: f(x["collapse_full"]))
    row("品切れの島×財×ターン（全組）", lambda x: f(x["short"]))
    row("長い品切れ（3 ターン以上、島×財×ターン、全組）", lambda x: f(x["long_all"]))
    row("名目 GDP がマイナスの島×ターン（151 以降）", lambda x: f(x["neg"]))
    row("約定 0・売り 0 で 1 か月 9% 以上の上がりが 12 か月以上続いた島×財（全組）", lambda x: f(x["ratchets"]))
    row("そのうち輸送船（参考）", lambda x: f(x["ship_ratchets"]))
    row("その続きの月数の合計（参考）", lambda x: f(x["ratchet_long"]))
    row("中央銀行の国債が名目 GDP の 120 か月分を超えた島×ターン（151 以降、全組）", lambda x: f(x["cb_heavy"]))
    row("中央銀行の国債 ÷ 名目 GDP（月）の最大（参考）", lambda x: f"{x['cb_peak']:,.1f}")
    row("島の値段が 13 ターン目の 100 倍を超えた島×財（全組）", lambda x: f(x["isl_spikes"]))
    row("島の値段が 13 ターン目の 10 倍を超えた島×財（参考）", lambda x: f(x["isl_spikes10"]))
    row("圏の値段が最初の 100 倍を超えた圏×財（参考）", lambda x: f(x["spikes"]))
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
        {"id": "qr-ratchet", "verdict": v(bd["ratchets"] <= off["ratchets"] if off["ratchets"] else None),
         "note": f"切 {off['ratchets']} 入 {bd['ratchets']}（輸送船 {off['ship_ratchets']} → {bd['ship_ratchets']}）"},
        {"id": "qr-spikes", "verdict": v(bd["isl_spikes"] <= off["isl_spikes"] if off["isl_spikes"] else None),
         "note": f"切 {off['isl_spikes']} 入 {bd['isl_spikes']}"},
        {"id": "qr-negative-gdp", "verdict": v((bd["neg"] <= off["neg"] * 1.3 or bd["neg"] - off["neg"] <= 30) if off["isl_turns"] else None),
         "note": f"切 {off['neg']:,} 入 {bd['neg']:,}"},
        {"id": "qr-shortage", "verdict": v(bd["short"] <= 1.05 * off["short"] if off["short"] else None),
         "note": f"切 {off['short']:,} 入 {bd['short']:,}"},
        {"id": "qr-long", "verdict": v(bd["long_all"] <= 1.05 * off["long_all"] if off["long_all"] else None),
         "note": f"切 {off['long_all']:,} 入 {bd['long_all']:,}"},
        {"id": "qr-growth", "verdict": v(g_ok), "note": json.dumps(growth)},
        {"id": "qr-collapse", "verdict": v(bd["collapse_full"] - off["collapse_full"] <= 30 if full16 else None),
         "note": f"切 {off['collapse_full']} 入 {bd['collapse_full']}"},
        {"id": "qr-cb", "verdict": v(bd["cb_heavy"] <= off["cb_heavy"] if off["cb_heavy"] else None),
         "note": f"切 {off['cb_heavy']:,} 入 {bd['cb_heavy']:,}（最大の倍率 切 {off['cb_peak']:,.1f} 入 {bd['cb_peak']:,.1f}）"},
    ]
    os.makedirs(a.out, exist_ok=True)
    open(os.path.join(a.out, "table.md"), "w", encoding="utf-8").write("\n".join(lines) + "\n")
    json.dump({"lines": result}, open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8"), ensure_ascii=False)


if __name__ == "__main__":
    main()
