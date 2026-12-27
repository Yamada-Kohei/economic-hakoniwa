"""w393-share-sold-out-1227 の集計: 取り分で止まった家計が買えた分だけの食料の売れ残りを、作る量と設備を増やす合図でも
売り切れとみる切り替え MK-60（market.food_share_sold_out）の切と入を 32 組で比べ、回す前に決めた線 7 本（tally.json）を判定する。

- 線: 端数だけ残って作る量を上げなかった作り手・足りない割合の和・穀物・食べられた割合・崩れの数・実質 GDP と人口・物価
- 参考: 食料ごと・期間ごとの産出・稼働率・原料待ち・値段・捨てた量・参入と倒産、実質の産出、買えなかった割合（会議 #9614）、
  ログの種類、崩れの種類
"""

import argparse
import json
import os
import re
import statistics

RUN = re.compile(r"^w393-(?P<arm>off|on)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
PAIRS = 32
ARMS = ("off", "on")
PERIOD_LABELS = {
    "t1_60": "1〜60",
    "t61_120": "61〜120",
    "t121_180": "121〜180",
    "t181_300": "181〜300",
    "t301_end": "301〜",
}
PERIODS = tuple(PERIOD_LABELS)
LATE = PERIODS[2:]  # 121 ターン目から（線 2 と、参考の欄）
FOODS = ("fish", "meat", "food")  # 魚・肉・加工食品（家計が好みの献立で買う食料）
LABELS = {"fish": "魚", "meat": "肉", "food": "加工食品", "grain": "穀物"}
KINDS = {"fishing_port": "漁港", "ranch": "牧場", "food_factory": "食品工場", "farm": "農場"}
EVENTS = (
    (("private_entry", "private_entry_small"), "民営の参入"),
    (("private_growth", "grade_started"), "建て増し（段の工事も）"),
    ("facility_bankrupt", "倒産"),
    ("facility_closed", "閉鎖"),
)
COLLAPSE_ROOM = 42
FED_ROOM = 42
CATS = (("food", "家計の食料"), ("hh_other", "家計のほかの物"), ("inputs", "施設の原料"), ("build", "工事の資材"), ("repair", "直しの部品"))
LOG_LIST = 25


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def counts(run):
    return (run["summary"].get("collapse") or {}).get("counts") or {}


def total(runs, name, *parts):
    """probe の表 name の、キーの部分が parts と合う数の和（None はどれでも、組はそのどれか）。"""
    wanted = [None if x is None else x if isinstance(x, tuple) else (x,) for x in parts]
    out = 0
    for r in runs:
        for key, value in r["probe"][name].items():
            cells = key.split("|")
            if all(want is None or cell in want for want, cell in zip(wanted, cells, strict=False)):
                out += value
    return out


def lacking(runs, good, p):
    """計画経済でない島の、食料 good の足りない割合の和（期間 p、組ならその全部）。欲しい人がいるのに売りが 1 つも
    ない月は 1 と数える。"""
    return total(runs, "depth", good, p, "other") + total(runs, "no_offer", good, p, "other")


def times(off, on, digits=3):
    return f"{on / off:.{digits}f}" if off else "-"


def report(pairs):
    runs = {arm: [p[arm] for p in pairs.values()] for arm in ARMS}

    def both(name, *parts):
        return [total(runs[arm], name, *parts) for arm in ARMS]

    lines = [
        f"## 切 → 入（{len(pairs)} / {PAIRS} 組）",
        "",
        "| 組 | 端数だけ残って上げなかった作り手 | 足りない割合の和（121〜） | 崩れ | 実質 GDP（最後の 50 ターン平均） | 人口（最後） | 物価指数の比 |",
        "|---|---|---|---|---|---|---|",
    ]
    cpi = []
    for (scenario, seed), p in sorted(pairs.items()):
        a, b = p["off"], p["on"]
        still = [sum(total([r], "blind_still", g, None, "other") for g in FOODS) for r in (a, b)]
        depth = [sum(lacking([r], g, LATE) for g in FOODS) for r in (a, b)]
        cpi.append(b["probe"]["cpi_mean"] / a["probe"]["cpi_mean"] if a["probe"]["cpi_mean"] else 0.0)
        lines.append(
            f"| {scenario}-s{seed} | {still[0]:,} → {still[1]:,} | {depth[0]:,.1f} → {depth[1]:,.1f} "
            f"| {sum(counts(a).values())} → {sum(counts(b).values())} "
            f"| {times(a['probe']['real_gdp'], b['probe']['real_gdp'], 4)} "
            f"| {times(a['probe']['population'], b['probe']['population'], 4)} | {cpi[-1]:.3f} |"
        )
    still = [sum(both("blind_still", g, None, "other")[i] for g in FOODS) for i in (0, 1)]
    depth = [sum(lacking(runs[arm], g, LATE) for g in FOODS) for arm in ARMS]
    grain = both("grain_short", None, "other")
    fed = both("underfed")
    falls = [sum(sum(counts(r).values()) for r in runs[arm]) for arm in ARMS]
    gdp = [sum(r["probe"]["real_gdp"] for r in runs[arm]) for arm in ARMS]
    people = [sum(r["probe"]["population"] for r in runs[arm]) for arm in ARMS]
    middle = statistics.median(cpi) if cpi else 0.0
    whole = len(pairs) == PAIRS
    fed_limit = max(1.1 * fed[0], fed[0] + FED_ROOM)

    def line(name, ok, note):
        return {"id": name, "verdict": "hold" if not whole else ("pass" if ok else "fail"), "note": note}

    def moved(a):
        return f"切 {a[0]:,.0f} → 入 {a[1]:,.0f}（{times(*a)} 倍）"

    verdicts = [
        line("signal", still[1] <= 0.5 * still[0], moved(still)),
        line("depth", depth[1] <= 0.95 * depth[0], moved(depth)),
        line("grain", grain[1] <= 1.1 * grain[0], moved(grain)),
        line("underfed", fed[1] <= fed_limit, f"{moved(fed)}。内に収める上限 {fed_limit:,.0f}"),
        line("collapse", falls[1] <= falls[0] + COLLAPSE_ROOM, f"切 {falls[0]} → 入 {falls[1]}（{falls[1] - falls[0]:+d}）"),
        line(
            "growth",
            gdp[0] > 0 and gdp[1] >= 0.98 * gdp[0] and people[1] >= 0.98 * people[0],
            f"実質 GDP {times(*gdp, 4)} 倍、人口 {times(*people, 4)} 倍",
        ),
        line("cpi", 0 < middle <= 1.05, f"比の中央値 {middle:.3f}（{len(cpi)} 組）"),
    ]

    table = ["", "### 参考（線の外）", "", "| 見た物 | 切 | 入 | 入÷切 |", "|---|---|---|---|"]

    def row(label, pair, fmt="{:,.0f}"):
        table.append(f"| {label} | {fmt.format(pair[0])} | {fmt.format(pair[1])} | {times(*pair)} |")

    for g in (*FOODS, "grain"):
        name = LABELS[g]
        for p in PERIODS:
            row(f"{name}が足りない島×ターン（計画経済でない、{PERIOD_LABELS[p]}）", both("short", g, p, "other"))
            row(f"{name}の足りない割合の和（計画経済でない、{PERIOD_LABELS[p]}）", both("depth", g, p, "other"), "{:,.1f}")
        row(f"{name}のうち、取り分で止まった家計が買えた分だけ残った物", both("short_share", g, None, "other"))
        for p in PERIODS:
            row(f"{name}の、欲しい人がいるのに売りが無い島×ターン（{PERIOD_LABELS[p]}）", both("no_offer", g, p, "other"))
        row(f"{name}の足りない市場で、端数だけ残った作り手（施設×ターン）", both("blind", g, None, "other"))
        row(f"{name}のうち、もう全力の物", both("blind_full", g, None, "other"))
        still_g, stuck_g = both("blind_still", g, None, "other"), both("blind_stuck", g, None, "other")
        row(f"{name}のうち、次のターンの操業目標が上がらなかった物（線 1）", still_g)
        row(f"{name}の、上の行から原料・電力・人手・お金などで動けなかった物を除いた数", [a - b for a, b in zip(still_g, stuck_g, strict=True)])
        for p in PERIODS:
            row(f"{name}の産出（{PERIOD_LABELS[p]}）", both("food_production", g, p))
        row(f"{name}の傷んで捨てた量", both("food_spoiled", g))
        for n in (4, 10):
            row(f"{name}が初めの値段の {n} 倍を超えた島×ターン", both("high", str(n), g))
        ends = [[r["probe"]["price_ratio_end"].get(g) for r in runs[arm]] for arm in ARMS]
        row(
            f"{name}の最後の値段 ÷ 初めの値段（島の中央値の、組の中央値）",
            [statistics.median([x for x in e if x] or [0]) for e in ends],
            "{:.3f}",
        )
    for kind, name in KINDS.items():
        for grp, where in (("other", "計画経済でない"), ("planned", "計画経済")):
            turns = both("fac_turns", kind, grp)
            row(f"{name}の施設×ターン（{where}）", turns)
            rate = both("fac_rate", kind, grp)
            row(f"{name}の稼働率の平均（{where}）", [r / t / 1000 if t else 0 for r, t in zip(rate, turns, strict=True)], "{:.4f}")
            row(f"{name}の原料待ち・割高（{where}）", both("fac_input", kind, grp))
        row(f"{name}の、建て増しの合図の強さ（売り逃した割合の和 ÷ 1000。民営）", [x / 1000 for x in both("missed", kind)])
        for event, what in EVENTS:
            row(f"{name}の{what}", both("events", event, kind))
        for event, what in EVENTS[:2]:
            for p in PERIODS:
                row(f"{name}の{what}（{PERIOD_LABELS[p]}）", both("events", event, kind, None, p))
    for event, what in EVENTS:
        row(f"全部の施設の{what}", both("events", event))
    row("計画経済の島の足りない食料（島×財×ターン）", [sum(both("short", g, None, "planned")[i] for g in FOODS) for i in (0, 1)])
    for grp, where in (("other", "計画経済でない島"), ("planned", "計画経済の島")):
        for p in PERIODS:
            row(f"{where}の実質の産出（{PERIOD_LABELS[p]}）", both("real_output", grp, p))
            row(f"{where}の実質 GDP の和（{PERIOD_LABELS[p]}）", both("real_gdp_by", grp, p))
    row("飢饉の数（崩れの数のうち）", [sum(counts(r).get("famine", 0) for r in runs[arm]) for arm in ARMS])
    row("飢えで亡くなった人", [sum(r["probe"]["starved"] for r in runs[arm]) for arm in ARMS])
    for p in PERIODS:
        row(f"飢えで亡くなった人（{PERIOD_LABELS[p]}）", both("starved_by", None, p))
    for p in PERIODS:
        row(f"食べられた割合が 0.95 未満の島×ターン（{PERIOD_LABELS[p]}）", both("underfed", None, p))
    lines += table
    lines += [
        "",
        "### 参考の欄「買いたい量のうち買えなかった割合」（会議 #9482 の結論 #9614。121 ターン目から）",
        "",
        "| 分け | 切の平均 | 入の平均 | 20% 以上の島×ターン | 50% 以上の島×ターン |",
        "|---|---|---|---|---|",
    ]
    for grp, where in (("other", "計画経済でない"), ("planned", "計画経済")):
        for cat, name in CATS:
            part = (cat, grp, LATE)
            n, sums = both("unmet_n", *part), both("unmet_sum", *part)
            mean = [s / k if k else 0.0 for s, k in zip(sums, n, strict=True)]
            t20, t50 = both("unmet_tail20", *part), both("unmet_tail50", *part)
            lines.append(f"| {where}・{name} | {mean[0]:.4f} | {mean[1]:.4f} | {t20[0]:,} → {t20[1]:,} | {t50[0]:,} → {t50[1]:,} |")
    logs = {k for arm in ARMS for r in runs[arm] for k in r["probe"]["log_kinds"]}
    rows = sorted(((both("log_kinds", k), k) for k in logs), key=lambda x: (-abs(x[0][1] - x[0][0]), x[1]))
    lines += ["", f"### ログの種類（差の大きい順に {LOG_LIST} 行）", "", "| 種類 | 切 → 入 | 入÷切 |", "|---|---|---|"]
    lines += [f"| {k} | {v[0]:,} → {v[1]:,} | {times(*v)} |" for v, k in rows[:LOG_LIST]]
    kinds = sorted({k for arm in ARMS for r in runs[arm] for k, v in counts(r).items() if v})
    lines += ["", "### 崩れの種類", "", "| 種類 | 切 → 入 |", "|---|---|"]
    lines += [f"| {k} | {sum(counts(r).get(k, 0) for r in runs['off'])} → {sum(counts(r).get(k, 0) for r in runs['on'])} |" for k in kinds]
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
            key = "probe" if p.endswith(".w393.json") else "summary" if p.endswith(".json") else None
            if key:
                run[key] = load(base, p)
        if len(run) == 2:
            data.setdefault((m["scenario"], int(m["seed"])), {})[m["arm"]] = run
    pairs = {k: v for k, v in data.items() if set(v) == set(ARMS)}
    lines, verdicts = report(pairs)
    switches = {arm: sorted({json.dumps(p[arm]["probe"].get("switch")) for p in pairs.values()}) for arm in ARMS}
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
