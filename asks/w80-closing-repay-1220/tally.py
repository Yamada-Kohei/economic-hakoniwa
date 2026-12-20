"""w80-closing-repay-1220 の集計: 施設の倒産（閉鎖の途中・返済の遅れ）・崩れ・実質 GDP と人口・物価指数を
切／入で並べ、合格線（tally.json）を判定する。企業の余りで払えたのに倒産した件・閉鎖を終える場面と企業の余りで
払える場面・その後の同じ企業の別の施設の倒産・入で企業が返した件と額・閉じた施設・取りはぐれた賃金と担保割れ・
倒産の印のついた企業は参考に並べる。台帳 C12 の W-238 の残り（株担保の追い証）の数も、FM-89 とは別に参考に
並べる（切の側は main と同じ動き）。"""

import argparse
import json
import os
import re
import statistics

NAME = re.compile(r"^cr-(?P<arm>off|on)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
PAIRS = 16
KEYS = (
    "collapse",
    "bankrupt_closing",
    "bankrupt_arrears",
    "bankrupt_firm",
    "solvent_closing",
    "solvent_arrears",
    "finish",
    "eligible",
    "eligible_bankrupt",
    "eligible_closed",
    "eligible_sibling",
    "repaid",
    "repaid_amount",
    "closed",
    "lost_wages",
    "deficiency_carried",
    "deficiency_paid",
    "deficiency_vanished",
    "firm_marks",
    "pledge_turns",
    "margin_calls",
    "margin_sum",
    "margin_all",
    "turns",
    "real_gdp",
    "population",
)


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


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
            if p.endswith(".closing.json"):
                out["closing"] = load(base, p)
            elif p.endswith(".json"):
                out["summary"] = load(base, p)
        data[name] = out

    def collapse(d):
        return sum(((d.get("summary") or {}).get("collapse") or {}).get("counts", {}).values())

    tot = {arm: dict.fromkeys(KEYS, 0) for arm in ("off", "on")}
    cover_max = {"off": 0.0, "on": 0.0}
    cpi_ratios = []
    lines = [
        "## full の組（切 → 入）",
        "",
        "| 組 | 崩れ | 閉鎖の途中の倒産 | 返済の遅れの倒産 | 企業の余りで払えたのに倒産（閉鎖の途中・返済の遅れ） "
        "| 企業の余りで払える閉鎖の終わり（倒産・閉じた） | 入で企業が返した | 閉じた施設 "
        "| 実質 GDP（最後の 50 ターン平均） | 人口（最後） | 物価指数（最後） |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    pairs = 0
    for name in sorted(data):
        m = NAME.match(name)
        if not m or m["arm"] != "off":
            continue
        on = name.replace("cr-off-", "cr-on-", 1)
        if "closing" not in data[name] or "closing" not in data.get(on, {}):
            continue
        pairs += 1
        so, sn = data[name]["closing"], data[on]["closing"]
        for arm, d, s in (("off", data[name], so), ("on", data[on], sn)):
            t = tot[arm]
            t["collapse"] += collapse(d)
            for k in KEYS[1:]:
                t[k] += s.get(k, 0)
            cover_max[arm] = max(cover_max[arm], s.get("cover_use_max", 0.0))
        if so.get("cpi_mean"):
            cpi_ratios.append(sn.get("cpi_mean", 0) / so["cpi_mean"])

        def solvent(s):
            return f"{s['solvent_closing']}・{s['solvent_arrears']}"

        def eligible(s):
            return f"{s['eligible']}（{s['eligible_bankrupt']}・{s['eligible_closed']}）"

        lines.append(
            f"| {m['scenario']}-s{m['seed']} | {collapse(data[name])} → {collapse(data[on])} | "
            f"{so['bankrupt_closing']} → {sn['bankrupt_closing']} | "
            f"{so['bankrupt_arrears']} → {sn['bankrupt_arrears']} | {solvent(so)} → {solvent(sn)} | "
            f"{eligible(so)} → {eligible(sn)} | {so['repaid']} → {sn['repaid']} | "
            f"{so['closed']} → {sn['closed']} | "
            f"{so['real_gdp']:,.0f} → {sn['real_gdp']:,.0f} | "
            f"{so['population']:,} → {sn['population']:,} | "
            f"{so.get('cpi_mean', 0):.1f} → {sn.get('cpi_mean', 0):.1f} |"
        )
    o, n = tot["off"], tot["on"]

    def ratio(k):
        return n[k] / o[k] if o[k] else 0.0

    cpi_mid = statistics.median(cpi_ratios) if cpi_ratios else 0.0
    lines += [
        "",
        f"合計: 崩れ 切 {o['collapse']}・入 {n['collapse']}、閉鎖の途中の施設の倒産 切 {o['bankrupt_closing']}・"
        f"入 {n['bankrupt_closing']}（{ratio('bankrupt_closing'):.3f} 倍）、返済の遅れの施設の倒産 切 "
        f"{o['bankrupt_arrears']}・入 {n['bankrupt_arrears']}（{ratio('bankrupt_arrears'):.3f} 倍）、"
        f"実質 GDP {ratio('real_gdp'):.3f} 倍、人口 {ratio('population'):.3f} 倍、"
        f"物価指数の入÷切の中央値 {cpi_mid:.3f}",
        "",
        "## 参考（線の外）",
        "",
        f"- 企業の余り（企業の預金から未払いの税を引いた分）で払えたのに倒産した施設 切 閉鎖の途中 "
        f"{o['solvent_closing']}・返済の遅れ {o['solvent_arrears']}、入 閉鎖の途中 {n['solvent_closing']}・"
        f"返済の遅れ {n['solvent_arrears']}（入で企業が返すのは閉鎖の途中だけ）",
        f"- 閉鎖を終える場面（民営の企業の施設で、施設の預金で返しきれない）切 {o['finish']}・入 {n['finish']}。"
        f"うち企業の余りで払える場面 切 {o['eligible']}（倒産 {o['eligible_bankrupt']}・閉じた "
        f"{o['eligible_closed']}）、入 {n['eligible']}（倒産 {n['eligible_bankrupt']}・閉じた "
        f"{n['eligible_closed']}）",
        f"- 企業の余りで払える場面から 12 ターンの内に、同じ企業の別の施設が倒産した場面 切 "
        f"{o['eligible_sibling']}・入 {n['eligible_sibling']}（入で企業が返してお金が減った分、ほかの施設が"
        f"倒れていないかを見る）",
        f"- 入で企業が返した件 {n['repaid']}（額は島ごとの通貨の合計で、比べの目安だけ: "
        f"{n['repaid_amount']:,}）。閉鎖を終えてマスを空けた施設 切 {o['closed']}・入 {n['closed']}",
        f"- 民営の企業の施設の倒産 切 {o['bankrupt_firm']}・入 {n['bankrupt_firm']}、倒産の印のついた"
        f"企業×ターン 切 {o['firm_marks']}・入 {n['firm_marks']}",
        f"- 額の目安（島ごとの通貨の合計）: 差し押さえの終わりで取りはぐれた賃金 切 {o['lost_wages']:,}・"
        f"入 {n['lost_wages']:,}、企業への債権に回った担保割れ 切 {o['deficiency_carried']:,}・"
        f"入 {n['deficiency_carried']:,}、企業が返した担保割れ 切 {o['deficiency_paid']:,}・"
        f"入 {n['deficiency_paid']:,}、企業の清算で消えた担保割れ 切 {o['deficiency_vanished']:,}・"
        f"入 {n['deficiency_vanished']:,}",
        "",
        "## W-238 の残りの確かめ（FM-89 とは別。切の側は main と同じ動き）",
        "",
        f"- 資本家階級が株を担保に借りていた島×ターン 切 {o['pledge_turns']:,}・入 {n['pledge_turns']:,}。"
        f"追い証が出た島×ターン 切 {o['margin_calls']}・入 {n['margin_calls']}（額の目安 切 "
        f"{o['margin_sum']:,}・入 {n['margin_sum']:,}）、うち追い証が資本家階級の預金以上だった島×ターン 切 "
        f"{o['margin_all']}・入 {n['margin_all']}",
        f"- 借入の残高 ÷（担保の値打ち × firms.pledge_ratio）のいちばん大きい値 切 {cover_max['off']:.3f}・"
        f"入 {cover_max['on']:.3f}（1 を超えると追い証が出る）",
        "",
    ]
    whole = pairs == PAIRS

    def verdict(ok):
        return "hold" if not whole else ("pass" if ok else "fail")

    if o["bankrupt_closing"] > 0:
        closing_ok = n["bankrupt_closing"] <= 0.9 * o["bankrupt_closing"]
        closing_note = (
            f"切 {o['bankrupt_closing']} → 入 {n['bankrupt_closing']}"
            f"（{ratio('bankrupt_closing'):.3f} 倍。{pairs} 組）"
        )
    else:
        closing_ok = False
        closing_note = f"切 0 → 入 {n['bankrupt_closing']}（切でも起きなかった。効き目を見る場面がなかった）"
    if o["bankrupt_arrears"] > 0:
        arrears_ok = n["bankrupt_arrears"] <= 1.1 * o["bankrupt_arrears"]
        arrears_note = (
            f"切 {o['bankrupt_arrears']} → 入 {n['bankrupt_arrears']}（{ratio('bankrupt_arrears'):.3f} 倍）"
        )
    else:
        arrears_ok = n["bankrupt_arrears"] == 0
        arrears_note = f"切 0 → 入 {n['bankrupt_arrears']}"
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
            {"id": "closing", "verdict": verdict(closing_ok), "note": closing_note},
            {"id": "arrears", "verdict": verdict(arrears_ok), "note": arrears_note},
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
