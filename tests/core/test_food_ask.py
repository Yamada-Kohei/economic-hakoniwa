"""MK-59（W-362）: 商社が輸入した食料と、施設が値段を問わずに出す食料の売りの指値を、欲しい量と
売りの量で決める切り替え（market.food_ask_by_demand、2026-12-28 から既定で入）。

家計は売りに出た量の取り分（切り捨て）までしか頼まない（LB-20）ので、欲しい量が売りの何倍あっても、
買いの合計は売りにほんの少し届かない。板寄せは余りと見て、商社の下限（FX-63）か、期限の近い荷の
値幅の下端で約定し、値段が毎ターン下がって、足りないまま輸入が引き合わなくなった。"""

from __future__ import annotations

import copy
from types import SimpleNamespace

import pytest

from hakoniwa_core import ledger
from hakoniwa_core.economy import GENERAL, facility_entity, freight, funds, household
from hakoniwa_core.economy.funds import Payer
from hakoniwa_core.market import auction
from hakoniwa_core.modules.market import (
    CLEARING,
    FACILITY,
    FOOD_HELD_BACK,
    IMPORTED,
    STORE,
    Book,
    Market,
    Party,
    price_update,
)
from hakoniwa_core.state import WorldState
from hakoniwa_core.units import QUANTITY_SCALE, to_basis
from tests.core.test_finance import context
from tests.core.test_finance import game as game  # noqa: F401  （試験の部品を使い回す）
from tests.core.test_finance import warmed as warmed  # noqa: F401
from tests.core.test_landed_ask import _household_turn
from tests.core.test_rules import add, home, make_island, with_economy

Q = QUANTITY_SCALE
PRICE = 1000
SALE = 600 * Q  # 商社が売りに出す量
MISSING = 1200 * Q  # 家計が取り分で止まって頼まなかった量
FLOOR = 920  # 商社の下限（今の値段より安い）


@pytest.fixture
def switched(game, monkeypatch):  # noqa: F811
    def switch(food, landed=False):
        market = game.config.get("market")
        monkeypatch.setitem(market, "food_ask_by_demand", food)
        monkeypatch.setitem(market, "landed_ask_by_demand", landed)

    return switch


def _band(game):  # noqa: F811
    return auction.band(PRICE, to_basis(game.config.get("market.band")))


def _raised(game, wanted, sale=SALE):  # noqa: F811
    """足りない割合だけ上げた値段（売り切れた売り手の希望価格と同じ式）。"""
    ctx = SimpleNamespace(config=game.config)
    return price_update(PRICE, sale, sale, (wanted - sale) / wanted, ctx)


def _island(game, regime="market"):  # noqa: F811
    island = make_island(game)
    island.regime["economy"] = regime
    home(game, island, 5, 6, 6000)
    trader = add(island, "trading", 5, 7, accounting="self_supporting", owner="private")
    port = add(island, "fishing_port", 2, 5, accounting="self_supporting", owner="private")
    with_economy(game, island)
    for good in ("fish", "coal"):
        island.economy.prices[good] = PRICE
    return island, trader, port


def _party(f, **kw):
    entity = facility_entity(f.id)
    return Party(FACILITY, entity, Payer(entity), 0, 0, f, **kw)


def _placed(game, island, sells, bought, held_back=0, good="fish"):  # noqa: F811
    """売り sells（注文, 出した者）と、値幅の上端の買い bought の板で、板寄せに渡す売り。"""
    ctx = context(game, WorldState(seed=1, turn=0, islands={1: island}), "market")
    low, high = _band(game)
    island.scratch[FOOD_HELD_BACK] = {good: held_back}
    buyer = Party("household", household(GENERAL), Payer(household(GENERAL)))
    book = Book([(auction.Order(bought, high), buyer)], sells)
    return Market._landed_asks(island, ctx, good, book, low, high)


def _asks(*args, **kw):
    """板寄せに渡す売りの指値（売りの番号 → 指値）。"""
    return {k: order.limit for k, order in _placed(*args, **kw).items()}


def test_short_food_is_sold_at_the_price_buyers_would_pay(game, switched):  # noqa: F811
    """足りないとき: 商社のふだんの荷も、期限の近い荷も、作り手が今夜捨てる分も、足りない割合だけ
    上げた値段で売る（作り手の今夜捨てる分は、自分のふだんの売りより高くしない）。作り手のふだんの
    売りと、値引きの売り、国の倉庫の売りは変えない。"""
    island, trader, port = _island(game)
    share = SALE // 6
    sells = [
        (auction.Order(share, FLOOR), _party(trader)),
        (auction.Order(share), _party(trader)),  # 期限の近い荷
        # 値段を問わずに持ち越せる荷（計画経済で島に戻した輸出の荷。市場経済と混合経済では
        # trade.returned_cargo_keeps が入なので、指値を付けて出る）
        (auction.Order(share), _party(trader, keeps=True)),
        (auction.Order(share), _party(port)),  # 漁港が今夜捨てる分
        (auction.Order(share, PRICE), _party(port)),
        (auction.Order(share), Party(STORE, ledger.GOV, None)),
        (auction.Order(share, FLOOR), _party(trader, clearance=True)),
    ]
    switched(False)
    assert _asks(game, island, sells, SALE - 50, MISSING) == {}
    switched(True)
    asks = _asks(game, island, sells[:-1], SALE - 50, MISSING)
    raised = _raised(game, SALE - 50 + MISSING)
    assert asks == {0: raised, 1: raised, 2: raised, 3: PRICE}
    assert raised > PRICE
    assert 6 not in _asks(game, island, sells, SALE - 50, MISSING)


