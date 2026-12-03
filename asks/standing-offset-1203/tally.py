"""standing-offset-1203 の集計: 崩れ・決まった買いへの差し引きの回数と繰り返し・実質 GDP と人口を
切／入で並べ、合格線（tally.json）を判定する。"""

import argparse
import json
import os
import re

NAME = re.compile(r"^sp-(?P<arm>off|on)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
PAIRS = 16
KEYS = ("offset_events", "applied", "repeat_events", "real_gdp", "population")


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
            if p.endswith(".standing.json"):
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
        "| 組 | 崩れ | 差し引きの回数（島×品×ターン） | 充てた量の合計 | 繰り返し | 実質 GDP（最後） | 人口（最後） |",
        "|---|---|---|---|---|---|---|",
    ]
    pairs = 0
    for name in sorted(data):
        m = NAME.match(name)
        if not m or m["arm"] != "off":
            continue
        on = name.replace("sp-off-", "sp-on-", 1)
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
            f"| {m['scenario']}-s{m['seed']} | {co} → {cn} | {so['offset_events']} → {sn['offset_events']} | "
            f"{so['applied']:,.1f} → {sn['applied']:,.1f} | {so['repeat_events']} → {sn['repeat_events']} | "
            f"{so['real_gdp']:,.0f} → {sn['real_gdp']:,.0f} | {so['population']:,} → {sn['population']:,} |"
        )
    o, n = tot["off"], tot["on"]
    lines += [
        "",
        f"合計: 崩れ 切 {o['collapse']}・入 {n['collapse']}、差し引きの回数 切 {o['offset_events']}・入 {n['offset_events']}、"
        f"繰り返し 切 {o['repeat_events']}・入 {n['repeat_events']}",
        "",
    ]
    if o["offset_events"] == 0 and n["offset_events"] == 0:
        lines += ["この 16 組の世界では、契約で受け取った量を決まった買いへ充てる場面が一度も起きていません（切でも入でも 0）。直しの確かめは単体のテストで行い、ここは崩れ・成長が変わらないことの確かめです。", ""]
    whole = pairs == PAIRS

    def verdict(ok):
        return "hold" if not whole else ("pass" if ok else "fail")

    if o["repeat_events"] == 0:
        repeat_note = f"該当なし（切で繰り返し 0、入 {n['repeat_events']}）"
        repeat_ok = n["repeat_events"] == 0
    else:
        repeat_note = f"切 {o['repeat_events']} → 入 {n['repeat_events']}"
        repeat_ok = n["repeat_events"] == 0
    result = [
        {"id": "collapse", "verdict": verdict(n["collapse"] - o["collapse"] <= 30),
         "note": f"切 {o['collapse']} 入 {n['collapse']}（{pairs} 組）"},
        {"id": "repeat", "verdict": verdict(repeat_ok), "note": repeat_note},
        {"id": "growth", "verdict": verdict(n["real_gdp"] >= 0.98 * o["real_gdp"] and n["population"] >= 0.98 * o["population"]),
         "note": f"実質 GDP {n['real_gdp'] / o['real_gdp'] if o['real_gdp'] else 0:.3f} 倍、人口 {n['population'] / o['population'] if o['population'] else 0:.3f} 倍"},
    ]
    os.makedirs(a.out, exist_ok=True)
    open(os.path.join(a.out, "table.md"), "w", encoding="utf-8").write("\n".join(lines) + "\n")
    json.dump({"lines": result}, open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8"),
              ensure_ascii=False)


if __name__ == "__main__":
    main()
