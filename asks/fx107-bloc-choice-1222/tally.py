"""fx107-bloc-choice の集計: 商社の圏の選び直し（FX-107、段 1）と 2 番目の圏からの輸入（FX-108、
段 2）を、圏を重ねた世界で、切（off）・段 1（one）・段 1＋段 2（two）の 3 つの腕で比べる。組（場面・
圏の形・種）ごとに並べ、合格線（tally.json。回す前に決めた物）を段ごとに判定する。

- 段 1 の線（one_*）は、段 1 を切と比べる。段 2 の線（two_*）は、段 1＋段 2 を段 1 と比べる（段 2 を
  足した分の値打ちと副作用）。計算の時間と帳尻（both_*）は、2 つの腕とも切と比べる。
- 既定を入にする判断は段ごと。段 1 の線が全部内なら段 1 を入にしてよい。段 2 は、段 1 が入に
  なって、段 2 の線も全部内のときだけ入にしてよい。
- 額は決まった値段で足した物。61 ターン目から後だけを見る（圏ができて商社がそろうまでを除く）。
- 保留（hold）: 16 組のどれかの腕の出力が無い、3 つの腕のターン数が違う、時間の回しが無い（時間の線
  だけ）。"""

import argparse
import json
import os
import re
import statistics

RUN = re.compile(
    r"^fx107-(?P<arm>off|one|two)-(?P<scenario>[a-z]+)-(?P<pattern>[op])-s(?P<seed>[0-9]+)$"
)
TIME = re.compile(r"^fx107-time-")
ARMS = ("off", "one", "two")
NAMES = {"one": "段 1", "two": "段 1＋段 2"}
PAIRS = 16
EARLY = "t1_60"  # 線で見ない期間
STEPS = {"one": "off", "two": "one"}  # 腕 → 比べる相手
WHYS = {  # 輸入の注文が止まったわけ（modules/trade の WHY_*）
    "None": "止まっていない",
    "money": "決済通貨が足りない",
    "funds": "商社の預金が足りない",
    "sellers": "圏の売りが足りないか高い",
    "capacity": "扱える重さの上限",
    "ships": "空いた船が足りない",
    "price": "引き合わない",
    "quota": "輸入の割り当て",
    "blockade": "封鎖",
    "no_price": "圏にまだ値段がない",
}
IMPORTS = {"one": 1.10, "two": 1.00}  # 2 つ以上の圏に入った島に届いた輸入（以上）
ALT = {"one": 0.90, "two": 0.80}  # 届かず、別の圏に買える売れ残りがあった額（以下）
LEFT = {"one": "alt", "two": "alt_other"}  # その額を見る島（段 2 は計画経済の島では働かない）
COLLAPSE_MORE = 30
KEEP = 0.98  # 実質 GDP と人口（以上）
CPI = 1.05  # 物価指数の比の中央値（以下）
PLANNED = 0.95  # 計画経済の島に届いた輸入（以上）
SHORTAGE = 1.02  # 段 2: 島の市場で買えなかった割合（以下。圏の数で分けた 2 つの島の組とも）
TRADERS = 1.10  # 段 2: 商社の赤字と廃棄した荷の額の和（以下）
# 段 2: 倒産した・閉じた商社の数は、比がこれ以下か、増えがこれまで（数が少なく揺れが大きい）
GONE, GONE_MORE = 1.20, 20
SECONDS = 1.10


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def pick(d, *want, early=False):
    """キー「…|…|期間」の表から、want の語を全部含む分の和（初めの期間は early のときだけ）。"""
    total = 0
    for k, v in (d or {}).items():
        parts = k.split("|")
        if all(w in parts for w in want) and (early or EARLY not in parts):
            total += v
    return total


def ratio(a, b):
    return a / b if b else 0.0


