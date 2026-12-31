"""w357 の判定: 動けない施設への電線を、維持の工事の初めに引く形 IN-47 `infrastructure.connect_first`（台帳 W-357）。
線は、測りを頼む前に決めた（README.md と同じ数）。結果を見てから変えない。揺れ = 組ごとの差の標準偏差 × √組の数。

    python3 -I judge357.py <new か copies> line <by-run のあるフォルダ> [<もう 1 つの by-run>…]
"""

import json
import math
import os
import re
import statistics
import sys

NEW = re.compile(r"^w357-(?P<arm>base|line)-(?P<key>[a-z]+-s[0-9]+)$")
COPY = re.compile(r"^w357-(?P<arm>base|line)-(?P<key>c[0-9]+-d[0-9]+)$")
SETS = {"new": 16, "copies": 16}
FOODS = ("food", "fish", "meat", "grain")
SINCE = {"new": ("t61_120", "t121_180", "t181_300", "t301_end"), "copies": ("t97_168", "t169_240", "t241_end")}
EFFECT = 0.30  # 電線を待つ施設×月（全部の国の和）。減りが揺れの 2 倍より大きいことも要る（49 島の写しだけ）
ROADS = 0.99  # 道路と上下水道の整備度の和（維持のお金と資材を線に回しすぎていないか）
GDP, GROWTH = 0.99, 0.98
WORSE, FAILS, PRICE = 1.10, 1.05, 1.05  # WORSE と FAILS は、超えて、しかも増えが揺れの 2 倍より大きければ外れ
ROOM = 30  # 新しい世界 16 組の、崩れと食べられた割合 0.95 未満の余裕（前の測りの 32 組で 42 を、√ で縮めた）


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


def read(kind, arm, roots):
    data = {}
    for root, name in sorted((root, name) for root in roots for name in os.listdir(root)):
        m = (NEW if kind == "new" else COPY).match(name)
        if not m or m["arm"] not in ("base", arm):
            continue
        with open(f"{root}/{name}/{name}.w469.json", encoding="utf-8") as fh:
            run = json.load(fh)
        run["crash"] = 0
        if kind == "new":
            with open(f"{root}/{name}/{name}.json", encoding="utf-8") as fh:
                run["crash"] = sum(((json.load(fh).get("collapse") or {}).get("counts") or {}).values())
        data.setdefault(m["key"], {})["base" if m["arm"] == "base" else "on"] = run
    return {k: (v["base"], v["on"]) for k, v in sorted(data.items()) if len(v) == 2}


