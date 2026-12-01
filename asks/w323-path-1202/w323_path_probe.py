"""W-323 (2) 効き道の記録台本（読むだけ。計算は変えない）。

掲示板「W-323: 測りの結果」#7676・#7678・#7679 の分担で、むぎが担当する (2):
金利が上がった後に、政府の利払い → 中央銀行の国債保有 → マネー → 銀行貸出が
遅れを伴ってその順に増えるか（財政優位の道）を確かめるための記録。

場面 open・種 1・1200 ターン、切り替え central_bank.planner_follows_rule の切／入
（8688f032、既定は切）を --rule off/on で選ぶ。島ごと・毎ターンに次を残す:

- ``rate``: 政策金利（%、policy_rate / 100）
- ``int``: そのターンに政府が払った国債の利子の合計（仕訳 bond_interest で
  貸し方が gov の物の合計。外国の持ち手への支払いも含む）
- ``int_cb``: そのうち中央銀行へ払った分（借り方が cb の物）
- ``cb``: 中央銀行が持つ自国の国債の残り（額面の合計）
- ``cbd``: ``cb`` の前のターンからの増分
- ``money``: マネー = 政府の預金を除いた預金の合計（全銀行の deposits_of の合計。
  家計・企業の預金が主）
- ``loans``: 銀行の貸出の残り（全銀行の loans_of の合計）

島 24・27（救済の出た島）は ``detail`` に、上の列に加えて統計の
bonds.cb_bought / bonds.cb_sold / bonds.underwritten と政策金利を毎ターン残す
（全島の列も毎ターンあるので、T900〜1100 はそのまま細かく読める）。

使い方:
    python w323_path_probe.py --rule off --seed 1 --turns 1200 --out path-off.json
    python w323_path_probe.py --rule on  --seed 1 --turns 1200 --out path-on.json
"""

from __future__ import annotations

import argparse
import json
import time

from hakoniwa_core import ledger, measure
from hakoniwa_core.economy import banks, debt
from hakoniwa_core.game import load_game
from hakoniwa_core.state.generate import generate_world

DETAIL_ISLANDS = (24, 27)


def _holder(account: str) -> str:
    return account.split("/", 1)[0]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--scenario", default="open")
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--turns", type=int, default=1200)
    parser.add_argument("--rule", choices=("off", "on"), required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)

    game = load_game(None)
    game.config.raw["central_bank"]["planner_follows_rule"] = args.rule == "on"
    scenario = measure.SCENARIOS[args.scenario]
    world = generate_world(args.seed, scenario.islands, game.config, game.defs)

    series: dict[str, dict[str, list]] = {}
    detail: dict[str, dict[str, list]] = {}
    prev_cb: dict[int, int] = {}
    started = time.perf_counter()
    for _ in range(args.turns):
        measure.queue_scenario_orders(world, scenario, game.defs, game.config)
        game.engine.run_turn(world)
        turn = world.turn
        for island_id, island in sorted(world.islands.items()):
            interest = 0
            interest_cb = 0
            for entry in island.journal:
                if entry.kind != "bond_interest":
                    continue
                if _holder(entry.credit) != ledger.GOV:
                    continue
                interest += entry.amount
                if _holder(entry.debit) == ledger.CB:
                    interest_cb += entry.amount
            cb_stock = sum(debt.holdings_of(island, ledger.CB).values())
            bank_names = banks.bank_list(island)
            row = series.setdefault(
                str(island_id),
                {"turn": [], "rate": [], "int": [], "int_cb": [],
                 "cb": [], "cbd": [], "money": [], "loans": []},
            )
            row["turn"].append(turn)
            row["rate"].append(island.policy.policy_rate / 100)
            row["int"].append(interest)
            row["int_cb"].append(interest_cb)
            row["cb"].append(cb_stock)
            row["cbd"].append(cb_stock - prev_cb.get(island_id, cb_stock))
            row["money"].append(sum(banks.deposits_of(island, b) for b in bank_names))
            row["loans"].append(sum(banks.loans_of(island, b) for b in bank_names))
            prev_cb[island_id] = cb_stock
            if island_id in DETAIL_ISLANDS:
                d = detail.setdefault(
                    str(island_id),
                    {"turn": [], "rate": [], "int": [], "int_cb": [], "cb": [],
                     "cb_bought": [], "cb_sold": [], "underwritten": []},
                )
                d["turn"].append(turn)
                d["rate"].append(island.policy.policy_rate / 100)
                d["int"].append(interest)
                d["int_cb"].append(interest_cb)
                d["cb"].append(cb_stock)
                d["cb_bought"].append(island.stats.get("bonds.cb_bought", 0))
                d["cb_sold"].append(island.stats.get("bonds.cb_sold", 0))
                d["underwritten"].append(island.stats.get("bonds.underwritten", 0))
        # simulate.py と同じ後片付け（stats・markets・trades は残す）
        for island in world.islands.values():
            island.scratch.clear()
            island.journal.clear()
            island.books.clear()
    out = {
        "probe": "w323-path",
        "scenario": args.scenario,
        "seed": args.seed,
        "turns": args.turns,
        "rule": args.rule,
        "seconds": round(time.perf_counter() - started, 1),
        "series": series,
        "detail": detail,
    }
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    print(f"{args.out}: {args.turns} ターン、{len(series)} 島、{out['seconds']} 秒")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
