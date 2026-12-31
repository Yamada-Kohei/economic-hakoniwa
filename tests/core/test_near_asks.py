"""売りが余った市場で、値札の近い売り手が分け合う（MK-68、台帳 W-469。切り替え
market.share_near_asks、既定は切）。

切のときは、値札の安い順に全部売り切る。1% 高いだけの工場は 1 か月まるごと売れず、次の月に
値札を下げて入れ替わる。作る量と人とお金が大きく揺れ、赤字の月が重なった工場から止まっていた。
"""

from __future__ import annotations

import random
from dataclasses import replace

import pytest

from hakoniwa_core.economy import GENERAL, freight, funds, household
from hakoniwa_core.market import auction
from hakoniwa_core.market.auction import Order, clear
from hakoniwa_core.modules.market import CLEARING, Market, near_ask_width
from hakoniwa_core.state import ACCOUNTING_SELF, OWNER_PRIVATE, WorldState
from hakoniwa_core.units import QUANTITY_SCALE, part
from tests.core.test_finance import context
from tests.core.test_rules import add, home, make_island, with_economy
from tests.core.test_rules import game as game  # noqa: F401  （試験の部品を使い回す）

GOOD = "consumer_goods"
Q = QUANTITY_SCALE
NEAR = 500  # 5%


@pytest.fixture
def switch(game, monkeypatch):  # noqa: F811
    def turn(on: bool, width: float = 0.05) -> None:
        monkeypatch.setitem(
            game.config.get("market"), "share_near_asks", {"enabled": on, "width": width}
        )

    return turn


def test_switch_is_off_by_default(game, switch):  # noqa: F811
    assert game.config.get("market")["share_near_asks"]["enabled"] is False
    assert near_ask_width(game.config) == 0
    switch(True)
    assert near_ask_width(game.config) == NEAR


def test_sellers_one_percent_apart_share_a_glut():
    """値札が 1% 違うだけの 2 つの工場。切なら安い方が全部、入なら出した量に比例して売れる。"""
    buys, sells = [Order(400)], [Order(413, 11380), Order(413, 11540)]
    off = clear(buys, sells, 11400)
    assert (off.price, off.sold) == (11380, [400, 0])
    on = clear(buys, sells, 11400, near=NEAR)
    assert (on.price, on.sold) == (11540, [200, 200])  # 値段は、売れた売り手の一番高い値札
    assert on.bought == off.bought and on.volume == off.volume


def test_the_cheapest_seller_alone_covering_the_demand_still_shares():
    """一番安い売り手だけで、買いたい量にちょうど足りる時も分け合う。"""
    buys, sells = [Order(400)], [Order(400, 11380), Order(400, 11540)]
    assert clear(buys, sells, 11400).sold == [400, 0]
    on = clear(buys, sells, 11400, near=NEAR)
    assert (on.price, on.sold, on.bought) == (11540, [200, 200], [400])


def test_the_next_near_seller_shares_even_when_little_is_missing():
    """安い売り手だけでは少し足りず、差が幅の内の次の売り手が要る時。切なら安い方は全部売れ、
    足りない分だけを次の売り手が売る。入なら 2 つで分け合う。値段はどちらも次の売り手の値札。"""
    buys, sells = [Order(420)], [Order(400, 11380), Order(400, 11540)]
    off, on = clear(buys, sells, 11400), clear(buys, sells, 11400, near=NEAR)
    assert (off.price, off.sold) == (11540, [400, 20])
    assert (on.price, on.sold, on.bought) == (11540, [210, 210], off.bought)


def test_a_tag_far_above_the_cheapest_still_sells_nothing():
    buys, sells = [Order(400)], [Order(413, 10000), Order(413, 10500), Order(413, 10501)]
    on = clear(buys, sells, 10000, near=NEAR)
    assert on.price == 10500 and on.sold == [200, 200, 0]


