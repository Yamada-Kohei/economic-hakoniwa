"""w330-ship-cap2-1222 の集計: 輸送船の値段の上げ止め（FX-110）と、商社の荷を買った値段で数える形（FX-106）
の 3 通り（base・capgdp・capall）× full 16 組を組ごとに並べ、回す前に決めた合格線（tally.json）を判定する。

- 上げ止めの線（id が cap_ で始まる）は capgdp ÷ base。数える物は ship_cap_probe.py の <名前>.cap.json と、
  simulate の --out（崩れの数）。
- 船が足りない・造船所の 2 本は、「決めた幅」と「組ごとの差から出した標準誤差の 2 倍」の大きいほうの内なら合格。
  2 倍が 40% を超えたら、決められない（hold）。
- 商社の荷の数え方の線（cargo_ は capgdp ÷ base、profit_ は capall ÷ capgdp）は、cargo_record.py の
  <名前>.cargo.json を、この台本に写した cargo_tally.py の部品で数える。
- 16 組のうち 1 つでも、その線で比べる arm の出力が無ければ、保留（hold）にする。"""

import argparse
import json
import math
import os
import re
import statistics
from collections import Counter
from typing import Any

# ここから「荷の数え方の部品」の終わりまでは、cargo_tally.py（スレッド「運ぶ途中の荷で GDP が膨らむのを直す」の部品）の写し
LAST = 50  # 実質の産出を足す、最後のターンの数
GAP = 0.001  # GDP の 2 つの側の食い違いの、関門の線（hakoniwa_core/gate.py の GDP_GAP）

GDP_LINES = (
    (
        "cargo_gap",
        "GDP の生産の側と支出の側の食い違い（gdp.gap のいちばん大きい値）が、上げ止め＋gdp 入で、関門の線 0.001 と"
        "両方切の値の大きいほう以下",
    ),
    (
        "cargo_jump",
        "月の GDP（その腕の統計の値）が前の 6 か月の中央値の 1.5 倍を超えた島×ターン（25 ターン目から、full 16 組の合計）"
        "が、上げ止め＋gdp 入で、両方切の 110% と +30 の大きいほうの内",
    ),
    (
        "cargo_ship_jump",
        "同じ跳ねのうち、はみ出した分の半分以上が輸送船（島で造った分の額と、商社の船の値差）だった物が、上げ止め＋gdp"
        " 入で両方切の半分（端数は切り上げ）以下",
    ),
    (
        "cargo_negative",
        "GDP（その腕の統計の値）がマイナスの島×ターン（full 16 組の合計）が、上げ止め＋gdp 入で 0 件",
    ),
)

PROFIT_LINES = (
    (
        "profit_growth",
        "gdp＋profit 入の、最後の 50 ターンの実質の産出と最後のターンの人口（full 16 組の合計）が、どちらも gdp だけ入の"
        " 98% 以上（どちらの腕も上げ止め入）",
    ),
    ("profit_collapse", "gdp＋profit 入の崩れの数の合計（full 16 組）が、gdp だけ入 +30 の内"),
    (
        "profit_cpi",
        "最後のターンの物価指数（島の平均）の、gdp＋profit 入 ÷ gdp だけ入 の中央値（full 16 組）が 0.95〜1.05",
    ),
    (
        "profit_taxes",
        "国の税収（物価指数 100 に直した額、全部の島×ターン、full 16 組の合計）が、gdp＋profit 入で gdp だけ入の 98% 以上",
    ),
    (
        "profit_jobs",
        "失業率の平均（全部の島×ターン、full 16 組）が、gdp＋profit 入で gdp だけ入 +0.5 ポイントの内",
    ),
    (
        "profit_negative",
        "GDP（その腕の統計の値）がマイナスの島×ターン（full 16 組の合計）が、gdp＋profit 入で 0 件",
    ),
)


def _sum(d: dict, prefix: str = "") -> float:
    return sum(v for k, v in d.items() if k.startswith(prefix))


