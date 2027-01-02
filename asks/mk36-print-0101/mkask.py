"""ask.json を作る（50 本）"""
import json, os
runs = []
def add(arm, name, *args, gate=False):
    n = f"mk36-{arm}-{name}"
    runs.append({"name": n, "args": ["--arm", arm, *args, "--name", n], "summary": [f"{n}.w55.json"] + ([f"{n}.json"] if gate else []), "large": []})
for arm in ("all", "print"):
    for s in range(731, 739): add(arm, f"mild-s{s}", "--crisis", str(s), "--push", "mild", "--turns", "204")
    for s in range(739, 747): add(arm, f"hard-s{s}", "--crisis", str(s), "--push", "hard", "--turns", "204")
for scene, seeds, turns in (("open", range(721, 727), 500), ("small", range(721, 725), 500), ("plan", (721, 722), 500), ("independent", (721, 722), 300), ("war", (721, 722), 300)):
    for s in seeds: add("all", f"{scene}-s{s}", "--scenario", scene, "--seed", str(s), "--turns", str(turns), gate=True)
add("off", "hard-s739", "--crisis", "739", "--push", "hard", "--turns", "204")
add("off", "open-s721", "--scenario", "open", "--seed", "721", "--turns", "500", gate=True)
here = os.path.dirname(os.path.abspath(__file__))
json.dump({"name": "mk36-print-0101", "commit": "1500e639476caa5fcdedb5b9909047131b7d8e95", "pool": "any", "files": ["mk36_probe.py"], "patches": ["mk36.diff"], "needs": [], "runs": runs}, open(os.path.join(here, "ask.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(len(runs), runs[0]["name"], runs[-1]["name"])
