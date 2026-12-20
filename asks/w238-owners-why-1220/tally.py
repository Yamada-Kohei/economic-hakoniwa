"""w238-owners-why-1220 の集計: 資本家階級がお金で食べきれなかった島×ターン（測り w238-keep-food-1220 と同じ数え方:
島の統計 layer.owners.food が 0.99 未満で、層の買えなかったわけが money）を、わけで 4 つに分ける。

- A 預金はあった: そのターンの初めの預金が、前のターンの終わりの 1 ターン分の食べ物の額（いちばん安い食べ物、
  税と運賃込み）以上
- B 残したが足りない: 預金が 1 ターン分に届かず、直前の 3 ターンに BK-58 が食べ物の額を残していた
- C 収入も預金も無い: 預金が 1 ターン分に届かず、直前の 3 ターンに BK-58 が残しておらず、直前の 6 ターンの
  入り（借入を除く）の和も 1 ターン分の食べ物の額に届かない
- D 収入はあったがほかへ出た: 預金が 1 ターン分に届かず、直前の 3 ターンに BK-58 が残しておらず、直前の 6 ターンの
  入り（借入を除く）は 1 ターン分の食べ物の額以上

線は「記録だけの回しで世界が変わっていない」の 1 本（expected.json の指紋と数）。"""

import argparse
import gzip
import json
import os
import re

NAME = re.compile(r"^ow-(?P<arm>off|on)-none-s(?P<seed>[0-9]+)$")
CLASSES = (
    ("A", "預金はあった（ターンの初めに 1 ターン分の食べ物の額以上）"),
    ("B", "残したが足りない（直前 3 ターンに BK-58 が残した）"),
    ("C", "収入も預金も無い（直前 6 ターンの入りが 1 ターン分に届かない）"),
    ("D", "収入はあったがほかへ出た"),
)


def load_rows(path):
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        return [json.loads(line) for line in fh]


def top(flows, n=3, sign=-1):
    items = sorted(((v, k) for k, v in (flows or {}).items() if v * sign > 0), key=lambda x: x[0] * sign, reverse=True)
    return "、".join(f"{k} {v / 1e6:+.2f}M" for v, k in items[:n]) or "-"


