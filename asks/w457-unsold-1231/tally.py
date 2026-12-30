"""w457-unsold の集計: 計画経済の国営の商社の、売れ残りの輸出の荷の重さを戻す直し（FX-126 trade.unsold_frees_capacity）を、w454-fuel-ask-1230 の
同じ版・同じ種の腕（w454-base.json。w454 の答えの both の腕 32 本から、この台本の --trim で抜き出した物）と 32 組で比べ、回す前に決めた線（tally.json）を判定する。

- 計画経済の島の数は、命令の無い国だけの場面 none を除いた 28 組で見る（none の計画経済の島は、直しに関係なく肉も加工食品も無い）
- 立ち止まる条件（合否の線ではない）: 計画経済の島の融通の借り・停電、ほかの島の停電・原油の足りない割合、失業率 20% 超え・倒産・閉鎖
- 参考: 国営の商社が頼みきれなかったわけ、財ごとの足りない割合、組ごとの数

抜き出し: python3 tally.py --trim <w454 の答えを広げたフォルダ> --out w454-base.json
"""

import argparse
import glob
import json
import os
import re
import statistics

NAME = re.compile(r"^w45(?:4|7)-(?P<arm>both|free)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
PAIRS, SHORT_PAIRS = 32, 4
FROM61 = ("t61_120", "t121_180", "t181_300", "t301_end")
YOUNG = ("t1_60", "t61_120", "t121_180")
SPANS = ("t1_60", *FROM61)
FOODS, MEATS = ("fish", "meat", "food", "grain"), ("meat", "food")
GOT, PLAN_LACK, PLAN_GDP, GDP, LACK = 0.99, 1.08, 0.99, 0.99, 1.08
FED, FED_ROOM = 1.1, 42
COLLAPSE_ROOM = 42
GROWTH, CPI = 0.98, 1.05
BUILDERS = ("quarry", "building_materials_plant", "contractor")
SIDE = ("stone", "building_materials", "steel", "meat", "food")  # 産出と値段も見る財（ネオン #10320）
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
    out = {k: probe[k] for k in ("switch", "turns", "power", "real_gdp_by", "underfed", "jobless", "real_gdp", "population", "cpi_mean", "goods_depth", "seconds")}
    out["depth"] = probe["depth"]
    out["bought"] = {k: v for k, v in probe["bought"].items() if fits(k, (FOODS,))}
    out["money"] = {k: v for k, v in probe["money"].items() if k.startswith("fx.")}
    out["bust"], out["closing"] = ({k: v for k, v in probe["events"].items() if k.startswith(f"{ev}|")} for ev in ("facility_bankrupt", "facility_closing"))
    out["whys"] = probe.get("whys") or {}
    trade = {}
    for k, v in probe["trade"].items():  # 61 ターン目からの、財×島の組ごとの輸入と輸出（額の、年の GDP に対する割合の和）
        way_good, grp, span = k.split("|")
        if span in FROM61 and (grp == "planned" or way_good.split(".", 1)[1] in SIDE):
            trade[f"{way_good}|{grp}"] = trade.get(f"{way_good}|{grp}", 0) + v
    out["trade"] = trade
    out["prices"] = {k: v for k, v in probe["prices"].items() if fits(k, (SIDE,))}
    out["made"], out["builders"] = probe.get("made") or {}, probe.get("builders") or {}
    out["builder_turns"] = {k: v for k, v in probe["fac_turns"].items() if fits(k, (BUILDERS,))}
    last = summary["windows"][max(summary["windows"], key=int)]["measure"]
    out["use"] = {k: last.get(f"use.{k}") or 0.0 for k in BUILDERS}  # 121 ターン目からの、全部の島の稼働率
    out["collapse"] = (summary.get("collapse") or {}).get("counts") or {}
    return out


def load(probe, summary):
    with open(probe, encoding="utf-8") as fh, open(summary, encoding="utf-8") as sh:
        return trim(json.load(fh), json.load(sh))


def read_folder(path):
    """w454 の答えのフォルダ → {"場面-種": 抜き出した表}（both の腕だけ）"""
    out = {}
    for p in sorted(glob.glob(os.path.join(path, "**", "*.w454.json"), recursive=True)):
        m = NAME.match(os.path.basename(p)[: -len(".w454.json")])
        if m and m["arm"] == "both":
            out[f"{m['scenario']}-{m['seed']}"] = load(p, p.replace(".w454.json", ".json"))
    return out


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
            key = "probe" if art.endswith(".w457.json") else "summary" if art.endswith(".json") else None
            if key:
                got[key] = os.path.join(base, art)
        if len(got) == 2:
            data.setdefault((m["scenario"], int(m["seed"])), {})[m["arm"]] = load(got["probe"], got["summary"])
    return data


VIEWS = {
    "got": lambda r: total(r, "bought", MEATS, "planned", FROM61),
    "plan_lack": lambda r: total(r, "depth", MEATS, "planned", FROM61),
    "plan_gdp": lambda r: total(r, "real_gdp_by", "planned", FROM61),
    "other_gdp": lambda r: total(r, "real_gdp_by", "other", FROM61),
    "lack": lambda r: total(r, "depth", FOODS, "other", FROM61),
    "underfed": lambda r: total(r, "underfed"),
    "collapse": lambda r: sum(r["collapse"].values()),
    "gdp": lambda r: r["real_gdp"],
    "people": lambda r: r["population"],
    "owed": lambda r: total(r, "money", "fx.swap.borrowed", "planned"),
    "plan_outage": lambda r: pick(r, "power", "short", "planned"),
    "outage": lambda r: pick(r, "power", "short", "other"),
    "oil": lambda r: total(r, "goods_depth", "crude_oil", "other"),
    "jobless": lambda r: pick(r, "jobless", 1),
    "bust": lambda r: total(r, "bust"),
    "closing": lambda r: total(r, "closing"),
    "stone": lambda r: total(r, "goods_depth", "stone", "other"),
    "fed_other": lambda r: total(r, "underfed", "other"),
}
PLANNED = ("got", "plan_lack", "plan_gdp", "owed", "plan_outage")  # none の場面を除いて見る


def times(off, on, digits=3):
    return f"{on / off:.{digits}f}" if off else "-"


def both(pairs, value):
    """(元の和, 入の和, 組ごとの差の和, その揺れ＝組の差の標準偏差 × √組の数)"""
    off, on = ([value(p[i]) for p in pairs.values()] for i in (0, 1))
    gaps = [b - a for a, b in zip(off, on, strict=True)]
    wide = statistics.stdev(gaps) * len(gaps) ** 0.5 if len(gaps) > 1 else 0.0
    return sum(off), sum(on), sum(gaps), wide


def words(got, unit=1.0, digits=0):
    off, on, moved, wide = (x / unit for x in got)
    return f"元 {off:,.{digits}f} → 入 {on:,.{digits}f}（{times(off, on)} 倍、差 {moved:+,.{digits}f} ± {wide:,.{digits}f}）"


def ratio(got):
    return f"{times(*got[:2], 4)} 倍（揺れ ±{got[3] / max(1, got[0]):.2%}）"


def price(run, good):
    """ほかの島の、財の値段の「初めの値段に対する倍率」の平均（61 ターン目から）。"""
    count = pick(run, "prices", 0, good, "other", FROM61)
    return pick(run, "prices", 1, good, "other", FROM61) / count if count else 0.0


def builder(run, kind):
    """ほかの島の、建設の側の施設の稼働率の平均（61 ターン目から）。"""
    turns = total(run, "builder_turns", kind, "other", FROM61)
    return total(run, "builders", kind, "other", FROM61) / turns if turns else 0.0


def report(pairs, again):
    """pairs: {(場面, 種): (元の腕, FX-126 を足した腕)}、again: 元の腕も新しい台本で回した組（頼みきれなかったわけを比べる）"""
    whole = len(pairs) == PAIRS
    real = {k: v for k, v in pairs.items() if k[0] != "none"}
    s = {name: both(real if name in PLANNED else pairs, view) for name, view in VIEWS.items()}
    cpi = [b["cpi_mean"] / a["cpi_mean"] for a, b in pairs.values() if a["cpi_mean"]]
    middle = statistics.median(cpi) if cpi else 0.0
    fed_limit = max(FED * s["underfed"][0], s["underfed"][0] + FED_ROOM)

    def line(name, ok, note, ready=whole):
        return {"id": name, "verdict": "hold" if not ready else ("pass" if ok else "fail"), "note": note}

    verdicts = [
        line("got", s["got"][1] >= GOT * s["got"][0], ratio(s["got"])),
        line("plan_lack", s["plan_lack"][1] <= PLAN_LACK * s["plan_lack"][0], words(s["plan_lack"])),
        line("plan_gdp", s["plan_gdp"][1] >= PLAN_GDP * s["plan_gdp"][0], ratio(s["plan_gdp"])),
        line("other_gdp", s["other_gdp"][1] >= GDP * s["other_gdp"][0], ratio(s["other_gdp"])),
        line("lack", s["lack"][1] <= LACK * s["lack"][0], words(s["lack"])),
        line("underfed", s["underfed"][1] <= fed_limit, f"{words(s['underfed'])}。内に収める上限 {fed_limit:,.0f}"),
        line("collapse", s["collapse"][1] <= s["collapse"][0] + COLLAPSE_ROOM, words(s["collapse"])),
        line("growth", s["gdp"][1] >= GROWTH * s["gdp"][0] and s["people"][1] >= GROWTH * s["people"][0], f"実質 GDP {times(*s['gdp'][:2], 4)} 倍、人口 {times(*s['people'][:2], 4)} 倍"),
        line("cpi", 0 < middle <= CPI, f"比の中央値 {middle:.3f}（{len(cpi)} 組）"),
    ]
    out = [f"## 元の腕 → FX-126 が入（{len(pairs)} / {PAIRS} 組）", "", *(f"- {v['id']}: **{v['verdict']}** {v['note']}" for v in verdicts)]
    out += ["", "### 立ち止まる条件（合否の線ではない。回す前に決めた）", ""]
    halts = [
        ("計画経済の島の融通の借り（年の GDP に対する割合の和）", "owed"), ("計画経済の島の停電の島×ターン", "plan_outage"), ("ほかの島の停電の島×ターン", "outage"),
        ("ほかの島の原油の足りない割合の和（121 ターン目から）", "oil"), ("失業率 20% 超えの島×ターン（全部の島）", "jobless"), ("施設の倒産", "bust"), ("施設の閉鎖の始め", "closing"),
        ("ほかの島の石材の足りない割合の和（121 ターン目から）", "stone"), ("ほかの島の、食べられた割合が 0.95 未満の島×ターン", "fed_other"),
    ]
    rows = [(label, s[name], whole) for label, name in halts]
    for label, row, ready in rows:
        off, _, moved, wide = row
        hit = moved >= HALT * off and moved > 2 * wide
        answer = "保留（組がそろっていない）" if not ready else "**当たる**（入にする前に、数をネオンに見せる）" if hit else "当たらない"
        out.append(f"- {label}: {words(row, 1, 2 if off < 100 else 0)} → {answer}")
    out += ["", "### 参考（計画経済の島、期間ごと。none を除く）", "", "| 期間 | 買えた肉と加工食品（千単位） | 足りない割合の和（肉と加工食品） | 融通の借り | 実質 GDP（十億） |", "|---|---|---|---|---|"]
    for span in SPANS:
        cells = [
            words(both(real, lambda r, q=span: total(r, "bought", MEATS, "planned", q)), 1e6), words(both(real, lambda r, q=span: total(r, "depth", MEATS, "planned", q))),
            words(both(real, lambda r, q=span: total(r, "money", "fx.swap.borrowed", "planned", q))), words(both(real, lambda r, q=span: total(r, "real_gdp_by", "planned", q)), 1e9),
        ]
        out.append(f"| {span} | {' | '.join(cells)} |")
    if again:
        out += ["", f"### 参考（国営の商社のわけ。180 ターン目まで、元の腕も回し直した {len(again)} 組、施設×財×ターン）", ""]
        kinds = sorted({(k.split("|")[0], k.split("|")[2]) for p in again.values() for r in p for k in r["whys"]})
        out += [f"- {'輸入' if way == 'import' else '輸出'} {why}: {words(both(again, lambda r, a=way, b=why: total(r, 'whys', a, None, b, YOUNG)))}" for way, why in kinds]
        goods = sorted({k.split("|")[1] for p in again.values() for r in p for k in r["whys"] if k.startswith("import|") and "|capacity|" in k})
        out += [f"- 重さで頼みきれなかった {g}: {words(both(again, lambda r, a=g: total(r, 'whys', 'import', a, 'capacity', YOUNG)))}（181 ターン目から {words(both(again, lambda r, a=g: total(r, 'whys', 'import', a, 'capacity', ('t181_300', 't301_end'))))}）" for g in goods]
        out += ["", f"### 参考（ほかの島の建設の側と肉。61 ターン目から、元の腕も回し直した {len(again)} 組の和。ネオン #10320 の見る物）", ""]
        out += [f"- 産出 {g}（千単位）: {words(both(again, lambda r, g=g: total(r, 'made', g, 'other', FROM61)))}" for g in SIDE]
        out += [f"- 値段の倍率 {g}: {words(both(again, lambda r, g=g: price(r, g)), 1, 3)}" for g in SIDE]
        out += [f"- 稼働率 {k}: {words(both(again, lambda r, k=k: builder(r, k)), 1, 3)}" for k in BUILDERS]
    out += ["", f"### 参考（建設の側と肉の貿易。61 ターン目から、{len(pairs)} 組、額の、年の GDP に対する割合の和。ネオン #10320 の見る物）", ""]
    out += [f"- ほかの島の{'輸入' if way == 'import' else '輸出'} {g}: {words(both(pairs, lambda r, k=f'{way}.{g}': total(r, 'trade', k, 'other')), 1, 2)}" for g in SIDE for way in ("import", "export")]
    out += [f"- 全部の島の稼働率 {k}（121 ターン目から、組の和）: {words(both(pairs, lambda r, k=k: r['use'][k]), 1, 3)}" for k in BUILDERS]
    out += ["", f"### 参考（計画経済の島の輸入と輸出。61 ターン目から、none を除く {len(real)} 組、額の、年の GDP に対する割合の和、財の名前の順。＊は肉より後）", ""]
    ways = sorted({k.split("|")[0] for p in real.values() for r in p for k in r["trade"] if k.endswith("|planned")}, key=lambda k: (k.split(".")[1], k))
    out += [f"- {'＊' if k.split('.')[1] > 'meat' else ''}{k}: {words(both(real, lambda r, k=k: total(r, 'trade', k, 'planned')), 1, 2)}" for k in ways]
    out += ["", "### 参考（足りない割合の和、121 ターン目から、多い順）", ""]
    for grp, title, use in (("planned", "計画経済の島（none を除く）", real), ("other", "ほかの島", pairs)):
        goods = sorted({k.split("|")[0] for p in use.values() for r in p for k in r["goods_depth"] if k.endswith(f"|{grp}")}, key=lambda g, grp=grp, use=use: -both(use, lambda r: total(r, "goods_depth", g, grp))[0])
        out += [f"- {title} {g}: {words(both(use, lambda r, g=g, grp=grp: total(r, 'goods_depth', g, grp)))}" for g in goods[:14]]
    out += ["", "### 組ごと", "", "| 組 | 買えた肉と加工食品（計画） | 足りない割合の和（計画） | 実質 GDP（計画） | 実質 GDP（ほか） | 倒産 | 崩れ |", "|---|---|---|---|---|---|---|"]
    for (scenario, seed), (a, b) in sorted(pairs.items()):
        cells = [times(VIEWS["got"](a), VIEWS["got"](b), 4), f"{VIEWS['plan_lack'](a):,.0f} → {VIEWS['plan_lack'](b):,.0f}", times(VIEWS["plan_gdp"](a), VIEWS["plan_gdp"](b), 4), times(VIEWS["other_gdp"](a), VIEWS["other_gdp"](b), 4)]
        cells += [f"{VIEWS[n](a):,.0f} → {VIEWS[n](b):,.0f}" for n in ("bust", "collapse")]
        out.append(f"| {scenario}-s{seed} | {' | '.join(cells)} |")
    kinds = sorted({k for p in pairs.values() for r in p for k in r["collapse"]})
    out += ["", "崩れの種類: " + "、".join(f"{k} {words(both(pairs, lambda r, k=k: r['collapse'].get(k, 0)))}" for k in kinds)]
    return "\n".join(out) + "\n", verdicts


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest")
    ap.add_argument("--trim")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    if a.trim:
        runs = read_folder(a.trim)
        with open(a.out, "w", encoding="utf-8") as fh:
            json.dump({"arm": "both", "runs": runs}, fh, ensure_ascii=False, sort_keys=True)
        print(len(runs), "本")
        return
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "w454-base.json"), encoding="utf-8") as fh:
        base = json.load(fh)["runs"]
    data = read_runs(a.manifest)
    pairs = {k: (base[f"{k[0]}-{k[1]}"], v["free"]) for k, v in data.items() if "free" in v and f"{k[0]}-{k[1]}" in base}
    again = {k: (v["both"], v["free"]) for k, v in data.items() if len(v) == 2}
    text, verdicts = report(pairs, again)
    same = sum(k in pairs and again[k][0]["real_gdp_by"] == pairs[k][0]["real_gdp_by"] for k in again)
    text += f"\n元の腕の回し直し（{SHORT_PAIRS} 組、全部のターン）の実質 GDP が w454 と 1 つも違わない組: {same} / {len(again)}（違えば、版か台本が違うので、判定を使わない）\n"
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
