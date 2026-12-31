"""MK-65（W-403、market.works_price_slide）: 積算し直した後の国の工事の資材の買い値が、1 か月に
決めた割合までの値上がりに付いていく（2026-12-28 から既定で月 1%）。"""

from types import SimpleNamespace

import pytest

from hakoniwa_core import ledger, stock
from hakoniwa_core.economy import CONSTRUCTION, Payer, facility_entity, funds
from hakoniwa_core.economy.freight import Routes
from hakoniwa_core.economy.prices import (
    SITE_USUAL,
    adapt_materials,
    material_limit,
    works_price_cap,
)
from hakoniwa_core.market.auction import Order
from hakoniwa_core.modules.market import (
    CLEARING,
    FACILITY,
    MERCHANT,
    SITE,
    WORKS,
    WORKS_PAID,
    Book,
    Market,
    Party,
    gross_cost,
)
from hakoniwa_core.units import money_of, to_basis
from tests.core.test_recession_round1 import context
from tests.core.test_rules import add, home, make_island, with_economy
from tests.core.test_rules import game as game  # noqa: F401

GOOD = "building_materials"


def _island(game, monkeypatch, slide, ref=2000):
    """建材を積算し直した値段 ref（いつもの値段の上端より高い）で待っている島と、国の工事 1 つ。"""
    monkeypatch.setitem(game.config.get("market"), "works_price_slide", slide)
    island = make_island(game)
    home(game, island, 5, 5, 6000)
    site = add(island, "food_factory", 6, 6, built=False)
    with_economy(game, island)
    island.regime["economy"] = "market"
    island.economy.prices[GOOD] = 1000
    if ref:
        island.economy.ext[SITE_USUAL] = {GOOD: {"ref": ref}}
    return island, site


def _limit(game, island) -> int:
    return material_limit(island, game.config, GOOD, to_basis(game.config.get("market.band")))


def _state(island, f, qty, limit, kind=SITE, freight=0, estimate=True):
    payer = Payer(ledger.GOV, CONSTRUCTION)
    name = facility_entity(f.id) if kind == SITE else ledger.GOV
    party = Party(kind, name, payer, freight, 0, f if kind == SITE else None, estimate=estimate)
    party.reserved = gross_cost(limit, qty, freight, 0)
    funds.commit(island, payer, party.reserved)
    return Order(qty, limit, 1), party


def _factory(game, island, qty, limit, f=None):
    """工場の買い（国の工事のほかの買い手）。お金は足りている。"""
    f = f or add(island, "food_factory", 7, 7)
    payer = Payer(facility_entity(f.id))
    ledger.pay(island, ledger.CB, payer.entity, 10 * gross_cost(limit, qty, 0, 0), "trade")
    party = Party(FACILITY, payer.entity, payer, 0, 0, f)
    party.reserved = gross_cost(limit, qty, 0, 0)
    funds.commit(island, payer, party.reserved)
    return Order(qty, limit, 1), party


def _sell(qty, ask):
    return Order(qty, ask, 1), Party(MERCHANT, MERCHANT, Payer(ledger.CB))


def _turn(game, island, book, turn=1):
    """1 ターン分の板寄せと、積算の見直し。"""
    market, ctx = Market(), context(game, turn)
    island.scratch[CLEARING] = (market._transport_entity(island, ctx), Routes(island, ctx.defs))
    results, books = {}, {GOOD: book}
    market._clear(island, ctx, GOOD, books, {}, {}, results, {})
    Market._adapt_materials(island, ctx, books, results)
    return results[GOOD]


def _ref(island) -> int:
    return island.economy.ext[SITE_USUAL].get(GOOD, {}).get("ref", 0)


def test_works_buys_when_the_seller_is_a_hair_above_the_estimate(game, monkeypatch):
    """売り値が積算し直した値段の 1% 以内の上なら買え、買えた値段が次の月の積算になる。"""
    island, f = _island(game, monkeypatch, 0.01)
    assert _limit(game, island) == 2000
    for turn, (ask, bought) in enumerate([(2015, 2015), (2035, 2035), (2050, 2050)], start=1):
        island.scratch.clear()
        limit = _limit(game, island)
        assert limit < ask
        book = Book(buys=[_state(island, f, 1000, limit)], sells=[_sell(5000, ask)])
        result = _turn(game, island, book, turn)
        assert (result.volume, result.price) == (1000, bought)
        assert _ref(island) == _limit(game, island) == bought
    assert stock.total(f.stock, GOOD) == 3000


