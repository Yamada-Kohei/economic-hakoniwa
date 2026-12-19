"""w352-import-due-1219 の集計: 商社の輸入の外貨のこのターンの払い（FX-102、fx.import_due_bid）の切／入を
full 16 組で並べ、合格線（tally.json。fx94-fxstop-1203 と同じ 5 本）を判定する。止まった割合と届いた輸入は
決まった値段（最初のターンの前の島々の値段の平均）で重みづけた額で数える（fx94 と同じ数え方）。
為替の段の約定の割合とレートの動きは見張りで、判定には使わない。"""

import argparse
import json
import os
import re

NAME = re.compile(r"^w352-(?P<arm>off|on)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
PAIRS = 16
ARMS = ("off", "on")


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def collapse(d):
    return sum(((d.get("summary") or {}).get("collapse") or {}).get("counts", {}).values())


def share(a, b):
    return a / b if b else 0.0


def pct(a, b, nd=1):
    return f"{100 * share(a, b):.{nd}f}%"


def oku(v):
    return f"{v / 1e8:,.0f}"


def blank():
    return {
        "n": 0, "lflow": 0, "lmoney": 0, "collapse": 0, "flow": 0, "money": 0, "got": 0,
        "plan_flow": 0, "plan_got": 0, "gdp": 0.0, "pop": 0, "quota": 0, "turns": 0, "debt": 0,
        "pm": [0, 0], "pl": [0, 0], "drawn": 0, "repaid": 0,
        "asked": 0, "filled": 0, "rows": 0, "full": 0, "rate": 0.0, "rate_n": 0,
    }


def add(t, d):
    w = d["w"]
    late = w["late"]
    t["n"] += 1
    t["lflow"] += w.get("late_limit", {}).get("flow", 0)
    t["lmoney"] += w.get("late_limit", {}).get("money", 0)
    t["collapse"] += collapse(d)
    for k in ("flow", "money", "got", "plan_flow", "plan_got"):
        t[k] += late[k]
    t["gdp"] += w["real_gdp"]
    t["pop"] += w["population"]
    t["quota"] += w["at_quota_late"]
    t["turns"] += w["market_island_turns_late"]
    t["debt"] += w["debt_last"]
    for k, box in (("pm", "price_mid"), ("pl", "price_late")):
        t[k][0] += w[box][0]
        t[k][1] += w[box][1]
    t["drawn"] += w["drawn"]["late"]
    t["repaid"] += w["repaid"]["late"]
    fb = w["fx_buy"]
    for k in ("asked", "filled", "rows", "full"):
        t[k] += fb[k]
    t["rate"] += w["rate"]["sum"]
    t["rate_n"] += w["rate"]["n"]


def row_cells(d):
    w = d["w"]
    late = w["late"]
    fb = w["fx_buy"]
    r = w["rate"]
    return [
        str(collapse(d)),
        pct(late["money"], late["flow"]),
        oku(late["got"]),
        oku(late["plan_got"]),
        pct(fb["filled"], fb["asked"], 0),
        f"{100 * share(r['sum'], r['n']):+.2f}%",
        f"{w['real_gdp']:,.0f}",
        f"{w['population']:,}",
    ]


def summary_lines(title, tots):
    def each(values):
        return " / ".join(values)

    drift = [f"{share(share(*t['pl']), share(*t['pm'])):.2f}" for t in tots]
    return [
        f"**{title}**（{each(str(t['n']) for t in tots)} 本）: "
        f"崩れ {each(str(t['collapse']) for t in tots)}、"
        f"301 以降の外貨で止まった割合 {each(pct(t['money'], t['flow']) for t in tots)}、"
        f"届いた輸入（圏の市場に出せた流れる分）{each(oku(t['got']) for t in tots)} 億、"
        f"計画経済の島の届いた輸入 {each(oku(t['plan_got']) for t in tots)} 億",
        f"- 最後の実質 GDP {each(format(t['gdp'], ',.0f') for t in tots)}、"
        f"人口 {each(format(t['pop'], ',') for t in tots)}",
        f"- 見張り（判定に使わない）: 301 以降の商社の為替の買いの約定 ÷ 買い "
        f"{each(pct(t['filled'], t['asked']) for t in tots)}、"
        f"全部約定した商社×ターンの割合 {each(pct(t['full'], t['rows']) for t in tots)}、"
        f"市場の島の決済通貨のレートの 1 ターンの動きの平均 "
        f"{each(format(100 * share(t['rate'], t['rate_n']), '+.3f') + '%' for t in tots)}",
        f"- 参考: 指値で重みづけた止まった割合 {each(pct(t['lmoney'], t['lflow']) for t in tots)}、"
        f"計画経済の島の流そうとした分 {each(oku(t['plan_flow']) for t in tots)} 億、"
        f"枠いっぱいの市場の島×ターンの割合（301 以降）{each(pct(t['quota'], t['turns'], 0) for t in tots)}、"
        f"最後の借り {each(oku(t['debt']) for t in tots)} 億、"
        f"301 以降に新しく借りた額 {each(oku(t['drawn']) for t in tots)} 億、"
        f"返した額 {each(oku(t['repaid']) for t in tots)} 億、"
        f"圏の約定の額 ÷ 量の 301 以降 ÷ 151〜300 {each(drift)}",
        "",
    ]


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
            if p.endswith(".w352.json"):
                out["w"] = load(base, p)
            elif p.endswith(".json"):
                out["summary"] = load(base, p)
        data[name] = out

    whole = {arm: blank() for arm in ARMS}
    lines = [
        "## full の組（切 → 入）。止まった割合と届いた輸入は決まった値段で重みづけ（301 以降。300 ターンの組は 0）",
        "",
        "| 組 | 崩れ | 301 以降 外貨で止まった割合（市場の島） | 301 以降 届いた輸入（億） "
        "| 301 以降 計画経済の島の届いた輸入（億） | 見張り: 為替の買いの約定 ÷ 買い "
        "| 見張り: レートの 1 ターンの動き | 最後の実質 GDP | 最後の人口 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    pairs = 0
    for name in sorted(data):
        m = NAME.match(name)
        if not m or m["arm"] != "off":
            continue
        got = {arm: data.get(name.replace("w352-off-", f"w352-{arm}-", 1), {}) for arm in ARMS}
        if any("w" not in got[arm] or "summary" not in got[arm] for arm in ARMS):
            continue
        pairs += 1
        for arm in ARMS:
            add(whole[arm], got[arm])
        cells = [row_cells(got[arm]) for arm in ARMS]
        joined = [" → ".join(c[i] for c in cells) for i in range(len(cells[0]))]
        lines.append(f"| {m['scenario']}-s{m['seed']} | " + " | ".join(joined) + " |")
    lines.append("")
    lines += summary_lines("full の合計（切 / 入）", [whole["off"], whole["on"]])

    o, n = whole["off"], whole["on"]
    so, sn = share(o["money"], o["flow"]), share(n["money"], n["flow"])
    complete = pairs == PAIRS

    def verdict(ok):
        return "hold" if not complete else ("pass" if ok else "fail")

    result = [
        {"id": "collapse", "verdict": verdict(n["collapse"] - o["collapse"] <= 30),
         "note": f"切 {o['collapse']} 入 {n['collapse']}（{pairs} 組）"},
        {"id": "money", "verdict": verdict(sn <= so - 0.02), "note": f"切 {100 * so:.1f}% 入 {100 * sn:.1f}%"},
        {"id": "got", "verdict": verdict(n["got"] >= o["got"]),
         "note": f"切 {oku(o['got'])} 億 入 {oku(n['got'])} 億"},
        {"id": "planned", "verdict": verdict(n["plan_got"] >= 0.95 * o["plan_got"]),
         "note": f"切 {oku(o['plan_got'])} 億 入 {oku(n['plan_got'])} 億"},
        {"id": "growth", "verdict": verdict(n["gdp"] >= 0.98 * o["gdp"] and n["pop"] >= 0.98 * o["pop"]),
         "note": f"実質 GDP {share(n['gdp'], o['gdp']):.3f} 倍、人口 {share(n['pop'], o['pop']):.3f} 倍"},
    ]
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump({"lines": result}, fh, ensure_ascii=False)


if __name__ == "__main__":
    main()
