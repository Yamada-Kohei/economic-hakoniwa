"""w405-treasury-trade-fx-1227 の集計: 国庫直轄の商社の外貨を、政府の契約と国債のための外貨と分けて持つ切り替え
FX-115（fx.split_treasury_trade）の切と入を 32 組で比べ、回す前に決めた線 6 本（tally.json）を判定する。

- 線: 外貨が足りずに減らした輸入・実質 GDP と人口・食べられた割合・崩れの数・物価・借金
- 参考: 12 ターン目の経済体制（市場・混合・計画）ごとの実質 GDP・失業率・借金・輸入と輸出・外貨、国の契約と外国の国債、
  独立採算の対照（8 組）と並べた表、買えなかった割合（会議 #9614）、ログの種類、崩れの種類
"""

import argparse
import json
import os
import re
import statistics

RUN = re.compile(r"^w405-(?P<arm>off|on|self)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
PAIRS = 32
ARMS = ("off", "on")
REGIMES = {"market": "市場経済", "mixed": "混合経済", "planned": "計画経済"}
PERIODS = {
    "t1_60": "1〜60",
    "t61_120": "61〜120",
    "t121_180": "121〜180",
    "t181_300": "181〜300",
    "t301_end": "301〜",
}
YEAR = 12
COLLAPSE_ROOM = FED_ROOM = 42
DEBT_ROOM = 0.15
CATS = (("food", "家計の食料"), ("hh_other", "家計のほかの物"), ("inputs", "施設の原料"), ("build", "工事の資材"), ("repair", "直しの部品"))
WHYS = {
    "money": "外貨が足りない",
    "none": "狙いどおり買えた",
    "sellers": "売り手がいない",
    "price": "値段が合わない",
    "ships": "船が足りない",
    "capacity": "商社の扱える量",
    "fx_priority": "外貨を先の財に取り置いた",
}
HOLDERS = {"gov": "政府（契約と国債の分）", "gov:trade": "国庫の貿易の分", "cb": "中央銀行", "bank": "市中銀行", "facility": "施設（独立採算の商社など）"}
LOG_LIST = 25


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def counts(run):
    return (run["summary"].get("collapse") or {}).get("counts") or {}


def total(runs, name, *parts):
    """probe の表 name の、キーの部分が parts と合う数の和（None はどれでも、組はそのどれか）。"""
    wanted = [None if x is None else x if isinstance(x, tuple) else (x,) for x in parts]
    out = 0
    for r in runs:
        for key, value in r["probe"][name].items():
            cells = key.split("|")
            if all(want is None or cell in want for want, cell in zip(wanted, cells, strict=False)):
                out += value
    return out


def times(off, on, digits=3):
    return f"{on / off:.{digits}f}" if off else "-"


def debt_ratio(runs, conv="conv", eco=None):
    """最後の 12 ターンの終わりの借金 ÷ その 12 ターンの GDP（組の合計どうし）。"""
    debt = gdp = 0
    for r in runs:
        last = r["probe"]["turns"] // YEAR
        debt += total([r], "years", conv, eco, str(last), "debt")
        gdp += total([r], "years", conv, eco, str(last), "gdp")
    return debt / gdp if gdp else 0.0


def last_years(runs, name, conv, eco, years=4):
    """最後の years × 12 ターンの、組ごとの和（名前 name）。"""
    out = 0
    for r in runs:
        last = r["probe"]["turns"] // YEAR
        out += sum(total([r], "years", conv, eco, str(y), name) for y in range(last - years + 1, last + 1))
    return out


def by_regime(runs_of, arms):
    """経済体制ごとの表（替えた島。arms の順に列を並べる）。比は初めの腕（切）に対する物。"""
    lines = ["| 替えた島 | 見た物 | " + " | ".join(arms) + " |", "|---|---|" + "---|" * len(arms)]

    def row(where, label, values, fmt="{:,.0f}", ratio=True):
        cells = [fmt.format(values[0])]
        cells += [fmt.format(v) + (f"（{times(values[0], v)}）" if ratio else "") for v in values[1:]]
        lines.append(f"| {where} | {label} | " + " | ".join(cells) + " |")

    for eco, where in (*REGIMES.items(), (None, "全部")):
        runs = [runs_of[a] for a in arms]
        row(where, "外貨が足りずに減らした輸入（品×月）", [total(x, "imports", "conv", eco, None, "money") for x in runs])
        row(where, "輸入の品×月", [total(x, "imports", "conv", eco) for x in runs])
        row(where, "実質 GDP の和（全期間）", [total(x, "sums", "conv", eco, None, "real") for x in runs])
        row(where, "実質 GDP の和（最後の 48 ターン）", [last_years(x, "real", "conv", eco) for x in runs])
        for label, part in (("全期間", None), ("最後の 48 ターン", 4)):
            if part is None:
                pairs = [(total(x, "sums", "conv", eco, None, "unemployment"), total(x, "sums", "conv", eco, None, "n")) for x in runs]
            else:
                pairs = [(last_years(x, "unemployment", "conv", eco), last_years(x, "n", "conv", eco)) for x in runs]
            row(where, f"失業率の平均（{label}）", [s / n if n else 0 for s, n in pairs], "{:.4f}", False)
        row(where, "借金 ÷ 年の GDP（最後）", [debt_ratio(x, "conv", eco) for x in runs], "{:.3f}", False)
        row(where, "輸入の額の和", [total(x, "sums", "conv", eco, None, "imports") for x in runs])
        row(where, "輸出の額の和", [total(x, "sums", "conv", eco, None, "exports") for x in runs])
        row(where, "食べられた割合が 0.95 未満の島×ターン", [total(x, "sums", "conv", eco, None, "underfed") for x in runs])
        want = [total(x, "contract", eco, None, "want") for x in runs]
        for name, label in (("short", "国の契約の、届かなかった割合"), ("short:fx", "うち、外貨を買えなかったため"), ("short:money", "うち、国庫のお金が足りないため")):
            short = [total(x, "contract", eco, None, name) for x in runs]
            row(where, label, [s / w if w else 0 for s, w in zip(short, want, strict=True)], "{:.4f}", False)
        row(where, "政府の外国の国債（最後の時価、契約と国債の島）", [sum(r["probe"]["bonds_end"].get(e, 0) for r in x for e in ([eco] if eco else REGIMES)) for x in runs])
        n = [total(x, "sums", "conv", eco, None, "n") for x in runs]
        row(where, "政府の外国の国債（時価の、島×ターンの平均）", [total(x, "sums", "conv", eco, None, "bonds") / k if k else 0 for x, k in zip(runs, n, strict=True)])
        for h, label in HOLDERS.items():
            row(where, f"外貨の持ち高の平均: {label}", [total(x, "held", "conv", eco, None, h) / k if k else 0 for x, k in zip(runs, n, strict=True)])
        row(where, "国庫のお金の平均", [total(x, "sums", "conv", eco, None, "treasury") / k if k else 0 for x, k in zip(runs, n, strict=True)])
        row(where, "国庫直轄の商社の口座に残ったお金の平均（0 のはず）", [total(x, "sums", "conv", eco, None, "stuck") / k if k else 0 for x, k in zip(runs, n, strict=True)])
        row(where, "商社の数の平均", [total(x, "traders", "conv", eco) / k if k else 0 for x, k in zip(runs, n, strict=True)], "{:.3f}", False)
        same = [total(x, "regimes", "conv", eco, eco) if eco else 0 for x in runs]
        if eco:
            row(where, "はじめの体制のままの割合（島×ターン）", [s / k if k else 0 for s, k in zip(same, n, strict=True)], "{:.3f}", False)
    return lines


def report(pairs, trios):
    runs = {arm: [p[arm] for p in pairs.values()] for arm in ARMS}

    def both(name, *parts):
        return [total(runs[arm], name, *parts) for arm in ARMS]

    lines = [
        f"## 切 → 入（{len(pairs)} / {PAIRS} 組）",
        "",
        "| 組 | 替えた島で、外貨が足りずに減らした輸入 | 崩れ | 実質 GDP（替えた島、最後の 50 ターン平均） | 実質 GDP（世界） | 人口（最後） | 物価指数の比 |",
        "|---|---|---|---|---|---|---|",
    ]
    cpi = []
    for (scenario, seed), p in sorted(pairs.items()):
        a, b = p["off"], p["on"]
        wait = [total([r], "imports", "conv", None, None, "money") for r in (a, b)]
        cpi.append(b["probe"]["cpi_mean"] / a["probe"]["cpi_mean"] if a["probe"]["cpi_mean"] else 0.0)
        lines.append(
            f"| {scenario}-s{seed} | {wait[0]:,} → {wait[1]:,}（{times(*wait)}） "
            f"| {sum(counts(a).values())} → {sum(counts(b).values())} "
            f"| {times(a['probe']['real_gdp']['conv'], b['probe']['real_gdp']['conv'], 4)} "
            f"| {times(a['probe']['real_gdp']['world'], b['probe']['real_gdp']['world'], 4)} "
            f"| {times(a['probe']['population']['world'], b['probe']['population']['world'], 4)} | {cpi[-1]:.3f} |"
        )
    wait = both("imports", "conv", None, None, "money")
    fed = both("sums", None, None, None, "underfed")
    falls = [sum(sum(counts(r).values()) for r in runs[arm]) for arm in ARMS]
    gdp = {w: [sum(r["probe"]["real_gdp"][w] for r in runs[arm]) for arm in ARMS] for w in ("conv", "world")}
    people = [sum(r["probe"]["population"]["world"] for r in runs[arm]) for arm in ARMS]
    middle = statistics.median(cpi) if cpi else 0.0
    debt = [debt_ratio(runs[arm]) for arm in ARMS]
    whole = len(pairs) == PAIRS
    fed_limit = max(1.1 * fed[0], fed[0] + FED_ROOM)

    def line(name, ok, note):
        return {"id": name, "verdict": "hold" if not whole else ("pass" if ok else "fail"), "note": note}

    def moved(a):
        return f"切 {a[0]:,.0f} → 入 {a[1]:,.0f}（{times(*a)} 倍）"

    verdicts = [
        line("effect", wait[0] > 0 and wait[1] <= 0.7 * wait[0], moved(wait)),
        line(
            "growth",
            all(v[0] > 0 and v[1] >= 0.98 * v[0] for v in gdp.values()) and people[1] >= 0.98 * people[0],
            f"実質 GDP 替えた島 {times(*gdp['conv'], 4)} 倍・世界 {times(*gdp['world'], 4)} 倍、人口 {times(*people, 4)} 倍",
        ),
        line("underfed", fed[1] <= fed_limit, f"{moved(fed)}。内に収める上限 {fed_limit:,.0f}"),
        line("collapse", falls[1] <= falls[0] + COLLAPSE_ROOM, f"切 {falls[0]} → 入 {falls[1]}（{falls[1] - falls[0]:+d}）"),
        line("cpi", 0 < middle <= 1.05, f"比の中央値 {middle:.3f}（{len(cpi)} 組）"),
        line("debt", debt[1] <= debt[0] + DEBT_ROOM, f"切 {debt[0]:.3f} → 入 {debt[1]:.3f}（{debt[1] - debt[0]:+.3f}）"),
    ]

    lines += ["", "### 経済体制ごと（線の外。かっこの中は切に対する比。体制は 12 ターン目の物）", ""]
    lines += by_regime(runs, ARMS)
    if trios:
        three = {arm: [t[arm] for t in trios.values()] for arm in ("off", "on", "self")}
        names = "、".join(f"{s}-s{n}" for s, n in sorted(trios))
        lines += ["", f"### 独立採算の対照と並べた表（{len(trios)} 組: {names}）", "", "self は、切のまま商社を国営の独立採算に替えた物。", ""]
        lines += by_regime(three, ("off", "on", "self"))
        lines += ["", "| 組 | 実質 GDP（替えた島、最後の 50 ターン）入÷切 | 対照÷切 | 世界 入÷切 | 対照÷切 | 崩れ 切・入・対照 |", "|---|---|---|---|---|---|"]
        for (scenario, seed), t in sorted(trios.items()):
            g = {a: t[a]["probe"]["real_gdp"] for a in t}
            falls3 = "・".join(str(sum(counts(t[a]).values())) for a in ("off", "on", "self"))
            lines.append(
                f"| {scenario}-s{seed} | {times(g['off']['conv'], g['on']['conv'], 4)} | {times(g['off']['conv'], g['self']['conv'], 4)} "
                f"| {times(g['off']['world'], g['on']['world'], 4)} | {times(g['off']['world'], g['self']['world'], 4)} | {falls3} |"
            )

    table = ["", "### 参考（線の外）", "", "| 見た物 | 切 | 入 | 入÷切 |", "|---|---|---|---|"]

    def row(label, pair, fmt="{:,.0f}"):
        table.append(f"| {label} | {fmt.format(pair[0])} | {fmt.format(pair[1])} | {times(*pair)} |")

    whys = sorted({k.split("|")[3] for arm in ARMS for r in runs[arm] for k in r["probe"]["imports"]})
    for conv, where in (("conv", "替えた島"), ("rest", "ほかの島")):
        for w in whys:
            row(f"{where}の輸入の品×月: {WHYS.get(w, w)}", both("imports", conv, None, None, w))
        for p, label in PERIODS.items():
            row(f"{where}で、外貨が足りずに減らした輸入（{label}）", both("imports", conv, None, p, "money"))
            row(f"{where}の実質 GDP の和（{label}）", both("sums", conv, None, p, "real"))
            n, un = both("sums", conv, None, p, "n"), both("sums", conv, None, p, "unemployment")
            row(f"{where}の失業率の平均（{label}）", [u / k if k else 0 for u, k in zip(un, n, strict=True)], "{:.4f}")
        row(f"{where}の輸入の額", both("sums", conv, None, None, "imports"))
        row(f"{where}の輸出の額", both("sums", conv, None, None, "exports"))
        for event, what in (("trader_opened", "民営の商社の参入"), ("trader_opened_state", "国営の商社の開き直し"), ("facility_bankrupt", "倒産"), ("facility_closed", "閉鎖")):
            row(f"{where}の{what}", both("events", conv, None, event))
    row("飢えで亡くなった人", [sum(r["probe"]["starved"] for r in runs[arm]) for arm in ARMS])
    row("貿易のお金の突き合わせの外れ（0 のはず）", [sum(r["probe"]["problems"] for r in runs[arm]) for arm in ARMS])
    for name, label in (("nationalized", "国営に替えた商社"), ("deals", "結んだ国の契約"), ("paid", "国営に替える時に払った額")):
        row(label, [sum(r["probe"]["setup"].get(name, 0) for r in runs[arm]) for arm in ARMS])
    lines += table
    lines += [
        "",
        "### 参考の欄「買いたい量のうち買えなかった割合」（会議 #9482 の結論 #9614。121 ターン目から）",
        "",
        "| 分け | 切の平均 | 入の平均 | 20% 以上の島×ターン | 50% 以上の島×ターン |",
        "|---|---|---|---|---|",
    ]
    late = tuple(PERIODS)[2:]
    for grp, where in (("other", "計画経済でない"), ("planned", "計画経済")):
        for cat, name in CATS:
            part = (cat, grp, late)
            n, sums = both("unmet_n", *part), both("unmet_sum", *part)
            mean = [s / k if k else 0.0 for s, k in zip(sums, n, strict=True)]
            t20, t50 = both("unmet_tail20", *part), both("unmet_tail50", *part)
            lines.append(f"| {where}・{name} | {mean[0]:.4f} | {mean[1]:.4f} | {t20[0]:,} → {t20[1]:,} | {t50[0]:,} → {t50[1]:,} |")
    logs = {k for arm in ARMS for r in runs[arm] for k in r["probe"]["log_kinds"]}
    rows = sorted(((both("log_kinds", k), k) for k in logs), key=lambda x: (-abs(x[0][1] - x[0][0]), x[1]))
    lines += ["", f"### ログの種類（差の大きい順に {LOG_LIST} 行）", "", "| 種類 | 切 → 入 | 入÷切 |", "|---|---|---|"]
    lines += [f"| {k} | {v[0]:,} → {v[1]:,} | {times(*v)} |" for v, k in rows[:LOG_LIST]]
    kinds = sorted({k for arm in ARMS for r in runs[arm] for k, v in counts(r).items() if v})
    lines += ["", "### 崩れの種類", "", "| 種類 | 切 → 入 |", "|---|---|"]
    lines += [f"| {k} | {sum(counts(r).get(k, 0) for r in runs['off'])} → {sum(counts(r).get(k, 0) for r in runs['on'])} |" for k in kinds]
    return lines, verdicts


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    with open(a.manifest, encoding="utf-8") as fh:
        man = json.load(fh)
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(a.manifest))
    data = {}
    for name, info in sorted(man["runs"].items()):
        m = RUN.match(name)
        if not m:
            continue
        run = {}
        for p in info.get("artifacts", {}).values():
            key = "probe" if p.endswith(".w405.json") else "summary" if p.endswith(".json") else None
            if key:
                run[key] = load(base, p)
        if len(run) == 2:
            data.setdefault((m["scenario"], int(m["seed"])), {})[m["arm"]] = run
    pairs = {k: v for k, v in data.items() if set(ARMS) <= set(v)}
    trios = {k: v for k, v in pairs.items() if "self" in v}
    lines, verdicts = report(pairs, trios)
    switches = {arm: sorted({json.dumps(p[arm]["probe"].get("switch")) for p in pairs.values()}) for arm in ARMS}
    lines += ["", f"切り替え（どの回しも同じなら腕ごとに 1 つ）: 切 {'／'.join(switches['off'])}、入 {'／'.join(switches['on'])}"]
    if len(pairs) != PAIRS:
        lines.insert(0, f"（{len(pairs)} / {PAIRS} 組しかそろっていないので、判定は保留）\n")
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump({"lines": verdicts}, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
