"""国庫直轄の通常の買いと、採算に基づく買い上がりを分ける。"""

import pytest

from hakoniwa_core import stock
from hakoniwa_core.economy import STATE_FACILITIES, funds, payer_of
from hakoniwa_core.economy.freight import Routes
from hakoniwa_core.economy.prices import input_limit
from hakoniwa_core.market import auction
from hakoniwa_core.modules.market import (
    CLEARING,
    FACILITY_HOLDS,
    MERCHANT,
    Market,
    Party,
    gross_cost,
    net_limit,
)
from hakoniwa_core.state import ACCOUNTING_SELF, Facility
from hakoniwa_core.units import money_of, part, to_basis
from tests.core.test_recession_round1 import context
from tests.core.test_rules import add, home, make_island, with_economy
from tests.core.test_rules import game as game  # noqa: F401


def clear_good(market, island, ctx, books, good):
    island.scratch[CLEARING] = (market._transport_entity(island, ctx), Routes(island, ctx.defs))
    results, stale = {}, {}
    market._clear(island, ctx, good, books, {}, {}, results, stale)
    return results[good], stale


@pytest.mark.parametrize("enabled", [False, True])
@pytest.mark.parametrize("freight", [0, 250, 3333])
def test_public_facility_alone_does_not_raise_the_price_every_turn(
    game, monkeypatch, freight, enabled
):
    monkeypatch.setitem(game.config.get("market"), "state_bid_match", enabled)
    # この試験は、値段で買い負けていないのに自分の指値で値段をつり上げないことを見る。
    # 売りが足りずに買えなかったときの買い上がり（要望B の買い手の側 market.shortage_bids、
    # 12-04 に既定で入）は、品切れを値段に伝える別の働きなので、ここでは切にする
    # （入のときは、売りが足りない間は 1 人の買い手でも指値を上げる。
    # 試験は test_shortage_response）。
    monkeypatch.setitem(game.config.get("market"), "shortage_bids", False)
    island = make_island(game)
    home(game, island, 5, 5, 6000)
    mill = add(island, "steel_mill", 9, 9)
    with_economy(game, island)
    island.regime["economy"] = "market"
    island.facilities = [mill]
    prices = island.economy.prices
    prices["coal"] = 1000
    prices["steel"] = 10**9  # 採算の余地が大きくても、自分だけでは値段をつり上げない。
    mill.economy["wage"] = 0
    monkeypatch.setattr(Market, "_input_needs", staticmethod(lambda *_, **__: [("coal", 10_000)]))
    width = to_basis(game.config.get("market.band"))
    market = Market()
    for turn in range(1, 61):
        ctx = context(game, turn)
        assert input_limit(game.defs, game.config, mill, "coal", prices, 0, freight) > 2000
        books = {}
        market._facility_orders(island, ctx, books, {mill.id: freight})
        book = books["coal"]
        assert len(book.buys) == 1
        low, _ = auction.band(prices["coal"], width)
        merchant = Party(MERCHANT, "merchant", book.buys[0][1].payer)
        book.sells.append((auction.Order(1000, low), merchant))  # 輸入の売りが少しだけ出る。
        result, stale = clear_good(market, island, ctx, books, "coal")
        assert result.volume == 1000
        assert result.price == 1000
        # 量が足りなかった場合も、通常の不足判定を通して次のターンに渡す。
        market._record_shortages(books, {"coal": result}, stale)
        for _, party in book.buys:
            funds.release(island, party.payer, party.reserved)
        market._record(island, ctx, books, {"coal": result}, {})
        market._update_prices(island, ctx, books, {"coal": result})
        assert prices["coal"] == 1000


