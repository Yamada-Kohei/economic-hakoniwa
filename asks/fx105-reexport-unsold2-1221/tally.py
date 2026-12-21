"""fx105-reexport-unsold2-1221 の集計: 台帳 C4 の FX-105（trade.reexport_unsold_imports）をネオンの見直し #9659 で
直した版の切 16 本と入 16 本を組ごとに並べ、合格線（tally.json。前の測り fx105-reexport-unsold-1221 と同じ 4 本）を
判定する。前の集計に、#9659 の 4 で足すよう頼まれた 2 つ（綿花の外の財の 0.2 倍割れを線のすぐ下に・圏の値段の底）と、
#9659 の件の数え（輸出し直す圏が島の入っていない圏だった・bm でない圏で替えた・替えた荷を売り切ったときに運ぶ途中の
荷があった）を足した。

- 綿花の線: 最後の窓（120 ターン目から最後まで）の関門の行「島 N（体制）: cotton の値段が … ターン外れた（初めの
  lo〜hi 倍）」のうち、体制が market か mixed で lo（表示の小数 2 桁）が 0.2 未満の島を数える。関門の値段の比は
  「値段 ÷ 初めの値段 ÷ 物価指数の伸び」で、売り買いのあったターンだけの物（gate.py）。計画経済の島は FX-105 が
  変えないので線に入れず、参考に並べる。
- 崩れ: simulate の出力の collapse.counts の和。実質 GDP・人口・物価指数: 台本の .fx.json（w238-keep-food3-1221 と
  同じ数え方）。
- 切の世界の確かめ（参考）: 切の最後の指紋を、前の測り w238-keep-food2-1220 の切（main と同じ動き。prev-kf2-off.json）
  と組ごとに比べて、同じ組の数を出す。
- 参考: 綿花の外の財の 0.2 倍割れ・綿花の 4 倍超え（関門の上の端）の島の数、FX-105 が替えた回と量・向きの鍵の
  （商社 × 財 × ターン）・廃棄した荷の量（財ごと）、参考の欄「買いたい量のうち買えなかった割合」
  （会議 #9482 の結論 #9614）。
- 圏の値段の底（参考）: 台本の bloc_floor（圏 × 財ごとの、初めの値段に対する一番低い比）を、同じ組・同じ圏・同じ財の
  切と入で比べる。0.2 倍を割った圏 × 財の数（切 → 入）、底の比の入÷切 の中央値と 0.8 未満の数、入だけで割った
  圏 × 財の一覧（そのときの加盟国の数つき。小さい圏の値段が崩れていないかを見る）。"""

import argparse
import json
import os
import re
import statistics

