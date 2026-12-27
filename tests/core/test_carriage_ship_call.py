"""船を頼めない国の代わりに、船を貸している国が船を足す（SH-24。trade.contract_carriage、タブ 19）。

契約の荷を手配する国の海運業が船を頼めない間、足りない船を、船が出払っていて貸せなかった国のうち、自分
の造船所に頼める 1 国に数える。その国の海運業が、今の前注文の決まり（FX-60・FX-103・FX-110）のまま
頼む。
"""

from __future__ import annotations

import copy
from dataclasses import replace

import pytest

from hakoniwa_core import stock
from hakoniwa_core.economy import SEIZED, facility_entity
from hakoniwa_core.modules import trade as trade_stage
from hakoniwa_core.state import ACCOUNTING_SELF, OWNER_PRIVATE, Facility
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.trade import cells as route_cells
from hakoniwa_core.trade import contracts, island_state, orders, shipping_of, ships, weight
from hakoniwa_core.trade.contracts import BY_SELLER, SHIP_CALL
from hakoniwa_core.turn.relief import Relief
from hakoniwa_core.units import QUANTITY_SCALE, money_of
from tests.core.test_contract_carriage import (
    _deal,
    _idle,
    _load,
    _loads,
    _purse,
    carriage_off,  # noqa: F401
    carriage_on,  # noqa: F401
)
from tests.core.test_ship_orders import _set_money, _set_owners_spare
from tests.core.test_trade import _context, game, run, traded  # noqa: F401
from tests.core.test_trade_charter import _empty, _round

MILLI = QUANTITY_SCALE
YARDS = (1, 3, 4)  # 船を貸せる国（2 は船を手配する買い手）


def _yard(game, world, island_id):  # noqa: F811
    """島に、動いている民営の造船所を足す。船の値段は、造る費用を下回らないようにする（FX-110）。"""
    island = world.islands[island_id]
    used = {(f.x, f.y) for f in island.facilities}
    ground = game.defs.facilities["shipyard"]["terrain"]
    x, y = next((t.x, t.y) for t in island.tiles if (t.x, t.y) not in used and t.terrain in ground)
    number = max(f.id for f in island.facilities) + 1
    yard = Facility(number, "shipyard", x, y, "default", OWNER_PRIVATE, ACCOUNTING_SELF, built=True)
    yard.operating_rate = 1000
    island.facilities.append(yard)
    good = game.config.get("trade.ship_good")
    cost = orders._cost(island, game.defs, game.config, yard, world.turn + 1)
    island.economy.prices[good] = max(island.economy.prices[good], cost)
    return yard


def _rich(game, world, island_id):  # noqa: F811
    """島の海運業に、船を何隻も買えるお金を持たせる。"""
    island = world.islands[island_id]
    good = game.config.get("trade.ship_good")
    f = shipping_of(island, game.config)
    _set_money(island, facility_entity(f.id), money_of(island.economy.prices[good], 50 * MILLI))
    return f


def _short(game, world, island_id, months=12):  # noqa: F811
    """島の海運業に、直近 months ターン船が足りなかった記録を付ける。"""
    f = shipping_of(world.islands[island_id], game.config)
    f.economy["ships_short"] = [1] * months
    f.economy[orders.SHORT_LOAD] = [0] * months
    return f


def _crowded(game, traded, units=60):  # noqa: F811
    """買い手 2 が手配する契約の荷を、どの国の船も出払っていて外国の船が運ぶ世界。2 は船が足りないの
    に船を頼めない（島に造船所がない）。ほかの 3 国には造船所とお金がある。"""
    world = copy.deepcopy(traded[0])
    c = _deal(game, world, 1, 2, units)
    _purse(world, 2, 1, 10**6)
    for i in world.islands:
        world.islands[i].facilities = [
            f for f in world.islands[i].facilities if f.kind != "shipyard"
        ]
        f = shipping_of(world.islands[i], game.config)
        f.economy["ships_short"] = [0] * 12
        f.economy["rate"] = 200
        _idle(game, world, i, 0)
    for i in YARDS:
        _yard(game, world, i)
        _rich(game, world, i)
    _short(game, world, 2)
    return world, c


def _counted(r):
    """船の足りない印の付いた国と、数えた船の重さ。"""
    return {i: here.ship_short_load for i, here in r.islands.items() if here.ship_short}


