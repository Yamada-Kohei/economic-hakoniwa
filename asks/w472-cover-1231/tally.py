"""w472-cover の判定。FX-133（計画経済の国の国営の商社の月の赤字を、国庫が残らず埋める）は切 → 入、FX-127（輸出する物を買う
自国のお金を、国の銀行から借りて切らさない）は、FX-133 が入の上で、切 → 入で比べる。

python -I tally.py <結果の所>
"""

import json
import os
import statistics
import sys

FULL = {
    "plan": range(186, 191),
    "open": range(186, 189),
    "small": range(186, 190),
    "independent": range(186, 188),
    "none": range(186, 187),
    "war": range(186, 187),
}
LONG = ("plan", "open", "small")  # 500 ターンの場面。ほかは 300 ターン
LATE = ("t121_180", "t181_300", "t301_end")
END = ("t181_300", "t301_end")
PLANNED, OTHERS = ("planned",), ("market", "mixed")
MONEY = ("households", "construction", "inventory", "exports", "imports", "treasury", "debt", "subsidy", "loss",
         "holdings", "reserves", "furloughed")  # fmt: skip
FLOW = ("cash", "owed", "held", "deposit", "cb", "need", "bill", "offer", "moved", "want1", "got1", "want2", "got2", "want3",
        "got3", "want4", "got4", "lent", "borrowed", "late")  # fmt: skip


def load(base, name):
    for path in (os.path.join(base, name), os.path.join(base, name.split(".")[0], name)):
        if os.path.exists(path):
            with open(path, encoding="utf-8") as fh:
                return json.load(fh)
    return None


def part(table, first, regimes, periods):
    """「名前|体制|期間」か「体制|期間」の表の和。"""
    out = 0.0
    for key, value in table.items():
        cells = key.split("|")
        head = cells[0] if len(cells) == 3 else None
        if head == first and cells[-2] in regimes and cells[-1] in periods:
            out += value
    return out


def ratio(pair):
    return pair[1] / pair[0] if pair[0] else float(pair[1] > 0) or 1.0


def view(base, name):
    gate, probe, cash, flow = (load(base, f"{name}.{x}") for x in ("json", "w444.json", "cash.json", "flow.json"))
    if None in (gate, probe, cash, flow):
        return None
    return {"collapse": gate["collapse"]["counts"], "probe": probe, "cash": cash, "flow": flow, "turns": probe["turns"]}


def line(mark, text, ok):
    print(f"{mark} {'内' if ok else '外'}  {text}")
    return ok


def flow_sum(v, label, first=181):
    return sum(x for k, x in v["flow"].items() if k.split("|")[0] == label and int(k.split("|")[1]) >= first)


def events(v, kind, grp=None):
    out = 0
    for key, n in v["probe"]["events"].items():
        cells = key.split("|")
        if cells[0] == kind and (grp is None or cells[-2] == grp):
            out += n
    return out


def countries(views, start):
    """国ごとの和（one:<名前>:<国>）から、手元・預けた外貨・借りと、埋めた赤字の、全体と一番大きい国。預けも借りも 1 か月分を超える
    国の数（外貨で稼いで、国内の仕入れを借りる分の元本が積み上がる形）。"""
    by = []
    for v in views:
        one = {}
        for key, x in v["flow"].items():
            name, begin = key.split("|")
            if name.startswith("one:") and int(begin) == start:
                _, label, iid = name.split(":")
                one.setdefault(iid, {})[label] = x
        by += [c for c in one.values() if c.get("gdp", 0) > 0]
    gdp = sum(c["gdp"] for c in by) or 1
    out = []
    for label in ("money", "deposit", "owed", "loss"):
        k = 100 if label == "loss" else 1
        most = max((c.get(label, 0) / c["gdp"] for c in by), default=0)
        out.append(f"{k * sum(c.get(label, 0) for c in by) / gdp:.2f}（{k * most:.1f}）")
    heavy = sum(min(c.get("deposit", 0), c.get("owed", 0)) > c["gdp"] for c in by)
    return [*out, f"{heavy}/{len(by)}"]


