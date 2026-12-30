"""止まる商社の直し（台帳 W-449。FX-124 `trade.trader_keeps_capital`・FX-125 `trade.trader_keeps_payments`）を入にした腕を、
w444-planned-1230 の切の腕と比べられる形で回す。計算は変えず、game.yaml の 2 つの値を入にするだけ。

数えは w444-planned-1230 の台本（w444_planned_probe.py。--arm off のまま）をそのまま使い、<名前>.json と <名前>.w444.json を
同じ形で書く。足した数えは <名前>.trader.json:
- switches: 入にした切り替えの、前の値と今の値
- refunds・busts: 商社の元手の出し直し（trader_refunded）と倒産（facility_bankrupt）の [ターン, 島, マス]
- by: "体制|期間" → [島×ターン, 動いている商社の無い島×ターン, 商社×ターン, 返済の遅れている商社×ターン]
- power: "体制|期間" → [電気の買いたい量がある島×ターン, 停電の島×ターン]（w444 と同じ数え方で、体制を 3 つに分けた物）

    python trader_run.py --scenario plan --seed 107 --turns 500 --name w449-on-full-plan-s107
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

import w444_planned_probe as probe

from hakoniwa_core import simulate
from hakoniwa_core.economy import banks, facility_entity

ON = ("trader_keeps_capital", "trader_keeps_payments")


def main(argv: list[str]) -> int:
    name = argv[argv.index("--name") + 1]
    out: dict[str, Any] = {"switches": {}, "refunds": [], "busts": [], "by": {}, "power": {}, "turns": 0}
    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        raw = game.config.raw["trade"]
        for key in ON:
            if raw[key] is not False:  # 名前の無い版は KeyError で止まる
                raise SystemExit(f"trade.{key} の既定が切でない版")
            raw[key] = True
            out["switches"][f"trade.{key}"] = [False, game.config.get(f"trade.{key}")]
        kind, good = game.config.get("trade.trader_facility"), game.config.get("power.good")
        run = game.engine.run_turn

        def look(island: Any, turn: int) -> None:
            key = f"{island.regime.get('economy')}|{probe.period(turn)}"
            traders = [f for f in island.facilities if f.kind == kind and f.built]
            row = out["by"].setdefault(key, [0, 0, 0, 0])
            row[0] += 1
            row[1] += not any(f.workers > 0 for f in traders)
            row[2] += len(traders)
            row[3] += sum(
                any(x.arrears > 0 for x in banks.loans_by_borrower(island, facility_entity(f.id)))
                for f in traders
            )
            for r in island.markets:
                if r.good == good and r.demand > 0:
                    cell = out["power"].setdefault(key, [0, 0])
                    cell[0] += 1
                    cell[1] += r.supply < r.demand * probe.POWER_SHORT
            for entry in island.log:
                args = entry.args or {}
                if entry.kind == "trader_refunded":
                    out["refunds"].append([turn, island.id, args.get("x"), args.get("y")])
                elif entry.kind == "facility_bankrupt" and args.get("facility") == kind:
                    out["busts"].append([turn, island.id, args.get("x"), args.get("y")])

        def run_turn(world):
            report = run(world)
            out["turns"] += 1
            for island in world.islands.values():
                if island.has_economy:
                    look(island, world.turn)
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = probe.main(["--arm", "off", *argv])
    with open(f"{name}.trader.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print("商社の出し直し", len(out["refunds"]), "倒産", len(out["busts"]))
    return code or (0 if os.path.exists(f"{name}.trader.json") else 1)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
