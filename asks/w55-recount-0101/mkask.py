"""ask.json を作る（6 本）"""
import json, os
runs = []
for s in range(721, 727):
    n = f"w55-recount-open-s{s}"
    runs.append({"name": n, "args": ["--arm", "on", "--scenario", "open", "--seed", str(s), "--turns", "500", "--name", n], "summary": [f"{n}.w55.json", f"{n}.json"], "large": []})
here = os.path.dirname(os.path.abspath(__file__))
json.dump({"name": "w55-recount-0101", "commit": "1500e639476caa5fcdedb5b9909047131b7d8e95", "pool": "any", "files": ["w55_recount.py"], "patches": ["w55.diff"], "needs": [], "runs": runs}, open(os.path.join(here, "ask.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(len(runs), runs[0]["name"], runs[-1]["name"])