def test_goods_to_be_thrown_away_tonight_go_first(game, switched):  # noqa: F811
    """足りないときも、家計の注文は取り分の切り捨ての分だけ売りに届かない。売れ残るのは、今夜捨てる
    荷でなく、次のターンへ持ち越せる荷にする。"""
    switched(True)
    island, trader, port = _island(game)
    low, high = _band(game)
    share = SALE // 4
    sells = [
        (auction.Order(share, FLOOR), _party(trader)),
        (auction.Order(share), _party(trader)),
        (auction.Order(share, PRICE - 20), _party(port)),
        (auction.Order(share), _party(port)),
    ]
    raised = _raised(game, SALE - 50 + MISSING)
    placed = _placed(game, island, sells, SALE - 50, MISSING)
    assert {k: (o.limit, o.priority) for k, o in placed.items()} == {
        0: (raised, 0),
        1: (raised, 1),
        3: (PRICE - 20, 1),
    }
    offers = [placed.get(k, order) for k, (order, _) in enumerate(sells)]
    buys = [auction.Order(SALE - 50, high)]
    result = auction.clear(buys, offers, PRICE, bounds=(low, high))
    assert result.price == raised
    assert result.sold == [share - 50, share, share, share]
    # ふだんの売りがない作り手は、足りない割合だけ上げた値段。値幅の下端よりは下げない
    assert _asks(game, island, [sells[0], sells[3]], share * 2 - 50, MISSING)[1] > PRICE
    cheap = [(auction.Order(share, low - 100), _party(port)), sells[3], sells[0]]
    assert _asks(game, island, cheap, share * 3 - 50, MISSING)[1] == low


