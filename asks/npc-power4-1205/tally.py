"""npc-power4-1205 の集計: 線 5 本は npc-power3-1205 と同じ。参考に「今の main の係」（base）の停電を
表に並べる（合否には入れない）。もとは npc-power3-1205 の集計（npc-power2-1205 と同じ）。npc-power2-1205 の集計（npc-power-1205 の集計に、前の版と比べる線を 1 本足した）: NPC ユーザーの電気と燃料の見通しの係（steam）を標準の計画（standard）と並べ、
合格線（tally.json・README と同じ文）を判定する。

実質 GDP は合計では見ない（物価指数の跳ねた島 1 つで合計が壊れる。w329-cap-1204 と同じく、同じ組・同じ島
どうしの比の中央値）。"""

import argparse
import json
import os
import re
import statistics

NAME = re.compile(r"^pw-(?P<arm>standard|steam|base)-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
ARMS = ("standard", "steam")


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def years_of(d):
    return sorted(d["years"], key=int)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest")
    ap.add_argument("--out")
    a = ap.parse_args()
    man = json.load(open(a.manifest, encoding="utf-8"))
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(a.manifest))
    data = {}
    for name, info in sorted(man["runs"].items()):
        m = NAME.match(name)
        if not m:
            continue
        arts = [p for p in info.get("artifacts", {}).values() if p.endswith(".json")]
        if not arts:
            continue
        d = load(base, arts[0])
        if "error" in d:
            continue
        data[(m["scenario"], int(m["seed"]), m["arm"])] = d
    pairs = sorted({(s, n) for s, n, _ in data if all((s, n, arm) in data for arm in ARMS)})
    base_nc, base_all, base_fail = [], [], 0
    nocoal = {arm: [] for arm in ARMS}
    allshort = {arm: [] for arm in ARMS}
    fails = {arm: 0 for arm in ARMS}
    gdp_ratio, pop_ratio = [], []
    rows = []
    for sc, seed in pairs:
        ds = {arm: data[(sc, seed, arm)] for arm in ARMS}
        ys = years_of(ds["standard"])
        half = ys[len(ys) // 2 :]
        last10 = ys[-10:]
        row = {"pair": f"{sc} 種 {seed}"}
        for arm in ARMS:
            d = ds[arm]
            fails[arm] += d["failures"]
            for i in d["islands"]:
                for y in ys:
                    allshort[arm].append(d["years"][y][i]["power.shortage"])
                if "coal" not in ds["standard"]["islands"][i]["resources"]:
                    # 石炭を持たない島（探鉱しない standard の側で決め、両方の側で同じ島を数える）
                    for y in half:
                        nocoal[arm].append(d["years"][y][i]["power.shortage"])
            row[f"{arm}_fail"] = d["failures"]
            row[f"{arm}_short"] = statistics.mean(
                d["years"][y][i]["power.shortage"] for y in ys for i in d["islands"]
            )
        for i in ds["standard"]["islands"]:

            def real(d, i=i):
                vals = [
                    d["years"][y][i]["gdp"] / d["years"][y][i]["cpi"]
                    for y in last10
                    if d["years"][y][i]["cpi"] > 0
                ]
                return statistics.mean(vals) if vals else 0.0

            r0, r1 = real(ds["standard"]), real(ds["steam"])
            if r0 > 0:
                gdp_ratio.append(r1 / r0)
        p0 = sum(ds["standard"]["years"][ys[-1]][i]["population"] for i in ds["standard"]["islands"])
        p1 = sum(ds["steam"]["years"][ys[-1]][i]["population"] for i in ds["steam"]["islands"])
        if p0 > 0:
            pop_ratio.append(p1 / p0)
        db = data.get((sc, seed, "base"))
        row["base_short"] = None
        if db is not None:
            base_fail += db["failures"]
            for i in db["islands"]:
                for y in ys:
                    base_all.append(db["years"][y][i]["power.shortage"])
                if "coal" not in ds["standard"]["islands"][i]["resources"]:
                    for y in half:
                        base_nc.append(db["years"][y][i]["power.shortage"])
            row["base_short"] = statistics.mean(
                db["years"][y][i]["power.shortage"] for y in ys for i in db["islands"]
            )
            row["base_fail"] = db["failures"]
        row["orders"] = sum(ds["steam"]["orders"].values())
        row["tenders"] = len(ds["steam"]["tenders"])
        row["explored"] = {
            i: v["explored"] for i, v in ds["steam"]["islands"].items() if v["explored"]
        }
        rows.append(row)

    def mean(xs):
        return statistics.mean(xs) if xs else 0.0

    nc = {arm: mean(nocoal[arm]) for arm in ARMS}
    al = {arm: mean(allshort[arm]) for arm in ARMS}
    gm = statistics.median(gdp_ratio) if gdp_ratio else 0.0
    pm = statistics.median(pop_ratio) if pop_ratio else 0.0
    verdicts = []
    hold = not pairs
    verdicts.append(
        {
            "id": "blackout-no-coal",
            "verdict": "hold" if hold else ("pass" if nc["steam"] <= nc["standard"] else "fail"),
            "note": f"standard {nc['standard']:.4f} → steam {nc['steam']:.4f}",
        }
    )
    verdicts.append(
        {
            "id": "blackout-all",
            "verdict": "hold"
            if hold
            else ("pass" if al["steam"] <= al["standard"] * 1.05 + 1e-12 else "fail"),
            "note": f"standard {al['standard']:.4f} → steam {al['steam']:.4f}",
        }
    )
    verdicts.append(
        {
            "id": "growth",
            "verdict": "hold" if hold else ("pass" if gm >= 0.98 and pm >= 0.98 else "fail"),
            "note": f"実質 GDP の比の中央値 {gm:.3f}（{len(gdp_ratio)} 島）、人口 {pm:.3f}",
        }
    )
    ok = fails["steam"] <= fails["standard"] * 1.1 or fails["steam"] - fails["standard"] <= 5
    verdicts.append(
        {
            "id": "failures",
            "verdict": "hold" if hold else ("pass" if ok else "fail"),
            "note": f"standard {fails['standard']} → steam {fails['steam']}",
        }
    )
    verdicts.append(
        {
            "id": "vs-previous",
            "verdict": "hold" if hold else ("pass" if nc["steam"] <= 0.0087 else "fail"),
            "note": f"前の版 0.0087 → この版 {nc['steam']:.4f}",
        }
    )
    bn, ba = mean(base_nc), mean(base_all)
    has_base = bool(base_nc) and bool(base_all)
    ok6 = nc["steam"] <= bn + 1e-12 and al["steam"] <= ba * 1.05 + 1e-12
    verdicts.append(
        {
            "id": "vs-main",
            "verdict": "hold" if hold or not has_base else ("pass" if ok6 else "fail"),
            "note": f"石炭を持たない島の後半 base {bn:.4f} → この版 {nc['steam']:.4f}、"
            f"全島 base {ba:.4f} → この版 {al['steam']:.4f}",
        }
    )
    os.makedirs(a.out, exist_ok=True)
    lines = [
        f"組 {len(pairs)}（small 40 年・plan 25 年）",
        "",
        f"参考（合否に入れない）: 今の main の係（base）の石炭を持たない島の後半の停電 {mean(base_nc):.4f}"
        f"（この版 {nc['steam']:.4f}・standard {nc['standard']:.4f}）、全島 {mean(base_all):.4f}、"
        f"外れ {base_fail}",
        "",
        "| 組 | 停電 std | 停電 steam | 停電 base | 外れ std | 外れ steam | 外れ base | 係の命令 | 入札 | 探鉱 |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        lines.append(
            f"| {r['pair']} | {r['standard_short']:.4f} | {r['steam_short']:.4f} | "
            f"{'-' if r['base_short'] is None else format(r['base_short'], '.4f')} | "
            f"{r['standard_fail']} | {r['steam_fail']} | {r.get('base_fail', '-')} | "
            f"{r['orders']} | {r['tenders']} | "
            f"{json.dumps(r['explored'], ensure_ascii=False)} |"
        )
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump({"lines": verdicts}, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