RUN = re.compile(r"^fx105v2-(?P<arm>off|on)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
PAIRS = 16
HERE = os.path.dirname(os.path.abspath(__file__))
GATE = re.compile(
    r"^島 (?P<island>[0-9]+)（(?P<regime>[a-z]+)）: (?P<good>[a-z_]+) の値段が [0-9]+ ターン外れた"
    r"（初めの (?P<lo>[0-9.]+)〜(?P<hi>[0-9.]+) 倍）"
)
LOW = 0.2
HIGH = 4.0  # 関門の値段の範囲の上の端（gate.PRICE_RANGE）
OPEN = ("market", "mixed")
CATS = (
    ("household", "家計の全部"),
    ("food", "　うち食料"),
    ("hh_other", "　うち食料の外"),
    ("factory", "工場の全部"),
    ("inputs", "　うち原料・燃料"),
    ("equipment", "　うち設備（建てる・直す）"),
    ("public", "学校と大学"),
)
GROUP_LABELS = {"other": "計画経済でない島", "planned": "計画経済の島"}
FLOOR_GOODS = ("cotton", "coal")  # 圏の値段の底を財ごとに出す財（#9659 の 4）
FLOOR_DROP = 0.8  # 底の比の入÷切 がこれ未満の圏 × 財を数える
FLOOR_LIST = 30  # 入だけで 0.2 倍を割った圏 × 財の一覧の行の上限


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def gate_lines(summary):
    windows = summary.get("windows") or {}
    if not windows:
        return []
    last = str(max(int(k) for k in windows))
    out = []
    for line in (windows[last].get("gate") or {}).get("lines", []):
        m = GATE.match(line)
        if m:
            out.append((int(m["island"]), m["regime"], m["good"], float(m["lo"]), float(m["hi"])))
    return out


def values(summary, fx):
    lines = gate_lines(summary)
    low = [x for x in lines if x[3] < LOW]
    return {
        "cotton_low": sum(1 for x in low if x[2] == "cotton" and x[1] in OPEN),
        "cotton_low_planned": sum(1 for x in low if x[2] == "cotton" and x[1] not in OPEN),
        "other_low": sum(1 for x in low if x[2] != "cotton" and x[1] in OPEN),
        "cotton_high": sum(1 for x in lines if x[2] == "cotton" and x[4] > HIGH),
        "low_by_good": {g: sum(1 for x in low if x[2] == g and x[1] in OPEN) for g in {x[2] for x in low}},
        "collapse": sum(((summary.get("collapse") or {}).get("counts") or {}).values()),
        "real_gdp": fx["real_gdp"],
        "population": fx["population"],
        "cpi": fx["cpi_mean"],
        "starved": fx.get("starved", 0),
        "digest": summary.get("digest"),
    }


def unmet(d, cat, grp=None, p=None):
    """参考の欄の和（unmet_reference.unmet_summary と同じ形）: n・割合の和・裾・注文と約定の額・zero。"""
    acc = {"n": 0, "sum": 0.0, "tail20": 0, "tail50": 0, "want": 0.0, "got": 0.0, "islands": 0}
    for k, cnt in (d.get("unmet_islands") or {}).items():
        g, pp = k.split("|")
        if (grp is None or g == grp) and (p is None or pp == p):
            acc["islands"] += cnt
    for k, cnt in (d.get("unmet_n") or {}).items():
        c, g, pp = k.split("|")
        if c != cat or (grp is not None and g != grp) or (p is not None and pp != p):
            continue
        acc["n"] += cnt
        acc["sum"] += d["unmet_sum"].get(k, 0)
        acc["tail20"] += (d.get("unmet_tail20") or {}).get(k, 0)
        acc["tail50"] += (d.get("unmet_tail50") or {}).get(k, 0)
        acc["want"] += (d.get("unmet_want_real") or {}).get(k, 0)
        acc["got"] += (d.get("unmet_got_real") or {}).get(k, 0)
    acc["zero"] = acc["islands"] - acc["n"]
    return acc


def merge(into, d):
    for k, v in d.items():
        if isinstance(v, dict):
            into.setdefault(k, {})
            for k2, v2 in v.items():
                into[k][k2] = into[k].get(k2, 0) + v2


def pct(acc, key="sum"):
    return f"{acc[key] / acc['n'] * 100:.2f}%" if acc["n"] else "-"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest")
    ap.add_argument("--out")
    a = ap.parse_args()
    with open(a.manifest, encoding="utf-8") as fh:
        man = json.load(fh)
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(a.manifest))
    with open(os.path.join(HERE, "prev-kf2-off.json"), encoding="utf-8") as fh:
        prev = json.load(fh)
    runs = {}
    for name, info in sorted(man["runs"].items()):
        m = RUN.match(name)
        if not m:
            continue
        got = {}
        for p in info.get("artifacts", {}).values():
            if p.endswith(".fx.json"):
                got["fx"] = load(base, p)
            elif p.endswith(".json"):
                got["summary"] = load(base, p)
        if "fx" in got and "summary" in got:
            runs.setdefault(f"{m['scenario']}-s{m['seed']}", {})[m["arm"]] = got

    keys = ("cotton_low", "cotton_low_planned", "other_low", "cotton_high", "collapse", "real_gdp",
            "population", "starved")
    tot = {arm: dict.fromkeys(keys, 0) for arm in ("off", "on")}
    low_goods = {"off": {}, "on": {}}
    fx_tot = {"off": {}, "on": {}}
    ref = {"off": {}, "on": {}}
    cpi_ratios = []
    floor_low = {"off": 0, "on": 0}  # 0.2 倍を割った圏 × 財（組の合計）
    floor_new = []  # 入だけで 0.2 倍を割った圏 × 財
    floor_ratio = {}  # 財（"*" は全部） → [(底の比の入÷切, 組, 圏, 財)]
    same_world = 0
    pairs = 0
    rows = [
        "## full の組（切 → 入）",
        "",
        ("| 組 | 綿花が 0.2 倍を割った島（市場・混合） | 崩れ | 実質 GDP（最後の 50 ターン平均） | 人口（最後） "
        "| 物価指数（最後） | 切の指紋が前の測りの切と |"),
        "|---|---|---|---|---|---|---|",
    ]
    for pair in sorted(runs):
        arms = runs[pair]
        if "off" not in arms or "on" not in arms:
            continue
        pairs += 1
        v = {arm: values(arms[arm]["summary"], arms[arm]["fx"]) for arm in ("off", "on")}
        for arm in ("off", "on"):
            for k in keys:
                tot[arm][k] += v[arm][k]
            for g, c in v[arm]["low_by_good"].items():
                low_goods[arm][g] = low_goods[arm].get(g, 0) + c
            merge(fx_tot[arm], {k: arms[arm]["fx"].get(k, {}) for k in
                                ("converted", "converted_qty", "locked", "locked_re", "idle",
                                 "written_off", "far_re", "converted_not_bm", "transit_gap")})
            merge(ref[arm], {k: v2 for k, v2 in arms[arm]["fx"].items() if k.startswith("unmet_")})
        if v["off"]["cpi"]:
            cpi_ratios.append(v["on"]["cpi"] / v["off"]["cpi"])
        f_off = arms["off"]["fx"].get("bloc_floor") or {}
        f_on = arms["on"]["fx"].get("bloc_floor") or {}
        for key, row in f_off.items():
            floor_low["off"] += row[1] < LOW
        for key, row in f_on.items():
            floor_low["on"] += row[1] < LOW
            old = f_off.get(key)
            bloc_id, good = key.split("|", 1)
            if row[1] < LOW and (old is None or old[1] >= LOW):
                floor_new.append((row[1], pair, bloc_id, good, row[3], None if old is None else old[1]))
            if old is None or old[1] <= 0:
                continue
            r = row[1] / old[1]
            for name in (good, "*"):
                if name == "*" or name in FLOOR_GOODS:
                    floor_ratio.setdefault(name, []).append((r, pair, bloc_id, good))
        want = (prev.get(pair) or {}).get("digest")
        same = want is not None and v["off"]["digest"] == want
        same_world += same
        scen, seed = pair.rsplit("-s", 1)
        o, n = v["off"], v["on"]
        rows.append(
            f"| {scen} 種 {seed} | {o['cotton_low']} → {n['cotton_low']} | {o['collapse']} → {n['collapse']} "
            f"| {o['real_gdp']:.4g} → {n['real_gdp']:.4g} | {o['population']:,} → {n['population']:,} "
            f"| {o['cpi']:.1f} → {n['cpi']:.1f} | {'同じ' if same else '違う'} |"
        )
    whole = pairs == PAIRS
    off, on = tot["off"], tot["on"]

    def ratio(k):
        return on[k] / off[k] if off[k] else (1.0 if on[k] == 0 else float("inf"))

    cotton_ok = on["cotton_low"] <= 0.5 * off["cotton_low"] if off["cotton_low"] else on["cotton_low"] == 0
    collapse_ok = on["collapse"] <= off["collapse"] + 30
    growth_ok = ratio("real_gdp") >= 0.98 and ratio("population") >= 0.98
    cpi_med = statistics.median(cpi_ratios) if cpi_ratios else float("nan")
    cpi_ok = bool(cpi_ratios) and cpi_med <= 1.05
    lines = [
        "# fx105-reexport-unsold2-1221",
        "",
        (f"組 {pairs} / {PAIRS}。切の最後の指紋が前の測り w238-keep-food2-1220 の切と同じ組: {same_world} / {pairs}"
        "（参考。切は main と同じ動きのはず）。"),
        "",
        "## 合計（full 16 組）",
        "",
        "| | 切 | 入 | 入 ÷ 切 |",
        "|---|---|---|---|",
    ]
    for key, label in (
        ("cotton_low", "綿花が初めの 0.2 倍を割った島（市場・混合。線 1）"),
        ("collapse", "崩れ（線 2）"),
        ("real_gdp", "実質 GDP（最後の 50 ターン平均。線 3）"),
        ("population", "人口（最後。線 3）"),
        ("other_low", "綿花の外の財が 0.2 倍を割った島×財（市場・混合。見る欄。#9659 の 4。財ごとは下の表）"),
        ("cotton_low_planned", "綿花が 0.2 倍を割った島（計画経済。参考。FX-105 は変えない）"),
        ("cotton_high", "綿花が初めの 4 倍を超えた島（関門の上の端。参考）"),
        ("starved", "飢えで亡くなった人（参考）"),
    ):
        shown = "－" if not off[key] and on[key] else f"{ratio(key):.3f}"
        lines.append(f"| {label} | {off[key]:,.0f} | {on[key]:,.0f} | {shown} |")
    lines.append(f"| 物価指数（最後）の入 ÷ 切 の中央値（線 4） | | | {cpi_med:.3f} |")
    lines += ["", *rows, ""]
    lines += [
        "## 財ごと（参考、full 16 組の合計。切 → 入）",
        "",
        ("0.2 倍割れは市場と混合の島の数。替えた回は、FX-105 が商社の手元の輸入の荷を全部輸出し直す荷にした回"
        "（商社 × 財の売れ残りごとに 1 回）。向きの鍵は、商社が輸入の向きの荷を手元に持ち、島の市場に買いたい量が"
        "無く、島の売り手（施設と国の倉庫。traders.home_supply）が売りに出していた（商社 × 財 × ターン）。括弧の中は"
        "そのうち輸出し直す荷（FX-64 か FX-105）があった分（圏で売っている間も向きは輸入のまま）。売り手なしは、"
        "同じく買いたい量が無く島の売り手もいなかった（FX-105 は替えない）。廃棄は商社が trade.dispose_write_off で廃棄"
        "した荷の量。圏の外は、輸出し直す荷（FX-64 か FX-105）の輸出し直す圏が島の入っていない圏だった商社×財×ターン"
        "（#9659 の 1-1。直した FX-105 は選ばないので、FX-64 の側の別の件の大きさ）。bm でないは、替えた回のうち輸出し直す"
        "圏が荷を買う圏でなかった回（#9659 の 2-1）。運ぶ途中は、替えた荷を売り切ったターンに運ぶ途中の荷があった回"
        "（#9659 の 2-2）。"),
        "",
        ("| 財 | 0.2 倍割れの島 | 替えた回（入） | 替えた量（入） | 向きの鍵（商社×財×ターン） | 売り手なし（同） "
        "| 廃棄した量 | 圏の外（同） | bm でない（入） | 運ぶ途中（入） |"),
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    f0, f1 = fx_tot["off"], fx_tot["on"]
    goods = set(low_goods["off"]) | set(low_goods["on"])
    for arm in ("off", "on"):
        for k in ("converted", "locked", "idle", "written_off", "far_re", "transit_gap"):
            goods |= set(fx_tot[arm].get(k) or {})

    def g(d, k, good):
        return (d.get(k) or {}).get(good, 0)

    for good in sorted(goods, key=lambda x: (-(g(f0, "locked", x) + g(f1, "locked", x)), x)):
        lines.append(
            f"| {good} | {low_goods['off'].get(good, 0)} → {low_goods['on'].get(good, 0)} "
            f"| {g(f1, 'converted', good):,} | {g(f1, 'converted_qty', good):,.0f} "
            f"| {g(f0, 'locked', good):,}（{g(f0, 'locked_re', good):,}）→ "
            f"{g(f1, 'locked', good):,}（{g(f1, 'locked_re', good):,}） "
            f"| {g(f0, 'idle', good):,} → {g(f1, 'idle', good):,} "
            f"| {g(f0, 'written_off', good):,.0f} → {g(f1, 'written_off', good):,.0f} "
            f"| {g(f0, 'far_re', good):,} → {g(f1, 'far_re', good):,} "
            f"| {g(f1, 'converted_not_bm', good):,} | {g(f1, 'transit_gap', good):,} |"
        )
    lines += [
        "",
        "## 圏の値段の底（参考。#9659 の 4。full 16 組の合計）",
        "",
        ("圏 × 財ごとに、初めて値段が付いたターンの値段に対する一番低い値段の比（底の比。決済通貨のまま）を、同じ組・"
        "同じ圏・同じ財の切と入で比べた。圏の番号は組ごとに別の世界の物。"),
        "",
        (f"- 底の比が {LOW} 倍を割った圏 × 財: 切 {floor_low['off']:,} → 入 {floor_low['on']:,}（入だけで割った物 "
        f"{len(floor_new):,}）"),
        "",
        f"| 財 | 切と入の両方にある圏 × 財 | 底の比の入÷切 の中央値 | 入÷切 が {FLOOR_DROP} 未満 | 一番低い入÷切 |",
        "|---|---|---|---|---|",
    ]
    for name in (*FLOOR_GOODS, "*"):
        got = sorted(floor_ratio.get(name, []))
        label = "全部の財" if name == "*" else name
        if not got:
            lines.append(f"| {label} | 0 | - | - | - |")
            continue
        med = statistics.median(r for r, *_ in got)
        worst = got[0]
        drop = sum(1 for r, *_ in got if r < FLOOR_DROP)
        lines.append(
            f"| {label} | {len(got):,} | {med:.3f} | {drop:,} "
            f"| {worst[0]:.3f}（{worst[1]} の圏 {worst[2]} の {worst[3]}） |"
        )
    lines += [
        "",
        f"入だけで {LOW} 倍を割った圏 × 財（底の比の低い順、{FLOOR_LIST} 行まで）:",
        "",
        "| 組 | 圏 | 財 | 入の底の比 | 切の底の比 | 底のターンの加盟国の数（入） |",
        "|---|---|---|---|---|---|",
    ]
    for r, pair, bloc_id, good, members_n, old in sorted(floor_new)[:FLOOR_LIST]:
        shown = "-" if old is None else f"{old:.3f}"
        lines.append(f"| {pair} | {bloc_id} | {good} | {r:.3f} | {shown} | {members_n} |")
    if not floor_new:
        lines.append("| （なし） | | | | | |")
    lines += [
        "",
        "## 参考の欄（線の外。会議 #9482 の結論 #9614）",
        "",
        ("買いたい量のうち買えなかった割合（島×ターンごとに Σ(注文した量 − 約定した量) × 初めの値段 ÷ Σ注文した量 × "
        "初めの値段）の平均と、20% 以上・50% 以上の島×ターンの割合（裾。境目は仮）、買えた量の入÷切、買いたい量が"
        " 0 で平均に入れなかった島×ターン（zero）。数え方は部品 unmet_reference.py と同じ。"),
        "",
    ]
    head = "| 平均（切 → 入） | 20% 以上（切 → 入） | 50% 以上（切 → 入） | 買えた量 入÷切 | zero（切 → 入） |"
    for grp, label in GROUP_LABELS.items():
        lines += [f"### {label}", "", "| 分け " + head, "|---|---|---|---|---|---|"]
        for cat, clabel in CATS:
            x, y = unmet(ref["off"], cat, grp), unmet(ref["on"], cat, grp)
            if not (x["n"] or y["n"]):
                continue
            got = f"{y['got'] / x['got']:.3f}" if x["got"] else "-"
            lines.append(
                f"| {clabel} | {pct(x)} → {pct(y)} | {pct(x, 'tail20')} → {pct(y, 'tail20')} "
                f"| {pct(x, 'tail50')} → {pct(y, 'tail50')} | {got} | {x['zero']:,} → {y['zero']:,} |"
            )
        lines.append("")

    def verdict(ok):
        return "hold" if not whole else ("pass" if ok else "fail")

    result = {
        "lines": [
            {"id": "cotton_low", "verdict": verdict(cotton_ok),
             "note": f"{off['cotton_low']} → {on['cotton_low']}（{ratio('cotton_low'):.3f} 倍）"},
            {"id": "collapse", "verdict": verdict(collapse_ok),
             "note": f"{off['collapse']} → {on['collapse']}（{on['collapse'] - off['collapse']:+d}）"},
            {"id": "growth", "verdict": verdict(growth_ok),
             "note": f"実質 GDP {ratio('real_gdp'):.3f} 倍・人口 {ratio('population'):.3f} 倍"},
            {"id": "cpi", "verdict": verdict(cpi_ok), "note": f"中央値 {cpi_med:.3f}"},
        ]
    }
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
