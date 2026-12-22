"""w364-steady-import-1222 の集計: 商社が、島で売れている輸入の仕入れを止めない決まり（FX-111、
trade.steady_import、台帳 W-364）の切（off）と入（steady）の full 16 組を並べ、合格線（tally.json。回す前に
決めた 5 本）を判定する。途中から入（mid）と両方入（both。電気料金の上限の見直し GT-51 も入）は、
plan・open・independent の 8 組の記録だけで、判定しない。

- 線 1 stops: 市場経済・混合経済の島で、荷が売れていた商社×財×ターンのうち、輸入の仕入れを止めていた（持つ量 0）
  割合（16 組の合計）が、steady で切の半分以下
- 線 2 collapse: 崩れの数の合計が、steady で切 +30 の内
- 線 3 growth: 最後の 50 ターンの平均の実質 GDP と最後のターンの人口の合計が、どちらも steady で切の 98% 以上
- 線 4 cpi: 最後のターンの物価指数（島の平均）の steady÷切 の中央値が 1.05 以下
- 線 5 traders: 市場経済・混合経済の島の商社の倒産の数の合計が、steady で「切の 1.2 倍」と「切 +18 件」の
  大きい方まで（切が 40 件ほどの数え物なので、数件の揺れで落ちないように、差の揺れの 2 倍 2 × √(2 × 40) ≒ 18 を
  前もって決めた。ネオン #9763）
- 参考: 市場経済の島の電気の足りない島×ターン（W-254 の線 1 の数え物）、財ごとの買えた割合と止まり、商社の
  お金、電気、火力の閉鎖、失業、崩れとログの種類、買えなかった割合、飢えで亡くなった人。途中から入にした後の
  区切りごとの実質 GDP・物価・止まり・商社の倒産"""

import argparse
import json
import os
import re
import statistics

