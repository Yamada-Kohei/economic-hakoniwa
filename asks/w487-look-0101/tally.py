"""w487-judge の集計: 商社が仕入れ直しの値から売る形（FX-139）と、持ち主が閉鎖を取りやめる形（FM-109）を、
2 つとも切（off）と 2 つとも入（set）で比べる。

python -I tally.py <結果の所>
"""

import collections
import json
import os
import statistics
import sys

FULL = {
    "plan": range(321, 326),
    "open": range(321, 324),
    "small": range(361, 365),
    "independent": range(321, 323),
    "none": range(321, 322),
    "war": range(321, 322),
}
LONG = ("plan", "open", "small")  # 500 ターンの場面。ほかは 300 ターン
SWITCHES = {"off": [False, False], "set": [True, True]}
HOME = ("fish", "meat", "food", "grain", "clothing", "consumer_goods", "automobile", "luxury_crop", "fuel")  # fmt: skip
EARLY = ("t1_60", "t61_120")


def load(base, name):
    path = os.path.join(base, name)
    if not os.path.exists(path):
        path = os.path.join(base, name.split(".")[0], name)  # 走りごとの所に分かれた形
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def view(base, name):
    gate, probe, more = (load(base, f"{name}.{x}") for x in ("json", "w444.json", "set.json"))
    return None if None in (gate, probe, more) else {"gate": gate, "w": probe, "s": more}


def total(table, *want, take=lambda v: v, late=True):
    """「a|b|期間」の表の、want の言葉を全部含む行の和。late なら 121 ターン目から。"""
    out = 0
    for key, value in table.items():
        cells = key.split("|")
        if all(x in cells for x in want) and not (late and cells[-1] in EARLY):
            out += take(value)
    return out


def both(rows, f):
    return sum(f(r[2]) for r in rows), sum(f(r[3]) for r in rows)


def ratio(pair):
    return pair[1] / pair[0] if pair[0] else float(pair[1] > 0) or 1.0


def line(mark, text, ok):
    print(f"{mark} {'内' if ok else '外'}  {text}")
    return ok


def sold_out(rows, shared=True):
    """1 年続く売り切れ（崩れの記録）の、財 → [切, 入]。shared なら、両方の腕でその島が作った事のある財だけ。"""
    out = collections.defaultdict(lambda: [0, 0])
    for r in rows:
        made = [v["s"]["made"] for v in r[2:4]]
        for arm, v in enumerate(r[2:4]):
            for f in v["gate"]["collapse"]["found"]:
                if f["kind"] != "stockout":
                    continue
                for good in f["what"]:
                    if not shared or all(good in m.get(str(f["island"]), ()) for m in made):
                        out[good][arm] += 1
    return out


