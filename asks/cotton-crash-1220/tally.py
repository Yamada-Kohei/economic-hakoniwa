"""cotton-crash-1220 の集計: 綿花の値段が初めの 0.2 倍を割った島（関門の窓と同じ 120 ターン目から）を、落ちる前と
落ちた時の売り買い・作付け・繊維工場の数でわけに分ける。

島ごとに、120 ターン目以降で初めて比が 0.2 を割ったターンを t0、そこから遡って比が 0.9 以上だった最後のターンの
次を下がり始め td とし、td の前 12 ターン（前）と t0 までの 3 ターン（時）の平均を比べる:
- D-syn 買いが消えた・繊維工場が化学の作り方へ: 時の買いが前の 25% 未満で、化学の作り方の繊維工場が前より多いか、
  td の 12 ターン前から t0 までに繊維工場が化学の作り方へ替えると決めた
- D-mill 買いが消えた・繊維工場が減った: 時の買いが前の 25% 未満で、綿の作り方の繊維工場が前より少ない
- D-export 買いが消えた・商社の買いが消えた: 時の買いが前の 25% 未満で、前の約定の半分以上が商社の買い
- D-other 買いが消えた・そのほか
- S-farm 売りが増えた・綿花の畑が増えた: 時の売りが前の 1.5 倍を超え、綿花の畑が前の 1.2 倍を超えた
- S-other 売りが増えた・そのほか
- other どれでもない

「行き詰まり」の印: t0 に島の綿花の買いが 0 で、綿花の畑があり操業目標 0 の綿花の農場があり、化学の作り方の繊維工場が
ある（繊維工場は綿花の売りが少ないので綿の作り方へ戻れず、農場は買い手が無いので作らず手元の綿花を出し続ける形。
plan 種 3 の島 13 の 90 ターンの記録で見た形）。

線は「記録だけの回しで世界が変わっていない」の 1 本（expected.json の指紋）。"""

import argparse
import gzip
import json
import os
import re

NAME = re.compile(r"^cc-(?P<scen>plan|open|independent)-s(?P<seed>[0-9]+)$")
COLS = ["t", "i", "regime", "ratio", "price", "supply", "demand", "volume", "sellers", "buyers",
        "farm_priv", "farm_state", "sown", "to_priv", "to_state", "away", "sites", "mills", "mills_syn",
        "mill_sites", "mills_stop", "wh", "cloth", "farm_stock", "farms_idle"]
CLASSES = (
    ("D-syn", "買いが消えた・繊維工場が化学の作り方へ"),
    ("D-mill", "買いが消えた・綿の作り方の繊維工場が減った"),
    ("D-export", "買いが消えた・商社の買いが消えた"),
    ("D-other", "買いが消えた・そのほか"),
    ("S-farm", "売りが増えた・綿花の畑が増えた"),
    ("S-other", "売りが増えた・そのほか"),
    ("other", "どれでもない"),
)
WINDOW = 120


def mean(xs):
    return sum(xs) / len(xs) if xs else 0.0


def filled(d, key):
    v = (d or {}).get(key)
    return v[1] if v else 0


