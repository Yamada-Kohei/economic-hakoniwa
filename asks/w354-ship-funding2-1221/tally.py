"""w354-ship-funding2-1221 の集計: W-354（FX-103）の 2 版（ネオンの見直し #9569 の直し）の入 16 本を、1 回目の
測り w354-ship-funding-1220 の切 16 本（prev-1220.json の off。2 版の直しはどれも入のときだけ効くので、切の
計算は 1 回目と同じ）と並べ、合格線（tally.json。1 回目と同じ 6 本を回す前に決めた）を判定する。数え方は
1 回目の tally.py と同じ。

- 切の確かめ: この包みで切を 1 本だけ回す（sf2-off-full-independent-s2）。最後の指紋が 1 回目の切（prev の
  off の independent-s2）と違うか、出力が無ければ、6 本とも保留（hold）にする。
- 参考に、1 回目の入（1 版、prev-1220.json の v1on）を組ごとに並べる。買い手の不履行の取り消しの買い手が
  民営か国営かは、2 版の台本が数える（1 版の記録には無いので、同じ島で直前に注文した海運業から推し量った
  数を並べる）。島の作った量（初めの値段で数えた総産出 output.real）・名目 GDP・雇われた人も、simulate の
  curve（12 ターンおき）の最後の 50 ターンの点の平均で並べる（実質 GDP の線は物価指数で割った値なので）。"""

import argparse
import json
import os
import re
import statistics

