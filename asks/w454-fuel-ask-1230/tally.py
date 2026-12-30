"""w454-fuel-ask の集計: 燃料の切れる発電所が売れ残りの燃料を言い値で買い足す直し（FM-103 power.fuel_pays_ask）を、w444-planned-1230 の
同じ版・同じ種の腕（w444-base.json。w444 の答えから、この台本の --trim で抜き出した物）と 32 組で比べ、回す前に決めた線（tally.json）を判定する。

- 線: 石炭の値段で止まった火力・ほかの島の停電（どちらも 61〜180 ターン目）・ほかの島の実質 GDP・石炭と電気の値段（元の腕も回した 8 組）・
  ほかの島の食料の足りない割合の和・食べられた割合・崩れの数・実質 GDP と人口・物価
- 立ち止まる条件（合否の線ではない）: 失業率 20% 超え・施設の倒産・施設の閉鎖・計画経済の島の停電・ほかの島の停電（全期間）
- 参考: 停電の月の発電所の止まっているわけ、言い値で買った量、期間ごとの停電、施設の数

抜き出し: python3 tally.py --trim <w444 の答えを広げたフォルダ> --arm off|on --out w444-base.json
"""

import argparse
import glob
import json
import os
import re
import statistics

NAME = re.compile(r"^w4(?:44|54)-(?P<arm>[a-z]+)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
NEW = {"off": "ask", "on": "both"}  # 元の腕 → FM-103 を足した腕
PAIRS, PRICE_PAIRS = 32, 8
YOUNG = ("t61_120", "t121_180")  # 海外の商人のいる間
FROM61 = (*YOUNG, "t181_300", "t301_end")
SPANS = ("t1_60", *FROM61)
FOODS = ("fish", "meat", "food", "grain")
KINDS = {"thermal_power_plant": "火力発電所", "mine": "鉱山", "trading": "商社"}
COAL = "input_price:coal"
STOPS = 0.5
OUTAGE = 0.90  # 32 組の揺れ ±7〜10%。石炭の値段で止まった火力のある停電は、前の版の数えで 23%
GDP = 0.99
PRICE = {"coal": ("石炭", 1.10), "electricity": ("電気", 1.05)}
LACK = 1.08
FED, FED_ROOM = 1.1, 42
COLLAPSE_ROOM = 42
GROWTH = 0.98
CPI = 1.05
HALT = 0.1  # 立ち止まる条件: 悪い側への差が元の腕の 1 割以上で、揺れの 2 倍より大きい


def fits(key, parts):
    wanted = [None if x is None else x if isinstance(x, tuple) else (x,) for x in parts]
    return all(want is None or cell in want for want, cell in zip(wanted, key.split("|"), strict=False))


def total(run, name, *parts):
    """run の表 name の、キーの部分が parts と合う数の和（None はどれでも、組はそのどれか）。"""
    return sum(v for k, v in run[name].items() if fits(k, parts))


def pick(run, name, at, *parts):
    """値が並び（か辞書）の表 name の、キーの部分が parts と合う物の、at 番目（か名前）の和。"""
    return sum(v[at] for k, v in run[name].items() if fits(k, parts))


def trim(probe, summary):
    """集計に使う表だけを残す（元の腕と新しい腕で、同じ形にする）。"""
    out = {k: probe[k] for k in ("switch", "turns", "power", "power_why", "real_gdp_by", "underfed", "jobless", "real_gdp", "population", "cpi_mean", "seconds")}
    out["depth"] = {k: v for k, v in probe["depth"].items() if fits(k, (FOODS, "other"))}
    out["bust"], out["closing"] = ({k: v for k, v in probe["events"].items() if k.startswith(f"{ev}|")} for ev in ("facility_bankrupt", "facility_closing"))
    out["fac_turns"] = {k: v for k, v in probe["fac_turns"].items() if fits(k, (tuple(KINDS), "other"))}
    out["prices"], out["late"] = probe.get("prices") or {}, probe.get("late") or {}
    out["collapse"] = (summary.get("collapse") or {}).get("counts") or {}
    return out


def read_folder(path):
    """w444 の答えのフォルダ → {(場面, 種): {腕: 抜き出した表}}（回しごとの <名前>.w444.json と <名前>.json）"""
    data = {}
    for p in sorted(glob.glob(os.path.join(path, "**", "*.w444.json"), recursive=True)):
        m = NAME.match(os.path.basename(p)[: -len(".w444.json")])
        if m:
            with open(p, encoding="utf-8") as fh, open(p.replace(".w444.json", ".json"), encoding="utf-8") as sh:
                data.setdefault((m["scenario"], int(m["seed"])), {})[m["arm"]] = trim(json.load(fh), json.load(sh))
    return data


def read_runs(path):
    """manifest.json → {(場面, 種): {腕: 抜き出した表}}"""
    with open(path, encoding="utf-8") as fh:
        man = json.load(fh)
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(path))
    data = {}
    for name, info in sorted(man["runs"].items()):
        m = NAME.match(name)
        got = {}
        for art in info.get("artifacts", {}).values() if m else ():
            key = "probe" if art.endswith(".w454.json") else "summary" if art.endswith(".json") else None
            if key:
                with open(os.path.join(base, art), encoding="utf-8") as fh:
                    got[key] = json.load(fh)
        if len(got) == 2:
            data.setdefault((m["scenario"], int(m["seed"])), {})[m["arm"]] = trim(got["probe"], got["summary"])
    return data


