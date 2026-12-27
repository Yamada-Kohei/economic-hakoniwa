"""ask.json と tally.json を作る（置く前に --commit を、その時の main か、この直しの入ったコミットにして作り直す）。

    python3 make.py --commit <40 桁> [--patch min-shipment.diff] [--with-power]

--patch は、作り直し（端の扱い）がまだ main に入っていないときだけ付ける。--with-power は、途中から家計の
電気の段の注文（LB-47）だけを入にする腕（hc、線 5 本）と、途中から荷と家計の電気の 2 つとも入にする腕（mb、線 5 本）を足す
（どちらも 16 本。switches-mid-1227 の読み方で「①が入った main に途中から足して、もう 1 回だけ測る」になった時だけ）。
"""

import argparse
import json
import os

ap = argparse.ArgumentParser()
ap.add_argument("--commit", required=True)
ap.add_argument("--name", default="min-shipment-1227")
ap.add_argument("--patch")
ap.add_argument("--with-power", action="store_true")
a = ap.parse_args()
here = os.path.dirname(os.path.abspath(__file__))
PAIRS = [("plan", s, 500) for s in (1, 2, 3, 4)] + [("small", s, 500) for s in (1, 2, 3, 4)]
PAIRS += [("open", s, 500) for s in (1, 2)]
PAIRS += [(k, s, 300) for k in ("none", "independent", "war") for s in (1, 2)]
runs = []
for arm in ("off", "on", "mid", *(["hc", "mb"] if a.with_power else [])):
    for scenario, seed, turns in PAIRS:
        name = f"ms-{arm}-full-{scenario}-s{seed}"
        args = ["--arm", arm, "--scenario", scenario, "--seed", str(seed), "--turns", str(turns)]
        args += ["--name", name]
        summary = [f"{name}.json", f"{name}.ms.json"]
        runs.append({"name": name, "args": args, "summary": summary, "large": []})
ask = {
    "name": a.name,
    "commit": a.commit,
    "pool": "any",
    "files": ["min_shipment_probe.py"],
    "patches": [a.patch] if a.patch else [],
    "needs": [],
    "runs": runs,
}
LINES = {
    "tiny": "目当て: 見せる単位で 1 単位に満たない荷が、入で 0 口。切が 1,000 口未満なら「確かめられていない」",
    "quantity": "圏の市場で着いた量の合計（16 組、全部のターン）が、切の 0.97 倍以上",
    "imports": "輸入の実質の額（島の輸入の額 ÷ 物価指数）の合計が、切の 0.98 倍以上",
    "collapse": "崩れの数の合計が 切 +30 の内、うち取引の途絶え（no_trade）が 切 +15 の内",
    "growth": "最後の 50 ターンの平均の実質 GDP と最後のターンの人口が、どちらも切の 0.98 倍以上",
    "founding": "計画の 4 組の、最初の 120 ターンの実質 GDP の合計が、切の 0.98 倍以上",
    "goods": "1 人あたりの実質の物の消費（最後の窓）の、組ごとの 入 ÷ 切 の平均が 0.98 以上",
    "ships": "最後のターンの船の数の合計が切の 0.9 倍以上。計画の外の 12 組だけで見ても 0.9 倍以上",
    "cpi": "最後のターンの物価指数（島の平均）の、入 ÷ 切 の中央値が 1.05 以下",
    "jump": "値段の跳ね上がり: 圏の値段が 13 ターン目の 100 倍を超えた 圏×財 のある組（世界）の数が 切 +1 の内で、1 単位たまるのを待つ売り手だけがいる間に続けて 10 倍を超えて上がった 圏×財 が、入で 0",
    "short": "品切れの率（島で作ったことのある財に買い手がいた 島×財×ターン のうち、売りが 0 だった割合）が、切より増えたと言えない（組ごとの差の平均が、標準誤差の 2 倍以下）",
    "short_import": "純輸入の財（島で作ったことが無く、島の市場で売り買いされたことのある財）の、買いたい量のうち買えなかった割合の平均が、切より増えたと言えない（short と同じ読み方）",
}
MID = "途中から入（入にするターンから後だけで見る）: "
LINES |= {
    "mid_tiny": MID + "1 単位に満たない荷が 0 口。切が 1,000 口未満なら「確かめられていない」",
    "mid_quantity": MID + "圏の市場で着いた量の合計が、切の 0.97 倍以上",
    "mid_imports": MID + "輸入の実質の額の合計が、切の 0.98 倍以上",
    "mid_collapse": "途中から入: 崩れの数の合計が 切 +15 の内、うち取引の途絶えが 切 +8 の内",
    "mid_growth": "途中から入: 最後の 50 ターンの平均の実質 GDP と最後のターンの人口が、どちらも切の 0.98 倍以上",
    "mid_cpi": "途中から入: 最後のターンの物価指数（島の平均）の、入 ÷ 切 の中央値が 1.05 以下",
    "mid_jump": "途中から入: 値段の跳ね上がり（jump と同じ数え方）",
    "mid_short": MID + "品切れの率（short と同じ数え方）",
    "mid_short_import": MID + "純輸入の財の、買えなかった割合の平均（short_import と同じ数え方）",
}
if a.with_power:
    HC = "途中から家計の電気だけ: "
    LINES |= {
        "hc_collapse": HC + "崩れの数の合計が 切 +15 の内、うち取引の途絶えが 切 +8 の内",
        "hc_growth": HC
        + "最後の 50 ターンの平均の実質 GDP と最後のターンの人口が、どちらも切の 0.98 倍以上",
        "hc_cpi": HC + "最後のターンの物価指数（島の平均）の、入 ÷ 切 の中央値が 1.05 以下",
        "hc_target": HC
        + "目当て: 入にした後、電気の値段が前の形の上限を超え、発電が余っているのに、要る量の 5% も届かなかった島×層×ターン（16 組の合計）が、切の 1 割以下。切が 100 未満なら「確かめられていない」",
        "hc_short": HC + "入にするターンから後の、品切れの率（short と同じ数え方）",
    }
    MB = "途中から荷と家計の電気の 2 つとも: "
    LINES |= {
        "mb_collapse": MB + "崩れの数の合計が 切 +15 の内、うち取引の途絶えが 切 +8 の内",
        "mb_growth": MB
        + "最後の 50 ターンの平均の実質 GDP と最後のターンの人口が、どちらも切の 0.98 倍以上",
        "mb_cpi": MB + "最後のターンの物価指数（島の平均）の、入 ÷ 切 の中央値が 1.05 以下",
        "mb_short": MB + "入にするターンから後の、品切れの率（short と同じ数え方）",
        "mb_short_import": MB
        + "入にするターンから後の、純輸入の財の、買えなかった割合の平均（short_import と同じ数え方）",
    }
tally = {
    "version": 1,
    "script": "tally.py",
    "run_pattern": "^ms-(?P<arm>off|on|mid|hc|mb)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$",
    "pair_by": ["scenario", "seed"],
    "arm": "arm",
    "lines": [{"id": k, "label": v} for k, v in LINES.items()],
}
for part, value in (("ask.json", ask), ("tally.json", tally)):
    with open(os.path.join(here, part), "w", encoding="utf-8") as fh:
        json.dump(value, fh, ensure_ascii=False, indent=1)
print(len(runs), "本", len(LINES), "線")