def test_a_dear_cargo_without_buyers_keeps_its_ask(game, switched):  # noqa: F811
    """今の値段より下限の高い商社の荷だけが売りに出て、買いが 1 つもないターンも落ちない。"""
    switched(True)
    island, trader, _ = _island(game)
    _, high = _band(game)
    sells = [(auction.Order(SALE, high), _party(trader))]
    assert _asks(game, island, sells, 0) == {0: high}
    assert _asks(game, island, sells, SALE // 2, MISSING) == {0: high}


def test_a_surplus_keeps_the_old_asks(game, switched):  # noqa: F811
    """余るとき: ふだんの荷は、自分の下限と、余る割合だけ下げた値段の高い方。期限の近い荷と、
    作り手が今夜捨てる分は、今までどおり値段を問わずに出す（安くして先に売り切る）。"""
    switched(True)
    island, trader, port = _island(game)
    half = SALE // 2
    late = [(auction.Order(half // 2), _party(f)) for f in (trader, port)]
    sells = [(auction.Order(half, FLOOR), _party(trader)), *late]
    assert _asks(game, island, sells, SALE // 2) == {0: FLOOR}  # 値幅の下端より下限が高い
    assert _asks(game, island, sells, SALE * 97 // 100) == {0: PRICE * 97 // 100}
    assert _asks(game, island, sells, 0) == {0: FLOOR}
    assert set(_asks(game, island, sells, SALE)) == {0, 1, 2}  # ちょうど足りれば今の値段


def test_a_trader_does_not_sell_below_its_own_floor(game, switched):  # noqa: F811
    """今の値段より下限の高い商社は、足りないときも自分の下限で売る。その荷は、今の値段で買える量に
    数えない。"""
    switched(True)
    island, trader, _ = _island(game)
    _, high = _band(game)
    cheap, dear = SALE // 3, SALE - SALE // 3
    sells = [
        (auction.Order(cheap, FLOOR), _party(trader)),
        (auction.Order(dear, high), _party(trader)),
    ]
    asks = _asks(game, island, sells, cheap * 2)
    assert asks[1] == high
    assert asks[0] == _raised(game, cheap * 2, cheap) > PRICE


def test_only_food_on_market_islands_is_priced_by_demand(game, switched):  # noqa: F811
    """食料のほかの財（工場は取り分で止まらない）と、計画経済の島は変えない。"""
    switched(True)
    island, trader, _ = _island(game)
    sells = [(auction.Order(SALE, FLOOR), _party(trader)), (auction.Order(SALE), _party(trader))]
    assert _asks(game, island, sells, SALE, MISSING, "coal") == {}
    assert _asks(game, island, sells, SALE, MISSING)
    planned, trader, _ = _island(game, "planned")
    sells = [(auction.Order(SALE, FLOOR), _party(trader)), (auction.Order(SALE), _party(trader))]
    assert _asks(game, planned, sells, SALE, MISSING) == {}


@pytest.mark.parametrize("landed", [False, True])
def test_contract_cargo_and_imports_share_one_price(game, switched, landed):  # noqa: F811
    """契約で国の倉庫に届いた荷（MK-56）と商社の荷は、両方の切り替えが入なら同じ値段で出す。契約の荷の
    切り替えが切なら、契約の荷だけは値段を問わない売りのまま。"""
    switched(True, landed)
    island, trader, _ = _island(game)
    sells = [
        (auction.Order(SALE // 2), Party(STORE, ledger.GOV, None, layer=IMPORTED)),
        (auction.Order(SALE // 2, FLOOR), _party(trader)),
    ]
    asks = _asks(game, island, sells, SALE - 50, MISSING)
    raised = _raised(game, SALE - 50 + MISSING)
    assert asks == ({0: raised, 1: raised} if landed else {1: raised})


def _clear_imported_fish(game, late=0, cap=None):  # noqa: F811
    """商社の輸入した魚 600 トン（うち late は期限の近い荷）を、家計が取り分まで（599.95 トン）
    頼んだターンの板寄せと払い。約定と、商社の受け取った代金と、残った荷を返す。"""
    good = "fish"
    island, trader, _ = _island(game, "market" if cap is None else "mixed")
    if cap is not None:
        island.policy.price_cap[good] = cap
    island.accounts[household(GENERAL)] = 10 * PRICE * SALE // Q
    trader.stock = {good: [[0, SALE]]}
    ctx = context(game, WorldState(seed=1, turn=0, islands={1: island}), "market")
    market, results = Market(), {}
    sells = [(auction.Order(SALE - late, FLOOR), _party(trader))]
    if late:
        sells.append((auction.Order(late), _party(trader)))
    books = {good: Book([], sells)}
    _, high = _band(game)
    market._household_buy(island, books, good, SALE - 50, high, 0, 0, GENERAL, 8)
    island.scratch[FOOD_HELD_BACK] = {good: MISSING}
    island.scratch[CLEARING] = (
        market._transport_entity(island, ctx),
        freight.Routes(island, game.defs),
    )
    entity = facility_entity(trader.id)
    before = ledger.money(island, entity)
    market._clear(island, ctx, good, books, {}, {GENERAL: 6000}, results, {})
    for _, buyer in books[good].buys:
        funds.release(island, buyer.payer, buyer.reserved)
    income = ledger.money(island, entity) - before
    return results[good], income, sum(q for _, q in trader.stock.get(good, []))


@pytest.mark.parametrize("late", [0, SALE // 4])
def test_short_imported_fish_gets_dearer_and_still_sells_out(game, switched, late):  # noqa: F811
    """切なら、欲しい量が売りの 3 倍あっても、商社の下限まで下がる。入なら足りない割合だけ上がり、
    売れる量は同じ。"""
    _, high = _band(game)
    sold = {}
    for on in (False, True):
        switched(on)
        result, income, left = _clear_imported_fish(game, late)
        sold[on] = result.volume, left
        assert 0 <= result.price * result.volume // Q - income <= 1  # 売りごとの端数
        if on:
            assert result.price == _raised(game, SALE - 50 + MISSING) <= high
        else:
            assert result.price == FLOOR
    assert sold[False] == sold[True] == (SALE - 50, 50)


def test_the_price_ceiling_still_holds(game, switched):  # noqa: F811
    """混合経済の値段の上限は越えない。上限を今の値段より低く置いたターンも、足りなければ、期限の近い
    荷を値幅の下端まで下げずに、上限で売る。"""
    switched(True)
    result, _, _ = _clear_imported_fish(game, SALE // 4, cap=PRICE + 10)
    assert (result.price, result.volume) == (PRICE + 10, SALE - 50)
    result, _, _ = _clear_imported_fish(game, SALE, cap=PRICE - 30)
    assert (result.price, result.volume) == (PRICE - 30, SALE - 50)


def test_households_tell_how_much_imported_food_they_were_held_back_from(
    game,  # noqa: F811
    warmed,  # noqa: F811
    switched,
    monkeypatch,
):
    """入なら、商社の荷の食料でも、取り分で止まって頼まなかった量を残す。注文そのものは切と同じ。"""
    world = copy.deepcopy(warmed)
    island = next(i for i in world.islands.values() if i.regime["economy"] == "market")
    trader = next(f for f in island.facilities if f.kind == "trading")
    monkeypatch.setattr("tests.core.test_landed_ask._cargo_party", lambda: _party(trader))
    switched(False)
    base, held = _household_turn(game, warmed)
    assert held is None
    switched(True)
    placed, held = _household_turn(game, warmed)
    assert placed == base
    assert set(held) == {"fish"} and held["fish"] > Q
    assert _household_turn(game, warmed, "planned")[1] is None