def episodes(rows, events):
    by = {}
    for r in rows:
        by.setdefault(r["i"], []).append(r)
    syn_switch = {}
    for e in events:
        if e[3] == "textile_mill" and e[5] == "switch" and e[7] == "synthetic":
            syn_switch.setdefault(e[1], []).append(e[0])
    out = []
    for i, rs in sorted(by.items()):
        rs.sort(key=lambda r: r["t"])
        hit = next((k for k, r in enumerate(rs) if r["t"] >= WINDOW and r["ratio"] is not None and r["ratio"] < 0.2), None)
        if hit is None:
            continue
        t0 = rs[hit]["t"]
        k = hit
        while k > 0 and (rs[k - 1]["ratio"] is None or rs[k - 1]["ratio"] < 0.9):
            k -= 1
        td = rs[k]["t"]
        before = [r for r in rs if td - 12 <= r["t"] < td] or [rs[k]]
        at = [r for r in rs if t0 - 2 <= r["t"] <= t0]
        dem_b, dem_a = mean([r["demand"] for r in before]), mean([r["demand"] for r in at])
        sup_b, sup_a = mean([r["supply"] for r in before]), mean([r["supply"] for r in at])
        area_b = mean([r["farm_priv"] + r["farm_state"] for r in before])
        area_a = mean([r["farm_priv"] + r["farm_state"] for r in at])
        priv_b, priv_a = mean([r["farm_priv"] for r in before]), mean([r["farm_priv"] for r in at])
        state_b, state_a = mean([r["farm_state"] for r in before]), mean([r["farm_state"] for r in at])
        mills_b, mills_a = mean([r["mills"] for r in before]), mean([r["mills"] for r in at])
        syn_b, syn_a = mean([r["mills_syn"] for r in before]), mean([r["mills_syn"] for r in at])
        vol_b = mean([r["volume"] for r in before])
        trader_b = mean([filled(r["buyers"], "trader") for r in before])
        switched = any(td - 12 <= x <= t0 for x in syn_switch.get(i, []))
        if dem_a < 0.25 * dem_b:
            if syn_a > syn_b or switched:
                cls = "D-syn"
            elif mills_a < mills_b:
                cls = "D-mill"
            elif vol_b > 0 and trader_b >= 0.5 * vol_b:
                cls = "D-export"
            else:
                cls = "D-other"
        elif sup_a > 1.5 * sup_b:
            cls = "S-farm" if area_a > 1.2 * area_b else "S-other"
        else:
            cls = "other"
        r0 = rs[hit]
        stuck = r0["demand"] == 0 and (r0["farm_priv"] + r0["farm_state"]) > 0 and r0["farms_idle"] > 0 and r0["mills_syn"] > 0
        low = [r for r in rs[hit:] if r["ratio"] is not None and r["ratio"] < 0.2]
        rec = next((r["t"] for r in rs[hit:] if r["ratio"] is not None and r["ratio"] >= 0.5), None)
        out.append({
            "i": i, "regime": r0["regime"], "t0": t0, "td": td, "cls": cls, "stuck": stuck,
            "min": min(r["ratio"] for r in low), "low_turns": len(low), "recover": rec,
            "dem": (dem_b, dem_a), "sup": (sup_b, sup_a), "priv": (priv_b, priv_a), "state": (state_b, state_a),
            "mills": (mills_b, mills_a), "syn": (syn_b, syn_a), "trader_b": trader_b, "vol_b": vol_b,
            "sellers": {k2: v for k2, v in (r0["sellers"] or {}).items() if v[0]},
            "farm_stock": r0["farm_stock"], "wh": r0["wh"],
        })
    return out


