"""w476-repair-0102 の集計: 民営の施設の直す採算を、直した後の姿で見る形（FM-108）を、切と入で比べる（測り直し）。

python -I tally.py <結果の所>
"""

import collections
import json
import os
import statistics
import sys

FULL = {
    "plan": range(251, 261),
    "open": range(251, 257),
    "small": range(251, 259),
    "independent": range(251, 255),
    "none": range(251, 253),
    "war": range(251, 253),
}
LONG = ("plan", "open", "small")  # 500 ターンの場面。ほかは 300 ターン
HOME = (  # 家計の買う財（線 ③）
    "fish",
    "meat",
    "food",
    "grain",
    "clothing",
    "consumer_goods",
    "automobile",
    "luxury_crop",
    "fuel",
)


GRADED = ("fishing_port", "ranch", "farm", "lumber_camp")
WATCHED = ("fish", "meat", "grain", "wood", "machinery")  # 値段の線
KIT = ("steel", "machinery", "wood", "building_materials")  # 直す資材（並べるだけ）
SWITCHES = {"off": [False], "fix": [True]}


def load(base, name):
    path = os.path.join(base, name)
    if not os.path.exists(path):
        path = os.path.join(base, name.split(".")[0], name)  # 走りごとの所に分かれた形
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def total(table, *parts, take=lambda v: v):
    """「a|b|c」の表の、部分が parts と合う数の和（None はどれでも、組は入っていればよい）。"""
    out = 0
    for key, value in table.items():
        cells = key.split("|")
        if len(cells) >= len(parts) and all(
            p is None or c == p or (isinstance(p, tuple) and c in p)
            for p, c in zip(parts, cells, strict=False)
        ):
            out += take(value)
    return out


def view(base, name):
    gate, probe, gone = (load(base, f"{name}.{x}") for x in ("json", "w444.json", "gone.json"))
    if gate is None or probe is None or gone is None:
        return None
    return {
        "turns": probe["turns"],
        "collapse": gate["collapse"]["counts"],
        "found": [f for f in gate["collapse"]["found"] if f["kind"] == "stockout"],
        "gdp": probe["real_gdp"],
        "people": probe["population"],
        "cpi": probe["cpi_mean"],
        "starved": probe["starved"],
        "events": probe["events"],
        "jobless": probe["jobless"],
        "power": probe["power"],
        "trade": probe["trade"],
        "cells": probe["jobless"],
        "real": probe["real_gdp_by"],
        "gone": gone,
    }


def both(rows, f):
    return sum(f(r[2]) for r in rows), sum(f(r[3]) for r in rows)


def ratio(pair):
    return pair[1] / pair[0] if pair[0] else float(pair[1] > 0) or 1.0


def line(mark, text, ok):
    print(f"{mark} {'内' if ok else '外'}  {text}")
    return ok


def events(kind, group=None):
    return lambda v: total(v["events"], kind, None, group)


def sold_out(rows, shared=True):
    """1 年続く売り切れ（崩れの記録）の、財 → [切, 入]。shared なら、両方の腕で島が作った事のある財だけ。"""
    out = collections.defaultdict(lambda: [0, 0])
    for r in rows:
        made = [v["gone"]["made"] for v in r[2:4]]
        for arm, v in enumerate(r[2:4]):
            for f in v["found"]:
                i = str(f["island"])
                for good in f["what"]:
                    if not shared or all(good in m.get(i, ()) for m in made):
                        out[good][arm] += 1
    return out


def failed(rows, arm, missing):
    """入った施設（店のほか。終わりの 36 ターンの内に建て始めた物は除く）の数と、36 ターンのうちにだめになった数。"""
    n = bad = 0
    for r in rows:
        v = r[2 + arm]
        for t, _, _, _, _, absent, shop, fate, _, _ in v["gone"]["entries"]:
            if shop or (absent == 1) != missing or t > v["turns"] - 36:
                continue
            n += 1
            bad += fate is not None
    return n, bad