def _need(game, world, c):  # noqa: F811
    """契約の荷を毎ターン運ぶのに要る船の重さ（往復の間ふさぐ分）。"""
    load = weight(game.defs, c["good"], c["qty"])
    cells = route_cells(world.islands[c["buyer"]], world.islands[c["seller"]])
    return load * 2 * cells // game.config.get("trade.ship_speed")


# --- 船を頼めない国 --------------------------------------------------------------------


@pytest.fixture(scope="module")
def two_islands(game):  # noqa: F811
    world = generate_world(7, 2, game.config, game.defs)
    run(game, world, 2)
    return world


def _firm(game, two_islands):  # noqa: F811
    """島 1 に造船所を足し、海運業に 12 ターン船が足りなかった記録とお金を持たせる。"""
    world = copy.deepcopy(two_islands)
    island = world.islands[1]
    yard = _yard(game, world, 1)
    f = _rich(game, world, 1)
    f.stock.pop(game.config.get("trade.ship_good"), None)
    _short(game, world, 1)
    return world, island, f, yard


def test_a_country_is_stuck_only_after_a_full_record_of_shortage(game, two_islands):  # noqa: F811
    """足りないと見る線は、船を頼む決まり（FX-60）と同じ: 12 ターン分の記録が揃い、その半分以上。船
    が届いて記録を数え直した直後の、1 ターンの不足では「頼めない」にしない。"""
    world, island, f, _ = _firm(game, two_islands)
    turn = world.turn + 1
    for record, stuck in (
        ([1], False),
        ([1] * 11, False),
        ([0] * 7 + [1] * 5, False),
        ([0] * 6 + [1] * 6, True),
        ([1] * 12, True),
    ):
        f.economy["ships_short"] = record
        assert orders.cannot_order(island, game.config, turn) is stuck, record


def test_an_order_in_time_or_a_new_ship_means_the_country_can_order(game, two_islands):  # noqa: F811
    world, island, f, yard = _firm(game, two_islands)
    turn = world.turn + 1
    assert orders.place(island, game.defs, game.config, f, turn) == MILLI
    [order] = yard.economy[orders.ORDERS]
    assert not orders.cannot_order(island, game.config, order["due"])
    assert orders.cannot_order(island, game.config, order["due"] + 1)  # 期日を過ぎた
    ships.add_ships(f, MILLI, order["due"] + 1)  # 市場で買った船が、この月に入った
    assert not orders.cannot_order(island, game.config, order["due"] + 1)


def test_no_working_shipping_firm_cannot_order(game, two_islands):  # noqa: F811
    world, island, f, _ = _firm(game, two_islands)
    f.economy["ships_short"] = [0] * 12
    turn = world.turn + 1
    assert not orders.cannot_order(island, game.config, turn)
    for key, value in (("closing", turn), (SEIZED, {"run": False})):
        f.economy[key] = value
        assert orders.cannot_order(island, game.config, turn), key
        f.economy.pop(key)
    island.facilities.remove(f)
    assert orders.cannot_order(island, game.config, turn)


def test_a_reorder_after_a_failed_one_waits_for_a_ship(  # noqa: F811
    game,  # noqa: F811
    two_islands,
    carriage_on,  # noqa: F811
    monkeypatch,
):
    """期日に届かず取り消した注文は、同じ月に頼み直す（FX-117 が切の形。入なら 12 ターンは頼まない。
    test_order_price.py）。期日前の注文があっても、船が入るまでは「頼めない」のまま。船が入ったら、その
    月から「頼める」。"""
    monkeypatch.setitem(game.config.raw["trade"]["order_price"], "enabled", False)
    world, island, f, yard = _firm(game, two_islands)
    config, turn = game.config, world.turn + 1
    orders.place(island, game.defs, config, f, turn)
    [first] = yard.economy[orders.ORDERS]
    late = first["due"] + config.get("trade.order_late_turns") + 1
    orders.run(island, game.defs, config, late)  # 1 隻も作れなかったので取り消す
    assert f.economy[orders.FAILED] == late
    assert orders.place(island, game.defs, config, f, late) == MILLI
    [again] = yard.economy[orders.ORDERS]
    for now in range(late, again["due"] + 1):
        assert orders.cannot_order(island, config, now), now
    stock.add(yard.stock, config.get("trade.ship_good"), MILLI, late, game.defs.goods)
    orders.run(island, game.defs, config, again["due"])  # 引き渡し
    ships.commission(island, game.defs, config, again["due"])  # 貿易の段の初めに船団へ入る
    assert orders.FAILED not in f.economy
    assert not orders.cannot_order(island, config, again["due"])
    f.economy["ships_short"] = [1]  # 次の月にまた足りなくても、記録が揃うまでは頼める国
    assert not orders.cannot_order(island, config, again["due"] + 1)