@pytest.mark.parametrize(
    ("enabled", "sell", "budget_limit", "limit", "volume"),
    [
        pytest.param(True, True, None, 1036, 1000, id="match"),
        pytest.param(False, True, None, 1000, 0, id="disabled"),
        pytest.param(True, False, None, 1000, 0, id="no-seller"),
        pytest.param(True, True, 1010, 1010, 0, id="budget-limited"),
    ],
)
def test_public_facility_matches_current_ask_with_freight(
    game, monkeypatch, enabled, sell, budget_limit, limit, volume
):
    monkeypatch.setitem(game.config.get("market"), "state_bid_match", enabled)
    island = make_island(game)
    home(game, island, 5, 5, 6000)
    good = "auto_parts"
    demand = 10_000
    car = add(island, "automobile_plant", 9, 9)
    parts = add(island, "auto_parts_plant", 10, 9, stock={good: 1000} if sell else {})
    with_economy(game, island)
    island.regime["economy"] = "market"
    prices = island.economy.prices
    prices.update(
        auto_parts=1000, automobile=0, steel=0, chemicals=0, clothing=0, machinery=0, electricity=0
    )
    car.economy["wage"] = parts.economy["wage"] = 0
    parts.economy["ask"][good] = 1010  # 売り手の運賃 2.5% を引いた後にほしい値段。
    buyer_rate, seller_rate = 3333, 250
    if budget_limit is not None:
        cap = gross_cost(budget_limit, demand, buyer_rate, 0)
        funds.open_treasury(island, {}, [], {STATE_FACILITIES: cap})
    monkeypatch.setattr(
        Market,
        "_input_needs",
        staticmethod(lambda _ctx, f, *_, **__: [(good, demand)] if f is car else []),
    )
    market, ctx = Market(), context(game)
    books = {}
    market._facility_orders(island, ctx, books, {car.id: buyer_rate, parts.id: seller_rate})
    book = books[good]
    assert book.buys[0][0].limit == 1000
    if sell:
        assert book.sells[0][0].limit == 1036

    result, _ = clear_good(market, island, ctx, books, good)
    order, buyer = book.buys[0]
    assert result.volume == volume
    assert order.limit == limit
    assert order.quantity == result.demand == demand
    assert stock.total(car.stock, good) == volume
    assert stock.total(parts.stock, good) == (1000 if sell else 0) - volume
    if volume:
        assert result.price == 1036
        assert island.trades[-1].amount == money_of(1036, volume)
        assert island.economy.freight["paid"] == part(1036, buyer_rate) + part(1036, seller_rate)
    else:
        assert result.price == ((1036 + limit) // 2 if sell else 1000)
    paid = gross_cost(result.price, volume, buyer_rate, 0)
    assert buyer.reserved == gross_cost(limit, demand, buyer_rate, 0) - paid
    assert funds.spent(island)[STATE_FACILITIES] == paid + buyer.reserved
    funds.release(island, buyer.payer, buyer.reserved)
    assert funds.spent(island).get(STATE_FACILITIES, 0) == paid


@pytest.mark.parametrize("enabled", [False, True])
@pytest.mark.parametrize("automobile_price", [0, 2000])
def test_public_facility_does_not_match_above_the_band_even_with_profit(
    game, monkeypatch, enabled, automobile_price
):
    monkeypatch.setitem(game.config.get("market"), "state_bid_match", enabled)
    island = make_island(game)
    home(game, island, 5, 5, 6000)
    good = "auto_parts"
    car = add(island, "automobile_plant", 9, 9)
    with_economy(game, island)
    island.regime["economy"] = "market"
    island.economy.prices.update(
        auto_parts=1000, automobile=automobile_price, steel=0, chemicals=0, electricity=0
    )
    car.economy["wage"] = 0
    monkeypatch.setattr(
        Market,
        "_input_needs",
        staticmethod(lambda _ctx, f, *_, **__: [(good, 1000)] if f is car else []),
    )
    island.warehouse[good] = [[0, 1000]]
    # 施設の売りは値幅で止まるので、値幅を超える指値は国の倉庫から出す。
    island.economy.ext["warehouse_orders"] = [
        {"good": good, "side": "sell", "quantity": 1000, "limit": 1200}
    ]
    market, ctx = Market(), context(game)
    books = {}
    market._warehouse_orders(island, ctx, books)
    market._facility_orders(island, ctx, books, {})

    result, _ = clear_good(market, island, ctx, books, good)
    # 値幅の上端（1100）を超える売り（1200）には、採算が合っても合わせない（薄い市場で国庫直轄が
    # 値段をつり上げないように。11-30）
    assert result.volume == 0
    assert books[good].buys[0][0].limit <= 1100
    assert result.price == 1100


def test_public_facility_shares_its_allocated_budget_across_input_goods(game, monkeypatch):
    monkeypatch.setitem(game.config.get("market"), "state_bid_match", True)
    island = make_island(game)
    home(game, island, 5, 5, 6000)
    car = add(island, "automobile_plant", 9, 9)
    with_economy(game, island)
    island.regime["economy"] = "market"
    island.economy.prices.update(auto_parts=1000, automobile=0, steel=1000)
    goods = ("auto_parts", "steel")
    demand = 1000
    monkeypatch.setattr(
        Market,
        "_input_needs",
        staticmethod(
            lambda _ctx, f, *_, **__: [(good, demand) for good in goods] if f is car else []
        ),
    )
    for good in goods:
        stock.add(island.warehouse, good, demand, 0, game.defs.goods)
    island.economy.ext["warehouse_orders"] = [
        {"good": good, "side": "sell", "quantity": demand, "limit": 1040} for good in goods
    ]
    # 雇用の段で材料費の予算を割り振られた工場は、品目をまたいでその枠の内側で引き上げる。
    payer = payer_of(game.defs, game.config, car)
    budget = 2050
    funds.commit(island, payer, budget)
    island.scratch[FACILITY_HOLDS] = {car.id: (payer, budget, True)}
    market, ctx = Market(), context(game)
    books = {}
    market._warehouse_orders(island, ctx, books)
    market._facility_orders(island, ctx, books, {})

    parts_result, _ = clear_good(market, island, ctx, books, "auto_parts")
    steel_result, _ = clear_good(market, island, ctx, books, "steel")
    assert parts_result.price == 1040
    assert parts_result.volume == demand
    assert steel_result.volume == 0
    order, buyer = books["steel"].buys[0]
    assert order.quantity == demand
    assert order.limit == buyer.reserved == 1010
    assert funds.spent(island)[STATE_FACILITIES] == budget


@pytest.mark.parametrize("freight", [0, 250, 3333])
def test_public_facility_buys_at_current_price_even_when_unprofitable(game, freight):
    ctx = context(game)
    f = Facility(id=1, kind="steel_mill", x=9, y=9, built=True)
    prices = {"coal": 1000, "steel": 0, "iron_ore": 1000}
    usual, most = Market._bid(ctx, f, "coal", prices, freight)
    assert net_limit(usual, freight, 0) == prices["coal"]
    assert most < usual
    assert Market._step_up(usual, most, usual * 2, 1000) == usual
    assert usual == prices["coal"] + part(prices["coal"], freight)


def test_public_facility_only_competes_up_to_break_even(game):
    ctx = context(game)
    f = Facility(id=1, kind="steel_mill", x=9, y=9, built=True)
    prices = {"coal": 1000, "steel": 100_000, "iron_ore": 1000}
    usual, most = Market._bid(ctx, f, "coal", prices, 0)
    assert usual == prices["coal"] < most
    assert Market._step_up(usual, most, most, 1000) == most
    # 独立採算の施設は既存どおり通常の値幅増しまで買える。
    f.accounting = ACCOUNTING_SELF
    private_usual, private_most = Market._bid(ctx, f, "coal", prices, 0)
    assert private_usual == auction.band(prices["coal"], 1000)[1]
    assert private_most == most


@pytest.mark.parametrize("kind", ["school", "university"])
def test_public_services_keep_buying_at_the_band_top(game, kind):
    """学校と大学は今までどおり今の値段の値幅増しで買う（教育費の予算で買う。国庫直轄の買い上がりの
    直しには含めない）。"""
    f = Facility(id=1, kind=kind, x=9, y=9, built=True)
    usual, most = Market._bid(context(game), f, "consumer_goods", {"consumer_goods": 1000}, 0)
    assert usual == most == auction.band(1000, 1000)[1]


def test_public_facility_match_is_anchored_to_the_usual_price(game, monkeypatch):
    """値段が上がり続けた財では、国庫直轄の指値を上げるのは、いつもの値段の値幅の上端まで
    （11-30: 毎ターン今の値段の上端に張り付くと、薄い市場で値段が積み上がった）。"""
    from hakoniwa_core.modules import market as market_module

    monkeypatch.setitem(game.config.get("market"), "state_bid_match", True)
    island = make_island(game)
    home(game, island, 5, 5, 6000)
    good = "auto_parts"
    car = add(island, "automobile_plant", 9, 9)
    parts = add(island, "auto_parts_plant", 10, 9, stock={good: 1000})
    with_economy(game, island)
    island.regime["economy"] = "market"
    island.economy.prices.update(
        auto_parts=1000, automobile=0, steel=0, chemicals=0, clothing=0, machinery=0, electricity=0
    )
    car.economy["wage"] = parts.economy["wage"] = 0
    parts.economy["ask"][good] = 1010
    monkeypatch.setattr(market_module, "usual_price", lambda *a, **k: 900)  # いつもは 900
    monkeypatch.setattr(
        Market,
        "_input_needs",
        staticmethod(lambda _ctx, f, *_, **__: [(good, 10_000)] if f is car else []),
    )
    market, ctx = Market(), context(game)
    books = {}
    market._facility_orders(island, ctx, books, {car.id: 3333, parts.id: 250})
    result, _ = clear_good(market, island, ctx, books, good)
    # 売りの 1036 は今の値段の上端（1100）の内だが、いつもの値段の上端（990）の外なので合わせない
    assert result.volume == 0
    assert books[good].buys[0][0].limit == 1000  # 今の値段のまま（上げない）