def classify(rows):
    by_island = {}
    for r in rows:
        by_island.setdefault(r["i"], {})[r["t"]] = r
    events = []
    for r in rows:
        if r.get("p", 0) <= 0:
            continue
        food = r.get("food")
        if food is None or food >= 0.99 or r.get("short") != "money":
            continue
        hist = by_island[r["i"]]
        t = r["t"]
        q = hist.get(t - 1)
        fc = (q or r)["fc"] or 0
        kept3 = sum(hist[x].get("kept", 0) for x in range(t - 3, t) if x in hist)
        window = [hist[x] for x in range(t - 6, t) if x in hist]
        income6 = sum(v for w in window for k, v in (w.get("flow") or {}).items() if v > 0 and k.split("|")[1] != "loan")
        loans6 = sum(v for w in window for k, v in (w.get("flow") or {}).items() if v > 0 and k.split("|")[1] == "loan")
        div6 = sum(v for w in window for k, v in (w.get("flow") or {}).items() if k.split("|")[1] == "dividend")
        if fc > 0 and r["m0"] >= fc:
            cls = "A"
        elif kept3 > 0:
            cls = "B"
        elif income6 < fc:
            cls = "C"
        else:
            cls = "D"
        events.append(
            {
                "cls": cls,
                "t": t,
                "i": r["i"],
                "p": r["p"],
                "m0": r["m0"],
                "fc": fc,
                "kept3": kept3,
                "income6": income6,
                "loans6": loans6,
                "div6": div6,
                "pl": (q or r).get("pl", 0),
                "arr": (q or r).get("arr", 0),
                "starved": r.get("starved", 0),
                "food": food,
                "out_prev": top((q or {}).get("flow")),
                "in_prev": top((q or {}).get("flow"), sign=1),
            }
        )
    return events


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
    lines = []
    checks = []
    tables = []
    totals = {}
    for name, info in sorted(man["runs"].items()):
        m = NAME.match(name)
        if not m:
            continue
        summary = rows = None
        for p in info.get("artifacts", {}).values():
            if p.endswith(".owners.jsonl.gz"):
                rows = load_rows(os.path.join(base, p))
            elif p.endswith(".json"):
                with open(os.path.join(base, p), encoding="utf-8") as fh:
                    summary = json.load(fh)
        key = f"{m['arm']}-none-s{m['seed']}"
        if summary is None or rows is None:
            checks.append((key, False, "出力が足りない"))
            continue
        events = classify(rows)
        starved = sum(r.get("starved", 0) for r in rows)
        exp = (expected or {}).get(key) or {}
        same = (
            summary.get("digest") == exp.get("digest")
            and len(events) == exp.get("owners_money")
            and starved == exp.get("starved")
        )
        checks.append(
            (key, same, f"指紋 {str(summary.get('digest'))[:8]}・お金で食べきれなかった {len(events)}・亡くなった {starved}")
        )
        counts = {c: sum(1 for e in events if e["cls"] == c) for c, _ in CLASSES}
        deaths = {c: sum(e["starved"] for e in events if e["cls"] == c) for c, _ in CLASSES}
        for c in counts:
            totals.setdefault(m["arm"], {}).setdefault(c, [0, 0])
            totals[m["arm"]][c][0] += counts[c]
            totals[m["arm"]][c][1] += deaths[c]
        tables += [
            f"### {key}（お金で食べきれなかった島×ターン {len(events)}、資本家階級の飢えで亡くなった人 {starved}）",
            "",
            "| わけ | 島×ターン | そのターンに亡くなった人 |",
            "|---|---|---|",
        ]
        for c, label in CLASSES:
            tables.append(f"| {c} {label} | {counts[c]} | {deaths[c]} |")
        tables += [
            "",
            ("| わけ | ターン | 島 | 人数 | 初めの預金 ÷ 食べ物の額 | 直前 3 ターンに残した額 ÷ 食べ物の額 | 直前 6 ターンの入り"
             "（借入を除く）÷ 食べ物の額 | うち配当 | 借入の入り | 株担保の残高 ÷ 食べ物の額・遅れ | 食べた割合 | 亡くなった人 "
             "| 前のターンの大きな出 | 前のターンの大きな入り |"),
            "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
        ]
        for e in sorted(events, key=lambda x: (x["cls"], x["i"], x["t"])):
            fc = e["fc"] or 1
            tables.append(
                f"| {e['cls']} | {e['t']} | {e['i']} | {e['p']:,} | {e['m0'] / fc:.2f} | {e['kept3'] / fc:.2f} | "
                f"{e['income6'] / fc:.2f} | {e['div6'] / fc:.2f} | {e['loans6'] / fc:.2f} | {e['pl'] / fc:.1f}・{e['arr']} | "
                f"{e['food']:.3f} | {e['starved']} | {e['out_prev']} | {e['in_prev']} |"
            )
        tables.append("")
    lines += ["## わけの合計（none 種 1・2 の和。切 → 入）", "", "| わけ | 切 | 入 |", "|---|---|---|"]
    for c, label in CLASSES:
        o = totals.get("off", {}).get(c, [0, 0])
        n = totals.get("on", {}).get(c, [0, 0])
        lines.append(f"| {c} {label} | {o[0]}（亡くなった {o[1]}） | {n[0]}（亡くなった {n[1]}） |")
    lines += [
        "",
        ("額は 1 ターン分の食べ物の額（前のターンの終わりの、資本家階級の人数分のいちばん安い食べ物。税と運賃込み）で"
         "割った値。「大きな出・入り」は前のターンの段|仕訳の種類ごとの、資本家階級の預金の出入り（M は 100 万）。"),
        "",
        "## 世界が変わっていないか（記録だけ）",
        "",
        "| 回し | 同じ | 中身 |",
        "|---|---|---|",
    ]
    for key, same, note in checks:
        lines.append(f"| {key} | {'はい' if same else 'いいえ'} | {note} |")
    lines += ["", "## 回しごと", ""] + tables
    ok = expected is not None and len(checks) == 4 and all(s for _, s, _ in checks)
    if len(checks) < 4:
        verdict, note = "hold", f"{len(checks)} / 4 本"
    elif expected is None:
        verdict, note = "hold", "expected.json が読めない"
    else:
        verdict = "pass" if ok else "fail"
        note = "、".join(f"{k} {'同じ' if s else '違う'}" for k, s, _ in checks)
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump({"lines": [{"id": "same-world", "verdict": verdict, "note": note}]}, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
