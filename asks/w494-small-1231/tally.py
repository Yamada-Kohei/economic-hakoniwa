"""w494-cover の集計: 今ある作り手の使い残しだけで買いたい量を賄える財には、値段の合図で新しい施設を建てない形
（FM-110 `firms.entry_spare_covers_demand`、台帳 W-494）を、切（off）と入（on）で比べる。

python -I tally.py <結果の所>
"""

import collections
import json
import os
import statistics
import sys

FULL = {
    "small": range(281, 289),
    "none": range(281, 283),
    "independent": range(281, 283),
    "open": range(281, 283),
    "plan": range(281, 283),
}
LONG = ("plan", "open", "small")  # 500 ターンの場面。ほかは 300 ターン
SWITCHES = {"off": False, "on": True}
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
    gate, probe, more = (load(base, f"{name}.{x}") for x in ("json", "w444.json", "cover.json"))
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


def idle(v, late=120):
    """121 ターン目からの参入のうち、動き出して 13〜24 か月目の稼働率の平均が 1 割に届かないか、それまでに閉じた件数と、
    見られた件数。"""
    seen = bad = 0
    for e in v["s"]["entries"]:
        a = v["s"]["after"].get(str(e[2]))
        if e[0] <= late or a is None:
            continue
        if a[1] is None and a[3] is None:
            continue  # まだ 24 か月たっていない
        seen += 1
        bad += a[1] is None or a[1] < 0.1
    return bad, seen


def covered(v):
    return sum(e[6] == "covered" for e in v["s"]["entries"])


def judge(rows):
    ok = []
    a, b = both(rows, covered)
    c, d = both(rows, lambda v: idle(v)[0])
    n, m = both(rows, lambda v: idle(v)[1])
    ok.append(line("①", f"使い残しだけで足りるのに建った施設 {a} → {b}（線 1 割まで）・動き出して 2 年目の稼働率が 1 割に届かないか、それまでに閉じた参入 {c}/{n} → {d}/{m}（線 1.05 倍まで）", b <= 0.1 * a and d <= 1.05 * c))  # fmt: skip
    a, b = both(rows, lambda v: total(v["w"]["goods_depth"], "other", late=False))
    shared = sold_out(rows)
    c, d = (sum(shared[x][k] for x in HOME) for k in (0, 1))
    ok.append(line("②", f"計画経済でない国の、足りない割合の和 {a:,.0f} → {b:,.0f}（{ratio((a, b)):.3f} 倍、線 1.05 倍まで）・家計の買う財の 1 年続く売り切れ（両方の腕で作った財だけ）{c} → {d}（{ratio((c, d)):.3f} 倍、線 1.10 倍まで）", b <= 1.05 * a and d <= 1.1 * c))  # fmt: skip
    a, b = both(rows, lambda v: total(v["s"]["dark"], "other", take=lambda q: q[1]))
    c, d = both(rows, lambda v: total(v["w"]["power"], "other", take=lambda q: q["short"]))
    ok.append(line("③", f"計画経済でない国の、電気の足りない割合の和 {a:,.1f} → {b:,.1f}（{ratio((a, b)):.3f} 倍）・停電の島×ターン {c} → {d}（{ratio((c, d)):.3f} 倍、線はどちらも 1.05 倍まで）", b <= 1.05 * a and d <= 1.05 * c))  # fmt: skip
    n, m = both(rows, lambda v: total(v["w"]["jobless"], "other", take=lambda q: q[0]))
    a, b = both(rows, lambda v: total(v["w"]["jobless"], "other", take=lambda q: q[2]))
    c, d = both(rows, lambda v: total(v["w"]["jobless"], "other", take=lambda q: q[1]))
    rise = 100 * (b / m - a / n)
    ok.append(line("④", f"計画経済でない国の、失業率の平均 {100 * a / n:.2f} → {100 * b / m:.2f}%（{rise:+.2f} ポイント、線 +0.2 まで）・20% 超の島×ターン {c} → {d}（{ratio((c, d)):.3f} 倍、線 1.15 倍まで）", rise <= 0.2 and d <= 1.15 * c))  # fmt: skip
    a, b = both(rows, lambda v: sum(total(v["w"]["events"], e) for e in ("facility_bankrupt", "facility_closed")))  # fmt: skip
    ok.append(line("⑤", f"倒産と閉鎖 {a} → {b}（{ratio((a, b)):.3f} 倍、線 1.05 倍まで）", b <= 1.05 * a))  # fmt: skip
    g = ratio(both(rows, lambda v: v["w"]["real_gdp"]))
    p = ratio(both(rows, lambda v: v["w"]["population"]))
    mid = statistics.median(r[3]["w"]["cpi_mean"] / r[2]["w"]["cpi_mean"] for r in rows)
    ok.append(line("⑥", f"実質 GDP {g:.4f}・人口 {p:.4f}（線 0.98 以上）・物価の比の中央値 {mid:.4f}（線 1.05 まで）", min(g, p) >= 0.98 and mid <= 1.05))  # fmt: skip
    a, b = both(rows, lambda v: sum(v["gate"]["collapse"]["counts"].values()))
    ok.append(line("⑦", f"崩れ {a} → {b}（{b - a:+d}、線 +30 まで）", b <= a + 30))
    a, b = both(rows, lambda v: v["w"]["starved"])
    ok.append(line("⑧", f"飢えで亡くなった人 {a} → {b}（線 1.1 倍まで。切が 0 なら 0）", b <= 1.1 * a))  # fmt: skip
    return ok


