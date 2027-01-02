"""ask.json を作る（危機の世界 96 本と、ふだんの世界 32 本）"""
import json, os
crisis, plain = [], []
def add(out, arm, name, *args, gate=False):
    n = f"mk36j-{arm}-{name}"
    out.append({"name": n, "args": ["--arm", arm, *args, "--name", n], "summary": [f"{n}.w55.json"] + ([f"{n}.json"] if gate else []), "large": []})
for jolt in (1, 2, 3):
    for push, seeds in (("hard", range(739, 747)), ("mild", range(731, 739))):
        for s in seeds:
            for arm in ("off", "all"): add(crisis, arm, f"{push}-s{s}-j{jolt}", "--jolt", str(jolt), "--crisis", str(s), "--push", push, "--turns", "204")
for jolt in (1, 2):
    for scene, seeds in (("open", range(721, 727)), ("plan", (721, 722))):
        for s in seeds:
            for arm in ("off", "all"): add(plain, arm, f"{scene}-s{s}-j{jolt}", "--jolt", str(jolt), "--scenario", scene, "--seed", str(s), "--turns", "500", gate=True)
here = os.path.dirname(os.path.abspath(__file__))
name, runs = ("mk36-jolt-0103", crisis) if os.path.exists(os.path.join(here, "judge_jolt.py")) else ("mk36-jolt-plain-0103", plain)
json.dump({"name": name, "commit": "1500e639476caa5fcdedb5b9909047131b7d8e95", "pool": "any", "files": ["mk36_jolt.py"], "patches": ["mk36.diff"], "needs": [], "runs": runs}, open(os.path.join(here, "ask.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(name, len(runs), runs[0]["name"], runs[-1]["name"])
