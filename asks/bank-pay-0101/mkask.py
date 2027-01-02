"""ask.json を作る（44 本）"""
import json, os
runs = []
LONG = (("open", range(721, 727)), ("small", range(721, 725)), ("plan", (721, 722)))
def add(arm, scene, seed, turns):
    n = f"bank-{arm}-{scene}-s{seed}"
    how = ["--arm", "pay", "--from", "300"] if arm == "late" else ["--arm", arm]
    runs.append({"name": n, "args": [*how, "--scenario", scene, "--seed", str(seed), "--turns", str(turns), "--name", n], "summary": [f"{n}.w55.json", f"{n}.json"], "large": []})
for arm in ("off", "pay", "late"):
    for scene, seeds in LONG:
        for s in seeds: add(arm, scene, s, 500)
    if arm != "late":
        for scene in ("independent", "war"):
            for s in (721, 722): add(arm, scene, s, 300)
here = os.path.dirname(os.path.abspath(__file__))
json.dump({"name": "bank-pay-0101", "commit": "1500e639476caa5fcdedb5b9909047131b7d8e95", "pool": "any", "files": ["bank_probe.py"], "patches": ["bank.diff", "w524-core.diff"], "needs": [], "runs": runs}, open(os.path.join(here, "ask.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(len(runs), runs[0]["name"], runs[-1]["name"])
