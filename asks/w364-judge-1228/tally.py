"""w364-judge-1228 の集計: 商社の仕入れ（W-364）・工事の備え（W-420）・国の工事の買い値（W-403）・足りない食料の
値段（W-362）の直しの、切（off）と腕（all・food・slide・works・every）の full 16 組を並べ、合格線（tally.json。
回す前に決めた物）を判定する。

- W-364 の線 5 本（all。前の測りと同じ、動かしていない）: 止まりの割合が切の半分以下・崩れ +30・実質 GDP と
  人口 98%・物価の中央値 1.05・商社の倒産が「切の 1.2 倍」と「切 +18 件」の大きい方まで
- W-420 の線 4 本（works。害がない事を見る）: 崩れ +30・実質 GDP と人口 98%・物価の中央値 1.05・国の工事の現場の
  うち資材を待っている割合が切の 1.05 倍まで
- W-403 の線 5 本（slide）: 国の工事の資材の買いが、売りがあるのに続けて 4 ターン以上届かなかったときの、4 ターン目
  から後のターンの数が切の 0.7 倍以下・工事の資材 5 品の値段（÷切 の幾何平均）が 1.05 以下（ネオン #10043）・
  崩れ +30・実質 GDP と人口 98%・物価の中央値 1.05
- W-362 の線 6 本（food）: 市場経済と混合経済の島で、商社が一番の売り手の食料が足りないのに値段が 1 ターンに 5%
  以上下がった島×財×ターンが切の 1 割以下・商社と作り手が捨てた食料の割合が切 + 1 ポイント以下・食べられた割合が
  95% に届かない島×ターンが切の 1.10 倍以下・崩れ +30・実質 GDP と人口 98%・物価の中央値 1.05
- 4 つを一緒に入にしてよいかの線 3 本（every）: 崩れ +30・実質 GDP と人口 98%・物価の中央値 1.05
- W-254（停電）は、この回しでは判定しない（記録の回しの見積もりで、切の半分に届かないと分かっているため）。電気の
  作れる量の不足は参考の欄に出すが、半分以下になっても合格とは言わない
- 参考: all で見た W-364 の線、形を選ぶ回しで見た 8 組と見ていない 8 組の分け（ネオン #9802）、財ごとの買えた割合と
  止まり、商社のお金、電気、火力の閉鎖、失業、崩れとログの種類、買えなかった割合、飢えで亡くなった人、
  崩れの内訳（計画経済の島の品切れのうち外貨の足りない物・海外の商人だけや端数だけの板を除いた取引なし・島の値段が
  輸入の原価に届かない品切れ。ネオン #10045）、商社の建て増しの工事（#10053）、食料の値下がり"""

import argparse
import json
import math
import os
import re
import statistics

RUN = re.compile(
    r"^w364j-(?P<arm>off|all|food|slide|works|every)-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$"
)
NAMES = {
    "off": "切",
    "all": "仕入れ＋発電所",
    "works": "工事の備えだけ",
    "slide": "工事の買い値だけ",
    "food": "食料の値段だけ",
    "every": "4 つともみな入",
}
SIDE = ("off", "all", "food", "slide", "works", "every")
PAIRS = 16
SEEN = {("plan", s) for s in (1, 2, 3, 4)} | {
    (x, s) for x in ("open", "independent") for s in (1, 2)
}
SLACK = 18  # 商社の倒産: 切 + この件数までは、数件の揺れとみて落とさない
GROUPS = (("market", "市場経済"), ("mixed", "混合経済"), ("planned", "計画経済"))
CATS = (
    ("household", "家計の全部"),
    ("food", "　うち食料"),
    ("hh_other", "　うち食料の外"),
    ("factory", "工場の全部"),
    ("inputs", "　うち原料・燃料"),
    ("equipment", "　うち設備（建てる・直す）"),
    ("public", "学校と大学"),
)
UNMET_GROUPS = {"other": "計画経済でない島", "planned": "計画経済の島"}
GOODS_LIST, KINDS_LIST = 25, 30
KEYS = ("collapse", "real_gdp", "population", "starved", "market_short", "sold", "stops")
KEYS += ("bankrupt", "sites", "sites_wait", "state_stopped", "to_state")
BIDS = ("orders", "missed", "missed_ref", "long_missed", "price_wait")
KEYS += BIDS
# 食料（foodwatch.py）: 商社が一番の売り手で足りない島×財×ターン・うち 5% 以上下がった・作り手が一番の売り手で
# 足りなくて下がった・商社も売っていて輸入が引き合わない、捨てた量と売れた量（商社・作り手）、食べられない島×ターン
FOOD_KEYS = ("lead_short", "lead_fell", "maker_fell", "unpaid", "hungry")
FOOD_KEYS += ("lost_trader", "sold_trader", "lost_maker", "sold_maker")
KEYS += FOOD_KEYS
# 崩れの内訳と、商社の建て増しの工事
WHY_KEYS = ("plan_out", "plan_out_fx", "cheap_out", "idle_other", "idle_merchant", "idle_dust")
WHY_KEYS += ("trader_sites", "trader_sites_long", "trader_sites_dropped")
KEYS += WHY_KEYS
MAKERS = ("private", "state")
MATERIALS = (
    ("wood", "木材"),
    ("stone", "石材"),
    ("building_materials", "建材"),
    ("steel", "鋼鉄"),
    ("machinery", "機械"),
)
FX_WHY = ("money", "fx_priority")


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def add(d, k, v):
    d[k] = d.get(k, 0) + v


