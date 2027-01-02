"""圏の市場の荷の船の順（SH-27。trade.bloc_cheapest_ships。タブ 19）。

入なら、買い手の船に載らない圏の荷を、契約の荷（SH-01）と同じに、買い手の払う運賃の安い国の船から載せ、
外国の船より高い船は使わない。切なら前のまま、売り手の国の船、売り手に近い国の船の順（FX-56）。
"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core.diplomacy import war
from hakoniwa_core.military import naval
from hakoniwa_core.modules import trade as trade_stage
from hakoniwa_core.modules.trade import FOREIGN, check
from hakoniwa_core.trade import blocs, shipping_of
from hakoniwa_core.trade import cells as route_cells
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.trade import money as fxmoney
from hakoniwa_core.units import BASIS
from tests.core.test_carriage_war import _watch
from tests.core.test_min_shipment import GOOD, LOT, whole  # noqa: F401
from tests.core.test_trade import game, traded  # noqa: F401
from tests.core.test_trade import run as run_world
from tests.core.test_trade_charter import _empty, _round

MUCH = 10**8  # どの国の空いた船を合わせても載りきらない量


@pytest.fixture
def cheapest_on(game, monkeypatch):  # noqa: F811
    monkeypatch.setitem(game.config.raw["trade"], "bloc_cheapest_ships", True)


@pytest.fixture
def world(game, traded):  # noqa: F811
    """1 つの貿易圏の 4 島。決済通貨は島 1 の通貨で、どの国の通貨も同じ値打ち、船の運賃も同じ。"""
    out = copy.deepcopy(traded[0])
    [bloc] = blocs.blocs(out)
    assert bloc["members"] == [1, 2, 3, 4] and bloc["currency"] == 1
    for island in out.islands.values():
        if island.id != 1:
            fxrates.rates(island)["1"] = BASIS
    _rates(game, out, {i: 500 for i in out.islands})
    return out


def _rates(game, world, rates):  # noqa: F811
    """船の運賃（荷 1 トン・1 区画。船の国の通貨）を置く。"""
    for i, rate in rates.items():
        shipping_of(world.islands[i], game.config).economy["rate"] = rate


def _parts(game, world, buyer, seller, qty, good="coal"):  # noqa: F811
    """圏の荷 qty の船の割り当て: [(船の国, 量)]。"""
    [bloc] = blocs.blocs(world)
    r = _round(game, world)
    parts = r._carriage(bloc, world.islands[buyer], world.islands[seller], good, qty)
    return [(carrier.id, got) for carrier, got in parts]


def _carriers(game, world, buyer, seller, qty=MUCH):  # noqa: F811
    return [i for i, _ in _parts(game, world, buyer, seller, qty)]


def _room(game, world, carrier, buyer, seller):  # noqa: F811
    r = _round(game, world)
    return r._room_on(world.islands[carrier], world.islands[buyer], world.islands[seller], "coal")


def test_default_is_off(game):  # noqa: F811
    assert game.config.get("trade.bloc_cheapest_ships") is False


def test_bloc_cargo_goes_on_the_cheapest_ships(game, world, cheapest_on):  # noqa: F811
    """買い手の船の次は、運賃の安い国の船から、空いている分だけ載せる。売り手の国の船も、高ければ後になる。
    載りきらない残りは外国の船。"""
    _rates(game, world, {1: 600, 3: 550, 4: 400})
    _empty(game, world, 2)
    rooms = {i: _room(game, world, i, 2, 1) for i in (1, 3, 4)}
    assert all(0 < room < MUCH for room in rooms.values())
    assert _parts(game, world, 2, 1, 1_000) == [(4, 1_000)]
    assert _parts(game, world, 2, 1, MUCH) == [
        (4, rooms[4]),
        (3, rooms[3]),
        (1, rooms[1]),
        (FOREIGN.id, MUCH - sum(rooms.values())),
    ]


def test_the_order_ignores_freight_when_the_switch_is_off(game, world):  # noqa: F811
    """切なら前のまま: 売り手の国の船が高くても先に、ほかの国は売り手に近い順に使う。"""
    _rates(game, world, {1: 600, 3: 400, 4: 550})
    _empty(game, world, 2)
    seller = world.islands[1]
    assert route_cells(world.islands[4], seller) < route_cells(world.islands[3], seller)
    assert _carriers(game, world, 2, 1) == [1, 4, 3, FOREIGN.id]


def test_the_switch_needs_the_contract_cargo_ships(  # noqa: F811
    game,  # noqa: F811
    world,
    cheapest_on,
    monkeypatch,
):
    """契約の荷の船（SH-01）が切の世界では、入にしても前の順のまま。"""
    monkeypatch.setitem(game.config.raw["trade"]["contract_carriage"], "enabled", False)
    _rates(game, world, {1: 600, 3: 400, 4: 550})
    _empty(game, world, 2)
    assert _carriers(game, world, 2, 1) == [1, 4, 3, FOREIGN.id]


def test_the_buyers_own_ships_come_first(game, world, cheapest_on):  # noqa: F811
    """買い手の船は、ほかの国の船より高くても先に使う。足りない分だけを、安い国の船に頼む。"""
    _rates(game, world, {1: 600, 2: 5_000, 3: 550, 4: 400})
    own = _room(game, world, 2, 2, 1)
    assert _parts(game, world, 2, 1, own) == [(2, own)]
    assert _parts(game, world, 2, 1, own + 1_000) == [(2, own), (4, 1_000)]


def test_freights_are_compared_in_the_money_the_buyer_pays(game, world, cheapest_on):  # noqa: F811
    """運賃は、船の国の通貨の数でなく、買い手が払う決済通貨に直して比べる。"""
    _rates(game, world, {1: 450, 3: 300, 4: 800})
    fxrates.rates(world.islands[3])["1"] = BASIS // 2  # 島 3 の通貨は決済通貨の 2 倍の値打ち: 600
    fxrates.rates(world.islands[4])["1"] = BASIS * 2  # 島 4 の通貨は半分の値打ち: 400
    _empty(game, world, 2)
    assert _carriers(game, world, 2, 1) == [4, 1, 3, FOREIGN.id]


def test_equal_freights_go_to_the_nearest_then_the_lowest_number(game, world, cheapest_on):  # noqa: F811
    """運賃が同じなら積む港に近い国、それも同じなら島の番号の順。"""

    def away(carrier, seller):
        return route_cells(world.islands[carrier], world.islands[seller])

    assert away(1, 3) < away(4, 3) and away(2, 1) == away(4, 1)
    other = copy.deepcopy(world)
    _empty(game, world, 2)
    assert _carriers(game, world, 2, 3) == [3, 1, 4, FOREIGN.id]
    _empty(game, other, 3)
    assert _carriers(game, other, 3, 1) == [1, 2, 4, FOREIGN.id]


def test_ships_dearer_than_the_foreign_ships_are_not_used(  # noqa: F811
    game,  # noqa: F811
    world,
    cheapest_on,
    monkeypatch,
):
    """外国の船と同じ運賃までは使い、それより高い船は使わず、残りを外国の船に頼む。外国の船が来ない設定で
    は、高い船も最後に使う。"""
    _empty(game, world, 2)
    r = _round(game, world)
    buyer, seller = world.islands[2], world.islands[1]
    foreign = r._foreign_carrier_freight(buyer, seller, 10**6)
    even = foreign // route_cells(buyer, seller) // 1_000  # 荷 1 トン・1 区画の運賃
    _rates(game, world, {1: even + 50, 3: even - 50, 4: 2 * even})
    assert _carriers(game, world, 2, 1) == [3, FOREIGN.id]
    monkeypatch.setitem(game.config.raw["trade"]["foreign_carrier"], "enabled", False)
    assert _carriers(game, world, 2, 1) == [3, 1, 4]


def test_war_risk_raises_the_freight_of_the_foreign_ships(game, world, cheapest_on, monkeypatch):  # noqa: F811
    """外国の船の運賃に戦争の危険の上乗せが付く海では、上乗せの付いた運賃より安い船まで使う。"""
    _empty(game, world, 2)
    r = _round(game, world)
    buyer, seller = world.islands[2], world.islands[1]
    even = r._foreign_carrier_freight(buyer, seller, 10**6) // route_cells(buyer, seller) // 1_000
    _rates(game, world, {1: even * 3 // 2, 3: even * 5 // 2, 4: even - 50})
    assert _carriers(game, world, 2, 1) == [4, FOREIGN.id]

    def half(self, buyer, seller, flag):  # 外国の船は 2 回に 1 回沈む海: 運賃は 2 倍
        return 0.5 if flag == naval.NO_FLAG else 0.0

    monkeypatch.setattr(trade_stage._Round, "_sink_risk", half)
    assert _carriers(game, world, 2, 1) == [4, 1, FOREIGN.id]


def test_the_rates_compared_follow_the_freight_paid(game, world, cheapest_on):  # noqa: F811
    """比べる運賃の高さ（_hire_rate）は、荷の運賃として払う額と、どの国の船でも外国の船でも同じ割合になる。"""
    _rates(game, world, {1: 450, 2: 700, 3: 300, 4: 800})
    fxrates.rates(world.islands[3])["1"] = BASIS // 3
    fxrates.rates(world.islands[4])["1"] = BASIS * 7
    r = _round(game, world)
    for buyer, seller in ((2, 1), (3, 4), (1, 3)):
        b, s = world.islands[buyer], world.islands[seller]
        ships_ = [o for o in world.islands.values() if o.id != buyer] + [FOREIGN]
        paid = [
            r._foreign_freight(c, b, s, "coal", 10**12, 1) / r._hire_rate(c, b, 1) for c in ships_
        ]
        assert paid == pytest.approx([paid[0]] * len(paid), rel=1e-4)


def test_only_countries_that_may_lend_are_asked(game, world, cheapest_on):  # noqa: F811
    """運賃が一番安くても、船を貸さない国、荷の買い手か売り手と戦っている国、その財を禁輸している国の船は
    使わない。売り手の国が貸さない時も同じ。"""
    _rates(game, world, {1: 600, 3: 400, 4: 550})
    _empty(game, world, 2)
    assert _carriers(game, world, 2, 1) == [3, 4, 1, FOREIGN.id]
    closed = copy.deepcopy(world)
    closed.islands[3].policy.lend_ships = closed.islands[1].policy.lend_ships = False
    assert _carriers(game, closed, 2, 1) == [4, FOREIGN.id]
    fighting = copy.deepcopy(world)
    war.declare(fighting, 3, 1, fighting.turn)
    assert _carriers(game, fighting, 2, 1) == [4, 1, FOREIGN.id]
    embargo = copy.deepcopy(world)
    embargo.islands[3].policy.embargoes["2"] = []  # 島 3 は島 2 との取引を全部止めている
    assert _carriers(game, embargo, 2, 1) == [4, 1, FOREIGN.id]


def test_cheap_ships_are_not_sent_where_they_would_be_sunk(game, world, cheapest_on):  # noqa: F811
    """運賃が一番安くても、沈められうる海を通る荷には出さない（SH-07）。"""
    war.declare(world, 4, 3, world.turn)
    _watch(world, game, 4, 2, 6)  # 島 3 と戦う島 4 の艦隊が、買い手の島の沖を見張る
    _rates(game, world, {1: 600, 3: 400, 4: 550})
    _empty(game, world, 2)
    assert _carriers(game, world, 2, 1) == [4, 1, FOREIGN.id]


def test_a_cargo_smaller_than_a_unit_is_not_left_on_the_cheapest_ship(  # noqa: F811
    game,  # noqa: F811
    world,
    cheapest_on,
    monkeypatch,
    whole,  # noqa: F811
):
    """荷の 1 口（MK-53）の決まりは、安い順でも同じ: 空きが 1 口に満たない船は飛ばし、1 口に満たない
    端が残るなら、次の船に 1 口を残す。"""
    _rates(game, world, {1: 600, 3: 550, 4: 400})
    [bloc] = blocs.blocs(world)
    buyer, seller = world.islands[2], world.islands[1]
    r = _round(game, world)

    def loads(qty, room):
        monkeypatch.setattr(r, "_room_on", lambda carrier, *a: room.get(carrier.id, 0))
        return [(c.id, q) for c, q in r._carriage(bloc, buyer, seller, GOOD, qty)]

    assert loads(400, {4: 135, 3: 119}) == [(4, 135), (3, 119), (FOREIGN.id, 146)]
    assert loads(400, {4: LOT - 1, 3: 119}) == [(3, 119), (FOREIGN.id, 281)]
    monkeypatch.setattr(r, "_foreign_on", lambda: False)
    assert loads(150, {4: 135, 3: 119}) == [(4, 110), (3, LOT)]
    assert loads(150, {4: 135, 3: LOT - 1}) == [(4, 135)]


def test_the_world_hires_in_order_of_freight(game, world, cheapest_on, monkeypatch):  # noqa: F811
    """世界を何ターンか進めても、借りた船は運賃の安い順で、空いていて安い船を飛ばさず、外国の船より高い船は
    使わない。外貨と帳簿の突き合わせは合う。"""
    _empty(game, world, 2)
    hired = []
    carriage = trade_stage._Round._carriage

    def spy(self, bloc, buyer, seller, good, qty):
        lent = [o for o in self.world.islands.values() if o.id != buyer.id]
        free = {o.id: self._room_on(o, buyer, seller, good) for o in lent}
        parts = carriage(self, bloc, buyer, seller, good, qty)
        rest = qty - sum(q for c, q in parts if c.id == buyer.id)
        if rest > 0 and self._dock(buyer):

            def cost(carrier):  # 端数の丸めで順が入れ替わらないよう、大きな荷の運賃で比べる
                return self._foreign_freight(carrier, buyer, seller, good, MUCH, bloc["currency"])

            used = {c.id: q for c, q in parts if c.id != buyer.id}
            costs = [cost(c) for c, _ in parts if c.id != buyer.id]
            assert costs == sorted(costs)
            for o in lent:
                if used and cost(o) < max(costs):  # 安い船は、空いている分を使い切っている
                    assert used.get(o.id, 0) == free[o.id]
            hired.extend(i for i in used if i != FOREIGN.id)
        return parts

    monkeypatch.setattr(trade_stage._Round, "_carriage", spy)

    def each(w):
        assert check(w) == []
        assert fxmoney.reconcile(w) == []

    run_world(game, world, 6, each)
    assert hired
