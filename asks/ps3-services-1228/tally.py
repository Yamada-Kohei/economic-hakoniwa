"""ps3-services の集計: 企業向けサービスの事業所と設備の保守（producer_services、設計書 17 の段 1）の切・建国から入・途中から入を
比べ、合格線（tally.json。回す前に決めた 27 本）を判定する。切と建国から入は 32 組、途中から入は 16 組。

- 切 → 入: 帳簿（GDP の両側の差）・防いだ傷み・崩れ・実質 GDP と人口・物価・食べられた割合・失業・早く閉じた事業所・国の
  施設と国の発電所の設備の割合（ps2-services-1222 と同じ線。崩れの幅だけ、組の数に合わせた）
- 切 → 途中から入（500 ターンの組は 301、300 ターンの組は 151 ターン目から）: 使われたか・崩れ・実質 GDP と人口・物価・
  食べられた割合・早く閉じた事業所（ps2-services-1222 と同じ線）
- 入だけを見る線（料金と賃金の決まり PS-06・PS-15 の効き。建国から入と途中から入のそれぞれ）: 席がいっぱいのまま足りない島・
  料金 ÷ 新しい事業所の定価・技術者の賃金 ÷ 島の平均・売り手のいないターン・相場が下がった後に閉じた事業所
- 参考: 保守の売り買い、民営の施設の参入・倒産・撤退、品薄の島で力が増えないわけ、買えた割合の下から数えた島、公共事業費と国の施設の
  直し、技術者、機械、入にした前後の動き、崩れの種類と財、相場が上がった後の料金、赤字の事業所、技術者の多くを事業所が雇う島、
  技術者の採用と、新しく雇う人が相場で入ると見なした賃金（線が外れたときに、その形が効くかを先に見る。見直し #10115）、
  「買いたい量のうち買えなかった割合」（会議 #9482 の結論 #9614）
"""

import argparse
import json
import os
import re
import statistics

