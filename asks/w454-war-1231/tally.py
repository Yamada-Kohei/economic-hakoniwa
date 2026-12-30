"""w454-war の集計: 戦争の場面で、FM-103（燃料の切れる発電所の、言い値の買い足し）を足すと、ほかの島の実質 GDP が本当に下がるかを、新しい種 8 組で見る。
線は README.md（回す前に決めた）: 61 ターン目からの和の、入÷元 の平均が 0.99 以下で、1 との差が揺れ（標準誤差）の 2 倍より大きければ外れ。それ以外は合格。
"""

import argparse
import json
import math
import os
import re

NAME = re.compile(r"^w454-(?P<arm>on|both)-war-s(?P<seed>[0-9]+)$")
SPANS = ("t1_60", "t61_120", "t121_180", "t181_300")
PAIRS = 8


def read_runs(path):
    """manifest.json → {種: {腕: 台本の数え}}（両方の腕がそろった種だけ）"""
    with open(path, encoding="utf-8") as fh:
        man = json.load(fh)
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(path))
    out = {}
    for name, info in man["runs"].items():
        m = NAME.match(name)
        for art in info.get("artifacts", {}).values() if m else ():
            if art.endswith(".w454.json"):
                with open(os.path.join(base, art), encoding="utf-8") as fh:
                    out.setdefault(int(m["seed"]), {})[m["arm"]] = json.load(fh)
    return {s: v for s, v in sorted(out.items()) if len(v) == 2}


def total(d, key, grp, spans, part=None):
    t = 0
    for k, v in d[key].items():
        *_, g, p = k.split("|")
        if g == grp and p in spans:
            t += v if part is None else v[part]
    return t


def stats(v):
    n, m = len(v), sum(v) / len(v)
    return m, math.sqrt(sum((x - m) ** 2 for x in v) / (n - 1) / n) if n > 1 else float("nan")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    pairs = read_runs(a.manifest)
    late = SPANS[1:]
    text = [f"## 戦争の場面、FM-103 なし → あり（{len(pairs)} / {PAIRS} 組）", "", "| 種 | ほかの島の実質 GDP（61〜300） | 61〜120 | 121〜180 | 181〜300 | 計画経済の島 | ほかの島の停電（島×ターン） | 失業率 20% 超え | 倒産 |", "|---|---|---|---|---|---|---|---|---|"]
    ratios, planned, by = [], [], {p: [] for p in late}
    for s, v in pairs.items():
        x, y = v["on"], v["both"]
        r = [total(y, "real_gdp_by", "other", ps) / total(x, "real_gdp_by", "other", ps) for ps in (late, *((p,) for p in late))]
        q = total(y, "real_gdp_by", "planned", late) / total(x, "real_gdp_by", "planned", late)
        ratios.append(r[0])
        planned.append(q)
        for p, z in zip(late, r[1:], strict=True):
            by[p].append(z)
        two = lambda key, part: f"{total(x, key, 'other', SPANS, part)} → {total(y, key, 'other', SPANS, part)}"  # noqa: E731
        broke = [sum(n for k, n in d["events"].items() if k.startswith("facility_bankrupt|") and k.split("|")[2] == "other") for d in (x, y)]
        text.append(f"| {s} | {r[0]:.4f} | " + " | ".join(f"{z:.3f}" for z in r[1:]) + f" | {q:.4f} | {two('power', 'short')} | {two('jobless', 1)} | {broke[0]} → {broke[1]} |")
    verdict, note = "hold", f"{len(pairs)} / {PAIRS} 組しかそろっていない"
    if len(pairs) == PAIRS:
        m, e = stats(ratios)
        bad = m <= 0.99 and 1 - m > 2 * e
        verdict, note = ("fail" if bad else "pass"), f"平均 {m:.4f} 倍（揺れ ±{e:.4f}）"
        text += ["", f"平均: ほかの島 {m:.4f} ± {e:.4f}、" + "、".join(f"{p} {stats(by[p])[0]:.4f} ± {stats(by[p])[1]:.4f}" for p in late) + f"、計画経済の島 {stats(planned)[0]:.4f} ± {stats(planned)[1]:.4f}"]
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(text) + "\n")
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump({"lines": [{"id": "war_gdp", "verdict": verdict, "note": note}]}, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
