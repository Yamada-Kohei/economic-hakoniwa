"""港のない島のはしけ（trade.lighter。2026-12-06 本人の決め「他国の船を借りる＋浜から
はしけで少しだけ揚げる」）: 港を失った島にも、外国の船や圏の他国の船が沖に泊まり、はしけで
少しだけ積み下ろしする。"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core.modules.trade import FOREIGN, check
from hakoniwa_core.trade import blocs, cells, lighters, port_of, ships, world_state
from hakoniwa_core.trade import money as fxmoney
from hakoniwa_core.units import QUANTITY_SCALE
from tests.core.test_trade import game, traded  # noqa: F401
from tests.core.test_trade import run as run_world
from tests.core.test_trade_charter import _round


@pytest.fixture
def lighter_on(game, monkeypatch):  # noqa: F811
    monkeypatch.setitem(game.config.raw["trade"]["lighter"], "enabled", True)


def _no_port(game, island):  # noqa: F811
    kind = game.config.get("trade.port_facility")
    island.facilities = [f for f in island.facilities if f.kind != kind]
    assert port_of(island, game.config) is None


@pytest.fixture
def lighter_off(game, monkeypatch):  # noqa: F811
    monkeypatch.setitem(game.config.raw["trade"]["lighter"], "enabled", False)


def test_default_is_on(game):  # noqa: F811
    """12-06 に入にした（測り lighter2-1206 で線 4 本とも合格）。"""
    assert game.config.get("trade.lighter.enabled") is True


def test_no_port_island_cannot_trade_without_lighters(game, lighter_off, traded):  # noqa: F811
    world = copy.deepcopy(traded[0])
    [bloc] = blocs.blocs(world)
    buyer, seller = world.islands[1], world.islands[2]
    _no_port(game, buyer)
    r = _round(game, world)
    assert not lighters(buyer, game.config)
    assert r._carriage(bloc, buyer, seller, "coal", 1000) == []
    assert r._reach(buyer, bloc, "coal") == 0
    assert r._port_room(buyer, "coal") == 0


def test_lighters_carry_a_little_at_a_higher_freight(game, lighter_on, traded):  # noqa: F811
    world = copy.deepcopy(traded[0])
    [bloc] = blocs.blocs(world)
    buyer, seller = world.islands[1], world.islands[2]
    _no_port(game, buyer)
    # 海の上の荷があると、積み出せる量はその分だけ減る（下で見る）ので、荷のない所から始める
    state = world_state(world)
    state["shipments"] = [s for s in state["shipments"] if s["to"] != buyer.id]
    r = _round(game, world)
    assert lighters(buyer, game.config) and not lighters(seller, game.config)
    # 自分の船は港がないので使えず、外国の船（と圏の他国の船）で運ぶ
    parts = r._carriage(bloc, buyer, seller, "coal", 1000)
    assert parts and all(c is FOREIGN or c.id != buyer.id for c, _ in parts)
    assert r._reach(buyer, bloc, "coal") > 0
    # 積み下ろしは 1 ターンに capacity トンまで（石炭は 1 単位 1 トン）
    capacity = game.config.get("trade.lighter.capacity")
    assert ships.island_capacity(buyer, game.config) == capacity
    assert r._port_room(buyer, "coal") == capacity * QUANTITY_SCALE
    # 運賃は、はしけの端があれば rate 倍（外国の船の倍率に重ねる）
    load = 10_000
    rate = game.config.get("trade.lighter.rate")
    plain = (
        ships.full_rate(buyer, game.defs, game.config)
        * load
        * cells(buyer, seller)
        // QUANTITY_SCALE
    )
    expected = round(plain * game.config.get("trade.foreign_carrier.rate") * rate)
    assert r._foreign_carrier_freight(buyer, seller, load) == r._war_risk(expected, buyer, seller)
    # 積み出しは、はしけで揚げられる重さまで（着いた荷が浜で待ち続けないように）
    assert r._landing_room(buyer, "coal") == capacity * QUANTITY_SCALE
    r.islands[buyer.id].landing = capacity * QUANTITY_SCALE
    assert r._landing_room(buyer, "coal") == 0
    assert r._carriage(bloc, buyer, seller, "coal", 1000) == []
    assert r._reach(buyer, bloc, "coal") == 0
    assert r._landing_room(seller, "coal") == 10**15  # 港のある島は止めない
    # まだ揚がっていない荷（沖と浜）が capacity の backlog_turns 分を超える間は積み出さない
    r = _round(game, world)
    backlog = game.config.get("trade.lighter.backlog_turns")
    r.islands[buyer.id].afloat = (backlog * capacity - 4) * QUANTITY_SCALE
    assert r._landing_room(buyer, "coal") == 4 * QUANTITY_SCALE
    r.islands[buyer.id].afloat = backlog * capacity * QUANTITY_SCALE
    assert r._landing_room(buyer, "coal") == 0


def test_a_portless_island_still_gets_cargo_by_lighter(game, lighter_on, traded):  # noqa: F811
    """港を失った島にも、はしけで荷が届き、1 ターンに下ろす重さは capacity までで、帳簿と外貨は
    合う。"""
    world = copy.deepcopy(traded[0])
    island = world.islands[1]
    _no_port(game, island)
    landed = []

    def each(w):
        here = w.islands[1]
        assert port_of(here, game.config) is None
        landed.append(
            sum(
                s["load"]
                for s in world_state(w)["shipments"]
                if s["to"] == 1 and s["loaded"] == w.turn
            )
        )
        assert check(w) == []
        assert fxmoney.reconcile(w) == []

    run_world(game, world, 8, each)
    cap = game.config.get("trade.lighter.capacity") * 1000  # 1000 分の 1 トン
    assert sum(landed) > 0
    assert max(landed) <= cap