def add_row(acc, k, row):
    old = acc.setdefault(k, [0] * len(row))
    for i, x in enumerate(row):
        old[i] += x


def food_values(why):
    out = dict.fromkeys(FOOD_KEYS, 0)
    for k, (n, fell, _, unpaid) in (why.get("food") or {}).items():
        lead, state = k.split("|")[3:]
        if state != "short":
            continue
        out["unpaid"] += unpaid
        if lead == "trader":
            out["lead_short"] += n
            out["lead_fell"] += fell
        elif lead in MAKERS:
            out["maker_fell"] += fell
    for k, (lost, sold) in (why.get("waste") or {}).items():
        regime, _, _, who = k.split("|")
        if regime != "planned" and who in ("trader", "maker"):
            out[f"lost_{who}"] += lost
            out[f"sold_{who}"] += sold
    out["hungry"] = sum(row[1] for row in (why.get("hungry") or {}).values())
    return out


def why_values(why):
    out = dict.fromkeys(WHY_KEYS, 0)
    for _, regime, _, _, lines in why.get("episodes") or []:
        # 毎ターンの行の終わりから 2 つ目が、売りに出ていないターンのわけ（stockwhy.py）
        reasons = [str(x[-2]) for x in lines if len(x) > 7]
        if regime == "planned":
            out["plan_out"] += 1
            out["plan_out_fx"] += any(w in r for r in reasons for w in FX_WHY)
        elif reasons:
            out["cheap_out"] += reasons.count("price") * 2 > len(reasons)
    for k, n in (why.get("no_trade") or {}).items():
        out[f"idle_{k.split('|')[3]}"] += n
    for _, works, long, dropped in (why.get("sites") or {}).values():
        out["trader_sites"] += works
        out["trader_sites_long"] += long
        out["trader_sites_dropped"] += dropped
    return out


def values(got):
    summary, w = got["summary"], got["w"]
    works = (got["why"].get("works") or {}).values()
    bids = (got["why"].get("site_bids") or {}).values()
    counts = (summary.get("collapse") or {}).get("counts") or {}
    rows = (w.get("imports") or {}).values()
    return {
        "collapse": sum(counts.values()),
        "kinds": counts,
        "real_gdp": w["real_gdp"],
        "population": w["population"],
        "cpi": w["cpi_mean"],
        "starved": w.get("starved", 0),
        "market_short": (w.get("power") or {}).get("market|all", {}).get("cap_short", 0),
        "sold": sum(row[0] for row in rows),
        "stops": sum(row[1] for row in rows),
        "bankrupt": sum(row[3] for row in (w.get("traders") or {}).values()),
        "sites": sum(row.get("sites", 0) for row in works),
        "sites_wait": sum(row.get("sites_wait", 0) for row in works),
        "state_stopped": sum(row.get("stopped.any", 0) for row in works),
        "to_state": sum(v for row in works for k, v in row.items() if k.startswith("to_state.")),
        **{k: sum(row.get(k, 0) for row in bids) for k in BIDS},
        **food_values(got["why"]),
        **why_values(got["why"]),
    }


