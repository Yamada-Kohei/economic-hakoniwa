"""unmet-return-1223 の集計: 切と、貿易の段の直し 2 つ（W-378・W-381）を両方入にした回し（both）を、full の同じ 16 組で並べ、
合格線（tally.json）を判定する。2 つの直しが本当に働いた数・商社と国内の施設の倒産・そのほかは参考に並べる。"""

import argparse
import json
import os
import re
import statistics

NAME = re.compile(r"^unrt-(?P<arm>off|both)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
PAIRS = 16
ARMS = ("off", "both")
PERIODS = {"t1_60": "1〜60", "t61_120": "61〜120", "t121_end": "121〜"}
REGIMES = {"market": "市場経済", "mixed": "混合経済", "planned": "計画経済", "other": "そのほか"}
GROUPS = {"other": "市場・混合", "planned": "計画"}
ENDS = {"facility_bankrupt": "倒産", "facility_closed": "撤退"}
TOP = 16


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
    return f"{100 * a / n:.2f}%" if n else "-"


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
    a, b = values
    return [label, show(a), show(b), times(a, b)]


HEAD = ["切", "2 つとも入", "比"]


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


def broke(s, k=0):
    """商社の倒産（k = 1 は撤退）の数。体制は問わない。"""
    return sum(v[1 + k] for v in (s.get("traders") or {}).values())


def verdicts(d):
    def judge(name, ok, note):
        word = "hold" if len(d.worlds) != PAIRS else "pass" if ok else "fail"
        return {"id": name, "verdict": word, "note": note}

    if not d.worlds:
        return [judge(n, False, "そろった組がない") for n in ("both_collapse", "both_growth", "both_cpi", "both_traders")]
    a, b = (sum(d.collapses(arm, w) for w in d.worlds) for arm in ARMS)
    out = [judge("both_collapse", b <= a + 30, f"切 {a} → 入 {b}（{b - a:+d}）")]
    gdp, pop = (d.sum["both"][k] / d.sum["off"][k] for k in ("real_gdp", "population"))
    out.append(judge("both_growth", gdp >= 0.98 and pop >= 0.98, f"実質 GDP {gdp:.3f} 倍、人口 {pop:.3f} 倍"))
    cpi = statistics.median([d.probe("both", w)["cpi_mean"] / d.probe("off", w)["cpi_mean"] for w in d.worlds])
    out.append(judge("both_cpi", cpi <= 1.05, f"入÷切 の中央値 {cpi:.3f}（{len(d.worlds)} 組）"))
    a, b = d.over(broke)
    limit = max(1.2 * a, a + 18)
    out.append(judge("both_traders", b <= limit, f"切 {a} → 入 {b}（{b - a:+d}。線は {limit:.0f} まで）"))
    return out


def pairs_part(d):
    body = []
    for w in d.worlds:
        p, q = (d.probe(a, w) for a in ARMS)
        cargo = [rows(x["returned"]) or [0] * 5 for x in (p, q)]
        hidden = [rows(x["hidden"]) or [0] * 4 for x in (p, q)]
        grain = [(rows(x["planned"], "grain|") or [0] * 3)[2] / 1000 for x in (p, q)]
        body.append(
            [
                f"{w[0]}-s{w[1]}",
                f"{d.collapses('off', w)} → {d.collapses('both', w)}",
                *(f"{q[k] / p[k]:.3f}" for k in ("real_gdp", "population", "cpi_mean")),
                f"{broke(p)} → {broke(q)}",
                " → ".join(num(x[0]) for x in hidden),
                " → ".join(qty(x) for x in grain),
                " → ".join(qty(x[3] / 1000) for x in cargo),
            ]
        )
    head = ["組", "崩れ", "実質 GDP", "人口", "物価", "商社の倒産", "隠れた不足（島×ターン）"]
    head += ["計画経済の輸入の穀物（売れた量）", "島に戻した荷（売れた量）"]
    out = ["## 組ごと（切 → 入。GDP・人口・物価は切との比）", "", *table(head, body), "崩れの分け", ""]
    kinds = sorted({k for a in ARMS for k in d.counts[a]})
    return out + table(["分け", *HEAD], [pair(k, [d.counts[a].get(k, 0) for a in ARMS]) for k in kinds])


def hidden_part(d):
    """W-378: 計画経済の島の、備えの買いで隠れた不足と輸入。"""
    out = ["## 直し 1（W-378）が働いた所: 計画経済の島", ""]
    body = []
    goods = sorted({k.split("|")[0] for a in ARMS for k in d.sum[a]["hidden"]})
    fields = ((0, "隠れた島×ターン", 1), (1, "うち不足が 0 に見えた数", 1), (2, "隠れた量", 1000))
    for g in goods:
        for k, label, unit in fields:
            got = d.over(lambda s, g=g, k=k, unit=unit: (rows(s["hidden"], f"{g}|") or [0] * 4)[k] / unit)
            body.append(pair(f"{g}: {label}", got, num if unit == 1 else qty))
    out += ["国の備えの買いを引かないと不足が小さく見える所（どちらの腕も同じ物差しで数える。入では、この不足が見える）", ""]
    out += table(["財", *HEAD], body)
    body = []
    for g in ("grain", "coal", "iron_ore", "fuel", "chemicals"):
        for p, label in PERIODS.items():
            got = [d.sum[a]["planned"].get(f"{g}|{p}") or [0] * 3 for a in ARMS]
            body.append(pair(f"{g}（{label}）: 商社の輸入の荷の売れた量", [v[2] / 1000 for v in got], qty))
            shares = [v[1] / v[0] if v[0] else 0.0 for v in got]
            body.append(pair(f"{g}（{label}）: 買いたい量のうち買えなかった割合", shares, lambda v: f"{100 * v:.3f}%"))
    return out + ["輸入の荷と、買えなかった割合", "", *table(["財", *HEAD], body)]


def returned_part(d):
    """W-381: 圏で売れ残って島に戻した輸出の荷。"""
    out = ["## 直し 2（W-381）が働いた所: 島に戻した輸出の荷", ""]
    body = []
    for end, label in (("|傷む", "今夜捨てられる分のある荷"), ("|傷まない", "持ち越せる荷")):
        got = [rows(d.sum[a]["returned"], "", end) or [0] * 5 for a in ARMS]
        for k, name, unit in ((0, "注文の数", 1), (1, "出した量", 1000), (2, "いったん約定した量", 1000), (3, "売れた量", 1000)):
            body.append(pair(f"{label}: {name}", [v[k] / unit for v in got], num if unit == 1 else qty))
        body.append(pair(f"{label}: 約定を取り消された注文の数", [v[4] for v in got]))
        body.append([f"{label}: 出した量のうち売れた割合", *(share(v[3], v[1]) for v in got), ""])
    out += table(["", *HEAD], body)
    body = []
    for r, label in REGIMES.items():
        got = [rows(d.sum[a]["returned_by"], f"{r}|") or [0] * 3 for a in ARMS]
        body.append([label, *(f"{num(v[0])}・{qty(v[1] / 1000)}・{qty(v[2] / 1000)}" for v in got)])
    out += ["体制ごと（注文の数・出した量・売れた量）", "", *table(["体制", *HEAD[:2]], body)]
    goods = sorted({k.split("|")[0] for a in ARMS for k in d.sum[a]["returned"]})
    got = {g: [rows(d.sum[a]["returned"], f"{g}|") or [0] * 5 for a in ARMS] for g in goods}
    top = sorted(goods, key=lambda g: -max(v[1] for v in got[g]))[:TOP]
    body = [[g, *(f"{num(v[0])}・{qty(v[1] / 1000)}・{qty(v[3] / 1000)}" for v in got[g])] for g in top]
    return out + ["財ごと（同じ 3 つ。出した量の多い順）", "", *table(["財", *HEAD[:2]], body)]


def ends_part(d):
    out = ["## 商社と、国内の施設の倒産・撤退", ""]
    body = []
    for r, label in REGIMES.items():
        for p, when in PERIODS.items():
            got = [d.sum[a]["traders"].get(f"{r}|{p}") or [0] * 3 for a in ARMS]
            cells = [f"{v[1]}・{v[2]} / {num(v[0])}（{1000 * v[1] / v[0]:.2f}）" if v[0] else "-" for v in got]
            body.append([f"{label}（{when}）", *cells])
    out += ["商社の 倒産・撤退 / 商社×ターン（千あたりの倒産）", "", *table(["体制", *HEAD[:2]], body)]
    body = []
    for log, word in ENDS.items():
        for side in ("作り手", "買い手", "ほか"):
            got = d.over(lambda s, k=f"{log}|{side}": (s["rivals"].get(k) or [0])[0])
            body.append(pair(f"{word}: {side}", got))
    out += [
        "商社のほかの施設（その前の 24 ターンに、作る財が島に戻した荷として売りに出ていれば作り手、原料が出ていれば買い手）",
        "",
    ]
    out += table(["", *HEAD], body)
    kinds = sorted({k.split("|")[2] for a in ARMS for k in d.sum[a]["ends"]})
    got = {k: [rows(d.sum[a]["ends"], "", f"|{k}") or [0, 0] for a in ARMS] for k in kinds}
    top = sorted(kinds, key=lambda k: (-abs(sum(got[k][1]) - sum(got[k][0])), k))[:TOP]
    body = [[k, *(f"{num(v[0])}・{num(v[1])}" for v in got[k])] for k in top]
    return out + ["施設の種類ごと（倒産・撤退。差の大きい順）", "", *table(["施設", *HEAD[:2]], body)]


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
        out += [f"（2 つの腕がそろった組が {len(d.worlds)} / {PAIRS} なので、判定は保留）", ""]
    out += ["## 線", ""]
    out += table(["線", "判定", "数"], [[r["id"], r["verdict"], r["note"]] for r in result["lines"]])
    if d.worlds:
        for part in (pairs_part, hidden_part, returned_part, ends_part, rest_part):
            out += part(d)
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(out) + "\n")
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
