"""fx108-branch の集計: 2 番目の圏からの輸入（FX-108、段 2）を、段 1（FX-107）が入の世界の途中から
足した枝と、足さない土台とで比べる。途中から段 1 を入にした枝（one）も同じ形で見る。合格線は
tally.json（回す前に決めた物）。

- 額は決まった値段で足した物。w1 は写してから 1〜12 ターン目、w2 は 13〜60 ターン目。線は、書いて
  いない限り w2 の 16 組の合計の比で見る。
- ± は、組を 1 つずつ抜いて見た揺れ（ジャックナイフの標準誤差）。品切れの線は、揺れが 0.01 を
  超えたら、合否を付けずに保留にする（線の幅 0.02 に対して粗すぎるため）。
- 保留（hold）: 出力の無い組がある、枝のターン数か写したターンが決めた形と違う。"""

import argparse
import json
import math
import os
import re
import statistics

RUN = re.compile(
    r"^fx108-(?P<kind>two|one)-(?P<scenario>[a-z]+)-(?P<pattern>[op])-s(?P<seed>[0-9]+)$"
)
KINDS = {"two": ("one", "two", 16), "one": ("off", "one", 4)}  # 種類 → 土台・枝・組の数
# 種類 → 写すターン（長い場面, 300 ターンの場面）
POINTS = {
    "two": ([100, 180, 260, 340, 420], [100, 170, 240]),
    "one": ([120, 240, 360], [120, 240, 360]),
}
SHORT_SCENES, WINDOW = ("independent", "war"), 60
SHORTAGE, NOISE = 1.02, 0.01
KEEP, CPI = 0.98, 1.05
LEFT, PLANNED, TRADERS = 0.80, 0.95, 1.10
GONE, GONE_MORE = 1.20, 10
CAP_WHY = {
    "limit": "島に置ける数の上限",
    "building": "前の 1 社がまだ建っている",
    "young": "商社の記録のターン数が足りない",
    "not_paying": "扱った重さが 8 割に届かず、取り逃した儲けも参入の線に届かない",
    "funds": "資産を持つ層が出資できない",
    "office": "空いたオフィス街のマスがない",
    "open": "次の参入の段で開く",
    "no_trader": "動いている商社がない",
}


def parts(key):
    """「組|組|b<ターン>.<期間>」や頭に財の付くキーを、語の集まりにする。"""
    out = set()
    for p in key.split("|"):
        out.update(p.split("."))
    return out


def pick(table, *want):
    return sum(v for k, v in (table or {}).items() if set(want) <= parts(k))


def ratio(a, b):
    return a / b if b else 0.0


class Kind:
    """同じ種類（土台と枝の組み合わせ）の組の集まり。"""

    def __init__(self, kind, runs):
        self.kind = kind
        self.trunk, self.branch, self.want = KINDS[kind]
        self.runs = runs  # 組 → 出力

    def lane(self, run, side):
        return self.runs[run]["lanes"][self.branch if side else self.trunk]

    def total(self, side, table, want, runs=None):
        return sum(pick(self.lane(r, side).get(table), *want) for r in (runs or self.runs))

    def rate(self, table, want, over=None, runs=None):
        """枝 ÷ 土台。over があれば、割合どうしの比。"""
        got = [self.total(side, table, want, runs) for side in (0, 1)]
        if over:
            base = [self.total(side, over, want, runs) for side in (0, 1)]
            got = [ratio(got[side], base[side]) for side in (0, 1)]
        return ratio(got[1], got[0])

    def noise(self, table, want, over=None):
        n = len(self.runs)
        if n < 2:
            return float("inf")
        left = [self.rate(table, want, over, [r for r in self.runs if r != o]) for o in self.runs]
        mean = statistics.mean(left)
        return math.sqrt((n - 1) / n * sum((v - mean) ** 2 for v in left))

    def shown(self, table, want, over=None):
        return f"{self.rate(table, want, over):.3f} ± {self.noise(table, want, over):.3f}"

    def ends(self, name):
        """枝の終わりの値（組 × 写したターンごとに、土台と枝）。"""
        out = []
        for r in self.runs:
            a, b = (self.lane(r, side)["ends"] for side in (0, 1))
            out += [(a[k][name], b[k][name]) for k in a if k in b]
        return out

    def life(self):
        pop = self.ends("population")
        cpi = [ratio(b, a) for a, b in self.ends("price_index") if a]
        return (
            self.rate("real_gdp", ("w2",)),
            ratio(sum(b for _, b in pop), sum(a for a, _ in pop)),
            statistics.median(cpi) if cpi else 0.0,
        )

    def problems(self):
        out = []
        if len(self.runs) < self.want:
            names = f"土台 {self.trunk}・枝 {self.branch}"
            out.append(f"{names} の組が {len(self.runs)}（{self.want} のはず）")
        for r, data in self.runs.items():
            marks = POINTS[self.kind][data["scenario"] in SHORT_SCENES]
            ends = {len(self.lane(r, side)["ends"]) for side in (0, 1)}
            if data["points"] != marks or data["window"] != WINDOW or ends != {len(marks)}:
                out.append(f"{r} の写したターンか枝の長さが、決めた形と違う")
        return out


