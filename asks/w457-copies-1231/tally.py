"""w457-copies の集計: 計画経済の国営の商社の、売れ残りの輸出の荷の重さを戻す直し（FX-126 trade.unsold_frees_capacity）を、公開の世界に近い 49 島の
写し（種 23・24 を 84 ターン回した物）から 240 ターン回した 16 組で比べ、回す前に決めた線（tally.json の 10 本）で判定する。

- 初めの 12 ターン（T85〜T96）は読まない。線は T97 から後の和
- 立ち止まる条件（合否の線ではない）と、ネオン #10320 の見る物（建設の側・肉の値段・財ごとの貿易）も出す
"""

import argparse
import json
import os
import re
import statistics

NAME = re.compile(r"^w457c-(?P<arm>both|free)-c(?P<copy>23|24)-d(?P<shift>[0-9]+)$")
PAIRS = 16
SPANS = ("t97_168", "t169_240", "t241_end")
FOODS, MEATS = ("fish", "meat", "food", "grain"), ("meat", "food")
EFFECT = 0.95  # 計画経済の島の肉の足りない割合（揺れの 2 倍より大きく減ることも要る）
GOT, PLAN_GDP, GDP, LACK, GROWTH = 0.99, 0.99, 0.99, 1.08, 0.98
FED = OUTAGE = 1.1  # これを超えて、差が揺れの 2 倍より大きければ外れ
FAILS = 1.05  # 倒産と閉鎖を合わせた数。同じく揺れの 2 倍も見る
CPI = 1.05
BUILDERS = ("quarry", "building_materials_plant", "contractor")
SIDE = ("stone", "building_materials", "steel", "meat", "food")
HALT = 0.1  # 立ち止まる条件: 悪い側への差が元の腕の 1 割以上で、揺れの 2 倍より大きい
SMALL_GDP = 0.995  # 立ち止まる条件: ほかの島の実質 GDP がこれを下回り、差が揺れの 2 倍より大きい


def fits(key, parts):
    wanted = [None if x is None else x if isinstance(x, tuple) else (x,) for x in parts]
    return all(want is None or cell in want for want, cell in zip(wanted, key.split("|"), strict=False))


def total(run, name, *parts):
    """run の表 name の、キーの部分が parts と合う数の和（None はどれでも、組はそのどれか）。"""
    return sum(v for k, v in run[name].items() if fits(k, parts))


def pick(run, name, at, *parts):
    """値が並び（か辞書）の表 name の、キーの部分が parts と合う物の、at 番目（か名前）の和。"""
    return sum(v[at] for k, v in run[name].items() if fits(k, parts))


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


def read_runs(path):
    """manifest.json → {(写し, ずれ): {腕: 台本の数え}}"""
    with open(path, encoding="utf-8") as fh:
        man = json.load(fh)
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(path))
    data = {}
    for name, info in sorted(man["runs"].items()):
        m = NAME.match(name)
        for art in info.get("artifacts", {}).values() if m else ():
            if art.endswith(".json"):
                with open(os.path.join(base, art), encoding="utf-8") as fh:
                    data.setdefault((m["copy"], int(m["shift"])), {})[m["arm"]] = json.load(fh)
    return data


def events(run, *names):
    return sum(v for k, v in run["events"].items() if fits(k, (names, None, None, SPANS)))


def price(run, good, grp="other"):
    """財の値段の「初めの値段に対する倍率」の平均。"""
    count = pick(run, "prices", 0, good, grp, SPANS)
    return pick(run, "prices", 1, good, grp, SPANS) / count if count else 0.0


def builder(run, kind):
    """ほかの島の、建設の側の施設の稼働率の平均。"""
    turns = total(run, "fac_turns", kind, "other", SPANS)
    return total(run, "builders", kind, "other", SPANS) / turns if turns else 0.0


VIEWS = {
    "plan_meat": lambda r: total(r, "depth", "meat", "planned", SPANS),
    "got": lambda r: total(r, "bought", MEATS, "planned", SPANS),
    "plan_gdp": lambda r: total(r, "real_gdp_by", "planned", SPANS),
    "other_gdp": lambda r: total(r, "real_gdp_by", "other", SPANS),
    "lack": lambda r: total(r, "depth", FOODS, "other", SPANS),
    "underfed": lambda r: total(r, "underfed", None, SPANS),
    "outage": lambda r: pick(r, "power", "short", "other", SPANS),
    "fails": lambda r: events(r, "facility_bankrupt", "facility_closing"),
    "gdp": lambda r: r["real_gdp"],
    "people": lambda r: r["population"],
    "plan_outage": lambda r: pick(r, "power", "short", "planned", SPANS),
    "owed": lambda r: total(r, "money", "fx.swap.borrowed", "planned", SPANS),
    "oil": lambda r: total(r, "goods_depth", "crude_oil", "other"),
    "stone": lambda r: total(r, "goods_depth", "stone", "other"),
    "fed_other": lambda r: total(r, "underfed", "other", SPANS),
    "jobless": lambda r: pick(r, "jobless", 1, None, SPANS),
    "meat_price": lambda r: price(r, "meat"),
    "food_price": lambda r: price(r, "food"),
}