def collapses(summary):
    return sum(((summary.get("collapse") or {}).get("counts") or {}).values())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest")
    ap.add_argument("--out")
    a = ap.parse_args()
    with open(a.manifest, encoding="utf-8") as fh:
        man = json.load(fh)
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(a.manifest))
    runs, timed = {}, None
    for name, info in sorted(man["runs"].items()):
        m, got = RUN.match(name), {}
        for p in info.get("artifacts", {}).values():
            if p.endswith(".fx107.json"):
                got["fx"] = load(base, p)
            elif p.endswith(".json"):
                got["summary"] = load(base, p)
        if TIME.match(name) and "fx" in got:
            timed = got["fx"]
        elif m and "fx" in got and "summary" in got:
            runs[(m["arm"], m["scenario"], m["pattern"], int(m["seed"]))] = got
    pairs = sorted({k[1:] for k in runs})
    full = [p for p in pairs if all((arm,) + p in runs for arm in ARMS)]
    hold = []
    if len(full) < PAIRS:
        hold.append(f"3 つの腕のそろった組が {len(full)}（{PAIRS} のはず）")
    short = [p for p in full if len({runs[(arm,) + p]["fx"]["turns"] for arm in ARMS}) != 1]
    if short:
        hold.append(f"ターン数の違う組が {len(short)}")

    keys = {
        "got": ("got", "multi"),  # 2 つ以上の圏に入った島に届いた輸入
        "got_planned": ("got", "planned"),
        "got_single": ("got", "single"),  # 1 つの圏だけに入った島
        "got_all": ("got",),
        "ordered": ("ordered", "multi"),
        "short": ("short", "multi"),
        "alt": ("alt", "multi"),
        "alt_other": ("alt", "multi", "other"),  # 段 2 が働く、市場経済・混合経済の島だけ
        "sold": ("sold", "multi"),
        "offered": ("offered", "multi"),
        "sell_alt": ("sell_alt", "multi"),
        "orders_n": ("orders_n", "multi"),
        "nosupply_n": ("nosupply_n", "multi"),
        "seq_n": ("seq_n", "multi"),
        "moved_n": ("moved_n", "multi"),
        "split_second": ("split_second",),
        "home_demand": ("home_demand", "multi"),
        "home_unmet": ("home_unmet", "multi"),
        "single_demand": ("home_demand", "single"),
        "single_unmet": ("home_unmet", "single"),
        "gdp_multi": ("real_gdp", "multi"),
        "gdp_single": ("real_gdp", "single"),
        "turns_multi": ("island_turns", "multi"),
        "turns_single": ("island_turns", "single"),
        "loss": ("trader_loss",),
        "waste": ("trader_waste",),
        "bankrupt": ("traders_closed", "facility_bankrupt"),
        "closing": ("traders_closed", "facility_closing"),
    }
    tot = {arm: dict.fromkeys(keys, 0) for arm in ARMS}
    for arm in ARMS:
        tot[arm].update(collapse=0, gdp=0.0, pop=0, bad=0, checks=0)
    cpi = {"one": [], "two": []}  # 組ごとの、比べる相手に対する比
    wars = []
    lines = [
        "## 組ごと（切 → 段 1 → 段 1＋段 2）",
        "",
        "輸入と売れ残りの列は、61 ターン目から後の、決まった値段で足した額の切に対する比。"
        "圏は最後に数えたターンの加盟の数。",
        "",
        "| 組 | 圏 | 2 つ以上の圏の島に届いた輸入 | 計画経済の島に届いた輸入 "
        "| 届かず別の圏に売れ残りがあった額 | 圏で売れた輸出 | 崩れ "
        "| 実質 GDP（最後の 50 ターンの平均） | 人口 | 物価指数（最後） |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for p in full:
        row = {}
        for arm in ARMS:
            fx, summary = runs[(arm,) + p]["fx"], runs[(arm,) + p]["summary"]
            r = {k: pick(fx.get(spec[0]), *spec[1:]) for k, spec in keys.items()}
            r.update(
                collapse=collapses(summary),
                gdp=fx["real_gdp_last"],
                pop=fx["population"],
                bad=fx["bop_mismatch"],
                checks=fx["check_problem_turns"],
                cpi=fx["price_index"],
                blocs=fx["blocs"],
            )
            row[arm] = r
            for k, v in r.items():
                if k in tot[arm]:
                    tot[arm][k] += v
        for arm, other in STEPS.items():
            if row[other]["cpi"]:
                cpi[arm].append(row[arm]["cpi"] / row[other]["cpi"])
        if p[0] == "war":
            wars.append((p, row))

        def rel(key, row=row):
            return " → ".join(f"{ratio(row[arm][key], row['off'][key]):.2f}" for arm in ARMS[1:])

        sc, pattern, seed = p
        lines.append(
            f"| {sc} {'重ね 3 つ' if pattern == 'o' else '公開の形'} 種 {seed} "
            f"| {'・'.join(str(n) for n in row['off']['blocs'])} "
            f"| {rel('got')} | {rel('got_planned')} | {rel('alt')} | {rel('sold')} "
            f"| {' → '.join(str(row[arm]['collapse']) for arm in ARMS)} "
            f"| {rel('gdp')} | {rel('pop')} "
            f"| {' → '.join(format(row[arm]['cpi'], '.1f') for arm in ARMS)} |"
        )

    def total(key, arm, over="off"):
        return ratio(tot[arm][key], tot[over][key])

    for arm in ARMS:  # 島の組ごとの実質 GDP は、島×ターンの平均で比べる
        for side in ("multi", "single"):
            t = tot[arm]
            t[f"mean_{side}"] = ratio(t[f"gdp_{side}"], t[f"turns_{side}"])
    mid = {arm: statistics.median(v) if v else 0.0 for arm, v in cpi.items()}
    lines += [
        "",
        "## 合計（比）",
        "",
        "| 見る物 | 段 1 ÷ 切 | 段 1＋段 2 ÷ 切 | 段 1＋段 2 ÷ 段 1 |",
        "|---|---|---|---|",
    ]
    for label, key in (
        ("2 つ以上の圏の島に届いた輸入", "got"),
        ("計画経済の島に届いた輸入", "got_planned"),
        ("1 つの圏だけの島に届いた輸入", "got_single"),
        ("全部の島に届いた輸入", "got_all"),
        ("届かなかった額", "short"),
        ("届かず、別の圏に買える売れ残りがあった額", "alt"),
        ("そのうち市場経済・混合経済の島", "alt_other"),
        ("圏で売れた輸出", "sold"),
        ("売れ残り、別の圏に買い残しがあった額", "sell_alt"),
        ("実質 GDP（最後の 50 ターンの平均）", "gdp"),
        ("2 つ以上の圏の島の実質 GDP（島×ターンの平均）", "mean_multi"),
        ("1 つの圏だけの島の実質 GDP（島×ターンの平均）", "mean_single"),
        ("人口（最後）", "pop"),
        ("商社の赤字の和（物価で割る）", "loss"),
        ("商社が廃棄した荷の額", "waste"),
    ):
        cells = [total(key, "one"), total(key, "two"), total(key, "two", "one")]
        lines.append(f"| {label} | {' | '.join(f'{c:.4f}' for c in cells)} |")
    lines += [
        "",
        "| 見る物（2 つ以上の圏の島） | 切 | 段 1 | 段 1＋段 2 |",
        "|---|---|---|---|",
    ]
    for label, a_key, b_key in (
        ("売りの 0 の圏に出した注文の割合", "nosupply_n", "orders_n"),
        ("前のターンと圏が替わった注文の割合", "moved_n", "seq_n"),
        ("注文のうち届かなかった額の割合（5 ターンに 1 回の分 × 5）", "short", "ordered"),
        ("輸出の荷のうち圏で売れた額の割合", "sold", "offered"),
        ("1 つ目でない圏に出した額の割合", "split_second", "ordered"),
        ("島の市場の買いたい量のうち買えなかった割合", "home_unmet", "home_demand"),
        ("同じ割合（1 つの圏だけの島）", "single_unmet", "single_demand"),
    ):
        cells = []
        for arm in ARMS:
            part = ratio(tot[arm][a_key], tot[arm][b_key]) * (5 if a_key == "short" else 1)
            cells.append(f"{part:.1%}")
        lines.append(f"| {label} | {' | '.join(cells)} |")
    lines += _wars(wars) + _why(runs, full) + _unmet(runs, full) + _traders(runs, full)
    lines += _seconds(timed)

    note = ("（保留: " + "、".join(hold) + "）") if hold else ""

    def verdict(*oks):
        return "hold" if hold else ("pass" if all(oks) else "fail")

    result = {"lines": []}

    def line(name, oks, text):
        result["lines"].append({"id": name, "verdict": verdict(*oks), "note": text + note})

    for arm, other in STEPS.items():
        against = "切に対して" if other == "off" else "段 1 に対して"

        def rate(key, arm=arm, other=other):
            return total(key, arm, other)

        line(f"{arm}_imports", [rate("got") >= IMPORTS[arm]], f"{against} {rate('got'):.4f} 倍")
        left = rate(LEFT[arm])
        line(f"{arm}_left", [left <= ALT[arm]], f"{against} {left:.4f} 倍")
        more = tot[arm]["collapse"] - tot[other]["collapse"]
        line(
            f"{arm}_collapse",
            [more <= COLLAPSE_MORE],
            f"{tot[other]['collapse']} → {tot[arm]['collapse']}（{more:+d}）",
        )
        line(
            f"{arm}_life",
            [rate("gdp") >= KEEP, rate("pop") >= KEEP, bool(cpi[arm]) and mid[arm] <= CPI],
            f"{against} 実質 GDP {rate('gdp'):.4f} 倍・人口 {rate('pop'):.4f} 倍・"
            f"物価指数の比の中央値 {mid[arm]:.4f}",
        )
        line(
            f"{arm}_planned",
            [rate("got_planned") >= PLANNED],
            f"{against} {rate('got_planned'):.4f} 倍",
        )
    oks, texts = [], []
    for label, side in (("2 つ以上の圏の島", "home"), ("1 つの圏だけの島", "single")):
        share = {arm: ratio(tot[arm][f"{side}_unmet"], tot[arm][f"{side}_demand"]) for arm in ARMS}
        oks.append(share["two"] <= SHORTAGE * share["one"])
        texts.append(
            f"{label} 段 1 {share['one']:.2%} → 段 1＋段 2 {share['two']:.2%}"
            f"（{ratio(share['two'], share['one']):.4f} 倍）"
        )
    line("two_shortage", oks, "・".join(texts))
    cost = {arm: tot[arm]["loss"] + tot[arm]["waste"] for arm in ARMS}
    gone = {arm: tot[arm]["bankrupt"] + tot[arm]["closing"] for arm in ARMS}
    line(
        "two_traders",
        [
            cost["two"] <= TRADERS * cost["one"],
            gone["two"] <= max(GONE * gone["one"], gone["one"] + GONE_MORE),
        ],
        f"赤字と廃棄の和 段 1 の {ratio(cost['two'], cost['one']):.4f} 倍・"
        f"倒産した ＋ 閉じた数 {gone['one']} → {gone['two']}",
    )
    moved = {arm: ratio(tot[arm]["moved_n"], tot[arm]["seq_n"]) for arm in ARMS}
    line(
        "two_moved",
        [moved["two"] <= moved["one"]],
        f"段 1 {moved['one']:.1%} → 段 1＋段 2 {moved['two']:.1%}",
    )
    if timed:
        after = {
            arm: sum(v for k, v in s.items() if k != EARLY) for arm, s in timed["seconds"].items()
        }
        sec = {arm: ratio(after[arm], after["off"]) for arm in STEPS}
        ok = "pass" if max(sec.values()) <= SECONDS else "fail"
        text = "・".join(f"{NAMES[arm]} {v:.4f} 倍" for arm, v in sec.items())
    else:
        ok, text = "hold", "時間の回しの出力が無い"
    result["lines"].append({"id": "both_seconds", "verdict": ok, "note": text})
    line(
        "both_books",
        [tot[arm][key] <= tot["off"][key] for arm in STEPS for key in ("bad", "checks")],
        "国際収支の食い違い（島×ターン）・確かめの問題のターン "
        + " → ".join(f"{tot[arm]['bad']}・{tot[arm]['checks']}" for arm in ARMS),
    )
    os.makedirs(a.out, exist_ok=True)
    head = [f"保留: {'、'.join(hold)}", ""] if hold else []
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(head + lines) + "\n")
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=1)


