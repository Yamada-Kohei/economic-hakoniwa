"""price-level-1228・price-level-long-1228 の集計: 島の初めの値段に掛ける物価の高さの切り替え（FX-118
records.paid_level_turns）の、切（off）・初めから入（on）・途中から入（mid）を並べ、合格線（tally.json。回す前に
決めた物）を判定する。走りの名前が full の物は合格線の 16 組、long の物は 1,200 ターンの記録だけの 4 組。

途中から入の腕は、入にする前のターンが切と 1 つでも違えば比べられないので、数えない（線は hold になる）。
品切れの線だけは、足した 16 組（MORE。README の読み方 2）が全部そろっていれば、合わせた 32 組で読む。足した回しの
manifest.json も一緒に渡す。

    python3 tally.py --manifest <作業フォルダ>/manifest.json [足した回しの manifest.json] --out <作業フォルダ>/script-out
"""

import argparse
import json
import os
import re
import statistics

RUN = re.compile(
    r"^pl-(?P<arm>off|on|mid)-(?P<set>full|long)-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$"
)
LABELS = {"on": "入", "mid": "途中から入"}


def worlds(four, two):
    """full と同じ形の 16 組。plan と small は種 four、ほかの場面は種 two。"""
    many = {(k, seed) for k in ("plan", "small") for seed in four}
    return many | {(k, seed) for k in ("open", "none", "independent", "war") for seed in two}


PAIRS, MORE = worlds((1, 2, 3, 4), (1, 2)), worlds((5, 6, 7, 8), (3, 4))
LONG = {("plan", 1), ("plan", 2), ("open", 1), ("small", 1)}
MERCHANTS = 240  # 海外の商人が来る間（建国からのターン。foreign_merchant.turns）
POINTS = 2.0  # 線 4: 商人との売り買い ÷ GDP の、切との違い（ポイント）
CPI = (0.95, 1.05)
# short の列の始まり。どちらも続く 3 列が、買い手のいた数・品切れ（売りが 0）の数・買えなかった割合の和
MADE, IMPORT = 0, 3
GONE, MISSED = 1, 2
SIDES = {MADE: "島で作ったことのある財", IMPORT: "純輸入の財"}
WAY = {MADE: GONE, IMPORT: MISSED}  # 線で読む数え方（min-shipment-1227 と同じ）
WAYS = {GONE: "売りが 0 だった割合", MISSED: "買えなかった割合の平均"}


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def read_runs(manifests, which="full"):
    """組 → 腕 → {"gate": simulate の出力, "probe": 台本の出力}。両方そろった走りだけ。"""
    runs = {}
    for path in manifests:
        with open(path, encoding="utf-8") as fh:
            man = json.load(fh)
        base = man.get("work_dir") or os.path.dirname(os.path.abspath(path))
        for name, info in sorted(man["runs"].items()):
            m = RUN.match(name)
            if not m or m["set"] != which:
                continue
            got = {}
            for p in (info.get("artifacts") or {}).values():
                if p.endswith(".pl.json"):
                    got["probe"] = load(base, p)
                elif p.endswith(".json"):
                    got["gate"] = load(base, p)
            if len(got) == 2:
                runs.setdefault((m["scenario"], int(m["seed"])), {})[m["arm"]] = got
    return runs, drop_broken(runs)


def drop_broken(runs):
    """比べられない走りを外す: 途中から入の腕で、入にする前のターンが切と違う物か、入にするターンが違う物。入のとき、台本の
    物価の高さと計算の使う物が違った走りも外す。"""
    broken = []
    for (scenario, seed), world in sorted(runs.items()):
        if "off" not in world:
            continue
        off = world["off"]["probe"]
        for arm in [a for a in world if a != "off"]:
            it = world[arm]["probe"]
            n = it["start"] - 1 if arm == "mid" else 0
            same = off["start"] == it["start"] and off["track"][:n] == it["track"][:n]
            if not same or it["mismatch"] or not it["checked"]:
                broken.append(f"{LABELS[arm]} {scenario} 種 {seed}")
                del world[arm]
    return broken


