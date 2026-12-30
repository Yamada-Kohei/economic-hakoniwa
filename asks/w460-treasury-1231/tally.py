"""w460-treasury の集計: 国庫の中の払いを、国庫に残す額に少なく数える直し（FS-33）を、切と入で比べる。

python -I tally.py <結果の所>
"""

import json
import os
import statistics
import sys

PLAN = {
    "plan": range(131, 135),
    "open": range(131, 133),
    "small": range(131, 135),
    "independent": range(131, 133),
    "none": range(131, 133),
    "war": range(131, 133),
}
PAIRS = [(s, n) for s, seeds in PLAN.items() for n in seeds]
LONG = ("plan", "open", "small")  # 500 ターンの場面。ほかは 300 ターン


def load(base, name):
    path = os.path.join(base, name)
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def total(table, *parts, take=lambda v: v):
    """「a|b|c」の表の、部分が parts と合う数の和（None はどれでも）。"""
    out = 0
    for key, value in table.items():
        cells = key.split("|")
        if len(cells) >= len(parts) and all(
            p is None or c == p for p, c in zip(parts, cells, strict=False)
        ):
            out += take(value)
    return out


def view(base, name):
    gate, probe, own = (load(base, f"{name}.{x}") for x in ("json", "w444.json", "treasury.json"))
    if gate is None or probe is None or own is None:
        return None
    return {
        "turns": probe["turns"],
        "collapse": gate["collapse"]["counts"],
        "gdp": probe["real_gdp"],
        "people": probe["population"],
        "cpi": probe["cpi_mean"],
        "starved": probe["starved"],
        "events": probe["events"],
        "jobless": probe["jobless"],
        "power": probe["power"],
        "own": own,
    }


