"""hc-cut-1230 の集計: 発電をわざと減らした小さな世界と、失業手当の無い小さな世界で、家計の電気の段の注文（LB-47
power.household_curve。台帳 W-434）の、切（off）と入（on）の暮らしを比べ、合格線（tally.json。回す前に決めた物）を判定する。

場面 young30 は、できて間もない世界（24 ターン）から、ほかは 96 ターンの世界から回す。
差は、減らした島（写しの時に計画経済でない島）ごとの 入 − 切 の、10 本を合わせた平均。標準誤差は、世界ごとの平均から出す（参考）。
10 本が全部そろっていなければ、どの線も hold。

    python3 tally.py --manifest <作業フォルダ>/manifest.json --out <作業フォルダ>/script-out
"""

import argparse
import json
import os
import re
import statistics

RUN = re.compile(r"^hcc-none-s(?P<seed>[0-9]+)$")
SEEDS = set(range(21, 31))
CUTS, POOR = ("cut30", "cut60", "young30"), ("poor", "poor30")
LABELS = {
    "cut30": "発電を 3 割に",
    "cut60": "発電を 6 割に",
    "poor": "失業手当 0",
    "poor30": "失業手当 0・発電を 3 割に",
    "young30": "できて間もない世界・発電を 3 割に",
}
END, LONG = "12", "36"
FOOD, DEATHS = -0.2, 0.5
MEAL = -0.2  # 失業手当 0 の場面の、層ごとの食事の質（0〜10）の差
FED, STARVED = -2.0, 0.05  # 同じ場面の、層ごとの食べた割合（ポイント）と、飢えで亡くなる人（1 年に 1,000 人あたり）の差
FEW = 0.02  # 切でも、ほぼ 0% の島月がこの割合に満たない場面は、直す物が無いので、入も満たなければよいとする
JOBLESS_DARK = {"poor": 0.10, "poor30": 0.20}


def read_runs(path):
    """種 → 台本の出力。"""
    with open(path, encoding="utf-8") as fh:
        man = json.load(fh)
    base, runs = man.get("work_dir") or os.path.dirname(os.path.abspath(path)), {}
    for name, info in sorted(man["runs"].items()):
        m = RUN.match(name)
        for p in (info.get("artifacts") or {}).values() if m else ():
            if p.endswith(".json"):
                with open(os.path.join(base, p), encoding="utf-8") as fh:
                    runs[int(m["seed"])] = json.load(fh)
    return runs


class Case:
    """1 つの場面の、島ごとの（切, 入）。cold が True なら寒い島だけ、False ならほかの島だけ。"""

    def __init__(self, runs, case, cold=None):
        self.runs, self.case, self.cold = runs, case, cold

    def pairs(self, name, span):
        """世界ごとの、島ごとの（切, 入）の並び。どちらかに値の無い島は除く。"""
        out = []
        for _, run in sorted(self.runs.items()):
            k = run["columns"].index(name)
            off, on = (run["cases"][self.case][arm]["ends"][span] for arm in ("off", "on"))
            some = [
                (off[i][k], on[i][k])
                for i in off
                if off[i][k] is not None and on[i][k] is not None
                if self.cold in (None, run["climate"].get(i) == "cold")
            ]
            if some:
                out.append(some)
        return out

    def means(self, name, span):
        """（切, 入）の、島の平均。"""
        cells = [x for some in self.pairs(name, span) for x in some]
        return tuple(statistics.mean(x[k] for x in cells) for k in (0, 1)) if cells else (0.0, 0.0)

    def gap(self, name, span):
        off, on = self.means(name, span)
        return on - off

    def err(self, name, span):
        """差の標準誤差（世界ごとの平均から）。"""
        got = [statistics.mean(b - a for a, b in some) for some in self.pairs(name, span)]
        return statistics.stdev(got) / len(got) ** 0.5 if len(got) > 1 else 0.0


