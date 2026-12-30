"""国が自分で決めた安い値段の売りは、市場に出す荷からも出す（FS-32、台帳 W-455）。

契約で届いて「市場に出す」にした物と、閉じた施設から引き取った物は、売り切れるまで毎ターン、島の今の
値段で売りに出る（FX-25）。前は、倉庫にあるのがその荷だけだと、国が安い値段で売る命令（warehouse_trade）
や決まった売り（set_warehouse_standing）を出しても、1 つも売りに出なかった。公開の世界の島 2 の石油
燃料は、T375〜T380 の 6 ターン、島の値段 7,719 のまま売れ残ったのに、国は安くして売れなかった。
"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core import stock, trade
from hakoniwa_core.economy import standing
from hakoniwa_core.modules import market as mk
from hakoniwa_core.modules.market import IMPORTED, Market
from tests.core import test_contract_clearance as clearance
from tests.core.test_playtest5_fixes import _contract, _no_warehouse_sales
from tests.core.test_recession_round1 import context
from tests.core.test_rules import game as game  # noqa: F401
from tests.core.test_trade import run as run_world
from tests.core.test_trade import traded as traded  # noqa: F401
from tests.core.test_warehouse_standing import clear, island_for, orders, put

GOOD, Q, PRICE = "coal", 1000, 1000


def _island(game, landed, kept=0, good=GOOD):  # noqa: F811
    """倉庫に、市場に出す荷 landed と、ほかの物 kept がある島。"""
    island = island_for(game)
    island.warehouse.pop(good, None)
    island.economy.prices[good] = PRICE
    stock.add(island.warehouse, good, (landed + kept) * Q, 0, game.defs.goods)
    trade.send_to_market(island, good, landed * Q)
    return island


def _sale(game, island, way, quantity, limit, good=GOOD):  # noqa: F811
    """1 回の売りか、毎ターンの決まった売りを出したターンの、その財の板。"""
    if way == "standing":
        put(game, island, good, "sell", quantity, limit)
    else:
        payload = {"good": good, "side": "sell", "quantity": quantity, "limit": limit}
        mk.warehouse_trade(island, payload, context(game))
    return orders(game, island)[good]


def _rows(book):
    """売りの（市場に出す荷か, 量, 指値）。"""
    return [(p.layer == IMPORTED, o.quantity // Q, o.limit) for o, p in book.sells]


@pytest.mark.parametrize("way", ["once", "standing"])
@pytest.mark.parametrize("limit", [800, 0])
def test_a_cheaper_sale_takes_the_goods_put_on_the_market(game, way, limit):  # noqa: F811
    """倉庫にあるのが市場に出す荷だけでも、島の値段より安い（または指値なしの）売りは出る。同じ荷を
    2 回は出さない。"""
    island = _island(game, landed=100)
    book = _sale(game, island, way, 30, limit)
    assert _rows(book) == [(True, 70, PRICE), (False, 30, limit or None)]
    assert trade.to_market(island)[GOOD] == 100 * Q  # 売れるまでは、市場に出す荷のまま


@pytest.mark.parametrize("way", ["once", "standing"])
def test_only_what_the_rest_of_the_warehouse_lacks_is_taken(game, way):  # noqa: F811
    """先に倉庫の残りから出し、足りない分だけを市場に出す荷から出す。全部を安く売ってもよい。"""
    island = _island(game, landed=60, kept=40)
    assert _rows(_sale(game, island, way, 50, 800)) == [(True, 50, PRICE), (False, 50, 800)]
    island = _island(game, landed=60, kept=40)
    assert _rows(_sale(game, island, way, 40, 800)) == [(True, 60, PRICE), (False, 40, 800)]
    island = _island(game, landed=60, kept=40)
    assert _rows(_sale(game, island, way, 500, 800)) == [(False, 100, 800)]


@pytest.mark.parametrize("way", ["once", "standing"])
@pytest.mark.parametrize("limit", [PRICE, 1200])
def test_a_sale_at_the_price_or_above_gets_only_the_rest(game, way, limit):  # noqa: F811
    """島の今の値段か、それより高い売りは、今までどおり倉庫の残りだけを出す（市場に出す荷のほうが
    先に売れる）。"""
    island = _island(game, landed=60, kept=40)
    assert _rows(_sale(game, island, way, 50, limit)) == [(True, 60, PRICE), (False, 40, limit)]
    island = _island(game, landed=100)
    assert _rows(_sale(game, island, way, 50, limit)) == [(True, 100, PRICE)]


@pytest.mark.parametrize(
    ("release", "rows"),
    [(800, [(False, 100, 800)]), (1050, [(True, 60, PRICE), (False, 40, 1050)])],
)
def test_a_reserve_released_below_the_price_takes_them_too(game, release, rows):  # noqa: F811
    """備蓄の放出（FS-29）も国が決めた値段の売り: 島の値段より安く放出するなら、市場に出す荷も同じ
    値段で出す。"""
    island = _island(game, landed=60, kept=40)
    put(game, island, GOOD, "reserve", 500, 500, release=release)
    assert _rows(orders(game, island)[GOOD]) == rows


def test_the_sell_off_of_the_excess_counts_what_the_own_sale_leaves(
    game,  # noqa: F811
    monkeypatch,
):
    """持ちすぎの分の値引き（MK-66）が入なら、国の売りが取った残りから、線を超えた分だけを値引きに
    回す。"""
    monkeypatch.setitem(game.config.get("market"), "contract_clearance", True)
    island = clearance._island(game)
    clearance._glut(game, island)
    held, line = trade.to_market(island)[clearance.GOOD] // Q, 400
    payload = {"good": clearance.GOOD, "side": "sell", "quantity": 300, "limit": 800}
    mk.warehouse_trade(island, payload, context(game))
    _, books = clearance._open(game, island)
    assert [(p.clearance, o.quantity // Q) for o, p in books[clearance.GOOD].sells] == [
        (False, held - 300),
        (False, 300),
        (True, held - 300 - line),
    ]


def test_perishable_goods_are_offered_as_before(game):  # noqa: F811
    """傷む物は、届いたらすぐに売り切る値段で出しているので、変えない。"""
    island = _island(game, landed=100, good="food")
    assert _rows(_sale(game, island, "once", 30, 800, "food")) == [(True, 100, None)]


def test_materials_kept_for_works_do_not_shrink_the_goods_on_the_market(
    game,  # noqa: F811
    monkeypatch,
):
    """決まった売りは、国の工事に要る分を残した量までしか出さない。その残す分だけ、市場に出す荷の
    売りまで減ることはない。"""
    monkeypatch.setattr(standing, "sellable", lambda *_: (40 * Q, "stock"))
    island = _island(game, landed=100)
    assert _rows(_sale(game, island, "standing", 70, 800)) == [(True, 60, PRICE), (False, 40, 800)]


@pytest.mark.parametrize(("sold", "left"), [(30, 70), (10, 90), (0, 100)])
def test_what_was_sold_leaves_the_goods_on_the_market(game, sold, left):  # noqa: F811
    """安い売りで売れた分は、市場に出す残りからも減る。売れ残りは、次のターンも市場に出す荷のまま。"""
    island = _island(game, landed=100)
    _sale(game, island, "standing", 30, 800)
    stock.take(island.warehouse, GOOD, sold * Q)
    Market._imports_left(island, {})
    assert trade.to_market(island)[GOOD] == left * Q
    clear(island)
    book = orders(game, island, 2)[GOOD]
    assert _rows(book) == [(True, left - 30, PRICE), (False, 30, 800)]


def test_goods_left_at_the_price_are_sold_at_the_nations_own(game, traded, monkeypatch):  # noqa: F811
    """ターンを通して: 契約で届いて売れ残る消費財を、国が値段の 6 割で毎ターン売りに出すと、出さない
    時より残りが減る。市場に出す残りは、倉庫の量を超えない。"""
    _no_warehouse_sales(monkeypatch)
    good, left = "consumer_goods", {}
    for own in (False, True):
        world = copy.deepcopy(traded[0])
        seller, buyer = world.islands[1], world.islands[2]
        trade.to_market(buyer).pop(good, None)
        stock.add(seller.warehouse, good, 10**4 * Q, world.turn, game.defs.goods)
        contract = _contract(world, seller, buyer, good, 300, 8)
        limit = buyer.economy.prices[good] * 6 // 10
        if own:
            payload = {"good": good, "kind": "sell", "quantity": 10**6, "limit": limit}
            standing.execute(buyer, payload, context(game))
        run_world(game, world, 10)
        assert contract["delivered"] > 0
        left[own] = trade.to_market(buyer).get(good, 0)
        assert left[own] <= stock.total(buyer.warehouse, good)
    assert left[True] < left[False]
