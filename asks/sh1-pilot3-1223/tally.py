"""sh1-pilot3-1223 の集計（記録だけ、合否の線はない）。

1. 1 本ごとに、契約を足した後を 60 ターンずつに分けて、契約の荷の船・達成率・船の数・燃料切れの船を並べる
2. 同じ分け方で、港の混み方・沖で待つ荷・契約の荷が使う船の割合・持ち主の出資を並べる
3. 燃料切れで出られない船（隻 × ターン）を、わけ・島の経済・持ち主で分ける
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path

SPAN = 60
TURN_MOVES = 1600  # 休まず動く船 1 隻が 1 ターンに運ぶ重さ × 区画（800 トン × 4 区画、帰りは空）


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
        if r["own"] == "gov-direct" or r["own"].startswith("gov"):
            return "お金がない（国営）"
        return "お金がない（持ち主も出せない）" if r["owner_can"] < need else "お金がない（持ち主は出せる）"
    if r["free_cash"] - r["wage_next"] - r["debt"] < need:
        return "次の賃金と返済を残すと足りない"
    return "ほか（お金も安い売れ残りもある）"


def owner(r: dict) -> str:
    if r["own"].startswith("gov"):
        return "国庫直轄" if r["own"] == "gov-direct" else "国営"
    return "企業" if r["own"].startswith("firm") else "資産を持つ層"


def spans(rows: list[dict]) -> list[list[dict]]:
    return [rows[i : i + SPAN] for i in range(0, len(rows), SPAN)]


def add(part: list[dict], key: str) -> float:
    return sum(r.get(key, 0.0) for r in part)


def split(part: list[dict], kind: str) -> tuple[float, str]:
    parts = [add(part, f"{kind}_{who}") for who in ("own", "lent", "foreign")]
    total = sum(parts)
    return total, "/".join(f"{100 * v / total:.1f}" if total else "-" for v in parts)


def cargo_row(d: dict, part: list[dict]) -> str:
    n = len(part)
    cargo, contract = split(part, "contract")
    _, bloc = split(part, "bloc")
    keys = sorted({k for r in part for k in r if k.startswith("whyn_")})
    reasons = "・".join(f"{k[5:]} {add(part, k):.0f}" for k in keys)
    unpaid = add(part, "contract_unpaid")
    due = add(part, "contract_foreign_paid") + add(part, "contract_lent_paid") + unpaid
    free = max(1e-9, add(part, "free"))
    cells = [
        f"{d['arm']} {d['scenario']} {d['seed']}",
        f"{part[0]['t']:.0f}〜{part[-1]['t']:.0f}",
        f"{cargo / n:.0f}",
        contract,
        bloc,
        f"{100 * add(part, 'filled') / max(1, add(part, 'deals')):.1f}",
        reasons,
        f"{100 * unpaid / due if due else 0:.1f}",
        f"{add(part, 'fleet') / n:.1f}",
        f"{add(part, 'busy') / n:.1f}",
        f"{100 * add(part, 'stuck') / free:.1f}",
        f"{100 * add(part, 'stuck_cheap') / free:.1f}",
        f"{add(part, 'seconds') / n:.2f}",
    ]
    return "| " + " | ".join(cells) + " |"


def port_row(d: dict, part: list[dict]) -> str:
    n = len(part)
    fleet = max(1e-9, add(part, "fleet"))
    contract, bloc = (sum(add(part, f"{kind}_{who}") for who in ("own", "lent", "foreign")) for kind in ("contract", "bloc"))
    ports = max(1e-9, add(part, "ports"))
    cells = [
        f"{d['arm']} {d['scenario']} {d['seed']}",
        f"{part[0]['t']:.0f}〜{part[-1]['t']:.0f}",
        f"{100 * contract / TURN_MOVES / fleet:.1f}",
        f"{100 * bloc / TURN_MOVES / fleet:.1f}",
        f"{add(part, 'want') / n:.0f}",
        f"{add(part, 'got') / n:.0f}",
        f"{add(part, 'ports') / n:.1f}",
        f"{100 * add(part, 'port_full') / ports:.1f}",
        f"{100 * add(part, 'port_jam') / ports:.1f}",
        f"{add(part, 'wait_contract') / n:.0f}",
        f"{add(part, 'wait_bloc') / n:.0f}",
        f"{add(part, 'wait_ships_own') / n:.2f}",
        f"{add(part, 'wait_ships_lent') / n:.2f}",
        f"{add(part, 'inject') / n / 1e6:.2f}",
        f"{add(part, 'inject_no_order') / n / 1e6:.2f}",
        f"{100 * add(part, 'flow_money') / max(1e-9, add(part, 'flow')):.1f}",
    ]
    return "| " + " | ".join(cells) + " |"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    man = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    base = Path(man.get("work_dir") or Path(args.manifest).resolve().parent)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    def read(info: dict, end: str) -> dict | None:
        path = next((base / p for p in info.get("artifacts", {}).values() if p.endswith(end)), None)
        return json.loads(path.read_text(encoding="utf-8")) if path is not None and path.exists() else None

    runs = {name: (read(info, ".sh1.json"), read(info, ".fuel.json")) for name, info in sorted(man["runs"].items())}
    done = {name: pair for name, pair in runs.items() if pair[0] is not None and pair[1] is not None}
    lines = [
        "契約の荷・圏の荷は重さ × 区画。割合は 自国の船 / ほかの国の船 / 外国の船。運賃は物価で割った額。燃料切れは、空いている船に"
        "対する割合（「安い売れ残りあり」は、外国の船より安く走れる燃料が売れ残っていた分）。",
        "",
        "| 走り | ターン | 契約の荷 | 契約: 自/他/外 % | 圏: 自/他/外 % | 達成率 % | 届かないわけ（契約×ターン）"
        " | 払えない運賃 % | 船 | 出ている | 燃料切れ % | うち安い売れ残りあり % | 秒/ターン |",
        "|" + "---|" * 13,
    ]
    for d, _ in done.values():
        rows = [r for r in d["rows"] if r["t"] > d["first"]]
        lines += [cargo_row(d, part) for part in spans(rows)]
    lines += [
        "",
        "## 港と船の使われ方",
        "",
        "契約の荷・圏の荷が使う船は、休まず動いた船の数にして、世界の船の数で割った割合（公開世界の T309〜T332 は契約の荷が 27%、全部で"
        " 53%）。満杯の港は、積み下ろしが港の力の 95% を超えた島の割合。詰まった港は、着いたのに沖で待つ荷が港の力 1 ターン分を超えた"
        "島の割合。出資は、持ち主が海運業に入れたお金（÷ 物価、百万）。",
        "",
        "| 走り | ターン | 契約の荷が使う船 % | 圏の荷が使う船 % | 契約の約束 t/ターン | 届いた t/ターン | 港のある島 | 満杯の港 %"
        " | 詰まった港 % | 沖の契約の荷 t | 沖の圏の荷 t | 沖の荷がふさぐ船（自分） | 同（借りた） | 出資 | うち船を頼んでいない分"
        " | 商社の外貨で止まった輸入 % |",
        "|" + "---|" * 16,
    ]
    for d, _ in done.values():
        rows = [r for r in d["rows"] if r["t"] > d["first"]]
        lines += [port_row(d, part) for part in spans(rows)]
    lines.append("")
    for name, (_, d) in done.items():
        rows = [dict(zip(d["keys"], r, strict=True)) for r in d["rows"]]
        lines += [f"## {name}: 燃料切れで出られない船（島 {len({r['island'] for r in rows})}、島 × ターン {len(rows)}）", ""]
        marks = sorted({int((r["t"] - 1) // SPAN) for r in rows})
        for title, key in (("わけ", why), ("島の経済", lambda r: r["regime"]), ("持ち主", owner)):
            table: dict[str, dict[int, float]] = defaultdict(lambda: defaultdict(float))
            for r in rows:
                table[key(r)][int((r["t"] - 1) // SPAN)] += r["stuck"]
            head = " | ".join(f"T{s * SPAN + 1}〜" for s in marks)
            lines += [f"| {title}（隻 × ターン） | {head} | 計 |", "|" + "---|" * (len(marks) + 2)]
            for k, v in sorted(table.items(), key=lambda e: -sum(e[1].values())):
                lines.append(f"| {k} | " + " | ".join(f"{v[s]:.0f}" for s in marks) + f" | {sum(v.values()):.0f} |")
            lines.append("")
    (out / "table.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    verdict = "pass" if runs and len(done) == len(runs) else "hold"
    result = {"lines": [{"id": "done", "verdict": verdict, "note": f"{len(done)} / {len(runs)} 本を読んだ（合否の線はない）"}]}
    (out / "tally-result.json").write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