def closing(v, why, kinds=GRADED, last=False, since=0):
    """閉じると決めた施設の数（last なら、そのうち島で最後の 1 つだった数。since はそのターンから。
    数えは 50 ターンごとなので、101 なら 101 ターン目から）。"""
    out = 0
    for key, q in v["gone"]["closing"].items():
        kind, reason, _, start = key.split("|")
        if kind in kinds and why in (None, reason) and int(start) >= since:
            out += q[int(last)]
    return out


def real_price(v, good):
    """体制・期間を通した、実質の値段の平均。"""
    n = total(v["gone"]["goods"], good, take=lambda q: q[0])
    return total(v["gone"]["goods"], good, take=lambda q: q[1]) / n if n else None


def harm(rows, marks):
    """悪くしない線（先に決めた物）。"""
    ok = []
    shared, rest = sold_out(rows), sold_out([r for r in rows if r[0] != "none"])
    x, y = (sum(shared[g][k] for g in HOME) for k in (0, 1))
    z, w = (sum(rest[g][k] for g in HOME) for k in (0, 1))
    worse = {g: tuple(shared[g]) for g in HOME if shared[g][1] > 1.5 * shared[g][0] and shared[g][1] - shared[g][0] >= 10}  # fmt: skip
    ok.append(line(marks[0], f"家計の買う財の 1 年以上の売り切れ {x} → {y}（{ratio((x, y)):.3f} 倍、線 1.10 倍まで）・海外の商人のいない場面を除くと {z} → {w}（{ratio((z, w)):.3f} 倍、線 1.15 倍まで）・大きく増えた財 {worse or 'なし'}（線 なし）", y <= 1.1 * x and w <= 1.15 * z and not worse))  # fmt: skip
    a, b = both(rows, lambda v: sum(v["collapse"].values()))
    ok.append(line(marks[1], f"崩れ {a} → {b}（{b - a:+d}、線 +60 まで）", b <= a + 60))
    g = ratio(both(rows, lambda v: v["gdp"]))
    p = ratio(both(rows, lambda v: v["people"]))
    ok.append(line(marks[2], f"実質 GDP {g:.4f}・人口 {p:.4f}（線 0.98 以上）", min(g, p) >= 0.98))
    mid = statistics.median(r[3]["cpi"] / r[2]["cpi"] for r in rows)
    ok.append(line(marks[3], f"物価の比の中央値 {mid:.4f}（線 1.05 まで）", mid <= 1.05))
    a, b = both(rows, lambda v: v["starved"])
    ok.append(
        line(
            marks[4], f"飢えで亡くなった人 {a} → {b}（線 1.1 倍まで。切が 0 なら 0）", b <= 1.1 * a
        )
    )
    a, b = both(rows, lambda v: events("facility_bankrupt")(v) + events("facility_closed")(v))
    ok.append(line(marks[5], f"倒産と閉鎖 {a} → {b}（{ratio((a, b)):.3f} 倍、線 1.1 倍まで）", b <= 1.1 * a))  # fmt: skip
    a, b = both(rows, lambda v: total(v["jobless"], None, take=lambda q: q[1]))
    ok.append(line(marks[6], f"失業率 20% 超の島×ターン {a} → {b}（{ratio((a, b)):.3f} 倍、線 1.25 倍まで）", b <= 1.25 * a))  # fmt: skip
    prices = {}
    for good in WATCHED:
        pairs = [(real_price(r[2], good), real_price(r[3], good)) for r in rows]
        prices[good] = statistics.median(b / a for a, b in pairs if a and b)
    text = "・".join(f"{g} {v:.3f}" for g, v in prices.items())
    ok.append(line(marks[7], f"実質の値段の比（組の中央値）{text}（線 どれも 1.05 まで）", max(prices.values()) <= 1.05))  # fmt: skip
    return ok


def share(rows, name, group):
    """輸出入の額の、年の GDP に対する割合の平均（% ）。name は "export." か "import.財"。"""
    out = []
    for arm in (2, 3):
        got = sum(q for r in rows for k, q in r[arm]["trade"].items() if k.startswith(name) and k.split("|")[1] == group)  # fmt: skip
        n = sum(total(r[arm]["cells"], group, take=lambda q: q[0]) for r in rows)
        out.append(1200 * got / max(1, n))
    return tuple(out)


