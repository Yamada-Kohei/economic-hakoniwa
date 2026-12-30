"""fish-why-1231 を読む。使い方: python -I tally.py <結果のフォルダ（by-run か、その上）>

読み方（回す前に決めた。合否ではなく、わけを分けるため）:
- 「魚が 1 年ほど売り切れた」件数（崩れの記録の売り切れのうち、what に fish のある物）を、腕ごとに 6 組の和で並べる。
- base − 腕 が、base − all4 の半分以上なら、その変更が主なわけと読む。どの腕も半分に届かなければ、重なりで増えたと読む。
- all4 が base の 0.75 倍より多ければ、わけはこの 4 つの外にあると読む（次の調べへ）。
"""

import collections
import glob
import json
import os
import re
import sys

ARMS = ("base", "pay", "keep", "food", "w456", "all4")


def main() -> None:
    root, data = sys.argv[1], collections.defaultdict(dict)
    for path in glob.glob(os.path.join(root, "**", "fw-*.fish.json"), recursive=True):
        m = re.match(r"fw-([a-z0-9]+)-full-([a-z]+)-s(\d+)\.fish\.json$", os.path.basename(path))
        if not m:
            continue
        stem = path[: -len(".fish.json")]
        rows = [json.load(open(p, encoding="utf-8")) for p in (path, stem + ".json", stem + ".w444.json")]
        data[m[1]][m[2], int(m[3])] = rows
    keys = set.intersection(*(set(data[a]) for a in ARMS if data[a])) if data else set()
    print("そろった組", len(keys), sorted(keys), "腕ごとの本数", {a: len(data[a]) for a in ARMS})
    count = {}
    for a in ARMS:
        if not data[a]:
            continue
        found = [f for k in keys for f in data[a][k][1]["collapse"]["found"]]
        fish = [f for f in found if f["kind"] == "stockout" and "fish" in f["what"]]
        count[a] = len(fish)
        gap = collections.Counter()
        for k in keys:
            for key, v in data[a][k][0]["food"].items():
                good, regime, since = key.split("|")
                if good == "fish":
                    gap["planned" if regime == "planned" else "other", int(since) // 100 * 100] += v[5]
        late = {t: gap["other", t] for t in (0, 100, 200, 300, 400)}
        print(f"{a:5} 魚の売り切れ {len(fish):3} 件・崩れ 全部 {len(found):4}・魚の売りが無い島×ターン（計画経済でない島、100 ターンごと） {late}")
    if "base" in count and "all4" in count:
        whole = count["base"] - count["all4"]
        print("base − all4 =", whole, {a: count["base"] - count[a] for a in count if a not in ("base", "all4")})
        print("all4 ÷ base =", round(count["all4"] / max(1, count["base"]), 3))
    for a in ARMS:
        if not data[a]:
            continue
        closing, kinds, price, wage = (collections.Counter() for _ in range(4))
        for k in keys:
            d = data[a][k][0]
            for key, v in d["closing"].items():
                kind, why, regime, since = key.split("|")
                closing[kind, why] += v[0]
            for key, v in d["kinds"].items():
                kind, regime, since = key.split("|")
                if regime != "planned" and int(since) >= 251:
                    kinds[kind, "n"] += v[0]
                    kinds[kind, "残り"] += v[1]
                    kinds[kind, "稼働"] += v[2]
            for key, v in d["food"].items():
                good, regime, since = key.split("|")
                if regime != "planned" and int(since) >= 251:
                    price[good, "n"] += v[0]
                    price[good, "p"] += v[1]
                    price[good, "約定"] += v[4]
            for key, v in d["wage"].items():
                regime, since = key.split("|")
                if regime != "planned" and int(since) >= 251:
                    for i, name in enumerate(("n", "賃金", "技術者")):
                        wage[name] += v[i]
        ports = {w: closing["fishing_port", w] for w in ("worn", "loss", "idle")}
        print(f"{a:5} 漁港が閉じると決めたわけ {ports}・T251 から（計画経済でない島）:")
        print("       実質の値段", {g: round(price[g, "p"] / max(1, price[g, "n"])) for g in ("fish", "meat", "food", "grain")},
              "約定", {g: round(price[g, "約定"] / 1e9, 3) for g in ("fish", "meat", "food", "grain")},
              "実質の賃金", round(wage["賃金"] / max(1, wage["n"]), 1), "技術者 ÷ 平均", round(wage["技術者"] / max(1, wage["n"]), 3))
        print("       施設×ターン・設備の残り・稼働", {k: (kinds[k, "n"], round(kinds[k, "残り"] / max(1, kinds[k, "n"]), 3), round(kinds[k, "稼働"] / max(1, kinds[k, "n"]), 3)) for k in ("fishing_port", "ranch", "food_factory", "farm")})


main()
