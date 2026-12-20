"""collapse-recount-po73-1220 の集計（記録だけの数え直し。崩れの数え方の会議 2026-12-20 の資料）。

元の測り po73-founding-chem-1220 と同じ版・同じ台本・同じ 32 本を、崩れの記録の数え直し（recount.diff。記録だけで世界は
変えない）を足して回し直した結果を読み、品切れ（stockout）の数え方の案ごとに、崩れの数の合計を切／入で並べる。

- 案 a: 作ったことに関わらず、買いたい人がいるのに 1 年ほど売りに出ない財（初めのターンから見る）
- 案 a': 島で一度は売りに出た財（作ったことの決まりだけを外す）
- 案 a'+b: 案 a' から、海外の商人が島を去った後で、その月に世界のどの島にも売りの無い財を除く
- 案 b: 今の決まりのまま、商人が去った後で世界のどこにも売りの無い財を別の欄に（崩れに入れない）
- 案 c: 今の決まりのまま、品切れの始まる前の 60 ターンの内に島で作った財だけ

崩れの合計は、今の 10 種類の合計から stockout を除き、案の数を足したもの。線（tally.json）は 1 本だけで、全 32 本の
指紋と今の決まりの崩れの数が元の測りと同じか（数え直しが世界を変えていないか）。案ごとの判定はしない（入で切 +30
の内かは参考に並べるだけ。+30 は今の数え方の揺れの目安）。
"""

import argparse
import json
import os
import re

