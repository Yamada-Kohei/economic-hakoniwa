"""cargo-hand の集計: オフのままの切り替え 2 つを、切（off）と並べて、合格線（tally.json。回す前に決めた物）を判定する。

- 荷（MK-53 trade.min_shipment、台帳 W-337）: 初めから入（on）と途中から入（mid）。full 16 組
- 畑（FM-95 firms.idle_by_hand、台帳 W-423）: 初めから入（hand）。full 16 組と、1 島の世界の 16 組（主な線の数だけに使う）

途中から入の腕は、入にする前のターンが切と 1 つでも違えば比べられないので、数えない（線は hold になる）。
足した 16 組（MORE。README の読み方 2）が全部そろった腕は、その腕の線を全部、合わせた 32 組で読む。足した回しの manifest.json も
一緒に渡す。

    python3 tally.py --manifest <作業フォルダ>/manifest.json [足した回しの manifest.json] --out <作業フォルダ>/script-out
"""

import argparse
import json
import os
import re
import statistics

RUN = re.compile(r"^ch-(?P<arm>off|on|mid|hand)-(?P<size>full|one)-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
LABELS = {"on": "荷を初めから入", "mid": "荷を途中から入", "hand": "畑を入"}
CARGO = ("on", "mid")


def worlds(four, two):
    """full と同じ形の 16 組。plan と small は種 four、ほかの場面は種 two。"""
    many = {("full", k, seed) for k in ("plan", "small") for seed in four}
    return many | {("full", k, seed) for k in ("open", "none", "independent", "war") for seed in two}


PAIRS, MORE = worlds(range(201, 205), (201, 202)), worlds(range(205, 209), (203, 204))
ONES = {("one", "plan", seed) for seed in range(201, 217)}  # 1 島の世界（畑の主な線だけ）
# 崩れの合計と、そのうち取引の途絶えの、切からの増えの線。（途中から入か, 組の数）ごと。32 組は揺れの幅に合わせて √2 倍
COLLAPSE = {(False, 16): (30, 15), (False, 32): (42, 21), (True, 16): (15, 8), (True, 32): (21, 11)}
QUANTITY, IMPORTS, GROWTH, GOODS, SHIPS, CPI = 0.97, 0.98, 0.98, 0.98, 0.9, (0.95, 1.05)
FIRST, FEW_TINY, FEW_STUCK, STUCK, JOBLESS, WIDE = 120, 1000, 100, 0.2, 0.3, 0.5
LOOK_GOOD = 0.9  # 財ごとの荷の比が、この値以下で、誤差の 2 倍を超えて減っていたら【見る】（線ではない）
FARMS = {"farm": "農場", "ranch": "牧場", "fishing_port": "漁港", "lumber_camp": "林業場"}
MADE, IMPORT, GONE, MISSED = 0, 1, 1, 2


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
                if p.endswith(".ch.json"):
                    got["probe"] = load(base, p)
                elif p.endswith(".json"):
                    got["gate"] = load(base, p)
            if len(got) == 2:
                runs.setdefault((m["size"], m["scenario"], int(m["seed"])), {})[m["arm"]] = got
    broken = []
    for (_, scenario, seed), world in sorted(runs.items()):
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


def falls(run):
    return sum(kinds(run).values())


def no_trade(run):
    return kinds(run).get("no_trade", 0)


def probe(key):
    return lambda run: run["probe"][key]


def rows(run, name, first=1, end=None):
    k = run["probe"]["columns"].index(name)
    return [row[k] for row in run["probe"]["track"][first - 1 : end]]


def sum_of(name, late=False, end=None):
    return lambda run: sum(rows(run, name, run["probe"]["start"] if late else 1, end))


def last(name):
    return lambda run: rows(run, name)[-1]


def jobless(run):
    """計画経済でない島の失業率（%）の、島×ターンの平均。"""
    lands, rates = rows(run, "islands_free"), rows(run, "jobless_free")
    return sum(a * b for a, b in zip(lands, rates, strict=True)) / max(1, sum(lands))


def goods(run):
    """1 人あたりの物の消費（最後の窓）。"""
    windows = run["gate"]["windows"]
    return windows[max(windows, key=int)]["measure"]["households.real_goods_per_person"] if windows else 0.0


def arrive(what, late):
    """圏の市場で買った荷の、量・口の数・1 単位に満たない口の数。late なら入にするターンから後だけ。"""

    def value(run):
        parts = run["probe"]["arrive"]
        some = [v for k, v in parts.items() if k == "late" or not late]
        return sum(sum(v["qty"].values()) if what == "qty" else v[what] for v in some)

    return value


def farms(name, kind=None):
    return lambda run: sum(n for k, n in run["probe"]["farms"][name].items() if kind in (None, k.split("|")[0]))


def broken_farms(run):
    return sum(n for k, n in run["probe"]["broken"].items() if k.split("|")[0] in FARMS)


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
    """切と 1 つの腕を、両方そろった full の組で比べる。初めの 16 組（足した 16 組が全部そろった腕は、合わせた 32 組）。"""

    def __init__(self, runs, arm, only=None):
        self.arm, self.late = arm, arm == "mid"
        both = {p for p, r in runs.items() if "off" in r and arm in r}
        want = PAIRS | MORE if both >= MORE else PAIRS
        self.pairs = sorted(p for p in both & want if not only or only(p))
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

    def ratios(self, value):
        return [value(b) / value(a) for a, b in self.both() if value(a)]

    def gaps(self, value):
        return [value(b) - value(a) for a, b in self.both()]

    def line(self, name, ok, note, hold=False):
        if not self.full:
            note += f"（{len(self.pairs)} 組しかそろっていない）"
        verdict = "hold" if hold or not self.full else "pass" if ok else "fail"
        return {"id": f"{self.arm}_{name}", "verdict": verdict, "note": note}

    def at_least(self, name, value, line):
        r = self.ratio(value)
        return self.line(name, r >= line, f"{r:.4f} 倍（線 {line} 倍）")

    def tiny(self):
        a, b = self.sums(arrive("tiny", self.late))
        few = a < FEW_TINY
        return self.line("tiny", b == 0, f"{a:,} → {b:,} 口" + ("。切で少なく、確かめられない" if few else ""), few)

    def collapse(self):
        more, stops = COLLAPSE[self.late, len(self.pairs) if len(self.pairs) == 32 else 16]
        (a, b), (c, d) = self.sums(falls), self.sums(no_trade)
        note = f"崩れ {a} → {b}（{b - a:+d}。線 +{more}）、取引の途絶え {c} → {d}（{d - c:+d}。線 +{stops}）"
        return self.line("collapse", b <= a + more and d <= c + stops, note)

    def growth(self):
        r, q = self.ratio(probe("real_gdp")), self.ratio(probe("population"))
        return self.line("growth", r >= GROWTH and q >= GROWTH, f"実質 GDP {r:.4f} 倍・人口 {q:.4f} 倍")

    def cpi(self):
        got = self.ratios(probe("cpi_mean"))
        mid = statistics.median(got) if got else float("inf")
        return self.line("cpi", CPI[0] <= mid <= CPI[1], f"中央値 {mid:.4f}")

    def jump(self):
        """圏の値段の跳ね上がり: 1 度跳ねると、つながった財が一緒に跳ねるので、財でなく組で数える。"""
        a, b = self.sums(lambda run: int(bool(run["probe"]["price_jump"])))
        c = self.sums(lambda run: len({(r[1], r[2]) for r in run["probe"]["waiting"]["climbed"]}))[1]
        note = f"13 ターン目の 100 倍を超えた組 {a} → {b}、待つ売り手だけの間に 10 倍を超えた 圏×財 {c}"
        return self.line("jump", b <= a + 1 and c == 0, note)

    def short_rates(self, side, what, matched=True):
        """組ごとの（切, 腕）の品切れの率（%）。島で作ったことのある財は、両方の腕で作った財だけ（ネオンの #10202）。純輸入の
        財は、両方の腕で一度も作られなかった 島×財 だけ。matched が偽なら全部。"""
        at, out = 3 * self.late, []
        for a, b in self.both():
            cells = []
            for run in (a, b):
                rows_of = {}
                for iid, some in run["probe"]["short"].items():
                    for good, sides in some.items():
                        key = good if side == MADE else (iid, good)
                        if side == IMPORT and matched and any(sides[MADE][:1]):
                            continue
                        n, bad = sides[side][at], sides[side][at + what]
                        if n:
                            row = rows_of.setdefault(key, [0, 0.0])
                            row[0] += n
                            row[1] += bad
                cells.append(rows_of)
            same = set(cells[0]) & set(cells[1])
            pair = []
            for rows_of in cells:
                some = [v for k, v in rows_of.items() if not matched or k in same]
                want = sum(v[0] for v in some)
                pair.append(100 * sum(v[1] for v in some) / want if want else 0.0)
            out.append(pair)
        return out

    def rate(self, name, got, wide_line=None):
        """増えたと言えない: 差の平均が標準誤差の 2 倍以下。wide_line があれば、2 倍がそれを超えたら保留（32 組でも超えたら外れ）。"""
        if len(got) < 2:
            return self.line(name, False, "組が足りない")
        gaps = [b - a for a, b in got]
        mean, err = mean_err(gaps)
        note = f"{len(gaps)} 組、切 {statistics.mean(a for a, _ in got):.3f}% から {gap_text(gaps)}"
        wide = wide_line is not None and 2 * err > wide_line
        if wide:
            note += "。揺れが広く、見分けられない"
        return self.line(name, mean <= 2 * err and not wide, note, hold=wide and len(gaps) < 32)

    def shorts(self):
        return [
            self.rate("short", self.short_rates(MADE, GONE), WIDE),
            *([self.rate("import", self.short_rates(IMPORT, MISSED))] if self.arm in CARGO else []),
        ]


def judge(runs):
    out = []
    for arm in CARGO:
        cmp = Compare(runs, arm)
        out += [cmp.tiny(), cmp.at_least("quantity", arrive("qty", cmp.late), QUANTITY)]
        out += [cmp.at_least("imports", sum_of("imports", cmp.late), IMPORTS), cmp.collapse(), cmp.growth()]
        if arm == "on":
            plans = Compare(runs, arm, lambda p: p[1] == "plan")
            out.append(plans.at_least("founding", sum_of("gdp", end=FIRST), GROWTH))
            mean = statistics.mean(cmp.ratios(goods) or [0.0])
            out.append(cmp.line("goods", mean >= GOODS, f"組ごとの比の平均 {mean:.4f}"))
            r, q = (Compare(runs, arm, f).ratio(last("ships")) for f in (None, lambda p: p[1] != "plan"))
            note = f"全部 {r:.3f} 倍・計画の外の組 {q:.3f} 倍（線 {SHIPS} 倍）"
            out.append(cmp.line("ships", r >= SHIPS and q >= SHIPS, note))
        out += [cmp.cpi(), cmp.jump(), *cmp.shorts()]
    cmp = Compare(runs, "hand")
    out += [stuck_line(runs, cmp), cmp.collapse(), cmp.growth()]
    base, gaps = statistics.mean(map(jobless, cmp.off)) if cmp.off else 0.0, cmp.gaps(jobless)
    mean = statistics.mean(gaps) if gaps else 0.0
    out.append(cmp.line("jobless", mean <= JOBLESS, f"切 {base:.3f}% から {gap_text(gaps)}"))
    out += [cmp.cpi(), *cmp.shorts()]
    gaps = cmp.gaps(broken_farms)
    a, b = cmp.sums(broken_farms)
    ok = len(gaps) > 1 and mean_err(gaps)[0] <= 2 * mean_err(gaps)[1]
    out.append(cmp.line("broken", ok, f"{a:,} → {b:,}、1 組あたり {gap_text(gaps, '{:+.2f} ± {:.2f}', ' 件')}"))
    return out


def stuck_line(runs, cmp):
    """畑の主な線: 手作業なら費用が出るのに、買えない燃料や肥料の費用で値札が高いまま、1 つも売れない畑×ターン。1 島の世界も足す。"""
    some = [r for p, r in runs.items() if p in ONES and "off" in r and "hand" in r]
    a, b = (sum(farms("stuck")(r[arm]) for r in some) for arm in ("off", "hand"))
    c, d = cmp.sums(farms("stuck"))
    note = f"1 島の {len(some)} 組 {a:,} → {b:,}、full の {len(cmp.pairs)} 組 {c:,} → {d:,}（合わせて {(b + d) / max(1, a + c):.3f} 倍）"
    few = a + c < FEW_STUCK
    if few:
        note += f"。切が {FEW_STUCK} に満たず、確かめられない"
    return cmp.line("stuck", b + d <= STUCK * (a + c), note, few or len(some) < len(ONES))


# --- 参考の表 -----------------------------------------------------------------------------------


def table(head, body):
    cells = [f"| {' | '.join(head)} |", "|" + "---|" * len(head)]
    return [*cells, *(f"| {' | '.join(str(c) for c in row)} |" for row in body)]


def world_table(runs, arms):
    whole = [r for p, r in sorted(runs.items()) if p[0] == "full" and all(a in r for a in ("off", *arms))]
    names = sorted({k for r in whole for run in r.values() for k in kinds(run)})
    items = [
        ("実質 GDP（最後の 50 ターンの平均）", probe("real_gdp"), "{:.4g}"),
        ("人口（最後）", probe("population"), "{:,.0f}"),
        ("飢えで亡くなった人", probe("starved"), "{:,.0f}"),
        ("食べられた割合が 0.95 未満の 島×ターン", sum_of("underfed"), "{:,.0f}"),
        *((f"崩れ: {k}", lambda r, k=k: kinds(r).get(k, 0), "{:,.0f}") for k in names),
        ("倒産（全部の施設）", lambda r: sum(r["probe"]["broken"].values()), "{:,.0f}"),
        ("倒産（農場・牧場・漁港・林業場）", broken_farms, "{:,.0f}"),
        ("輸入の実質の額", sum_of("imports"), "{:.4g}"),
        ("圏の荷の量（財を足した参考）", arrive("qty", False), "{:,.0f}"),
        ("圏の荷の口の数", arrive("n", False), "{:,.0f}"),
        ("　うち 1 単位に満たない口", arrive("tiny", False), "{:,.0f}"),
        ("商社の数（最後）", last("traders"), "{:,.0f}"),
        ("海運業の数（最後）", last("lines"), "{:,.0f}"),
        ("船の数（最後）", last("ships"), "{:,.1f}"),
        ("船の数（最後の 100 ターンの平均）", lambda r: statistics.mean(rows(r, "ships")[-100:]), "{:,.1f}"),
        ("待つ売り手だけがいた 圏×財×ターン", lambda r: r["probe"]["waiting"]["n"], "{:,.0f}"),
        ("　うち値段が上がった", lambda r: r["probe"]["waiting"]["raised"], "{:,.0f}"),
        ("値段が 13 ターン目の 100 倍を超えた 圏×財", lambda r: len(r["probe"]["price_jump"]), "{:,.0f}"),
        ("ためている輸入の注文（商社×財×ターン）", lambda r: r["probe"]["carry"]["n"], "{:,.0f}"),
        ("　うち 1 単位たまったのに買えていない", lambda r: r["probe"]["carry"]["full"], "{:,.0f}"),
    ]
    body = []
    for label, value, form in items:
        a, *rest = [sum(value(r[x]) for r in whole) for x in ("off", *arms)]
        body.append([label, *(form.format(x) for x in (a, *rest)), *(f"{b / a:.4f}" if a else "-" for b in rest)])
    head = [f"（{len(whole)} 組の合計）", "切", *(LABELS[a] for a in arms)]
    return table([*head, *(f"{LABELS[a]} ÷ 切" for a in arms)], body)


def gap_table(runs, arms):
    """組ごとの差と標準誤差。悪い側へ標準誤差の 2 倍を超えて動いた物に【見る】を付ける。"""
    items = [
        ("実質 GDP（切との比 − 1、%）", probe("real_gdp"), True, -1),
        ("人口（同）", probe("population"), True, -1),
        ("輸入の実質の額（同）", sum_of("imports"), True, -1),
        ("船の数（最後。同）", last("ships"), True, -1),
        ("失業率（計画経済でない島、ポイント）", jobless, False, 1),
        ("食べられた割合が 0.95 未満の 島×ターン", sum_of("underfed"), False, 1),
        ("倒産（全部の施設）", lambda r: sum(r["probe"]["broken"].values()), False, 1),
        ("倒産（農場・牧場・漁港・林業場）", broken_farms, False, 1),
        ("崩れ", falls, False, 1),
    ]
    body = []
    for label, value, share, bad in items:
        row = [label]
        for arm in arms:
            cmp = Compare(runs, arm)
            gaps = [100 * (x - 1) for x in cmp.ratios(value)] if share else cmp.gaps(value)
            far = len(gaps) > 1 and bad * mean_err(gaps)[0] > 2 * mean_err(gaps)[1]
            row.append(gap_text(gaps, unit="") + ("【見る】" if far else ""))
        body.append(row)
    return table(["数", *(LABELS[a] for a in arms)], body)


def short_table(runs, arms):
    body = []
    for arm in arms:
        cmp = Compare(runs, arm)
        if len(cmp.pairs) < 2:
            continue
        for side, whats in (
            (MADE, ("両方の腕で作った財", "作ったことのある財の全部")),
            (IMPORT, ("両方の腕で一度も作らなかった 島×財", "純輸入の 島×財×ターン の全部")),
        ):
            for matched, what in zip((True, False), whats, strict=True):
                for way, label in ((GONE, "売りが 0 だった割合"), (MISSED, "買えなかった割合の平均")):
                    got = cmp.short_rates(side, way, matched)
                    lined = matched and way == (GONE if side == MADE else MISSED) and (side == MADE or arm in CARGO)
                    base = statistics.mean(a for a, _ in got)
                    text = gap_text([b - a for a, b in got]) + ("【線】" if lined else "")
                    body.append([LABELS[arm], what, label, f"{base:.3f}%", text])
    return table(["腕", "財の分け", "見方", "切", "差"], body)


def alone_table(runs, arms):
    """片方の腕でだけ作られた財の数と、その品切れの率（線で読まない分。作られなくなった財が無いか。ネオンの #10202）。"""
    body = []
    for arm in arms:
        cmp = Compare(runs, arm)
        at = 3 * cmp.late
        for side, name in enumerate(("切だけで作った財", f"{LABELS[arm]}だけで作った財")):
            n, want, gone, which = 0, 0, 0, {}
            for pair in cmp.both():
                cells = []
                for run in pair:
                    made = {}
                    for some in run["probe"]["short"].values():
                        for good, sides in some.items():
                            if sides[MADE][at]:
                                row = made.setdefault(good, [0, 0])
                                row[0] += sides[MADE][at]
                                row[1] += sides[MADE][at + GONE]
                    cells.append(made)
                for good in set(cells[side]) - set(cells[1 - side]):
                    n += 1
                    which[good] = which.get(good, 0) + 1
                    want += cells[side][good][0]
                    gone += cells[side][good][1]
            top = "・".join(f"{g} {k}" for g, k in sorted(which.items(), key=lambda x: -x[1])[:5])
            body.append([LABELS[arm], name, n, f"{100 * gone / want:.1f}%" if want else "-", top or "-"])
    return table(["腕", "分け", "組×財", "その品切れの率", "多い財"], body)


def import_goods_table(runs, arms, top=10):
    """純輸入の財ごとの、買えなかった割合（両方の腕で一度も作らなかった 島×財 だけ）。その組の率への寄与の大きい順。"""
    body = []
    for arm in arms:
        cmp, by = Compare(runs, arm), {}
        at = 3 * cmp.late
        for a, b in cmp.both():
            x, y = (run["probe"]["short"] for run in (a, b))
            pairs = [
                (good, x[i][good], y[i][good])
                for i in set(x) & set(y)
                for good in set(x[i]) & set(y[i])
                if not x[i][good][MADE][0] and not y[i][good][MADE][0]
            ]
            total = sum(p[IMPORT][at] for _, p, _ in pairs) or 1
            sums = {}
            for good, p, q in pairs:
                row = sums.setdefault(good, [0, 0.0, 0, 0.0])
                for k, v in enumerate((p[IMPORT][at], p[IMPORT][at + 2], q[IMPORT][at], q[IMPORT][at + 2])):
                    row[k] += v
            for good, (n, m, u, v) in sums.items():
                if n and u:
                    by.setdefault(good, []).append((100 * (n + u) / 2 / total * (v / u - m / n), n, m, u, v))
        size = max(1, len(cmp.pairs))
        for good, some in sorted(by.items(), key=lambda kv: -sum(r[0] for r in kv[1]))[:top]:
            gaps = [r[0] for r in some] + [0.0] * (size - len(some))
            n, m, u, v = (sum(r[k] for r in some) for k in range(1, 5))
            body.append([LABELS[arm], good, len(some), f"{100 * m / n:.1f}% → {100 * v / u:.1f}%", gap_text(gaps)])
    return table(["腕", "財", "組", "買えなかった割合", "組の率への寄与"], body)


def farm_table(runs):
    names = {
        "idle": "操業目標が 0 で止まっている、機械か肥料ありの畑×ターン",
        "hand": "そのうち、手作業（肥料なし）のほうが安く作れる物",
        "ready": "そのうち、手作業の費用が今の値段の内にある物",
        "tag": "そのうち、値札が値段より高くて 1 つも売れなかった物",
        "stuck": "そのうち、値札の下限が値段より高い物【線】",
        "empty": "ready のうち、在庫が無く、今の見方の費用では赤字の物",
        "glut": "ready のうち、値札は値段の内なのに 1 つも売れなかった物（ただの売れ残り）",
        "restart": "手作業のほうが安いのに止まっていた畑が、動き始めた数",
        "halt_bought": "動き始めて 12 ターンの内にまた止まった数（間に燃料か肥料を使った）",
        "halt_price": "同（値段が手作業の費用を下回った）",
        "halt_other": "同（ほか）",
    }
    body = []
    groups = {
        "1 島": [r for p, r in runs.items() if p in ONES],
        "full": [r for p, r in runs.items() if p in PAIRS | MORE],
    }
    for where, some in groups.items():
        some = [r for r in some if "off" in r and "hand" in r]
        for name, label in names.items():
            a, b = (sum(farms(name)(r[arm]) for r in some) for arm in ("off", "hand"))
            gaps = [farms(name)(r["hand"]) - farms(name)(r["off"]) for r in some]
            body.append(
                [
                    f"{where}（{len(some)} 組）",
                    label,
                    f"{a:,}",
                    f"{b:,}",
                    f"{b / a:.3f}" if a else "-",
                    gap_text(gaps, "{:+.1f} ± {:.1f}", ""),
                ]
            )
        for kind, label in FARMS.items():
            a, b = (sum(farms("stuck", kind)(r[arm]) for r in some) for arm in ("off", "hand"))
            body.append(
                [
                    f"{where}（{len(some)} 組）",
                    f"　線の数のうち、{label}",
                    f"{a:,}",
                    f"{b:,}",
                    f"{b / a:.3f}" if a else "-",
                    "",
                ]
            )
    return table(["世界", "数", "切", LABELS["hand"], "比", "1 組あたりの差"], body)


def good_table(cmp):
    """圏の荷の、財ごとの量の比（少なくなった順。誤差は組を 1 つずつ抜いた推定）と、1 単位に満たない輸入の注文をためた数。"""
    pairs = []
    for some in zip(cmp.off, cmp.on, strict=True):
        cells = []
        for run in some:
            qty = {}
            for when, part in run["probe"]["arrive"].items():
                if when == "late" or not cmp.late:
                    for good, q in part["qty"].items():
                        qty[good] = qty.get(good, 0) + q
            cells.append(qty)
        pairs.append(cells)
    carry = {}
    for run in cmp.on:
        for good, (n, full, longest) in run["probe"]["carry"]["goods"].items():
            row = carry.setdefault(good, [0, 0, 0])
            row[0], row[1], row[2] = row[0] + n, row[1] + full, max(row[2], longest)
    body = []
    for good in sorted({g for a, _ in pairs for g, q in a.items() if q}):
        a, b = (sum(cells[side].get(good, 0) for cells in pairs) for side in (0, 1))
        ratio, err = b / a, None
        left = [(a - x.get(good, 0), b - y.get(good, 0)) for x, y in pairs]
        if len(left) > 1 and all(p for p, _ in left):
            each = [q / p for p, q in left]
            mean = statistics.mean(each)
            err = ((len(each) - 1) / len(each) * sum((r - mean) ** 2 for r in each)) ** 0.5
        look = err is not None and ratio <= LOOK_GOOD and 1 - ratio > 2 * err
        text = f"{ratio:.3f}" + (f" ± {err:.3f}" if err is not None else "") + ("【見る】" if look else "")
        body.append((ratio, [good, f"{a:,}", f"{b:,}", text, *(f"{x:,}" for x in carry.get(good, [0, 0, 0]))]))
    head = ["財", "切の量", "腕の量", "比", "ためている 商社×ターン", "うち 1 単位を買えていない", "その最長（ターン）"]
    return table(head, [row for _, row in sorted(body, key=lambda r: r[0])])


def scene_table(runs, arms):
    """線で読む率の差を場面ごとに（1 つの場面だけで増えると、合わせた平均では薄まるので）。"""
    body = []
    for arm in arms:
        cmp = Compare(runs, arm)
        for what, side, way in (("作る財の品切れ", MADE, GONE), ("純輸入の財の買えなかった割合", IMPORT, MISSED)):
            by = {}
            for pair, (a, b) in zip(cmp.pairs, cmp.short_rates(side, way), strict=True):
                by.setdefault(pair[1], []).append((pair[2], b - a))
            for scenario, some in sorted(by.items()):
                each = "・".join(f"種 {seed} {gap:+.3f}" for seed, gap in some)
                body.append([LABELS[arm], what, scenario, f"{statistics.mean(g for _, g in some):+.3f}", each])
    return table(["腕", "数", "場面", "平均（ポイント）", "組ごと"], body)


def pair_table(cmp):
    body = []
    for pair, a, b in zip(cmp.pairs, cmp.off, cmp.on, strict=True):

        def seq(value, form, a=a, b=b):
            return f"{form.format(value(a))} / {form.format(value(b))}"

        def times(value, form="{:.4f}", a=a, b=b):
            return form.format(value(b) / value(a)) if value(a) else "-"

        cells = [
            f"{pair[1]} 種 {pair[2]}",
            times(probe("real_gdp")),
            times(probe("population")),
            times(probe("cpi_mean")),
        ]
        cells += [times(arrive("qty", cmp.late), "{:.3f}"), times(sum_of("imports", cmp.late), "{:.3f}")]
        cells += [seq(falls, "{}"), seq(no_trade, "{}"), seq(last("ships"), "{:.0f}"), seq(jobless, "{:.2f}")]
        body.append([*cells, seq(farms("stuck"), "{}")])
    head = ["組", "実質 GDP", "人口", "物価指数", "圏の荷の量", "輸入の額", "崩れ", "取引の途絶え", "船", "失業率"]
    return table([*head, "止まった畑（線の数）"], body)


def report(runs, broken, lines):
    arms = tuple(LABELS)
    count = "・".join(f"{LABELS[a]} {len(Compare(runs, a).pairs)}" for a in arms)
    out = ["# cargo-hand: 小さすぎる荷を次へ回す形（MK-53）と、止まった畑の動き始め（FM-95）の切と入", ""]
    out += [f"切とそろった組（full の 16 が全部）: {count}。", ""]
    out += [f"入にする前が切と違うので外した走り: {'・'.join(broken) or 'なし'}。", ""]
    out += table(["線", "判定", "数"], [[x["id"], x["verdict"], x["note"]] for x in lines])
    out += ["", "## 世界の様子", "", *world_table(runs, arms)]
    out += ["", "## 組ごとの差（平均 ± 標準誤差）", "", *gap_table(runs, arms)]
    out += ["", "## 品切れの見方（途中から入の腕は、入にするターンから後だけ）", "", *short_table(runs, arms)]
    out += ["", *alone_table(runs, arms)]
    out += ["", "## 純輸入の財ごとの、買えなかった割合（同）", "", *import_goods_table(runs, CARGO)]
    out += ["", "## 場面ごとの差", "", *scene_table(runs, arms)]
    out += ["", "## 止まった畑", "", *farm_table(runs)]
    for arm in arms:
        out += ["", f"## {LABELS[arm]}: 財ごとの荷", "", *good_table(Compare(runs, arm))]
    for arm in arms:
        out += ["", f"## 組ごと（{LABELS[arm]} ÷ 切か、切 / {LABELS[arm]}）", "", *pair_table(Compare(runs, arm))]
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