ON = re.compile(r"^sf2-on-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
CHECK = "sf2-off-full-independent-s2"
CHECK_PAIR = "independent-s2"
PAIRS = 16
HERE = os.path.dirname(os.path.abspath(__file__))
SHIP_KEYS = (
    "orders_private",
    "orders_state",
    "ordered_ships",
    "delivered_ships",
    "defaulted",
    "defaulted_ships",
    "defaulted_paid_share",
    "late_cancelled",
    "refused_private_turns",
    "refused_state_turns",
    "seized_private",
    "seized_state",
    "working_loans",
    "working_lent",
    "owner_injected",
    "ship_short_turns",
    "no_shipping_turns",
    "fleet_sum",
    "fleet_end",
    "turns",
    "real_gdp",
    "population",
)
KEYS = ("collapse",) + SHIP_KEYS + ("output_real", "gdp", "employed")


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def tail(curve, turns, key):
    """curve の最後の 50 ターンの点（t > turns − 50）の平均。"""
    pts = [row.get(key, 0) for row in curve if row.get("t", 0) > turns - 50]
    return sum(pts) / len(pts) if pts else 0.0


def values(ships, collapse_counts, curve, turns):
    v = {"collapse": sum((collapse_counts or {}).values())}
    for k in SHIP_KEYS:
        v[k] = ships.get(k, 0)
    v["output_real"] = tail(curve, turns, "output.real")
    v["gdp"] = tail(curve, turns, "gdp")
    v["employed"] = tail(curve, turns, "employed")
    return v


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest")
    ap.add_argument("--out")
    a = ap.parse_args()
    with open(a.manifest, encoding="utf-8") as fh:
        man = json.load(fh)
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(a.manifest))
    with open(os.path.join(HERE, "prev-1220.json"), encoding="utf-8") as fh:
        prev = json.load(fh)
    new = {}
    check = None
    for name, info in sorted(man["runs"].items()):
        m = ON.match(name)
        if not m and name != CHECK:
            continue
        out = {}
        for p in info.get("artifacts", {}).values():
            if p.endswith(".ships.json"):
                out["ships"] = load(base, p)
            elif p.endswith(".json"):
                out["summary"] = load(base, p)
        if "ships" not in out or "summary" not in out:
            continue
        if name == CHECK:
            check = out
        else:
            new[f"{m['scenario']}-s{m['seed']}"] = out

    want = prev["off"][CHECK_PAIR]["digest"]
    got = (check or {}).get("summary", {}).get("digest")
    same_off = got is not None and got == want

    tot = {arm: dict.fromkeys(KEYS, 0) for arm in ("off", "on", "v1")}
    owners = {"on": {"private": 0, "state": 0, "unknown": 0, "gone": 0}}
    guess = {arm: {"private": 0, "state": 0, "unknown": 0} for arm in ("off", "v1")}
    cpi_ratios = []
    lines = [
        "## full の組（切 → 入。切は 1 回目の測り w354-ship-funding-1220 の切、入は 2 版）",
        "",
        "| 組 | 崩れ | 注文（民営・国営） | 払えずに注文しなかったターン（民営・国営） | 引き渡した隻数 "
        "| 買い手の不履行の取り消し（隻・払っていた割合の平均） | 海運業の差し押さえ（民営・国営） "
        "| 船が足りずに荷を残した島×ターン | 船団（最後） | 実質 GDP（最後の 50 ターン平均） "
        "| 人口（最後） | 物価指数（最後） |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    vs_v1 = [
        "## 1 版の入（1 回目の測り）→ 2 版の入（参考）",
        "",
        "| 組 | 最後の指紋 | 買い手の不履行の取り消し | 海運業の差し押さえ | 船が足りずに荷を残した島×ターン "
        "| 引き渡した隻数 | 払えずに注文しなかったターン（民営） | 崩れ | 実質 GDP | 人口 | 物価指数 |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    made = [
        "## 作った量・名目 GDP・雇われた人（参考。curve の最後の 50 ターンの点の平均、切 → 入）",
        "",
        "| 組 | 作った量（初めの値段で数えた総産出） | 名目 GDP | 雇われた人 |",
        "|---|---|---|---|",
    ]

    def orders(s):
        return f"{s['orders_private']}・{s['orders_state']}"

    def refused(s):
        return f"{s['refused_private_turns']}・{s['refused_state_turns']}"

    def default(s):
        share = s["defaulted_paid_share"] / s["defaulted"] if s["defaulted"] else 0.0
        return f"{s['defaulted']}（{s['defaulted_ships']:g} 隻・{share:.2f}）"

    def seized(s):
        return f"{s['seized_private']}・{s['seized_state']}"

    pairs = 0
    for pair in sorted(prev["off"]):
        if pair not in new:
            continue
        pairs += 1
        p_off, p_v1, n = prev["off"][pair], prev["v1on"][pair], new[pair]
        turns = int(p_off["turns"])
        so, s1, sn = p_off["ships"], p_v1["ships"], n["ships"]
        rows = {
            "off": values(so, p_off["collapse"], p_off["curve"], turns),
            "on": values(sn, (n["summary"].get("collapse") or {}).get("counts", {}), n["summary"].get("curve", []), turns),
            "v1": values(s1, p_v1["collapse"], p_v1["curve"], turns),
        }
        for arm, vals in rows.items():
            for key, v in vals.items():
                tot[arm][key] += v
        for k in ("private", "state", "unknown"):
            guess["off"][k] += p_off["default_owner_guess"][k]
            guess["v1"][k] += p_v1["default_owner_guess"][k]
        for k in ("private", "state", "unknown", "gone"):
            owners["on"][k] += sn.get(f"defaulted_{k}", 0)
        if so.get("cpi_mean"):
            cpi_ratios.append(sn.get("cpi_mean", 0) / so["cpi_mean"])
        o, nv, v1 = rows["off"], rows["on"], rows["v1"]
        lines.append(
            f"| {pair} | {o['collapse']} → {nv['collapse']} | "
            f"{orders(so)} → {orders(sn)} | {refused(so)} → {refused(sn)} | "
            f"{so['delivered_ships']:g} → {sn['delivered_ships']:g} | {default(so)} → {default(sn)} | "
            f"{seized(so)} → {seized(sn)} | {so['ship_short_turns']:,} → {sn['ship_short_turns']:,} | "
            f"{so['fleet_end']:g} → {sn['fleet_end']:g} | "
            f"{so['real_gdp']:,.0f} → {sn['real_gdp']:,.0f} | "
            f"{so['population']:,} → {sn['population']:,} | "
            f"{so.get('cpi_mean', 0):.1f} → {sn.get('cpi_mean', 0):.1f} |"
        )
        same = "同じ" if p_v1["digest"] == n["summary"].get("digest") else "違う"
        vs_v1.append(
            f"| {pair} | {same} | {s1['defaulted']} → {sn['defaulted']} | "
            f"{s1['seized_private'] + s1['seized_state']} → {sn['seized_private'] + sn['seized_state']} | "
            f"{s1['ship_short_turns']:,} → {sn['ship_short_turns']:,} | "
            f"{s1['delivered_ships']:g} → {sn['delivered_ships']:g} | "
            f"{s1['refused_private_turns']} → {sn['refused_private_turns']} | "
            f"{v1['collapse']} → {nv['collapse']} | {s1['real_gdp']:,.0f} → {sn['real_gdp']:,.0f} | "
            f"{s1['population']:,} → {sn['population']:,} | "
            f"{s1.get('cpi_mean', 0):.1f} → {sn.get('cpi_mean', 0):.1f} |"
        )
        made.append(
            f"| {pair} | {o['output_real']:,.0f} → {nv['output_real']:,.0f} | {o['gdp']:,.0f} → {nv['gdp']:,.0f} | "
            f"{o['employed']:,.0f} → {nv['employed']:,.0f} |"
        )
    o, n, v1 = tot["off"], tot["on"], tot["v1"]

    def ratio(k, top=n, bottom=o):
        return top[k] / bottom[k] if bottom[k] else 0.0

    def avg_share(t):
        return t["defaulted_paid_share"] / t["defaulted"] if t["defaulted"] else 0.0

    def fleet_avg(t):
        return t["fleet_sum"] / t["turns"] if t["turns"] else 0.0

    cpi_mid = statistics.median(cpi_ratios) if cpi_ratios else 0.0
    seized_o = o["seized_private"] + o["seized_state"]
    seized_n = n["seized_private"] + n["seized_state"]
    seized_1 = v1["seized_private"] + v1["seized_state"]
    ow, g0, g1 = owners["on"], guess["off"], guess["v1"]
    lines += [
        "",
        f"合計: 崩れ 切 {o['collapse']}・入 {n['collapse']}、買い手が払えずに取り消した前注文 切 {o['defaulted']}・"
        f"入 {n['defaulted']}、船が足りずに荷を残した島×ターン 切 {o['ship_short_turns']:,}・"
        f"入 {n['ship_short_turns']:,}、海運業の差し押さえ 切 {seized_o}・入 {seized_n}、"
        f"実質 GDP {ratio('real_gdp'):.3f} 倍、人口 {ratio('population'):.3f} 倍、"
        f"物価指数の入÷切の中央値 {cpi_mid:.3f}",
        "",
        f"1 版の入（1 回目）の合計: 崩れ {v1['collapse']}、不履行 {v1['defaulted']}、"
        f"船が足りずに荷を残した島×ターン {v1['ship_short_turns']:,}、差し押さえ {seized_1}、"
        f"実質 GDP（切に対し）{ratio('real_gdp', v1):.3f} 倍、人口 {ratio('population', v1):.3f} 倍",
        "",
        "## 参考（線の外）",
        "",
        f"- 買い手の不履行の取り消しの買い手: 2 版の入 民営 {ow['private']}・国営 {ow['state']}・分からない "
        f"{ow['unknown']}（うち取り消しのときに買い手の施設が無かった {ow['gone']}）。1 回目は台本が数えて"
        f"いないので、同じ島で直前に注文した海運業から推し量ると、切 民営 {g0['private']}・国営 {g0['state']}"
        f"・分からない {g0['unknown']}、1 版の入 民営 {g1['private']}・国営 {g1['state']}・分からない {g1['unknown']}",
        f"- 出した前注文 切 民営 {o['orders_private']}・国営 {o['orders_state']}（{o['ordered_ships']:g} 隻）、"
        f"入 民営 {n['orders_private']}・国営 {n['orders_state']}（{n['ordered_ships']:g} 隻）。"
        f"引き渡した隻数 切 {o['delivered_ships']:g}・入 {n['delivered_ships']:g}（1 版の入 {v1['delivered_ships']:g}）",
        f"- 足りない船があり島に造船所があるのに注文しなかった（払えない）ターン 切 民営 "
        f"{o['refused_private_turns']}・国営 {o['refused_state_turns']}、入 民営 {n['refused_private_turns']}・"
        f"国営 {n['refused_state_turns']}（1 版の入 民営 {v1['refused_private_turns']}・国営 "
        f"{v1['refused_state_turns']}。切は手付けが払えないとき、入の民営は全額が払えないとき）",
        f"- 買い手の不履行の取り消しで、払っていた額の代金に対する割合の平均 切 {avg_share(o):.2f}・"
        f"入 {avg_share(n):.2f}（払った分は返らない）。造船所の遅れの取り消し 切 {o['late_cancelled']}・"
        f"入 {n['late_cancelled']}",
        f"- 海運業の差し押さえ 切 民営 {o['seized_private']}・国営 {o['seized_state']}、"
        f"入 民営 {n['seized_private']}・国営 {n['seized_state']}",
        f"- 海運業に貸した運転資金 切 {o['working_loans']} 件・入 {n['working_loans']} 件"
        f"（額は島ごとの通貨の合計で、比べの目安だけ: 切 {o['working_lent']:,}・入 {n['working_lent']:,}）、"
        f"持ち主の出資（同じく目安）切 {o['owner_injected']:,}・入 {n['owner_injected']:,}",
        f"- 船団の隻数 ターンの平均 切 {fleet_avg(o):,.1f}・入 {fleet_avg(n):,.1f}、最後 切 {o['fleet_end']:g}・"
        f"入 {n['fleet_end']:g}。港があるのに海運業のない島×ターン 切 {o['no_shipping_turns']}・"
        f"入 {n['no_shipping_turns']}（1 版の入 {v1['no_shipping_turns']}）",
        f"- 作った量（初めの値段で数えた総産出）{ratio('output_real'):.3f} 倍、名目 GDP {ratio('gdp'):.3f} 倍、"
        f"雇われた人 {ratio('employed'):.3f} 倍（16 組の合計の入÷切）",
        f"- 切の確かめ（{CHECK}）: 最後の指紋 {(got or 'なし')[:8]}、1 回目の切 {want[:8]}"
        + ("（同じ）" if same_off else "（違うか出力が無いので、6 本とも保留）"),
        "",
    ]
    lines += vs_v1 + [""] + made + [""]
    whole = pairs == PAIRS and same_off

    def verdict(ok):
        return "hold" if not whole else ("pass" if ok else "fail")

    if o["defaulted"] > 0:
        default_ok = n["defaulted"] * 2 <= o["defaulted"]
        default_note = f"切 {o['defaulted']} → 入 {n['defaulted']}（{pairs} 組）"
    else:
        default_ok = n["defaulted"] == 0
        default_note = f"切 0 → 入 {n['defaulted']}（{pairs} 組）" + (
            "。切でも起きなかった（効き目を見る場面がなかった）" if default_ok else ""
        )
    if o["ship_short_turns"] > 0:
        short_ok = n["ship_short_turns"] <= 1.05 * o["ship_short_turns"]
        short_note = (
            f"切 {o['ship_short_turns']:,} → 入 {n['ship_short_turns']:,}"
            f"（{ratio('ship_short_turns'):.3f} 倍）"
        )
    else:
        short_ok = n["ship_short_turns"] == 0
        short_note = f"切 0 → 入 {n['ship_short_turns']:,}"
    seized_ok = seized_n <= seized_o + 2
    collapse_ok = n["collapse"] <= o["collapse"] + 30
    growth_ok = (
        o["real_gdp"] > 0
        and n["real_gdp"] >= 0.98 * o["real_gdp"]
        and o["population"] > 0
        and n["population"] >= 0.98 * o["population"]
    )
    cpi_ok = bool(cpi_ratios) and cpi_mid <= 1.05
    hold_note = "" if same_off else "（切の確かめの指紋が 1 回目と違うか出力が無いので保留）"
    result = {
        "lines": [
            {"id": "default", "verdict": verdict(default_ok), "note": default_note + hold_note},
            {"id": "short", "verdict": verdict(short_ok), "note": short_note + hold_note},
            {
                "id": "seized",
                "verdict": verdict(seized_ok),
                "note": f"切 {seized_o}（民営 {o['seized_private']}）→ 入 {seized_n}（民営 {n['seized_private']}）"
                + hold_note,
            },
            {
                "id": "collapse",
                "verdict": verdict(collapse_ok),
                "note": f"切 {o['collapse']} → 入 {n['collapse']}（{n['collapse'] - o['collapse']:+d}）" + hold_note,
            },
            {
                "id": "growth",
                "verdict": verdict(growth_ok),
                "note": f"実質 GDP {ratio('real_gdp'):.3f} 倍、人口 {ratio('population'):.3f} 倍" + hold_note,
            },
            {
                "id": "cpi",
                "verdict": verdict(cpi_ok),
                "note": f"入÷切 の中央値 {cpi_mid:.3f}（{len(cpi_ratios)} 組）" + hold_note,
            },
        ]
    }
    if pairs != PAIRS:
        lines.insert(0, f"（{pairs} / {PAIRS} 組しかそろっていないので、判定は保留）\n")
    elif not same_off:
        lines.insert(0, "（切の確かめの指紋が 1 回目の切と違うか出力が無いので、判定は保留）\n")
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
