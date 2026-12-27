"""min-shipment の集計: 圏の市場の荷を最低 1 単位にそろえる形（MK-53 trade.min_shipment）の、切（off）・初めから入
（on）・途中から入（mid）を full 16 組で並べ、合格線（tally.json。回す前に決めた物）を判定する。

tally.json に hc_ の線があれば、途中から家計の電気の段の注文（LB-47）だけを入にする腕（hc）と、途中から 2 つとも入にする腕（mb）も
並べる（make.py --with-power）。
途中から入の腕は、入にする前のターンが切と 1 つでも違えば比べられないので、数えない（線は hold になる）。

どの線も初めの 16 組（PAIRS）で読む。品切れの線だけは、足した 16 組（MORE。README の読み方 4）が全部そろっていれば、合わせた
32 組で読む。足した回しの manifest.json も一緒に渡す。

    python3 tally.py --manifest <作業フォルダ>/manifest.json [足した回しの manifest.json] --out <作業フォルダ>/script-out
"""

import argparse
import json
import os
import re
import statistics

RUN = re.compile(r"^ms-(?P<arm>off|on|mid|hc|mb)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
LABELS = {"on": "入", "mid": "途中から入"}
HERE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(HERE, "tally.json"), encoding="utf-8") as declared:
    if any(x["id"].startswith("hc_") for x in json.load(declared)["lines"]):
        LABELS |= {"hc": "途中から家計の電気", "mb": "途中から 2 つとも"}


def worlds(four, two):
    """full と同じ形の 16 組。plan と small は種 four、ほかの場面は種 two。"""
    many = {(k, seed) for k in ("plan", "small") for seed in four}
    return many | {(k, seed) for k in ("open", "none", "independent", "war") for seed in two}


PAIRS, MORE = worlds((1, 2, 3, 4), (1, 2)), worlds((5, 6, 7, 8), (3, 4))
FIRST = 120  # 線 6 で見る、計画の組の初めのターン数
FEW_TINY = 1000  # 切で 1 単位に満たない荷がこれより少なければ hold（見る場面が無い）
FEW_POWER = 100  # 切で値段が高くて電気が届かなかった 島×層×ターン がこれより少なければ hold
SHIP = "transport_ship"
GDP, CPI, POP, STARVED, IMPORTS, TRADERS, SHIPPING, SHIPS, JOBLESS = range(9)


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def read_runs(manifests):
    """組 → 腕 → {"gate": simulate の出力, "probe": 台本の出力}。両方そろった走りだけ。"""
    runs = {}
    for path in manifests:
        with open(path, encoding="utf-8") as fh:
            man = json.load(fh)
        base = man.get("work_dir") or os.path.dirname(os.path.abspath(path))
        for name, info in sorted(man["runs"].items()):
            m = RUN.match(name)
            if not m:
                continue
            got = {}
            for p in (info.get("artifacts") or {}).values():
                if p.endswith(".ms.json"):
                    got["probe"] = load(base, p)
                elif p.endswith(".json"):
                    got["gate"] = load(base, p)
            if len(got) == 2:
                runs.setdefault((m["scenario"], int(m["seed"])), {})[m["arm"]] = got
    return runs, drop_broken(runs)


def drop_broken(runs):
    """比べられない走りを外す: 切と「入にするターン」が違う物（後半だけを読む線がずれる）と、途中から入の腕で、
    入にする前のターンが切と違う物。"""
    broken = []
    for (scenario, seed), world in sorted(runs.items()):
        if "off" not in world:
            continue
        off = world["off"]["probe"]
        for arm in [a for a in world if a != "off"]:
            it = world[arm]["probe"]
            n = it["start"] - 1 if arm != "on" else 0
            if off["start"] != it["start"] or off["track"][:n] != it["track"][:n]:
                broken.append(f"{LABELS.get(arm, arm)} {scenario} 種 {seed}")
                del world[arm]
    return broken


# --- 1 本の走りから読む値 -----------------------------------------------------------------------


def kinds(run):
    return (run["gate"].get("collapse") or {}).get("counts") or {}


def goods(run):
    windows = run["gate"]["windows"]
    if not windows:  # 窓が閉じる前に終わる短い試し
        return 0.0
    return windows[max(windows, key=int)]["measure"]["households.real_goods_per_person"]


def probe(key):
    return lambda run: run["probe"][key]


def track(column, first=None):
    return lambda run: sum(row[column] for row in run["probe"]["track"][:first])


def late(column):
    """途中から入の腕が入になるターンから後の、track の和。"""
    return lambda run: sum(
        row[column] for row in run["probe"]["track"][run["probe"]["start"] - 1 :]
    )