def report(pairs):
    whole = len(pairs) == PAIRS
    s = {name: both(pairs, view) for name, view in VIEWS.items()}
    cpi = [b["cpi_mean"] / a["cpi_mean"] for a, b in pairs.values() if a["cpi_mean"]]
    middle = statistics.median(cpi) if cpi else 0.0

    def line(name, ok, note):
        return {"id": name, "verdict": "hold" if not whole else ("pass" if ok else "fail"), "note": note}

    def worse(name, limit):
        off, on, moved, wide = s[name]
        return on > limit * off and moved > 2 * wide

    meat = s["plan_meat"]
    verdicts = [
        line("plan_meat", meat[1] <= EFFECT * meat[0] and -meat[2] > 2 * meat[3], words(meat)),
        line("got", s["got"][1] >= GOT * s["got"][0], ratio(s["got"])),
        line("plan_gdp", s["plan_gdp"][1] >= PLAN_GDP * s["plan_gdp"][0], ratio(s["plan_gdp"])),
        line("other_gdp", s["other_gdp"][1] >= GDP * s["other_gdp"][0], ratio(s["other_gdp"])),
        line("lack", s["lack"][1] <= LACK * s["lack"][0], words(s["lack"])),
        line("underfed", not worse("underfed", FED), words(s["underfed"])),
        line("outage", not worse("outage", OUTAGE), words(s["outage"])),
        line("fails", not worse("fails", FAILS), words(s["fails"])),
        line("growth", s["gdp"][1] >= GROWTH * s["gdp"][0] and s["people"][1] >= GROWTH * s["people"][0], f"実質 GDP {times(*s['gdp'][:2], 4)} 倍、人口 {times(*s['people'][:2], 4)} 倍"),
        line("cpi", 0 < middle <= CPI, f"比の中央値 {middle:.3f}（{len(cpi)} 組）"),
    ]
    out = [f"## 元の腕（今の既定）→ FX-126 が入（{len(pairs)} / {PAIRS} 組）", "", *(f"- {v['id']}: **{v['verdict']}** {v['note']}" for v in verdicts)]
    out += ["", "### 立ち止まる条件（合否の線ではない。回す前に決めた）", ""]
    small = s["other_gdp"]
    hit = small[1] < SMALL_GDP * small[0] and -small[2] > 2 * small[3]
    say = lambda h: "保留（組がそろっていない）" if not whole else "**当たる**（入にする前に、数をネオンに見せる）" if h else "当たらない"
    out.append(f"- ほかの島の実質 GDP が 0.995 倍を下回る: {ratio(small)} → {say(hit)}")
    for label, name, digits in (("計画経済の島の停電の島×ターン", "plan_outage", 0), ("計画経済の島の融通の借り（年の GDP に対する割合の和）", "owed", 1), ("ほかの島の原油の足りない割合の和", "oil", 1), ("ほかの島の石材の足りない割合の和", "stone", 1), ("ほかの島の、食べられた割合が 0.95 未満の島×ターン", "fed_other", 0), ("失業率 20% 超えの島×ターン（全部の島）", "jobless", 0), ("ほかの島の肉の値段の倍率（組の和）", "meat_price", 2), ("ほかの島の加工食品の値段の倍率（組の和）", "food_price", 2)):
        off, _, moved, wide = s[name]
        out.append(f"- {label}: {words(s[name], 1, digits)} → {say(moved >= HALT * off and moved > 2 * wide)}")
    out += ["", "### 参考（期間ごと）", "", "| 期間 | 肉の足りない割合の和（計画） | 買えた肉と加工食品（計画、千単位） | 実質 GDP（計画、十億） | 実質 GDP（ほか、十億） | 停電（ほか） | 魚・肉・加工食品・穀物の足りない割合の和（ほか） |", "|---|---|---|---|---|---|---|"]
    for q in ("t85_96", *SPANS):
        cells = [words(both(pairs, lambda r, q=q: total(r, "depth", "meat", "planned", q)), 1, 1), words(both(pairs, lambda r, q=q: total(r, "bought", MEATS, "planned", q)), 1e6, 1), words(both(pairs, lambda r, q=q: total(r, "real_gdp_by", "planned", q)), 1e9, 1), words(both(pairs, lambda r, q=q: total(r, "real_gdp_by", "other", q)), 1e9, 1), words(both(pairs, lambda r, q=q: pick(r, "power", "short", "other", q))), words(both(pairs, lambda r, q=q: total(r, "depth", FOODS, "other", q)), 1, 1)]
        out.append(f"| {q} | {' | '.join(cells)} |")
    out += ["", "### 参考（国営の商社のわけ、施設×財×ターン）", ""]
    kinds = sorted({(k.split("|")[0], k.split("|")[2]) for p in pairs.values() for r in p for k in r["whys"]})
    out += [f"- {'輸入' if way == 'import' else '輸出'} {why}: {words(both(pairs, lambda r, a=way, b=why: total(r, 'whys', a, None, b, SPANS)))}" for way, why in kinds]
    goods = sorted({k.split("|")[1] for p in pairs.values() for r in p for k in r["whys"] if k.startswith("import|") and "|capacity|" in k})
    out += [f"- 重さで頼みきれなかった {g}: {words(both(pairs, lambda r, a=g: total(r, 'whys', 'import', a, 'capacity', SPANS)))}" for g in goods]
    out += ["", "### 参考（ネオン #10320 の見る物: ほかの島の建設の側と肉）", ""]
    out += [f"- 産出 {g}（千単位）: {words(both(pairs, lambda r, g=g: total(r, 'made', g, 'other', SPANS)))}" for g in SIDE]
    out += [f"- {'輸入' if way == 'import' else '輸出'} {g}（額の、年の GDP に対する割合の和）: {words(both(pairs, lambda r, k=f'{way}.{g}': total(r, 'trade', k, 'other', SPANS)), 1, 2)}" for g in SIDE for way in ("import", "export")]
    out += [f"- 値段の倍率 {g}（組の和）: {words(both(pairs, lambda r, g=g: price(r, g)), 1, 3)}" for g in ("stone", "meat", "food")]
    out += [f"- 稼働率 {k}（組の和）: {words(both(pairs, lambda r, k=k: builder(r, k)), 1, 3)}" for k in BUILDERS]
    out += ["", "### 参考（計画経済の島の輸入と輸出。額の、年の GDP に対する割合の和、財の名前の順。＊は肉より後）", ""]
    ways = sorted({k.split("|")[0] for p in pairs.values() for r in p for k in r["trade"] if "|planned|" in k}, key=lambda k: (k.split(".")[1], k))
    out += [f"- {'＊' if k.split('.')[1] > 'meat' else ''}{k}: {words(both(pairs, lambda r, k=k: total(r, 'trade', k, 'planned', SPANS)), 1, 2)}" for k in ways]
    out += ["", "### 参考（足りない割合の和、多い順）", ""]
    for grp, title in (("planned", "計画経済の島"), ("other", "ほかの島")):
        goods = sorted({k.split("|")[0] for p in pairs.values() for r in p for k in r["goods_depth"] if k.endswith(f"|{grp}")}, key=lambda g, grp=grp: -both(pairs, lambda r: total(r, "goods_depth", g, grp))[0])
        out += [f"- {title} {g}: {words(both(pairs, lambda r, g=g, grp=grp: total(r, 'goods_depth', g, grp)), 1, 1)}" for g in goods[:16]]
    out += ["", "### 組ごと", "", "| 組 | 肉の足りない割合の和（計画） | 買えた肉と加工食品（計画） | 実質 GDP（計画） | 実質 GDP（ほか） | 停電（ほか） | 倒産と閉鎖 |", "|---|---|---|---|---|---|---|"]
    for (copy, shift), (a, b) in sorted(pairs.items()):
        cells = [f"{VIEWS['plan_meat'](a):,.0f} → {VIEWS['plan_meat'](b):,.0f}"] + [times(VIEWS[n](a), VIEWS[n](b), 4) for n in ("got", "plan_gdp", "other_gdp")] + [f"{VIEWS[n](a):,.0f} → {VIEWS[n](b):,.0f}" for n in ("outage", "fails")]
        out.append(f"| {copy}-{shift} | {' | '.join(cells)} |")
    out += ["", f"突き合わせの外れ: {sorted({r['books_off'] for p in pairs.values() for r in p})}、始まりのターン {sorted({r['start'] for p in pairs.values() for r in p})}、回したターン {sorted({r['turns'] for p in pairs.values() for r in p})}"]
    out.append(f"切り替え: 元 {sorted({json.dumps(p[0]['switch']) for p in pairs.values()})}、入 {sorted({json.dumps(p[1]['switch']) for p in pairs.values()})}")
    return "\n".join(out) + "\n", verdicts


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    pairs = {k: (v["both"], v["free"]) for k, v in read_runs(a.manifest).items() if len(v) == 2}
    text, verdicts = report(pairs)
    if len(pairs) != PAIRS:
        text = f"（{len(pairs)} / {PAIRS} 組しかそろっていないので、判定は保留）\n\n" + text
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write(text)
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump({"lines": verdicts}, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
