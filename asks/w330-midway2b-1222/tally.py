"""w330-midway2b-1222 の集計。manifest の run ごとの <名前>.json を読み、table.md と tally-result.json を書く。

    python tally.py --manifest manifest.json --out out/

揺れの大きさは、何も直さず運賃だけ 0.1% 動かした 2 つの腕（j1・j2）と切の差から出す。線は「決めた幅」と「揺れの
標準誤差の 2 倍」の大きいほうの内なら合格。標準誤差の 2 倍が線ごとの限りより大きければ、決められない（hold）。
"""

import argparse
import json
import math
import os

RUNS, POINTS = 12, ("264", "300")
ARMS = ("stay", "on", "slow", "j1", "j2")
LABEL = {
    "stay": "切のまま",
    "on": "途中から入",
    "slow": "入・前の形（値段は値幅ずつ）",
    "j1": "切で揺らす（＋）",
    "j2": "切で揺らす（−）",
}
FIRST = 12  # 切り替えてすぐの期間のターン数


def numbers(rows):
    """1 つの続き（48 ターンの行）の数。"""
    late = rows[len(rows) // 2 :]
    tail = rows[-max(1, len(rows) // 4) :]

    def add(key, part=rows):
        return sum(r[key] for r in part)

    def foreign_share(part):
        moved = add("own", part) + add("lent", part) + add("foreign", part)
        return add("foreign", part) / moved if moved else 0.0

    first = rows[:FIRST]
    cargo = add("own") + add("lent") + add("foreign")
    return {
        "first_short": add("short", first),
        "first_share": foreign_share(first),
        "yards": add("yards"),
        "yards_idle": add("yards_idle"),
        "yards_seized": add("yards_seized"),
        "ships_made": add("ships_made"),
        "seller": add("seller"),
        "wanting_all": add("wanting"),
        "short": add("short"),
        "short_flag": add("short_flag"),
        "no_shipping": add("no_shipping"),
        "share": add("foreign") / cargo if cargo else 0.0,
        "lent_share": add("lent") / cargo if cargo else 0.0,
        "cargo": cargo,
        "arrived": add("arrived"),
        "fleet": rows[-1]["fleet"],
        "output": add("output", tail) / len(tail),
        "population": rows[-1]["population"],
        "paid": add("paid_foreign") + add("paid_lent"),
        "wanting": add("wanting", late),
        "wanting_over": add("wanting_over", late),
        "over": add("over", late),
        "seized": rows[-1]["seized"],
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    with open(a.manifest, encoding="utf-8") as fh:
        man = json.load(fh)
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(a.manifest))
    pairs = {}  # (世界, 分かれ目) → 腕 → 数
    for name, info in sorted(man["runs"].items()):
        for path in info.get("artifacts", {}).values():
            if not path.endswith(".json"):
                continue
            with open(os.path.join(base, path), encoding="utf-8") as fh:
                d = json.load(fh)
            for t, arms in d.get("branches", {}).items():
                if all(len(arms.get(arm, [])) == d["window"] for arm in ARMS):
                    pairs[(f"{d['scenario']}-s{d['seed']}", t)] = {arm: numbers(arms[arm]) for arm in ARMS}
    n = len(pairs)
    whole = n == RUNS * len(POINTS)

    def total(key, arm):
        return sum(p[arm][key] for p in pairs.values())

    def gap(key, plain=False):
        """入 − 切 の大きさと、揺れの標準誤差。plain なら組ごとの差の平均、そうでなければ合計の比 − 1。"""
        scale = 1.0 if plain else total(key, "stay") / n if n else 0.0
        if not n or not scale:
            return 0.0, 0.0
        mean = sum(p["on"][key] - p["stay"][key] for p in pairs.values()) / n / scale
        noise = [(p[j][key] - p["stay"][key]) / scale for p in pairs.values() for j in ("j1", "j2")]
        return mean, math.sqrt(sum(x * x for x in noise) / len(noise)) / math.sqrt(n)

    verdicts = []

    def put(key, ok, note, unclear=False):
        verdicts.append({"id": key, "verdict": "hold" if not whole or unclear else "pass" if ok else "fail", "note": note})

    def line(key, field, sign, width, limit, plain=False):
        """sign = +1 なら増えすぎ、-1 なら減りすぎを見る。"""
        mean, error = gap(field, plain)
        band = max(width, 2 * error)
        unit = "ポイント" if plain else "%"
        return (
            sign * mean <= band,
            f"{mean * 100:+.2f} {unit}（揺れの標準誤差 {error * 100:.2f}、許す幅 {band * 100:.2f}）",
            2 * error > limit,
        )

    before, after = total("wanting_over", "stay"), total("wanting_over", "on")
    put("mid_price", after * 3 <= before, f"{before:,.0f} → {after:,.0f}", unclear=before < 30)
    for key, field, sign, width, limit, plain in (
        ("mid_first", "first_short", 1, 0.05, 0.20, False),
        ("mid_first_share", "first_share", 1, 0.02, 0.06, True),
        ("mid_short", "short", 1, 0.05, 0.20, False),
        ("mid_share", "share", 1, 0.02, 0.06, True),
        ("mid_imports", "arrived", -1, 0.02, 0.04, False),
        ("mid_fleet", "fleet", -1, 0.05, 0.10, False),
        ("mid_paid", "paid", 1, 0.05, 0.30, False),
    ):
        ok, note, unclear = line(key, field, sign, width, limit, plain)
        put(key, ok, note, unclear)
    grown, people = line("", "output", -1, 0.02, 0.04), line("", "population", -1, 0.01, 0.02)
    put("mid_growth", grown[0] and people[0], f"実質の産出 {grown[1]}、人口 {people[1]}", grown[2] or people[2])

    lines = ["## 組ごと（切のまま・途中から入・前の形・揺らした 2 つ）", ""]
    lines += ["| 世界と分かれ目 | 外国の船に回した島×ターン | 外国の船の割合（重さ × 区画） | 船団（最後） |", "|---|---|---|---|"]
    for (world, t), p in sorted(pairs.items()):
        cells = [
            "・".join(f"{p[arm]['short']:,.0f}" for arm in ARMS),
            "・".join(f"{p[arm]['share']:.1%}" for arm in ARMS),
            "・".join(f"{p[arm]['fleet']:.1f}" for arm in ARMS),
        ]
        lines.append(f"| {world} T{t} | " + " | ".join(cells) + " |")
    lines += ["", f"## 合計（{n} 組）", "", "| 数えた物 | " + " | ".join(LABEL[arm] for arm in ARMS) + " |", "|---|" + "---|" * len(ARMS)]
    for label, key, fmt in (
        ("外国の船に荷を回した島×ターン（海運業のない島も数える）", "short", "{:,.0f}"),
        ("　うち切り替えから 12 ターン目まで", "first_short", "{:,.0f}"),
        ("自分の船が足りなかった島×ターン（w330-ship-cap-1222 の cap_short と同じ数え方）", "short_flag", "{:,.0f}"),
        ("海運業のない島×ターン", "no_shipping", "{:,.0f}"),
        ("運んだ荷（トン × 区画）", "cargo", "{:,.0f}"),
        ("届いた輸入（決まった値段）", "arrived", "{:,.0f}"),
        ("船団の隻数（窓の最後）", "fleet", "{:,.1f}"),
        ("外国の船と借りた船に払った運賃 ÷ 物価", "paid", "{:,.0f}"),
        ("船を買いに出ていた島×ターン（後ろ半分）", "wanting", "{:,.0f}"),
        ("　うち値段が上限の 1.5 倍を超えた数", "wanting_over", "{:,.0f}"),
        ("値段が上限の 1.5 倍を超えた島×ターン（後ろ半分）", "over", "{:,.0f}"),
        ("実質の産出（後ろ 4 分の 1 の平均）", "output", "{:,.0f}"),
        ("人口（最後）", "population", "{:,.0f}"),
        ("差し押さえ中の海運業・商社・造船所（最後）", "seized", "{:,.0f}"),
        ("動いている造船所（造船所×ターン）", "yards", "{:,.0f}"),
        ("　うち前注文を持たない", "yards_idle", "{:,.0f}"),
        ("差し押さえ中の造船所（造船所×ターン）", "yards_seized", "{:,.0f}"),
        ("造った輸送船（隻）", "ships_made", "{:,.1f}"),
        ("船を買いに出ていた島×ターン（全部）", "wanting_all", "{:,.0f}"),
        ("　うち島の市場で船の約定があった", "seller", "{:,.0f}"),
    ):
        lines.append(f"| {label} | " + " | ".join(fmt.format(total(key, arm)) for arm in ARMS) + " |")
    for label, key in (("外国の船の割合（組の平均）", "share"), ("　切り替えから 12 ターン目まで", "first_share"), ("ほかの国の船の割合（組の平均）", "lent_share")):
        lines.append(f"| {label} | " + " | ".join(f"{total(key, arm) / n:.2%}" if n else "-" for arm in ARMS) + " |")

    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump({"lines": verdicts}, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