def test_off_keeps_the_estimate_price_and_waits(game, monkeypatch):
    """0 なら前と同じ: 積算の値段より 1 でも高い売りは買わず、待つターンを数える。"""
    assert game.config.get("market")["works_price_slide"] == 0.01  # 既定は月 1%
    island, f = _island(game, monkeypatch, 0)
    book = Book(buys=[_state(island, f, 1000, 2000)], sells=[_sell(5000, 2001)])
    result = _turn(game, island, book)
    assert result.volume == 0
    assert book.buys[0][0].limit == 2000
    assert WORKS_PAID not in island.scratch
    assert island.economy.ext[SITE_USUAL][GOOD] == {"ref": 2000, "stall": 1, "low": 2001}


@pytest.mark.parametrize(
    ("ref", "ask", "estimate", "case"),
    [
        (2000, 2021, True, "上限（2020）より高い売りは待つ"),
        (0, None, True, "まだ積算し直していない財は、いつもの値段で待つ"),
        (2000, 2010, False, "積算の値段でない注文（値幅の上端まで払う直しなど）は替えない"),
    ],
)
def test_no_raise_outside_the_rule(game, monkeypatch, ref, ask, estimate, case):
    island, f = _island(game, monkeypatch, 0.01, ref)
    limit = _limit(game, island)
    ask = ask or limit + 1
    book = Book(buys=[_state(island, f, 1000, limit, estimate=estimate)], sells=[_sell(5000, ask)])
    result = _turn(game, island, book)
    assert result.volume == 0, case
    assert book.buys[0][0].limit == limit, case


def test_private_sites_and_official_prices_are_left_alone(game, monkeypatch):
    """民営の工事は別の決まり（W-292）で上げ、公定価格の財は積算し直さない。"""
    island, f = _island(game, monkeypatch, 0.01)
    private = Party(SITE, facility_entity(f.id), Payer("fac:1"), facility=f, estimate=True)
    sells = [Order(5000, 2010, 1)]
    book = Book(buys=[(Order(1000, 2000, 1), private)])
    assert Market._slide_works_bids(island, GOOD, book, sells, 2020) == []
    assert book.buys[0][0].limit == 2000
    island.ext["plan"] = {"prices": {GOOD: 1000}}
    limit = _limit(game, island)  # 公定価格の財は、積算し直した値段を使わない
    book = Book(buys=[_state(island, f, 1000, limit)], sells=[_sell(5000, 2010)])
    assert _turn(game, island, book).volume == 0
    assert book.buys[0][0].limit == limit


@pytest.fixture(params=[False, True], ids=["cheapest_first", "near_asks_share"])
def near(request, game, monkeypatch):
    """売りが余ったとき、安い順に売り切るか、値札の近い売り手で分け合うか（MK-68）。"""
    setting = {"enabled": request.param, "width": 0.05}
    monkeypatch.setitem(game.config.get("market"), "share_near_asks", setting)
    return request.param


def test_buys_from_every_seller_within_the_slide(game, monkeypatch, near):
    """一番安い売りだけでは足りないとき、上限までの売りから買う。足りるなら安い値段で買う。"""
    for qty, volume, price in [(3000, 3000, 2015), (1000, 1000, 2005), (9000, 4000, 2015)]:
        island, f = _island(game, monkeypatch, 0.01)
        book = Book(
            buys=[_state(island, f, qty, 2000)],
            sells=[_sell(2000, 2005), _sell(2000, 2015), _sell(2000, 2100)],
        )
        result = _turn(game, island, book)
        assert (result.volume, result.price) == (volume, price)
        # 次の積算は、買えた値段と、売れ残りのある一番安い売りの安い方
        assert _ref(island) == (2005 if qty == 1000 else 2015)


