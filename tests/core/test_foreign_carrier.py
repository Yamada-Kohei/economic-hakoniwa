"""外国の船の受け皿（FX-88。船の市場の設計 D、掲示板 #7169）: 圏・条約の空いた船に載らない荷は、
外国の船が満船時の運賃の rate 倍で運び、運賃は決済通貨で島の外へ出る。"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core.modules import trade as trade_stage
from hakoniwa_core.modules.trade import FOREIGN, check
from hakoniwa_core.trade import blocs, ships, world_state
from hakoniwa_core.trade import cells as route_cells
from hakoniwa_core.trade import money as fxmoney
from hakoniwa_core.units import QUANTITY_SCALE
from tests.core.test_trade import game, traded  # noqa: F401
from tests.core.test_trade import run as run_world
from tests.core.test_trade_charter import _empty, _round


@pytest.fixture
def foreign_on(game, monkeypatch):  # noqa: F811
    monkeypatch.setitem(game.config.raw["trade"]["foreign_carrier"], "enabled", True)


def _no_ships(game, world):  # noqa: F811
    for i in world.island_ids():
        _empty(game, world, i)


def test_default_is_on(game):  # noqa: F811
    assert game.config.get("trade.foreign_carrier.enabled") is True


def test_leftover_cargo_goes_to_the_foreign_carrier(game, foreign_on, traded):  # noqa: F811
    world = copy.deepcopy(traded[0])
    [bloc] = blocs.blocs(world)
    buyer, seller = world.islands[1], world.islands[2]
    _no_ships(game, world)
    r = _round(game, world)
    assert r._carriage(bloc, buyer, seller, "coal", 1000) == [(FOREIGN, 1000)]
    assert r._reach(buyer, bloc, "coal") > 10**12


def test_foreign_freight_is_the_full_rate_times_the_setting(game, foreign_on, traded):  # noqa: F811
    world = copy.deepcopy(traded[0])
    buyer, seller = world.islands[1], world.islands[2]
    r = _round(game, world)
    load = 40_000
    full = (
        ships.full_rate(buyer, game.defs, game.config)
        * load
        * route_cells(buyer, seller)
        // QUANTITY_SCALE
    )
    rate = game.config.get("trade.foreign_carrier.rate")
    got = r._foreign_carrier_freight(buyer, seller, load)
    assert full > 0
    assert got == r._war_risk(round(full * rate), buyer, seller)


def test_foreign_cargo_is_paid_abroad_and_the_books_agree(game, foreign_on, traded):  # noqa: F811
    """どの国にも船がないとき、荷は外国の船で届き、運賃を払う。外貨と帳簿の突き合わせと、
    国際収支（経常収支 = 金融収支）は合う。"""
    world = copy.deepcopy(traded[0])
    _no_ships(game, world)
    foreign, paid = [], []

    def each(w):
        foreign.extend(
            s["id"]
            for s in world_state(w)["shipments"]
            if s["loaded"] == w.turn and s.get("foreign")
        )
        paid.append(sum(i.stats.get("trade.foreign_freight", 0) for i in w.islands.values()))
        for i in w.islands.values():
            assert i.stats["bop.current"] == i.stats["bop.financial"]
        assert check(w) == []
        assert fxmoney.reconcile(w) == []

    run_world(game, world, 6, each)
    assert foreign
    assert sum(paid) > 0


def test_ship_shortage_is_still_counted(game, foreign_on, traded):  # noqa: F811
    """外国の船に回した分も、自分の国の船が足りなかったと数える（海運業が船を買う見込みは
    変えない）。"""
    world = copy.deepcopy(traded[0])
    _no_ships(game, world)
    short = []

    def each(w):
        if any(s.get("foreign") and s["loaded"] == w.turn for s in world_state(w)["shipments"]):
            short.append(True)

    run_world(game, world, 6, each)
    assert short
    assert any(
        sum(trade_stage.shipping_of(i, game.config).economy.get("ships_short", []))
        for i in world.islands.values()
        if trade_stage.shipping_of(i, game.config) is not None
    )