HOME = ("home_unmet", "home_demand")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest")
    ap.add_argument("--out")
    a = ap.parse_args()
    with open(a.manifest, encoding="utf-8") as fh:
        man = json.load(fh)
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(a.manifest))
    found = {"two": {}, "one": {}}
    for name, info in sorted(man["runs"].items()):
        m = RUN.match(name)
        for p in info.get("artifacts", {}).values():
            if m and p.endswith(".fx108.json"):
                shape = "重ね 3 つ" if m["pattern"] == "o" else "公開の形"
                with open(os.path.join(base, p), encoding="utf-8") as fh:
                    found[m["kind"]][f"{m['scenario']} {shape} 種 {m['seed']}"] = json.load(fh)
    two, one = Kind("two", found["two"]), Kind("one", found["one"])
    lines = []
    for title, kind in (
        ("段 2 を途中から足す（段 1 が入の世界が土台）", two),
        ("段 1 を途中から入にする（両方切の世界が土台）", one),
    ):
        lines += _table(title, kind)
    lines += _points(two) + _goods(two) + _capacity(two) + _unmet(two)
    seconds = {}
    for name, kind in (("段 2", two), ("段 1", one)):
        spent = [sum(kind.lane(r, side)["seconds"] for r in kind.runs) for side in (0, 1)]
        seconds[name] = ratio(spent[1], spent[0])
    lines += [
        "",
        "計算の時間（同じプログラムの中で交互に回した CPU。土台に対する比）: "
        + "・".join(f"{k} {v:.3f}" for k, v in seconds.items()),
    ]

    result = {"lines": []}

    def line(name, kinds, oks, text, hold=()):
        notes = [p for k in kinds for p in k.problems()] + list(hold)
        verdict = "hold" if notes else ("pass" if all(oks) else "fail")
        note = text + (f"（保留: {'、'.join(notes)}）" if notes else "")
        result["lines"].append({"id": name, "verdict": verdict, "note": note})

    oks, texts, rough = [], [], []
    for label, side in (("2 つ以上の圏の島", "multi"), ("1 つの圏だけの島", "single")):
        want = (side, "w2")
        rate, se = two.rate(HOME[0], want, HOME[1]), two.noise(HOME[0], want, HOME[1])
        oks.append(rate <= SHORTAGE)
        texts.append(f"{label} {rate:.4f} ± {se:.4f} 倍")
        if se > NOISE:
            rough.append(f"{label}の揺れ {se:.4f} が {NOISE} を超えた")
    line("two_shortage", [two], oks, "・".join(texts), rough)
    got = two.rate("got", ("multi", "w2"))
    line("two_imports", [two], [got >= 1.0], f"{got:.4f} 倍")
    left = two.rate("alt", ("multi", "other", "w2"))
    line("two_left", [two], [left <= LEFT], f"{left:.4f} 倍")
    planned = two.rate("got", ("planned", "w2"))
    line("two_planned", [two], [planned >= PLANNED], f"{planned:.4f} 倍")
    cost = [two.total(s, "trader_loss", ()) + two.total(s, "trader_waste", ()) for s in (0, 1)]
    gone = [
        sum(two.total(s, "traders_closed", (k,)) for k in ("facility_bankrupt", "facility_closing"))
        for s in (0, 1)
    ]
    line(
        "two_traders",
        [two],
        [ratio(cost[1], cost[0]) <= TRADERS, gone[1] <= max(GONE * gone[0], gone[0] + GONE_MORE)],
        f"赤字と廃棄の和 {ratio(cost[1], cost[0]):.4f} 倍・"
        f"倒産した ＋ 閉じた数 {gone[0]} → {gone[1]}",
    )
    gdp, pop, cpi = two.life()
    line(
        "two_life",
        [two],
        [gdp >= KEEP, pop >= KEEP, cpi <= CPI],
        f"実質 GDP {gdp:.4f} 倍・人口 {pop:.4f} 倍・物価指数の比の中央値 {cpi:.4f}",
    )
    short = {w: one.rate(HOME[0], (w,), HOME[1]) for w in ("w1", "w2")}
    gdp, pop, cpi = one.life()
    line(
        "one_midway",
        [one],
        [max(short.values()) <= SHORTAGE, gdp >= KEEP, pop >= KEEP, cpi <= CPI],
        f"買えなかった割合 1〜12 ターン目 {short['w1']:.4f} 倍・"
        f"13〜60 ターン目 {short['w2']:.4f} 倍、実質 GDP {gdp:.4f} 倍・"
        f"人口 {pop:.4f} 倍・物価指数の比の中央値 {cpi:.4f}",
    )
    bad = [
        [sum(k.lane(r, s)[key] for k in (two, one) for r in k.runs) for s in (0, 1)]
        for key in ("bop_mismatch", "check_problem_turns")
    ]
    line(
        "both_books",
        [two, one],
        [b <= t for t, b in bad],
        "国際収支の食い違い（島×ターン）・確かめの問題のターン "
        + "・".join(f"{t} → {b}" for t, b in bad),
    )
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines).lstrip("\n") + "\n")
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=1)


