"""w390-judge の 2 回目の集計: 民営の機械化などの工事を、今の売れ行きで審査し、機械は使う分だけそろえ、値段が下がっても
返せる時だけ貸す形（FM-99・FM-104・BK-60、3 つで 1 組）を、切（off）と入（on）で比べる。

python -I tally.py <結果の所>
"""

import collections
import json
import math
import os
import statistics as st
import sys

FULL = {
    "plan": range(261, 269),
    "small": range(263, 271),
    "open": range(261, 265),
    "independent": range(261, 265),
    "none": range(261, 265),
    "war": range(261, 265),
}
LONG = ("plan", "open", "small")  # 500 ターンの場面。ほかは 300 ターン
SWITCHES = {"off": (False, False, 0), "on": (True, True, 0.3)}
NAMES = ("firms.grade_expected_sales", "firms.grade_by_use", "loans.grade_price_drop")
LATE, HELD = "うち工事の借入の延滞", "36 ターン持った"


def load(base, name):
    path = os.path.join(base, name)
    if not os.path.exists(path):
        path = os.path.join(base, name.split(".")[0], name)  # 走りごとの所に分かれた形
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def view(base, name):
    x, d, g = (load(base, f"{name}.{e}") for e in ("json", "dig.json", "grade.json"))
    return None if None in (x, d, g) else (x, d, g)


def grade(runs):
    """1 回目（read_1230.py）と同じ数え方。runs = [(場面, 終わりのターン, (json, dig, grade)), …]"""
    n = collections.Counter()
    kinds = collections.defaultdict(collections.Counter)
    work, made = collections.Counter(), collections.Counter()
    price, parts = collections.defaultdict(list), collections.defaultdict(list)
    first, machines = [], collections.defaultdict(lambda: [0, 0, 0, 0])
    for _, end, (_, _, g) in runs:
        done, new, fail = (collections.defaultdict(k) for k in (list, set, list))
        for _t, i, f, k, _gr, _sum, ids, part in g["starts"]:
            n["着工"] += 1
            kinds[k]["着工"] += 1
            new[i, f] |= set(ids)
            parts[k].append(part)
        for t, i, f, k, _gr, share in g["done"]:
            n["完成"] += 1
            kinds[k]["完成"] += 1
            done[i, f].append((t, k))
            if share is not None:
                first.append(share)
        for t, i, f, _k, _gr, _own, _closing, loans in g["failed"]:
            fail[i, f].append((t, loans))
            n["4 業種の倒産"] += 1
        for key, rows in done.items():
            for t, k in rows:
                near = [q for q in fail[key] if 0 < q[0] - t <= 36]
                late = any(x[0] in new[key] and x[2] >= 3 for q in near for x in q[1])
                if t + 36 <= end:
                    n["完成（36 ターン見られる分）"] += 1
                    n[HELD] += not near
                    kinds[k][HELD] += not near
                n["36 ターンの内に倒産"] += bool(near)
                n[LATE] += late
                kinds[k][LATE] += late
        for key, q in g["refused"].items():
            n["断り: " + key.split("|")[2]] += q
        for key, r in g["blocks"].items():
            kind, block = key.split("|")
            if int(block) == end - 50:
                work[kind] += r[3]
                made[kind] += r[4]
        for key, r in g["machines"].items():
            kind, block = key.split("|")
            if int(block) == end - 50:
                machines[kind] = [a + b for a, b in zip(machines[kind], r, strict=True)]
        for key, r in g["prices"].items():
            if r[0]:
                price[key.split("|")[0]].append(r)
    return {
        "n": n,
        "kinds": kinds,
        "work": work,
        "made": made,
        "per": sum(made.values()) / max(1, sum(work.values())),
        "price": {k: sum(r[1] for r in q) / sum(r[0] for r in q) for k, q in price.items()},
        "parts": parts,
        "first": first,
        "machines": machines,
    }


def line(mark, text, ok):
    print(f"{mark} {'内' if ok else '外'}  {text}")
    return ok


def times(a, b):
    return b / a if a else float("nan")


def judge(off, on, a, b):
    ok = []
    x, y = a["n"][LATE], b["n"][LATE]
    ok.append(line("①", f"完成から 36 ターンの内の、工事の借入の延滞による倒産 {x} → {y}（線 切の半分以下）", 2 * y <= x))  # fmt: skip
    r = times(a["per"], b["per"])
    ok.append(line("②", f"4 業種の働き手 1 人あたりの産出（初めの値段、最後の 50 ターン）{r:.4f} 倍（線 0.98 以上）", r >= 0.98))  # fmt: skip
    ratio = {k: b["price"][k] / a["price"][k] for k in a["price"] if k in b["price"]}
    worst = max(ratio, key=ratio.get)
    ok.append(line("③", f"4 業種の財の値段、一番上がった {worst} {ratio[worst]:.4f} 倍（線 どれも 1.05 まで）{ {k: round(q, 4) for k, q in ratio.items()} }", ratio[worst] <= 1.05))  # fmt: skip
    x, y = (sum(sum(v[0]["collapse"]["counts"].values()) for v in s) for s in (off, on))
    ok.append(line("④", f"崩れ {x} → {y}（{y - x:+d}、線 +60 まで）", y <= x + 60))
    g, p = (times(*(sum(v[1][k] for v in s) for s in (off, on))) for k in ("real_gdp", "population"))
    ok.append(line("⑤", f"実質 GDP（最後の 50 ターン）{g:.4f}・人口 {p:.4f}（線 0.98 以上）", min(g, p) >= 0.98))  # fmt: skip
    mid = st.median(y[1]["cpi_mean"] / x[1]["cpi_mean"] for x, y in zip(off, on, strict=True))
    ok.append(line("⑥", f"物価指数の比の中央値 {mid:.4f}（線 1.05 まで）", mid <= 1.05))
    x, y = a["n"][HELD], b["n"][HELD]
    ok.append(line("⑦", f"完成してから 36 ターン持った数 {x} → {y}（{times(x, y):.3f} 倍、線 0.80 以上）", y >= 0.8 * x))  # fmt: skip
    return ok