def _wars(wars):
    """戦争の場面の組は 1 つずつ見る（封鎖・禁輸の時に、2 番目の圏が迂回になるか）。"""
    if not wars:
        return []
    out = [
        "",
        "## 戦争の場面の組（2 つ以上の圏の島。封鎖・禁輸の時に 2 番目の圏が迂回になるかを見る）",
        "",
        "| 組 | 届いた輸入（段 1 ÷ 切） | 届いた輸入（段 1＋段 2 ÷ 段 1） "
        "| 取り逃がす額（段 1＋段 2 ÷ 段 1） | 1 つ目でない圏に出した額の割合 "
        "| 島の市場で買えなかった割合（切 → 段 1 → 段 1＋段 2） |",
        "|---|---|---|---|---|---|",
    ]
    for (scenario, pattern, seed), row in wars:
        unmet = " → ".join(
            f"{ratio(row[arm]['home_unmet'], row[arm]['home_demand']):.1%}" for arm in ARMS
        )
        out.append(
            f"| {scenario} {pattern} 種 {seed} | {ratio(row['one']['got'], row['off']['got']):.2f} "
            f"| {ratio(row['two']['got'], row['one']['got']):.2f} "
            f"| {ratio(row['two']['alt'], row['one']['alt']):.2f} "
            f"| {ratio(row['two']['split_second'], row['two']['ordered']):.1%} | {unmet} |"
        )
    return out