def ways(rows):
    """自動車や食品の売り切れが増える、思い当たる 2 つの道（ネオン #10456）を見る。合否に使わない。"""
    print("  増える道の見分け:")
    for group in ("planned", "other"):
        a, b = share(rows, "export.", group)
        cars, foods = (share(rows, f"import.{g}|", group) for g in ("automobile", "food"))
        x, y = both(rows, lambda v, group=group: total(v["real"], group))
        print(f"    {group}: 輸出 {a:.2f} → {b:.2f}%・自動車の輸入 {cars[0]:.3f} → {cars[1]:.3f}%・食品の輸入 {foods[0]:.3f} → {foods[1]:.3f}%（月の GDP に対する割合の平均）・実質 GDP {ratio((x, y)):.4f}")  # fmt: skip
    for good in ("automobile", "food"):
        for group, names in (("計画経済", ("planned",)), ("ほか", ("market", "mixed"))):
            a, b = both(rows, lambda v, good=good, names=names: total(v["gone"]["goods"], good, names, take=lambda q: q[7]))  # fmt: skip
            c, d = both(rows, lambda v, good=good, names=names: total(v["gone"]["goods"], good, names, take=lambda q: q[6]))  # fmt: skip
            print(f"    {good}（{group}）: 家計が買いたい島×ターン {a} → {b}・そのうち売りが無い {c} → {d}")  # fmt: skip


def show(rows, names):
    """合否に使わない表。"""
    print(f"\n並べるだけ（{names[0]} → {names[1]}）")
    every, shared = sold_out(rows, False), sold_out(rows)
    print("  1 年以上の売り切れ（両方の腕で作った財だけ / 全部）:")
    for good in sorted(every, key=lambda g: -max(every[g])):
        if max(every[good]) >= 5:
            print(f"    {good}: {shared[good][0]} → {shared[good][1]} / {every[good][0]} → {every[good][1]}")  # fmt: skip
    print("  家計が買いたいのに売りの無い島×ターン・家計の買えた量（入 ÷ 切）:")
    for good in HOME:
        none, bought = (both(rows, lambda v, k=k: total(v["gone"]["goods"], good, take=lambda q: q[k])) for k in (6, 5))  # fmt: skip
        if bought[0]:
            print(f"    {good}: {none[0]} → {none[1]}・{ratio(bought):.4f}")
    print(
        "  民営の施設（施設×ターン・設備の残り・稼働・機械化した割合・機械の残り・1 か所の働き手）:"
    )
    for kind in (*GRADED, "ほか"):
        cells = []
        for arm in (2, 3):
            q = [sum(total(r[arm]["gone"]["kinds"], kind, take=lambda x, i=i: x[i]) for r in rows) for i in range(6)]  # fmt: skip
            n = max(1, q[0])
            cells.append(f"{q[0]}・{q[1] / n:.3f}・{q[2] / n:.3f}・{q[3] / n:.3f}・{q[4] / max(1, q[3]):.3f}・{q[5] / n:.0f}")  # fmt: skip
        print(f"    {kind}: {cells[0]} → {cells[1]}")
    print("  閉じると決めた施設（うち島で最後の 1 つ）:")
    for kind in (*GRADED, "ほか"):
        for why in ("worn", "loss", "idle"):
            (a, b), (c, d) = (both(rows, lambda v, x=x: closing(v, why, (kind,), x)) for x in (False, True))  # fmt: skip
            if a or b:
                print(f"    {kind} {why}: {a}（{c}） → {b}（{d}）")
    a, b = both(rows, lambda v: closing(v, None, ("fishing_port",), last=True, since=101))
    print(f"  島で最後の 1 つだった民営の漁港の閉鎖のうち、101 ターン目から: {a} → {b}")
    print("  段階工事をした民営の施設に機械を入れて直した施設×月（燃料の手元が 0 の月・6 か月以上 0 の月）と機械の量（燃料 0 の月の分）:")  # fmt: skip
    cells = []
    for arm in (2, 3):
        q = [sum(total(r[arm]["gone"]["fixed"], None, take=lambda x, i=i: x[i]) for r in rows) for i in range(5)]  # fmt: skip
        cells.append(f"{q[0]}（{q[1]}・{q[2]}）・{q[3]}（{q[4] / max(1, q[3]):.1%}）")
    print(f"    {cells[0]} → {cells[1]}")
    print("  直す資材の実質の値段（組の中央値の比）と約定の量（入 ÷ 切）:")
    for good in KIT:
        pairs = [(real_price(r[2], good), real_price(r[3], good)) for r in rows]
        price = statistics.median(b / a for a, b in pairs if a and b)
        sold = ratio(both(rows, lambda v: total(v["gone"]["goods"], good, take=lambda q: q[4])))
        print(f"    {good}: {price:.3f}・{sold:.3f}")
    print("  漁港の数ごとの島×ターン（計画経済でない国）:")
    for n in ("0", "1", "2"):
        a, b = both(rows, lambda v, n=n: total(v["gone"]["ports"], n, ("market", "mixed")))
        print(f"    {n}{' 以上' if n == '2' else ''}: {a} → {b}")
    for grp in ("planned", "other"):
        x, y = both(rows, events("facility_bankrupt", grp))
        z, w = both(rows, events("facility_closed", grp))
        c, d = both(rows, lambda v, grp=grp: total(v["power"], grp, take=lambda q: q["short"]))
        print(f"  {grp}: 倒産 {x} → {y}・閉鎖 {z} → {w}・停電 {c} → {d}")
    ways(rows)
    for r in rows:
        f = [sum("fish" in x["what"] for x in v["found"]) for v in r[2:4]]
        print(f"    {r[0]} 種 {r[1]}: 魚 {f[0]} → {f[1]}・崩れ {sum(r[2]['collapse'].values())} → {sum(r[3]['collapse'].values())}・実質 GDP {r[3]['gdp'] / r[2]['gdp']:.4f}・物価 {r[3]['cpi'] / r[2]['cpi']:.4f}")  # fmt: skip


