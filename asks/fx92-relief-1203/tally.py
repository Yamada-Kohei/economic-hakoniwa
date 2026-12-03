"""fx92-relief-1203 の集計: 融通の借りの再編（FX-92）の切／毎年（歯止めなし）／毎年（歯止めあり）／
1 度だけを並べ、合格線（tally.json。切と毎年（歯止めなし）を full 16 組で比べる）を判定する。歯止め
ありと 1 度だけは plan・open の 6 組だけで、同じ 6 組の切・毎年と並べて見せる（判定には使わない）。"""

import argparse
import json
import os
import re

NAME = re.compile(r"^fx92-(?P<arm>off|on|guard|once)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
PAIRS = 16
ARMS = ("off", "on", "guard", "once")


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
        "n": 0, "collapse": 0, "flow": 0, "money": 0, "got": 0, "plan_got": 0, "gdp": 0.0, "pop": 0,
        "quota": 0, "turns": 0, "debt": 0, "relieved": 0, "pm": [0, 0], "pl": [0, 0],
        "drawn": 0, "repaid": 0, "events": 0, "twice": 0, "rebound": [0, 0], "lapsed": 0,
        "top": [], "planned": [],
    }


def add(t, d):
    fx = d["fx"]
    late = fx["late"]
    t["n"] += 1
    t["collapse"] += collapse(d)
    for k in ("flow", "money", "got", "plan_got"):
        t[k] += late[k]
    t["gdp"] += fx["real_gdp"]
    t["pop"] += fx["population"]
    t["quota"] += fx["at_quota_late"]
    t["turns"] += fx["market_island_turns_late"]
    t["debt"] += fx["debt_last"]
    t["relieved"] += fx["relieved"]
    for k, box in (("pm", "price_mid"), ("pl", "price_late"), ("rebound", "rebound")):
        t[k][0] += fx[box][0]
        t[k][1] += fx[box][1]
    t["drawn"] += fx["drawn"]["late"]
    t["repaid"] += fx["repaid"]["late"]
    t["events"] += fx["relief_events"]
    t["twice"] += fx["relieved_twice_islands"]
    t["lapsed"] += fx["lapsed"]
    if fx["relieved"]:
        t["top"].append(fx["lender_top_share"])
        t["planned"].append(fx["lender_planned_share"])


def mean(values):
    return f"{100 * sum(values) / len(values):.0f}%" if values else "-"


def row_cells(d):
    fx = d["fx"]
    late = fx["late"]
    return [
        str(collapse(d)),
        pct(late["money"], late["flow"]),
        oku(late["got"]),
        oku(late["plan_got"]),
        pct(fx["at_quota_late"], fx["market_island_turns_late"], 0),
        oku(fx["debt_last"]),
        oku(fx["relieved"]),
    ]


def summary_lines(title, tots):
    def each(values):
        return " / ".join(values)

    drift = [f"{share(share(*t['pl']), share(*t['pm'])):.2f}" for t in tots]
    return [
        f"**{title}**（{each(str(t['n']) for t in tots)} 本）: "
        f"崩れ {each(str(t['collapse']) for t in tots)}、"
        f"301 以降の外貨で止まった割合 {each(pct(t['money'], t['flow']) for t in tots)}、"
        f"届いた輸入 {each(oku(t['got']) for t in tots)} 億、"
        f"計画経済の島の届いた輸入 {each(oku(t['plan_got']) for t in tots)} 億",
        f"- 圏の約定の額 ÷ 量（決済通貨）の 301 以降 ÷ 151〜300: {each(drift)}",
        f"- 枠いっぱいの市場の島×ターンの割合（301 以降）{each(pct(t['quota'], t['turns'], 0) for t in tots)}、"
        f"最後の借り {each(oku(t['debt']) for t in tots)} 億、"
        f"帳消しの累計 {each(oku(t['relieved']) for t in tots)} 億",
        f"- 最後の実質 GDP {each(format(t['gdp'], ',.0f') for t in tots)}、"
        f"人口 {each(format(t['pop'], ',') for t in tots)}",
        f"- 見張り: 301 以降に新しく借りた額 {each(oku(t['drawn']) for t in tots)} 億、"
        f"返した額 {each(oku(t['repaid']) for t in tots)} 億、"
        f"帳消しの回数（島×年、全体）{each(str(t['events']) for t in tots)}、"
        f"2 回以上受けた島 {each(str(t['twice']) for t in tots)}、"
        f"1 年後の借り ÷ 帳消し直後の借り {each(format(share(t['rebound'][1], t['rebound'][0]), '.2f') for t in tots)}、"
        f"消せなかった額 {each(oku(t['lapsed']) for t in tots)} 億、"
        f"一番大きい貸し手の損の割合（組の平均）{each(mean(t['top']) for t in tots)}、"
        f"計画経済の島の損の割合 {each(mean(t['planned']) for t in tots)}",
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
            if p.endswith(".fx92.json"):
                out["fx"] = load(base, p)
            elif p.endswith(".json"):
                out["summary"] = load(base, p)
        data[name] = out

    whole = {arm: blank() for arm in ("off", "on")}
    sub = {arm: blank() for arm in ARMS}
    lines = [
        "## full の組（切 → 毎年（歯止めなし） → 毎年（歯止めあり、plan・open だけ） → 1 度だけ（同））",
        "",
        "| 組 | 崩れ | 301 以降 外貨で止まった割合（市場の島） | 301 以降 届いた輸入（億） "
        "| 301 以降 計画経済の島の届いた輸入（億） | 枠いっぱいの島×ターンの割合 "
        "| 最後の借り（億、自国通貨の和） | 帳消しの累計（億） |",
        "|---|---|---|---|---|---|---|---|",
    ]
    pairs = 0
    for name in sorted(data):
        m = NAME.match(name)
        if not m or m["arm"] != "off":
            continue
        got = {arm: data.get(name.replace("fx92-off-", f"fx92-{arm}-", 1), {}) for arm in ARMS}
        if any("fx" not in got[arm] for arm in ("off", "on")):
            continue
        pairs += 1
        for arm in ("off", "on"):
            add(whole[arm], got[arm])
        if all("fx" in got[arm] for arm in ARMS):
            for arm in ARMS:
                add(sub[arm], got[arm])
        cells = [row_cells(got[arm]) if "fx" in got[arm] else ["-"] * 7 for arm in ARMS]
        joined = [" → ".join(c[i] for c in cells) for i in range(7)]
        lines.append(f"| {m['scenario']}-s{m['seed']} | " + " | ".join(joined) + " |")
    lines.append("")
    lines += summary_lines("full の合計（切 / 毎年（歯止めなし））", [whole["off"], whole["on"]])
    if sub["guard"]["n"]:
        lines += summary_lines(
            "4 つの形の組だけ（切 / 毎年（歯止めなし） / 毎年（歯止めあり） / 1 度だけ）",
            [sub[x] for x in ARMS],
        )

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