# --- 1 本の走りから読む値 -----------------------------------------------------------------------


def kinds(run):
    return (run["gate"].get("collapse") or {}).get("counts") or {}


def probe(key):
    return lambda run: run["probe"][key]


def track(name, first=1, last=None):
    """列 name の、first ターン目から last ターン目まで（None なら最後まで）の和。"""

    def value(run):
        k = run["probe"]["columns"].index(name)
        return sum(row[k] for row in run["probe"]["track"][first - 1 : last])

    return value


def last(name):
    return lambda run: run["probe"]["track"][-1][run["probe"]["columns"].index(name)]


def shorts(column, late_only=False):
    """品切れの数え（probe の short の列）の和。late_only なら入にするターンから後だけ。"""

    def value(run):
        first = run["probe"]["start"] - 1 if late_only else 0
        return sum(row[column] for row in run["probe"]["short"][first:])

    return value


def short_rate(side, late_only, what=None):
    """品切れの率（%）。what が無ければ、線で読む方（WAY）。"""
    want, bad = shorts(side, late_only), shorts(side + (what or WAY[side]), late_only)
    return lambda run: 100 * bad(run) / want(run) if want(run) else 0.0


# --- 比べ ---------------------------------------------------------------------------------------


def mean_err(gaps):
    """組ごとの差の (平均, その標準誤差)。"""
    return statistics.mean(gaps), statistics.stdev(gaps) / len(gaps) ** 0.5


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

    def share(self, top, bottom, first=1, last=None):
        """（切, 腕）の、額 top ÷ 額 bottom（%）。どちらも全部の組の和。"""
        a, b = self.sums(track(top, first, last)), self.sums(track(bottom, first, last))
        return tuple(100 * x / y if y else 0.0 for x, y in zip(a, b, strict=True))

    def line(self, name, ok, note):
        if not self.full:
            note += f"（{len(self.pairs)} 組しかそろっていない）"
        return {
            "id": name,
            "verdict": "hold" if not self.full else "pass" if ok else "fail",
            "note": note,
        }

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
        return self.line(name, CPI[0] <= mid <= CPI[1], f"中央値 {mid:.4f}")

    def merchant(self, name):
        ok, notes = True, []
        for key, what in (("merchant_in", "買った額"), ("merchant_out", "売った額")):
            a, b = self.share(key, "gdp", 1, MERCHANTS)
            ok = ok and abs(b - a) <= POINTS
            notes.append(f"{what} ÷ GDP {a:.2f}% → {b:.2f}%（{b - a:+.2f} ポイント）")
        return self.line(name, ok, "・".join(notes))

    def gaps(self, value):
        """組ごとの、腕 − 切。"""
        return [value(b) - value(a) for a, b in zip(self.off, self.on, strict=True)]

    def short_gap(self, side, what=None):
        """品切れの率の (切の平均, 差の平均, その標準誤差)。途中から入の腕は、入にするターンから後だけ。"""
        value = short_rate(side, self.arm != "on", what)
        return statistics.mean(map(value, self.off)), *mean_err(self.gaps(value))

    def short(self, name, side):
        if len(self.pairs) < 2:
            return self.line(name, False, "組が足りない")
        base, mean, err = self.short_gap(side)
        note = f"{len(self.pairs)} 組、{WAYS[WAY[side]]} 切 {base:.3f}% から {gap_text(mean, err)}"
        return self.line(name, mean <= 2 * err, note)


