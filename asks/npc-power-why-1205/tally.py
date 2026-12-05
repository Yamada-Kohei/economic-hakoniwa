"""npc-power-why-1205 の集計: 石炭の無い島の後半（21〜40 年目）の停電と、石炭の出どころ（島の作り・
市場・商社の輸入・圏の売り）を島ごとに並べる。比べるだけで合否は無い。"""
import argparse
import json
import os
import re

NAME = re.compile(r"^pw-(?P<arm>standard|steam)-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
KEYS = ("power.shortage", "produced", "demand", "supply", "volume", "price", "mines", "coal_plants",
        "plants_short_coal", "warehouse", "bloc_sells_coal", "imports_coal", "buy.trader", "sell.trader")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest")
    ap.add_argument("--out")
    a = ap.parse_args()
    man = json.load(open(a.manifest, encoding="utf-8"))
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(a.manifest))
    lines = ["| 組 | 腕 | 島 | 石炭 | " + " | ".join(KEYS) + " |", "|" + "---|" * (4 + len(KEYS))]
    n = 0
    for name, info in sorted(man["runs"].items()):
        m = NAME.match(name)
        if not m:
            continue
        for p in info.get("artifacts", {}).values():
            if not p.endswith(".json"):
                continue
            d = json.load(open(os.path.join(base, p), encoding="utf-8"))
            if "coal" not in d:
                continue
            n += 1
            for i, isl in sorted(d["islands"].items(), key=lambda kv: int(kv[0])):
                rows = [d["coal"][y][i] for y in d["coal"] if int(y) > 20 and i in d["coal"][y]]
                if not rows:
                    continue
                avg = {k: sum(r.get(k, 0) for r in rows) / len(rows) for k in KEYS}
                has = "有" if "coal" in isl["resources"] else "無"
                lines.append(f"| {m['scenario']} 種{m['seed']} | {m['arm']} | {i} | {has} | "
                             + " | ".join(f"{avg[k]:,.3f}" if avg[k] < 10 else f"{avg[k]:,.0f}" for k in KEYS) + " |")
    os.makedirs(a.out, exist_ok=True)
    open(os.path.join(a.out, "table.md"), "w", encoding="utf-8").write("\n".join(lines) + "\n")
    json.dump({"lines": [{"id": "why-done", "verdict": "pass" if n else "hold", "note": f"{n} 本"}]},
              open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8"), ensure_ascii=False)


if __name__ == "__main__":
    main()
