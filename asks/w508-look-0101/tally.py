"""W-508（FX-142 `trade.plan_second_bloc`）の集計。w508_probe.py の出力 2 種（<名前>.json と <名前>.w508.json）が
1 つの所に並んだ物を読み、切（off）と入（on）を組（場面・圏の重ね方・種）ごとに並べて、線で読む。

    python3 -I tally.py <結果の所> [look]

- 61 ターン目から後だけを見る（圏ができて商社がそろうまでを除く）
- 国の組は、計画経済で圏が 2 つ以上（planned|multi。この直しが働く国）・ほかの計画経済・計画経済でない国
- ± は、組ごとの差の誤差（組の数で割った標準誤差）
- look を付けると下見として読む（合否を出さない）"""

import json
import math
import os
import re
import statistics as st
import sys

RUN = re.compile(r"^(?P<arm>off|on)-(?P<scenario>[a-z]+)-(?P<pattern>[op])-s(?P<seed>\d+)$")
PAIRS = 16
EARLY = "t1_60"
TARGET, PLANNED, OTHER = ("planned", "multi"), ("planned", "single"), ("other",)
WHO = {TARGET: "圏が 2 つ以上の計画経済の国", PLANNED: "ほかの計画経済の国", OTHER: "計画経済でない国"}


def pick(table, *want):
    """キー「…|…|期間」の表から、want の語を全部含む分の和（初めの期間を除く）。"""
    total = 0.0
    for k, v in (table or {}).items():
        parts = k.split("|")
        if EARLY not in parts and all(w in parts for w in want):
            total += v
    return total


def collapses(summary):
    return sum(((summary.get("collapse") or {}).get("counts") or {}).values())


