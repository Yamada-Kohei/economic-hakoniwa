"""home-keep-1231 の集計: 家計の 3 つの決まり（電気の段の注文 LB-47、食べ物の分だけ貯金を崩す LB-53、貯金の尽きた失業者が村へ帰る
PO-75。台帳 W-434・W-446）と、工場の電気代の取り置き（LB-55、台帳 W-485）を、切（off）・家計の 3 つ（home）・電気代の取り置き（keep）・
全部（all）・途中から全部（mid）で並べ、合格線（tally.json。回す前に決めた物）を判定する。

比べ方（BASES）:
- all・mid: 入にする形（4 つ一緒）を、そのまま切と比べる。合否の線のほとんどはここ
- home・keep: 1 つの物の効き。もう片方が切の時（home − off）と入の時（all − keep）の、2 つの比べを組ごとにならす（組の数が 2 倍に
  なるのと同じ）。標準誤差は、ならした 16 個の数のばらつきから
- home1・keep1: 1 つだけを入にした形（home − off、keep − off）。2 つの物が効き合う時に、まとめた比べの代わりに読む

途中から入の腕は、入にする前のターンが切と 1 つでも違えば比べられないので、数えない（線は hold になる）。
足した 16 組（MORE。README の読み方 2）が全部そろった比べは、合わせた 32 組で読む。32 組でも揺れが広くて見分けられない線は、
外れにする。足した回しの manifest.json も一緒に渡す。

    python3 tally.py --manifest <作業フォルダ>/manifest.json [足した回しの manifest.json] --out <作業フォルダ>/script-out
"""

import argparse
import json
import os
import re
import statistics

