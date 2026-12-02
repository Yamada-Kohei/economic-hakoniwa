"""住宅の直しで計画経済の島の人口が減るわけの調べ（読むだけ）。

経済の形ごとに、毎ターンの生まれた人・亡くなった人・飢えで亡くなった人・国をまたいで来た人と
出た人・村の自給の人・食べられた割合・町の数・延べ床を、10 ターンごとに足して <名前>.pop.json に書く。

    python pop_probe.py --switch off|on|reserve|state --scenario plan --seed 1 --turns 1200 --name x
"""

from __future__ import annotations

import json
import sys

from hakoniwa_core import facilities as fac
from hakoniwa_core import simulate
from hakoniwa_core.modules.population import homes_of

SUM = (
    "population.births",
    "population.deaths",
    "population.starved",
    "migration.arrived",
    "migration.left",
    "migration.returned",
    "migration.escaped",
    "population.returned_to_land",
    "population.returned_to_towns",
    "population.fled_to_villages",
)
MEAN = ("food.ratio", "subsistence", "unemployment", "happiness", "wage.real", "education.level")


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
    every = 10
    acc: dict[str, dict] = {}
    rows: list[dict] = []
    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        game.config.raw["housing"]["state_plan"] = switch in ("on", "state")
        game.config.raw["housing"]["reserve_growth"] = switch in ("on", "reserve")
        run = game.engine.run_turn

        def run_turn(world):
            report = run(world)
            for island in world.islands.values():
                g = acc.setdefault(island.regime.get("economy", "?"), {"n": 0})
                g["n"] += 1
                s = island.stats
                for k in SUM:
                    g[k] = g.get(k, 0) + (s.get(k, 0) or 0)
                for k in MEAN:
                    g[k] = g.get(k, 0) + (s.get(k, 0) or 0)
            if world.turn % every == 0:
                groups: dict[str, list] = {}
                for island in world.islands.values():
                    groups.setdefault(island.regime.get("economy", "?"), []).append(island)
                for regime, islands in sorted(groups.items()):
                    g = acc.pop(regime, {"n": 1})
                    n = max(1, g.pop("n"))
                    row = {"turn": world.turn, "regime": regime, "islands": len(islands)}
                    row.update({k: g.get(k, 0) for k in SUM})
                    row.update({k: g.get(k, 0) / n for k in MEAN})
                    homes = [h for i in islands for h in homes_of(i, game.config).values()]
                    row["towns"] = len(homes)
                    row["floor"] = sum(fac.housing_capacity(game.defs, h) for h in homes)
                    row["population"] = sum(t.population for i in islands for t in i.tiles)
                    row["spent_housing"] = sum(i.stats.get("spent.housing", 0) for i in islands)
                    row["gdp"] = sum(i.stats.get("gdp", 0) or 0 for i in islands)
                    rows.append(row)
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest)
    with open(f"{name}.pop.json", "w", encoding="utf-8") as fh:
        json.dump({"switch": switch, "args": rest, "every": every, "rows": rows}, fh)
    print(f"simulate の戻り値: {code}（0 で終わる）")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
