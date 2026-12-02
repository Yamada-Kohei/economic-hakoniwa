"""計画経済の国の住宅計画（PO-66、housing.state_plan）と建て増しの資材の取り置き（PO-67、
housing.reserve_growth）の切／入の測り。

simulate を --gate --out つきで回し（崩れの数え）、10 ターンおきに経済の形（市場・混合・計画）
ごとの町の数・延べ床（住める人数）・人口・過密の人数・失業率・住宅費の支出・GDP・借金の対 GDP 比を
<名前>.regime.json に書く。

    python housing_plan_probe.py --switch on|off|state|reserve --scenario plan --seed 1 --turns 1200 --name on-plan-s1
"""

from __future__ import annotations

import json
import statistics
import sys

from hakoniwa_core import facilities as fac
from hakoniwa_core import simulate
from hakoniwa_core.modules.population import homes_of


def main(argv: list[str]) -> int:
    switch = argv[argv.index("--switch") + 1]
    name = argv[argv.index("--name") + 1]
    every = 10
    rest = []
    skip = False
    for i, a in enumerate(argv):
        if skip:
            skip = False
            continue
        if a in ("--switch", "--name"):
            skip = True
            continue
        rest.append(a)
    original = simulate.load_game
    rows: list[dict] = []

    def load_game(path=None):
        game = original(path)
        # off: 両方切（前の動き）、on: 両方入、state: 国の住宅計画だけ、reserve: 取り置きだけ
        game.config.raw["housing"]["state_plan"] = switch in ("on", "state")
        game.config.raw["housing"]["reserve_growth"] = switch in ("on", "reserve")
        # 標準の計画の財政再建（PR #717 の差分を当てた版で、入にして見る）
        game.config.raw["autoplan"]["fiscal_consolidation"] = True
        run = game.engine.run_turn

        def run_turn(world):
            report = run(world)
            if world.turn % every == 0:
                rows.extend(_rows(world, game))
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    with open(f"{name}.regime.json", "w", encoding="utf-8") as fh:
        json.dump({"switch": switch, "args": rest, "every": every, "rows": rows}, fh)
    print(f"simulate の戻り値: {code}（関門の目安外でも測りは済んでいるので 0 で終わる）")
    return 0


def _rows(world, game) -> list[dict]:
    groups: dict[str, list] = {}
    for island in world.islands.values():
        groups.setdefault(island.regime.get("economy", "?"), []).append(island)
    out = []
    for regime, islands in sorted(groups.items()):
        towns = floor = pop = crowded = 0
        spent = gdp = 0.0
        unemp, debt = [], []
        for island in islands:
            homes = homes_of(island, game.config)
            towns += len(homes)
            floor += sum(fac.housing_capacity(game.defs, h) for h in homes.values())
            pop += sum(t.population for t in island.tiles)
            s = island.stats
            crowded += s.get("population.overcrowded", 0)
            spent += s.get("spent.housing", 0)
            gdp += s.get("gdp", 0) or 0
            unemp.append(s.get("unemployment", 0) or 0)
            if s.get("debt_ratio") is not None:
                debt.append(s["debt_ratio"])
        out.append(
            {
                "turn": world.turn,
                "regime": regime,
                "islands": len(islands),
                "towns": towns,
                "floor": floor,
                "population": pop,
                "overcrowded": crowded,
                "unemployment": statistics.mean(unemp) if unemp else 0,
                "spent_housing": spent,
                "gdp": gdp,
                "debt_ratio_median": statistics.median(debt) if debt else None,
            }
        )
    return out


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
