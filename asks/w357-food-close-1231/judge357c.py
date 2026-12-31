"""w357c の読み: IN-47（電線を先に引く）で、計画経済でない国の食品工場の倒産と閉鎖が増えたのは本当か。何で倒れたか。
読み方は、回す前に決めた（README.md と同じ）。揺れ = 組ごとの差の標準偏差 × √組の数

    python3 -I judge357c.py <by-run のあるフォルダ>
"""

import collections
import json
import math
import os
import re
import statistics
import sys

NAME = re.compile(r"^w357c-(?P<arm>base|line)-(?P<key>[a-z]+-s[0-9]+)$")
PAIRS, SURE, SMALL = 8, 2.0, 0.05  # 組の数。増えが揺れの 2 倍より大きく、5% より多ければ「本物」
CAUSES = ("電気が無い", "原料が無い・高い", "人手が足りない", "お金切れ（原料・電気・賃金を払えない）", "在庫が売れる量の 4 か月分より多い", "値段が費用に届かない", "ほか")


def cause(row):
    """倒産・閉鎖の前の 12 か月で、何が一番の重しだったか（上から初めに当てはまった物）。"""
    months, _, price, _, offered, sold = row[6], *row[7:12]
    n = sum(months.values())
    share = lambda *heads: sum(v for k, v in months.items() if k.split(":")[0] in heads) / n  # noqa: E731
    if share("power", "no_grid") >= 0.25:
        return CAUSES[0]
    if share("input", "input_price") >= 0.25:
        return CAUSES[1]
    if share("workers", "engineers") >= 0.25:
        return CAUSES[2]
    if share("funds", "wages") >= 0.25:
        return CAUSES[3]
    if sold < 0.2 * offered:  # 売りに出した量は、手元の在庫と今月の分の和
        return CAUSES[4]
    if price and price < 1.0:
        return CAUSES[5]
    return CAUSES[6]


def pair_line(name, base, line):
    d = [b - a for a, b in zip(base, line, strict=True)]
    wob = statistics.stdev(d) * math.sqrt(len(d)) if len(d) > 1 else float("nan")
    a, b = sum(base), sum(line)
    print(f"  {name}: {a:,.4g} → {b:,.4g}（{b / a if a else 0:.3f} 倍、差 {sum(d):+,.4g} ± {wob:,.3g}、増えた組 {sum(x > 0 for x in d)}/{len(d)}）")
    return sum(d), wob, a


def main(root):
    data = collections.defaultdict(dict)
    for name in sorted(os.listdir(root)):
        m = NAME.match(name)
        path = f"{root}/{name}/{name}.w469.json" if m else ""
        if m and os.path.exists(path):
            with open(path, encoding="utf-8") as fh:
                data[m["key"]][m["arm"]] = json.load(fh)
    pairs = [v for _, v in sorted(data.items()) if len(v) == 2]
    if not pairs:
        raise SystemExit("組がない")
    print(f"## w357c（{len(pairs)} / {PAIRS} 組）" + ("" if len(pairs) == PAIRS else "  ※組がそろっていない。決めるのはそろってから"))
    count = lambda run, *kinds: sum(v for k, v in run["events"].items() if k.split("|")[0] in kinds and k.split("|")[1:3] == ["food_factory", "other"])  # noqa: E731
    ends = ("facility_bankrupt", "facility_closed")
    more, wob, base = pair_line("食品工場の倒産と閉鎖（決める数）", *[[count(p[a], *ends) for p in pairs] for a in ("base", "line")])
    if more > SURE * wob and more > SMALL * base:
        print("  → 本物の増えとみる。下の、増えの半分以上を占めるわけを追う")
    elif more <= wob:
        print("  → 前の測りの増えは、たまたまだったとみて終わりにする")
    else:
        print("  → 決められない。これ以上は追わず、分からないと書いて残す")
    print("見るだけ:")
    pair_line("倒産", *[[count(p[a], "facility_bankrupt") for p in pairs] for a in ("base", "line")])
    pair_line("閉鎖", *[[count(p[a], "facility_closed") for p in pairs] for a in ("base", "line")])
    pair_line("参入", *[[count(p[a], "private_entry", "private_entry_small") for p in pairs] for a in ("base", "line")])
    print("何で倒れたか（倒産か閉鎖に入った時の、前の 12 か月。61 ターン目から）:")
    for c in CAUSES:
        pair_line(c, *[[sum(cause(r) == c for r in p[a]["fails"] if r[0] > 60) for p in pairs] for a in ("base", "line")])
    print("食品工場の全部の月（倒産・閉鎖中を除く、61 ターン目から。平均）:")
    names = ("月の数", "稼働率", "売りに出した量", "売れた量", "値段÷費用", "原料の値段÷初めの値段", "手元のお金", "借り")
    for n, label in enumerate(names):
        cells = [[[v for k, v in p[a]["census"].items() if k != "t1_60"] for p in pairs] for a in ("base", "line")]
        vals = [[sum(c[n] for c in cs) / (1 if n == 0 else max(1, sum(c[0] for c in cs))) for cs in side] for side in cells]
        pair_line(label, *vals)
    print("輸出入の量（額 ÷ その月の値段。61 ターン目から）と、加工食品の生産:")
    late = lambda table, head: sum(v for k, v in table.items() if k.startswith(head) and not k.endswith("|t1_60"))  # noqa: E731
    for who, label in (("other", "ほかの国"), ("planned", "計画経済の国")):
        for good, name in (("food", "加工食品"), ("grain", "穀物"), ("fish", "魚")):
            for way, verb in (("import", "輸入"), ("export", "輸出")):
                pair_line(f"{label} {name}の{verb}", *[[late(p[a]["trade"], f"{way}|{good}|{who}|") for p in pairs] for a in ("base", "line")])
        pair_line(f"{label} 加工食品の生産", *[[late(p[a]["made"], f"food|{who}|") for p in pairs] for a in ("base", "line")])
    for a in ("base", "line"):
        why = collections.Counter()
        for p in pairs:
            for k, v in p[a]["why"].items():
                if not k.endswith("|t1_60"):
                    why[k.split("|")[0].split(":")[0]] += v
        total = sum(why.values())
        print(f"  止まるわけの割合 {a}: " + "、".join(f"{k} {v / total:.1%}" for k, v in why.most_common(9)))


if __name__ == "__main__":
    main(sys.argv[1])
