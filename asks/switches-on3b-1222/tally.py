"""switches-on3b-1222 の集計: 切・15 個とも入・途中から 15 個とも入・W-354（FX-103）だけ入・W-349
（FX-101）だけ入の 5 つの腕を full 16 組で並べ、合格線（tally.json。回す前に決めた 20 本）を判定する。

- 入（on）÷ 切: 崩れ・実質 GDP と人口・物価指数・飢え（switches-on2-1221 と同じ 4 本）と、W-351 の荷
  （w351-receiver-cargo-1219 と同じ 1 本）
- 途中から入（mid）÷ 切: 崩れ・実質 GDP と人口・物価指数・飢えの 4 本。入にするまでの世界は切と同じ
  なので、差は入にした後の分（崩れの幅は、見るターンが半分ほどなので +15）
- W-354 だけ入 ÷ 切: w354-ship-funding2-1221 と同じ 6 本。W-349 だけ入 ÷ 切: w349-bloc-buyers2-1220
  と同じ 5 本
- 切り替えた後だけの数・入にした直後の 1 ターンずつ・余りの小さかった物（線の外。ネオンの見直し
  #9741 の 1）
- 使われた数（線の外）: 15 個の切り替えが、入の腕で実際に効いた場面の数。1 回も無かった物は、線に
  届いていても「確かめられていない」と分けて書く
- 参考（線の外）: 食料（MK-54・FM-91）、施設の種類ごとの施設×ターンと稼働率、民営の参入、ログの
  種類、買えなかった割合（会議 #9482 の結論 #9614）、輸入の見張り（#9665）、PO-73 の化学品
  （#9583）、鉄鋼と土台の MI-70

    python3 tally.py --manifest <作業フォルダ>/manifest.json --out <作業フォルダ>/script-out
"""

import argparse
import json
import os
import re
import statistics

RUN = re.compile(
    r"^sw3b-(?P<arm>off|on|mid|w354|w349)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$"
)
PAIRS = 16
ARM_LABELS = {
    "on": "15 個とも入",
    "mid": "途中から入",
    "w354": "W-354 だけ入",
    "w349": "W-349 だけ入",
}
PERIODS = (("t1_60", "1〜60"), ("t61_120", "61〜120"), ("t121_end", "121〜"))
LATE = "t121_end"
GROUP_LABELS = {"other": "市場経済・混合経済の島", "planned": "計画経済の島"}
CATS = (
    ("household", "家計の全部"),
    ("food", "　うち食料"),
    ("hh_other", "　うち食料の外"),
    ("factory", "工場の全部"),
    ("inputs", "　うち原料・燃料"),
    ("equipment", "　うち設備（建てる・直す）"),
    ("public", "学校と大学"),
)
# 切り替え（台本の SWITCHES と同じ順）
SWITCHES = (
    ("firms.receiver_awaits_cargo", "W-351 FM-83"),
    ("trade.bloc_average_buyers", "W-349 FX-101"),
    ("trade.order_funding", "W-354 FX-103"),
    ("loans.pledge_keep_food", "W-238 BK-58"),
    ("household.food_within_budget", "W-238 MK-55"),
    ("power.owners_keep_food", "W-238 LB-50"),
    ("firms.small_entry.enabled", "W-288 FM-85"),
    ("household.food_share_pass", "W-279 LB-49"),
    ("firms.closing_repay.enabled", "W-80 FM-89"),
    ("firms.grid_hookup", "W-356 FM-84"),
    ("founding.carried_inputs.chemicals", "PO-73"),
    ("housing.eviction.enabled", "W-287 PO-74"),
    ("trade.reexport_unsold_imports", "台帳 C4 FX-105"),
    ("market.food_unmet_signal", "W-355 MK-54"),
    ("firms.entry_spare", "W-355 FM-91"),
)
# 測りの前から、この回し方では使われないと分かっている物
EXPECTED_UNUSED = {
    "housing.eviction.enabled": "標準の計画と命令なしの国は立ち退きの命令を出さないので、0 の見込み"
}
KINDS_LIST = 25  # 施設の種類の表の行の上限
LOG_LIST = 30  # ログの種類の表の行の上限
GOODS_LIST = 20  # 財の表の行の上限


# --- 読み込みと合計 ---------------------------------------------------------------------------


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def merge(into, d):
    """数だけを、入れ子のまま足す（並びと文字は飛ばす）。"""
    for k, v in d.items():
        if isinstance(v, dict):
            merge(into.setdefault(k, {}), v)
        elif isinstance(v, int | float) and not isinstance(v, bool):
            into[k] = into.get(k, 0) + v