VIEWS = {
    "stops": lambda r: total(r, "power_why", "thermal_power_plant", COAL, "other", YOUNG),
    "outage": lambda r: pick(r, "power", "short", "other", YOUNG),
    "outage_all": lambda r: pick(r, "power", "short", "other"),
    "plan_outage": lambda r: pick(r, "power", "short", "planned"),
    "other_gdp": lambda r: total(r, "real_gdp_by", "other", FROM61),
    "lack": lambda r: total(r, "depth", FOODS, "other", FROM61),
    "underfed": lambda r: total(r, "underfed"),
    "collapse": lambda r: sum(r["collapse"].values()),
    "gdp": lambda r: r["real_gdp"],
    "people": lambda r: r["population"],
    "jobless": lambda r: pick(r, "jobless", 1),
    "bust": lambda r: total(r, "bust"),
    "closing": lambda r: total(r, "closing"),
}


def times(off, on, digits=3):
    return f"{on / off:.{digits}f}" if off else "-"


def both(pairs, value):
    """(元の和, 入の和, 組ごとの差の和, その揺れ＝組の差の標準偏差 × √組の数)"""
    off, on = ([value(p[i]) for p in pairs.values()] for i in (0, 1))
    gaps = [b - a for a, b in zip(off, on, strict=True)]
    wide = statistics.stdev(gaps) * len(gaps) ** 0.5 if len(gaps) > 1 else 0.0
    return sum(off), sum(on), sum(gaps), wide


def words(got):
    off, on, moved, wide = got
    return f"元 {off:,.0f} → 入 {on:,.0f}（{times(off, on)} 倍、差 {moved:+,.0f} ± {wide:,.0f}）"


def level(runs, good):
    """ほかの島の、61〜180 ターン目の値段の倍率（初めの値段 = 1）の平均。"""
    n, s = (sum(pick(r, "prices", at, good, "other", YOUNG) for r in runs) for at in (0, 1))
    return s / n if n else 0.0


def early(run):
    """180 ターン目までの実質 GDP（元の腕の回し直しが、w444 と同じ計算かを見る）。"""
    return {k: v for k, v in run["real_gdp_by"].items() if k.split("|")[1] in ("t1_60", *YOUNG)}


