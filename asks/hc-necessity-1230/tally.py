"""hc-necessity-1230 の集計: 家計の電気の段の注文（LB-47 power.household_curve。電気に使える額は必需品の予算の 0.15 まで。
台帳 W-434）の、切（off）・初めから入（on）・途中から入（mid）を並べ、合格線（tally.json。回す前に決めた物）を判定する。

途中から入の腕は、入にする前のターンが切と 1 つでも違えば比べられないので、数えない（線は hold になる）。
足した 16 組（MORE。README の読み方 2）が全部そろった腕は、6 本の線を全部、合わせた 32 組で読む。32 組でも揺れが広くて
見分けられない線は、外れにする。足した回しの manifest.json も一緒に渡す。

    python3 tally.py --manifest <作業フォルダ>/manifest.json [足した回しの manifest.json] --out <作業フォルダ>/script-out
"""

import argparse
import json
import os
import re
import statistics

RUN = re.compile(r"^hc-(?P<arm>off|on|mid)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
LABELS = {"on": "初めから入", "mid": "途中から入"}


def worlds(four, two):
    """full と同じ形の 16 組。plan と small は種 four、ほかの場面は種 two。"""
    many = {(k, seed) for k in ("plan", "small") for seed in four}
    return many | {(k, seed) for k in ("open", "none", "independent", "war") for seed in two}


PAIRS, MORE = worlds((1, 2, 3, 4), (1, 2)), worlds((5, 6, 7, 8), (3, 4))
# 崩れの合計と、そのうち取引の途絶えの、切からの増えの線。（腕, 組の数）ごと。32 組は揺れの幅に合わせて √2 倍
COLLAPSE = {("on", 16): (30, 15), ("on", 32): (42, 21), ("mid", 16): (15, 8), ("mid", 32): (21, 11)}
GROWTH, CPI, JOBLESS, WIDE = 0.98, (0.95, 1.05), 0.5, 0.5
FREE, LAST = ("market", "mixed"), 100
# 参考の表: 入にする前の 12 ターンの、本当の停電がこの % 以上の島・発電は足りていて電気代 ÷ 使う額がこの % 以上の島。
# FEW 島より少なければ読まない
SHORT_BEFORE, DEAR, FEW = 20.0, 4.0, 10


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
                if p.endswith(".hc.json"):
                    got["probe"] = load(base, p)
                elif p.endswith(".json"):
                    got["gate"] = load(base, p)
            if len(got) == 2:
                runs.setdefault((m["scenario"], int(m["seed"])), {})[m["arm"]] = got
    broken = []
    for (scenario, seed), world in sorted(runs.items()):
        if "off" in world and "mid" in world:
            a, b = world["off"]["probe"], world["mid"]["probe"]
            n = b["start"] - 1
            if a["start"] != b["start"] or a["track"][:n] != b["track"][:n]:
                broken.append(f"{LABELS['mid']} {scenario} 種 {seed}")
                del world["mid"]
    return runs, broken


# --- 1 本の走りから読む値 -----------------------------------------------------------------------


def kinds(run):
    return (run["gate"].get("collapse") or {}).get("counts") or {}


def probe(key):
    return lambda run: run["probe"][key]


def rows(run, name, first=1):
    k = run["probe"]["columns"].index(name)
    return [row[k] for row in run["probe"]["track"][first - 1 :]]


def mean_of(name, late=False):
    """列 name の、ターンの平均。late なら入にするターンから後だけ。"""

    def value(run):
        got = rows(run, name, run["probe"]["start"] if late else 1)
        return sum(got) / len(got) if got else 0.0

    return value


def sum_of(name, late=False):
    return lambda run: sum(rows(run, name, run["probe"]["start"] if late else 1))


def last(name):
    return lambda run: rows(run, name)[-1]


def jobless(run):
    """市場経済と混合経済の国の失業率（%）の、最後の 100 ターンの平均。"""
    lands = [rows(run, f"islands_{n}")[-LAST:] for n in FREE]
    rates = [rows(run, f"jobless_{n}")[-LAST:] for n in FREE]
    total = sum(map(sum, lands))
    both = zip(lands, rates, strict=True)
    return sum(a * b for x, y in both for a, b in zip(x, y, strict=True)) / max(1, total)


# --- 比べ ---------------------------------------------------------------------------------------


def mean_err(gaps):
    """組ごとの差の (平均, その標準誤差)。"""
    return statistics.mean(gaps), statistics.stdev(gaps) / len(gaps) ** 0.5


def gap_text(gaps, form="{:+.3f} ± {:.3f}", unit=" ポイント"):
    if len(gaps) < 2:
        return "-"
    mean, err = mean_err(gaps)
    return form.format(mean, err) + unit + (f"（{mean / err:+.1f} 倍）" if err else "")


class Compare:
    """切と 1 つの腕を、両方そろった組で比べる。初めの 16 組（足した 16 組が全部そろった腕は、合わせた 32 組）。"""

    def __init__(self, runs, arm):
        self.arm, self.late = arm, arm != "on"
        both = {p for p, r in runs.items() if "off" in r and arm in r}
        want = PAIRS | MORE if both >= MORE else PAIRS
        self.pairs = sorted(both & want)
        self.full = both >= want
        self.off = [runs[p]["off"] for p in self.pairs]
        self.on = [runs[p][arm] for p in self.pairs]

    def both(self):
        return zip(self.off, self.on, strict=True)

    def sums(self, value):
        return sum(map(value, self.off)), sum(map(value, self.on))

    def ratio(self, value):
        a, b = self.sums(value)
        return b / a if a else 0.0

    def gaps(self, value):
        return [value(b) - value(a) for a, b in self.both()]

    def line(self, name, ok, note, hold=False):
        if not self.full:
            note += f"（{len(self.pairs)} 組しかそろっていない）"
        verdict = "hold" if hold or not self.full else "pass" if ok else "fail"
        return {"id": name, "verdict": verdict, "note": note}

    def collapse(self, name):
        more, stops = COLLAPSE[self.arm, len(self.pairs) if len(self.pairs) == 32 else 16]
        a, b = self.sums(lambda run: sum(kinds(run).values()))
        c, d = self.sums(lambda run: kinds(run).get("no_trade", 0))
        note = f"{len(self.pairs)} 組、崩れ {a} → {b}（{b - a:+d}。線 +{more}）、"
        note += f"取引の途絶え {c} → {d}（{d - c:+d}。線 +{stops}）"
        return self.line(name, b <= a + more and d <= c + stops, note)

    def growth(self, name):
        r, q = self.ratio(probe("real_gdp")), self.ratio(probe("population"))
        note = f"{len(self.pairs)} 組、実質 GDP {r:.4f} 倍・人口 {q:.4f} 倍"
        return self.line(name, r >= GROWTH and q >= GROWTH, note)

    def cpi(self, name):
        value = probe("cpi_mean")
        got = [value(b) / value(a) for a, b in self.both() if value(a)]
        mid = statistics.median(got) if got else float("inf")
        return self.line(name, CPI[0] <= mid <= CPI[1], f"{len(self.pairs)} 組、中央値 {mid:.4f}")

    def jobless(self, name):
        if len(self.pairs) < 2:
            return self.line(name, False, "組が足りない")
        gaps = self.gaps(jobless)
        base = statistics.mean(map(jobless, self.off))
        note = f"{len(self.pairs)} 組、切 {base:.3f}% から {gap_text(gaps)}"
        return self.line(name, mean_err(gaps)[0] <= JOBLESS, note)

    def rate(self, name, base, gaps):
        """増えたと言えない: 差の平均が標準誤差の 2 倍以下。2 倍が WIDE ポイントを超えたら保留（32 組でも超えたら外れ）。"""
        if len(gaps) < 2:
            return self.line(name, False, "組が足りない")
        mean, err = mean_err(gaps)
        note = f"{len(gaps)} 組、切 {base:.3f}% から {gap_text(gaps)}"
        wide = 2 * err > WIDE
        if wide:
            note += "。揺れが広く、見分けられない"
        return self.line(name, mean <= 2 * err and not wide, note, hold=wide and len(gaps) < 32)

    def outage(self, name):
        value = mean_of("short_supply", self.late)
        base = statistics.mean(map(value, self.off)) if self.off else 0.0
        return self.rate(name, base, self.gaps(value))

    def short_rates(self, what=1, goods="both"):
        """組ごとの（切, 腕）の品切れの率（%）。両方の腕で作ったことのある財だけ（goods が all なら全部の財）。"""
        at = 3 if self.late else 0
        out = []
        for a, b in self.both():
            x, y = (run["probe"]["short_goods"] for run in (a, b))
            known = [set(x) & set(y)] * 2 if goods == "both" else [set(x), set(y)]
            pair = []
            for cells, some in zip((x, y), known, strict=True):
                want = sum(cells[g][at] for g in some)
                pair.append(100 * sum(cells[g][at + what] for g in some) / want if want else 0.0)
            out.append(pair)
        return out

    def short(self, name):
        got = self.short_rates()
        base = statistics.mean(a for a, _ in got) if got else 0.0
        return self.rate(name, base, [b - a for a, b in got])


def judge(runs):
    out = []
    for arm, head in (("on", ""), ("mid", "mid_")):
        cmp = Compare(runs, arm)
        out += [cmp.collapse(f"{head}collapse"), cmp.growth(f"{head}growth"), cmp.cpi(f"{head}cpi")]
        out += [cmp.jobless(f"{head}jobless"), cmp.outage(f"{head}outage"), cmp.short(f"{head}short")]
    return out


# --- 参考の表 -----------------------------------------------------------------------------------


def table(head, body):
    cells = [f"| {' | '.join(head)} |", "|" + "---|" * len(head)]
    return [*cells, *(f"| {' | '.join(str(c) for c in row)} |" for row in body)]


def world_table(runs, arms):
    whole = [r for r in runs.values() if all(a in r for a in ("off", *arms))]
    names = sorted({k for r in whole for run in r.values() for k in kinds(run)})
    items = [
        ("実質 GDP（最後の 50 ターンの平均）", probe("real_gdp"), "{:.4g}", 1),
        ("人口（最後）", probe("population"), "{:,.0f}", 1),
        ("飢えで亡くなった人", probe("starved"), "{:,.0f}", 1),
        *((f"崩れ: {k}", lambda r, k=k: kinds(r).get(k, 0), "{:,.0f}", 1) for k in names),
        ("輸入の実質の額", sum_of("imports"), "{:.4g}", 1),
        ("輸出の実質の額", sum_of("exports"), "{:.4g}", 1),
        ("発電所の数（最後）", last("plants"), "{:,.0f}", 1),
        ("発電所の大きさ（最後。1 社分 = 1）", last("plant_size"), "{:,.1f}", 1),
        ("始まった民営の発電所の工事（入にするターンから後）", sum_of("power_entries", True), "{:,.0f}", 1),
        ("本当の停電が 5% を超えた 島×ターン（同）", sum_of("short_islands", True), "{:,.0f}", 1),
        ("本当の停電（同。%、組とターンの平均）", mean_of("short_supply", True), "{:.4f}", 0),
        ("一般の家庭に届いた電気（同。%）", mean_of("home", True), "{:.3f}", 0),
        ("電気が余っているのに払えない（同。%）", mean_of("unpaid", True), "{:.4f}", 0),
        ("家計の電気代 ÷ 使う額（同。%）", mean_of("bill", True), "{:.3f}", 0),
        ("電気料金（同。千、島の平均）", mean_of("price", True), "{:.2f}", 0),
        ("亡くなる人（同。1 年に 1,000 人あたり）", mean_of("death_rate", True), "{:.4f}", 0),
        ("食事の質（同）", mean_of("quality", True), "{:.4f}", 0),
        ("食べた割合（同。%）", mean_of("food_ratio", True), "{:.4f}", 0),
        ("失業率（同。%）", mean_of("unemployment", True), "{:.4f}", 0),
        (
            "値段が高くて電気が届かなかった 島×層×ターン（同）",
            lambda r: r["probe"]["power"]["priced_out"][1],
            "{:,.0f}",
            1,
        ),
    ]
    body = []
    for label, value, form, add in items:
        a, *rest = [sum(value(r[x]) for r in whole) / (1 if add else max(1, len(whole))) for x in ("off", *arms)]
        shares = [f"{b / a:.4f}" if a else "-" for b in rest]
        body.append([label, *(form.format(x) for x in (a, *rest)), *shares])
    head = [f"（{len(whole)} 組の合計か平均）", "切", *(LABELS[a] for a in arms)]
    return table([*head, *(f"{LABELS[a]} ÷ 切" for a in arms)], body)


def gap_table(runs, arms):
    """暮らしと停電の、組ごとの差。途中から入の腕は、入にするターンから後だけ。"""
    items = {
        "亡くなる人（1 年に 1,000 人あたり）": "death_rate",
        "食事の質": "quality",
        "食べた割合（%）": "food_ratio",
        "失業率（%、全部の国）": "unemployment",
        "本当の停電（%）": "short_supply",
        "一般の家庭に届いた電気（%）": "home",
    }
    body = []
    for arm in arms:
        cmp = Compare(runs, arm)
        for label, name in items.items():
            value = mean_of(name, cmp.late)
            if cmp.pairs:
                base = statistics.mean(map(value, cmp.off))
                gaps = gap_text(cmp.gaps(value), unit="")
                body.append([LABELS[arm], label, len(cmp.pairs), f"{base:.3f}", gaps])
    return table(["腕", "数", "組", "切", "差（組の平均 ± 標準誤差）"], body)


def later(pairs, cols, names, marks, spans, worlds=None):
    """島ごとの（切の箱, 腕の箱）から、期間ごとの差の表の行を作る。marks の数が、標準誤差の 2 倍を超えて悪ければ【見る】を付ける。
    worlds（島の並びと同じ長さの、世界の印）を渡すと、差と標準誤差を世界ごとの平均から出す。"""
    body, look = [], []
    for what, some in spans:
        for name, label in names.items():
            at = cols.index(name)
            base, gaps, whose = [], [], []
            for i, boxes in enumerate(pairs):
                got = [[b[str(k)][at] for k in some if str(k) in b and b[str(k)][at] is not None] for b in boxes]
                if all(got):
                    means = [sum(v) / len(v) for v in got]
                    base.append(means[0])
                    gaps.append(means[1] - means[0])
                    whose.append(worlds[i] if worlds else i)
            by = {}
            for w, gap in zip(whose, gaps, strict=True):
                by.setdefault(w, []).append(gap)
            each = [statistics.mean(v) for v in by.values()]
            if len(each) < 2:
                continue
            mean, err = mean_err(each)
            mark = ""
            if name in marks and len(gaps) >= FEW and marks[name] * mean > 2 * err:
                mark = "【見る】"
                look.append(label)
            body.append([what, label, len(gaps), f"{statistics.mean(base):.3f}", gap_text(each, unit="") + mark])
    return body, look


LIFE = {
    "death_rate": "亡くなる人（1 年に 1,000 人あたり）",
    "quality": "食事の質",
    "unemployment": "失業率（%）",
    "food_ratio": "食べた割合（%）",
    "short_supply": "本当の停電（%）",
    "home": "一般の家庭に届いた電気（%）",
    "price": "電気料金（千）",
}
MORE_LIFE = {
    "happiness": "幸福度",
    "lit_part": "　幸福度のうち、電気の点",
    "jobs_part": "　幸福度のうち、仕事の点",
    "unpaid": "電気が余っているのに払えない（%）",
    "bill": "家計の電気代 ÷ 使う額（%）",
}
AFTER = (("入にしてから 48 ターン", range(4)), ("入にした後の全部", range(99)))


def chosen(runs, pick):
    """入にする前の 12 ターンの箱が pick に合う島（計画経済を除く。切と途中から入で同じ島）の、（切の箱, 途中から入の箱）。
    初めから入の腕は、同じ島をそろえられないので見ない。"""
    cols, pairs = None, []
    for a, b in Compare(runs, "mid").both():
        x, y = (run["probe"]["spans"] for run in (a, b))
        cols = x["columns"]
        for iid, boxes in x["islands"].items():
            before = boxes.get("-1")
            if before and before[0] != "planned" and pick(dict(zip(cols, before, strict=True))):
                pairs.append((boxes, y["islands"].get(iid, {})))
    return cols, pairs


def before_table(runs, pick, none, names, marks):
    """入にする前の様子で選んだ島の、その後を切と比べる。"""
    cols, pairs = chosen(runs, pick)
    if not pairs:
        return [none]
    body, look = later(pairs, cols, names, marks, AFTER)
    note = f"島の数 {len(pairs)}。"
    if len(pairs) < FEW:
        note += f"{FEW} 島に満たないので、読まない（README の読み方 3）。"
    elif look:
        note += f"{'・'.join(dict.fromkeys(look))}が標準誤差の 2 倍を超えて悪い。入にする前にわけを見る（README の読み方 3）。"
    return [note, "", *table(["期間", "数", "島", "切", "差（島の平均 ± 標準誤差）"], body)]


def short_islands(runs):
    """入にする前の 12 ターンに電気の足りなかった島。"""
    none = "入にする前に電気の足りなかった島は無い。"
    return before_table(runs, lambda x: (x["short_supply"] or 0) >= SHORT_BEFORE, none, LIFE, {"death_rate": 1})


def dear_islands(runs):
    """入にする前の 12 ターンに、発電は足りているのに電気代の重かった島（直した形では、いつもの量を買えなくなる島）。"""

    def pick(x):
        return (x["bill"] or 0) >= DEAR and (x["short_supply"] or 0) < 5

    none = f"入にする前に、発電は足りていて電気代が使う額の {DEAR:.0f}% 以上だった島は無い。"
    return before_table(runs, pick, none, {**LIFE, **MORE_LIFE}, {"death_rate": 1, "happiness": -1})


def cold_islands(runs, arms):
    """寒い島（家計の電気の要る量が 1.3 倍）とほかの島（計画経済を除く）を分けて、切と比べる。標準誤差は世界ごとの平均から。"""
    body, look = [], []
    for arm in arms:
        cmp = Compare(runs, arm)
        for zone, label in ((True, "寒い島"), (False, "ほかの島")):
            pairs, worlds_of, cols = [], [], None
            for pair, a, b in zip(cmp.pairs, cmp.off, cmp.on, strict=True):
                x, y = (run["probe"]["spans"] for run in (a, b))
                cols = x["columns"]
                for iid, boxes in x["islands"].items():
                    free = any(box[0] != "planned" for box in boxes.values())
                    if free and (x["climate"].get(iid) == "cold") == zone:
                        pairs.append((boxes, y["islands"].get(iid, {})))
                        worlds_of.append(pair)
            some = range(99) if cmp.late else range(-99, 99)
            marks = {"death_rate": 1, "happiness": -1} if zone else {}
            names = {k: v for k, v in {**LIFE, **MORE_LIFE}.items() if k != "price"}
            got, bad = later(pairs, cols, names, marks, ((LABELS[arm], some),), worlds_of) if pairs else ([], [])
            body += [[row[0], label, *row[1:]] for row in got]
            look += [f"{LABELS[arm]}の{k}" for k in bad]
    note = (
        f"寒い島で、{'・'.join(look)}が標準誤差の 2 倍を超えて悪い。入にする前にわけを見る（README の読み方 3）。"
        if look
        else ""
    )
    head = ["腕", "分け", "数", "島", "切", "差（世界の平均 ± 標準誤差）"]
    return [*([note, ""] if note else []), *table(head, body)]


def unpaid_table(runs, arms):
    """発電は足りている（本当の停電 5% 未満）のに払えなかった割合の、大きい 島×12 ターン の数（計画経済を除く。入にするターンから後）。
    数の増え減りを見るだけの表（直した形は、切が全部あきらめる値段より前から少しずつ減らすので、小さい割合の箱は増える）。"""
    body = []
    for arm in ("off", *arms):
        cells, high = 0, []
        for world in runs.values():
            if any(a not in world for a in ("off", *arms)):
                continue
            x = world[arm]["probe"]["spans"]
            cols = x["columns"]
            for iid, boxes in x["islands"].items():
                for k, box in boxes.items():
                    row = dict(zip(cols, box, strict=True))
                    if int(k) < 0 or row["regime"] == "planned" or (row["short_supply"] or 0) >= 5:
                        continue
                    cells += 1
                    high.append({**row, "climate": x["climate"].get(iid)})
        for line in (10, 30, 60):
            some = [r for r in high if (r["unpaid"] or 0) >= line]

            def mean(name, form="{:.2f}", some=some):
                got = [r[name] for r in some if r[name] is not None]
                return form.format(statistics.mean(got)) if got else "-"

            body.append(
                [
                    "切" if arm == "off" else LABELS[arm],
                    f"{line}% 以上",
                    f"{len(some)}（{100 * len(some) / max(1, cells):.2f}%）",
                    *(mean(n) for n in ("real_price", "fuel_price", "tax", "bill", "home", "happiness", "quality")),
                    f"{100 * sum(r['climate'] == 'cold' for r in some) / max(1, len(some)):.0f}%",
                ]
            )
    head = ["腕", "払えなかった割合", "島×12 ターン（全部の内）", "電気の実質の値段（千）", "燃料の実質の値段（千）"]
    return table(
        [*head, "消費税（%）", "電気代 ÷ 使う額（%）", "届いた電気（%）", "幸福度", "食事の質", "寒い島の割合"], body
    )


def short_table(runs, arms):
    """品切れの 2 つの見方と、片方の腕でだけ作られた財。"""
    body = []
    for arm in arms:
        cmp = Compare(runs, arm)
        if len(cmp.pairs) < 2:
            continue
        for goods, what in (("both", "両方の腕で作った財"), ("all", "作ったことのある財の全部")):
            for k, way in ((1, "売りが 0 だった割合"), (2, "買えなかった割合の平均")):
                got = cmp.short_rates(k, goods)
                mark = "【線】" if (goods, k) == ("both", 1) else ""
                base = statistics.mean(a for a, _ in got)
                body.append([LABELS[arm], what, way, f"{base:.3f}%", gap_text([b - a for a, b in got]) + mark])
    out = table(["腕", "財の分け", "見方", "切", "差"], body)
    body = []
    for arm in arms:
        cmp = Compare(runs, arm)
        at = 3 if cmp.late else 0
        for side, name in enumerate(("切だけで作った財", f"{LABELS[arm]}だけで作った財")):
            n, want, gone, which = 0, 0, 0, {}
            for pair in cmp.both():
                cells = [run["probe"]["short_goods"] for run in pair]
                for good in set(cells[side]) - set(cells[1 - side]):
                    n += 1
                    which[good] = which.get(good, 0) + 1
                    want += cells[side][good][at]
                    gone += cells[side][good][at + 1]
            top = "・".join(f"{g} {k}" for g, k in sorted(which.items(), key=lambda x: -x[1])[:5])
            rate = f"{100 * gone / want:.1f}%" if want else "-"
            body.append([LABELS[arm], name, n, rate, top or "-"])
    return [*out, "", *table(["腕", "分け", "組×財", "その品切れの率", "多い財"], body)]


def scene_table(runs, arms):
    """線で読む率の差を場面ごとに（1 つの場面だけで増えると、合わせた平均では薄まるので）。"""
    body = []
    for arm in arms:
        cmp = Compare(runs, arm)
        short = [b - a for a, b in cmp.short_rates()]
        outage = cmp.gaps(mean_of("short_supply", cmp.late))
        for what, gaps in (("品切れの率", short), ("本当の停電", outage)):
            by = {}
            for pair, gap in zip(cmp.pairs, gaps, strict=True):
                by.setdefault(pair[0], []).append((pair[1], gap))
            for scenario, some in sorted(by.items()):
                each = "・".join(f"種 {seed} {gap:+.3f}" for seed, gap in some)
                body.append([LABELS[arm], what, scenario, f"{statistics.mean(g for _, g in some):+.3f}", each])
    return table(["腕", "数", "場面", "平均（ポイント）", "組ごと"], body)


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
                seq(jobless, "{:.2f}"),
                seq(mean_of("short_supply", cmp.late), "{:.3f}"),
                seq(last("plant_size"), "{:.0f}"),
            ]
        )
    head = ["組", "実質 GDP", "人口", "物価指数", "崩れ", "取引の途絶え", "失業率（市場と混合）", "本当の停電"]
    return table([*head, "発電所の大きさ"], body)