def read_runs(man, base):
    """組 → 腕 → {"summary": simulate の出力, "probe": 台本の出力}。両方そろった走りだけ。"""
    runs = {}
    for name, info in sorted(man["runs"].items()):
        m = RUN.match(name)
        if not m:
            continue
        got = {}
        for p in (info.get("artifacts") or {}).values():
            if p.endswith(".so3.json"):
                got["probe"] = load(base, p)
            elif p.endswith(".json"):
                got["summary"] = load(base, p)
        if len(got) == 2:
            runs.setdefault((m["scenario"], int(m["seed"])), {})[m["arm"]] = got
    return runs


def kinds_of(run):
    return (run["summary"].get("collapse") or {}).get("counts") or {}


def collapse_of(run):
    return sum(kinds_of(run).values())


class Side:
    """1 つの腕の、組をまたいだ合計。"""

    def __init__(self, runs, arm, pairs):
        self.arm = arm
        self.sum = {}
        self.kinds = {}
        self.collapse = 0
        self.price_end = {}
        self.used_pairs = {}  # (切り替え, 数えた物) → 0 でなかった組の数
        for pair in pairs:
            run = runs[pair][arm]
            merge(self.sum, run["probe"])
            merge(self.kinds, kinds_of(run))
            self.collapse += collapse_of(run)
            for g, v in (run["probe"].get("price_end") or {}).items():
                self.price_end.setdefault(g, []).append(v)
            for name, whats in (run["probe"].get("used") or {}).items():
                for what, v in whats.items():
                    if v:
                        k = (name, what)
                        self.used_pairs[k] = self.used_pairs.get(k, 0) + 1

    def get(self, *keys, default=0):
        d = self.sum
        for k in keys:
            d = d.get(k) if isinstance(d, dict) else None
            if d is None:
                return default
        return d

    def total(self, key, prefix=""):
        """key の表のうち、名前が prefix で始まる物の和。"""
        return sum(v for k, v in self.get(key, default={}).items() if k.startswith(prefix))

    def seized(self):
        return self.get("ships", "seized_private") + self.get("ships", "seized_state")


class Compare:
    """切と 1 つの腕を、両方そろった組で比べる。"""

    def __init__(self, runs, arm):
        self.arm = arm
        self.pairs = sorted(p for p, arms in runs.items() if "off" in arms and arm in arms)
        self.off = Side(runs, "off", self.pairs)
        self.on = Side(runs, arm, self.pairs)
        self.cpi = [
            runs[p][arm]["probe"]["cpi_mean"] / runs[p]["off"]["probe"]["cpi_mean"]
            for p in self.pairs
            if runs[p]["off"]["probe"].get("cpi_mean")
        ]
        self.whole = len(self.pairs) == PAIRS

    def ratio(self, *keys):
        a, b = self.off.get(*keys), self.on.get(*keys)
        return b / a if a else (1.0 if b == 0 else float("inf"))

    def cpi_mid(self):
        return statistics.median(self.cpi) if self.cpi else float("nan")

    def verdict(self, ok):
        return "hold" if not self.whole else ("pass" if ok else "fail")

    def line(self, name, ok, note):
        if not self.whole:
            note += f"（{len(self.pairs)} 組しかそろっていない）"
        return {"id": f"{self.arm}_{name}", "verdict": self.verdict(ok), "note": note}

    def world_lines(self, more=30):
        """どの腕にも共通の 3 本: 崩れ（切 +more の内）・実質 GDP と人口・物価。"""
        o, n = self.off.collapse, self.on.collapse
        gdp, pop, cpi = self.ratio("real_gdp"), self.ratio("population"), self.cpi_mid()
        return [
            self.line("collapse", n <= o + more, f"{o} → {n}（{n - o:+d}）"),
            self.line(
                "growth",
                gdp >= 0.98 and pop >= 0.98,
                f"実質 GDP {gdp:.3f} 倍・人口 {pop:.3f} 倍",
            ),
            self.line("cpi", bool(self.cpi) and cpi <= 1.05, f"中央値 {cpi:.3f}"),
        ]

    def limit_line(self, name, keys, limit, fmt=",.0f"):
        """入が切の limit 倍以下（切が 0 なら入も 0）。"""
        a, b = self.off.get(*keys), self.on.get(*keys)
        ok = b <= limit * a if a else b <= 0
        note = f"切 {a:{fmt}} → 入 {b:{fmt}}" + (f"（{b / a:.3f} 倍）" if a else "")
        if not a and not b:
            note += "。切でも起きなかった（効き目を見る場面がなかった）"
        return self.line(name, ok, note)


