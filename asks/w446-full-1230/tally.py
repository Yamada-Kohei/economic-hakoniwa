"""w446-judge の集計: 貯金で食べる家計（LB-53）と、貯金の尽きた失業者が村へ帰る形（PO-75）を、README に先に書いた線で読む。

    python -I tally.py <この測りの結果の所> <w444-planned-1230 の結果の所>

困る場面（poor・poor47、種 9〜16）は 1 つ目の所だけで読める。ふつうの世界 16 組は、切の腕を 2 つ目の所から読む。"""

import collections
import json
import os
import re
import statistics as st
import sys

SEEDS = range(9, 17)
PLAN = {
    "plan": range(107, 111),
    "open": range(113, 115),
    "small": range(81, 85),
    "independent": range(123, 125),
    "none": range(33, 35),
    "war": range(39, 41),
}
PAIRS = [(s, n) for s, seeds in PLAN.items() for n in seeds]
SWITCHES = ("household.food_from_savings", "population.jobless_go_home")


def load(path):
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def ratio(a, b):
    return b / a if a else (1.0 if not b else float("inf"))


# ---- 困る場面 ----
def scenes(base):
    out = collections.defaultdict(dict)
    for f in sorted(os.listdir(base)):
        m = re.match(r"(poor47|poor)-(off|on)-s(\d+)\.scene\.json$", f)
        if not m:
            continue
        scene = load(os.path.join(base, f))
        gate = load(os.path.join(base, f[: -len(".scene.json")] + ".json"))
        if gate is None:
            continue
        want = m[2] == "on"
        sw = scene["switches"]
        if any(sw[k] is not want for k in SWITCHES) or sw["power.household_curve"] is not (m[1] == "poor47"):
            raise SystemExit(f"切り替えの値が腕と違う: {f} {sw}")
        if scene["turns"] != 300 or scene["islands"] != 24 or scene["by_turn"][-1][0] != 300:
            raise SystemExit(f"長さか島の数が違う: {f}")
        out[m[1], m[2]][int(m[3])] = (scene, gate)
    return out


def col(run, name, last=None, first=0):
    k = run[0]["columns"].index(name)
    rows = [r for r in run[0]["by_turn"] if r[0] > first]
    return [r[k] for r in (rows[-last:] if last else rows)]


def collapses(run):
    return sum(run[1]["collapse"]["counts"].values())


def kinds(runs):
    c = collections.Counter()
    for r in runs:
        c.update({k: n for k, n in r[1]["collapse"]["counts"].items() if n})
    return dict(sorted(c.items()))


def mean_of(runs, name, by="islands", last=None, first=0):
    top = sum(sum(col(r, name, last, first)) for r in runs)
    low = sum(sum(col(r, by, last, first)) for r in runs)
    return top / low if low else 0.0