def test_a_waiting_site_is_estimated_at_the_price_others_paid(game, monkeypatch, near):
    """工場が 2080 で買い、積算 2000 の工事が買えない月が続いたら、2080 で積算し直す。値札 2000 の
    売り手は、分け合う形（MK-68）では売れ残りを持つが、その値札で買えた買い手はいない。"""
    island, f = _island(game, monkeypatch, 0.01)
    rival = None
    for turn in range(1, game.config.get("household.reprice_turns") + 1):
        island.scratch.clear()
        order = _factory(game, island, 2000, 2200, rival)
        rival = order[1].facility
        buys = [_state(island, f, 1000, _limit(game, island)), order]
        result = _turn(game, island, Book(buys, [_sell(1000, 2000), _sell(3000, 2080)]), turn)
        assert (result.price, result.bought) == (2080, [0, 2000])
        assert result.sold == ([500, 1500] if near else [1000, 1000])
    assert _limit(game, island) == 2080


@pytest.mark.parametrize("rival", [0, 1000])
def test_no_raise_while_the_estimate_price_is_enough(game, monkeypatch, rival):
    """積算の値段までの売りで、ほかの買い手の分も足りるなら、上限までに高い売りがあっても指値を上げない。
    ぎりぎりの予算でも量は減らず、同じ値段で並ぶ買い手を押しのけない（ネオンの見直し #10043）。"""
    island, f = _island(game, monkeypatch, 0.01)
    budget = gross_cost(2000, 1000, 0, 0)
    funds.open_treasury(island, {}, [], {CONSTRUCTION: budget})
    buys = [_state(island, f, 1000, 2000)]
    buys += [_factory(game, island, rival, 2000)] if rival else []
    book = Book(buys=buys, sells=[_sell(1000 + rival, 1990), _sell(100, 2018)])
    result = _turn(game, island, book)
    assert result.volume == 1000 + rival and result.bought == [o.quantity for o, _ in book.buys]
    assert book.buys[0][0] == Order(1000, 2000, 1)
    assert "unfunded" not in island.scratch and "short_funds" not in f.ext
    assert WORKS_PAID not in island.scratch and _ref(island) == 2000


@pytest.mark.parametrize(
    ("rival", "at", "limit"),
    [(0, 2000, 2005), (600, 2004, 2005), (600, 2005, 2010), (2000, 2020, 2018)],
)
def test_the_raise_stops_where_the_goods_are_enough(game, monkeypatch, rival, at, limit):
    """上げるのは、足りる一番低い売りの指値まで。その値段でも買うほかの買い手の分も数える。"""
    island, f = _island(game, monkeypatch, 0.01)
    buys = [_state(island, f, 1000, 2000)]
    buys += [_factory(game, island, rival, at)] if rival else []
    sells = [_sell(1000, 2005), _sell(1000, 2010), _sell(10, 2018)]
    book = Book(buys=buys, sells=sells)
    _turn(game, island, book)
    assert book.buys[0][0].limit == limit