def judge(cmps):
    on, mid, w354, w349 = (cmps[x] for x in ("on", "mid", "w354", "w349"))
    a, b = on.off.get("starved"), on.on.get("starved")
    c, d = mid.off.get("starved"), mid.on.get("starved")
    seized = (w354.off.seized(), w354.on.seized())
    vol = (w349.off.get("bloc", "bloc_volume"), w349.on.get("bloc", "bloc_volume"))
    return [
        *on.world_lines(),
        on.line("starved", b <= a, f"{a:,} → {b:,}"),
        on.limit_line("cargo", ("cargo", "cargo_lost_value"), 0.10),
        *mid.world_lines(more=15),
        mid.line("starved", d <= c, f"{c:,} → {d:,}"),
        w354.limit_line("default", ("ships", "defaulted"), 0.5),
        w354.limit_line("short", ("ships", "ship_short_turns"), 1.05),
        w354.line("seized", seized[1] <= seized[0] + 2, f"切 {seized[0]} → 入 {seized[1]}"),
        *w354.world_lines(),
        w349.limit_line("no_buyer_stock", ("bloc", "no_buyer_stock"), 0.5),
        w349.line(
            "volume",
            vol[1] >= 0.90 * vol[0],
            f"切 {vol[0]:,.0f} → 入 {vol[1]:,.0f}"
            + (f"（{vol[1] / vol[0]:.3f} 倍）" if vol[0] else ""),
        ),
        *w349.world_lines(),
    ]


# --- 表 ---------------------------------------------------------------------------------------


def r(a, b):
    return f"{b / a:.3f}" if a else "-"


def table(head, rows):
    cells = [f"| {' | '.join(head)} |", "|" + "---|" * len(head)]
    return [*cells, *(f"| {' | '.join(str(c) for c in row)} |" for row in rows)]


def totals_table(cmps):
    rows = []
    for arm, c in cmps.items():
        for key, label in (
            ("real_gdp", "実質 GDP（最後の 50 ターン平均）"),
            ("population", "人口（最後）"),
            ("starved", "飢えで亡くなった人"),
        ):
            a, b = c.off.get(key), c.on.get(key)
            rows.append([ARM_LABELS[arm], label, f"{a:,.0f}", f"{b:,.0f}", r(a, b)])
        a, b = c.off.collapse, c.on.collapse
        rows.append([ARM_LABELS[arm], "崩れ", a, b, r(a, b)])
        rows.append([ARM_LABELS[arm], "物価指数の入 ÷ 切 の中央値", "", "", f"{c.cpi_mid():.3f}"])
    return table(["腕", "", "切", "入", "入 ÷ 切"], rows)


def pair_table(runs):
    order = ("off", "on", "mid", "w354", "w349")
    rows = []
    for (scenario, seed), arms in sorted(runs.items()):

        def seq(value, arms=arms):
            return " / ".join(value(arms[x]) if x in arms else "-" for x in order)

        rows.append(
            [
                f"{scenario} 種 {seed}",
                seq(lambda run: str(collapse_of(run))),
                seq(lambda run: f"{run['probe']['real_gdp']:.4g}"),
                seq(lambda run: f"{run['probe']['population']:,}"),
                seq(lambda run: f"{run['probe']['cpi_mean']:.1f}"),
                seq(lambda run: f"{run['probe']['starved']:,}"),
            ]
        )
    head = ["組", "崩れ", "実質 GDP", "人口", "物価指数", "飢えで亡くなった人"]
    return table(head, rows)


def mid_table(runs):
    """途中から入（mid）の腕の、入にした後の動き: 組ごとの mid ÷ off の中央値と、いちばん外れた組。"""
    spans = (
        ("入にする前の 12 ターン", -12, 0),
        ("1〜12 ターン目", 0, 12),
        ("13〜24", 12, 24),
        ("25〜60", 24, 60),
        ("61〜120", 60, 120),
        ("最後の 50 ターン", None, None),
    )
    rows = []
    for label, a, b in spans:
        cells = [label]
        for i in range(2):  # 実質 GDP、物価指数
            got = []
            for (scenario, seed), arms in sorted(runs.items()):
                if "off" not in arms or "mid" not in arms:
                    continue
                probe = arms["mid"]["probe"]
                off, mid = arms["off"]["probe"]["track"], probe["track"]
                k = (probe.get("flip") or 1) - 1  # 入にした最初のターンの行
                part = slice(-50, None) if a is None else slice(max(0, k + a), k + b)
                x, y = (sum(row[i] for row in t[part]) for t in (off, mid))
                if x:
                    got.append((y / x, f"{scenario} 種 {seed}"))
            if not got:
                cells += ["-", "-", "-"]
                continue
            low, high = min(got), max(got)
            cells += [
                f"{statistics.median(v for v, _ in got):.3f}",
                f"{low[0]:.3f}（{low[1]}）",
                f"{high[0]:.3f}（{high[1]}）",
            ]
        rows.append(cells)
    head = [
        "入にしてから",
        "実質 GDP の中央値",
        "一番下",
        "一番上",
        "物価の中央値",
        "一番下",
        "一番上",
    ]
    return table(head, rows)


