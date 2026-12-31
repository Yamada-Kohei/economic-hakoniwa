"""w425-judge-0101 の集計: 標準の計画が原料の量を見て工場を建てる・替える形の、2 回目の判定（GT-59 の 2 回目の形と FX-122 を 1 組で）。

python -I tally.py <結果の所>

「切 → 両方」の差を、w419-plan-1231 と同じ線 ①〜⑩ と、作る量が減る燃料と化学品の足りない割合の線 ⑪・⑫ に当てる。
全部内なら合格（線は回す前に決めた。動かさない）。
"""

import collections
import json
import os
import statistics
import sys

FULL = {
    "plan": range(246, 251),
    "open": range(246, 249),
    "independent": range(246, 248),
    "none": range(246, 247),
    "small": range(246, 250),
    "war": range(246, 247),
}
LONG = ("plan", "open", "small")  # 500 ターンの場面。ほかは 300 ターン
ARMS = ("off", "both")
PREFIX = "w425j"
MADE_LESS = {"fuel": "燃料", "chemicals": "化学品"}  # 下調べで産出が 0.86・0.87 倍に減った財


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
    gate, probe, plan = (load(base, f"{name}.{x}") for x in ("json", "w444.json", "plan.json"))
    if gate is None or probe is None or plan is None:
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
        "depth": probe["goods_depth"],
        "plan": plan,
    }


def both(rows, f):
    return sum(f(r[2]) for r in rows), sum(f(r[3]) for r in rows)


def ratio(pair):
    return pair[1] / pair[0] if pair[0] else float(pair[1] > 0) or 1.0


def line(mark, text, ok):
    print(f"{mark} {'見ない' if ok is None else '内' if ok else '外'}  {text}")
    return ok


def events(kind, group=None):
    return lambda v: total(v["events"], kind, None, group)


def sold_out(rows):
    """1 年続く売り切れ（崩れの記録）の、財 → [前, 後]。両方の腕で島が作った事のある財だけ。"""
    out = collections.defaultdict(lambda: [0, 0])
    for r in rows:
        made = [v["plan"]["made"] for v in r[2:4]]
        for arm, v in enumerate(r[2:4]):
            for f in v["found"]:
                for good in f["what"]:
                    if all(good in m.get(str(f["island"]), ()) for m in made):
                        out[good][arm] += 1
    return out


def short(v, cat):
    want, got = (total(v["plan"]["unmet"], cat, take=lambda q, k=k: q[k]) for k in (0, 1))
    return 1 - got / want if want else 0.0


def late(v, who, key):
    """停電の表の、121 ターン目からの分の和（cells は国×ターン、short は停電）。"""
    early = total(v["power"], who, ("t1_60", "t61_120"), take=lambda q: q[key])
    return total(v["power"], who, take=lambda q: q[key]) - early


def lack_mean(rows, good, who):
    """財 good（None なら全部）の、市場で足りない割合の、国×ターンの平均（121 ターン目から）。"""
    cells = both(rows, lambda v: late(v, who, "cells"))
    found = both(rows, lambda v: total(v["depth"], good, who))
    return tuple(x / max(1, n) for x, n in zip(found, cells, strict=True))


def peak(v):
    return max((int(k) for k, n in v["plan"]["rush"].items() if n), default=0)


