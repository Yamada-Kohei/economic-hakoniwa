"""傷みやすい荷を船の上で傷ませない直し（trade.transit_aging）の切／入の測り。

切 = 直す前の動き（transit_aging 1。船の上も倉庫と同じに傷む）、入 = 0（船の上では傷まない）。
台本が game.yaml の trade.transit_aging を切り替える（版は同じ）。simulate を --gate --out つきで回し、
毎ターン島ごとに数える:
- 傷んで捨てた量（財ごと。施設・国の倉庫・商社の在庫の合計。goods_spoiled の行）
- 船で着いた傷みやすい荷の量（cargo_arrived のうち持ち越しのある財）
- 最後のターンの実質 GDP（GDP ÷ 物価指数）と人口

    python aging_probe.py --arm off|on --scenario plan --seed 1 --turns 500 --name ta-on-full-plan-s1
"""

from __future__ import annotations

import json
import os
import sys

from hakoniwa_core import simulate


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
        "spoiled": {},
        "arrived_perishable": 0.0,
        "real_gdp": 0.0,
        "population": 0,
    }
    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        game.config.raw["trade"]["transit_aging"] = 0 if arm == "on" else 1
        perishable = {g for g, d in game.defs.goods.items() if d.get("shelf_life")}
        run = game.engine.run_turn

        def run_turn(world):
            report = run(world)
            gdp = pop = 0.0
            for island in world.islands.values():
                for e in island.log:
                    good = e.args.get("good")
                    if e.kind == "goods_spoiled":
                        sp = out["spoiled"]
                        sp[good] = sp.get(good, 0.0) + float(e.args.get("amount", 0) or 0)
                    elif e.kind == "cargo_arrived" and good in perishable:
                        out["arrived_perishable"] += float(e.args.get("amount", 0) or 0)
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
    with open(f"{name}.aging.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh)
    print("simulate の戻り値", code, out)
    return 0 if os.path.exists(f"{name}.json") and os.path.exists(f"{name}.aging.json") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