def others_summary(path):
    lows = {}
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        for line in fh:
            t, i, g, ratio, sup, dem, vol = json.loads(line)
            if t >= WINDOW and ratio is not None and ratio < 0.2:
                d = lows.setdefault((g, i), [0, 0])
                d[0] += 1
                if dem == 0:
                    d[1] += 1
    out = {}
    for (g, _i), (n, zero) in lows.items():
        s = out.setdefault(g, [0, 0, 0])
        s[0] += 1
        s[1] += n
        s[2] += zero
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest")
    ap.add_argument("--out")
    a = ap.parse_args()
    with open(a.manifest, encoding="utf-8") as fh:
        man = json.load(fh)
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(a.manifest))
    here = os.path.dirname(os.path.abspath(__file__))
    try:
        with open(os.path.join(here, "expected.json"), encoding="utf-8") as fh:
            expected = json.load(fh)
    except OSError:
        expected = None
    checks, tables, totals, others = [], [], {}, {}
    stuck_total = 0
    all_eps = 0
    for name, info in sorted(man["runs"].items()):
        m = NAME.match(name)
        if not m:
            continue
        key = f"{m['scen']}-s{m['seed']}"
        arts = {}
        for p in info.get("artifacts", {}).values():
            for suf in (".cotton.jsonl.gz", ".others.jsonl.gz", ".events.json"):
                if p.endswith(suf):
                    arts[suf] = os.path.join(base, p)
            if p.endswith(".json") and not p.endswith(".events.json"):
                arts[".json"] = os.path.join(base, p)
        if len(arts) < 4:
            checks.append((key, False, "出力が足りない"))
            continue
        with open(arts[".json"], encoding="utf-8") as fh:
            summary = json.load(fh)
        with gzip.open(arts[".cotton.jsonl.gz"], "rt", encoding="utf-8") as fh:
            rows = [dict(zip(COLS, json.loads(line))) for line in fh]
        with open(arts[".events.json"], encoding="utf-8") as fh:
            events = json.load(fh)
        exp = (expected or {}).get(key) or {}
        same = summary.get("digest") == exp.get("digest")
        eps = episodes(rows, events)
        all_eps += len(eps)
        gate_isl = exp.get("gate_cotton_below_02_islands", [])
        mine = [e["i"] for e in eps]
        checks.append((key, same, f"指紋 {str(summary.get('digest'))[:8]}（元 {str(exp.get('digest'))[:8]}）・"
                                   f"0.2 倍を割った島 {mine}（元の関門の行 {gate_isl}）"))
        for e in eps:
            totals[e["cls"]] = totals.get(e["cls"], 0) + 1
            stuck_total += 1 if e["stuck"] else 0
        for g, (n_isl, n_turns, n_zero) in others_summary(arts[".others.jsonl.gz"]).items():
            s = others.setdefault(g, [0, 0, 0])
            s[0] += n_isl
            s[1] += n_turns
            s[2] += n_zero
        tables += [
            f"### {key}（0.2 倍を割った島 {len(eps)}）",
            "",
            ("| 島 | 体制 | 下がり始め | 0.2 を割った | わけ | 行き詰まりの印 | いちばん低い比 | 0.2 未満のターン | 0.5 に戻った | "
             "買い 前→時 | 売り 前→時 | 畑 民営 前→時 | 畑 国営 前→時 | 繊維工場 綿 前→時 | 化学 前→時 | 前の約定のうち商社 | "
             "時の売り手 | 農場の手元 | 国の倉庫 |"),
            "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
        ]
        for e in eps:
            tables.append(
                f"| {e['i']} | {e['regime']} | {e['td']} | {e['t0']} | {e['cls']} | {'あり' if e['stuck'] else '-'} | "
                f"{e['min']:.3f} | {e['low_turns']} | {e['recover'] or '-'} | {e['dem'][0]:,.0f}→{e['dem'][1]:,.0f} | "
                f"{e['sup'][0]:,.0f}→{e['sup'][1]:,.0f} | {e['priv'][0]:.2f}→{e['priv'][1]:.2f} | "
                f"{e['state'][0]:.2f}→{e['state'][1]:.2f} | {e['mills'][0]:.1f}→{e['mills'][1]:.1f} | "
                f"{e['syn'][0]:.1f}→{e['syn'][1]:.1f} | {e['trader_b']:,.0f} / {e['vol_b']:,.0f} | {e['sellers']} | "
                f"{e['farm_stock']:,} | {e['wh']:,} |"
            )
        tables.append("")
    lines = [
        f"## わけの合計（8 本の和、0.2 倍を割った島 {all_eps}、うち行き詰まりの印のある島 {stuck_total}）",
        "",
        "| わけ | 島 |",
        "|---|---|",
    ]
    for c, label in CLASSES:
        lines.append(f"| {c} {label} | {totals.get(c, 0)} |")
    lines += [
        "",
        "量は 1000 分の 1 の単位のまま（市場の記録の値）。前は下がり始めの前 12 ターン、時は 0.2 を割ったターンまでの 3 ターンの平均。",
        "",
        "## 嗜好品とボーキサイト（参考。120 ターン目以降に 0.2 倍を割った島）",
        "",
        "| 財 | 島 | 0.2 未満の島×ターン | そのうち島の買いが 0 |",
        "|---|---|---|---|",
    ]
    for g, (n_isl, n_turns, n_zero) in sorted(others.items()):
        lines.append(f"| {g} | {n_isl} | {n_turns} | {n_zero} |")
    lines += ["", "## 世界が変わっていないか（記録だけ）", "", "| 回し | 同じ | 中身 |", "|---|---|---|"]
    for key, same, note in checks:
        lines.append(f"| {key} | {'はい' if same else 'いいえ'} | {note} |")
    lines += ["", "## 回しごと", ""] + tables
    n = len(expected or {})
    if len(checks) < n or expected is None:
        verdict, note = "hold", f"{len(checks)} / {n} 本" if expected is not None else "expected.json が読めない"
    else:
        verdict = "pass" if all(s for _, s, _ in checks) else "fail"
        note = "、".join(f"{k} {'同じ' if s else '違う'}" for k, s, _ in checks)
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump({"lines": [{"id": "same-world", "verdict": verdict, "note": note}]}, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
