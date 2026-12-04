"""売れ行きの見込みの「買えなかった量」の直し（market.unmet_without_stockpile。PR #788）の切／入の測り。

切 = 直す前の動き、入 = 版の既定。台本が game.yaml の market.unmet_without_stockpile を切り替える
（版は同じ）。simulate を --gate --out つきで回し、毎ターン島ごとに数える:
- 食べ物（穀物・食品・魚・肉）の本当の買えなかった量（需要 − 国の倉庫の買い足しと燃料の備えの買いを
  除いた約定量。市場の段が island.scratch に残す量。切でも同じ物差しで数える）
- 記録の差（需要 − 約定量）がマイナスだった島×財×ターン
- 穀物・食品の生産の合計
- 最後の 50 ターンの平均の実質 GDP（GDP ÷ 物価指数を島ごとに足す）、最後のターンの人口・物価指数
  （島の平均）、最後のターンに売れ行きの見込みがマイナスの施設×財の数

    python unmet_probe.py --arm off|on --scenario plan --seed 1 --turns 500 --name us-on-full-plan-s1
"""

from __future__ import annotations

import json
import os
import sys

from hakoniwa_core import simulate
from hakoniwa_core.modules import market as mk

FOOD = ("grain", "food", "fish", "meat")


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
        "food_short": 0.0,
        "negative_records": 0,
        "grain_made": 0.0,
        "food_made": 0.0,
        "real_gdp": 0.0,
        "population": 0,
        "cpi_mean": 0.0,
        "negative_estimates": 0,
    }
    history: list[float] = []
    original_record = mk.Market._record

    def record(island, ctx, books_by_good, results, bought):
        value = original_record(island, ctx, books_by_good, results, bought)
        kept = island.scratch.get(mk.UNMET, {})
        for m in island.markets:
            raw = m.demand - m.volume
            if raw < 0:
                out["negative_records"] += 1
            if m.good in FOOD:
                demand, volume, true = kept.get(m.good, (None, None, raw))
                if (demand, volume) != (m.demand, m.volume):
                    true = raw
                out["food_short"] += max(0, true) / 1000
        return value

    mk.Market._record = staticmethod(record)
    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        game.config.raw["market"]["unmet_without_stockpile"] = arm == "on"
        run = game.engine.run_turn

        def run_turn(world):
            report = run(world)
            gdp = pop = cpi_sum = 0.0
            n = negative = 0
            for island in world.islands.values():
                if not island.has_economy:
                    continue
                s = island.stats
                out["grain_made"] += float(s.get("production.grain", 0) or 0)
                out["food_made"] += float(s.get("production.food", 0) or 0)
                cpi = float(s.get("cpi", 0) or 0)
                if cpi:
                    gdp += float(s.get("gdp", 0) or 0) * 100.0 / cpi
                    cpi_sum += cpi
                    n += 1
                pop += sum(t.population for t in island.tiles)
                for f in island.facilities:
                    negative += sum(1 for v in f.economy.get("expected", {}).values() if v < 0)
            history.append(gdp)
            out["real_gdp"] = sum(history[-50:]) / len(history[-50:])
            out["population"] = int(pop)
            out["cpi_mean"] = cpi_sum / n if n else 0.0
            out["negative_estimates"] = negative
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    with open(f"{name}.unmet.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh)
    print("simulate の戻り値", code, out)
    return 0 if os.path.exists(f"{name}.json") and os.path.exists(f"{name}.unmet.json") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
