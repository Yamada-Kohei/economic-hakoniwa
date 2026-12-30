"""w470-search の集計: 売り手のいない財の値段の上げ探りを、安い買い注文で止めない形（MK-69）を、切と入で比べる。

python -I tally.py <結果の所>
"""

import collections
import json
import os
import statistics
import sys

FULL = {
    "plan": range(175, 180),
    "open": range(175, 178),
    "small": range(175, 179),
    "independent": range(175, 177),
    "none": range(175, 176),
    "war": range(175, 176),
}
LONG = ("plan", "open", "small")  # 500 ターンの場面。ほかは 300 ターン
HOME = (  # 家計の買う財（線 ②）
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


def main(base):
    rows = []
    for scene, seeds in FULL.items():
        for seed in seeds:
            off, on = (view(base, f"w470-{a}-full-{scene}-s{seed}") for a in ("off", "on"))
            turns = 500 if scene in LONG else 300
            if off is None or on is None or not off["turns"] == on["turns"] == turns:
                print("そろっていない:", scene, seed, off and off["turns"], on and on["turns"])
                continue
            if off["gone"]["switch"] is not False or on["gone"]["switch"] is not True:
                raise SystemExit(f"切り替えの向きが違う: {scene} {seed}")
            rows.append((scene, seed, off, on))
    want = sum(len(s) for s in FULL.values())
    ready = len(rows) == want
    print(f"そろった組 {len(rows)} / {want}")
    if not rows:
        return 1
    ok = []
    every, shared = sold_out(rows, False), sold_out(rows)
    a, b = every["fish"]
    thin = a < 20
    ok.append(line("①", f"魚が 1 年以上売り切れた島 {a} → {b}（{ratio((a, b)):.3f} 倍、線 0.6 倍まで。切で 20 に届かなければ保留）", b <= 0.6 * a))  # fmt: skip
    x, y = (sum(shared[g][k] for g in HOME) for k in (0, 1))
    worse = {g: tuple(shared[g]) for g in HOME if shared[g][1] > 1.5 * shared[g][0] and shared[g][1] - shared[g][0] >= 10}  # fmt: skip
    ok.append(line("②", f"家計の買う財の 1 年以上の売り切れ {x} → {y}（線 増えない）・大きく増えた財 {worse or 'なし'}（線 なし）", y <= x and not worse))  # fmt: skip
    a, b = both(rows, lambda v: sum(v["collapse"].values()))
    ok.append(line("③", f"崩れ {a} → {b}（{b - a:+d}、線 +30 まで）", b <= a + 30))
    g = ratio(both(rows, lambda v: v["gdp"]))
    p = ratio(both(rows, lambda v: v["people"]))
    ok.append(line("④", f"実質 GDP {g:.4f}・人口 {p:.4f}（線 0.98 以上）", min(g, p) >= 0.98))
    mid = statistics.median(r[3]["cpi"] / r[2]["cpi"] for r in rows)
    ok.append(line("⑤", f"物価の比の中央値 {mid:.4f}（線 1.05 まで）", mid <= 1.05))
    a, b = both(rows, lambda v: v["starved"])
    ok.append(line("⑥", f"飢えで亡くなった人 {a} → {b}（線 1.1 倍まで。切が 0 なら 0）", b <= 1.1 * a))
    a, b = both(rows, lambda v: events("facility_bankrupt")(v) + events("facility_closed")(v))
    ok.append(line("⑦", f"倒産と閉鎖 {a} → {b}（{ratio((a, b)):.3f} 倍、線 1.1 倍まで）", b <= 1.1 * a))  # fmt: skip
    n, bad = failed(rows, 1, True)
    m, worst = failed(rows, 1, False)
    r1, r2 = bad / max(1, n), worst / max(1, m)
    ok.append(line("⑧", f"売りの無かった財を作り始めた施設 {n} 軒のうち、36 ターンでだめになった割合 {r1:.3f}、ほかの参入 {m} 軒で {r2:.3f}（線 1.5 倍まで。30 軒に届かなければ見ない）", n < 30 or r1 <= 1.5 * r2))  # fmt: skip
    print("判定:", "保留（そろっていない）" if not ready else "保留（場面が足りない）" if thin else "合格" if all(ok) else "不合格")  # fmt: skip

    print("\n並べるだけ（切 → 入）")
    print("  1 年以上の売り切れ（両方の腕で作った財だけ / 全部）:")
    for good in sorted(every, key=lambda g: -max(every[g])):
        if max(every[good]) >= 5:
            print(f"    {good}: {shared[good][0]} → {shared[good][1]} / {every[good][0]} → {every[good][1]}")  # fmt: skip
    print("  家計が買いたいのに売りの無い島×ターン・約定・実質の値段（入 ÷ 切）:")
    for good in HOME:
        cells = [both(rows, lambda v, k=k: total(v["gone"]["goods"], good, take=lambda q: q[k])) for k in (6, 5, 1, 0)]  # fmt: skip
        none, bought, price, count = cells
        if bought[0] and price[0] and count[0] and count[1]:
            real = (price[1] / count[1]) / (price[0] / count[0])
            print(f"    {good}: {none[0]} → {none[1]}・家計の買えた量 {ratio(bought):.4f}・実質の値段 {real:.4f}")  # fmt: skip
    for arm, name in enumerate(("切", "入")):
        for missing, text in ((1, "売りの無かった家計の財"), (2, "売りの無かった原料や資材"), (0, "ほか")):  # fmt: skip
            kinds, fates, wait = collections.Counter(), collections.Counter(), []
            old = [0, 0]  # 36 ターン見られた施設の数と、だめになった数
            for r in rows:
                for t, _, kind, _, _, absent, shop, fate, _, done in r[2 + arm]["gone"]["entries"]:
                    if shop or absent != missing:
                        continue
                    kinds[kind] += 1
                    fates[fate or "残っている"] += 1
                    if t <= r[2 + arm]["turns"] - 36:
                        old = [old[0] + 1, old[1] + (fate is not None)]
                    if done is not None:
                        wait.append(done - t)
            mean = statistics.mean(wait) if wait else 0
            print(f"  {name}・{text}: 参入 {sum(kinds.values())}・36 ターンでだめになった割合 {old[1] / max(1, old[0]):.3f}・工事の長さの平均 {mean:.1f} ターン・その後 {dict(fates)}・種類 {dict(kinds.most_common(8))}")  # fmt: skip
    x, y = both(rows, lambda v: total(v["jobless"], None, take=lambda q: q[1]))
    print(f"  失業率 20% 超の島×ターン: {x} → {y}")
    for grp in ("planned", "other"):
        x, y = both(rows, events("facility_bankrupt", grp))
        z, w = both(rows, events("facility_closed", grp))
        c, d = both(rows, lambda v, grp=grp: total(v["power"], grp, take=lambda q: q["short"]))
        print(f"  {grp}: 倒産 {x} → {y}・閉鎖 {z} → {w}・停電 {c} → {d}")
    for r in rows:
        f = [sum("fish" in x["what"] for x in v["found"]) for v in r[2:4]]
        print(f"    {r[0]} 種 {r[1]}: 魚 {f[0]} → {f[1]}・崩れ {sum(r[2]['collapse'].values())} → {sum(r[3]['collapse'].values())}・実質 GDP {r[3]['gdp'] / r[2]['gdp']:.4f}・物価 {r[3]['cpi'] / r[2]['cpi']:.4f}")  # fmt: skip
    return 0 if ready and not thin and all(ok) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
