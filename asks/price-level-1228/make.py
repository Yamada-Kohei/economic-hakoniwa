"""ask.json と tally.json を作る。

    python3 make.py --commit <40 桁>                      # price-level-1228（48 本、線 11 本）
    python3 make.py --commit <40 桁> --long               # price-level-long-1228（1,200 ターンの記録だけ、8 本）
    python3 make.py --commit <40 桁> --more on --name …   # README の読み方 2 で足す 16 組（切と、外れた腕）
"""

import argparse
import json
import os

ap = argparse.ArgumentParser()
ap.add_argument("--commit", required=True)
ap.add_argument("--name")
ap.add_argument("--long", action="store_true")
ap.add_argument("--more", choices=("on", "mid"), nargs="+")
a = ap.parse_args()
here = os.path.dirname(os.path.abspath(__file__))


def worlds(four, two):
    many = [(k, seed, 500) for k in ("plan", "small") for seed in four]
    many += [("open", seed, 500) for seed in two]
    return many + [(k, seed, 300) for k in ("none", "independent", "war") for seed in two]


kind, arms, pairs = "full", ("off", "on", "mid"), worlds((1, 2, 3, 4), (1, 2))
name = a.name or "price-level-1228"
if a.long:
    kind, arms, name = "long", ("off", "on"), a.name or "price-level-long-1228"
    pairs = [("plan", 1, 1200), ("plan", 2, 1200), ("open", 1, 1200), ("small", 1, 1200)]
elif a.more:
    arms, pairs, name = ("off", *a.more), worlds((5, 6, 7, 8), (3, 4)), a.name or "price-level2-1228"
runs = []
for arm in arms:
    for scenario, seed, turns in pairs:
        run = f"pl-{arm}-{kind}-{scenario}-s{seed}"
        args = ["--arm", arm, "--scenario", scenario, "--seed", str(seed), "--turns", str(turns)]
        summary = [f"{run}.json", f"{run}.pl.json"]
        runs.append({"name": run, "args": [*args, "--name", run], "summary": summary, "large": []})
ask = {
    "name": name,
    "commit": a.commit,
    "pool": "any",
    "files": ["price_level_probe.py"],
    "patches": [],
    "needs": [],
    "runs": runs,
}
SHORT = "品切れの率（島で作ったことのある財に買い手がいた 島×財×ターン のうち、売りが 0 だった割合）が、切より増えたと言えない（組ごとの差の平均が、標準誤差の 2 倍以下）"
BOUGHT = "純輸入の財（島で作ったことが無く、島の市場で売り買いされたことのある財）の、買いたい量のうち買えなかった割合の平均が、切より増えたと言えない（short と同じ読み方）"
MID = "途中から入: "
LINES = {
    "collapse": "崩れの数の合計が 切 +30 の内、うち取引の途絶え（no_trade）が 切 +15 の内",
    "growth": "最後の 50 ターンの平均の実質 GDP と最後のターンの人口が、どちらも切の 0.98 倍以上",
    "cpi": "最後のターンの物価指数（島の平均）の、入 ÷ 切 の中央値が 0.95〜1.05",
    "merchant": "最初の 240 ターンの、海外の商人から買った額 ÷ GDP と、商人へ売った額 ÷ GDP が、どちらも切との違い 2 ポイントの内",
    "short": SHORT,
    "short_import": BOUGHT,
    "mid_collapse": MID + "崩れの数の合計が 切 +15 の内、うち取引の途絶えが 切 +8 の内",
    "mid_growth": MID + "最後の 50 ターンの平均の実質 GDP と最後のターンの人口が、どちらも切の 0.98 倍以上",
    "mid_cpi": MID + "最後のターンの物価指数（島の平均）の、入 ÷ 切 の中央値が 0.95〜1.05",
    "mid_short": MID + "入にするターンから後だけの、品切れの率（short と同じ数え方）",
    "mid_short_import": MID + "入にするターンから後だけの、純輸入の財の買えなかった割合の平均（short_import と同じ数え方）",
}
if a.long:
    LINES = {
        "same_level": "合否の線は無い（記録だけ）。入の 4 本で、台本の出した物価の高さが、計算の使った物と 1 度も違わない"
    }
tally = {
    "version": 1,
    "script": "tally.py",
    "run_pattern": f"^pl-(?P<arm>off|on|mid)-{kind}-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$",
    "pair_by": ["scenario", "seed"],
    "arm": "arm",
    "lines": [{"id": k, "label": v} for k, v in LINES.items()],
}
for part, value in (("ask.json", ask), ("tally.json", tally)):
    with open(os.path.join(here, part), "w", encoding="utf-8") as fh:
        json.dump(value, fh, ensure_ascii=False, indent=1)
print(name, len(runs), "本", len(LINES), "線")