def judge(runs):
    out, whole = [], set(runs) >= SEEDS

    def line(name, ok, notes, hold=False):
        note = "、".join(notes) + ("" if whole else f"（{len(runs)} 本しかそろっていない）")
        verdict = "hold" if hold or not whole else "pass" if ok else "fail"
        out.append({"id": name, "verdict": verdict, "note": note})

    if not runs:
        return [{"id": k, "verdict": "hold", "note": "記録が無い"} for k in LINES]
    cases = {c: Case(runs, c) for c in LABELS}

    def gaps(name, column, some, span, ok):
        got = {c: cases[c].gap(column, span) for c in some}
        notes = [f"{LABELS[c]} {g:+.3f} ± {cases[c].err(column, span):.3f}" for c, g in got.items()]
        line(name, all(map(ok, got.values())), notes)

    gaps("quality", "quality", CUTS, END, lambda g: g >= 0)
    gaps("deaths", "death_rate", CUTS, END, lambda g: g <= 0)
    gaps("jobless", "unemployment", CUTS, END, lambda g: g <= 0)
    gaps("food", "food_ratio", CUTS, END, lambda g: g >= FOOD)
    dark = {c: cases[c].means("dark", END) for c in CUTS}
    limit = {c: a / 2 if a >= FEW else FEW for c, (a, _) in dark.items()}
    notes = [f"{LABELS[c]} {a:.3f} → {b:.3f}（線 {limit[c]:.3f}）" for c, (a, b) in dark.items()]
    ok = all(b <= limit[c] for c, (_, b) in dark.items())
    line("dark", ok, notes, hold=ok and all(a < FEW for a, _ in dark.values()))
    got = {(c, n): cases[c].gap(n, LONG) for c in POOR for n in ("general_quality", "jobless_quality")}
    notes = [f"{LABELS[c]}・{ITEMS[n]} {g:+.3f} ± {cases[c].err(n, LONG):.3f}" for (c, n), g in got.items()]
    line("poor_food", all(g >= MEAL for g in got.values()), notes)
    fed = {(c, n): cases[c].gap(n, LONG) for c in POOR for n in ("starved", "general_food", "jobless_food")}
    notes = [f"{LABELS[c]}・{ITEMS[n]} {g:+.3f} ± {cases[c].err(n, LONG):.3f}" for (c, n), g in fed.items()]
    line("poor_fed", all(g <= STARVED if n == "starved" else g >= FED for (_, n), g in fed.items()), notes)
    gaps("poor_deaths", "death_rate", POOR, LONG, lambda g: g <= DEATHS)
    dark = {c: cases[c].means("jobless_dark", LONG) for c in POOR}
    notes = [f"{LABELS[c]} {a:.3f} → {b:.3f}（線 {JOBLESS_DARK[c]}）" for c, (a, b) in dark.items()]
    line("poor_dark", all(b <= JOBLESS_DARK[c] for c, (_, b) in dark.items()), notes)
    return out


LINES = ("quality", "deaths", "jobless", "food", "dark", "poor_food", "poor_fed", "poor_deaths", "poor_dark")
ITEMS = {
    "quality": "食事の質",
    "general_quality": "一般の層の食事の質",
    "jobless_quality": "失業者の食事の質",
    "death_rate": "亡くなる人（1 年に 1,000 人あたり）",
    "unemployment": "失業率（%）",
    "starved": "飢えで亡くなる人（1 年に 1,000 人あたり）",
    "food_ratio": "食べた割合（%）",
    "general_food": "一般の層の食べた割合（%）",
    "jobless_food": "失業者の食べた割合（%）",
    "hungry": "食べられなかった失業者（人口の %）",
    "fled": "村へ逃げた人（1 ターン）",
    "dark": "一般の家庭の電気がほぼ 0% の割合",
    "jobless_dark": "失業者の電気がほぼ 0% の割合",
    "home": "一般の家庭に届いた電気（%）",
    "jobless_home": "失業者の家庭に届いた電気（%）",
    "bill": "電気代 ÷ 使う額（%）",
    "short_supply": "本当の停電（%）",
    "price": "電気料金（千）",
    "plant_size": "発電所の大きさ（1 社分 = 1）",
    "gdp": "実質 GDP（百万）",
    "happiness": "幸福度",
}


def table(head, body):
    cells = [f"| {' | '.join(head)} |", "|" + "---|" * len(head)]
    return [*cells, *(f"| {' | '.join(str(c) for c in row)} |" for row in body)]


def case_table(case):
    body = []
    for name, label in ITEMS.items():
        row = [label]
        for span in (END, LONG):
            off, on = case.means(name, span)
            row += [f"{off:.3f}", f"{on:.3f}", f"{on - off:+.3f} ± {case.err(name, span):.3f}"]
        body.append(row)
    head = ["数", "切（終わりの 12）", "入（同）", "差", "切（終わりの 36）", "入（同）", "差"]
    return table(head, body)