def test_cheaper_groups_sell_out_first():
    """安い組は全部売れ、余りが出る組の中だけで分け合う。"""
    buys = [Order(300)]
    sells = [Order(100, 9000), Order(300, 11000), Order(100, 11100), Order(500, 11600)]
    on = clear(buys, sells, 11000, near=NEAR)
    assert on.price == 11100 and on.sold == [100, 150, 50, 0]


def test_the_price_stops_before_a_buyer_drops_out():
    """値段を上げると買えなくなる買い手がいれば、その手前で止める（買い手の買える量は変えない）。"""
    buys = [Order(300), Order(100, 11450)]
    sells = [Order(413, 11380), Order(200, 11440), Order(413, 11540)]
    off, on = clear(buys, sells, 11400), clear(buys, sells, 11400, near=NEAR)
    assert on.price == 11440 and on.bought == off.bought == [300, 100]
    assert on.sold == [270, 130, 0]  # 413 : 200 で分ける


def test_a_shortage_and_a_fixed_price_do_not_change():
    """売りが足りない市場、公定価格（値幅なし）、値段の上限の外の値札には効かない。"""
    buys, sells = [Order(900)], [Order(413, 11380), Order(413, 11540)]
    assert clear(buys, sells, 11400, near=NEAR) == clear(buys, sells, 11400)
    buys, sells = [Order(400)], [Order(413, 11380), Order(413, 11380)]
    fixed = (11380, 11380)
    assert clear(buys, sells, 11380, bounds=fixed, near=NEAR) == clear(
        buys, sells, 11380, bounds=fixed
    )
    sells = [Order(413, 11380), Order(413, 11540)]
    capped = clear(buys, sells, 11400, bounds=(1, 11400), near=NEAR)
    assert capped.price == 11380 and capped.sold == [400, 0]


def test_whole_units_left_over_go_to_the_cheapest():
    """1 つずつ数える財（輸送船・自動車）の割り切れない端は、値札の安い売り手から渡す。"""
    buys, sells = [Order(1000)], [Order(1000, 11540), Order(1000, 11380)]
    assert clear(buys, sells, 11400, lot=1000, near=NEAR).sold == [0, 1000]
    assert clear(buys, sells, 11400, lot=1000, near=NEAR).price == 11380  # 売れた売り手の値札
    buys, sells = [Order(3000)], [Order(2000, 11540), Order(2000, 11380)]
    assert clear(buys, sells, 11400, lot=1000, near=NEAR).sold == [1000, 2000]


def _orders(rng, ref, lot, spread):
    return [
        Order(
            rng.randint(0, 9) * rng.choice([1, 777, lot]),
            rng.choice([None, round(ref * rng.uniform(1 - spread, 1 + spread))]),
            rng.randint(0, 1),
        )
        for _ in range(rng.randint(0, 5))
    ]


@pytest.mark.parametrize("seed", range(40))
def test_buyers_get_the_same_and_no_seller_goes_below_the_tag(seed):
    rng = random.Random(seed)
    for _ in range(50):
        ref, lot = rng.choice([200, 11400, 117000]), rng.choice([1, 1, 1000])
        buys, sells = _orders(rng, ref, lot, 0.3), _orders(rng, ref, lot, 0.1)
        bounds = rng.choice([None, (1, ref * 2), (1, ref), (ref, ref)])
        near = rng.choice([200, NEAR, 1000])
        off = clear(buys, sells, ref, bounds=bounds, lot=lot)
        on = clear(buys, sells, ref, bounds=bounds, lot=lot, near=near)
        assert (on.bought, on.volume, on.demand) == (off.bought, off.volume, off.demand)
        assert off.price <= on.price <= off.price + part(off.price, near)
        assert sum(on.sold) == on.volume
        for o, got in zip(sells, on.sold, strict=True):
            assert 0 <= got <= o.quantity and (not got or auction.sell_limit(o) <= on.price)