def judge_long(runs):
    """1,200 ターンの記録だけの回し: 入の台本が、計算の使う物価の高さを読めているかだけ（合否の線は無い）。"""
    on = {pair: world["on"]["probe"] for pair, world in runs.items() if "on" in world}
    seen, wrong = (sum(p[k] for p in on.values()) for k in ("checked", "mismatch"))
    verdict = "hold" if set(on) != LONG else "fail" if wrong or not seen else "pass"
    note = f"入 {len(on)} 本、見た 島×ターン {seen:,}、違い {wrong:,}"
    return [{"id": "same_level", "verdict": verdict, "note": note}]


def judge(runs):
    on, mid = Compare(runs), Compare(runs, "mid")
    out = [on.collapse("collapse", 30, 15), on.growth("growth"), on.cpi("cpi")]
    out.append(on.merchant("merchant"))
    wide = Compare(runs, more=True)
    out += [wide.short("short", MADE), wide.short("short_import", IMPORT)]
    out += [mid.collapse("mid_collapse", 15, 8), mid.growth("mid_growth"), mid.cpi("mid_cpi")]
    wide = Compare(runs, "mid", more=True)
    out += [wide.short("mid_short", MADE), wide.short("mid_short_import", IMPORT)]
    return out


# --- 表 -----------------------------------------------------------------------------------------


def table(head, body):
    cells = [f"| {' | '.join(head)} |", "|" + "---|" * len(head)]
    return [*cells, *(f"| {' | '.join(str(c) for c in row)} |" for row in body)]


def world_table(runs, arms):
    """どの腕もそろった組の合計。"""
    whole = [r for r in runs.values() if all(a in r for a in ("off", *arms))]
    names = sorted({k for r in whole for run in r.values() for k in kinds(run)})
    late = MERCHANTS + 1
    items = [
        ("実質 GDP（最後の 50 ターンの平均）", probe("real_gdp"), "{:.4g}"),
        ("人口（最後）", probe("population"), "{:,.0f}"),
        ("飢えで亡くなった人", probe("starved"), "{:,.0f}"),
        *((f"崩れ: {k}", lambda r, k=k: kinds(r).get(k, 0), "{:,.0f}") for k in names),
        ("輸入の実質の額", track("imports"), "{:.4g}"),
        ("輸出の実質の額", track("exports"), "{:.4g}"),
        (
            f"商人から買った額（{MERCHANTS} ターン目まで）",
            track("merchant_in", 1, MERCHANTS),
            "{:.4g}",
        ),
        (
            f"商人へ売った額（{MERCHANTS} ターン目まで）",
            track("merchant_out", 1, MERCHANTS),
            "{:.4g}",
        ),
        (
            f"食料の商人が来ていた 島×ターン（{late} ターン目から）",
            track("food_merchant", late),
            "{:,.0f}",
        ),
        (f"食料の商人から買った額（{late} ターン目から）", track("merchant_in", late), "{:.4g}"),
        (
            f"外国の船を使った 島×ターン（{late} ターン目から）",
            track("foreign_ships", late),
            "{:,.0f}",
        ),
        (f"外国の船の荷（トン。{late} ターン目から）", track("foreign_load", late), "{:,.0f}"),
        (f"外国の船に払った運賃（{late} ターン目から）", track("foreign_freight", late), "{:.4g}"),
        ("船の数（最後）", last("ships"), "{:,.1f}"),
        ("海運業の数（最後）", last("shipping"), "{:,.0f}"),
    ]
    for side, what in SIDES.items():
        items.append((f"{what}の、売りが 0 だった 島×財×ターン", shorts(side + GONE), "{:,.0f}"))
        items.append((f"{what}の、買えなかった割合の和", shorts(side + MISSED), "{:,.0f}"))
        items.append((f"{what}の、買い手のいた数", shorts(side), "{:,.0f}"))
    body = []
    for label, value, form in items:
        a, *rest = [sum(value(r[arm]) for r in whole) for arm in ("off", *arms)]
        shares = [f"{b / a:.4f}" if a else "-" for b in rest]
        body.append([label, *(form.format(x) for x in (a, *rest)), *shares])
    head = [f"（{len(whole)} 組の合計）", "切", *(LABELS[a] for a in arms)]
    return table([*head, *(f"{LABELS[a]} ÷ 切" for a in arms)], body)