def both(runs, *arms):
    """切と arms がどれもそろった組の (組の名前, 切の走り, arms の走り…)。"""
    for (scenario, seed), got in sorted(runs.items()):
        if "off" in got and all(x in got for x in arms):
            yield f"{scenario} 種 {seed}", got["off"], *(got[x] for x in arms)


def late_table(runs):
    """途中から入の腕が入にするターンから後だけの数（切・途中から入・15 個とも入。ネオンの見直し
    #9741 の 1）。崩れは、前の期間に当たった島も、後の期間に当たれば数える。"""
    sides = {"off": {}, "mid": {}, "on": {}}
    ratios = {arm: {"gdp": [], "cpi": []} for arm in ("mid", "on")}
    for _, off, mid, on in both(runs, "mid", "on"):
        k = (off["probe"]["after"]["start"] or 1) - 1
        base = None
        for arm, run in (("off", off), ("mid", mid), ("on", on)):
            probe, acc = run["probe"], sides[arm]
            after, rows = probe["after"], probe["track"][k:]
            for kind in kinds_of(run):  # 崩れに数えない動き（技術の広まり）は外す
                for key in ("hits", "hit_turns"):
                    acc[key] = acc.get(key, 0) + after[key].get(kind, 0)
            for key in ("starved", "underfed"):
                for name, v in after[key].items():
                    layer, seg = name.split("|")
                    if seg == "post":
                        acc[f"{key}|{layer}"] = acc.get(f"{key}|{layer}", 0) + v
                        acc[key] = acc.get(key, 0) + v
            acc["food_fac"] = acc.get("food_fac", 0) + after["food_fac"]
            means = [sum(row[i] for row in rows) / max(1, len(rows)) for i in range(2)]
            acc["gdp"] = acc.get("gdp", 0) + means[0]
            if arm == "off":
                base = means
            else:
                for i, name in enumerate(("gdp", "cpi")):
                    if base[i]:
                        ratios[arm][name].append(means[i] / base[i])
    layers = sorted({k.split("|")[1] for acc in sides.values() for k in acc if "|" in k})
    names = [
        ("hits", "崩れ（その後に当たった島×種類）"),
        ("hit_turns", "崩れの当たった島×種類×ターン"),
        ("starved", "飢えで亡くなった人"),
        *((f"starved|{x}", f"　うち {x}") for x in layers),
        ("underfed", "食べられた割合 0.95 未満の層×島×ターン"),
        *((f"underfed|{x}", f"　うち {x}") for x in layers),
        ("food_fac", "食品工場の施設×ターン（市場・混合）"),
        ("gdp", "実質 GDP（その後の平均の、組の合計）"),
    ]
    rows = []
    for key, label in names:
        a, m, n = (sides[x].get(key, 0) for x in ("off", "mid", "on"))
        rows.append([label, f"{a:,.0f}", f"{m:,.0f}", r(a, m), f"{n:,.0f}", r(a, n)])
    for name, label in (("gdp", "実質 GDP の比の中央値"), ("cpi", "物価指数の比の中央値")):
        mids = [statistics.median(ratios[x][name] or [float("nan")]) for x in ("mid", "on")]
        rows.append([label, "", "", f"{mids[0]:.3f}", "", f"{mids[1]:.3f}"])
    head = ["その後だけの数", "切", "途中から入", "÷ 切", "15 個とも入（1 ターン目から）", "÷ 切"]
    return table(head, rows)


