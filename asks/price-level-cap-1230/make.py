"""ask.json を作る。

    python3 make.py            # price-level-cap-1230（初めから入の 16 本と、切の確かめ 1 本）
    python3 make.py --long     # price-level-cap-long-1230（1,200 ターンの記録だけ、4 本）
"""

import argparse
import json
import os

ap = argparse.ArgumentParser()
ap.add_argument("--long", action="store_true")
a = ap.parse_args()
COMMIT = "ebd5eff3caa16adce0053e1e1c10cfbb1d7061ca"  # price-level-1228 と同じ版
if a.long:
    name, kind = "price-level-cap-long-1230", "long"
    pairs = [("on", *x, 1200) for x in (("plan", 1), ("plan", 2), ("open", 1), ("small", 1))]
else:
    name, kind = "price-level-cap-1230", "full"
    pairs = [("on", k, seed, 500) for k in ("plan", "small") for seed in (1, 2, 3, 4)]
    pairs += [("on", "open", seed, 500) for seed in (1, 2)]
    pairs += [("on", k, seed, 300) for k in ("none", "independent", "war") for seed in (1, 2)]
    pairs += [("off", "small", 1, 500)]
runs = []
for arm, scenario, seed, turns in pairs:
    run = f"plc-{arm}-{kind}-{scenario}-s{seed}"
    args = ["--arm", arm, "--scenario", scenario, "--seed", str(seed), "--turns", str(turns)]
    summary = [f"{run}.json", f"{run}.pl.json"]
    runs.append({"name": run, "args": [*args, "--name", run], "summary": summary, "large": []})
ask = {
    "name": name,
    "commit": COMMIT,
    "pool": "any",
    "files": ["price_level_probe.py"],
    "patches": ["price_level_cap.diff"],
    "needs": [],
    "runs": runs,
}
here = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(here, "ask.json"), "w", encoding="utf-8") as fh:
    json.dump(ask, fh, ensure_ascii=False, indent=1)
print(name, len(runs), "本")