def _last(cargo: dict) -> float:
    rows = cargo["real_output"]
    turns = sorted(int(t) for t in rows)[-LAST:]
    return sum(rows[str(t)] for t in turns)


def totals(data: dict, arm: str, needs: tuple[str, ...]) -> dict[str, Any]:
    """腕 arm の、needs の腕が全部そろっている組の合計。"""
    out: dict[str, Any] = {
        "pairs": 0,
        "collapse": 0,
        "output": 0.0,
        "population": 0,
        "gap": 0.0,
        "jumps": 0,
        "ship_jumps": 0,
        "negative": 0,
        "taxes": 0.0,
        "unemployment": 0.0,
        "rows": 0,
        "cpi": {},
    }
    for key, arms in sorted(data.items()):
        if any(a not in arms for a in needs):
            continue
        c = arms[arm]["cargo"]
        # その腕の統計の数え方で見た跳ね（gdp が入の腕は買った値段の列、切の腕は島の値段の列）
        view = "cost" if arms[arm].get("at_cost") else "price"
        out["pairs"] += 1
        out["collapse"] += arms[arm].get("collapse", 0)
        out["output"] += _last(c)
        out["population"] += c["population"]
        out["gap"] = max(out["gap"], c["gap_max"])
        out["jumps"] += c["jumps"].get(f"{view}|1.5", 0)
        out["ship_jumps"] += c["jumps_ship"].get(f"{view}|1.5", 0)
        out["negative"] += c["negative"].get("reported", 0)
        out["taxes"] += _sum(c["sums"], "taxes|")
        out["unemployment"] += _sum(c["sums"], "unemployment|")
        out["rows"] += _sum(c["island_turns"])
        out["cpi"][key] = c["cpi_mean"]
    return out


def judge(data: dict, lines: tuple, *, off: str, base: str, arm: str, whole: bool) -> list[dict]:
    """線の判定（tally-result.json の lines の形）。whole は組が全部そろっているか。"""
    needs = tuple(dict.fromkeys((off, base, arm)))
    o, b, a = (totals(data, x, needs) for x in (off, base, arm))

    def share(x: float, y: float) -> float:
        return x / y if y else 0.0

    ratios = [a["cpi"][k] / b["cpi"][k] for k in a["cpi"] if b["cpi"].get(k)]
    cpi = statistics.median(ratios) if ratios else 0.0
    unemployment = {n: share(t["unemployment"], t["rows"]) for n, t in (("b", b), ("a", a))}
    jump_limit = max(1.1 * b["jumps"], b["jumps"] + 30)
    checks = {
        "growth": (
            share(a["output"], b["output"]) >= 0.98 and share(a["population"], b["population"]) >= 0.98,
            f"実質の産出 {share(a['output'], b['output']):.4f} 倍、人口 {share(a['population'], b['population']):.4f} 倍",
        ),
        "collapse": (
            a["collapse"] <= b["collapse"] + 30,
            f"{b['collapse']} → {a['collapse']}（{a['collapse'] - b['collapse']:+d}。両方切 {o['collapse']}）",
        ),
        "cpi": (bool(ratios) and 0.95 <= cpi <= 1.05, f"中央値 {cpi:.4f}（{len(ratios)} 組）"),
        "gap": (a["gap"] <= max(b["gap"], GAP), f"最大 {b['gap']:.6f} → {a['gap']:.6f}"),
        "jump": (
            a["jumps"] <= jump_limit,
            f"{b['jumps']:,} → {a['jumps']:,}（内に収める上限 {jump_limit:,.0f}）",
        ),
        "ship_jump": (
            a["ship_jumps"] <= (o["ship_jumps"] + 1) // 2,
            f"両方切 {o['ship_jumps']:,} → {a['ship_jumps']:,}（内に収める上限 {(o['ship_jumps'] + 1) // 2:,}）",
        ),
        "negative": (a["negative"] == 0, f"両方切 {o['negative']:,} → {a['negative']:,}"),
        "taxes": (share(a["taxes"], b["taxes"]) >= 0.98, f"{share(a['taxes'], b['taxes']):.4f} 倍"),
        "jobs": (
            unemployment["a"] <= unemployment["b"] + 0.005,
            f"{unemployment['b'] * 100:.2f}% → {unemployment['a'] * 100:.2f}%",
        ),
    }
    out = []
    for name, _label in lines:
        ok, note = checks[name.split("_", 1)[1]]
        out.append({"id": name, "verdict": "hold" if not whole else "pass" if ok else "fail", "note": note})
    return out


