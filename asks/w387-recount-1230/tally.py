"""w387-recount の表: 商社の扱える重さで止まる輸入の注文を、建て増し（W-308）のある版で数え直した物を、
前の数え（fx108-branch-1222 の cap_why。設計書 09 の表）と並べて読む。

    python -I tally.py <結果の所>"""

import collections
import json
import os
import sys

P = ("t61_120", "t121_300", "t301_end")
OLD = {"t61_120": 4.2, "t121_300": 15.6, "t301_end": 33.8}  # 建て増しの無い版（2026-12-23）
WHY = {
    "max_size": "規模が上限（2 社分）に届いている",
    "works": "建て増しの工事の途中",
    "start": "このターンに建て増しを始めた",
    "young": "記録のそろわない商社が島にある",
    "short_record": "取り逃しの記録が 12 ターン分ない（建て増しの直後など）",
    "seldom": "重さで取り逃した月が、12 ターンの半分に届かない",
    "low_yield": "取り逃した儲けが参入の線に届かない",
    "materials": "工事の資材が手に入らない",
    "budget": "国営で、国の工事の予算が足りない",
    "margin": "営業利益の記録がそろわない",
    "loans": "融資の審査に通らない",
    "equity": "持ち主が出資できない",
    "closing": "閉鎖中・差し押さえ中",
    "next": "島で 1 ターンに 1 社まで",
    "none": "参入の段に来ていない",
}


def main(base):
    S = collections.defaultdict(collections.Counter)
    lists = {k: collections.defaultdict(lambda: [0.0] * 6) for k in ("weights", "cut", "traders", "receiver")}
    runs, share = [], {}
    for f in sorted(os.listdir(base)):
        if not f.endswith(".recount.json"):
            continue
        with open(os.path.join(base, f), encoding="utf-8") as fh:
            d = json.load(fh)
        name = f[: -len(".recount.json")]
        runs.append((name, d["last"]))
        for table in ("tried", "stopped", "full", "low_rest", "turns", "events"):
            S[table].update(d[table])
        for table, cells in lists.items():
            for key, row in d[table].items():
                for i, v in enumerate(row):
                    cells[key][i] += v
        late = [sum(v for k, v in d["stopped"].items() if k.endswith(p)) for p in P]
        share[name] = [round(100 * a / d["tried"][p], 1) if d["tried"].get(p) else None for a, p in zip(late, P)]
    print(f"{len(runs)} 本", "（どれも最後のターン:", sorted({t for _, t in runs}), "）")
    print("\n## 扱える重さで止まった輸入の注文（計画経済でない島の、輸入の注文の額に対する割合）\n")
    print("| 商社がこのターンに建て増さなかったわけ | 61〜120 | 121〜300 | 301〜 |\n|---|---|---|---|")
    tried = {p: S["tried"][p] or 1 for p in P}
    kinds = sorted({k.split("|")[0] for k in S["stopped"]}, key=lambda w: -S["stopped"][f"{w}|{P[2]}"])
    for w in kinds:
        print(f"| {WHY.get(w, w)} | " + " | ".join(f"{100 * S['stopped'][f'{w}|{p}'] / tried[p]:.1f}%" for p in P) + " |")
    all_ = {p: 100 * sum(v for k, v in S["stopped"].items() if k.endswith(p)) / tried[p] for p in P}
    print("| **合計** | " + " | ".join(f"**{all_[p]:.1f}%**" for p in P) + " |")
    print("| 前の数え（建て増しの無い版、2026-12-23） | " + " | ".join(f"{OLD[p]}%" for p in P) + " |")
    print("\n始める目安は、扱える重さで止まる分が 2 割を超えること:", "超えた" if all_[P[2]] > 20 else "超えていない", f"（301 ターンから後 {all_[P[2]]:.1f}%）")
    print("\n## 止まった商社が、そのターンに実際に扱った重さ（上限の 8 割に届いたか）\n")
    print("右の 4 つは、届かない商社の、上限に対する割合。輸出の荷 = 割り振りの前に、手元の輸出の荷の全部のために引いた重さ\n")
    print("| 期間 | 8 割以上の分 | 8 割に届かない分 | 輸出の荷 | 輸入の注文 | 実際に輸出した分 | 扱った重さの合計 |\n|---|---|---|---|---|---|---|")
    for p in P:
        hi, lo = S["full"][f"high|{p}"], S["full"][f"low|{p}"]
        w = lists["weights"][f"low|{p}"]
        print(f"| {p} | {100 * hi / tried[p]:.1f}% | {100 * lo / tried[p]:.1f}% | " + " | ".join(f"{w[i] / (w[1] or 1):.2f}" for i in (4, 2, 5, 3)) + " |")
    print("\n届かない商社の、ほかの注文のわけ（額の割合。ok は注文どおり届いた物）")
    for p in P:
        rows = {k.split("|")[0]: v for k, v in S["low_rest"].items() if k.endswith(p)}
        whole = sum(rows.values()) or 1
        print(f"- {p}: " + "・".join(f"{k} {100 * v / whole:.0f}%" for k, v in sorted(rows.items(), key=lambda x: -x[1])))
    print("\n引き合うのに出せなかった量（出した注文の額に対する割合。重さ・お金）")
    for p in P:
        print(f"- {p}: {100 * lists['cut'][p][0] / tried[p]:.1f}%・{100 * lists['cut'][p][1] / tried[p]:.1f}%")
    print("\n商社（計画経済でない島）: 1 島あたりの数・規模の和、規模が上限の割合")
    for p in ("t1_60", *P):
        n = lists["traders"][p]
        print(f"- {p}: {n[1] / (n[0] or 1):.2f}・{n[2] / (n[0] or 1):.2f}、{100 * n[3] / (n[1] or 1):.1f}%（工事中 {100 * n[4] / (n[1] or 1):.1f}%）")
    print("\n1 本ごとの割合（61〜120・121〜300・301〜）:")
    for name, row in sorted(share.items()):
        print(f"- {name}: {row}")
    print("\n## 産出の無い施設の倒産と、差し押さえの終わり方（台帳 W-340 の大きさ）\n")
    logs = collections.Counter()
    for k, v in S["events"].items():
        kind, what, group, _ = k.split("|")
        logs[what, group, kind] += v
    for k, v in sorted(logs.items()):
        print("-", *k, v)
    print()
    for k, row in sorted(lists["receiver"].items()):
        print(f"- {k}: {row[0]:.0f} 件、平均 {row[1] / (row[0] or 1):.1f} か月")


if __name__ == "__main__":
    main(sys.argv[1])
