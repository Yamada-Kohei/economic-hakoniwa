"""W-297: 民営の消費財工場の指値と家計の指値が数ターンすれ違う場面。"""

from __future__ import annotations

import pytest

from hakoniwa_core import stock
from hakoniwa_core.economy import GENERAL, freight, funds, household
from hakoniwa_core.economy.prices import unit_floor
from hakoniwa_core.market import auction
from hakoniwa_core.modules.market import ASK_MARKDOWN, CLEARANCE, CLEARING, Market
from hakoniwa_core.state import ACCOUNTING_SELF, ACCOUNTING_TREASURY, OWNER_PRIVATE, WorldState
from hakoniwa_core.units import BASIS, QUANTITY_SCALE, to_basis
from tests.core.test_finance import context
from tests.core.test_rules import add, home, make_island, with_economy
from tests.core.test_rules import game as game  # noqa: F401  （試験の部品を使い回す）

GOOD = "consumer_goods"
Q = QUANTITY_SCALE


def _factory(game, regime="market", accounting=ACCOUNTING_SELF):
    island = make_island(game)
    island.regime["economy"] = regime
    home(game, island, 5, 6, 6000)
    factory = add(
        island, "consumer_goods_factory", 10, 13, owner=OWNER_PRIVATE, accounting=accounting
    )
    with_economy(game, island)
    factory.accounting = accounting
    factory.economy["target"] = 200
    factory.economy["expected"] = {GOOD: 20 * Q}
    factory.economy[CLEARANCE] = {GOOD: {"turns": 2, "steps": 0}}
    world = WorldState(seed=1, turn=0, islands={island.id: island})
    return world, island, factory


def _floors(game, island, factory, rate):
    args = (
        game.defs,
        game.config,
        factory,
        GOOD,
        island.economy.prices,
        factory.economy["wage"],
        rate,
    )
    return unit_floor(*args), unit_floor(*args, include_wear=False)


def _market(game, world, island, factory, bid, rate=0):
    """生産・家計の予算を固定し、注文・板寄せ・精算・値段の更新は実際の市場の処理で回す。"""
    ctx = context(game, world, "market")
    island.scratch.clear()
    island.markets.clear()
    factory.stock = {GOOD: [[world.turn, 3 * Q]]}
    market = Market()
    books = {}
    market._facility_orders(island, ctx, books, {factory.id: rate})
    book = books[GOOD]
    order = next(o for o, p in book.sells if not p.clearance)
    market._household_buy(island, books, GOOD, 2 * Q, bid, 0, 0, GENERAL, 8)
    assert len(book.buys) == 1 and book.buys[0][0].quantity == 2 * Q
    island.scratch[CLEARING] = (
        market._transport_entity(island, ctx),
        freight.Routes(island, game.defs),
    )
    results = {}
    market._clear(island, ctx, GOOD, books, {}, {GENERAL: 6000}, results, {})
    for _, buyer in book.buys:
        funds.release(island, buyer.payer, buyer.reserved)
    market._record(island, ctx, {GOOD: book}, results, {})
    market._update_prices(island, ctx, {GOOD: book}, results)
    world.turn += 1
    return order, island.markets[0], [o for o, p in book.sells if p.clearance]


@pytest.mark.parametrize("enabled", [False, True])
def test_consumer_goods_trade_after_two_unsold_turns_and_restore_on_sales(
    game, monkeypatch, enabled
):
    monkeypatch.setitem(game.config.get("market"), "ask_to_variable_cost", enabled)
    world, island, factory = _factory(game)
    full, variable = _floors(game, island, factory, 0)
    bid = (full + variable) // 2
    assert 0 < variable < bid < full
    island.economy.prices[GOOD] = bid
    island.accounts[household(GENERAL)] = bid * 100
    factory.economy["ask"][GOOD] = full

    for _ in range(2):
        order, record, outlet = _market(game, world, island, factory, bid)
        assert order.limit > bid and record.demand == 2 * Q and record.supply == 3 * Q
        assert record.volume == 0 and not outlet
        assert CLEARANCE not in factory.economy
    before = order.limit
    order, record, _ = _market(game, world, island, factory, bid)
    if enabled:
        width = to_basis(game.config.get("market.band"))
        assert order.limit == max(variable, auction.band(before, width)[0])
        assert record.volume == 2 * Q and record.price >= variable
        assert ASK_MARKDOWN not in factory.economy
        order, _, _ = _market(game, world, island, factory, bid)
        assert order.limit > bid  # 半分以上売れた次の月は通常の指値に戻す
    else:
        assert order.limit > bid and record.volume == 0
        assert ASK_MARKDOWN not in factory.economy


def test_markdown_does_not_sell_below_variable_cost_even_with_freight(game, monkeypatch):
    """値下げは運賃を払った後に変動費を割らない。持ちすぎの値引き（MK-41、2 回目の板寄せ）は
    作ってしまった物の処分なので、変動費の clearance_floor 倍まで下げてよい（ここでは切る）。"""
    settings = game.config.get("market")
    monkeypatch.setitem(settings, "ask_to_variable_cost", True)
    monkeypatch.setitem(settings, "clearance_ratio", 0)
    world, island, factory = _factory(game)
    rate = 700
    full, variable = _floors(game, island, factory, rate)
    gross = -(-variable * BASIS // (BASIS - rate))
    island.economy.prices[GOOD] = gross // 2
    island.accounts[household(GENERAL)] = gross * 100
    factory.economy["ask"][GOOD] = full
    factory.economy["expected"][GOOD] = Q // 4  # MK-41 が発動する在庫を毎月出す

    for _ in range(6):
        order, record, outlet = _market(game, world, island, factory, gross - 1, rate)
        assert order.limit >= gross and record.volume == 0
    assert factory.economy[ASK_MARKDOWN][GOOD]["ask"] == variable
    order, record, _ = _market(game, world, island, factory, gross, rate)
    assert order.limit == gross and record.price == gross and record.volume == 2 * Q


@pytest.mark.parametrize("case", ["planned", "treasury", "cap", "floor"])
def test_controls_and_treasury_keep_the_legacy_ask(game, monkeypatch, case):
    world, island, factory = _factory(
        game,
        "planned" if case == "planned" else "mixed",
        ACCOUNTING_TREASURY if case == "treasury" else ACCOUNTING_SELF,
    )
    if case == "cap":
        island.policy.price_cap[GOOD] = island.economy.prices[GOOD]
    if case == "floor":
        island.policy.price_floor[GOOD] = island.economy.prices[GOOD]
    if case == "planned":
        island.ext.setdefault("plan", {})["prices"] = {GOOD: island.economy.prices[GOOD]}
    factory.economy[ASK_MARKDOWN] = {GOOD: {"turn": 0, "ask": 1}}
    stock.add(factory.stock, GOOD, 3 * Q, world.turn, game.defs.goods)

    def order(enabled):
        monkeypatch.setitem(game.config.get("market"), "ask_to_variable_cost", enabled)
        books = {}
        Market()._facility_orders(island, context(game, world), books, {})
        return next(o for o, p in books[GOOD].sells if not p.clearance)

    assert order(False) == order(True)