def table(data: dict, arms: tuple[str, ...]) -> list[str]:
    """参考の表（線の外）。腕ごとの合計を並べる。額は物価指数 100 に直した物、中身は台本の部品の説明を見る。"""
    whole = {k: v for k, v in data.items() if all(a in v for a in arms)}
    head = "| | " + " | ".join(arms) + " |"
    lines = ["### 商社の荷の数え方（FX-106）の参考", "", head, "|---|" + "---|" * len(arms)]

    def row(label: str, pick: Any, fmt: str = "{:,.0f}") -> None:
        lines.append(f"| {label} | " + " | ".join(fmt.format(pick(a)) for a in arms) + " |")

    def over(a: str, field: str, prefix: str = "") -> float:
        return sum(_sum(v[a]["cargo"][field], prefix) for v in whole.values())

    def plain(a: str, field: str) -> float:
        return sum(v[a]["cargo"][field] for v in whole.values())

    row("島×ターン", lambda a: over(a, "island_turns"))
    for share in (1, 5, 10, 50):
        row(f"2 つの数え方の差が GDP の {share}% 以上の島×ターン", lambda a, s=share: over(a, "diff_share", f"{s}|"))
        row("　うち輸送船だけで", lambda a, s=share: over(a, "diff_ship_share", f"{s}|"))
    row("GDP の順位が数え方で変わる島×ターン", lambda a: plain(a, "rank_moved"))
    row("　3 位以上", lambda a: plain(a, "rank_moved3"))
    for view, label in (("price", "島の値段で数えた GDP"), ("cost", "買った値段で数えた GDP")):
        for line in (1.3, 1.5, 2.0):
            row(
                f"{label}が前の 6 か月の中央値の {line} 倍を超えた島×ターン",
                lambda a, k=f"{view}|{line}": over(a, "jumps", k),
            )
            row("　うち輸送船の分が半分以上", lambda a, k=f"{view}|{line}": over(a, "jumps_ship", k))
        row(
            f"{label}のいちばん大きい跳ね（倍）",
            lambda a, w=view: max((v[a]["cargo"]["largest"][w] for v in whole.values()), default=0.0),
            "{:,.2f}",
        )
        row(f"{label}がマイナスの島×ターン", lambda a, w=view: over(a, "negative", w))
    for item, label in (
        ("tax", "商社の法人税"),
        ("dividend", "商社の配当（国営は国庫への納付）"),
        ("profit", "商社の税の前の損益"),
        ("sales", "商社の売上"),
        ("debt", "商社の借金（島×ターンの和）"),
        ("arrears", "商社の税の未払い（島×ターンの和）"),
    ):
        row(f"{label}（物価指数 100 に直した額、百万）", lambda a, i=item: over(a, "trader", f"{i}|") / 1e6)
    for item, label in (
        ("loss_turns", "商社の合計が赤字の島×ターン"),
        ("stopped_turns", "働く人のいない商社の施設×ターン"),
        ("arrears_turns", "商社に税の未払いがある島×ターン"),
    ):
        row(label, lambda a, i=item: over(a, "trader", f"{i}|"))
    for item, label in (("taxes", "国の税収"), ("imports", "輸入"), ("exports", "輸出")):
        row(f"{label}（物価指数 100 に直した額、百万）", lambda a, i=item: over(a, "sums", f"{i}|") / 1e6)
    row(
        "失業率の平均（%）",
        lambda a: 100 * over(a, "sums", "unemployment|") / max(1.0, over(a, "island_turns")),
        "{:.3f}",
    )
    return [*lines, ""]


