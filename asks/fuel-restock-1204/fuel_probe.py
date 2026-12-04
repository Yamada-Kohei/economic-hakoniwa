"""火力発電所の燃料の買い足しを板寄せの後に回す直し（power.fuel_restock_after_clearing）の切／入の測り。

切 = 直す前の動き（前のターンの値段を指値にふだんの板寄せの中で買い足す）、入 = 版の既定（板寄せの後の
2巡目に、売れ残りからこのターンの約定価格まで）。台本が game.yaml の値を切り替える（版は同じ）。
simulate を --gate --out つきで回し、毎ターン数える:
- 動いている火力発電所の燃料の在庫の月数（在庫 ÷ 使う見込み）の平均と、1.5 か月分を切った発電所×ターン
- 燃料の買い足しの注文量・買えた量
- 燃料不足と採算割れで止まった（稼働 0 の）火力発電所×ターンと、わけごとの発電所×ターン（動いていても）
- 電力不足（power.shortage）の島×ターンの合計
- 最後の 50 ターンの平均の実質 GDP（GDP ÷ 物価指数を島ごとに足す）、最後のターンの人口・物価指数（島の平均）

    python fuel_probe.py --arm off|on --scenario plan --seed 1 --turns 500 --name fr-on-full-plan-s1
"""

from __future__ import annotations

import json
import os
import sys

from hakoniwa_core import facilities as fac
from hakoniwa_core import simulate, stock, stops
from hakoniwa_core.economy import power_fuel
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
        "plant_turns": 0,
        "months_sum": 0.0,
        "low_turns": 0,
        "reserve_ordered": 0.0,
        "reserve_bought": 0.0,
        "fuel_stops": 0,
        "price_stops": 0,
        "stop_kinds": {},
        "power_shortage": 0.0,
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
            for k, (order, party) in enumerate(book.buys):
                if not party.fuel_reserve:
                    continue
                got = result.bought[k] if k < len(result.bought) else 0
                out["reserve_ordered"] += order.quantity / 1000
                out["reserve_bought"] += got / 1000
        return original_record(island, ctx, books_by_good, results, bought)

    mk.Market._record = staticmethod(record)
    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        game.config.raw["power"]["fuel_restock_after_clearing"] = arm == "on"
        defs = game.defs
        run = game.engine.run_turn

        def run_turn(world):
            report = run(world)
            gdp = pop = cpi_sum = 0.0
            n = 0
            for island in world.islands.values():
                if not island.has_economy:
                    continue
                s = island.stats
                for f in island.facilities:
                    if not f.built or not power_fuel.is_thermal(defs, f):
                        continue
                    if f.status:
                        kinds = out["stop_kinds"]
                        kinds[str(f.status)] = kinds.get(str(f.status), 0) + 1
                    stopped = f.operating_rate <= 0  # 在庫で動いている間は数えない
                    if stopped and f.status == stops.POWER_PRICE:
                        out["price_stops"] += 1
                    elif stopped and str(f.status).split(":")[0] in (stops.INPUT, stops.INPUT_PRICE, stops.FUNDS):
                        out["fuel_stops"] += 1  # 燃料の品切れ・割高・資金不足
                    plan = f.economy.get("input_plan", 0)
                    if plan <= 0:
                        continue
                    inputs = fac.recipe_of(defs, f)["inputs"]
                    for good in power_fuel.fuel_goods(defs, f):
                        expected = fac.scale(inputs[good], plan)
                        if expected <= 0:
                            continue
                        months = stock.total(f.stock, good) / expected
                        out["plant_turns"] += 1
                        out["months_sum"] += months
                        if months < 1.5:
                            out["low_turns"] += 1
                out["power_shortage"] += float(s.get("power.shortage", 0) or 0)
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
    with open(f"{name}.fuel.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh)
    print("simulate の戻り値", code, out)
    return 0 if os.path.exists(f"{name}.json") and os.path.exists(f"{name}.fuel.json") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
