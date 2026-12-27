"""w394-chemicals-price-1227 の集計: 化学品の値段（W-394）と売れない値札（W-410）を直す切り替え 3 つ（MK-61・MK-62・MK-63）を、
切・はじめの 2 つだけ入（recipe）・3 つとも入（all）の 32 組で比べ、回す前に決めた線 15 本（tally.json）を判定する。

- 線: 化学品の 2 倍超・同じ値札で売れない月（all だけ）・消費財の不足・実質 GDP と人口・食べられた割合・崩れの数・物価・全部の品の不足
- 参考: 化学品が切れて止まった施設、倒産、作り方ごとの施設、財ごとの不足と値段、買えなかった割合（会議 #9614）、ログと崩れの種類
"""

import argparse
import json
import os
import re
import statistics

RUN = re.compile(r"^w394-(?P<arm>off|recipe|all)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
TRIOS = 32
ARMS = ("off", "recipe", "all")
NAMES = {"off": "切", "recipe": "はじめの 2 つ（MK-61・62）", "all": "3 つとも"}
PERIODS = {
    "t1_60": "1〜60",
    "t61_120": "61〜120",
    "t121_180": "121〜180",
    "t181_300": "181〜300",
    "t301_end": "301〜",
}
COLLAPSE_ROOM = FED_ROOM = 42
CATS = (("food", "家計の食料"), ("hh_other", "家計のほかの物"), ("inputs", "施設の原料"), ("build", "工事の資材"), ("repair", "直しの部品"))
KINDS = {"farm": "農場", "consumer_goods_factory": "消費財工場", "food_factory": "食品工場", "textile_mill": "繊維工場"}
EVENTS = {
    "private_entry": "民営の参入",
    "facility_bankrupt": "倒産",
    "facility_closing": "閉鎖入り",
    "facility_closed": "閉鎖",
}
GOODS = {
    "chemicals": "化学品",
    "consumer_goods": "消費財",
    "fuel": "燃料",
    "iron_scrap": "鉄くず",
    "building_materials": "建材",
    "wood": "木材",
    "steel": "鋼鉄",
    "clothing": "衣料",
    "grain": "穀物",
    "fish": "魚",
    "meat": "肉",
    "food": "加工食品",
}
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


def report(trios):
    runs = {arm: [t[arm] for t in trios.values()] for arm in ARMS}

    def every(name, *parts):
        return [total(runs[arm], name, *parts) for arm in ARMS]

    lines = [
        f"## 切 → はじめの 2 つ → 3 つとも（{len(trios)} / {TRIOS} 組）",
        "",
        "| 組 | 化学品が初めの 2 倍を超えた島×ターン | 同じ値札で 2 か月以上売れない月 | 消費財の足りない割合の和 | 崩れ | 実質 GDP（最後の 50 ターン平均、÷切） | 人口（最後、÷切） | 物価指数（÷切） |",
        "|---|---|---|---|---|---|---|---|",
    ]
    cpi = {"recipe": [], "all": []}
    for (scenario, seed), t in sorted(trios.items()):
        probe = {a: t[a]["probe"] for a in ARMS}
        for a in cpi:
            cpi[a].append(probe[a]["cpi_mean"] / probe["off"]["cpi_mean"] if probe["off"]["cpi_mean"] else 0.0)
        three = [
            " → ".join(f"{total([t[a]], 'high', '2', 'chemicals'):,}" for a in ARMS),
            " → ".join(f"{total([t[a]], 'stuck'):,}" for a in ARMS),
            " → ".join(f"{total([t[a]], 'lack', 'consumer_goods', 'other'):,.0f}" for a in ARMS),
            " → ".join(str(sum(counts(t[a]).values())) for a in ARMS),
            "・".join(times(probe["off"]["real_gdp"], probe[a]["real_gdp"], 4) for a in cpi),
            "・".join(times(probe["off"]["population"], probe[a]["population"], 4) for a in cpi),
            "・".join(f"{cpi[a][-1]:.3f}" for a in cpi),
        ]
        lines.append(f"| {scenario}-s{seed} | " + " | ".join(three) + " |")

    chem = every("high", "2", "chemicals")
    stuck = every("stuck")
    cg = every("lack", "consumer_goods", "other")
    lack = every("lack", None, "other")
    fed = every("underfed")
    falls = [sum(sum(counts(r).values()) for r in runs[arm]) for arm in ARMS]
    gdp = [sum(r["probe"]["real_gdp"] for r in runs[arm]) for arm in ARMS]
    people = [sum(r["probe"]["population"] for r in runs[arm]) for arm in ARMS]
    whole = len(trios) == TRIOS
    fed_limit = max(1.1 * fed[0], fed[0] + FED_ROOM)

    def line(name, ok, note):
        return {"id": name, "verdict": "hold" if not whole else ("pass" if ok else "fail"), "note": note}

    verdicts = []
    for k, arm in ((2, "all"), (1, "recipe")):

        def moved(a, k=k):
            return f"切 {a[0]:,.0f} → 入 {a[k]:,.0f}（{times(a[0], a[k])} 倍）"

        middle = statistics.median(cpi[arm]) if cpi[arm] else 0.0
        verdicts.append(line(f"{arm}_chem", chem[k] <= 0.8 * chem[0], moved(chem)))
        if arm == "all":
            verdicts.append(line("all_stuck", stuck[k] <= 0.5 * stuck[0], moved(stuck)))
        verdicts += [
            line(f"{arm}_consumer", cg[k] <= 0.95 * cg[0], moved(cg)),
            line(
                f"{arm}_growth",
                gdp[0] > 0 and gdp[k] >= 0.98 * gdp[0] and people[k] >= 0.98 * people[0],
                f"実質 GDP {times(gdp[0], gdp[k], 4)} 倍、人口 {times(people[0], people[k], 4)} 倍",
            ),
            line(f"{arm}_underfed", fed[k] <= fed_limit, f"{moved(fed)}。内に収める上限 {fed_limit:,.0f}"),
            line(f"{arm}_collapse", falls[k] <= falls[0] + COLLAPSE_ROOM, f"切 {falls[0]} → 入 {falls[k]}（{falls[k] - falls[0]:+d}）"),
            line(f"{arm}_cpi", 0.95 <= middle <= 1.05, f"比の中央値 {middle:.3f}（{len(cpi[arm])} 組）"),
            line(f"{arm}_lack", lack[k] <= 1.02 * lack[0], moved(lack)),
        ]

    table = ["", "### 参考（線の外。かっこの中は切に対する比）", "", "| 見た物 | " + " | ".join(NAMES[a] for a in ARMS) + " |", "|---|---|---|---|"]

    def row(label, v, fmt="{:,.0f}"):
        table.append(f"| {label} | {fmt.format(v[0])} | " + " | ".join(f"{fmt.format(x)}（{times(v[0], x)}）" for x in v[1:]) + " |")

    def share(name, base, *parts):
        a, b = every(name, *parts), every(base, *parts)
        return [x / y if y else 0.0 for x, y in zip(a, b, strict=True)]

    for n in ("2", "3", "5"):
        for grp, where in (("other", "計画経済でない"), ("planned", "計画経済")):
            row(f"化学品が初めの {n} 倍を超えた島×ターン（{where}）", every("high", n, "chemicals", grp))
        row(f"ほかの財も入れて、初めの {n} 倍を超えた財×島×ターン", every("high", n))
    for p, label in PERIODS.items():
        row(f"化学品が初めの 2 倍を超えた島×ターン（{label}）", every("high", "2", "chemicals", None, p))
        row(f"同じ値札で 2 か月以上売れない月（{label}）", every("stuck", None, p))
        row(f"消費財の足りない割合の和（計画経済でない、{label}）", every("lack", "consumer_goods", "other", p), "{:,.1f}")
        row(f"全部の品の足りない割合の和（計画経済でない、{label}）", every("lack", None, "other", p), "{:,.0f}")
    row("化学品が切れて止まった施設×ターン", every("stop", "chemicals"))
    row("原料が切れて止まった施設×ターン（全部の財）", every("stop"))
    for kind, where in KINDS.items():
        row(f"化学品が切れて止まった{where}×ターン", every("stop", "chemicals", kind))
    for event, what in EVENTS.items():
        row(f"{what}（全部の施設）", every("events", event))
        for p, label in PERIODS.items():
            row(f"{what}（{label}）", every("events", event, None, None, p))
    for g, label in GOODS.items():
        row(f"{label}の足りない割合の和（計画経済でない）", every("lack", g, "other"), "{:,.1f}")
        row(f"同じ値札で 2 か月以上売れない{label}の月", every("stuck", g))
        row(f"{label}の売れた量", every("volume", g))
        row(f"{label}の産出", every("production", g))
        ends = [[r["probe"]["price_ratio_end"].get(g) for r in runs[arm]] for arm in ARMS]
        row(f"{label}の最後の値段 ÷ 初めの値段（島の中央値の、組の中央値）", [statistics.median([x for x in e if x] or [0]) for e in ends], "{:.3f}")
    recipes = sorted({tuple(k.split("|")[:2]) for arm in ARMS for r in runs[arm] for k in r["probe"]["recipes"]})
    for kind, recipe in recipes:
        row(f"{KINDS.get(kind, kind)}の作り方 {recipe} の施設×ターン", every("recipes", kind, recipe))
    for kind in sorted({k.split("|")[0] for arm in ARMS for r in runs[arm] for k in r["probe"]["makers"]}):
        row(f"化学品を作る {kind} の施設×ターン", every("makers", kind))
        row(f"化学品を作る {kind} の稼働率の平均", [x / 1000 for x in share("makers_rate", "makers", kind)], "{:.4f}")
    for grp, where in (("other", "計画経済でない島"), ("planned", "計画経済の島")):
        for p, label in PERIODS.items():
            row(f"{where}の実質 GDP の和（{label}）", every("real_gdp_by", grp, p))
        row(f"{where}の失業率の平均", share("unemployment", "islands", grp), "{:.4f}")
    row("食べられた割合が 0.95 未満の島×ターン", fed)
    row("飢えで亡くなった人", [sum(r["probe"]["starved"] for r in runs[arm]) for arm in ARMS])
    lines += table
    lines += [
        "",
        "### 参考の欄「買いたい量のうち買えなかった割合」（会議 #9482 の結論 #9614。121 ターン目から）",
        "",
        "| 分け | 平均（切・2 つ・3 つ） | 20% 以上の島×ターン | 50% 以上の島×ターン |",
        "|---|---|---|---|",
    ]
    late = tuple(PERIODS)[2:]
    for grp, where in (("other", "計画経済でない"), ("planned", "計画経済")):
        for cat, name in CATS:
            part = (cat, grp, late)
            mean = share("unmet_sum", "unmet_n", *part)
            t20, t50 = every("unmet_tail20", *part), every("unmet_tail50", *part)
            lines.append(
                f"| {where}・{name} | " + "・".join(f"{x:.4f}" for x in mean) + " | " + " → ".join(f"{x:,}" for x in t20) + " | " + " → ".join(f"{x:,}" for x in t50) + " |"
            )
    logs = {k for arm in ARMS for r in runs[arm] for k in r["probe"]["log_kinds"]}
    rows = sorted(((every("log_kinds", k), k) for k in logs), key=lambda x: (-abs(x[0][2] - x[0][0]), x[1]))
    lines += ["", f"### ログの種類（切と 3 つともの差の大きい順に {LOG_LIST} 行）", "", "| 種類 | 切 → 2 つ → 3 つ | 3 つ÷切 |", "|---|---|---|"]
    lines += [f"| {k} | {v[0]:,} → {v[1]:,} → {v[2]:,} | {times(v[0], v[2])} |" for v, k in rows[:LOG_LIST]]
    kinds = sorted({k for arm in ARMS for r in runs[arm] for k, v in counts(r).items() if v})
    lines += ["", "### 崩れの種類", "", "| 種類 | 切 → 2 つ → 3 つ |", "|---|---|"]
    lines += [f"| {k} | " + " → ".join(str(sum(counts(r).get(k, 0) for r in runs[a])) for a in ARMS) + " |" for k in kinds]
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
            key = "probe" if p.endswith(".w394.json") else "summary" if p.endswith(".json") else None
            if key:
                run[key] = load(base, p)
        if len(run) == 2:
            data.setdefault((m["scenario"], int(m["seed"])), {})[m["arm"]] = run
    trios = {k: v for k, v in data.items() if set(v) == set(ARMS)}
    lines, verdicts = report(trios)
    switches = {arm: sorted({json.dumps(t[arm]["probe"].get("switch")) for t in trios.values()}) for arm in ARMS}
    lines += ["", "切り替え（どの回しも同じなら腕ごとに 1 つ）: " + "、".join(f"{NAMES[arm]} {'／'.join(v)}" for arm, v in switches.items())]
    if len(trios) != TRIOS:
        lines.insert(0, f"（{len(trios)} / {TRIOS} 組しかそろっていないので、判定は保留）\n")
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump({"lines": verdicts}, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
