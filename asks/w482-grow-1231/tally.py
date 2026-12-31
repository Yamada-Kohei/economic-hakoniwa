"""w482-grow-1231 の判定。国営の商社を命令「建設」で建て増せるようにし、いっぱいの商社を標準の計画が建て増す形（FX-137
`trade.plan_trader_expand`）を、切 → 入で比べる。

python -I tally.py <結果の所>
"""

import collections
import json
import os
import statistics
import sys

FULL = {
    "plan": range(241, 246),
    "open": range(241, 244),
    "small": range(241, 245),
    "independent": range(241, 243),
    "none": range(241, 242),
    "war": range(241, 242),
}
LONG = ("plan", "open", "small")  # 500 ターンの場面。ほかは 300 ターン
ARMS = ("off", "grow")
LATE = ("t121_180", "t181_300", "t301_end")
END = ("t181_300", "t301_end")
PLANNED, OTHER = "planned", "other"


def load(base, name):
    for path in (os.path.join(base, name), os.path.join(base, name.split(".")[0], name)):
        if os.path.exists(path):
            with open(path, encoding="utf-8") as fh:
                return json.load(fh)
    return None


def view(base, name):
    gate, probe, grow = (load(base, f"{name}.{x}") for x in ("json", "w444.json", "grow.json"))
    if None in (gate, probe, grow):
        return None
    return {"collapse": gate["collapse"], "probe": probe, "grow": grow, "turns": probe["turns"]}


def some(v, label, who, periods=LATE):
    return sum(v["grow"]["sum"].get(f"{label}|{who}|{p}", 0) for p in periods)


def events(v, kind, who=None):
    cells = ((k.split("|"), n) for k, n in v["probe"]["events"].items())
    return sum(n for c, n in cells if c[0] == kind and who in (None, c[-2]))


def closed(v, who=None):
    return events(v, "facility_bankrupt", who) + events(v, "facility_closed", who)


def both(rows, f):
    return sum(f(r[2]) for r in rows), sum(f(r[3]) for r in rows)


def ratio(pair):
    return pair[1] / pair[0] if pair[0] else float(pair[1] > 0) or 1.0


def line(mark, text, ok):
    print(f"{mark} {'内' if ok else '外'}  {text}")
    return ok