def period_table(runs, arms, step=MERCHANTS):
    """期間ごとの、切と腕の合計。海外の商人が去った後も物価の高さを使う、食料の商人と外国の船を見る。"""
    items = {
        "実質 GDP の和": ("gdp", "{:.4g}"),
        "商人から買った額": ("merchant_in", "{:.4g}"),
        "食料の商人が来ていた 島×ターン": ("food_merchant", "{:,.0f}"),
        "外国の船を使った 島×ターン": ("foreign_ships", "{:,.0f}"),
        "外国の船の荷（トン）": ("foreign_load", "{:,.0f}"),
        "外国の船に払った運賃": ("foreign_freight", "{:.4g}"),
    }
    body = []
    for arm in arms:
        whole = [(r["off"], r[arm]) for r in runs.values() if "off" in r and arm in r]
        turns = max((run["probe"]["turns"] for pair in whole for run in pair), default=0)
        for first in range(1, turns + 1, step):
            end = min(first + step - 1, turns)
            some = [pair for pair in whole if pair[0]["probe"]["turns"] >= first]
            for label, (name, form) in items.items():
                a, b = (sum(track(name, first, end)(pair[k]) for pair in some) for k in (0, 1))
                share = f"{b / a:.4f}" if a else "-"
                row = [LABELS[arm], f"{first}〜{end}", len(some), label]
                body.append([*row, form.format(a), form.format(b), share])
    return table(["腕", "ターン", "組", "数", "切", "その腕", "÷ 切"], body)


def merchant_table(runs, arms):
    """商人との売り買い ÷ GDP（%。商人が来る間）を、場面と経済体制で分けて。"""
    body = []
    scenes = [None, *sorted({p[0] for p in runs})]
    for arm in arms:
        for scene in scenes:
            cmp = Compare(runs, arm, only=lambda p, s=scene: s is None or p[0] == s)
            if not cmp.pairs:
                continue
            for head, kind in (("", "全部の島"), ("planned_", "計画経済だけ")):
                row = [LABELS[arm], scene or "全部", kind]
                for key in ("merchant_in", "merchant_out"):
                    a, b = cmp.share(head + key, f"{head}gdp", 1, MERCHANTS)
                    row.append(f"{a:.2f}% → {b:.2f}%（{b - a:+.2f}）")
                body.append(row)
    return table(["腕", "場面", "島", "商人から買った額", "商人へ売った額"], body)