def test_an_unpaid_order_leaves_no_gap_until_the_next_one_arrives(game, two_islands, carriage_on):  # noqa: F811
    """代金を払えずに取り消した注文は、足りない船の記録を数え直すので、頼み直すのはちょうど
    trade.cost_turns ターン後になる。その間も、頼み直した注文の期日までも「頼めない」が切れない。"""
    world, island, f, yard = _firm(game, two_islands)
    config, turn = game.config, world.turn + 1
    orders.place(island, game.defs, config, f, turn)
    [order] = yard.economy[orders.ORDERS]
    stock.add(yard.stock, config.get("trade.ship_good"), MILLI, turn, game.defs.goods)
    _set_money(island, facility_entity(f.id), 0)
    _set_owners_spare(game, island, 0)
    orders.run(island, game.defs, config, order["due"])  # 作り上がったが、残りの代金を払えない
    failed = order["due"] + config.get("trade.order_late_turns") + 1
    orders.run(island, game.defs, config, failed)
    assert f.economy[orders.FAILED] == failed and "ships_short" not in f.economy
    _rich(game, world, 1)
    yard.stock.pop(config.get("trade.ship_good"))
    turns = config.get("trade.cost_turns")
    for now in range(failed, failed + turns + 5):
        if now > failed:
            orders.run(island, game.defs, config, now)
        placed = orders.place(island, game.defs, config, f, now)
        assert placed == (MILLI if now == failed + turns else 0), now
        assert orders.cannot_order(island, config, now), now
        f.economy["ships_short"] = [*f.economy.get("ships_short", []), 1][-turns:]


def test_a_failed_order_is_forgotten_when_no_ship_is_wanted_any_more(
    game,  # noqa: F811
    two_islands,
    carriage_on,  # noqa: F811
):  # noqa: F811
    world, island, f, _ = _firm(game, two_islands)
    f.economy["ships_short"] = [0] * 12
    turn = world.turn + 1
    f.economy[orders.FAILED] = turn
    turns = game.config.get("trade.cost_turns")
    orders.run(island, game.defs, game.config, turn + turns)
    assert orders.cannot_order(island, game.config, turn + turns)
    orders.run(island, game.defs, game.config, turn + turns + 1)
    assert not orders.cannot_order(island, game.config, turn + turns + 1)


def test_a_failed_order_is_not_recorded_when_the_switch_is_off(game, two_islands, carriage_off):  # noqa: F811
    world, island, f, yard = _firm(game, two_islands)
    orders.place(island, game.defs, game.config, f, world.turn + 1)
    [order] = yard.economy[orders.ORDERS]
    late = order["due"] + game.config.get("trade.order_late_turns") + 1
    orders.run(island, game.defs, game.config, late)
    assert not yard.economy.get(orders.ORDERS) and orders.FAILED not in f.economy


# --- 足りない船を数える国 ----------------------------------------------------------------


