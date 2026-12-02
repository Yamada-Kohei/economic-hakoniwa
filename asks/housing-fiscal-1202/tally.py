"""housing-plan-1202 の集計: 経済の形ごとの町・延べ床・人口・過密・住宅費と、崩れの数を切／入で並べる。"""

import argparse
import json
import os


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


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
            if p.endswith(".regime.json"):
                out["regime"] = load(base, p)
            elif p.endswith(".json"):
                out["summary"] = load(base, p)
        data[name] = out
    lines = []
    verdict = {}
    lines.append("| 組 | 形 | 町 切→入 | 延べ床 切→入 | 人口 切→入 | 過密 切→入 | 失業率 切→入 | 住宅費/GDP 切→入 |")
    lines.append("|---|---|---|---|---|---|---|---|")
    floor_ok, crowd_ok, debt_ok = [], [], []
    collapse = {"off": 0, "on": 0}
    for name in sorted(data):
        if not name.startswith(("hp-off-", "hf-off-")):
            continue
        prefix = name[: name.index("-off-")]
        key = name[len(prefix) + 5 :]
        off, on = data[name], data.get(prefix + "-on-" + key, {})
        for arm, d in (("off", off), ("on", on)):
            c = (d.get("summary") or {}).get("collapse") or {}
            collapse[arm] += sum(c.get("counts", {}).values())
        if "regime" not in off or "regime" not in on:
            continue
        last = max(r["turn"] for r in off["regime"]["rows"])
        for regime in ("market", "mixed", "planned"):
            ro = [r for r in off["regime"]["rows"] if r["regime"] == regime]
            rn = [r for r in on["regime"]["rows"] if r["regime"] == regime]
            if not ro or not rn:
                continue
            o, n = ro[-1], rn[-1]
            tail = lambda rs: sum(r["overcrowded"] for r in rs if r["turn"] > last - 100) / max(1, len([r for r in rs if r["turn"] > last - 100]))
            share = lambda rs: sum(r["spent_housing"] for r in rs if r["turn"] > last - 100) / max(1.0, sum(r["gdp"] for r in rs if r["turn"] > last - 100))
            lines.append(
                f"| {key} T{last} | {regime} | {o['towns']}→{n['towns']} | {o['floor']:,}→{n['floor']:,} | "
                f"{o['population']:,}→{n['population']:,} | {tail(ro):,.0f}→{tail(rn):,.0f} | "
                f"{o['unemployment']:.3f}→{n['unemployment']:.3f} | {share(ro):.3f}→{share(rn):.3f} |"
            )
            if key.startswith("plan-") and regime == "planned":
                floor_ok.append(n["floor"] > o["floor"])
                crowd_ok.append(tail(rn) <= tail(ro))
                if o["debt_ratio_median"] is not None and n["debt_ratio_median"] is not None:
                    debt_ok.append(n["debt_ratio_median"] <= 1.2 * max(o["debt_ratio_median"], 0.01))
    lines.append("")
    lines.append(f"崩れの数の合計: 切 {collapse['off']}、入 {collapse['on']}")

    def v(oks, need=2):
        if len(oks) < need:
            return "hold"
        return "pass" if all(oks) else "fail"

    result = [
        {"id": "floor", "verdict": v(floor_ok), "note": str(floor_ok)},
        {"id": "crowded", "verdict": v(crowd_ok), "note": str(crowd_ok)},
        {"id": "collapse", "verdict": "pass" if collapse["on"] - collapse["off"] <= 30 else "fail",
         "note": f"切 {collapse['off']} 入 {collapse['on']}"},
        {"id": "debt", "verdict": v(debt_ok), "note": str(debt_ok)},
    ]
    os.makedirs(a.out, exist_ok=True)
    open(os.path.join(a.out, "table.md"), "w", encoding="utf-8").write("\n".join(lines) + "\n")
    json.dump({"lines": result}, open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8"), ensure_ascii=False)


if __name__ == "__main__":
    main()