def main(base):
    found = {}
    for scene, seeds in FULL.items():
        for seed in seeds:
            arms = {a: view(base, f"w476b-{a}-full-{scene}-s{seed}") for a in SWITCHES}
            turns = 500 if scene in LONG else 300
            if any(v is None or v["turns"] != turns for v in arms.values()):
                print(
                    "そろっていない:", scene, seed, {a: v and v["turns"] for a, v in arms.items()}
                )
                continue
            for a, v in arms.items():
                if v["gone"]["switch"] != SWITCHES[a] or not v["gone"]["same"]:
                    raise SystemExit(f"切り替えの向きが違う: {scene} {seed} {a}")
            found[scene, seed] = arms
    want = sum(len(s) for s in FULL.values())
    ready = len(found) == want
    print(f"そろった組 {len(found)} / {want}")
    if not found:
        return 1
    rows = [(*k, v["off"], v["fix"]) for k, v in found.items()]
    a, b = both(rows, lambda v: closing(v, "worn", since=101))
    c, d = both(rows, lambda v: closing(v, None, ("fishing_port",), last=True))
    thin = a < 30 or c < 20
    ok = [
        line(
            "①",
            f"101 ターン目からの、傷みきって閉じた民営の漁港・牧場・農場・林業場 {a} → {b}（{ratio((a, b)):.3f} 倍、線 0.5 倍まで。切で 30 に届かなければ保留）",
            b <= 0.5 * a,
        ),
        line(
            "②",
            f"島で最後の 1 つだった民営の漁港の閉鎖（わけは問わない）{c} → {d}（{ratio((c, d)):.3f} 倍、線 0.7 倍まで。切で 20 に届かなければ保留）",
            d <= 0.7 * c,
        ),
        *harm(rows, "③④⑤⑥⑦⑧⑨⑩"),
    ]
    word = "保留（そろっていない）" if not ready else "保留（場面が足りない）" if thin else "合格" if all(ok) else "不合格"  # fmt: skip
    print("判定（FM-108）:", word)
    show(rows, ("切", "FM-108"))
    return 0 if word == "合格" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