judge_cargo, cargo_table = judge, table
# 荷の数え方の部品の終わり

NAME = re.compile(r"^sc2-(?P<arm>base|capgdp|capall)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
ARMS = ("base", "capgdp", "capall")
LABEL = {"base": "①両方切", "capgdp": "②上げ止め＋GDP の数え方", "capall": "③＋商社の損益"}
PAIRS = 16
STEP = 16  # ship_cap_probe.py の分布の区切りと同じ
UNCLEAR = 0.40  # 標準誤差の 2 倍がこれを超えたら決めない
SUMS = (
    "watched",
    "wanting",
    "wanting_over",
    "ship_short",
    "ship_short_all",
    "no_shipping",
    "fleet_sum",
    "fleet_end",
    "orders",
    "ordered",
    "delivered",
    "bids",
    "bids_cut",
    "orders_late",
    "orders_at_top",
    "orders_at_cost",
    "orders_below_cost",
    "refused",
    "foreign_cut",
    "ship_landed",
    "ship_held",
    "ship_held_turns",
    "ship_written",
    "foreign_freight",
    "flow",
    "got",
    "money",
    "arrived",
    "output",
    "real_gdp",
    "gdp",
    "population",
    "turns",
    "yards",
    "yards_idle",
    "yards_seized",
    "ships_made",
)
SPREADS = ("over", "full_own", "freight", "yard_cost", "gone", "yard_fail")


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def point(hist, share):
    """分布（対数の区切り → 数）の、下から share の所の区切りの真ん中の値。"""
    rows = sorted((int(k), v) for k, v in hist.items())
    total, seen = sum(v for _, v in rows), 0
    for k, v in rows:
        seen += v
        if seen >= share * total:
            return 2 ** ((k + 0.5) / STEP)
    return 0.0


def total(rows):
    """1 つの arm の、組の合計。"""
    t = dict.fromkeys(SUMS, 0)
    t["collapse"] = 0
    for k in SPREADS:
        t[k] = Counter()
    for r in rows:
        for k in SUMS:
            t[k] += r["cap"][k]
        t["collapse"] += r["collapse"]
        for k in SPREADS:
            t[k].update(r["cap"][k])
    return t


def ratio(a, b):
    return a / b if b else (1.0 if not a else math.inf)


def change(rows, key):
    """組 (base, 入) の並びから、合計の比 − 1 と、組ごとの差から出したその標準誤差。"""
    before = [r[0]["cap"][key] for r in rows]
    gaps = [r[1]["cap"][key] - r[0]["cap"][key] for r in rows]
    if len(rows) < 2 or not sum(before):
        return 0.0, math.inf
    return sum(gaps) / sum(before), math.sqrt(len(rows)) * statistics.stdev(gaps) / sum(before)


def lost(t, kind):
    """施設 kind の、差し押さえ・差し押さえのまま取り壊し・そのほかでなくなった数。"""
    return "・".join(str(t["gone"].get(f"{kind}|{how}", 0)) for how in ("seized", "torn", "left"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest")
    ap.add_argument("--out")
    a = ap.parse_args()
    with open(a.manifest, encoding="utf-8") as fh:
        man = json.load(fh)
    base_dir = man.get("work_dir") or os.path.dirname(os.path.abspath(a.manifest))
    runs = {arm: {} for arm in ARMS}
    for name, info in sorted(man["runs"].items()):
        m = NAME.match(name)
        if not m:
            continue
        out = {}
        for p in info.get("artifacts", {}).values():
            if p.endswith(".cap.json"):
                out["cap"] = load(base_dir, p)
            elif p.endswith(".cargo.json"):
                out["cargo"] = load(base_dir, p)
            elif p.endswith(".json"):
                out["summary"] = load(base_dir, p)
        if not {"cap", "cargo", "summary"} <= out.keys():
            continue
        out["scenario"] = m["scenario"]
        out["collapse"] = sum(((out["summary"].get("collapse") or {}).get("counts") or {}).values())
        runs[m["arm"]][f"{m['scenario']}-s{m['seed']}"] = out
    whole = {arm: len(runs[arm]) == PAIRS for arm in ARMS}
    both = sorted(set(runs["base"]) & set(runs["capgdp"]))
    tot = {arm: total([runs[arm][p] for p in both if p in runs[arm]]) for arm in ARMS}

    lines = [
        "## 組ごと（①両方切 → ②上げ止め＋GDP の数え方）",
        "",
        "| 組 | 船の値段が上限の 1.5 倍を超えた島×ターン（151〜） | 船が足りずに荷を残した島×ターン（151〜） "
        "| 届いた輸入（倍） | 外貨で止まった輸入の割合 | 崩れ | 実質の産出（倍） | 人口（倍） | 物価指数（倍） "
        "| 船団（最後） | 動いている造船所（所×ターン、151〜） | 造った船（隻、151〜） "
        "| 海運業の差し押さえ・取り壊し・そのほかの撤退 |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    cpis, outputs = [], []
    for p in both:
        b, c = runs["base"][p], runs["capgdp"][p]
        x, y = b["cap"], c["cap"]
        cpis.append(ratio(y["cpi_mean"], x["cpi_mean"]))
        outputs.append(ratio(y["output"], x["output"]))
        lines.append(
            f"| {p} | {x['over']['1.5']:,} → {y['over']['1.5']:,} | {x['ship_short']:,} → {y['ship_short']:,} | "
            f"{ratio(y['arrived'], x['arrived']):.3f} | {ratio(x['money'], x['flow']):.1%} → "
            f"{ratio(y['money'], y['flow']):.1%} | {b['collapse']} → {c['collapse']} | {outputs[-1]:.3f} | "
            f"{ratio(y['population'], x['population']):.3f} | {cpis[-1]:.3f} | "
            f"{x['fleet_end']:g} → {y['fleet_end']:g} | {x['yards']:,} → {y['yards']:,} | "
            f"{x['ships_made']:g} → {y['ships_made']:g} | {lost(x, 'shipping')} → {lost(y, 'shipping')} |"
        )

    def cells(text):
        return " | ".join(text(tot[arm], runs[arm]) if runs[arm] else "なし" for arm in ARMS)

    rows = [
        ("そろった組の数", lambda t, r: str(len(r))),
        ("船の値段 ÷ 上限が 1.1 倍を超えた島×ターン（151〜）", lambda t, r: f"{t['over']['1.1']:,}"),
        ("同じく 1.5 倍", lambda t, r: f"{t['over']['1.5']:,}"),
        ("同じく 3 倍", lambda t, r: f"{t['over']['3.0']:,}"),
        ("同じく 10 倍", lambda t, r: f"{t['over']['10.0']:,}"),
        ("船の値段を見た島×ターン（151〜）", lambda t, r: f"{t['watched']:,}"),
        ("海運業が船を買いに出ていた島×ターン（うち 1.1 倍超）", lambda t, r: f"{t['wanting']:,}（{t['wanting_over']:,}）"),
        ("船を休まず使ったときの自分の船の運賃 ÷ 物価の真ん中・90% 点", lambda t, r: f"{point(t['full_own'], 0.5):,.0f}・{point(t['full_own'], 0.9):,.0f}"),
        ("実際の自分の船の運賃 ÷ 物価の真ん中・90% 点", lambda t, r: f"{point(t['freight'], 0.5):,.0f}・{point(t['freight'], 0.9):,.0f}"),
        ("船が足りずに荷を残した島×ターン（151〜・全部）", lambda t, r: f"{t['ship_short']:,}・{t['ship_short_all']:,}"),
        ("海運業のない島×ターン（151〜）", lambda t, r: f"{t['no_shipping']:,}"),
        ("船団の隻数（ターンの平均・最後）", lambda t, r: f"{ratio(t['fleet_sum'], t['turns']):,.1f}・{t['fleet_end']:g}"),
        ("前注文の件数・隻数・引き渡した隻数", lambda t, r: f"{t['orders']}・{t['ordered']:g}・{t['delivered']:g}"),
        ("**上げ止めが効いた回数**（151〜。切の arm は、入なら効くはずだった回数）: 市場の指値が上限で止まった ÷ 指値を決めた", lambda t, r: f"{t['bids_cut']:,} ÷ {t['bids']:,}"),
        ("　前注文（151〜）: 上限で頼んだ・造る費用で頼んだ・造る費用より安く頼んだ ÷ 件数", lambda t, r: f"{t['orders_at_top']}・{t['orders_at_cost']}・{t['orders_below_cost']} ÷ {t['orders_late']}"),
        ("　どの造船所の費用も上限を超えて、頼めなかった回数（151〜）", lambda t, r: f"{t['refused']:,}"),
        ("　島の船の値段が外国の値段より高い島×ターン（151〜。入の arm は外国の値段で外国の船の運賃を数える）", lambda t, r: f"{t['foreign_cut']:,}"),
        ("**動いている造船所**（造船所×ターン、151〜）・うち前注文を持たない・差し押さえ中", lambda t, r: f"{t['yards']:,}・{t['yards_idle']:,}・{t['yards_seized']:,}"),
        ("**造った船**（隻、151〜）", lambda t, r: f"{t['ships_made']:,.1f}"),
        ("造船所の差し押さえ・取り壊し・そのほかでなくなった数", lambda t, r: lost(t, "yard")),
        (
            "　差し押さえになった造船所（151〜）の、前の 12 ターンの注文: なかった・いちばん新しい注文が造る費用以下・それより高い",
            lambda t, r: "・".join(str(t["yard_fail"].get(how, 0)) for how in ("none", "cost", "more")),
        ),
        ("海運業の差し押さえ・取り壊し・そのほかでなくなった数", lambda t, r: lost(t, "shipping")),
        ("商社の差し押さえ・取り壊し・そのほかでなくなった数", lambda t, r: lost(t, "trader")),
        ("商社の輸送船: 着いた輸入（隻、151〜）・手元に船のある島×ターンと、その隻数の平均（151〜）・廃棄（隻、全部）", lambda t, r: f"{t['ship_landed']:,.1f}・{t['ship_held_turns']:,}（{ratio(t['ship_held'], t['ship_held_turns']) if t['ship_held_turns'] else 0:.2f} 隻）・{t['ship_written']:,.1f}"),
        ("外国の船に払った運賃 ÷ 物価（151〜、億）", lambda t, r: f"{t['foreign_freight'] / 1e8:,.1f}"),
        ("造船所の費用 ÷ 上限の真ん中・90% 点", lambda t, r: f"{point(t['yard_cost'], 0.5):.2f}・{point(t['yard_cost'], 0.9):.2f}"),
        ("商社が流そうとした輸入のうち市場に出せた割合・外貨で止まった割合", lambda t, r: f"{ratio(t['got'], t['flow']):.1%}・{ratio(t['money'], t['flow']):.1%}"),
        ("届いた輸入（①に対する倍）", lambda t, r: f"{ratio(t['arrived'], tot['base']['arrived']):.3f}"),
        ("実質の産出・実質 GDP・名目 GDP（最後の 50 ターンの平均、①に対する倍）", lambda t, r: "・".join(f"{ratio(t[k], tot['base'][k]):.3f}" for k in ("output", "real_gdp", "gdp"))),
        ("人口（最後、①に対する倍）", lambda t, r: f"{ratio(t['population'], tot['base']['population']):.3f}"),
        ("崩れ", lambda t, r: str(t["collapse"])),
    ]
    lines += [
        "",
        "## 3 通りの合計",
        "",
        "| 数えた物 | " + " | ".join(LABEL[arm] for arm in ARMS) + " |",
        "|---|---|---|---|",
        *(f"| {label} | {cells(text)} |" for label, text in rows),
        "",
    ]

    verdicts = []

    def judge(key, ok, note, unclear=False):
        done = held and not unclear
        verdicts.append({"id": key, "verdict": ("pass" if ok else "fail") if done else "hold", "note": note})

    held = whole["base"] and whole["capgdp"]
    b, c = tot["base"], tot["capgdp"]
    two = [(runs["base"][p], runs["capgdp"][p]) for p in both]
    judge(
        "cap_price",
        c["over"]["1.5"] * 3 <= b["over"]["1.5"],
        f"{b['over']['1.5']:,} → {c['over']['1.5']:,}（見た島×ターン {b['watched']:,} → {c['watched']:,}）",
    )
    fb, fc = point(b["full_own"], 0.9), point(c["full_own"], 0.9)
    judge("cap_freight", fc <= fb * 1.05, f"{fb:,.0f} → {fc:,.0f}（{ratio(fc, fb):.3f} 倍）")
    grew, error = change(two, "ship_short")
    judge(
        "cap_short",
        grew <= max(0.05, 2 * error),
        f"{b['ship_short']:,} → {c['ship_short']:,}（{grew:+.1%}、標準誤差の 2 倍 {2 * error:.1%}）",
        unclear=2 * error > UNCLEAR,
    )
    fewer, spread = change(two, "yards")
    made, wide = change(two, "ships_made")
    judge(
        "cap_yards",
        fewer >= -max(0.10, 2 * spread) and made >= -max(0.10, 2 * wide),
        f"動いている造船所 {b['yards']:,} → {c['yards']:,}（{fewer:+.1%}、標準誤差の 2 倍 {2 * spread:.1%}）・"
        f"造った船 {b['ships_made']:,.1f} → {c['ships_made']:,.1f}（{made:+.1%}、標準誤差の 2 倍 {2 * wide:.1%}）",
        unclear=2 * max(spread, wide) > UNCLEAR,
    )
    judge("cap_imports", c["arrived"] >= b["arrived"] * 0.97, f"{ratio(c['arrived'], b['arrived']):.3f} 倍")
    mb, mc = ratio(b["money"], b["flow"]), ratio(c["money"], c["flow"])
    judge("cap_money", mc <= mb + 0.02, f"{mb:.1%} → {mc:.1%}")
    judge("cap_collapse", c["collapse"] <= b["collapse"] + 30, f"{b['collapse']} → {c['collapse']}")
    error = statistics.stdev(outputs) / math.sqrt(len(outputs)) if len(outputs) > 1 else 0.0
    grown, people = ratio(c["output"], b["output"]), ratio(c["population"], b["population"])
    judge(
        "cap_growth",
        grown >= 0.98 and people >= 0.98,
        f"実質の産出 {grown:.3f} 倍（組ごとの比の平均の標準誤差 {error:.3f}）・人口 {people:.3f} 倍",
    )
    middle = statistics.median(cpis) if cpis else 0.0
    judge("cap_cpi", 0 < middle <= 1.05, f"中央値 {middle:.3f}")
    bad, notes = [], []
    for scene in sorted({runs["base"][p]["scenario"] for p in both}):
        mine = [p for p in both if runs["base"][p]["scenario"] == scene]
        sb, sc = (total([runs[arm][p] for p in mine]) for arm in ("base", "capgdp"))
        r, d = ratio(sc["output"], sb["output"]), sc["collapse"] - sb["collapse"]
        notes.append(f"{scene} {r:.3f} 倍・{d:+d}")
        if r < 0.95 or d > 20:
            bad.append(scene)
    judge("cap_scenes", not bad, "、".join(notes))

    data = {}
    for arm in ARMS:
        for p, r in runs[arm].items():
            data.setdefault(p, {})[arm] = {
                "cargo": r["cargo"],
                "collapse": r["collapse"],
                "at_cost": arm in ("capgdp", "capall"),
            }
    verdicts += judge_cargo(data, GDP_LINES, off="base", base="base", arm="capgdp", whole=held)
    three = held and whole["capall"]
    verdicts += judge_cargo(data, PROFIT_LINES, off="base", base="capgdp", arm="capall", whole=three)
    lines += cargo_table(data, ARMS)

    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump({"lines": verdicts}, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