class Sums:
    """組の集まりを腕ごとに足した物。"""

    def __init__(self, runs, pairs, arms):
        self.arms, self.pairs = arms, pairs
        self.tot = {arm: dict.fromkeys(KEYS, 0) for arm in arms}
        names = ("kinds", "logs", "power", "ref", "goods", "books", "jobless", "ends")
        for name in names:
            setattr(self, name, {arm: {} for arm in arms})
        self.cpi = {arm: [] for arm in arms}
        self.materials = {arm: {} for arm in arms}
        self.rows = []
        for pair in pairs:
            v = {arm: values(runs[pair][arm]) for arm in arms}
            for arm in arms:
                self._one(arm, v[arm], runs[pair][arm]["w"])
                for k, row in (runs[pair][arm]["why"].get("materials") or {}).items():
                    add_row(self.materials[arm], k.split("|")[2], row)
                if v["off"]["cpi"]:
                    self.cpi[arm].append(v[arm]["cpi"] / v["off"]["cpi"])
            scen, seed = pair.rsplit("-s", 1)
            self.rows.append(
                line(
                    f"{scen} 種 {seed}",
                    arrow(arms, lambda arm, v=v: share(v[arm]["stops"], v[arm]["sold"], 1)),
                    arrow(arms, lambda arm, v=v: v[arm]["collapse"]),
                    arrow(arms, lambda arm, v=v: f"{v[arm]['real_gdp']:.4g}"),
                    arrow(arms, lambda arm, v=v: f"{v[arm]['population']:,}"),
                    arrow(arms, lambda arm, v=v: f"{v[arm]['cpi']:.1f}"),
                    arrow(arms, lambda arm, v=v: v[arm]["bankrupt"]),
                    arrow(arms, lambda arm, v=v: f"{v[arm]['market_short']:,}"),
                    arrow(arms, lambda arm, v=v: f"{v[arm]['starved']:,}"),
                )
            )

    def _one(self, arm, x, w):
        for k in KEYS:
            self.tot[arm][k] += x[k]
        for k, n in x["kinds"].items():
            add(self.kinds[arm], k, n)
        for k, n in (w.get("log_kinds") or {}).items():
            add(self.logs[arm], k, n)
        for k, row in (w.get("power") or {}).items():
            acc = self.power[arm].setdefault(k, {})
            for k2, n in row.items():
                add(acc, k2, n)
        for k, d in w.items():
            if k.startswith("unmet_"):
                acc = self.ref[arm].setdefault(k, {})
                for k2, n in d.items():
                    add(acc, k2, n)
        for k, row in (w.get("imports") or {}).items():
            add_row(self.goods[arm], k.split("|")[2], row)
        for k, row in (w.get("traders") or {}).items():
            add_row(self.books[arm], k.split("|")[0], row)
        for k, row in (w.get("jobless") or {}).items():
            add_row(self.jobless[arm], k.split("|")[0], row)
        for c in w.get("closings") or []:
            if c[4] in ("closing", "foreclosed"):
                add(self.ends[arm], f"{c[2]}|{c[5][0] if c[5] else '?'}|{c[4]}", 1)

    def ratio(self, k, arm):
        x, y = self.tot["off"][k], self.tot[arm][k]
        return y / x if x else (1.0 if y == 0 else float("inf"))

    def stops(self, arm):
        x = self.tot[arm]
        return x["stops"] / x["sold"] if x["sold"] else 0.0

    def waiting(self, arm):
        x = self.tot[arm]
        return x["sites_wait"] / x["sites"] if x["sites"] else 0.0

    def material(self, arm, good=None):
        """工事の資材の値段の ÷切（島×ターンの log の平均の差。good がなければ 5 品の幾何平均）。"""
        if good is None:
            rows = [self.material(arm, g) for g, _ in MATERIALS]
            return math.exp(sum(math.log(x) for x in rows) / len(rows))
        on, off = (self.materials[a].get(good, [0, 0.0]) for a in (arm, "off"))
        return math.exp(on[1] / on[0] - off[1] / off[0]) if on[0] and off[0] else float("nan")

    def lost(self, arm, *who):
        """捨てた食料の割合（捨てた量 ÷ 捨てた量と島で売れた量の和）。"""
        x = self.tot[arm]
        lost = sum(x[f"lost_{w}"] for w in who)
        return lost / (lost + sum(x[f"sold_{w}"] for w in who)) if lost else 0.0

    def median(self, arm):
        return statistics.median(self.cpi[arm]) if self.cpi[arm] else float("nan")