def last(column):
    return lambda run: run["probe"]["track"][-1][column]


def jumped(run):
    return len(run["probe"]["price_jump"])


def shorts(column, late_only=False):
    """品切れの数え（probe の short の列）の和。late_only なら入にするターンから後だけ。"""

    def value(run):
        first = run["probe"]["start"] - 1 if late_only else 0
        return sum(row[column] for row in run["probe"]["short"][first:])

    return value


def leapt(run):
    """圏の値段が跳ねた圏×財の、1 つでもある組か（1 度跳ねると、つながった財が一緒に跳ねるので、財でなく組で数える）。"""
    return int(jumped(run) > 0)


def climbed(run):
    """待つ売り手だけがいる間に、続けて 10 倍を超えて値段の上がった 圏×財。"""
    return len({(bloc, good) for _, bloc, good, *_ in run["probe"]["waiting"]["climbed"]})


def priced_out(run):
    """入にするターンから後の、値段が高くて電気が届かなかった 島×層×ターン（発電は余っていた）。"""
    return run["probe"]["power"]["priced_out"][1]


# short の列の始まり。どちらも続く 3 列が、買い手のいた数・品切れ（売りが 0）の数・買えなかった割合の和
MADE, IMPORT = 0, 3
GONE, MISSED = 1, 2
SIDES = {MADE: "島で作ったことのある財", IMPORT: "純輸入の財"}
# 線で読む数え方。純輸入の財は、荷をまとめると、着く量が同じでも売りが 0 の月が増えるので、買えなかった割合の平均で読む
WAY = {MADE: GONE, IMPORT: MISSED}
WAYS = {GONE: "売りが 0 だった割合", MISSED: "買えなかった割合の平均"}


def short_rate(side, late_only, what=None):
    """品切れの率（%）: 買い手のいた 島×財×ターン のうち売りが 0 だった割合（GONE）か、買いたい量のうち買えなかった割合の
    平均（MISSED）。what が無ければ、線で読む方（WAY）。"""
    want, bad = shorts(side, late_only), shorts(side + (what or WAY[side]), late_only)
    return lambda run: 100 * bad(run) / want(run) if want(run) else 0.0


def carry(column, good):
    return lambda run: run["probe"]["carry"]["goods"].get(good, (0, 0, 0))[column]


AFTER36 = ("t37_", "late")


def arrive(what, periods=("t1_36", *AFTER36)):
    def value(run):
        parts = run["probe"]["arrive"]
        picked = [v for k, v in parts.items() if k in periods]
        return sum(sum(v["qty"].values()) if what == "qty" else v[what] for v in picked)

    return value


# --- 比べ ---------------------------------------------------------------------------------------


def mean_err(gaps):
    """組ごとの差の (平均, その標準誤差)。"""
    return statistics.mean(gaps), statistics.stdev(gaps) / len(gaps) ** 0.5


def beyond(gaps):
    """組ごとの差の平均が、標準誤差の 2 倍を超えて増えていれば 1、減っていれば -1、どちらでもなければ 0。"""
    mean, err = mean_err(gaps)
    return 0 if abs(mean) <= 2 * err else 1 if mean > 0 else -1


def gap_text(mean, err):
    times = f"（{mean / err:+.1f} 倍）" if err else ""
    return f"{mean:+.3f} ± {err:.3f} ポイント{times}"


