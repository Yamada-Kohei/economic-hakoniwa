"""w359-landed-ask3-1222 の集計: 契約で魚と肉を買う同じ場面で、MK-56（market.landed_ask_by_demand）の切と入を
比べ、合格線（tally.json。回す前に決めた 6 本）を判定する。

- 線: 届いた食料が欲しい量に足りないのに値段が 5% 以上下がった回数（MK-56 の目当て）、契約の荷の傷んで捨てた割合、
  食べられた割合 0.95 未満・崩れ・実質 GDP と人口・物価指数（世界の線。ほかの測りと同じ形）
- 参考: 量の段と期間ごとの足りない・余るの回数と値段の動き、契約の量の段ごとの傷んで捨てた割合・値段の倍率・物価、
  荷の売れ行き、足りないターンの指値が何で止まったか、契約の値段の道のり、国の受け取り ÷ 支払い、買い手の
  島の漁港と牧場（数・稼働率・産出）・約定量・値段の高いターン・物価、体制と期間ごとの実質 GDP、「買いたい量の
  うち買えなかった割合」（会議 #9482 の結論 #9614）、飢え、崩れとログの種類
- 60 ターン目までは 2 つの腕の世界が同じなので、食べられた割合の線は 61 ターン目から数える"""

import argparse
import json
import os
import re
import statistics

