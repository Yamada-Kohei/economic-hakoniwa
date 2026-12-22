"""sh1-fuel-why-1222 の集計（記録だけ）。燃料切れで出られない船（隻 × ターン）を、海運業の状態とお金で分ける。"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path

SPAN = 60


def why(r: dict) -> str:
    """出られないわけ（上から順に、初めに当たる物）。"""
    if r["state"] != "open":
        return f"海運業が止まっている（{r['state']}）"
    if r["offer_cost"] is None:
        return "売れ残りの燃料がない"
    if r["offer_cost"] > r["most"]:
        return "売れ残りが、払う一番高い値段より高い"
    need = 2 * r["offer_cost"] * min(1.0, r["stuck"])  # 出られない船のうち 1 隻（か、それより少ない分）の往復の分
    if r["free_cash"] < need:
        return "お金がない（賃金を残さなくても足りない）"
    if r["free_cash"] - r["wage_next"] - r["debt"] < need:
        return "次の賃金と返済を残すと足りない"
    return "ほか（お金も安い売れ残りもある）"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    man = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    base = Path(man.get("work_dir") or Path(args.manifest).resolve().parent)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    lines, done = [], 0
    for name, info in sorted(man["runs"].items()):
        path = next((base / p for p in info.get("artifacts", {}).values() if p.endswith(".fuel.json")), None)
        if path is None or not path.exists():
            continue
        done += 1
        d = json.loads(path.read_text(encoding="utf-8"))
        rows = [dict(zip(d["keys"], r, strict=True)) for r in d["rows"]]
        firms = [dict(zip(d["keys"], r, strict=True)) for r in d["firms"]]
        lines += [f"## {name}", "", f"出られない船のあった島 {len({r['island'] for r in rows})}、島 × ターン {len(rows)}", ""]
        groups = {
            "わけ": why,
            "島の経済": lambda r: r["regime"],
            "持ち主": lambda r: "政府" if r["own"].startswith("gov") else "企業" if r["own"].startswith("firm") else r["own"],
        }
        spans = sorted({int((r["t"] - 1) // SPAN) for r in rows})
        for title, key in groups.items():
            table: dict[str, dict[int, float]] = defaultdict(lambda: defaultdict(float))
            for r in rows:
                table[key(r)][int((r["t"] - 1) // SPAN)] += r["stuck"]
            lines += [f"| {title}（隻 × ターン） | " + " | ".join(f"T{s * SPAN + 1}〜" for s in spans) + " | 計 |", "|---" * (len(spans) + 2) + "|"]
            for k, v in sorted(table.items(), key=lambda e: -sum(e[1].values())):
                lines.append(f"| {k} | " + " | ".join(f"{v[s]:.0f}" for s in spans) + f" | {sum(v.values()):.0f} |")
            lines.append("")
        open_rows = [r for r in rows if r["state"] == "open"]
        if open_rows:
            asked = sum(r["asked"] for r in open_rows)
            bought = sum(r["bought"] for r in open_rows)
            lines += [
                f"動いている海運業のふだんの注文: 出した量に対する約定 {100 * bought / asked if asked else 0:.0f}%。注文を出せな"
                f"かった島 × ターン {sum(r['asked'] <= 0 for r in open_rows)} / {len(open_rows)}。",
                "",
            ]
        late = [r for r in firms if r["t"] > 180]
        if late:
            short = [r for r in late if r["next"] and r["free_cash"] < r["next"]]
            lines += [f"T181 から 12 ターンごとの海運業 {len(late)} 行のうち、お金が次の支払いの見込みに足りない行 {len(short)}。", ""]
    (out / "table.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    verdict = "pass" if done and done == len(man["runs"]) else "hold"
    note = f"{done} 本を読んだ（合否の線はない）"
    (out / "tally-result.json").write_text(
        json.dumps({"lines": [{"id": "done", "verdict": verdict, "note": note}]}, ensure_ascii=False), encoding="utf-8"
    )


if __name__ == "__main__":
    main()
