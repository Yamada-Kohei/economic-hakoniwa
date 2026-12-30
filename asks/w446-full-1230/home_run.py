"""貯金で食べる家計（台帳 W-446。LB-53 `household.food_from_savings` と PO-75 `population.jobless_go_home`）を入にした腕を、
w444-planned-1230 の切の腕と比べられる形で回す。計算は変えず、game.yaml の 2 つの値を入にするだけ。

数えは w444-planned-1230 の台本（w444_planned_probe.py。--arm off のまま）をそのまま使い、<名前>.json と <名前>.w444.json を
同じ形で書く。足した数えは <名前>.home.json:
- switches: 入にした切り替えの、前の値と今の値
- moved: "体制|期間" → [島×ターン, 村へ帰った人, 町へ戻った人, 飢えて村へ逃れた人, 村の人（自給）の割合の和, 支持の和, 失業率の和,
  家族の支え合いの額（初めの物価に直した物）, 暴動で止まった施設の数]
- power: "体制|期間" → [電気の買いたい量がある島×ターン, 停電の島×ターン]（w444 と同じ数え方で、体制を 3 つに分けた物）

    python home_run.py --scenario plan --seed 107 --turns 500 --name w446-on-full-plan-s107
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

from hakoniwa_core import simulate, stops

import w444_planned_probe as probe

ON = (("household", "food_from_savings"), ("population", "jobless_go_home"))


def main(argv: list[str]) -> int:
    name = argv[argv.index("--name") + 1]
    out: dict[str, Any] = {"switches": {}, "moved": {}, "power": {}, "turns": 0}
    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        for section, key in ON:
            raw = game.config.raw[section]
            if raw[key] is not False:  # 名前の無い版は KeyError で止まる
                raise SystemExit(f"{section}.{key} の既定が切でない版")
            raw[key] = True
            full = f"{section}.{key}"
            out["switches"][full] = [False, game.config.get(full)]
        good = game.config.get("power.good")
        run = game.engine.run_turn

        def look(island: Any, turn: int) -> None:
            key = f"{island.regime.get('economy')}|{probe.period(turn)}"
            s = island.stats
            people = sum(t.population for t in island.tiles)
            cpi = s.get("cpi", 0) or 0
            row = out["moved"].setdefault(key, [0] * 9)
            for i, value in enumerate((
                1,
                s.get("population.went_home", 0) or 0,
                s.get("population.returned_to_towns", 0) or 0,
                s.get("population.fled_to_villages", 0) or 0,
                (s.get("subsistence", 0) or 0) / people if people else 0,
                s.get("politics.support", 0) or 0,
                s.get("unemployment", 0) or 0,
                (s.get("households.support", 0) or 0) * 100 / cpi if cpi else 0,
                sum(f.status == stops.RIOT for f in island.facilities),
            )):  # fmt: skip
                row[i] += value
            for r in island.markets:
                if r.good == good and r.demand > 0:
                    cell = out["power"].setdefault(key, [0, 0])
                    cell[0] += 1
                    cell[1] += r.supply < r.demand * probe.POWER_SHORT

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
    with open(f"{name}.home.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print("村へ帰った人", round(sum(v[1] for v in out["moved"].values())))
    return code or (0 if os.path.exists(f"{name}.home.json") else 1)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