def judge(rows):
    ok = []
    a, b = both(rows, lambda v: total(v["w"]["goods_depth"], "other", late=False))
    c, d = both(rows, lambda v: total(v["s"]["fuel"], "other", take=lambda q: q[1]))
    ok.append(line("①", f"計画経済でない国の、足りない割合の和 {a:,.0f} → {b:,.0f}（{ratio((a, b)):.3f} 倍、線 0.95 倍まで）・燃料が無くて半分も動けない火力の月 {c} → {d}（{ratio((c, d)):.3f} 倍、線 0.85 倍まで）", b <= 0.95 * a and d <= 0.85 * c))  # fmt: skip
    a, b = both(rows, lambda v: total(v["s"]["dark"], "other", take=lambda q: q[1]))
    c, d = both(rows, lambda v: total(v["w"]["power"], "other", take=lambda q: q["short"]))
    ok.append(line("②", f"計画経済でない国の、電気の足りない割合の和 {a:,.1f} → {b:,.1f}（{ratio((a, b)):.3f} 倍）・停電の島×ターン {c} → {d}（{ratio((c, d)):.3f} 倍）（線 どちらも 1.05 倍まで）", b <= 1.05 * a and d <= 1.05 * c))  # fmt: skip
    n, m = both(rows, lambda v: total(v["w"]["jobless"], "other", take=lambda q: q[0]))
    a, b = both(rows, lambda v: total(v["w"]["jobless"], "other", take=lambda q: q[2]))
    c, d = both(rows, lambda v: total(v["w"]["jobless"], "other", take=lambda q: q[1]))
    rise = 100 * (b / m - a / n)
    ok.append(line("③", f"計画経済でない国の、失業率の平均 {100 * a / n:.2f} → {100 * b / m:.2f}%（{rise:+.2f} ポイント、線 +0.2 まで）・20% 超の島×ターン {c} → {d}（{ratio((c, d)):.3f} 倍、線 1.15 倍まで）", rise <= 0.2 and d <= 1.15 * c))  # fmt: skip
    a, b = both(rows, lambda v: sum(total(v["w"]["events"], e) for e in ("facility_bankrupt", "facility_closed")))  # fmt: skip
    ok.append(line("④", f"倒産と閉鎖 {a} → {b}（{ratio((a, b)):.3f} 倍、線 1.10 倍まで）", b <= 1.1 * a))  # fmt: skip
    g = ratio(both(rows, lambda v: v["w"]["real_gdp"]))
    p = ratio(both(rows, lambda v: v["w"]["population"]))
    mid = statistics.median(r[3]["w"]["cpi_mean"] / r[2]["w"]["cpi_mean"] for r in rows)
    ok.append(line("⑤", f"実質 GDP {g:.4f}・人口 {p:.4f}（線 0.98 以上）・物価の比の中央値 {mid:.4f}（線 1.05 まで）", min(g, p) >= 0.98 and mid <= 1.05))  # fmt: skip
    a, b = both(rows, lambda v: sum(v["gate"]["collapse"]["counts"].values()))
    ok.append(line("⑥", f"崩れ {a} → {b}（{b - a:+d}、線 +30 まで）", b <= a + 30))
    a, b = both(rows, lambda v: v["w"]["starved"])
    ok.append(line("⑦", f"飢えで亡くなった人 {a} → {b}（線 1.1 倍まで。切が 0 なら 0）", b <= 1.1 * a))  # fmt: skip
    shared = sold_out(rows)
    a, b = (sum(shared[x][k] for x in HOME) for k in (0, 1))
    ok.append(line("⑧", f"家計の買う財の 1 年続く売り切れ（両方の腕で作った財だけ）{a} → {b}（{ratio((a, b)):.3f} 倍、線 1.10 倍まで）", b <= 1.1 * a))  # fmt: skip
    a, b = both(rows, lambda v: total(v["w"]["goods_depth"], "planned", late=False))
    c, d = both(rows, lambda v: total(v["w"]["depth"], "planned"))
    g = ratio(both(rows, lambda v: total(v["w"]["real_gdp_by"], "planned")))
    ok.append(line("⑨", f"計画経済の国の、足りない割合の和 {a:,.0f} → {b:,.0f}（{ratio((a, b)):.3f} 倍、線 1.05 倍まで）・食べ物 {c:,.0f} → {d:,.0f}（{ratio((c, d)):.3f} 倍、線 1.10 倍まで）・実質 GDP {g:.4f}（線 0.98 以上）", b <= 1.05 * a and d <= 1.1 * c and g >= 0.98))  # fmt: skip
    return ok


def again(v):
    """取りやめた件数と、そのうち 24 か月の内にまた採算で閉鎖に入った件数。"""
    shut = collections.defaultdict(list)
    for t, i, f, *_ in v["s"]["closing"]:
        shut[i, f].append(t)
    kept = [(t, i, f) for t, i, f, *_ in v["s"]["kept"]]
    return len(kept), sum(any(t < x <= t + 24 for x in shut[i, f]) for t, i, f in kept)


