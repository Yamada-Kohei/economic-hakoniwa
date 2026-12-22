"""sh1-load-1223 の集計（切の腕だけ。合否の線はない）。

1. 1 本ごとに、60 ターンずつの、契約の荷が使う船の割合・約束と届いた量・達成率・港・買い手の輸入に占める契約の割合
2. 量の決め方（README に回す前に書いた決まり）どおりに、本番の LOAD と BUYERS を出す
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path

TURN_MOVES = 1600  # 休まず動く船 1 隻が 1 ターンに運ぶ重さ × 区画（800 トン × 4 区画、帰りは空）
SPANS = ((121, 180), (181, 240), (241, 300), (301, 360))
GOAL = 27.0  # 公開世界の T309〜T332 で、契約の荷が使っていた船の割合（%）
JAM = 1.0  # 詰まった港がこの割合（%）を超える設定は選ばない


def add(part: list[dict], key: str) -> float:
    return sum(r.get(key, 0.0) for r in part)


def used(part: list[dict], kind: str) -> float:
    """契約（圏）の荷が使った船の割合（%）。"""
    moved = sum(add(part, f"{kind}_{who}") for who in ("own", "lent", "foreign"))
    return 100 * moved / TURN_MOVES / max(1e-9, add(part, "fleet"))


def pick(rows: dict[tuple[int, float], list[tuple[float, float]]]) -> str:
    """rows: (BUYERS, LOAD) → 走りごとの（契約の荷が使う船の割合、詰まった港の割合）。"""
    mean = {k: (sum(a for a, _ in v) / len(v), sum(b for _, b in v) / len(v)) for k, v in rows.items()}
    five = sorted((load, *mean[b, load]) for b, load in mean if b == 5)
    for (x0, y0, _), (x1, y1, jam) in zip(five, five[1:], strict=False):
        if y0 <= GOAL <= y1 and jam <= JAM:
            value = x0 + (GOAL - y0) / max(1e-9, y1 - y0) * (x1 - x0)
            return f"BUYERS 5、LOAD {round(value * 20) / 20:.2f}（{x0} で {y0:.1f}%、{x1} で {y1:.1f}% の間を直線で結んだ）"
    if five and five[0][1] > GOAL:
        return f"BUYERS 5、LOAD {round(five[0][0] * GOAL / five[0][1] * 20) / 20:.2f}（一番小さい量でも {five[0][1]:.1f}%）"
    if (3, 1.0) in mean:
        y, jam = mean[3, 1.0]
        value = min(1.5, GOAL / max(1e-9, y))
        return f"BUYERS 5 では {GOAL}% に届かない（か、港が詰まる）。BUYERS 3、LOAD {round(value * 20) / 20:.2f}（1.0 で {y:.1f}%、詰まった港 {jam:.1f}%）"
    return "決められない（足りない走りがある）"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    man = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    base = Path(man.get("work_dir") or Path(args.manifest).resolve().parent)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    done = {}
    for name, info in sorted(man["runs"].items()):
        path = next((base / p for p in info.get("artifacts", {}).values() if p.endswith(".sh1.json")), None)
        if path is not None and path.exists():
            done[name] = json.loads(path.read_text(encoding="utf-8"))
    lines = [
        "切の腕だけ。契約の荷・圏の荷が使う船は、休まず動いた船の数にして世界の船の数で割った割合（公開世界の T309〜T332 は契約の荷が"
        " 27%）。買い手の輸入に占める契約は、決まった値段での額（公開世界の 10 島は、合計で 65%、真ん中の値で 58%）。満杯の港は、"
        "積み下ろしが港の力の 95% を超えた島の割合。詰まった港は、沖で待つ荷が港の力 1 ターン分を超えた島の割合。",
        "",
        "| BUYERS | LOAD | 場面 | 種 | ターン | 契約の荷が使う船 % | 圏の荷が使う船 % | 契約の約束 t/ターン | 届いた t/ターン | 達成率 %"
        " | 契約の数 | 買い手の輸入に占める契約 % | 契約の荷の外国の船 % | 船 | 満杯の港 % | 詰まった港 % | 外貨で止まった輸入 % |",
        "|" + "---|" * 17,
    ]
    last: dict[tuple[int, float], list[tuple[float, float]]] = defaultdict(list)
    spans: dict[tuple, list[float]] = defaultdict(list)
    for d in sorted(done.values(), key=lambda d: (-d["buyers"], d["load"], d["scenario"], d["seed"])):
        for a, b in SPANS:
            part = [r for r in d["rows"] if a <= r["t"] <= b]
            if not part:
                continue
            n, ports = len(part), max(1e-9, add(part, "ports"))
            jam = 100 * add(part, "port_jam") / ports
            moved = sum(add(part, f"contract_{who}") for who in ("own", "lent", "foreign"))
            share = used(part, "contract")
            spans[d["buyers"], d["load"], a, b].append(share)
            if (a, b) == SPANS[-1] and n == b - a + 1:
                last[d["buyers"], d["load"]].append((share, jam))
            cells = [
                f"1/{d['buyers']}",
                f"{d['load']:g}",
                d["scenario"],
                str(d["seed"]),
                f"{a}〜{b}",
                f"{share:.1f}",
                f"{used(part, 'bloc'):.1f}",
                f"{add(part, 'want') / n:.0f}",
                f"{add(part, 'got') / n:.0f}",
                f"{100 * add(part, 'filled') / max(1, add(part, 'deals')):.1f}",
                f"{add(part, 'deals') / n:.0f}",
                f"{100 * add(part, 'buyer_contracts') / max(1e-9, add(part, 'buyer_imports')):.0f}",
                f"{100 * add(part, 'contract_foreign') / max(1e-9, moved):.1f}",
                f"{add(part, 'fleet') / n:.1f}",
                f"{100 * add(part, 'port_full') / ports:.1f}",
                f"{jam:.1f}",
                f"{100 * add(part, 'flow_money') / max(1e-9, add(part, 'flow')):.1f}",
            ]
            lines.append("| " + " | ".join(cells) + " |")
    lines += [
        "",
        "## 設定ごとの平均（契約の荷が使う船の割合、%。plan と open の種 1・2）",
        "",
        "| BUYERS | LOAD | " + " | ".join(f"T{a}〜{b}" for a, b in SPANS) + " | 本数 |",
        "|" + "---|" * (len(SPANS) + 3),
    ]
    for b, load in sorted({k[:2] for k in spans}, key=lambda k: (-k[0], k[1])):
        values = [spans[b, load, *span] for span in SPANS]
        cells = [f"{sum(v) / len(v):.1f}" if v else "-" for v in values]
        lines.append(f"| 1/{b} | {load:g} | " + " | ".join(cells) + f" | {len(values[-1])} |")
    full = bool(man["runs"]) and len(done) == len(man["runs"]) and all(len(v) == 4 for v in last.values())
    choice = pick(last) if full else "決められない（足りない走りがある）"
    lines += ["", f"README の決まりで選ぶと: **{choice}**"]
    (out / "table.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    note = f"{len(done)} / {len(man['runs'])} 本を読んだ（合否の線はない）。{choice}"
    result = {"lines": [{"id": "done", "verdict": "pass" if full else "hold", "note": note}]}
    (out / "tally-result.json").write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
