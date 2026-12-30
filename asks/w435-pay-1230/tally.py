"""w435-pay-1230 の集計: 技術者の賃金の直し（LB-52・FM-101）の、回す前に決めた線 11 本を読む（ネオン #10284・#10286）。

    python -I tally.py <結果の所（.json と .pay.json が平らに並ぶ）>
"""

import json
import os
import statistics
import sys

PLAN = {
    "plan": range(115, 123),
    "open": range(117, 121),
    "small": range(89, 97),
    "independent": range(127, 131),
    "none": range(37, 41),
    "war": range(43, 47),
}
PAIRS = [(s, n) for s, seeds in PLAN.items() for n in seeds]
CAP = [(s, n) for s, seeds in PLAN.items() for n in list(seeds)[: len(seeds) // 2]]
MID = range(41, 45)  # 途中から入にする命令の無い世界の種
FREE = ("market", "mixed")
LAYER = "engineers"


def load(base, name):
    paths = [os.path.join(base, f"{name}{x}") for x in (".json", ".pay.json")]
    if not all(os.path.exists(p) for p in paths):
        return None
    gate, pay = (json.load(open(p, encoding="utf-8")) for p in paths)
    want = [pay["arm"] != "off"] * 2 + [pay["arm"] == "all"]
    if list(pay["switches"].values())[:3] != want or not name.startswith(f"w435-{pay['arm']}-"):
        raise SystemExit(f"切り替えが腕と合わない: {name}")
    col = {c: i for i, c in enumerate(pay["columns"])}
    rows = pay["by_turn"]
    if len(rows) != pay["turns"]:
        raise SystemExit(f"ターンの数が足りない: {name} {len(rows)}")

    def last(column, turns):
        return sum(r[col[column]] for r in rows[-turns:]) / turns

    after = [r for r in rows if r[0] > pay["start"]]
    return pay | {
        "collapse": gate["collapse"]["counts"],
        "gdp": last("real_gdp", 24 if pay["start"] else 50),
        "people": last("population", 1),
        "cpi_end": last("cpi", 1),
        "mid_end": last("free_mid", 1),
        "dead": sum(r[col["starved"]] for r in after),
        "fed": [sum(r[col[c]] for r in after) for c in ("engineers", "underfed")],
    }


def total(view, table, i, regimes=FREE, match=None):
    """「…|体制|期間」の表の i 番目の数の、体制ごとの和。"""
    out = 0
    for key, cell in view[table].items():
        cells = key.split("|")
        if cells[-2] in regimes and (match is None or match(cells)):
            out += cell[i]
    return out


def show(rows, judge, mid=False):
    """rows は（切, 入）の組。線を読んで、全部内なら True。"""
    ok = []

    def both(f):
        return sum(f(a) for a, _ in rows), sum(f(b) for _, b in rows)

    def line(mark, text, good):
        ok.append(good)
        print(f"{mark} {'内' if good else '外'}  {text}" if judge else f"{mark} {text}")

    worse = "＋0.5 ポイントまで"
    fed = [[sum(r[i]["fed"][j] for r in rows) for j in (0, 1)] for i in (0, 1)]
    share = [100 * b / max(1, a) for a, b in fed]
    fed_text = f"技術者の層が 95% を食べられない島×ターン {share[0]:.2f}% → {share[1]:.2f}%（線 {worse}）"
    crash = both(lambda v: sum(v["collapse"].values()))
    gdp, people = (b / a for a, b in (both(lambda v, k=k: v[k]) for k in ("gdp", "people")))
    if mid:
        a, b = (statistics.mean(r[i]["mid_end"] for r in rows) for i in (0, 1))
        line("9", f"終わりの賃金の比（島の中央値の平均） {a:.2f} → {b:.2f}（線 切の半分）", b <= a / 2)
        line(
            "10",
            f"実質 GDP {gdp:.4f}（線 0.98）・崩れ {crash[0]} → {crash[1]}（線 +8 まで）",
            gdp >= 0.98 and crash[1] <= crash[0] + 8,
        )
        line("11", fed_text, share[1] <= share[0] + 0.5)
        print(f"   参考: 人口 {people:.4f}、種ごとの終わりの比", end=" ")
        print([(round(a["mid_end"], 1), round(b["mid_end"], 1)) for a, b in rows])
        return all(ok)
    five, twenty = (both(lambda v, i=i: total(v, "pay", i)) for i in (4, 6))
    line(
        "1",
        f"賃金の比 5 倍超 {five[0]} → {five[1]}（線 切の 5%）・20 倍超 {twenty[0]} → {twenty[1]}（線 0）",
        twenty[1] == 0 and five[1] <= 0.05 * five[0],
    )
    line("2", f"崩れ {crash[0]} → {crash[1]}（線 +60 まで）", crash[1] <= crash[0] + 60)
    line("3", f"実質 GDP {gdp:.4f}・人口 {people:.4f}（線 0.98 以上）", min(gdp, people) >= 0.98)
    cpi = statistics.median(b["cpi_end"] / a["cpi_end"] for a, b in rows)
    line("4", f"物価の比の中央値 {cpi:.4f}（線 1.05 まで）", cpi <= 1.05)
    a, b = both(lambda v: v["dead"])
    line("5", f"飢えで亡くなった人 {a:.0f} → {b:.0f}（線 1.1 倍まで）", b <= 1.1 * a)
    a, b = both(lambda v: total(v, "power", 1))
    line("6", f"計画経済でない島の停電 {a} → {b}（線 1.05 倍まで）", b <= 1.05 * a)
    a, b = both(lambda v: total(v, "jobless", 1))
    line("7", f"計画経済でない島の失業率 20% 超 {a} → {b}（線 1.25 倍まで）", b <= 1.25 * a)
    line("8", fed_text, share[1] <= share[0] + 0.5)
    return all(ok)


def extras(rows):
    """線にせず並べる物（計画経済でない島。切 → 入）。"""

    def both(f):
        return sum(f(a) for a, _ in rows), sum(f(b) for _, b in rows)

    def out(text, f, form="{:.0f}"):
        a, b = both(f)
        print(f"  {text}: {form.format(a)} → {form.format(b)}")

    def mean(text, table, i, form="{:.2f}"):
        cells = [[sum(total(r[j], table, k) for r in rows) for k in (0, i)] for j in (0, 1)]
        print(f"  {text}: " + " → ".join(form.format(c[1] / max(1, c[0])) for c in cells))

    for kind in sorted({k for r in rows for v in r for k in v["collapse"]}):
        a, b = both(lambda v, k=kind: v["collapse"].get(k, 0))
        if a or b:
            print(f"  崩れ {kind}: {a} → {b}")
    plants = {k.split("|")[0] for r in rows for v in r for k in v["plants"]}
    entry = ("private_entry", "private_entry_small", "private_growth")
    out(
        "発電所の参入と建て増し",
        lambda v: total(v, "events", 0, match=lambda c: c[0] in entry and c[1] in plants),
    )
    out("民営の参入と建て増し", lambda v: total(v, "events", 0, match=lambda c: c[0] in entry))
    out("施設の倒産", lambda v: total(v, "events", 0, match=lambda c: c[0] == "facility_bankrupt"))
    out("技術者の席のある施設が建った数", lambda v: total(v, "built", 0))
    out("  うち 36 ターン以内の倒産", lambda v: total(v, "young", 0))
    out("国営の施設の赤字（実質、億）", lambda v: total(v, "state_loss", 0) / 1e8, "{:.1f}")
    a, b = ([sum(total(r[j], "seats", k) for r in rows) for k in (0, 1)] for j in (0, 1))
    print(f"  技術者の席の埋まった割合: {a[1] / max(1, a[0]):.3f} → {b[1] / max(1, b[0]):.3f}")
    a, b = ([sum(total(r[j], "pool", k) for r in rows) for k in (0, 1, 2)] for j in (0, 1))
    print(f"  技術者の人数（島×ターンの和）・育った人・引退した人: {a} → {b}")
    names = ("人数", "預金（食べ物の月数）", "幸福度", "食事の質", "消費財", "衣料", "し好品", "実質の所得")
    for i, name in enumerate(names, 1):
        mean(f"技術者の家計の{name}", "home", i)
    for layer in ("general", "engineers", "jobless", "owners"):
        cells = [
            [sum(total(r[j], "layers", k, match=lambda c, n=layer: c[0] == n) for r in rows) for k in (0, 1)]
            for j in (0, 1)
        ]
        text = " → ".join(f"{100 * c[1] / max(1, c[0]):.2f}%" for c in cells)
        print(f"  {layer} の層が 95% を食べられない島×ターン: {text}")


def scenes(rows_by):
    print("  場面ごと（実質 GDP の比・5 倍超・停電・崩れ）")
    for scene, rows in rows_by.items():
        if not rows:
            continue
        gdp = sum(b["gdp"] for _, b in rows) / sum(a["gdp"] for a, _ in rows)
        n = [
            [sum(f(r[i]) for r in rows) for i in (0, 1)]
            for f in (
                lambda v: total(v, "pay", 4),
                lambda v: total(v, "power", 1),
                lambda v: sum(v["collapse"].values()),
            )
        ]
        print(f"    {scene:12} {len(rows)} 組  {gdp:.4f}  " + "  ".join(f"{a} → {b}" for a, b in n))


def main(base):
    verdict = []
    for title, arm, pairs, judge in (
        ("## ふつうの世界: 切 → ①②③（判定）", "all", PAIRS, True),
        ("## ふつうの世界: 切 → ①②（参考）", "cap", CAP, False),
    ):
        by = {}
        for scene, seed in pairs:
            off, on = (load(base, f"w435-{x}-full-{scene}-s{seed}") for x in ("off", arm))
            if off and on and off["turns"] == on["turns"]:
                by.setdefault(scene, []).append((off, on))
        rows = [r for part in by.values() for r in part]
        print(f"\n{title}  {len(rows)} / {len(pairs)} 組")
        if rows:
            good = show(rows, judge)
            extras(rows)
            scenes(by)
            verdict += [good and len(rows) == len(pairs)] if judge else []
    rows = [(load(base, f"w435-off-mid-s{n}"), load(base, f"w435-all-mid-s{n}")) for n in MID]
    rows = [r for r in rows if all(r)]
    print(f"\n## 途中から入にする世界（命令なし 24 島、264 ターン目から 120 ターン）  {len(rows)} / {len(MID)} 組")
    if rows:
        verdict.append(show(rows, True, mid=True) and len(rows) == len(MID))
        extras(rows)
    done = len(verdict) == 2
    print("\n判定:", "保留（そろっていない）" if not done else "合格" if all(verdict) else "不合格か、そろっていない")
    return 0 if done and all(verdict) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
