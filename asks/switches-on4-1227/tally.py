"""switches-on4 の集計: 切（off）と、家計の電気だけ（hc）・管財人の歯止めだけ（rl）・製油所だけ（rc）・全部入
（all）・途中から全部入（mid）を full 16 組で並べ、合格線（tally.json。回す前に決めた 26 本）を判定する。

線を外した腕の切り替えは入にしない。見る場面が切でほとんど起きなかった目当ての線は hold（確かめられていない）に
する。その時にどうするかは README に回す前に書いた。

    python3 tally.py --manifest <作業フォルダ>/manifest.json --out <作業フォルダ>/script-out
"""

import argparse
import json
import os
import re
import statistics

RUN = re.compile(r"^so4-(?P<arm>off|hc|rl|rc|all|mid)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
PAIRS = 16
LABELS = {
    "hc": "家計の電気だけ",
    "rl": "管財人の歯止めだけ",
    "rc": "製油所だけ",
    "all": "全部入",
    "mid": "途中から全部入",
}
FEW_POWER = 200  # 切で、値段が高くて届かなかった島×層×ターンがこれより少なければ hold
SPANS = (1, 3, 12, 15, 24, 37, 40)  # 途中から入にした後の表の区切り（ターン）
FEW_LOANS = 20  # 切で、見込みの 2 倍を超えた施設×ターンがこれより少なければ hold
FEW_PETRO = (
    0.01  # 化学品寄りで動いた施設×ターンが、製油所の施設×ターンのこの割合より少なければ hold
)


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def read_runs(man, base):
    """組 → 腕 → {"gate": simulate の出力, "probe": 台本の出力}。両方そろった走りだけ。"""
    runs = {}
    for name, info in sorted(man["runs"].items()):
        m = RUN.match(name)
        if not m:
            continue
        got = {}
        for p in (info.get("artifacts") or {}).values():
            if p.endswith(".so4.json"):
                got["probe"] = load(base, p)
            elif p.endswith(".json"):
                got["gate"] = load(base, p)
        if len(got) == 2:
            runs.setdefault((m["scenario"], int(m["seed"])), {})[m["arm"]] = got
    return runs


# --- 1 本の走りから読む値 -----------------------------------------------------------------------


def last_window(run):
    windows = run["gate"]["windows"]
    return windows[max(windows, key=int)]


def kinds(run):
    return (run["gate"].get("collapse") or {}).get("counts") or {}


def probe(key):
    return lambda run: run["probe"][key]


def flow(name):
    head = name + "|"
    return lambda run: sum(v for k, v in run["probe"]["flows"].items() if k.startswith(head))


def rows(part, what):
    """probe の表 part（power・receiver・refinery）のうち、名前が what の物の和。"""
    head = what + "|"

    def value(run):
        d = run["probe"][part]
        return sum(v for k, v in d.items() if k.startswith(head))

    return value


def power(what):
    return lambda run: sum(run["probe"]["power"][what].values())


def priced_out(run):
    """電気の値段が前の形の上限を超え、発電が余っているのに届かなかった島×層×ターン。"""
    return power("cliff")(run) - power("saved")(run)


def lost(run):
    """売れた時・取り壊した時に返らなかった、管財人の運転資金。"""
    return sum(run["probe"]["lost"].values())


def jobless(run):
    return last_window(run)["summary"]["unemployment.mean"]


def goods(run):
    return last_window(run)["measure"]["households.real_goods_per_person"]


def after(name, n):
    """入にするターンから n ターンの、name の和。"""

    def value(run):
        part = run["probe"]["after"]
        end = part["start"] + n
        return sum(r.get(name, 0) for r in part["win"] if part["start"] <= r["t"] < end)

    return value


def short_rate(run, good="chemicals"):
    """製油所のある島×ターンのうち、財 good の品切れの割合。製油所が無ければ None。"""
    whole = rows("refinery", "island_turns")(run)
    return rows("refinery", f"{good}_short")(run) / whole if whole else None


# --- 比べ ---------------------------------------------------------------------------------------


class Compare:
    """切と 1 つの腕を、両方そろった組で比べる。"""

    def __init__(self, runs, arm):
        self.arm = arm
        self.pairs = sorted(p for p, arms in runs.items() if "off" in arms and arm in arms)
        self.off = [runs[p]["off"] for p in self.pairs]
        self.on = [runs[p][arm] for p in self.pairs]
        self.whole = len(self.pairs) == PAIRS

    def sums(self, value):
        return sum(map(value, self.off)), sum(map(value, self.on))

    def means(self, value):
        n = max(1, len(self.pairs))
        a, b = self.sums(value)
        return a / n, b / n

    def ratios(self, value):
        both = zip(self.off, self.on, strict=True)
        return [value(b) / value(a) for a, b in both if value(a)]

    def line(self, name, ok, note, few=False):
        if not self.whole:
            note += f"（{len(self.pairs)} 組しかそろっていない）"
        if few:
            note += "。切で見る場面が少なく、効き目は確かめられていない"
        verdict = "hold" if not self.whole or few else "pass" if ok else "fail"
        return {"id": f"{self.arm}_{name}", "verdict": verdict, "note": note}

    def more(self, name, value, extra):
        """和が 切 +extra の内。"""
        a, b = self.sums(value)
        return self.line(name, b <= a + extra, f"{a:,.0f} → {b:,.0f}（{b - a:+,.0f}）")

    def world(self, extra):
        """どの腕にも共通の 3 本。"""
        gdp, pop = (self.sums(probe(k)) for k in ("real_gdp", "population"))
        gdp, pop = (b / a if a else 0.0 for a, b in (gdp, pop))
        cpi = self.ratios(probe("cpi_mean"))
        cpi = statistics.median(cpi) if cpi else float("inf")
        growth = f"実質 GDP {gdp:.3f} 倍・人口 {pop:.3f} 倍"
        return [
            self.more("collapse", lambda run: sum(kinds(run).values()), extra),
            self.line("growth", gdp >= 0.98 and pop >= 0.98, growth),
            self.line("cpi", cpi <= 1.05, f"中央値 {cpi:.3f}"),
        ]


def over_line(cmp, late=""):
    """管財人の目当て。運転資金の残高が見込みの 2 倍を超えた施設×ターンが、切の 1 割以下。"""
    a, b = cmp.sums(rows("receiver", "over2" + late))
    a1, b1 = cmp.sums(rows("receiver", "over1" + late))
    c, d = cmp.sums(lost)
    note = f"{a:,} → {b:,}（見込みを超えた分は {a1:,} → {b1:,}、返らなかった額は {c:,} → {d:,}）"
    return cmp.line("target", b <= 0.1 * a, note, few=a < FEW_LOANS)


def judge(cmps):
    hc, rl, rc, mid = (cmps[x] for x in ("hc", "rl", "rc", "mid"))
    out = [line for arm in ("hc", "rl", "rc", "all") for line in cmps[arm].world(30)]
    out += mid.world(15)
    out.append(hc.more("no_trade", lambda run: kinds(run).get("no_trade", 0), 15))
    a, b = hc.means(jobless)
    out.append(
        hc.line("jobless", b <= 1.10 * a, f"{a:.4f} → {b:.4f}（{b / a:.3f} 倍）" if a else "")
    )
    got = hc.ratios(goods)
    mean = statistics.mean(got) if got else 0.0
    out.append(hc.line("goods", mean >= 0.98, f"組ごとの比の平均 {mean:.4f}"))
    a, b = hc.sums(priced_out)
    out.append(hc.line("target", b <= 0.5 * a, f"{a:,} → {b:,}", few=a < FEW_POWER))
    used, whole = (rc.sums(rows("refinery", k))[1] for k in ("petro", "fac_turns"))
    few = used < FEW_PETRO * whole or not used
    for good, label in (("chemicals", "化学品"), ("fuel", "燃料")):
        pairs = [
            (short_rate(x, good), short_rate(y, good)) for x, y in zip(rc.off, rc.on, strict=True)
        ]
        gaps = [b - a for a, b in pairs if a is not None and b is not None]
        gap = statistics.median(gaps) if gaps else 0.0
        note = f"{label}の品切れの率の差の中央値 {gap * 100:+.2f} ポイント（{len(gaps)} の世界）"
        note += f"、化学品寄りで動いた施設×ターン {used:,} / {whole:,}"
        out.append(rc.line(good, gap <= 0.02, note, few=few))
    out.append(rl.more("banks", flow("banks.failed"), 4))
    out += [over_line(rl), over_line(cmps["all"]), over_line(mid, "_late")]
    out.append(mid.more("banks", after("banks.failed", 40), 2))
    return out


# --- 表 -----------------------------------------------------------------------------------------


def table(head, body):
    cells = [f"| {' | '.join(head)} |", "|" + "---|" * len(head)]
    return [*cells, *(f"| {' | '.join(str(c) for c in row)} |" for row in body)]


def arms_table(runs, items):
    """腕ごとの和（切と全部の腕がそろった組）。items は (名前, 値を読む関数, 書き方, 平均か)。"""
    arms = ("off", *LABELS)
    whole = [r for r in runs.values() if all(a in r for a in arms)]
    body = []
    for label, value, form, mean in items:
        cells = []
        for a in arms:
            got = [value(r[a]) for r in whole]
            total = sum(got) / max(1, len(got)) if mean else sum(got)
            cells.append(form.format(total))
        body.append([label, *cells])
    return table([f"（{len(whole)} 組）", "切", *LABELS.values()], body)


def after_table(runs):
    whole = [r for r in runs.values() if "off" in r and "mid" in r]
    body = []
    for label, name in (
        ("清算へ移した施設", "firms.receiver_converted"),
        ("　うち賃金を払えない月が続いた", "firms.receiver_unpaid"),
        ("先に償却した額", "receivership.written_down"),
        ("売れた時・取り壊した時に返らなかった額", "lost"),
        ("解雇", "labor.dismissed"),
        ("銀行の破綻", "banks.failed"),
    ):
        cells = []
        for n in SPANS:
            a, b = (sum(after(name, n)(r[arm]) for r in whole) for arm in ("off", "mid"))
            cells.append(f"{a:,.0f} → {b:,.0f}")
        body.append([label, *cells])
    return table(["入にしてから（何ターン目まで）", *map(str, SPANS)], body)


def held_text(runs):
    """途中から入: 入にする前からの管財人の運転資金の元金が、どう減ったか（組の合計）。"""
    got = [r["mid"]["probe"]["held_owed"] for r in runs.values() if "mid" in r]
    first, term, last = (sum(x[min(i, len(x) - 1)] for x in got if x) for i in (0, 24, 9999))
    return (
        f"入にする前からの管財人の運転資金の元金: 入にしたターン {first:,} → 24 ターン後 {term:,} → "
        f"最後のターン {last:,}。"
    )


def season_table(runs, arm="hc"):
    """月ごとの、一般の層に届いた電気の割合・幸福度・島×ターンあたりの町が育った数（切 → 腕、差）。
    気候帯ごとに、届いた割合の差がいちばん大きい月だけを並べる。"""
    whole = [r for r in runs.values() if "off" in r and arm in r]
    got = {}
    for r in whole:
        for side, a in enumerate(("off", arm)):
            for key, row in r[a]["probe"]["season"].items():
                cell = got.setdefault(key, ([0] * 4, [0] * 4))[side]
                for i, v in enumerate(row):
                    cell[i] += v
    worst = {}
    for key, (x, y) in got.items():
        if not x[0] or not y[0]:
            continue
        zone, month = key.split("|")
        part = [(x[i] / x[0], y[i] / y[0]) for i in (1, 2, 3)]
        gap = part[0][1] - part[0][0]
        if zone not in worst or gap < worst[zone][0]:
            worst[zone] = (gap, int(month), x[0], part)
    body = [
        [zone, f"{month} 月", f"{n:,}", *(f"{a:.4f} → {b:.4f}（{b - a:+.4f}）" for a, b in part)]
        for zone, (_, month, n, part) in sorted(worst.items())
    ]
    return table(["気候帯", "月", "島×ターン", "届いた電気の割合", "幸福度", "町が育った数"], body)


def switched_table(runs):
    """化学品寄りに替えた島だけの、替えた最初のターンからの品切れの率（同じ世界の同じ島の切と比べる）。"""
    body = []
    for arm in ("rc", "all"):
        islands = 0
        sums = {
            "off": [0, 0, 0],
            arm: [0, 0, 0],
        }  # 製油所のあるターン・化学品の品切れ・燃料の品切れ
        gaps = ([], [])
        for r in runs.values():
            if "off" not in r or arm not in r:
                continue
            for island, marks in r[arm]["probe"]["refinery_marks"].items():
                first = next((i for i, c in enumerate(marks) if c in "4567"), None)
                if first is None:
                    continue
                islands += 1
                was = r["off"]["probe"]["refinery_marks"].get(island, "")
                rates = {}
                for a, line in (("off", was), (arm, marks)):
                    got = [int(c) for c in line[first:] if c != "."]
                    row = (len(got), sum(c & 1 for c in got), sum(c >> 1 & 1 for c in got))
                    sums[a] = [x + y for x, y in zip(sums[a], row, strict=True)]
                    rates[a] = [n / row[0] for n in row[1:]] if row[0] else None
                if rates["off"] and rates[arm]:
                    for gap, x, y in zip(gaps, rates["off"], rates[arm], strict=True):
                        gap.append(y - x)
        cells = [LABELS[arm], f"{islands:,}", f"{sums['off'][0]:,} → {sums[arm][0]:,}"]
        for i in (1, 2):
            a, b = (sums[x][i] / sums[x][0] if sums[x][0] else 0.0 for x in ("off", arm))
            middle = f"{statistics.median(gaps[i - 1]) * 100:+.2f}" if gaps[i - 1] else "-"
            cells.append(f"{a:.4f} → {b:.4f}（島ごとの差の中央値 {middle} ポイント）")
        body.append(cells)
    head = ["腕", "替えた島", "製油所のある島×ターン", "化学品の品切れの率", "燃料の品切れの率"]
    return table(head, body)


def pair_table(runs):
    arms = ("off", *LABELS)
    body = []
    for (scenario, seed), got in sorted(runs.items()):

        def seq(value, got=got):
            return " / ".join(value(got[a]) if a in got else "-" for a in arms)

        body.append(
            [
                f"{scenario} 種 {seed}",
                seq(lambda r: str(sum(kinds(r).values()))),
                seq(lambda r: str(kinds(r).get("no_trade", 0))),
                seq(lambda r: f"{r['probe']['real_gdp']:.4g}"),
                seq(lambda r: f"{jobless(r):.3f}"),
                seq(lambda r: f"{goods(r):.0f}"),
                seq(lambda r: "-" if short_rate(r) is None else f"{short_rate(r):.3f}"),
            ]
        )
    head = ["組", "崩れ", "取引の途絶え", "実質 GDP", "失業率", "物の消費", "化学品の品切れの率"]
    return table(head, body)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    with open(args.manifest, encoding="utf-8") as fh:
        man = json.load(fh)
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(args.manifest))
    runs = read_runs(man, base)
    cmps = {arm: Compare(runs, arm) for arm in LABELS}
    names = sorted({k for r in runs.values() for run in r.values() for k in kinds(run)})
    comma = "{:,.0f}"
    world = [
        ("実質 GDP（最後の 50 ターン平均）", probe("real_gdp"), "{:.4g}", False),
        ("人口（最後）", probe("population"), comma, False),
        ("飢えで亡くなった人", probe("starved"), comma, False),
        ("失業率の平均", jobless, "{:.4f}", True),
        ("1 人あたりの実質の物の消費の平均", goods, "{:.1f}", True),
        *((f"崩れ: {k}", lambda r, k=k: kinds(r).get(k, 0), comma, False) for k in names),
        ("商社の数（最後のターン）", lambda r: r["probe"]["track"][-1][5], comma, False),
        ("海運業の数（同じ）", lambda r: r["probe"]["track"][-1][6], comma, False),
        ("船の数（同じ）", lambda r: r["probe"]["track"][-1][7], comma, False),
    ]
    parts = [
        ("家計の層に届いた電気 ÷ 要る量（発電が余った網）", lambda r: r["probe"]["power"]["got"]
         / max(1.0, r["probe"]["power"]["need"]), "{:.4f}", True),
        ("値段が前の形の上限を超えた島×層×ターン", power("cliff"), comma, False),
        ("　うち届いた（切り替えが効いた数）", power("saved"), comma, False),
        ("　うち届かなかった（目当て）", priced_out, comma, False),
        ("払えない割合が 5% 以上の島×ターン", lambda r: r["probe"]["power"]["unaffordable_5"], comma, False),
        ("本当の電力不足が 5% 以上の島×ターン", lambda r: r["probe"]["power"]["short_5"], comma, False),
        ("管財人が動かす施設×ターン", rows("receiver", "run"), comma, False),
        ("　うち銀行の貸しが残る", rows("receiver", "owing"), comma, False),
        ("　うち見込みを超える", rows("receiver", "over1"), comma, False),
        ("　うち見込みの 2 倍を超える（目当て）", rows("receiver", "over2"), comma, False),
        ("　うち差し押さえから 24 ターンを超える", rows("receiver", "old"), comma, False),
        ("　うち入にする前からの元金が、入にして 24 ターンたった後も残る", rows("receiver", "held_late"), comma, False),
        ("清算へ移した施設", flow("firms.receiver_converted"), comma, False),
        ("　うち賃金を払えない月が続いた", flow("firms.receiver_unpaid"), comma, False),
        ("資金計画がそろった次の月に、また未払いが出た（施設×ターン）", flow("receivership.relapsed"), comma, False),
        ("先に償却した額", flow("receivership.written_down"), comma, False),
        ("売れた時・取り壊した時に返らなかった額", lost, comma, False),
        ("銀行の破綻", flow("banks.failed"), comma, False),
        ("解雇", flow("labor.dismissed"), comma, False),
        ("製油所のある島×ターン", rows("refinery", "island_turns"), comma, False),
        ("　うち化学品の品切れ", rows("refinery", "chemicals_short"), comma, False),
        ("　うち燃料の品切れ", rows("refinery", "fuel_short"), comma, False),
        ("製油所の施設×ターン", rows("refinery", "fac_turns"), comma, False),
        ("　うち化学品寄り（切り替えが効いた数）", rows("refinery", "petro"), comma, False),
    ]  # fmt: skip
    count = "・".join(f"{LABELS[a]} {len(c.pairs)}" for a, c in cmps.items())
    text = [
        "# switches-on4: オフのままの 4 つを入にする前の測り",
        "",
        f"切とそろった組（{PAIRS} が全部）: {count}。",
        "",
        "## 世界の様子（組の合計か平均）",
        "",
        *arms_table(runs, world),
        "",
        "## 切り替えが当たる所",
        "",
        *arms_table(runs, parts),
        "",
        "## 途中から入にした後（切 → 途中から全部入。500 ターンの組は 301、300 は 151 ターン目から）",
        "",
        *after_table(runs),
        "",
        held_text(runs),
        "",
        "## 家計の電気: 気候帯ごとの、届いた割合がいちばん下がった月（切 → 家計の電気だけ）",
        "",
        *season_table(runs),
        "",
        "## 製油所: 化学品寄りに替えた島だけの、替えた後の品切れ（切 → 入。線の外）",
        "",
        *switched_table(runs),
        "",
        "## 組ごと（切 / 家計の電気だけ / 管財人だけ / 製油所だけ / 全部入 / 途中から）",
        "",
        *pair_table(runs),
        "",
    ]
    os.makedirs(args.out, exist_ok=True)
    with open(os.path.join(args.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(text))
    with open(os.path.join(args.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump({"lines": judge(cmps)}, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
