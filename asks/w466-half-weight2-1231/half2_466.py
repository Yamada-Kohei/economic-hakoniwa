"""w466-half-weight2-1231 の読み: FX-131 の分け方 3 つを、国営の商社の扱える重さを半分にした世界（h2・hc2）と、ふつうの重さの写し（fc2）で比べる。形を決めるための調べ（README.md の決め方のまま）。

    python3 -I half2_466.py <by-run のあるフォルダ>
"""

import json
import os
import re
import statistics
import sys

NAME = re.compile(r"^w466(?P<c>h|hc|fc)2-(?P<form>none|share|first)-(?P<key>.+)$")
FOODS = ("fish", "meat", "food", "grain")
LATE = {"h": ("t121_180", "t181_300", "t301_end"), "hc": ("t97_168",), "fc": ("t97_168",)}


def fits(key, parts):
    wanted = [None if x is None else x if isinstance(x, tuple) else (x,) for x in parts]
    return all(want is None or cell in want for want, cell in zip(wanted, key.split("|"), strict=False))


def total(run, name, *parts):
    return sum(v for k, v in run[name].items() if fits(k, parts))


def pick(run, name, at, *parts):
    return sum(v[at] for k, v in run[name].items() if fits(k, parts))


def main(root):
    data = {"h": {}, "hc": {}, "fc": {}}
    for name in sorted(os.listdir(root)):
        m = NAME.match(name)
        path = f"{root}/{name}/{name}" + (".w466.json" if m and m["c"] == "h" else ".json")
        if m and os.path.exists(path):
            with open(path, encoding="utf-8") as fh:
                data[m["c"]].setdefault(m["key"], {})[m["form"]] = json.load(fh)
    for kind, title in (("h", "重さを半分にした小さい世界（121 ターン目から）"), ("hc", "重さを半分にした 49 島の写し（T97〜T168）"), ("fc", "ふつうの重さの 49 島の写し（T97〜T168）")):
        sets = {k: v for k, v in data[kind].items() if len(v) == 3}
        if not sets:
            continue
        late = LATE[kind]
        view = {
            "計画経済の島の停電（島×ターン）": lambda r, w: pick(r, "power", "short", "planned", w),
            "ほかの島の停電": lambda r, w: pick(r, "power", "short", "other", w),
            "計画経済の島の、食べられた割合 0.95 未満": lambda r, w: total(r, "underfed", "planned", w),
            "ほかの島の、食べられた割合 0.95 未満": lambda r, w: total(r, "underfed", "other", w),
            "計画経済の島の食べ物 4 つの足りない割合の和": lambda r, w: total(r, "depth", FOODS, "planned", w),
            "うち穀物": lambda r, w: total(r, "depth", "grain", "planned", w),
            "計画経済の家計が買えた肉と加工食品": lambda r, w: total(r, "bought", ("meat", "food"), "planned", w) / 1e6,
            "計画経済の実質 GDP（十億）": lambda r, w: total(r, "real_gdp_by", "planned", w) / 1e9,
            "ほかの実質 GDP（十億）": lambda r, w: total(r, "real_gdp_by", "other", w) / 1e9,
            "ほかの島の食べ物 4 つの足りない割合の和": lambda r, w: total(r, "depth", FOODS, "other", w),
            "食べられた割合 0.95 未満（全部の島）": lambda r, w: total(r, "underfed", None, w),
            "倒産と閉鎖の始め": lambda r, w: total(r, "events", ("facility_bankrupt", "facility_closing"), None, None, w),
            "製油所の稼働率の和（全部の島）": lambda r, w: total(r, "rates", "refinery", w),
            "重さで縮んだ燃料の注文": lambda r, w: total(r, "weight_cut", ("coal", "fuel", "crude_oil"), None, w),
            "うち 1 つも頼めなかった": lambda r, w: total(r, "weight_cut", ("coal", "fuel", "crude_oil"), "zero", w),
            "重さで縮んだ主食の注文": lambda r, w: total(r, "weight_cut", FOODS, None, w),
            "重さで縮んだほかの注文": lambda r, w: total(r, "weight_cut", None, None, w) - total(r, "weight_cut", (*FOODS, "coal", "fuel", "crude_oil"), None, w),
        }
        print(f"\n## {title} {len(sets)} 組")
        got = {}
        for label, f in view.items():
            v = {a: [f(s[a], late) for s in sets.values()] for a in ("none", "share", "first")}
            cells = []
            for low, high in (("none", "share"), ("none", "first"), ("share", "first")):
                gaps = [b - a for a, b in zip(v[low], v[high], strict=True)]
                wide = statistics.stdev(gaps) * len(gaps) ** 0.5 if len(gaps) > 1 else 0.0
                got[label, low, high] = (sum(v[low]), sum(v[high]), sum(gaps), wide)
                cells.append(f"{low}→{high} {sum(v[high]) / sum(v[low]) if sum(v[low]) else 0:.3f} 倍 {sum(gaps):+,.4g} ± {wide:,.3g}")
            print(f"- {label}: none {sum(v['none']):,.5g} / share {sum(v['share']):,.5g} / first {sum(v['first']):,.5g}（" + "・".join(cells) + "）")
        up = lambda label, low, high, limit: got[label, low, high][1] > limit * got[label, low, high][0] and got[label, low, high][2] > 2 * got[label, low, high][3]  # noqa: B023, E731
        if kind == "h":
            dark, fed, lack = "計画経済の島の停電（島×ターン）", "計画経済の島の、食べられた割合 0.95 未満", "計画経済の島の食べ物 4 つの足りない割合の和"
            a, b, moved, wide = got[dark, "share", "first"]
            less = b <= 0.80 * a and -moved > 2 * wide
            hurt = up(fed, "share", "first", 1.10) or got[lack, "share", "first"][1] > 1.05 * got[lack, "share", "first"][0] or up("ほかの島の停電", "share", "first", 1.10)
            worse = up(dark, "none", "share", 1.10) and not up(dark, "none", "first", 1.10)
            print(f"\n決め方（回す前に決めた）: ① first の停電が share の 0.80 倍以下で揺れの 2 倍を超えて少ない = {less}、② share が none より停電を増やし、first は増やさない = {worse}、③ first が share より食べ物かほかの島の停電を悪くする = {hurt}")
            print("→ " + ("first に替える（ネオンに見せる）" if (less or worse) and not hurt else "share のまま"))
        if kind == "fc":
            for form in ("share", "first"):
                ratio = lambda label: got[label, "none", form][1] / max(1e-9, got[label, "none", form][0])  # noqa: B023, E731
                bad = {
                    "実質 GDP 0.99 倍未満": min(ratio("計画経済の実質 GDP（十億）"), ratio("ほかの実質 GDP（十億）")) < 0.99,
                    "食べ物 4 つの足りない割合の和 1.05 倍超え": max(ratio("計画経済の島の食べ物 4 つの足りない割合の和"), ratio("ほかの島の食べ物 4 つの足りない割合の和")) > 1.05,
                    "0.95 未満 1.10 倍超え": up("食べられた割合 0.95 未満（全部の島）", "none", form, 1.10),
                    "倒産と閉鎖 1.05 倍超え": up("倒産と閉鎖の始め", "none", form, 1.05),
                    "ほかの島の停電 1.10 倍超え": up("ほかの島の停電", "none", form, 1.10),
                }
                hit = [k for k, v in bad.items() if v]
                print(f"\n害の線（none → {form}）: " + ("**当たった** " + "・".join(hit) if hit else "どれにも当たらない"))


if __name__ == "__main__":
    main(sys.argv[1])