class Compare:
    """切と 1 つの腕を、両方そろった組で比べる。初めの 16 組だけ（more なら、足した 16 組も）。"""

    def __init__(self, runs, arm="on", only=None, more=False):
        self.arm = arm
        both = [p for p, r in sorted(runs.items()) if "off" in r and arm in r]
        if only:
            both = [p for p in both if only(p)]
        self.pairs = [p for p in both if p in PAIRS]
        self.pairs += [p for p in both if p in MORE and more]
        self.full = set(self.pairs) in (PAIRS, PAIRS | MORE)
        self.off = [runs[p]["off"] for p in self.pairs]
        self.on = [runs[p][arm] for p in self.pairs]

    def sums(self, value):
        return sum(map(value, self.off)), sum(map(value, self.on))

    def ratio(self, value):
        a, b = self.sums(value)
        return b / a if a else 0.0

    def ratios(self, value):
        both = zip(self.off, self.on, strict=True)
        return [value(b) / value(a) for a, b in both if value(a)]

    def line(self, name, ok, note, few=False):
        if not self.full:
            note += f"（{len(self.pairs)} 組しかそろっていない）"
        if few:
            note += "。切で見る場面が少なく、確かめられていない"
        verdict = "hold" if few or not self.full else "pass" if ok else "fail"
        return {"id": name, "verdict": verdict, "note": note}

    def collapse(self, name, more, stops):
        a, b = self.sums(lambda run: sum(kinds(run).values()))
        c, d = self.sums(lambda run: kinds(run).get("no_trade", 0))
        note = f"崩れ {a} → {b}（{b - a:+d}）、取引の途絶え {c} → {d}（{d - c:+d}）"
        return self.line(name, b <= a + more and d <= c + stops, note)

    def growth(self, name):
        r, q = self.ratio(probe("real_gdp")), self.ratio(probe("population"))
        note = f"実質 GDP {r:.4f} 倍・人口 {q:.4f} 倍"
        return self.line(name, r >= 0.98 and q >= 0.98, note)

    def cpi(self, name):
        got = self.ratios(probe("cpi_mean"))
        mid = statistics.median(got) if got else float("inf")
        return self.line(name, mid <= 1.05, f"中央値 {mid:.4f}")

    def gaps(self, value):
        """組ごとの、腕 − 切。"""
        return [value(b) - value(a) for a, b in zip(self.off, self.on, strict=True)]

    def short_gap(self, side, what=None):
        """品切れの率の (切の平均, 差の平均, その標準誤差)。途中から入の腕は、入にするターンから後だけ。"""
        value = short_rate(side, self.arm != "on", what)
        return statistics.mean(map(value, self.off)), *mean_err(self.gaps(value))

    def short(self, name, side=MADE):
        """品切れの率（純輸入の財は、買えなかった割合の平均。WAY）が、切より増えたと言えない（組ごとの差の平均が、
        標準誤差の 2 倍以下）。"""
        if len(self.pairs) < 2:
            return self.line(name, False, "組が足りない")
        base, mean, err = self.short_gap(side)
        note = f"{len(self.pairs)} 組、{WAYS[WAY[side]]} 切 {base:.3f}% から {gap_text(mean, err)}"
        return self.line(name, mean <= 2 * err, note)

    def jump(self, name):
        a, b = self.sums(leapt)
        c = self.sums(climbed)[1]
        d, e = self.sums(jumped)
        note = f"13 ターン目の 100 倍を超えた組 {a} → {b}（圏×財では {d} → {e}）"
        note += f"、待つ売り手だけの間に 10 倍を超えた 圏×財 {c}"
        return self.line(name, b <= a + 1 and c == 0, note)


def no_more_short(runs, arm, head):
    """品切れの線。足した 16 組があれば合わせて読む。純輸入の財は、荷を 1 単位にそろえる腕だけ線にする
    （家計の電気だけの腕は参考の表で見る）。"""
    cmp = Compare(runs, arm, more=True)
    out = [cmp.short(f"{head}short")]
    if arm != "hc":
        out.append(cmp.short(f"{head}short_import", IMPORT))
    return out


def judge(runs):
    whole = Compare(runs)
    plans = Compare(runs, only=lambda p: p[0] == "plan")
    others = Compare(runs, only=lambda p: p[0] != "plan")
    out = []

    def line(*args, **kwargs):
        out.append(whole.line(*args, **kwargs))

    a, b = whole.sums(arrive("tiny"))
    line("tiny", b == 0, f"{a:,} → {b:,} 口", few=a < FEW_TINY)
    a, b = whole.sums(arrive("qty"))
    from37 = whole.ratio(arrive("qty", AFTER36))
    r = b / a if a else 0.0
    line("quantity", r >= 0.97, f"{a:,} → {b:,}（{r:.4f} 倍、37 ターン目から {from37:.4f} 倍）")
    r = whole.ratio(track(IMPORTS))
    line("imports", r >= 0.98, f"{r:.4f} 倍")
    out += [whole.collapse("collapse", 30, 15), whole.growth("growth")]
    r = plans.ratio(track(GDP, FIRST))
    line("founding", r >= 0.98, f"計画の {len(plans.pairs)} 組の最初の {FIRST} ターン {r:.4f} 倍")
    got = whole.ratios(goods)
    mean = statistics.mean(got) if got else 0.0
    line("goods", mean >= 0.98, f"組ごとの比の平均 {mean:.4f}")
    r, q = whole.ratio(last(SHIPS)), others.ratio(last(SHIPS))
    note = f"全部 {r:.3f} 倍・計画の外の {len(others.pairs)} 組 {q:.3f} 倍"
    line("ships", r >= 0.9 and q >= 0.9, note)
    out += [whole.cpi("cpi"), whole.jump("jump"), *no_more_short(runs, "on", "")]
    # 途中から入の腕の 9 本（量と品切れは、入にするターンから後だけで見る）
    mid = Compare(runs, "mid")
    a, b = mid.sums(arrive("tiny", ("late",)))
    out.append(mid.line("mid_tiny", b == 0, f"{a:,} → {b:,} 口", few=a < FEW_TINY))
    a, b = mid.sums(arrive("qty", ("late",)))
    r = b / a if a else 0.0
    out.append(mid.line("mid_quantity", r >= 0.97, f"{a:,} → {b:,}（{r:.4f} 倍）"))
    r = mid.ratio(late(IMPORTS))
    out.append(mid.line("mid_imports", r >= 0.98, f"{r:.4f} 倍"))
    out += [mid.collapse("mid_collapse", 15, 8), mid.growth("mid_growth")]
    out += [mid.cpi("mid_cpi"), mid.jump("mid_jump"), *no_more_short(runs, "mid", "mid_")]
    if "hc" in LABELS:  # 途中から家計の電気だけを入にする腕の 5 本
        hc = Compare(runs, "hc")
        out += [hc.collapse("hc_collapse", 15, 8), hc.growth("hc_growth"), hc.cpi("hc_cpi")]
        a, b = hc.sums(priced_out)
        out.append(hc.line("hc_target", b <= 0.1 * a, f"{a:,} → {b:,}", few=a < FEW_POWER))
        out += no_more_short(runs, "hc", "hc_")
        mb = Compare(runs, "mb")  # 途中から 2 つとも入にする腕の 5 本
        out += [mb.collapse("mb_collapse", 15, 8), mb.growth("mb_growth"), mb.cpi("mb_cpi")]
        out += no_more_short(runs, "mb", "mb_")
    return out


