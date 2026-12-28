"""値札（希望価格）が買い手の払える値段より高くて 1 つも売れなかった売り手は、売れ残りがふだん持つ
在庫の内でも値札を下げる（MK-63、台帳 W-410。切り替え market.unsold_ask_falls、2026-12-28 から
既定で入）。下げる先は買えなかった買い手の一番高い指値で、ほかの売り手が売れたターンは約定した値段まで。

切のときは、値段のせいで売れ残った分を売れ行きの見込みに数え（減産しないため）、その見込みから決まる
在庫の目安の内なので値札も動かさない。2 つの決まりが重なって、買い手が残っているのに、1% 高いだけの
値札のまま何か月も 1 つも売れなかった（製油所の化学品、回収業者の鉄くず）。
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from hakoniwa_core.economy import GENERAL, freight, funds, household
from hakoniwa_core.economy.prices import unit_floor
from hakoniwa_core.market import auction
from hakoniwa_core.modules import market as market_mod
from hakoniwa_core.modules.market import CLEARANCE, CLEARING, Market
from hakoniwa_core.state import ACCOUNTING_SELF, OWNER_PRIVATE, WorldState
from hakoniwa_core.units import QUANTITY_SCALE, part, to_basis
from tests.core.test_finance import context
from tests.core.test_rules import add, home, make_island, with_economy
from tests.core.test_rules import game as game  # noqa: F401  （試験の部品を使い回す）

GOOD = "consumer_goods"
Q = QUANTITY_SCALE


def _factory(game, regime="market", accounting=ACCOUNTING_SELF):  # noqa: F811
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


def _floor(game, island, factory, rate):  # noqa: F811
    """工場の 1 単位の費用の下限。"""
    wage = factory.economy["wage"]
    return unit_floor(game.defs, game.config, factory, GOOD, island.economy.prices, wage, rate)


def _market(game, world, island, factory, bid, rate=0):  # noqa: F811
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


@pytest.fixture
def switch(game, monkeypatch):  # noqa: F811
    def turn(on: bool) -> None:
        monkeypatch.setitem(game.config.get("market"), "unsold_ask_falls", on)

    return turn


def _stand(game, ask_over_cost=1.5, bid_over_ask=0.99, rate=0):  # noqa: F811
    """値札が費用の下限の ask_over_cost 倍の消費財工場と、その bid_over_ask 倍まで払う家計。"""
    world, island, factory = _factory(game)
    cost = _floor(game, island, factory, rate)
    ask = round(cost * ask_over_cost)
    bid = round(ask * bid_over_ask)
    island.economy.prices[GOOD] = bid
    island.accounts[household(GENERAL)] = bid * 1000
    factory.economy["ask"][GOOD] = ask
    return world, island, factory, ask, bid


def test_switch_is_on_by_default(game):  # noqa: F811
    assert game.config.get("market")["unsold_ask_falls"] is True


@pytest.mark.parametrize("on", [False, True])
def test_a_tag_one_percent_too_high_comes_down_to_the_buyer(game, switch, on):  # noqa: F811
    switch(on)
    world, island, factory, ask, bid = _stand(game)
    order, record, _ = _market(game, world, island, factory, bid)
    assert order.limit == ask and record.volume == 0 and record.demand == 2 * Q
    assert factory.economy["sales"][GOOD] == [3 * Q, 0, 3 * Q]
    if not on:
        for _ in range(6):  # 半年たっても同じ値札のまま、1 つも売れない
            order, record, _ = _market(game, world, island, factory, bid)
            assert order.limit == ask and record.volume == 0
        return
    # 運賃（この工場は港まで 0.04% ほど）を引いた、買い手の指値
    assert bid * 0.999 < factory.economy["ask"][GOOD] <= bid
    order, record, _ = _market(game, world, island, factory, bid)
    assert record.volume == 2 * Q


def test_freight_is_left_out_of_the_tag(game, switch, monkeypatch):  # noqa: F811
    """運賃を足した売りの指値が、買い手の指値になる値札まで下げる。"""
    switch(True)
    rate = 700
    world, island, factory, ask, bid = _stand(game, bid_over_ask=1.05, rate=rate)
    rates = {factory.id: rate}
    monkeypatch.setattr(market_mod.freight_rates, "facility_rates", lambda *_: rates)
    order, record, _ = _market(game, world, island, factory, bid, rate)
    assert order.limit > bid and record.volume == 0
    assert factory.economy["ask"][GOOD] < ask
    order, record, _ = _market(game, world, island, factory, bid, rate)
    assert order.limit <= bid and record.volume == 2 * Q


def test_the_tag_falls_by_the_band_and_not_below_the_cost(game, switch):  # noqa: F811
    """1 ターンに下げるのは値幅まで。1 単位の費用の下限より下げない。"""
    switch(True)
    width = to_basis(game.config.get("market.band"))
    world, island, factory, ask, bid = _stand(game, bid_over_ask=0.92)
    island.economy.prices[GOOD] = ask  # 値幅の内
    _market(game, world, island, factory, bid)
    assert ask - part(ask, width) <= factory.economy["ask"][GOOD] < ask
    world, island, factory, ask, bid = _stand(game, ask_over_cost=1.0, bid_over_ask=0.97)
    for _ in range(3):
        _, record, _ = _market(game, world, island, factory, bid)
        assert record.volume == 0 and factory.economy["ask"][GOOD] >= ask


def test_a_seller_who_sold_something_keeps_the_tag(game, switch):  # noqa: F811
    """一部でも売れて、売れ残りがふだん持つ在庫の内なら、入でも値札は動かさない（W-186 回2）。"""
    switch(True)
    world, island, factory, ask, bid = _stand(game, bid_over_ask=1.01)
    _, record, _ = _market(game, world, island, factory, bid)
    assert record.volume == 2 * Q
    assert factory.economy["ask"][GOOD] == ask


def _two_sellers(game, dear=1.01, low_bid=0.92):  # noqa: F811
    """値札が違うだけの消費財工場 2 つ（安いほうの在庫は 1、高いほうは 3）と、2 段の指値の家計
    （安いほうの値札で 1、その low_bid 倍で 2 を買いたい）。
    返す物: (世界, 島, 高いほうの工場, 注文の板, 相場, 安い段の指値)。"""
    world, island, cheap, ask, _ = _stand(game)
    other = add(island, cheap.kind, 12, 13, owner=OWNER_PRIVATE, accounting=ACCOUNTING_SELF)
    other.economy = {k: dict(v) if isinstance(v, dict) else v for k, v in cheap.economy.items()}
    island.economy.prices[GOOD] = ask
    island.accounts[household(GENERAL)] = ask * 1000
    other.economy["ask"][GOOD] = round(ask * dear)
    cheap.stock, other.stock = {GOOD: [[0, Q]]}, {GOOD: [[0, 3 * Q]]}
    ctx, market, books = context(game, world, "market"), Market(), {}
    island.scratch.clear()
    market._facility_orders(island, ctx, books, {cheap.id: 0, other.id: 0})
    low = round(ask * low_bid)
    market._household_buy(island, books, GOOD, Q, ask, 0, 0, GENERAL, 8)
    market._household_buy(island, books, GOOD, 2 * Q, low, 0, 0, GENERAL, 8)
    return ctx, island, other, books, ask, low


def test_the_tag_stops_at_the_price_where_the_others_sold(game, switch):  # noqa: F811
    """ほかの売り手が売れたターンは、約定した値段まで下げる。残った安い段の買い手（家計の段の注文）の指値に
    合わせて、一度に相場を割らない（ネオンの見直し #9973）。"""
    switch(True)
    ctx, island, dear, books, price, low = _two_sellers(game)
    market, results = Market(), {}
    island.scratch[CLEARING] = (
        market._transport_entity(island, ctx),
        freight.Routes(island, game.defs),
    )
    market._clear(island, ctx, GOOD, books, {}, {GENERAL: 6000}, results, {})
    assert results[GOOD].volume == Q and results[GOOD].price == price
    before = dear.economy["ask"][GOOD]
    market._update_prices(island, ctx, books, results)
    assert dear.economy["sales"][GOOD] == [3 * Q, 0, 3 * Q]
    # 運賃（この工場は港まで 0.04% ほど）を引いた、約定した値段
    assert price * 0.999 < dear.economy["ask"][GOOD] <= price < before
    assert dear.economy["ask"][GOOD] > low