ORIG = "po73-founding-chem-1220"
NAME = re.compile(r"^rcfc-(?P<arm>off|on)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
PAIRS = 16
PLANS = (
    ("now", "今の決まり", None),
    ("a", "案 a（作ったことに関わらず、初めから）", "stockout_any"),
    ("a1", "案 a'（一度は売りに出た財）", "stockout_offered"),
    ("a1b", "案 a'+b（a' から世界に売りの無い財を除く）", "stockout_offered_rest"),
    ("b", "案 b（今の決まりから別の欄を除く）", "stockout_rest"),
    ("c", "案 c（始まる前の 60 ターンの内に作った財）", "stockout_recent"),
)
WORLD = "stockout_world"
SCENARIOS = ("plan", "none", "independent", "small", "open", "war")


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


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
    runs = {}
    for name, info in sorted(man["runs"].items()):
        m = NAME.match(name)
        if not m:
            continue
        for p in info.get("artifacts", {}).values():
            if p.endswith(".json") and os.path.basename(p) == f"{name}.json":
                runs[name] = (m, load(base, p))
    rows = []
    same_digest = same_counts = 0
    missing_recount = []
    for name, (m, s) in sorted(runs.items()):
        col = s.get("collapse") or {}
        counts = col.get("counts") or {}
        recount = col.get("recount")
        key = name.split("-", 1)[1]
        exp = (expected or {}).get(key)
        if exp is not None:
            same_digest += s.get("digest") == exp["digest"]
            same_counts += counts == exp["counts"]
        if recount is None:
            missing_recount.append(name)
            continue
        whole = sum(counts.values())
        out = {}
        for pid, _, kind in PLANS:
            out[pid] = whole if kind is None else whole - counts.get("stockout", 0) + recount[kind]
        out["world"] = recount[WORLD]
        out["stock"] = {pid: (counts.get("stockout", 0) if kind is None else recount[kind]) for pid, _, kind in PLANS}
        out["stock"]["world"] = recount[WORLD]
        rows.append((m["arm"], m["scenario"], int(m["seed"]), out))
    n = len(runs)
    complete = n == 2 * PAIRS and not missing_recount
    ok = complete and expected is not None and same_digest == n and same_counts == n
    lines = [f"元の測り: {ORIG}（同じ版・同じ台本・同じ 32 本に、記録だけの数え直しを足して回し直した）", ""]
    lines += ["## 記録だけの確かめ", "", "| 本数 | 元の測りと指紋が同じ | 今の決まりの崩れの数が元と同じ |", "|---|---|---|"]
    lines.append(f"| {n} | {same_digest} | {same_counts} |")
    if missing_recount:
        lines += ["", "数え直しの欄が無い回し: " + "、".join(missing_recount)]
    tot = {arm: {pid: 0 for pid, _, _ in PLANS} | {"world": 0} for arm in ("off", "on")}
    stock = {arm: {pid: 0 for pid, _, _ in PLANS} | {"world": 0} for arm in ("off", "on")}
    by_sc = {}
    for arm, sc, seed, out in rows:
        for k in tot[arm]:
            tot[arm][k] += out[k]
            stock[arm][k] += out["stock"][k]
        d = by_sc.setdefault((sc, seed), {"off": None, "on": None})
        d[arm] = out
    lines += ["", "## 案ごとの崩れの合計（full 16 組、10 種類の合計の stockout を案の数に替えた物）", ""]
    lines += ["| 数え方 | 切 | 入 | 入 − 切 | 参考: 今の線（入で切 +30 の内） |", "|---|---|---|---|---|"]
    for pid, label, _ in PLANS:
        off, on = tot["off"][pid], tot["on"][pid]
        lines.append(f"| {label} | {off} | {on} | {on - off:+d} | {'内' if on <= off + 30 else '外'} |")
    lines.append(f"| 案 b の別の欄（崩れに入れない） | {tot['off']['world']} | {tot['on']['world']} | "
                 f"{tot['on']['world'] - tot['off']['world']:+d} | － |")
    lines += ["", "## 品切れの欄だけ（当たった島の数、16 組の合計）", ""]
    lines += ["| 数え方 | 切 | 入 | 入 − 切 |", "|---|---|---|---|"]
    for pid, label, _ in PLANS:
        off, on = stock["off"][pid], stock["on"][pid]
        lines.append(f"| {label} | {off} | {on} | {on - off:+d} |")
    lines.append(f"| 案 b の別の欄 | {stock['off']['world']} | {stock['on']['world']} | "
                 f"{stock['on']['world'] - stock['off']['world']:+d} |")
    lines += ["", "## 組ごとの品切れの欄（切 → 入）", ""]
    head = "| 組 | " + " | ".join(label.split("（")[0] for _, label, _ in PLANS) + " | b の別の欄 |"
    lines += [head, "|---|" + "---|" * (len(PLANS) + 1)]
    for sc in SCENARIOS:
        for (s2, seed), d in sorted(by_sc.items()):
            if s2 != sc or d["off"] is None or d["on"] is None:
                continue
            cells = [f"{d['off']['stock'][pid]} → {d['on']['stock'][pid]}" for pid, _, _ in PLANS]
            cells.append(f"{d['off']['stock']['world']} → {d['on']['stock']['world']}")
            lines.append(f"| {sc} 種 {seed} | " + " | ".join(cells) + " |")
    lines += ["", "## 組ごとの崩れの合計（切 → 入）", ""]
    head = "| 組 | " + " | ".join(label.split("（")[0] for _, label, _ in PLANS) + " |"
    lines += [head, "|---|" + "---|" * len(PLANS)]
    for sc in SCENARIOS:
        for (s2, seed), d in sorted(by_sc.items()):
            if s2 != sc or d["off"] is None or d["on"] is None:
                continue
            cells = [f"{d['off'][pid]} → {d['on'][pid]}" for pid, _, _ in PLANS]
            lines.append(f"| {sc} 種 {seed} | " + " | ".join(cells) + " |")
    if not complete:
        verdict, note = "hold", f"回しが揃っていない（{n} 本、数え直しの欄が無い回し {len(missing_recount)} 本）"
    elif expected is None:
        verdict, note = "hold", "expected.json が読めない"
    else:
        verdict = "pass" if ok else "fail"
        note = f"指紋が同じ {same_digest}/{n}、今の決まりの崩れの数が同じ {same_counts}/{n}"
    result = {
        "lines": [{"id": "digest", "verdict": verdict, "note": note}],
        "totals": tot,
        "stockout": stock,
    }
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