# --- 表 -----------------------------------------------------------------------------------------


def table(head, body):
    cells = [f"| {' | '.join(head)} |", "|" + "---|" * len(head)]
    return [*cells, *(f"| {' | '.join(str(c) for c in row)} |" for row in body)]


def longest(column):
    """待つ売り手だけの区間の、いちばん長いターン数（0）か、いちばん大きい倍率（4）。"""
    part = "runs" if column == 0 else "rises"
    return lambda run: max((r[column] for r in run["probe"]["waiting"][part]), default=0)


def stair(run):
    return max((r[4] for r in run["probe"]["waiting"]["stairs"]), default=0)


def world_table(runs):
    """どの腕もそろった組の合計。"""
    whole = [r for r in runs.values() if all(a in r for a in ("off", *LABELS))]
    names = sorted({k for r in whole for run in r.values() for k in kinds(run)})
    items = [
        ("1 単位に満たない荷（口）", arrive("tiny"), "{:,.0f}"),
        ("荷の口の数", arrive("n"), "{:,.0f}"),
        ("着いた量の合計（計算の量、財を足した参考）", arrive("qty"), "{:,.0f}"),
        ("輸入の実質の額の合計", track(IMPORTS), "{:.4g}"),
        ("実質 GDP（最後の 50 ターンの平均）", probe("real_gdp"), "{:.4g}"),
        ("人口（最後）", probe("population"), "{:,.0f}"),
        ("飢えで亡くなった人", probe("starved"), "{:,.0f}"),
        *((f"崩れ: {k}", lambda r, k=k: kinds(r).get(k, 0), "{:,.0f}") for k in names),
        ("商社の数（最後）", last(TRADERS), "{:,.0f}"),
        ("海運業の数（最後）", last(SHIPPING), "{:,.0f}"),
        ("船の数（最後）", last(SHIPS), "{:,.1f}"),
        ("待つ売り手だけがいた 圏×財×ターン", lambda r: r["probe"]["waiting"]["n"], "{:,.0f}"),
        ("　うち値段が上がった", lambda r: r["probe"]["waiting"]["raised"], "{:,.0f}"),
        ("　うち続けて 10 倍を超えて上がった 圏×財", climbed, "{:,.0f}"),
        ("　いちばん長く続いたターン（どれか 1 つ）", longest(0), "max"),
        ("　その間のいちばん大きい倍率（同じ）", longest(4), "max"),
        ("　途切れても続けて数えた、いちばん大きい倍率（同じ）", stair, "max"),
        ("値段が 13 ターン目の 100 倍を超えた 圏×財 のある組", leapt, "{:,.0f}"),
        ("　うち 圏×財 の数", jumped, "{:,.0f}"),
        ("ためている輸入の注文（商社×財×ターン）", lambda r: r["probe"]["carry"]["n"], "{:,.0f}"),
        ("　うち 1 単位たまったのに買えていない", lambda r: r["probe"]["carry"]["full"], "{:,.0f}"),
        ("輸送船の輸入の注文をためている", carry(0, SHIP), "{:,.0f}"),
        ("　うち 1 隻たまったのに買えていない", carry(1, SHIP), "{:,.0f}"),
        ("値段が高くて電気が届かなかった 島×層×ターン（後半）", priced_out, "{:,.0f}"),
    ]  # fmt: skip
    for late_only, when in ((False, "全ターン"), (True, "後半")):
        for side, what in SIDES.items():
            label = f"{what}の、売りが 0 だった 島×財×ターン（{when}）"
            items.append((label, shorts(side + GONE, late_only), "{:,.0f}"))
            items.append((f"　買い手のいた数（{when}）", shorts(side, late_only), "{:,.0f}"))
    body = []
    for label, value, form in items:
        rows = [[value(r[a]) for r in whole] or [0] for a in ("off", *LABELS)]
        if form == "max":
            tops = [f"{max(x):,.3f}".rstrip("0").rstrip(".") for x in rows]
            body.append([label, *tops, *("-" for _ in LABELS)])
            continue
        a, *rest = map(sum, rows)
        shares = [f"{b / a:.4f}" if a else "-" for b in rest]
        body.append([label, *(form.format(x) for x in (a, *rest)), *shares])
    head = [f"（{len(whole)} 組の合計）", "切", *LABELS.values()]
    return table([*head, *(f"{x} ÷ 切" for x in LABELS.values())], body)


