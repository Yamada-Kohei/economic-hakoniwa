"""前注文を受けた造船所が、なぜ船を造れないか（台帳 W-389）を見る記録だけの回しの集計。合格線はない。

腕ごと・時期ごとに、注文の数（頼んだ・届いた・期日に届かず取り消し・代金を払えず取り消し）と、作り終えていない注文の
ある造船所の月を、動いた割合と止まったわけで分けて数える。"""

from __future__ import annotations

import argparse
import json
import re
import statistics
from collections import Counter, defaultdict
from pathlib import Path

NAME = re.compile(r"^w389-(?P<fix>now|seen|quote|finish)-(?P<arm>off|late)-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
FIXES = {"now": "今のまま", "seen": "①注文の値段で採算を見る", "quote": "①＋②見積もりに 1 割足す", "finish": "①＋②＋③作りかけは造り切る"}
SPANS = ((0, 150), (150, 300), (300, 500))
WHY = {
    "input_price": "材料が割高で買わない", "input": "材料が買えない（品切れ）", "funds": "お金が足りない", "workers": "人が足りない",
    "engineers": "技術者が足りない", "no_grid": "送電網の外", "power": "停電", "electricity": "停電", "target": "操業目標が低い",
    "starting": "動き出し", "equipment": "設備の傷み", "": "全力",
}
LAST, TURNS = 50, 500
LATE = 12  # trade.order_late_turns


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def span(t: int) -> int:
    return next(i for i, (_, hi) in enumerate(SPANS) if t <= hi)


def why(row: list) -> str:
    seized, closing, stopped = row[18]
    if seized or closing or stopped:
        return "差し押さえ・閉鎖"
    head = str(row[5] or "").split(":")[0]
    return WHY.get(head, head)


class Run:
    def __init__(self, probe: dict, yard: dict, summary: dict) -> None:
        rows = probe["rows"]
        end = int(rows[-1]["t"])
        self.end = end
        self.orders = [
            {k: sum(r.get(f"ev_{k}", 0.0) for r in rows if lo < r["t"] <= hi) for k in ("placed", "delivered", "late", "unpaid")}
            for lo, hi in SPANS
        ]
        self.last = {k: sum(r.get(k, 0.0) for r in rows if r["t"] > end - LAST) / LAST for k in ("output", "imports", "fleet", "busy")}
        self.people = rows[-1]["population"]
        self.collapse = sum(((summary.get("collapse") or {}).get("counts") or {}).values())
        self.cells: Counter = Counter()  # (時期, 作り始めたか, 動いた割合の組, わけ) → 月
        seen: dict = {}  # 注文 → 作り終えていないのを最後に見た月と期日
        for row in yard["rows"]:
            t, isl, f = row[0], row[1], row[2]
            left = [o for o in row[17] if o[1] < o[0]]
            for o in left:
                seen[isl, f, o[2], o[0]] = (t, o[3])
            if left:
                rate = "止まり" if row[4] <= 0 else "1 割未満" if row[4] < 100 else "半分未満" if row[4] < 500 else "半分以上"
                self.cells[span(t), "途中" if left[0][1] else "手つかず", rate, why(row)] += 1
        # 頼んでから作り上げるまでの月（期日の LATE 月後まで残った注文は取り消しなので数えない）
        self.months = [t + 1 - key[2] for key, (t, due) in seen.items() if t < min(due + LATE, end)]


def tables(runs: dict) -> list[str]:
    by = defaultdict(list)
    for (fix, *_), run in runs.items():
        by[fix].append(run)
    out = ["## 注文の数（頼んだ・届いた・期日に届かず取り消し・払えず取り消し）", ""]
    out += ["| 腕（本） | " + " | ".join(f"T{lo + 1}〜{hi}" for lo, hi in SPANS) + " | 作り上げるまでの月（真ん中） |", "|---|" + "---|" * (len(SPANS) + 1)]
    for fix, group in by.items():
        cells = ["・".join(f"{sum(r.orders[i][k] for r in group):.0f}" for k in ("placed", "delivered", "late", "unpaid")) for i in range(len(SPANS))]
        months = [m for r in group for m in r.months]
        out.append(f"| {FIXES[fix]}（{len(group)}） | " + " | ".join(cells) + f" | {statistics.median(months) if months else '—'} |")
    out += ["", "## 作り終えていない注文のある造船所の月", ""]
    out += ["| 腕 | 時期 | 月 | 止まり | 1 割未満 | 半分未満 | 半分以上 | 止まりのわけ（手つかず） | 止まりのわけ（途中） |", "|---|---|---|---|---|---|---|---|---|"]
    for fix, group in by.items():
        for i, (lo, hi) in enumerate(SPANS):
            cells = Counter()
            for r in group:
                cells.update({k[1:]: v for k, v in r.cells.items() if k[0] == i})
            total = sum(cells.values())
            if not total:
                continue
            share = [f"{100 * sum(v for k, v in cells.items() if k[1] == rate) / total:.0f}%" for rate in ("止まり", "1 割未満", "半分未満", "半分以上")]
            whys = []
            for begun in ("手つかず", "途中"):
                part = Counter()
                for k, v in cells.items():
                    if k[0] == begun and k[1] == "止まり":
                        part[k[2]] += v
                whys.append("・".join(f"{k} {v}" for k, v in part.most_common(5)) or "—")
            out.append(f"| {FIXES[fix]} | T{lo + 1}〜{hi} | {total} | " + " | ".join(share) + f" | {whys[0]} | {whys[1]} |")
    out += ["", "## 走りごと（最後の 50 ターンの平均の実質の産出・輸入・船・海に出ている船、最後の人口、崩れ）", ""]
    out += ["| 走り | 産出 | 輸入 | 船 | 海に出ている船 | 人口 | 崩れ | 注文（頼んだ・届いた・期日・払えず） |", "|---|---|---|---|---|---|---|---|"]
    for key, r in runs.items():
        n = "・".join(f"{sum(x[k] for x in r.orders):.0f}" for k in ("placed", "delivered", "late", "unpaid"))
        out.append(f"| {'-'.join(key)} | {r.last['output']:.0f} | {r.last['imports']:.0f} | {r.last['fleet']:.1f} | {r.last['busy']:.1f} | {r.people:.0f} | {r.collapse} | {n} |")
    return out


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    man = load(Path(args.manifest))
    base = Path(man.get("work_dir") or Path(args.manifest).resolve().parent)
    runs, bad = {}, []
    for name, info in sorted(man["runs"].items()):
        m = NAME.match(name)
        files = {p.name: p for p in (base / x for x in info.get("artifacts", {}).values()) if p.exists()}
        parts = [files.get(f"{name}{tail}") for tail in (".sh2.json", ".yard.json", ".json")]
        if m is None or None in parts:
            bad.append(name)
            continue
        run = Run(*(load(p) for p in parts))
        if run.end != TURNS:
            bad.append(name)
        runs[m["fix"], m["arm"], m["scenario"], f"s{m['seed']}"] = run
    runs = dict(sorted(runs.items(), key=lambda kv: (list(FIXES).index(kv[0][0]), kv[0])))
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "table.md").write_text("\n".join(tables(runs)) + "\n", encoding="utf-8")
    note = f"{len(runs)} 本" + (f"、そろわない物 {'・'.join(bad)}" if bad else "")
    line = {"id": "done", "verdict": "pass" if runs and not bad else "hold", "note": note}
    (out / "tally-result.json").write_text(json.dumps({"lines": [line]}, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
