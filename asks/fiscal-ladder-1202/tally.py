"""fiscal-ladder-1202 の集計（切は財政再建だけ、入は財政再建＋国債の期間を混ぜる）: 物価の膨らみ・返す力の比・税率・実質 GDP・人口・崩れを切／入で
並べ、合格線（tally.json）を判定する。"""

import argparse
import json
import os
import re
import statistics

NAME = re.compile(r"^fl-(?P<arm>off|on)-(?P<set>long|full)-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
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
    real = statistics.mean(
        sum(d["gdp"] * 100.0 / d["cpi"] for d in by[t].values() if d["cpi"]) for t in late
    )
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
        "long": statistics.mean(d.get("long_share") or 0 for d in free) if free else 0,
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
    rescue = {"off": 0, "on": 0}
    for name, d in data.items():
        m = NAME.match(name)
        c = (d.get("summary") or {}).get("collapse") or {}
        if m:
            rescue[m["arm"]] += c.get("counts", {}).get("bank_rescue", 0)
        if m and m["set"] == "full":
            collapse[m["arm"]] += sum(c.get("counts", {}).values())

    lines = ["## 長い遊び（1200 ターン）切 → 入", ""]
    lines.append("| 組 | 物価 T600→T1200 で 10 倍超の島 | 市場・混合の物価の伸びの中央値 | 一番高い物価指数 T1200 | 返す力の比 1 超（島×10 ターン） | 比の最大 | 市場・混合の短い利回り（後半の平均） | 消費税・所得税の平均 T1200 | 税を上げた島 | 実質 GDP（後半 100 ターン） | 人口 T1200 |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|---|")
    tot = {arm: {"over10": 0, "heavy": 0, "real": 0.0, "pop": 0} for arm in ("off", "on")}
    median_ok, pairs = [], 0
    for name in sorted(data):
        m = NAME.match(name)
        if not m or m["arm"] != "off" or m["set"] != "long":
            continue
        on = name.replace("fl-off-", "fl-on-", 1)
        if "fiscal" not in data[name] or "fiscal" not in data.get(on, {}):
            continue
        pairs += 1
        so, sn = stats_of(table(data[name]["fiscal"])), stats_of(table(data[on]["fiscal"]))
        for arm, s in (("off", so), ("on", sn)):
            for k in tot[arm]:
                tot[arm][k] += s[k]
        median_ok.append(sn["median"] <= so["median"])
        key = f"{m['scenario']}-s{m['seed']}"
        lines.append(
            f"| {key} | {so['over10']} → {sn['over10']} | {so['median']:.2f} → {sn['median']:.2f} | "
            f"{so['worst']:,.0f} → {sn['worst']:,.0f} | {so['heavy']} → {sn['heavy']} | "
            f"{so['peak']:.2f} → {sn['peak']:.2f} | {so['yield']:.3f} → {sn['yield']:.3f} | "
            f"{so['tax_c']:.1f}%・{so['tax_i']:.1f}% → {sn['tax_c']:.1f}%・{sn['tax_i']:.1f}% | "
            f"{so['raised']}/{so['free']} → {sn['raised']}/{sn['free']} | "
            f"{so['real']:,.0f} → {sn['real']:,.0f} | {so['pop']:,} → {sn['pop']:,} |"
        )
    lines += ["", f"崩れの数の合計（full 16 組）: 切 {collapse['off']}、入 {collapse['on']}",
              f"銀行の救済（bank_rescue、全部の組）: 切 {rescue['off']}、入 {rescue['on']}", ""]
    lines += ["| 組 | 市場・混合の国債のうち 1 年超の割合 T1200 切 → 入 |", "|---|---|"]
    for name in sorted(data):
        m = NAME.match(name)
        on = name.replace("fl-off-", "fl-on-", 1)
        if not m or m["arm"] != "off" or "fiscal" not in data[name] or "fiscal" not in data.get(on, {}):
            continue
        so, sn = stats_of(table(data[name]["fiscal"])), stats_of(table(data[on]["fiscal"]))
        lines.append(f"| {m['set']}-{m['scenario']}-s{m['seed']} | {so['long']:.2f} → {sn['long']:.2f} |")
    lines.append("")

    lines += ["## full の組（切 → 入）", "", "| 組 | 崩れ | 返す力の比 1 超 | 比の最大 | 実質 GDP（後半 100 ターン） | 人口 |", "|---|---|---|---|---|---|"]
    for name in sorted(data):
        m = NAME.match(name)
        if not m or m["arm"] != "off" or m["set"] != "full":
            continue
        on = name.replace("fl-off-", "fl-on-", 1)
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
        {"id": "banks", "verdict": "pass" if rescue["on"] - rescue["off"] <= 5 else "fail",
         "note": f"切 {rescue['off']} 入 {rescue['on']}"},
        {"id": "collapse", "verdict": "pass" if collapse["on"] - collapse["off"] <= 30 else "fail",
         "note": f"切 {collapse['off']} 入 {collapse['on']}"},
    ]
    os.makedirs(a.out, exist_ok=True)
    open(os.path.join(a.out, "table.md"), "w", encoding="utf-8").write("\n".join(lines) + "\n")
    json.dump({"lines": result}, open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8"), ensure_ascii=False)


if __name__ == "__main__":
    main()