def good_table(cmp, top=25):
    """着いた量の減りと増えの大きい財（入は 37 ターン目から、途中から入は入にするターンから）。"""
    periods = AFTER36 if cmp.arm == "on" else ("late",)
    sums = ({}, {})
    for side, side_runs in enumerate((cmp.off, cmp.on)):
        for run in side_runs:
            for period in periods:
                part = run["probe"]["arrive"].get(period, {}).get("qty", {})
                for good, q in part.items():
                    sums[side][good] = sums[side].get(good, 0) + q
    rows = sorted(sums[0], key=lambda g: -abs(sums[1].get(g, 0) - sums[0][g]))[:top]
    body = [
        [g, f"{sums[0][g]:,}", f"{sums[1].get(g, 0):,}", f"{sums[1].get(g, 0) / sums[0][g]:.3f}"]
        for g in rows
        if sums[0][g]
    ]
    return table(["財", "切", "入", "入 ÷ 切"], body)


def wait_table(cmps, part, column, top=15):
    """待つ売り手だけがいた間の、長く続いた物か、大きく上がった物。"""
    rows = []
    for arm, cmp in cmps.items():
        for pair, run in zip(cmp.pairs, cmp.on, strict=True):
            for turns, bloc, good, start, times in run["probe"]["waiting"][part]:
                name = f"{pair[0]} 種 {pair[1]}"
                rows.append((turns, times, LABELS[arm], name, bloc, good, start))
    rows.sort(key=lambda r: -r[column])
    head = ["待つ売り手だけのターン", "値段の倍率", "腕", "組", "圏", "財", "始まり"]
    return table(head, [list(r) for r in rows[:top]])


def jump_table(cmps):
    """値段が 13 ターン目の 100 倍を超えた 圏×財 の全部。"""
    body = []
    sides = [("切", cmps["on"].pairs, cmps["on"].off)]
    sides += [(LABELS[arm], cmp.pairs, cmp.on) for arm, cmp in cmps.items()]
    for label, pairs, runs in sides:
        for pair, run in zip(pairs, runs, strict=True):
            for bloc, good, first, peak, turn, waits in run["probe"]["price_jump"]:
                times = f"{peak / max(1, first):,.0f}"
                body.append([label, f"{pair[0]} 種 {pair[1]}", bloc, good, times, turn, waits])
    head = ["腕", "組", "圏", "財", "倍率", "いちばん高いターン", "待つ売り手だけのターン"]
    return table(head, body)


def carry_table(cmp, top=15):
    """1 単位に満たない輸入の注文をためた財（入の腕。買えていない数の多い順と、輸送船）。"""
    sums = {}
    for run in cmp.on:
        for good, (n, full, longest) in run["probe"]["carry"]["goods"].items():
            row = sums.setdefault(good, [0, 0, 0])
            row[0], row[1], row[2] = row[0] + n, row[1] + full, max(row[2], longest)
    rows = sorted(sums, key=lambda g: (g != SHIP, -sums[g][1], -sums[g][0]))[:top]
    body = [[g, *(f"{x:,}" for x in sums[g])] for g in rows]
    head = [
        "財",
        "ためている 商社×ターン",
        "うち 1 単位を買えていない",
        "買えないまま続いた最長（ターン）",
    ]
    return table(head, body)


