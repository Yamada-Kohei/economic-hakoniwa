"""w238-small-seeds-1220 の集計: small（4 島）の種 1〜12 で、入（BK-58・MK-55）の実質 GDP と物価指数が切より
片寄って悪くなるかを並べる（線は記録だけの確かめの 1 本。種 1〜4 が測りと同じ世界か）。"""

import argparse
import json
import os
import re
import statistics

NAME = re.compile(r"^ks-(?P<arm>off|on)-small-s(?P<seed>[0-9]+)$")
SEEDS = 12


def ratio(a, b):
    return b / a if a else None


def fmt(x, nd=3):
    return "-" if x is None else f"{x:.{nd}f}"


def ranks(xs):
    order = sorted(range(len(xs)), key=lambda k: xs[k])
    r = [0.0] * len(xs)
    k = 0
    while k < len(order):
        j = k
        while j + 1 < len(order) and xs[order[j + 1]] == xs[order[k]]:
            j += 1
        for m in range(k, j + 1):
            r[order[m]] = (k + j) / 2
        k = j + 1
    return r


def spearman(xs, ys):
    if len(xs) < 3:
        return None
    rx, ry = ranks(xs), ranks(ys)
    mx, my = statistics.mean(rx), statistics.mean(ry)
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    den = (sum((a - mx) ** 2 for a in rx) * sum((b - my) ** 2 for b in ry)) ** 0.5
    return num / den if den else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest")
    ap.add_argument("--out")
    a = ap.parse_args()
    with open(a.manifest, encoding="utf-8") as fh:
        man = json.load(fh)
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(a.manifest))
    here = os.path.dirname(os.path.abspath(__file__))
    try:
        with open(os.path.join(here, "expected.json"), encoding="utf-8") as fh:
            expected = json.load(fh)
    except OSError:
        expected = None
    data = {}
    for name, info in sorted(man["runs"].items()):
        m = NAME.match(name)
        if not m:
            continue
        got = {}
        for p in info.get("artifacts", {}).values():
            path = os.path.join(base, p)
            if p.endswith(".small.json"):
                with open(path, encoding="utf-8") as fh:
                    got["small"] = json.load(fh)
            elif p.endswith(".json"):
                with open(path, encoding="utf-8") as fh:
                    got["summary"] = json.load(fh)
        if "small" in got and "summary" in got:
            data[(m["arm"], int(m["seed"]))] = got
    seeds = sorted({s for _, s in data if ("off", s) in data and ("on", s) in data})
    rows = []
    for s in seeds:
        o, n = data[("off", s)]["small"], data[("on", s)]["small"]
        lo, ln = o.get("last50", {}), n.get("last50", {})
        rows.append(
            {
                "seed": s,
                "gdp": ratio(o["real_gdp"], n["real_gdp"]),
                "cpi50": ratio(o["cpi_last50"], n["cpi_last50"]),
                "cpi": ratio(o["cpi_mean"], n["cpi_mean"]),
                "dep": ratio(lo.get("deposits"), ln.get("deposits")),
                "loans": ratio(lo.get("loans"), ln.get("loans")),
                "dep_owners": ratio(lo.get("dep_owners"), ln.get("dep_owners")),
                "pledge": ratio(lo.get("pledge"), ln.get("pledge")),
                "spend": ratio(lo.get("hh_spend"), ln.get("hh_spend")),
                "unemp": (lo.get("unemployment"), ln.get("unemployment")),
                "money": ((o.get("money") or {}).get("owners", 0), (n.get("money") or {}).get("owners", 0)),
                "starved": (o.get("starved", 0), n.get("starved", 0)),
                "kept": n.get("pledge_food_kept", 0),
                "wo": (o.get("write_off", 0), n.get("write_off", 0)),
            }
        )
    lines = [
        "## 種ごとの入 ÷ 切（small、500 ターン）",
        "",
        ("| 種 | 実質 GDP（最後の 50 ターン平均） | 物価指数（最後の 50 ターン平均） | 物価指数（最後） | 資本家階級のお金の飢え"
         "（切 → 入） | 飢えで亡くなった人（切 → 入） |"),
        "|---|---|---|---|---|---|",
    ]
    for r in rows:
        lines.append(
            f"| {r['seed']} | {fmt(r['gdp'])} | {fmt(r['cpi50'])} | {fmt(r['cpi'])} | {r['money'][0]} → {r['money'][1]} | "
            f"{r['starved'][0]} → {r['starved'][1]} |"
        )

    def summary(key, worse_if_high):
        xs = [r[key] for r in rows if r[key] is not None]
        if not xs:
            return "-"
        worse = sum(1 for x in xs if (x > 1 if worse_if_high else x < 1))
        geo = statistics.geometric_mean(xs)
        return f"{len(xs)} 組のうち入で悪い向き {worse}、中央値 {statistics.median(xs):.3f}、幾何平均 {geo:.3f}、{min(xs):.3f}〜{max(xs):.3f}"

    lines += [
        "",
        f"- 実質 GDP: {summary('gdp', False)}",
        f"- 物価指数（最後の 50 ターン平均）: {summary('cpi50', True)}",
        f"- 物価指数（最後）: {summary('cpi', True)}",
        "",
        "## お金の量（最後の 50 ターンの平均の入 ÷ 切。島の和）",
        "",
        "| 種 | 預金 | 融資の残高 | 資本家階級の預金 | 資本家階級の株担保の借入 | 家計の消費 | 失業率（切 → 入） | 残した額（入） | 貸し倒れ（切 → 入） |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        u0, u1 = r["unemp"]
        lines.append(
            f"| {r['seed']} | {fmt(r['dep'])} | {fmt(r['loans'])} | {fmt(r['dep_owners'])} | {fmt(r['pledge'])} | "
            f"{fmt(r['spend'])} | {fmt(u0)} → {fmt(u1)} | {r['kept']:,} | {r['wo'][0]:,} → {r['wo'][1]:,} |"
        )
    pairs = [(r["dep"], r["cpi50"]) for r in rows if r["dep"] is not None and r["cpi50"] is not None]
    rho = spearman([p[0] for p in pairs], [p[1] for p in pairs]) if pairs else None
    pairs2 = [(r["loans"], r["cpi50"]) for r in rows if r["loans"] is not None and r["cpi50"] is not None]
    rho2 = spearman([p[0] for p in pairs2], [p[1] for p in pairs2]) if pairs2 else None
    lines += [
        "",
        f"- 種をまたいだ順位の相関（スピアマン）: 預金の入÷切 と 物価指数の入÷切 {fmt(rho, 2)}、融資の残高の入÷切 と 物価指数の入÷切 {fmt(rho2, 2)}",
        "",
    ]
    checks = []
    for s in (1, 2, 3, 4):
        for arm in ("off", "on"):
            key = f"{arm}-small-s{s}"
            got = data.get((arm, s))
            exp = (expected or {}).get(key)
            if got is None or exp is None:
                checks.append((key, None, "出力か expected.json が無い"))
                continue
            sm = got["small"]
            same = (
                got["summary"].get("digest") == exp["digest"]
                and (sm.get("money") or {}).get("owners", 0) == exp["owners_money"]
                and sm.get("starved", 0) == exp["starved"]
            )
            checks.append((key, same, f"指紋 {str(got['summary'].get('digest'))[:8]}"))
    lines += ["## 種 1〜4 が測りと同じ世界か（記録だけ）", "", "| 回し | 同じ | 中身 |", "|---|---|---|"]
    for key, same, note in checks:
        lines.append(f"| {key} | {'-' if same is None else ('はい' if same else 'いいえ')} | {note} |")
    if len(seeds) < SEEDS:
        lines.insert(0, f"（{len(seeds)} / {SEEDS} 組しかそろっていないので、判定は保留）\n")
    if any(c[1] is None for c in checks):
        verdict, note = "hold", "種 1〜4 の出力か expected.json が足りない"
    else:
        verdict = "pass" if all(c[1] for c in checks) else "fail"
        note = "、".join(f"{k} {'同じ' if s else '違う'}" for k, s, _ in checks)
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump({"lines": [{"id": "same-world-1to4", "verdict": verdict, "note": note}]}, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