def report(runs, broken, lines):
    arms = tuple(LABELS)
    count = "・".join(f"{LABELS[a]} {len(Compare(runs, a).pairs)}" for a in arms)
    out = ["# hc-necessity-1230: 家計の電気（電気に使える額は必需品の予算の 0.15 まで）の切と入", ""]
    out += [f"切とそろった組（16 が全部）: {count}。", ""]
    out += [f"入にする前が切と違うので外した走り: {'・'.join(broken) or 'なし'}。", ""]
    out += table(["線", "判定", "数"], [[x["id"], x["verdict"], x["note"]] for x in lines])
    out += ["", "## 世界の様子", "", *world_table(runs, arms)]
    out += ["", "## 暮らしと停電の、組ごとの差", "", *gap_table(runs, arms)]
    out += ["", "## 入にする前に電気の足りなかった島の、その後（途中から入。計画経済を除く）", "", *short_islands(runs)]
    head = f"入にする前に、発電は足りていて電気代が使う額の {DEAR:.0f}% 以上だった島の、その後（同）"
    out += ["", f"## {head}", "", *dear_islands(runs)]
    out += ["", "## 寒い島とほかの島（計画経済を除く）", "", *cold_islands(runs, arms)]
    out += ["", "## 発電は足りているのに、払えなかった割合の大きい 島×12 ターン", "", *unpaid_table(runs, arms)]
    out += ["", "## 品切れの見方", "", *short_table(runs, arms)]
    out += ["", "## 場面ごとの差", "", *scene_table(runs, arms)]
    for arm in arms:
        out += ["", f"## 組ごと（{LABELS[arm]} ÷ 切か、切 / {LABELS[arm]}）", ""]
        out += pair_table(Compare(runs, arm))
    return "\n".join([*out, ""])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", nargs="+", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    runs, broken = read_runs(args.manifest)
    lines = judge(runs)
    os.makedirs(args.out, exist_ok=True)
    with open(os.path.join(args.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write(report(runs, broken, lines))
    with open(os.path.join(args.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump({"lines": lines}, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
