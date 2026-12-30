"""w468-ownfuel の集計: 燃料を作る施設の自家発電（FM-106）を、切と入で比べる。

python -I tally.py <結果の所>
"""

import json
import os
import statistics
import sys

JUDGE = range(161, 173)  # 命令の無い 24 島 × 300 ターン（停電の行き詰まりが出る場面）
FULL = {
    "plan": range(161, 165),
    "open": range(161, 163),
    "small": range(161, 165),
    "independent": range(161, 163),
    "none": range(173, 175),
    "war": range(161, 163),
}
LONG = ("plan", "open", "small")  # 500 ターンの場面。ほかは 300 ターン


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
    gate, probe, own = (load(base, f"{name}.{x}") for x in ("json", "w444.json", "own.json"))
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


def pairs(base, names, want):
    rows = []
    for scene, seed, label in names:
        off, on = (view(base, f"w468-{a}-{label}-s{seed}") for a in ("off", "on"))
        turns = want(scene)
        if off is None or on is None or not off["turns"] == on["turns"] == turns:
            print("そろっていない:", label, seed, off and off["turns"], on and on["turns"])
            continue
        if off["own"]["switch"] is not False or on["own"]["switch"] is not True:
            raise SystemExit(f"切り替えの向きが違う: {label} {seed}")
        rows.append((scene, seed, off, on))
    return rows


def both(rows, f, scene=None):
    use = [r for r in rows if scene in (None, r[0])]
    return sum(f(r[2]) for r in use), sum(f(r[3]) for r in use)


def ratio(pair):
    return pair[1] / pair[0] if pair[0] else float(pair[1] > 0) or 1.0


def line(mark, text, ok):
    print(f"{mark} {'内' if ok else '外'}  {text}")
    return ok


def own(table, *parts, take=lambda v: v):
    return lambda v: total(v["own"][table], *parts, take=take)


def events(kind, group=None):
    return lambda v: total(v["events"], kind, None, group)


