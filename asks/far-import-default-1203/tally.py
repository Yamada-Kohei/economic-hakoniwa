"""far-import-default-1203 の集計: trade.far_import の入を切と並べ、合格線（tally.json・README と同じ文）を判定する。"""

import argparse
import json
import os
import re
import statistics

NAME = re.compile(r"^fd-(?P<arm>off|on)-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def totals(rows):
    by = {}
    for r in rows:
        t = by.setdefault(r["turn"], {"population": 0, "real_gdp": 0.0, "cpi_sum": 0.0, "islands": 0})
        for k in t:
            t[k] += r[k]
    return by


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest")
    ap.add_argument("--out")
    a = ap.parse_args()
    man = json.load(open(a.manifest, encoding="utf-8"))
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(a.manifest))
    runs = {}
    for name, info in sorted(man["runs"].items()):
        m = NAME.match(name)
        if not m:
            continue
        d = {}
        for p in info.get("artifacts", {}).values():
            if p.endswith(".far.json"):
                d["far"] = load(base, p)
            elif p.endswith(".json"):
                d["summary"] = load(base, p)
        if "far" in d:
            runs.setdefault((m["scenario"], int(m["seed"])), {})[m["arm"]] = d

    acc = {arm: {"n": 0, "collapse": 0, "gdp": 0.0, "pop": 0} for arm in ("off", "on")}
    cpi = {"off": {}, "on": {}}
    same = 0
    pairs = 0
    lines = ["| 組 | 切 崩れ | 入 崩れ | 切 実質GDP後半100T平均 | 入 | 切 人口 | 入 | 指紋 |", "|---|---|---|---|---|---|---|---|"]
    for key in sorted(runs):
        pair = runs[key]
        if "off" not in pair or "on" not in pair:
            continue
        pairs += 1
        cells = []
        for arm in ("off", "on"):
            d = pair[arm]
            by = totals(d["far"]["rows"])
            last = max(by)
            vals = [t["real_gdp"] for turn, t in by.items() if last - 100 <= turn <= last]
            gdp = statistics.mean(vals)
            coll = sum(((d.get("summary") or {}).get("collapse") or {}).get("counts", {}).values())
            acc[arm]["n"] += 1
            acc[arm]["collapse"] += coll
            acc[arm]["gdp"] += gdp
            acc[arm]["pop"] += by[last]["population"]
            if by[last]["islands"]:
                cpi[arm][key] = by[last]["cpi_sum"] / by[last]["islands"]
            cells.append((coll, gdp, by[last]["population"]))
        eq = pair["off"]["far"]["digests"] == pair["on"]["far"]["digests"]
        same += eq
        lines.append(
            f"| {key[0]} 種{key[1]} | {cells[0][0]} | {cells[1][0]} | {cells[0][1]:,.0f} | {cells[1][1]:,.0f} | "
            f"{cells[0][2]:,} | {cells[1][2]:,} | {'同じ' if eq else '違う'} |"
        )
    lines += ["", f"組 {pairs}、切／入で全ターンの指紋が同じ: {same} 組（圏が 1 つの世界は同じになる見込み）", ""]
    off, on = acc["off"], acc["on"]
    rs = [cpi["on"][k] / cpi["off"][k] for k in sorted(cpi["on"]) if k in cpi["off"] and cpi["off"][k]]
    med = statistics.median(rs) if rs else None
    full = pairs == 16

    def verdict(ok):
        return "hold" if ok is None else ("pass" if ok else "fail")

    growth = (off["gdp"] and off["pop"]) and on["gdp"] >= 0.98 * off["gdp"] and on["pop"] >= 0.98 * off["pop"]
    result = [
        {"id": "far-collapse", "verdict": verdict(on["collapse"] - off["collapse"] <= 30 if full else None),
         "note": f"崩れの合計 切 {off['collapse']} 入 {on['collapse']}（{pairs} 組）"},
        {"id": "far-growth", "verdict": verdict(bool(growth) if off["gdp"] and full else None),
         "note": f"実質 GDP 切 {off['gdp']:,.0f} 入 {on['gdp']:,.0f}、人口 切 {off['pop']:,} 入 {on['pop']:,}"},
        {"id": "far-price", "verdict": verdict(med <= 1.10 if med is not None else None),
         "note": f"物価指数の 入÷切 の中央値 {'—' if med is None else f'{med:.3f}'}"},
    ]
    os.makedirs(a.out, exist_ok=True)
    open(os.path.join(a.out, "table.md"), "w", encoding="utf-8").write("\n".join(lines) + "\n")
    json.dump({"lines": result}, open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8"), ensure_ascii=False)


if __name__ == "__main__":
    main()
