"""他国の造船所への船の前注文（FX-99。2026-12-08、本人のカード「他国の造船所に注文」。W-336）:
島に造船所のない海運業は、同じ貿易圏の他国の造船所に船を注文し、圏の決済通貨で手付け・建造の間・
引き渡しに分けて払う。作り上げて払い終えた船は造船所の島を出て、航海のターン数の後に着き、船団に入る
（hakoniwa_core/trade/orders_abroad.py）。
"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core import ledger, stock
from hakoniwa_core.economy import SEIZED, facility_entity
from hakoniwa_core.game import load_game
from hakoniwa_core.state import ACCOUNTING_SELF, OWNER_PRIVATE, Facility
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.trade import balance, blocs, orders, shipping_of, ships
from hakoniwa_core.trade import money as fxmoney
from hakoniwa_core.trade import orders_abroad as abroad
from hakoniwa_core.units import QUANTITY_SCALE, money_of, round_money
from tests.core.test_trade import run

MILLI = QUANTITY_SCALE


@pytest.fixture(scope="module")
def game():
    return load_game()


@pytest.fixture(scope="module")
def base(game):
    """貿易の始まった2島（2ターン回した）。試験ごとに写す。"""
    world = generate_world(7, 2, game.config, game.defs)
    run(game, world, 2)
    return world


def _add_yard(game, island):
    used = {(x.x, x.y) for x in island.facilities}
    x, y = next(
        (t.x, t.y)
        for t in island.tiles
        if (t.x, t.y) not in used and t.terrain in game.defs.facilities["shipyard"]["terrain"]
    )
    yard = Facility(
        id=max(x.id for x in island.facilities) + 1,
        kind="shipyard",
        x=x,
        y=y,
        owner=OWNER_PRIVATE,
        accounting=ACCOUNTING_SELF,
        built=True,
    )
    island.facilities.append(yard)
    return yard


def _setup(game, base, rep=1, bloc=True):
    """島2に民営の造船所を足し、島1（造船所なし）の海運業に船が足りない記録（1.5 隻分）とお金を
    持たせる。bloc なら2島で圏を作る（rep が代表で、その島の通貨で決済）。"""
    world = copy.deepcopy(base)
    config = game.config
    buyer_island, yard_island = world.islands[1], world.islands[2]
    if bloc:
        blocs.create(world, world.islands[rep], "試験の圏", True, world.turn)
        (b,) = blocs.blocs(world)
        assert blocs.join(world, world.islands[3 - rep], b) is None
    yard = _add_yard(game, yard_island)
    f = shipping_of(buyer_island, config)
    turns = config.get("trade.cost_turns")
    f.economy["ships_short"] = [1] * turns
    f.economy[orders.SHORT_LOAD] = [config.get("trade.ship_capacity") * 1500] * turns
    f.stock.pop(config.get("trade.ship_good"), None)
    price = buyer_island.economy.prices[config.get("trade.ship_good")]
    ledger.pay(
        buyer_island,
        ledger.GOV,
        facility_entity(f.id),
        money_of(price, 3 * MILLI),
        "capital_injection",
    )
    return world, buyer_island, yard_island, f, yard


def _place(game, world, island, f, turn):
    """前の貿易の段 → 市場の段 → 貿易の段の順に、注文を出す。"""
    moves = abroad.Moves()
    abroad.settle(world, game.defs, game.config, turn - 1, [1, 2], moves)
    assert orders.place(island, game.defs, game.config, f, turn) == 0
    abroad.settle(world, game.defs, game.config, turn, [1, 2], moves)
    return moves


def test_shipping_without_a_yard_orders_from_a_bloc_partner_and_pays_a_deposit(game, base):
    world, island, yard_island, f, yard = _setup(game, base)
    config = game.config
    turn = world.turn + 1
    before = ledger.money(island, facility_entity(f.id))
    _place(game, world, island, f, turn)
    (order,) = yard.economy[orders.ORDERS]
    assert orders.foreign(order)
    assert order["island"] == 1 and order["currency"] == 1 and order["qty"] == 2 * MILLI
    value = money_of(order["price"], 2 * MILLI)
    assert order["paid"] == round_money(value * config.get("trade.order_deposit"))
    # 決済通貨（島1の通貨）で払い、造船所は外貨として受け取る
    assert before - ledger.money(island, facility_entity(f.id)) == order["paid"]
    assert fxmoney.holding(yard_island, facility_entity(yard.id), 1) == order["paid"]
    assert orders.on_order(island, f) == 2 * MILLI
    assert order["voyage"] == abroad.voyage(config, yard_island, island)
    # 注文済みの船は二重に頼まない
    assert orders.place(island, game.defs, config, f, turn + 1) == 0
    assert orders.ABROAD_WANT not in f.economy
    # 国際収支: 海運業の島は財の支払い、造船所の島は財の受け取り
    assert balance.CURRENT[abroad.KIND] == "goods"
    assert abroad.fx_needs(world, game.defs, config, island, turn) is None  # 自国通貨で払う


def test_without_a_bloc_partner_yard_shipping_buys_on_the_market(game, base):
    world, island, _, f, _ = _setup(game, base, bloc=False)
    abroad.settle(world, game.defs, game.config, world.turn, [1, 2], abroad.Moves())
    assert orders.ABROAD_OK not in f.economy
    assert orders.place(island, game.defs, game.config, f, world.turn + 1) == -1


def test_order_abroad_off_buys_on_the_market(game, base):
    world, island, _, f, _ = _setup(game, base)
    config = copy.deepcopy(game.config)
    config.raw["trade"]["order_abroad"] = False
    f.economy[orders.ABROAD_OK] = True
    assert orders.place(island, game.defs, config, f, world.turn + 1) == -1


def test_yard_builds_the_order_and_the_ships_sail_to_the_buyer(game, base):
    world, island, yard_island, f, yard = _setup(game, base)
    config = game.config
    good = config.get("trade.ship_good")
    turn = world.turn + 1
    _place(game, world, island, f, turn)
    (order,) = yard.economy[orders.ORDERS]
    value = money_of(order["price"], order["qty"])
    # 造船所の島の市場の段は、他国の注文の分も作った船を取り置く（払い・引き渡しはしない）
    stock.add(yard.stock, good, MILLI, turn, game.defs.goods)
    orders.run(yard_island, game.defs, config, turn + 1)
    assert order["built"] == MILLI
    assert orders.reserved(config, yard, good) == MILLI
    deposit = order["paid"]
    abroad.settle(world, game.defs, config, turn + 1, [1, 2], abroad.Moves())
    share = config.get("trade.order_deposit") + config.get("trade.order_progress") / 2
    assert order["paid"] == round(value * share) > deposit
    assert f.economy[orders.ABROAD_DUE] > 0  # 次の支払いの見込み（自国通貨）
    stock.add(yard.stock, good, MILLI, turn + 1, game.defs.goods)
    orders.run(yard_island, game.defs, config, turn + 2)
    moves = abroad.Moves()
    abroad.settle(world, game.defs, config, turn + 2, [1, 2], moves)
    assert orders.ORDERS not in yard.economy  # 出港した
    assert stock.total(yard.stock, good) == 0
    assert moves.exports[2] > 0
    (ship,) = f.economy[orders.INBOUND]
    assert ship["qty"] == 2 * MILLI and ship["arrive"] == turn + 2 + order["voyage"]
    assert orders.on_order(island, f) == 2 * MILLI  # 航海の間も注文済みに数える
    abroad.arrive(world, config, ship["arrive"] - 1, [1, 2], moves)
    assert stock.total(f.stock, good) == 0  # まだ航海中
    abroad.arrive(world, config, ship["arrive"], [1, 2], moves)
    assert stock.total(f.stock, good) == 2 * MILLI
    assert orders.INBOUND not in f.economy and orders.ABROAD not in f.economy
    assert moves.imports[1] == order["cost"] == value


def test_late_order_is_cancelled_and_the_prepayment_is_refunded(game, base):
    world, island, yard_island, f, yard = _setup(game, base)
    config = game.config
    turn = world.turn + 1
    _place(game, world, island, f, turn)
    (order,) = yard.economy[orders.ORDERS]
    paid = order["paid"]
    before = ledger.money(island, facility_entity(f.id))
    late = order["due"] + config.get("trade.order_late_turns") + 1
    abroad.settle(world, game.defs, config, late, [1, 2], abroad.Moves())
    assert orders.ORDERS not in yard.economy
    assert ledger.money(island, facility_entity(f.id)) - before == paid
    assert fxmoney.holding(yard_island, facility_entity(yard.id), 1) == 0
    assert orders.on_order(island, f) == 0


def test_order_of_a_bankrupt_shipping_line_is_cancelled_without_refund(game, base):
    world, island, yard_island, f, yard = _setup(game, base)
    config = game.config
    turn = world.turn + 1
    _place(game, world, island, f, turn)
    (order,) = yard.economy[orders.ORDERS]
    f.economy[SEIZED] = {"bank": None, "since": turn + 1, "claims": {}}
    abroad.settle(world, game.defs, config, turn + 1, [1, 2], abroad.Moves())
    assert orders.ORDERS not in yard.economy
    assert fxmoney.holding(yard_island, facility_entity(yard.id), 1) == order["paid"]


def test_demolished_yard_refunds_the_foreign_buyer_in_the_trade_stage(game, base):
    world, island, yard_island, f, yard = _setup(game, base)
    config = game.config
    turn = world.turn + 1
    _place(game, world, island, f, turn)
    (order,) = yard.economy[orders.ORDERS]
    before = ledger.money(island, facility_entity(f.id))
    orders.cancel_all(yard_island, config, yard)
    assert orders.ORDERS not in yard.economy
    abroad.settle(world, game.defs, config, turn + 1, [1, 2], abroad.Moves())
    assert ledger.money(island, facility_entity(f.id)) - before == order["paid"]
    assert orders.on_order(island, f) == 0


def test_turns_run_with_foreign_orders_in_the_settlement_currency(game, base):
    """決済通貨が造船所の島の通貨のとき、海運業は為替の段で決済通貨を買って払い、船が着いて船団に
    入る。ターンの帳簿の確かめ（記録の段）と世界の外貨の確かめが通る。"""
    world, island, yard_island, f, yard = _setup(game, base, rep=2)
    config = game.config
    good = config.get("trade.ship_good")
    run(game, world, 2)  # 1 ターン目の貿易の段で注文できると知り、2 ターン目に注文する
    f = shipping_of(island, config)
    yard = yard_island.facility(yard.id)
    assert f.economy.get("ships_wanted", 0) == 0  # 市場では買わない
    (order,) = [o for o in yard.economy.get(orders.ORDERS, []) if orders.foreign(o)]
    assert order["currency"] == 2 and order["paid"] > 0
    stock.add(yard.stock, good, order["qty"], world.turn, game.defs.goods)
    fleet = ships.fleet(f)
    run(game, world, 2 + order["voyage"])
    f = shipping_of(island, config)
    assert ships.fleet(f) >= fleet + order["qty"] - MILLI  # 届いた船は船団に入る
    assert not fxmoney.reconcile(world)
