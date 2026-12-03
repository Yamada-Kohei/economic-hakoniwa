"""契約で受け取った量の決まった買いへの差し引き（掲示板 #31/32）の切／入の測り。

切 = 直す前の動き（決まった買いへ充てた分を「市場に出す残り」から外さない）、入 = 直したあと。
台本が、決まった買いの段（Market._standing_orders）の前後で trade.to_market を控え、切では
段のあとに元へ戻す（直す前と同じ計算）。simulate を --gate --out つきで回し、毎ターン島ごとに数える:
- 差し引きが起きた島×品×ターン（決まった買いの last.offset がある）と、充てた量の合計
- 同じ品で、前のターンと同じ受け取り量をまた充てた島×品×ターン（繰り返し）
- 最後のターンの実質 GDP（GDP ÷ 物価指数）と人口

    python standing_probe.py --arm off|on --scenario plan --seed 1 --turns 500 --name sp-on-plan-s1
"""

from __future__ import annotations

import json
import os
import sys

from hakoniwa_core import simulate, trade
from hakoniwa_core.economy import standing
from hakoniwa_core.modules.market import Market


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
        "offset_events": 0,
        "applied": 0.0,
        "repeat_events": 0,
        "real_gdp": 0.0,
        "population": 0,
    }
    last_received: dict[tuple[int, str], int] = {}
    original_standing = Market._standing_orders

    def standing_orders(self, island, ctx, *args, **kwargs):
        before = dict(trade.to_market(island))
        original_standing(self, island, ctx, *args, **kwargs)
        for good, item in sorted(standing.settings(island).items()):
            off = (item.get("last") or {}).get("offset")
            key = (island.id, good)
            if off and off.get("applied", 0) > 0:
                out["offset_events"] += 1
                out["applied"] += off["applied"] / 1000
                if last_received.get(key) == off["received"]:
                    out["repeat_events"] += 1
                last_received[key] = off["received"]
            elif key in last_received:
                del last_received[key]
        if arm == "off":  # 直す前: 充てた分を残りから外さない
            state = trade.island_state(island)
            if before:
                state[trade.TO_MARKET] = before
            else:
                state.pop(trade.TO_MARKET, None)

    Market._standing_orders = standing_orders
    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        run = game.engine.run_turn

        def run_turn(world):
            report = run(world)
            gdp = pop = 0.0
            for island in world.islands.values():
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
    with open(f"{name}.standing.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh)
    print("simulate の戻り値", code, out)
    return 0 if os.path.exists(f"{name}.json") and os.path.exists(f"{name}.standing.json") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
