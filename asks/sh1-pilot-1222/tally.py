"""sh1-pilot-1222 の集計（記録だけ）。1 本ごとに、契約を足した後を 60 ターンずつに分けて数を並べる。"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

SPAN = 60


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    base = Path(args.manifest).parent
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    lines = [
        "契約の荷・圏の荷は重さ × 区画。割合は 自国の船 / ほかの国の船 / 外国の船。運賃は物価で割った額。",
        "",
        "| 走り | ターン | 契約の荷 | 契約: 自/他/外 % | 圏: 自/他/外 % | 達成率 % | 届かないわけ（契約×ターン）"
        " | 払えない運賃 % | 船 | 出ている | 燃料切れ/空き % | 秒/ターン |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    done = 0
    files = sorted(base.glob("artifacts/*/*.sh1.json"))
    for path in files:
        d = json.loads(path.read_text(encoding="utf-8"))
        rows = [r for r in d["rows"] if r["t"] > d["first"]]
        done += bool(rows)
        for start in range(0, len(rows), SPAN):
            part = rows[start : start + SPAN]

            def add(key: str, part=part) -> float:
                return sum(r.get(key, 0.0) for r in part)

            def split(kind: str) -> tuple[float, str]:
                parts = [add(f"{kind}_{who}") for who in ("own", "lent", "foreign")]
                total = sum(parts)
                return total, "/".join(f"{100 * v / total:.1f}" if total else "-" for v in parts)

            cargo, contract = split("contract")
            _, bloc = split("bloc")
            keys = sorted({k for r in part for k in r if k.startswith("whyn_")})
            why = "・".join(f"{k[5:]} {add(k):.0f}" for k in keys)
            unpaid = add("contract_unpaid")
            due = add("contract_foreign_paid") + add("contract_lent_paid") + unpaid
            n = len(part)
            lines.append(
                f"| {d['arm']} {d['scenario']} {d['seed']} | {part[0]['t']:.0f}〜{part[-1]['t']:.0f} | {cargo / n:.0f}"
                f" | {contract} | {bloc} | {100 * add('filled') / max(1, add('deals')):.1f} | {why}"
                f" | {100 * unpaid / due if due else 0:.1f} | {add('fleet') / n:.1f} | {add('busy') / n:.1f}"
                f" | {100 * add('stuck') / max(1e-9, add('free')):.1f} | {add('seconds') / n:.2f} |"
            )
    (out / "table.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    verdict = "pass" if files and done == len(files) else "hold"
    result = {"lines": [{"id": "done", "verdict": verdict, "note": f"{done} 本を読んだ（合否の線はない）"}]}
    (out / "tally-result.json").write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
