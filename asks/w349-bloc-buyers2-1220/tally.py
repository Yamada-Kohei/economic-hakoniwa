"""w349-bloc-buyers2-1220 の集計: 今の版（案 B、ネオンの見直し #9512）の入 16 本を、前の測り
w349-bloc-buyers-1219 の切 16 本（prev-1219.json。版も切の計算も同じ）と並べ、合格線（tally.json。前の測りと
同じ 5 本）を判定する。前の版の入（案 C）も参考に並べる。数え方は前の測りの tally.py と同じ。"""

import argparse
import json
import os
import re
import statistics

NAME = re.compile(r"^bb2-on-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
PAIRS = 16
HERE = os.path.dirname(os.path.abspath(__file__))
KEYS = (
    "collapse",
    "no_buyer_stock",
    "bloc_volume",
    "bloc_value",
    "unsold_export",
    "priced_turns",
    "stale_turns",
    "dropped",
    "real_gdp",
    "population",
)


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def collapse(counts):
    return sum((counts or {}).values())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest")
    ap.add_argument("--out")
    a = ap.parse_args()
    with open(a.manifest, encoding="utf-8") as fh:
        man = json.load(fh)
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(a.manifest))
    with open(os.path.join(HERE, "prev-1219.json"), encoding="utf-8") as fh:
        prev = json.load(fh)["pairs"]
    new = {}
    for name, info in sorted(man["runs"].items()):
        m = NAME.match(name)
        if not m:
            continue
        out = {}
        for p in info.get("artifacts", {}).values():
            if p.endswith(".bloc.json"):
                out["bloc"] = load(base, p)
            elif p.endswith(".json"):
                summary = load(base, p)
                out["collapse"] = (summary.get("collapse") or {}).get("counts", {})
                out["digest"] = summary.get("digest")
        new[f"{m['scenario']}-s{m['seed']}"] = out

    tot = {arm: dict.fromkeys(KEYS, 0) for arm in ("off", "on", "c")}
    cpi_ratios = []
    cpi_ratios_c = []
    lines = [
        "## full の組（切 → 入。切は前の測り w349-bloc-buyers-1219 の切、入は今の版）",
        "",
        "| 組 | 崩れ | 買い手のいない財の輸出の荷（トン×ターン） | 圏で約定した量 | 圏で約定した額 "
        "| 売れ残った輸出の荷（トン×ターン） | 値段のある財×ターン（うち買い手なし） | 値段が消えた回数 "
        "| 実質 GDP（最後の 50 ターン平均） | 人口（最後） | 物価指数（最後） |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    vs_c = [
        "## 前の版の入（案 C、12-19）→ 今の版の入（案 B）",
        "",
        "| 組 | 最後の指紋 | 崩れ | 買い手のいない財の輸出の荷 | 圏で約定した量 | 値段が消えた回数 "
        "| 実質 GDP | 人口 | 物価指数 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    pairs = 0
    same = 0
    for key in sorted(prev):
        if "bloc" not in new.get(key, {}):
            continue
        pairs += 1
        off, c = prev[key]["off"], prev[key]["on_c"]
        so, sc, sn = off["bloc"], c["bloc"], new[key]["bloc"]
        co, cc, cn = collapse(off["collapse"]), collapse(c["collapse"]), collapse(new[key]["collapse"])
        for arm, col, s in (("off", co, so), ("on", cn, sn), ("c", cc, sc)):
            t = tot[arm]
            t["collapse"] += col
            for k in KEYS[1:]:
                t[k] += s.get(k, 0)
        if so.get("cpi_mean"):
            cpi_ratios.append(sn.get("cpi_mean", 0) / so["cpi_mean"])
            cpi_ratios_c.append(sc.get("cpi_mean", 0) / so["cpi_mean"])
        lines.append(
            f"| {key} | {co} → {cn} | "
            f"{so['no_buyer_stock']:,.0f} → {sn['no_buyer_stock']:,.0f} | "
            f"{so['bloc_volume']:,.0f} → {sn['bloc_volume']:,.0f} | "
            f"{so['bloc_value']:,.0f} → {sn['bloc_value']:,.0f} | "
            f"{so['unsold_export']:,.0f} → {sn['unsold_export']:,.0f} | "
            f"{so['priced_turns']}（{so['stale_turns']}） → {sn['priced_turns']}（{sn['stale_turns']}） | "
            f"{so['dropped']} → {sn['dropped']} | "
            f"{so['real_gdp']:,.0f} → {sn['real_gdp']:,.0f} | "
            f"{so['population']:,} → {sn['population']:,} | "
            f"{so.get('cpi_mean', 0):.1f} → {sn.get('cpi_mean', 0):.1f} |"
        )
        alike = new[key].get("digest") == c.get("digest")
        same += alike
        vs_c.append(
            f"| {key} | {'同じ' if alike else '違う'} | {cc} → {cn} | "
            f"{sc['no_buyer_stock']:,.0f} → {sn['no_buyer_stock']:,.0f} | "
            f"{sc['bloc_volume']:,.0f} → {sn['bloc_volume']:,.0f} | "
            f"{sc['dropped']} → {sn['dropped']} | "
            f"{sc['real_gdp']:,.0f} → {sn['real_gdp']:,.0f} | "
            f"{sc['population']:,} → {sn['population']:,} | "
            f"{sc.get('cpi_mean', 0):.1f} → {sn.get('cpi_mean', 0):.1f} |"
        )
    o, n, c = tot["off"], tot["on"], tot["c"]

    def ratio(k, side=n):
        return side[k] / o[k] if o[k] else 0.0

    cpi_mid = statistics.median(cpi_ratios) if cpi_ratios else 0.0
    cpi_mid_c = statistics.median(cpi_ratios_c) if cpi_ratios_c else 0.0
    lines += [
        "",
        f"合計: 崩れ 切 {o['collapse']}・入 {n['collapse']}、買い手のいない財の輸出の荷 "
        f"切 {o['no_buyer_stock']:,.0f}・入 {n['no_buyer_stock']:,.0f}（{ratio('no_buyer_stock'):.3f} 倍）、"
        f"圏で約定した量 {ratio('bloc_volume'):.3f} 倍、実質 GDP {ratio('real_gdp'):.3f} 倍、"
        f"人口 {ratio('population'):.3f} 倍、物価指数の入÷切の中央値 {cpi_mid:.3f}",
        "",
    ]
    vs_c += [
        "",
        f"最後の指紋が前の版の入と同じ組 {same} / {pairs}。前の版の入の合計（同じ切に対して）: 崩れ {c['collapse']}、"
        f"買い手のいない財の輸出の荷 {c['no_buyer_stock']:,.0f}（{ratio('no_buyer_stock', c):.3f} 倍）、"
        f"圏で約定した量 {ratio('bloc_volume', c):.3f} 倍、実質 GDP {ratio('real_gdp', c):.3f} 倍、"
        f"人口 {ratio('population', c):.3f} 倍、物価指数の入÷切の中央値 {cpi_mid_c:.3f}",
        "",
    ]
    lines += vs_c
    lines += [
        "## 参考（線の外）",
        "",
        f"- 圏で約定した額（決済通貨。組ごとに通貨が違うので足した数は目安） {ratio('bloc_value'):.3f} 倍",
        f"- 売れ残った輸出の荷（輸出の荷のうち trade.clearance_turns を超えて売れていない荷、トン×ターン） "
        f"切 {o['unsold_export']:,.0f}・入 {n['unsold_export']:,.0f}（{ratio('unsold_export'):.3f} 倍）。"
        "買い手のいる圏で売れ残る荷（運賃の分だけ輸入が引き合わない圏など）も入る",
        f"- 値段のある圏の財×ターン 切 {o['priced_turns']}・入 {n['priced_turns']}、そのうち買い手のいない財 "
        f"切 {o['stale_turns']}・入 {n['stale_turns']}、圏の値段が消えた回数 入 {n['dropped']}",
        "",
    ]
    whole = pairs == PAIRS

    def verdict(ok):
        return "hold" if not whole else ("pass" if ok else "fail")

    if o["no_buyer_stock"] > 0:
        stock_ok = n["no_buyer_stock"] <= 0.5 * o["no_buyer_stock"]
        stock_note = (
            f"切 {o['no_buyer_stock']:,.0f} → 入 {n['no_buyer_stock']:,.0f}"
            f"（{ratio('no_buyer_stock'):.3f} 倍、{pairs} 組）"
        )
    else:
        stock_ok = n["no_buyer_stock"] <= 0
        stock_note = f"切 0 → 入 {n['no_buyer_stock']:,.0f}（{pairs} 組）" + (
            "。切でも買い手のいない財の荷がなかった（効き目を見る場面がなかった）" if stock_ok else ""
        )
    result = [
        {"id": "no_buyer_stock", "verdict": verdict(stock_ok), "note": stock_note},
        {
            "id": "volume",
            "verdict": verdict(n["bloc_volume"] >= 0.90 * o["bloc_volume"]),
            "note": f"切 {o['bloc_volume']:,.0f} → 入 {n['bloc_volume']:,.0f}（{ratio('bloc_volume'):.3f} 倍）",
        },
        {
            "id": "collapse",
            "verdict": verdict(n["collapse"] - o["collapse"] <= 30),
            "note": f"切 {o['collapse']} 入 {n['collapse']}（{pairs} 組）",
        },
        {
            "id": "growth",
            "verdict": verdict(
                n["real_gdp"] >= 0.98 * o["real_gdp"] and n["population"] >= 0.98 * o["population"]
            ),
            "note": f"実質 GDP {ratio('real_gdp'):.3f} 倍、人口 {ratio('population'):.3f} 倍",
        },
        {
            "id": "cpi",
            "verdict": verdict(bool(cpi_ratios) and cpi_mid <= 1.05),
            "note": f"中央値 {cpi_mid:.3f}（{len(cpi_ratios)} 組）",
        },
    ]
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump({"lines": result}, fh, ensure_ascii=False)


if __name__ == "__main__":
    main()