RUN = re.compile(r"^w359c-(?P<arm>off|on)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
ARMS = ("off", "on")
PAIRS = 16
PERIODS = ("t61_120", "t121_300", "t301_end")
PERIOD_LABELS = {"t61_120": "61〜120", "t121_300": "121〜300", "t301_end": "301〜"}
GROUP_LABELS = {"other": "市場経済・混合経済の島", "planned": "計画経済の島"}
GOODS = {"fish": ("魚", "fishing_port", "漁港"), "meat": ("肉", "ranch", "牧場")}
KINDS = {"short": "足りない", "even": "釣り合う", "glut": "余る"}
DICTS = (
    "landed",
    "fell5",
    "fell1",
    "rose1",
    "guard",
    "cheap",
    "cargo",
    "cargo_sold",
    "cargo_stuck",
    "buyer_turns",
    "buyer_fac",
    "buyer_rate",
    "buyer_made",
    "buyer_volume",
    "buyer_price",
    "buyer_high",
    "buyer_underfed",
    "buyer_fed",
    "buyer_gdp",
    "buyer_output",
    "buyer_cpi",
    "rest_turns",
    "rest_cpi",
    "underfed",
    "real_output",
    "real_gdp_by",
    "log_kinds",
    "unmet_sum",
    "unmet_n",
    "unmet_tail20",
    "unmet_tail50",
    "unmet_want_real",
    "unmet_got_real",
    "unmet_islands",
)
CATS = (
    ("food", "家計の食料"),
    ("hh_other", "家計の食料の外"),
    ("factory", "工場（原料・燃料・設備）"),
)
SUMS = ("turns", "starved", "real_gdp", "population")
MARKS = (70, 80, 100, 120, 150, 200, 250, 300, 400, 500)  # 値段の道のりを出すターン
LOG_LIST = 20
FELL_LINE = 0.10  # 線 1: 入は切のこの割合以下
WASTE_LINE = 0.03  # 線 2: 契約ごとの捨てた割合の平均は、入で切 ＋ この割合まで
HOLDS = {
    "free": "足りない割合だけ上がった",
    "tag": "ほかの売り手の値札の手前で止まった",
    "buyer": "買い手の指値で止まった",
}


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def ratio(a_, b_, fmt="{:.3f}"):
    return fmt.format(b_ / a_) if a_ else "-"


def total(d, who=None, good=None, level=None, period=None, kind=None, share=None):
    """landed の形の鍵 "ours|good|段|期間|kind|main・minor" の和（None はどれでも）。"""
    out = 0
    for key, value in (d or {}).items():
        w, g, lv, p, k, s = key.split("|")
        if (
            (who is None or w == who)
            and (good is None or g == good)
            and (level is None or lv == level)
            and (period is None or p == period)
            and (kind is None or k == kind)
            and (share is None or s == share)
        ):
            out += value
    return out


def unmet(d, cat, grp, p):
    """参考の欄の和（unmet_reference.unmet_summary と同じ形）: n・割合の和・裾・注文と約定の額・zero。"""
    key = f"{cat}|{grp}|{p}"
    acc = {
        name: (d.get(f"unmet_{name}") or {}).get(key, 0)
        for name in ("n", "sum", "tail20", "tail50", "want_real", "got_real")
    }
    acc["zero"] = (d.get("unmet_islands") or {}).get(f"{grp}|{p}", 0) - acc["n"]
    return acc


def fed_count(d):
    """61 ターン目からの、食べられた割合 0.95 未満の島×ターン（期間の分けごとの表の和）。"""
    return sum(v for k, v in (d or {}).items() if k.split("|")[1] in PERIODS)


def collapse(d):
    return (d["summary"].get("collapse") or {}).get("counts", {})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest")
    ap.add_argument("--out")
    a = ap.parse_args()
    with open(a.manifest, encoding="utf-8") as fh:
        man = json.load(fh)
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(a.manifest))
    data = {}
    for name, info in sorted(man["runs"].items()):
        m = RUN.match(name)
        if not m:
            continue
        out = {}
        for p in info.get("artifacts", {}).values():
            if p.endswith(".w359.json"):
                out["probe"] = load(base, p)
            elif p.endswith(".gdpwhy.json"):
                continue  # GDP の内訳（参考）。判定には使わない
            elif p.endswith(".json"):
                out["summary"] = load(base, p)
        if "probe" in out and "collapse" in out.get("summary", {}):
            data.setdefault((m["scenario"], int(m["seed"])), {})[m["arm"]] = out

    tot = {
        arm: {k: 0 for k in SUMS} | {k: {} for k in DICTS} | {"collapse": 0, "kinds": {}}
        for arm in ARMS
    }
    peak = {arm: {} for arm in ARMS}  # "good|期間" → 買い手の島の値段 ÷ T0 の値段 の最大
    money = {arm: {} for arm in ARMS}  # (財, 段) → [売上 ÷ 契約の値段の額, 支払い ÷ 契約の値段の額]
    path = {arm: {} for arm in ARMS}  # (財, 段, ターン) → 値段 ÷ T0 の値段
    # (財, 段, 期間) → [ターン, 値段の倍率の和, 最大, 物価指数の和, 売れた量, 捨てた量]（量は契約のときに
    # 欲しがられていた量でそろえる）
    steps = {arm: {} for arm in ARMS}
    wastes = {arm: [] for arm in ARMS}  # 契約ごとの、捨てた量 ÷（売れた量 ＋ 捨てた量）
    cpi = []
    signed = 0
    lines = [
        "## full の組（切 → 入）",
        "",
        "「足りないのに下がった」は、足した契約で届いた食料が売りの半分以上だった島×財×ターンのうち、欲しい量が売りの "
        "1.1 倍以上なのに値段が 5% 以上下がった物（かっこ内は、足りなかった島×財×ターンの全部）。",
        "",
        "| 組 | 契約 | 足りないのに下がった | 食べられた割合 0.95 未満の島×ターン | 崩れ | 実質 GDP（最後の 50 ターン平均） "
        "| 人口（最後） | 物価指数（最後） |",
        "|---|---|---|---|---|---|---|---|",
    ]
    pairs = 0
    for key in sorted(data):
        arms = data[key]
        if any(arm not in arms for arm in ARMS):
            continue
        pairs += 1
        f = {arm: arms[arm]["probe"] for arm in ARMS}
        for arm in ARMS:
            t = tot[arm]
            counts = collapse(arms[arm])
            t["collapse"] += sum(counts.values())
            for k, v in counts.items():
                t["kinds"][k] = t["kinds"].get(k, 0) + v
            for k in SUMS:
                t[k] += f[arm].get(k, 0)
            for k in DICTS:
                for kk, v in (f[arm].get(k) or {}).items():
                    t[k][kk] = t[k].get(kk, 0) + v
            for k, v in (f[arm].get("buyer_peak") or {}).items():
                peak[arm][k] = max(v, peak[arm].get(k, 0.0))
            for c in f[arm]["contracts"]:
                acc = money[arm].setdefault((c["good"], c["level"]), [0.0, 0.0])
                scale = c["price"] * max(1, c["wanted"])  # 島の通貨と大きさをそろえる
                acc[0] += c["revenue"] * 1000 / scale
                acc[1] += c.get("paid", 0) * 1000 / scale
                out_, lost = (sum(by[i] for by in c["by"].values()) for i in (4, 5))
                if out_ + lost:
                    wastes[arm].append(lost / (out_ + lost))
                for p, by in c["by"].items():
                    got = steps[arm].setdefault((c["good"], c["level"], p), [0, 0.0, 0.0, 0.0, 0.0, 0.0])
                    for i in (0, 1, 3):
                        got[i] += by[i]
                    got[2] = max(got[2], by[2])
                    got[4] += by[4] / max(1, c["wanted"])
                    got[5] += by[5] / max(1, c["wanted"])
                for row in c["series"]:
                    if row[0] in MARKS:
                        path[arm].setdefault((c["good"], c["level"], row[0]), []).append(row[1] / c["price"])
        signed += len(f["off"]["contracts"])
        if f["off"].get("cpi_mean"):
            cpi.append(f["on"].get("cpi_mean", 0) / f["off"]["cpi_mean"])

        def seq(values):
            return " → ".join(values)

        fell = {x: total(f[x]["fell5"], "ours", kind="short", share="main") for x in ARMS}
        short = {x: total(f[x]["landed"], "ours", kind="short", share="main") for x in ARMS}
        cells = [
            f"{key[0]}-s{key[1]}",
            str(len(f["off"]["contracts"])),
            seq(f"{fell[x]:,}（{short[x]:,}）" for x in ARMS),
            seq(format(fed_count(f[x]["underfed"]), ",") for x in ARMS),
            seq(str(sum(collapse(arms[x]).values())) for x in ARMS),
            seq(format(f[x]["real_gdp"], ",.0f") for x in ARMS),
            seq(format(f[x]["population"], ",") for x in ARMS),
            seq(format(f[x].get("cpi_mean", 0), ".1f") for x in ARMS),
        ]
        lines.append("| " + " | ".join(cells) + " |")
    o, n = tot["off"], tot["on"]
    fell = {arm: total(tot[arm]["fell5"], "ours", kind="short", share="main") for arm in ARMS}
    short = {arm: total(tot[arm]["landed"], "ours", kind="short", share="main") for arm in ARMS}
    minor = {
        arm: [total(tot[arm][d], "ours", kind="short", share="minor") for d in ("landed", "fell5")] for arm in ARMS
    }
    fed = {arm: fed_count(tot[arm]["underfed"]) for arm in ARMS}
    gdp = n["real_gdp"] / o["real_gdp"] if o["real_gdp"] else 0.0
    people = n["population"] / o["population"] if o["population"] else 0.0
    cpi_mid = statistics.median(cpi) if cpi else 0.0
    waste = {arm: statistics.mean(wastes[arm]) if wastes[arm] else 0.0 for arm in ARMS}
    lines += [
        "",
        f"合計（切 → 入）: 契約 {signed} 本、足りないのに下がった {fell['off']:,}（{short['off']:,}）→ {fell['on']:,}"
        f"（{short['on']:,}）、契約ごとの傷んで捨てた割合の平均 {waste['off']:.2%} → {waste['on']:.2%}、食べられた割合 "
        f"0.95 未満の島×ターン {fed['off']:,} → {fed['on']:,}、崩れ {o['collapse']} → "
        f"{n['collapse']}、実質 GDP {gdp:.4f} 倍、人口 {people:.4f} 倍、物価指数の 入÷切 の中央値 {cpi_mid:.3f}、飢えで"
        f"亡くなった人 {o['starved']:,} → {n['starved']:,}",
        "",
        "## 参考（線の外）",
        "",
        "### 契約で届いた食料の、欲しい量と値段の動き（島×財×ターン、切 → 入）",
        "",
        "段は、契約の 1 ターンの量 ÷ 契約を結んだときに欲しがられていた量。届いた分が売りの半分に届かないターンも入る"
        f"（そのうち足りないのは {minor['off'][0]:,} → {minor['on'][0]:,}、5% 以上下がったのは {minor['off'][1]:,} → "
        f"{minor['on'][1]:,}。商社が安い指値で売る輸入の荷などが値段を決める）。",
        "",
        "| 財・期間 | 場面 | 回数 | 5% 以上下がった | 1% 以上下がった | 1% 以上上がった |",
        "|---|---|---|---|---|---|",
    ]
    for good, (label, _, _) in GOODS.items():
        for p in PERIODS:
            for kind, klabel in KINDS.items():
                cells = [
                    " → ".join(f"{total(tot[x][d], 'ours', good, None, p, kind):,}" for x in ARMS)
                    for d in ("landed", "fell5", "fell1", "rose1")
                ]
                lines.append(f"| {label}・{PERIOD_LABELS[p]} | {klabel} | " + " | ".join(cells) + " |")
    lines += ["", "| 段 | 足りない | うち 5% 以上下がった | 余る |", "|---|---|---|---|"]
    levels = sorted({lv for (_, lv) in money["off"]} | {lv for (_, lv) in money["on"]})
    for good, (label, _, _) in GOODS.items():
        for lv in levels:
            cells = [
                " → ".join(f"{total(tot[x][d], 'ours', good, str(lv), None, kind):,}" for x in ARMS)
                for d, kind in (("landed", "short"), ("fell5", "short"), ("landed", "glut"))
            ]
            lines.append(f"| {label} {lv} | " + " | ".join(cells) + " |")
    lines += [
        "",
        "### 契約の量の段ごとの、傷んで捨てた割合・値段の倍率・物価指数（切 → 入）",
        "",
        "捨てた割合は、国の倉庫で傷んで捨てた量 ÷（売れた量 ＋ 捨てた量）。値段の倍率は、契約のときの値段の何倍か。物価"
        "指数は、その段の契約がある島の平均（どの島も魚と肉の契約を 1 本ずつ持つので、もう片方の契約の分も入る）。",
        "",
        "| 財・段・期間 | 捨てた割合 | 値段の倍率の平均 | 同じ最大 | 物価指数の平均 | 物価の入÷切 |",
        "|---|---|---|---|---|---|",
    ]
    for good, (label, _, _) in GOODS.items():
        for lv in levels:
            for p in PERIODS:
                got = [steps[x].get((good, lv, p)) for x in ARMS]
                if not all(got) or not all(v[0] for v in got):
                    continue
                cpis = [v[3] / v[0] for v in got]
                cells = [
                    " → ".join(ratio(v[4] + v[5], v[5]) for v in got),
                    " → ".join(f"{v[1] / v[0]:.2f}" for v in got),
                    " → ".join(f"{v[2]:.1f}" for v in got),
                    " → ".join(f"{v:.1f}" for v in cpis),
                    ratio(*cpis),
                ]
                lines.append(f"| {label} {lv}・{PERIOD_LABELS[p]} | " + " | ".join(cells) + " |")
    lines += [
        "",
        "### 足した契約の荷の売れ行き（切 → 入）",
        "",
        "売れた割合は、売りに出した量のうち、そのターンに売れた量。残りは次のターンにまた売りに出す。",
        "",
        "| 財・段 | 場面 | 売れた割合 | 半分も売れなかった島×ターン |",
        "|---|---|---|---|",
    ]

    def cargo(x, d, good, lv, kind):
        return sum(tot[x][d].get(f"{good}|{lv}|{p}|{kind}", 0) for p in PERIODS)

    for good, (label, _, _) in GOODS.items():
        for lv in levels:
            for kind, klabel in KINDS.items():
                cells = [
                    " → ".join(ratio(cargo(x, "cargo", good, lv, kind), cargo(x, "cargo_sold", good, lv, kind)) for x in ARMS),
                    " → ".join(f"{cargo(x, 'cargo_stuck', good, lv, kind):,}" for x in ARMS),
                ]
                lines.append(f"| {label} {lv} | {klabel} | " + " | ".join(cells) + " |")
    lines += [
        "",
        "### 足りないターンの指値が何で止まったか（足した契約、届いた分が売りの半分以上。切の腕は、入なら付けた指値で数える）",
        "",
        "| | 切 | 入 |",
        "|---|---|---|",
    ]
    for k, label in HOLDS.items():
        cells = [format(tot[x]["guard"].get(f"ours|{k}|main", 0), ",") for x in ARMS]
        lines.append(f"| {label} | " + " | ".join(cells) + " |")
    cells = [format(tot[x]["cheap"].get("ours|main", 0), ",") for x in ARMS]
    lines.append("| （そのうち、今の値段に届かない注文が売りの量の内にあった） | " + " | ".join(cells) + " |")
    other = {
        x: [total(tot[x][d], "other", kind=k) for d, k in (("landed", None), ("landed", "short"), ("fell5", "short"))]
        for x in ARMS
    }
    lines += [
        "",
        "足した契約のほかに船で届いた食料と閉じた施設から引き取った食料（切 → 入）: 売りに出た島×財×ターン "
        f"{other['off'][0]:,} → {other['on'][0]:,}、足りない {other['off'][1]:,} → {other['on'][1]:,}、うち 5% 以上"
        f"下がった {other['off'][2]:,} → {other['on'][2]:,}",
        "",
        "### 契約の島の値段の道のり（値段 ÷ 契約を結んだときの値段の中央値、切 → 入。かっこ内は最大）",
        "",
        "| 財・段 | " + " | ".join(f"T{t}" for t in MARKS) + " |",
        "|---|" + "---|" * len(MARKS),
    ]
    for good, (label, _, _) in GOODS.items():
        for lv in levels:
            cells = []
            for t in MARKS:
                got = [path[x].get((good, lv, t), []) for x in ARMS]
                cells.append(
                    " → ".join(f"{statistics.median(v):.2f}（{max(v):.1f}）" if v else "-" for v in got)
                )
            lines.append(f"| {label} {lv} | " + " | ".join(cells) + " |")
    lines += [
        "",
        "### 国の受け取り ÷ 契約の支払い（契約の値段と欲しがられていた量でそろえた和の比）",
        "",
        "| 財・段 | 切 | 入 |",
        "|---|---|---|",
    ]
    for good, (label, _, _) in GOODS.items():
        for lv in levels:
            cells = []
            for x in ARMS:
                got, paid = money[x].get((good, lv), (0.0, 0.0))
                cells.append(ratio(paid, got))
            lines.append(f"| {label} {lv} | " + " | ".join(cells) + " |")
    lines += ["", "### 買い手の島（契約を足し、漁港と牧場を 1 度閉じた島）", "", "| | 切 | 入 | 入÷切 |", "|---|---|---|---|"]

    def row(label, vals, fmt="{:,.0f}"):
        lines.append(f"| {label} | {fmt.format(vals[0])} | {fmt.format(vals[1])} | {ratio(*vals)} |")

    for p in PERIODS:
        row(f"島×ターン（{PERIOD_LABELS[p]}）", [tot[x]["buyer_turns"].get(p, 0) for x in ARMS])
        for good, (label, kind, klabel) in GOODS.items():
            facs = [tot[x]["buyer_fac"].get(f"{kind}|{p}", 0) for x in ARMS]
            row(f"{klabel}の施設×ターン（{PERIOD_LABELS[p]}）", facs)
            rates = [
                tot[x]["buyer_rate"].get(f"{kind}|{p}", 0) / v / 1000 if v else 0.0
                for x, v in zip(ARMS, facs, strict=True)
            ]
            row("　稼働率の平均", rates, "{:.3f}")
            row(f"　{label}の産出", [tot[x]["buyer_made"].get(f"{good}|{p}", 0) for x in ARMS])
            row(f"　{label}の約定量", [tot[x]["buyer_volume"].get(f"{good}|{p}", 0) for x in ARMS])
            turns = [tot[x]["buyer_turns"].get(p, 0) for x in ARMS]
            prices = [
                tot[x]["buyer_price"].get(f"{good}|{p}", 0) / v if v else 0.0
                for x, v in zip(ARMS, turns, strict=True)
            ]
            row(f"　{label}の値段 ÷ 契約のときの値段（平均）", prices, "{:.3f}")
            row("　同じ値段の最大", [peak[x].get(f"{good}|{p}", 0.0) for x in ARMS], "{:.1f}")
            row(
                "　値段が契約のときの 5 倍以上だった島×ターン",
                [tot[x]["buyer_high"].get(f"{good}|{p}", 0) for x in ARMS],
            )
        row(f"食べられた割合 0.95 未満の島×ターン（{PERIOD_LABELS[p]}）", [tot[x]["buyer_underfed"].get(p, 0) for x in ARMS])
        turns = [tot[x]["buyer_turns"].get(p, 0) for x in ARMS]
        rest = [tot[x]["rest_turns"].get(p, 0) for x in ARMS]
        for d, label, base_turns in (
            ("buyer_fed", "食べられた割合の平均", turns),
            ("buyer_cpi", "物価指数の平均", turns),
            ("rest_cpi", "（買い手でない市場経済・混合経済の島の物価指数の平均）", rest),
        ):
            row(
                f"{label}（{PERIOD_LABELS[p]}）",
                [tot[x][d].get(p, 0) / v if v else 0.0 for x, v in zip(ARMS, base_turns, strict=True)],
                "{:.4f}" if d == "buyer_fed" else "{:.1f}",
            )
        row(f"実質 GDP の和（{PERIOD_LABELS[p]}）", [tot[x]["buyer_gdp"].get(p, 0) for x in ARMS])
        row(f"実質の産出の和（{PERIOD_LABELS[p]}）", [tot[x]["buyer_output"].get(p, 0) for x in ARMS])
    lines += ["", "### 世界", "", "| | 切 | 入 | 入÷切 |", "|---|---|---|---|"]
    for grp, label in GROUP_LABELS.items():
        for p in PERIODS:
            key = f"{grp}|{p}"
            row(f"{label}の食べられた割合 0.95 未満の島×ターン（{PERIOD_LABELS[p]}）", [tot[x]["underfed"].get(key, 0) for x in ARMS])
            row(f"{label}の実質の産出（{PERIOD_LABELS[p]}）", [tot[x]["real_output"].get(key, 0) for x in ARMS])
            row(f"{label}の実質 GDP の和（{PERIOD_LABELS[p]}）", [tot[x]["real_gdp_by"].get(key, 0) for x in ARMS])
    row("飢えで亡くなった人", [tot[x]["starved"] for x in ARMS])
    lines += [
        "",
        "### 参考の欄「買いたい量のうち買えなかった割合」（会議 #9482 の結論 #9614）",
        "",
        "島×ターンごとに、買いたい量（初めの値段で数えた額）のうち買えなかった割合。平均は割合の平均、裾は 20% 以上・50% "
        "以上の島×ターン、買えた額の割合は和の比、0 は買いたい量のなかった島×ターン。切 → 入。",
        "",
        "| 分け・期間 | 平均 | 20% 以上 | 50% 以上 | 買えた額の割合 | 0 |",
        "|---|---|---|---|---|---|",
    ]
    for grp, label in GROUP_LABELS.items():
        for cat, clabel in CATS:
            for p in PERIODS:
                u = [unmet(tot[x], cat, grp, p) for x in ARMS]
                cells = [
                    " → ".join(f"{v['sum'] / v['n']:.4f}" if v["n"] else "-" for v in u),
                    " → ".join(f"{v['tail20']:,}" for v in u),
                    " → ".join(f"{v['tail50']:,}" for v in u),
                    " → ".join(f"{v['got_real'] / v['want_real']:.4f}" if v["want_real"] else "-" for v in u),
                    " → ".join(f"{v['zero']:,}" for v in u),
                ]
                lines.append(f"| {label}・{clabel}（{PERIOD_LABELS[p]}） | " + " | ".join(cells) + " |")
    lines += ["", f"### ログの種類（差の大きい順に {LOG_LIST} 行）", "", "| 種類 | 切 | 入 | 入÷切 |", "|---|---|---|---|"]
    logs = set(o["log_kinds"]) | set(n["log_kinds"])
    for k in sorted(logs, key=lambda k: (-abs(n["log_kinds"].get(k, 0) - o["log_kinds"].get(k, 0)), k))[:LOG_LIST]:
        row(k, [tot[x]["log_kinds"].get(k, 0) for x in ARMS])
    kinds = sorted(set(o["kinds"]) | set(n["kinds"]))
    lines += [
        "",
        "### 崩れの種類（切 → 入）",
        "",
        "、".join(f"{k} {o['kinds'].get(k, 0)} → {n['kinds'].get(k, 0)}" for k in kinds) or "なし",
        "",
    ]
    whole = pairs == PAIRS

    def verdict(ok):
        return "hold" if not whole else ("pass" if ok else "fail")

    fed_limit = max(1.1 * fed["off"], fed["off"] + 30)
    result = {
        "lines": [
            {
                "id": "short_fell",
                "verdict": verdict(fell["off"] > 0 and fell["on"] <= FELL_LINE * fell["off"]),
                "note": f"切 {fell['off']:,}（足りない {short['off']:,} のうち）→ 入 {fell['on']:,}（足りない "
                f"{short['on']:,} のうち）、{ratio(fell['off'], fell['on'])} 倍",
            },
            {
                "id": "waste",
                "verdict": verdict(bool(wastes["on"]) and waste["on"] <= waste["off"] + WASTE_LINE),
                "note": f"切 {waste['off']:.2%} → 入 {waste['on']:.2%}（契約 {len(wastes['off'])} 本と {len(wastes['on'])} 本）",
            },
            {
                "id": "underfed",
                "verdict": verdict(fed["on"] <= fed_limit),
                "note": f"切 {fed['off']:,} → 入 {fed['on']:,}（内に収める上限 {fed_limit:,.0f}）",
            },
            {
                "id": "collapse",
                "verdict": verdict(n["collapse"] <= o["collapse"] + 30),
                "note": f"切 {o['collapse']} → 入 {n['collapse']}（{n['collapse'] - o['collapse']:+d}）",
            },
            {
                "id": "growth",
                "verdict": verdict(gdp >= 0.98 and people >= 0.98),
                "note": f"実質 GDP {gdp:.4f} 倍、人口 {people:.4f} 倍",
            },
            {
                "id": "cpi",
                "verdict": verdict(bool(cpi) and cpi_mid <= 1.05),
                "note": f"入÷切 の中央値 {cpi_mid:.3f}（{len(cpi)} 組）",
            },
        ]
    }
    if not whole:
        lines.insert(0, f"（{pairs} / {PAIRS} 組しかそろっていないので、判定は保留）\n")
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
