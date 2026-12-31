"""w519-look の読み: W-487・W-488 の組（set）に FX-144 を足した腕（scar）を、w487-look-0101 の切（off）と
組（set）の同じ種の走りと比べる。

python -I tally.py <w487-look-0101 の結果の所> <w519-look-0101 の結果の所>
"""

import collections
import importlib.util
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location(
    "t487", os.path.join(HERE, "..", "w487-look-0101", "tally.py")
)
t = importlib.util.module_from_spec(spec)
spec.loader.exec_module(t)
FOODS = ("grain", "fish", "meat", "food")
NEW = {"scar": [True, True, True]}


def events(v):
    return sum(t.total(v["w"]["events"], e) for e in ("facility_bankrupt", "facility_closed"))


def flips(v):
    """閉鎖に入って 1 か月で取りやめた施設の数（計画経済でない国）。"""
    shut = {(x[1], x[2], x[0]) for x in v["s"]["closing"] if x[5] == "other"}
    return sum((x[1], x[2], x[0] - 1) in shut for x in v["s"]["kept"] if x[4] == "other")


def noise(rows, f):
    """組ごとの差の二乗和の平方根 ÷ 前の腕の和。"""
    a = sum(f(r[2]) for r in rows)
    return math.sqrt(sum((f(r[3]) - f(r[2])) ** 2 for r in rows)) / a if a else 0.0


LOOKS = {
    "燃料の無い火力の月": lambda v: t.total(v["s"]["fuel"], "other", take=lambda q: q[1]),
    "停電の島×月": lambda v: t.total(v["w"]["power"], "other", take=lambda q: q["short"]),
    "電気の足りない割合": lambda v: t.total(v["s"]["dark"], "other", take=lambda q: q[1]),
    "足りない割合の和": lambda v: t.total(v["w"]["goods_depth"], "other", late=False),
    "4 つの食べ物": lambda v: sum(
        t.total(v["w"]["goods_depth"], g, "other", late=False) for g in FOODS
    ),
    "失業率 20% 超": lambda v: t.total(v["w"]["jobless"], "other", take=lambda q: q[1]),
    "倒産と閉鎖": events,
    "実質 GDP": lambda v: v["w"]["real_gdp"],
    "計画経済の足りない割合": lambda v: t.total(v["w"]["goods_depth"], "planned", late=False),
    "計画経済の食べ物": lambda v: t.total(v["w"]["depth"], "planned"),
    "計画経済の停電": lambda v: t.total(v["w"]["power"], "planned", take=lambda q: q["short"]),
    "崩れ": lambda v: sum(v["gate"]["collapse"]["counts"].values()),
    "1 か月の行き来": flips,
}


def added(rows, goal):
    """組（set）に足した時の線。goal は、その形のねらいの線（名前 → 上限）。"""
    limits = {
        "停電の島×月": 1.05, "電気の足りない割合": 1.05, "足りない割合の和": 1.01, "4 つの食べ物": 1.03,
        "失業率 20% 超": 1.07, "倒産と閉鎖": 1.04, "計画経済の足りない割合": 1.03, "計画経済の食べ物": 1.05,
    } | goal  # fmt: skip
    ok = []
    for name, f in LOOKS.items():
        a, b = t.both(rows, f)
        q = t.ratio((a, b))
        text = f"{name} {a:,.6g} → {b:,.6g}（{q:.3f} 倍、揺れ ±{noise(rows, f):.3f}"
        if name in limits:
            ok.append(t.line("・", f"{text}、線 {limits[name]} 倍まで）", q <= limits[name]))
        elif name == "実質 GDP":
            ok.append(t.line("・", f"{text}、線 0.994 倍以上）", q >= 0.994))
        elif name == "崩れ":
            ok.append(t.line("・", f"{text}、線 +15 まで）", b <= a + 15))
        else:
            print(f"・ 並べるだけ  {text}）")
    return all(ok)


def blackouts(views):
    """停電（電気が 3% より多く足りない）の島×月を、発電所の様子で分ける。"""
    c = collections.Counter()
    for v in views:
        for _, _, _, rows in v["s"]["blackout"]:
            heat = [p for p in rows if p[0] != "hydro_power_plant"]
            if any(p[4] in ("input", "input_price") for p in heat):
                c["燃料切れの火力がある"] += 1
            elif any(p[5] for p in rows):
                c["閉鎖中の発電所がある"] += 1
            elif not heat:
                c["火力が無い"] += 1
            elif any(p[3] < 0.9 * p[2] for p in rows):
                c["燃料はあるが、設備の力まで動いていない"] += 1
            else:
                c["全部が力いっぱいでも足りない"] += 1
    return c.most_common()


def main(old, new):
    pairs = {}
    for scene, seeds in t.FULL.items():
        for seed in seeds:
            v = {a: t.view(old, f"w487k-{a}-full-{scene}-s{seed}") for a in ("off", "set")}
            v |= {a: t.view(new, f"w519k-{a}-full-{scene}-s{seed}") for a in NEW}
            turns = 500 if scene in t.LONG else 300
            lost = [a for a, x in v.items() if x is None or x["w"]["turns"] != turns]
            if lost:
                print("そろっていない:", scene, seed, lost)
                continue
            for a, want in NEW.items():
                if v[a]["s"]["switch"] != want:
                    raise SystemExit(f"切り替えの向きが違う: {scene} {seed} {a}")
            pairs[scene, seed] = v
    print(f"そろった組 {len(pairs)} / {sum(len(s) for s in t.FULL.values())}")
    if not pairs:
        return 1
    lines, extra = {}, {}
    for arm in ("set", *NEW):
        print(f"\n######## 切 → {arm}（判定の測りと同じ線 9 本）")
        lines[arm] = t.judge([(*k, v["off"], v[arm]) for k, v in pairs.items()])
    goals = {"scar": {"燃料の無い火力の月": 0.90}}
    for arm, goal in goals.items():
        print(f"\n######## 組 → {arm}（足した分だけの線）")
        extra[arm] = added([(*k, v["set"], v[arm]) for k, v in pairs.items()], goal)
    form = "scar" if extra["scar"] and all(lines["scar"]) else "set"
    count = {arm: f"{sum(x)}/9" for arm, x in lines.items()}
    print(f"\n先に決めた読み方で、見直しに出す形: {form}（9 本の内 {count}・足した分の線 {extra}）")
    for arm in NEW:
        c = collections.Counter()
        for v in pairs.values():
            for key, (n, _) in v[arm]["s"]["scarce"].items():
                if "|other|" in key:
                    c[key.split("|")[0]] += n
        print(f"{arm} で元手が足りなかった財（商社×月）:", c.most_common(12))
        print(f"{arm} の停電の島×月のわけ:", blackouts([v[arm] for v in pairs.values()]))
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:3]))
