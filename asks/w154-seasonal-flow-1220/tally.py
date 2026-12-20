"""w154-seasonal-flow-1220 の集計: 電気の不足・崩れ・実質 GDP と人口・物価指数を切／入で並べ、合格線
（tally.json）を判定する。気候帯 × 月の電気の不足、水力発電所の月ごとの使う水と湖、発電所の数とログ、
実質の産出の内わけは参考に並べる。"""

import argparse
import json
import os
import re
import statistics

NAME = re.compile(r"^fl-(?P<arm>off|on)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
PAIRS = 16
PERIODS = ("t1_60", "t61_120", "t121_end")
PERIOD_LABELS = {"t1_60": "1〜60", "t61_120": "61〜120", "t121_end": "121〜"}
GROUP_LABELS = {"planned": "計画経済の島", "other": "市場経済・混合経済の島"}
CLIMATES = ("cold", "temperate", "tropical")
CLIMATE_LABELS = {"cold": "寒冷", "temperate": "温帯", "tropical": "熱帯"}
POWER = ("hydro_power_plant", "thermal_power_plant", "nuclear_power_plant")
POWER_LABELS = {"hydro_power_plant": "水力", "thermal_power_plant": "火力", "nuclear_power_plant": "原子力"}
LOGS = ("construction_started", "construction_done", "facility_closing", "facility_bankrupt")
DICTS = (
    "island_turns",
    "shortage",
    "short_supply",
    "blackout",
    "climate_turns",
    "climate_shortage",
    "climate_blackout",
    "electricity",
    "hydro_months",
    "hydro_release",
    "hydro_lake",
    "hydro_dry",
    "plant_turns",
    "plants_end",
    "plant_logs",
    "unemployment",
    "real_output",
    "real_gdp_by",
)
SUMS = ("turns", "starved", "real_gdp", "population")
SHORT_ROOM = 0.01  # 合格線 1: 電気の不足の島×ターンの平均（121〜）の、切からの増え幅の上限


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def total(d, prefix="", suffix=""):
    return sum(v for k, v in (d or {}).items() if k.startswith(prefix) and k.endswith(suffix))


def shortage(f, period="t121_end"):
    """電気の不足の島×ターンの平均（period の）。"""
    n = total(f.get("island_turns"), "", f"|{period}")
    return total(f.get("shortage"), "", f"|{period}") / n if n else 0.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest")
    ap.add_argument("--out")
    a = ap.parse_args()
    with open(a.manifest, encoding="utf-8") as fh:
        man = json.load(fh)
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(a.manifest))
    data = {}
    for name, info in sorted(man["runs"].items()):
        out = {}
        for p in info.get("artifacts", {}).values():
            if p.endswith(".flow.json"):
                out["flow"] = load(base, p)
            elif p.endswith(".json"):
                out["summary"] = load(base, p)
        data[name] = out

    def collapse(d):
        return sum(((d.get("summary") or {}).get("collapse") or {}).get("counts", {}).values())

    tot = {arm: {k: 0 for k in SUMS} | {k: {} for k in DICTS} | {"collapse": 0} for arm in ("off", "on")}
    cpi_ratios = []
    lines = [
        "## full の組（切 → 入）",
        "",
        ("| 組 | 崩れ | 電気の不足（121〜、島×ターンの平均） | 不足 5% 以上の島×ターン（121〜） "
         "| 水力・火力（最後の数） | 実質 GDP（最後の 50 ターン平均） | 人口（最後） | 物価指数（最後） |"),
        "|---|---|---|---|---|---|---|---|",
    ]
    pairs = 0
    for name in sorted(data):
        m = NAME.match(name)
        if not m or m["arm"] != "off":
            continue
        on = name.replace("fl-off-", "fl-on-", 1)
        if "flow" not in data[name] or "flow" not in data.get(on, {}):
            continue
        pairs += 1
        so, sn = data[name]["flow"], data[on]["flow"]
        for arm, d, f in (("off", data[name], so), ("on", data[on], sn)):
            t = tot[arm]
            t["collapse"] += collapse(d)
            for k in SUMS:
                t[k] += f.get(k, 0)
            for k in DICTS:
                for key, v in (f.get(k) or {}).items():
                    t[k][key] = t[k].get(key, 0) + v
        if so.get("cpi_mean"):
            cpi_ratios.append(sn.get("cpi_mean", 0) / so["cpi_mean"])

        def plants(f):
            e = f.get("plants_end") or {}
            return f"{e.get('hydro_power_plant', 0)}・{e.get('thermal_power_plant', 0)}"

        lines.append(
            f"| {m['scenario']}-s{m['seed']} | {collapse(data[name])} → {collapse(data[on])} | "
            f"{shortage(so):.4f} → {shortage(sn):.4f} | "
            f"{total(so.get('blackout'), '', '|t121_end'):,} → {total(sn.get('blackout'), '', '|t121_end'):,} | "
            f"{plants(so)} → {plants(sn)} | "
            f"{so['real_gdp']:,.0f} → {sn['real_gdp']:,.0f} | "
            f"{so['population']:,} → {sn['population']:,} | "
            f"{so.get('cpi_mean', 0):.1f} → {sn.get('cpi_mean', 0):.1f} |"
        )
    o, n = tot["off"], tot["on"]

    def ratio(k):
        return n[k] / o[k] if o[k] else 0.0

    def r(a_, b_):
        return f"{b_ / a_:.3f}" if a_ else "-"

    short_o, short_n = shortage(o), shortage(n)
    cpi_mid = statistics.median(cpi_ratios) if cpi_ratios else 0.0
    lines += [
        "",
        (f"合計: 崩れ 切 {o['collapse']}・入 {n['collapse']}、電気の不足（121〜、島×ターンの平均）"
         f" 切 {short_o:.4f}・入 {short_n:.4f}（{short_n - short_o:+.4f}）、実質 GDP {ratio('real_gdp'):.3f} 倍、"
         f"人口 {ratio('population'):.3f} 倍、物価指数の入÷切の中央値 {cpi_mid:.3f}"),
        "",
        "## 参考（線の外）",
        "",
        ("電気の不足は power.shortage（1 − 使えた電気 ÷ 要る電気）。気候帯 × 月は 13 ターン目からの島×ターン。"
         "水力の使う水は全力の水を 1、湖は全力の水の何か月分か（入だけ）。実質の産出は作った量を島の初めの値段で"
         "数えた額（中間財も含む総産出）。"),
        "",
        "| | 切 | 入 | 入÷切 |",
        "|---|---|---|---|",
    ]
    for grp, label in GROUP_LABELS.items():
        for p in PERIODS:
            key = f"{grp}|{p}"
            n_o, n_n = o["island_turns"].get(key, 0), n["island_turns"].get(key, 0)
            for field, text in (("shortage", "電気の不足の平均"), ("short_supply", "売れて届かなかった割合の平均"),
                                ("unemployment", "失業率の平均")):
                a_ = o[field].get(key, 0) / n_o if n_o else 0
                b_ = n[field].get(key, 0) / n_n if n_n else 0
                lines.append(f"| {text}（{label}、{PERIOD_LABELS[p]}） | {a_:.4f} | {b_:.4f} | |")
            a_, b_ = o["blackout"].get(key, 0), n["blackout"].get(key, 0)
            lines.append(f"| 不足 5% 以上の島×ターン（{label}、{PERIOD_LABELS[p]}） | {a_:,} | {b_:,} | {r(a_, b_)} |")
            a_, b_ = o["electricity"].get(key, 0), n["electricity"].get(key, 0)
            lines.append(f"| 発電量の和（{label}、{PERIOD_LABELS[p]}） | {a_:,.0f} | {b_:,.0f} | {r(a_, b_)} |")
            a_, b_ = o["real_output"].get(key, 0), n["real_output"].get(key, 0)
            lines.append(f"| 実質の産出（{label}、{PERIOD_LABELS[p]}） | {a_:,.0f} | {b_:,.0f} | {r(a_, b_)} |")
            a_, b_ = o["real_gdp_by"].get(key, 0), n["real_gdp_by"].get(key, 0)
            lines.append(f"| 実質 GDP の和（{label}、{PERIOD_LABELS[p]}） | {a_:,.0f} | {b_:,.0f} | {r(a_, b_)} |")
    for c in CLIMATES:
        cells = {}
        for side, name_ in ((o, "off"), (n, "on")):
            row = []
            for mth in range(1, 13):
                key = f"{c}|{mth}"
                k = side["climate_turns"].get(key, 0)
                row.append(f"{side['climate_shortage'].get(key, 0) / k:.3f}" if k else "-")
            cells[name_] = " ".join(row)
        lines.append(f"| 電気の不足の平均（{CLIMATE_LABELS[c]}、1〜12 月） | {cells['off']} | {cells['on']} | |")
        cells = {}
        for side, name_ in ((o, "off"), (n, "on")):
            cells[name_] = " ".join(f"{side['climate_blackout'].get(f'{c}|{mth}', 0):,}" for mth in range(1, 13))
        lines.append(f"| 不足 5% 以上の島×ターン（{CLIMATE_LABELS[c]}、1〜12 月） | {cells['off']} | {cells['on']} | |")
    for c in CLIMATES:
        rel, lake, dry = [], [], []
        for mth in range(1, 13):
            key = f"{c}|{mth}"
            k = n["hydro_months"].get(key, 0)
            rel.append(f"{n['hydro_release'].get(key, 0) / k / 1000:.2f}" if k else "-")
            lake.append(f"{n['hydro_lake'].get(key, 0) / k / 1000:.2f}" if k else "-")
            dry.append(f"{n['hydro_dry'].get(key, 0):,}")
        months = total(n["hydro_months"], f"{c}|")
        lines.append(f"| 水力の使う水の平均（{CLIMATE_LABELS[c]}、1〜12 月、発電所×月 {months:,}） | | {' '.join(rel)} | |")
        lines.append(f"| 水力の湖の水の平均（{CLIMATE_LABELS[c]}、1〜12 月） | | {' '.join(lake)} | |")
        lines.append(f"| 湖が空の水力発電所×月（{CLIMATE_LABELS[c]}、1〜12 月） | | {' '.join(dry)} | |")
    for kind in POWER:
        for p in PERIODS:
            a_, b_ = o["plant_turns"].get(f"{kind}|{p}", 0), n["plant_turns"].get(f"{kind}|{p}", 0)
            lines.append(f"| {POWER_LABELS[kind]}発電所×ターン（{PERIOD_LABELS[p]}） | {a_:,} | {b_:,} | {r(a_, b_)} |")
        a_, b_ = o["plants_end"].get(kind, 0), n["plants_end"].get(kind, 0)
        lines.append(f"| {POWER_LABELS[kind]}発電所の最後の数 | {a_:,} | {b_:,} | {r(a_, b_)} |")
        for log in LOGS:
            a_, b_ = total(o["plant_logs"], f"{log}|{kind}|"), total(n["plant_logs"], f"{log}|{kind}|")
            lines.append(f"| {POWER_LABELS[kind]}発電所の {log} | {a_:,} | {b_:,} | {r(a_, b_)} |")
    lines += [f"| 飢えで亡くなった人 | {o['starved']:,} | {n['starved']:,} | |", ""]
    whole = pairs == PAIRS

    def verdict(ok):
        return "hold" if not whole else ("pass" if ok else "fail")

    short_ok = short_n <= short_o + SHORT_ROOM
    collapse_ok = n["collapse"] <= o["collapse"] + 30
    growth_ok = (
        o["real_gdp"] > 0
        and n["real_gdp"] >= 0.98 * o["real_gdp"]
        and o["population"] > 0
        and n["population"] >= 0.98 * o["population"]
    )
    cpi_ok = bool(cpi_ratios) and cpi_mid <= 1.05
    result = {
        "lines": [
            {
                "id": "shortage",
                "verdict": verdict(short_ok),
                "note": f"切 {short_o:.4f} → 入 {short_n:.4f}（{short_n - short_o:+.4f}）",
            },
            {
                "id": "collapse",
                "verdict": verdict(collapse_ok),
                "note": f"切 {o['collapse']} → 入 {n['collapse']}（{n['collapse'] - o['collapse']:+d}）",
            },
            {
                "id": "growth",
                "verdict": verdict(growth_ok),
                "note": f"実質 GDP {ratio('real_gdp'):.3f} 倍、人口 {ratio('population'):.3f} 倍",
            },
            {
                "id": "cpi",
                "verdict": verdict(cpi_ok),
                "note": f"入÷切 の中央値 {cpi_mid:.3f}（{len(cpi_ratios)} 組）",
            },
        ]
    }
    if not whole:
        lines.insert(0, f"（{pairs} / {PAIRS} 組しかそろっていないので、判定は保留）\n")
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