RUN = re.compile(r"^hk-(?P<arm>off|home|keep|all|mid)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
LABELS = {"home": "家計の 3 つ", "keep": "電気代の取り置き", "all": "全部", "mid": "途中から全部"}
# 比べ → [(もとの腕, 比べる腕), ...]。2 つある比べは、組ごとにならして読む
BASES = {
    "all": [("off", "all")],
    "mid": [("off", "mid")],
    "home": [("off", "home"), ("keep", "all")],
    "keep": [("off", "keep"), ("home", "all")],
    "home1": [("off", "home")],
    "keep1": [("off", "keep")],
}


def worlds(four, two):
    """full と同じ形の 16 組。plan と small は種 four、ほかの場面は種 two。"""
    many = {(k, seed) for k in ("plan", "small") for seed in four}
    return many | {(k, seed) for k in ("open", "none", "independent", "war") for seed in two}


PAIRS, MORE = worlds(range(311, 315), (311, 312)), worlds(range(315, 319), (313, 314))
# 崩れの合計と、そのうち取引の途絶えの、切からの増えの線。（比べ, 組の数）ごと。32 組は揺れの幅に合わせて √2 倍
COLLAPSE = {("all", 16): (30, 15), ("all", 32): (42, 21), ("mid", 16): (15, 8), ("mid", 32): (21, 11)}
GROWTH, CPI, JOBLESS, WIDE = 0.98, (0.95, 1.05), 0.5, 0.5
# 亡くなる人の線。ア: 差の標準誤差の 2 倍が DEATHS_WIDE を超えたら保留。イ: 差が DEATHS_STEP を超えた国を「増えた」「減った」に
# 数え（49 か国の世界の試しの線 4 と同じ）、1 組あたりの〔増えた国 − 減った国〕の標準誤差の 2 倍が TILT_WIDE を超えたら保留
DEATHS_WIDE, DEATHS_STEP, AIM = 0.3, 0.6, 0.7
TILT_WIDE = {"all": 1.5, "home1": 1.5, "keep1": 1.5, "mid": 1.0, "home": 1.0}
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
                if p.endswith(".hk.json"):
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


def tail(name, n=50):
    """列 name の、最後の n ターンの平均。"""
    return lambda run: statistics.mean(rows(run, name)[-n:])


def last(name):
    return lambda run: rows(run, name)[-1]


def jobless(run):
    """市場経済と混合経済の国の失業率（%）の、最後の 100 ターンの平均。"""
    lands = [rows(run, f"islands_{n}")[-LAST:] for n in FREE]
    rates = [rows(run, f"jobless_{n}")[-LAST:] for n in FREE]
    total = sum(map(sum, lands))
    both = zip(lands, rates, strict=True)
    return sum(a * b for x, y in both for a, b in zip(x, y, strict=True)) / max(1, total)


def deaths_in(run, iid, when=None):
    """計画経済でない国の亡くなる人の、終わりの 96 ターンの平均。when（入にするターンから 12 ターンずつの箱の番号）を渡せば、その箱。"""
    x = run["probe"]["spans"]
    at, boxes = x["columns"].index("death_rate"), x["islands"].get(iid, {})
    whole = sorted(int(k) for k, box in boxes.items() if box[1] == x["width"])
    some = whole[-8:] if when is None else [when]
    got = [boxes[str(k)] for k in some if k in whole]
    if len(got) < len(some) or not got or any(box[0] == "planned" for box in got):
        return None
    return statistics.mean(box[at] for box in got)


def moved(some, when=None):
    """[(もとの走り, 比べる走り), ...] の全部で、亡くなる人が DEATHS_STEP を超えて（増えた国の数, 減った国の数, 比べた国の数）。"""
    up = down = every = 0
    for iid in some[0][0]["probe"]["spans"]["islands"]:
        got = [(deaths_in(a, iid, when), deaths_in(b, iid, when)) for a, b in some]
        if any(None in pair for pair in got):
            continue
        steps = [y - x for x, y in got]
        every += 1
        up += int(min(steps) > DEATHS_STEP)
        down += int(max(steps) < -DEATHS_STEP)
    return up, down, every


def tilt(a, b):
    """亡くなる人がはっきり増えた国の数 − 減った国の数（終わりの 96 ターン）。"""
    up, down, _ = moved([(a, b)])
    return up - down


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
    """BASES の 1 つの比べを、要る腕が全部そろった組で読む。初めの 16 組（足した 16 組が全部そろった比べは、合わせた 32 組）。"""

    def __init__(self, runs, name, only=None):
        self.name, self.late, self.bases = name, name == "mid", BASES[name]
        need = {arm for pair in self.bases for arm in pair}
        whole = {p for p, r in runs.items() if need <= set(r)}
        want = only or (PAIRS | MORE if whole >= MORE else PAIRS)
        self.pairs = sorted(whole & want)
        self.full = whole >= want
        self.off = [runs[p][self.bases[0][0]] for p in self.pairs]
        self.on = [runs[p][self.bases[0][1]] for p in self.pairs]
        self.each = [[(runs[p][x], runs[p][y]) for x, y in self.bases] for p in self.pairs]  # 組 → 比べの並び

    def both(self):
        return zip(self.off, self.on, strict=True)

    def sums(self, value):
        flat = [ab for some in self.each for ab in some]
        return sum(value(a) for a, _ in flat), sum(value(b) for _, b in flat)

    def ratio(self, value):
        a, b = self.sums(value)
        return b / a if a else 0.0

    def gaps(self, value):
        """組ごとの差（2 つの比べがあれば、その平均）。"""
        return [statistics.mean(value(b) - value(a) for a, b in some) for some in self.each]

    def bases_mean(self, value):
        got = [value(a) for some in self.each for a, _ in some]
        return statistics.mean(got) if got else 0.0

    def line(self, name, ok, note, hold=False):
        if not self.full:
            note += f"（{len(self.pairs)} 組しかそろっていない）"
        verdict = "hold" if hold or not self.full else "pass" if ok else "fail"
        return {"id": name, "verdict": verdict, "note": note}

    def collapse(self, name):
        more, stops = COLLAPSE["mid" if self.late else "all", 32 if len(self.pairs) == 32 else 16]
        a, b = self.sums(lambda run: sum(kinds(run).values()))
        c, d = self.sums(lambda run: kinds(run).get("no_trade", 0))
        note = f"{len(self.pairs)} 組、崩れ {a} → {b}（{b - a:+d}。線 +{more}）、"
        note += f"取引の途絶え {c} → {d}（{d - c:+d}。線 +{stops}）"
        return self.line(name, b <= a + more and d <= c + stops, note)

    def growth(self, name):
        """産出と消費は量で読む（物価指数は毎月の重みでつなぐので、値段の動き方が変わると道すじの分だけずれる）。"""
        got = {"付加価値の量": tail("made"), "家計の買った量": tail("bought"), "人口": probe("population")}
        got = {k: self.ratio(v) for k, v in got.items()}
        note = f"{len(self.pairs)} 組、" + "・".join(f"{k} {v:.4f} 倍" for k, v in got.items())
        note += f"（参考: 物価指数で割った実質 GDP {self.ratio(probe('real_gdp')):.4f} 倍）"
        return self.line(name, min(got.values()) >= GROWTH, note)

    def cpi(self, name):
        value = probe("cpi_mean")
        got = [value(b) / value(a) for a, b in self.both() if value(a)]
        mid = statistics.median(got) if got else float("inf")
        return self.line(name, CPI[0] <= mid <= CPI[1], f"{len(self.pairs)} 組、中央値 {mid:.4f}")

    def jobless(self, name):
        if len(self.pairs) < 2:
            return self.line(name, False, "組が足りない")
        gaps = self.gaps(jobless)
        note = f"{len(self.pairs)} 組、切 {self.bases_mean(jobless):.3f}% から {gap_text(gaps)}"
        return self.line(name, mean_err(gaps)[0] <= JOBLESS, note)

    def deaths(self, name):
        """亡くなる人（計画経済でない国。飢えを除く）が、切より増えたと言えない。2 つとも内なら合格。
        ア: 組ごとの差の平均が標準誤差の 2 倍以下。イ: はっきり増えた国の数 − 減った国の数の、組ごとの平均が標準誤差の 2 倍以下
        （はっきり = 比べの全部で DEATHS_STEP を超えて同じ向き。見る期間は、初めから入なら終わりの 96 ターン、途中から入なら、入に
        してから 37〜48 ターン〔前の試しで外れた線と同じ期間〕）。内でも、標準誤差の 2 倍が DEATHS_WIDE か TILT_WIDE を超えたら
        見分けられないので、保留（32 組でも超えたら外れ）。"""
        if len(self.pairs) < 2:
            return self.line(name, False, "組が足りない")
        value = mean_of("death_free", self.late)
        gaps = self.gaps(value)
        mean, err = mean_err(gaps)
        more, less, _ = self.moved()
        lean, lean_err = mean_err([a - b for a, b in zip(more, less, strict=True)])
        good = mean <= 2 * err, lean <= 2 * lean_err
        wide = 2 * err > DEATHS_WIDE, 2 * lean_err > TILT_WIDE[self.name]
        unsure = ["。揺れが広く、見分けられない" if x and y else "" for x, y in zip(good, wide, strict=True)]
        note = f"{len(gaps)} 組、ア: 切 {self.bases_mean(value):.3f} から {gap_text(gaps, unit='')}{unsure[0]}"
        note += f"、イ: 増えた国 {sum(more)}・減った国 {sum(less)}（1 組あたり {lean:+.2f} ± {lean_err:.2f}）{unsure[1]}"
        return self.line(name, all(good) and not any(wide), note, hold=all(good) and any(wide) and len(gaps) < 32)

    def moved(self):
        """組ごとの、亡くなる人がはっきり増えた国の数・減った国の数・比べた国の数。"""
        return tuple(zip(*(moved(some, 3 if self.late else None) for some in self.each), strict=True))

    def aim(self, name, apart=False):
        """お金が無くて電気を買えずに落ちた仕事（計画経済でない国）が、もとの AIM 倍以下。apart なら、比べの 1 つずつがどれも内。"""
        value = sum_of("lost_power")
        each = [[sum(value(some[k][i]) for some in self.each) for i in (0, 1)] for k in range(len(self.bases))]
        a, b = (sum(x) for x in zip(*each, strict=True))
        share = 100 * a / max(1, self.sums(sum_of("aimed"))[0])
        note = f"{len(self.pairs)} 組 × {len(each)}、{a:,.0f} → {b:,.0f} 席・月（{b / a if a else 0:.3f} 倍。もとは予定の {share:.3f}%）"
        if len(each) > 1:
            names = [
                f"{LABELS[y]} − {LABELS.get(x, '切')} {n / m if m else 0:.3f} 倍"
                for (x, y), (m, n) in zip(self.bases, each, strict=True)
            ]
            note += f"。1 つずつは {'・'.join(names)}"
        return self.line(name, all(n <= AIM * m for m, n in (each if apart else [(a, b)])), note)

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
        return self.rate(name, self.bases_mean(value), self.gaps(value))

    def short_rates(self, what=1, goods="both"):
        """組ごとの（切, 腕）の品切れの率（%。比べが 2 つあれば平均）。両方の腕で作ったことのある財だけ（goods が all なら全部の財）。"""
        got = [self.short_pairs(k, what, goods) for k in range(len(self.bases))]
        return [[statistics.mean(x) for x in zip(*some, strict=True)] for some in zip(*got, strict=True)]

    def short_pairs(self, which, what, goods):
        at = 3 if self.late else 0
        out = []
        for a, b in (some[which] for some in self.each):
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
    for arm in ("all", "mid"):
        out += lines_of(Compare(runs, arm), arm)
    return [*out, home_deaths(runs), keep_aim(runs)]


def lines_of(cmp, name):
    """1 つの比べを、7 本の線に当てる。"""
    got = [cmp.collapse(f"{name}_collapse"), cmp.growth(f"{name}_growth"), cmp.cpi(f"{name}_cpi")]
    got += [cmp.jobless(f"{name}_jobless"), cmp.outage(f"{name}_outage"), cmp.short(f"{name}_short")]
    return [*got, cmp.deaths(f"{name}_deaths")]


def crossing(runs, gap):
    """効き合い: 組ごとの〔全部 − 電気代の取り置き〕−〔家計の 3 つ − 切〕の (平均, 標準誤差, 標準誤差の 2 倍を超えたか)。"""
    whole = [r for _, r in sorted(runs.items()) if {"off", "home", "keep", "all"} <= set(r)]
    if len(whole) < 2:
        return 0.0, 0.0, False
    mean, err = mean_err([gap(r["keep"], r["all"]) - gap(r["off"], r["home"]) for r in whole])
    return mean, err, abs(mean) > 2 * err > 0


def home_deaths(runs, only=None):
    """家計の 3 つの効きの、亡くなる人の線。平均（ア）か国の数（イ）のどちらかに効き合いがあれば、2 つの比べをならさず、
    〔家計の 3 つ − 切〕と〔全部 − 切〕の両方が内の時だけ合格（README の読み方 3）。"""
    name = "home_deaths"
    value = mean_of("death_free")
    some = {"平均": crossing(runs, lambda a, b: value(b) - value(a)), "国の数": crossing(runs, tilt)}
    found = [f"{k} {mean:+.3f} ± {err:.3f}" for k, (mean, err, crossed) in some.items() if crossed]
    if not found:
        return Compare(runs, "home", only).deaths(name)
    both = [Compare(runs, k, only).deaths(name) for k in ("home1", "all")]
    got = {x["verdict"] for x in both}
    verdict = next(v for v in ("fail", "hold", "pass") if v in got)
    note = f"効き合い（{'・'.join(found)}）があるので、家計の 3 つ − 切: {both[0]['note']}。全部 − 切: {both[1]['note']}"
    return {"id": name, "verdict": verdict, "note": note}


def keep_aim(runs, only=None):
    """電気代の取り置きのねらい。2 つの比べの合計で読む。効き合いがあれば、2 つの比べのどちらも内の時だけ合格（README の読み方 3）。"""
    share = share_of("lost_power", "aimed")
    mean, err, crossed = crossing(runs, lambda a, b: share(b) - share(a))
    line = Compare(runs, "keep", only).aim("keep_aim", apart=crossed)
    if crossed:
        line["note"] += f"。効き合い（予定の % で {mean:+.3f} ± {err:.3f}）があるので、1 つずつ読む"
    return line


# --- 参考の表 -----------------------------------------------------------------------------------


def table(head, body):
    cells = [f"| {' | '.join(head)} |", "|" + "---|" * len(head)]
    return [*cells, *(f"| {' | '.join(str(c) for c in row)} |" for row in body)]


def world_table(runs, arms):
    whole = [r for r in runs.values() if all(a in r for a in ("off", *arms))]
    names = sorted({k for r in whole for run in r.values() for k in kinds(run)})
    items = [
        ("付加価値の量（最後の 50 ターンの平均）", tail("made"), "{:.4g}", 1),
        ("うち計画経済の島", tail("made_planned"), "{:.4g}", 1),
        ("家計の買った量（同）", tail("bought"), "{:.4g}", 1),
        ("うち計画経済の島", tail("bought_planned"), "{:.4g}", 1),
        ("実質 GDP（÷ 物価指数。同）", probe("real_gdp"), "{:.4g}", 1),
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


def percent(value):
    """もとの腕を 100 とした時の、比べる腕の増え減り（%）を、組ごとの数にする。"""
    return lambda a, b: 100 * (value(b) / value(a) - 1) if value(a) else 0.0


def minus(value):
    return lambda a, b: value(b) - value(a)


def share_of(name, every):
    """列 name の合計 ÷ 列 every の合計（%）。"""
    return lambda run: 100 * sum_of(name)(run) / max(1, sum_of(every)(run))


def short_gap(a, b):
    """両方の腕で作ったことのある財の、品切れの率（%）の差。"""
    x, y = (run["probe"]["short_goods"] for run in (a, b))
    some = set(x) & set(y)
    rates = [100 * sum(z[g][1] for g in some) / max(1, sum(z[g][0] for g in some)) for z in (x, y)]
    return rates[1] - rates[0]


# 名前 → （もとの腕と比べる腕から組ごとの数を出す関数, 悪い向き〔+1 は増えると悪い。0 は印を付けない = 見るだけ〕）
EFFECTS = {
    "付加価値の量（最後の 50 ターン。%）": (percent(tail("made")), -1),
    "家計の買った量（同。%）": (percent(tail("bought")), -1),
    "人口（最後。%）": (percent(probe("population")), 0),
    "失業率（市場と混合、最後の 100 ターン。ポイント）": (minus(jobless), 1),
    "本当の停電（ポイント）": (minus(mean_of("short_supply")), 1),
    "品切れの率（両方の腕で作った財。ポイント）": (short_gap, 1),
    "亡くなる人（計画経済でない国。1 年に 1,000 人あたり）": (minus(mean_of("death_free")), 1),
    "亡くなる人がはっきり増えた国 − 減った国（1 組あたりの数）": (tilt, 0),
    "食事の質": (minus(mean_of("quality")), 0),
    "食べた割合（ポイント）": (minus(mean_of("food_ratio")), -1),
    "お金切れで電気を買えずに落ちた仕事（予定の %）": (minus(share_of("lost_power", "aimed")), 0),
    "ほかの財のお金切れで落ちた仕事（予定の %）": (minus(share_of("lost_funds", "aimed")), 0),
    "お金切れで落ちた仕事の合計（電気とほかの財。予定の %）": (
        lambda a, b: sum(share_of(k, "aimed")(b) - share_of(k, "aimed")(a) for k in ("lost_power", "lost_funds")),
        0,
    ),
    "払われないまま働く人（雇われている人の %）": (minus(share_of("unpaid_workers", "workers")), 0),
    "休業手当の人（雇われている人の %）": (minus(share_of("furloughed", "workers")), 0),
    "1 つも動かなかった食品工場（%）": (minus(share_of("food_idle", "food_plants")), 0),
    "倒産と閉鎖（1 組の合計。件）": (minus(lambda r: sum_of("bankrupt")(r) + sum_of("closed")(r)), 1),
}


def starved_table(runs):
    """飢えで亡くなった人（全部の国・全部のターンの合計）。合否の線は無いが、切より多ければ止める（README の読み方 7）。"""
    body = []
    for name in ("home1", "keep1", "all", "mid"):
        cmp = Compare(runs, name)
        a, b = cmp.sums(probe("starved"))
        body.append([name_of(name), len(cmp.pairs), f"{a:,.0f} → {b:,.0f}", "【止める】わけを見る" if b > a else "増えていない"])
    return table(["比べ", "組", "飢えで亡くなった人", ""], body)


def name_of(name):
    """比べ → 〔比べる腕 − もとの腕〕の並び。"""
    return "・".join(f"{LABELS[y]} − {LABELS.get(x, '切')}" for x, y in BASES[name])


def moved_table(runs):
    """亡くなる人がはっきり（DEATHS_STEP を超えて）増えた国と減った国の数。2 つの比べのそれぞれと、途中から入の 12 ターンずつ
    （README の読み方 3・9）。"""
    whole = {p: r for p, r in runs.items() if {"off", "home", "keep", "all"} <= set(r)}
    rows = [("終わりの 96 ターン", name_of(k), Compare(whole, k), None) for k in ("home1", "keep1", "all")]
    for x, y in (("keep", "all"), ("home", "all")):
        cmp = Compare(whole, "all")
        cmp.each = [[(whole[p][x], whole[p][y])] for p in cmp.pairs]
        rows.append(("終わりの 96 ターン", f"{LABELS[y]} − {LABELS[x]}", cmp, None))
    rows += [("終わりの 96 ターン", f"家計の 3 つの 2 つの比べの、両方（{name_of('home')}）【線】", Compare(whole, "home"), None)]
    mid = Compare(runs, "mid")
    rows += [("終わりの 96 ターン", name_of("mid"), mid, None)]
    rows += [(f"入にしてから {12 * k + 1}〜{12 * k + 12}", name_of("mid") + "【線】" * (k == 3), mid, k) for k in range(16)]
    body, look = [], []
    for when, what, cmp, k in rows:
        got = [moved(some, k) for some in cmp.each]
        got = [x for x in got if x[2]]
        if len(got) < 2:
            continue
        lean, err = mean_err([up - down for up, down, _ in got])
        mark = "【見る】" if cmp is mid and lean > 2 * err > 0 else ""
        if mark:
            look.append(when)
        up, down, every = (sum(x) for x in zip(*got, strict=True))
        body.append([when, what, len(got), every, up, down, f"{lean:+.2f} ± {err:.2f}{mark}"])
    note = f"途中から入で、増えた国に偏った時期: {'・'.join(look)}（README の読み方 9）。" if look else ""
    head = ["期間", "比べ", "組", "国", "増えた国", "減った国", "1 組あたりの〔増えた国 − 減った国〕"]
    return [*([note, ""] if note else []), *table(head, body)]


def alone_table(runs):
    """片方だけを入にした形を、全部を入にした形と同じ線に当てる（README の読み方 5。合否には入れない）。"""
    lines = []
    for name in ("home1", "keep1"):
        cmp = Compare(runs, name)
        if len(cmp.pairs) >= 2:
            lines += lines_of(cmp, name)
            lines += [cmp.aim("keep1_aim")] if name == "keep1" else []
    return table(
        ["線（home1 = 家計の 3 つ − 切、keep1 = 電気代の取り置き − 切）", "内か", "数"],
        [[x["id"], x["verdict"], x["note"]] for x in lines],
    )


def more_table(runs, lines):
    """足した 16 組だけを、同じ線に当てる（README の読み方 2）。合わせた 32 組では内なのに、ここで外れた線には【見る】。"""
    whole = {x["id"]: x["verdict"] for x in lines}
    some = {p: r for p, r in runs.items() if p in MORE}
    got = [x for arm in ("all", "mid") for x in lines_of(Compare(some, arm, MORE), arm) if Compare(some, arm, MORE).full]
    if Compare(some, "home", MORE).full:
        got += [home_deaths(some, MORE), keep_aim(some, MORE)]
    if not got:
        return ["足した組は無い。"]
    body = []
    for x in got:
        mark = "【見る】" if x["verdict"] == "fail" and whole[x["id"]] == "pass" else ""
        body.append([x["id"], whole[x["id"]], x["verdict"] + mark, x["note"]])
    return table(["線", "合わせた組", "足した 16 組だけ", "数"], body)


def effect_table(runs):
    """2 つの物それぞれの効き（まとめた比べ）と、効き合い（電気代の取り置きが入の時と切の時の、家計の 3 つの効きの差）。
    README の読み方 3・4。"""
    whole = {p: r for p, r in sorted(runs.items()) if {"off", "home", "keep", "all"} <= set(r)}
    if len(whole) < 2:
        return ["切・家計の 3 つ・電気代の取り置き・全部がそろった組が足りない。"]
    body, look = [], []
    for label, (gap, bad) in EFFECTS.items():
        got = {k: [] for k in ("home", "keep", "cross", "home1", "keep1", "all")}
        for r in whole.values():
            home1, home2 = gap(r["off"], r["home"]), gap(r["keep"], r["all"])
            keep1, keep2 = gap(r["off"], r["keep"]), gap(r["home"], r["all"])
            got["home"].append((home1 + home2) / 2)
            got["keep"].append((keep1 + keep2) / 2)
            got["cross"].append(home2 - home1)
            got["home1"].append(home1)
            got["keep1"].append(keep1)
            got["all"].append(gap(r["off"], r["all"]))
        row = [label]
        _, _, crossed = crossing(whole, gap)
        for k, gaps in got.items():
            mean, err = mean_err(gaps)
            text = gap_text(gaps, unit="")
            if k == "cross" and crossed:
                text += "【効き合い】"
            read = k in (("home1", "keep1") if crossed else ("home", "keep"))
            if read and bad and bad * mean > 2 * err > 0:
                text += "【見る】"
                look.append(f"{LABELS[k.rstrip('1')]}の「{label}」")
            row.append(text)
        body.append(row)
    head = ["数（組の平均 ± 標準誤差）", "家計の 3 つ（まとめた比べ）", "電気代の取り置き（まとめた比べ）", "効き合い（差の差）"]
    head += ["家計の 3 つ − 切", "電気代の取り置き − 切", "全部 − 切"]
    note = f"{'・'.join(look)}が標準誤差の 2 倍を超えて悪い。入にする前にわけを見る（README の読み方 4）。" if look else ""
    return [f"{len(whole)} 組。", "", *([note, ""] if note else []), *table(head, body)]


REPEAT = "亡くなる人がはっきり増えた国 − 減った国（1 組あたりの数）"  # 足した頼みの README の読み方 5（電気代の取り置きの欄だけ）
SPLIT = (
    "失業率（市場と混合、最後の 100 ターン。ポイント）",
    "亡くなる人（計画経済でない国。1 年に 1,000 人あたり）",
    REPEAT,
    "お金切れで電気を買えずに落ちた仕事（予定の %）",
    "ほかの財のお金切れで落ちた仕事（予定の %）",
    "お金切れで落ちた仕事の合計（電気とほかの財。予定の %）",
    "休業手当の人（雇われている人の %）",
    "倒産と閉鎖（1 組の合計。件）",
)


def split_table(runs):
    """元の 16 組・足した 16 組・合わせた 32 組を並べる（足した頼みの README の読み方 5・6）。家計の 3 つと電気代の取り置きは
    まとめた比べ、全部は切との比べ。"""
    whole = {p: r for p, r in sorted(runs.items()) if {"off", "home", "keep", "all"} <= set(r)}
    if not MORE <= set(whole) or not PAIRS <= set(whole):
        return ["足した組は無い（か、そろっていない）。"]
    parts = {"元の 16 組": PAIRS, "足した 16 組": MORE, "合わせた 32 組": PAIRS | MORE}
    body, look = [], ""
    for label in SPLIT:
        gap = EFFECTS[label][0]
        for k in ("home", "keep", "all"):
            row, over = [label, name_of(k)], {}
            for part, some in parts.items():
                bases = BASES[k]
                gaps = [statistics.mean(gap(whole[p][x], whole[p][y]) for x, y in bases) for p in sorted(some)]
                mean, err = mean_err(gaps)
                over[part] = mean > 2 * err > 0
                row.append(gap_text(gaps, unit=""))
            if label == REPEAT and k == "keep":
                if over["足した 16 組"]:
                    look = "電気代の取り置きで、足した 16 組だけでも、増えた国に標準誤差の 2 倍を超えて偏った（読み方 5 のア）。"
                elif over["合わせた 32 組"]:
                    look = "電気代の取り置きで、合わせた 32 組では増えた国に偏ったまま。足した 16 組だけでは偏っていない（読み方 5 のイ）。"
                else:
                    look = "電気代の取り置きの、増えた国への偏りは、くり返さなかった（読み方 5 のウ）。"
            body.append(row)
    return [look, "", *table(["数（組の平均 ± 標準誤差）", "比べ", *parts], body)]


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
                gaps = gap_text(cmp.gaps(value), unit="")
                body.append([LABELS[arm], label, len(cmp.pairs), f"{cmp.bases_mean(value):.3f}", gaps])
    return table(["腕", "数", "組", "切", "差（組の平均 ± 標準誤差）"], body)


FOOD_STOPS = {
    "1 つも動かなかった": "food_idle",
    "電気か電気代のせい（停電・採算が合わない・お金が無い）": "food_power",
    "お金が足りない（原料も電気も）": "food_funds",
}
PLANT_STOPS = {
    "燃料が無いか高い": "power_fuel",
    "お金が無い（燃料も賃金も）": "power_money",
    "人手が足りない": "power_workers",
}


def stop_table(runs, arms, items, every_name, what):
    """計画経済でない島の、食品工場か発電所の止まり方（食品工場は、49 か国の世界の小さい試しで線を外れた数。
    README の読み方 8）。"""
    body, look = [], []
    for arm in arms:
        cmp = Compare(runs, arm)
        for label, name in items.items():
            some, every = sum_of(name, cmp.late), sum_of(every_name, cmp.late)

            def share(run, some=some, every=every):
                return 100 * some(run) / max(1, every(run))

            if len(cmp.pairs) < 2:
                continue
            a, b = cmp.sums(some)
            mean, err = mean_err(cmp.gaps(share))
            mark = "【見る】" if items is FOOD_STOPS and mean > 2 * err else ""
            if mark:
                look.append(f"{LABELS[arm]}の「{label}」")
            row = [LABELS[arm], label, f"{a:,.0f} → {b:,.0f}", f"{b / a:.3f}" if a else "-", f"{cmp.bases_mean(share):.3f}%"]
            body.append([*row, gap_text(cmp.gaps(share)) + mark])
    note = f"{'・'.join(look)}が標準誤差の 2 倍を超えて増えた。入にする前にわけを見る（README の読み方 8）。" if look else ""
    head = ["腕", f"{what}×ターン", "数の合計", "比", "切の割合", "割合の差（組の平均 ± 標準誤差）"]
    return [*([note, ""] if note else []), *table(head, body)]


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
        note += f"{FEW} 島に満たないので、読まない（README の読み方 6）。"
    elif look:
        note += f"{'・'.join(dict.fromkeys(look))}が標準誤差の 2 倍を超えて悪い。入にする前にわけを見る（README の読み方 6）。"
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
            for pair, (a, b) in ((p, ab) for p, some in zip(cmp.pairs, cmp.each, strict=True) for ab in some):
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
        f"寒い島で、{'・'.join(look)}が標準誤差の 2 倍を超えて悪い。入にする前にわけを見る（README の読み方 6）。" if look else ""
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
    return table([*head, "消費税（%）", "電気代 ÷ 使う額（%）", "届いた電気（%）", "幸福度", "食事の質", "寒い島の割合"], body)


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
    out = ["# home-keep-1231: 家計の 3 つの決まり（電気の段の注文・貯金で食べる・村へ帰る）と、工場の電気代の取り置き", ""]
    out += [f"切とそろった組（16 が全部）: {count}。", ""]
    out += [f"入にする前が切と違うので外した走り: {'・'.join(broken) or 'なし'}。", ""]
    out += table(["線", "判定", "数"], [[x["id"], x["verdict"], x["note"]] for x in lines])
    out += ["", "## 飢えで亡くなった人（README の読み方 7）", "", *starved_table(runs)]
    out += ["", "## それぞれの効きと、効き合い", "", *effect_table(runs)]
    out += ["", "## 元の 16 組・足した 16 組・合わせた 32 組（足した頼みの README の読み方 5・6）", "", *split_table(runs)]
    out += ["", "## 亡くなる人がはっきり増えた国と減った国の数", "", *moved_table(runs)]
    out += ["", "## 片方だけを入にした形を、同じ線に当てる（README の読み方 5。合否には入れない）", "", *alone_table(runs)]
    out += ["", "## 足した 16 組だけを、同じ線に当てる（README の読み方 2）", "", *more_table(runs, lines)]
    out += ["", "## 世界の様子", "", *world_table(runs, arms)]
    out += ["", "## 暮らしと停電の、組ごとの差", "", *gap_table(runs, arms)]
    out += ["", "## 入にする前に電気の足りなかった島の、その後（途中から入。計画経済を除く）", "", *short_islands(runs)]
    head = f"入にする前に、発電は足りていて電気代が使う額の {DEAR:.0f}% 以上だった島の、その後（同）"
    out += ["", f"## {head}", "", *dear_islands(runs)]
    out += ["", "## 寒い島とほかの島（計画経済を除く）", "", *cold_islands(runs, arms)]
    out += ["", "## 発電は足りているのに、払えなかった割合の大きい 島×12 ターン", "", *unpaid_table(runs, arms)]
    out += ["", "## 食品工場の止まり方（計画経済でない島）", "", *stop_table(runs, arms, FOOD_STOPS, "food_plants", "食品工場")]
    out += ["", "## 発電所が動きを減らしたわけ（計画経済でない島。見るだけ）", ""]
    out += stop_table(runs, arms, PLANT_STOPS, "power_plants", "発電所")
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
