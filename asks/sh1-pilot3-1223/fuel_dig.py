"""燃料切れで出られない船のわけを見る、記録だけの回し。

carriage_probe.py（契約を足す台本）をそのまま使い、板寄せと 2 巡目の買い足しの後に、空いているのに往復 2 ターン分の
燃料もない船のある島について、海運業のお金・借り入れ・止まっているか・売れ残りの言い値・ふだんの注文の約定を残す。
読むだけで、世界の計算は変えない（指紋は同じ種の carriage_probe.py の回しと同じ）。

    python fuel_dig.py --arm on --scenario plan --seed 1 --turns 500 --name sh1q-on-plan-s1

出力 <名前>.fuel.json: rows（出られない船が 0.05 隻以上ある島 × ターン）と、firms（12 ターンごとの、どの島の海運業も）。
"""

from __future__ import annotations

import json
import sys

import carriage_probe

from hakoniwa_core import ledger, stock
from hakoniwa_core.economy import (
    SEIZED,
    banks,
    companies,
    funds,
    in_receivership,
    is_self_supporting,
    is_stopped,
    owner_entity,
    payer_of,
)
from hakoniwa_core.economy.households import owners_spare
from hakoniwa_core.economy.start import next_payments
from hakoniwa_core.market import auction
from hakoniwa_core.modules.market import Market
from hakoniwa_core.state import OWNER_PRIVATE
from hakoniwa_core.trade import shipping_of, ships
from hakoniwa_core.units import QUANTITY_SCALE, to_basis

EVERY = 12
KEYS = (
    "t", "island", "regime", "fleet", "busy", "stuck", "state", "own", "cash", "free_cash", "wage_next", "workers",
    "debt", "loans", "next", "asked", "bought", "limit", "offer_cost", "most", "short_turns", "price_fuel",
    "price_coal", "wage", "ships_wanted", "treasury", "loss", "owner_can",
)


def main(argv: list[str]) -> int:
    name = carriage_probe.value_of(argv, "--name", "")
    out: dict = {"keys": KEYS, "rows": [], "firms": []}
    after = Market._fuel_reserves_after_clearing

    def owner_can(island, ctx, f) -> int:
        """持ち主が出せるお金（企業なら企業の預金、資産を持つ層なら暮らしの分を残した預金、国営は国庫）。"""
        number = companies.private_firm_of(island, f)
        if number is not None:
            return companies.spare(island, number)
        if f.owner == OWNER_PRIVATE:
            return owners_spare(island, ctx.defs, ctx.config)
        return ledger.money(island, ledger.GOV)

    def state_of(f) -> str:
        if not f.built:
            return "building"
        if "closing" in f.economy:
            return "closing"
        if in_receivership(f):
            return "receiver"
        if SEIZED in f.economy:
            return "seized"
        return "open"

    def look(island, ctx, books, results, official, persons, f, stuck) -> list:
        config = ctx.config
        payer = payer_of(ctx.defs, config, f)
        width = to_basis(config.get("market.band"))
        rate = island.scratch.get("freight_household", 0)
        asked = bought = limit = 0
        best = None  # 売れ残りのうち、1 隻 1 ターンの費用が一番安い言い値
        for good, per_ship in config.get("trade.ship_fuel").items():
            book, result = books.get(good), results.get(good)
            if per_ship <= 0 or book is None:
                continue
            for i, (order, party) in enumerate(book.buys):
                if party.facility is f and not party.fuel_reserve:  # ふだんの注文
                    asked += order.quantity / QUANTITY_SCALE / per_ship
                    limit = max(limit, per_ship * order.limit)
                    if result is not None and i < len(result.bought):
                        bought += result.bought[i] / QUANTITY_SCALE / per_ship
            (floor, top), _ = Market._limits(island, ctx, good, book, official, persons)
            low, _ = auction.band(island.economy.prices.get(good, 1), width)
            for i, (order, _) in enumerate(book.sells):
                if order.quantity <= (result.sold[i] if result is not None and i < len(result.sold) else 0):
                    continue
                ask = max(floor, low if order.limit is None else order.limit)
                cost = per_ship * ask * (1 + rate / 10000)
                if ask <= top and (best is None or cost < best):
                    best = cost
        wage = f.economy.get("wage", 0)
        prices = island.economy.prices
        return [
            ctx.turn, island.id, island.regime.get("economy", ""),
            round(ships.fleet(f) / QUANTITY_SCALE, 2), round(ships.busy(f) / QUANTITY_SCALE / config.get("trade.ship_capacity"), 2),
            round(stuck, 2), state_of(f), str(owner_entity(f)) if is_self_supporting(f) else "gov-direct",
            ledger.money(island, payer.entity) if payer.entity != ledger.GOV else -1, funds.available(island, payer),
            f.economy.get("wanted", 0) * wage, f.workers, banks.debt_service(island, payer.entity, ctx.turn),
            sum(banks.outstanding(island, x) for x in banks.loans_by_borrower(island, payer.entity)),
            next_payments(island, ctx.defs, config, f) if is_self_supporting(f) else 0,
            round(asked, 2), round(bought, 2), round(limit), None if best is None else round(best),
            round(ships.most_for_fuel(island, ctx.defs, config)), round(ships.fuel_short(config, f), 2),
            prices.get("fuel", 0), prices.get("coal", 0), island.economy.average_wage, f.economy.get("ships_wanted", 0),
            ledger.money(island, ledger.GOV), f.economy.get("loss_streak", 0), owner_can(island, ctx, f),
        ]


    def wrapped(self, island, ctx, books_by_good, results, rates, official, persons):
        after(self, island, ctx, books_by_good, results, rates, official, persons)
        f = shipping_of(island, ctx.config)
        if f is None:
            return
        free = ships.free(ctx.config, f)
        cap = ctx.config.get("trade.ship_capacity") * QUANTITY_SCALE
        stuck = max(0, free - ships.fuel_room(ctx.config, f, 2)) / cap if f.built else 0
        if stuck >= 0.05:
            out["rows"].append(look(island, ctx, books_by_good, results, official, persons, f, stuck))
        if ctx.turn % EVERY == 0:
            out["firms"].append(look(island, ctx, books_by_good, results, official, persons, f, stuck))

    Market._fuel_reserves_after_clearing = wrapped
    code = carriage_probe.main(argv)
    with open(f"{name}.fuel.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