def gap_table(runs, arms):
    """物価の高さ ÷（物価指数 ÷ 100）の分布。決めたターンの島を、全部の組で並べて数える。"""
    body = []
    for arm in ("off", *arms):
        turns = {}
        for (scenario, _), world in sorted(runs.items()):
            if arm not in world:
                continue
            found, start = (world[arm]["probe"][k] for k in ("islands", "start"))
            end = max(found, key=int)
            step = 60 if int(end) <= 500 else 120
            for turn, lines in found.items():
                keys = [f"{int(turn):>5}"] if int(turn) % step == 0 else []
                keys += ["最後"] if turn == end else []
                keys += ["入の前"] if int(turn) == start - 1 else []
                for key in keys:
                    turns.setdefault(key, []).extend((*line, scenario) for line in lines)
        for key in sorted(turns):
            for what, some in (("全部の島", (0, 1)), ("計画経済だけ", (1,))):
                x = sorted(line[2] for line in turns[key] if line[1] in some)
                if not x:
                    continue
                n = len(x)
                picked = (x[0], x[n // 10], x[n // 2], x[n - 1 - n // 10], x[-1])
                cells = [f"{v:.3f}" for v in picked]
                body.append([LABELS.get(arm, "切"), key.strip(), what, n, *cells])
    return table(["腕", "ターン", "島", "数", "最小", "1 割", "真ん中", "9 割", "最大"], body)


def two_ways_table(runs, arms):
    """品切れを 2 つの見方で。線で読むのは【線】の方で、もう 1 つは参考。"""
    body = []
    for side, what in SIDES.items():
        for arm in arms:
            cmp = Compare(runs, arm, more=True)
            if len(cmp.pairs) < 2:
                continue
            row = [what, LABELS[arm], len(cmp.pairs)]
            for way in WAYS:
                base, mean, err = cmp.short_gap(side, way)
                mark = "【線】" if way == WAY[side] else ""
                row += [f"{base:.3f}%", f"{gap_text(mean, err)}{mark}"]
            body.append(row)
    ways = [x for way in WAYS.values() for x in (f"{way}: 切", "差")]
    return table(["財の分け", "腕", "組", *ways], body)


def scene_table(runs, arms):
    """線で読む品切れの率の、腕 − 切 を場面ごとに（1 つの場面だけで増えると、合わせた平均では薄まるので）。"""
    body = []
    for side, what in SIDES.items():
        for arm in arms:
            cmp = Compare(runs, arm, more=True)
            gaps = {}
            for pair, gap in zip(cmp.pairs, cmp.gaps(short_rate(side, arm != "on")), strict=True):
                gaps.setdefault(pair[0], []).append((pair[1], gap))
            for scenario, rows in sorted(gaps.items()):
                each = "・".join(f"種 {seed} {gap:+.3f}" for seed, gap in rows)
                mean = statistics.mean(gap for _, gap in rows)
                body.append([what, LABELS[arm], scenario, f"{mean:+.3f}", each])
    return table(["財の分け", "腕", "場面", "平均（ポイント）", "組ごと"], body)


def goods_table(runs, arms, top=12):
    """線で読む品切れの増えの大きい財。率の差が標準誤差の 2 倍を超えて増えた財は、和の増えに関わらず出す。"""
    body = []
    for side, part in (("made", MADE), ("import", IMPORT)):
        for arm in arms:
            cmp, at = Compare(runs, arm, more=True), 0 if arm == "on" else 3
            bad = at + WAY[part]
            sums, rates = {}, {}
            for pair in zip(cmp.off, cmp.on, strict=True):
                cells = [run["probe"]["short_goods"][side] for run in pair]
                for good in sorted(set(cells[0]) | set(cells[1])):
                    a, b = (c.get(good, [0] * 6) for c in cells)
                    row = sums.setdefault(good, [0, 0, 0, 0])
                    for k, v in enumerate((a[at], a[bad], b[at], b[bad])):
                        row[k] += v
                    if a[at] and b[at]:
                        rates.setdefault(good, []).append(100 * (b[bad] / b[at] - a[bad] / a[at]))
            worst = sorted(sums, key=lambda g: sums[g][1] - sums[g][3])
            errs = {g: mean_err(x) for g, x in rates.items() if len(x) > 1}
            risen = {g for g, (mean, err) in errs.items() if mean > 2 * err}
            shown = [g for g in worst[:top] if sums[g][3] > sums[g][1]]
            shown += [g for g in worst if g in risen and g not in shown]
            for good in shown:
                a, b, c, d = sums[good]
                rate = gap_text(*errs[good]) if good in errs else "-"
                rate += "【2 倍超】" if good in risen else ""
                cells = [f"{b:,.0f} / {a:,}", f"{d:,.0f} / {c:,}", f"{d - b:+,.0f}", rate]
                body.append([SIDES[part], LABELS[arm], good, *cells])
    head = ["財の分け", "腕", "財", "切（その数の和 / 買い手のいた数）", "その腕", "増え"]
    return table([*head, "率の差（組の平均）"], body)


def filled_table(runs, arms):
    """純輸入の財の見張り: 率は、その腕でまだ一度も取引の無い 島×財 を数えない。買い手のいた数と、買えた割合の和（買い手の
    いた数 − 買えなかった割合の和）の、組ごとの差（切の買い手のいた数に対する割合）を出す。2 倍を超えて減っていれば【見る】。"""
    body = []
    for arm in arms:
        cmp, late_only = Compare(runs, arm, more=True), arm != "on"
        want, missed = shorts(IMPORT, late_only), shorts(IMPORT + MISSED, late_only)
        both = [(a, b) for a, b in zip(cmp.off, cmp.on, strict=True) if want(a)]
        if len(both) < 2:
            continue
        wants = [100 * (want(b) - want(a)) / want(a) for a, b in both]
        fills = [100 * ((want(b) - missed(b)) - (want(a) - missed(a))) / want(a) for a, b in both]
        fell = any(m < -2 * e for m, e in (mean_err(wants), mean_err(fills)))
        row = [LABELS[arm], len(both), gap_text(*mean_err(wants)), gap_text(*mean_err(fills))]
        body.append([*row, "【見る】" if fell else "減っていない"])
    return table(["腕", "組", "買い手のいた数の差", "買えた割合の和の差", "判定"], body)


def pair_table(cmp):
    body = []
    for pair, a, b in zip(cmp.pairs, cmp.off, cmp.on, strict=True):

        def seq(value, form, a=a, b=b):
            return f"{form.format(value(a))} / {form.format(value(b))}"

        body.append(
            [
                f"{pair[0]} 種 {pair[1]}",
                f"{b['probe']['real_gdp'] / max(1, a['probe']['real_gdp']):.4f}",
                f"{b['probe']['population'] / max(1, a['probe']['population']):.4f}",
                f"{b['probe']['cpi_mean'] / max(1, a['probe']['cpi_mean']):.4f}",
                seq(lambda r: sum(kinds(r).values()), "{}"),
                seq(lambda r: kinds(r).get("no_trade", 0), "{}"),
                seq(last("ships"), "{:.0f}"),
            ]
        )
    return table(["組", "実質 GDP", "人口", "物価指数", "崩れ", "取引の途絶え", "船"], body)


def report(runs, broken, arms):
    out = ["## 合計", "", *world_table(runs, arms), ""]
    out += ["## 商人との売り買い ÷ GDP（商人が来る間）", "", *merchant_table(runs, arms), ""]
    out += [f"## {MERCHANTS} ターンごと", "", *period_table(runs, arms), ""]
    head = "## 物価の高さ ÷（物価指数 ÷ 100）の分布（切の値は、そのターンで入にしたときの段差）"
    out += [head, "", *gap_table(runs, arms), ""]
    out += ["## 品切れの 2 つの見方", "", *two_ways_table(runs, arms), ""]
    out += ["## 純輸入の財の見張り", "", *filled_table(runs, arms), ""]
    out += ["## 品切れの率の差を場面ごとに", "", *scene_table(runs, arms), ""]
    out += ["## 品切れの増えの大きい財", "", *goods_table(runs, arms), ""]
    for arm in arms:
        out += [
            f"## 組ごと（{LABELS[arm]} ÷ 切）",
            "",
            *pair_table(Compare(runs, arm, more=True)),
            "",
        ]
    if broken:
        out += ["## 数えなかった走り", "", *(f"- {x}" for x in broken), ""]
    return "\n".join(out)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", nargs="+", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    runs, broken = read_runs(args.manifest, "full")
    arms, lines = tuple(LABELS), judge
    if not runs and not broken:  # price-level-long-1228
        runs, broken = read_runs(args.manifest, "long")
        arms, lines = ("on",), judge_long
    os.makedirs(args.out, exist_ok=True)
    with open(os.path.join(args.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write(report(runs, broken, arms))
    with open(os.path.join(args.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump({"lines": lines(runs)}, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