def show(rows):
    """合否に使わない表。"""
    print("\n並べるだけ（切 → 入）")
    for group in ("other", "planned"):
        goods = sorted({k.split("|")[0] for r in rows for v in r[2:4] for k in v["w"]["goods_depth"] if k.endswith("|" + group)})  # fmt: skip
        cells = []
        for good in goods:
            a, b = both(rows, lambda v, good=good: v["w"]["goods_depth"].get(f"{good}|{group}", 0))
            cells.append((a, f"{good} {a:,.0f} → {b:,.0f}（{ratio((a, b)):.2f}）"))
        print(f"  足りない割合の和 {group}: " + "・".join(t for _, t in sorted(cells, reverse=True)))
        a, b = both(rows, lambda v: total(v["w"]["power"], group, take=lambda q: q["short"]))
        c, d = both(rows, lambda v: total(v["s"]["dark"], group, take=lambda q: q[3]))
        print(f"  停電 {group}: {a} → {b}・2 割より多く足りない月 {c} → {d}")
        g = ratio(both(rows, lambda v: total(v["w"]["real_gdp_by"], group)))
        print(f"  実質 GDP {group}（121 ターン目から）: {g:.4f}")
    for good in ("coal", "crude_oil", "fuel"):
        cells = []
        for r in rows:
            n = [total(v["s"]["prices"], good, "other", take=lambda q: q[0]) for v in r[2:4]]
            q = [total(v["s"]["prices"], good, "other", take=lambda q: q[1]) for v in r[2:4]]
            if all(n) and all(q):
                cells.append((q[1] / n[1]) / (q[0] / n[0]))
        if cells:
            print(f"  実質の値段 {good}（計画経済でない国、組の中央値）: {statistics.median(cells):.3f} 倍")
    for good in ("coal", "crude_oil"):
        a, b = both(rows, lambda v: total(v["s"]["export"], good, take=lambda q: q[0]))
        c, d = both(rows, lambda v: total(v["s"]["export"], good, take=lambda q: q[1]))
        e, f = both(rows, lambda v: total(v["s"]["export"], good, take=lambda q: q[2]))
        print(f"  圏へ売る {good}: 商社×月 {a} → {b}・圏の買いが足りない月 {c} → {d}・売った量 {ratio((e, f)):.3f} 倍")  # fmt: skip
    for group in ("other", "planned"):
        cells = []
        for good in ("coal", "crude_oil", "fuel", "chemicals"):
            pair = both(rows, lambda v, good=good: total(v["s"]["import"], good, group, take=lambda q: q[1]))  # fmt: skip
            cells.append(f"{good} {ratio(pair):.3f}")
        n, m = both(rows, lambda v: total(v["s"]["trader"], group, take=lambda q: q[0]))
        a, b = both(rows, lambda v: total(v["s"]["trader"], group, take=lambda q: q[1]))
        print(f"  {group}: 輸入の量（入 ÷ 切）{'・'.join(cells)}・商社の在庫（島の年の GDP に対する割合の平均）{100 * a / max(1, n):.2f} → {100 * b / max(1, m):.2f}%")  # fmt: skip
        a, b = both(rows, lambda v: total(v["s"]["trader"], group, take=lambda q: q[3]))
        c, d = both(rows, lambda v: total(v["s"]["trader"], group, take=lambda q: q[4]))
        print(f"  {group}: 商社の月の稼ぎ（島の年の GDP に対する割合の平均）{100 * a / max(1, n):.3f} → {100 * b / max(1, m):.3f}%・赤字の商社×月 {c / max(1, n):.1%} → {d / max(1, m):.1%}")  # fmt: skip
    shut = [collections.Counter(x[4] for r in rows for x in r[k]["s"]["closing"]) for k in (2, 3)]
    print("  採算で閉鎖に入った施設（わけ）:", dict(shut[0]), "→", dict(shut[1]))
    n, m = (sum(x) for x in zip(*(again(r[3]) for r in rows), strict=True))
    kinds = collections.Counter(x[3] for r in rows for x in r[3]["s"]["kept"]).most_common(8)
    print(f"  取りやめ {n} 件・うち 24 か月の内にまた閉鎖に入った {m} 件（{m / max(1, n):.1%}）{kinds}")
    every = sold_out(rows, False)
    print("  1 年続く売り切れ（全部）:", {g: tuple(q) for g, q in sorted(every.items(), key=lambda x: -max(x[1])) if max(q) >= 5})  # fmt: skip
    for r in rows:
        x = [total(v["w"]["goods_depth"], "other", late=False) for v in r[2:4]]
        y = [total(v["w"]["power"], "other", take=lambda q: q["short"]) for v in r[2:4]]
        z = [total(v["w"]["jobless"], "other", take=lambda q: q[1]) for v in r[2:4]]
        w = [sum(v["gate"]["collapse"]["counts"].values()) for v in r[2:4]]
        print(f"    {r[0]} 種 {r[1]}: 足りない割合 {ratio(x):.3f}・停電 {y[0]} → {y[1]}・失業 20% 超 {z[0]} → {z[1]}・崩れ {w[0]} → {w[1]}・実質 GDP {r[3]['w']['real_gdp'] / r[2]['w']['real_gdp']:.4f}・物価 {r[3]['w']['cpi_mean'] / r[2]['w']['cpi_mean']:.4f}")  # fmt: skip


def main(base, prefix="w487k", scenes=FULL, turns_of=lambda s: 500 if s in LONG else 300):
    found = {}
    for scene, seeds in scenes.items():
        for seed in seeds:
            arms = {a: view(base, f"{prefix}-{a}-full-{scene}-s{seed}") for a in SWITCHES}
            if any(v is None or v["w"]["turns"] != turns_of(scene) for v in arms.values()):
                print("そろっていない:", scene, seed, {a: v and v["w"]["turns"] for a, v in arms.items()})  # fmt: skip
                continue
            for a, v in arms.items():
                if v["s"]["switch"] != SWITCHES[a]:
                    raise SystemExit(f"切り替えの向きが違う: {scene} {seed} {a}")
            found[scene, seed] = arms
    want = sum(len(s) for s in scenes.values())
    print(f"そろった組 {len(found)} / {want}")
    if not found:
        return 1
    rows = [(*k, v["off"], v["set"]) for k, v in found.items()]
    ok = judge(rows)
    word = "保留（そろっていない）" if len(found) < want else "合格" if all(ok) else "不合格"
    print("判定（FX-139 と FM-109 を 1 組で）:", word)
    show(rows)
    return 0 if word == "合格" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