def step_table(runs):
    """入にした直後の 1 ターンずつ（切 → 途中から入。組の合計。ネオンの見直し #9741 の 1）。"""
    sums = {}  # (入にしてから何ターン目か, 腕) → 数え
    for _, off, mid in both(runs, "mid"):
        for arm, run in (("off", off), ("mid", mid)):
            after = run["probe"]["after"]
            for row in after["win"]:
                acc = sums.setdefault((row["t"] - after["start"] + 1, arm), {})
                bloc, cargo, held = row.get("bloc", {}), row.get("cargo", {}), row["held"]
                for key, v in (
                    ("food", row["entries"].get("food_factory", 0)),
                    ("entries", sum(row["entries"].values())),
                    ("owners", row["underfed"].get("owners", 0)),
                    ("underfed", sum(row["underfed"].values())),
                    ("starved", sum(row["starved"].values())),
                    ("volume", bloc.get("bloc_volume", 0)),
                    ("seized", cargo.get("trader_seizures", 0)),
                    ("export", held["export"]),
                    ("import", held["import"]),
                ):
                    acc[key] = acc.get(key, 0) + v
    rows = []
    for step in sorted({k for k, _ in sums}):
        a, b = sums.get((step, "off"), {}), sums.get((step, "mid"), {})
        cells = [step if step > 0 else f"前 {1 - step}"]
        for key in ("food", "entries", "owners", "underfed", "starved"):
            cells.append(f"{a.get(key, 0):,} → {b.get(key, 0):,}")
        cells.append(r(a.get("volume", 0), b.get("volume", 0)))
        cells.append(f"{a.get('seized', 0):,} → {b.get('seized', 0):,}")
        cells += [r(a.get(key, 0), b.get(key, 0)) for key in ("export", "import")]
        rows.append(cells)
    head = [
        "入にしてから",
        "食品工場の参入",
        "民営の参入の全部",
        "資本家階級が 0.95 未満の島",
        "0.95 未満の層×島",
        "飢えで亡くなった人",
        "圏で約定した量の比",
        "商社の差し押さえ",
        "商社の輸出の荷の比",
        "輸入の荷の比",
    ]
    return table(head, rows)


def margin_table(cmps):
    """1 つずつの測りで余りの小さかった物が、15 個そろって悪くなっていないか（#9741 の 1）。"""
    late = f"food_factory|other|{LATE}"

    def gdp(c):
        return f"{c.ratio('real_gdp'):.3f}"

    def fall(c):
        return f"{c.off.collapse} → {c.on.collapse}（{c.on.collapse - c.off.collapse:+d}）"

    def food(c):
        return r(c.off.get("fac_turns", late), c.on.get("fac_turns", late))

    on, mid, w349 = cmps["on"], cmps["mid"], cmps["w349"]
    rows = [
        ["W-349 の実質 GDP（線 0.98 以上）", "0.987", gdp(w349), gdp(on), gdp(mid)],
        ["W-238 の崩れ（線 +30 の内）", "381 → 406（+25）", "-", fall(on), fall(mid)],
        ["FM-91 の食品工場の施設×ターン（121〜）", "1.32", "-", food(on), food(mid)],
    ]
    return table(["", "1 つずつの測り", "今回のそれだけ入", "15 個とも入", "途中から入"], rows)


def used_section(cmps):
    """使われた数の表と、1 回も使われなかった切り替えの名前。"""
    on, mid = cmps["on"], cmps["mid"]
    alone = {"trade.order_funding": cmps["w354"], "trade.bloc_average_buyers": cmps["w349"]}
    rows, unused = [], []
    for name, rule in SWITCHES:
        whats = on.on.get("used", name, default={})
        single = alone.get(name)
        found = set(whats) | set(mid.on.get("used", name, default={}))
        found = sorted(found | set(single.on.get("used", name, default={}) if single else ()))
        if not any(whats.values()):
            unused.append((name, rule))
        if not found:
            rows.append([f"`{name}`", rule, "（なし）", 0, f"0 / {len(on.pairs)}", 0, "-"])
        for what in found:
            pairs = on.on.used_pairs.get((name, what), 0)
            solo = "-"
            if single is not None:
                solo = (
                    f"{single.on.get('used', name, what):,.0f}"
                    f"（{single.on.used_pairs.get((name, what), 0)} 組）"
                )
            count = f"{whats.get(what, 0):,.0f}"
            late = (
                f"{mid.on.get('used', name, what):,.0f}"
                f"（{mid.on.used_pairs.get((name, what), 0)} 組）"
            )
            rows.append([f"`{name}`", rule, what, count, f"{pairs} / {len(on.pairs)}", late, solo])
    leaked = [
        f"`{name}`（{what}: {v:,.0f}）"
        for name, whats in on.off.get("used", default={}).items()
        for what, v in whats.items()
        if v
    ]
    lines = [
        "## 15 個が実際に使われた数（線の外）",
        "",
        (
            "入の腕（15 個とも入）で、それぞれの切り替えが実際に効いた場面の数と、1 回でも効いた"
            "組の数。右の 2 つの欄は、途中から入の腕と、それだけ入の腕（W-354・W-349）の数"
            "（化学品 PO-73 は建国のときだけなので、途中から入では 0 のはず）。"
        ),
        "",
        *table(
            [
                "切り替え",
                "台帳と決まり",
                "数えた物",
                "入の合計",
                "効いた組",
                "途中から入",
                "それだけ入の腕",
            ],
            rows,
        ),
        "",
    ]
    if unused:
        head = "**確かめられていない**（入の腕で 1 回も使われなかった。線の合否とは別）:"
        lines += [head, ""]
        for name, rule in unused:
            why = EXPECTED_UNUSED.get(name)
            lines.append(f"- `{name}`（{rule}）" + (f": {why}" if why else ""))
    else:
        lines.append("15 個とも、入の腕で 1 回以上使われた。")
    if leaked:
        lines += ["", "**注意**: 切の腕でも数えが出た物（切なら 0 のはず）: " + "、".join(leaked)]
    whats = {k for side in (on.off, on.on) for k in side.get("base_used", default={})}
    base = [
        f"{what} 切 {on.off.get('base_used', what):,}・入 {on.on.get('base_used', what):,}"
        for what in sorted(whats)
    ]
    lines += ["", f"土台（どの腕も入）の MI-70: {'、'.join(base) or '0（使われなかった）'}", ""]
    return lines, [name for name, _ in unused]


