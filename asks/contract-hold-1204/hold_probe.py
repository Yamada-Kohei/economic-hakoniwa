"""売りの二国間契約の分の取り分け（trade.contract_hold。掲示板 #31/35）の切／入の測り。

切 = 直す前の動き（取り分けない）、入 = 版の既定（取り分ける）。台本が game.yaml の
trade.contract_hold を切り替える（版は同じ）。simulate を --gate --out つきで回し、毎ターン島ごとに数える:
- 取り分けた量の合計と、取り分けが起きた島×ターン
- 「売る国の倉庫に品物が足りません」で契約が届かなかった回数と、その量
- 最後のターンの実質 GDP（GDP ÷ 物価指数）と人口

    python hold_probe.py --arm off|on --scenario plan --seed 1 --turns 500 --name ch-on-full-plan-s1
"""

from __future__ import annotations

import json
import os
import sys

from hakoniwa_core import simulate
from hakoniwa_core.trade import traders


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
        "hold_events": 0,
        "held": 0.0,
        "short_goods_events": 0,
        "short_goods": 0.0,
        "real_gdp": 0.0,
        "population": 0,
    }
    original_hold = traders.hold_for_contracts

    def hold_for_contracts(island, defs, config, turn):
        goods = traders.contract_needs(island)
        before = sum(traders.contract_held(island, g) for g in goods)
        original_hold(island, defs, config, turn)
        moved = sum(traders.contract_held(island, g) for g in goods) - before
        if moved > 0:
            out["hold_events"] += 1
            out["held"] += moved / 1000

    traders.hold_for_contracts = hold_for_contracts
    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        game.config.raw["trade"]["contract_hold"] = arm == "on"
        run = game.engine.run_turn

        def run_turn(world):
            report = run(world)
            gdp = pop = 0.0
            for island in world.islands.values():
                for e in island.log:
                    if e.kind == "contract_short" and e.args.get("reason") == "contract_short_goods":
                        if e.args.get("seller") == island.name:  # 両方の国に出るので売り手の側だけ
                            out["short_goods_events"] += 1
                            out["short_goods"] += float(e.args.get("missing", 0) or 0)
                if not island.has_economy:
                    continue
                s = island.stats
                cpi = float(s.get("cpi", 0) or 0)
                if cpi:
                    gdp += float(s.get("gdp", 0) or 0) * 100.0 / cpi
                pop += sum(t.population for t in island.tiles)
            out["real_gdp"], out["population"] = gdp, int(pop)
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    with open(f"{name}.hold.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh)
    print("simulate の戻り値", code, out)
    return 0 if os.path.exists(f"{name}.json") and os.path.exists(f"{name}.hold.json") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