def _why(runs, full):
    """市場経済・混合経済の商社の輸入の注文が止まったわけ（段 3 を始めるかを見る）。"""
    out = [
        "",
        "## 市場経済・混合経済の商社の輸入の注文が止まったわけ（額の割合、61 ターン目から後）",
        "",
        "扱える重さの分が 2 割を超えれば、段 3（得意な品と圏）を考える。",
        "",
        "| わけ | 切 | 段 1 | 段 1＋段 2 |",
        "|---|---|---|---|",
    ]
    table = {arm: {} for arm in ARMS}
    for p in full:
        for arm in ARMS:
            for k, v in runs[(arm,) + p]["fx"].get("why", {}).items():
                parts = k.split("|")
                if parts[-1] != EARLY:
                    table[arm][parts[0]] = table[arm].get(parts[0], 0) + v
    for why in sorted(
        {w for t in table.values() for w in t}, key=lambda w: -table["off"].get(w, 0)
    ):
        cells = [f"{ratio(table[arm].get(why, 0), sum(table[arm].values())):.1%}" for arm in ARMS]
        out.append(f"| {WHYS.get(why, why)} | {' | '.join(cells)} |")
    return out


def _unmet(runs, full):
    """参考の欄: 買いたい量のうち買えなかった割合（島×ターンの平均、61 ターン目から後）。"""
    from_keys = (
        ("food", "家計の食料"),
        ("hh_other", "家計の食料の外"),
        ("inputs", "工場の原料と燃料"),
        ("equipment", "工場の設備"),
        ("household", "家計の全部"),
        ("factory", "工場の全部"),
    )
    out = [
        "",
        "## 参考: 買いたい量のうち買えなかった割合（島×ターンの平均、61 ターン目から後）",
        "",
        "| 分け | 切 | 段 1 | 段 1＋段 2 |",
        "|---|---|---|---|",
    ]
    for cat, label in from_keys:
        cells = []
        for arm in ARMS:
            total = n = 0
            for p in full:
                fx = runs[(arm,) + p]["fx"]
                total += sum(
                    v
                    for k, v in fx.get("unmet_sum", {}).items()
                    if k.split("|")[0] == cat and not k.endswith(EARLY)
                )
                n += sum(
                    v
                    for k, v in fx.get("unmet_n", {}).items()
                    if k.split("|")[0] == cat and not k.endswith(EARLY)
                )
            cells.append(f"{ratio(total, n):.2%}")
        out.append(f"| {label} | {' | '.join(cells)} |")
    return out


