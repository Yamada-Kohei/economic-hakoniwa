"""clgr-flow-1223 の集計: 切・cl（値引きの線）・gr（段階）・all（3 つ全部）の 4 つを、full の同じ 16 組で並べ、
合格線（tally.json）を判定する。切は 3 つの比べで共用する。崩れの内わけ・値引き・倒産と撤退（売り手か買い手か）・段階の
施設・電気・自動車までの道すじ・買えなかった割合・実質の産出は参考に並べる。"""

import argparse
import json
import os
import re
import statistics

NAME = re.compile(r"^clgr-(?P<arm>off|cl|gr|all)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
PAIRS = 16
ARMS = ("off", "cl", "gr", "all")
SHORT = {"off": "切", "cl": "cl 値引きの線", "gr": "gr 段階", "all": "all 3 つ全部"}
PERIODS = ("t1_60", "t61_120", "t121_end")
PERIOD_LABELS = {"t1_60": "1〜60", "t61_120": "61〜120", "t121_end": "121〜"}
LATE = "t121_end"
GROUPS = {"planned": "計画経済", "other": "市場経済・混合経済"}
KINDS = {"farm": "農場", "ranch": "牧場", "fishing_port": "漁港", "lumber_camp": "林業場"}
PRIMARY = ("ranch", "fishing_port", "lumber_camp")
WATCH = {"automobile": "自動車", "auto_parts": "自動車部品", "machinery": "機械", "steel": "鋼鉄"}
SIDES = {
    "seller": "値引きを出した売り手",
    "buyer": "値引きの品を原料に買う側",
    "both": "両方",
    "neither": "どちらでもない",
    "unknown": "分からない",
}
LAYERS = {"owners": "資本家", "engineers": "技術者", "general": "一般"}
ZONES = {"tropical": "熱帯", "temperate": "温帯", "cold": "寒帯"}
UNMET = {
    "food": "家計の食料",
    "hh_other": "家計のほかの物",
    "inputs": "工場の原料",
    "build": "工事の資材",
    "repair": "設備の修理",
}
SKIP = ("args", "arm", "price_end", "series", "cpi_mean")


def merge(into, more):
    """数は足し、並びは欄ごとに足し、入れ子は中へ入る。"""
    for k, v in more.items():
        if k in SKIP:
            continue
        if isinstance(v, dict):
            merge(into.setdefault(k, {}), v)
        elif isinstance(v, list):
            row = into.setdefault(k, [0] * len(v))
            for i, n in enumerate(v):
                row[i] += n
        elif isinstance(v, (int, float)):
            into[k] = into.get(k, 0) + v


def total(d, prefix="", suffix=""):
    return sum(v for k, v in (d or {}).items() if k.startswith(prefix) and k.endswith(suffix))


def rows(d, prefix="", suffix=""):
    """当てはまる並びを欄ごとに足す。"""
    acc = None
    for k, v in (d or {}).items():
        if k.startswith(prefix) and k.endswith(suffix):
            acc = [a + b for a, b in zip(acc, v, strict=True)] if acc else list(v)
    return acc


def num(x):
    return f"{x:,.0f}"


def times(a, b):
    return f"{b / a:.3f}" if a else "-"


def share(a, n):
    return f"{100 * a / n:.2f}%" if n else "-"


def empty(cell):
    """数が 1 つも無い（0 だけの）欄か。"""
    return not re.search(r"[1-9]", str(cell))


def table(head, body):
    """表。どの腕も 0 の行は省き、欄の中の縦棒は「・」に替える。"""
    body = [row for row in body if not all(empty(c) for c in row[1:])]
    if not body:
        return ["（なし）", ""]
    out = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    return out + ["| " + " | ".join(str(c).replace("|", "・") for c in row) + " |" for row in body] + [""]


def four(label, values, show=num):
    """切と 3 つの腕の値に、切との比を付けた 1 行。"""
    base = values[0]
    cells = [show(base)]
    for v in values[1:]:
        cells.append(f"{show(v)}（{times(base, v)}）" if base else show(v))
    return [label, *cells]


HEAD4 = [SHORT[a] for a in ARMS]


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
        # 4 つの腕がそろった組だけを合計に入れる（切を共用するので、どの比べも同じ組で見る）
        self.worlds = [w for w in worlds if all((a, *w) in self.runs for a in ARMS)]
        self.sum = {a: {} for a in ARMS}
        self.counts = {a: {} for a in ARMS}
        self.goods = {a: {} for a in ARMS}
        self.price_end = {a: {} for a in ARMS}
        for a in ARMS:
            for w in self.worlds:
                run = self.runs[a, *w]
                merge(self.sum[a], run["probe"])
                for g, v in (run["probe"].get("price_end") or {}).items():
                    self.price_end[a].setdefault(g, []).append(v)
                found = run["summary"].get("collapse") or {}
                merge(self.counts[a], found.get("counts") or {})
                for one in found.get("found") or []:
                    for g in one.get("what") or ["-"]:
                        key = f"{one['kind']}|{g}"
                        self.goods[a][key] = self.goods[a].get(key, 0) + 1

    def one(self, arm, world, key):
        return self.runs[arm, *world]["probe"].get(key, 0)

    def collapse(self, arm, world=None):
        if world is None:
            return sum(self.counts[arm].values())
        return sum((self.runs[arm, *world]["summary"].get("collapse") or {}).get("counts", {}).values())

    def cpi(self, arm):
        found = [
            self.one(arm, w, "cpi_mean") / self.one("off", w, "cpi_mean")
            for w in self.worlds
            if self.one("off", w, "cpi_mean")
        ]
        return statistics.median(found) if found else 0.0

    def over(self, fn):
        return [fn(self.sum[a]) for a in ARMS]


def spells(s, least="24"):
    return sum(v.get(least, 0) for v in (s.get("spells") or {}).values())


def ends(s, k=None):
    """倒産・撤退の数（k は 0 が倒産、1 が撤退、None は両方）。"""
    return sum(sum(v) if k is None else v[k] for v in (s.get("ends") or {}).values())


def per_hand(s, period=LATE):
    """3 施設の働き手 1 人あたりの産出（初めの値段で数えた額 ÷ 雇った働き手）。"""
    value = sum(total(s.get("output_value"), f"{k}|", f"|{period}") for k in PRIMARY)
    hands = sum(total(s.get("workers"), f"{k}|", f"|{period}") for k in PRIMARY)
    return value / hands if hands else 0.0


def shortage(s, period=LATE):
    cells = total(s.get("island_turns"), "", f"|{period}")
    return total(s.get("shortage"), "", f"|{period}") / cells if cells else 0.0


def verdicts(d):
    whole = len(d.worlds) == PAIRS
    off = d.sum["off"]
    out = []

    def add(name, ok, note):
        out.append({"id": name, "verdict": "hold" if not whole else ("pass" if ok else "fail"), "note": note})

    def common(arm):
        s = d.sum[arm]
        a, b = d.collapse("off"), d.collapse(arm)
        add(f"{arm}_collapse", b <= a + 30, f"切 {a} → {arm} {b}（{b - a:+d}）")
        gdp = s.get("real_gdp", 0) / off["real_gdp"] if off.get("real_gdp") else 0.0
        pop = s.get("population", 0) / off["population"] if off.get("population") else 0.0
        add(f"{arm}_growth", gdp >= 0.98 and pop >= 0.98, f"実質 GDP {gdp:.3f} 倍、人口 {pop:.3f} 倍")
        mid = d.cpi(arm)
        add(f"{arm}_cpi", 0 < mid <= 1.05, f"{arm}÷切 の中央値 {mid:.3f}（{len(d.worlds)} 組）")

    a, b = spells(off), spells(d.sum["cl"])
    add("cl_spells", a > 0 and b <= 0.5 * a, f"切 {a:,} → cl {b:,}（{times(a, b)} 倍）")
    common("cl")
    a, b = ends(off), ends(d.sum["cl"])
    parts = "、".join(
        f"{label} {ends(off, k):,} → {ends(d.sum['cl'], k):,}" for k, label in enumerate(("倒産", "撤退"))
    )
    add("cl_ends", a > 0 and b <= 1.05 * a, f"切 {a:,} → cl {b:,}（{times(a, b)} 倍。{parts}）")
    a, b = per_hand(off), per_hand(d.sum["gr"])
    add("gr_per_hand", a > 0 and b >= 1.1 * a, f"切 {a:,.0f} → gr {b:,.0f}（{times(a, b)} 倍）")
    common("gr")
    common("all")
    a, b = shortage(off), shortage(d.sum["all"])
    add("all_shortage", b <= a + 0.01, f"切 {a:.4f} → all {b:.4f}（{b - a:+.4f}）")
    return out


def pairs_part(d):
    out = ["## 組ごと（切 → cl → gr → all）", ""]
    body = []
    for w in d.worlds:
        row = [f"{w[0]}-s{w[1]}"]
        row.append(" → ".join(str(d.collapse(a, w)) for a in ARMS))
        gdp = d.one("off", w, "real_gdp")
        pop = d.one("off", w, "population")
        cpi = d.one("off", w, "cpi_mean")
        row.append(" → ".join([num(gdp), *(times(gdp, d.one(a, w, "real_gdp")) for a in ARMS[1:])]))
        row.append(" → ".join([num(pop), *(times(pop, d.one(a, w, "population")) for a in ARMS[1:])]))
        row.append(" → ".join([f"{cpi:.1f}", *(times(cpi, d.one(a, w, "cpi_mean")) for a in ARMS[1:])]))
        probe = [d.runs[a, *w]["probe"] for a in ARMS]
        row.append(" → ".join(str(spells(p)) for p in probe))
        row.append(" → ".join(num(ends(p)) for p in probe))
        row.append(" → ".join(num(per_hand(p)) for p in probe))
        row.append(" → ".join(f"{shortage(p):.3f}" for p in probe))
        body.append(row)
    head = ["組", "崩れ", "実質 GDP（切との比）", "人口（切との比）", "物価指数（切との比）"]
    head += ["24 ターン以上の値引き", "倒産＋撤退", "3 施設の 1 人あたり（121〜）", "電気の不足（121〜）"]
    return out + table(head, body)


def collapse_part(d):
    out = ["## 崩れの内わけ", ""]
    names = sorted({k for a in ARMS for k in d.counts[a]})
    body = [four(k, [d.counts[a].get(k, 0) for a in ARMS]) for k in names if any(d.counts[a].get(k) for a in ARMS)]
    out += table(["分け", *HEAD4], body)
    keys = {k for a in ARMS for k in d.goods[a]}
    gap = {k: max(abs(d.goods[a].get(k, 0) - d.goods["off"].get(k, 0)) for a in ARMS[1:]) for k in keys}
    top = sorted(keys, key=lambda k: (-gap[k], k))[:20]
    out += ["差の大きい財（1 件に財がいくつかあれば、それぞれ 1 と数える）", ""]
    return out + table(["分け・財", *HEAD4], [four(k, [d.goods[a].get(k, 0) for a in ARMS]) for k in top])


def sales_part(d):
    out = ["## 値引きの売りと、倒産・撤退", ""]
    names = (
        "値引きを出した施設×財×ターン",
        "うち今の売れ行きなら線の内",
        "2 回目に売れた数",
        "うち変動費より安かった数",
        "損の合計",
        "うち今の売れ行きなら線の内の損",
        "2 回目の売上",
    )
    books = [rows(d.sum[a].get("books")) or [0] * 7 for a in ARMS]
    body = [four(name, [b[k] for b in books]) for k, name in enumerate(names)]
    body += [
        four(f"続けて {n} ターン以上の値引き", d.over(lambda s, n=n: spells(s, n)))
        for n in ("3", "6", "12", "24", "50", "100")
    ]
    out += table(["", *HEAD4], body)
    body = []
    for k, label in enumerate(("倒産", "撤退")):
        body.append(four(f"{label}（全部）", d.over(lambda s, k=k: ends(s, k))))
        log = ("facility_bankrupt", "facility_closed")[k]
        for side, name in SIDES.items():
            body.append(four(f"　{name}", d.over(lambda s, log=log, side=side: s["sides"].get(f"{log}|{side}", 0))))
    out += ["倒産・撤退の前の 24 ターンに、自分が値引きを出していれば売り手、原料が値引きで出ていれば買い手", ""]
    out += table(["", *HEAD4], body)
    kinds = {k.split("|")[2] for a in ARMS for k in d.sum[a].get("ends", {})}
    count = {k: [[(rows(d.sum[a].get("ends"), "", f"|{k}") or [0, 0])[n] for a in ARMS] for n in (0, 1)] for k in kinds}
    gap = {k: max(abs(v - c[0]) for c in count[k] for v in c[1:]) for k in kinds}
    body = [
        [k, *(f"{count[k][0][i]:,}・{count[k][1][i]:,}" for i in range(4))]
        for k in sorted(kinds, key=lambda k: (-gap[k], k))[:20]
    ]
    out += ["施設の種類ごとの 倒産・撤退（差の大きい順）", ""]
    return out + table(["施設", *HEAD4], body)


def grades_part(d):
    out = ["## 段階（牧場・漁港・林業場。農場は比べのため）", ""]
    body = []
    for kind, label in KINDS.items():
        for grp, name in GROUPS.items():
            for p in PERIODS:
                cells = [
                    "・".join(num(d.sum[a]["grades"].get(f"{kind}|{g}|{grp}|{p}", 0)) for g in range(3)) for a in ARMS
                ]
                body.append([f"{label}の施設×ターン 段階 0・1・2（{name}、{PERIOD_LABELS[p]}）", *cells])
    out += table(["", *HEAD4], body)
    body = []
    for kind, label in KINDS.items():
        for log, name in (("grade_started", "上げる工事を始めた"), ("grade_done", "上げる工事が済んだ")):
            body.append(four(f"{label}: {name}", d.over(lambda s, k=f"{log}|{kind}|": total(s["grade_logs"], k))))
        for key, name in (("fuel_short", "燃料が手元に足りない"), ("worn", "機械が 7 割を切った")):
            body.append(
                four(f"{label}: 段階の施設で{name}×ターン", d.over(lambda s, key=key, k=kind: total(s[key], f"{k}|")))
            )
        for key, name in (("workers", "雇った働き手の和"), ("output_value", "産出の額")):
            body.append(
                four(
                    f"{label}: {name}（121〜）",
                    d.over(lambda s, key=key, k=kind: total(s[key], f"{k}|", f"|{LATE}")),
                )
            )
    return out + table(["", *HEAD4], body)


def power_part(d):
    out = ["## 電気", ""]
    body = []
    for grp, name in GROUPS.items():
        for p in PERIODS:
            key = f"{grp}|{p}"
            cells = d.sum["off"]["island_turns"].get(key, 0)
            for field, label in (
                ("shortage", "不足の平均"),
                ("short_supply", "売れて届かなかった割合の平均"),
                ("blackout", "不足 5% 以上の島×ターンの割合"),
            ):
                values = [
                    d.sum[a][field].get(key, 0) / n if (n := d.sum[a]["island_turns"].get(key, 0)) else 0.0
                    for a in ARMS
                ]
                if cells:
                    body.append(four(f"{label}（{name}、{PERIOD_LABELS[p]}）", values, lambda v: f"{v:.4f}"))
    out += table(["", *HEAD4], body)
    hydro = d.sum["all"].get("hydro") or {}
    body = []
    for zone, name in ZONES.items():
        for month in range(1, 13):
            row = hydro.get(f"{zone}|{month}")
            if row and row[0]:
                body.append([name, month, num(row[0]), num(row[1] / row[0]), num(row[2] / row[0]), num(row[3])])
    out += ["all の水力（使う水と湖の水は 1000 が満水・全力）", ""]
    return out + table(["気候帯", "月", "発電所×月", "使う水の平均", "湖の水の平均", "湖が空の月"], body)


def cars_part(d):
    out = ["## 自動車までの道すじ（自動車・自動車部品・機械・鋼鉄）", ""]
    body = []
    fields = ("買いたかった量", "売りたかった量", "売買の量", "作った量")
    for good, name in WATCH.items():
        for grp, gname in GROUPS.items():
            for p in PERIODS:
                got = [d.sum[a]["watch_market"].get(f"{good}|{grp}|{p}") or [0] * 6 for a in ARMS]
                where = f"{name}（{gname}、{PERIOD_LABELS[p]}）"
                for k, label in enumerate(fields):
                    # 市場の量は 1000 分の 1、作った量は 1 の単位なので、1 の単位にそろえる
                    unit = 1 if k == 3 else 1000
                    body.append(four(f"{where} {label}", [g[k] / unit for g in got]))
                price = [g[4] / g[5] if g[5] else 0.0 for g in got]
                body.append(four(f"{where} 値段 ÷ 初めの値段", price, lambda v: f"{v:.3f}"))
    out += table(["", *HEAD4], body)
    body = []
    for layer, name in LAYERS.items():
        for grp, gname in GROUPS.items():
            for p in PERIODS:
                got = [d.sum[a]["cars"].get(f"{layer}|{grp}|{p}") or [0] * 5 for a in ARMS]
                where = f"{name}（{gname}、{PERIOD_LABELS[p]}）"
                values = [g[1] / g[0] if g[0] else 0.0 for g in got]
                body.append(four(f"{where} 実質の所得（1 = household.base_income）", values, lambda v: f"{v:.3f}"))
                for k, label in ((2, "1000 人あたりの欲しい台数"), (3, "1000 人あたりの持っている台数")):
                    values = [g[k] / g[0] if g[0] else 0.0 for g in got]
                    body.append(four(f"{where} {label}", values, lambda v: f"{v:.2f}"))
    for grp, gname in GROUPS.items():
        for p in PERIODS:
            key = f"{grp}|{p}"
            values = [
                d.sum[a]["wage_real"].get(key, 0) / n if (n := d.sum[a]["island_turns"].get(key, 0)) else 0.0
                for a in ARMS
            ]
            body.append(four(f"実質の賃金の平均（{gname}、{PERIOD_LABELS[p]}）", values))
    out += ["車を欲しがる側（欲しい台数は層の実質の所得で決まる）", ""]
    out += table(["層", *HEAD4], body)
    keys = {k.rsplit("|", 2)[0] for a in ARMS for k in d.sum[a]["watch"] if k.endswith(f"|{LATE}")}
    got = {k: [rows(d.sum[a]["watch"], f"{k}|", f"|{LATE}") or [0, 0] for a in ARMS] for k in keys}
    keys = [k for k in keys if k.split("|")[1] != "merchant"]
    gap = {k: max(abs(v[1] - got[k][0][1]) for v in got[k][1:]) for k in keys}
    out += [
        "買い手ごとの量（121〜。買いたい量の合計と、そのうち買えた割合。買えた量の差が大きい順、財ごとに 8 つ）",
        "",
    ]
    body = []
    for good, name in WATCH.items():
        mine = sorted((k for k in keys if k.startswith(f"{good}|")), key=lambda k: (-gap[k], k))[:8]
        for k in mine:
            cells = [f"{num(v[0])}・{share(v[1], v[0])}" for v in got[k]]
            body.append([f"{name}: {k.split('|', 1)[1].replace('|', '・')}", *cells])
    out += table(["財: 買い手・施設", *HEAD4], body)
    keys = {k.rsplit("|", 2)[0] for a in ARMS for k in d.sum[a]["watch_sellers"] if k.endswith(f"|{LATE}")}
    got = {k: [rows(d.sum[a]["watch_sellers"], f"{k}|", f"|{LATE}") or [0, 0] for a in ARMS] for k in keys}
    out += ["売り手ごとの量（121〜。売りに出た量・売れた量。trader は商社の輸入の荷）", ""]
    body = [[k.replace("|", "・"), *(f"{num(v[0])}・{num(v[1])}" for v in got[k])] for k in sorted(keys)]
    out += table(["財・売り手", *HEAD4], body)
    keys = {k.rsplit("|", 2)[0] for a in ARMS for k in d.sum[a]["makers"] if k.endswith(f"|{LATE}")}
    got = {k: [rows(d.sum[a]["makers"], f"{k}|", f"|{LATE}") or [0, 0] for a in ARMS] for k in keys}
    kinds = sorted({k.split("|")[0] for k in keys})
    out += ["作る施設（121〜。施設×ターン・稼働率の平均）と、全力で動けなかったわけ", ""]
    body = []
    for kind in kinds:
        mine = [k for k in keys if k.split("|")[0] == kind]
        whole = [[sum(got[k][i][n] for k in mine) for n in (0, 1)] for i in range(4)]
        body.append([kind, *(f"{num(v[0])}・{share(v[1] / 1000, v[0])}" for v in whole)])
        for k in sorted(mine, key=lambda k: -max(v[0] for v in got[k]))[:7]:
            why = k.split("|")[1] or "全力"
            body.append([f"　{why}", *(share(v[0], w[0]) for v, w in zip(got[k], whole, strict=True))])
    return out + table(["施設・わけ", *HEAD4], body)


def rest_part(d):
    out = ["## そのほか（参考）", "", "買いたい量のうち買えなかった割合（島×ターンの平均）", ""]
    body = []
    for cat, label in UNMET.items():
        for grp, name in GROUPS.items():
            values = [
                total(s.get("unmet_sum"), f"{cat}|{grp}|") / n
                if (n := total(s.get("unmet_n"), f"{cat}|{grp}|"))
                else 0.0
                for s in (d.sum[a] for a in ARMS)
            ]
            body.append(four(f"{label}（{name}）", values, lambda v: f"{100 * v:.2f}%"))
    out += table(["", *HEAD4], body)
    body = []
    for grp, name in GROUPS.items():
        for p in PERIODS:
            key = f"{grp}|{p}"
            for field, label in (("unemployment", "失業率の平均"), ("food_short", "食料が足りない島×ターンの割合")):
                values = [
                    d.sum[a][field].get(key, 0) / n if (n := d.sum[a]["island_turns"].get(key, 0)) else 0.0
                    for a in ARMS
                ]
                body.append(four(f"{label}（{name}、{PERIOD_LABELS[p]}）", values, lambda v: f"{v:.4f}"))
            for field, label in (("real_output", "実質の産出"), ("real_gdp_by", "実質 GDP の和")):
                body.append(
                    four(f"{label}（{name}、{PERIOD_LABELS[p]}）", d.over(lambda s, f=field, k=key: s[f].get(k, 0)))
                )
    body.append(four("飢えで亡くなった人", d.over(lambda s: s.get("starved", 0))))
    out += table(["", *HEAD4], body)
    goods = {k.split("|")[1] for a in ARMS for k in d.sum[a]["real_output_goods"] if k.startswith(LATE)}
    got = {g: [d.sum[a]["real_output_goods"].get(f"{LATE}|{g}", 0) for a in ARMS] for g in goods}
    top = sorted(goods, key=lambda g: -max(abs(v - got[g][0]) for v in got[g][1:]))[:16]
    out += ["財ごとの実質の産出（121〜、差の大きい順）", ""]
    out += table(["財", *HEAD4], [four(g, got[g]) for g in top])
    goods = sorted({g for a in ARMS for g in d.price_end[a]})
    body = [
        four(g, [statistics.median(d.price_end[a].get(g) or [0]) for a in ARMS], lambda v: f"{v:.3f}") for g in goods
    ]
    out += ["最後の値段 ÷ 初めの値段（市場経済・混合経済の島の中央値の、組の中央値）", ""]
    return out + table(["財", *HEAD4], body)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    d = Data(a.manifest)
    result = {"lines": verdicts(d)}
    out = []
    if len(d.worlds) != PAIRS:
        out += [f"（4 つの腕がそろった組が {len(d.worlds)} / {PAIRS} なので、判定は保留）", ""]
    out += ["## 線", ""]
    out += table(["線", "判定", "数"], [[r["id"], r["verdict"], r["note"]] for r in result["lines"]])
    if d.worlds:
        for part in (pairs_part, collapse_part, sales_part, grades_part, power_part, cars_part, rest_part):
            out += part(d)
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(out) + "\n")
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