def main(base):
    rows = []
    for scene, seeds in FULL.items():
        for seed in seeds:
            found = [view(base, f"w482g-{a}-full-{scene}-s{seed}") for a in ARMS]
            turns = 500 if scene in LONG else 300
            if None in found or any(v["turns"] != turns for v in found):
                print("そろっていない:", scene, seed, [v and v["turns"] for v in found])
                continue
            if tuple(v["grow"]["arm"] for v in found) != ARMS:
                raise SystemExit(f"切り替えの向きが違う: {scene} {seed}")
            rows.append((scene, seed, *found))
    want = sum(len(s) for s in FULL.values())
    print(f"そろった組 {len(rows)} / {want}\n")
    if not rows:
        return 1

    def of(label, who, periods=LATE, use=None):
        return both(rows if use is None else use, lambda v: some(v, label, who, periods))

    ok = []
    full, imp = of("full", PLANNED), of("imp_short", PLANNED)
    thin = full[0] < 100
    ok.append(line("①", f"計画経済の国の、扱える重さの 9 割以上を使った商社×月 {full[0]:.0f} → {full[1]:.0f}（{ratio(full):.3f} 倍、線 0.8 倍まで）・島で作らない財の足りない割合の和 {imp[0]:.0f} → {imp[1]:.0f}（{ratio(imp):.3f} 倍、線 1.0 倍まで）", ratio(full) <= 0.8 and ratio(imp) <= 1.0))  # fmt: skip
    g, b, dark = ratio(of("gdp", PLANNED)), ratio(of("basic", PLANNED)), of("outage", PLANNED)
    ok.append(line("②", f"計画経済の国の実質 GDP {g:.4f}・価格差の補給金を足し戻した額 {b:.4f}（線 どちらも 0.98 以上）・停電の島×月 {dark[0]:.0f} → {dark[1]:.0f}（線 1.1 倍まで）", min(g, b) >= 0.98 and dark[1] <= 1.1 * dark[0]))  # fmt: skip
    g, food, dark = ratio(of("gdp", OTHER)), ratio(of("food_short", OTHER)), of("outage", OTHER)
    ok.append(line("③", f"ほかの国の実質 GDP {g:.4f}（線 0.98 以上）・食べ物の足りない割合の和 {food:.3f} 倍（線 1.05 まで）・停電の島×月 {dark[0]:.0f} → {dark[1]:.0f}（{ratio(dark):.3f} 倍、線 1.1 倍まで）", g >= 0.98 and food <= 1.05 and dark[1] <= 1.1 * dark[0]))  # fmt: skip
    owed, gdp = of("owed", PLANNED, END), of("gdp", PLANNED, END)
    a, b = (owed[k] / gdp[k] if gdp[k] else 0.0 for k in (0, 1))
    ok.append(line("④", f"国営の商社の借り（181 ターン目から、1 か月の GDP の何か月分） {a:.2f} → {b:.2f}（線 +1.00 まで）", b <= a + 1.0))  # fmt: skip
    a, b = both(rows, lambda v: sum(v["collapse"]["counts"].values()))
    ok.append(line("⑤", f"崩れ {a} → {b}（{b - a:+d}、線 +30 まで）", b <= a + 30))
    g, p = (ratio(both(rows, lambda v, k=k: v["probe"][k])) for k in ("real_gdp", "population"))
    mid = statistics.median(r[3]["probe"]["cpi_mean"] / r[2]["probe"]["cpi_mean"] for r in rows)
    ok.append(line("⑥", f"全部の国の実質 GDP（最後の 50 ターン）{g:.4f}・人口 {p:.4f}（線 0.98 以上）・物価の比の中央値 {mid:.4f}（線 1.05 まで）", min(g, p) >= 0.98 and mid <= 1.05))  # fmt: skip
    a, b = both(rows, lambda v: v["probe"]["starved"])
    ok.append(line("⑦", f"飢えで亡くなった人 {a} → {b}（線 1.1 倍まで。切が 0 なら 0）", b <= 1.1 * a))
    a, b = both(rows, closed)
    ok.append(line("⑧", f"倒産と閉鎖 {a} → {b}（{ratio((a, b)):.3f} 倍、線 1.1 倍まで）", b <= 1.1 * a))
    ready = len(rows) == want
    print("判定:", "保留（そろっていない）" if not ready else "保留（切に、直す物が足りない）" if thin else "合格" if all(ok) else "不合格")  # fmt: skip

    print("\n並べるだけ（入 ÷ 切。121 ターン目から終わりまでの和。かっこの中は 1 組ごとの比の平均の揺れ）")
    names = ("gdp", "basic", "exports", "imports", "treasury", "burden", "gap", "loss", "short", "imp_short", "food_short", "outage", "full", "cap", "vol")  # fmt: skip
    groups = (("50 島", ("plan", "open", "independent", "none")), ("12 島（戦争）", ("war",)), ("4 島", ("small",)))  # fmt: skip
    for title, scenes in groups:
        use = [r for r in rows if r[0] in scenes]
        for who, label in ((PLANNED, "計画経済の国"), (OTHER, "ほかの国")):
            cells = []
            for name in names:
                pair = of(name, who, LATE, use)
                if not pair[0] and not pair[1]:
                    continue
                each = [ratio(of(name, who, LATE, [r])) for r in use if of(name, who, LATE, [r])[0]]
                se = statistics.stdev(each) / len(each) ** 0.5 if len(each) > 1 else 0.0
                cells.append(f"{name} {ratio(pair):.3f}（{se:.3f}）")
            if cells:
                print(f"  {title} {label}:", "・".join(cells))

    print("\n計画経済の国の財政（121 ターン目から。切 → 入）")
    gdp = of("gdp", PLANNED)
    for name, label, k in (("burden", "利払いの重さ bonds.burden の 1 国 1 か月の平均", None), ("treasury", "国庫（1 か月の GDP の何か月分）", 1), ("gap", "価格差の補給金（GDP の %）", 100), ("loss", "残りの赤字の補填 FX-133（GDP の %）", 100)):  # fmt: skip
        pair, base_ = of(name, PLANNED), of("cells", PLANNED) if k is None else gdp
        text = [f"{(k or 1) * pair[q] / base_[q]:.3f}" if base_[q] else "—" for q in (0, 1)]
        print(f"  {label}: {' → '.join(text)}")

    print("\n建て増し（入の腕）")
    for scene in FULL:
        grown = [e for r in rows if r[0] == scene for e in r[3]["grow"]["grown"]]
        months = sorted(e[0] for e in grown)
        spans = collections.Counter(min((t - 1) // 60 * 60 + 1, 301) for t in months)
        text = "・".join(f"{s}〜: {n}" for s, n in sorted(spans.items()))
        print(f"  {scene}: {len(grown)} 回（規模 {dict(collections.Counter(e[3] for e in grown))}） {text}")
    odd = [e for r in rows for e in r[2]["grow"]["grown"]]
    print("  切の腕で規模が変わった数（0 のはず）:", len(odd))

    print("\n財ごとの、足りない割合の和の動き（121 ターン目から。大きい順に 8 つずつ）")
    for who, label in ((PLANNED, "計画経済の国"), (OTHER, "ほかの国")):
        tables = [collections.Counter(), collections.Counter()]
        for r in rows:
            for k in (0, 1):
                for key, n in r[k + 2]["grow"]["by"].items():
                    if key.split("|")[1] == who:
                        tables[k][key.split("|")[0]] += n
        order = sorted(set(tables[0]) | set(tables[1]), key=lambda q: tables[1][q] - tables[0][q])
        for head, pick in (("減った", order[:8]), ("増えた", order[::-1][:8])):
            print(f"  {label} {head}:", "・".join(f"{q} {tables[0][q]:.0f}→{tables[1][q]:.0f}" for q in pick))  # fmt: skip

    print("\n1 年続く売り切れ（財ごと。2 件以上違う物）")
    stock = [collections.Counter(), collections.Counter()]
    for r in rows:
        for k in (0, 1):
            for f in r[k + 2]["collapse"]["found"]:
                if f["kind"] == "stockout":
                    what = f["what"] if isinstance(f["what"], list) else [f["what"]]
                    stock[k].update(str(q) for q in what)
    text = [f"{q} {stock[0][q]}→{stock[1][q]}" for q in sorted(set(stock[0]) | set(stock[1])) if abs(stock[0][q] - stock[1][q]) >= 2]  # fmt: skip
    print("  " + ("・".join(text) or "なし"))

    print("\nそのほか（切 → 入）")
    for who, label in ((PLANNED, "計画経済の国"), (OTHER, "ほかの国")):
        x, y = both(rows, lambda v, w=who: closed(v, w))
        j, k = both(rows, lambda v, w=who: sum(q[1] for n, q in v["probe"]["jobless"].items() if n.startswith(w)))  # fmt: skip
        print(f"  {label}: 倒産と閉鎖 {x} → {y}・失業率 20% 超の島×月 {j} → {k}")
    for r in rows:
        one = [r]
        a, b = both(one, lambda v: sum(v["collapse"]["counts"].values()))
        print(f"    {r[0]} 種 {r[1]}: いっぱいの月 {of('full', PLANNED, LATE, one)[0]:.0f} → {of('full', PLANNED, LATE, one)[1]:.0f}・建て増し {len(r[3]['grow']['grown'])}・計画の GDP {ratio(of('gdp', PLANNED, LATE, one)):.3f}・計画の足りない分 {ratio(of('imp_short', PLANNED, LATE, one)):.3f}・ほかの国の GDP {ratio(of('gdp', OTHER, LATE, one)):.3f}・食べ物 {ratio(of('food_short', OTHER, LATE, one)):.3f}・停電 {ratio(of('outage', OTHER, LATE, one)):.3f}・倒産と閉鎖 {ratio(both(one, closed)):.3f}・崩れ {a} → {b}")  # fmt: skip
    return 0 if ready and not thin and all(ok) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
