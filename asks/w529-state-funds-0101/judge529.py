"""w529 の判定: 国営の施設に国が用意する運転資金の直し（BK-62 `firms.state_funds_at_traded`・台帳 W-529）。
線は、測りを頼む前に決めた（README.md と同じ数）。結果を見てから変えない。揺れ = 組ごとの差の標準偏差 × √組の数。

    python3 -I judge529.py <new か grown> <by-run のあるフォルダ> [<もう 1 つの by-run>…]
"""

import json
import math
import os
import re
import statistics
import sys

NEW = re.compile(r"^w529-(?P<arm>base|pay)-(?P<key>(?!grow)[a-z]+-s[0-9]+)$")
GROWN = re.compile(r"^w529-(?P<arm>base|pay)-(?P<key>grow-s[0-9]+)$")
SETS = {"new": 40, "grown": 16}
FOODS = ("food", "fish", "meat", "grain")
SWINGS = {"farm": "農場", "ranch": "牧場", "fishing_port": "漁港", "consumer_goods_factory": "消費財工場", "steel_mill": "製鉄所"}
SINCE = {"new": ("t61_120", "t121_180", "t181_300", "t301_end"), "grown": ("t97_168", "t169_240", "t241_end")}
START = {"new": ("t1_60",), "grown": ("t85_96",)}  # 見るだけ: 線で読まない、始めの期間
BOOM, ENOUGH = 0.25, 200  # 効き: お金が膨らんだ島×ターンが 0.25 倍以下（base が 200 に届かなければ、効きは読まない）
AMOUNT, GROWTH = 0.99, 0.98  # 量（作った物・家計が買った物を、初めの値段で足した額）と、終わりの量・人口
WORSE, FAILS, PRICE = 1.10, 1.05, 1.05  # WORSE と FAILS は、超えて、しかも増えが揺れの 2 倍より大きければ外れ
ROOM = 42  # 新しい世界の、崩れと食べられた割合 0.95 未満の余裕（前の測りと同じ）


def cells(table, at=None, first=None, group=None, since=()):
    """表 table の、財や施設 first・体制 group・期間 since に合う行の和（at は行が並びの時の位置）。"""
    s = 0.0
    for k, v in table.items():
        parts = k.split("|")
        if parts[-1] not in since or (group and parts[-2] != group):
            continue
        if first and parts[0] not in first:
            continue
        s += v if at is None else v[at]
    return s


def read(kind, off, arm, roots):
    data = {}
    for root, name in sorted((root, name) for root in roots for name in os.listdir(root)):
        m = (NEW if kind == "new" else GROWN).match(name)
        if not m or m["arm"] not in (off, arm):
            continue
        with open(f"{root}/{name}/{name}.w529.json", encoding="utf-8") as fh:
            run = json.load(fh)
        run["crash"] = 0
        if kind == "new":
            with open(f"{root}/{name}/{name}.json", encoding="utf-8") as fh:
                run["crash"] = sum(((json.load(fh).get("collapse") or {}).get("counts") or {}).values())
        data.setdefault(m["key"], {})["off" if m["arm"] == off else "on"] = run
    return {k: (v["off"], v["on"]) for k, v in sorted(data.items()) if len(v) == 2}


