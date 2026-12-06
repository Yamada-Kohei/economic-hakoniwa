"""W-331（原料の不足が連なって店・工場が一度に止まり失業が跳ねる波）の中身を見る（pool-chain-1206）。
数えるだけで、版はパッチ無し（台本が config の raw の firms.pool_equity.enabled を書き換える）。

    python pc_probe.py --arm off|on --scenario small --seed 2 --turns 500 --name pc-on-small-s2

石炭 → 鋼鉄 → 消費財 の連なりについて、毎ターン（200 ターン目まではは 5 ターンごと）島ごとに
市場の記録（値段・量・注文・売り・買い手と売り手の別・値段の種類）と、鉱山・製鉄所・消費財工場・火力発電所・
林業場の施設ごとの作り方・操業目標・稼働率・止まったわけ・雇い・在庫・売れ行きの見込みを残す。
"""

from __future__ import annotations

import json
import os
import sys

from hakoniwa_core import simulate, stock

GOODS = ("coal", "iron_ore", "steel", "wood", "consumer_goods", "electricity")
KINDS = ("mine", "steel_mill", "consumer_goods_factory", "thermal_power_plant", "lumber_camp")
DENSE_FROM = 200
ARMS = {"off": False, "on": True}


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

    def load_game(path=None):
        game = original(path)
        game.config.raw["firms"]["pool_equity"]["enabled"] = ARMS[arm]
        run = game.engine.run_turn

        def run_turn(world):
            report = run(world)
            t = world.turn
            if t < DENSE_FROM and t % 5:
                return report
            for island in world.islands.values():
                if not island.has_economy:
                    continue
                markets = {}
                for rec in island.markets:
                    if rec.good in GOODS:
                        markets[rec.good] = [rec.price, rec.volume, rec.demand, rec.supply, rec.kind,
                                             dict(rec.buyers), dict(rec.sellers)]
                facs = []
                for f in island.facilities:
                    if f.kind not in KINDS or not f.built:
                        continue
                    held = {g: stock.total(f.stock, g) for g in GOODS}
                    held = {g: q for g, q in held.items() if q}
                    facs.append([f.id, f.kind, f.recipe, f.owner, f.economy.get("target"), f.operating_rate,
                                 f.status, f.workers, held, dict(f.economy.get("expected", {})),
                                 f.economy.get("sales", {})])
                wh = {g: stock.total(island.warehouse, g) for g in GOODS}
                wh = {g: q for g, q in wh.items() if q}
                s = island.stats
                rows.append({
                    "turn": t, "island": island.id,
                    "u": s.get("unemployment"), "emp": s.get("employed"), "labor": s.get("labor"),
                    "gdp": s.get("gdp"), "cpi": s.get("cpi"),
                    "imp": {g: s.get(f"import.{g}") for g in GOODS if s.get(f"import.{g}")},
                    "markets": markets, "facs": facs, "warehouse": wh,
                })
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    with open(f"{name}.dflt.json", "w", encoding="utf-8") as fh:
        json.dump({"arm": arm, "args": rest, "rows": rows}, fh, default=str)
    return 0 if os.path.exists(f"{name}.json") else (code or 1)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
