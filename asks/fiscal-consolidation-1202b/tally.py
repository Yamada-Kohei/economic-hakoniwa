"""fiscal-consolidation-1202b の集計: 物価の膨らみ・返す力の比・税率・実質 GDP・人口・崩れを切／入で
並べ、合格線（tally.json）を判定する。"""

import argparse
import json
import os
import re
import statistics

NAME = re.compile(r"^fc-(?P<arm>off|on)-(?P<set>long|full)-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
MID, END = 600, 1200


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def table(fiscal):
    """{turn: {island: row(dict)}}"""
    fields = fiscal["fields"]
    by = {}
    for r in fiscal["rows"]:
        d = dict(zip(fields, r))
        by.setdefault(d["turn"], {})[d["island"]] = d
    return by


def stats_of(by):
    last = max(by)
    mid = MID if MID in by else min(by, key=lambda t: abs(t - last / 2))
    growth, worst = [], 0.0
    over10 = 0
    for iid, d in by[last].items():
        m = by[mid].get(iid)
        if not m or not m["cpi"] or not d["cpi"]:
            continue
        g = d["cpi"] / m["cpi"]
        worst = max(worst, d["cpi"])
        if g > 10:
            over10 += 1
        if d["economy"] in ("market", "mixed"):
            growth.append(g)
    heavy = sum(1 for t in by.values() for d in t.values() if (d["burden"] or 0) > 1)
    peak = max((d["burden"] or 0) for t in by.values() for d in t.values())
    late = [t for t in by if last - 100 <= t <= last]
    # 実質 GDP は島ごとに後半 100 ターンの中央値を足す（GDP が 1 ターンだけ数百倍に跳ねる島があり、
    # 平均だと 1 島で組の合計が 20 倍になった。fiscal-consolidation-1202）
    per = {}
    for t in late:
        for iid, d in by[t].items():
            if d["cpi"]:
                per.setdefault(iid, []).append(d["gdp"] * 100.0 / d["cpi"])
    real_by = {iid: statistics.median(v) for iid, v in per.items()}
    base = {iid: d["gdp"] * 100.0 / d["cpi"] for iid, d in by[mid].items() if d["cpi"]}
    real = sum(real_by.values())
    jobs = [d["unemployment"] for t in late for d in by[t].values() if d["economy"] in ("market", "mixed")]
    pop = sum(d["population"] for d in by[last].values())
    free = [d for d in by[last].values() if d["economy"] in ("market", "mixed")]
    tax_c = statistics.mean(d["consumption_tax"] for d in free) if free else 0
    tax_i = statistics.mean(d["income_tax"] for d in free) if free else 0
    yl = [d["yield"] for t in late for d in by[t].values() if d["economy"] in ("market", "mixed")]
    raised = sum(1 for d in free if d["consumption_tax"] > 5 or d["income_tax"] > 10)
    return {
        "last": last, "mid": mid, "over10": over10,
        "median": statistics.median(growth) if growth else 1.0, "worst": worst,
        "heavy": heavy, "peak": peak, "real": real, "pop": pop,
        "tax_c": tax_c, "tax_i": tax_i, "raised": raised, "free": len(free),
        "yield": statistics.mean(yl) if yl else 0,
        "jobs": statistics.mean(jobs) if jobs else 0,
        "real_by": real_by,
        "base": base,
        "jobs20": sum(1 for u in jobs if u > 0.2) / len(jobs) if jobs else 0,
    }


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
            if p.endswith(".fiscal.json"):
                out["fiscal"] = load(base, p)
            elif p.endswith(".json"):
                out["summary"] = load(base, p)
        data[name] = out

    collapse = {"off": 0, "on": 0}
    for name, d in data.items():
        m = NAME.match(name)
        if m and m["set"] == "full":
            c = (d.get("summary") or {}).get("collapse") or {}
            collapse[m["arm"]] += sum(c.get("counts", {}).values())

    lines = ["## 長い遊び（1200 ターン）切 → 入", ""]
    lines.append("| 組 | 物価 T600→T1200 で 10 倍超の島 | 市場・混合の物価の伸びの中央値 | 一番高い物価指数 T1200 | 返す力の比 1 超（島×10 ターン） | 比の最大 | 市場・混合の短い利回り（後半の平均） | 消費税・所得税の平均 T1200 | 税を上げた島 | 実質 GDP（後半 100 ターン、島ごとの中央値の和） | 人口 T1200 | 市場・混合の失業率（後半の平均、20% 超の割合） |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|---|---|")
    tot = {arm: {"over10": 0, "heavy": 0, "real": 0.0, "pop": 0} for arm in ("off", "on")}
    jobs = {"off": [], "on": []}
    skipped = []
    median_ok, pairs = [], 0
    for name in sorted(data):
        m = NAME.match(name)
        if not m or m["arm"] != "off" or m["set"] != "long":
            continue
        on = name.replace("fc-off-", "fc-on-", 1)
        if "fiscal" not in data[name] or "fiscal" not in data.get(on, {}):
            continue
        pairs += 1
        so, sn = stats_of(table(data[name]["fiscal"])), stats_of(table(data[on]["fiscal"]))
        # GDP の数えが跳ねた島（後半の実質 GDP が T600 の 10 倍を超えた島。どちらかの側で）は両側から除く
        jumped = {
            iid for st in (so, sn) for iid, v in st["real_by"].items()
            if st["base"].get(iid) and v > 10 * st["base"][iid]
        }
        for st in (so, sn):
            st["real"] = sum(v for iid, v in st["real_by"].items() if iid not in jumped)
        if jumped:
            skipped.append(f"{m['scenario']}-s{m['seed']}: 島 {sorted(jumped)}")
        for arm, s in (("off", so), ("on", sn)):
            for k in tot[arm]:
                tot[arm][k] += s[k]
        median_ok.append(sn["median"] <= so["median"])
        jobs["off"].append(so["jobs"])
        jobs["on"].append(sn["jobs"])
        key = f"{m['scenario']}-s{m['seed']}"
        lines.append(
            f"| {key} | {so['over10']} → {sn['over10']} | {so['median']:.2f} → {sn['median']:.2f} | "
            f"{so['worst']:,.0f} → {sn['worst']:,.0f} | {so['heavy']} → {sn['heavy']} | "
            f"{so['peak']:.2f} → {sn['peak']:.2f} | {so['yield']:.3f} → {sn['yield']:.3f} | "
            f"{so['tax_c']:.1f}%・{so['tax_i']:.1f}% → {sn['tax_c']:.1f}%・{sn['tax_i']:.1f}% | "
            f"{so['raised']}/{so['free']} → {sn['raised']}/{sn['free']} | "
            f"{so['real']:,.0f} → {sn['real']:,.0f} | {so['pop']:,} → {sn['pop']:,} | "
            f"{so['jobs']:.3f}（{so['jobs20']:.0%}）→ {sn['jobs']:.3f}（{sn['jobs20']:.0%}） |"
        )
    lines += ["", "実質 GDP から除いた島（GDP の数えが跳ねた島。後半が T600 の 10 倍超）: " + ("、".join(skipped) or "なし")]
    lines += ["", f"崩れの数の合計（full 16 組）: 切 {collapse['off']}、入 {collapse['on']}", ""]

    lines += ["## full の組（切 → 入）", "", "| 組 | 崩れ | 返す力の比 1 超 | 比の最大 | 実質 GDP（後半 100 ターン） | 人口 |", "|---|---|---|---|---|---|"]
    for name in sorted(data):
        m = NAME.match(name)
        if not m or m["arm"] != "off" or m["set"] != "full":
            continue
        on = name.replace("fc-off-", "fc-on-", 1)
        if "fiscal" not in data[name] or "fiscal" not in data.get(on, {}):
            continue
        co = sum(((data[name].get("summary") or {}).get("collapse") or {}).get("counts", {}).values())
        cn = sum(((data[on].get("summary") or {}).get("collapse") or {}).get("counts", {}).values())
        so, sn = stats_of(table(data[name]["fiscal"])), stats_of(table(data[on]["fiscal"]))
        lines.append(f"| {m['scenario']}-s{m['seed']} | {co} → {cn} | {so['heavy']} → {sn['heavy']} | {so['peak']:.2f} → {sn['peak']:.2f} | {so['real']:,.0f} → {sn['real']:,.0f} | {so['pop']:,} → {sn['pop']:,} |")

    def half(off, on):
        return on == 0 if off == 0 else on <= off / 2

    o, n = tot["off"], tot["on"]
    full_pairs = pairs == 6
    result = [
        {"id": "price-10x", "verdict": "hold" if not full_pairs else ("pass" if half(o["over10"], n["over10"]) else "fail"),
         "note": f"切 {o['over10']} 島、入 {n['over10']} 島（{pairs} 組）"},
        {"id": "price-median", "verdict": "hold" if not full_pairs else ("pass" if sum(median_ok) >= 5 else "fail"),
         "note": f"入が切以下の組 {sum(median_ok)}/{pairs}"},
        {"id": "burden", "verdict": "hold" if not full_pairs else ("pass" if half(o["heavy"], n["heavy"]) else "fail"),
         "note": f"切 {o['heavy']}、入 {n['heavy']}"},
        {"id": "growth", "verdict": "hold" if not full_pairs else ("pass" if n["real"] >= 0.98 * o["real"] and n["pop"] >= 0.98 * o["pop"] else "fail"),
         "note": f"実質 GDP 切 {o['real']:,.0f} 入 {n['real']:,.0f}（{n['real'] / o['real'] if o['real'] else 0:.3f}）、人口 切 {o['pop']:,} 入 {n['pop']:,}（{n['pop'] / o['pop'] if o['pop'] else 0:.3f}）"},
        {"id": "jobs", "verdict": "hold" if not full_pairs else ("pass" if statistics.mean(jobs["on"]) <= statistics.mean(jobs["off"]) + 0.02 else "fail"),
         "note": f"切 {statistics.mean(jobs['off']) if jobs['off'] else 0:.3f} 入 {statistics.mean(jobs['on']) if jobs['on'] else 0:.3f}"},
        {"id": "collapse", "verdict": "pass" if collapse["on"] - collapse["off"] <= 30 else "fail",
         "note": f"切 {collapse['off']} 入 {collapse['on']}"},
    ]
    os.makedirs(a.out, exist_ok=True)
    open(os.path.join(a.out, "table.md"), "w", encoding="utf-8").write("\n".join(lines) + "\n")
    json.dump({"lines": result}, open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8"), ensure_ascii=False)


if __name__ == "__main__":
    main()