def _traders(runs, full):
    out = [
        "",
        "## 商社（島×ターンあたりの数と、閉じた・倒産した数）",
        "",
        "| 見る物 | 切 | 段 1 | 段 1＋段 2 |",
        "|---|---|---|---|",
    ]
    cells = {"社の数": [], "閉じた": [], "倒産した": []}
    for arm in ARMS:
        fx = [runs[(arm,) + p]["fx"] for p in full]
        turns = sum(pick(d.get("island_turns"), early=True) for d in fx)
        cells["社の数"].append(
            f"{ratio(sum(pick(d.get('traders'), early=True) for d in fx), turns):.2f}"
        )
        for label, kind in (("閉じた", "facility_closing"), ("倒産した", "facility_bankrupt")):
            cells[label].append(
                str(sum(pick(d.get("traders_closed"), kind, early=True) for d in fx))
            )
    out += [f"| {label} | {' | '.join(row)} |" for label, row in cells.items()]
    return out


def _seconds(timed):
    if not timed:
        return []
    out = [
        "",
        "## 計算の時間（同じプログラムの中で 1 ターンずつ交互に回した CPU の秒数。切に対する比）",
        "",
        "| 期間 | 切（秒） | 段 1 | 段 1＋段 2 |",
        "|---|---|---|---|",
    ]
    off = timed["seconds"]["off"]
    for p, v in off.items():
        out.append(
            f"| {p} | {v:.0f} | {ratio(timed['seconds']['one'].get(p, 0), v):.3f} "
            f"| {ratio(timed['seconds']['two'].get(p, 0), v):.3f} |"
        )
    return out


if __name__ == "__main__":
    main()
