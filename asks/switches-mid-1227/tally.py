"""switches-mid の集計: 途中から入にする 3 つの腕（製油所だけ mrc・管財人と製油所 mrl・家計の電気と製油所 mhc）を、
switches-on4-1227 の切（off）・途中から 4 つとも入（mid）と full 16 組で並べ、合格線（tally.json。回す前に決めた
11 本と、12-27 13 時台に結果を見る前に足した 7 本）を判定する。off と mid は、同じ版の前の測りから要る所だけ
抜き出した base.json を読む（回し直さない）。

入にする前のターンが切と 1 つでも違う組は、比べられないので数えない（線は hold になる）。

    python3 tally.py --manifest <作業フォルダ>/manifest.json --out <作業フォルダ>/script-out
"""

import argparse
import hashlib
import json
import os
import re
import statistics

RUN = re.compile(r"^so4-(?P<arm>mrc|mrl|mhc)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
HERE = os.path.dirname(os.path.abspath(__file__))
PAIRS = 16
LABELS = {
    "mrc": "製油所だけ",
    "mrl": "管財人＋製油所",
    "mhc": "家計の電気＋製油所",
    "mid": "4 つとも",
}
NEW = ("mrl", "mhc", "mrc")
FEW_LOANS = 20  # 切で、見込みの 2 倍を超えた施設×ターンがこれより少なければ hold
FEW_POWER = 200  # 切で、値段が高くて届かなかった島×層×ターンがこれより少なければ hold
FEW_PETRO = 0.01  # 化学品寄りで動く製油所のある島×ターンが、この割合より少なければ hold
# 入にしてからの区切り: 初め → 終わりの前まで（ターン）
SPANS = {"0": (0, 12), "12": (12, 24), "24": (24, 48), "48": (48, 10**9)}
CHEMICALS, FUEL, PETRO = 1, 2, 3  # refined の列（0 は製油所のある島×ターン）
BACK = 36  # 品切れの始まる前のこのターンの間に、その財の作り手が消えていたかを見る


def load(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def spans(marks, start):
    """製油所の印（島ごとの 1 ターン 1 字。1 = 化学品の品切れ、2 = 燃料の品切れ、4 = 化学品寄りで動く製油所が
    ある、の和）を、入にしてからの区切りごとの [島×ターン, 化学品の品切れ, 燃料の品切れ, 化学品寄り] にする。"""
    out = {k: [0, 0, 0, 0] for k in SPANS}
    for text in marks.values():
        for t, mark in enumerate(text[start - 1 :]):
            if mark == ".":
                continue
            row = next(out[k] for k, (a, b) in SPANS.items() if a <= t < b)
            for i, one in enumerate((1, int(mark) & 1, int(mark) >> 1 & 1, int(mark) >> 2 & 1)):
                row[i] += one
    return out


def head(track, start):
    return hashlib.sha256(json.dumps(track[: start - 1]).encode()).hexdigest()[:16]


def read_runs(man, base):
    """組 → 腕 → {"gate": simulate の出力, "probe": 台本の出力}。前の測りの off・mid と、今度の 3 つの腕。"""
    runs, broken = {}, []
    for row in load(os.path.join(HERE, "base.json")):
        runs.setdefault((row["scenario"], row["seed"]), {})[row["arm"]] = row
    for name, info in sorted(man["runs"].items()):
        m = RUN.match(name)
        if not m:
            continue
        got = {}
        for p in (info.get("artifacts") or {}).values():
            if p.endswith(".so4.json"):
                got["probe"] = load(os.path.join(base, p))
            elif p.endswith(".json"):
                got["gate"] = load(os.path.join(base, p))
        if len(got) != 2:
            continue
        world = runs.setdefault((m["scenario"], int(m["seed"])), {})
        start = got["probe"]["after"]["start"]
        if "off" in world and head(got["probe"]["track"], start) != world["off"]["probe"]["head"]:
            broken.append(name)
            continue
        got["probe"]["refined"] = spans(got["probe"]["refinery_marks"], start)
        world[m["arm"]] = got
    return runs, broken


# --- 1 本の走りから読む値 -----------------------------------------------------------------------


def last_window(run):
    windows = run["gate"]["windows"]
    return windows[max(windows, key=lambda k: int(k) if k.isdigit() else 0)]


def kinds(run):
    return (run["gate"].get("collapse") or {}).get("counts") or {}


def total(run):
    return sum(kinds(run).values())


def later(run, kind=None):
    """入にしたターンより後に始まった崩れ。"""
    start = run["probe"]["after"]["start"]
    found = run["gate"]["collapse"]["found"]
    return [e for e in found if e["first"] >= start and kind in (None, e["kind"])]


def probe(key):
    return lambda run: run["probe"][key]


def rows(part, what):
    """probe の表 part のうち、名前が what の物の和。"""
    mark = what + "|"
    return lambda run: sum(v for k, v in run["probe"][part].items() if k.startswith(mark))


def lost(run):
    return sum(run["probe"]["lost"].values())


def jobless(run):
    return last_window(run)["summary"]["unemployment.mean"]


def goods(run):
    return last_window(run)["measure"]["households.real_goods_per_person"]


def refined(run, column, only=None):
    """入にしてからの、製油所のある島×ターンの数（column は 0、CHEMICALS・FUEL・PETRO）。"""
    return sum(row[column] for k, row in run["probe"]["refined"].items() if only in (None, k))


def rate(run, column, only=None):
    whole = refined(run, 0, only)
    return refined(run, column, only) / whole if whole else None


def priced_out(run):
    """入にした後の、電気の値段が前の形の上限を超え、発電が余っているのに、要る量の 5% も届かなかった
    島×層×ターン。300 ターンの組は、記録の区切りのため、入にする前の 30 ターン（121〜150）も入る（どの腕も同じ数）。"""
    end = "|t301_end" if run["probe"]["after"]["start"] == 301 else "|t121_300"
    cliff, saved = (run["probe"]["power"][k] for k in ("cliff", "saved"))
    return sum(v for k, v in cliff.items() if k.endswith(end)) - sum(
        v for k, v in saved.items() if k.endswith(end)
    )


def after(name, n):
    """入にするターンから n ターンの、name の和。"""

    def value(run):
        part = run["probe"]["after"]
        end = part["start"] + n
        return sum(r.get(name, 0) for r in part["win"] if part["start"] <= r["t"] < end)

    return value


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

    def gap(self, column, only=None):
        """製油所のある島の品切れの率の、世界ごとの差（入 − 切）の中央値（ポイント）と、比べた世界の数。"""
        both = [
            (rate(a, column, only), rate(b, column, only))
            for a, b in zip(self.off, self.on, strict=True)
        ]
        got = [100 * (b - a) for a, b in both if a is not None and b is not None]
        return (statistics.median(got) if got else 0.0), len(got)

    def refinery(self):
        """製油所の入る腕の 2 本（switches-on4-1227 の製油所だけの腕の線を、入にした後だけで見る）。"""
        whole = self.sums(lambda r: refined(r, 0))[1]
        used = self.sums(lambda r: refined(r, PETRO))[1]
        out = []
        for name, label, column in (("chemicals", "化学品", CHEMICALS), ("fuel", "燃料", FUEL)):
            gap, n = self.gap(column)
            note = f"{label}の品切れの率の差の中央値 {gap:+.2f} ポイント（{n} の世界）"
            note += f"、化学品寄りで動く製油所のある島×ターン {used:,} / {whole:,}"
            out.append(self.line(name, gap <= 2, note, few=used < FEW_PETRO * whole or not used))
        return out

    def world(self):
        """どの腕にも共通の 3 本（switches-on4-1227 の途中から全部入と同じ線）。"""
        gdp, pop = (self.sums(probe(k)) for k in ("real_gdp", "population"))
        gdp, pop = (b / a if a else 0.0 for a, b in (gdp, pop))
        cpi = self.ratios(probe("cpi_mean"))
        cpi = statistics.median(cpi) if cpi else float("inf")
        growth = f"実質 GDP {gdp:.3f} 倍・人口 {pop:.3f} 倍"
        return [
            self.more("collapse", total, 15),
            self.line("growth", gdp >= 0.98 and pop >= 0.98, growth),
            self.line("cpi", cpi <= 1.05, f"中央値 {cpi:.3f}"),
        ]


def judge(cmps):
    out = [line for arm in NEW for line in cmps[arm].world()]
    rl = cmps["mrl"]
    a, b = rl.sums(rows("receiver", "over2_late"))
    a1, b1 = rl.sums(rows("receiver", "over1_late"))
    c, d = rl.sums(lost)
    note = f"{a:,} → {b:,}（見込みを超えた分は {a1:,} → {b1:,}、返らなかった額は {c:,} → {d:,}）"
    out.append(rl.line("target", b <= 0.1 * a, note, few=a < FEW_LOANS))
    out.append(rl.more("banks", after("banks.failed", 40), 2))
    out += [line for arm in NEW for line in cmps[arm].refinery()]
    hc = cmps["mhc"]
    a, b = hc.sums(priced_out)
    out.append(hc.line("target", b <= 0.1 * a, f"{a:,} → {b:,}", few=a < FEW_POWER))
    return out


# --- 表 -----------------------------------------------------------------------------------------


def table(head_, body):
    cells = [f"| {' | '.join(head_)} |", "|" + "---|" * len(head_)]
    return [*cells, *(f"| {' | '.join(str(c) for c in row)} |" for row in body)]


def whole_runs(runs):
    return [r for r in runs.values() if all(a in r for a in ("off", *LABELS))]


def arms_table(runs):
    whole = whole_runs(runs)
    names = sorted({k for r in whole for run in r.values() for k in kinds(run) if kinds(run)[k]})
    comma = "{:,.0f}"
    items = [
        ("崩れの合計", total, comma, False),
        *((f"　{k}", lambda r, k=k: kinds(r).get(k, 0), comma, False) for k in names),
        ("入にした後に始まった崩れ", lambda r: len(later(r)), comma, False),
        ("　その長さの合計（ターン）", lambda r: sum(e["turns"] for e in later(r)), comma, False),
        ("実質 GDP（最後の 50 ターン平均）", probe("real_gdp"), "{:.4g}", False),
        ("人口（最後）", probe("population"), comma, False),
        ("飢えで亡くなった人", probe("starved"), comma, False),
        ("失業率の平均", jobless, "{:.4f}", True),
        ("1 人あたりの実質の物の消費の平均", goods, "{:.1f}", True),
        ("商社の数（最後のターン）", lambda r: r["probe"]["track"][-1][5], comma, False),
        ("海運業の数（同じ）", lambda r: r["probe"]["track"][-1][6], comma, False),
        ("船の数（同じ）", lambda r: r["probe"]["track"][-1][7], comma, False),
        ("清算へ移した施設", rows("flows", "firms.receiver_converted"), comma, False),
        ("売れた時・取り壊した時に返らなかった額", lost, comma, False),
        ("銀行の破綻", rows("flows", "banks.failed"), comma, False),
    ]
    body = []
    for label, value, form, mean in items:
        cells = []
        for a in ("off", *LABELS):
            got = [value(r[a]) for r in whole]
            cells.append(form.format(sum(got) / max(1, len(got)) if mean else sum(got)))
        body.append([label, *cells])
    return table([f"（{len(whole)} 組）", "切", *LABELS.values()], body)


def effect_text(runs):
    """製油所を入にした 4 つの腕（2 × 2）から、管財人と家計の電気のそれぞれの効きを見る。"""
    whole = whole_runs(runs)
    out = []
    for label, value in (
        ("崩れの合計", total),
        ("入にした後に始まった崩れの長さの合計（ターン）", lambda r: sum(e["turns"] for e in later(r))),
    ):
        s = {a: sum(value(r[a]) for r in whole) for a in LABELS}
        rl = ((s["mrl"] - s["mrc"]) + (s["mid"] - s["mhc"])) / 2
        hc = ((s["mhc"] - s["mrc"]) + (s["mid"] - s["mrl"])) / 2
        out.append(f"- {label}: 管財人を足すと {rl:+,.1f}、家計の電気を足すと {hc:+,.1f}")
    return out


def match_table(runs):
    """入にした後に始まった崩れを、同じ島・同じ種類・同じ財で切と突き合わせる。"""

    def keys(run):
        return {(e["kind"], e["island"], tuple(e["what"])) for e in later(run)}

    body = []
    for arm, label in LABELS.items():
        both = a_only = b_only = 0
        for r in runs.values():
            if "off" in r and arm in r:
                a, b = keys(r["off"]), keys(r[arm])
                both, a_only, b_only = both + len(a & b), a_only + len(a - b), b_only + len(b - a)
        body.append([label, both, a_only, b_only])
    return table(["腕", "両方で起きた", "切だけ", "入だけ"], body)


def gone_table(runs):
    """入にした後に始まった品切れのうち、始まる前の BACK ターンに、島のその財の作り手が消えていた数。"""
    body = []
    for arm in ("mrc", "mrl", "mhc"):
        n = lost_maker = wound = 0
        for r in runs.values():
            if arm not in r:
                continue
            gone = {}
            for t, island, mark, _, made in r[arm]["probe"].get("gone", []):
                for good in made.split("+"):
                    gone.setdefault((island, good), []).append((t, mark))
            for e in later(r[arm], "stockout"):
                for good in e["what"]:
                    n += 1
                    marks = [
                        m
                        for t, m in gone.get((e["island"], good), [])
                        if e["first"] - BACK <= t <= e["first"] + 1
                    ]
                    lost_maker += bool(marks)
                    wound += any(m in ("c", "xh", "xr") for m in marks)
        body.append([LABELS[arm], n, lost_maker, wound])
    head_ = ["腕", "品切れ（財ごと）", f"前の {BACK} ターンに作り手が消えた", "うち清算・取り壊し"]
    return table(head_, body)


def wave_table(cmps):
    """製油所の作り方の切り替えが固まって、品切れの波を起こしていないか（入にしてからの区切りごと）。"""
    body = []
    for key, (a, b) in SPANS.items():
        for arm, label in LABELS.items():
            cmp = cmps[arm]
            whole, used = (cmp.sums(lambda r, i=i: refined(r, i, key))[1] for i in (0, PETRO))
            body.append(
                [
                    f"{a + 1}〜{b if b < 10**9 else ''}",
                    label,
                    f"{100 * used / whole:.1f}%" if whole else "-",
                    f"{cmp.gap(CHEMICALS, key)[0]:+.2f}",
                    f"{cmp.gap(FUEL, key)[0]:+.2f}",
                ]
            )
    head_ = ["入にしてからのターン", "腕", "化学品寄りで動く製油所のある島"]
    return table([*head_, "化学品の品切れの率の差（中央値、ポイント）", "燃料"], body)


def pair_table(runs):
    arms = ("off", *LABELS)
    body = []
    for (scenario, seed), got in sorted(runs.items()):

        def seq(value, got=got):
            return " / ".join(value(got[a]) if a in got else "-" for a in arms)

        body.append(
            [
                f"{scenario} 種 {seed}",
                seq(lambda r: str(total(r))),
                seq(lambda r: str(kinds(r).get("no_trade", 0))),
                seq(lambda r: str(sum(e["turns"] for e in later(r)))),
                seq(lambda r: f"{r['probe']['real_gdp']:.4g}"),
                seq(lambda r: f"{jobless(r):.3f}"),
                seq(lambda r: f"{goods(r):.0f}"),
            ]
        )
    head_ = ["組", "崩れ", "取引の途絶え", "後に始まった長さ", "実質 GDP", "失業率", "物の消費"]
    return table(head_, body)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    man = load(args.manifest)
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(args.manifest))
    runs, broken = read_runs(man, base)
    cmps = {arm: Compare(runs, arm) for arm in LABELS}
    count = "・".join(f"{LABELS[a]} {len(c.pairs)}" for a, c in cmps.items())
    text = [
        "# switches-mid: 途中から入にする形の見分け",
        "",
        f"切とそろった組（{PAIRS} が全部）: {count}。",
        f"入にする前が切と違うので外した走り: {'・'.join(broken) or 'なし'}。",
        "",
        "## 世界の様子（組の合計か平均。切と「4 つとも」は switches-on4-1227 の物）",
        "",
        *arms_table(runs),
        "",
        "## 足した切り替えごとの効き（どの腕も製油所は入。線にはしない）",
        "",
        *effect_text(runs),
        "",
        "## 入にした後に始まった崩れの、切との突き合わせ",
        "",
        *match_table(runs),
        "",
        "## 入にした後に始まった品切れと、作り手",
        "",
        *gone_table(runs),
        "",
        "## 製油所の作り方の切り替えの波",
        "",
        *wave_table(cmps),
        "",
        "## 組ごと（切 / 製油所だけ / 管財人＋製油所 / 家計の電気＋製油所 / 4 つとも）",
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
