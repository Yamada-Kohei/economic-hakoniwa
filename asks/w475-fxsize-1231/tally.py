"""w475-fxsize-1231 の集計: 為替のレートを、中央銀行の受け身の注文が受け持った量の分だけ動かす形（FX-134）を、切と入で比べる。

python -I tally.py <結果の所>
"""

import collections
import json
import math
import os
import statistics
import sys

FULL = {
    "plan": (197, 198, 199, 200, 217),
    "open": (197, 198, 199),
    "small": (197, 198, 199, 200),
    "independent": (197, 198),
    "none": (197,),
    "war": (197,),
}
LONG = ("plan", "open", "small")  # 500 ターンの場面。ほかは 300 ターン
ARMS = {"off": False, "on": True}
REGIMES = {"planned": "計画経済", "mixed": "混合経済", "market": "市場経済"}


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
    gate, probe, fx = (load(base, f"{name}.{x}") for x in ("json", "w444.json", "fx.json"))
    if gate is None or probe is None or fx is None:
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
        "fx": fx,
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


def trade(rows, name, regime):
    return both(rows, lambda v: total(v["fx"]["trade"], name, regime))


def share(rows, name, regime):
    """頼んだ輸入（1 か月に流れる分）のうち、name のわけで削った割合。"""
    cut, flow = trade(rows, name, regime), trade(rows, "flow", regime)
    return tuple(c / f if f else 0.0 for c, f in zip(cut, flow, strict=True))


def cell(rows, name, regime, late=False):
    """国×月の和。late なら、500 ターンの場面は 301 ターン目から、ほかは 181 ターン目から。"""
    if not late:
        return both(rows, lambda v: total(v["fx"]["cells"], name, regime))
    out = [0.0, 0.0]
    for r in rows:
        period = "t301_end" if r[0] in LONG else "t181_300"
        for k in (0, 1):
            out[k] += total(r[2 + k]["fx"]["cells"], name, regime, period)
    return tuple(out)


def gaps(rows, regime):
    """終わりの 100 ターンの、国内の費用 ÷（圏の値段 × レート）の、[比, 対数の絶対値] の中央値（切, 入）。"""
    out = []
    for k in (2, 3):
        found = [x for r in rows for eco, x in r[k]["fx"]["ppp"] if eco == regime and x > 0]
        out.append(
            (
                statistics.median(found),
                statistics.median(abs(math.log(x)) for x in found),
                len(found),
            )
            if found
            else (1.0, 0.0, 0)
        )
    return out


def few(pair):
    """割合が 1.1 倍まで。切が 0.1% に届かなければ、増えたのが 0.1 ポイントまで。"""
    return pair[1] <= 1.1 * pair[0] if pair[0] >= 0.001 else pair[1] <= pair[0] + 0.001


def imports(rows):
    """線 ③ と ④。③は、0.95 倍を切った体制のわけを、④と組で分ける（README の決まりのとおり）。"""
    texts, good = [], True
    lacks, fine = [], True
    for regime, name in REGIMES.items():
        bought = ratio(trade(rows, "im", regime))
        lack = share(rows, "money", regime)
        fine &= few(lack)
        lacks.append(f"{name} {lack[0]:.2%} → {lack[1]:.2%}")
        note = ""
        if bought < 0.95:
            im, flow = trade(rows, "im", regime), trade(rows, "flow", regime)
            rate = ratio(tuple(a / b if b else 1.0 for a, b in zip(im, flow, strict=True)))
            (_, far, _), (_, near, _) = gaps(rows, regime)
            house = ratio(cell(rows, "house", regime))
            checks = {
                "外貨の不足は増えない": few(lack),
                f"買えた÷頼んだ {rate:.3f} 倍": rate >= 0.98,
                f"レートの離れ {far:.3f} → {near:.3f}": near < far,
                f"家計の消費 {house:.3f} 倍": house >= 0.98,
            }
            healed = all(checks.values())
            good &= healed
            note = f"（{'直った分' if healed else '詰まり'}: " + "・".join(f"{'○' if v else '×'}{k}" for k, v in checks.items()) + "）"  # fmt: skip
        texts.append(f"{name} {bought:.3f}{note}")
    return [
        line(
            "③",
            f"買えた輸入（初めの値段で）{'・'.join(texts)}（線 0.95 倍以上。切ったら④と組でわけを分ける）",
            good,
        ),
        line(
            "④", f"外貨が足りずに買えなかった輸入の割合 {'・'.join(lacks)}（線 1.1 倍まで）", fine
        ),
    ]


