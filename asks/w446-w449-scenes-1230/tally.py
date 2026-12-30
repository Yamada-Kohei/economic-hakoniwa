"""scene_probe.py の出力を、README に先に書いた決まりのとおりに読む。
使い方: python -I tally.py <結果の所>...（poor-off-s1.json と poor-off-s1.scene.json などを名前で拾う）"""

import collections
import json
import os
import re
import statistics as st
import sys

R = collections.defaultdict(dict)
for root in sys.argv[1:]:
    for base, _, files in os.walk(root):
        for f in files:
            m = re.match(r"(?:.*-)?(poor47|poor|stall)-(off|on)-s(\d+)\.scene\.json$", f)
            path = os.path.join(base, f[: -len(".scene.json")] + ".json")
            if m and os.path.exists(path):
                with open(os.path.join(base, f), encoding="utf-8") as a, open(path, encoding="utf-8") as b:
                    R[m[1], m[2]][int(m[3])] = (json.load(a), json.load(b))


def col(run, name, last=None, first=0):
    """by_turn の列。last なら終わりの last ターン、first ならそのターンの後だけ。"""
    k = run[0]["columns"].index(name)
    rows = [r for r in run[0]["by_turn"] if r[0] > first]
    return [r[k] for r in (rows[-last:] if last else rows)]


def total(runs, f):
    return sum(f(r) for r in runs)


def ratio(a, b):
    return b / a if a else (1.0 if not b else float("inf"))


def line(name, a, b, rule, ok):
    print(f"| {name} | {a} | {b} | {rule} | {'内' if ok else '**外**'} |")


def head(title, seeds):
    print(f"\n## {title}（種 {', '.join(map(str, seeds))}）\n")
    print("| 物 | 切 | 入 | 線 | 答え |\n|---|---|---|---|---|")


def collapses(run):
    return sum(run[1]["collapse"]["counts"].values())


def kinds(runs):
    c = collections.Counter()
    for r in runs:
        c.update(r[1]["collapse"]["counts"])
    return dict(sorted(c.items()))


def mean_of(runs, name, by="islands", last=None, first=0):
    top = sum(sum(col(r, name, last, first)) for r in runs)
    low = sum(sum(col(r, by, last, first)) for r in runs)
    return top / low if low else 0.0


def pairs(scene):
    seeds = sorted(set(R[scene, "off"]) & set(R[scene, "on"]))
    return seeds, [R[scene, "off"][s] for s in seeds], [R[scene, "on"][s] for s in seeds]


def poor(scene, title):
    seeds, A, B = pairs(scene)
    if not seeds:
        return
    head(title, seeds)

    def short(run, why=None):
        return sum(h[3] == why or why is None for h in run[0]["hungry"])

    a, b = (total(X, lambda r: short(r, "money")) for X in (A, B))
    line("⑤ お金が足りなくて失業者が 95% を食べられなかった島×月", a, b, "切の 0.2 倍まで", b <= 0.2 * a)
    g, p = (ratio(*(sum(sum(col(r, k, 50)) for r in X) for X in (A, B))) for k in ("gdp", "population"))
    line("⑥ 実質 GDP（終わりの 50 ターン）", 1, round(g, 4), "0.98 倍以上", g >= 0.98)
    line("⑥ 人口（同）", 1, round(p, 4), "0.98 倍以上", p >= 0.98)
    a, b = total(A, collapses), total(B, collapses)
    line("⑦ 崩れ", a, b, "+8 件まで", b <= a + 8)
    print("\n参考（切 → 入）")
    print("- 崩れの種類:", kinds(A), "→", kinds(B))
    for why in ("money", "goods", "outbid", "none"):
        print(f"- 95% 未満のわけ {why}:", total(A, lambda r: short(r, why)), "→", total(B, lambda r: short(r, why)))
    f = lambda r: sum(h[8] is not None and h[8] >= 1.1 for h in r[0]["hungry"])  # noqa: E731
    print("- 貯金が食費の 1.1 か月分以上あるのに 95% 未満:", total(A, f), "→", total(B, f))
    for layer in ("jobless", "general", "engineers", "owners"):
        q = [[sum(r[0]["layers"].get(layer, [0, 0])[k] for r in X) for k in (1, 0)] for X in (A, B)]
        print(f"- {layer} の 95% 未満 ／ 島×月: {q[0][0]}/{q[0][1]} → {q[1][0]}/{q[1][1]}")
    for name, title, times in (
        ("unemployment", "失業率（島の平均、%）", 100), ("jobless_over20", "失業率 20% 超の島の割合（%）", 100),
        ("village", "村で自給する人（島あたり）", 1), ("fled", "村へ逃れた人（島×月あたり）", 1), ("employed", "働いている人（島あたり）", 1),
        ("starved", "飢えで亡くなった人（島×月あたり）", 1), ("happiness", "幸福度", 1), ("happy_jobs", "うち仕事の点", 1),
        ("happy_food", "うち食べ物の点", 1), ("happy_food_quality", "うち食事の質の点", 1), ("happy_hunger", "うち飢えの点", 1),
        ("politics", "支持", 1), ("cpi", "物価", 1),
    ):  # fmt: skip
        x, y = (times * mean_of(X, name, first=24) for X in (A, B))
        print(f"- {title}: {x:.4g} → {y:.4g}")
    x, y = (mean_of(X, "savings_months", "savings_n", last=50) for X in (A, B))
    print(f"- 失業者の貯金（食べ物の月数、終わりの 50 ターン）: {x:.1f} → {y:.1f}")
    print("- 種ごとの ⑤:", {s: (short(a, "money"), short(b, "money")) for s, a, b in zip(seeds, A, B)})
    print("- 種ごとの実質 GDP の比:", {s: round(ratio(sum(col(a, "gdp", 50)), sum(col(b, "gdp", 50))), 3) for s, a, b in zip(seeds, A, B)})


