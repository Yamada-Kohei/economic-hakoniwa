"""lf2-rail2-1223 の集計: 線路を敷いた世界で、貨物駅（freight.rail、設計書 18 の段 2）を途中から入にした腕（rail）を、
段 1 だけの腕（track）と比べ、合格線（tally.json。1 回目の測り lf2-rail-1222 と同じ 7 本）を判定する。

- 仕組みの線（rail の腕だけで見る）: 駅のない時より島の運ぶ費用が減っているか（worth）・止まり続けていないか
  （moving）・計画の荷に届いた年に運賃が費用をまかなうか（pays）
- 世界の線（track → rail、full 16 組）: 崩れ・実質 GDP と人口・物価指数・食べられた割合 0.95 未満
- 参考: 線 pays のわけを読む数（中央の値・合計どうしの割合・運んだ荷で見た年・場面ごと・一番大きい赤字の年）、
  線路の長さと期間ごとの駅の数、財ごとの鉄道に乗りたかった割合、運べなかったわけ、運賃 ÷ GDP と人、駅の知らせ
"""

import argparse
import json
import os
import re
import statistics

RUN = re.compile(r"^lf2b-(?P<arm>track|rail)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
PAIRS = 16
LENGTHS = (16, 32, 64)
YEAR = 12  # 見込みを数え直すターンの間隔（rail_probe.py と同じ）
AFTER = ("p2", "p3")  # 切り替えの後（最初の 100 ターンと、その後）
PERIOD_LABELS = {"p2": "切り替えから 100 ターン", "p3": "その後"}
CAUSE_LABELS = {"capacity": "扱える量", "staff": "人", "fuel": "燃料", "track": "線路切れ", "halted": "災害など"}
LOG_LABELS = {
    "station_placed": "駅が置かれた島",
    "station_not_needed": "荷が少なく、置かれなかった島",
    "station_not_placed": "空いた平地がなく、置かれなかった島",
    "rail_shrunk": "線路の網が縮んだ知らせ",
}


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def ratio(a, b, fmt="{:.3f}"):
    return fmt.format(b / a) if a else "-"


def share(a, b, fmt="{:.1%}"):
    return fmt.format(a / b) if b else "-"


def collapse(run):
    return sum(((run["summary"].get("collapse") or {}).get("counts") or {}).values())


def after(d):
    """期間ごとの数の、切り替えの後の和。"""
    return sum(d.get(p, 0) for p in AFTER)


def total(runs, table, name, lengths=LENGTHS, periods=AFTER, prefix=""):
    """表 table の "名前|長さ|期間" の和（prefix は島の表の、駅のある島 s・ない島 n）。"""
    keys = [f"{name}|{prefix}{length}|{p}" for length in lengths for p in periods]
    return sum(run["probe"][table].get(k, 0) for run in runs for k in keys)


def years(runs, lengths=LENGTHS):
    """駅のある島の 1 年の行のうち、計画の荷に届いた年と、届かない年。"""
    found = [
        row
        for run in runs
        for row in run["probe"]["rows"]
        if "gain" in row and run["probe"]["tiles"] and length_of(row["island"]) in lengths
    ]
    reached = [r for r in found if r["year_asked"] >= r["planned"]]
    return reached, [r for r in found if r["year_asked"] < r["planned"]]


def margins(rows):
    """年ごとの、利益 ÷ 売上（国ごとに通貨と物価が違うので、額のまま足さない）。"""
    return [r["year_profit"] / r["year_sales"] for r in rows if r["year_sales"] > 0]


def weighted(rows):
    """利益と売上を、それぞれ島の 1 年の GDP で割って足してから割った割合（売上が 0 の年も入る）。"""
    seen = [r for r in rows if r["gdp"] > 0]
    sales = sum(r["year_sales"] / r["gdp"] for r in seen)
    return sum(r["year_profit"] / r["gdp"] for r in seen) / sales if sales else 0.0


def median(values):
    return statistics.median(values) if values else 0.0


def mean(values):
    return statistics.mean(values) if values else 0.0


def length_of(island):
    return LENGTHS[island % len(LENGTHS)]


def compare(data):
    """track と rail がそろった組の、組ごとの表と合計。"""
    keys = [k for k in sorted(data) if {"track", "rail"} <= set(data[k])]
    rows, cpi = [], []
    tot = {arm: dict.fromkeys(("collapse", "gdp", "people", "underfed"), 0) for arm in ("track", "rail")}
    for key in keys:
        pair = [data[key][arm] for arm in ("track", "rail")]
        a, b = (run["probe"] for run in pair)
        for arm, run in zip(("track", "rail"), pair, strict=True):
            tot[arm]["collapse"] += collapse(run)
            tot[arm]["gdp"] += run["probe"]["real_gdp"]
            tot[arm]["people"] += run["probe"]["population"]
            tot[arm]["underfed"] += after(run["probe"]["underfed"])
        if a.get("cpi_mean"):
            cpi.append(b["cpi_mean"] / a["cpi_mean"])
        fees = [
            sum(total([run], "island", "fee_gdp", prefix=s) for s in "sn")
            / max(1, sum(total([run], "island", "n", prefix=s) for s in "sn"))
            for run in pair
        ]
        placed = sum(1 for _, _, kind, _ in b["logs"] if kind == "station_placed")
        cells = [
            f"{key[0]}-s{key[1]}",
            f"{sum(b['tiles'].values()):,}",
            f"{placed} / {sum(1 for v in b['tiles'].values() if v)}",
            " → ".join(f"{v:.2%}" for v in fees),
            " → ".join(f"{after(d['underfed']):,}" for d in (a, b)),
            " → ".join(str(collapse(run)) for run in pair),
            " → ".join(f"{d['real_gdp']:,.0f}" for d in (a, b)),
            " → ".join(f"{d['population']:,}" for d in (a, b)),
            " → ".join(f"{d['cpi_mean']:.1f}" for d in (a, b)),
        ]
        rows.append("| " + " | ".join(cells) + " |")
    o, n = tot["track"], tot["rail"]
    return {
        "keys": keys,
        "rows": rows,
        "tot": tot,
        "rail": [data[k]["rail"] for k in keys],
        "track": [data[k]["track"] for k in keys],
        "gdp": n["gdp"] / o["gdp"] if o["gdp"] else 0.0,
        "people": n["people"] / o["people"] if o["people"] else 0.0,
        "cpi": cpi,
        "cpi_mid": statistics.median(cpi) if cpi else 0.0,
    }


def pair_table(c):
    o, n = c["tot"]["track"], c["tot"]["rail"]
    return [
        f"## 段 1 だけ → 段 2 も入（{len(c['keys'])} / {PAIRS} 組。どちらも同じ線路を敷いた世界）",
        "",
        "運賃 ÷ GDP（線路のある島×ターンの割合の平均。貨物駅の分も入れる）と 0.95 未満は、切り替えの後だけ。",
        "",
        "| 組 | 線路のマスの合計 | 駅の置かれた島 | 運賃 ÷ GDP | 食べられた割合 0.95 未満の島×ターン | 崩れ "
        "| 実質 GDP（最後の 50 ターン平均） | 人口（最後） | 物価指数（最後） |",
        "|---|---|---|---|---|---|---|---|---|",
        *c["rows"],
        "",
        f"合計: 崩れ {o['collapse']} → {n['collapse']}、0.95 未満 {o['underfed']:,} → {n['underfed']:,}、実質 GDP "
        f"{c['gdp']:.4f} 倍、人口 {c['people']:.4f} 倍、物価指数の比の中央値 {c['cpi_mid']:.3f}",
        "",
    ]


def station_tables(c):
    """線路の長さと期間ごとの、駅の動き。"""
    runs = c["rail"]
    lines = [
        "## 貨物駅（段 2 も入の腕、駅のある島×ターン）",
        "",
        "荷と走る量は計算のトン。「半分も運べない」は、始めの 6 ターンと、災害・線路が切れたターンを除いた駅×ターンのうち。",
        "",
        "| 線路・期間 | 駅×ターン | 運べた割合の平均 | 半分も運べない | 鉄道の割合（重さ × 道のり） | 運びたかった荷 "
        "| 運んだ荷 | 計画の荷に届いた | 利益が 0 以上 | 燃料が 0 | 駅の人 |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for length in LENGTHS:
        for p in AFTER:

            def num(name, length=length, p=p):
                return total(runs, "station", name, (length,), (p,))

            n = num("n")
            cells = [
                f"{length} マス（{PERIOD_LABELS[p]}）",
                f"{n:,}",
                share(num("share"), n),
                share(num("stuck"), num("counted")),
                share(num("rail_share"), n),
                share(num("asked"), n, "{:,.0f}"),
                share(num("moved"), n, "{:,.0f}"),
                share(num("filled"), n),
                share(num("ok"), n),
                share(num("dry"), n),
                share(num("workers"), n, "{:,.0f}"),
            ]
            lines.append("| " + " | ".join(cells) + " |")
    lines += [
        "",
        "### 1 年（12 ターン）ごとの損得",
        "",
        "「得」は、その時の荷のまま駅のない時と比べて、島の運ぶ費用（減るトラックの運賃 − 駅の費用）が減っている年。",
        "",
        "| 線路 | 駅×年 | 得の年 | 得 ÷ GDP（平均） | 計画の荷に届いた年: 数・黒字・利益 ÷ 売上 "
        "| 届かない年: 数・黒字・利益 ÷ 売上 | 駅のない島×年 | そのうち、置けば得 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for length in LENGTHS:
        n = total(runs, "yearly", "n", (length,))
        reached, short = years(runs, (length,))
        none = total(runs, "yearly", "none_n", (length,))
        cells = [
            f"{length} マス",
            f"{n:,}",
            share(total(runs, "yearly", "worth", (length,)), n),
            share(total(runs, "yearly", "gain", (length,)), n, "{:.2%}"),
            *(
                f"{len(xs):,}・{share(sum(r['year_profit'] >= 0 for r in xs), len(xs))}・{mean(margins(xs)):+.1%}"
                for xs in (reached, short)
            ),
            f"{none:,}",
            share(total(runs, "yearly", "none_worth", (length,)), none),
        ]
        lines.append("| " + " | ".join(cells) + " |")
    causes = {}
    kinds = {}
    for run in runs:
        for key, v in run["probe"]["causes"].items():
            name = key.split("|")[0]
            causes[name] = causes.get(name, 0) + v
        for _, _, kind, _ in run["probe"]["logs"]:
            kinds[kind] = kinds.get(kind, 0) + 1
    return [
        *lines,
        "",
        "全部は運べなかったわけ（駅×ターン）: "
        + ("、".join(f"{CAUSE_LABELS.get(k, k)} {v:,}" for k, v in sorted(causes.items(), key=lambda x: -x[1])) or "なし"),
        "",
        "駅の知らせ: " + ("、".join(f"{label} {kinds.get(k, 0):,}" for k, label in LOG_LABELS.items())),
        "",
    ]


def must_see(c):
    """参考のうち、結果を読む時に必ず見る所（ネオンの見直し #9784）。"""
    runs = c["rail"]
    reached, short = years(runs)
    red = [r["year_profit"] / (r["gdp"] * YEAR) for r in short if r["year_profit"] < 0 and r["gdp"] > 0]
    kinds = [kind for run in runs for _, _, kind, _ in run["probe"]["logs"]]
    laid = sum(1 for run in runs for v in run["probe"]["tiles"].values() if v)
    lost, fell = margins(short), sum(r["year_profit"] < 0 for r in short)
    middle = statistics.median(lost) if lost else 0.0
    return [
        "### 必ず見る所",
        "",
        f"- 計画の荷に届いた駅×年: {len(reached):,} / {len(reached) + len(short):,}"
        f"（{share(len(reached), len(reached) + len(short))}）",
        f"- 届かなかった駅×年: 赤字 {fell:,} / {len(short):,}、利益 ÷ 売上は平均 {mean(lost):+.1%}・中央 {middle:+.1%}、"
        f"赤字の年の赤字は島の GDP の平均 {-mean(red):.3%}",
        f"- 駅を置いた島: {kinds.count('station_placed'):,} / 線路のある島 {laid:,}（荷が少なくて置かない "
        f"{kinds.count('station_not_needed'):,}、空いた平地がない {kinds.count('station_not_placed'):,}）",
        "- 運べなかったわけの内訳は上の「全部は運べなかったわけ」、財ごとの鉄道の割合は次の表",
        "",
    ]


def stops_of(r):
    """荷の半分も運べなかったターンの数（燃料切れ・人の不足・災害や線路切れ）。1 回目の記録にはない。"""
    return "・".join(str(r.get(f"year_{k}", "-")) for k in ("dry", "few", "halted"))


def costs_table(reached):
    """計画の荷に届いた年の費用の内訳 ÷ 売上（年ごとの割合の中央の値）を、赤字と、燃料切れのあった年で分ける。"""
    rows = [r for r in reached if r["year_sales"] > 0 and "year_wages" in r]
    if not rows:
        return ["（費用の内訳は、この記録にはない）"]
    loss = [r for r in rows if r["year_profit"] < -0.05 * r["year_sales"]]
    groups = {
        "全部": rows,
        "5% を越える赤字・燃料切れの月があった": [r for r in loss if r["year_dry"]],
        "5% を越える赤字・燃料切れはなく、災害や線路切れの月があった": [
            r for r in loss if r["year_halted"] and not r["year_dry"]
        ],
        "5% を越える赤字・どちらもない": [r for r in loss if not r["year_dry"] and not r["year_halted"]],
        "売上を越える赤字・燃料切れの月がない": [r for r in loss if not r["year_dry"] and r["year_profit"] < -r["year_sales"]],
    }
    lines = ["| 計画の荷に届いた年 | 年 | 利益 | 人 | 燃料 | 設備の傷み | 運べた割合 |", "|---|---|---|---|---|---|---|"]
    for label, found in groups.items():
        if not found:
            lines.append(f"| {label} | 0 | - | - | - | - | - |")
            continue
        cells = [median([r[f"year_{k}"] / r["year_sales"] for r in found]) for k in ("profit", "wages", "fuel", "wear")]
        moved = median([r["year_moved"] / r["year_asked"] for r in found])
        lines.append(f"| {label} | {len(found):,} | " + " | ".join(f"{v:.1%}" for v in [*cells, moved]) + " |")
    return ["費用の内訳（÷ 売上。年ごとの割合の中央の値）:", "", *lines]


def pays_why(c):
    """線 pays のわけを読むための参考（合否には使わない）。利益 ÷ 売上 の平均は、売上がほぼ 0 の年 1 つで大きく動く。"""
    reached, _ = years(c["rail"])
    found, moved = margins(reached), [r for r in reached if r.get("year_moved", 0) >= r["planned"]]
    lines = [
        "### 線 pays のわけを読む数（計画の荷に届いた年。合否には使わない）",
        "",
        f"- 利益 ÷ 売上: 平均 {mean(found):+.1%}・中央 {median(found):+.1%}・合計どうし {weighted(reached):+.1%}"
        "（利益と売上を、それぞれ島の GDP で割って足してから割る）",
        f"- 運んだ荷（運びたかった荷 × 運べた割合）も計画の荷に届いた年: {len(moved):,} / {len(reached):,}、利益 ÷ 売上は"
        f"平均 {mean(margins(moved)):+.1%}・中央 {median(margins(moved)):+.1%}・合計どうし {weighted(moved):+.1%}",
        f"- 売上が 0 の年（平均に入らない）: {sum(r['year_sales'] <= 0 for r in reached):,}",
        "",
        "| 場面 | 年 | 平均 | 中央 | 合計どうし | 売上の 5% を越える赤字 | 燃料切れが半年以上の年 |",
        "|---|---|---|---|---|---|---|",
    ]
    worst = []
    for scenario in sorted({k[0] for k in c["keys"]}):
        here = [run for key, run in zip(c["keys"], c["rail"], strict=True) if key[0] == scenario]
        rows, _ = years(here)
        m = margins(rows)
        lines.append(
            f"| {scenario} | {len(rows):,} | {mean(m):+.1%} | {median(m):+.1%} | {weighted(rows):+.1%} "
            f"| {share(sum(v < -0.05 for v in m), len(m))} | {sum(r.get('year_dry', 0) >= YEAR / 2 for r in rows):,} |"
        )
    for key, run in zip(c["keys"], c["rail"], strict=True):
        rows, _ = years([run])
        worst += [(r["year_profit"] / r["year_sales"], f"{key[0]}-s{key[1]}", r) for r in rows if r["year_sales"] > 0]
    worst.sort(key=lambda found: found[0])
    lines += ["", *costs_table(reached), "", "利益 ÷ 売上 が一番低い 10 年:"]
    lines += [
        "",
        "| 組・島・ターン | 利益 ÷ 売上 | 売上 | 利益 | 利益 ÷ 島の GDP | 運びたかった荷・運んだ荷・計画の荷 "
        "| 燃料切れ・人の不足・止まったターン | 年の終わりの人・わけ |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for m, name, r in worst[:10]:
        lines.append(
            f"| {name}・{r['island']}・T{r['turn']} | {m:+,.2f} 倍 | {r['year_sales']:,} | {r['year_profit']:,} "
            f"| {share(r['year_profit'], r['gdp'] * YEAR, '{:+.3%}')} "
            f"| {r['year_asked']:,.0f}・{r.get('year_moved', 0):,.0f}・{r['planned']:,.0f} | {stops_of(r)} "
            f"| {r['workers']:,} 人・{CAUSE_LABELS.get(r['cause'], 'なし')} |"
        )
    return [*lines, ""]


def goods_table(c):
    goods = {}
    for run in c["rail"]:
        for good, row in run["probe"]["goods"].items():
            kept = goods.setdefault(good, [0.0, 0.0, 0.0])
            for k in range(3):
                kept[k] += row[k]
    whole = sum(v[0] for v in goods.values())
    lines = [
        "### 財ごとの、鉄道に乗りたかった重さ（線路のある世界の約定、切り替えの後）",
        "",
        "| 財 | 約定の重さの割合 | そのうち鉄道に乗りたかった割合 | 平均の線路の道のり（マス） |",
        "|---|---|---|---|",
    ]
    for good, (tons, asked, haul) in sorted(goods.items(), key=lambda x: -x[1][0]):
        lines.append(f"| {good} | {share(tons, whole)} | {share(asked, tons)} | {share(haul, asked, '{:.1f}')} |")
    return [*lines, ""]


def island_table(c):
    """線路のある島の、運賃と人（駅が置かれた島とそうでない島に分ける。組の両方の腕を同じ島で比べる）。"""
    groups = {"駅が置かれた島": [], "駅のない島": []}
    for track, rail in zip(c["track"], c["rail"], strict=True):
        a, b = track["probe"], rail["probe"]
        placed = {str(i) for _, i, kind, _ in b["logs"] if kind == "station_placed"}
        for i, tiles in b["tiles"].items():
            if not tiles:
                continue
            fees = [mean([r["fee"] / r["gdp"] for r in d["rows"] if str(r["island"]) == i and r["gdp"] > 0]) for d in (a, b)]
            if fees[0] > 0:
                groups["駅が置かれた島" if i in placed else "駅のない島"].append((fees[1] / fees[0], *fees))
    lines = [
        "### 線路のある島の運賃 ÷ GDP（12 ターンごとの平均、段 1 だけ → 段 2 も入）",
        "",
        "| | 島 | 平均 | 比の中央 | 比の四分の一〜四分の三 | 比の最小〜最大 |",
        "|---|---|---|---|---|---|",
    ]
    for label, found in groups.items():
        if len(found) < 2:
            lines.append(f"| {label} | {len(found)} | - | - | - | - |")
            continue
        ratios = sorted(r for r, _, _ in found)
        low, mid, high = statistics.quantiles(ratios, n=4)
        means = [mean([f[k] for f in found]) for k in (1, 2)]
        lines.append(
            f"| {label} | {len(found)} | {means[0]:.2%} → {means[1]:.2%} | {mid:.2f} | {low:.2f}〜{high:.2f} "
            f"| {ratios[0]:.2f}〜{ratios[-1]:.2f} |"
        )
    cells = []
    for name, fmt in (("surcharged", "{:.1%}"), ("surcharge", "{:.3f}"), ("drivers", "{:,.0f}"), ("rail_people", "{:,.0f}")):
        both = []
        for runs in (c["track"], c["rail"]):
            n = sum(total(runs, "island", "n", prefix=s) for s in "sn")
            both.append(share(sum(total(runs, "island", name, prefix=s) for s in "sn"), n, fmt))
        cells.append(" → ".join(both))
    return [
        *lines,
        "",
        f"線路のある島×ターンの、割り増しが出た割合 {cells[0]}、割り増しの平均 {cells[1]} 倍、運転手 {cells[2]} 人、"
        f"駅の人 {cells[3]} 人",
        "",
    ]


def verdicts(c):
    whole = len(c["keys"]) == PAIRS
    o, n, runs = c["tot"]["track"], c["tot"]["rail"], c["rail"]

    def line(name, ok, note):
        return {"id": name, "verdict": "hold" if not whole else ("pass" if ok else "fail"), "note": note}

    seen, worth = total(runs, "yearly", "n"), total(runs, "yearly", "worth")
    counted, stuck = total(runs, "station", "counted"), total(runs, "station", "stuck")
    reached, _ = years(runs)
    margin = margins(reached)
    deep = sum(m < -0.05 for m in margin)
    limit = max(1.1 * o["underfed"], o["underfed"] + 30)
    return [
        line("worth", seen > 0 and worth >= 0.8 * seen, f"得の年 {worth:,} / {seen:,}（{share(worth, seen)}）"),
        line(
            "moving",
            counted > 0 and stuck <= 0.1 * counted,
            f"半分も運べない {stuck:,} / {counted:,} 駅×ターン（{share(stuck, counted)}）",
        ),
        line(
            "pays",
            bool(margin) and mean(margin) >= 0 and deep <= 0.1 * len(margin),
            f"利益 ÷ 売上の平均 {mean(margin):+.1%}、売上の 5% を越える赤字 {deep:,} / {len(margin):,} 年"
            f"（{share(deep, len(margin))}）",
        ),
        line(
            "collapse",
            n["collapse"] <= o["collapse"] + 30,
            f"{o['collapse']} → {n['collapse']}（{n['collapse'] - o['collapse']:+d}）",
        ),
        line("growth", c["gdp"] >= 0.98 and c["people"] >= 0.98, f"実質 GDP {c['gdp']:.4f} 倍、人口 {c['people']:.4f} 倍"),
        line("cpi", bool(c["cpi"]) and c["cpi_mid"] <= 1.05, f"比の中央値 {c['cpi_mid']:.3f}（{len(c['cpi'])} 組）"),
        line("underfed", n["underfed"] <= limit, f"{o['underfed']:,} → {n['underfed']:,}（内に収める上限 {limit:,.0f}）"),
    ]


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
            if p.endswith(".lf2.json"):
                out["probe"] = load(base, p)
            elif p.endswith(".json"):
                out["summary"] = load(base, p)
        if "probe" in out and "summary" in out:
            data.setdefault((m["scenario"], int(m["seed"])), {})[m["arm"]] = out
    c = compare(data)
    apart = [*pays_why(c), *must_see(c), *goods_table(c), *island_table(c)]
    lines = [*pair_table(c), *station_tables(c), "## 参考（線の外）", "", *apart]
    if len(c["keys"]) != PAIRS:
        lines.insert(0, f"（{len(c['keys'])} / {PAIRS} 組しかそろっていないので、線の判定は保留）\n")
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump({"lines": verdicts(c)}, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