def food_table(c):
    rows = []

    def row(label, a, b, fmt=",.0f"):
        rows.append([label, f"{a:{fmt}}", f"{b:{fmt}}", r(a, b)])

    def food(side, key, prefix=""):
        d = side.get("food", key, default={})
        return sum(v for k, v in d.items() if k.startswith(prefix))

    for key, label in (
        ("pref_short", "好みの食料の止まった量が約定量の 1 割以上の島×財×ターン"),
        ("pref_stuck", "　うち次のターンの値段が 1% 以上上がらなかった物"),
        ("grain_short", "穀物が 15% 以上足りない島×ターン"),
        ("grain_stuck", "　うち次のターンの値段が 2% 以上上がらなかった物"),
        ("underfed", "食べられた割合 0.95 未満の島×ターン"),
    ):
        row(label, food(c.off, key), food(c.on, key))
    for p, plabel in PERIODS:
        k = f"food_factory|other|{p}"
        a, b = c.off.get("fac_turns", k), c.on.get("fac_turns", k)
        row(f"食品工場の施設×ターン（市場・混合、{plabel}）", a, b)
        ra = c.off.get("fac_rate", k) / a / 1000 if a else 0
        rb = c.on.get("fac_rate", k) / b / 1000 if b else 0
        row("　稼働率の平均", ra, rb, ".3f")
    return table(["", "切", "入", "入 ÷ 切"], rows)


def facility_table(c):
    kinds = {k.split("|")[0] for s in (c.off, c.on) for k in s.get("fac_turns", default={})}
    rows = []
    for kind in kinds:
        k = f"{kind}|other|{LATE}"
        a, b = c.off.get("fac_turns", k), c.on.get("fac_turns", k)
        ent = [
            s.total("entries", f"{kind}|other|") + s.total("entries_small", f"{kind}|other|")
            for s in (c.off, c.on)
        ]
        if not (a or b or any(ent)):
            continue
        ra = c.off.get("fac_rate", k) / a / 1000 if a else 0
        rb = c.on.get("fac_rate", k) / b / 1000 if b else 0
        cells = [kind, f"{a:,}", f"{b:,}", r(a, b), f"{ra:.3f} → {rb:.3f}"]
        rows.append((abs(b - a), [*cells, f"{ent[0]:,} → {ent[1]:,}"]))
    rows.sort(key=lambda x: (-x[0], x[1][0]))  # 差の大きい順
    head = ["種類", "施設×ターン 切", "入", "入 ÷ 切", "稼働率", "民営の参入（全期間）"]
    return table(head, [cells for _, cells in rows[:KINDS_LIST]])