def _two_factories(game, dear=1.01):  # noqa: F811
    """値札が dear 倍違うだけの消費財工場 2 つ（在庫は 3 ずつ）と、3 を買いたい家計。"""
    island = make_island(game)
    island.regime["economy"] = "market"
    home(game, island, 5, 6, 6000)
    kind = "consumer_goods_factory"
    first = add(island, kind, 10, 13, owner=OWNER_PRIVATE, accounting=ACCOUNTING_SELF)
    second = add(island, kind, 12, 13, owner=OWNER_PRIVATE, accounting=ACCOUNTING_SELF)
    with_economy(game, island)
    price = island.economy.prices[GOOD] * 2
    island.economy.prices[GOOD] = price
    for f, ask in ((first, price), (second, round(price * dear))):
        f.accounting = ACCOUNTING_SELF
        f.economy["target"] = 200
        f.economy["expected"] = {GOOD: 3 * Q}
        f.economy.setdefault("ask", {})[GOOD] = ask
        f.stock = {GOOD: [[0, 3 * Q]]}
    island.accounts[household(GENERAL)] = price * 1000
    world = WorldState(seed=1, turn=0, islands={island.id: island})
    return world, island, first, second, price


def _sell(game, world, island, factories, bid, spoiling=None, official=None):  # noqa: F811
    """施設の売りと家計の買いを、実際の市場の処理で板寄せする。(結果, 施設 → 売れた量) を返す。"""
    ctx, market, books = context(game, world, "market"), Market(), {}
    island.scratch.clear()
    island.markets.clear()
    market._facility_orders(island, ctx, books, {f.id: 0 for f in factories})
    book = books[GOOD]
    if spoiling is not None:  # この施設の売りだけ、値段を問わない売り（今夜傷む物）にする
        for k, (order, party) in enumerate(book.sells):
            if party.facility is spoiling:
                book.sells[k] = (replace(order, limit=None), party)
    market._household_buy(island, books, GOOD, 3 * Q, bid, 0, 0, GENERAL, 8)
    island.scratch[CLEARING] = (
        market._transport_entity(island, ctx),
        freight.Routes(island, game.defs),
    )
    results: dict[str, auction.Result] = {}
    market._clear(island, ctx, GOOD, books, official or {}, {GENERAL: 6000}, results, {})
    for _, buyer in book.buys:
        funds.release(island, buyer.payer, buyer.reserved)
    result = results[GOOD]
    sold: dict[int, int] = {}
    for (_, party), got in zip(book.sells, result.sold, strict=True):
        sold[party.facility.id] = sold.get(party.facility.id, 0) + got
    return result, sold


@pytest.mark.parametrize("on", [False, True])
def test_two_factories_sell_side_by_side(game, switch, on):  # noqa: F811
    switch(on)
    world, island, first, second, price = _two_factories(game)
    result, sold = _sell(game, world, island, (first, second), round(price * 1.05))
    assert result.volume == 3 * Q
    if on:
        assert sold == {first.id: 3 * Q // 2, second.id: 3 * Q // 2}
        assert result.price == second.economy["ask"][GOOD]
    else:
        assert sold == {first.id: 3 * Q, second.id: 0}
        assert result.price == price


def test_goods_that_spoil_tonight_sell_first(game, switch):  # noqa: F811
    """値段を問わない売りは、近い値札の売り手と同じ組になっても、先に全部売れる。"""
    switch(True, width=0.2)
    world, island, first, second, price = _two_factories(game, dear=1.0)
    _, sold = _sell(game, world, island, (first, second), price, spoiling=second)
    assert sold == {first.id: 0, second.id: 3 * Q}


@pytest.mark.parametrize("on", [False, True])
def test_an_official_price_keeps_the_order_of_sale(game, switch, on):  # noqa: F811
    """計画経済の公定価格の市場では、今夜傷む物があっても、売れる分け方は切と同じ。"""
    switch(on)
    world, island, first, second, price = _two_factories(game, dear=1.0)
    result, sold = _sell(
        game, world, island, (first, second), price, spoiling=second, official={GOOD: price}
    )
    assert result.price == price
    assert sold == {first.id: 3 * Q // 2, second.id: 3 * Q // 2}
