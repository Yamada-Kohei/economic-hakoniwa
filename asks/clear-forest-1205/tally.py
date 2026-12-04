"""clear-forest-1205 の集計: NPC ユーザーの森の伐採（clearing.npc）の入を切と並べ、合格線（tally.json・README と同じ文）を判定する。
実質 GDP は同じ組・同じ島どうしの、最後の 100 ターンの平均の 入÷切 の中央値で見る（w329-cap-1204 と同じ）。"""

import argparse
import json
import os
import re
import statistics

NAME = re.compile(r"^fc-(?P<arm>off|on)-(?P<set>long|full)-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
ARMS = ("off", "on")


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def collapse_total(summary):
    c = (summary or {}).get("collapse") or {}
    return sum(c.get("counts", {}).values())


def per_run(dd):
    rows = dd["rows"]
    last = max(r["turn"] for r in rows)
    lo = last - 100
    isl, pop = {}, 0
    for r in rows:
        if r["turn"] >= lo:
            for k, v in r.get("island_real", {}).items():
                isl.setdefault(k, []).append(v)
        if r["turn"] == last:
            pop += r["population"]
    return {"island": {k: statistics.mean(v) for k, v in isl.items()}, "pop": pop}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest")
    ap.add_argument("--out")
    a = ap.parse_args()
    man = json.load(open(a.manifest, encoding="utf-8"))
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(a.manifest))
    acc = {arm: {"n": {"long": 0, "full": 0}, "collapse_full": 0, "short": 0, "long_all": 0,
                 "started": 0, "done": 0, "runs_cleared": 0, "first": [], "forest": 0, "land": 0}
           for arm in ARMS}
    runs = {}
    per = []
    for name, info in sorted(man["runs"].items()):
        m = NAME.match(name)
        if not m:
            continue
        d = {}
        for p in info.get("artifacts", {}).values():
            if p.endswith(".dflt.json"):
                d["dflt"] = load(base, p)
            elif p.endswith(".json"):
                d["summary"] = load(base, p)
        if "dflt" not in d:
            continue
        arm, st = m["arm"], m["set"]
        x = acc[arm]
        x["n"][st] += 1
        col = collapse_total(d.get("summary"))
        if st == "full":
            x["collapse_full"] += col
        s = d["dflt"]["short"]
        x["short"] += sum(s["turns"].values())
        x["long_all"] += sum(s["long_turns"].values())
        c = d["dflt"].get("clear", {})
        x["started"] += c.get("started", 0)
        x["done"] += c.get("done", 0)
        x["runs_cleared"] += 1 if c.get("done", 0) else 0
        if c.get("first_done") is not None:
            x["first"].append(c["first_done"])
        lastd = d["dflt"].get("last", {})
        x["forest"] += lastd.get("forest", 0)
        x["land"] += lastd.get("land", 0)
        per.append(f"| {name} | {col} | {c.get('done', 0)} | {c.get('first_done')} | {lastd.get('forest', 0)} / {lastd.get('land', 0)} |")
        runs[(arm, st, m["scenario"], m["seed"])] = per_run(d["dflt"])

    def pairs(st):
        return [(runs[("off", s, sc, sd)], r) for (arm, s, sc, sd), r in sorted(runs.items())
                if arm == "on" and s == st and ("off", s, sc, sd) in runs]

    def med(vals):
        return statistics.median(vals) if vals else None

    growth = {}
    for st in ("long", "full"):
        ps = pairs(st)
        isl = [b["island"][k] / o["island"][k] for o, b in ps for k in o["island"]
               if k in b["island"] and o["island"][k] > 0 and b["island"][k] > 0]
        pop = [b["pop"] / o["pop"] for o, b in ps if o["pop"]]
        growth[st] = (med(isl), len(isl), med(pop), len(ps))
    off, on = acc["off"], acc["on"]

    def f(n):
        return f"{n:,.0f}"

    lines = ["## 組ごとの合計（長い = plan 種 17〜19 の 1200 ターン、full = full と同じ 16 組）", "",
             "| 数え方 | 切 | 入（NPC が伐採） |", "|---|---|---|"]

    def row(label, g):
        lines.append(f"| {label} | {g(off)} | {g(on)} |")
    row("組の数（長い / full）", lambda x: f"{x['n']['long']} / {x['n']['full']}")
    row("崩れの合計（full 16 組）", lambda x: f(x["collapse_full"]))
    row("品切れの島×財×ターン（全組）", lambda x: f(x["short"]))
    row("長い品切れ（3 ターン以上、全組）", lambda x: f(x["long_all"]))
    row("伐採を始めた数 / 済んだ数（全組）", lambda x: f"{x['started']:,} / {x['done']:,}")
    row("伐採が済んだ組の数", lambda x: f(x["runs_cleared"]))
    row("初めて伐採が済んだターン（中央値）", lambda x: "—" if not x["first"] else f(statistics.median(x["first"])))
    row("最後の森 / 陸地（全組の合計）", lambda x: f"{x['forest']:,} / {x['land']:,}")
    lines += ["", "## 同じ組・同じ島どうしの比（入÷切 の中央値）", ""]
    for st in ("long", "full"):
        gi, ni, gp, np_ = growth[st]
        lines.append(f"- {st}: 島の実質 GDP {'—' if gi is None else f'{gi:.3f}'}（{ni} 島）、人口 {'—' if gp is None else f'{gp:.3f}'}（{np_} 組）")
    lines += ["", "## 組ごと", "", "| 組 | 崩れ | 伐採 | 初めのターン | 最後の森 / 陸地 |", "|---|---|---|---|---|", *per]

    def v(ok):
        return "hold" if ok is None else ("pass" if ok else "fail")

    full16 = off["n"]["full"] == 16 and on["n"]["full"] == 16
    g_ok = None
    if all(growth[st][0] is not None and growth[st][2] is not None for st in ("long", "full")):
        g_ok = all(growth[st][0] >= 0.98 and growth[st][2] >= 0.98 for st in ("long", "full"))
    result = [
        {"id": "fc-works", "verdict": v(on["done"] > 0 and off["done"] == 0 if on["n"]["long"] else None),
         "note": f"切 {off['done']} 入 {on['done']}（済んだ組 {on['runs_cleared']}）"},
        {"id": "fc-shortage", "verdict": v(on["short"] <= 1.05 * off["short"] if off["short"] else None),
         "note": f"切 {off['short']:,} 入 {on['short']:,}"},
        {"id": "fc-long", "verdict": v(on["long_all"] <= 1.05 * off["long_all"] if off["long_all"] else None),
         "note": f"切 {off['long_all']:,} 入 {on['long_all']:,}"},
        {"id": "fc-growth", "verdict": v(g_ok), "note": json.dumps(growth)},
        {"id": "fc-collapse", "verdict": v(on["collapse_full"] - off["collapse_full"] <= 30 if full16 else None),
         "note": f"切 {off['collapse_full']} 入 {on['collapse_full']}"},
    ]
    os.makedirs(a.out, exist_ok=True)
    open(os.path.join(a.out, "table.md"), "w", encoding="utf-8").write("\n".join(lines) + "\n")
    json.dump({"lines": result}, open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8"), ensure_ascii=False)


if __name__ == "__main__":
    main()