def spread(q):
    if len(q) < 2:
        return str(q)
    low, mid, high = st.quantiles(q, n=4)
    return f"四分位 {low:.0f}・{mid:.0f}・{high:.0f}、全量 {sum(x >= 1000 for x in q) / len(q):.0%}（{len(q)} 件）"


def show(keys, off, on, a, b):
    """合否に使わない表（ネオン #10470 の 3）。"""
    print("\n並べるだけ（切 → 入）")
    for k in sorted(set(a["n"]) | set(b["n"])):
        print(f"  {k}: {a['n'][k]} → {b['n'][k]}")
    x, y = sum(a["made"].values()), sum(b["made"].values())
    print(f"  4 業種の作った量（初めの値段、最後の 50 ターン）{times(x, y):.4f} 倍")
    for k in sorted(set(a["work"]) | set(b["work"])):
        per = times(a["made"][k] / max(1, a["work"][k]), b["made"][k] / max(1, b["work"][k]))
        cells = "・".join(f"{w} {a['kinds'][k][w]} → {b['kinds'][k][w]}" for w in ("着工", "完成", LATE, HELD))  # fmt: skip
        print(f"  {k}: {cells}・作った量 {times(a['made'][k], b['made'][k]):.3f} 倍・1 人あたり {per:.3f} 倍")  # fmt: skip
        print(f"    着工の時の機械の割合（1000 が全量）: {spread(a['parts'][k])} → {spread(b['parts'][k])}")  # fmt: skip
        for word, s in (("切", a), ("入", b)):
            n, share, low, mixed = s["machines"][k]
            if n:
                print(f"    最後の 50 ターンの機械（{word}）: 平均 {share / n / 10:.1f}%・95% に届かない {low / n:.1%}・手作業の混じる {mixed / n:.1%}（{n} 施設×ターン）")  # fmt: skip
    print(f"  完成した月の機械の割合: {spread(a['first'])} → {spread(b['first'])}")
    for word, f in (
        ("倒産と閉鎖", lambda v: sum(v[1]["log_kinds"].get(k, 0) for k in ("facility_bankrupt", "facility_closed"))),  # fmt: skip
        ("飢えで亡くなった人", lambda v: v[1]["starved"]),
        ("失業率 20% 超（市場経済の島×ターン）", lambda v: sum(q[1] for k, q in v[1]["jobless"].items() if k.startswith("market|"))),  # fmt: skip
        ("停電（市場経済の島×ターン）", lambda v: v[1]["power"].get("market|all", {}).get("cap_short", 0)),  # fmt: skip
    ):
        x, y = [f(v) for v in off], [f(v) for v in on]
        d = [q - p for p, q in zip(x, y, strict=True)]
        se = st.stdev(d) * math.sqrt(len(d)) if len(d) > 1 else 0
        print(f"  {word}: {sum(x):,} → {sum(y):,}（{times(sum(x), sum(y)):.3f} 倍、差 {sum(d):+,} ± {se:,.0f}）")  # fmt: skip
    r = [y[1]["real_gdp"] / x[1]["real_gdp"] for x, y in zip(off, on, strict=True)]
    if len(r) > 1:
        print(f"  組ごとの実質 GDP の比: 平均 {st.mean(r):.4f} ± {st.stdev(r) / math.sqrt(len(r)):.4f}")  # fmt: skip
    print("  組ごと:", {f"{k[0]}{k[1]}": round(q, 3) for k, q in zip(keys, r, strict=True)})


def main(base, prefix="w390j", scenes=FULL, turns_of=lambda s: 500 if s in LONG else 300):
    found = {}
    for scene, seeds in scenes.items():
        for seed in seeds:
            arms = {a: view(base, f"{prefix}-{a}-{scene}-s{seed}") for a in SWITCHES}
            if any(v is None or v[1]["by_turn"][-1][0] != turns_of(scene) for v in arms.values()):
                print("そろっていない:", scene, seed, {a: v is not None for a, v in arms.items()})
                continue
            for a, v in arms.items():
                if tuple(v[2]["switches"][k] for k in NAMES) != SWITCHES[a]:
                    raise SystemExit(f"切り替えの向きが違う: {scene} {seed} {a}")
            found[scene, seed] = arms
    want = sum(len(s) for s in scenes.values())
    print(f"そろった組 {len(found)} / {want}")
    if not found:
        return 1
    off, on = ([v[a] for v in found.values()] for a in SWITCHES)
    a, b = (grade([(k[0], turns_of(k[0]), v) for k, v in zip(found, s, strict=True)]) for s in (off, on))  # fmt: skip
    ok = judge(off, on, a, b)
    word = "保留（そろっていない）" if len(found) < want else "合格" if all(ok) else "不合格"
    print("判定（FM-99・FM-104・BK-60 を 1 組で）:", word)
    show(list(found), off, on, a, b)
    return 0 if word == "合格" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