def block_table(runs, case):
    """減らしてからの 12 ターンごとの、世界の平均。"""
    body = []
    for name in ("quality", "death_rate", "unemployment", "dark", "price", "plant_size"):
        for arm, label in (("off", "切"), ("on", "入")):
            row = []
            for first in range(0, 48, 12):
                got = []
                for run in runs.values():
                    k = run["columns"].index(name)
                    got += [x[k] for x in run["cases"][case][arm]["track"][first : first + 12] if x[k] is not None]
                row.append(f"{statistics.mean(got):.3f}" if got else "-")
            body.append([ITEMS[name], label, *row])
    return table(["数", "腕", "1〜12", "13〜24", "25〜36", "37〜48"], body)


def climate_table(runs):
    """寒い島（家計の電気の要る量が 1.3 倍）とほかの島を分けた差。±は世界ごとの平均から。失業手当 0 の場面は、町に残る
    失業者が増える分で幸福度が下がって見えるので、印を付けない。"""
    body, look = [], []
    for case, label in LABELS.items():
        span = END if case in CUTS else LONG
        for cold, zone in ((True, "寒い島"), (False, "ほかの島")):
            some = Case(runs, case, cold)
            n = sum(map(len, some.pairs("home", span)))
            if not n:
                continue
            off, on = some.means("home", span)
            row = [label, zone, n, f"{off:.1f} → {on:.1f}"]
            for name, worse in (("happiness", -1), ("death_rate", 1), ("quality", 0), ("unemployment", 0)):
                gap, err = some.gap(name, span), some.err(name, span)
                bad = cold and case in CUTS and err > 0 and worse * gap > 2 * err
                row.append(f"{gap:+.3f} ± {err:.3f}" + ("【見る】" if bad else ""))
                look += [f"{label}の{ITEMS[name]}"] if bad else []
            body.append(row)
    head = [
        "場面",
        "分け",
        "島",
        "一般の家庭に届いた電気（%、切 → 入）",
        "幸福度の差",
        "亡くなる人の差",
        "食事の質の差",
    ]
    note = f"寒い島で、{'・'.join(look)}が標準誤差の 2 倍を超えて悪い。入にする前にわけを見る。" if look else ""
    return [*([note, ""] if note else []), *table([*head, "失業率の差"], body)]


def world_table(runs, name, span):
    """世界ごとの差（1 つの世界だけで決まっていないかを見る）。"""
    body = []
    for seed in sorted(runs):
        some = [Case({seed: runs[seed]}, c) for c in LABELS]
        body.append([f"種 {seed}", *(f"{c.means(name, span)[0]:.3f} {c.gap(name, span):+.3f}" for c in some)])
    return table([f"{ITEMS[name]}（切、差）", *LABELS.values()], body)


def report(runs, lines):
    out = ["# hc-cut-1230: 発電の足りない島と、失業手当の無い島の暮らし（家計の電気の切と入）", ""]
    old, young = (sum(len(run["cases"][c]["off"]["ends"][END]) for run in runs.values()) for c in ("cut30", "young30"))
    out += [f"そろった本数 {len(runs)}（10 が全部）、減らした島 {old}（できて間もない世界では {young}）。", ""]
    out += table(
        ["線", "判定", "入 − 切（± 世界ごとの平均から出した標準誤差）"],
        [[x["id"], x["verdict"], x["note"]] for x in lines],
    )
    for case, label in LABELS.items():
        out += ["", f"## {label}", "", *case_table(Case(runs, case)), "", *block_table(runs, case)]
    out += ["", "## 寒い島とほかの島（発電を減らした 3 つの場面は終わりの 12 ターン、失業手当 0 は 36 ターン）", ""]
    out += [*climate_table(runs), "", "## 世界ごと", ""]
    for name, span in (("quality", END), ("death_rate", LONG), ("unemployment", END)):
        out += [*world_table(runs, name, span), ""]
    return "\n".join([*out, ""])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    runs = read_runs(args.manifest)
    lines = judge(runs)
    os.makedirs(args.out, exist_ok=True)
    with open(os.path.join(args.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write(report(runs, lines) if runs else "記録が無い。\n")
    with open(os.path.join(args.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump({"lines": lines}, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
