"""ask.json を作る（price-level-cap-1230 の足し。見ていない種の 16 組を、切と初めから入で。32 本）。

    python3 make.py
"""

import json
import os

COMMIT = "ebd5eff3caa16adce0053e1e1c10cfbb1d7061ca"  # price-level-1228・price-level-cap-1230 と同じ版
NAME = "price-level-cap-more-1230"
pairs = [(k, seed, 500) for k in ("plan", "small") for seed in (5, 6, 7, 8)]
pairs += [("open", seed, 500) for seed in (3, 4)]
pairs += [(k, seed, 300) for k in ("none", "independent", "war") for seed in (3, 4)]
runs = []
for scenario, seed, turns in pairs:
    for arm in ("off", "on"):
        run = f"plc-{arm}-full-{scenario}-s{seed}"
        args = ["--arm", arm, "--scenario", scenario, "--seed", str(seed), "--turns", str(turns)]
        summary = [f"{run}.json", f"{run}.pl.json"]
        runs.append({"name": run, "args": [*args, "--name", run], "summary": summary, "large": []})
ask = {
    "name": NAME,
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
print(NAME, len(runs), "本")