def _table(title, kind):
    """組ごとの比（w2）と、期間ごとの合計の比。"""
    if not kind.runs:
        return ["", f"## {title}", "", "出力が無い。"]
    rows = (
        ("2 つ以上の圏の島に届いた輸入", "got", ("multi",), None),
        ("1 つの圏だけの島に届いた輸入", "got", ("single",), None),
        ("全部の島に届いた輸入", "got", (), None),
        ("計画経済の島に届いた輸入", "got", ("planned",), None),
        ("届かず、別の圏に買える売れ残りがあった額", "alt", ("multi",), None),
        ("そのうち市場経済・混合経済の島", "alt", ("multi", "other"), None),
        ("圏で売れた輸出（2 つ以上の圏の島）", "sold", ("multi",), None),
        ("島の市場で買えなかった割合（2 つ以上の圏の島）", HOME[0], ("multi",), HOME[1]),
        ("同じ割合（1 つの圏だけの島）", HOME[0], ("single",), HOME[1]),
        ("同じ割合（全部の島）", HOME[0], (), HOME[1]),
        ("島の市場の買いたい量（2 つ以上の圏の島）", HOME[1], ("multi",), None),
        ("実質 GDP（2 つ以上の圏の島）", "real_gdp", ("multi",), None),
        ("実質 GDP（1 つの圏だけの島）", "real_gdp", ("single",), None),
        ("実質 GDP（全部の島）", "real_gdp", (), None),
        ("商社の赤字の和", "trader_loss", (), None),
        ("商社が廃棄した荷の額", "trader_waste", (), None),
    )
    out = [
        "",
        f"## {title}",
        "",
        "枝 ÷ 土台。± は組を 1 つずつ抜いた揺れ。",
        "",
        "| 見る物 | 写してから 1〜12 ターン目 | 13〜60 ターン目 |",
        "|---|---|---|",
    ]
    for label, table, want, over in rows:
        cells = [kind.shown(table, (*want, w), over) for w in ("w1", "w2")]
        out.append(f"| {label} | {' | '.join(cells)} |")
    out += [
        "",
        "| 組（13〜60 ターン目） | 写したターン | 2 つ以上の圏の島に届いた輸入 "
        "| 全部の島に届いた輸入 | 買えなかった割合（2 つ以上の圏） | 同じ割合（1 つの圏） "
        "| 実質 GDP |",
        "|---|---|---|---|---|---|---|",
    ]
    for r, data in kind.runs.items():
        cells = [
            kind.rate("got", ("multi", "w2"), None, [r]),
            kind.rate("got", ("w2",), None, [r]),
            kind.rate(HOME[0], ("multi", "w2"), HOME[1], [r]),
            kind.rate(HOME[0], ("single", "w2"), HOME[1], [r]),
            kind.rate("real_gdp", ("w2",), None, [r]),
        ]
        marks = "・".join(str(p) for p in data["points"])
        out.append(f"| {r} | {marks} | {' | '.join(f'{c:.3f}' for c in cells)} |")
    return out


def _points(kind):
    """写したターンごと（世界が古いほど効きが変わるかを見る）。"""
    marks = sorted({p for d in kind.runs.values() for p in d["points"]})
    out = [
        "",
        "## 写したターンごと（段 2 を足した枝 ÷ 土台、13〜60 ターン目）",
        "",
        "| 写したターン | 組 | 2 つ以上の圏の島に届いた輸入 | 買えなかった割合（2 つ以上の圏） "
        "| 同じ割合（1 つの圏） | 実質 GDP |",
        "|---|---|---|---|---|---|",
    ]
    for p in marks:
        runs = [r for r, d in kind.runs.items() if p in d["points"]]
        want = (f"b{p}", "w2")
        cells = [
            kind.rate("got", ("multi", *want), None, runs),
            kind.rate(HOME[0], ("multi", *want), HOME[1], runs),
            kind.rate(HOME[0], ("single", *want), HOME[1], runs),
            kind.rate("real_gdp", want, None, runs),
        ]
        out.append(f"| {p} | {len(runs)} | {' | '.join(f'{c:.3f}' for c in cells)} |")
    return out


