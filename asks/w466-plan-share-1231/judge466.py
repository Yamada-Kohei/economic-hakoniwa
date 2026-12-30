"""w466-plan-power の判定: 計画経済の国の停電の直し 2 つ（FM-105 power.fuel_reserve_in_plan・FX-131 trade.plan_weight_share）。
腕は base（今の既定）・fuel（FM-105）・both（FM-105 と FX-131）。FM-105 は base → fuel、FX-131 は fuel → both で読む。
線は、測りを頼む前に決めた（README.md と同じ数）。結果を見てから変えない。腕を 2 つの包みに分けて回した時は、フォルダを並べる。

    python3 -I judge466.py <new か copies> <by-run のあるフォルダ> [<もう片方の by-run>]
"""

import json
import os
import re
import statistics
import sys

NEW = re.compile(r"^w466-(?P<arm>base|fuel|both)-(?P<key>[a-z]+-s[0-9]+)$")
COPY = re.compile(r"^w466c-(?P<arm>base|fuel|both)-(?P<key>c[0-9]+-d[0-9]+)$")
SETS = {"new": 32, "copies": 16}
MEATS, FOODS = ("meat", "food"), ("fish", "meat", "food", "grain")
EFFECT = 0.90  # 新しい世界の計画経済の島の停電（base → fuel だけ）。減りが揺れの 2 倍より大きいことも要る
GOT, GDP, LACK, GROWTH, CPI = 0.98, 0.99, 1.08, 0.98, 1.05
WORSE, FAILS = 1.10, 1.05  # これを超えて、増えが揺れの 2 倍より大きければ外れ
ROOM = 42  # 新しい世界の、崩れと食べられた割合 0.95 未満の余裕（前の測りと同じ）
LATE = {"new": ("t121_180", "t181_300", "t301_end"), "copies": ("t97_168", "t169_240", "t241_end")}
FROM = {"new": ("t61_120", "t121_180", "t181_300", "t301_end"), "copies": LATE["copies"]}


def fits(key, parts):
    wanted = [None if x is None else x if isinstance(x, tuple) else (x,) for x in parts]
    return all(want is None or cell in want for want, cell in zip(wanted, key.split("|"), strict=False))


def total(run, name, *parts):
    return sum(v for k, v in run[name].items() if fits(k, parts))


def pick(run, name, at, *parts):
    return sum(v[at] for k, v in run[name].items() if fits(k, parts))


def read(kind, roots):
    data = {}
    for root, name in sorted((root, name) for root in roots for name in os.listdir(root)):
        m = (NEW if kind == "new" else COPY).match(name)
        if not m:
            continue
        end = ".w466.json" if kind == "new" else ".json"
        with open(f"{root}/{name}/{name}{end}", encoding="utf-8") as fh:
            run = json.load(fh)
        run["crash"] = 0
        if kind == "new":
            with open(f"{root}/{name}/{name}.json", encoding="utf-8") as fh:
                run["crash"] = sum(((json.load(fh).get("collapse") or {}).get("counts") or {}).values())
        data.setdefault(m["key"], {})[m["arm"]] = run
    return data


