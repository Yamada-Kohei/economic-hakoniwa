"""w393-form-tail-1228 の集計: MK-60（market.food_share_sold_out、「1 段まで」）の切と入を、300 ターンの 2 つの場面の
8 組で 420 ターンまで延ばし、食品工場が 1 つも無い島（計画経済でない島）が、301 ターンから先も入で増えるかを見る。

- 線は 1 本（tally.json）。回す前に決めた。w393-form-1228 の立ち止まる条件と同じ形: 悪い側への差が切の 1 割以上で、揺れの
  2 倍より大きければ外れ
- 参考: 場面と期間ごと、停電の島を除いた数、300 ターン目と 420 ターン目の島の数、食品工場の参入・倒産・閉鎖
"""

import argparse
import json
import os
import re
import statistics

RUN = re.compile(r"^w393t-(?P<arm>off|on)-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
PAIRS, TURNS, FIRST = 8, 420, 301
ARMS = ("off", "on")
SPANS = ((1, 60), (61, 180), (181, 300), (301, 360), (361, 420), (301, 420))
# w393-form-1228 の 300 ターン目の数（同じ版・同じ種なので、同じになるはず）
AT300 = {
    ("none", 19): (9, 9), ("none", 20): (6, 8), ("none", 21): (6, 8), ("none", 22): (6, 6),
    ("independent", 21): (0, 0), ("independent", 22): (0, 1), ("independent", 23): (0, 1), ("independent", 24): (0, 1),
}  # fmt: skip


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def months(run, span, lit=False):
    """期間の、食品工場が 1 つも無い島×ターン（lit なら、停電の島を除く）。"""
    a, b = span
    rows = zip(run["none"][a - 1 : b], run["dark"][a - 1 : b], strict=True)
    return sum(len(none) - (len(dark) if lit else 0) for none, dark in rows)


def level(run, key, span):
    return sum(run[key][span[0] - 1 : span[1]])


def shift(pairs, value):
    gaps = [value(p["on"]) - value(p["off"]) for p in pairs.values()]
    return sum(gaps), statistics.stdev(gaps) * len(gaps) ** 0.5 if len(gaps) > 1 else 0.0


def cell(pairs, value):
    off, on = (sum(value(p[arm]) for p in pairs.values()) for arm in ARMS)
    moved, wide = shift(pairs, value)
    return off, on, moved, wide


def text(pairs, value):
    off, on, moved, wide = cell(pairs, value)
    return f"{off:,} → {on:,}（{moved:+,} ± {wide:,.0f}）"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    with open(a.manifest, encoding="utf-8") as fh:
        man = json.load(fh)
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(a.manifest))
    data = {}
    for name, info in sorted(man["runs"].items()):
        m = RUN.match(name)
        for p in info.get("artifacts", {}).values() if m else ():
            if p.endswith(".w393t.json"):
                data.setdefault((m["scenario"], int(m["seed"])), {})[m["arm"]] = load(base, p)
    pairs = {k: v for k, v in data.items() if set(v) == set(ARMS) and all(r["turns"] == TURNS for r in v.values())}
    whole = len(pairs) == PAIRS
    tail = (FIRST, TURNS)
    off, on, moved, wide = cell(pairs, lambda r: months(r, tail)) if pairs else (0, 0, 0, 0.0)
    hit = moved > 0 and moved >= 0.1 * off and moved > 2 * wide
    verdict = "hold" if not whole else "fail" if hit else "pass"
    note = f"301〜420 ターンの島×ターン 切 {off:,} → 入 {on:,}（{moved:+,} ± {wide:,.0f}）"
    out = [f"## 食品工場が 1 つも無い島（計画経済でない島。{len(pairs)} / {PAIRS} 組）", "", f"線: {verdict}。{note}", ""]
    if not whole:
        out.insert(0, "（組がそろっていないので、判定は保留）\n")
    groups = [("全部", pairs)] + [(s, {k: v for k, v in pairs.items() if k[0] == s}) for s in sorted({k[0] for k in pairs})]
    for title, lit in (("島×ターン", False), ("島×ターン（停電の島を除く）", True)):
        out += [f"### {title}", "", "| 場面 | " + " | ".join(f"{x}〜{y}" for x, y in SPANS) + " |", "|---" * (len(SPANS) + 1) + "|"]
        for label, some in groups:
            out.append(f"| {label} | " + " | ".join(text(some, lambda r, s=s: months(r, s, lit)) for s in SPANS) + " |")
        out.append("")
    out += ["### 組ごとの島の数", "", "| 組 | 300 ターン目（w393-form-1228 と同じか） | 360 | 420 | 301〜420 の島×ターン |", "|---|---|---|---|---|"]
    for k, p in sorted(pairs.items()):
        at = {t: tuple(len(p[arm]["none"][t - 1]) for arm in ARMS) for t in (300, 360, 420)}
        same = "同じ" if at[300] == AT300[k] else f"**違う**（前は {AT300[k][0]} → {AT300[k][1]}）"
        cells = [f"{at[300][0]} → {at[300][1]}（{same}）", *(f"{at[t][0]} → {at[t][1]}" for t in (360, 420))]
        out.append(f"| {k[0]}-s{k[1]} | " + " | ".join(cells) + f" | {months(p['off'], tail):,} → {months(p['on'], tail):,} |")
    out += ["", "### 参考（計画経済でない島、8 組の合計）", "", "| 見た物 | 181〜300 | 301〜420 |", "|---|---|---|"]
    for label, key in (("加工食品を買いたい人がいるのに売りが無い島×ターン", "no_offer"), ("食べられた割合が 0.95 未満の島×ターン", "underfed")):
        out.append(f"| {label} | " + " | ".join(text(pairs, lambda r, s=s, key=key: level(r, key, s)) for s in ((181, 300), tail)) + " |")
    for label, kinds in (("食品工場の参入", ("private_entry", "private_entry_small")), ("食品工場の倒産", ("facility_bankrupt",)), ("食品工場の撤退", ("facility_closing",))):
        def events(r, span, kinds=kinds):
            return sum(1 for t, _, kind in r["events"] if span[0] <= t <= span[1] and kind in kinds)

        out.append(f"| {label} | " + " | ".join(text(pairs, lambda r, s=s, events=events: events(r, s)) for s in ((181, 300), tail)) + " |")
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(out) + "\n")
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump({"lines": [{"id": "tail", "verdict": verdict, "note": note}]}, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