RUN = re.compile(r"^ps3-(?P<arm>off|on|mid)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
PAIRS = {"on": 32, "mid": 16}
WIDE = {"on": 42, "mid": 15}  # 崩れの幅。32 組の差の揺れは 16 組の √2 倍なので、ps2-services-1222 の +30 を √2 倍した
FIRST = {"plan": 4, "small": 4}  # ps2-services-1222 で使った種（この番号まで。ほかの場面は 2 まで）
# 料金と賃金の決まりの線（入だけを見る）
FULL_SHORT = {"on": 8, "mid": 4}  # 席がいっぱいのまま、頼まれた手間の半分も売れない島の数
FEE = (0.93, 1.07)  # 料金 ÷ 新しい事業所の定価（期間ごとの平均）
ENGINEER_PAY = (0.95, 1.10)  # 事業所の技術者の賃金 ÷ 島の技術者の平均（期間ごとの平均）
DRY = 0.02  # 初めて売れた後の、売り手のいないターンの割合
FALL_DRY = 0.10  # 相場が下がった後の 36 ターンの、売り手のいないターンの割合（閉じた事業所は 3 分の 1 まで）
LOSS_LEVEL = 1.20  # 閉じる前の 36 ターンの技術者の賃金 ÷ 相場 が、これより高ければ赤字に近い（1.24〜1.35 倍で上乗せが消える）
FLIP = {500: 301, 300: 151}  # 台本の FLIP と同じ
LABELS = {"on": "建国から入", "mid": "途中から入"}
SEGS = ("s1", "s2", "s3", "s4")
SEG_LABELS = {"s1": "1〜60", "s2": "61〜切り替えまで", "s3": "切り替えから 60 ターン", "s4": "その後"}
AFTER = ("s3", "s4")
WHO = {"state": "国の施設", "private": "民営の施設"}
EARLY = 36  # 早く閉じた: 開いてからこのターン数のうちに、閉じたか差し押さえられた
WHY = {
    "no_signal": "参入の合図がない（足りない量が、事業所 1 つ分の決まった割合に届いていない）",
    "outranked": "合図はあるが、ほかの施設の見込みのほうが高く、そのターンの参入の枠に入らない",
    "built": "このターンに着工した",
    "coming": "事業所の工事中",
    "staff": "今の事業所が雇いたい人数を集められない",
    "ramping": "今の事業所に空いた席があり、注文に合わせて増やしている途中",
    "enter:no_office": "新しい会社: 建てられるマスがない",
    "enter:no_office_workers": "新しい会社: 通勤圏に雇える人が足りない",
    "enter:owners_short": "新しい会社: 出資が足りない",
    "enter:unprofitable": "新しい会社: 見込みが要る利益率に届かない",
    "enter:unprofitable_site": "新しい会社: 場所を決めると見込みが要る利益率に届かない",
    "enter:no_bank": "新しい会社: 貸す銀行がない",
    "enter:materials": "新しい会社: 工事の資材が手に入らない",
    "grow:owners_short": "建て増し: 出資が足りない",
}
UNMET = (
    ("food", "家計の食料"),
    ("hh_other", "家計の食料の外"),
    ("inputs", "工場の原料と燃料"),
    ("equipment", "工場の設備（建てる・直す）"),
)


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def ratio(a, b, fmt="{:.3f}"):
    return fmt.format(b / a) if a else "-"


def pct(a, b, digits=1):
    """a ÷ b を % で。"""
    return f"{100 * a / b:.{digits}f}%" if b else "-"


def kinds_of(run):
    return (run["summary"].get("collapse") or {}).get("counts", {})


def total(runs, what, segs=SEGS, grps=("other",)):
    """台本の和（sum の what）の、組と体制と期間の合計。"""
    return sum(r["probe"]["sum"].get(f"{what}|{g}|{s}", 0) for r in runs for g in grps for s in segs)


def early(runs, start=0):
    """開いた民営の事業所（start から後に開き、EARLY ターンたった物）の数と、EARLY ターンのうちに閉じたか差し押さえられた数。"""
    opened = closed = seized = 0
    for r in runs:
        end = r["probe"]["turns"]
        for _, _, owner, opened_at, seized_at, closed_at in r["probe"]["life"]:
            if owner != "private" or opened_at < start or opened_at > end - EARLY:
                continue
            opened += 1
            in_time = [at is not None and at - opened_at <= EARLY for at in (seized_at, closed_at)]
            seized += in_time[0]
            closed += any(in_time)
    return opened, closed, seized


def both(o, n, what, per="n", segs=SEGS, grps=("other",), scale=100.0, digits=2, unit="%"):
    """島×ターンの平均（what の和 ÷ per の和）の、切 → 入。"""
    cells = []
    for runs in (o, n):
        bottom = total(runs, per, segs, grps)
        cells.append(f"{scale * total(runs, what, segs, grps) / bottom:.{digits}f}{unit}" if bottom else "-")
    return " → ".join(cells)


def compare(data, arm):
    """切と arm がそろった組の数。"""
    keys = [k for k in sorted(data) if "off" in data[k] and arm in data[k]]
    o, n = [data[k]["off"] for k in keys], [data[k][arm] for k in keys]
    segs = SEGS if arm == "on" else AFTER
    grps = ("other", "planned")
    cpi = [b["probe"]["cpi_mean"] / a["probe"]["cpi_mean"] for a, b in zip(o, n) if a["probe"]["cpi_mean"]]

    def world(runs, what):
        return sum(r["probe"][what] for r in runs)

    def share(runs, side):
        bottom = total(runs, f"condition_{side}_n")
        return total(runs, f"condition_{side}") / bottom if bottom else 0.0

    return {
        "arm": arm,
        "keys": keys,
        "o": o,
        "n": n,
        "segs": segs,
        "collapse": [sum(sum(kinds_of(r).values()) for r in runs) for runs in (o, n)],
        "gdp": world(n, "real_gdp") / world(o, "real_gdp") if o else 0.0,
        "people": world(n, "population") / world(o, "population") if o else 0.0,
        "cpi": cpi,
        "cpi_mid": statistics.median(cpi) if cpi else 0.0,
        "fed": [total(runs, "underfed", segs, grps) for runs in (o, n)],
        "idle": [total(runs, "unemployment", segs, grps) / max(1, total(runs, "n", segs, grps)) for runs in (o, n)],
        "gap": [max((r["probe"]["gap_max"] for r in runs), default=0.0) for runs in (o, n)],
        "spared": total(n, "office_spared", segs) / max(1, total(n, "office_n", segs)),
        "condition": {side: [share(runs, side) for runs in (o, n)] for side in ("state", "power", "private")},
        "early": early(n),
    }


def pair_table(c):
    label = LABELS[c["arm"]]
    lines = [
        f"## 切 → {label}（{len(c['keys'])} / {PAIRS[c['arm']]} 組）",
        "",
        "| 組 | 崩れ | 実質 GDP（最後の 50 ターン平均） | 人口（最後） | 物価指数（最後） | 失業率の平均 "
        "| 食べられた割合 0.95 未満の島×ターン | 事業所（最後のターン） | 防いだ傷み（事業所のある島×ターンの平均） |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    grps = ("other", "planned")
    for key, a, b in zip(c["keys"], c["o"], c["n"]):
        p = [a["probe"], b["probe"]]
        offices = p[1]["track_names"].index("offices")
        cells = [
            f"{key[0]}-s{key[1]}",
            " → ".join(str(sum(kinds_of(r).values())) for r in (a, b)),
            ratio(p[0]["real_gdp"], p[1]["real_gdp"]),
            ratio(p[0]["population"], p[1]["population"], "{:.4f}"),
            " → ".join(f"{d['cpi_mean']:.1f}" for d in p),
            both([a], [b], "unemployment", segs=c["segs"], grps=grps),
            " → ".join(f"{total([r], 'underfed', c['segs'], grps):,}" for r in (a, b)),
            f"{p[1]['track'][-1][offices]:.0f}",
            pct(total([b], "office_spared", c["segs"]), total([b], "office_n", c["segs"])),
        ]
        lines.append("| " + " | ".join(cells) + " |")
    opened, closed, seized = c["early"]
    lines += [
        "",
        f"合計: 崩れ {c['collapse'][0]} → {c['collapse'][1]}、実質 GDP {c['gdp']:.4f} 倍、人口 {c['people']:.4f} 倍、物価指数の比の"
        f"中央値 {c['cpi_mid']:.3f}、失業率 {c['idle'][0]:.2%} → {c['idle'][1]:.2%}、食べられた割合 0.95 未満 {c['fed'][0]:,} → "
        f"{c['fed'][1]:,}、防いだ傷み {c['spared']:.1%}、開いた民営の事業所 {opened} のうち {EARLY} か月以内に閉じたか差し押さえられた物 "
        f"{closed}（うち差し押さえ {seized}）",
    ]
    parts = []
    for name, old in (("ps2-services-1222 と同じ種", True), ("別の種", False)):
        pick = [j for j, (scenario, seed) in enumerate(c["keys"]) if (seed <= FIRST.get(scenario, 2)) == old]
        if pick:
            pair = [sum(sum(kinds_of(runs[j]).values()) for j in pick) for runs in (c["o"], c["n"])]
            parts.append(f"{name}の {len(pick)} 組 {pair[0]} → {pair[1]}")
    return [*lines, "", "崩れを種で分けると: " + "、".join(parts), ""]


def service_table(c):
    """保守の売り買い（入の側だけ、市場経済・混合経済の島）。"""
    n = c["n"]
    lines = [
        f"### 保守の売り買い（{LABELS[c['arm']]}、市場経済・混合経済の島）",
        "",
        "| | " + " | ".join(SEG_LABELS[s] for s in SEGS) + " |",
        "|---|" + "---|" * len(SEGS),
    ]

    def row(label, cell):
        lines.append(f"| {label} | " + " | ".join(cell((s,)) for s in SEGS) + " |")

    def t(what, s):
        return total(n, what, s)

    row("事業所のある島×ターンの割合", lambda s: pct(t("office_n", s), t("n", s)))
    row("事業所のある島の、事業所の数", lambda s: ratio(t("office_n", s), t("offices", s), "{:.2f}"))
    row("事業所のある島の、働き手", lambda s: ratio(t("office_n", s), t("office_workers", s), "{:,.0f}"))
    row("席の埋まった割合", lambda s: pct(t("office_workers", s), t("office_seats", s)))
    row("作った人月のうち売れた割合", lambda s: pct(t("made", s) - t("unused", s), t("made", s)))
    for w, label in WHO.items():
        row(f"{label}: 全部の手間のうち買えた割合", lambda s, w=w: pct(t(f"{w}_hours", s), t(f"{w}_need", s)))
        row(f"{label}: 頼みたい手間のうち買えた割合", lambda s, w=w: pct(t(f"{w}_hours", s), t(f"{w}_asked", s)))
        row(
            f"{label}: 頼みたい手間のうち、お金が足りず頼めなかった割合",
            lambda s, w=w: pct(t(f"{w}_unpaid", s), t(f"{w}_asked", s)),
        )
    row("防いだ傷み（事業所のある島×ターンの平均）", lambda s: pct(t("office_spared", s), t("office_n", s)))
    row("値段 ÷ 平均賃金（事業所のある島）", lambda s: ratio(t("office_n", s), t("office_price", s), "{:.2f}"))
    for k, label in (
        ("office_pay", "事業所の一般の賃金 ÷ 島の平均"),
        ("office_engineer_pay", "事業所の技術者の賃金 ÷ 島の技術者の平均"),
        ("office_quote", "料金 ÷ 新しい事業所の定価"),
    ):
        row(label, lambda s, k=k: ratio(t(f"{k}_n", s), t(k, s), "{:.3f}"))
    row("料金 ÷ GDP", lambda s: pct(t("fee_gdp", s), t("n", s), 3))
    row("防いだ傷み ÷ GDP", lambda s: pct(t("spared_gdp", s), t("n", s), 3))
    row("国の公共事業費のうち保守に使った割合", lambda s: pct(t("works_upkeep", s), t("works_spent_n", s), 2))
    row("品薄（払えるのに買えなかった手間が 1 割以上）の島×ターンの割合", lambda s: pct(t("short", s), t("payable", s)))
    row("オフィス街のうち空いているマス", lambda s: pct(t("zone_empty", s), t("zone_office", s)))
    return [*lines, ""]


def why_table(c):
    """品薄の島×ターンで、力が増えなかったわけ。"""
    counts = {}
    for r in c["n"]:
        for k, v in r["probe"]["why"].items():
            why, seg = k.rsplit("|", 1)
            counts.setdefault(why, {}).setdefault(seg, 0)
            counts[why][seg] += v
    each = {s: sum(v.get(s, 0) for v in counts.values()) for s in SEGS}
    lines = [
        f"### 品薄の島×ターンで、事業所の力が増えなかったわけ（{LABELS[c['arm']]}）",
        "",
        "| わけ | " + " | ".join(f"{SEG_LABELS[s]}（{each[s]:,}）" for s in SEGS) + " |",
        "|---|" + "---|" * len(SEGS),
    ]
    for why, v in sorted(counts.items(), key=lambda kv: -sum(kv[1].values())):
        lines.append(f"| {WHY.get(why, why)} | " + " | ".join(pct(v.get(s, 0), each[s]) for s in SEGS) + " |")
    return [*lines, ""]


def starved_of_offices(w):
    """最後の 120 ターンに、事業所の席が 9 割以上埋まっているのに、頼まれた手間の半分も売れなかった島か。"""
    asked = w["state_asked"] + w["private_asked"]
    return w["workers"] >= 0.9 * w["seats"] > 0 and w["state_hours"] + w["private_hours"] < 0.5 * asked


def stuck_islands(c):
    """席がいっぱいのまま足りない島の名前（starved_of_offices）。"""
    return [
        f"{key[0]}-s{key[1]} 島 {i}"
        for key, r in zip(c["keys"], c["n"])
        for i, windows in r["probe"]["islands"].items()
        if "end" in windows and starved_of_offices(windows["end"])
    ]


def levels(c, what):
    """期間ごとの、what の島×ターンの平均（入の側だけ、市場経済・混合経済の島。事業所のないうちは入らない）。"""
    found = {}
    for s in c["segs"]:
        bottom = total(c["n"], f"{what}_n", (s,))
        if bottom:
            found[s] = total(c["n"], what, (s,)) / bottom
    return found


def dry_months(runs):
    """初めて売れた後のターン数・売り手のいないターン・うち頼む手間のあったターン。"""
    rows = [x for r in runs for x in r["probe"]["gaps"].values()]
    return tuple(sum(x[k] for x in rows) for k in (1, 2, 3))


def moved(runs, kind):
    """相場が大きく動いた回数・その時の事業所・うち 36 ターンのうちに閉じたか差し押さえられた数・見たターン・うち売り手のいないターン。"""
    rows = [x for r in runs for x in r["probe"]["shifts"] if x[0] == kind]
    return len(rows), *(sum(x[k] for x in rows) for k in (5, 6, 7, 8))


def pay_table(c):
    """料金と賃金の決まり（PS-06・PS-15）の効き（入の側だけ、市場経済・混合経済の島）。"""
    n = c["n"]
    lines = [f"### 料金と賃金の決まりの効き（{LABELS[c['arm']]}、市場経済・混合経済の島）", ""]
    stuck = stuck_islands(c)
    lines.append(
        f"- 席がいっぱいのまま、頼まれた手間の半分も売れなかった島（最後の 120 ターン）: {len(stuck)}（{'、'.join(stuck) or 'なし'}）"
    )
    ends = [w["end"] for r in n for w in r["probe"]["islands"].values() if "end" in w]
    asked, sold = (sum(w[f"{who}_{k}"] for w in ends for who in WHO) / 1000 for k in ("asked", "hours"))
    lines.append(f"- 最後の 120 ターンの、頼んだ手間 {asked:,.0f} 人月、売れた手間 {sold:,.0f} 人月（{pct(sold, asked)}）")
    months, dry, wanted = dry_months(n)
    lines.append(
        f"- 初めて売れた後の {months:,} 島×ターンのうち、売り手のいないターン {dry:,}（{pct(dry, months, 2)}。うち頼む手間のあったターン {wanted:,}）"
    )
    for kind, label in (("fall", "15% 以上下がった"), ("rise", "30% 以上上がった")):
        times, there, gone, seen, none = moved(n, kind)
        fees = [x for r in n for x in r["probe"]["shifts"] if x[0] == kind and x[9] is not None]
        edge = f"、料金 ÷ 新しい事業所の定価 の一番低い値の中央 {statistics.median(x[9] for x in fees):.2f}" if fees else ""
        lines.append(
            f"- 技術者の相場 ÷ 平均賃金が 12 ターンで {label}: {times} 回。その後の 36 ターンに、事業所 {there} のうち {gone} が閉じたか"
            f"差し押さえられ（{pct(gone, there)}）、売り手のいないターンは {pct(none, seen)}{edge}"
        )
    lines += ["", "| | " + " | ".join(SEG_LABELS[s] for s in SEGS) + " |", "|---|" + "---|" * len(SEGS)]

    def row(label, top, bottom, digits=1):
        lines.append(f"| {label} | " + " | ".join(pct(top(s), bottom(s), digits) for s in SEGS) + " |")

    def t(what, s):
        return total(n, what, (s,))

    row("赤字の民営の事業所×ターン", lambda s: t("office_red", s), lambda s: t("office_own", s))
    row("働き手はいるのに技術者のいない事業所×ターン", lambda s: t("office_void", s), lambda s: t("offices", s))
    names = ("0.95 まで", "0.95〜1.05", "1.05〜1.10", "1.10〜1.20", "1.20〜1.35", "1.35 より上")
    for k, name in enumerate(names):
        row(
            f"技術者の賃金 ÷ 相場 が {name} の事業所×ターン",
            lambda s, k=k: t(f"office_level_{k}", s),
            lambda s: sum(t(f"office_level_{j}", s) for j in range(len(names))),
        )
    return [*lines, ""]


def hire_table(c):
    """技術者の採用と、案 1（相場より高い事業所でも、新しく雇う人は相場の賃金で入る）を足したと見なした数（入の側だけ、市場経済・混合
    経済の島）。engineer_pay・life・supply・fall の線が外れたときに、案 1 を足して回し直すかを、この表で先に決める（README の読み方 2）。"""
    n = c["n"]
    lines = [
        f"### 技術者の採用と、新しく雇う人が相場の賃金で入ると見なした数（{LABELS[c['arm']]}、市場経済・混合経済の島）",
        "",
        "| | " + " | ".join(SEG_LABELS[s] for s in SEGS) + " |",
        "|---|" + "---|" * len(SEGS),
    ]

    def row(label, cell):
        lines.append(f"| {label} | " + " | ".join(cell(s) for s in SEGS) + " |")

    def t(what, s):
        return total(n, what, (s,))

    row("1 年に新しく席に就いた技術者 ÷ 事業所の技術者", lambda s: pct(12 * t("crew_joined", s), t("crew", s)))
    row("同じ、技術者の賃金が相場の 1.10 倍より高い事業所だけ", lambda s: pct(12 * t("dear_joined", s), t("dear_crew", s)))
    for what, label in (("office_engineer_pay", "今の形"), ("office_alt_pay", "新しく雇う人は相場で入ると見なした物")):
        row(
            f"事業所の技術者の賃金 ÷ 島の技術者の平均: {label}",
            lambda s, what=what: ratio(t(f"{what}_n", s), t(what, s)),
        )
    first = {}  # 閉じ始めてから倒れる物もあるので、初めの 1 回だけ数える
    for j, r in enumerate(n):
        for x in r["probe"]["ended"]:
            if x[2] == "private":
                first.setdefault((j, *x[:2]), x)
    ended = list(first.values())
    dear = [x for x in ended if x[8] is not None and x[8] > LOSS_LEVEL]
    cured = [x for x in dear if x[9] <= LOSS_LEVEL]
    return [
        *lines,
        "",
        f"閉じ始めたか倒れた民営の事業所 {len(ended)} のうち、その前の {EARLY} ターンの技術者の賃金が相場の {LOSS_LEVEL:.2f} 倍より高かった物 "
        f"{len(dear)}、うち、新しく雇う人が相場で入ると見なせば {LOSS_LEVEL:.2f} 倍までだった物 {len(cured)}（{pct(len(cured), len(ended))}）",
        "",
    ]


def island_table(c, worst=20):
    """最後の 120 ターンの、島ごとの買えた割合（下から）と、そのわけ。"""
    rows = []
    for key, r in zip(c["keys"], c["n"]):
        for i, windows in r["probe"]["islands"].items():
            w = windows.get("end")
            if w and w["state_need"] + w["private_need"] > 0:
                got = {who: w[f"{who}_hours"] / w[f"{who}_need"] if w[f"{who}_need"] else None for who in WHO}
                full = (w["state_hours"] + w["private_hours"]) / (w["state_need"] + w["private_need"])
                rows.append((full, f"{key[0]}-s{key[1]} 島 {i}", got, w))
    lines = [
        f"### 島ごとの買えた割合（{LABELS[c['arm']]}、最後の 120 ターン、市場経済・混合経済の {len(rows)} 島）",
        "",
    ]
    if not rows:
        return [*lines, "（島がない）", ""]
    rows.sort(key=lambda x: x[0])
    for who, label in WHO.items():
        v = sorted(x[2][who] for x in rows if x[2][who] is not None)
        if len(v) >= 2:
            q = statistics.quantiles(v, n=10)
            lines.append(
                f"- {label}: 一番下 {v[0]:.0%}、下から 1 割 {q[0]:.0%}、中央 {statistics.median(v):.0%}、上から 1 割 {q[-1]:.0%}、"
                f"2 割に届かない島 {sum(x < 0.2 for x in v)}"
            )
    lines += [
        "",
        f"下から {worst} 島。わけは、品薄の島×ターンの多い順に 3 つ。",
        "",
        "| 島 | 体制 | 買えた割合（全部・国・民営） | 頼んだうち、お金が足りない割合（国・民営） | 事業所の数 | 働き手 ÷ 席 "
        "| 品薄のターン | わけ |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for full, name, got, w in rows[:worst]:
        shares = [f"{full:.0%}"] + ["-" if got[who] is None else f"{got[who]:.0%}" for who in WHO]
        why = sorted(w["why"].items(), key=lambda kv: -kv[1])[:3]
        cells = [
            name,
            w["regime"],
            "・".join(shares),
            "・".join(pct(w[f"{who}_unpaid"], w[f"{who}_asked"], 0) for who in WHO),
            f"{w['offices'] / w['n']:.1f}",
            pct(w["workers"], w["seats"], 0),
            f"{w['short']} / {w['n']}",
            "、".join(f"{k} {v}" for k, v in why) or "-",
        ]
        lines.append("| " + " | ".join(cells) + " |")
    return [*lines, ""]


def stuck_pay(rows):
    """技術者の席の 5 割以上が事業所の席で、技術者の失業率が 3 割以上なのに、技術者の賃金 ÷ 平均賃金が 3 年続けて下がらなかったか。"""
    run = 0
    for (_, before, _, _), (_, now, idle, part) in zip(rows, rows[1:]):
        run = run + 1 if part >= 0.5 and idle >= 0.3 and now >= before else 0
        if run >= 3:
            return True
    return False


def skilled_table(c):
    """技術者を取り合う形（1 年おきの記録）。技術者が余っても、賃金が下がらなくなっていないかを見る。"""
    rows = {f"{key[0]}-s{key[1]} 島 {i}": seen for key, r in zip(c["keys"], c["n"]) for i, seen in r["probe"]["skilled"].items()}
    parts = sorted(part for seen in rows.values() for *_, part in seen if part > 0)
    lines = [f"### 技術者のうち事業所が雇う割合（{LABELS[c['arm']]}、市場経済・混合経済の {len(rows)} 島、1 年おき）", ""]
    if len(parts) < 2:
        return [*lines, "（事業所の雇う技術者がいない）", ""]
    many = [name for name, seen in rows.items() if any(part >= 0.5 for *_, part in seen)]
    stuck = [name for name, seen in rows.items() if stuck_pay(seen)]
    return [
        *lines,
        f"- 事業所の雇う島×年の割合: 中央 {statistics.median(parts):.0%}、上から 1 割 {statistics.quantiles(parts, n=10)[-1]:.0%}、"
        f"一番高い所 {parts[-1]:.0%}",
        f"- 5 割以上の年がある島: {len(many)}（{'、'.join(many[:12]) or 'なし'}{' ほか' if len(many) > 12 else ''}）",
        f"- そのうち、技術者の失業率が 3 割以上なのに、技術者の賃金 ÷ 平均賃金が 3 年続けて下がらなかった島: {len(stuck)}"
        f"（{'、'.join(stuck) or 'なし'}）。見直し #9834 の問い（PS-15 の相場は、事業所を除いた平均）",
        "",
    ]


def effect_table(c):
    """切 → 入の、傷み・直し・設備の割合・公共事業費・技術者・機械・停電（市場経済・混合経済の島）。"""
    o, n = c["o"], c["n"]
    lines = [
        f"### 傷みと直し・公共事業費・技術者・機械（切 → {LABELS[c['arm']]}、市場経済・混合経済の島）",
        "",
        "| | " + " | ".join(SEG_LABELS[s] for s in SEGS) + " |",
        "|---|" + "---|" * len(SEGS),
    ]

    def row(label, *args, **kwargs):
        lines.append(f"| {label} | " + " | ".join(both(o, n, *args, segs=(s,), **kwargs) for s in SEGS) + " |")

    row("設備の傷み ÷ GDP", "wear_gdp", digits=3)
    row("設備の直し ÷ GDP", "repair_gdp", digits=3)
    row("国の施設の設備の割合", "condition_state", "condition_state_n")
    row("国の発電所の設備の割合", "condition_power", "condition_power_n")
    row("民営の施設の設備の割合", "condition_private", "condition_private_n")
    row("国の施設の直しを頼む月のうち、お金が足りず削られた月", "works_cut_n", "works_n")
    row("うち、保守にもお金を取り置いていた月", "works_pushed_n", "works_n")
    row("削られた額 ÷ 国の施設の直しの額（島×ターンの平均）", "works_cut", "works_n")
    row("うち、保守を先にしたせいで足りない分の上限", "works_pushed", "works_n")
    row(
        "傷んだ国の施設（8 割未満）の直しが削られた施設×ターン（1 島×ターンあたり）", "works_cut_worn", scale=1, digits=4, unit=""
    )
    row("技術者の失業率", "engineer_unemployment")
    row("技術者の賃金 ÷ 平均賃金", "engineer_wage", scale=1, digits=3, unit="")
    row("発電所の、雇いたい技術者のうち雇えた割合", "power_engineers", "power_engineers_wanted")
    row("工場の、雇いたい技術者のうち雇えた割合", "industry_engineers", "industry_engineers_wanted")
    row("事業所の、雇いたい技術者のうち雇えた割合", "office_engineers", "office_engineers_wanted")
    row("停電（足りない電力の割合）", "power_short")
    row("失業率", "unemployment")
    row("失業率が 20% を超えた島×ターン（市場経済）", "jobless_market", "n_market")
    row("失業率が 20% を超えた島×ターン（混合経済）", "jobless_mixed", "n_mixed")
    lines.append(
        "| 機械の産出の比（全部の島） | "
        + " | ".join(ratio(*(total(runs, "machinery_made", (s,), ("other", "planned")) for runs in (o, n))) for s in SEGS)
        + " |"
    )
    lines.append(
        "| 市場で売れた機械の量の比 | "
        + " | ".join(ratio(*(total(runs, "machinery_sold", (s,)) for runs in (o, n))) for s in SEGS)
        + " |"
    )
    lines.append(
        "| 実質の産出の比 | " + " | ".join(ratio(*(total(runs, "real_output", (s,)) for runs in (o, n))) for s in SEGS) + " |"
    )
    lines.append(
        "| 実質 GDP の和の比 | " + " | ".join(ratio(*(total(runs, "real_gdp", (s,)) for runs in (o, n))) for s in SEGS) + " |"
    )
    return [*lines, ""]


def step_table(c):
    """入にした前後の動き（切 → 途中から入。直後の 12 ターンは 1 ターンずつ。#9741 と同じ見方）。"""
    spans = [("前の 12 ターン", -12, 0)]
    spans += [(f"{k} ターン目", k - 1, k) for k in range(1, 13)]
    spans += [("13〜24", 12, 24), ("25〜36", 24, 36), ("37〜60", 36, 60), ("61〜120", 60, 120), ("121〜", 120, None)]
    lines = [
        f"### 入にした前後の動き（切 → 途中から入、{len(c['keys'])} 組）",
        "",
        "実質 GDP と物価指数は 途中から入 ÷ 切 の、組の中央値（一番下〜一番上）。事業所・参入・倒産と撤退は組の合計（1 ターンあたり）。",
        "",
        "| 入にしてから | 実質 GDP | 物価指数 | 失業率（切 → 入） | 技術者の失業率（切 → 入） | 事業所 | 事業所のある島 "
        "| 頼んだ手間のうち買えた割合 | 値段 ÷ 平均賃金 | 防いだ傷み | 民営の参入（切 → 入） | 倒産と撤退（切 → 入） "
        "| 飢えで亡くなった人（切 → 入） |",
        "|" + "---|" * 13,
    ]
    for label, a, b in spans:
        sums, means, rates = {}, {}, {"real_gdp": [], "cpi": []}
        for x, y in zip(c["o"], c["n"]):
            got = {}
            for arm, r in (("off", x), ("mid", y)):
                p = r["probe"]
                k = p["start"] - 1  # 入にした最初のターンの行
                part = p["track"][max(0, k + a) : None if b is None else k + b]
                for j, name in enumerate(p["track_names"]):
                    values = [v[j] for v in part if v[j] is not None]
                    if values:
                        got[(arm, name)] = statistics.fmean(values)
                        sums[(arm, name)] = sums.get((arm, name), 0) + got[(arm, name)]
                        means.setdefault((arm, name), []).append(got[(arm, name)])
            for name, found in rates.items():
                if got.get(("off", name)) and ("mid", name) in got:
                    found.append(got[("mid", name)] / got[("off", name)])

        def mid(arm, name, fmt="{:.2%}", means=means):
            v = means.get((arm, name))
            return fmt.format(statistics.fmean(v)) if v else "-"

        cells = [label]
        for name in ("real_gdp", "cpi"):
            v = rates[name]
            cells.append(f"{statistics.median(v):.3f}（{min(v):.3f}〜{max(v):.3f}）" if v else "-")
        for name in ("unemployment", "engineer_unemployment"):
            cells.append(f"{mid('off', name)} → {mid('mid', name)}")
        cells += [f"{sums.get(('mid', k), 0):,.1f}" for k in ("offices", "office_islands")]
        cells.append(pct(sums.get(("mid", "hours"), 0), sums.get(("mid", "asked"), 0)))
        cells += [mid("mid", "price_wage", "{:.2f}"), mid("mid", "spared")]
        for name in ("entries", "failures", "starved"):
            cells.append(f"{sums.get(('off', name), 0):,.1f} → {sums.get(('mid', name), 0):,.1f}")
        lines.append("| " + " | ".join(cells) + " |")
    return [*lines, ""]


def life_table(c):
    lines = [f"### 事業所の開業と廃業（{LABELS[c['arm']]}）", ""]
    opened = [x for r in c["n"] for x in r["probe"]["life"]]
    private = [x for x in opened if x[2] == "private"]
    grown = total(c["n"], "office_grown")
    lines.append(
        f"開いた事業所 {len(opened)}（うち民営 {len(private)}）、建て増し {grown:,.0f}、差し押さえ {sum(x[4] is not None for x in opened)}、"
        f"閉じた物 {sum(x[5] is not None for x in opened)}。"
    )
    firsts = []
    for r in c["n"]:
        first = {}
        for i, _, _, at, _, _ in r["probe"]["life"]:
            first[i] = min(at, first.get(i, at))
        base = 1 if c["arm"] == "on" else r["probe"]["start"]
        firsts += [at - base + 1 for at in first.values()]
    if len(firsts) >= 2:
        q = statistics.quantiles(firsts, n=10)
        lines.append(
            f"1 つ目の事業所が動き出すまで（入にしてからのターン）: 下から 1 割 {q[0]:.0f}、中央 {statistics.median(firsts):.0f}、"
            f"上から 1 割 {q[-1]:.0f}（{len(firsts)} 島）。"
        )
    logs = {}
    for r in c["n"]:
        for k, v in r["probe"]["logs"].items():
            if k.startswith("grow_"):
                name = k.split("|")[0]
                logs[name] = logs.get(name, 0) + v
    if logs:
        lines.append(
            "建て増しが止まったわけ（事業所×ターン）: "
            + "、".join(f"{k[5:]} {v:,}" for k, v in sorted(logs.items(), key=lambda x: -x[1]))
        )
    return [*lines, ""]


def closure_table(c):
    """民営の施設の参入・倒産・撤退（切 → 入）。事業所を除いた数で、料金を次の支払いの見込みに入れたことで閉じる施設が
    増えていないかを見る（見直し #9769 の「測りで見ればよい所」の 1）。"""
    kinds = (
        ("新しい会社（事業所を除く。建て増しは入れない）", ("private_entry", "private_entry_small"), "office_entry"),
        ("倒産（事業所を除く）", ("facility_bankrupt",), "office_facility_bankrupt"),
        ("撤退（赤字が続いて閉じる。事業所を除く）", ("facility_closing",), "office_facility_closing"),
    )

    def count(run, names, segs=SEGS):
        logs = run["probe"]["logs"]
        return sum(logs.get(f"{k}|{g}|{s}", 0) for k in names for g in ("other", "planned") for s in segs)

    lines = [
        f"### 民営の施設の参入・倒産・撤退（切 → {LABELS[c['arm']]}、全部の島の数）",
        "",
        "| | " + " | ".join(SEG_LABELS[s] for s in SEGS) + " | 1 組あたりの差（標準誤差） |",
        "|---|" + "---|" * (len(SEGS) + 1),
    ]
    for label, names, mine in kinds:
        cells = []
        for s in SEGS:
            pair = [sum(count(r, names, (s,)) - count(r, (mine,), (s,)) for r in runs) for runs in (c["o"], c["n"])]
            cells.append(f"{pair[0]:,} → {pair[1]:,}")
        gaps = [
            count(b, names, c["segs"]) - count(b, (mine,), c["segs"]) - count(a, names, c["segs"]) for a, b in zip(c["o"], c["n"])
        ]
        error = f"{statistics.stdev(gaps) / len(gaps) ** 0.5:.1f}" if len(gaps) >= 2 else "-"
        cells.append(f"{statistics.fmean(gaps):+.1f}（{error}）" if gaps else "-")
        lines.append(f"| {label} | " + " | ".join(cells) + " |")
    office = [
        " | ".join(str(sum(count(r, (k,), (s,)) for r in c["n"])) for s in SEGS)
        for k in ("office_facility_bankrupt", "office_facility_closing")
    ]
    lines += [f"| 事業所の倒産（入だけ） | {office[0]} | |", f"| 事業所の撤退（入だけ） | {office[1]} | |"]
    return [*lines, ""]


def after_table(data):
    """切り替えたターンから後だけの崩れ（前に当たった島も、後で当たれば数える）。"""
    keys = [k for k in sorted(data) if all(a in data[k] for a in ("off", "mid", "on"))]
    got = {a: {"hits": 0, "hit_turns": 0} for a in ("off", "mid", "on")}
    for k in keys:
        for a, acc in got.items():
            r = data[k][a]
            for kind in kinds_of(r):  # 崩れに数えない動き（技術の広まり）は外す
                for what in acc:
                    acc[what] += r["probe"]["after"][what].get(kind, 0)
    return [
        f"### 切り替えたターンから後だけの崩れ（{len(keys)} 組）",
        "",
        "| | 切 | 途中から入 | 建国から入 |",
        "|---|---|---|---|",
        "| 当たった島×種類 | " + " | ".join(str(got[a]["hits"]) for a in got) + " |",
        "| 当たった島×種類×ターン | " + " | ".join(str(got[a]["hit_turns"]) for a in got) + " |",
        "",
    ]


def kind_table(c):
    o, n = c["o"], c["n"]
    counts = [{}, {}]
    goods = [{}, {}]
    for side, runs in enumerate((o, n)):
        for r in runs:
            for k, v in kinds_of(r).items():
                counts[side][k] = counts[side].get(k, 0) + v
            for k, v in r["probe"]["after"]["goods"].items():
                goods[side][k] = goods[side].get(k, 0) + v
    cases = [{}, {}]  # 崩れの 1 件（島×種類）に名前の挙がった財ごとの件数
    for side, runs in enumerate((o, n)):
        for r in runs:
            for hit in r["summary"]["collapse"]["found"]:
                for good in hit["what"]:
                    k = f"{hit['kind']}・{good}"
                    cases[side][k] = cases[side].get(k, 0) + 1
    listed = sorted(set(cases[0]) | set(cases[1]), key=lambda k: (-abs(cases[1].get(k, 0) - cases[0].get(k, 0)), k))[:12]
    kinds = sorted(set(counts[0]) | set(counts[1]))
    names = sorted(set(goods[0]) | set(goods[1]), key=lambda k: -abs(goods[1].get(k, 0) - goods[0].get(k, 0)))[:12]
    return [
        f"### 崩れの種類（切 → {LABELS[c['arm']]}）",
        "",
        "、".join(f"{k} {counts[0].get(k, 0)} → {counts[1].get(k, 0)}" for k in kinds) or "なし",
        "",
        "崩れの件数を財ごとに見た物（1 件に財がいくつか並ぶことがある。差の大きい順）: "
        + ("、".join(f"{k} {cases[0].get(k, 0)} → {cases[1].get(k, 0)}" for k in listed) or "なし"),
        "",
        "品切れと取引の止まりの、財ごとの島×ターン（差の大きい順）: "
        + ("、".join(f"{k} {goods[0].get(k, 0):,} → {goods[1].get(k, 0):,}" for k in names) or "なし"),
        "",
    ]


def unmet_table(c):
    lines = [
        f"### 参考の欄「買いたい量のうち買えなかった割合」（会議 #9482 の結論 #9614。切 → {LABELS[c['arm']]}、市場経済・混合経済の島）",
        "",
        "島×ターンごとの割合の平均。設備の保守の注文は、どの分けにも入れていない。",
        "",
        "| 分け | " + " | ".join(SEG_LABELS[s] for s in SEGS) + " |",
        "|---|" + "---|" * len(SEGS),
    ]
    for cat, label in UNMET:
        cells = []
        for s in SEGS:
            pair = []
            for runs in (c["o"], c["n"]):
                key = f"{cat}|other|{s}"
                bottom = sum(r["probe"]["unmet_n"].get(key, 0) for r in runs)
                top = sum(r["probe"]["unmet_sum"].get(key, 0) for r in runs)
                pair.append(f"{top / bottom:.4f}" if bottom else "-")
            cells.append(" → ".join(pair))
        lines.append(f"| {label} | " + " | ".join(cells) + " |")
    return [*lines, ""]


def verdicts(c, wrong):
    arm, mid = c["arm"], c["arm"] == "mid"
    whole = len(c["keys"]) == PAIRS[arm] and not wrong
    prefix = "mid_" if mid else ""

    def line(name, ok, note):
        return {"id": prefix + name, "verdict": "hold" if not whole else ("pass" if ok else "fail"), "note": note}

    def inside(what, low, high):
        """期間ごとの平均が、どれも low〜high か（数えた期間がなければ外）。"""
        found = levels(c, what)
        text = "、".join(f"{SEG_LABELS[s]} {v:.3f}" for s, v in found.items()) or "事業所がない"
        return bool(found) and all(low <= v <= high for v in found.values()), text

    (o_c, n_c), (o_f, n_f) = c["collapse"], c["fed"]
    limit = max(1.1 * o_f, o_f + 30)
    opened, closed, _ = c["early"]
    stuck = stuck_islands(c)
    months, dry, _ = dry_months(c["n"])
    times, there, gone, seen, none = moved(c["n"], "fall")
    out = [
        line("gap", c["gap"][1] <= max(c["gap"][0], 1e-9), f"一番大きい差 切 {c['gap'][0]:g} → {c['gap'][1]:g}"),
        line("collapse", n_c - o_c <= WIDE[arm], f"切 {o_c} → {n_c}（{n_c - o_c:+d}）"),
        line("growth", c["gdp"] >= 0.98 and c["people"] >= 0.98, f"実質 GDP {c['gdp']:.4f} 倍、人口 {c['people']:.4f} 倍"),
        line("cpi", bool(c["cpi"]) and c["cpi_mid"] <= 1.05, f"比の中央値 {c['cpi_mid']:.3f}（{len(c['cpi'])} 組）"),
        line("underfed", n_f <= limit, f"切 {o_f:,} → {n_f:,}（内に収める上限 {limit:,.0f}）"),
        line("life", opened > 0 and closed * 3 <= opened, f"開いた {opened} のうち {closed}（{pct(closed, opened)}）"),
        line("full_short", len(stuck) <= FULL_SHORT[arm], f"{len(stuck)}（{'、'.join(stuck) or 'なし'}）"),
        line("fee", *inside("office_quote", *FEE)),
        line("engineer_pay", *inside("office_engineer_pay", *ENGINEER_PAY)),
        line("supply", months > 0 and dry <= DRY * months, f"{months:,} 島×ターンのうち {dry:,}（{pct(dry, months, 2)}）"),
        line(
            "fall",
            gone * 3 <= there and none <= FALL_DRY * seen,
            f"下がった {times} 回。事業所 {there} のうち閉じた物 {gone}（{pct(gone, there)}）、売り手のいないターン {pct(none, seen)}",
        ),
    ]
    if mid:
        n = c["n"]
        there = total(n, "office_n", ("s4",)) / max(1, total(n, "n", ("s4",)))
        ok = c["spared"] >= 0.05 and there >= 0.5
        out.append(
            line("used", ok, f"防いだ傷み {c['spared']:.1%}、切り替えの 60 ターン後から、事業所のある島×ターン {there:.0%}")
        )
        return out
    state, power = c["condition"]["state"], c["condition"]["power"]
    return [
        *out,
        line("spared", c["spared"] >= 0.05, f"{c['spared']:.1%}"),
        line("unemployment", c["idle"][1] <= c["idle"][0] + 0.005, f"{c['idle'][0]:.2%} → {c['idle'][1]:.2%}"),
        line("state_kit", state[1] >= state[0] - 0.01, f"{state[0]:.2%} → {state[1]:.2%}"),
        line("power_kit", power[1] >= power[0] - 0.01, f"{power[0]:.2%} → {power[1]:.2%}"),
    ]


def right(arm, p):
    """回しの設定が、腕の名前のとおりか。"""
    start = FLIP.get(p["turns"])
    return (
        p["arm"] == arm
        and p["start"] == start
        and p["switch"] == (arm != "off")
        and p["flipped"] == (start if arm == "mid" else None)
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest")
    ap.add_argument("--out")
    a = ap.parse_args()
    with open(a.manifest, encoding="utf-8") as fh:
        man = json.load(fh)
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(a.manifest))
    data, wrong = {}, {"off": [], "on": [], "mid": []}
    for name, info in sorted(man["runs"].items()):
        m = RUN.match(name)
        if not m:
            continue
        got = {}
        for p in info.get("artifacts", {}).values():
            if p.endswith(".ps3.json"):
                got["probe"] = load(base, p)
            elif p.endswith(".json"):
                got["summary"] = load(base, p)
        if "probe" in got and "summary" in got:
            if not right(m["arm"], got["probe"]):
                wrong[m["arm"]].append(name)
            data.setdefault((m["scenario"], int(m["seed"])), {})[m["arm"]] = got
    lines, found = [], []
    for arm in ("on", "mid"):
        c, bad = compare(data, arm), wrong["off"] + wrong[arm]
        found += verdicts(c, bad)
        if len(c["keys"]) != PAIRS[arm]:
            lines.append(f"（{LABELS[arm]}は {len(c['keys'])} / {PAIRS[arm]} 組しかそろっていないので、その線の判定は保留）\n")
        if bad:
            lines.append(f"（回しの設定が腕の名前と合わない物があるので、{LABELS[arm]}の判定は保留: {', '.join(bad)}）\n")
        if not c["keys"]:
            continue
        lines += [
            *pair_table(c),
            *service_table(c),
            *pay_table(c),
            *hire_table(c),
            *life_table(c),
            *closure_table(c),
            *why_table(c),
            *island_table(c),
            *skilled_table(c),
            *effect_table(c),
            *kind_table(c),
            *unmet_table(c),
        ]
        if arm == "mid":
            lines += [*after_table(data), *step_table(c)]
    head = ["## 線", "", "| 線 | 判定 | 数 |", "|---|---|---|"]
    head += [f"| {x['id']} | {x['verdict']} | {x['note']} |" for x in found]
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join([*head, "", *lines]) + "\n")
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump({"lines": found}, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
