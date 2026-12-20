"""mi70-alu-elec-1220 の集計（MI-70 の測りの 2 回目。試しの側だけで電子機器が手に入る世界）: 造船所と自動車部品
工場のアルミ版の自動化（MI-70）の使われ方、崩れ・実質 GDP と人口・物価指数を切／入で並べ、合格線（tally.json）を
判定する。2 施設の作り方の内わけ・働き手 1 人あたりの産出・作り方の替え・電子機器で自動化した作り方の施設×ターン
（全部の施設）・電子機器の市場・失業・倒産と撤退・実質の産出・値段は参考に並べる。"""

import argparse
import json
import os
import re
import statistics

NAME = re.compile(r"^ae-(?P<arm>off|on)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
PAIRS = 16
NEW = "aluminium_automated"
ELEC_RECIPES = ("automated", NEW)  # 電子機器を使う 2 施設の作り方
SHARE = 0.10
PERIODS = ("t1_60", "t61_120", "t121_end")
PERIOD_LABELS = {"t1_60": "1〜60", "t61_120": "61〜120", "t121_end": "121〜"}
GROUP_LABELS = {"planned": "計画経済の島", "other": "市場経済・混合経済の島"}
KINDS = ("shipyard", "auto_parts_plant")
KIND_LABELS = {"shipyard": "造船所", "auto_parts_plant": "部品工場"}
MADE = {"shipyard": "transport_ship", "auto_parts_plant": "auto_parts"}
RECIPES = ("default", "aluminium", "automated", NEW)
DICTS = (
    "recipes",
    "auto_all",
    "workers",
    "elec_status",
    "switches",
    "output_value",
    "elec_market",
    "unemployment",
    "island_turns",
    "failures",
    "real_output",
    "real_output_goods",
    "real_gdp_by",
)
SUMS = ("turns", "starved", "real_gdp", "population")


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def total(d, prefix="", suffix="", contains=""):
    return sum(
        v
        for k, v in (d or {}).items()
        if k.startswith(prefix) and k.endswith(suffix) and contains in k
    )


def recipe_turns(f, kind="", recipe="", period="t121_end"):
    """施設×ターン（kind・recipe を空にすると全部）。キーは kind|recipe|owner|grp|period。"""
    n = 0
    for k, v in (f.get("recipes") or {}).items():
        kk, rr, _owner, _grp, pp = k.split("|")
        if (not kind or kk == kind) and (not recipe or rr == recipe) and pp == period:
            n += v
    return n


def elec_share(f, period="t121_end"):
    """電子機器を使う 2 施設の施設×ターンと、そのうちアルミ版の自動化。"""
    users = sum(recipe_turns(f, "", r, period) for r in ELEC_RECIPES)
    return recipe_turns(f, "", NEW, period), users


def hands(f, kind="", period="t121_end"):
    """2 施設の雇った働き手の和。キーは kind|recipe|grp|period。"""
    return sum(
        v
        for k, v in (f.get("workers") or {}).items()
        if (not kind or k.startswith(kind + "|")) and k.endswith("|" + period)
    )


def made(f, kind="", period="t121_end"):
    goods = [MADE[kind]] if kind else list(MADE.values())
    return sum(total(f.get("output_value"), f"{g}|", f"|{period}") for g in goods)


def per_hand(f, kind="", period="t121_end"):
    h = hands(f, kind, period)
    return made(f, kind, period) / h if h else 0.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest")
    ap.add_argument("--out")
    a = ap.parse_args()
    with open(a.manifest, encoding="utf-8") as fh:
        man = json.load(fh)
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(a.manifest))
    data = {}
    for name, info in sorted(man["runs"].items()):
        out = {}
        for p in info.get("artifacts", {}).values():
            if p.endswith(".alu.json"):
                out["alu"] = load(base, p)
            elif p.endswith(".json"):
                out["summary"] = load(base, p)
        data[name] = out

    def collapse(d):
        return sum(((d.get("summary") or {}).get("collapse") or {}).get("counts", {}).values())

    tot = {arm: {k: 0 for k in SUMS} | {k: {} for k in DICTS} | {"collapse": 0} for arm in ("off", "on")}
    cpi_ratios = []
    price_end = {"off": {}, "on": {}}
    lines = [
        "## full の組（切 → 入）",
        "",
        (
            "| 組 | 崩れ | アルミ版の自動化の施設×ターン（121〜） | 電子機器を使う 2 施設の施設×ターン（121〜） "
            "| 2 施設の働き手 1 人あたりの産出（121〜） | 失業率（121〜、島×ターンの平均） | 倒産（全部） "
            "| 実質 GDP（最後の 50 ターン平均） | 人口（最後） | 物価指数（最後） |"
        ),
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    pairs = 0
    for name in sorted(data):
        m = NAME.match(name)
        if not m or m["arm"] != "off":
            continue
        on = name.replace("ae-off-", "ae-on-", 1)
        if "alu" not in data[name] or "alu" not in data.get(on, {}):
            continue
        pairs += 1
        so, sn = data[name]["alu"], data[on]["alu"]
        for arm, d, f in (("off", data[name], so), ("on", data[on], sn)):
            t = tot[arm]
            t["collapse"] += collapse(d)
            for k in SUMS:
                t[k] += f.get(k, 0)
            for k in DICTS:
                for key, v in (f.get(k) or {}).items():
                    t[k][key] = t[k].get(key, 0) + v
            for g, v in (f.get("price_end") or {}).items():
                price_end[arm].setdefault(g, []).append(v)
        if so.get("cpi_mean"):
            cpi_ratios.append(sn.get("cpi_mean", 0) / so["cpi_mean"])

        def unemp(f):
            n_ = total(f.get("island_turns"), "", "|t121_end")
            return f"{total(f.get('unemployment'), '', '|t121_end') / n_:.3f}" if n_ else "-"

        def ph(f):
            v = per_hand(f)
            return f"{v:,.0f}" if v else "-"

        lines.append(
            f"| {m['scenario']}-s{m['seed']} | {collapse(data[name])} → {collapse(data[on])} | "
            f"{elec_share(so)[0]:,} → {elec_share(sn)[0]:,} | {elec_share(so)[1]:,} → {elec_share(sn)[1]:,} | "
            f"{ph(so)} → {ph(sn)} | {unemp(so)} → {unemp(sn)} | "
            f"{total(so.get('failures'), 'facility_bankrupt|all|'):,} → "
            f"{total(sn.get('failures'), 'facility_bankrupt|all|'):,} | "
            f"{so['real_gdp']:,.0f} → {sn['real_gdp']:,.0f} | "
            f"{so['population']:,} → {sn['population']:,} | "
            f"{so.get('cpi_mean', 0):.1f} → {sn.get('cpi_mean', 0):.1f} |"
        )
    o, n = tot["off"], tot["on"]

    def ratio(k):
        return n[k] / o[k] if o[k] else 0.0

    def r(a_, b_):
        return f"{b_ / a_:.3f}" if a_ else "-"

    new_on, users_on = elec_share(n)
    share_on = new_on / users_on if users_on else 0.0
    cpi_mid = statistics.median(cpi_ratios) if cpi_ratios else 0.0
    ph_o, ph_n = per_hand(o), per_hand(n)
    lines += [
        "",
        (
            f"合計: 崩れ 切 {o['collapse']}・入 {n['collapse']}、入の電子機器を使う 2 施設の施設×ターン（121〜）"
            f" {users_on:,} のうちアルミ版の自動化 {new_on:,}（{share_on:.3f}）、2 施設の働き手 1 人あたりの産出（121〜）"
            f" 切 {ph_o:,.0f}・入 {ph_n:,.0f}（{r(ph_o, ph_n)} 倍）、実質 GDP {ratio('real_gdp'):.3f} 倍、"
            f"人口 {ratio('population'):.3f} 倍、物価指数の入÷切の中央値 {cpi_mid:.3f}"
        ),
        "",
        "## 参考（線の外）",
        "",
        (
            "2 施設は、造船所のうち輸送船を作る作り方（軍艦などの作り方は数えない）と、自動車部品工場。作り方は "
            "default 鋼鉄版・aluminium アルミ版・automated 鋼鉄版の自動化・aluminium_automated アルミ版の自動化。"
            "産出の額と実質の産出は、作った量を島の初めの値段で数えた額（中間財も含む総産出）。量は内部の値。"
        ),
        "",
        "| | 切 | 入 | 入÷切 |",
        "|---|---|---|---|",
    ]
    for kind in KINDS:
        for p in PERIODS:
            for owner in ("private", "state"):
                cells = []
                for side in (o, n):
                    counts = [
                        sum(
                            v
                            for k, v in side["recipes"].items()
                            if k.startswith(f"{kind}|{rr}|{owner}|") and k.endswith(f"|{p}")
                        )
                        for rr in RECIPES
                    ]
                    cells.append("・".join(f"{c:,}" for c in counts))
                lines.append(
                    f"| {KIND_LABELS[kind]}の施設×ターン 鋼鉄版・アルミ版・鋼鉄版の自動化・アルミ版の自動化"
                    f"（{'民営' if owner == 'private' else '国営'}、{PERIOD_LABELS[p]}） | {cells[0]} | {cells[1]} | |"
                )
    auto_kinds = sorted(
        {k.split("|")[0] for k in set(o["auto_all"]) | set(n["auto_all"])},
        key=lambda kk: -(total(o["auto_all"], kk + "|") + total(n["auto_all"], kk + "|")),
    )
    for kk in auto_kinds:
        cells = []
        for side in (o, n):
            cells.append(
                "・".join(
                    f"{total(side['auto_all'], kk + '|', '|' + p):,}" for p in PERIODS
                )
            )
        lines.append(
            f"| 電子機器で自動化した作り方の施設×ターン {kk}（民営と国営の和、1〜60・61〜120・121〜） "
            f"| {cells[0]} | {cells[1]} | |"
        )
    for kind in KINDS:
        for p in PERIODS:
            a_, b_ = per_hand(o, kind, p), per_hand(n, kind, p)
            lines.append(
                f"| {KIND_LABELS[kind]}の働き手 1 人あたりの産出（{PERIOD_LABELS[p]}） | {a_:,.0f} | {b_:,.0f} | {r(a_, b_)} |"
            )
            a_, b_ = hands(o, kind, p), hands(n, kind, p)
            lines.append(f"| {KIND_LABELS[kind]}の雇った働き手の和（{PERIOD_LABELS[p]}） | {a_:,} | {b_:,} | {r(a_, b_)} |")
            a_, b_ = made(o, kind, p), made(n, kind, p)
            lines.append(f"| {KIND_LABELS[kind]}の産出の額（{PERIOD_LABELS[p]}） | {a_:,.0f} | {b_:,.0f} | {r(a_, b_)} |")
    for kind in KINDS:
        for rr in RECIPES:
            a_ = total(o["elec_status"], f"{kind}|{rr}|")
            b_ = total(n["elec_status"], f"{kind}|{rr}|")
            if a_ or b_:
                lines.append(
                    f"| {KIND_LABELS[kind]}（{rr}）の、電子機器のわけで全力で動けない施設×ターン | {a_:,} | {b_:,} | |"
                )
    moves = sorted(
        set(o["switches"]) | set(n["switches"]),
        key=lambda k: -(n["switches"].get(k, 0) + o["switches"].get(k, 0)),
    )
    for key in moves[:16]:
        kind, move, owner, p = key.split("|")
        lines.append(
            f"| 作り方の替え {KIND_LABELS.get(kind, kind)} {move}（{owner}、{PERIOD_LABELS.get(p, p)}） | "
            f"{o['switches'].get(key, 0):,} | {n['switches'].get(key, 0):,} | |"
        )
    for grp, label in GROUP_LABELS.items():
        for p in PERIODS:
            key = f"{grp}|{p}"
            a_, b_ = o["elec_market"].get(f"demand|{key}", 0), n["elec_market"].get(f"demand|{key}", 0)
            lines.append(f"| 電子機器の買いたかった量（{label}、{PERIOD_LABELS[p]}） | {a_:,} | {b_:,} | {r(a_, b_)} |")
            a_, b_ = o["elec_market"].get(f"volume|{key}", 0), n["elec_market"].get(f"volume|{key}", 0)
            lines.append(f"| 電子機器の売買の量（{label}、{PERIOD_LABELS[p]}） | {a_:,} | {b_:,} | {r(a_, b_)} |")
            a_, b_ = o["elec_market"].get(f"short|{key}", 0), n["elec_market"].get(f"short|{key}", 0)
            lines.append(
                f"| 電子機器の売買が買いたい量の 9 割に届かなかった島×ターン（{label}、{PERIOD_LABELS[p]}） | {a_:,} | {b_:,} | {r(a_, b_)} |"
            )
            a_, b_ = o["output_value"].get(f"electronics|{key}", 0), n["output_value"].get(f"electronics|{key}", 0)
            lines.append(f"| 電子機器の産出の額（{label}、{PERIOD_LABELS[p]}） | {a_:,.0f} | {b_:,.0f} | {r(a_, b_)} |")
    for grp, label in GROUP_LABELS.items():
        for p in PERIODS:
            key = f"{grp}|{p}"
            n_o, n_n = o["island_turns"].get(key, 0), n["island_turns"].get(key, 0)
            u_o = o["unemployment"].get(key, 0) / n_o if n_o else 0
            u_n = n["unemployment"].get(key, 0) / n_n if n_n else 0
            lines.append(f"| 失業率の平均（{label}、{PERIOD_LABELS[p]}） | {u_o:.4f} | {u_n:.4f} | |")
    for log in ("facility_bankrupt", "facility_closing"):
        for kind in ("all", *KINDS):
            a_, b_ = total(o["failures"], f"{log}|{kind}|"), total(n["failures"], f"{log}|{kind}|")
            label = "全部の施設" if kind == "all" else KIND_LABELS[kind]
            lines.append(f"| {log}（{label}） | {a_:,} | {b_:,} | {r(a_, b_)} |")
    for grp, label in GROUP_LABELS.items():
        for p in PERIODS:
            key = f"{grp}|{p}"
            a_, b_ = o["real_output"].get(key, 0), n["real_output"].get(key, 0)
            lines.append(f"| {label}の実質の産出（{PERIOD_LABELS[p]}） | {a_:,.0f} | {b_:,.0f} | {r(a_, b_)} |")
            a_, b_ = o["real_gdp_by"].get(key, 0), n["real_gdp_by"].get(key, 0)
            lines.append(f"| {label}の実質 GDP の和（{PERIOD_LABELS[p]}） | {a_:,.0f} | {b_:,.0f} | {r(a_, b_)} |")
    for p in PERIODS:
        diffs = []
        for key in set(o["real_output_goods"]) | set(n["real_output_goods"]):
            pp, good = key.split("|", 1)
            if pp == p:
                a_, b_ = o["real_output_goods"].get(key, 0), n["real_output_goods"].get(key, 0)
                diffs.append((b_ - a_, good, a_, b_))
        diffs.sort(key=lambda x: -abs(x[0]))
        lines.append(f"| 実質の産出の切との差の合計（{PERIOD_LABELS[p]}） | | {sum(d[0] for d in diffs):+,.0f} | |")
        for d, good, a_, b_ in diffs[:8]:
            lines.append(f"| 　うち {good}（{PERIOD_LABELS[p]}、差の大きい順） | {a_:,.0f} | {b_:,.0f} | {r(a_, b_)} |")
    for g in sorted(set(price_end["off"]) | set(price_end["on"])):
        a_ = statistics.median(price_end["off"].get(g, [0]))
        b_ = statistics.median(price_end["on"].get(g, [0]))
        lines.append(f"| 最後の {g} の値段 ÷ 初めの値段（市場・混合の島の中央値の、組の中央値） | {a_:.3f} | {b_:.3f} | |")
    lines += [f"| 飢えで亡くなった人 | {o['starved']:,} | {n['starved']:,} | |", ""]
    whole = pairs == PAIRS

    def verdict(ok, hold=False):
        return "hold" if not whole or hold else ("pass" if ok else "fail")

    collapse_ok = n["collapse"] <= o["collapse"] + 30
    growth_ok = (
        o["real_gdp"] > 0
        and n["real_gdp"] >= 0.98 * o["real_gdp"]
        and o["population"] > 0
        and n["population"] >= 0.98 * o["population"]
    )
    cpi_ok = bool(cpi_ratios) and cpi_mid <= 1.05
    result = {
        "lines": [
            {
                "id": "adopt",
                "verdict": verdict(share_on >= SHARE, hold=users_on == 0),
                "note": f"入の電子機器を使う 2 施設の施設×ターン {users_on:,} のうちアルミ版の自動化 {new_on:,}（{share_on:.3f}）",
            },
            {
                "id": "collapse",
                "verdict": verdict(collapse_ok),
                "note": f"切 {o['collapse']} → 入 {n['collapse']}（{n['collapse'] - o['collapse']:+d}）",
            },
            {
                "id": "growth",
                "verdict": verdict(growth_ok),
                "note": f"実質 GDP {ratio('real_gdp'):.3f} 倍、人口 {ratio('population'):.3f} 倍",
            },
            {
                "id": "cpi",
                "verdict": verdict(cpi_ok),
                "note": f"入÷切 の中央値 {cpi_mid:.3f}（{len(cpi_ratios)} 組）",
            },
        ]
    }
    if not whole:
        lines.insert(0, f"（{pairs} / {PAIRS} 組しかそろっていないので、判定は保留）\n")
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