def report(pairs, priced):
    """pairs: {(場面, 種): (元の腕, FM-103 を足した腕)}、priced: 元の腕も新しい台本で回した組（値段を比べる）"""
    whole = len(pairs) == PAIRS
    s = {name: both(pairs, view) for name, view in VIEWS.items()}
    cpi = [b["cpi_mean"] / a["cpi_mean"] for a, b in pairs.values() if a["cpi_mean"]]
    middle = statistics.median(cpi) if cpi else 0.0
    prices = {g: [level([p[i] for p in priced.values()], g) for i in (0, 1)] for g in PRICE}
    fed_limit = max(FED * s["underfed"][0], s["underfed"][0] + FED_ROOM)

    def line(name, ok, note, ready=whole):
        return {"id": name, "verdict": "hold" if not ready else ("pass" if ok else "fail"), "note": note}

    verdicts = [
        line("stops", s["stops"][0] > 0 and s["stops"][1] <= STOPS * s["stops"][0], words(s["stops"])),
        line("outage", s["outage"][0] > 0 and s["outage"][1] <= OUTAGE * s["outage"][0], words(s["outage"])),
        line("other_gdp", s["other_gdp"][0] > 0 and s["other_gdp"][1] >= GDP * s["other_gdp"][0], f"{times(*s['other_gdp'][:2], 4)} 倍（揺れ ±{s['other_gdp'][3] / max(1, s['other_gdp'][0]):.2%}）"),
        line("price", all(0 < b <= PRICE[g][1] * a for g, (a, b) in prices.items()), "、".join(f"{PRICE[g][0]} {a:.3f} → {b:.3f}（{times(a, b)} 倍）" for g, (a, b) in prices.items()) + f"（{len(priced)} 組）", len(priced) == PRICE_PAIRS),
        line("lack", s["lack"][1] <= LACK * s["lack"][0], words(s["lack"])),
        line("underfed", s["underfed"][1] <= fed_limit, f"{words(s['underfed'])}。内に収める上限 {fed_limit:,.0f}"),
        line("collapse", s["collapse"][1] <= s["collapse"][0] + COLLAPSE_ROOM, words(s["collapse"])),
        line("growth", s["gdp"][0] > 0 and s["gdp"][1] >= GROWTH * s["gdp"][0] and s["people"][1] >= GROWTH * s["people"][0], f"実質 GDP {times(*s['gdp'][:2], 4)} 倍、人口 {times(*s['people'][:2], 4)} 倍"),
        line("cpi", 0 < middle <= CPI, f"比の中央値 {middle:.3f}（{len(cpi)} 組）"),
    ]
    out = [f"## 元の腕 → FM-103 が入（{len(pairs)} / {PAIRS} 組）", "", *(f"- {v['id']}: **{v['verdict']}** {v['note']}" for v in verdicts)]
    out += ["", "### 立ち止まる条件（合否の線ではない。回す前に決めた）", ""]
    for label, name in (("失業率 20% 超えの島×ターン（全部の島）", "jobless"), ("施設の倒産", "bust"), ("施設の閉鎖の始め", "closing"), ("計画経済の島の停電の島×ターン", "plan_outage"), ("ほかの島の停電の島×ターン（全期間）", "outage_all")):
        off, _, moved, wide = s[name]
        hit = moved >= HALT * off and moved > 2 * wide
        answer = "保留（組がそろっていない）" if not whole else "**当たる**（入にする前に、数をネオンに見せる）" if hit else "当たらない"
        out.append(f"- {label}: {words(s[name])} → {answer}")
    out += ["", "### 参考（期間ごと）", "", "| 期間 | ほかの島の停電 | 停電の月に、石炭の値段で止まっている火力の施設×ターン | 計画経済の島の停電 | 言い値で買った島×ターン（入） |", "|---|---|---|---|---|"]
    for span in SPANS:
        cells = [both(pairs, lambda r, q=span: pick(r, "power", "short", "other", q)), both(pairs, lambda r, q=span: total(r, "power_why", "thermal_power_plant", COAL, "other", q)), both(pairs, lambda r, q=span: pick(r, "power", "short", "planned", q))]
        late = sum(pick(b, "late", 0, None, None, span) for _, b in pairs.values())
        out.append(f"| {span} | {' | '.join(words(c) for c in cells)} | {late:,.0f} |")
    for grp, title in (("other", "ほかの島"), ("planned", "計画経済の島")):
        kinds = sorted({k.rsplit("|", 2)[0] for p in pairs.values() for r in p for k in r["power_why"] if k.split("|")[2] == grp})
        why = sorted(((both(pairs, lambda r, k=k, grp=grp: total(r, "power_why", *k.split("|"), grp, YOUNG)), k) for k in kinds), key=lambda x: -max(x[0][:2]))
        out += ["", f"### 参考（{title}の、停電の月の発電所の止まっているわけ。61〜180、多い順、施設×ターン）", "", *(f"- {k.replace('|', ' ')}: {words(x)}" for x, k in why[:12])]
    out += ["", "### 組ごと", "", "| 組 | 石炭の値段で止まった火力 | ほかの島の停電（61〜180） | ほかの島の実質 GDP | 失業率 20% 超え | 倒産 | 崩れ |", "|---|---|---|---|---|---|---|"]
    for (scenario, seed), (a, b) in sorted(pairs.items()):
        cells = [f"{VIEWS[n](a):,.0f} → {VIEWS[n](b):,.0f}" for n in ("stops", "outage")] + [times(VIEWS["other_gdp"](a), VIEWS["other_gdp"](b), 4)] + [f"{VIEWS[n](a):,.0f} → {VIEWS[n](b):,.0f}" for n in ("jobless", "bust", "collapse")]
        out.append(f"| {scenario}-s{seed} | {' | '.join(cells)} |")
    kinds = sorted({k for p in pairs.values() for r in p for k in r["collapse"]})
    out += ["", "崩れの種類: " + "、".join(f"{k} {words(both(pairs, lambda r, k=k: r['collapse'].get(k, 0)))}" for k in kinds)]
    out += [f"- ほかの島の{word}の施設×ターン: {words(both(pairs, lambda r, k=kind: total(r, 'fac_turns', k, 'other')))}" for kind, word in KINDS.items()]
    return "\n".join(out) + "\n", verdicts


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest")
    ap.add_argument("--trim")
    ap.add_argument("--arm", choices=sorted(NEW))
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    if a.trim:
        runs = {f"{sc}-{seed}": arms[a.arm] for (sc, seed), arms in read_folder(a.trim).items() if a.arm in arms}
        with open(a.out, "w", encoding="utf-8") as fh:
            json.dump({"arm": a.arm, "runs": runs}, fh, ensure_ascii=False, sort_keys=True)
        print(a.arm, len(runs), "本")
        return
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "w444-base.json"), encoding="utf-8") as fh:
        base = json.load(fh)
    old, new = base["arm"], NEW[base["arm"]]
    data = read_runs(a.manifest)
    pairs = {k: (base["runs"][f"{k[0]}-{k[1]}"], v[new]) for k, v in data.items() if new in v and f"{k[0]}-{k[1]}" in base["runs"]}
    priced = {k: (v[old], v[new]) for k, v in data.items() if old in v and new in v}
    text, verdicts = report(pairs, priced)
    same = sum(k in pairs and early(priced[k][0]) == early(pairs[k][0]) for k in priced)
    text += f"\n元の腕の回し直し（値段を見る {PRICE_PAIRS} 組、180 ターン）の実質 GDP が w444 と 1 つも違わない組: {same} / {len(priced)}（違えば、版か台本が違うので、判定を使わない）\n"
    switches = [sorted({json.dumps(p[i]["switch"]) for p in pairs.values()}) for i in (0, 1)]
    text += f"\n切り替え（どの回しも同じなら腕ごとに 1 つ）: 元 {'／'.join(switches[0])}、入 {'／'.join(switches[1])}\n"
    if len(pairs) != PAIRS:
        text = f"（{len(pairs)} / {PAIRS} 組しかそろっていないので、判定は保留）\n\n" + text
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write(text)
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump({"lines": verdicts}, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