def unmet(d, cat, grp):
    acc = {"n": 0, "sum": 0.0, "tail20": 0, "tail50": 0, "got": 0.0}
    for k, cnt in (d.get("unmet_n") or {}).items():
        c, g, _ = k.split("|")
        if c != cat or g != grp:
            continue
        acc["n"] += cnt
        for name, src in (
            ("sum", "unmet_sum"),
            ("tail20", "unmet_tail20"),
            ("tail50", "unmet_tail50"),
            ("got", "unmet_got_real"),
        ):
            acc[name] += (d.get(src) or {}).get(k, 0)
    return acc


def share(a, b, digits=2):
    return f"{a / b * 100:.{digits}f}%" if b else "-"


def times(a, b):
    return f"{a / b:.3f}" if b else "-"


def arrow(arms, show):
    return " → ".join(str(show(arm)) for arm in arms)


def line(*cells):
    return "| " + " | ".join(str(c) for c in cells) + " |"


def table(head, rows):
    return ["| " + " | ".join(head) + " |", "|" + "---|" * len(head), *rows, ""]


def totals(s, limit=None):
    """合計の表。"""
    arms, rest = s.arms, s.arms[1:]
    note = f"。線は {limit:.0f} 件まで" if limit is not None else ""
    body = [
        line(
            "売れていた財の仕入れを止めていた割合（W-364 の線 1）",
            *(f"{s.stops(arm):.2%}" for arm in arms),
            *(times(s.stops(arm), s.stops("off")) for arm in rest),
        )
    ]
    for key, label in (
        ("market_short", "市場経済の島の電気の作れる量の不足（島×ターン。参考。W-254 はこの回しでは判定しない）"),
        ("collapse", "崩れ（どの腕にも線）"),
        ("real_gdp", "実質 GDP（最後の 50 ターン平均。どの腕にも線）"),
        ("population", "人口（最後。どの腕にも線）"),
        ("bankrupt", f"商社の倒産（W-364 の線 5{note}）"),
        ("starved", "飢えで亡くなった人（参考）"),
        ("to_state", "国の倉庫から国営の施設へ渡った燃料・電子機器（参考）"),
        ("state_stopped", "原料が足りずに止まった国営の施設×ターン（参考）"),
        ("long_missed", "国の工事の資材が続けて 4 ターン以上届かないターン（W-403 の線 1）"),
        ("orders", "国の工事の資材の買い（島×ターン×財。参考）"),
        ("missed", "　うち売りがあるのに値段が届かず 0（参考）"),
        ("missed_ref", "　うち積算し直した値段で待っていた物（参考）"),
        ("price_wait", "値段で待っている国の工事の現場×ターン（参考）"),
        ("lead_fell", "商社が一番の売り手の食料が足りないのに 5% 以上下がった（W-362 の線 1）"),
        ("lead_short", "　商社が一番の売り手の食料が足りない島×財×ターン（参考）"),
        ("maker_fell", "　作り手が一番の売り手で、足りないのに 5% 以上下がった（参考）"),
        ("unpaid", "　商社の売る食料が足りないのに、輸入が引き合わない（参考）"),
        ("hungry", "食べられた割合が 95% に届かない島×ターン（W-362 の線 3）"),
        ("plan_out", "計画経済の島の品切れの始まり（参考）"),
        ("plan_out_fx", "　うち商社の外貨が足りないターンがあった物（参考）"),
        (
            "cheap_out",
            "ほかの島の品切れのうち、島の値段が輸入の原価（運賃・税・商社の取り分こみ）以下（参考）",
        ),
        ("idle_other", "1 年続いた取引なし（下の 2 つを除く。参考）"),
        ("idle_merchant", "　売り手が海外の商人だけ（参考）"),
        ("idle_dust", "　売りが 1 単位に届かない（参考）"),
        ("trader_sites", "商社の建て増しの工事×ターン（参考）"),
        ("trader_sites_long", "　うち 12 ターン以上進まない（参考）"),
        ("trader_sites_dropped", "　やめた商社の工事（件。参考）"),
    ):
        body.append(
            line(
                label,
                *(f"{s.tot[arm][key]:,.0f}" for arm in arms),
                *(times(s.tot[arm][key], s.tot["off"][key]) for arm in rest),
            )
        )
    wait = [f"{s.waiting(arm):.2%}" for arm in arms]
    wait += [times(s.waiting(arm), s.waiting("off")) for arm in rest]
    body.append(line("国の工事の現場のうち、資材を待っている割合（W-420 の線 4）", *wait))
    for who, label in (
        (("trader", "maker"), "商社と作り手が捨てた食料の割合（W-362 の線 2）"),
        (("trader",), "　うち商社の荷だけ（参考）"),
    ):
        cells = [f"{s.lost(arm, *who):.2%}" for arm in arms]
        cells += [f"{(s.lost(arm, *who) - s.lost('off', *who)) * 100:+.2f} pt" for arm in rest]
        body.append(line(label, *cells))
    prices = [(None, "工事の資材 5 品の値段（÷切 の幾何平均。W-403 の線 2）")]
    prices += [(g, f"　{name}（参考）") for g, name in MATERIALS]
    for good, label in prices:
        body.append(line(label, *([""] * len(arms)), *(f"{s.material(a, good):.3f}" for a in rest)))
    cpi = [f"{s.median(arm):.3f}" for arm in rest]
    body.append(line("物価指数（最後）の ÷切 の中央値（どの腕にも線）", *([""] * len(arms)), *cpi))
    head = ["", *(NAMES[arm] for arm in arms), *(f"{NAMES[arm]} ÷ 切" for arm in rest)]
    return table(head, body)


