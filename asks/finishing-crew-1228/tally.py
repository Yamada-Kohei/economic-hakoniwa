"""finishing-crew-1228 の集計: 工事が仕上がるターンの作業員の賃金を払う切り替え（LB-51
labor.pay_finishing_crew）の、切（off）・初めから入（on）・途中から入（mid）を並べ、合格線（tally.json。回す前に決めた
物）を判定する。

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

RUN = re.compile(r"^fc-(?P<arm>off|on|mid)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
LABELS = {"on": "入", "mid": "途中から入"}


def worlds(four, two):
    """full と同じ形の 16 組。plan と small は種 four、ほかの場面は種 two。"""
    many = {(k, seed) for k in ("plan", "small") for seed in four}
    return many | {(k, seed) for k in ("open", "none", "independent", "war") for seed in two}


PAIRS, MORE = worlds((1, 2, 3, 4), (1, 2)), worlds((5, 6, 7, 8), (3, 4))
PERIOD = 100  # 期間ごとの表の、ターンの幅
REGIMES = {"market": "市場", "mixed": "混合", "planned": "計画"}
CPI = (0.95, 1.05)
BANKRUPT = 1.10  # 倒産した施設の数の合計が、切の何倍までか
JOBLESS = 0.5  # 市場と混合の国の失業率（最後の 100 ターンの平均）の増えが、何ポイントまでか
FREE = ("market", "mixed")
# 動き出してから倒産するまでのターン数の分け。6 ターン目までは建設の借り入れの元金を返さず（loans.grace_turns）、
# その後の 120 ターンで返す（loans.construction_turns）
AGES = ((6, "6 ターン以内"), (12, "7〜12"), (36, "13〜36"), (126, "37〜126"), (None, "127〜"))
# short の列の始まり。どちらも続く 3 列が、買い手のいた数・品切れ（売りが 0）の数・買えなかった割合の和
MADE, IMPORT = 0, 3
GONE, MISSED = 1, 2
SIDES = {MADE: "島で作ったことのある財", IMPORT: "純輸入の財"}
WAY = {MADE: GONE, IMPORT: MISSED}  # 線で読む数え方（price-level-1228 と同じ）
WAYS = {GONE: "売りが 0 だった割合", MISSED: "買えなかった割合の平均"}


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
                if p.endswith(".fc.json"):
                    got["probe"] = load(base, p)
                elif p.endswith(".json"):
                    got["gate"] = load(base, p)
            if len(got) == 2:
                runs.setdefault((m["scenario"], int(m["seed"])), {})[m["arm"]] = got
    return runs, drop_broken(runs)


def drop_broken(runs):
    """比べられない走りを外す: 途中から入の腕で、入にする前のターンが切と違う物か、入にするターンが違う物。入なのに
    賃金の払われない工事（切なら払われた工事）が 1 つでもあった走りも外す（切が外れたら、その組は数えない）。"""
    broken = []
    for (scenario, seed), world in sorted(runs.items()):
        if "off" not in world:
            continue
        off = world["off"]["probe"]
        if off["mismatch"] or not off["checked"]:
            broken.append(f"切 {scenario} 種 {seed}")
            del world["off"]
            continue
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


def jobless(names, first=1, last=None):
    """体制 names の国の失業率（%）の、first ターン目から last ターン目まで（None なら最後まで）の平均。first が負なら
    最後のターンから数える。"""

    def value(run):
        p = run["probe"]
        at = [(p["columns"].index(f"jobless_{n}"), p["columns"].index(f"islands_{n}")) for n in names]
        rows = p["track"][first if first < 0 else first - 1 : last]
        lands = sum(row[n] for row in rows for _, n in at)
        return 100 * sum(row[k] * row[n] for row in rows for k, n in at) / lands if lands else 0.0

    return value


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


COUNT = "{:+.1f} ± {:.1f} 件"


def mean_err(gaps):
    """組ごとの差の (平均, その標準誤差)。"""
    return statistics.mean(gaps), statistics.stdev(gaps) / len(gaps) ** 0.5


def gap_text(mean, err, form="{:+.3f} ± {:.3f} ポイント"):
    return form.format(mean, err) + (f"（{mean / err:+.1f} 倍）" if err else "")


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

    def bankrupt(self, name):
        """倒産した施設の数の合計。途中から入の腕は、入にするターンから後だけ。"""
        value = self.late("bankrupt")
        a, b = self.sums(value)
        note = f"倒産 {a:,.0f} → {b:,.0f}（{b / a if a else 0:.3f} 倍）"
        if len(self.pairs) > 1:
            note += f"、1 組あたり {gap_text(*mean_err(self.gaps(value)), COUNT)}"
        return self.line(name, b <= a * BANKRUPT, note)

    def jobless(self, name):
        """市場と混合の国の失業率（最後の 100 ターンの平均）の、組ごとの差の平均。"""
        if len(self.pairs) < 2:
            return self.line(name, False, "組が足りない")
        value = jobless(FREE, -PERIOD)
        mean, err = mean_err(self.gaps(value))
        base = statistics.mean(map(value, self.off))
        return self.line(name, mean <= JOBLESS, f"切 {base:.3f}% から {gap_text(mean, err)}")

    def late(self, name):
        """列 name の和。途中から入の腕は、入にするターンから後だけ。"""

        def value(run):
            return track(name, 1 if self.arm == "on" else run["probe"]["start"])(run)

        return value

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


def judge(runs):
    on, mid = Compare(runs), Compare(runs, "mid")
    out = [on.collapse("collapse", 30, 15), on.growth("growth"), on.cpi("cpi")]
    out += [on.bankrupt("bankrupt"), on.jobless("jobless")]
    wide = Compare(runs, more=True)
    out += [wide.short("short", MADE), wide.short("short_import", IMPORT)]
    out += [mid.collapse("mid_collapse", 15, 8), mid.growth("mid_growth"), mid.cpi("mid_cpi")]
    out += [mid.bankrupt("mid_bankrupt"), mid.jobless("mid_jobless")]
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
    items = [
        ("実質 GDP（最後の 50 ターンの平均）", probe("real_gdp"), "{:.4g}"),
        ("人口（最後）", probe("population"), "{:,.0f}"),
        ("飢えで亡くなった人", probe("starved"), "{:,.0f}"),
        *((f"崩れ: {k}", lambda r, k=k: kinds(r).get(k, 0), "{:,.0f}") for k in names),
        ("輸入の実質の額", track("imports"), "{:.4g}"),
        ("輸出の実質の額", track("exports"), "{:.4g}"),
        *(
            (f"実質 GDP の和（{what}の国）", track(f"gdp_{name}"), "{:.4g}")
            for name, what in REGIMES.items()
        ),
        ("家計の預金（実質。最後）", last("households"), "{:.4g}"),
        ("倒産した施設", track("bankrupt"), "{:,.0f}"),
        ("閉じた施設", track("closed"), "{:,.0f}"),
        ("始まった民営の工事", track("entries"), "{:,.0f}"),
        ("建っている施設（最後）", last("built"), "{:,.0f}"),
        ("仕上がるターンの作業員（人×ターン）", track("crew"), "{:,.0f}"),
        ("その賃金（実質）", track("crew_wages"), "{:.4g}"),
        ("そのうち払った額（実質）", track("crew_paid"), "{:.4g}"),
        ("工事の部門が払った賃金（実質）", track("build_wages"), "{:.4g}"),
        ("船の数（最後）", last("ships"), "{:,.1f}"),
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


def period_table(runs, arms, step=PERIOD):
    """期間ごとの、切と腕の合計（失業率と国の借金の比は、組とターンの平均）。"""
    items = {
        "実質 GDP の和": ("gdp", "{:.4g}"),
        "倒産した施設": ("bankrupt", "{:,.0f}"),
        "閉じた施設": ("closed", "{:,.0f}"),
        "始まった民営の工事": ("entries", "{:,.0f}"),
        "建たないわけ: 返済の余裕（島×ターン）": ("blocked_loan", "{:,.0f}"),
        "建たないわけ: 出す人のお金（島×ターン）": ("blocked_owners", "{:,.0f}"),
        "失業率（平均、%）": ("unemployment", "{:.3f}"),
        "国の借金 ÷ 年の GDP（平均）": ("debt_ratio", "{:.3f}"),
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
                if "平均" in label:
                    n = sum(min(end, pair[0]["probe"]["turns"]) - first + 1 for pair in some)
                    a, b = (x / n * (100 if name == "unemployment" else 1) for x in (a, b))
                share = f"{b / a:.4f}" if a else "-"
                row = [LABELS[arm], f"{first}〜{end}", len(some), label]
                body.append([*row, form.format(a), form.format(b), share])
    return table(["腕", "ターン", "組", "数", "切", "その腕", "÷ 切"], body)


def firms_table(runs, arms):
    """民営の施設の倒産と参入の、組ごとの差。途中から入の腕は、入にするターンから後だけ。"""
    items = {
        "倒産した施設": "bankrupt",
        "閉じた施設": "closed",
        "始まった民営の工事": "entries",
        "民営の施設が建たなかった 島×ターン": "blocked",
        "うち、借り入れの審査（返済の余裕）に届かない": "blocked_loan",
        "うち、出す人のお金が足りない": "blocked_owners",
    }
    body = []
    for arm in arms:
        cmp = Compare(runs, arm, more=True)
        if len(cmp.pairs) < 2:
            continue
        for label, name in items.items():
            value = cmp.late(name)
            a, b = cmp.sums(value)
            gap = gap_text(*mean_err(cmp.gaps(value)), COUNT)
            share = f"{b / a:.4f}" if a else "-"
            body.append([LABELS[arm], label, len(cmp.pairs), f"{a:,.0f}", f"{b:,.0f}", share, gap])
    head = ["腕", "数", "組", "切", "その腕", "÷ 切", "1 組あたりの差（平均 ± 標準誤差）"]
    return table(head, body)


def ages_table(runs, arms):
    """民営の新しい施設が、動き出してから何ターン目に倒産したか。途中から入の腕は、入にするターンから後に動き出した
    施設だけ（切も同じ）。それより前からの施設と、国が建てた施設は、まとめて「前からの施設」に入れる。"""
    body = []
    for arm in arms:
        both = [(r["off"]["probe"], r[arm]["probe"]) for r in runs.values() if "off" in r and arm in r]
        for k, name in enumerate(("切", LABELS[arm])):
            opened = older = closing = 0
            cells = [0] * len(AGES)
            for p in (pair[k] for pair in both):
                first = p["start"] if arm == "mid" else 1
                opened += sum(turn >= first for turn, _ in p["opened"])
                for turn, age, closed in p["broken_age"]:
                    if turn < first:
                        continue
                    closing += closed
                    if age < 0 or turn - age < first:
                        older += 1
                        continue
                    cells[next(i for i, (top, _) in enumerate(AGES) if top is None or age <= top)] += 1
            early = f"{100 * (cells[0] + cells[1]) / opened:.2f}%" if opened else "-"
            what = "初めから" if arm == "on" else "入にするターンから後"
            counts = [f"{n:,}" for n in (opened, *cells, older, closing)]
            body.append([name, what, *counts, early])
    head = ["腕", "ターン", "動き出した施設", *(f"倒産: {label}" for _, label in AGES)]
    head += ["倒産: 前からの施設", "倒産のうち閉じる途中", "12 ターン以内に倒産した割合"]
    return table(head, body)


def regime_table(runs, arms, step=PERIOD):
    """経済体制ごとの、失業率（島とターンの平均）の差と、実質 GDP の和の比。失業率の増えが標準誤差の 2 倍と 1 ポイントを
    どちらも超えたら【見る】。"""
    body = []
    for arm in arms:
        whole = [(r["off"], r[arm]) for r in runs.values() if "off" in r and arm in r]
        turns = max((run["probe"]["turns"] for pair in whole for run in pair), default=0)
        for regime, what in REGIMES.items():
            for first in range(1, turns + 1, step):
                end = min(first + step - 1, turns)
                value = jobless((regime,), first, end)
                some = [p for p in whole if p[0]["probe"]["turns"] >= first and value(p[0]) + value(p[1])]
                if len(some) < 2:
                    continue
                mean, err = mean_err([value(b) - value(a) for a, b in some])
                a, b = (sum(track(f"gdp_{regime}", first, end)(p[k]) for p in some) for k in (0, 1))
                mark = "【見る】" if mean > max(1.0, 2 * err) else ""
                base = statistics.mean(value(a) for a, _ in some)
                row = [LABELS[arm], what, f"{first}〜{end}", len(some), f"{base:.3f}%"]
                body.append([*row, gap_text(mean, err) + mark, f"{b / a:.4f}" if a else "-"])
    head = ["腕", "体制", "ターン", "組", "失業率（切）", "失業率の差", "実質 GDP ÷ 切"]
    return table(head, body)


def opened_table(runs, arms):
    """新しく動き出した民営の施設の、手元のお金 ÷ 動き出した後の 1 ターンの支払い（建て増しは入れない）。"""
    body = []
    for arm in ("off", *arms):
        got = [world[arm]["probe"] for world in runs.values() if arm in world]
        for what, late in (("初めから", False), ("入にするターンから後", True)):
            x = sorted(r for p in got for t, r in p["opened"] if not late or t >= p["start"])
            if not x:
                continue
            n = len(x)
            cells = [f"{v:.2f}" for v in (x[n // 10], x[n // 2], x[n - 1 - n // 10])]
            less = f"{100 * sum(v < 2 for v in x) / n:.1f}%"
            body.append([LABELS.get(arm, "切"), what, f"{n:,}", *cells, less])
    head = ["腕", "ターン", "施設の数", "1 割目", "真ん中", "9 割目", "2 ターン分に足りない割合"]
    return table(head, body)


def broken_table(runs, arms, top=12):
    """倒産した施設の種類ごとの数。"""
    body = []
    for arm in arms:
        at = 0 if arm == "on" else 1
        sums = {}
        for world in runs.values():
            if "off" not in world or arm not in world:
                continue
            for k, a in enumerate(("off", arm)):
                for kind, cell in world[a]["probe"]["broken"].items():
                    sums.setdefault(kind, [0, 0])[k] += cell[at]
        order = sorted(sums, key=lambda kind: (-abs(sums[kind][1] - sums[kind][0]), kind))
        for kind in order[:top]:
            a, b = sums[kind]
            body.append([LABELS[arm], kind, f"{a:,}", f"{b:,}", f"{b - a:+,}"])
    return table(["腕", "施設", "切", "その腕", "差"], body)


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
                seq(track("bankrupt"), "{:.0f}"),
            ]
        )
    return table(["組", "実質 GDP", "人口", "物価指数", "崩れ", "取引の途絶え", "倒産"], body)


def report(runs, broken, arms):
    out = ["## 合計", "", *world_table(runs, arms), ""]
    out += [f"## {PERIOD} ターンごと", "", *period_table(runs, arms), ""]
    out += ["## 経済体制ごとの失業率と実質 GDP", "", *regime_table(runs, arms), ""]
    out += ["## 倒産と参入の、組ごとの差", "", *firms_table(runs, arms), ""]
    head = "## 動き出してから何ターン目に倒産したか"
    out += [head, "", *ages_table(runs, arms), ""]
    head = "## 動き出した民営の施設の手元（支払いの何ターン分か）"
    out += [head, "", *opened_table(runs, arms), ""]
    out += ["## 倒産した施設の種類（差の大きい順）", "", *broken_table(runs, arms), ""]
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
    runs, broken = read_runs(args.manifest)
    os.makedirs(args.out, exist_ok=True)
    with open(os.path.join(args.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write(report(runs, broken, tuple(LABELS)))
    with open(os.path.join(args.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump({"lines": judge(runs)}, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
