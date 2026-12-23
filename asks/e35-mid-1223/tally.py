"""e35-mid-1223 の集計: 鉄くずと都市鉱山（recycling.enabled）を途中から入にした 32 本を、e35-fresh-1223 の切の腕（同じ版・
同じ種。off-fresh-1223.json に写してある）と比べ、回す前に決めた線 5 本（tally.json）を判定する。"""

import argparse
import json
import os
import re
import statistics

RUN = re.compile(r"^e35h-mid-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
PAIRS = 32
LATE_WORLDS, LATE_FROM, LATE_ROOM = ("plan", "open"), 400, 24
COLLAPSE_ROOM = 21
SCRAP = {"iron_scrap", "copper_scrap"}


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    man = load("", a.manifest)
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(a.manifest))
    off = load(os.path.dirname(os.path.abspath(__file__)), "off-fresh-1223.json")
    rows, late, cpi, moved, bad = [], [0, 0], [], {"scrap_yard": 0, "electric_furnace": 0, "集めた鉄くず": 0}, []
    total, gdp, people, starved, kinds, only = [0, 0], [0, 0], [0, 0], [0, 0], {}, 0
    for name, info in sorted(man["runs"].items()):
        m = RUN.match(name)
        arts = list(info.get("artifacts", {}).values())
        if not m or len(arts) < 2:
            continue
        probe = next(load(base, p) for p in arts if p.endswith(".e35e.json"))
        run = next(load(base, p) for p in arts if p.endswith(".json") and not p.endswith(".e35e.json"))
        key = f"{m['scenario']}-s{m['seed']}"
        o, found = off[key], run["collapse"]["found"]
        if probe["flipped"] != (301 if run["turns"] == 500 else 151) or probe["discarded"] is None:
            bad.append(key)
        counts = {k: v for k, v in run["collapse"]["counts"].items() if v}
        n = [sum(o["counts"].values()), sum(counts.values())]
        slow = [o["late_stockout"], sum(r["kind"] == "stockout" and r["first"] > LATE_FROM for r in found)]
        for i in (0, 1):
            total[i] += n[i]
            late[i] += slow[i] if m["scenario"] in LATE_WORLDS else 0
            for k, v in (o["counts"], counts)[i].items():
                kinds.setdefault(k, [0, 0])[i] += v
        only += sum(bool(r["what"]) and set(r["what"]) <= SCRAP for r in found)
        for acc, k in ((gdp, "real_gdp"), (people, "population"), (starved, "starved")):
            acc[0] += o[k]
            acc[1] += probe[k]
        cpi.append(probe["cpi_mean"] / o["cpi_mean"])
        for kind in ("scrap_yard", "electric_furnace"):
            moved[kind] += sum(v for k, v in probe["facilities"].items() if k.startswith(f"{kind}/"))
        moved["集めた鉄くず"] += sum(v for k, v in probe["collected"].items() if k.startswith("iron_scrap|"))
        rows.append(
            f"| {key} | {n[0]} → {n[1]} | {slow[0]} → {slow[1]} | {probe['real_gdp'] / o['real_gdp']:.4f} "
            f"| {probe['population'] / o['population']:.4f} | {cpi[-1]:.3f} |"
        )
    whole = len(rows) == PAIRS and not bad
    r_gdp, r_people = gdp[1] / max(1, gdp[0]), people[1] / max(1, people[0])
    middle = statistics.median(cpi) if cpi else 0.0

    def line(name, ok, note):
        return {"id": name, "verdict": "hold" if not whole else ("pass" if ok else "fail"), "note": note}

    verdicts = [
        line("moved", all(v > 0 for v in moved.values()), "、".join(f"{k} {v:,.0f}" for k, v in moved.items())),
        line("collapse", total[1] <= total[0] + COLLAPSE_ROOM, f"切 {total[0]} → 途中から入 {total[1]}（{total[1] - total[0]:+d}）"),
        line("late_stockout", late[1] <= late[0] + LATE_ROOM, f"切 {late[0]} → 途中から入 {late[1]}（{late[1] - late[0]:+d}）"),
        line("growth", r_gdp >= 0.98 and r_people >= 0.98, f"実質 GDP {r_gdp:.4f} 倍、人口 {r_people:.4f} 倍"),
        line("cpi", middle <= 1.05, f"比の中央値 {middle:.3f}（{len(cpi)} 組）"),
    ]
    lines = [
        *([f"（{len(rows)} / {PAIRS} 組。途中で入に替わっていない回し: {bad or 'なし'}。判定は保留）", ""] if not whole else []),
        f"## 切（e35-fresh-1223）→ 途中から入（{len(rows)} / {PAIRS} 組）",
        "",
        "| 組 | 崩れ | 401 ターン目からの品切れ | 実質 GDP（最後の 50 ターン平均） | 人口（最後） | 物価指数の比 |",
        "|---|---|---|---|---|---|",
        *rows,
        "",
        "| 崩れの種類 | 切 → 途中から入 |",
        "|---|---|",
        *(f"| {k} | {v[0]} → {v[1]} |" for k, v in sorted(kinds.items())),
        "",
        f"鉄くず・銅くずだけの品切れと約定なし（切の世界には無い品）: {only} 件。飢えで亡くなった人 {starved[0]:,} → {starved[1]:,}",
    ]
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump({"lines": verdicts}, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
