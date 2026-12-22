"""中央銀行が 1 回に作るお金と、物価の指数と、物価に合わせて決める値段の大きさの限り（OV-31）。"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core import ledger
from hakoniwa_core.economy import stats
from hakoniwa_core.economy.prices import add_missing_prices, initial_prices
from hakoniwa_core.market import auction
from hakoniwa_core.modules.bonds import Bonds
from hakoniwa_core.trade import food_merchant, merchant, swap
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.units import BASIS, MAX_NUMBER, MAX_PRICE
from tests.core.test_finance import context, island_of
from tests.core.test_finance import warmed as warmed  # noqa: F401  （試験の部品を使い回す）
from tests.core.test_trade import game as game  # noqa: F401

CURRENCY = 99  # 島の持っていない通貨
WIDTH = 500


@pytest.mark.parametrize("rate", [BASIS, 1_000_000 * BASIS])
def test_money_made_to_buy_a_currency_has_a_limit(warmed, rate):
    """介入・固定相場・受け身の買いで、1 つの通貨に払うために作るお金は MAX_NUMBER まで。"""

    def buys(intervention=0, peg=0, depth=0, room=None):
        island = copy.deepcopy(island_of(warmed, "market"))
        island.policy.fx_intervention = {str(CURRENCY): intervention} if intervention else {}
        island.policy.fx_peg = {str(CURRENCY): peg} if peg else {}
        book = fxrates.Book(depth=depth, reserve_room=room)
        if fxrates.intervention_orders(island, CURRENCY, book, rate, WIDTH) is None:
            fxrates.dealer_orders(island, CURRENCY, book, rate, WIDTH)
        orders = [order for order, _, _ in book.buys]
        return sum(o.quantity for o in orders), sum(o.quantity * o.limit for o in orders) // BASIS

    high = auction.band(rate, WIDTH)[1]
    for huge in ({"intervention": MAX_NUMBER}, {"peg": rate}, {"depth": 10**18}):
        assert MAX_NUMBER * 9 // 10 < buys(**huge)[1] <= MAX_NUMBER
    assert buys(depth=10**18, room=10**18)[1] <= MAX_NUMBER
    # ふつうの大きさの買いは、決めた量のまま
    assert buys(intervention=1_000_000) == (1_000_000, 1_000_000 * high // BASIS)
    assert buys(depth=1_000_000)[0] == 1_000_000
    assert buys(depth=1_000_000, room=300)[0] == 300
    assert buys(depth=1_000_000, room=0) == (0, 0)


def test_currency_lent_by_its_issuer_has_a_limit(game, warmed):
    """通貨を発行した国の中央銀行が、融通のために 1 ターンに作るお金は MAX_NUMBER まで。"""
    world = copy.deepcopy(warmed)
    issuer, borrower = island_of(world, "market"), island_of(world, "mixed")
    borrower.economy.gdp_history = issuer.economy.gdp_history = [10**9]
    share = game.config.get("fx.swap_issuer_share")
    assert swap.issuer_room(world, issuer, game.config) == pytest.approx(12 * 10**9 * share)

    borrower.economy.gdp_history = issuer.economy.gdp_history = [10**20]
    assert swap.issuer_room(world, issuer, game.config) == MAX_NUMBER
    limits = swap.LendingLimits(world, game.config)
    assert swap.available(world, game.config, borrower.id, issuer.id, limits=limits) == MAX_NUMBER
    issuer.economy.gdp_history = []  # 発行した国に GDP の記録がまだない
    assert swap.issuer_room(world, issuer, game.config) is None
    assert swap.available(world, game.config, borrower.id, issuer.id) == MAX_NUMBER


def test_bonds_issued_for_the_next_turn_have_a_limit(game, warmed):
    """次のターンの支払いの見込みで自動で出す国債は、1 回に MAX_NUMBER まで（売れ残りは中央銀行が
    お金を作って引き受けるため）。"""
    world = copy.deepcopy(warmed)
    island = island_of(world, "market")
    island.policy.bond_unsold = "underwrite"
    island.policy.cb_independent = False
    ctx = context(game, world)

    def raised(spending):
        before = ledger.money(island, ledger.GOV)
        need = Bonds.treasury_need(island, ctx, {"budget": spending})
        Bonds().top_up(island, ctx, {"budget": spending})
        return ledger.money(island, ledger.GOV) - before, need - before

    got, need = raised(10**9)
    assert got == need > 0  # ふつうの大きさの見込みには、足りない分の全部を出す
    got, need = raised(10**18)
    assert need > got == MAX_NUMBER


def test_price_index_has_a_limit(game, warmed):
    """物価の指数は前のターンの指数に掛けて続くので、建国のときの MAX_PRICE 倍から MAX_PRICE 分の 1
    までに収める。"""
    economy = copy.deepcopy(island_of(warmed, "market")).economy
    goods = stats.basket(game.defs)

    def index(price, last=None):
        if last is not None:
            economy.cpi_history[-1] = last
        prices = dict.fromkeys(goods, price)
        return stats.update_cpi(economy, game.defs, game.config, prices, {}, prices)

    index(100)
    assert index(200, last=150.0) == pytest.approx(300)  # ふつうの大きさでは、値段と同じ割合で動く
    top, bottom = stats.BASE_CPI * MAX_PRICE, stats.BASE_CPI / MAX_PRICE
    assert index(800, last=top / 2) == index(1600) == top
    assert index(800) == pytest.approx(top / 2)  # 限りの所からも、下がる分は動く
    assert index(200, last=bottom * 2) == index(100) == bottom
    assert index(200) == pytest.approx(bottom * 2, abs=0)


def test_prices_that_follow_the_index_have_a_limit(game, warmed):
    """初めの値段に物価を掛けて決める値段（海外の商人の売り値と買い値、新しい財の値段）は、1 単位
    MAX_PRICE までにする。"""
    world = copy.deepcopy(warmed)
    island = island_of(world, "market")
    turn = world.turn + 1
    config, defs = game.config, game.defs

    def prices(cpi):
        island.economy.cpi_history[-1] = cpi
        sells = merchant.offers(island, defs, config, turn)
        buys = merchant.bids(island, defs, config, turn)
        return [price for _, _, price in [*sells, *buys]]

    usual, double = prices(100.0), prices(200.0)
    assert usual and all(p * 2 <= q <= p * 2 + 1 for p, q in zip(usual, double, strict=True))
    assert set(prices(1e15)) == {MAX_PRICE}
    food = food_merchant.state_of(island)  # 物がないときの海外の食料商人も同じ
    food.update({"active": True, "seen": {"unmet": 10**6}, "cpi": 1e15})
    good, _, price = food_merchant.offer(island, defs, config, 0)
    assert price == MAX_PRICE
    food["cpi"] = 1.0
    base = initial_prices(defs, config, island.resources)[good]
    factor = config.get("foreign_merchant.multiplier")
    assert food_merchant.offer(island, defs, config, 0)[2] == int(base * factor)
    island.economy.cpi_history[-1] = stats.BASE_CPI * MAX_PRICE
    del island.economy.prices[good]
    assert add_missing_prices(island, defs, config) == [good]
    assert island.economy.prices[good] == MAX_PRICE
