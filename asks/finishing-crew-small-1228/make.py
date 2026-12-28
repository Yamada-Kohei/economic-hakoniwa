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
runs = []
for seed in range(13, 29):
    for arm in ("off", "on"):
        run = f"fcs-{arm}-full-small-s{seed}"
        args = ["--arm", arm, "--scenario", "small", "--seed", str(seed), "--turns", "500"]
        summary = [f"{run}.json", f"{run}.fc.json", f"{run}.pp.json"]
        runs.append({"name": run, "args": [*args, "--name", run], "summary": summary, "large": []})
ask = {
    "name": "finishing-crew-small-1228",
    "commit": a.commit,
    "pool": "any",
    "files": ["small_people_probe.py", "finishing_crew_probe.py"],
    "patches": [],
    "needs": [],
    "runs": runs,
}
with open(os.path.join(here, "ask.json"), "w", encoding="utf-8") as fh:
    json.dump(ask, fh, ensure_ascii=False, indent=1)
print(ask["name"], len(runs), "本")
