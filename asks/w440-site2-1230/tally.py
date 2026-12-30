"""w440-site2 の集計: 民営の施設を建てる場所を見込みの利益率で選ぶ切り替え FM-100（firms.site_by_return）と、参入の下見も
その場所で見る切り替え FM-93（firms.entry_at_site）を、2 つとも切・2 つとも入の 32 組で比べ、回す前に決めた線 8 本
（tally.json）を判定する。FM-100 だけ入の腕 site（16 組）は記録だけ。

- 線: 新しく建った農場と牧場のマスの生産性・食料の足りない割合の和・穀物・食べられた割合・崩れの数・実質 GDP と人口・物価・
  施設の倒産
- 立ち止まる条件（合否の線ではない）: 停電・失業率 20% 超え・農場と牧場の倒産
- 参考: 建ったマスの良さ、施設の種類ごとの参入・倒産・閉鎖と建っている数、倒れた施設の新旧、財ごとの足りない割合、止まったわけ
"""

import argparse
import json
import os
import re
import statistics

RUN = re.compile(r"^w440b-(?P<arm>off|on|site)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
PAIRS = 32
ARMS = ("off", "on")
LATE = ("t121_180", "t181_300", "t301_end")  # 121 ターン目から
FOODS = ("fish", "meat", "food", "grain")
LABELS = {"fish": "魚", "meat": "肉", "food": "加工食品", "grain": "穀物"}
KINDS = {
    "farm": "農場", "ranch": "牧場", "fishing_port": "漁港", "food_factory": "食品工場", "hydro_power_plant": "水力発電所",
    "thermal_power_plant": "火力発電所", "lumber_camp": "林業場", "building_materials_plant": "建材工場", "scrap_yard": "回収業者",
}
LAND = ("farm", "ranch")
SITE = 1.05  # 新しく建った農場と牧場のマスの生産性の平均は、切の 1.05 倍以上
LACK = 1.04  # 食料の足りない割合の和（32 組の揺れ ±3.9% の 1 倍）
GRAIN = 1.05
FED, FED_ROOM = 1.1, 42
COLLAPSE_ROOM = 42
GROWTH = 0.98
CPI = 1.05
BUST = 1.05  # 全部の施設の倒産（32 組の揺れ ±1.6% の 3 倍ほど）
HALT = 0.1  # 立ち止まる条件: 悪い側への差が切の 1 割以上で、揺れの 2 倍より大きい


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


def pick(runs, name, at, *parts):
    """値が並び（か辞書）の表 name の、キーの部分が parts と合う物の、at 番目（か名前）の和。"""
    wanted = [None if x is None else x if isinstance(x, tuple) else (x,) for x in parts]
    out = 0
    for r in runs:
        for key, value in r["probe"][name].items():
            cells = key.split("|")
            if all(want is None or cell in want for want, cell in zip(wanted, cells, strict=False)):
                out += value[at]
    return out


VIEWS = {
    "opened": lambda r: pick([r], "sites", 0, LAND, "other"),
    "yield": lambda r: pick([r], "sites", 1, LAND, "other"),
    "lack": lambda r: total([r], "depth", FOODS, "other", LATE),
    "grain": lambda r: total([r], "depth", "grain", "other"),
    "underfed": lambda r: total([r], "underfed"),
    "collapse": lambda r: sum(counts(r).values()),
    "gdp": lambda r: r["probe"]["real_gdp"],
    "people": lambda r: r["probe"]["population"],
    "bust": lambda r: total([r], "events", "facility_bankrupt"),
    "outage": lambda r: pick([r], "power", "short", "other"),
    "jobless": lambda r: pick([r], "jobless", 1, "other"),
    "land_bust": lambda r: total([r], "events", "facility_bankrupt", LAND),
}


def times(off, on, digits=3):
    return f"{on / off:.{digits}f}" if off else "-"


def both(pairs, value):
    """(切の和, 入の和, 組ごとの差の和, その揺れ＝組の差の標準偏差 × √組の数)"""
    off, on = ([value(p[arm]) for p in pairs.values()] for arm in ARMS)
    gaps = [b - a for a, b in zip(off, on, strict=True)]
    wide = statistics.stdev(gaps) * len(gaps) ** 0.5 if len(gaps) > 1 else 0.0
    return sum(off), sum(on), sum(gaps), wide


def words(got, fmt="{:,.0f}"):
    off, on, moved, wide = got
    return f"切 {fmt.format(off)} → 入 {fmt.format(on)}（{times(off, on)} 倍、差 {moved:+,.0f} ± {wide:,.0f}）"


GROUPS = {"農場": ("farm",), "牧場": ("ranch",), "林業場": ("lumber_camp",), "食品工場": ("food_factory",), "店": ("shop", "department_store")}
AGES = {"young": "新しい", "grown": "育った", "given": "前からの"}


def leaving(pairs, arms):
    """倒産と閉鎖の始めを、新しい施設（参入から 48 ターンの内）・育った施設（その後）・前からの施設に分けた表と、参入・施設あたりの割合。"""
    label = {"off": "切", "site": "場所だけ", "on": "2 つとも"}
    runs = {arm: [p[arm] for p in pairs.values()] for arm in arms}
    named = {k for ks in GROUPS.values() for k in ks}
    others = tuple(sorted({key.split("|")[1] for rs in runs.values() for r in rs for key in r["probe"]["events"]} - named)) or ("-",)
    lines = ["", f"### 倒れた施設は新しい物か、前からの物か（{len(pairs)} 組、全部の島。数（生産性の平均））", ""]
    lines += ["| 施設・出来事 | " + " | ".join(label[a] for a in arms) + " |", "|---|" + "---|" * len(arms)]
    for name, kinds in (*GROUPS.items(), ("ほかの施設", others)):
        lines.append(f"| {name}の参入 | " + " | ".join(f"{total(runs[a], 'events', ('private_entry', 'private_entry_small'), kinds):,}" for a in arms) + " |")
        for event, what in (("facility_bankrupt", "倒産"), ("facility_closing", "閉鎖の始め")):
            cells = []
            for a in arms:
                got = {age: [pick(runs[a], "leave", i, event, kinds, None, age) for i in (0, 1)] for age in AGES}
                cells.append("・".join(f"{word} {got[age][0]:,}（{got[age][1] / got[age][0]:,.0f}）" if got[age][0] else f"{word} 0" for age, word in AGES.items()))
            lines.append(f"| {name}の{what} | " + " | ".join(cells) + " |")
    rates = []
    for a in arms:
        bust = total(runs[a], "events", "facility_bankrupt")
        entered = total(runs[a], "events", ("private_entry", "private_entry_small"))
        turns = total(runs[a], "fac_turns")
        young = pick(runs[a], "leave", 0, "facility_bankrupt", None, None, "young")
        rates.append(f"{label[a]} 参入 1 件あたり {bust / max(1, entered):.3f}・施設×ターン 1 万あたり {bust / max(1, turns) * 1e4:.2f}・参入から 48 ターンの内に倒れた割合 {young / max(1, entered):.1%}")
    return [*lines, "", "倒産の割合: " + "、".join(rates)]


def record(pairs):
    """FM-100 だけ入の腕 site の、同じ組の切・入と並べた表（記録だけ。判定しない）。"""
    three = {k: p for k, p in pairs.items() if "site" in p}
    lines = ["", f"### 記録だけ: 場所の選び方（FM-100）だけを入にした腕（{len(three)} 組）", "", "| 見た物 | 切 | 場所だけ | 2 つとも |", "|---|---|---|---|"]
    names = {"lack": "食料の足りない割合の和（121〜）", "outage": "停電の島×ターン", "jobless": "失業率 20% 超え", "collapse": "崩れ", "bust": "倒産",
             "gdp": "実質 GDP", "people": "人口"}
    for name, label in names.items():
        off, site, on = ([VIEWS[name](p[arm]) for p in three.values()] for arm in ("off", "site", "on"))
        def cell(x, off=off):
            gaps = [b - a for a, b in zip(off, x, strict=True)]
            wide = statistics.stdev(gaps) * len(gaps) ** 0.5 if len(gaps) > 1 else 0.0
            return f"{times(sum(off), sum(x))} 倍 ± {wide / sum(off) if sum(off) else 0:.3f}"
        lines.append(f"| {label} | {sum(off):,.0f} | {cell(site)} | {cell(on)} |")
    return lines + (leaving(three, ("off", "site", "on")) if three else [])


def report(pairs):
    whole = len(pairs) == PAIRS
    seen = {name: both(pairs, view) for name, view in VIEWS.items()}
    cpi = [p["on"]["probe"]["cpi_mean"] / p["off"]["probe"]["cpi_mean"] for p in pairs.values() if p["off"]["probe"]["cpi_mean"]]
    middle = statistics.median(cpi) if cpi else 0.0

    def line(name, ok, note):
        return {"id": name, "verdict": "hold" if not whole else ("pass" if ok else "fail"), "note": note}

    s = seen
    good = [s["yield"][k] / s["opened"][k] if s["opened"][k] else 0.0 for k in (0, 1)]
    fed_limit = max(FED * s["underfed"][0], s["underfed"][0] + FED_ROOM)
    verdicts = [
        line("site", good[0] > 0 and good[1] >= SITE * good[0], f"切 {good[0]:,.0f} → 入 {good[1]:,.0f}（{times(*good)} 倍）"),
        line("lack", s["lack"][1] <= LACK * s["lack"][0], words(s["lack"])),
        line("grain", s["grain"][1] <= GRAIN * s["grain"][0], words(s["grain"])),
        line("underfed", s["underfed"][1] <= fed_limit, f"{words(s['underfed'])}。内に収める上限 {fed_limit:,.0f}"),
        line("collapse", s["collapse"][1] <= s["collapse"][0] + COLLAPSE_ROOM, words(s["collapse"])),
        line(
            "growth",
            s["gdp"][0] > 0 and s["gdp"][1] >= GROWTH * s["gdp"][0] and s["people"][1] >= GROWTH * s["people"][0],
            f"実質 GDP {times(*s['gdp'][:2], 4)} 倍、人口 {times(*s['people'][:2], 4)} 倍",
        ),
        line("cpi", 0 < middle <= CPI, f"比の中央値 {middle:.3f}（{len(cpi)} 組）"),
        line("bankrupt", s["bust"][1] <= BUST * s["bust"][0], words(s["bust"])),
    ]
    lines = [f"## 切 → 入（{len(pairs)} / {PAIRS} 組）", ""]
    lines += [f"- {v['id']}: **{v['verdict']}** {v['note']}" for v in verdicts]
    lines += ["", "### 立ち止まる条件（合否の線ではない。回す前に決めた）", ""]
    for label, name in (("停電の島×ターン", "outage"), ("失業率 20% 超えの島×ターン", "jobless"), ("農場と牧場の倒産", "land_bust")):
        off, _, moved, wide = seen[name]
        hit = moved >= HALT * off and moved > 2 * wide
        answer = "保留（組がそろっていない）" if not whole else "**当たる**（入にする前に、数をネオンに見せる）" if hit else "当たらない"
        lines.append(f"- {label}（計画経済でない島。倒産は全部の島）: {words(seen[name])} → {answer}")
    lines += ["", "### 組ごと", "", "| 組 | 食料の足りない割合の和（121〜） | 停電 | 崩れ | 倒産 | 実質 GDP | 人口 | 物価 |", "|---|---|---|---|---|---|---|---|"]
    for (scenario, seed), p in sorted(pairs.items()):
        a, b = p["off"], p["on"]
        cells = [f"{VIEWS[n](a):,.0f} → {VIEWS[n](b):,.0f}" for n in ("lack", "outage", "collapse", "bust")]
        rates = [times(VIEWS[n](a), VIEWS[n](b), 4) for n in ("gdp", "people")]
        level = times(a["probe"]["cpi_mean"], b["probe"]["cpi_mean"])
        lines.append(f"| {scenario}-s{seed} | {' | '.join(cells)} | {' | '.join(rates)} | {level} |")
    lines += ["", "### 参考（計画経済でない島）", "", "| 見た物 | 切 → 入 |", "|---|---|"]
    for g in FOODS:
        lines.append(f"| {LABELS[g]}の足りない割合の和（121〜） | {words(both(pairs, lambda r, g=g: total([r], 'depth', g, 'other', LATE)))} |")
    for kind, label in KINDS.items():
        for event, name in (("private_entry", "参入"), ("facility_bankrupt", "倒産"), ("facility_closing", "閉鎖の始め")):
            lines.append(f"| {label}の{name} | {words(both(pairs, lambda r, k=kind, e=event: total([r], 'events', e, k, 'other')))} |")
        lines.append(f"| {label}の施設×ターン（121〜） | {words(both(pairs, lambda r, k=kind: total([r], 'fac_turns', k, 'other', LATE)))} |")
        for why, name in (("unprofitable_site", "選んだマスで採算が合わない"), ("unprofitable", "見込みで採算が合わない")):
            lines.append(f"| {label}が止まった島×ターン（{name}） | {words(both(pairs, lambda r, k=kind, w=why: total([r], 'blocks', w, k, 'other')))} |")
    lines += ["", "### 新しく建ったマスの良さ（計画経済でない島。平均）", "", "| 施設 | 数 | 生産性 | 肥沃度 | 運賃の率（1 万分の 1） |", "|---|---|---|---|---|"]
    runs = {arm: [p[arm] for p in pairs.values()] for arm in ARMS}
    for kind, label in KINDS.items():
        n = [pick(runs[arm], "sites", 0, kind, "other") for arm in ARMS]
        mean = [[pick(runs[arm], "sites", i, kind, "other") / n[k] if n[k] else 0 for k, arm in enumerate(ARMS)] for i in (1, 2, 3)]
        lines.append(f"| {label} | {n[0]:,} → {n[1]:,} | " + " | ".join(f"{a:,.0f} → {b:,.0f}" for a, b in mean) + " |")
    lines += leaving(pairs, ARMS)
    kinds = sorted({k for p in pairs.values() for r in p.values() for k in counts(r)})
    lines += ["", "崩れの種類: " + "、".join(f"{k} {words(both(pairs, lambda r, k=k: counts(r).get(k, 0)))}" for k in kinds)]
    goods = sorted({k.split("|")[0] for p in pairs.values() for r in p.values() for k in r["probe"]["goods_depth"]})
    moved = sorted(((both(pairs, lambda r, g=g: total([r], "goods_depth", g, "other")), g) for g in goods), key=lambda x: -abs(x[0][2]))
    lines += ["", "財ごとの足りない割合の和（121〜、動きの大きい順）: " + "、".join(f"{g} {words(got)}" for got, g in moved[:12])]
    lines += record(pairs)
    spent = both(pairs, lambda r: r["probe"]["seconds"])
    lines += ["", f"計算の時間（秒の和。機械の混み具合でも変わる）: {words(spent)}"]
    return "\n".join(lines) + "\n", verdicts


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
            key = "probe" if p.endswith(".w440.json") else "summary" if p.endswith(".json") else None
            if key:
                run[key] = load(base, p)
        if len(run) == 2:
            data.setdefault((m["scenario"], int(m["seed"])), {})[m["arm"]] = run
    pairs = {k: v for k, v in data.items() if set(ARMS) <= set(v)}
    text, verdicts = report(pairs)
    switches = {arm: sorted({json.dumps(p[arm]["probe"].get("switch")) for p in pairs.values()}) for arm in ARMS}
    text += f"\n切り替え（どの回しも同じなら腕ごとに 1 つ）: 切 {'／'.join(switches['off'])}、入 {'／'.join(switches['on'])}\n"
    if len(pairs) != PAIRS:
        text = f"（{len(pairs)} / {PAIRS} 組しかそろっていないので、判定は保留）\n\n" + text
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write(text)
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump({"lines": verdicts}, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
