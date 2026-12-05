"""founding-fiscal2-1205 の集計: 建国の消費税・所得税・失業手当の組の腕ごとに、初めの 3 年の失業・赤字・物価と 60 か月目の実質 GDP を並べる（比べるだけで合否は無い）。"""
import argparse
import json
import os
import re
from statistics import mean, median

NAME = re.compile(r"^fg-(?P<arm>[a-z0-9]+)-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")


def per_run(d):
    out = {"U": [], "D": [], "D10": [], "U10": [], "C": [], "real": {}, "starved": 0, "short": 0}
    for k, rows in d["rows"].items():
        out["starved"] += rows[-1][5] if rows else 0
        out["short"] += sum(r[6] for r in rows)
        if d["founded"][k]["regime"] == "planned" or len(rows) < 36:
            continue
        out["U"].append(mean(r[1] for r in rows[:36]))
        out["C"].append(rows[35][2])
        gdp = mean(r[3] for r in rows[12:36]) * 12
        if gdp:
            out["D"].append((rows[35][4] - rows[11][4]) / 2 / gdp)
        if len(rows) >= 120:
            g = mean(r[3] for r in rows[36:120]) * 12
            if g:
                out["D10"].append((rows[119][4] - rows[35][4]) / 7 / g)
            out["U10"].append(mean(r[1] for r in rows[36:120]))
        last = rows[-1]
        if last[2]:
            out["real"][k] = last[3] * 100 / last[2]
    return out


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
        for p in info.get("artifacts", {}).values():
            if p.endswith(".found.json"):
                runs[(m["arm"], m["scenario"], m["seed"])] = per_run(json.load(open(os.path.join(base, p), encoding="utf-8")))
    arms = sorted({k[0] for k in runs}, key=lambda x: (x != "base", x))
    lines = ["| 場面 | 腕 | 組 | 失業（1〜3 年目の平均の中央値） | 赤字（2〜3 年目の年の純債務の増え ÷ GDP の中央値） | 4〜10 年目の赤字 | 4〜10 年目の失業 | 36 か月目の物価の中央値 | 最後の実質 GDP の base 比（同じ島の中央値） | 餓死 | 食べ物の品切れ |", "|---|---|---|---|---|---|---|---|---|---|---|"]
    for sc in sorted({k[1] for k in runs}):
        for arm in arms:
            keys = [k for k in runs if k[0] == arm and k[1] == sc]
            if not keys:
                continue
            U = [u for k in keys for u in runs[k]["U"]]
            D = [x for k in keys for x in runs[k]["D"]]
            D10 = [x for k in keys for x in runs[k]["D10"]]
            U10 = [x for k in keys for x in runs[k]["U10"]]
            C = [c for k in keys for c in runs[k]["C"]]
            ratios = []
            for k in keys:
                b = runs.get(("base", k[1], k[2]))
                if b:
                    ratios += [runs[k]["real"][i] / b["real"][i] for i in runs[k]["real"] if i in b["real"] and b["real"][i] > 0]
            f = lambda v, p=3: "—" if not v else f"{median(v):.{p}f}"
            lines.append(f"| {sc} | {arm} | {len(keys)} | {f(U)} | {f(D)} | {f(D10)} | {f(U10)} | {f(C, 1)} | {f(ratios)} | {sum(runs[k]['starved'] for k in keys):,.0f} | {sum(runs[k]['short'] for k in keys):,} |")
    os.makedirs(a.out, exist_ok=True)
    open(os.path.join(a.out, "table.md"), "w", encoding="utf-8").write("\n".join(lines) + "\n")
    done = bool(runs)
    json.dump({"lines": [{"id": "ff-done", "verdict": "pass" if done else "hold", "note": f"{len(runs)} 本"}]},
              open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8"), ensure_ascii=False)


if __name__ == "__main__":
    main()
