"""plan-spare-1227 の集計: 切と入（trade.plan_sees_spare、FX-114、台帳 W-363）を full の同じ 16 組で並べ、合格線（tally.json）を
判定する。工場の数と動き・石油燃料の買えた割合・商社の倒産・そのほかは参考に並べる。"""

import argparse
import json
import os
import re
import statistics

NAME = re.compile(r"^sp1-(?P<arm>off|on)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
PAIRS = 16
ARMS = ("off", "on")
PERIODS = {"t1_60": "1〜60", "t61_120": "61〜120", "t121_end": "121〜"}
REGIMES = {"market": "市場経済", "mixed": "混合経済", "planned": "計画経済", "other": "そのほか"}
GROUPS = {"other": "市場・混合", "planned": "計画"}
SELLERS = {"merchant": "海外の商人", "state": "国営の井戸", "private": "民営の井戸", "trader": "商社", "warehouse": "国の倉庫"}
AT_LINE = "48"
TOP = 16
HEAD = ["切", "入", "比"]


def merge(acc, part):
    """欄ごとに足す（数はそのまま、並びは同じ位置どうし、入れ子は中へ）。"""
    for k, v in part.items():
        if isinstance(v, dict):
            merge(acc.setdefault(k, {}), v)
        elif isinstance(v, list):
            acc[k] = [a + b for a, b in zip(acc[k], v, strict=True)] if k in acc else list(v)
        elif isinstance(v, (int, float)):
            acc[k] = acc.get(k, 0) + v


def rows(d, prefix="", suffix=""):
    """当てはまる並びを欄ごとに足す。"""
    acc = None
    for k, v in (d or {}).items():
        if k.startswith(prefix) and k.endswith(suffix):
            acc = [a + b for a, b in zip(acc, v, strict=True)] if acc else list(v)
    return acc


def num(x):
    return f"{x:,.0f}"


def qty(x):
    """量（1 の単位）。小さい量は小数まで見せる。"""
    return f"{x:,.1f}" if abs(x) < 100 else num(x)


def share(a, n):
    return f"{100 * a / n:.1f}%" if n else "-"


def times(a, b):
    return f"{b / a:.3f}" if a else "-"


def table(head, body):
    """表。どちらの腕も 0 の行は省き、欄の中の縦棒は「・」に替える。"""
    body = [row for row in body if any(re.search(r"[1-9]", str(c)) for c in row[1:])]
    if not body:
        return ["（なし）", ""]
    out = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    return out + ["| " + " | ".join(str(c).replace("|", "・") for c in row) + " |" for row in body] + [""]


def pair(label, values, show=num):
    """切と入の値と、入 ÷ 切 の比。"""
    return [label, *map(show, values), times(*values)]


class Data:
    def __init__(self, manifest):
        with open(manifest, encoding="utf-8") as fh:
            man = json.load(fh)
        base = man.get("work_dir") or os.path.dirname(os.path.abspath(manifest))
        self.runs = {}
        for name, info in sorted(man["runs"].items()):
            m = NAME.match(name)
            if not m:
                continue
            got = {}
            for p in info.get("artifacts", {}).values():
                part = "probe" if p.endswith(".probe.json") else "summary" if p.endswith(".json") else ""
                if part:
                    with open(os.path.join(base, p), encoding="utf-8") as fh:
                        got[part] = json.load(fh)
            if len(got) == 2:
                self.runs[m["arm"], m["scenario"], int(m["seed"])] = got
        worlds = sorted({k[1:] for k in self.runs})
        self.worlds = [w for w in worlds if all((a, *w) in self.runs for a in ARMS)]
        self.sum = {a: {} for a in ARMS}
        self.counts = {a: {} for a in ARMS}
        for a in ARMS:
            for w in self.worlds:
                merge(self.sum[a], self.probe(a, w))
                merge(self.counts[a], (self.runs[a, *w]["summary"].get("collapse") or {}).get("counts") or {})

    def probe(self, arm, world):
        return self.runs[arm, *world]["probe"]

    def collapses(self, arm, world):
        found = self.runs[arm, *world]["summary"].get("collapse") or {}
        return sum((found.get("counts") or {}).values())

    def over(self, get):
        return [get(self.sum[a]) for a in ARMS]


def broke(s):
    """商社の倒産の数。体制は問わない。"""
    return sum(v[1] for v in (s.get("traders") or {}).values())


def plants(s, turn, kind):
    return sum((s.get("plants") or {}).get(turn, {}).get(kind) or [0, 0])


def verdicts(d):
    def judge(name, ok, note):
        word = "hold" if len(d.worlds) != PAIRS else "pass" if ok else "fail"
        return {"id": name, "verdict": word, "note": note}

    if not d.worlds:
        return [judge(n, False, "そろった組がない") for n in ("collapse", "growth", "cpi", "traders", "refinery")]
    out = []
    a, b = (sum(d.collapses(x, w) for w in d.worlds) for x in ARMS)
    out.append(judge("collapse", b <= a + 30, f"切 {a} → 入 {b}（{b - a:+d}）"))
    gdp, pop = (d.sum["on"][k] / d.sum["off"][k] for k in ("real_gdp", "population"))
    out.append(judge("growth", gdp >= 0.98 and pop >= 0.98, f"実質 GDP {gdp:.3f} 倍、人口 {pop:.3f} 倍"))
    cpi = statistics.median([d.probe("on", w)["cpi_mean"] / d.probe("off", w)["cpi_mean"] for w in d.worlds])
    out.append(judge("cpi", cpi <= 1.05, f"入÷切 の中央値 {cpi:.3f}（{len(d.worlds)} 組）"))
    a, b = d.over(broke)
    limit = max(1.2 * a, a + 18)
    out.append(judge("traders", b <= limit, f"切 {a} → 入 {b}（{b - a:+d}。線は {limit:.0f} まで）"))
    a, b = d.over(lambda s: plants(s, AT_LINE, "refinery"))
    out.append(judge("refinery", a > 0 and b >= 1.2 * a, f"切 {a} → 入 {b}（{times(a, b)} 倍。線は 1.2 倍以上）"))
    if not a:
        out[-1]["verdict"] = "hold"
    return out


def pairs_part(d):
    body = []
    for w in d.worlds:
        got = [d.probe(a, w) for a in ARMS]
        arrow = lambda xs: " → ".join(num(x) for x in xs)
        body.append(
            [
                f"{w[0]}-s{w[1]}",
                arrow([d.collapses(a, w) for a in ARMS]),
                *(f"{got[1][k] / got[0][k]:.3f}" for k in ("real_gdp", "population", "cpi_mean")),
                arrow([broke(x) for x in got]),
                *(arrow([plants(x, t, "refinery") for x in got]) for t in ("36", "48", "72", "120")),
            ]
        )
    head = ["組", "崩れ", "実質 GDP", "人口", "物価", "商社の倒産", "製油所 T36", "T48", "T72", "T120"]
    out = ["## 組ごと（切 → 入。GDP・人口・物価は入 ÷ 切）", "", *table(head, body), "崩れの分け", ""]
    kinds = sorted({k for a in ARMS for k in d.counts[a]})
    return out + table(["分け", *HEAD], [pair(k, [d.counts[a].get(k, 0) for a in ARMS]) for k in kinds])


def plants_part(d):
    out = ["## 直しが働いた所: 工場の数と動き", ""]
    turns = sorted({t for a in ARMS for t in d.sum[a]["plants"]}, key=int)
    kinds = sorted({k for a in ARMS for t in turns for k in d.sum[a]["plants"].get(t, {})})
    body = [
        [k, *(" → ".join(num(v) for v in d.over(lambda s, t=t, k=k: plants(s, t, k))) for t in turns)] for k in kinds
    ]
    out += ["建っている数（切 → 入。組の数はターンが進むと減る: 300 ターンの組は T300 まで）", ""]
    out += table(["施設", *(f"T{t}" for t in turns)], body)
    body = []
    for k in kinds:
        for p, label in PERIODS.items():
            got = [d.sum[a]["rate"].get(f"{k}|{p}") or [0] * 3 for a in ARMS]
            body.append(
                [f"{k}（{label}）", *(f"{num(v[0])}・{share(v[1], v[0])}・{share(v[2], v[0])}" for v in got)]
            )
    out += ["施設×ターン・稼働率の平均・止まっている割合（稼働率 5% 未満）", "", *table(["施設", "切", "入"], body)]
    body = []
    for p, label in PERIODS.items():
        got = [d.sum[a]["fuel"].get(p) or [0, 0, 0, 0] for a in ARMS]
        body.append([f"石油燃料の買えなかった割合（{label}）", *(share(v[1], v[0]) for v in got)])
        body.append([f"石油燃料の値段 ÷ 初めの値段（{label}）", *(f"{v[2] / v[3]:.3f}" if v[3] else "-" for v in got)])
    out += table(["", "切", "入"], body)
    body = []
    for g, name in SELLERS.items():
        for p, label in PERIODS.items():
            body.append(pair(f"{name}（{label}）", [(d.sum[a]["crude"].get(f"{g}|{p}") or [0, 0])[1] / 1000 for a in ARMS], qty))
    out += ["原油の売れた量（売り手ごと）", "", *table(["", *HEAD], body)]
    body = []
    for key in sorted(d.sum["on"]["spare"], key=lambda k: -d.sum["on"]["spare"][k][0]):
        good, p = key.split("|")
        v = d.sum["on"]["spare"][key]
        body.append([f"{good}（{PERIODS[p]}）", num(v[0]), num(v[1])])
    head = ["財", "余っている財と書かれた島×ターン", "うち、それでしか手に入らないと見る分"]
    return out + ["入で、余っている財と書かれた所", "", *table(head, body)]


def ends_part(d):
    body = []
    for r, label in REGIMES.items():
        for p, when in PERIODS.items():
            got = [d.sum[a]["traders"].get(f"{r}|{p}") or [0] * 3 for a in ARMS]
            cells = [f"{v[1]}・{v[2]} / {num(v[0])}（{1000 * v[1] / v[0]:.2f}）" if v[0] else "-" for v in got]
            body.append([f"{label}（{when}）", *cells])
    out = ["## 倒産・撤退", "", "商社の 倒産・撤退 / 商社×ターン（千あたりの倒産）", ""]
    out += table(["体制", "切", "入"], body)
    kinds = sorted({k.split("|")[2] for a in ARMS for k in d.sum[a]["ends"]})
    got = {k: [rows(d.sum[a]["ends"], "", f"|{k}") or [0, 0] for a in ARMS] for k in kinds}
    top = sorted(kinds, key=lambda k: (-abs(sum(got[k][1]) - sum(got[k][0])), k))[:TOP]
    body = [[k, *(f"{num(v[0])}・{num(v[1])}" for v in got[k])] for k in top]
    return out + ["施設の種類ごと（倒産・撤退。差の大きい順）", "", *table(["施設", "切", "入"], body)]


def rest_part(d):
    out = ["## そのほか（参考）", ""]
    body = []
    for cat in sorted({k.split("|")[0] for a in ARMS for k in d.sum[a].get("unmet_n", {})}):
        for grp, name in GROUPS.items():
            got = []
            for a in ARMS:
                s = d.sum[a]
                cells = sum(v for k, v in s["unmet_n"].items() if k.startswith(f"{cat}|{grp}|"))
                whole = sum(v for k, v in s["unmet_sum"].items() if k.startswith(f"{cat}|{grp}|"))
                got.append(whole / cells if cells else 0.0)
            body.append(pair(f"買えなかった割合: {cat}（{name}）", got, lambda v: f"{100 * v:.2f}%"))
    names = (
        ("shortage", "電気の不足の平均"),
        ("blackout", "不足 5% 以上の島×ターンの割合"),
        ("unemployment", "失業率の平均"),
        ("food_short", "食料が足りない島×ターンの割合"),
    )
    for field, label in names:
        for grp, name in GROUPS.items():
            got = []
            for a in ARMS:
                cells = sum(v for k, v in d.sum[a]["island_turns"].items() if k.startswith(f"{grp}|"))
                whole = sum(v for k, v in d.sum[a][field].items() if k.startswith(f"{grp}|"))
                got.append(whole / cells if cells else 0.0)
            body.append(pair(f"{label}（{name}）", got, lambda v: f"{v:.4f}"))
    for field, label in (("real_output", "実質の産出"), ("real_gdp_by", "実質 GDP の和")):
        for grp, name in GROUPS.items():
            got = d.over(lambda s, f=field, g=grp: sum(v for k, v in s[f].items() if k.startswith(f"{g}|")))
            body.append(pair(f"{label}（{name}）", got))
    body.append(pair("飢えで亡くなった人", d.over(lambda s: s.get("starved", 0))))
    out += table(["", *HEAD], body)
    goods = sorted({k.split("|")[1] for a in ARMS for k in d.sum[a]["real_output_goods"]})
    got = {g: [sum(v for k, v in d.sum[a]["real_output_goods"].items() if k.split("|")[1] == g) for a in ARMS] for g in goods}
    top = sorted(goods, key=lambda g: -abs(got[g][1] - got[g][0]))[:TOP]
    out += ["財ごとの実質の産出（差の大きい順）", "", *table(["財", *HEAD], [pair(g, got[g]) for g in top])]
    ends = {a: [d.probe(a, w).get("price_end") or {} for w in d.worlds] for a in ARMS}
    goods = sorted({g for a in ARMS for one in ends[a] for g in one})
    body = [pair(g, [statistics.median([one.get(g, 0) for one in ends[a]]) for a in ARMS], lambda v: f"{v:.3f}") for g in goods]
    out += ["最後の値段 ÷ 初めの値段（市場経済・混合経済の島の中央値の、組の中央値）", ""]
    return out + table(["財", *HEAD], body)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    d = Data(a.manifest)
    result = {"lines": verdicts(d)}
    out = []
    if len(d.worlds) != PAIRS:
        out += [f"（切と入がそろった組が {len(d.worlds)} / {PAIRS} なので、判定は保留）", ""]
    out += ["## 線", ""]
    out += table(["線", "判定", "数"], [[r["id"], r["verdict"], r["note"]] for r in result["lines"]])
    if d.worlds:
        for part in (pairs_part, plants_part, ends_part, rest_part):
            out += part(d)
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(out) + "\n")
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