def main(base):
    judge = [("none", n, "none24") for n in JUDGE]
    full = [(s, n, f"full-{s}") for s, seeds in FULL.items() for n in seeds]
    a_rows = pairs(base, judge, lambda s: 300)
    b_rows = pairs(base, full, lambda s: 500 if s in LONG else 300)
    print(
        f"停電の場面 {len(a_rows)} / {len(judge)} 組・ふつうの世界 {len(b_rows)} / {len(full)} 組"
    )
    ready = len(a_rows) == len(judge) and len(b_rows) == len(full)
    if not a_rows or not b_rows:
        return 1
    ok, thin = [], False
    a, b = both(a_rows, own("stuck"))
    thin = a < 10
    ok.append(line("①", f"互いを待つ行き詰まりの島×ターン {a} → {b}（線 0.2 倍まで。切で 10 に届かなければ保留）", b <= 0.2 * a))  # fmt: skip
    a, b = both(a_rows, own("dark90", ("market", "mixed")))
    ok.append(line("②", f"計画経済でない島の、停電 9 割以上の島×ターン {a} → {b}（{ratio((a, b)):.3f} 倍、線 1.0 倍まで）", b <= a))  # fmt: skip
    ok.append(line("③", f"最後のターンまで回った組 {len(a_rows) + len(b_rows)} / {len(judge) + len(full)}（線 全部）", ready))  # fmt: skip
    a, b = both(b_rows, lambda v: sum(v["collapse"].values()))
    ok.append(line("④", f"崩れ {a} → {b}（{b - a:+d}、線 +30 まで）", b <= a + 30))
    g = ratio(both(b_rows, lambda v: v["gdp"]))
    p = ratio(both(b_rows, lambda v: v["people"]))
    ok.append(line("⑤", f"実質 GDP {g:.4f}・人口 {p:.4f}（線 0.98 以上）", min(g, p) >= 0.98))
    mid = statistics.median(r[3]["cpi"] / r[2]["cpi"] for r in b_rows)
    ok.append(line("⑥", f"物価の比の中央値 {mid:.4f}（線 1.05 まで）", mid <= 1.05))
    a, b = both(b_rows, lambda v: v["starved"])
    ok.append(line("⑦", f"飢えで亡くなった人 {a} → {b}（線 1.1 倍まで）", b <= 1.1 * a))
    a, b = both(b_rows, lambda v: events("facility_bankrupt")(v) + events("facility_closed")(v))
    ok.append(line("⑧", f"倒産と閉鎖 {a} → {b}（{ratio((a, b)):.3f} 倍、線 1.1 倍まで）", b <= 1.1 * a))  # fmt: skip
    a, b = both(b_rows, lambda v: total(v["power"], "other", take=lambda x: x["short"]))
    ok.append(line("⑨", f"計画経済でない島の停電 {a} → {b}（{ratio((a, b)):.3f} 倍、線 1.05 倍まで）", b <= 1.05 * a))  # fmt: skip
    print("判定:", "保留（そろっていない）" if not ready else "保留（場面が足りない）" if thin else "合格" if all(ok) else "不合格")  # fmt: skip

    print("\n並べるだけ（切 → 入）")
    for title, rows in (("停電の場面", a_rows), ("ふつうの世界", b_rows)):
        print(f"[{title}]")
        for text, table in (
            ("停電 3 割以上", "dark30"),
            ("停電 9 割以上", "dark90"),
            ("燃料待ちの発電所のある島", "dry"),
            ("互いを待つ行き詰まり", "stuck"),
        ):
            cells = [f"{r} {x} → {y}" for r in ("market", "mixed", "planned") for x, y in [both(rows, own(table, r))]]  # fmt: skip
            print(f"  {text}（島×ターン）: " + "・".join(cells))
        n, m = both(rows, own("own"))[1], both(rows, own("makers"))[1]
        print(
            f"  自家発電（入の腕）: 燃料を作る施設×ターン {m} のうち {n}（{n / m if m else 0:.2%}）"
        )
        why = {w: both(rows, own("why", w))[1] for w in ("supply", "price", "funds", "no_grid")}
        print(
            "    そのわけ: 電力不足 {supply}・電気料金が高い {price}・お金が足りない {funds}・"
            "つながっていない {no_grid}".format(**why)
        )
        for good in ("coal", "fuel"):
            burned, made = both(rows, own("burned", good))[1], both(rows, own("made", good))
            print(
                f"    {good}: 燃やした量 {burned}（1000 分の 1 単位）、作った量 入÷切 {ratio(made):.4f}"
            )
        for good in ("coal", "fuel", "electricity"):
            x = both(rows, own("price", good, take=lambda v: v[0]))
            y = both(rows, own("price", good, take=lambda v: v[1]))
            if x[0] and y[0] and y[1]:
                print(f"    {good} の実質の値段 入÷切 {(x[1] / y[1]) / (x[0] / y[0]):.4f}")
        kinds = sorted({k for r in rows for v in r[2:4] for k in v["own"]["plants_end"]})
        for k in kinds:
            x, y = both(rows, lambda v, k=k: v["own"]["plants_end"].get(k, 0))
            print(f"  最後に建っている {k}: {x} → {y}")
        x, y = both(rows, lambda v: total(v["jobless"], None, take=lambda q: q[1]))
        print(f"  失業率 20% 超の島×ターン: {x} → {y}")
        for grp in ("planned", "other"):
            x, y = both(rows, events("facility_bankrupt", grp))
            z, w = both(rows, events("facility_closed", grp))
            c, d = both(rows, lambda v, grp=grp: total(v["power"], grp, take=lambda q: q["short"]))
            print(f"  {grp}: 倒産 {x} → {y}・閉鎖 {z} → {w}・停電 {c} → {d}")
        for r in rows:
            f = own("dark90")
            print(f"    {r[0]} 種 {r[1]}: 停電 9 割以上 {f(r[2])} → {f(r[3])}・崩れ {sum(r[2]['collapse'].values())} → {sum(r[3]['collapse'].values())}・実質 GDP {r[3]['gdp'] / r[2]['gdp']:.4f}")  # fmt: skip
    return 0 if ready and not thin and all(ok) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
