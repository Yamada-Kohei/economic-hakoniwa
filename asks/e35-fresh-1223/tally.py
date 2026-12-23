"""e35-fresh-1223 の集計: 鉄くずと都市鉱山（recycling.enabled）の切と入を、まだ使っていない種の 32 組で比べ、回す前に
決めた線 5 本（tally.json）を判定する。

- 線: 鉄くずの回収の割合・崩れの数・401 ターン目からの品切れ・実質 GDP と人口・物価
- 参考: 崩れの種類、401 ターン目からの品切れを財ごとに、自動車部品・自動車・アルミの品切れの島×ターンと産出
"""

import argparse
import json
import os
import re
import statistics

RUN = re.compile(r"^e35f-(?P<arm>off|on)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
PAIRS = 32
LATE_WORLDS = ("plan", "open")
LATE_PAIRS = 12
LATE_FROM = 400
COLLAPSE_ROOM = 42
LATE_ROOM = 24
STEP = 4
WAVE_GOODS = ("auto_parts", "automobile", "aluminium", "steel", "machinery")
# 前の比べ（e35-combo-1223、種 1〜4、重さの運賃は切）
BEFORE = (
    "崩れ 305 → 341（+36、線 +30 の外）、401 ターン目からの品切れ（plan・open の 6 組）25 → 60、回収 0.564、"
    "実質 GDP 1.0146 倍、人口 0.9985 倍、物価の中央値 0.996"
)


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def found(run, kind=None):
    rows = (run["summary"].get("collapse") or {}).get("found") or []
    return [r for r in rows if kind is None or r["kind"] == kind]


def counts(run):
    return (run["summary"].get("collapse") or {}).get("counts") or {}


def late(run):
    """401 ターン目から後に始まった「品切れ」の島の数（関門と同じ数え方。島ごとに最初の 1 件）。"""
    return [r for r in found(run, "stockout") if r["first"] > LATE_FROM]


def scrap(runs, key):
    return sum(r["probe"]["scrap"].get(f"{key}|other", 0) for r in runs)


def waves(runs, label, good):
    """401 ターン目からの、wave_probe の数えの和。"""
    return sum(
        row.get(f"{label}|{good}", 0) for r in runs for k, row in r["wave"]["rows"].items() if int(k) * STEP >= LATE_FROM
    )


def ratio(off, on):
    return f"{on / off:.4f}" if off else "-"


def report(pairs):
    offs, ons = [p["off"] for p in pairs.values()], [p["on"] for p in pairs.values()]
    lines = [
        f"## 切 → 入（{len(pairs)} / {PAIRS} 組）",
        "",
        "| 組 | 崩れ | 401 ターン目からの品切れ | 実質 GDP（最後の 50 ターン平均） | 人口（最後） | 物価指数の比 |",
        "|---|---|---|---|---|---|",
    ]
    cpi = []
    for (scenario, seed), p in sorted(pairs.items()):
        a, b = p["off"], p["on"]
        cpi.append(b["probe"]["cpi_mean"] / a["probe"]["cpi_mean"])
        lines.append(
            f"| {scenario}-s{seed} | {sum(counts(a).values())} → {sum(counts(b).values())} | {len(late(a))} → {len(late(b))} "
            f"| {ratio(a['probe']['real_gdp'], b['probe']['real_gdp'])} | {ratio(a['probe']['population'], b['probe']['population'])} "
            f"| {cpi[-1]:.3f} |"
        )
    total = {arm: sum(sum(counts(r).values()) for r in runs) for arm, runs in (("off", offs), ("on", ons))}
    far = {k: p for k, p in pairs.items() if k[0] in LATE_WORLDS}
    slow = {arm: sum(len(late(p[arm])) for p in far.values()) for arm in ("off", "on")}
    gdp = sum(r["probe"]["real_gdp"] for r in ons) / max(1, sum(r["probe"]["real_gdp"] for r in offs))
    people = sum(r["probe"]["population"] for r in ons) / max(1, sum(r["probe"]["population"] for r in offs))
    middle = statistics.median(cpi) if cpi else 0.0
    put, got = scrap(ons, "in"), scrap(ons, "got")
    back = got / put if put else 0.0
    whole = len(pairs) == PAIRS

    def line(name, ok, note, ready=whole):
        return {"id": name, "verdict": "hold" if not ready else ("pass" if ok else "fail"), "note": note}

    verdicts = [
        line("recovery", back >= 0.5, f"{back:.3f}"),
        line("collapse", total["on"] <= total["off"] + COLLAPSE_ROOM, f"切 {total['off']} → 入 {total['on']}（{total['on'] - total['off']:+d}）"),
        line(
            "late_stockout",
            slow["on"] <= slow["off"] + LATE_ROOM,
            f"切 {slow['off']} → 入 {slow['on']}（{slow['on'] - slow['off']:+d}、{len(far)} 組）",
            whole and len(far) == LATE_PAIRS,
        ),
        line("growth", gdp >= 0.98 and people >= 0.98, f"実質 GDP {gdp:.4f} 倍、人口 {people:.4f} 倍"),
        line("cpi", middle <= 1.05, f"比の中央値 {middle:.3f}（{len(cpi)} 組）"),
    ]
    kinds = sorted({k for r in offs + ons for k, v in counts(r).items() if v})
    lines += ["", f"前の比べ（種 1〜4、重さの運賃は切）: {BEFORE}", "", "### 崩れの種類（線の外の参考）", "", "| 種類 | 切 → 入 |", "|---|---|"]
    lines += [f"| {k} | {sum(counts(r).get(k, 0) for r in offs)} → {sum(counts(r).get(k, 0) for r in ons)} |" for k in kinds]
    goods = {}
    for i, runs in enumerate((offs, ons)):
        for r in runs:
            for hit in late(r):
                for g in hit.get("what") or ["-"]:
                    goods.setdefault(g, [0, 0])[i] += 1
    lines += [
        "",
        "### 401 ターン目からの品切れの島（財ごと。1 つの島に財がいくつもあることがある。全部の組）",
        "",
        "| 財 | 切 → 入 |",
        "|---|---|",
    ]
    lines += [f"| {g} | {a} → {b} |" for g, (a, b) in sorted(goods.items(), key=lambda x: -sum(x[1]))[:20]]
    near = [[p[arm] for p in far.values()] for arm in ("off", "on")]
    lines += ["", "### 401 ターン目から後の財の動き（plan・open の組の和）", "", "| 財 | 品切れの島×ターン | 産出 | 圏の売り |", "|---|---|---|---|"]
    for g in WAVE_GOODS:
        cells = [" → ".join(f"{waves(runs, label, g):,.0f}" for runs in near) for label in ("品切れの島", "産出", "圏の売り")]
        lines.append(f"| {g} | " + " | ".join(cells) + " |")
    starved = [sum(r["probe"]["starved"] for r in runs) for runs in (offs, ons)]
    lines += ["", f"飢えで亡くなった人 {starved[0]:,} → {starved[1]:,}"]
    return lines, verdicts


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    with open(a.manifest, encoding="utf-8") as fh:
        man = json.load(fh)
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(a.manifest))
    data = {}
    for name, info in sorted(man["runs"].items()):
        m = RUN.match(name)
        if not m:
            continue
        run = {}
        for p in info.get("artifacts", {}).values():
            key = "probe" if p.endswith(".lf1c.json") else "wave" if p.endswith(".wave.json") else "summary" if p.endswith(".json") else None
            if key:
                run[key] = load(base, p)
        if len(run) == 3:
            data.setdefault((m["scenario"], int(m["seed"])), {})[m["arm"]] = run
    pairs = {k: v for k, v in data.items() if set(v) == {"off", "on"}}
    lines, verdicts = report(pairs)
    switches = {
        arm: sorted({json.dumps([p[arm]["probe"].get("switches"), p[arm]["wave"].get("switches")], sort_keys=True) for p in pairs.values()})
        for arm in ("off", "on")
    }
    lines += ["", f"切り替え（どの回しも同じなら腕ごとに 1 つ）: 切 {'／'.join(switches['off'])}、入 {'／'.join(switches['on'])}"]
    if len(pairs) != PAIRS:
        lines.insert(0, f"（{len(pairs)} / {PAIRS} 組しかそろっていないので、判定は保留）\n")
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump({"lines": verdicts}, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
