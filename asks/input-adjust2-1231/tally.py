"""input-adjust の集計: 工場の原料の、在庫の目安との差を 1 ターンに埋める割合（MK-73 market.input_adjust、台帳 W-479）を 0.25 から
0.5 へ上げた腕を、0.25 のまま（off）と並べて、合格線（tally.json。回す前に決めた物）を判定する。「入」は 0.5、「切」は 0.25。

- on = 初めから入、mid = 途中から入（もう動いている公開の世界で上げる形。上げるターンから後だけで読む）
- 産出と消費は量で読む: 作った量 − 工場が使った量（付加価値の量）と、家計の買った量を、どの島・どのターンも同じ初めの値段で
  足した額。物価指数で割った実質 GDP と消費は、参考の表に出す（値段の動き方が変わると、指数の道すじの分だけずれるので）
- 途中から入の腕は、入にする前のターンが切と 1 つでも違えば比べられないので、数えない（線は hold になる）
- 足した 16 組（MORE。README の読み方 2）が全部そろった腕は、合わせた 32 組で読む。足した回しの manifest.json も一緒に渡す

    python3 tally.py --manifest <作業フォルダ>/manifest.json [足した回しの manifest.json] --out <作業フォルダ>/script-out
"""

import argparse
import json
import math
import os
import re
import statistics

