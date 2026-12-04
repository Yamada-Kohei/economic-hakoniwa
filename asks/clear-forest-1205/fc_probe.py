"""森の伐採（IN-44）を NPC ユーザー（標準の計画）がする・しないの測り（clear-forest-1205）。
版は PR #801 の枝の commit。config の raw の clearing.npc を実行時に切／入にする（game.yaml は書き換えない）。

simulate を --gate --out つきで回し（崩れの数え）、毎ターンの終わりに次を数えて <名前>.dflt.json に書く:
- 品切れ（島の economy.ext["shortage"]）: 財ごとの島×ターン、3 ターン以上続いた島×ターン
- 伐採: 始めた数（clearing_started）・済んだ数（forest_cleared）・初めて伐採が済んだターン、最後の森のマスの数と陸地の数
- 10 ターンおき、経済の形ごとに: 人口、GDP、物価指数の合計、島ごとの実質 GDP、平地の空きマスの数

    python fc_probe.py --arm off|on --scenario plan --seed 17 --turns 1200 --name fc-off-long-plan-s17
"""

from __future__ import annotations

import json
import os
import sys
from collections import Counter

from hakoniwa_core import simulate

EVERY = 10
LONG_RUN = 3
ARMS = {"off": False, "on": True}


def main(argv: list[str]) -> int:
    arm = argv[argv.index("--arm") + 1]
    name = argv[argv.index("--name") + 1]
    npc_on = ARMS[arm]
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
    short = {"turns": Counter(), "long_turns": Counter()}
    clear = {"started": 0, "done": 0, "first_done": None, "by_island": Counter()}
    last: dict = {}

    def load_game(path=None):
        game = original(path)
        game.config.raw["clearing"]["npc"] = npc_on
        config = game.config
        defs = game.defs
        run = game.engine.run_turn

        def run_turn(world):
            report = run(world)
            t = world.turn
            for island in world.islands.values():
                for entry in island.log:
                    if entry.kind == "clearing_started":
                        clear["started"] += 1
                    elif entry.kind in ("forest_cleared", "forest_cleared_bare"):
                        clear["done"] += 1
                        clear["by_island"][str(island.id)] += 1
                        if clear["first_done"] is None:
                            clear["first_done"] = t
                if not island.has_economy:
                    continue
                for good, n in (island.economy.ext.get("shortage", {}) or {}).items():
                    short["turns"][good] += 1
                    if n >= LONG_RUN:
                        short["long_turns"][good] += 1
            if t % EVERY == 0:
                rows.extend(_rows(world, defs))
            last["forest"] = sum(
                1 for i in world.islands.values() for tl in i.tiles if tl.terrain == "forest"
            )
            last["land"] = sum(
                1
                for i in world.islands.values()
                for tl in i.tiles
                if defs.terrain[tl.terrain].get("land")
            )
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    out = {
        "arm": arm,
        "args": rest,
        "every": EVERY,
        "rows": rows,
        "short": {k: dict(v) for k, v in short.items()},
        "clear": {**clear, "by_island": dict(clear["by_island"])},
        "last": last,
    }
    with open(f"{name}.dflt.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh)
    print("simulate:", code)
    return 0  # 崩れがあると simulate は 1 を返す。結果のファイルができていれば測りとしては済み


def _rows(world, defs) -> list[dict]:
    groups: dict[str, list] = {}
    for island in world.islands.values():
        if island.has_economy:
            groups.setdefault(island.regime.get("economy", "?"), []).append(island)
    out = []
    for regime, islands in sorted(groups.items()):
        row = {
            "turn": world.turn,
            "regime": regime,
            "islands": len(islands),
            "population": 0,
            "gdp": 0.0,
            "cpi_sum": 0.0,
            "free_plain": 0,
            "island_real": {},
        }
        for island in islands:
            s = island.stats
            row["population"] += sum(t.population for t in island.tiles)
            gdp = s.get("gdp", 0) or 0
            cpi = s.get("cpi", 0) or 0
            row["gdp"] += gdp
            if cpi:
                row["island_real"][str(island.id)] = gdp * 100.0 / cpi
            row["cpi_sum"] += cpi
            used = {(f.x, f.y) for f in island.facilities}
            row["free_plain"] += sum(
                1 for t in island.tiles if t.terrain == "plain" and (t.x, t.y) not in used
            )
        out.append(row)
    return out


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