def main(kind, *roots):
    data, late, since = read(kind, roots), LATE[kind], FROM[kind]
    price = lambda r, g: pick(r, "prices", 1, g, "other", since) / max(1, pick(r, "prices", 0, g, "other", since))  # noqa: E731
    view = {
        "plan_dark": lambda r: pick(r, "power", "short", "planned", late),
        "dark": lambda r: pick(r, "power", "short", "other", late),
        "got": lambda r: total(r, "bought", MEATS, "planned", since),
        "plan_lack": lambda r: total(r, "depth", MEATS, "planned", since),
        "plan_gdp": lambda r: total(r, "real_gdp_by", "planned", since),
        "other_gdp": lambda r: total(r, "real_gdp_by", "other", since),
        "lack": lambda r: total(r, "depth", FOODS, "other", since),
        "underfed": lambda r: total(r, "underfed", None, since),
        "crash": lambda r: r["crash"],
        "fails": lambda r: total(r, "events", ("facility_bankrupt", "facility_closing"), None, None, since),
        "gdp": lambda r: r["real_gdp"],
        "people": lambda r: r["population"],
        "owed": lambda r: total(r, "money", "fx.swap.borrowed", "planned", since),
        "coal": lambda r: total(r, "goods_depth", "coal", "other"),
        "coal_price": lambda r: price(r, "coal"),
        "jobless": lambda r: pick(r, "jobless", 1, None, since),
        "plan_other_goods": lambda r: sum(v for k, v in r["goods_depth"].items() if k.endswith("|planned") and k.split("|")[0] not in FOODS),
        "zero_fuel": lambda r: total(r, "weight_cut", ("coal", "fuel", "crude_oil"), "zero"),
        "plan_underfed": lambda r: total(r, "underfed", "planned", since),
        "plan_grain": lambda r: total(r, "depth", "grain", "planned", since),
        "plan_raw": lambda r: sum(v for k, v in r["goods_depth"].items() if k.endswith("|planned") and r["tiers"].get(k.split("|")[0]) == 3),
        "cut_raw": lambda r: sum(v for k, v in r["weight_cut"].items() if r["tiers"].get(k.split("|")[0]) == 3),
        "coal_out": lambda r: pick(r, "coal_need", 0, since),
        "coal_fall": lambda r: pick(r, "coal_need", 1, since),
        "cut": lambda r: total(r, "weight_cut"),
    }
    plan_only = {"plan_dark", "got", "plan_lack", "plan_gdp", "owed", "plan_other_goods", "zero_fuel", "cut", "plan_underfed", "plan_grain", "plan_raw", "cut_raw", "coal_out", "coal_fall"}
    for low, high, what in (("base", "fuel", "FM-105"), ("fuel", "both", "FX-131")):
        pairs = {k: (v[low], v[high]) for k, v in data.items() if low in v and high in v}
        if not pairs:
            continue
        whole = len(pairs) == SETS[kind]

        def both(name, pairs=pairs):
            keep = [p for k, p in pairs.items() if not (name in plan_only and k.startswith("none"))]
            off, on = ([view[name](p[i]) for p in keep] for i in (0, 1))
            gaps = [b - a for a, b in zip(off, on, strict=True)]
            wide = statistics.stdev(gaps) * len(gaps) ** 0.5 if len(gaps) > 1 else 0.0
            return sum(off), sum(on), sum(gaps), wide

        s = {name: both(name) for name in view}
        worse = lambda n, limit: s[n][1] > limit * s[n][0] and s[n][2] > 2 * s[n][3]  # noqa: B023, E731
        dark = s["plan_dark"]
        cpi = [b["cpi_mean"] / a["cpi_mean"] for a, b in pairs.values() if a["cpi_mean"]]
        middle = statistics.median(cpi) if cpi else 0.0
        lines = []
        if kind == "new" and what == "FM-105":
            lines.append(("効き: 計画経済の島の停電", dark[1] <= EFFECT * dark[0] and -dark[2] > 2 * dark[3], "plan_dark"))
        else:
            lines.append(("計画経済の島の停電（増えていないか）", not worse("plan_dark", WORSE), "plan_dark"))
        lines += [
            ("ほかの島の停電", not worse("dark", WORSE), "dark"),
            ("計画経済の家計が買えた肉と加工食品", s["got"][1] >= GOT * s["got"][0], "got"),
            ("計画経済の実質 GDP", s["plan_gdp"][1] >= GDP * s["plan_gdp"][0], "plan_gdp"),
            ("ほかの実質 GDP", s["other_gdp"][1] >= GDP * s["other_gdp"][0], "other_gdp"),
            ("ほかの島の食べ物 4 つの足りない割合の和", s["lack"][1] <= LACK * s["lack"][0], "lack"),
        ]
        if kind == "new":
            fed = s["underfed"]
            lines += [
                ("計画経済の肉と加工食品の足りない割合の和", s["plan_lack"][1] <= LACK * s["plan_lack"][0], "plan_lack"),
                ("食べられた割合 0.95 未満", fed[1] <= max(1.1 * fed[0], fed[0] + ROOM), "underfed"),
                ("崩れ", s["crash"][1] <= s["crash"][0] + ROOM, "crash"),
            ]
        else:
            lines += [
                ("食べられた割合 0.95 未満", not worse("underfed", WORSE), "underfed"),
                ("倒産と閉鎖の始め", not worse("fails", FAILS), "fails"),
            ]
        lines += [
            ("終わりの 50 ターンの実質 GDP", s["gdp"][1] >= GROWTH * s["gdp"][0], "gdp"),
            ("終わりの人口", s["people"][1] >= GROWTH * s["people"][0], "people"),
        ]

        def words(name, s=s):
            off, on, moved, wide = s[name]
            unit = 1e9 if "gdp" in name else 1e6 if name in ("got", "people") else 1
            return f"{off / unit:,.4g} → {on / unit:,.4g}（{on / off if off else 0:.3f} 倍、差 {moved / unit:+,.3g} ± {wide / unit:,.3g}）"

        print(f"\n## {what}（{low} → {high}、{len(pairs)} / {SETS[kind]} 組）")
        for label, ok, name in lines:
            print(f"- {'合格' if ok else '**外れ**'}{'' if whole else '（途中）'} {label}: {words(name)}")
        print(f"- {'合格' if 0 < middle <= CPI else '**外れ**'}{'' if whole else '（途中）'} 物価指数の比の中央値 {middle:.3f}")
        print("見るだけ（悪い側へ 1 割以上で揺れの 2 倍を超えたら、入にする前にネオンに数を見せる）:")
        for name, label in (("owed", "計画経済の融通の借り"), ("coal", "ほかの島の石炭の足りない割合の和"), ("coal_price", "ほかの島の石炭の値段"), ("jobless", "失業率 20% 超えの島×ターン"), ("plan_underfed", "計画経済の島の、食べられた割合 0.95 未満"), ("plan_grain", "計画経済の島の穀物の足りない割合の和"), ("plan_other_goods", "計画経済の島の食べ物でない財の足りない割合の和"), ("plan_raw", "うち、原料と部品（外貨を使う順の 3 段）"), ("fails", "倒産と閉鎖の始め"), ("cut", "国営の商社の、重さで縮んだ輸入の注文"), ("cut_raw", "うち、原料と部品"), ("zero_fuel", "うち、燃料が 1 つも頼めなかった分"), ("coal_out", "計画経済の、石炭が切れて火力の止まった島×ターン"), ("coal_fall", "うち、輸出の計画が数える石炭の要る量が、直近 12 ターンの最大の半分を割っていた分（ネオン #10341 の 1）")):
            print(f"  - {label}: {words(name)}")


if __name__ == "__main__":
    main(*sys.argv[1:])