def main(kind, *roots):
    off_arm, arm = "base", "pay"
    pairs, since = read(kind, off_arm, arm, roots), SINCE[kind]
    if not pairs:
        raise SystemExit("組がない")
    whole = len(pairs) == SETS[kind]
    out = lambda g: dict(group=g, since=since)  # noqa: E731
    fails = ("facility_bankrupt", "facility_closing")
    view = {}
    for g in ("other", "planned"):
        view[f"{g}.lack"] = lambda r, g=g: cells(r["depth"], None, FOODS, **out(g))
        for x in FOODS:
            view[f"{g}.lack.{x}"] = lambda r, g=g, x=x: cells(r["depth"], None, (x,), **out(g))
        view[f"{g}.rest"] = lambda r, g=g: cells(r["depth"], **out(g)) - cells(r["depth"], None, FOODS, **out(g))
        view[f"{g}.gdp"] = lambda r, g=g: cells(r["real_gdp_by"], **out(g))
        view[f"{g}.spend"] = lambda r, g=g: cells(r["spend"], None, ("households",), **out(g))
        view[f"{g}.made"] = lambda r, g=g: cells(r["made"], **out(g))
        view[f"{g}.bought"] = lambda r, g=g: cells(r["level"], 0, **out(g))
        view[f"{g}.level"] = lambda r, g=g: cells(r["level"], 1, **out(g)) / max(1, cells(r["level"], 0, **out(g)))
        view[f"{g}.jobless"] = lambda r, g=g: cells(r["jobless"], 1, **out(g))
        view[f"{g}.dark"] = lambda r, g=g: cells(r["power"], 1, **out(g))
        view[f"{g}.rate"] = lambda r, g=g: cells(r["jobless"], 2, **out(g)) / max(1, cells(r["jobless"], 0, **out(g)))
        view[f"{g}.fails"] = lambda r, g=g: sum(v for k, v in r["events"].items() if k.split("|")[0] in fails and k.split("|")[2] == g and k.split("|")[3] in since)
        view[f"{g}.foodfails"] = lambda r, g=g: sum(v for k, v in r["events"].items() if k.split("|")[0] in fails and k.split("|")[1] == "food_factory" and k.split("|")[2] == g and k.split("|")[3] in since)
        view[f"{g}.swing"] = lambda r, g=g: cells(r["swing"], 1, ("food_factory",), **out(g)) / max(1, cells(r["swing"], 0, ("food_factory",), **out(g)))
        for x in SWINGS:
            view[f"{g}.swing.{x}"] = lambda r, g=g, x=x: cells(r["swing"], 1, (x,), **out(g)) / max(1, cells(r["swing"], 0, (x,), **out(g)))
        view[f"{g}.stop"] = lambda r, g=g: cells(r["stopped"], None, ("food_factory",), **out(g)) / max(1, cells(r["fac_turns"], None, ("food_factory",), **out(g)))
        view[f"{g}.split"] = lambda r, g=g: cells(r["split"], 1, **out(g)) / max(1, cells(r["split"], 0, **out(g)))
        view[f"{g}.left"] = lambda r, g=g: cells(r["left"], 1, **out(g)) / max(1, cells(r["left"], 0, **out(g)))
        view[f"{g}.grade"] = lambda r, g=g: cells(r.get("grades", {}), 1, **out(g)) / max(1, cells(r.get("grades", {}), 0, **out(g)))
        view[f"{g}.graded"] = lambda r, g=g: sum(v for k, v in r["events"].items() if k.split("|")[0] == "grade_started" and k.split("|")[2] == g and k.split("|")[3] in since)
        view[f"{g}.cpi"] = lambda r, g=g: math.exp(cells(r["cpi"], 1, **out(g)) / max(1, cells(r["cpi"], 0, **out(g))))
        view[f"{g}.boom"] = lambda r, g=g: cells(r["boom"], 1, **out(g))
        view[f"{g}.swell"] = lambda r, g=g: cells(r["boom"], 2, **out(g))
        view[f"{g}.cbonds"] = lambda r, g=g: cells(r["boom"], 3, **out(g))
        view[f"{g}.wild"] = lambda r, g=g: cells(r["wild"], 1, **out(g))
        view[f"{g}.inject"] = lambda r, g=g: cells(r["inject"], **out(g))
        view[f"{g}.home"] = lambda r, g=g: cells(r["home"], 1, FOODS, **out(g))
        view[f"{g}.zig"] = lambda r, g=g: cells(r["zig"], 1, FOODS, **out(g)) / max(1, cells(r["zig"], 0, FOODS, **out(g)))
        view[f"{g}.zigrest"] = lambda r, g=g: (cells(r["zig"], 1, **out(g)) - cells(r["zig"], 1, FOODS, **out(g))) / max(1, cells(r["zig"], 0, **out(g)) - cells(r["zig"], 0, FOODS, **out(g)))
        for x in FOODS:
            view[f"{g}.home.{x}"] = lambda r, g=g, x=x: cells(r["home"], 1, (x,), **out(g))
        for x in (*FOODS, "consumer_goods", "building_materials"):
            view[f"{g}.price.{x}"] = lambda r, g=g, x=x: math.exp(cells(r["prices"], 1, (x,), **out(g)) / max(1, cells(r["prices"], 0, (x,), **out(g))))
    first = dict(group="other", since=START[kind])
    view |= {
        "start.lack": lambda r: cells(r["depth"], None, FOODS, **first),
        "start.made": lambda r: cells(r["made"], **first),
        "start.bought": lambda r: cells(r["level"], 0, **first),
        "level": lambda r: cells(r["level"], 1, since=since) / max(1, cells(r["level"], 0, since=since)),
        "underfed": lambda r: cells(r["underfed"], since=since),
        "deaths": lambda r: cells(r["deaths"], since=since),
        "crash": lambda r: r["crash"],
        "made": lambda r: r["made_last"],
        "gdp": lambda r: r["real_gdp"],
        "cpi": lambda r: r["cpi_last"],
        "people": lambda r: r["population"],
    }

    def both(name):
        off, on = ([view[name](p[i]) for p in pairs.values()] for i in (0, 1))
        gaps = [b - a for a, b in zip(off, on, strict=True)]
        wide = statistics.stdev(gaps) * len(gaps) ** 0.5 if len(gaps) > 1 else 0.0
        return sum(off), sum(on), sum(gaps), wide

    s = {name: both(name) for name in view}
    worse = lambda n, limit: s[n][1] > limit * s[n][0] and s[n][2] > 2 * s[n][3]  # noqa: E731
    middle = lambda n: statistics.median([view[n](b) / view[n](a) for a, b in pairs.values() if view[n](a)] or [0.0])  # noqa: E731
    level = middle("level")
    fed, boom = s["underfed"], s["other.boom"]
    seen = boom[0] >= ENOUGH
    label = "効き: ほかの国の、預金が月の GDP の 120 か月分を超えた島×ターン" + ("" if seen else "（base が少なく、読まない）")
    lines = [(label, not seen or boom[1] <= BOOM * boom[0], "other.boom")]
    lines += [
        ("ほかの国の 4 つの食べ物の足りない割合の和", not worse("other.lack", FAILS), "other.lack"),
        ("計画経済の国の 4 つの食べ物の足りない割合の和", not worse("planned.lack", FAILS), "planned.lack"),
        ("ほかの国の食べ物でない財の足りない割合の和", not worse("other.rest", FAILS), "other.rest"),
        ("ほかの国の作った物の量", s["other.made"][1] >= AMOUNT * s["other.made"][0], "other.made"),
        ("計画経済の国の作った物の量", s["planned.made"][1] >= AMOUNT * s["planned.made"][0], "planned.made"),
        ("ほかの国の家計が買った物の量", s["other.bought"][1] >= AMOUNT * s["other.bought"][0], "other.bought"),
        ("計画経済の国の家計が買った物の量", s["planned.bought"][1] >= AMOUNT * s["planned.bought"][0], "planned.bought"),
        ("ほかの国の失業率 20% 超えの島×ターン", not worse("other.jobless", WORSE), "other.jobless"),
        ("ほかの国の平均の失業率", not worse("other.rate", FAILS), "other.rate"),
        ("ほかの国の倒産と閉鎖の始め", not worse("other.fails", FAILS), "other.fails"),
        ("ほかの国の停電", not worse("other.dark", WORSE), "other.dark"),
        ("計画経済の国の停電", not worse("planned.dark", WORSE), "planned.dark"),
    ]
    if kind == "new":
        lines += [
            ("食べられた割合 0.95 未満の島×ターン", fed[1] <= max(1.1 * fed[0], fed[0] + ROOM), "underfed"),
            ("崩れ", s["crash"][1] <= s["crash"][0] + ROOM, "crash"),
        ]
    else:
        lines += [("食べられた割合 0.95 未満の島×ターン", not worse("underfed", WORSE), "underfed")]
    lines += [
        ("終わりの 50 ターンの作った物の量", s["made"][1] >= GROWTH * s["made"][0], "made"),
        ("終わりの人口", s["people"][1] >= GROWTH * s["people"][0], "people"),
    ]

    def words(name):
        off, on, moved, wide = s[name]
        n = len(pairs)
        if name.split(".")[-1] in ("swing", "stop", "split", "left", "cpi", "level", "grade", "rate", "zig", "zigrest", "inject") or ".price." in name or ".swing." in name:  # 組ごとの平均
            return f"{off / n:,.4g} → {on / n:,.4g}（組の比の中央値 {middle(name):.3f}、差 {moved / n:+,.3g} ± {wide / n:,.3g}）"
        unit = 1e9 if any(x in name for x in ("gdp", "spend", "bought")) else 1e6 if "made" in name or name in ("people", "deaths") else 1
        return f"{off / unit:,.4g} → {on / unit:,.4g}（{on / off if off else 0:.3f} 倍、差 {moved / unit:+,.3g} ± {wide / unit:,.3g}）"

    print(f"## {off_arm} → {arm}（{kind}、{len(pairs)} / {SETS[kind]} 組）")
    for label, ok, name in lines:
        print(f"- {'合格' if ok else '**外れ**'}{'' if whole else '（途中）'} {label}: {words(name)}")
    print(f"- {'合格' if 0 < level <= PRICE else '**外れ**'}{'' if whole else '（途中）'} 家計が買った物の値段の高さ（初めの値段との比）の、組の比の中央値 {level:.3f}")
    fell = lambda n: f"{sum(view[n](b) < view[n](a) for a, b in pairs.values())} / {len(pairs)}"  # noqa: E731
    print("下がった組: " + "、".join(f"{label} {fell(n)}" for n, label in (("other.made", "ほかの国の作った物の量"), ("other.bought", "ほかの国の家計が買った物の量"),
          ("other.gdp", "ほかの国の実質 GDP（物価指数で割る）"), ("planned.made", "計画経済の国の作った物の量"), ("planned.bought", "計画経済の国の家計が買った物の量"))))  # fmt: skip
    print("見るだけ:")
    named = {"other": "ほか", "planned": "計画経済"}
    for g, w in named.items():
        for name, label in (("boom", "預金が月の GDP の 120 か月分を超えた島×ターン"), ("swell", "同じく 24 か月分を超えた島×ターン"), ("cbonds", "中央銀行の持つ国債が月の GDP の 120 か月分を超えた島×ターン"), ("wild", "売り手がいないのに値段が初めの 100 倍を超えた財×島×ターン"),
                            ("inject", "政府が国営の施設に出資した額（月の GDP の何か月分か）")):  # fmt: skip
            print(f"  - {w}の、{label}: {words(f'{g}.{name}')}")
        for x in FOODS:
            print(f"  - {w}の {x} の足りない割合の和: {words(f'{g}.lack.{x}')}")
        for name, label in (("foodfails", "食品工場の倒産と閉鎖"), ("swing", "食品工場の作る量の目標の 1 か月の動き（千分率）"), ("stop", "食品工場の止まっている割合"),
                            ("split", "余った市場で、売り手が全部と 0 に割れた割合"), ("left", "売れ残りの割合"), ("gdp", "実質 GDP（物価指数で割る）"), ("spend", "家計の消費（物価指数で割る）"), ("cpi", "物価指数"), ("level", "家計が買った物の値段の高さ"),
                            ("grade", "農場・林業場・牧場・漁港の機械化の段の平均"), ("graded", "機械化の始め"), ("rate", "平均の失業率")):  # fmt: skip
            print(f"  - {w}の{label}: {words(f'{g}.{name}')}")
        for x in FOODS:
            print(f"  - {w}の家計が {x} を頼んで買えなかった割合の和: {words(f'{g}.home.{x}')}")
        print(f"  - {w}の、4 つの食べ物でない財の、値段が 1 か月おきに逆へ動いた月の割合: {words(f'{g}.zigrest')}")
        for x, label in SWINGS.items():
            print(f"  - {w}の{label}の作る量の目標の 1 か月の動き（千分率）: {words(f'{g}.swing.{x}')}")
        if g == "other":
            for x in (*FOODS, "consumer_goods", "building_materials"):
                print(f"  - {w}の {x} の値段（初めの値段に対する倍率）: {words(f'{g}.price.{x}')}")
    print(f"  - 終わりの物価指数: {words('cpi')}")
    print(f"  - 終わりの 50 ターンの実質 GDP（物価指数で割る）: {words('gdp')}")
    print(f"  - 死んだ人: {words('deaths')}")
    for name, label in (("lack", "4 つの食べ物の足りない割合の和"), ("made", "作った物の量"), ("bought", "家計が買った物の量")):
        print(f"  - ほかの国の始めの期間（{START[kind][0]}）の{label}: {words(f'start.{name}')}")


if __name__ == "__main__":
    main(*sys.argv[1:])