def pair_table(cmp):
    body = []
    for pair, a, b in zip(cmp.pairs, cmp.off, cmp.on, strict=True):

        def seq(value, form, a=a, b=b):
            return f"{form.format(value(a))} / {form.format(value(b))}"

        body.append(
            [
                f"{pair[0]} 種 {pair[1]}",
                f"{arrive('qty')(b) / max(1, arrive('qty')(a)):.3f}",
                f"{track(IMPORTS)(b) / max(1, track(IMPORTS)(a)):.3f}",
                f"{b['probe']['real_gdp'] / max(1, a['probe']['real_gdp']):.4f}",
                seq(lambda r: sum(kinds(r).values()), "{}"),
                seq(lambda r: kinds(r).get("no_trade", 0), "{}"),
                seq(last(SHIPS), "{:.0f}"),
                seq(goods, "{:.1f}"),
            ]
        )
    head = ["組", "着いた量", "輸入の額", "実質 GDP", "崩れ", "取引の途絶え", "船", "物の消費"]
    return table(head, body)


def two_ways_table(runs):
    """品切れを 2 つの見方で。線で読むのは WAY の方（表に印を付ける）で、もう 1 つは参考。"""
    body = []
    for side, what in SIDES.items():
        for arm, label in LABELS.items():
            cmp = Compare(runs, arm, more=True)
            if len(cmp.pairs) < 2:
                continue
            row = [what, label, len(cmp.pairs)]
            lined = side == MADE or arm != "hc"  # 家計の電気だけの腕は、純輸入の財を線にしない
            for way in WAYS:
                base, mean, err = cmp.short_gap(side, way)
                mark = "【線】" if lined and way == WAY[side] else ""
                row += [f"{base:.3f}%", f"{gap_text(mean, err)}{mark}"]
            body.append(row)
    ways = [x for way in WAYS.values() for x in (f"{way}: 切", "差")]
    return table(["財の分け", "腕", "組", *ways], body)


def scene_table(runs):
    """線で読む率の、腕 − 切 を場面ごとに（特定の場面だけで増えると、合わせた平均では薄まるので）。"""
    body = []
    for side, what in SIDES.items():
        for arm, label in LABELS.items():
            cmp = Compare(runs, arm, more=True)
            gaps = {}
            for pair, gap in zip(cmp.pairs, cmp.gaps(short_rate(side, arm != "on")), strict=True):
                gaps.setdefault(pair[0], []).append((pair[1], gap))
            for scenario, rows in sorted(gaps.items()):
                each = "・".join(f"種 {seed} {gap:+.3f}" for seed, gap in rows)
                mean = statistics.mean(gap for _, gap in rows)
                body.append([what, label, scenario, f"{mean:+.3f}", each])
    return table(["財の分け", "腕", "場面", "平均（ポイント）", "組ごと"], body)


WATCH = "fuel"  # 純輸入の財の表に、増えの大きさに関わらず並べる財（README の読み方。置く前の試しで増えて見えた）


def short_goods_table(runs, top=12):
    """線で読む数の増えの大きい財（足した組も合わせる。途中から入の腕は、入にするターンから後だけ）。島で作ったことのある財は
    売りが 0 の数、純輸入の財は買えなかった割合の和。率の差は、両方の腕で買い手のいた組だけの、組ごとの差の平均。
    率の差が標準誤差の 2 倍を超えて増えた財は、和の増えに関わらず出す（買い手のいた数が減ると、率が悪くなっても和は
    減ることがある。ネオンの見直し #10070）。"""
    body = []
    for side, part in (("made", MADE), ("import", IMPORT)):
        what = f"{SIDES[part]}（{WAYS[WAY[part]]}）"
        for arm, label in LABELS.items():
            cmp, at = Compare(runs, arm, more=True), 0 if arm == "on" else 3
            bad = at + WAY[part]
            sums, rates = {}, {}
            for pair in zip(cmp.off, cmp.on, strict=True):
                cells = [run["probe"]["short_goods"][side] for run in pair]
                for good in sorted(set(cells[0]) | set(cells[1])):
                    none = [0] * 6
                    a, b = (c.get(good, none) for c in cells)
                    row = sums.setdefault(good, [0, 0, 0, 0])
                    for k, v in enumerate((a[at], a[bad], b[at], b[bad])):
                        row[k] += v
                    if a[at] and b[at]:
                        rates.setdefault(good, []).append(100 * (b[bad] / b[at] - a[bad] / a[at]))
            worst = sorted(sums, key=lambda g: sums[g][1] - sums[g][3])
            shown = [g for g in worst[:top] if sums[g][3] > sums[g][1]]
            risen = {g for g, gaps in rates.items() if len(gaps) > 1 and beyond(gaps) > 0}
            shown += [g for g in worst if g in risen and g not in shown]
            if part == IMPORT and WATCH in sums and WATCH not in shown:
                shown.append(WATCH)
            for good in shown:
                a, b, c, d = sums[good]
                gaps = rates.get(good, [])
                rate = gap_text(*mean_err(gaps)) + f"、{len(gaps)} 組" if len(gaps) > 1 else "-"
                rate += "【2 倍超】" if good in risen else ""
                body.append(
                    [
                        what,
                        label,
                        good,
                        f"{b:,.0f} / {a:,}",
                        f"{d:,.0f} / {c:,}",
                        f"{d - b:+,.0f}",
                        rate,
                    ]
                )
    head = ["財の分け（読む数）", "腕", "財", "切（その数の和 / 買い手のいた数）", "その腕", "増え"]
    return table([*head, "率の差（組の平均）"], body)


