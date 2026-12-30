"""w444-planned の集計: 計画経済の国の食べ物の不足の直し 2 つ（PL-65 planning.food_queue・FX-123 trade.plan_import_hold）を、
2 つとも切・2 つとも入の 32 組で比べ、回す前に決めた線 9 本（tally.json）を判定する。PL-65 だけ入の腕 queue（16 組）は記録だけ。

- 線: 計画経済の島の家計が買えた肉と加工食品（1 人あたり）・計画経済の島の実質 GDP・計画経済の島の停電・ほかの島の家計が買えた食料
  （1 人あたり）・ほかの島の食料の足りない割合の和・食べられた割合・崩れの数・実質 GDP と人口・物価
- 立ち止まる条件（合否の線ではない）: ほかの島の穀物の足りない割合の和・ほかの島の停電・失業率 20% 超え・施設の倒産・計画経済の島の融通の借り
- 参考: 財ごとの買えた量、輸入と輸出、外貨と国庫、支持と安定、牧場と食品工場の数、財ごとの足りない割合
"""

import argparse
import json
import os
import re
import statistics

RUN = re.compile(r"^w444-(?P<arm>off|on|queue)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
PAIRS = 32
ARMS = ("off", "on")
LATE = ("t121_180", "t181_300", "t301_end")  # 121 ターン目から
FOODS = ("fish", "meat", "food", "grain")
LABELS = {"fish": "魚", "meat": "肉", "food": "加工食品", "grain": "穀物", "coal": "石炭", "fuel": "燃料"}
KINDS = {"farm": "農場", "ranch": "牧場", "fishing_port": "漁港", "food_factory": "食品工場", "trading": "商社"}
FED2 = ("meat", "food")  # 効き目の線で見る食料（肉と加工食品）
GOT = 1.05  # 計画経済の島の家計が買えた肉と加工食品（1 人あたり）は、切の 1.05 倍以上
PLAN_POWER = 1.08  # 計画経済の島の停電の島×ターン（32 組の揺れ ±3.6% の 2 倍）
OTHERS = 0.99  # ほかの島の家計が買えた食料（魚・肉・加工食品・穀物、1 人あたり）は、切の 0.99 倍以上
LACK = 1.08  # ほかの島の食料の足りない割合の和（32 組の揺れ ±3.9% の 2 倍）
FED, FED_ROOM = 1.1, 42
COLLAPSE_ROOM = 42
GROWTH = 0.98
CPI = 1.05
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
    "got": lambda r: total([r], "bought", FED2, "planned"),
    "heads": lambda r: total([r], "people", "planned"),
    "plan_gdp": lambda r: total([r], "real_gdp_by", "planned", LATE),
    "plan_power": lambda r: pick([r], "power", "short", "planned"),
    "others": lambda r: total([r], "bought", FOODS, "other"),
    "others_heads": lambda r: total([r], "people", "other"),
    "lack": lambda r: total([r], "depth", FOODS, "other", LATE),
    "grain": lambda r: total([r], "depth", "grain", "other"),
    "underfed": lambda r: total([r], "underfed"),
    "collapse": lambda r: sum(counts(r).values()),
    "gdp": lambda r: r["probe"]["real_gdp"],
    "people": lambda r: r["probe"]["population"],
    "outage": lambda r: pick([r], "power", "short", "other"),
    "jobless": lambda r: pick([r], "jobless", 1),
    "bust": lambda r: total([r], "events", "facility_bankrupt"),
    "loan": lambda r: total([r], "money", "fx.swap.borrowed", "planned"),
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


def record(pairs):
    """PL-65 だけ入の腕 queue の、同じ組の切・入と並べた表（記録だけ。判定しない）。"""
    three = {k: p for k, p in pairs.items() if "queue" in p}
    lines = ["", f"### 記録だけ: 行列の数え方（PL-65）だけを入にした腕（{len(three)} 組）", "", "| 見た物 | 切 | PL-65 だけ | 2 つとも |", "|---|---|---|---|"]
    names = {"got": "計画の島の家計が買えた肉と加工食品", "plan_gdp": "計画の島の実質 GDP（121〜）", "plan_power": "計画の島の停電", "loan": "計画の島の融通の借り（年の GDP 比の和）",
             "others": "ほかの島の家計が買えた食料", "lack": "ほかの島の食料の足りない割合の和（121〜）", "outage": "ほかの島の停電", "jobless": "失業率 20% 超え", "collapse": "崩れ", "bust": "倒産", "gdp": "実質 GDP", "people": "人口"}
    for name, label in names.items():
        off, queue, on = ([VIEWS[name](p[arm]) for p in three.values()] for arm in ("off", "queue", "on"))
        def cell(x, off=off):
            gaps = [b - a for a, b in zip(off, x, strict=True)]
            wide = statistics.stdev(gaps) * len(gaps) ** 0.5 if len(gaps) > 1 else 0.0
            return f"{times(sum(off), sum(x))} 倍 ± {wide / sum(off) if sum(off) else 0:.3f}"
        lines.append(f"| {label} | {sum(off):,.0f} | {cell(queue)} | {cell(on)} |")
    return lines


def words_plain(two):
    a, b = two
    return f"{a:,.3f} → {b:,.3f}"


def tiers(pairs):
    """計画経済の島の、外貨を使う順の段ごとの輸入と、原料に頼る工場の稼働・原料待ち、商社の荷の持ち方（ネオン #10262 で足した参考）。"""
    probe = lambda arm: [p[arm]["probe"] for p in pairs.values()]
    rank = next(iter(pairs.values()))["off"]["probe"]["tiers"]
    lines = ["", "### 参考（計画経済の島の、外貨を使う順の段ごとの輸入と、工場の動き）", "", "| 見た物 | 切 → 入 | 121 ターン目から |", "|---|---|---|"]
    late = lambda key, when: when is None or key.rsplit("|", 1)[1] in when
    def cells(value, fmt="{:,.3f}"):
        return " | ".join(" → ".join(fmt.format(value(arm, when)) for arm in ARMS) for when in (None, LATE))
    for tier, word in ((1, "1 段（燃料と主食）"), (2, "2 段（設備）"), (3, "3 段（原料と部品）"), (4, "4 段（消費財）")):
        got = lambda arm, when, tier=tier: sum(v for d in probe(arm) for k, v in d["trade"].items() if k.startswith("import.") and k.split("|")[1] == "planned" and late(k, when) and rank.get(k.split("|")[0][7:]) == tier)
        lines.append(f"| {word}の輸入の額÷年の GDP（和） | {cells(got)} |")
    for kind, word in (("food_factory", "食品工場"), ("ranch", "牧場"), ("textile_mill", "繊維工場"), ("consumer_goods_factory", "消費財の工場")):
        turns = lambda arm, when, kind=kind: sum(v for d in probe(arm) for k, v in d["fac_turns"].items() if k.startswith(f"{kind}|planned|") and late(k, when))
        ran = lambda arm, when, kind=kind: sum(v for d in probe(arm) for k, v in d["rates"].items() if k.startswith(f"{kind}|") and late(k, when)) / max(1, turns(arm, when))
        dry = lambda arm, when, kind=kind: sum(v for d in probe(arm) for k, v in d["starving"].items() if k.startswith(f"{kind}|") and late(k, when)) / max(1, turns(arm, when))
        if turns("off", None) or turns("on", None):
            lines.append(f"| {word}の稼働率（平均） | {cells(ran)} |")
            lines.append(f"| {word}の、原料が無くて止まっている割合 | {cells(dry)} |")
    for good in FOODS + ("coal", "fuel"):
        total_ = lambda arm, when, at, good=good: sum(v[at] for d in probe(arm) for k, v in d["held"].items() if k.startswith(f"{good}|") and late(k, when))
        lines.append(f"| {LABELS.get(good, good)}: 国営の商社の手元と途中の荷 ÷ 狙う量 | {cells(lambda arm, when: total_(arm, when, 3) / max(1, total_(arm, when, 1)), '{:,.2f}')} |")
        lines.append(f"| {LABELS.get(good, good)}: 輸入の向きの月のうち、持つ量が 0 の割合 | {cells(lambda arm, when: total_(arm, when, 4) / max(1, total_(arm, when, 0)))} |")
    return lines


def report(pairs):
    whole = len(pairs) == PAIRS
    seen = {name: both(pairs, view) for name, view in VIEWS.items()}
    cpi = [p["on"]["probe"]["cpi_mean"] / p["off"]["probe"]["cpi_mean"] for p in pairs.values() if p["off"]["probe"]["cpi_mean"]]
    middle = statistics.median(cpi) if cpi else 0.0

    def line(name, ok, note):
        return {"id": name, "verdict": "hold" if not whole else ("pass" if ok else "fail"), "note": note}

    s = seen
    each = [s["got"][k] / s["heads"][k] if s["heads"][k] else 0.0 for k in (0, 1)]
    rest = [s["others"][k] / s["others_heads"][k] if s["others_heads"][k] else 0.0 for k in (0, 1)]
    fed_limit = max(FED * s["underfed"][0], s["underfed"][0] + FED_ROOM)
    verdicts = [
        line("got", each[0] > 0 and each[1] >= GOT * each[0], f"1 人 1 ターンあたり 切 {each[0]:.4f} → 入 {each[1]:.4f}（{times(*each)} 倍）。量は {words(s['got'])}"),
        line("planned", s["plan_gdp"][0] > 0 and s["plan_gdp"][1] >= GROWTH * s["plan_gdp"][0], f"{times(*s['plan_gdp'][:2], 4)} 倍（揺れ ±{s['plan_gdp'][3] / max(1, s['plan_gdp'][0]):.2%}）"),
        line("power", s["plan_power"][1] <= PLAN_POWER * s["plan_power"][0], words(s["plan_power"])),
        line("others", rest[0] > 0 and rest[1] >= OTHERS * rest[0], f"1 人 1 ターンあたり 切 {rest[0]:.4f} → 入 {rest[1]:.4f}（{times(*rest, 4)} 倍）。量は {words(s['others'])}"),
        line("lack", s["lack"][1] <= LACK * s["lack"][0], words(s["lack"])),
        line("underfed", s["underfed"][1] <= fed_limit, f"{words(s['underfed'])}。内に収める上限 {fed_limit:,.0f}"),
        line("collapse", s["collapse"][1] <= s["collapse"][0] + COLLAPSE_ROOM, words(s["collapse"])),
        line(
            "growth",
            s["gdp"][0] > 0 and s["gdp"][1] >= GROWTH * s["gdp"][0] and s["people"][1] >= GROWTH * s["people"][0],
            f"実質 GDP {times(*s['gdp'][:2], 4)} 倍、人口 {times(*s['people'][:2], 4)} 倍",
        ),
        line("cpi", 0 < middle <= CPI, f"比の中央値 {middle:.3f}（{len(cpi)} 組）"),
    ]
    lines = [f"## 切 → 入（{len(pairs)} / {PAIRS} 組）", ""]
    lines += [f"- {v['id']}: **{v['verdict']}** {v['note']}" for v in verdicts]
    lines += ["", "### 立ち止まる条件（合否の線ではない。回す前に決めた）", ""]
    for label, name in (("ほかの島の穀物の足りない割合の和", "grain"), ("ほかの島の停電の島×ターン", "outage"), ("失業率 20% 超えの島×ターン（全部の島）", "jobless"), ("施設の倒産（全部の島）", "bust"), ("計画の島の融通の借り（年の GDP 比の和）", "loan")):
        off, _, moved, wide = seen[name]
        hit = moved >= HALT * off and moved > 2 * wide
        answer = "保留（組がそろっていない）" if not whole else "**当たる**（入にする前に、数をネオンに見せる）" if hit else "当たらない"
        lines.append(f"- {label}: {words(seen[name])} → {answer}")
    lines += ["", "### 組ごと", "", "| 組 | 計画の島の肉と加工食品 | ほかの島の食料 | 計画の島の停電 | ほかの島の食料の足りない割合の和（121〜） | 崩れ | 計画の島の実質 GDP | 実質 GDP | 人口 | 物価 |", "|---|---|---|---|---|---|---|---|---|---|"]
    for (scenario, seed), p in sorted(pairs.items()):
        a, b = p["off"], p["on"]
        cells = [times(VIEWS["got"](a), VIEWS["got"](b)), times(VIEWS["others"](a), VIEWS["others"](b)), *(f"{VIEWS[n](a):,.0f} → {VIEWS[n](b):,.0f}" for n in ("plan_power", "lack", "collapse"))]
        rates = [times(VIEWS[n](a), VIEWS[n](b), 4) for n in ("plan_gdp", "gdp", "people")]
        level = times(a["probe"]["cpi_mean"], b["probe"]["cpi_mean"])
        lines.append(f"| {scenario}-s{seed} | {' | '.join(cells)} | {' | '.join(rates)} | {level} |")
    for grp, title in (("planned", "計画経済の島"), ("other", "ほかの島")):
        lines += ["", f"### 参考（{title}）", "", "| 見た物 | 切 → 入 |", "|---|---|"]
        for g in FOODS:
            lines.append(f"| 家計が買えた{LABELS[g]} | {words(both(pairs, lambda r, g=g: total([r], 'bought', g, grp)))} |")
        for g in FOODS:
            lines.append(f"| {LABELS[g]}の足りない割合の和（121〜）{'。切は少しだけ届いた月を数えない' if grp == 'planned' else ''} | {words(both(pairs, lambda r, g=g: total([r], 'depth', g, grp, LATE)))} |")
        for kind, label in KINDS.items():
            lines.append(f"| {label}の施設×ターン | {words(both(pairs, lambda r, k=kind: total([r], 'fac_turns', k, grp)))} |")
        for owner, label in ((None, "全部"), ("state", "国営")):
            lines.append(f"| 送電線が来ていない、電気を使う施設の施設×ターン（{label}。停電の線には入らない） | {words(both(pairs, lambda r, o=owner: total([r], 'unplugged', None, o, grp)))} |")
        kinds = sorted({k.rsplit("|", 2)[0] for p in pairs.values() for r in p.values() for k in r["probe"]["power_why"] if k.split("|")[2] == grp})
        why = sorted(((both(pairs, lambda r, k=k: total([r], "power_why", *k.split("|"), grp)), k) for k in kinds), key=lambda x: -max(x[0][:2]))
        lines.append("| 停電の月の発電所の、止まっているわけ（多い順、施設×ターン） | " + "、".join(f"{k.replace('|', ' ')} {x[0]:,.0f} → {x[1]:,.0f}" for x, k in why[:10]) + " |")
        for way, word in (("import", "輸入"), ("export", "輸出")):
            names = sorted({k.split("|")[0] for p in pairs.values() for r in p.values() for k in r["probe"]["trade"] if k.startswith(way + ".")})
            got = sorted(((both(pairs, lambda r, n=n: total([r], "trade", n, grp)), n.split(".", 1)[1]) for n in names), key=lambda x: -max(x[0][:2]))
            lines.append(f"| {word}の額÷年の GDP（多い順、入÷切） | " + "、".join(f"{g} {times(*x[:2])}" for x, g in got[:14]) + " |")
        cells = lambda name: [sum(total([p[arm]], name[0], name[1], grp) for p in pairs.values()) for arm in ARMS]
        turns = [sum(pick([p[arm]], "jobless", 0, grp) for p in pairs.values()) for arm in ARMS]
        for name, word in ((("money", "fx.holdings"), "商社などの外貨÷年の GDP"), (("money", "fx.reserves"), "外貨準備÷年の GDP"), (("money", "fx.swap.borrowed"), "融通の借り÷年の GDP"), (("money", "treasury"), "国庫÷年の GDP"),
                           (("money", "fiscal.out.price_gap_subsidy"), "値の差の補助（1 ターン）÷年の GDP"), (("mood", "politics.support"), "支持"), (("mood", "politics.stability"), "安定"), (("mood", "happiness"), "幸福"), (("mood", "plan.forced_saving"), "強制貯蓄")):
            a, b = (x / n if n else 0 for x, n in zip(cells(name), turns, strict=True))
            lines.append(f"| {word}（島×ターンの平均） | {a:.4f} → {b:.4f} |")
    lines += ["", "### 参考（計画経済の島の、燃料と主食の輸入のための融通と、外貨の蓄え。島×ターンの割合）", "", "| 見た物 | 切 → 入 | 121 ターン目から |", "|---|---|---|"]
    for at, word in (("want", "融通で借りたかった"), ("short", "借りきれなかった"), ("quota", "借りる枠（年の GDP の 1 割）で止まった"), ("guarded", "外貨が蓄えの目標に届かない（原料と消費財の輸入に外貨を使わない）"), ("late", "1 年を超えた元本（延滞）がある"), ("late_gdp", "1 年を超えた元本÷年の GDP（平均）"), ("paid", "商社の外貨を、利子と古い元本に回した"), ("again", "回した同じ月に、同じ商社と通貨で借りもした（契約の荷に取り分けた外貨がなければ 0）")):
        cells = []
        for when in (None, LATE):
            a, b = (sum(pick([p[arm]], "loan", at, when) for p in pairs.values()) / max(1, sum(pick([p[arm]], "loan", "cells", when) for p in pairs.values())) for arm in ARMS)
            cells.append(f"{a:.3f} → {b:.3f}")
        lines.append(f"| {word} | {' | '.join(cells)} |")
    end = lambda name: [sum(p[arm]["probe"]["loan_end"].get(name, 0.0) for p in pairs.values()) for arm in ARMS]
    lines += ["", f"終わりのターンの累計（年の GDP に対する割合の和）: 計画経済の島の、再編で減った借り {words_plain(end('relieved'))}、貸し手の島が免除した利子（全部の島） {words_plain(end('waived'))}（うち、計画経済の島が借りた分 {words_plain(end('waived_planned'))}）"]
    lines += tiers(pairs)
    kinds = sorted({k for p in pairs.values() for r in p.values() for k in counts(r)})
    lines += ["", "崩れの種類: " + "、".join(f"{k} {words(both(pairs, lambda r, k=k: counts(r).get(k, 0)))}" for k in kinds)]
    goods = sorted({k.split("|")[0] for p in pairs.values() for r in p.values() for k in r["probe"]["goods_depth"]})
    moved = sorted(((both(pairs, lambda r, g=g: total([r], "goods_depth", g, "other")), g) for g in goods), key=lambda x: -abs(x[0][2]))
    lines += ["", "ほかの島の、財ごとの足りない割合の和（121〜、動きの大きい順）: " + "、".join(f"{g} {words(got)}" for got, g in moved[:12])]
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
            key = "probe" if p.endswith(".w444.json") else "summary" if p.endswith(".json") else None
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