def stall():
    seeds, A, B = pairs("stall")
    if not seeds:
        return
    head("W-449 止まる場面（FX-124 ＋ FX-125）", seeds)
    join = A[0][0]["join"]

    def stopped(run, at):
        return sum(n == 0 for n, _, _ in run[0]["traders"][str(at)].values())

    a, b = (total(X, lambda r: stopped(r, join)) for X in (A, B))
    line(f"⑥ {join} ターン目に、動いている商社の無い島", a, b, "切の 0.1 倍まで", b <= 0.1 * a)

    def share(run):
        return next((n, m) for t, n, m in run[0]["trading"] if t == join + 24)

    q = [[sum(share(r)[k] for r in X) for k in (0, 1)] for X in (A, B)]
    line("⑦ 入って 24 ターン目に貿易のある島", f"{q[0][0]}/{q[0][1]}", f"{q[1][0]}/{q[1][1]}", "9 割以上", q[1][0] >= 0.9 * q[1][1])
    n = [[len(r[0]["busts"]) for r in X] for X in (A, B)]
    late = [[sum(t > join for t, *_ in r[0]["busts"]) for r in X] for X in (A, B)]
    line("⑧ 入った後の 60 ターンの商社の倒産（1 世界の平均）", st.mean(late[0]), st.mean(late[1]), "4 件まで", st.mean(late[1]) <= 4)
    print("\n参考（切 → 入）")
    print("- 商社の倒産、世界ごと（入った後）:", dict(zip(seeds, zip(*late))), "／初めから全部:", dict(zip(seeds, zip(*n))))
    for title, X in (("切", A), ("入", B)):
        c = collections.Counter((s, i, tuple(at)) for s, r in zip(seeds, X) for _, i, at in r[0]["refunds"])
        print(f"- 元手の出し直し（{title}）: {sum(c.values())} 回、商社 {len(c)} 社、同じ商社で一番多い回数 {max(c.values(), default=0)}、3 回以上 {sum(k >= 3 for k in c.values())} 社")
    print("- 返済の遅れている商社×月（入った後）:", total(A, lambda r: r[0]["arrears"]), "→", total(B, lambda r: r[0]["arrears"]))
    print("- 崩れ:", total(A, collapses), "→", total(B, collapses), kinds(A), "→", kinds(B))
    for name in ("gdp", "population"):
        for title, kw in (("入る前の 50 ターン", None), ("終わりの 50 ターン", 50)):
            f = (lambda r: sum(col(r, name)[join - 50 : join])) if kw is None else (lambda r: sum(col(r, name, 50)))
            print(f"- {'実質 GDP' if name == 'gdp' else '人口'}の比（{title}）: {ratio(total(A, f), total(B, f)):.4f}")
    for name, title, times in (("cpi", "物価", 1), ("unemployment", "失業率（%）", 100), ("happiness", "幸福度", 1), ("dark", "停電の島の割合（%）", 100), ("starved", "飢えで亡くなった人（島×月あたり）", 1)):
        x, y = (times * mean_of(X, name, first=join) for X in (A, B))
        print(f"- {title}（入った後）: {x:.4g} → {y:.4g}")
    print("- 貿易のある島の割合（入ってから 6・12・24・36・48・60 ターン目）:", [
        tuple(round(sum(next(n for t, n, _ in r[0]["trading"] if t == join + k) for r in X) / sum(next(m for t, _, m in r[0]["trading"] if t == join + k) for r in X), 3) for X in (A, B))
        for k in (6, 12, 24, 36, 48, 60) if join + k <= A[0][0]["by_turn"][-1][0]
    ])  # fmt: skip


poor("poor", "W-446 失業手当の無い世界（LB-53）")
poor("poor47", "W-446 失業手当の無い世界、家計の電気の段の注文（LB-47）も入")
stall()
for key in [(s, a) for s in ("poor", "poor47", "stall") for a in ("off", "on")]:
    missing = sorted(set(range(1, 9)) - set(R[key]))
    if missing:
        print("足りない:", *key, missing)
