"""前注文を受けた造船所が、なぜ船を造れないかを見る記録だけの台本（台帳 W-389）。

契約の荷の船の測りの台本 carriage_probe.py（同じ場所に置く）をそのまま回し、造船所の記録を足す。計算は変えない。
使い方は carriage_probe.py と同じで、次の 3 つが増える。

    --seen on      trade.order_price_seen を入にする（作り終えていない注文の値段で採算を見る。試しの直し）
    --margin 0.1   trade.order_margin をその値にする（注文の値段を、造る費用にその割合を足した額より安くしない。試し）
    --finish on    trade.order_finish を入にする（作りかけの船は、造り終えて入る代金で材料を買うかを決める。試し）

出力 <名前>.yard.json: rows は、注文のある造船所と、注文がなくなってから 24 ターンまでの造船所の、ターンごとの記録
[ターン, 島, 造船所, 持ち主, 動いた割合（1000 分の 1）, 止まったわけ, 人, 要る人, 目標, 賃金, 島の平均賃金, 設備の具合,
 島の船の値段, 海運業の払う上限, 造る費用, 手元のお金, 原料ごとの [手元, 1 ターンに要る量, 島の値段, 市場の買いたい量, 約定, 売り],
 注文ごとの [量, 作れた量, 頼んだターン, 期日, 払われた額, 値段], 差し押さえ・閉鎖・止めたか]
"""

from __future__ import annotations

import json
import os
import sys

import carriage_probe as cp

from hakoniwa_core import facilities as fac
from hakoniwa_core import simulate, stock
from hakoniwa_core.economy import equipment, funds, is_seized, is_stopped, payer_of
from hakoniwa_core.trade import orders, ships

AFTER = 24
rows: list = []
last: dict[tuple[int, int], int] = {}  # (島, 造船所) → 最後に注文のあったターン


def look(world, game) -> None:
    defs, config = game.defs, game.config
    good, power = config.get("trade.ship_good"), config.get("power.good")
    for island in world.islands.values():
        if not island.has_economy:
            continue
        records = {m.good: m for m in island.markets}
        prices = island.economy.prices
        for f in island.facilities:
            if not orders.builds_ships(defs, config, f):
                continue
            mine = orders.orders_of(f)
            if mine:
                last[island.id, f.id] = world.turn
            elif world.turn - last.get((island.id, f.id), -(10**9)) > AFTER:
                continue
            e = f.economy
            needs = {}
            for g, qty in fac.recipe_of(defs, f)["inputs"].items():
                m = records.get(g)
                sold = [m.demand, m.volume, m.supply] if m is not None and g != power else [0, 0, 0]
                needs[g] = [stock.total(f.stock, g), qty, prices.get(g, 0), *sold]
            top = ships.most_to_pay(island, defs, config)
            rows.append([
                world.turn, island.id, f.id, f.owner, f.operating_rate, f.status, f.workers, e.get("wanted", 0), e.get("target"),
                e.get("wage", 0), island.economy.average_wage, round(equipment.condition(f), 3), prices.get(good, 0), top or 0,
                orders._cost(island, defs, config, f, world.turn), funds.available(island, payer_of(defs, config, f)), needs,
                [[o["qty"], o["built"], o["placed"], o["due"], o["paid"], o["price"]] for o in mine],
                [is_seized(f), "closing" in e, is_stopped(f)],
            ])


def main(argv: list[str]) -> int:
    seen, margin = cp.value_of(argv, "--seen", "off"), float(cp.value_of(argv, "--margin", "0"))
    finish = cp.value_of(argv, "--finish", "off")
    name = cp.value_of(argv, "--name", "")
    mine = ("--seen", "--margin", "--finish")
    rest = [a for i, a in enumerate(argv) if a not in mine and (i == 0 or argv[i - 1] not in mine)]
    held: dict = {}
    load, digest = simulate.load_game, simulate.world_digest

    def load_game(*args, **kwargs):
        game = load(*args, **kwargs)
        trade = game.config.raw["trade"]
        start = (trade["order_price_seen"], trade["order_margin"], trade["order_finish"])
        assert start == (False, 0.0, False), "直しが切の版で始める"
        trade["order_price_seen"], trade["order_margin"], trade["order_finish"] = seen == "on", margin, finish == "on"
        held["game"] = game
        return game

    def world_digest(world):
        look(world, held["game"])
        return digest(world) if world.turn % 20 == 0 else ""

    simulate.load_game, simulate.world_digest = load_game, world_digest
    cp.DIGEST_EVERY = 1  # 指紋は 20 ターンごとのまま、記録だけを毎ターン取る
    code = cp.main(rest)
    with open(f"{name}.yard.json", "w", encoding="utf-8") as fh:
        json.dump({"seen": seen, "margin": margin, "finish": finish, "rows": rows}, fh, ensure_ascii=False)
    return code if os.path.getsize(f"{name}.yard.json") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
