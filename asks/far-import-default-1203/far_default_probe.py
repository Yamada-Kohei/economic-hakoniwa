"""trade.far_import（圏の外から買う道）を、既定で入にしてよいかの測り。

simulate を --gate --out つきで回し（崩れの数え）、config の raw を実行時に書き換えて切／入を選ぶ
（game.yaml は書き換えない）。10 ターンおきに、経済の形ごとの人口・実質 GDP・物価指数の合計と、世界の指紋を
<名前>.far.json に書く。標準の場面は圏が 1 つだけなので、圏の外が無く、切／入で指紋が同じになる（同じなら
「今の測りの世界では何も変わらない」の確かめ）。

    python far_default_probe.py --arm off|on --scenario plan --seed 1 --turns 500 --name fd-off-plan-s1
"""

from __future__ import annotations

import json
import os
import sys

from hakoniwa_core import simulate

EVERY = 10


def main(argv: list[str]) -> int:
    arm = argv[argv.index("--arm") + 1]
    name = argv[argv.index("--name") + 1]
    rest, skip = [], False
    for a in argv:
        if skip:
            skip = False
            continue
        if a in ("--arm", "--name"):
            skip = True
            continue
        rest.append(a)
    original = simulate.load_game
    rows: list[dict] = []
    digests: dict[int, str] = {}

    def load_game(path=None):
        game = original(path)
        game.config.raw["trade"]["far_import"] = arm == "on"
        run = game.engine.run_turn

        def run_turn(world):
            report = run(world)
            if world.turn % EVERY == 0:
                rows.extend(_rows(world))
                digests[world.turn] = simulate.world_digest(world)
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    with open(f"{name}.far.json", "w", encoding="utf-8") as fh:
        json.dump({"arm": arm, "args": rest, "every": EVERY, "rows": rows, "digests": digests}, fh)
    return 0 if os.path.exists(f"{name}.json") else (code or 1)


def _rows(world) -> list[dict]:
    groups: dict[str, list] = {}
    for island in world.islands.values():
        if island.has_economy:
            groups.setdefault(island.regime.get("economy", "?"), []).append(island)
    out = []
    for regime, islands in sorted(groups.items()):
        row = {"turn": world.turn, "regime": regime, "islands": len(islands), "population": 0,
               "real_gdp": 0.0, "cpi_sum": 0.0}
        for island in islands:
            s = island.stats
            row["population"] += sum(t.population for t in island.tiles)
            gdp = s.get("gdp", 0) or 0
            cpi = s.get("cpi", 0) or 0
            row["real_gdp"] += gdp * 100.0 / cpi if cpi else 0.0
            row["cpi_sum"] += cpi
        out.append(row)
    return out


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