def _goods(kind):
    """買えなかった額の増えと減りの大きい財（2 つ以上の圏の島）。"""
    table = {}
    for r in kind.runs:
        for side in (0, 1):
            lane = kind.lane(r, side)
            for name in ("good_unmet", "good_demand", "good_got"):
                for k, v in lane.get(name, {}).items():
                    if {"multi", "w2"} <= parts(k):
                        row = table.setdefault(k.split("|")[0], {})
                        row[(name, side)] = row.get((name, side), 0) + v
    whole = sum(row.get(("good_demand", 0), 0) for row in table.values())

    def moved(good):
        row = table[good]
        return row.get(("good_unmet", 1), 0) - row.get(("good_unmet", 0), 0)

    order = sorted(table, key=moved)
    chosen = [g for g in order[-6:][::-1] if moved(g) > 0] + [g for g in order[:6] if moved(g) < 0]
    out = [
        "",
        "## 買えなかった額の動いた財（段 2 を足した枝と土台、2 つ以上の圏の島、13〜60 ターン目）",
        "",
        "| 財 | 買えなかった額の増減（全部の財の買いたい額に対して） | 買えなかった割合 "
        "| 届いた輸入 |",
        "|---|---|---|---|",
    ]
    for g in chosen:
        row = table[g]
        share = [
            ratio(row.get(("good_unmet", s), 0), row.get(("good_demand", s), 0)) for s in (0, 1)
        ]
        got = ratio(row.get(("good_got", 1), 0), row.get(("good_got", 0), 0))
        change = f"{ratio(moved(g), whole):+.3%} | {share[0]:.1%} → {share[1]:.1%}"
        out.append(f"| {g} | {change} | {got:.2f} 倍 |")
    return out


def _capacity(kind):
    """扱える重さで止まった輸入と、次の商社が開かなかったわけ（段 1 が入の土台。記録だけ）。"""
    table, tried = {}, {}
    for d in kind.runs.values():
        for k, v in d.get("cap_why", {}).items():
            why, p = k.split("|")
            if why == "tried":
                tried[p] = tried.get(p, 0) + v
            else:
                row = table.setdefault(why, {})
                row[p] = row.get(p, 0) + v
    spans = [p for p in ("t61_120", "t121_300", "t301_end") if tried.get(p)]
    if not spans:
        return []
    names = {"t61_120": "61〜120", "t121_300": "121〜300", "t301_end": "301〜"}
    out = [
        "",
        "## 扱える重さで止まった輸入の注文と、次の商社が開かなかったわけ（記録だけ）",
        "",
        "段 1 が入の土台の世界。段 3（得意な品と圏）を先に見るか、商社の数を先に見るかの材料。",
        "",
        "市場経済・混合経済の島の、輸入の注文の額に対する割合。",
        "",
        "| わけ | " + " | ".join(f"{names[p]} ターン" for p in spans) + " |",
        "|---|" + "---|" * len(spans),
    ]
    cells = [ratio(sum(row.get(p, 0) for row in table.values()), tried[p]) for p in spans]
    out.append("| 扱える重さで止まった分の合計 | " + " | ".join(f"{c:.1%}" for c in cells) + " |")
    for why in sorted(table, key=lambda w: -sum(table[w].values())):
        cells = [ratio(table[why].get(p, 0), tried[p]) for p in spans]
        out.append(
            f"| そのうち: {CAP_WHY.get(why, why)} | " + " | ".join(f"{c:.1%}" for c in cells) + " |"
        )
    return out


def _unmet(kind):
    """参考の欄: 買いたい量のうち買えなかった割合（島×ターンの平均、13〜60 ターン目）。"""
    rows = (
        ("food", "家計の食料"),
        ("hh_other", "家計の食料の外"),
        ("inputs", "工場の原料と燃料"),
        ("equipment", "工場の設備"),
        ("household", "家計の全部"),
        ("factory", "工場の全部"),
    )
    out = [
        "",
        "## 参考: 買いたい量のうち買えなかった割合（島×ターンの平均、13〜60 ターン目）",
        "",
        "| 分け | 土台（段 1） | 枝（段 1＋段 2） |",
        "|---|---|---|",
    ]
    for cat, label in rows:
        cells = []
        for side in (0, 1):
            share, n = (kind.total(side, t, (cat, "w2")) for t in ("unmet_sum", "unmet_n"))
            cells.append(f"{ratio(share, n):.2%}")
        out.append(f"| {label} | {' | '.join(cells)} |")
    return out


if __name__ == "__main__":
    main()
