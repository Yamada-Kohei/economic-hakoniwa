"""二国間契約の不足分の国内での買い（FX-24。2026-11-12）。

指値は値幅の上端（国内の値段が契約の値段より高くても、売りがあれば損を出して買う。11-10 から
11-12 は契約の値段までで、売りが余っていても買えなかった）。
"""

from __future__ import annotations

from hakoniwa_core import ledger, stock, trade
from hakoniwa_core.economy import Payer, funds
from hakoniwa_core.market.auction import Order
from hakoniwa_core.modules.fiscal import Budget
from hakoniwa_core.modules.market import (
    GROUP_CONTRACT,
    GROUP_HOUSEHOLD,
    HOUSEHOLD,
    HOUSEHOLD_ORDERS,
    MERCHANT,
    Book,
    Market,
    Party,
    _by_group,
)
from hakoniwa_core.trade import tenders, traders
from hakoniwa_core.units import money_of
from tests.core.test_recession_round1 import context
from tests.core.test_rules import game as game  # noqa: F401
from tests.core.test_warehouse_standing import island_for


def _contract(island, price, qty=1000, currency=None, **kw):
    return {
        "side": "sell",
        "active": True,
        "good": "coal",
        "qty": qty,
        "price": price,
        "currency": island.id if currency is None else currency,
        **kw,
    }


def _book(*asks, buys=()):
    """売りの指値と量の組（と、ほかの買い手の量と指値の組）から、財の注文の板を作る。"""
    book = Book()
    for limit, qty in asks:
        book.sells.append((Order(qty, limit), Party(MERCHANT, MERCHANT, Payer(ledger.CB))))
    for qty, limit in buys:
        book.buys.append((Order(qty, limit), Party(HOUSEHOLD, "hh:general", Payer(ledger.CB))))
    return book


def _contract_orders(books, payer):
    return [(o.quantity, o.limit) for o, p in books["coal"].buys if p.payer == payer]


def test_plan_caps_at_the_band_top_whatever_the_contract_price(game):
    island = island_for(game)
    island.economy.prices["coal"] = 10000
    stock.add(island.warehouse, "coal", 500, 0, game.defs.goods)
    trade.island_state(island)["contracts"] = [
        _contract(island, 100),
        _contract(island, 300),
        _contract(island, 999, active=False),
        _contract(island, 999, side="buy"),
    ]
    # 2 つの売りの契約の量から倉庫の分を引いた量を、今の値段の値幅の上端（+10%）まで
    assert traders.contract_supply_plan(island, context(game).config) == {"coal": (1500, 11000)}


def test_contract_buys_when_the_home_price_is_above_the_contract_price(game):
    """掲示板 #31: 国内の値段が契約の値段を少し上回ると、売りが余っていても買えなかった。"""
    island = island_for(game)
    island.economy.prices["coal"] = 10000
    trade.island_state(island)["since"] = 1  # 貿易の仕組みを置き終えた島
    trade.island_state(island)["contracts"] = [_contract(island, 9000, qty=2000)]
    Budget().run_island(island, context(game))
    payer = Payer(ledger.GOV, traders.CONTRACT_SUPPLY)
    # 取り置きは上限（値幅の上端）で見積もる
    assert funds.fiscal_state(island)["reserved"][traders.CONTRACT_SUPPLY] == money_of(11000, 2000)
    books = {"coal": _book((10100, 5000))}
    Market()._contract_orders(island, context(game), books)
    assert _contract_orders(books, payer) == [(2000, 11000)]
    assert not any(e.kind == "contract_supply_short" for e in island.log)


def test_goods_aid_is_bought_at_home_again(game):
    """物の援助（値段 0 の契約）も、倉庫に足りない分を国内で買う（11-10 から 11-12 は指値 0 で
    買えなかった）。"""
    island = island_for(game)
    island.economy.prices["coal"] = 10000
    trade.island_state(island)["since"] = 1
    trade.island_state(island)["contracts"] = [_contract(island, 0, aid=True)]
    Budget().run_island(island, context(game))
    books = {"coal": _book((10000, 5000))}
    Market()._contract_orders(island, context(game), books)
    assert _contract_orders(books, Payer(ledger.GOV, traders.CONTRACT_SUPPLY)) == [(1000, 11000)]