def goods_table(c):
    goods = {k.split("|")[0] for s in (c.off, c.on) for k in s.get("made", default={})}
    rows = []
    for g in goods:
        a, b = c.off.total("made", f"{g}|"), c.on.total("made", f"{g}|")
        pa, pb = (statistics.median(s.price_end.get(g) or [0]) for s in (c.off, c.on))
        if a or b:
            gap = abs(b / a - 1) if a else 9.0
            cells = [g, f"{a:,.0f}", f"{b:,.0f}", r(a, b), f"{pa:.2f} → {pb:.2f}"]
            rows.append((g != "steel", -gap, cells))
    rows.sort(key=lambda x: (x[0], x[1], x[2][0]))
    head = ["財", "産出 切", "入", "入 ÷ 切", "最後の値段 ÷ 初め（中央値）"]
    return table(head, [cells for _, _, cells in rows[: GOODS_LIST + 1]])


def unmet(side, cat, grp):
    """参考の欄の和（unmet_reference.unmet_summary と同じ形）。"""
    acc = {}
    for key in ("n", "sum", "tail20", "tail50", "want_real", "got_real"):
        acc[key] = side.total(f"unmet_{key}", f"{cat}|{grp}|")
    islands = side.get("unmet_islands", default={})
    acc["zero"] = sum(v for k, v in islands.items() if k.startswith(f"{grp}|")) - acc["n"]
    return acc


def unmet_table(c, grp):
    def pct(acc, key="sum"):
        return f"{acc[key] / acc['n'] * 100:.2f}%" if acc["n"] else "-"

    rows = []
    for cat, label in CATS:
        x, y = unmet(c.off, cat, grp), unmet(c.on, cat, grp)
        if x["n"] or y["n"]:
            shares = [f"{pct(x, k)} → {pct(y, k)}" for k in ("sum", "tail20", "tail50")]
            rows.append(
                [label, *shares, r(x["got_real"], y["got_real"]), f"{x['zero']:,} → {y['zero']:,}"]
            )
    head = ["分け", "平均", "20% 以上", "50% 以上", "買えた量 入 ÷ 切", "買いたい量 0"]
    return table(head, rows)


def imports_table(cmps):
    rows, watch = [], {}
    for arm, c in cmps.items():
        for grp, label in GROUP_LABELS.items():
            for seg, slabel in (("early", "前半"), ("late", "後半")):
                a, b = (s.get("imp_real", f"{grp}|{seg}") for s in (c.off, c.on))
                q = b / a if a else float("nan")
                watch[f"{arm}|{grp}|{seg}"] = round(q, 4) if q == q else None
                low = grp == "planned" and seg == "late" and a and q < 0.95
                mark = "（注意: 0.95 を割った）" if low else ""
                rows.append(
                    [ARM_LABELS[arm], label, slabel, f"{a:,.4g}", f"{b:,.4g}", f"{q:.3f}{mark}"]
                )
    return table(["腕", "分け", "期間", "切", "入", "入 ÷ 切"], rows), watch


def chem_table(c):
    rows = []
    for grp, label in GROUP_LABELS.items():
        for p, plabel in PERIODS:
            key = f"{grp}|{p}"

            def seq(name, key=key):
                return f"{c.off.get(name, key):,.0f} → {c.on.get(name, key):,.0f}"

            price = []
            for s in (c.off, c.on):
                q = s.get("chem_idle_out", key)
                price.append(f"{s.get('chem_idle_out_price', key) / q:.2f}" if q else "-")
            names = ("chem_idle_cells", "chem_idle_qty", "chem_idle_out")
            cells = [label, plabel, *(seq(x) for x in names), " → ".join(price)]
            rows.append([*cells, seq("chem_switch"), seq("chem_switch_qty")])
    head = ["分け", "期間", "持っていた施設×ターン", "手元の和", "減った量", "そのときの値段の比"]
    return table([*head, "綿へ替えた回", "替えたときの手元"], rows)


def moved_table(a, b, limit, label):
    """切と入の数の差が大きい順。"""
    keys = sorted({*a, *b}, key=lambda k: (-abs(b.get(k, 0) - a.get(k, 0)), k))[:limit]
    return table([label, "切", "入"], [[k, f"{a.get(k, 0):,}", f"{b.get(k, 0):,}"] for k in keys])