def main():
    where, look = sys.argv[1], "look" in sys.argv[2:]
    runs = {}
    for name in sorted(os.listdir(where)):
        if not name.endswith(".w508.json"):
            continue
        base = name[: -len(".w508.json")]
        m = RUN.match(base.split("-", 1)[1])
        if not m:
            continue
        with open(os.path.join(where, name), encoding="utf-8") as fh:
            probe = json.load(fh)
        with open(os.path.join(where, base + ".json"), encoding="utf-8") as fh:
            summary = json.load(fh)
        runs[(m["arm"], m["scenario"], m["pattern"], int(m["seed"]))] = (probe, summary)
    pairs = sorted(k[1:] for k in runs if k[0] == "off" and ("on",) + k[1:] in runs)
    print(f"そろった組 {len(pairs)} / {PAIRS}")
    hold = [] if len(pairs) == PAIRS else ["組が足りない"]
    if any(runs[("off",) + p][0]["turns"] != runs[("on",) + p][0]["turns"] for p in pairs):
        hold.append("ターン数の違う組がある")
    rows, result = [], []

    def both(f):
        """組ごとの (切, 入)。f は (数えた物, まとめ) → 数。"""
        return [(f(*runs[("off",) + p]), f(*runs[("on",) + p])) for p in pairs]

    def show(label, values, kind, line=None, digits=3):
        """kind: ratio（和の比）・share（組ごとの割合の平均の差、ポイント）・sum（和の差）。"""
        used = [(a, b) for a, b in values if a is not None and b is not None]
        if not used:
            rows.append(f"      {label}: 見る国が無い")
            return
        diffs = [b - a for a, b in used]
        err = st.stdev(diffs) / math.sqrt(len(diffs)) if len(diffs) > 1 else 0.0
        a, b = (sum(x) for x in zip(*used, strict=True))
        if kind == "ratio":
            now = b / a if a else float("inf") if b else 1.0
            text = f"{a:,.6g} → {b:,.6g}（{now:.{digits}f} ± {err * len(used) / a if a else 0:.{digits}f} 倍"
        elif kind == "share":
            now = 100 * (b - a) / len(used)
            text = f"{100 * a / len(used):.2f} → {100 * b / len(used):.2f}%（{now:+.2f} ± {100 * err:.2f} ポイント"
        else:
            now = b - a
            text = f"{a:,.0f} → {b:,.0f}（{now:+,.0f} ± {err * len(used):,.0f}"
        mark = "    "
        if line is not None:
            how, limit = line
            ok = now <= limit + 1e-12 if how == "まで" else now >= limit - 1e-12
            result.append(ok)
            mark = "内  " if ok else "外  "
            text += f"、線 {limit:+g} まで" if how == "まで" and kind != "ratio" else f"、線 {limit:g} {'まで' if how == 'まで' else '以上'}"
        rows.append(f"{mark}{label}: {text}）増えた組 {sum(d > 0 for d in diffs)}・減った組 {sum(d < 0 for d in diffs)}")

    def share(name, group, over="island_turns"):
        def f(probe, _):
            n = pick(probe[over], *group)
            return pick(probe[name], *group) / n if n else None

        return f

    def plain(name, group):
        return lambda probe, _: pick(probe[name], *group) if pick(probe["island_turns"], *group) else None

    n = {g: sum(pick(runs[("off",) + p][0]["island_turns"], *g) for p in pairs) for g in WHO}
    print("国×月（切）", {WHO[g]: round(v) for g, v in n.items()})
    show("① " + WHO[TARGET] + " 買えなかった割合の和", both(plain("lack", TARGET)), "ratio", ("まで", 0.97))
    show("② 同じ国 電気の足りない割合の平均", both(share("dark", TARGET)), "share", ("まで", 0.5))
    show("③ 同じ国 家計の実質の消費", both(plain("cons", TARGET)), "ratio", ("以上", 0.99))
    show("④ 同じ国 国の借金 ÷ 年の GDP", both(share("debt_ratio", TARGET)), "share", ("まで", 10))
    show("⑤ " + WHO[PLANNED] + " 買えなかった割合の和", both(plain("lack", PLANNED)), "ratio", ("まで", 1.03))
    show("⑤ 同じ国 電気の足りない割合の平均", both(share("dark", PLANNED)), "share", ("まで", 1.0))
    show("⑤ 同じ国 家計の実質の消費", both(plain("cons", PLANNED)), "ratio", ("以上", 0.98))
    show("⑥ " + WHO[OTHER] + " 買えなかった割合の和", both(plain("lack", OTHER)), "ratio", ("まで", 1.02))
    show("⑥ 同じ国 停電（5% を超えて足りない国×月）", both(plain("dark_n", OTHER)), "ratio", ("まで", 1.05))
    show("⑥ 同じ国 実質 GDP", both(plain("real_gdp", OTHER)), "ratio", ("以上", 0.98))
    show("⑦ 人口（終わり）", both(lambda p, s: p["population"]), "ratio", ("以上", 0.98))
    show("⑦ 崩れ", both(lambda p, s: collapses(s)), "sum", ("まで", 30))
    show("⑦ 飢えで亡くなった人", both(lambda p, s: pick(p["starved"])), "ratio", ("まで", 1.1))
    show("⑦ 国際収支の食い違いと、世界の確かめの問題", both(lambda p, s: p["bop_mismatch"] + p["check_problem_turns"]), "sum", ("まで", 0))
    cpi = [b / a for a, b in both(lambda p, s: p["price_index"]) if a]
    if cpi:
        ok = st.median(cpi) <= 1.05
        result.append(ok)
        rows.append(f"{'内  ' if ok else '外  '}⑦ 物価の比の中央値 {st.median(cpi):.4f}（線 1.05 まで）")
    rows.append("並べるだけ")
    for g in WHO:
        for name, label in (("jobless_n", "失業率 20% 超の国×月"), ("got", "届いた輸入の額"), ("dark_n", "停電の国×月")):
            show(f"{WHO[g]} {label}", both(plain(name, g)), "ratio")
    show(WHO[TARGET] + " 1 つも買えなかった輸入の財×月", both(plain("plan_zero", TARGET)), "ratio")
    whys = sorted({k.split("|")[0] for r in runs.values() for k in r[0]["plan_why"]})
    for w in whys:
        show(f"{WHO[TARGET]} 輸入のわけ {w}", both(lambda p, s, w=w: pick(p["plan_why"], w, *TARGET)), "ratio")
    show("2 つ以上の圏に分けた計画経済の注文", both(lambda p, s: pick(p["split_n"], "planned")), "sum")
    print("\n".join(rows))
    if look:
        print("下見なので、合否は出さない")
    else:
        print("判定:", "保留 " + "・".join(hold) if hold else "合格" if all(result) else "不合格")
    for p in pairs:
        (a, x), (b, y) = runs[("off",) + p], runs[("on",) + p]
        one = lambda n, g, d: pick(d[n], *g)
        lack = one("lack", TARGET, b) / one("lack", TARGET, a) if one("lack", TARGET, a) else float("nan")
        gdp = b["real_gdp_last"] / a["real_gdp_last"] if a["real_gdp_last"] else float("nan")
        print(f"    {p[0]} {p[1]} 種 {p[2]}: 買えなかった割合 {lack:.3f}・実質 GDP {gdp:.4f}・崩れ {collapses(x)} → {collapses(y)}")


if __name__ == "__main__":
    main()