def test_a_quote_left_by_an_outlet_sale_is_not_a_traded_price(game, switch):  # noqa: F811
    """値引きの 2 回目の板寄せだけで売れたターンの値段は、売りと買いの間の気配なので、下げ先にしない
    （買えなかった買い手の一番高い指値まで下げる）。"""
    switch(True)
    ctx, island, dear, books, price, low = _two_sellers(game, dear=1.05)
    book = books[GOOD]
    book.buys[0] = (replace(book.buys[0][0], limit=low), book.buys[0][1])
    k = next(i for i, (_, p) in enumerate(book.sells) if p.facility is not dear)
    book.sells[k] = (book.sells[k][0], replace(book.sells[k][1], clearance=True))
    quote = (dear.economy["ask"][GOOD] + low) // 2
    floor, top = auction.band(price, to_basis(game.config.get("market.band")))
    sold = [Q if i == k else 0 for i in range(len(book.sells))]
    result = auction.Result(quote, Q, 3 * Q, 4 * Q, floor, top, [Q, 0], sold)
    Market()._update_prices(island, ctx, books, {GOOD: result})
    ask = round(price * 1.05)
    width = to_basis(game.config.get("market.band"))
    assert dear.economy["ask"][GOOD] == max(ask - part(ask, width), floor) < quote


def test_a_very_low_tag_still_comes_down(game, switch, monkeypatch):  # noqa: F811
    """値幅が 1 に満たないごく安い値札でも、1 は下げる（値上げの 1 段と同じ）。"""
    switch(True)
    monkeypatch.setattr(market_mod, "subsidized_floor", lambda *_, **__: 1)
    ctx, island, dear, books, _, _ = _two_sellers(game)
    book = books[GOOD]
    island.economy.prices[GOOD] = 5
    dear.economy["ask"][GOOD] = 5
    book.sells = [(replace(o, limit=5), p) for o, p in book.sells if p.facility is dear]
    book.buys = [(replace(o, limit=4), p) for o, p in book.buys]
    result = auction.Result(4, 0, 3 * Q, 3 * Q, 4, 5, [0, 0], [0])
    assert part(5, to_basis(game.config.get("market.band"))) == 0
    Market()._update_prices(island, ctx, books, {GOOD: result})
    assert dear.economy["ask"][GOOD] == 4