def ship_table(cmps):
    """W-354・W-349・W-351 の数を、どの腕でも並べる。"""
    rows = []
    for arm, c in cmps.items():
        for part, key, label in (
            ("ships", "defaulted", "買い手が払えずに取り消した前注文"),
            ("ships", "defaulted_state", "　うち国営の海運業"),
            ("ships", "delivered_ships", "引き渡した船（隻）"),
            ("ships", "ship_short_turns", "船が足りずに荷を残した島×ターン"),
            ("bloc", "no_buyer_stock", "買い手のいない財の輸出の荷（トン×ターン）"),
            ("bloc", "bloc_volume", "圏で約定した量（トン）"),
            ("cargo", "cargo_lost_value", "取り壊した商社の荷の値打ち"),
            ("cargo", "awaiting_started", "荷を待った商社"),
        ):
            a, b = c.off.get(part, key), c.on.get(part, key)
            rows.append([ARM_LABELS[arm], label, f"{a:,.0f}", f"{b:,.0f}", r(a, b)])
        a, b = c.off.seized(), c.on.seized()
        rows.append([ARM_LABELS[arm], "海運業の差し押さえ", f"{a:,}", f"{b:,}", r(a, b)])
    return table(["腕", "", "切", "入", "入 ÷ 切"], rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest")
    ap.add_argument("--out")
    args = ap.parse_args()
    with open(args.manifest, encoding="utf-8") as fh:
        man = json.load(fh)
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(args.manifest))
    runs = read_runs(man, base)
    cmps = {arm: Compare(runs, arm) for arm in ARM_LABELS}
    on = cmps["on"]
    used, unused = used_section(cmps)
    imports, watch = imports_table(cmps)
    pairs = "・".join(f"{ARM_LABELS[arm]} {len(c.pairs)}" for arm, c in cmps.items())
    lines = [
        "# switches-on3b-1222",
        "",
        f"切とそろった組（{PAIRS} が全部）: {pairs}。どの腕も FX-102 と MI-70 は入、E35 は切。",
        "",
        "## 合計（full 16 組）",
        "",
        *totals_table(cmps),
        "",
        *used,
        "## 途中から入にした後の動き（途中から入 ÷ 切。500 ターンの組は 301、300 は 151 ターン目から入）",
        "",
        *mid_table(runs),
        "",
        "## 切り替えた後の期間だけの数（500 ターンの組は 301〜500、300 は 151〜300 ターン目。#9741）",
        "",
        *late_table(runs),
        "",
        "## 入にした直後の 1 ターンずつ（切 → 途中から入。組の合計。#9741）",
        "",
        *step_table(runs),
        "",
        "## 1 つずつの測りで余りの小さかった物（#9741）",
        "",
        *margin_table(cmps),
        "",
        "## 組ごと（切 / 15 個とも入 / 途中から入 / W-354 だけ入 / W-349 だけ入）",
        "",
        *pair_table(runs),
        "",
        "## 崩れの種類（切 → 15 個とも入）",
        "",
        *moved_table(on.off.kinds, on.on.kinds, 99, "種類"),
        "",
        "## 崩れの種類（切 → 途中から入）",
        "",
        *moved_table(cmps["mid"].off.kinds, cmps["mid"].on.kinds, 99, "種類"),
        "",
        "## 船・圏・商社の荷（参考）",
        "",
        *ship_table(cmps),
        "",
        "## 見張り: 輸入（線の外。ネオンの見直し #9665）",
        "",
        "島の輸入の額を島の物価指数で割った値の和。前半と後半は各組の --turns の半分で分ける。",
        "",
        *imports,
        "",
        "## 食料と食品工場（参考。W-355 の MK-54・FM-91。切 → 15 個とも入）",
        "",
        *food_table(on),
        "",
        f"## 施設の種類（参考。市場・混合の島の 121 ターン目から。差の大きい順に {KINDS_LIST} 行）",
        "",
        *facility_table(on),
        "",
        f"## 産出と値段（参考。鉄鋼と、比の動きが大きい順に {GOODS_LIST} 行）",
        "",
        *goods_table(on),
        "",
        "## PO-73 の化学品（参考。ネオンの見直し #9583 の 2。切 → 15 個とも入）",
        "",
        "繊維工場が化学品を使わない作り方（綿）のときの手元の化学品と、減った量・そのときの値段の比。",
        "",
        *chem_table(on),
        "",
        f"## ログの種類（参考。数の動きが大きい順に {LOG_LIST} 行）",
        "",
        *moved_table(*(s.get("log_kinds", default={}) for s in (on.off, on.on)), LOG_LIST, "種類"),
        "",
        "## 買いたい量のうち買えなかった割合（参考。会議 #9482 の結論 #9614。切 → 15 個とも入）",
        "",
        "20% 以上・50% 以上は、割合がそれ以上の島×ターンの割合（境目は仮）。",
        "",
    ]
    for grp, label in GROUP_LABELS.items():
        lines += [f"### {label}", "", *unmet_table(on, grp), ""]
    result = {"lines": judge(cmps), "unused": unused, "imports_watch": watch}
    os.makedirs(args.out, exist_ok=True)
    with open(os.path.join(args.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    with open(os.path.join(args.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