def filled(row, at):
    """買えた割合の和: 買い手のいた数 − 買えなかった割合の和。一度も買えない 島×財×ターン は、数えても数えなくても 0。"""
    return row[at] - row[at + MISSED]


def watch_table(runs):
    """線 29〜31 の見張り（ネオンの見直し #10070）。率は、その腕でまだ一度も取引の無い 島×財 を、分母にも分子にも入れない。荷を
    そろえたせいで初めの輸入が遅れたか、一度も買えなかった分は、抜けて率が良く見える。そこで、買い手のいた数と、買えた割合の和の、
    組ごとの差（切の買い手のいた数に対する割合）を出す。どちらかが標準誤差の 2 倍を超えて減っていれば【見る】。"""
    body = []
    for side, what in ((IMPORT, SIDES[IMPORT]), (MADE, f"{SIDES[MADE]}（参考）")):
        for arm, label in LABELS.items():
            cmp, late_only = Compare(runs, arm, more=True), arm != "on"
            columns = [shorts(side, late_only), shorts(side + MISSED, late_only)]
            cells = [
                [[value(run) for value in columns] for run in pair]
                for pair in zip(cmp.off, cmp.on, strict=True)
            ]
            some = [(a, b) for a, b in cells if a[0]]
            if len(some) < 2:
                continue
            wants = [100 * (b[0] - a[0]) / a[0] for a, b in some]
            fills = [100 * ((b[0] - b[1]) - (a[0] - a[1])) / a[0] for a, b in some]
            fell = beyond(wants) < 0 or beyond(fills) < 0
            rule = side == IMPORT and arm != "hc"
            a, b = (sum(pair[k][0] for pair in cells) for k in (0, 1))
            c, d = (sum(pair[k][0] - pair[k][1] for pair in cells) for k in (0, 1))
            body.append(
                [
                    what,
                    label,
                    len(cells),
                    f"{a:,} → {b:,}（{b / a:.4f} 倍）",
                    gap_text(*mean_err(wants)).replace(" ポイント", "%"),
                    f"{c:,.0f} → {d:,.0f}（{d / c:.4f} 倍）" if c else "-",
                    gap_text(*mean_err(fills)),
                    sum(1 for x, y in cells if not x[0] or not y[0]),
                    ("【見る】" if rule else "減った（線でない）") if fell else "減っていない",
                ]
            )
    head = ["財の分け", "腕", "組", "買い手のいた数 切 → 腕", "組ごとの差", "買えた割合の和 切 → 腕"]
    return table([*head, "組ごとの差（切の買い手のいた数に対して）", "買い手が 0 の組", "判定"], body)


