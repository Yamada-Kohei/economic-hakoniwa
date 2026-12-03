"""国の穀物の備蓄の入れ替えの買い直しと買い足しの数え方（W-328）の切／入の測り。

切り替え food_reserve.renew_at_market と food_reserve.refill_not_demand（どちらも既定は切）を
--switch off|on で一緒に選び、simulate を --gate --out つきで回す（崩れの数え）。毎ターン島ごとに
数えた物を <名前>.reserve.json に書く（T50 から）:
- 備蓄が目安の半分を割った島×ターンと、数えた島×ターン（目安のある島だけ）、備蓄 ÷ 目安の合計
- 餓死のあった島×ターンと餓死の人数の合計
- 穀物の「買えなかった量」（市場の記録の買いたい量 − 売買量）と買いたい量の合計
- 最後のターンの実質 GDP（GDP ÷ 物価指数）と人口

    python reserve_probe.py --switch off|on --scenario plan --seed 1 --turns 500 --name w328-on-full-plan-s1
"""

from __future__ import annotations

import json
import os
import sys

from hakoniwa_core import simulate
from hakoniwa_core.economy import reserve

FROM = 50


def main(argv: list[str]) -> int:
    switch = argv[argv.index("--switch") + 1]
    name = argv[argv.index("--name") + 1]
    rest, skip = [], False
    for a in argv:
        if skip:
            skip = False
            continue
        if a in ("--switch", "--name"):
            skip = True
            continue
        rest.append(a)
    original = simulate.load_game
    out = {
        "switch": switch,
        "args": rest,
        "island_turns": 0,
        "low_turns": 0,
        "ratio_sum": 0.0,
        "famine_turns": 0,
        "starved": 0,
        "grain_unmet": 0.0,
        "grain_demand": 0.0,
        "real_gdp": 0.0,
        "population": 0,
    }

    def load_game(path=None):
        game = original(path)
        spec = game.config.raw["food_reserve"]
        spec["renew_at_market"] = switch == "on"
        spec["refill_not_demand"] = switch == "on"
        run = game.engine.run_turn

        def run_turn(world):
            report = run(world)
            _count(world, game)
            return report

        game.engine.run_turn = run_turn
        return game

    def _count(world, game):
        gdp = pop = 0.0
        for island in world.islands.values():
            if not island.has_economy:
                continue
            s = island.stats
            if world.turn >= FROM:
                goal = reserve.target(island, game.defs, game.config)
                if goal > 0:
                    held = sum(q for _, q in island.warehouse.get("grain", ()))
                    out["island_turns"] += 1
                    out["ratio_sum"] += held / goal
                    if held < goal / 2:
                        out["low_turns"] += 1
                starved = int(s.get("population.starved", 0) or 0)
                out["starved"] += starved
                if starved > 0:
                    out["famine_turns"] += 1
                for m in island.markets:
                    if m.good == "grain":
                        out["grain_unmet"] += max(0, m.demand - m.volume) / 1000
                        out["grain_demand"] += m.demand / 1000
            cpi = float(s.get("cpi", 0) or 0)
            if cpi:
                gdp += float(s.get("gdp", 0) or 0) * 100.0 / cpi
            pop += sum(t.population for t in island.tiles)
        out["real_gdp"], out["population"] = gdp, int(pop)

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    with open(f"{name}.reserve.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh)
    print("simulate の戻り値", code)
    return 0 if os.path.exists(f"{name}.json") and os.path.exists(f"{name}.reserve.json") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
