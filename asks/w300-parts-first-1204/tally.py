"""w300-parts-first-1204 の集計: 崩れ・化学品の品切れ・自動車工場が部品工場より先に建った島の数・実質 GDP を
切／入で並べ、合格線（tally.json）を判定する。"""

import argparse
import json
import os
import re
import statistics

NAME = re.compile(r"^w3-(?P<arm>off|on)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def car_first(timing):
    """(自動車工場が部品工場より先に完成した島の数、その待ちターン数の合計、自動車工場が建った島の数)。"""
    islands = {k.split(":")[0] for k in timing if ":automobile_plant:done" in k}
    first = waited = 0
    for i in islands:
        car = timing[f"{i}:automobile_plant:done"]
        parts = timing.get(f"{i}:auto_parts_plant:done")
        if parts is None or parts > car:
            first += 1
            waited += (parts - car) if parts is not None else 0
    return first, waited, len(islands)


def last_real_gdp(rows):
    by = {}
    for r in rows:
        by.setdefault(r["turn"], 0.0)
        by[r["turn"]] += r["real_gdp"]
    last = max(by)
    return statistics.mean(v for t, v in by.items() if t > last - 100)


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
            if p.endswith(".plants.json"):
                out["plants"] = load(base, p)
            elif p.endswith(".timing.json"):
                out["timing"] = load(base, p)
            elif p.endswith(".json"):
                out["summary"] = load(base, p)
        data[name] = out

    tot = {
        k: {"collapse": 0, "chem": 0, "first": 0, "waited": 0, "cars": 0, "gdp": 0.0}
        for k in ("off", "on")
    }
    lines = [
        "| 組 | 崩れ 切→入 | 化学品の品切れ 切→入 | 自動車が先の島 切→入 | その待ち 切→入 | 自動車工場の島 切→入 | 実質 GDP（後半）切→入 |",
        "|---|---|---|---|---|---|---|",
    ]
    complete = 0
    for name in sorted(data):
        m = NAME.match(name)
        if not m or m["arm"] != "off":
            continue
        on = name.replace("w3-off-", "w3-on-", 1)
        cells = {}
        ok = True
        for arm, n in (("off", name), ("on", on)):
            d = data.get(n, {})
            if not {"summary", "plants", "timing"} <= set(d):
                ok = False
                break
            c = (d["summary"].get("collapse") or {}).get("counts") or {}
            cf, w, cars = car_first(d["timing"])
            cells[arm] = {
                "collapse": sum(c.values()),
                "chem": sum(r["chem_short_islands"] for r in d["plants"]["rows"]),
                "first": cf,
                "waited": w,
                "cars": cars,
                "gdp": last_real_gdp(d["plants"]["rows"]),
            }
        if not ok:
            continue
        complete += 1
        for arm in ("off", "on"):
            for k, v in cells[arm].items():
                tot[arm][k] += v
        o, n_ = cells["off"], cells["on"]
        lines.append(
            f"| {name[6:]} | {o['collapse']}→{n_['collapse']} | {o['chem']}→{n_['chem']} | {o['first']}→{n_['first']} | "
            f"{o['waited']}→{n_['waited']} | {o['cars']}→{n_['cars']} | {o['gdp']:,.0f}→{n_['gdp']:,.0f} |"
        )
    o, n_ = tot["off"], tot["on"]
    lines += [
        "",
        f"合計（{complete} 組）: 崩れ {o['collapse']}→{n_['collapse']}、化学品の品切れ {o['chem']}→{n_['chem']}、"
        f"自動車が先の島 {o['first']}→{n_['first']}（待ち {o['waited']}→{n_['waited']} ターン）、"
        f"実質 GDP {o['gdp']:,.0f}→{n_['gdp']:,.0f}",
    ]
    hold = complete < 16
    note = f"{complete} 組完走"
    result = [
        {
            "id": "collapse",
            "verdict": "hold"
            if hold
            else ("pass" if n_["collapse"] - o["collapse"] <= 30 else "fail"),
            "note": f"切 {o['collapse']} 入 {n_['collapse']}",
        },
        {
            "id": "chemicals",
            "verdict": "hold"
            if hold
            else ("pass" if n_["chem"] <= 1.1 * o["chem"] else "fail"),
            "note": f"切 {o['chem']} 入 {n_['chem']}",
        },
        {
            "id": "start-gap",
            "verdict": "hold"
            if hold
            else ("pass" if n_["first"] < o["first"] else "fail"),
            "note": f"切 {o['first']} 入 {n_['first']}（待ち {o['waited']}→{n_['waited']}）",
        },
        {
            "id": "growth",
            "verdict": "hold"
            if hold
            else ("pass" if o["gdp"] and n_["gdp"] >= 0.98 * o["gdp"] else "fail"),
            "note": f"切 {o['gdp']:,.0f} 入 {n_['gdp']:,.0f}（{note}）",
        },
    ]
    os.makedirs(a.out, exist_ok=True)
    open(os.path.join(a.out, "table.md"), "w", encoding="utf-8").write(
        "\n".join(lines) + "\n"
    )
    json.dump(
        {"lines": result},
        open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8"),
        ensure_ascii=False,
    )


if __name__ == "__main__":
    main()
