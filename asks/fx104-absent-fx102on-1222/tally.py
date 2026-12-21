"""fx104-absent-fx102on-1222 の集計: FX-104（fx.swap_repay_other）の、留守の印を付けた長い試しの
2 回目（FX-102 が入の main）の切と入を、組（場面 × 種）ごとに並べ、合格線（tally.json。回す前に
決めた 7 本）を判定する。

- 保留にするとき: 8 組のどれかの切か入の出力が無い。
- 崩れの線は、1 回目 fx104-absent-long-1221（8 組、309 → 320）と合わせた 16 組で見る。"""

import argparse
import json
import os
import re
import statistics

RUN = re.compile(r"^fx104m-(?P<arm>off|on)-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
PAIRS = 8
FIRST = (309, 320)  # 1 回目 fx104-absent-long-1221 の崩れの合計（切・入）
COLLAPSE_MORE = 30  # full の測り（16 組）と同じ線
QUOTA_MORE = 0.05  # 枠いっぱいの借り手の割合の増え（FX-102 を入にしたときに受け入れた増えは 5.4 ポイント）


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def num(v):
    return f"{v:,}" if isinstance(v, int) else str(v)


def share(fx, full, turns):
    return fx[full] / fx[turns] if fx[turns] else 0.0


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
            runs[(m["arm"], m["scenario"], int(m["seed"]))] = got
    pairs = sorted({(sc, sd) for (_, sc, sd) in runs})
    full = [p for p in pairs if ("off",) + p in runs and ("on",) + p in runs]
    hold = []
    if len(full) < PAIRS:
        hold.append(f"切と入のそろった組が {len(full)}（{PAIRS} のはず）")

    lines = [
        "## 組ごと（切 → 入）",
        "",
        (
            "Z は留守の印を付けた決済通貨（その発行国の島の番号）、Y は台本が作った 2 つ目の圏の通貨。"
            "額は Z の額。枠いっぱいは、留守の間の借り手の島×ターンのうち、借りられる枠が残っていない割合。"
        ),
        "",
        (
            "| 組 | Z・Y | 印を付けたときの Z の借り手・借り | 最後の Z の借り "
            "| ほかの外貨で返した額（発行国へ・ほかの貸し手へ） | FX-92 の帳消し（留守の間） "
            "| FX-82 の免除（留守の間） | Z の借り手の枠いっぱい | 全部の借り手の枠いっぱい "
            "| 全部の通貨の借りの合計（留守の間の 12 ターンおきの平均、入÷切） |"
        ),
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    growth = [
        "## 崩れ・実質 GDP・人口・物価（切 → 入）",
        "",
        (
            "| 組 | 崩れ | 実質 GDP（最後の 50 ターンの平均） | 実質 GDP（留守の間の 12 ターンおきの平均） "
            "| 人口（最後） | 物価指数（最後） | 経常と金融の食い違い・確かめの問題のターン "
            "| 印を付ける直前の指紋 |"
        ),
        "|---|---|---|---|---|---|---|---|",
    ]
    tot = {arm: {"collapse": 0, "gdp": 0.0, "pop": 0} for arm in ("off", "on")}
    cpi_ratios, quota_diff, any_diff, debt_ratios, gdp_all = [], [], [], [], []
    digest_bad, books_bad = [], []
    engaged_n = engaged_yes = 0
    for sc, sd in full:
        off, on = runs[("off", sc, sd)], runs[("on", sc, sd)]
        fo, fn = off["fx"], on["fx"]
        so, sn = off["summary"], on["summary"]
        label = f"{sc} 種 {sd}"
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

        def mean(fx, key):
            rows = [r[key] for r in fx["series"]]
            return sum(rows) / len(rows) if rows else 0.0

        qo = share(fo, "quota_full_borrower_turns", "borrower_turns")
        qn = share(fn, "quota_full_borrower_turns", "borrower_turns")
        ao = share(fo, "quota_full_any_turns", "any_borrower_turns")
        an = share(fn, "quota_full_any_turns", "any_borrower_turns")
        quota_diff.append(qn - qo)
        any_diff.append(an - ao)
        debt = mean(fn, "debt_all") / mean(fo, "debt_all") if mean(fo, "debt_all") else 0.0
        debt_ratios.append(debt)
        whole = mean(fn, "real_gdp") / mean(fo, "real_gdp") if mean(fo, "real_gdp") else 0.0
        gdp_all.append(whole)
        lines.append(
            f"| {label} | {fn['absent_currency']}・{fn['second_bloc_currency']} "
            f"| {fn['absent_borrowers']}・{num(fn['owed_z_at_mark'])} "
            f"| {num(fo['owed_z_end'])} → {num(fn['owed_z_end'])} "
            f"| {num(fn['repaid_other_absent'][0])}・{num(fn['repaid_other_absent'][1])} "
            f"| {num(fo['relieved_z_absent'])} → {num(fn['relieved_z_absent'])} "
            f"| {num(fo['waived_z_absent'])} → {num(fn['waived_z_absent'])} "
            f"| {qo:.1%} → {qn:.1%} | {ao:.1%} → {an:.1%} | {debt:.3f} |"
        )
        gdp_ratio = fn["real_gdp_last"] / fo["real_gdp_last"] if fo["real_gdp_last"] else 0.0
        growth.append(
            f"| {label} | {co} → {cn} | {gdp_ratio:.4f} 倍 | {whole:.4f} 倍 "
            f"| {num(fo['population'])} → {num(fn['population'])} "
            f"| {fo['price_index']:.2f} → {fn['price_index']:.2f} "
            f"| {fo['bop_mismatch']}・{fo['check_problem_turns']} → "
            f"{fn['bop_mismatch']}・{fn['check_problem_turns']} | {'同じ' if same else '違う'} |"
        )
    gdp_ratio = tot["on"]["gdp"] / tot["off"]["gdp"] if tot["off"]["gdp"] else 0.0
    pop_ratio = tot["on"]["pop"] / tot["off"]["pop"] if tot["off"]["pop"] else 0.0
    cpi_mid = statistics.median(cpi_ratios) if cpi_ratios else 0.0
    quota_mean = statistics.mean(quota_diff) if quota_diff else 0.0
    any_mean = statistics.mean(any_diff) if any_diff else 0.0
    more = tot["on"]["collapse"] - tot["off"]["collapse"]
    both = more + FIRST[1] - FIRST[0]
    growth += [
        "",
        (
            f"合計: 崩れ {tot['off']['collapse']} → {tot['on']['collapse']}（1 回目と合わせて {both:+d}）、"
            f"実質 GDP {gdp_ratio:.4f} 倍（留守の間を通した平均 "
            f"{statistics.mean(gdp_all) if gdp_all else 0.0:.4f} 倍）、人口 {pop_ratio:.4f} 倍、"
            f"物価指数の入÷切の中央値 {cpi_mid:.4f}"
        ),
        "",
        (
            f"枠いっぱいの割合の差（入 − 切）の平均: Z の借り手 {quota_mean * 100:+.1f} ポイント、"
            f"全部の借り手 {any_mean * 100:+.1f} ポイント。全部の通貨の借りの合計の入÷切の平均 "
            f"{statistics.mean(debt_ratios) if debt_ratios else 0.0:.3f}"
        ),
    ]
    hold_note = ("（保留: " + "、".join(hold) + "）") if hold else ""

    def verdict(ok):
        return "hold" if hold else ("pass" if ok else "fail")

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
                "verdict": "hold" if engaged_n == 0 else verdict(engaged_yes * 2 >= engaged_n),
                "note": f"Z の借り手のいた入 {engaged_n} 本のうち、ほかの外貨で返した run "
                f"{engaged_yes} 本" + hold_note,
            },
            {
                "id": "growth",
                "verdict": verdict(gdp_ratio >= 0.98 and pop_ratio >= 0.98),
                "note": f"実質 GDP {gdp_ratio:.4f} 倍・人口 {pop_ratio:.4f} 倍" + hold_note,
            },
            {
                "id": "collapse",
                "verdict": verdict(both <= COLLAPSE_MORE),
                "note": f"この 8 組 {tot['off']['collapse']} → {tot['on']['collapse']}、1 回目と合わせて "
                f"{both:+d}" + hold_note,
            },
            {
                "id": "cpi",
                "verdict": verdict(bool(cpi_ratios) and cpi_mid <= 1.05),
                "note": f"入÷切 の中央値 {cpi_mid:.4f}（{len(cpi_ratios)} 組）" + hold_note,
            },
            {
                "id": "quota",
                "verdict": verdict(bool(quota_diff) and quota_mean <= QUOTA_MORE),
                "note": f"差の平均 {quota_mean * 100:+.1f} ポイント（組ごと "
                + "・".join(f"{d * 100:+.1f}" for d in quota_diff)
                + "）"
                + hold_note,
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