def poor(R, scene, title):
    seeds = sorted(set(R[scene, "off"]) & set(R[scene, "on"]) & set(SEEDS))
    if not seeds:
        print(f"\n## {title}: 結果なし")
        return None
    A, B = ([R[scene, arm][s] for s in seeds] for arm in ("off", "on"))

    def total(X, f):
        return sum(f(r) for r in X)

    def short(run, why=None):
        return sum(h[3] == why or why is None for h in run[0]["hungry"])

    print(f"\n## {title}（種 {', '.join(map(str, seeds))}）\n\n| 物 | 切 | 入 | 線 | 答え |\n|---|---|---|---|---|")
    ok = []

    def line(name, a, b, rule, good):
        ok.append(good)
        print(f"| {name} | {a} | {b} | {rule} | {'内' if good else '**外**'} |")

    a, b = (total(X, lambda r: short(r, "money")) for X in (A, B))
    line("⑤ お金が足りなくて失業者が 95% を食べられなかった島×月", a, b, "切の 0.2 倍まで", b <= 0.2 * a)
    g, p = (ratio(*(sum(sum(col(r, k, 50)) for r in X) for X in (A, B))) for k in ("gdp", "population"))
    line("⑥ 実質 GDP（終わりの 50 ターン）", 1, round(g, 4), "0.98 倍以上", g >= 0.98)
    line("⑥ 人口（同）", 1, round(p, 4), "0.98 倍以上", p >= 0.98)
    a, b = total(A, collapses), total(B, collapses)
    line("⑦ 崩れ", a, b, "+8 件まで", b <= a + 8)
    whole = len(seeds) == len(SEEDS)
    print("答え:", "保留（8 組そろっていない）" if not whole else "3 本とも内" if all(ok) else "外れあり")
    print("\n参考（切 → 入）")
    print("- 崩れの種類:", kinds(A), "→", kinds(B))
    for why in ("money", "goods", "outbid", "none"):
        x, y = (total(X, lambda r, why=why: short(r, why)) for X in (A, B))
        print(f"- 95% 未満のわけ {why}: {x} → {y}")
    x, y = (total(X, lambda r: sum(h[8] is not None and h[8] >= 1.1 for h in r[0]["hungry"])) for X in (A, B))
    print(f"- 貯金が食費の 1.1 か月分以上あるのに 95% 未満: {x} → {y}")
    for layer in ("jobless", "general", "engineers", "owners"):
        q = [[sum(r[0]["layers"].get(layer, [0, 0])[k] for r in X) for k in (1, 0)] for X in (A, B)]
        print(f"- {layer} の 95% 未満 ／ 島×月: {q[0][0]}/{q[0][1]} → {q[1][0]}/{q[1][1]}")
    for name, text, times in (
        ("unemployment", "失業率（島の平均、%）", 100),
        ("jobless_over20", "失業率 20% 超の島の割合（%）", 100),
        ("village", "村で自給する人（島あたり）", 1),
        ("fled", "飢えて村へ逃れた人（島×月あたり）", 1),
        ("went_home", "貯金が尽きて村へ帰った人（島×月あたり）", 1),
        ("returned", "町へ戻った人（島×月あたり）", 1),
        ("employed", "働いている人（島あたり）", 1),
        ("starved", "飢えで亡くなった人（島×月あたり）", 1),
        ("happiness", "幸福度", 1),
        ("happy_jobs", "うち仕事の点", 1),
        ("happy_food", "うち食べ物の点", 1),
        ("happy_food_quality", "うち食事の質の点", 1),
        ("happy_hunger", "うち飢えの点", 1),
        ("politics", "支持", 1),
        ("riot_halted", "暴動で止まった施設（島×月あたり）", 1),
        ("support_paid", "家族の支え合いの額（島×月あたり、初めの物価）", 1),
        ("cpi", "物価", 1),
    ):
        x, y = (times * mean_of(X, name, first=24) for X in (A, B))
        print(f"- {text}: {x:.4g} → {y:.4g}")
    x, y = (mean_of(X, "savings_months", "savings_n", last=50) for X in (A, B))
    print(f"- 失業者の貯金（食べ物の月数、終わりの 50 ターン）: {x:.1f} → {y:.1f}")
    print("- 種ごとの ⑤:", {s: (short(a, "money"), short(b, "money")) for s, a, b in zip(seeds, A, B, strict=True)})
    each = {
        s: round(ratio(sum(col(a, "gdp", 50)), sum(col(b, "gdp", 50))), 3) for s, a, b in zip(seeds, A, B, strict=True)
    }
    print("- 種ごとの実質 GDP の比:", each)
    return whole and all(ok)


# ---- ふつうの世界 ----
def total(table, *parts):
    """「a|b|c」の表の、部分が parts と合う数の和（None はどれでも）。"""
    out = 0
    for key, value in table.items():
        cells = key.split("|")
        if all(p is None or c == p for p, c in zip(parts, cells, strict=False)):
            out += value
    return out


def view(base, name):
    gate, probe = (load(os.path.join(base, f"{name}{x}")) for x in (".json", ".w444.json"))
    if gate is None or probe is None:
        return None
    power, jobless = {g: [0, 0] for g in ("other", "planned")}, [0, 0]
    for key, row in probe["power"].items():
        g = key.split("|")[0]
        power[g][0] += row["cells"]
        power[g][1] += row["short"]
    for key, row in probe["jobless"].items():
        if key.startswith("other"):
            jobless[0] += row[0]
            jobless[1] += row[1]
    return {
        "turns": probe["turns"],
        "collapse": gate["collapse"]["counts"],
        "gdp": probe["real_gdp"],
        "people": probe["population"],
        "cpi": probe["cpi_mean"],
        "starved": probe["starved"],
        "power": power,
        "jobless": jobless,
        "busts": total(probe["events"], "facility_bankrupt", None, "other"),
        "closed": total(probe["events"], "facility_closed", None, "other"),
        "underfed": total(probe["underfed"], "other"),
        "switch": probe["switch"],
    }