RUN = re.compile(r"^ia-(?P<arm>off|on|mid)-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
LABELS = {"on": "初めから入", "mid": "途中から入"}


def worlds(four, two):
    """full と同じ形の 16 組。plan と small は種 four、ほかの場面は種 two。"""
    many = {(k, seed) for k in ("plan", "small") for seed in four}
    return many | {(k, seed) for k in ("open", "none", "independent", "war") for seed in two}


PAIRS, MORE = worlds(range(301, 305), (301, 302)), worlds(range(305, 309), (303, 304))
# 崩れの合計と、そのうち取引の途絶えの、切からの増えの線。（途中から入か, 組の数）ごと。32 組は揺れの幅に合わせて √2 倍
COLLAPSE = {("on", 16): (30, 15), ("on", 32): (42, 21), ("mid", 16): (15, 8), ("mid", 32): (21, 11)}
BLOCK, FIRST, GROWN, YEAR2 = 10, 120, 121, 24
FOUNDING, PLANNED, GROWTH, CPI, FAILS, WIDE = 0.99, 0.98, 0.98, (0.95, 1.05), 1.1, 0.5
STOPPED = 0.9  # 原料切れで止まった席の、切に対する倍（主な線）
MADE, IMPORT, GONE, MISSED = 0, 1, 1, 2


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def blocks(probe, end):
    """島 → 初めの end ターンの並び（途中から入の腕が、入の前は切と同じかを見る）。"""
    return {i: rows[: end // BLOCK] for i, rows in probe["lands"].items()}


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
                if p.endswith(".ia.json"):
                    got["probe"] = load(base, p)
                elif p.endswith(".json"):
                    got["gate"] = load(base, p)
            if len(got) == 2:
                runs.setdefault((m["scenario"], int(m["seed"])), {})[m["arm"]] = got
    broken = []
    for (scenario, seed), world in sorted(runs.items()):
        if "off" in world and "mid" in world:
            a, b = world["off"]["probe"], world["mid"]["probe"]
            if a["start"] != b["start"] or blocks(a, b["start"] - 1) != blocks(b, b["start"] - 1):
                broken.append(f"{scenario} 種 {seed}")
                del world["mid"]
    return runs, broken


# --- 1 本の走りから読む値 -----------------------------------------------------------------------


def total(run, name, first=1, end=None, planned=False):
    """計画経済でない島（planned なら計画経済の島）の、first〜end ターン目の合計。経済体制の替わった 10 ターンは割合で分ける。"""
    p = run["probe"]
    at, free, turns = (p["columns"].index(k) for k in (name, "free", "turns"))
    out = 0.0
    for rows in p["lands"].values():
        for row in rows[(first - 1) // BLOCK : None if end is None else end // BLOCK]:
            if row[turns]:
                share = row[free] / row[turns]
                out += row[at] * (1 - share if planned else share)
    return out


def rate(name, first=1, end=None):
    """島×ターンの平均（計画経済でない島）。"""
    return lambda run: total(run, name, first, end) / max(1, total(run, "turns", first, end))


def kinds(run):
    return (run["gate"].get("collapse") or {}).get("counts") or {}


def stops(run, first, col=1):
    rows = run["probe"]["plants"][(first - 1) // BLOCK :]
    return 100 * sum(r[col] for r in rows) / max(1, sum(r[0] for r in rows))


def last_block(run, name, planned=None):
    """最後の 50 ターンの平均の、世界の合計。"""
    p = run["probe"]
    at = p["columns"].index(name)
    return sum(row[at] for rows in p["lands"].values() for row in rows[-50 // BLOCK :]) / 50


def cpi_end(run):
    p = run["probe"]
    at, turns = p["columns"].index("cpi"), p["columns"].index("turns")
    ends = [rows[-1][at] / rows[-1][turns] for rows in p["lands"].values() if rows[-1][turns]]
    return statistics.mean(ends)


# --- 比べ ---------------------------------------------------------------------------------------


def mean_err(gaps):
    """組ごとの差の (平均, その標準誤差)。"""
    return statistics.mean(gaps), statistics.stdev(gaps) / len(gaps) ** 0.5


def text(gaps, unit="%"):
    mean, err = mean_err(gaps)
    return f"{mean:+.2f} ± {err:.2f}{unit}" + (f"（{mean / err:+.1f} 倍）" if err else "")


class Compare:
    """切と 1 つの腕を、両方そろった組で比べる。初めの 16 組（足した 16 組が全部そろった腕は、合わせた 32 組）。only があれば、その組だけ。"""

    def __init__(self, runs, arm, only=None):
        self.arm = arm
        both = {p for p, r in runs.items() if "off" in r and arm in r}
        want = only or (PAIRS | MORE if both >= MORE else PAIRS)
        self.pairs = sorted(both & want)
        self.full = both >= want
        self.off = [runs[p]["off"] for p in self.pairs]
        self.on = [runs[p][arm] for p in self.pairs]

    def start(self, run):
        """育った世界として読み始めるターン（初めから入は 121 ターン目、途中から入は入にするターン）。"""
        return run["probe"]["start"] if self.arm == "mid" else GROWN

    def logs(self, value, some=None):
        """組ごとの 入 ÷ 切 の対数の 100 倍（ほぼ %）。some があれば、その番号の組だけ。どちらかの値が 0 の組は抜く。"""
        pairs = enumerate(zip(self.off, self.on, strict=True))
        got = [(value(a), value(b)) for k, (a, b) in pairs if some is None or k in some]
        return [100 * math.log(b / a) for a, b in got if a > 0 and b > 0]

    def gaps(self, value):
        return [value(b) - value(a) for a, b in zip(self.off, self.on, strict=True)]

    def sums(self, value):
        return sum(map(value, self.off)), sum(map(value, self.on))

    def line(self, name, ok, note, hold=False):
        if not self.full:
            note += f"（{len(self.pairs)} 組しかそろっていない）"
        verdict = "hold" if hold or not self.full else "pass" if ok else "fail"
        return {"id": f"{self.arm}_{name}", "verdict": verdict, "note": note}

    def lives(self):
        """暮らしの 3 つの数の、組ごとの差（良い向きを + にそろえる）。"""
        return {
            "付加価値の量": self.logs(lambda r: total(r, "made", self.start(r))),
            "家計の買った量": self.logs(lambda r: total(r, "bought", self.start(r))),
            "失業率": [-g for g in self.gaps(lambda r: rate("jobless", self.start(r))(r))],
        }

    def stopped(self):
        """主な線（直したい物そのもの）: 原料切れで止まった席が、標準誤差の 2 倍を超えて減り、組の平均で STOPPED 倍以下。"""
        gaps = self.gaps(lambda r: stops(r, self.start(r)))
        mean, err = mean_err(gaps)
        a, b = (statistics.mean(stops(r, self.start(r)) for r in some) for some in (self.off, self.on))
        note = f"{a:.2f}% → {b:.2f}%（{b / max(a, 1e-9):.3f} 倍。線 {STOPPED} 倍）、差 {text(gaps, ' ポイント')}"
        return self.line("stopped", mean < -2 * err and b <= STOPPED * a, note)

    def better(self):
        """暮らし: 3 つのうち 2 つ以上が良い向きで、悪い向きに標準誤差の 2 倍を超えた物が無い。"""
        got = {k: mean_err(v) for k, v in self.lives().items()}
        good = sum(m > 0 for m, _ in got.values())
        bad = [k for k, (m, e) in got.items() if m < -2 * e]
        note = "、".join(f"{k} {m:+.2f} ± {e:.2f}" for k, (m, e) in got.items()) + "（失業率は下がった分。ポイント）"
        return self.line("better", good >= 2 and not bad, note)

    def least(self, name, values, line):
        """どの数も、組ごとの比の（対数の）平均が line 倍以上。"""
        got = {k: math.exp(statistics.mean(self.logs(v)) / 100) for k, v in values.items()}
        note = "・".join(f"{k} {x:.4f} 倍" for k, x in got.items()) + f"（線 {line} 倍）"
        return self.line(name, all(x >= line for x in got.values()), note)

    def collapse(self):
        more, cut = COLLAPSE[self.arm, 32 if len(self.pairs) == 32 else 16]
        a, b = self.sums(lambda r: sum(kinds(r).values()))
        c, d = self.sums(lambda r: kinds(r).get("no_trade", 0))
        note = f"崩れ {a} → {b}（{b - a:+d}。線 +{more}）、取引の途絶え {c} → {d}（{d - c:+d}。線 +{cut}）"
        return self.line("collapse", b <= a + more and d <= c + cut, note)

    def cpi(self):
        some = [cpi_end(b) / cpi_end(a) for a, b in zip(self.off, self.on, strict=True)]
        mid = statistics.median(some) if some else float("inf")
        return self.line("cpi", CPI[0] <= mid <= CPI[1], f"中央値 {mid:.4f}")

    def no_more(self, name, gaps, base, unit, wide=None):
        """増えたと言えない: 組ごとの差の平均が標準誤差の 2 倍以下。2 倍が wide を超えたら保留（32 組でも超えたら外れ）。"""
        mean, err = mean_err(gaps)
        vague = wide is not None and 2 * err > wide
        note = f"切 {base} から {text(gaps, unit)}" + ("。揺れが広く、見分けられない" if vague else "")
        return self.line(name, mean <= 2 * err and not vague, note, hold=vague and len(gaps) < 32)

    def fails(self):
        """倒産と閉鎖の合計。"""

        def count(r):
            first = self.start(r) if self.arm == "mid" else 1
            return total(r, "bankrupt", first) + total(r, "closed", first)

        a, b = self.sums(count)
        gaps = self.gaps(count)
        mean, err = mean_err(gaps)
        note = f"{a:,.0f} → {b:,.0f}（{b / max(1, a):.3f} 倍。線 {FAILS} 倍か、1 組あたり {text(gaps, ' 件')} の 2 倍の内）"
        return self.line("fails", b <= FAILS * a or mean <= 2 * err, note)

    def short_rates(self, side, what):
        """組ごとの（切, 腕）の率（%）。作ったことのある財は、両方の腕で作った財だけ（ネオンの #10202）。純輸入の財は、両方の
        腕で一度も作られなかった 島×財 だけ。"""
        at, out = 3 * (self.arm == "mid"), []
        for pair in zip(self.off, self.on, strict=True):
            cells = []
            for run in pair:
                got = {}
                for iid, some in run["probe"]["short"].items():
                    for good, sides in some.items():
                        key = good if side == MADE else (iid, good)
                        if side == IMPORT and any(sides[MADE][:1]):
                            continue
                        if sides[side][at]:
                            row = got.setdefault(key, [0, 0.0])
                            row[0] += sides[side][at]
                            row[1] += sides[side][at + what]
                cells.append(got)
            same = set(cells[0]) & set(cells[1])
            rates = []
            for got in cells:
                want = sum(got[k][0] for k in same)
                rates.append(100 * sum(got[k][1] for k in same) / want if want else 0.0)
            out.append(rates)
        return out


def judge(runs, arms=tuple(LABELS), only=None):
    out = []
    for arm in arms:
        cmp = Compare(runs, arm, only)
        if len(cmp.pairs) < 2:
            out += [{"id": f"{arm}_{n}", "verdict": "hold", "note": "組が足りない"} for n in names(arm)]
            continue
        first = cmp.start(cmp.off[0]) if arm == "mid" else 1
        out += [cmp.stopped(), cmp.better()]
        if arm == "on":
            early = {
                "付加価値の量": lambda r: total(r, "made", 1, FIRST),
                "家計の買った量": lambda r: total(r, "bought", 1, FIRST),
            }
            out.append(cmp.least("founding", early, FOUNDING))
        else:
            soon = {"家計の買った量": lambda r: total(r, "bought", cmp.start(r), cmp.start(r) - 1 + 20)}
            out.append(cmp.least("soon", soon, FOUNDING))
        whole = {
            "付加価値の量": lambda r: last_block(r, "made"),
            "人口": lambda r: last_block(r, "population"),
        }
        plan = {
            "計画経済の島の付加価値の量": lambda r: total(r, "made", cmp.start(r) if arm == "mid" else 1, None, True),
            "計画経済の島の家計の買った量": lambda r: total(r, "bought", cmp.start(r) if arm == "mid" else 1, None, True),
        }
        out += [cmp.least("growth", whole, GROWTH), cmp.least("planned", plan, PLANNED), cmp.collapse(), cmp.cpi()]
        made, bought = cmp.short_rates(MADE, GONE), cmp.short_rates(IMPORT, MISSED)
        for name, got, wide in (("short", made, WIDE), ("import", bought, None)):
            base = f"{statistics.mean(a for a, _ in got):.3f}%"
            out.append(cmp.no_more(name, [b - a for a, b in got], base, " ポイント", wide))
        for name, col, scale in (("high", "high", 100), ("dark", "dark", 1), ("underfed", "underfed", 100)):
            value = lambda r, c=col, s=scale: s * rate(c, cmp.start(r) if arm == "mid" else 1)(r)  # noqa: E731
            base = f"{statistics.mean(map(value, cmp.off)):.3f}%"
            out.append(cmp.no_more(name, cmp.gaps(value), base, " ポイント"))
        out.append(cmp.fails())
        assert first
    return out


def names(arm):
    third = "founding" if arm == "on" else "soon"
    return (
        *("stopped", "better", third, "growth", "planned", "collapse", "cpi"),
        *("short", "import", "high", "dark", "underfed", "fails"),
    )


# --- 参考の表 -----------------------------------------------------------------------------------


def table(head, body):
    cells = [f"| {' | '.join(head)} |", "|" + "---|" * len(head)]
    return [*cells, *(f"| {' | '.join(str(c) for c in row)} |" for row in body)]


def period_table(runs):
    """期間ごとの、計画経済でない島の産出・消費・失業率・倒産の、組ごとの差。"""
    body = []
    for arm in LABELS:
        cmp = Compare(runs, arm)
        if len(cmp.pairs) < 2:
            continue
        spans = ((1, 60), (61, 120), (121, 240), (241, 300), (301, 400), (401, 500))
        for first, end in spans:
            some = [k for k, r in enumerate(cmp.off) if r["probe"]["turns"] >= end]
            if arm == "mid":
                some = [k for k in some if cmp.off[k]["probe"]["start"] <= first]
            if len(some) < 2:
                continue
            row = [LABELS[arm], f"{first}〜{end}", len(some)]
            for col in ("made", "bought", "gdp", "consumption", "population"):
                gaps = cmp.logs(lambda r, c=col: total(r, c, first, end), some)
                row.append(text(gaps) if len(gaps) > 1 else "—")
            for col in ("jobless", "high", "dark", "underfed"):
                scale = 100 if col in ("high", "underfed") else 1
                row.append(text([scale * cmp.gaps(rate(col, first, end))[k] for k in some], ""))
            fails = [cmp.gaps(lambda r: total(r, "bankrupt", first, end) + total(r, "closed", first, end))[k] for k in some]
            row.append(text(fails, " 件"))
            body.append(row)
    head = ("腕", "ターン", "組", "付加価値の量", "家計の買った量", "実質 GDP（÷ 物価）", "消費（÷ 物価）", "人口")
    head += ("失業率", "失業 20% 超え", "停電", "食べ物の不足", "倒産と閉鎖")
    return table(head, body)


def scene_table(runs):
    """場面ごとの、育った後の差（同じ場面の組の平均）。"""
    body = []
    for arm in LABELS:
        cmp = Compare(runs, arm)
        for scene in sorted({p[0] for p in cmp.pairs}):
            some = [k for k, p in enumerate(cmp.pairs) if p[0] == scene]
            row = [LABELS[arm], scene, len(some)]
            for gaps in cmp.lives().values():
                row.append(f"{statistics.mean(gaps[k] for k in some):+.2f}")
            stop = cmp.gaps(lambda r: stops(r, cmp.start(r)))
            row.append(f"{statistics.mean(stop[k] for k in some):+.2f}")
            body.append(row)
    return table(("腕", "場面", "組", "付加価値の量 %", "家計の買った量 %", "失業率（下がった分）", "原料の止まり"), body)


def side_table(runs):
    """原料を作る施設（川上）と、原料を使う施設の、倒産と閉鎖・稼働率・稼働率の振れ（計画経済でない島。初めから入は全部の
    ターン、途中から入は入にするターンから後）。島の合計では、使い手の良くなった分に作り手の悪化が隠れるので、別に見る
    （ネオンの見直し #10446）。"""

    def read(run, cmp, side, cols, over=None):
        first = cmp.start(run) if cmp.arm == "mid" else 1
        rows = run["probe"]["sides"][side][(first - 1) // BLOCK :]
        got = sum(r[c] for r in rows for c in cols)
        return got if over is None else 100 * got / max(1, sum(r[over] for r in rows))

    body = []
    for arm in LABELS:
        cmp = Compare(runs, arm)
        if len(cmp.pairs) < 2:
            continue
        for side, label in (("makers", "原料を作る施設"), ("users", "原料を使う施設")):
            a, b = cmp.sums(lambda r, s=side: read(r, cmp, s, (3, 4)))
            fails = cmp.gaps(lambda r, s=side: read(r, cmp, s, (3, 4)))
            row = [LABELS[arm], label, f"{a:,.0f} → {b:,.0f}（{b / max(1, a):.3f} 倍）", text(fails, " 件")]
            for col in (1, 2):
                off = statistics.mean(read(r, cmp, side, (col,), 0) for r in cmp.off)
                gap = text(cmp.gaps(lambda r, s=side, c=col: read(r, cmp, s, (c,), 0)), " ポイント")
                row.append(f"{off:.2f}% から {gap}")
            body.append(row)
    return table(("腕", "施設", "倒産と閉鎖（全部の組の合計）", "1 組あたり", "稼働率", "1 か月の稼働率の動き"), body)


def soon_table(runs):
    """途中から入の、入にした後の 20 ターン。計画経済の島は、足りない分が値段でなく割り当てに出るので、別に見る（合格線の
    mid_soon は計画経済でない島だけ。ネオンの見直し #10446）。"""
    cmp, body = Compare(runs, "mid"), []
    if len(cmp.pairs) < 2:
        return []
    for planned, label in ((False, "計画経済でない島"), (True, "計画経済の島")):
        row = [label]
        for col in ("bought", "made"):
            for first, end in ((0, 10), (10, 20), (0, 20)):
                gaps = cmp.logs(
                    lambda r, c=col, a=first, b=end, p=planned: total(r, c, cmp.start(r) + a, cmp.start(r) - 1 + b, p)
                )
                row.append(text(gaps) if len(gaps) > 1 else "—")
        body.append(row)
    spans = ("1〜10 ターン後", "11〜20", "1〜20")
    return table(("島", *(f"家計の買った量 {x}" for x in spans), *(f"付加価値の量 {x}" for x in spans)), body)


def new_table(runs):
    """足した 16 組だけで、同じ線に当てた数（参考。README の読み方 2）。"""
    arms = [arm for arm in LABELS if MORE <= {p for p, r in runs.items() if "off" in r and arm in r}]
    return table(("線", "足した 16 組だけなら", "中身"), [(x["id"], x["verdict"], x["note"]) for x in judge(runs, arms, MORE)])


HOME, PLANT, USE, READY = range(4)  # needs の列


def imports(cmp, k, good=None):
    """k 番目の組の、両方の腕で一度も作られなかった 島×財 の needs の合計（切, 腕）。good があればその財だけ。"""
    pair = (cmp.off[k]["probe"], cmp.on[k]["probe"])
    if any("needs" not in p for p in pair):
        return None
    sums = ([0.0] * 4, [0.0] * 4)
    for iid, some in pair[0]["short"].items():
        for g, sides in some.items():
            other = pair[1]["short"].get(iid, {}).get(g)
            if other is None or sides[MADE][0] or other[MADE][0] or good not in (None, g):
                continue
            for out, p in zip(sums, pair, strict=True):
                for col, x in enumerate(p["needs"].get(iid, {}).get(g, ())):
                    out[col] += x
    return sums


def import_table(runs):
    """mid_import のわけ（参考）: 純輸入の財を、実際に買えた量（家計・施設）と、工場の来月使う分のうち手元にある割合。注文が増えれば、
    同じ量が届いても「買いたい量のうち買えなかった割合」は上がるので、届いた物が減ったのかを別に見る。"""
    body = []
    for arm in LABELS:
        cmp = Compare(runs, arm)
        some = [(k, imports(cmp, k)) for k in range(len(cmp.pairs))]
        some = [(k, got) for k, got in some if got]
        if len(some) < 2:
            continue

        def ratio(col, some=some):
            gaps = [100 * math.log(b[col] / a[col]) for _, (a, b) in some if a[col] > 0 and b[col] > 0]
            return text(gaps) if len(gaps) > 1 else "—"

        def ready(got):
            both = [100 * x[READY] / x[USE] for x in got if x[USE] > 0]
            return both if len(both) == 2 else None

        rates = [r for r in (ready(got) for _, got in some) if r]
        gap = text([b - a for a, b in rates], " ポイント") if len(rates) > 1 else "—"
        off = f"{statistics.mean(a for a, _ in rates):.2f}% から " if rates else ""
        body.append([LABELS[arm], "全部", len(some), ratio(HOME), ratio(PLANT), ratio(USE), off + gap])
        for good in ("crude_oil", "iron_ore", "coal", "cotton", "luxury_crop", "machinery"):
            each = [(k, imports(cmp, k, good)) for k, _ in some]
            rates = [r for r in (ready(got) for _, got in each) if r]
            gap = text([b - a for a, b in rates], " ポイント") if len(rates) > 1 else "—"
            off = f"{statistics.mean(a for a, _ in rates):.2f}% から " if rates else ""
            row = [LABELS[arm], good, len(rates), ratio(HOME, each), ratio(PLANT, each), ratio(USE, each), off + gap]
            body.append(row)
    return table(
        ("腕", "財", "組", "家計の買えた量", "施設の買えた量", "工場が来月使う分", "来月使う分のうち手元にある割合"), body
    )


def hold_table(runs):
    """工場の手元の原料（買った後）が、次のターンに使う分の何か月分か。どの組も合わせた、育った後の数。"""

    def months(some, cmp):
        rows = [r for run in some for r in run["probe"]["hold"][(cmp.start(run) - 1) // BLOCK :]]
        return sum(r[0] for r in rows) / max(1, sum(r[1] for r in rows))

    body = []
    for arm in LABELS:
        cmp = Compare(runs, arm)
        if cmp.pairs:
            body.append([LABELS[arm], f"{months(cmp.off, cmp):.2f}", f"{months(cmp.on, cmp):.2f}"])
    return table(("腕", "切", "入"), body)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", nargs="+", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    runs, broken = read_runs(a.manifest)
    lines = judge(runs)
    os.makedirs(a.out, exist_ok=True)
    text_ = ["# input-adjust（W-479、MK-73）の集計", ""]
    if broken:
        text_ += [f"入にする前のターンが切と違って数えない走り: {'・'.join(broken)}", ""]
    text_ += ["## 線", "", *table(("線", "判定", "中身"), [(x["id"], x["verdict"], x["note"]) for x in lines]), ""]
    for title, some in (
        ("足した 16 組だけの数（参考。線の判定は上の表。README の読み方 2）", new_table(runs)),
        ("純輸入の財: 買えた量と、来月の分がそろっている割合（足した組だけ。参考。入にするターンから後）", import_table(runs)),
        ("期間ごとの差（組ごとの差の平均 ± 標準誤差。量・GDP・消費・人口は %、率はポイント）", period_table(runs)),
        ("場面ごとの差（育った後）", scene_table(runs)),
        ("工場の手元の原料（買った後。使う分の何か月分か）", hold_table(runs)),
        ("原料を作る施設と使う施設（参考）", side_table(runs)),
        ("途中から入: 入にした後の 20 ターン（参考。組ごとの差の平均 ± 標準誤差、%）", soon_table(runs)),
    ):
        text_ += [f"## {title}", "", *some, ""]
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(text_))
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump({"version": 1, "lines": lines, "broken": broken}, fh, ensure_ascii=False, indent=1)
    print("\n".join(text_))


if __name__ == "__main__":
    main()
