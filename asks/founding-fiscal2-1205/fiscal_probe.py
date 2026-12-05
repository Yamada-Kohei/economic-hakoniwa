"""建国の初めの設定の比べ（founding-fiscal2-1205）。命令なし（none）か標準の計画（plan）の世界を短く回し、
初めの 3 年の失業・物価・財政・食べ物を数える。腕は start_island.yaml と game.yaml の founding を実行時に
書き換えて作る（ファイルは書き換えない）。

腕:
- base: 今のまま
- fuel: 島の炭鉱が燃料を作る発電所は燃料を 1 か月分だけ持つ（founding.power_fuel_turns_local = 1。パッチが要る）
- quarry: fuel ＋ 石切り場は石材の使い手がいるときだけ置く（fit: inputs）
- fish: quarry ＋ 漁港を農場の後にし、食べ物の残りがあるときだけ置く（fit: food）
- goods1: fish ＋ 消費財工場を 1 つ
- c10i12u30 など: 建国の消費税・所得税・失業手当の組（c 消費税 %・i 所得税 %・u 失業手当の平均賃金の %）

    python founding_probe.py --arm base --scenario none --seed 1 --turns 60 --name fs-base-none-s1
"""

from __future__ import annotations

import json
import os
import sys
from statistics import mean

from hakoniwa_core import simulate

FISCAL = {
    "c10i12u30": {"consumption_tax": 0.10, "income_tax": 0.12, "unemployment_benefit": 0.3},
    "c10i15u30": {"consumption_tax": 0.10, "income_tax": 0.15, "unemployment_benefit": 0.3},
    "c10i15u40": {"consumption_tax": 0.10, "income_tax": 0.15, "unemployment_benefit": 0.4},
    "c15i15u20": {"consumption_tax": 0.15, "income_tax": 0.15, "unemployment_benefit": 0.2},
}
ARMS = ("base", "fuel", "quarry", "fish", "goods1", *FISCAL)


def _plain(value):
    if isinstance(value, dict) or hasattr(value, "items"):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


def layout(start, arm: str):
    start = _plain(start)
    items = start["facilities"]
    for item in items:
        if item["kind"] == "quarry" and arm in ("quarry", "fish", "goods1"):
            item["fit"] = "inputs"
            item.setdefault("max", 1)
        if item["kind"] == "consumer_goods_factory" and arm == "goods1":
            item["count"] = 1
    if arm in ("fish", "goods1"):
        port = [i for i in items if i["kind"] == "fishing_port"]
        rest = [i for i in items if i["kind"] != "fishing_port"]
        at = max((n for n, i in enumerate(rest) if i["kind"] == "farm"), default=-1) + 1
        for p in port:
            rest.insert(at, dict(p, fit="food", max=1))
        items = rest
    start["facilities"] = items
    return start


def patch(game, arm: str) -> None:
    if arm == "base":
        return
    if arm in FISCAL:
        game.config.raw["fiscal"].update(FISCAL[arm])
        return
    from hakoniwa_core import founding

    game.config.raw["founding"]["power_fuel_turns_local"] = 1
    original = founding.start_of
    cache = {}

    def start_of(defs, regime):
        start = original(defs, regime)
        key = id(start)
        if key not in cache:
            cache[key] = layout(start, arm)
        return cache[key]

    founding.start_of = start_of


def main(argv: list[str]) -> int:
    arm = argv[argv.index("--arm") + 1]
    name = argv[argv.index("--name") + 1]
    assert arm in ARMS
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
    rows: dict[str, list] = {}
    founded: dict[str, dict] = {}

    def load_game(path=None):
        game = original(path)
        patch(game, arm)
        run = game.engine.run_turn

        def run_turn(world):
            report = run(world)
            for island in world.islands.values():
                if not island.has_economy:
                    continue
                key = str(island.id)
                if key not in founded:
                    founded[key] = {
                        "regime": island.regime.get("economy", "?"),
                        "facilities": sorted(f.kind for f in island.facilities if f.built),
                    }
                s = island.stats
                short = island.economy.ext.get("shortage", {}) or {}
                rows.setdefault(key, []).append(
                    [
                        world.turn,
                        s.get("unemployment", 0) or 0,
                        s.get("cpi", 0) or 0,
                        s.get("gdp", 0) or 0,
                        s.get("net_public_debt", 0) or 0,
                        s.get("population.starved", 0) or 0,
                        sum(1 for g in short if "food" in island_goods(world, g)),
                        sum(t.population for t in island.tiles),
                    ]
                )
            return report

        def island_goods(world, good):
            return game.defs.goods.get(good, {})

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    out = {"arm": arm, "args": rest, "founded": founded, "rows": rows,
           "cols": ["turn", "unemployment", "cpi", "gdp", "net_public_debt", "starved", "food_short", "population"]}
    with open(f"{name}.found.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh)
    return 0 if os.path.exists(f"{name}.json") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