def main(base):
    rows = []
    for scene, seed in PAIRS:
        off, on = (view(base, f"w460-{a}-full-{scene}-s{seed}") for a in ("off", "on"))
        want = 500 if scene in LONG else 300
        if off is None or on is None or not off["turns"] == on["turns"] == want:
            print(
                "そろっていない:", scene, seed, "切", off and off["turns"], "入", on and on["turns"]
            )
            continue
        if off["own"]["switch"] is not False or on["own"]["switch"] is not True:
            raise SystemExit(f"切り替えの向きが違う: {scene} {seed}")
        rows.append((scene, seed, off, on))
    if not rows:
        return 1

    def both(f, part=None):
        use = [r for r in rows if part in (None, r[0])]
        return sum(f(r[2]) for r in use), sum(f(r[3]) for r in use)

    def line(mark, text, ok):
        print(f"{mark} {'内' if ok else '外'}  {text}")
        return ok

    def own(table, *parts, take=lambda v: v):
        return lambda v: total(v["own"][table], *parts, take=take)

    def ratio(pair):
        return pair[1] / pair[0] if pair[0] else float(pair[1] > 0) or 1.0

    print(f"{len(rows)} 組（{len(PAIRS)} 組そろってから判定する）")
    ok = []
    gap = both(own("gap", take=lambda v: v[0]))
    ok.append(
        line(
            "①",
            f"最後のターンまで回った組 {len(rows)} / {len(PAIRS)}・GDP の両側の差のある島×ターン {gap[0]} → {gap[1]}"
            "（線 全部の組・入の腕で 0）",
            len(rows) == len(PAIRS) and not gap[1],
        )
    )
    a, b = both(lambda v: sum(v["collapse"].values()))
    ok.append(line("②", f"崩れ {a} → {b}（{b - a:+d}、線 +30 まで）", b <= a + 30))
    g, p = ratio(both(lambda v: v["gdp"])), ratio(both(lambda v: v["people"]))
    q = ratio(both(own("money", "gdp", "planned")))
    ok.append(line("③", f"実質 GDP {g:.4f}・人口 {p:.4f}（線 0.98 以上）、計画経済の島の実質 GDP {q:.4f}（線 0.97 以上）", min(g, p) >= 0.98 and q >= 0.97))  # fmt: skip
    h = ratio(both(own("money", "households", "planned")))
    ok.append(line("④", f"計画経済の島の家計の実質の消費 {h:.4f}（線 0.98 以上）", h >= 0.98))
    a, b = both(own("hurt", "planned"))
    ok.append(line("⑤", f"賃金の遅配か、国庫のお金が足りない工事の止まりがある、計画経済の島×ターン {a} → {b}（線 1.1 倍まで）", b <= 1.1 * a))  # fmt: skip
    mid = statistics.median(r[3]["cpi"] / r[2]["cpi"] for r in rows)
    ok.append(line("⑥", f"物価の比の中央値 {mid:.4f}（線 1.05 まで）", mid <= 1.05))
    a, b = both(lambda v: v["starved"])
    ok.append(line("⑦", f"飢えで亡くなった人 {a} → {b}（線 1.1 倍まで）", b <= 1.1 * a))
    print(
        "判定:",
        "保留（そろっていない）" if len(rows) < len(PAIRS) else "合格" if all(ok) else "不合格",
    )

    print("\n並べるだけ（切 → 入）")
    for k in sorted({k for r in rows for v in r[2:4] for k in v["collapse"]}):
        a, b = both(lambda v, k=k: v["collapse"].get(k, 0))
        if a or b:
            print(f"  崩れ {k}: {a} → {b}")
    for text, table in (
        ("国の賃金の遅配", "arrears"),
        ("国営の施設の賃金の遅配", "arrears_fac"),
        ("公共事業の止まり（国庫のお金）", "works"),
        ("国の施設の工事の止まり（同）", "sites"),
    ):
        a, b = both(own(table, "planned"))
        c, d = both(own(table))
        print(f"  {text}: 計画経済の島×ターン {a} → {b}、全部の島 {c} → {d}")
    items = sorted({k.split("|")[0] for r in rows for k in r[2]["own"]["reserve"]})
    for item in items:
        a, b = both(own("reserve", item, "planned", take=lambda v: v[1]))
        c, d = both(own("reserve", item, "planned", take=lambda v: v[2]))
        if a or b:
            print(f"  月の初めの取り置きの不足 {item}（計画経済）: {a} → {b} 島×ターン、足りない割合の和 {c:.1f} → {d:.1f}")  # fmt: skip
    for name in ("gdp", "households", "construction", "inventory", "warehouse", "exports", "imports",
                 "treasury", "debt", "interest", "spending", "inside", "subsidy"):  # fmt: skip
        cells = []
        for regime in ("planned", "mixed", "market"):
            pair = both(own("money", name, regime))
            cells.append(f"{regime} {pair[1] / pair[0]:.4f}" if pair[0] else f"{regime} -")
        print(f"  {name}（実質、入÷切）: " + "・".join(cells))
    a, b = both(lambda v: total(v["jobless"], None, take=lambda x: x[1]))
    print(f"  失業率 20% 超の島×ターン: {a} → {b}")
    a, b = both(lambda v: total(v["jobless"], None, "t301_end", take=lambda x: x[1]))
    print(f"    うち 301 ターン目から: {a} → {b}")
    for grp in ("planned", "other"):
        a, b = both(lambda v, grp=grp: total(v["power"], grp, take=lambda x: x["short"]))
        c, d = both(lambda v, grp=grp: total(v["events"], "facility_bankrupt", None, grp))
        s, t = both(lambda v, grp=grp: total(v["events"], "facility_closed", None, grp))
        print(f"  {grp}: 停電 {a} → {b}・倒産 {c} → {d}・閉鎖 {s} → {t}")
    print("\n場面ごと（実質 GDP・計画経済の島の実質 GDP・崩れ）")
    for scene in PLAN:
        n = sum(r[0] == scene for r in rows)
        if n:
            c = both(lambda v: sum(v["collapse"].values()), scene)
            print(f"  {scene:12} {n} 組  {ratio(both(lambda v: v['gdp'], scene)):.4f}  "
                  f"{ratio(both(own('money', 'gdp', 'planned'), scene)):.4f}  {c[0]} → {c[1]}")  # fmt: skip
    return 0 if len(rows) == len(PAIRS) and all(ok) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
