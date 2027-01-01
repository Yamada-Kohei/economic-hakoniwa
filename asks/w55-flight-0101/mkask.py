"""ask.json を作る（64 本）"""
import json
runs = []
def add(name, *args, out=("w55",)):
    for arm in ("off", "on"):
        n = f"w55-{arm}-{name}"
        runs.append({"name": n, "args": ["--arm", arm, *args, "--name", n], "summary": [f"{n}.w55.json"] + ([f"{n}.json"] if "gate" in out else []), "large": []})
for s in range(731, 739): add(f"mild-s{s}", "--crisis", str(s), "--push", "mild", "--turns", "204")
for s in range(739, 747): add(f"hard-s{s}", "--crisis", str(s), "--push", "hard", "--turns", "204")
for scene, seeds, turns in (("open", range(721, 727), 500), ("small", range(721, 725), 500), ("plan", (721, 722), 500), ("independent", (721, 722), 300), ("war", (721, 722), 300)):
    for s in seeds: add(f"{scene}-s{s}", "--scenario", scene, "--seed", str(s), "--turns", str(turns), out=("w55", "gate"))
json.dump({"name": "w55-flight-0101", "commit": "1500e639476caa5fcdedb5b9909047131b7d8e95", "pool": "any", "files": ["w55_probe.py"], "patches": ["w55.diff"], "needs": [], "runs": runs}, open("/tmp/left/w55/ask/ask.json", "w"), ensure_ascii=False, indent=1)
print(len(runs), runs[0], runs[-1])
