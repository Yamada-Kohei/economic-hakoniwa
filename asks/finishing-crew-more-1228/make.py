"""ask.json を作る（記録だけなので tally.json は無い）。

    python3 make.py --commit <40 桁>
"""

import argparse
import json
import os

ap = argparse.ArgumentParser()
ap.add_argument("--commit", required=True)
a = ap.parse_args()
here = os.path.dirname(os.path.abspath(__file__))
WORLDS = [("plan", s, 500) for s in range(5, 9)]
WORLDS += [("small", s, 500) for s in range(5, 13)]
WORLDS += [("open", s, 500) for s in (3, 4)]
WORLDS += [(k, s, 300) for k in ("none", "independent", "war") for s in (3, 4)]
runs = []
for arm in ("off", "on"):
    for scenario, seed, turns in WORLDS:
        run = f"fcm-{arm}-full-{scenario}-s{seed}"
        args = ["--arm", arm, "--scenario", scenario, "--seed", str(seed), "--turns", str(turns)]
        summary = [f"{run}.json", f"{run}.fc.json"]
        runs.append({"name": run, "args": [*args, "--name", run], "summary": summary, "large": []})
ask = {
    "name": "finishing-crew-more-1228",
    "commit": a.commit,
    "pool": "any",
    "files": ["finishing_crew_probe.py"],
    "patches": [],
    "needs": [],
    "runs": runs,
}
with open(os.path.join(here, "ask.json"), "w", encoding="utf-8") as fh:
    json.dump(ask, fh, ensure_ascii=False, indent=1)
print(ask["name"], len(runs), "本")
