"""工事の資材の積算の見直しの直し（market.material_reprice_by_estimate。PR #776）の切／入の測り。

切 = 直す前の動き、入 = 版の既定。台本が game.yaml の market.material_reprice_by_estimate を切り替える
（版は同じ）。simulate を --gate --out つきで回し、毎ターン島ごとに数える:
- 積算の値段のままの指値の工事の資材の買い（Party.estimate）の注文量・買えた量・値段で買えなかった量
  （指値が約定価格より安く、約定のあった財）と、値段で買えなかった島×財×ターン
- 建材の生産の合計
- 最後の 50 ターンの平均の実質 GDP（GDP ÷ 物価指数を島ごとに足す）、最後のターンの人口・物価指数
  （島の平均）

    python reprice_probe.py --arm off|on --scenario plan --seed 1 --turns 500 --name re-on-full-plan-s1
"""

from __future__ import annotations

import json
import os
import sys

from hakoniwa_core import simulate
from hakoniwa_core.modules import market as mk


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
    out = {
        "arm": arm,
        "args": rest,
        "est_ordered": 0.0,
        "est_bought": 0.0,
        "blocked": 0.0,
        "blocked_turns": 0,
        "bm_made": 0.0,
        "real_gdp": 0.0,
        "population": 0,
        "cpi_mean": 0.0,
    }
    history: list[float] = []
    original_record = mk.Market._record

    def record(island, ctx, books_by_good, results, bought):
        for good, book in books_by_good.items():
            result = results.get(good)
            if result is None:
                continue
            blocked = 0
            for k, (order, party) in enumerate(book.buys):
                if party.kind not in mk.MATERIAL_BUYERS or not party.estimate:
                    continue
                got = result.bought[k] if k < len(result.bought) else 0
                out["est_ordered"] += order.quantity / 1000
                out["est_bought"] += got / 1000
                if (
                    got < order.quantity
                    and order.limit is not None
                    and order.limit < result.price
                    and result.volume > 0
                ):
                    blocked += order.quantity - got
            if blocked:
                out["blocked"] += blocked / 1000
                out["blocked_turns"] += 1
        return original_record(island, ctx, books_by_good, results, bought)

    mk.Market._record = staticmethod(record)
    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        game.config.raw["market"]["material_reprice_by_estimate"] = arm == "on"
        run = game.engine.run_turn

        def run_turn(world):
            report = run(world)
            gdp = pop = cpi_sum = 0.0
            n = 0
            for island in world.islands.values():
                if not island.has_economy:
                    continue
                s = island.stats
                out["bm_made"] += float(s.get("production.building_materials", 0) or 0)
                cpi = float(s.get("cpi", 0) or 0)
                if cpi:
                    gdp += float(s.get("gdp", 0) or 0) * 100.0 / cpi
                    cpi_sum += cpi
                    n += 1
                pop += sum(t.population for t in island.tiles)
            history.append(gdp)
            out["real_gdp"] = sum(history[-50:]) / len(history[-50:])
            out["population"] = int(pop)
            out["cpi_mean"] = cpi_sum / n if n else 0.0
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    with open(f"{name}.reprice.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh)
    print("simulate の戻り値", code, out)
    return 0 if os.path.exists(f"{name}.json") and os.path.exists(f"{name}.reprice.json") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
