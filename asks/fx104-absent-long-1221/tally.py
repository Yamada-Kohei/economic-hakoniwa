"""fx104-absent-long-1221 の集計: FX-104（fx.swap_repay_other）の、留守の印を付けた長い試しの切と入を
組（形 × 場面 × 種）ごとに並べ、合格線（tally.json。回す前に決めた 7 本）を判定する。

- 保留にするとき: 8 組のどれかの切か入の出力が無い。同じ腕・場面・種の stay と return の、印を消す
  ターン（220）の直前の世界の指紋が違う（そこまでは同じ計算のはず）。
- 留守の間の最後: stay は最後のターン、return は印を消す直前。"""

import argparse
import json
import os
import re
import statistics

RUN = re.compile(
    r"^fx104l-(?P<arm>off|on)-(?P<variant>stay|return)-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$"
)
PAIRS = 8
LINES = ("digest", "books", "engaged", "return", "growth", "collapse", "cpi")


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def num(v):
    return f"{v:,}" if isinstance(v, int) else str(v)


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
            if p.endswith(".fx104.json"):
                got["fx"] = load(base, p)
            elif p.endswith(".json"):
                got["summary"] = load(base, p)
        if "fx" in got and "summary" in got:
            runs[(m["arm"], m["variant"], m["scenario"], int(m["seed"]))] = got
    pairs = sorted({(v, sc, sd) for (_, v, sc, sd) in runs})
    full = [p for p in pairs if ("off",) + p in runs and ("on",) + p in runs]
    hold = []
    if len(full) < PAIRS:
        hold.append(f"切と入のそろった組が {len(full)}（{PAIRS} のはず）")
    for arm in ("off", "on"):
        for sc, sd in sorted({(sc, sd) for (_, sc, sd) in full}):
            st, rt = runs.get((arm, "stay", sc, sd)), runs.get((arm, "return", sc, sd))
            if st and rt and st["fx"].get("digest_at_return") != rt["fx"].get("digest_at_return"):
                hold.append(f"{arm} {sc} 種 {sd} の stay と return の 220 ターンの指紋が違う")

    def last_owed(fx):
        return fx["owed_z_at_return"] if fx["variant"] == "return" else fx["owed_z_end"]

    lines = [
        "## 組ごと（切 → 入）",
        "",
        (
            "Z は留守の印を付けた決済通貨（その発行国の島の番号）、Y は台本が作った 2 つ目の圏の通貨。"
            "留守の間の最後は、stay は最後のターン、return は印を消す直前。額は Z の額。"
        ),
        "",
        (
            "| 組 | Z・Y | 印を付けたときの Z の借り手・借り | 留守の間の最後の Z の借り "
            "| ほかの外貨で返した額（発行国へ・ほかの貸し手へ） | 発行国が作って貸した額（最後） "
            "| 発行国への W の返済の数えの最大 | FX-92 の帳消し（留守の間） | FX-82 の免除（留守の間） "
            "| 枠いっぱいの借り手の島×ターン | 置いた初めのレート（比の幅・0.5〜2 倍の外） |"
        ),
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    growth = [
        "## 崩れ・実質 GDP・人口・物価（切 → 入）",
        "",
        (
            "| 組 | 崩れ | 実質 GDP（最後の 50 ターンの平均） | 人口（最後） | 物価指数（最後） "
            "| 経常と金融の食い違い・確かめの問題のターン | 印を付ける直前の指紋 |"
        ),
        "|---|---|---|---|---|---|---|",
    ]
    tot = {arm: {"collapse": 0, "gdp": 0.0, "pop": 0} for arm in ("off", "on")}
    cpi_ratios = []
    digest_bad, books_bad = [], []
    engaged_n = engaged_yes = 0
    return_bad, return_n = [], 0
    for v, sc, sd in full:
        off, on = runs[("off", v, sc, sd)], runs[("on", v, sc, sd)]
        fo, fn = off["fx"], on["fx"]
        so, sn = off["summary"], on["summary"]
        label = f"{v} {sc} 種 {sd}"
        co = sum(((so.get("collapse") or {}).get("counts") or {}).values())
        cn = sum(((sn.get("collapse") or {}).get("counts") or {}).values())
        tot["off"]["collapse"] += co
        tot["on"]["collapse"] += cn
        tot["off"]["gdp"] += fo["real_gdp_last"]
        tot["on"]["gdp"] += fn["real_gdp_last"]
        tot["off"]["pop"] += fo["population"]
        tot["on"]["pop"] += fn["population"]
        if fo["price_index"]:
            cpi_ratios.append(fn["price_index"] / fo["price_index"])
        same = fo.get("digest_at_mark") is not None and fo["digest_at_mark"] == fn.get(
            "digest_at_mark"
        )
        if not same:
            digest_bad.append(label)
        if fn["bop_mismatch"] > fo["bop_mismatch"] or (
            fn["check_problem_turns"] > fo["check_problem_turns"]
        ):
            books_bad.append(label)
        if fn["absent_borrowers"] > 0:
            engaged_n += 1
            engaged_yes += sum(fn["repaid_other_absent"]) > 0
        if v == "return":
            return_n += 1
            if sum(fn["repaid_other_after_return"]) != 0 or fn["issued_out_raw_end"] != 0:
                return_bad.append(label)
        rate = "なし"
        if fn["first_rates"]:
            rate = (
                f"{fn['first_rates']}（{fn['first_rate_ratio_min']:.3f}〜"
                f"{fn['first_rate_ratio_max']:.3f}・{fn['first_rate_jumps']}）"
            )
        lines.append(
            f"| {label} | {fn['absent_currency']}・{fn['second_bloc_currency']} "
            f"| {fn['absent_borrowers']}・{num(fn['owed_z_at_mark'])} "
            f"| {num(last_owed(fo))} → {num(last_owed(fn))} "
            f"| {num(fn['repaid_other_absent'][0])}・{num(fn['repaid_other_absent'][1])} "
            f"| {num(fo['issued_end'])} → {num(fn['issued_end'])} "
            f"| {num(fn['issued_out_raw_max'])} "
            f"| {num(fo['relieved_z_absent'])} → {num(fn['relieved_z_absent'])} "
            f"| {num(fo['waived_z_absent'])} → {num(fn['waived_z_absent'])} "
            f"| {fo['quota_full_borrower_turns']}/{fo['borrower_turns']} → "
            f"{fn['quota_full_borrower_turns']}/{fn['borrower_turns']} | {rate} |"
        )
        gdp_ratio = fn["real_gdp_last"] / fo["real_gdp_last"] if fo["real_gdp_last"] else 0.0
        growth.append(
            f"| {label} | {co} → {cn} | {gdp_ratio:.4f} 倍 | {num(fo['population'])} → "
            f"{num(fn['population'])} | {fo['price_index']:.2f} → {fn['price_index']:.2f} "
            f"| {fo['bop_mismatch']}・{fo['check_problem_turns']} → "
            f"{fn['bop_mismatch']}・{fn['check_problem_turns']} | {'同じ' if same else '違う'} |"
        )
    gdp_ratio = tot["on"]["gdp"] / tot["off"]["gdp"] if tot["off"]["gdp"] else 0.0
    pop_ratio = tot["on"]["pop"] / tot["off"]["pop"] if tot["off"]["pop"] else 0.0
    cpi_mid = statistics.median(cpi_ratios) if cpi_ratios else 0.0
    growth += [
        "",
        (
            f"合計: 崩れ {tot['off']['collapse']} → {tot['on']['collapse']}、実質 GDP {gdp_ratio:.4f} 倍、"
            f"人口 {pop_ratio:.4f} 倍、物価指数の入÷切の中央値 {cpi_mid:.4f}"
        ),
    ]
    hold_note = ("（保留: " + "、".join(hold) + "）") if hold else ""

    def verdict(ok):
        return "hold" if hold else ("pass" if ok else "fail")

    engaged_ok = engaged_n > 0 and engaged_yes * 2 >= engaged_n
    result = {
        "lines": [
            {
                "id": "digest",
                "verdict": verdict(not digest_bad and bool(full)),
                "note": (
                    "違う組: " + "、".join(digest_bad) if digest_bad else f"{len(full)} 組とも同じ"
                )
                + hold_note,
            },
            {
                "id": "books",
                "verdict": verdict(not books_bad and bool(full)),
                "note": ("切より多い組: " + "、".join(books_bad) if books_bad else "どの組も切以下")
                + hold_note,
            },
            {
                "id": "engaged",
                "verdict": "hold" if hold or engaged_n == 0 else verdict(engaged_ok),
                "note": f"Z の借り手のいた入 {engaged_n} 本のうち、ほかの外貨で返した run "
                f"{engaged_yes} 本" + hold_note,
            },
            {
                "id": "return",
                "verdict": verdict(not return_bad and return_n > 0),
                "note": (
                    "戻った後に返したか数えが残った組: " + "、".join(return_bad)
                    if return_bad
                    else f"return の入 {return_n} 本とも、戻った後の返済 0・数えなし"
                )
                + hold_note,
            },
            {
                "id": "growth",
                "verdict": verdict(gdp_ratio >= 0.98 and pop_ratio >= 0.98),
                "note": f"実質 GDP {gdp_ratio:.4f} 倍・人口 {pop_ratio:.4f} 倍" + hold_note,
            },
            {
                "id": "collapse",
                "verdict": verdict(tot["on"]["collapse"] <= tot["off"]["collapse"] + 15),
                "note": f"{tot['off']['collapse']} → {tot['on']['collapse']}" + hold_note,
            },
            {
                "id": "cpi",
                "verdict": verdict(bool(cpi_ratios) and cpi_mid <= 1.05),
                "note": f"入÷切 の中央値 {cpi_mid:.4f}（{len(cpi_ratios)} 組）" + hold_note,
            },
        ]
    }
    os.makedirs(a.out, exist_ok=True)
    head = [f"保留: {'、'.join(hold)}", ""] if hold else []
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(head + lines + [""] + growth) + "\n")
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