def harm(rows, marks):
    ok = []
    a, b = both(rows, lambda v: sum(v["collapse"].values()))
    ok.append(line(marks[0], f"崩れ {a} → {b}（{b - a:+d}、線 +30 まで）", b <= a + 30))
    g = ratio(both(rows, lambda v: v["gdp"]))
    p = ratio(both(rows, lambda v: v["people"]))
    by = {n: ratio(cell(rows, "gdp", r, late=True)) for r, n in REGIMES.items()}
    text = "・".join(f"{n} {v:.3f}" for n, v in by.items())
    look = [n for n, v in by.items() if v < 0.97]
    ok.append(line(marks[1], f"実質 GDP {g:.4f}・人口 {p:.4f}（線 0.98 以上）。体制ごと（終わりの期間）{text}{f'（わけを見る: {look}）' if look else ''}", min(g, p) >= 0.98))  # fmt: skip
    mid = statistics.median(r[3]["cpi"] / r[2]["cpi"] for r in rows)
    ok.append(line(marks[2], f"物価の比の中央値 {mid:.4f}（線 1.05 まで）", mid <= 1.05))
    a, b = both(rows, lambda v: v["starved"])
    ok.append(line(marks[3], f"飢えで亡くなった人 {a} → {b}（線 1.1 倍まで。切が 0 なら 0）", b <= 1.1 * a))  # fmt: skip
    a, b = both(rows, lambda v: events("facility_bankrupt")(v) + events("facility_closed")(v))
    ok.append(line(marks[4], f"倒産と閉鎖 {a} → {b}（{ratio((a, b)):.3f} 倍、線 1.1 倍まで）", b <= 1.1 * a))  # fmt: skip
    a, b = both(rows, lambda v: total(v["jobless"], None, take=lambda q: q[1]))
    ok.append(line(marks[5], f"失業率 20% 超の島×ターン {a} → {b}（{ratio((a, b)):.3f} 倍、線 1.25 倍まで）", b <= 1.25 * a))  # fmt: skip
    return ok