ARMS = ("off", "cover", "both")


def main(base):
    rows = []
    for scene, seeds in FULL.items():
        for seed in seeds:
            found = [view(base, f"w472c-{a}-full-{scene}-s{seed}") for a in ARMS]
            turns = 500 if scene in LONG else 300
            if None in found or any(v["turns"] != turns for v in found):
                print("そろっていない:", scene, seed, [v and v["turns"] for v in found])
                continue
            if tuple(v["cash"]["arm"] for v in found) != ARMS:
                raise SystemExit(f"切り替えの向きが違う: {scene} {seed}")
            rows.append((scene, seed, *found))
    want = sum(len(s) for s in FULL.values())
    print(f"そろった組 {len(rows)} / {want}")
    if not rows:
        return 1
    ready = len(rows) == want
    out = [
        judge("FX-133: 月の赤字を国庫が残らず埋める（切 → 入）", rows, 2, 3, ready, cover=True),
        judge("FX-127: 輸出する物を買う自国のお金を切らさない（FX-133 が入の上で、切 → 入）", rows, 3, 4, ready, cover=False),
    ]
    return 0 if all(out) else 1


def judge(title, rows, i, j, ready, cover):
    """rows の i 列（切）と j 列（入）を比べて、線 11 本を読む。cover は FX-133 の線（①と⑩だけが違う）。"""
    print(f"\n===== {title} =====")
    rows = [(r[0], r[1], r[i], r[j]) for r in rows]

    def both(f, use=None):
        use = rows if use is None else use
        return sum(f(r[2]) for r in use), sum(f(r[3]) for r in use)

    def money(name, who, periods=LATE, use=None):
        table, first = ("made", None) if name == "made" else ("money", name)
        return both(lambda v: part(v["cash"][table], first, who, periods), use)

    ok = []
    owed = both(lambda v: flow_sum(v, "owed"))
    gdp = money("gdp", PLANNED, END)
    months = [owed[k] / gdp[k] if gdp[k] else 0.0 for k in (0, 1)]  # 国営の商社の借り
    fill = [ratio((a, b)) for a, b in zip(*(both(lambda v, t=t: part(v["cash"][t], None, PLANNED, LATE)) for t in ("asked", "got")), strict=True)]  # fmt: skip
    if cover:
        thin = months[0] < 0.5
        ok.append(line("①", f"国営の商社の借り（181 ターン目から、1 か月の GDP の何か月分） {months[0]:.2f} → {months[1]:.2f}（線 切の 0.5 倍まで。切が 0.50 に届かなければ保留）", months[1] <= 0.5 * months[0]))  # fmt: skip
    else:
        thin = fill[0] >= 0.9
        ok.append(line("①", f"国営の商社が、買いたい輸出の荷を買えた割合 {fill[0]:.3f} → {fill[1]:.3f}（線 0.95 以上。切が 0.90 以上なら保留）", fill[1] >= 0.95))  # fmt: skip
    g, h = ratio(money("gdp", PLANNED)), ratio(money("households", PLANNED))
    ok.append(line("②", f"計画経済の国の実質 GDP {g:.4f}（線 0.98 以上）・家計の実質の消費 {h:.4f}（線 0.99 以上）", g >= 0.98 and h >= 0.99))  # fmt: skip
    g = ratio(money("gdp", OTHERS))
    ok.append(line("③", f"ほかの国の実質 GDP {g:.4f}（線 0.98 以上）", g >= 0.98))
    x, m = ratio(money("exports", PLANNED)), ratio(money("imports", PLANNED))
    ok.append(line("④", f"計画経済の国の輸出 {x:.4f}・輸入 {m:.4f}（線 どちらも 0.90 以上）", min(x, m) >= 0.90))
    a, b = both(lambda v: sum(v["collapse"].values()))
    ok.append(line("⑤", f"崩れ {a} → {b}（{b - a:+d}、線 +30 まで）", b <= a + 30))
    g, p = ratio(both(lambda v: v["probe"]["real_gdp"])), ratio(both(lambda v: v["probe"]["population"]))
    ok.append(line("⑥", f"全部の国の実質 GDP {g:.4f}・人口 {p:.4f}（線 0.98 以上）", min(g, p) >= 0.98))
    mid = statistics.median(r[3]["probe"]["cpi_mean"] / r[2]["probe"]["cpi_mean"] for r in rows)
    ok.append(line("⑦", f"物価の比の中央値 {mid:.4f}（線 1.05 まで）", mid <= 1.05))
    a, b = both(lambda v: v["probe"]["starved"])
    ok.append(line("⑧", f"飢えで亡くなった人 {a} → {b}（線 1.1 倍まで。切が 0 なら 0）", b <= 1.1 * a))
    a, b = both(lambda v: events(v, "facility_bankrupt") + events(v, "facility_closed"))
    ok.append(line("⑨", f"倒産と閉鎖 {a} → {b}（{ratio((a, b)):.3f} 倍、線 1.1 倍まで）", b <= 1.1 * a))
    if cover:
        bonds = money("debt", PLANNED, END)
        a, b = (bonds[k] / gdp[k] + months[k] if gdp[k] else 0.0 for k in (0, 1))
        ok.append(line("⑩", f"計画経済の国の、国債と国営の商社の借りの和（181 ターン目から、1 か月の GDP の何か月分） {a:.2f} → {b:.2f}（線 +1.00 まで）", b <= a + 1.0))  # fmt: skip
    else:
        a, b = months
        ok.append(line("⑩", f"国営の商社の借り（181 ターン目から、1 か月の GDP の何か月分） {a:.2f} → {b:.2f}（線 +1.00 まで）", b <= a + 1.0))  # fmt: skip
    f = ratio(money("furloughed", PLANNED))
    a, b = both(lambda v: sum(q[1] for k, q in v["probe"]["jobless"].items() if k.startswith("planned")))
    ok.append(line("⑪", f"計画経済の国の、仕事を休ませている人 {f:.4f} 倍（線 1.25 まで）・失業率 20% 超の島×ターン {a} → {b}（線 1.25 倍まで。差が 50 に届かなければ見ない）", f <= 1.25 and (b <= 1.25 * a or b - a < 50)))  # fmt: skip
    print("判定:", "保留（そろっていない）" if not ready else "保留（切に、直す物が足りない）" if thin else "合格" if all(ok) else "不合格")  # fmt: skip

    # 読む時に添える所（ネオンの見直し #10371。合否には使わない）
    if f > 1.10:
        print(f"  ⑪ 仕事を休ませている人が {f:.3f} 倍で、1.10 倍を超えた: 線の内でも、わけを見てから決める")
    print("\n国営の商社の借り（1 か月の GDP の何か月分か。切 → 入。かっこの中は一番重い国）")
    for scene in LONG:
        use, cells = [r for r in rows if r[0] == scene], []
        for lo, hi in ((181, 400), (401, 500), (461, 500)):
            text = []
            for k in (2, 3):
                flows = [r[k]["flow"] for r in use]
                span = [str(s) for s in range(lo, hi + 1, 20)]
                owed, gdp = (sum(t.get(f"{x}|{s}", 0) for t in flows for s in span) for x in ("owed", "gdp"))
                top = max((t.get(f"top|{s}", 0) for t in flows for s in span), default=0)
                text.append(f"{owed / gdp if gdp else 0:.2f}（{top:.1f}）")
            cells.append(f"{lo}〜{hi}: {' → '.join(text)}")
        print(f"  {scene}:", "・".join(cells))

    # ネオンの見直し #10381 の 3 つ。どれも 1 か月の GDP で割った数で、かっこの中は一番大きい国
    print("\n国営の商社の手元のお金・中央銀行に預けた外貨・借り（1 か月の GDP の何か月分）と、国庫が埋めた残りの赤字（GDP の %）。切 → 入")
    for scene in FULL:
        use, cells = [r for r in rows if r[0] == scene], []
        for start, label in ((181, "181〜400" if scene in LONG else "181〜300"), (401, "401〜500")):
            if not use or (start == 401 and scene not in LONG):
                continue
            text = [countries([r[k] for r in use], start) for k in (2, 3)]
            for q, name in enumerate(("手元", "預け", "借り", "赤字%")):
                cells.append(f"{label} {name} {text[0][q]} → {text[1][q]}")
            cells.append(f"{label} 預けも借りも 1 か月分を超える国 {text[0][4]} → {text[1][4]}")
        if cells:
            print(f"  {scene}:", "・".join(cells))

    print("\n並べるだけ（入 ÷ 切。121 ターン目から終わりまでの和）")
    groups = (("50 島", [r for r in rows if r[0] in ("plan", "open", "independent", "none")]), ("12 島（戦争）", [r for r in rows if r[0] == "war"]), ("4 島", [r for r in rows if r[0] == "small"]))  # fmt: skip
    for title, use in groups:
        if not use:
            continue
        for who, label in ((PLANNED, "計画経済の国"), (OTHERS, "ほかの国")):
            cells = []
            for name in ("made", "gdp", *MONEY):
                pair = money(name, who, LATE, use)
                each = [ratio(money(name, who, LATE, [r])) for r in use if money(name, who, LATE, [r])[0]]
                se = statistics.stdev(each) / len(each) ** 0.5 if len(each) > 1 else 0.0
                cells.append(f"{name} {ratio(pair):.3f}±{se:.3f}")
            print(f"  {title} {label}:", "・".join(cells))
    print("\n国営の商社の出入り（1 国 1 か月、100 万。1〜180 ターン目 ／ 181 ターン目から。切 → 入）")
    for title, use in groups:
        if not use:
            continue
        cells = []
        for label in FLOW:
            text = []
            for lo, hi in ((1, 180), (181, 10**6)):
                now = []
                for k in (2, 3):
                    n = whole = 0
                    for r in use:
                        for key, x in r[k]["flow"].items():
                            name, start = key.split("|")
                            if lo <= int(start) <= hi:
                                n += x if name == "cells" else 0
                                whole += x if name == label else 0
                    now.append(f"{whole:.0f}" if label == "late" else f"{whole / max(1, n) / 1e6:.1f}")
                text.append("→".join(now))
            cells.append(f"{label} {'／'.join(text)}")
        print(f"  {title}:", "・".join(cells))
    for grp in ("planned", "other"):
        x, y = both(lambda v, g=grp: events(v, "facility_bankrupt", g))
        z, w = both(lambda v, g=grp: events(v, "facility_closed", g))
        c, d = both(lambda v, g=grp: sum(q["short"] for k, q in v["probe"]["power"].items() if k.startswith(g)))
        print(f"  {grp}: 倒産 {x} → {y}・閉鎖 {z} → {w}・停電 {c} → {d}")
    for r in rows:
        one = [r]
        a, b = both(lambda v: sum(v["collapse"].values()), one)
        fills = [part(v["cash"]["got"], None, PLANNED, LATE) / (part(v["cash"]["asked"], None, PLANNED, LATE) or 1) for v in r[2:4]]  # fmt: skip
        print(f"    {r[0]} 種 {r[1]}: 買えた割合 {fills[0]:.2f} → {fills[1]:.2f}・計画の GDP {ratio(money('gdp', PLANNED, LATE, one)):.3f}・家計 {ratio(money('households', PLANNED, LATE, one)):.3f}・輸出 {ratio(money('exports', PLANNED, LATE, one)):.2f}・輸入 {ratio(money('imports', PLANNED, LATE, one)):.2f}・ほかの国の GDP {ratio(money('gdp', OTHERS, LATE, one)):.3f}・崩れ {a} → {b}")  # fmt: skip
    return ready and not thin and all(ok)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