def test_a_lender_is_asked_for_ships_while_the_arranger_cannot_order(game, traded, carriage_on):  # noqa: F811
    """手配する国には「足りない」の印だけが残り、荷の重さは、運賃の一番安い国に数える。その国の海運業
    は、記録がたまると、足りない分の船を自分の造船所に頼む。"""
    world, c = _crowded(game, traded)
    shipping_of(world.islands[3], game.config).economy["rate"] = 100
    r = _load(game, world)
    need = _need(game, world, c)
    assert _counted(r) == {2: 0, 3: need}
    assert c[SHIP_CALL] == {"by": 3, "turn": r.turn, "load": need}
    f = _short(game, world, 3)
    f.economy[orders.SHORT_LOAD] = [need] * 12
    island = world.islands[3]
    capacity = game.config.get("trade.ship_capacity") * MILLI
    assert orders.place(island, game.defs, game.config, f, r.turn + 1) == (
        -(-need // capacity) * MILLI
    )


def test_the_arranger_counts_its_own_shortage_while_it_can_order(game, traded, carriage_on):  # noqa: F811
    world, c = _crowded(game, traded)
    shipping_of(world.islands[2], game.config).economy["ships_short"] = [0] * 12
    r = _load(game, world)
    assert _counted(r) == {2: _need(game, world, c)}
    assert SHIP_CALL not in c


def test_a_seller_who_carries_is_helped_too(game, traded, carriage_on):  # noqa: F811
    """売り手が船を手配する契約では、頼めないのは売り手。買い手の国も船を足せる。"""
    world, _ = _crowded(game, traded)
    contracts.contracts(world).clear()
    c = _deal(game, world, 2, 1, 60, currency=2, carriage=BY_SELLER)
    _purse(world, 1, 2, 10**6)
    shipping_of(world.islands[1], game.config).economy["rate"] = 100
    r = _load(game, world)
    assert _counted(r) == {2: 0, 1: _need(game, world, c)}


@pytest.mark.parametrize(
    "why",
    [
        "no_yard",
        "dear_yard",
        "not_lending",
        "dear_freight",
        "no_fuel",
        "no_ship",
        "stuck",
        "seized",
    ],
)
def test_only_a_country_whose_ships_are_all_out_and_can_order_is_asked(  # noqa: F811
    game,  # noqa: F811
    traded,  # noqa: F811
    carriage_on,  # noqa: F811
    why,
):
    """運賃の一番安い国でも、自分の造船所に船を頼めない・貸さない・外国の船より高い・足りないのが燃料・
    船を 1 隻も持たない国には数えない。"""
    world, c = _crowded(game, traded)
    config, island = game.config, world.islands[4]  # 市場経済（船の値段の上限 FX-110 が働く）
    f = shipping_of(island, config)
    f.economy["rate"] = 100
    assert set(_counted(_load(game, copy.deepcopy(world)))) == {2, 4}
    [yard] = [x for x in island.facilities if x.kind == "shipyard"]
    if why == "no_yard":
        island.facilities.remove(yard)
    elif why == "dear_yard":  # 造る費用が、船の値段の上限（FX-110）より高い
        yard.economy["wage"] = 10**6
    elif why == "not_lending":
        island.policy.lend_ships = False
    elif why == "dear_freight":
        r = _round(game, world)
        ends = world.islands[2], world.islands[1]
        f.economy["rate"] = 2 * r._foreign_carrier_freight(*ends, 60 * MILLI) // 60
    elif why == "no_fuel":  # 空いた船があるのに、燃料がない
        f.economy["busy"] = {}
        for good in config.get("trade.ship_fuel"):
            f.stock.pop(good, None)
    elif why == "no_ship":
        _empty(game, world, 4)
        f.economy.pop("rate")
    elif why == "stuck":
        _short(game, world, 4)
    elif why == "seized":
        f.economy[SEIZED] = {"run": True, "claims": {}}
    r = _load(game, world)
    assert set(_counted(r)) == {2, 1}, why  # 次に安い国（同じ運賃なら、積む港のある売り手）


def test_the_shortage_stays_with_the_arranger_when_no_country_can_add(game, traded, carriage_on):  # noqa: F811
    world, c = _crowded(game, traded)
    for i in YARDS:
        world.islands[i].facilities = [
            f for f in world.islands[i].facilities if f.kind != "shipyard"
        ]
    r = _load(game, world)
    assert _counted(r) == {2: _need(game, world, c)} and SHIP_CALL not in c


def test_the_country_asked_before_is_kept_while_it_can_order(game, traded, carriage_on):  # noqa: F811
    """毎月選び直すと、どの国の記録も半分に届かない。前に数えた国は、もっと安い国ができても替えない。船を
    頼めなくなったら替える。しばらく数えなかったら忘れる。"""
    world, c = _crowded(game, traded)
    turns = game.config.get("trade.cost_turns")
    c[SHIP_CALL] = {"by": 4, "turn": world.turn, "load": 1}
    shipping_of(world.islands[3], game.config).economy["rate"] = 100
    kept = copy.deepcopy(world)
    assert set(_counted(_load(game, kept))) == {2, 4}
    _short(game, world, 4)
    stuck = copy.deepcopy(world)
    assert set(_counted(_load(game, stuck))) == {2, 3}
    # 足りない船がない間も、12 ターンは覚えている
    for i in world.islands:
        shipping_of(world.islands[i], game.config).economy["busy"] = {}
    for ago, remembered in ((turns - 1, True), (turns, False)):
        calm = copy.deepcopy(world)
        [mine] = [x for x in contracts.contracts(calm) if x["id"] == c["id"]]
        mine[SHIP_CALL]["turn"] = world.turn + 1 - ago
        r = _load(game, calm)
        assert _counted(r) == {} and (SHIP_CALL in mine) is remembered, ago


@pytest.mark.parametrize("busy", [True, False])
def test_a_country_left_out_neither_lends_nor_is_asked(game, traded, carriage_on, busy):  # noqa: F811
    """計算し直しで外した国（タブ 12 GT-54）は、その月は契約の荷に船を貸さず、足りない船を代わりに
    頼む国にもならない。"""
    lent = []
    for out in ((), (3,)):
        world, c = _crowded(game, traded)
        c[SHIP_CALL] = {"by": 3, "turn": world.turn, "load": 1}
        if not busy:
            _idle(game, world, 3, 5_000)
        relief = Relief(no_trade=frozenset(out))
        r = trade_stage._Round(world, replace(_context(game, world), relief=relief))
        r._contracts()
        r.carriage.finish()
        assert c["delivered"] == c["qty"]  # 荷は、ほかの船で届く
        lent.append(3 in [carrier for carrier, _ in _loads(c)])
        if busy:
            assert (c[SHIP_CALL]["by"] == 3) is (not out)
    assert lent == [not busy, False]


def test_a_country_ready_to_order_goes_before_a_cheaper_one(game, traded, carriage_on):  # noqa: F811
    """選び直す時は、船 1 隻の代金を払えて、動いている造船所のある国を先にする。"""
    world, _ = _crowded(game, traded)
    for i, rate in ((1, 100), (3, 150), (4, 200)):
        shipping_of(world.islands[i], game.config).economy["rate"] = rate
    poor = world.islands[1]
    _set_money(poor, facility_entity(shipping_of(poor, game.config).id), 0)
    _set_owners_spare(game, poor, 0)
    [yard] = [f for f in world.islands[3].facilities if f.kind == "shipyard"]
    yard.operating_rate = 0
    assert set(_counted(_load(game, copy.deepcopy(world)))) == {2, 4}
    # 止まった造船所でも、渡せる船を持っていれば、すぐ頼める
    stock.add(yard.stock, game.config.get("trade.ship_good"), MILLI, world.turn, game.defs.goods)
    assert set(_counted(_load(game, world))) == {2, 3}


def test_an_island_without_a_shipping_firm_keeps_the_signal_for_a_new_one(  # noqa: F811
    game,  # noqa: F811
    traded,  # noqa: F811
    carriage_on,  # noqa: F811
):
    """海運業のない国は、貸す国に船を足してもらう間も、再参入の合図（W-308）に使う荷の重さを残す。"""
    world, c = _crowded(game, traded)
    island = world.islands[2]
    island.facilities.remove(shipping_of(island, game.config))
    shipping_of(world.islands[3], game.config).economy["rate"] = 100
    r = _load(game, world)
    need = _need(game, world, c)
    assert _counted(r) == {2: need, 3: need}
    r._close({}, {})
    assert island_state(island)["reentry_short_load"] == need
    helper = shipping_of(world.islands[3], game.config)
    assert helper.economy["ships_short"][-1] == 1
    assert helper.economy[orders.SHORT_LOAD][-1] == need


def test_a_new_arranger_starts_afresh(game, traded, carriage_on):  # noqa: F811
    """船を手配する側を変えた契約では、前の手配する国のために数えた国を忘れる。"""
    world, c = _crowded(game, traded)
    c[SHIP_CALL] = {"by": 4, "turn": world.turn, "load": 1}
    terms = {"qty": c["qty"], "price": c["price"], "turns": None, "indefinite": None}
    change = {"id": 1, "contract": c["id"], "proposer": 1, "carriage": BY_SELLER, **terms}
    contracts._apply_change(world, c, change, world.turn + 1)
    assert c["carriage"] == BY_SELLER and SHIP_CALL not in c
