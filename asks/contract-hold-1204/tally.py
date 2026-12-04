"""contract-hold-1204 の集計: 崩れ・契約の分の取り分け・倉庫の品不足で届かなかった契約・実質 GDP と人口を
切／入で並べ、合格線（tally.json）を判定する。"""

import argparse
import json
import os
import re

NAME = re.compile(r"^ch-(?P<arm>off|on)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
PAIRS = 16
KEYS = ("hold_events", "held", "short_goods_events", "short_goods", "real_gdp", "population")


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest")
    ap.add_argument("--out")
    a = ap.parse_args()
    man = json.load(open(a.manifest, encoding="utf-8"))
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(a.manifest))
    data = {}
    for name, info in sorted(man["runs"].items()):
        out = {}
        for p in info.get("artifacts", {}).values():
            if p.endswith(".hold.json"):
                out["standing"] = load(base, p)
            elif p.endswith(".json"):
                out["summary"] = load(base, p)
        data[name] = out

    def collapse(d):
        return sum(((d.get("summary") or {}).get("collapse") or {}).get("counts", {}).values())

    tot = {arm: dict.fromkeys(KEYS, 0) | {"collapse": 0} for arm in ("off", "on")}
    lines = [
        "## full の組（切 → 入）",
        "",
        "| 組 | 崩れ | 取り分けた島×ターン | 取り分けた量 | 品不足で届かなかった回数 | その量 | 実質 GDP（最後） | 人口（最後） |",
        "|---|---|---|---|---|---|---|---|",
    ]
    pairs = 0
    for name in sorted(data):
        m = NAME.match(name)
        if not m or m["arm"] != "off":
            continue
        on = name.replace("ch-off-", "ch-on-", 1)
        if "standing" not in data[name] or "standing" not in data.get(on, {}):
            continue
        pairs += 1
        so, sn = data[name]["standing"], data[on]["standing"]
        co, cn = collapse(data[name]), collapse(data[on])
        tot["off"]["collapse"] += co
        tot["on"]["collapse"] += cn
        for arm, s in (("off", so), ("on", sn)):
            for k in KEYS:
                tot[arm][k] += s.get(k, 0)
        lines.append(
            f"| {m['scenario']}-s{m['seed']} | {co} → {cn} | {so['hold_events']} → {sn['hold_events']} | "
            f"{so['held']:,.1f} → {sn['held']:,.1f} | {so['short_goods_events']} → {sn['short_goods_events']} | "
            f"{so['short_goods']:,.1f} → {sn['short_goods']:,.1f} | "
            f"{so['real_gdp']:,.0f} → {sn['real_gdp']:,.0f} | {so['population']:,} → {sn['population']:,} |"
        )
    o, n = tot["off"], tot["on"]
    lines += [
        "",
        f"合計: 崩れ 切 {o['collapse']}・入 {n['collapse']}、取り分け 切 {o['hold_events']}・入 {n['hold_events']}、"
        f"品不足で届かなかった量 切 {o['short_goods']:,.1f}・入 {n['short_goods']:,.1f}",
        "",
    ]
    if n["hold_events"] == 0 and o["short_goods_events"] == 0 and n["short_goods_events"] == 0:
        lines += ["この 16 組の世界では、標準の計画が二国間契約を結ばないので、取り分けの場面が一度も起きていません（切と入は同じになる見込み）。直しの確かめは単体のテスト（tests/core/test_contract_hold.py）で行い、ここは崩れ・成長が変わらないことの確かめです。", ""]
    whole = pairs == PAIRS

    def verdict(ok):
        return "hold" if not whole else ("pass" if ok else "fail")

    if o["short_goods_events"] == 0:
        repeat_note = f"該当なし（切で 0 回、入 {n['short_goods_events']} 回）"
        repeat_ok = n["short_goods"] <= o["short_goods"]
    else:
        repeat_note = f"切 {o['short_goods']:,.1f} → 入 {n['short_goods']:,.1f}"
        repeat_ok = n["short_goods"] <= o["short_goods"]
    result = [
        {"id": "collapse", "verdict": verdict(n["collapse"] - o["collapse"] <= 30),
         "note": f"切 {o['collapse']} 入 {n['collapse']}（{pairs} 組）"},
        {"id": "short", "verdict": verdict(repeat_ok), "note": repeat_note},
        {"id": "growth", "verdict": verdict(n["real_gdp"] >= 0.98 * o["real_gdp"] and n["population"] >= 0.98 * o["population"]),
         "note": f"実質 GDP {n['real_gdp'] / o['real_gdp'] if o['real_gdp'] else 0:.3f} 倍、人口 {n['population'] / o['population'] if o['population'] else 0:.3f} 倍"},
    ]
    os.makedirs(a.out, exist_ok=True)
    open(os.path.join(a.out, "table.md"), "w", encoding="utf-8").write("\n".join(lines) + "\n")
    json.dump({"lines": result}, open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8"),
              ensure_ascii=False)


if __name__ == "__main__":
    main()