def main(kind, arm, *roots):
    pairs, since = read(kind, arm, roots), SINCE[kind]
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
        view[f"{g}.jobless"] = lambda r, g=g: cells(r["jobless"], 1, **out(g))
        view[f"{g}.dark"] = lambda r, g=g: cells(r["power"], 1, **out(g))
        view[f"{g}.fails"] = lambda r, g=g: sum(v for k, v in r["events"].items() if k.split("|")[0] in fails and k.split("|")[2] == g and k.split("|")[3] in since)
        view[f"{g}.foodfails"] = lambda r, g=g: sum(v for k, v in r["events"].items() if k.split("|")[0] in fails and k.split("|")[1] == "food_factory" and k.split("|")[2] == g and k.split("|")[3] in since)
        view[f"{g}.swing"] = lambda r, g=g: cells(r["swing"], 1, ("food_factory",), **out(g)) / max(1, cells(r["swing"], 0, ("food_factory",), **out(g)))
        view[f"{g}.stop"] = lambda r, g=g: cells(r["stopped"], None, ("food_factory",), **out(g)) / max(1, cells(r["fac_turns"], None, ("food_factory",), **out(g)))
        view[f"{g}.split"] = lambda r, g=g: cells(r["split"], 1, **out(g)) / max(1, cells(r["split"], 0, **out(g)))
        view[f"{g}.left"] = lambda r, g=g: cells(r["left"], 1, **out(g)) / max(1, cells(r["left"], 0, **out(g)))
        view[f"{g}.grade"] = lambda r, g=g: cells(r.get("grades", {}), 1, **out(g)) / max(1, cells(r.get("grades", {}), 0, **out(g)))
        view[f"{g}.graded"] = lambda r, g=g: sum(v for k, v in r["events"].items() if k.split("|")[0] == "grade_started" and k.split("|")[2] == g and k.split("|")[3] in since)
        view[f"{g}.cpi"] = lambda r, g=g: math.exp(cells(r["cpi"], 1, **out(g)) / max(1, cells(r["cpi"], 0, **out(g))))
        for x in (*FOODS, "consumer_goods", "building_materials"):
            view[f"{g}.price.{x}"] = lambda r, g=g, x=x: math.exp(cells(r["prices"], 1, (x,), **out(g)) / max(1, cells(r["prices"], 0, (x,), **out(g))))
    view |= {
        "underfed": lambda r: cells(r["underfed"], since=since),
        "deaths": lambda r: cells(r["deaths"], since=since),
        "crash": lambda r: r["crash"],
        "gdp": lambda r: r["real_gdp"],
        "people": lambda r: r["population"],
        "wait": lambda r: cells(r["no_grid"], 0, since=since),
        "idle": lambda r: cells(r["no_grid"], 1, since=since),
        "roads": lambda r: cells(r["queue"], 2, since=since),
        "water": lambda r: cells(r["queue"], 3, since=since),
        "queue": lambda r: cells(r["queue"], 1, since=since),
    }

    def both(name):
        off, on = ([view[name](p[i]) for p in pairs.values()] for i in (0, 1))
        gaps = [b - a for a, b in zip(off, on, strict=True)]
        wide = statistics.stdev(gaps) * len(gaps) ** 0.5 if len(gaps) > 1 else 0.0
        return sum(off), sum(on), sum(gaps), wide

    s = {name: both(name) for name in view}
    worse = lambda n, limit: s[n][1] > limit * s[n][0] and s[n][2] > 2 * s[n][3]  # noqa: E731
    middle = lambda n: statistics.median([view[n](b) / view[n](a) for a, b in pairs.values() if view[n](a)] or [0.0])  # noqa: E731
    cpi = statistics.median(b["cpi_last"] / a["cpi_last"] for a, b in pairs.values() if a["cpi_last"])
    wait, fed = s["wait"], s["underfed"]
    lines = [
        ("ほかの国の 4 つの食べ物の足りない割合の和", not worse("other.lack", FAILS), "other.lack"),
        ("計画経済の国の 4 つの食べ物の足りない割合の和", not worse("planned.lack", FAILS), "planned.lack"),
        ("ほかの国の食べ物でない財の足りない割合の和", not worse("other.rest", FAILS), "other.rest"),
        ("ほかの国の実質 GDP", s["other.gdp"][1] >= GDP * s["other.gdp"][0], "other.gdp"),
        ("計画経済の国の実質 GDP", s["planned.gdp"][1] >= GDP * s["planned.gdp"][0], "planned.gdp"),
        ("ほかの国の家計の消費（実質）", s["other.spend"][1] >= GDP * s["other.spend"][0], "other.spend"),
        ("計画経済の国の家計の消費（実質）", s["planned.spend"][1] >= GDP * s["planned.spend"][0], "planned.spend"),
        ("ほかの国の失業率 20% 超えの島×ターン", not worse("other.jobless", WORSE), "other.jobless"),
        ("ほかの国の倒産と閉鎖の始め", not worse("other.fails", FAILS), "other.fails"),
        ("ほかの国の停電", not worse("other.dark", WORSE), "other.dark"),
        ("計画経済の国の停電", not worse("planned.dark", WORSE), "planned.dark"),
        ("計画経済の国の食べ物でない財の足りない割合の和", not worse("planned.rest", FAILS), "planned.rest"),
        ("道路の整備度の和", s["roads"][1] >= ROADS * s["roads"][0], "roads"),
        ("上下水道の整備度の和", s["water"][1] >= ROADS * s["water"][0], "water"),
    ]
    if kind == "new":
        lines += [
            ("電線を待つ施設×月が増えていない", not worse("wait", 1.0), "wait"),
            ("食べられた割合 0.95 未満の島×ターン", fed[1] <= max(1.1 * fed[0], fed[0] + ROOM), "underfed"),
            ("崩れ", s["crash"][1] <= s["crash"][0] + ROOM, "crash"),
        ]
    else:
        lines.insert(0, ("効き: 電線を待つ施設×月", wait[1] <= EFFECT * wait[0] and -wait[2] > 2 * wait[3], "wait"))
        lines += [("食べられた割合 0.95 未満の島×ターン", not worse("underfed", WORSE), "underfed")]
    lines += [
        ("終わりの 50 ターンの実質 GDP", s["gdp"][1] >= GROWTH * s["gdp"][0], "gdp"),
        ("終わりの人口", s["people"][1] >= GROWTH * s["people"][0], "people"),
    ]

    def words(name):
        off, on, moved, wide = s[name]
        n = len(pairs)
        if name.split(".")[-1] in ("swing", "stop", "split", "left", "cpi", "grade") or ".price." in name:  # 組ごとの平均
            return f"{off / n:,.4g} → {on / n:,.4g}（組の比の中央値 {middle(name):.3f}、差 {moved / n:+,.3g} ± {wide / n:,.3g}）"
        unit = 1e9 if any(x in name for x in ("gdp", "spend", "made")) else 1e6 if name in ("people", "deaths") else 1
        return f"{off / unit:,.4g} → {on / unit:,.4g}（{on / off if off else 0:.3f} 倍、差 {moved / unit:+,.3g} ± {wide / unit:,.3g}）"

    print(f"## {arm}（{kind}、{len(pairs)} / {SETS[kind]} 組）")
    for label, ok, name in lines:
        print(f"- {'合格' if ok else '**外れ**'}{'' if whole else '（途中）'} {label}: {words(name)}")
    print(f"- {'合格' if 0 < cpi <= PRICE else '**外れ**'}{'' if whole else '（途中）'} 終わりの物価指数の比の中央値 {cpi:.3f}")
    print("見るだけ:")
    for name, label in (("wait", "電線を待つ施設×月"), ("idle", "電線を待つ働き手×月"), ("queue", "工事の列の長さの和")):
        print(f"  - {label}: {words(name)}")
    named = {"other": "ほか", "planned": "計画経済"}
    for g, w in named.items():
        for x in FOODS:
            print(f"  - {w}の {x} の足りない割合の和: {words(f'{g}.lack.{x}')}")
        for name, label in (("foodfails", "食品工場の倒産と閉鎖"), ("swing", "食品工場の作る量の目標の 1 か月の動き（千分率）"), ("stop", "食品工場の止まっている割合"),
                            ("split", "余った市場で、売り手が全部と 0 に割れた割合"), ("left", "売れ残りの割合"), ("made", "作った物（初めの値段）"), ("cpi", "物価指数"),
                            ("grade", "農場・林業場・牧場・漁港の機械化の段の平均"), ("graded", "機械化の始め")):  # fmt: skip
            print(f"  - {w}の{label}: {words(f'{g}.{name}')}")
        if g == "other":
            for x in (*FOODS, "consumer_goods", "building_materials"):
                print(f"  - {w}の {x} の値段（初めの値段に対する倍率）: {words(f'{g}.price.{x}')}")
    print(f"  - 死んだ人: {words('deaths')}")


if __name__ == "__main__":
    main(*sys.argv[1:])
