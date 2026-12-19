"""po73-founding-chem-1220 の集計: 寒い島と温帯・熱帯の島の衣料の充足率が 6 割未満の島×ターン・崩れ・実質 GDP と
人口・物価指数を切／入で並べ、合格線（tally.json）を判定する。建国の化学繊維の繊維工場の残り方、衣料の産出と
輸出入、実質の産出の内わけ（寒い島／ほか・財ごと）、製油所と化学品の産出は参考に並べる。"""

import argparse
import json
import os
import re
import statistics

NAME = re.compile(r"^fc-(?P<arm>off|on)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
PAIRS = 16
PERIODS = ("t1_60", "t61_120", "t121_end")
PERIOD_LABELS = {"t1_60": "1〜60", "t61_120": "61〜120", "t121_end": "121〜"}
GROUPS = ("cold", "warm")
GROUP_LABELS = {"cold": "寒い島", "warm": "温帯・熱帯の島"}
DICTS = (
    "under60",
    "fill_sum",
    "island_turns",
    "mills_vanished",
    "cloth",
    "goods",
    "real_output",
    "real_output_goods",
    "real_gdp_by",
)
SUMS = ("turns", "starved", "real_gdp", "population")


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def early(f, grp):
    """1〜120 ターンの 6 割未満の島×ターン。"""
    u = f.get("under60") or {}
    return u.get(f"{grp}|t1_60", 0) + u.get(f"{grp}|t61_120", 0)


def fill_mean(f, grp, p):
    n = (f.get("island_turns") or {}).get(f"{grp}|{p}", 0)
    return (f.get("fill_sum") or {}).get(f"{grp}|{p}", 0) / n if n else 0.0


def mills_alive(f, regime, turn):
    """建国の化学繊維の繊維工場のうち、turn ターンの終わりに残っていた数 / 全部（体制ごと）。"""
    recs = [r for r in (f.get("founding_mills") or {}).values() if r[1] == regime]
    alive = sum(1 for r in recs if r[2] is None or r[2] > turn)
    return alive, len(recs)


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
            if p.endswith(".chem.json"):
                out["chem"] = load(base, p)
            elif p.endswith(".json"):
                out["summary"] = load(base, p)
        data[name] = out

    def collapse(d):
        return sum(
            ((d.get("summary") or {}).get("collapse") or {}).get("counts", {}).values()
        )

    tot = {
        arm: {k: 0 for k in SUMS}
        | {k: {} for k in DICTS}
        | {"collapse": 0, "mills": {}}
        for arm in ("off", "on")
    }
    cpi_ratios = []
    lines = [
        "## full の組（切 → 入）",
        "",
        "| 組 | 崩れ | 寒い島の 6 割未満の島×ターン（1〜120） | 温帯・熱帯の島の 6 割未満の島×ターン（1〜120） "
        "| 寒い島の充足率の平均（1〜60） | 建国の化学繊維の工場の T60 の残り（計画経済 / ほか） "
        "| 実質 GDP（最後の 50 ターン平均） | 人口（最後） | 物価指数（最後） |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    pairs = 0
    for name in sorted(data):
        m = NAME.match(name)
        if not m or m["arm"] != "off":
            continue
        on = name.replace("fc-off-", "fc-on-", 1)
        if "chem" not in data[name] or "chem" not in data.get(on, {}):
            continue
        pairs += 1
        fo, fn = data[name]["chem"], data[on]["chem"]
        for arm, d, f in (("off", data[name], fo), ("on", data[on], fn)):
            t = tot[arm]
            t["collapse"] += collapse(d)
            for k in SUMS:
                t[k] += f.get(k, 0)
            for k in DICTS:
                for key, v in (f.get(k) or {}).items():
                    t[k][key] = t[k].get(key, 0) + v
            for regime in ("planned", "other"):
                for turn in (12, 24, 60, 120):
                    alive, n = mills_alive(f, regime, turn)
                    cell = t["mills"].setdefault(f"{regime}|{turn}", [0, 0])
                    cell[0] += alive
                    cell[1] += n
        if fo.get("cpi_mean"):
            cpi_ratios.append(fn.get("cpi_mean", 0) / fo["cpi_mean"])

        def alive60(f):
            ap_, np_ = mills_alive(f, "planned", 60)
            ao, no = mills_alive(f, "other", 60)
            return f"{ap_}/{np_}・{ao}/{no}"

        lines.append(
            f"| {m['scenario']}-s{m['seed']} | {collapse(data[name])} → {collapse(data[on])} | "
            f"{early(fo, 'cold'):,} → {early(fn, 'cold'):,} | {early(fo, 'warm'):,} → {early(fn, 'warm'):,} | "
            f"{fill_mean(fo, 'cold', 't1_60'):.3f} → {fill_mean(fn, 'cold', 't1_60'):.3f} | "
            f"{alive60(fo)} → {alive60(fn)} | "
            f"{fo['real_gdp']:,.0f} → {fn['real_gdp']:,.0f} | "
            f"{fo['population']:,} → {fn['population']:,} | "
            f"{fo.get('cpi_mean', 0):.1f} → {fn.get('cpi_mean', 0):.1f} |"
        )
    o, n = tot["off"], tot["on"]

    def ratio(k):
        return n[k] / o[k] if o[k] else 0.0

    def r(a_, b_):
        return f"{b_ / a_:.3f}" if a_ else "-"

    cold_o = sum(o["under60"].get(f"cold|{p}", 0) for p in ("t1_60", "t61_120"))
    cold_n = sum(n["under60"].get(f"cold|{p}", 0) for p in ("t1_60", "t61_120"))
    warm_o = sum(o["under60"].get(f"warm|{p}", 0) for p in ("t1_60", "t61_120"))
    warm_n = sum(n["under60"].get(f"warm|{p}", 0) for p in ("t1_60", "t61_120"))
    cpi_mid = statistics.median(cpi_ratios) if cpi_ratios else 0.0
    lines += [
        "",
        f"合計: 崩れ 切 {o['collapse']}・入 {n['collapse']}、寒い島の 6 割未満の島×ターン（1〜120）切 {cold_o:,}・"
        f"入 {cold_n:,}、温帯・熱帯の島 切 {warm_o:,}・入 {warm_n:,}、実質 GDP {ratio('real_gdp'):.3f} 倍、"
        f"人口 {ratio('population'):.3f} 倍、物価指数の入÷切の中央値 {cpi_mid:.3f}",
        "",
        "## 参考（線の外）",
        "",
        "量は内部の値（1000 で割ると計算の単位）。実質の産出は作った量を島の初めの値段で数えた額（中間財も含む総産出）。",
        "",
        "| | 切 | 入 | 入÷切 |",
        "|---|---|---|---|",
    ]
    for grp in GROUPS:
        for p in PERIODS:
            key = f"{grp}|{p}"
            lines.append(
                f"| {GROUP_LABELS[grp]}の衣料の充足率の平均（{PERIOD_LABELS[p]}） | {fill_mean(o, grp, p):.3f} | "
                f"{fill_mean(n, grp, p):.3f} | |"
            )
            lines.append(
                f"| {GROUP_LABELS[grp]}の 6 割未満の島×ターン（{PERIOD_LABELS[p]}） | {o['under60'].get(key, 0):,} | "
                f"{n['under60'].get(key, 0):,} | {r(o['under60'].get(key, 0), n['under60'].get(key, 0))} |"
            )
    for regime, label in (("planned", "計画経済"), ("other", "計画経済のほか")):
        for turn in (12, 24, 60, 120):
            a_, b_ = (
                o["mills"].get(f"{regime}|{turn}", [0, 0]),
                n["mills"].get(f"{regime}|{turn}", [0, 0]),
            )
            lines.append(
                f"| 建国の化学繊維の繊維工場の残り（{label}、T{turn}） | {a_[0]}/{a_[1]} | {b_[0]}/{b_[1]} | |"
            )
    for key in sorted(set(o["mills_vanished"]) | set(n["mills_vanished"])):
        grp, regime = key.split("|")
        lines.append(
            f"| 消えた繊維工場（{GROUP_LABELS[grp]}・{'計画経済' if regime == 'planned' else 'ほか'}） | "
            f"{o['mills_vanished'].get(key, 0):,} | {n['mills_vanished'].get(key, 0):,} | |"
        )
    for grp in GROUPS:
        for kind, label in (
            ("production", "産出"),
            ("export", "輸出"),
            ("import", "輸入"),
        ):
            for p in PERIODS:
                key = f"{grp}|{p}|{kind}"
                a_, b_ = o["cloth"].get(key, 0), n["cloth"].get(key, 0)
                lines.append(
                    f"| {GROUP_LABELS[grp]}の衣料の{label}（{PERIOD_LABELS[p]}） | {a_:,.0f} | {b_:,.0f} | {r(a_, b_)} |"
                )
    for grp in GROUPS:
        for p in PERIODS:
            key = f"{grp}|{p}"
            a_, b_ = o["real_output"].get(key, 0), n["real_output"].get(key, 0)
            lines.append(
                f"| {GROUP_LABELS[grp]}の実質の産出（{PERIOD_LABELS[p]}） | {a_:,.0f} | {b_:,.0f} | {r(a_, b_)} |"
            )
            a_, b_ = o["real_gdp_by"].get(key, 0), n["real_gdp_by"].get(key, 0)
            lines.append(
                f"| {GROUP_LABELS[grp]}の実質 GDP の和（{PERIOD_LABELS[p]}） | {a_:,.0f} | {b_:,.0f} | {r(a_, b_)} |"
            )
    for p in PERIODS:
        diffs = []
        for key in set(o["real_output_goods"]) | set(n["real_output_goods"]):
            pp, good = key.split("|", 1)
            if pp == p:
                a_, b_ = (
                    o["real_output_goods"].get(key, 0),
                    n["real_output_goods"].get(key, 0),
                )
                diffs.append((b_ - a_, good, a_, b_))
        diffs.sort(key=lambda x: -abs(x[0]))
        total = sum(d[0] for d in diffs)
        lines.append(
            f"| 実質の産出の切との差の合計（{PERIOD_LABELS[p]}） | | {total:+,.0f} | |"
        )
        for d, good, a_, b_ in diffs[:8]:
            lines.append(
                f"| 　うち {good}（{PERIOD_LABELS[p]}、差の大きい順） | {a_:,.0f} | {b_:,.0f} | {r(a_, b_)} |"
            )
    lines += [f"| 飢えで亡くなった人 | {o['starved']:,} | {n['starved']:,} | |", ""]
    whole = pairs == PAIRS

    def verdict(ok):
        return "hold" if not whole else ("pass" if ok else "fail")

    if cold_o > 0:
        cold_ok = cold_n <= 0.5 * cold_o
        cold_note = f"切 {cold_o:,} → 入 {cold_n:,}（{cold_n / cold_o:.3f} 倍）"
    else:
        cold_ok = cold_n == 0
        cold_note = f"切 0 → 入 {cold_n:,}"
    warm_limit = max(1.1 * warm_o, warm_o + 30)
    warm_ok = warm_n <= warm_limit
    warm_note = f"切 {warm_o:,} → 入 {warm_n:,}（内に収める上限 {warm_limit:,.0f}）"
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
            {"id": "cold", "verdict": verdict(cold_ok), "note": cold_note},
            {"id": "warm", "verdict": verdict(warm_ok), "note": warm_note},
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