def show(rows):
    """合否に使わない表。"""
    print("\n並べるだけ（切 → 入）")
    print("  為替の板（約定した板×月・段で決まった・段の 1 割も使わない・そのうち 1 段動いた）:")
    for regime, name in REGIMES.items():
        for home, label in (("settle", "決済通貨"), ("other", "ほか")):
            cells = [[sum(total(r[k]["fx"]["boards"], regime, home, take=lambda q, i=i: q[i]) for r in rows) for i in range(4)] for k in (2, 3)]  # fmt: skip
            print(f"    {name}・{label}: {cells[0]} → {cells[1]}")
        a, b = both(rows, lambda v, regime=regime: total(v["fx"]["streak"], regime))
        print(f"    {name}: 同じ向きに 1 段ずつが 12 か月続いた数 {a} → {b}")
    print("  国内の費用 ÷（圏の値段 × レート）の中央値と、1 からの離れ（終わりの 100 ターン）:")
    for regime, name in REGIMES.items():
        (x, far, n), (y, near, m) = gaps(rows, regime)
        print(f"    {name}: {x:.2f}・{far:.3f}（{n}） → {y:.2f}・{near:.3f}（{m}）")
    print("  貿易（初めの値段で。入 ÷ 切）と、頼んだ輸入のうち削った割合:")
    for regime, name in REGIMES.items():
        text = "・".join(f"{label} {ratio(trade(rows, key, regime)):.3f}" for key, label in (("im", "買えた輸入"), ("flow", "頼んだ輸入"), ("ex", "売れた輸出")))  # fmt: skip
        cuts = "・".join("{} {:.2%} → {:.2%}".format(label, *share(rows, key, regime)) for key, label in (("money", "外貨"), ("funds", "自分のお金"), ("room", "扱える重さ")))  # fmt: skip
        print(f"    {name}: {text}。{cuts}")
    print("  1 か月の GDP に対する割合: 国営の商社の値段の差の補給（FX-52）・赤字の補給・融通で借りている残高:")
    for late, label in ((False, "全部の期間"), (True, "終わりの期間")):
        for regime, name in REGIMES.items():
            gdp = cell(rows, "gdp", regime, late)
            cells = []
            for key in ("gap", "loss", "swap"):
                x, y = (v / g if g else 0.0 for v, g in zip(cell(rows, key, regime, late), gdp, strict=True))  # fmt: skip
                cells.append(f"{x:.3%} → {y:.3%}")
            print(f"    {label}・{name}: {'・'.join(cells)}")
    print(
        "  融通（FX-92）: 借りのある国×月・免除した利子の累計・組み替えて減らした借りの累計（どちらも国×月の和）:"
    )
    for regime, name in REGIMES.items():
        cells = [cell(rows, key, regime) for key in ("swaps", "waived", "relief")]
        print("    " + name + ": " + "・".join(f"{a:,.0f} → {b:,.0f}" for a, b in cells))
    every = collections.defaultdict(lambda: [0, 0])
    for r in rows:
        made = [v["fx"]["made"] for v in r[2:4]]
        for arm, v in enumerate(r[2:4]):
            for f in v["found"]:
                for good in f["what"]:
                    if all(good in m.get(str(f["island"]), ()) for m in made):
                        every[good][arm] += 1
    print("  1 年以上の売り切れ（両方の腕で作った財だけ）:")
    print("    " + "・".join(f"{g} {a} → {b}" for g, (a, b) in sorted(every.items(), key=lambda q: -max(q[1])) if max(a, b) >= 5))  # fmt: skip
    for grp in ("planned", "other"):
        x, y = both(rows, events("facility_bankrupt", grp))
        z, w = both(rows, events("facility_closed", grp))
        c, d = both(rows, lambda v, grp=grp: total(v["power"], grp, take=lambda q: q["short"]))
        print(f"  {grp}: 倒産 {x} → {y}・閉鎖 {z} → {w}・停電 {c} → {d}")
    for r in rows:
        moved = [sum(q[3] for q in v["fx"]["boards"].values()) for v in r[2:4]]
        print(f"    {r[0]} 種 {r[1]}: まるごと動いた {moved[0]} → {moved[1]}・崩れ {sum(r[2]['collapse'].values())} → {sum(r[3]['collapse'].values())}・実質 GDP {r[3]['gdp'] / r[2]['gdp']:.4f}・物価 {r[3]['cpi'] / r[2]['cpi']:.4f}")  # fmt: skip


def main(base, full=None):
    found = {}
    for scene, seeds in (full or FULL).items():
        for seed in seeds:
            arms = {a: view(base, f"w475-{a}-full-{scene}-s{seed}") for a in ARMS}
            turns = 500 if scene in LONG else 300
            if any(v is None or v["turns"] != turns for v in arms.values()):
                got = {a: v and v["turns"] for a, v in arms.items()}
                print("そろっていない:", scene, seed, got)
                if not os.environ.get("TRY") or None in got.values():
                    continue
            for a, v in arms.items():
                if v["fx"]["switch"] != ARMS[a] or not v["fx"]["same"]:
                    raise SystemExit(f"切り替えの向きが違う: {scene} {seed} {a}")
            found[scene, seed] = arms
    want = sum(len(s) for s in FULL.values())
    ready = len(found) == want
    print(f"そろった組 {len(found)} / {want}")
    if not found:
        return 1
    rows = [(*k, v["off"], v["on"]) for k, v in found.items()]
    a, b = both(rows, lambda v: total(v["fx"]["boards"], None, take=lambda q: q[3]))
    (_, far, n), (_, near, m) = gaps(rows, "planned")
    thin = a < 1000 or min(n, m) < 100
    ok = [
        line(
            "①",
            f"段の 1 割も使わないのに 1 段まるごと動いた板×月 {a} → {b}（{ratio((a, b)):.4f} 倍、線 0.1 倍まで。切で 1,000 に届かなければ保留）",
            b <= 0.1 * a,
        ),
        line(
            "②",
            f"計画経済の国の、国内の費用 ÷（圏の値段 × レート）の 1 からの離れ {far:.4f} → {near:.4f}（線 切より小さい）",
            near < far,
        ),
        *imports(rows),
        *harm(rows, "⑤⑥⑦⑧⑨⑩"),
    ]
    word = "保留（そろっていない）" if not ready else "保留（場面が足りない）" if thin else "合格" if all(ok) else "不合格"  # fmt: skip
    print("判定（FX-134）:", word)
    show(rows)
    return 0 if word == "合格" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