def watch_goods_table(runs, top=10):
    """純輸入の財ごとの、買い手のいた数と買えた割合の和（減りの大きい順と、標準誤差の 2 倍を超えて減った物の全部）。島で作り
    始めて純輸入から外れた分が分かるように、同じ財の「島で作ったことのある財」の側の買い手のいた数も並べる。"""
    body = []
    for arm, label in LABELS.items():
        if arm == "hc":
            continue
        cmp, at = Compare(runs, arm, more=True), 0 if arm == "on" else 3
        sums, gaps = {}, {}
        for pair in zip(cmp.off, cmp.on, strict=True):
            sides = [run["probe"]["short_goods"] for run in pair]
            for good in sorted(set(sides[0]["import"]) | set(sides[1]["import"])):
                a, b = (s["import"].get(good, [0] * 6) for s in sides)
                made = [s["made"].get(good, [0] * 6)[at] for s in sides]
                row = sums.setdefault(good, [0] * 6)
                for k, v in enumerate((a[at], b[at], filled(a, at), filled(b, at), *made)):
                    row[k] += v
                gap = gaps.setdefault(good, ([], []))
                gap[0].append(b[at] - a[at])
                gap[1].append(filled(b, at) - filled(a, at))
        fell = {g for g, both in gaps.items() if any(len(x) > 1 and beyond(x) < 0 for x in both)}
        worst = sorted(sums, key=lambda g: sums[g][1] - sums[g][0])
        shown = [g for g in worst[:top] if sums[g][1] < sums[g][0]]
        shown += [g for g in worst if g in fell and g not in shown]
        for good in shown:
            a, b, c, d, e, f = sums[good]
            texts = [
                gap_text(*mean_err(x)).replace(" ポイント", "") if len(x) > 1 else "-"
                for x in gaps[good]
            ]
            mark = "【2 倍超の減り】" if good in fell else ""
            counts = [f"{a:,} → {b:,}", texts[0], f"{c:,.0f} → {d:,.0f}", texts[1] + mark]
            body.append([label, good, *counts, f"{e:,} → {f:,}"])
    head = ["腕", "財", "買い手のいた数 切 → 腕", "組ごとの差", "買えた割合の和 切 → 腕"]
    return table([*head, "組ごとの差", "島で作る側の買い手のいた数 切 → 腕"], body)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True, nargs="+")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    runs, broken = read_runs(args.manifest)
    cmps = {arm: Compare(runs, arm) for arm in LABELS}
    both = {arm: Compare(runs, arm, more=True) for arm in LABELS}
    lines = judge(runs)
    count = "・".join(f"{LABELS[a]} {len(c.pairs)}" for a, c in cmps.items())
    added = [
        f"{LABELS[a]} {n}" for a, c in both.items() if (n := len(c.pairs) - len(cmps[a].pairs))
    ]
    text = [
        "# min-shipment: 圏の市場の荷を最低 1 単位にそろえる形（MK-53）の切と入",
        "",
        f"切とそろった組（{len(PAIRS)} が全部）: {count}。足した組: {'・'.join(added) or 'なし'}。",
        f"入にする前が切と違うなどで、比べられないので外した走り: {'・'.join(broken) or 'なし'}。",
        "",
        *table(["線", "判定", "数"], [[x["id"], x["verdict"], x["note"]] for x in lines]),
        "",
        "## 世界の様子",
        "",
        *world_table(runs),
        "",
        "## 品切れの 2 つの見方（途中から入の腕は、入にするターンから後だけ。【線】の無い方は参考）",
        "",
        *two_ways_table(runs),
        "",
        "## 線で読む率の差（腕 − 切）を場面ごとに（同じ期間。純輸入の財は、買えなかった割合の平均）",
        "",
        *scene_table(runs),
        "",
        "## 線 29〜31 の見張り: 買い手のいた数と、買えた割合の和（【見る】なら、線が合格でも、入にする前に減った財と島を見る）",
        "",
        *watch_table(runs),
        "",
        "## 同じ見張りを、純輸入の財ごとに（減りの大きい順。組の合計と、組ごとの差の平均）",
        "",
        *watch_goods_table(runs),
        "",
        "## 品切れの増えの大きい財（同じ期間、組の合計。率の差が標準誤差の 2 倍を超えて増えた財は必ず出す）",
        "",
        *short_goods_table(runs),
        "",
        "## 値段が 13 ターン目の 100 倍を超えた 圏×財",
        "",
        *jump_table(cmps),
        "",
        "## 待つ売り手だけがいた間の、長く続いた物",
        "",
        *wait_table(cmps, "runs", 0),
        "",
        "## 待つ売り手だけがいた間の、値段が大きく上がった物",
        "",
        *wait_table(cmps, "rises", 1),
        "",
        "## 待つ売り手だけのターンの値上がりを、途切れても続けて掛け合わせた物（1 口だけの約定をはさんで上がる形）",
        "",
        *wait_table(cmps, "stairs", 1),
        "",
    ]
    for arm, cmp in cmps.items():
        since = "37 ターン目から" if arm == "on" else "入にするターンから"
        if arm == "hc":
            text += [
                "## 途中から家計の電気: 組ごと（切 / 途中から家計の電気）",
                "",
                *pair_table(both[arm]),
                "",
            ]
            continue
        text += [
            f"## {LABELS[arm]}: 財ごとの着いた量（{since}、違いの大きい順）",
            "",
            *good_table(cmp),
            "",
            f"## {LABELS[arm]}: 1 単位に満たない輸入の注文をためた財",
            "",
            *carry_table(cmp),
            "",
            f"## {LABELS[arm]}: 組ごと（着いた量・輸入の額・実質 GDP は {LABELS[arm]} ÷ 切、ほかは 切 / {LABELS[arm]}）",
            "",
            *pair_table(both[arm]),
            "",
        ]
    os.makedirs(args.out, exist_ok=True)
    with open(os.path.join(args.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(text))
    with open(os.path.join(args.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump({"lines": lines}, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