def judge(title, rows, waits_line, rush):
    print(f"\n===== {title} =====")
    ok = []
    a, b = both(rows, lambda v: sum(v["plan"]["waits"].values()))
    ok.append(line("①", f"国営の工場の原料待ち（電力のほか）の施設×ターン {a} → {b}（{ratio((a, b)):.3f} 倍、線 {waits_line} 倍まで）", b <= waits_line * a))  # fmt: skip
    if rush:
        a, b = (statistics.mean(peak(r[k]) for r in rows) for k in (2, 3))
        ok.append(line("②", f"原油の余りを見て同じ月に製油所を建て始めた国の数の最大、1 世界の平均 {a:.2f} → {b:.2f}（線 0.5 倍まで。前の腕が 1 に届かなければ見ない）", None if a < 1 else b <= 0.5 * a))  # fmt: skip
    a, b = (100 * statistics.mean(short(r[k], "inputs") for r in rows) for k in (2, 3))
    ok.append(line("③", f"工場が原料を買えなかった割合 {a:.2f}% → {b:.2f}%（{b - a:+.2f} ポイント、線 +0.3 まで）", b - a <= 0.3))  # fmt: skip
    a, b = both(rows, lambda v: sum(v["collapse"].values()))
    ok.append(line("④", f"崩れ {a} → {b}（{b - a:+d}、線 +30 まで）", b <= a + 30))
    g = ratio(both(rows, lambda v: v["gdp"]))
    p = ratio(both(rows, lambda v: v["people"]))
    ok.append(line("⑤", f"実質 GDP {g:.4f}・人口 {p:.4f}（線 0.98 以上。0.99 に届かなければ、わけを見てから入に）", min(g, p) >= 0.98))  # fmt: skip
    mid = statistics.median(r[3]["cpi"] / r[2]["cpi"] for r in rows)
    ok.append(line("⑥", f"物価の比の中央値 {mid:.4f}（線 1.05 まで）", mid <= 1.05))
    a, b = both(rows, lambda v: v["starved"])
    ok.append(
        line("⑦", f"飢えで亡くなった人 {a} → {b}（線 1.1 倍まで。前が 0 なら 0）", b <= 1.1 * a)
    )
    a, b = both(rows, lambda v: events("facility_bankrupt")(v) + events("facility_closed")(v))
    ok.append(line("⑧", f"倒産と閉鎖 {a} → {b}（{ratio((a, b)):.3f} 倍、線 1.1 倍まで）", b <= 1.1 * a))  # fmt: skip
    a, b = both(rows, lambda v: total(v["power"], "other", take=lambda x: x["short"]))
    ok.append(line("⑨", f"計画経済でない島の停電 {a} → {b}（{ratio((a, b)):.3f} 倍、線 1.05 倍まで）", b <= 1.05 * a))  # fmt: skip
    gone = sold_out(rows)
    worse = {g: tuple(v) for g, v in gone.items() if v[1] > 1.5 * v[0] and v[1] - v[0] >= 10}
    ok.append(line("⑩", f"1 年続く売り切れが大きく増えた財 {worse or 'なし'}（線 なし。1.5 倍を超え、かつ 10 件以上多い）", not worse))  # fmt: skip
    lack = {g: both(rows, lambda v, g=g: total(v["depth"], g)) for g in MADE_LESS}
    text = "・".join(
        f"{MADE_LESS[g]} {a:.0f} → {b:.0f}（{ratio((a, b)):.3f} 倍）" for g, (a, b) in lack.items()
    )
    ok.append(line("⑪", f"市場で足りない割合の和（121 ターン目から、国×ターン） {text}（線 どちらも 1.10 倍まで）", all(b <= 1.1 * a for a, b in lack.values())))  # fmt: skip
    a, b = (100 * x for x in lack_mean(rows, "fuel", "planned"))
    ok.append(line("⑫", f"計画経済の国の燃料の、足りない割合の国×ターンの平均 {a:.2f}% → {b:.2f}%（{b - a:+.2f} ポイント、線 +2.5 まで）", b - a <= 2.5))  # fmt: skip
    print("判定:", "合格" if all(x is not False for x in ok) else "不合格")
    print("並べるだけ")
    x, y = both(rows, lambda v: total(v["plan"]["state"], None))
    print(f"  国営の工場×ターン {x} → {y}")
    waits = collections.defaultdict(lambda: [0, 0])
    for r in rows:
        for k in (0, 1):
            for key, n in r[2 + k]["plan"]["waits"].items():
                waits[key.split("|")[0]][k] += n
    top = sorted(waits.items(), key=lambda kv: -max(kv[1]))[:10]
    print("  原料待ちの多い財:", ", ".join(f"{g} {a} → {b}" for g, (a, b) in top))
    print("  1 年続く売り切れ:", ", ".join(f"{g} {a} → {b}" for g, (a, b) in sorted(gone.items(), key=lambda kv: -max(kv[1]))[:12]))  # fmt: skip
    s = both(rows, lambda v: total(v["plan"]["crude"], None, take=lambda q: q[0] - q[1]))
    o = both(rows, lambda v: total(v["plan"]["crude"], None, take=lambda q: q[0]))
    print(f"  原油の売れ残り ÷ 売りに出た量 {s[0] / max(1, o[0]):.4f} → {s[1] / max(1, o[1]):.4f}")
    for who in ("国営", "民営"):
        n = both(rows, lambda v, who=who: total(v["plan"]["refinery"], who, take=lambda q: q[0]))
        m = both(rows, lambda v, who=who: total(v["plan"]["refinery"], who, take=lambda q: q[1]))
        print(f"  {who}の製油所×ターン {n[0]} → {n[1]}・動いた分 {m[0]:.0f} → {m[1]:.0f}")
    for good in ("fuel", "chemicals", "crude_oil"):
        print(f"  {good} の産出 {ratio(both(rows, lambda v, g=good: total(v['plan']['output'], g))):.4f} 倍")  # fmt: skip
    starts = collections.defaultdict(lambda: [0, 0])
    for r in rows:
        for k in (0, 1):
            for key, n in r[2 + k]["plan"]["starts"].items():
                starts[key.split("|")[0]][k] += n
    print("  国営の工場の着工:", ", ".join(f"{g} {a} → {b}" for g, (a, b) in sorted(starts.items(), key=lambda kv: -max(kv[1]))[:12]))  # fmt: skip
    for cat in ("build", "repair", "public", "household"):
        a, b = (100 * statistics.mean(short(r[k], cat) for r in rows) for k in (2, 3))
        print(f"  買えなかった割合 {cat}: {a:.2f}% → {b:.2f}%")
    for who, word in (("planned", "計画経済の国"), ("other", "ほかの国")):
        part = []
        for g, name in (*MADE_LESS.items(), (None, "全部の財の和")):
            a, b = lack_mean(rows, g, who)
            part.append(f"{name} {100 * a:.2f}% → {100 * b:.2f}%（{ratio((a, b)):.3f} 倍）")
        print(f"  足りない割合の、国×ターンの平均（{word}）: " + "、".join(part))
        x, y = both(rows, lambda v, who=who: late(v, who, "short"))
        print(f"  停電（121 ターン目から、{word}）: {x} → {y}")
    x, y = both(rows, lambda v: total(v["jobless"], None, take=lambda q: q[1]))
    print(f"  失業率 20% 超の島×ターン: {x} → {y}")
    for r in rows:
        print(f"    {r[0]} 種 {r[1]}: 原料待ち {sum(r[2]['plan']['waits'].values())} → {sum(r[3]['plan']['waits'].values())}・崩れ {sum(r[2]['collapse'].values())} → {sum(r[3]['collapse'].values())}・実質 GDP {r[3]['gdp'] / r[2]['gdp']:.4f}")  # fmt: skip
    return all(x is not False for x in ok)


def main(base):
    rows = []
    want = sum(len(s) for s in FULL.values())
    for scene, seeds in FULL.items():
        for seed in seeds:
            off, on = (view(base, f"{PREFIX}-{a}-full-{scene}-s{seed}") for a in ARMS)
            turns = 500 if scene in LONG else 300
            got = [v and v["turns"] for v in (off, on)]
            if any(t != turns for t in got):
                print("そろっていない:", scene, seed, got)
                continue
            flags = [tuple(v["plan"]["switches"].values()) for v in (off, on)]
            if flags != [(False, False), (True, True)]:
                raise SystemExit(f"切り替えの向きが違う: {scene} {seed} {flags}")
            rows.append((scene, seed, off, on))
    print(f"そろった組 {len(rows)} / {want}")
    if not rows:
        return 1
    judge("GT-59 の 2 回目の形 ＋ FX-122（切 → 両方）", rows, 0.9, True)
    return 0 if len(rows) == want else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