def by_pair(s):
    head = ["組", "仕入れの止まり", "崩れ", "実質 GDP（最後の 50 ターン平均）", "人口（最後）"]
    head += [
        "物価指数（最後）",
        "商社の倒産",
        "市場経済の島の電気の不足（島×ターン）",
        "飢えで亡くなった人",
    ]
    return table(head, s.rows)


def details(s):
    """参考の表（財・商社・電気・失業・火力の終わり方）。"""
    arms = s.arms
    out = [
        "#### 輸入の財ごと（市場経済・混合経済の島）",
        "",
        "買えた割合は、商社が輸入の向きで扱う財の約定した量 ÷ 買いたい量。買いたい額の大きい順。",
        "",
    ]
    order = sorted(s.goods["off"], key=lambda g: (-s.goods["off"][g][6], g))[:GOODS_LIST]
    body = []
    for g in order:
        x = {arm: s.goods[arm].get(g, [0] * 7) for arm in arms}
        body.append(
            line(
                g,
                arrow(arms, lambda arm, x=x: share(x[arm][1], x[arm][0], 1)),
                arrow(arms, lambda arm, x=x: f"{x[arm][2]:,}"),
                arrow(arms, lambda arm, x=x: share(x[arm][5], x[arm][3], 1)),
                arrow(arms, lambda arm, x=x: f"{x[arm][0]:,}"),
            )
        )
    head = ["財", "止まり", "止まりの始まり", "買えた割合", "荷が売れた商社×ターン"]
    out += table(head, body)
    out += ["#### 商社", ""]
    body = []
    for grp, label in GROUPS[:2]:
        x = {arm: s.books[arm].get(grp, [0] * 5) for arm in arms}
        cells = [arrow(arms, lambda arm, x=x: f"{x[arm][0]:,}")]
        for i in (1, 2):
            cells.append(arrow(arms, lambda arm, x=x, i=i: f"{x[arm][i] / max(1, x[arm][0]):,.0f}"))
        cells += [arrow(arms, lambda arm, x=x, i=i: f"{x[arm][i]:,}") for i in (3, 4)]
        body.append(line(label, *cells))
    out += table(["体制", "商社×ターン", "預金の平均", "借入の平均", "倒産", "閉鎖"], body)
    out += [
        "#### 電気",
        "",
        "作れる量の不足: 市場に出た量が買いたい量の 95% に届かない島×ターン。値段は初めの値段に対する比の平均。",
        "",
    ]
    body = []
    for grp, label in GROUPS:
        x = {arm: s.power[arm].get(f"{grp}|all", {}) for arm in arms}
        nums = ("cells", "cap_short", "unmet", "thermal_private_entry")
        nums += ("thermal_facility_bankrupt", "thermal_facility_closing")
        cells = [arrow(arms, lambda arm, x=x, k=k: f"{x[arm].get(k, 0):,}") for k in nums]
        price = arrow(
            arms, lambda arm, x=x: times(x[arm].get("price_ratio", 0), x[arm].get("cells", 0))
        )
        body.append(line(label, *cells[:3], price, *cells[3:]))
    head = ["体制", "島×ターン", "作れる量の不足", "買えた量の不足", "値段の比", "民営の火力の参入"]
    out += table([*head, "火力の倒産", "火力の閉鎖の手続き"], body)
    out += ["#### 失業", ""]
    body = []
    for grp, label in GROUPS:
        x = {arm: s.jobless[arm].get(grp, [0, 0, 0]) for arm in arms}
        body.append(
            line(
                label,
                arrow(arms, lambda arm, x=x: share(x[arm][2], x[arm][0])),
                arrow(arms, lambda arm, x=x: share(x[arm][1], x[arm][0])),
            )
        )
    out += table(["体制", "失業率の平均", "失業率 20% 超えの島×ターン"], body)
    out += ["#### 火力発電所の終わり方（市場経済・混合経済の島）", ""]
    names = sorted({k for arm in arms for k in s.ends[arm]})
    body = [line(k.replace("|", "・"), *(s.ends[arm].get(k, 0) for arm in arms)) for k in names]
    out += table(["体制・持ち主・終わり方", *(NAMES[arm] for arm in arms)], body)
    return out