def show(rows):
    """合否に使わない表。"""
    print("\n並べるだけ（切 → 入）")
    for k, arm in ((2, "切"), (3, "入")):
        kinds = collections.Counter(e[6] for r in rows for e in r[k]["s"]["entries"])
        plant = collections.Counter(e[3] for r in rows for e in r[k]["s"]["entries"] if e[6] == "covered").most_common(6)  # fmt: skip
        print(f"  民間の参入（店を除く、{arm}）: {dict(kinds)}・使い残しだけで足りるのに建った種類 {plant}")
        for word in ("covered", "price", "short", "other"):
            q = [r[k]["s"]["after"][str(e[2])] for r in rows for e in r[k]["s"]["entries"] if e[6] == word and str(e[2]) in r[k]["s"]["after"]]  # fmt: skip
            years = [[a[i] for a in q if a[i] is not None] for i in range(3)]
            print(f"    {word}: 稼働率の平均 1・2・3 年目 {[round(statistics.mean(y), 3) if y else None for y in years]}・3 年の内に閉じた {sum(a[2] is None and a[3] is not None for a in q)} / {len(q)}")  # fmt: skip
    for group in ("other", "planned"):
        goods = sorted({k.split("|")[0] for r in rows for v in r[2:4] for k in v["w"]["goods_depth"] if k.endswith("|" + group)})  # fmt: skip
        cells = []
        for good in goods:
            a, b = both(rows, lambda v, good=good: v["w"]["goods_depth"].get(f"{good}|{group}", 0))
            cells.append((a, f"{good} {a:,.0f} → {b:,.0f}（{ratio((a, b)):.2f}）"))
        print(f"  足りない割合の和 {group}: " + "・".join(t for _, t in sorted(cells, reverse=True)))
        print(f"  実質 GDP {group}（121 ターン目から）: {ratio(both(rows, lambda v: total(v['w']['real_gdp_by'], group))):.4f}")  # fmt: skip
    print("  1 年続く売り切れ（全部）:", {g: tuple(q) for g, q in sorted(sold_out(rows, False).items(), key=lambda x: -max(x[1])) if max(q) >= 3})  # fmt: skip
    for r in rows:
        x = [total(v["w"]["goods_depth"], "other", late=False) for v in r[2:4]]
        z = [total(v["w"]["jobless"], "other", take=lambda q: q[1]) for v in r[2:4]]
        w = [sum(v["gate"]["collapse"]["counts"].values()) for v in r[2:4]]
        e = [sum(total(v["w"]["events"], n) for n in ("facility_bankrupt", "facility_closed")) for v in r[2:4]]  # fmt: skip
        print(f"    {r[0]} 種 {r[1]}: 使い残しだけで足りるのに建った {covered(r[2])} → {covered(r[3])}・足りない割合 {ratio(x):.3f}・失業 20% 超 {z[0]} → {z[1]}・倒産と閉鎖 {e[0]} → {e[1]}・崩れ {w[0]} → {w[1]}・実質 GDP {r[3]['w']['real_gdp'] / r[2]['w']['real_gdp']:.3f}・物価 {r[3]['w']['cpi_mean'] / r[2]['w']['cpi_mean']:.3f}")  # fmt: skip


def main(base, prefix="w494c", scenes=FULL, turns_of=lambda s: 500 if s in LONG else 300, mid="-full"):
    found = {}
    for scene, seeds in scenes.items():
        for seed in seeds:
            arms = {a: view(base, f"{prefix}-{a}{mid}-{scene}-s{seed}") for a in SWITCHES}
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
    rows = [(*k, v["off"], v["on"]) for k, v in found.items()]
    ok = judge(rows)
    word = "保留（そろっていない）" if len(found) < want else "合格" if all(ok) else "不合格"
    print("判定（FM-110）:", word)
    show(rows)
    return 0 if word == "合格" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
