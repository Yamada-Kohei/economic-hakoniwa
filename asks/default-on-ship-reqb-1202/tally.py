"""default-on-ship-reqb-1202 の集計: 海運の再参入（ship）・要望 B（reqb）・両方（both）を、切（off）と並べ、
合格線（tally.json・README と同じ文）を判定する。"""

import argparse
import json
import os
import re
import statistics

NAME = re.compile(
    r"^do-(?P<arm>off|ship|reqb|both)-(?P<set>long|full)-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$"
)
ARMS = ("off", "ship", "reqb", "both")
CLOTHING = "clothing"
MIN_FAILURES = 3  # 切の長い 6 組で海運の会社の倒れがこれより少なければ、効く場面が出ていないので保留


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def totals(rows):
    """ターンごとに経済の形を足し合わせる。"""
    by = {}
    for r in rows:
        t = by.setdefault(r["turn"], {"population": 0, "real_gdp": 0.0, "cpi_sum": 0.0, "islands": 0, "port_no_firm": 0})
        for k in t:
            t[k] += r[k]
    return by


def window(by, key, lo, hi):
    vals = [t[key] for turn, t in by.items() if lo <= turn <= hi]
    return statistics.mean(vals) if vals else 0.0


def collapse_total(summary):
    c = (summary or {}).get("collapse") or {}
    return sum(c.get("counts", {}).values())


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
            if p.endswith(".dflt.json"):
                out["dflt"] = load(base, p)
            elif p.endswith(".json"):
                out["summary"] = load(base, p)
        data[name] = out

    # 組ごとの数字（arm × set の合計）
    acc = {
        arm: {
            "n": {"long": 0, "full": 0},
            "collapse_full": 0,
            "gdp": {"long": 0.0, "full": 0.0},
            "pop": {"long": 0, "full": 0},
            "short_turns": 0,
            "clothing_events": 0,
            "clothing_long_turns": 0,
            "other_long_turns": 0,
            "failures": 0,
            "port_island_turns": 0,
            "port_no_firm_long": 0,
            "port_no_firm_full": 0,
            "carried_long": 0,
            "freight_long": 0,
            "events": {},
        }
        for arm in ARMS
    }
    cpi = {arm: {} for arm in ARMS}  # arm -> {(scenario, seed): 最終ターンの物価指数の島の平均}
    for name in sorted(data):
        m = NAME.match(name)
        d = data[name]
        if not m or "dflt" not in d:
            continue
        arm, st = m["arm"], m["set"]
        x = acc[arm]
        dd = d["dflt"]
        x["n"][st] += 1
        if st == "full":
            x["collapse_full"] += collapse_total(d.get("summary"))
        by = totals(dd["rows"])
        last = max(by)
        x["gdp"][st] += window(by, "real_gdp", last - 100, last)
        x["pop"][st] += by[last]["population"]
        if st == "full" and by[last]["islands"]:
            cpi[arm][(m["scenario"], m["seed"])] = by[last]["cpi_sum"] / by[last]["islands"]
        s = dd["short"]
        x["short_turns"] += sum(s["turns"].values())
        x["clothing_events"] += s["long_events"].get("clothing", 0)
        x["clothing_long_turns"] += s["long_turns"].get("clothing", 0)
        x["other_long_turns"] += sum(v for g, v in s["long_turns"].items() if g != "clothing")
        sh = dd["ship"]
        if st == "long":
            x["failures"] += len(sh["failures"])
            x["port_island_turns"] += sh["port_island_turns"]
            x["port_no_firm_long"] += sh["port_no_firm_turns"]
            x["carried_long"] += sh["carried"]
            x["freight_long"] += sh["freight_paid"]
        else:
            x["port_no_firm_full"] += sh["port_no_firm_turns"]
        for k, v in sh["events"].items():
            x["events"][k] = x["events"].get(k, 0) + v

    def fmt(n):
        return f"{n:,.0f}"

    lines = ["## 組ごとの合計（長い = plan 種 17〜22 の 1200 ターン、full = full と同じ 16 組）", ""]
    lines.append("| 数え方 | 切 | 海運の再参入だけ | 要望 B だけ | 両方 |")
    lines.append("|---|---|---|---|---|")

    def row(label, getter):
        lines.append(f"| {label} | " + " | ".join(getter(acc[arm]) for arm in ARMS) + " |")

    row("組の数（長い / full）", lambda x: f"{x['n']['long']} / {x['n']['full']}")
    row("崩れの合計（full 16 組）", lambda x: fmt(x["collapse_full"]))
    row("実質 GDP 後半 100 ターン平均の合計（長い）", lambda x: fmt(x["gdp"]["long"]))
    row("人口 最終ターンの合計（長い）", lambda x: fmt(x["pop"]["long"]))
    row("実質 GDP 後半 100 ターン平均の合計（full）", lambda x: fmt(x["gdp"]["full"]))
    row("人口 最終ターンの合計（full）", lambda x: fmt(x["pop"]["full"]))
    row("海運の会社の倒れ（長い 6 組、151 ターン以降でなく全期間）", lambda x: fmt(x["failures"]))
    row("港があって海運の会社が無い島×ターン（長い、151 ターン以降）", lambda x: fmt(x["port_no_firm_long"]))
    row("港のある島×ターン（長い、151 ターン以降）", lambda x: fmt(x["port_island_turns"]))
    row("地元の海運が運んだ量の合計（長い）", lambda x: fmt(x["carried_long"]))
    row("他国・借りの船に払った運賃の合計（長い）", lambda x: fmt(x["freight_long"]))
    row("港があって海運の会社が無い島×ターン（full、151 ターン以降）", lambda x: fmt(x["port_no_firm_full"]))
    row("品切れの島×財×ターン（全組）", lambda x: fmt(x["short_turns"]))
    row("衣料の長い品切れ（3 ターン目に達した回数、全組）", lambda x: fmt(x["clothing_events"]))
    row("衣料の長い品切れ（3 ターン以上続いた島×ターン、全組）", lambda x: fmt(x["clothing_long_turns"]))
    row("衣料以外の長い品切れ（島×財×ターン、全組）", lambda x: fmt(x["other_long_turns"]))
    ev_keys = sorted({k for arm in ARMS for k in acc[arm]["events"]})
    for k in ev_keys:
        row(f"再参入の記録 {k}（全組）", lambda x, k=k: fmt(x["events"].get(k, 0)))

    def ratio_median(arm):
        rs = [cpi[arm][k] / cpi["off"][k] for k in sorted(cpi[arm]) if k in cpi["off"] and cpi["off"][k]]
        return statistics.median(rs) if rs else None, len(rs)

    lines += ["", "## 物価（full 16 組、最終ターンの物価指数の島の平均。組ごとの 入 ÷ 切 の中央値）", ""]
    price = {}
    for arm in ("ship", "reqb", "both"):
        med, n = ratio_median(arm)
        price[arm] = (med, n)
        lines.append(f"- {arm}: {'—' if med is None else f'{med:.3f}'}（{n} 組）")

    off = acc["off"]

    def growth_ok(arm):
        x = acc[arm]
        if not (off["gdp"]["long"] and off["pop"]["long"] and off["gdp"]["full"] and off["pop"]["full"]):
            return None
        return all(
            x[k][st] >= 0.98 * off[k][st] for k in ("gdp", "pop") for st in ("long", "full")
        )

    def verdict(ok):
        return "hold" if ok is None else ("pass" if ok else "fail")

    result = []
    # 海運の再参入
    ship = acc["ship"]
    if off["failures"] < MIN_FAILURES:
        ret = None
    else:
        ret = ship["port_no_firm_long"] <= 0.8 * off["port_no_firm_long"]
    result.append({"id": "ship-return", "verdict": verdict(ret),
                   "note": f"港があって会社の無い島×ターン 切 {off['port_no_firm_long']:,} 入 {ship['port_no_firm_long']:,}（切の倒れ {off['failures']} 件）"})
    result.append({"id": "ship-carried", "verdict": verdict(ship["carried_long"] >= 0.98 * off["carried_long"] if off["carried_long"] else None),
                   "note": f"運んだ量 切 {off['carried_long']:,} 入 {ship['carried_long']:,}"})
    result.append({"id": "ship-growth", "verdict": verdict(growth_ok("ship")),
                   "note": f"実質 GDP（長い）切 {off['gdp']['long']:,.0f} 入 {ship['gdp']['long']:,.0f}、人口（長い）切 {off['pop']['long']:,} 入 {ship['pop']['long']:,}"})
    result.append({"id": "ship-collapse", "verdict": verdict(ship["collapse_full"] - off["collapse_full"] <= 30 if off["n"]["full"] == 16 and ship["n"]["full"] == 16 else None),
                   "note": f"切 {off['collapse_full']} 入 {ship['collapse_full']}"})
    # 要望 B
    rq = acc["reqb"]
    result.append({"id": "reqb-clothing", "verdict": verdict(rq["clothing_events"] < off["clothing_events"] and rq["clothing_long_turns"] < off["clothing_long_turns"] if off["clothing_events"] else None),
                   "note": f"回数 切 {off['clothing_events']} 入 {rq['clothing_events']}、島×ターン 切 {off['clothing_long_turns']} 入 {rq['clothing_long_turns']}"})
    result.append({"id": "reqb-shortage", "verdict": verdict(rq["short_turns"] <= off["short_turns"] if off["short_turns"] else None),
                   "note": f"品切れの島×財×ターン 切 {off['short_turns']:,} 入 {rq['short_turns']:,}"})
    result.append({"id": "reqb-others", "verdict": verdict(rq["other_long_turns"] <= 1.1 * off["other_long_turns"] if off["other_long_turns"] else None),
                   "note": f"衣料以外の長い品切れ 切 {off['other_long_turns']:,} 入 {rq['other_long_turns']:,}"})
    med = price["reqb"][0]
    result.append({"id": "reqb-price", "verdict": verdict(med <= 1.10 if med is not None else None),
                   "note": f"物価指数の 入÷切 の中央値 {'—' if med is None else f'{med:.3f}'}"})
    result.append({"id": "reqb-growth", "verdict": verdict(growth_ok("reqb")),
                   "note": f"実質 GDP（長い）切 {off['gdp']['long']:,.0f} 入 {rq['gdp']['long']:,.0f}、実質 GDP（full）切 {off['gdp']['full']:,.0f} 入 {rq['gdp']['full']:,.0f}"})
    result.append({"id": "reqb-collapse", "verdict": verdict(rq["collapse_full"] - off["collapse_full"] <= 30 if off["n"]["full"] == 16 and rq["n"]["full"] == 16 else None),
                   "note": f"切 {off['collapse_full']} 入 {rq['collapse_full']}"})
    # 両方
    bt = acc["both"]
    result.append({"id": "both-growth", "verdict": verdict(growth_ok("both")),
                   "note": f"実質 GDP（長い）切 {off['gdp']['long']:,.0f} 両方 {bt['gdp']['long']:,.0f}、実質 GDP（full）切 {off['gdp']['full']:,.0f} 両方 {bt['gdp']['full']:,.0f}"})
    result.append({"id": "both-collapse", "verdict": verdict(bt["collapse_full"] - off["collapse_full"] <= 30 if off["n"]["full"] == 16 and bt["n"]["full"] == 16 else None),
                   "note": f"切 {off['collapse_full']} 両方 {bt['collapse_full']}"})

    os.makedirs(a.out, exist_ok=True)
    open(os.path.join(a.out, "table.md"), "w", encoding="utf-8").write("\n".join(lines) + "\n")
    json.dump({"lines": result}, open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8"), ensure_ascii=False)


if __name__ == "__main__":
    main()