def kinds(s):
    """参考の表（崩れとログの種類・買えなかった割合）。"""
    arms = s.arms
    out = ["### 崩れの種類", ""]
    names = sorted({k for arm in arms for k, n in s.kinds[arm].items() if n})
    head = ["種類", *(NAMES[arm] for arm in arms)]
    out += table(head, [line(k, *(f"{s.kinds[a].get(k, 0):,}" for a in arms)) for k in names])
    out += [f"### ログの種類（仕入れ＋発電所で数の動きが大きい順に {KINDS_LIST} 行まで）", ""]
    off, on = s.logs["off"], s.logs["all"]
    names = sorted(set(off) | set(on), key=lambda k: (-abs(on.get(k, 0) - off.get(k, 0)), k))
    body = [line(k, *(f"{s.logs[a].get(k, 0):,}" for a in arms)) for k in names[:KINDS_LIST]]
    out += table(head, body)
    out += [
        "### 参考の欄: 買えなかった割合（線の外。会議 #9482 の結論 #9614）",
        "",
        (
            "買いたい量のうち買えなかった割合（島×ターンごとに Σ(注文した量 − 約定した量) × 初めの値段 ÷ "
            "Σ注文した量 × 初めの値段）の平均と、20% 以上・50% 以上の島×ターンの割合（境目は仮）、買えた量の ÷切。"
        ),
        "",
    ]
    for grp, label in UNMET_GROUPS.items():
        body = []
        for cat, clabel in CATS:
            x = {arm: unmet(s.ref[arm], cat, grp) for arm in arms}
            if not any(x[arm]["n"] for arm in arms):
                continue
            cells = [
                arrow(arms, lambda arm, x=x, k=k: share(x[arm][k], x[arm]["n"]))
                for k in ("sum", "tail20", "tail50")
            ]
            got = arrow(arms[1:], lambda arm, x=x: times(x[arm]["got"], x["off"]["got"]))
            body.append(line(clabel, *cells, got))
        out += [f"**{label}**", ""]
        out += table(["分け", "平均", "20% 以上", "50% 以上", "買えた量 ÷切"], body)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest")
    ap.add_argument("--out")
    a = ap.parse_args()
    with open(a.manifest, encoding="utf-8") as fh:
        man = json.load(fh)
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(a.manifest))
    runs = {}
    for name, info in sorted(man["runs"].items()):
        m = RUN.match(name)
        if not m:
            continue
        got = {}
        for p in info.get("artifacts", {}).values():
            if p.endswith(".dig.json"):
                got["w"] = load(base, p)
            elif p.endswith(".why.json"):
                got["why"] = load(base, p)
            elif p.endswith(".json"):
                got["summary"] = load(base, p)
        if set(got) == {"w", "why", "summary"}:
            runs.setdefault(f"{m['scenario']}-s{m['seed']}", {})[m["arm"]] = got

    side = SIDE
    whole_pairs = sorted(p for p in runs if set(side) <= set(runs[p]))
    s = Sums(runs, whole_pairs, side)
    whole = len(s.pairs) == PAIRS
    off = s.tot["off"]
    limit = max(off["bankrupt"] * 1.2, off["bankrupt"] + SLACK)
    s0, w0 = s.stops("off"), s.waiting("off")
    out = [
        "# w364-judge-1228",
        "",
        f"{len(side)} つの腕がそろった組 {len(s.pairs)} / {PAIRS}。線は回す前に決めた物（tally.json）。",
        "",
        "## 合計（full 16 組）",
        "",
        *totals(s, limit),
        *by_pair(s),
    ]

    def split(pair):
        scen, seed = pair.rsplit("-s", 1)
        return (scen, int(seed)) in SEEN

    for label, seen in (("形を選ぶ回しで見た 8 組", True), ("見ていない 8 組", False)):
        part = [p for p in s.pairs if split(p) is seen]
        if part:
            out += [f"## {label}（{len(part)} 組）", "", *totals(Sums(runs, part, side))]
    out += ["## 参考の表（full 16 組）", "", *details(s), *kinds(s)]

    def common(arm):
        on = s.tot[arm]
        up = on["collapse"] - off["collapse"]
        gdp, people = s.ratio("real_gdp", arm), s.ratio("population", arm)
        mid = s.median(arm)
        return {
            "collapse": (up <= 30, f"{off['collapse']} → {on['collapse']}（{up:+d}）", True),
            "growth": (
                gdp >= 0.98 and people >= 0.98,
                f"実質 GDP {gdp:.3f} 倍・人口 {people:.3f} 倍",
                True,
            ),
            "cpi": (bool(s.cpi[arm]) and mid <= 1.05, f"中央値 {mid:.3f}", True),
        }

    s1, broke = s.stops("all"), s.tot["all"]["bankrupt"]
    w1 = s.waiting("works")
    b0, b1 = off["long_missed"], s.tot["slide"]["long_missed"]
    f0, f1 = off["lead_fell"], s.tot["food"]["lead_fell"]
    h0, h1 = off["hungry"], s.tot["food"]["hungry"]
    m1 = s.material("slide") if s.pairs else float("nan")
    l0, l1 = (s.lost(arm, "trader", "maker") for arm in ("off", "food"))
    got = {
        "stops_trade": (s1 <= s0 * 0.5, f"{s0:.2%} → {s1:.2%}（{times(s1, s0)} 倍）", s0 > 0),
        **{f"{k}_trade": v for k, v in common("all").items()},
        "traders_trade": (
            broke <= limit,
            f"{off['bankrupt']} → {broke} 件（線は {limit:.0f} 件まで）",
            True,
        ),
        **{f"{k}_works": v for k, v in common("works").items()},
        "sites_works": (w1 <= w0 * 1.05, f"{w0:.2%} → {w1:.2%}（{times(w1, w0)} 倍）", w0 > 0),
        "waits_slide": (b1 <= b0 * 0.7, f"{b0:,} → {b1:,}（{times(b1, b0)} 倍）", b0 > 0),
        "materials_slide": (m1 <= 1.05, f"5 品の値段の幾何平均が {m1:.3f} 倍", m1 == m1),
        **{f"{k}_slide": v for k, v in common("slide").items()},
        "falls_food": (f1 <= f0 * 0.1, f"{f0:,} → {f1:,}（{times(f1, f0)} 倍）", f0 > 0),
        "waste_food": (
            l1 <= l0 + 0.01,
            f"{l0:.2%} → {l1:.2%}（{(l1 - l0) * 100:+.2f} pt）",
            l0 > 0,
        ),
        "hungry_food": (h1 <= h0 * 1.1, f"{h0:,} → {h1:,}（{times(h1, h0)} 倍）", h0 > 0),
        **{f"{k}_food": v for k, v in common("food").items()},
        **{f"{k}_every": v for k, v in common("every").items()},
    }
    lines = [
        {
            "id": k,
            "verdict": "hold" if not whole or not judged else ("pass" if ok else "fail"),
            "note": note,
        }
        for k, (ok, note, judged) in got.items()
    ]
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(out) + "\n")
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump({"lines": lines}, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