def test_the_ceiling_ends_when_the_usual_price_catches_up(game, monkeypatch):
    """ふだんの指値が積算し直した値段に届いたら、いつもの値段で待つ形に戻る。"""
    island, _ = _island(game, monkeypatch, 0.01, 0)
    plain = _limit(game, island)
    for ref, cap in [(plain - 1, 0), (plain, 0), (plain + 100, (plain + 100) * 101 // 100)]:
        island.economy.ext[SITE_USUAL] = {GOOD: {"ref": ref}}
        assert works_price_cap(island, game.config, GOOD) == cap


def test_a_dear_leftover_seller_does_not_lift_the_estimate(game, monkeypatch):
    """積算の値段で買えた月は、高い売りだけが残っていても積算の値段を上げない。"""
    island, f = _island(game, monkeypatch, 0.01)
    for turn in range(1, 4):
        island.scratch.clear()
        book = Book(
            buys=[_state(island, f, 3000, 2000)], sells=[_sell(1000, 1990), _sell(5000, 6000)]
        )
        assert _turn(game, island, book, turn).volume == 1000
        assert _ref(island) == 2000


@pytest.mark.parametrize("kind", [SITE, WORKS])
@pytest.mark.parametrize("freight", [0, 250])
def test_short_money_cuts_the_quantity_not_the_price(game, monkeypatch, kind, freight):
    """お金が足りなければ、上げた値段で買える量に減らす。取り置きは国庫の使える分を超えない。"""
    island, f = _island(game, monkeypatch, 0.01)
    cap = gross_cost(2000, 1000, freight, 0)  # 積算の値段でちょうど 1000 買える予算
    funds.open_treasury(island, {}, [], {CONSTRUCTION: cap})
    buy = _state(island, f, 1000, 2000, kind, freight)
    assert funds.available(island, buy[1].payer) == 0
    book = Book(buys=[buy], sells=[_sell(5000, 2010)])
    if kind == WORKS:  # 買えた物はインフラの工事の在庫に入る
        monkeypatch.setattr("hakoniwa_core.modules.infrastructure.received", lambda *_: None)
    result = _turn(game, island, book)
    order, party = book.buys[0]
    assert order.limit == result.price == 2010
    assert 990 <= order.quantity == result.volume < 1000
    paid = gross_cost(2010, result.volume, freight, 0)
    assert paid <= cap
    assert party.reserved == 0
    assert funds.spent(island)[CONSTRUCTION] == paid
    assert island.scratch["unfunded"] == {GOOD: 1000 - result.volume}
    assert f.ext.get("short_funds") == (funds.BUDGET_LIMIT if kind == SITE else None)


def test_reserve_follows_the_raised_price(game, monkeypatch):
    """上げた分も取り置き、約定価格で払った残りは戻せる。"""
    island, f = _island(game, monkeypatch, 0.01)
    before = ledger.money(island, ledger.GOV)
    book = Book(buys=[_state(island, f, 1000, 2000)], sells=[_sell(600, 2005), _sell(100, 2018)])
    result = _turn(game, island, book)
    party = book.buys[0][1]
    paid = money_of(2018, 600) + money_of(2018, 100)  # 売り手ごとに払う
    assert (result.volume, result.price) == (700, 2018)
    assert before - ledger.money(island, ledger.GOV) == paid
    assert party.reserved == money_of(2018, 1000) - paid
    funds.release(island, party.payer, party.reserved)
    assert funds.spent(island)[CONSTRUCTION] == paid


@pytest.mark.parametrize(
    ("slide", "asks", "ref"),
    [
        (0, [3000, 3020, 3040], 3000),  # 前の動き: 待ち始めの月の、一番安い売りの値段
        (0.01, [3000, 3020, 3040], 3040),  # ゆっくりした値上がりには付いていく
        (0.01, [3000, 9000, 9000], 3060),  # 急な値上がりは、月に 1% までしか入れない
        (0.01, [3000, 2900, 2920], 2920),
        (0.01, [3000, 2900, 2800], 2800),
    ],
)
def test_reestimate_uses_the_latest_market(game, monkeypatch, slide, asks, ref):
    """待つターンが過ぎて積算し直すとき、待っている間のゆっくりした値上がりも入れる。"""
    island, _ = _island(game, monkeypatch, slide, 0)
    assert len(asks) == game.config.get("household.reprice_turns")
    width = to_basis(game.config.get("market.band"))
    for ask in asks:
        adapt_materials(island, game.config, width, {GOOD: ask}, {})
    assert _ref(island) == ref


@pytest.mark.parametrize(("slide", "left"), [(0, 2), (0.01, 0)])
def test_wait_shows_that_the_next_month_can_buy(game, monkeypatch, slide, left):
    """売り値が上限までにあれば、工事の表示の待ちは 0（次のターンに買える）。"""
    island, f = _island(game, monkeypatch, slide)
    ctx = SimpleNamespace(defs=game.defs, config=game.config)
    book = Book(buys=[_state(island, f, 1000, 2000)], sells=[_sell(5000, 2010)])
    Market._adapt_materials(island, ctx, {GOOD: book})
    assert f.ext["material_price_wait"] == {GOOD: left}