RUN = re.compile(r"^w364-(?P<arm>off|steady|mid|both)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
NAMES = {"off": "切", "steady": "入", "mid": "途中から入", "both": "両方入（GT-51 も）"}
JUDGED = ("off", "steady")
SIDE = ("off", "steady", "mid", "both")
PAIRS, SIDE_PAIRS = 16, 8
SLACK = 18  # 線 5: 切 + この件数までは、数件の揺れとみて落とさない
MID_TURN = 150
WINDOWS = ((1, 12), (13, 24), (25, 50), (51, 100), (101, 150), (151, 350))  # 切り替えてから
GROUPS = (("market", "市場経済"), ("mixed", "混合経済"), ("planned", "計画経済"))
CATS = (
    ("household", "家計の全部"),
    ("food", "　うち食料"),
    ("hh_other", "　うち食料の外"),
    ("factory", "工場の全部"),
    ("inputs", "　うち原料・燃料"),
    ("equipment", "　うち設備（建てる・直す）"),
    ("public", "学校と大学"),
)
UNMET_GROUPS = {"other": "計画経済でない島", "planned": "計画経済の島"}
GOODS_LIST, KINDS_LIST = 25, 30
KEYS = ("collapse", "real_gdp", "population", "starved", "market_short", "sold", "stops")
KEYS += ("bankrupt",)


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def add(d, k, v):
    d[k] = d.get(k, 0) + v


def add_row(acc, k, row):
    old = acc.setdefault(k, [0] * len(row))
    for i, x in enumerate(row):
        old[i] += x


def values(got):
    summary, w = got["summary"], got["w"]
    counts = (summary.get("collapse") or {}).get("counts") or {}
    rows = (w.get("imports") or {}).values()
    return {
        "collapse": sum(counts.values()),
        "kinds": counts,
        "real_gdp": w["real_gdp"],
        "population": w["population"],
        "cpi": w["cpi_mean"],
        "starved": w.get("starved", 0),
        "market_short": (w.get("power") or {}).get("market|all", {}).get("cap_short", 0),
        "sold": sum(row[0] for row in rows),
        "stops": sum(row[1] for row in rows),
        "bankrupt": sum(row[3] for row in (w.get("traders") or {}).values()),
    }


class Sums:
    """組の集まりを腕ごとに足した物。"""

    def __init__(self, runs, pairs, arms):
        self.arms, self.pairs = arms, pairs
        self.tot = {arm: dict.fromkeys(KEYS, 0) for arm in arms}
        names = ("kinds", "logs", "power", "ref", "goods", "books", "jobless", "ends")
        for name in names:
            setattr(self, name, {arm: {} for arm in arms})
        self.cpi = {arm: [] for arm in arms}
        self.rows = []
        for pair in pairs:
            v = {arm: values(runs[pair][arm]) for arm in arms}
            for arm in arms:
                self._one(arm, v[arm], runs[pair][arm]["w"])
                if v["off"]["cpi"]:
                    self.cpi[arm].append(v[arm]["cpi"] / v["off"]["cpi"])
            scen, seed = pair.rsplit("-s", 1)
            self.rows.append(
                line(
                    f"{scen} 種 {seed}",
                    arrow(arms, lambda arm, v=v: share(v[arm]["stops"], v[arm]["sold"], 1)),
                    arrow(arms, lambda arm, v=v: v[arm]["collapse"]),
                    arrow(arms, lambda arm, v=v: f"{v[arm]['real_gdp']:.4g}"),
                    arrow(arms, lambda arm, v=v: f"{v[arm]['population']:,}"),
                    arrow(arms, lambda arm, v=v: f"{v[arm]['cpi']:.1f}"),
                    arrow(arms, lambda arm, v=v: v[arm]["bankrupt"]),
                    arrow(arms, lambda arm, v=v: f"{v[arm]['market_short']:,}"),
                    arrow(arms, lambda arm, v=v: f"{v[arm]['starved']:,}"),
                )
            )

    def _one(self, arm, x, w):
        for k in KEYS:
            self.tot[arm][k] += x[k]
        for k, n in x["kinds"].items():
            add(self.kinds[arm], k, n)
        for k, n in (w.get("log_kinds") or {}).items():
            add(self.logs[arm], k, n)
        for k, row in (w.get("power") or {}).items():
            acc = self.power[arm].setdefault(k, {})
            for k2, n in row.items():
                add(acc, k2, n)
        for k, d in w.items():
            if k.startswith("unmet_"):
                acc = self.ref[arm].setdefault(k, {})
                for k2, n in d.items():
                    add(acc, k2, n)
        for k, row in (w.get("imports") or {}).items():
            add_row(self.goods[arm], k.split("|")[2], row)
        for k, row in (w.get("traders") or {}).items():
            add_row(self.books[arm], k.split("|")[0], row)
        for k, row in (w.get("jobless") or {}).items():
            add_row(self.jobless[arm], k.split("|")[0], row)
        for c in w.get("closings") or []:
            if c[4] in ("closing", "foreclosed"):
                add(self.ends[arm], f"{c[2]}|{c[5][0] if c[5] else '?'}|{c[4]}", 1)

    def ratio(self, k, arm="steady"):
        x, y = self.tot["off"][k], self.tot[arm][k]
        return y / x if x else (1.0 if y == 0 else float("inf"))

    def stops(self, arm):
        x = self.tot[arm]
        return x["stops"] / x["sold"] if x["sold"] else 0.0

    def median(self, arm):
        return statistics.median(self.cpi[arm]) if self.cpi[arm] else float("nan")


def unmet(d, cat, grp):
    acc = {"n": 0, "sum": 0.0, "tail20": 0, "tail50": 0, "got": 0.0}
    for k, cnt in (d.get("unmet_n") or {}).items():
        c, g, _ = k.split("|")
        if c != cat or g != grp:
            continue
        acc["n"] += cnt
        for name, src in (
            ("sum", "unmet_sum"),
            ("tail20", "unmet_tail20"),
            ("tail50", "unmet_tail50"),
            ("got", "unmet_got_real"),
        ):
            acc[name] += (d.get(src) or {}).get(k, 0)
    return acc


def share(a, b, digits=2):
    return f"{a / b * 100:.{digits}f}%" if b else "-"


def times(a, b):
    return f"{a / b:.3f}" if b else "-"


def arrow(arms, show):
    return " → ".join(str(show(arm)) for arm in arms)


def line(*cells):
    return "| " + " | ".join(str(c) for c in cells) + " |"


def table(head, rows):
    return ["| " + " | ".join(head) + " |", "|" + "---|" * len(head), *rows, ""]


def totals(s, limit=None):
    """合計の表。"""
    arms, rest = s.arms, s.arms[1:]
    note = f"。線は {limit:.0f} 件まで" if limit is not None else ""
    body = [
        line(
            "売れていた財の仕入れを止めていた割合（線 1）",
            *(f"{s.stops(arm):.2%}" for arm in arms),
            *(times(s.stops(arm), s.stops("off")) for arm in rest),
        )
    ]
    for key, label in (
        ("collapse", "崩れ（線 2）"),
        ("real_gdp", "実質 GDP（最後の 50 ターン平均。線 3）"),
        ("population", "人口（最後。線 3）"),
        ("bankrupt", f"商社の倒産（線 5{note}）"),
        ("market_short", "市場経済の島の電気の作れる量の不足（島×ターン。参考、W-254 の線 1）"),
        ("starved", "飢えで亡くなった人（参考）"),
    ):
        body.append(
            line(
                label,
                *(f"{s.tot[arm][key]:,.0f}" for arm in arms),
                *(times(s.tot[arm][key], s.tot["off"][key]) for arm in rest),
            )
        )
    cpi = [f"{s.median(arm):.3f}" for arm in rest]
    body.append(line("物価指数（最後）の ÷切 の中央値（線 4）", *([""] * len(arms)), *cpi))
    head = ["", *(NAMES[arm] for arm in arms), *(f"{NAMES[arm]} ÷ 切" for arm in rest)]
    return table(head, body)


def by_pair(s):
    head = ["組", "仕入れの止まり", "崩れ", "実質 GDP（最後の 50 ターン平均）", "人口（最後）"]
    head += [
        "物価指数（最後）",
        "商社の倒産",
        "市場経済の島の電気の不足（島×ターン）",
        "飢えで亡くなった人",
    ]
    return table(head, s.rows)


def details(s):
    """参考の表（財・商社・電気・失業・火力の終わり方）。"""
    arms = s.arms
    out = [
        "#### 輸入の財ごと（市場経済・混合経済の島）",
        "",
        "買えた割合は、商社が輸入の向きで扱う財の約定した量 ÷ 買いたい量。買いたい額の大きい順。",
        "",
    ]
    order = sorted(s.goods["off"], key=lambda g: (-s.goods["off"][g][6], g))[:GOODS_LIST]
    body = []
    for g in order:
        x = {arm: s.goods[arm].get(g, [0] * 7) for arm in arms}
        body.append(
            line(
                g,
                arrow(arms, lambda arm, x=x: share(x[arm][1], x[arm][0], 1)),
                arrow(arms, lambda arm, x=x: f"{x[arm][2]:,}"),
                arrow(arms, lambda arm, x=x: share(x[arm][5], x[arm][3], 1)),
                arrow(arms, lambda arm, x=x: f"{x[arm][0]:,}"),
            )
        )
    head = ["財", "止まり", "止まりの始まり", "買えた割合", "荷が売れた商社×ターン"]
    out += table(head, body)
    out += ["#### 商社", ""]
    body = []
    for grp, label in GROUPS[:2]:
        x = {arm: s.books[arm].get(grp, [0] * 5) for arm in arms}
        cells = [arrow(arms, lambda arm, x=x: f"{x[arm][0]:,}")]
        for i in (1, 2):
            cells.append(arrow(arms, lambda arm, x=x, i=i: f"{x[arm][i] / max(1, x[arm][0]):,.0f}"))
        cells += [arrow(arms, lambda arm, x=x, i=i: f"{x[arm][i]:,}") for i in (3, 4)]
        body.append(line(label, *cells))
    out += table(["体制", "商社×ターン", "預金の平均", "借入の平均", "倒産", "閉鎖"], body)
    out += [
        "#### 電気",
        "",
        "作れる量の不足: 市場に出た量が買いたい量の 95% に届かない島×ターン。値段は初めの値段に対する比の平均。",
        "",
    ]
    body = []
    for grp, label in GROUPS:
        x = {arm: s.power[arm].get(f"{grp}|all", {}) for arm in arms}
        nums = ("cells", "cap_short", "unmet", "thermal_private_entry")
        nums += ("thermal_facility_bankrupt", "thermal_facility_closing")
        cells = [arrow(arms, lambda arm, x=x, k=k: f"{x[arm].get(k, 0):,}") for k in nums]
        price = arrow(
            arms, lambda arm, x=x: times(x[arm].get("price_ratio", 0), x[arm].get("cells", 0))
        )
        body.append(line(label, *cells[:3], price, *cells[3:]))
    head = ["体制", "島×ターン", "作れる量の不足", "買えた量の不足", "値段の比", "民営の火力の参入"]
    out += table([*head, "火力の倒産", "火力の閉鎖の手続き"], body)
    out += ["#### 失業", ""]
    body = []
    for grp, label in GROUPS:
        x = {arm: s.jobless[arm].get(grp, [0, 0, 0]) for arm in arms}
        body.append(
            line(
                label,
                arrow(arms, lambda arm, x=x: share(x[arm][2], x[arm][0])),
                arrow(arms, lambda arm, x=x: share(x[arm][1], x[arm][0])),
            )
        )
    out += table(["体制", "失業率の平均", "失業率 20% 超えの島×ターン"], body)
    out += ["#### 火力発電所の終わり方（市場経済・混合経済の島）", ""]
    names = sorted({k for arm in arms for k in s.ends[arm]})
    body = [line(k.replace("|", "・"), *(s.ends[arm].get(k, 0) for arm in arms)) for k in names]
    out += table(["体制・持ち主・終わり方", *(NAMES[arm] for arm in arms)], body)
    return out


def kinds(s):
    """参考の表（崩れとログの種類・買えなかった割合）。"""
    arms = s.arms
    out = ["### 崩れの種類", ""]
    names = sorted({k for arm in arms for k, n in s.kinds[arm].items() if n})
    head = ["種類", *(NAMES[arm] for arm in arms)]
    out += table(head, [line(k, *(f"{s.kinds[a].get(k, 0):,}" for a in arms)) for k in names])
    out += [f"### ログの種類（入で数の動きが大きい順に {KINDS_LIST} 行まで）", ""]
    off, on = s.logs["off"], s.logs["steady"]
    names = sorted(set(off) | set(on), key=lambda k: (-abs(on.get(k, 0) - off.get(k, 0)), k))
    body = [line(k, *(f"{s.logs[a].get(k, 0):,}" for a in arms)) for k in names[:KINDS_LIST]]
    out += table(head, body)
    out += [
        "### 参考の欄: 買えなかった割合（線の外。会議 #9482 の結論 #9614）",
        "",
        (
            "買いたい量のうち買えなかった割合（島×ターンごとに Σ(注文した量 − 約定した量) × 初めの値段 ÷ "
            "Σ注文した量 × 初めの値段）の平均と、20% 以上・50% 以上の島×ターンの割合（境目は仮）、買えた量の ÷切。"
        ),
        "",
    ]
    for grp, label in UNMET_GROUPS.items():
        body = []
        for cat, clabel in CATS:
            x = {arm: unmet(s.ref[arm], cat, grp) for arm in arms}
            if not any(x[arm]["n"] for arm in arms):
                continue
            cells = [
                arrow(arms, lambda arm, x=x, k=k: share(x[arm][k], x[arm]["n"]))
                for k in ("sum", "tail20", "tail50")
            ]
            got = arrow(arms[1:], lambda arm, x=x: times(x[arm]["got"], x["off"]["got"]))
            body.append(line(clabel, *cells, got))
        out += [f"**{label}**", ""]
        out += table(["分け", "平均", "20% 以上", "50% 以上", "買えた量 ÷切"], body)
    return out


def after_switch(runs, pairs):
    """途中から入: 切り替えた後の区切りごとの、切と比べた数（組の合計）。"""
    before = [0, 0]
    acc = {w: {"off": [0] * 6, "mid": [0] * 6} for w in WINDOWS}
    for pair in pairs:
        rows = {arm: {r[0]: r for r in runs[pair][arm]["w"]["by_turn"]} for arm in ("off", "mid")}
        for t, r in rows["off"].items():
            if t <= MID_TURN:
                before[0] += 1
                before[1] += r != rows["mid"].get(t)
        for lo, hi in WINDOWS:
            for arm in ("off", "mid"):
                for t in range(MID_TURN + lo, MID_TURN + hi + 1):
                    r = rows[arm].get(t)
                    if r:
                        for i, x in enumerate((r[1], r[3], r[4], r[5], r[6], 1)):
                            acc[(lo, hi)][arm][i] += x
    body = []
    for lo, hi in WINDOWS:
        x, y = acc[(lo, hi)]["off"], acc[(lo, hi)]["mid"]
        body.append(
            line(
                f"{lo}〜{hi}",
                times(y[0], x[0]),
                times(y[1], x[1]),
                f"{share(x[3], x[2], 1)} → {share(y[3], y[2], 1)}",
                f"{x[4]} → {y[4]}",
                x[5],
            )
        )
    head = [
        "切り替えてからのターン",
        "実質 GDP（÷切）",
        "物価指数（÷切）",
        "仕入れの止まり（切 → 途中から入）",
    ]
    out = [
        "### 途中（151 ターン目）から入にした後",
        "",
        f"切り替える前の {before[0]} 組×ターンのうち、切と数の違うもの {before[1]}（0 のはず）。",
        "",
    ]
    return out + table([*head, "商社の倒産（切 → 途中から入）", "組×ターン"], body)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest")
    ap.add_argument("--out")
    a = ap.parse_args()
    with open(a.manifest, encoding="utf-8") as fh:
        man = json.load(fh)
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(a.manifest))
    runs = {}
    for name, info in sorted(man["runs"].items()):
        m = RUN.match(name)
        if not m:
            continue
        got = {}
        for p in info.get("artifacts", {}).values():
            if p.endswith(".dig.json"):
                got["w"] = load(base, p)
            elif p.endswith(".json"):
                got["summary"] = load(base, p)
        if "w" in got and "summary" in got:
            runs.setdefault(f"{m['scenario']}-s{m['seed']}", {})[m["arm"]] = got

    s = Sums(runs, sorted(p for p in runs if set(JUDGED) <= set(runs[p])), JUDGED)
    side = Sums(runs, sorted(p for p in runs if set(SIDE) <= set(runs[p])), SIDE)
    pairs = len(s.pairs)
    whole = pairs == PAIRS
    off, on = s.tot["off"], s.tot["steady"]
    stops_ok = s.stops("off") > 0 and s.stops("steady") <= s.stops("off") * 0.5
    collapse_ok = on["collapse"] <= off["collapse"] + 30
    growth_ok = s.ratio("real_gdp") >= 0.98 and s.ratio("population") >= 0.98
    cpi_ok = bool(s.cpi["steady"]) and s.median("steady") <= 1.05
    limit = max(off["bankrupt"] * 1.2, off["bankrupt"] + SLACK)
    traders_ok = on["bankrupt"] <= limit

    out = [
        "# w364-steady-import-1222",
        "",
        (
            f"切と入の組 {pairs} / {PAIRS}、途中から入・両方入もある組 {len(side.pairs)} / {SIDE_PAIRS}。"
            "判定するのは切と入だけ。"
        ),
        "",
        "## 切 → 入（full 16 組。合否）",
        "",
        *totals(s, limit),
        *by_pair(s),
    ]
    if side.pairs:
        out += [
            "## 切 → 入 → 途中から入 → 両方入（plan・open・independent の 8 組。記録だけ）",
            "",
            *totals(side),
            *by_pair(side),
            *after_switch(runs, side.pairs),
            "### 参考の表（8 組）",
            "",
            *details(side),
        ]
    out += ["## 参考の表（切 → 入、full 16 組）", "", *details(s), *kinds(s)]

    def verdict(ok, judged=True):
        return "hold" if not whole or not judged else ("pass" if ok else "fail")

    s0, s1 = s.stops("off"), s.stops("steady")
    notes = {
        "stops": f"{s0:.2%} → {s1:.2%}（{times(s1, s0)} 倍）",
        "collapse": f"{off['collapse']} → {on['collapse']}（{on['collapse'] - off['collapse']:+d}）",
        "growth": f"実質 GDP {s.ratio('real_gdp'):.3f} 倍・人口 {s.ratio('population'):.3f} 倍",
        "cpi": f"中央値 {s.median('steady'):.3f}",
        "traders": f"{off['bankrupt']} → {on['bankrupt']} 件（線は {limit:.0f} 件まで）",
    }
    verdicts = {
        "stops": verdict(stops_ok, s0 > 0),
        "collapse": verdict(collapse_ok),
        "growth": verdict(growth_ok),
        "cpi": verdict(cpi_ok),
        "traders": verdict(traders_ok),
    }
    result = {"lines": [{"id": k, "verdict": v, "note": notes[k]} for k, v in verdicts.items()]}
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(out) + "\n")
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