def ordinary(on_dir, off_dir):
    rows = []
    for scene, seed in PAIRS:
        off, on = view(off_dir, f"w444-off-full-{scene}-s{seed}"), view(on_dir, f"w446-on-full-{scene}-s{seed}")
        if off is None or on is None or off["turns"] != on["turns"]:
            print("そろっていない:", scene, seed, "切", off and off["turns"], "入", on and on["turns"])
            continue
        if any(off["switch"].values()) or any(on["switch"].values()):
            raise SystemExit(f"w444 の切り替えが入の腕: {scene} {seed}")
        home = load(os.path.join(on_dir, f"w446-on-full-{scene}-s{seed}.home.json"))
        if [v[1] for v in home["switches"].values()] != [True, True]:
            raise SystemExit(f"入の腕で切り替えが入になっていない: {scene} {seed}")
        rows.append((scene, seed, off, on, home))
    print(f"\n## ふつうの世界（{len(rows)} 組。16 組そろってから判定する）\n")
    if not rows:
        return None

    def both(f):
        return sum(f(r[2]) for r in rows), sum(f(r[3]) for r in rows)

    ok = []

    def line(mark, text, good):
        ok.append(good)
        print(f"{mark} {'内' if good else '**外**'}  {text}")

    a, b = both(lambda v: sum(v["collapse"].values()))
    line("①", f"崩れ {a} → {b}（{b - a:+d}、線 +30 まで）", b <= a + 30)
    a, b = both(lambda v: v["gdp"])
    c, d = both(lambda v: v["people"])
    line("②", f"実質 GDP {b / a:.4f}・人口 {d / c:.4f}（線 0.98 以上）", min(b / a, d / c) >= 0.98)
    mid = st.median(r[3]["cpi"] / r[2]["cpi"] for r in rows)
    line("③", f"物価の比の中央値 {mid:.4f}（線 1.05 まで）", mid <= 1.05)
    a, b = both(lambda v: v["starved"])
    line("④", f"飢えで亡くなった人 {a} → {b}（線 1.1 倍まで）", b <= 1.1 * a)
    whole = len(rows) == len(PAIRS)
    print("答え:", "保留（16 組そろっていない）" if not whole else "4 本とも内" if all(ok) else "外れあり")

    print("\n並べるだけ（切 → 入）")
    for k in sorted({k for r in rows for v in r[2:4] for k in v["collapse"]}):
        a, b = both(lambda v, k=k: v["collapse"].get(k, 0))
        if a or b:
            print(f"- 崩れ {k}: {a} → {b}")
    for text, f in (
        ("停電の島×ターン（計画経済でない島）", lambda v: v["power"]["other"][1]),
        ("停電の島×ターン（計画経済の島）", lambda v: v["power"]["planned"][1]),
        ("失業率 20% 超の島×ターン（計画経済でない島）", lambda v: v["jobless"][1]),
        ("食べられた割合 0.95 未満の島×ターン（同）", lambda v: v["underfed"]),
        ("施設の倒産（同）", lambda v: v["busts"]),
        ("施設の閉鎖（同）", lambda v: v["closed"]),
    ):
        a, b = both(f)
        print(f"- {text}: {a} → {b}（{ratio(a, b):.3f} 倍）")
    print("- 入の腕だけの数え（島×ターンあたり: 村へ帰った人・町へ戻った人・飢えて逃れた人・村の人の割合・支持・失業率・家族の支え合いの額・暴動で止まった施設）")
    by = collections.defaultdict(lambda: [0.0] * 9)
    for r in rows:
        for key, value in r[4]["moved"].items():
            cell = by[key.split("|")[0]]
            for i, v in enumerate(value):
                cell[i] += v
    for regime, v in sorted(by.items()):
        n = v[0] or 1
        print(
            f"  - {regime}: {v[1] / n:.0f}・{v[2] / n:.0f}・{v[3] / n:.0f}・{v[4] / n:.3f}・{v[5] / n:.1f}・{v[6] / n:.3f}"
            f"・{v[7] / n:.0f}・{v[8] / n:.2f}"
        )
    print("- 場面ごと（組・実質 GDP の比・人口の比・崩れ）")
    for scene in PLAN:
        part = [r for r in rows if r[0] == scene]
        if part:
            g, p = (sum(r[3][k] for r in part) / sum(r[2][k] for r in part) for k in ("gdp", "people"))
            c = [sum(sum(r[i]["collapse"].values()) for r in part) for i in (2, 3)]
            print(f"  - {scene}: {len(part)} 組・{g:.4f}・{p:.4f}・{c[0]} → {c[1]}")
    return whole and all(ok)


def main(on_dir, off_dir=None):
    R = scenes(on_dir)
    plain = poor(R, "poor", "失業手当の無い世界（合否はここで読む。LB-47 が main で入になっていれば、次の表で読む）")
    curve = poor(R, "poor47", "失業手当の無い世界、家計の電気の段の注文（LB-47）も入")
    full = ordinary(on_dir, off_dir) if off_dir else None
    print("\nまとめ: 困る場面", plain, "／LB-47 も入", curve, "／ふつうの世界", full)
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:3]))
