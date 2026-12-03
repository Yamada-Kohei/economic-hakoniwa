"""gdp-reread-plan-1203 の集計: 切／入の実質 GDP を、合計（今までの数え方）と島ごとの中央値・同じ島どうしの
比（tools/measure/real_gdp.py）で並べる。合格・不合格は無く、読み直しの表だけ。"""

import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.getcwd(), "tools", "measure"))
import real_gdp  # noqa: E402

NAME = re.compile(r"^gr-(?P<arm>off|on)-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")


def old_total(rows, last=100):
    """今までの数え方: 島ごとの GDP ÷ 物価指数 × 100 を足し、最後の last ターンで平均する。"""
    end = max(r["t"] for r in rows)
    by = {}
    for r in rows:
        if r["t"] > end - last and r.get("cpi"):
            by[r["t"]] = by.get(r["t"], 0.0) + r["gdp"] * 100.0 / r["cpi"]
    return sum(by.values()) / len(by) if by else 0.0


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
        paths = [p for p in info.get("artifacts", {}).values() if p.endswith(".jsonl.gz")]
        if m and paths:
            runs[(m["scenario"], m["seed"], m["arm"])] = real_gdp.read_series(
                real_gdp.Path(os.path.join(base, paths[0]))
            )
    lines = ["## 実質 GDP の読み直し（最後の 100 ターン）", ""]
    lines.append(
        "| 組 | 今までの合計 切→入 | 島ごとの中央値の合計 切→入 | 島の中央値 切→入 |"
        " 同じ島どうしの比の中央値 | 跳ねたターン 切/入 | マイナスの島 切/入 | 除いた島 切/入 |"
    )
    lines.append("|---|---|---|---|---|---|---|---|")
    details = []
    for scenario, seed in sorted({(k[0], k[1]) for k in runs}):
        off, on = runs.get((scenario, seed, "off")), runs.get((scenario, seed, "on"))
        if off is None or on is None:
            continue
        so, sn = real_gdp.summarize(off), real_gdp.summarize(on)
        p = real_gdp.paired_ratio(so["islands"], sn["islands"])
        med = "—" if p["median"] is None else f"{p['median']:.3f}（{p['islands']} 島）"
        lines.append(
            f"| {scenario}-s{seed} | {old_total(off):,.0f} → {old_total(on):,.0f} |"
            f" {so['total']:,.0f} → {sn['total']:,.0f} | {so['median']:,.0f} → {sn['median']:,.0f} |"
            f" {med} | {len(so['spikes'])}/{len(sn['spikes'])} |"
            f" {len(so['negative'])}/{len(sn['negative'])} |"
            f" {len(so['excluded'])}/{len(sn['excluded'])} |"
        )
        for arm, s in (("切", so), ("入", sn)):
            for e in s["spikes"][:10]:
                details.append(f"- {scenario}-s{seed} {arm}: 跳ねた 島 {e['island']} の {e['t']} ターン")
            for iid, x in sorted(s["negative"].items(), key=lambda kv: str(kv[0])):
                details.append(f"- {scenario}-s{seed} {arm}: マイナス 島 {iid}（{x:,.0f}）")
    if details:
        lines += ["", "## 跳ねたターンとマイナスの島", ""] + details
    os.makedirs(a.out, exist_ok=True)
    open(os.path.join(a.out, "table.md"), "w", encoding="utf-8").write("\n".join(lines) + "\n")
    result = [{"id": "reread", "verdict": "pass" if runs else "hold", "note": f"{len(runs)} 本を読んだ"}]
    json.dump(
        {"lines": result},
        open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8"),
        ensure_ascii=False,
    )


if __name__ == "__main__":
    main()