def test_contract_orders_leave_due_penalties_reserved(game):
    island = island_for(game)
    island.economy.prices.update(coal=10000, iron_ore=10000)
    state = trade.island_state(island)
    state["since"] = 1
    state["contracts"] = [_contract(island, 9000), _contract(island, 9000, good="iron_ore")]
    state[tenders.DUE] = 4000
    cash = 15000
    ledger.pay(island, ledger.GOV, ledger.CB, ledger.money(island, ledger.GOV) - cash, "test")
    Budget().run_island(island, context(game))

    payer = Payer(ledger.GOV, traders.CONTRACT_SUPPLY)
    assert funds.available(island, payer) == cash
    books = {"coal": _book(), "iron_ore": _book()}
    Market()._contract_orders(island, context(game), books)

    for book in books.values():
        ((order, party),) = book.buys
        assert party.payer == payer and order.quantity == 500
    assert funds.available(island, payer) == 4000


def test_home_users_are_served_before_the_contract(game, monkeypatch):
    """W-309: 石炭の輸出契約の不足分が、国内の使い手より高い上端の指値と順位で先に石炭を取って
    いた。ほかの注文の板寄せの後で、売れ残りから買う。"""
    island = island_for(game)
    island.economy.prices["coal"] = 10000
    trade.island_state(island)["since"] = 1
    trade.island_state(island)["contracts"] = [_contract(island, 9000, qty=1000)]
    Budget().run_island(island, context(game))
    market = Market()
    books = {"coal": _book((10000, 1000), buys=((800, 10500),))}
    market._contract_orders(island, context(game), books)
    settled = []
    monkeypatch.setattr(
        Market, "_settle", lambda self, i, c, g, book, result, *a: settled.append(result) or {}
    )
    from hakoniwa_core.modules.market import CLEARING

    island.scratch[CLEARING] = (None, None)
    results = {}
    market._clear(island, context(game), "coal", books, {}, {}, results, {})
    result = results["coal"]
    assert result.bought == [800, 200]
    assert result.demand == 1800 and result.volume == 1000
    assert len(settled) == 2
    assert settled[1].price == result.price  # 上端でなく市場の値段で買う


def test_contract_buys_are_recorded_as_their_own_group(game, monkeypatch):
    """W-346: 国内の買い手の後に売れ残りから買う契約の分の注文は、市場の記録で「国の倉庫（輸出の
    契約の分）」の別になる。買えなかった分は、指値（値幅の上端）が市場の値段に届いていたので
    「品物が足りなかった量」。家計の注文の指値の範囲も記録に残る。"""
    island = island_for(game)
    island.economy.prices["coal"] = 10000
    trade.island_state(island)["since"] = 1
    trade.island_state(island)["contracts"] = [_contract(island, 9000, qty=1000)]
    Budget().run_island(island, context(game))
    market = Market()
    books = {"coal": _book((10000, 1000), buys=((800, 10500),))}
    market._contract_orders(island, context(game), books)
    monkeypatch.setattr(Market, "_settle", lambda self, *a: {})
    from hakoniwa_core.modules.market import CLEARING

    island.scratch[CLEARING] = (None, None)
    results = {}
    market._clear(island, context(game), "coal", books, {}, {}, results, {})
    result = results["coal"]
    groups = _by_group(game.config, books["coal"].buys, result.bought, result)
    assert groups == {GROUP_HOUSEHOLD: [800, 800, 0], GROUP_CONTRACT: [1000, 200, 800]}
    assert island.scratch[HOUSEHOLD_ORDERS]["coal"] == [0, 10500, 10500]
