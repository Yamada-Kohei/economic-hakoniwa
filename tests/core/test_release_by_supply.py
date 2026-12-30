"""MK-67 `market.release_by_supply`: 国の倉庫の備蓄の放出（MK-39）は、作り手がいるかではなく、
作り手の手元の分で足りるかで決める（2026-12-31）。炭鉱が建っているだけで放出が止まり、発電所は
石炭が、炭鉱は電気が無くて、倉庫に何年分もの石炭があるまま、どちらも止まり続けていた。"""

from __future__ import annotations

import math

import pytest

from hakoniwa_core import stock
from hakoniwa_core.economy.prices import usual_price
from hakoniwa_core.founding import found_island
from hakoniwa_core.modules.market import Market
from hakoniwa_core.state import WorldState
from tests.core.test_founding import game as game  # noqa: F401  （試験の部品を使い回す）
from tests.core.test_founding import plan_for
from tests.core.test_recession_round1 import context


@pytest.fixture
def switch(monkeypatch, game):
    """切り替えを入れ替える（試験が終わると戻る）。"""

    def put(on: bool, margin: float = 0.01) -> None:
        monkeypatch.setitem(game.config.raw["market"], "release_by_supply", on)
        monkeypatch.setitem(game.config.raw["market"], "release_margin", margin)

    return put


def _coal_island(game):
    """石炭の出る、市場経済の島（民営の炭鉱と民営の火力発電所がある）。"""
    plan = plan_for(game, economy="market", resources=["coal", "iron_ore"])
    return found_island(game.defs, game.config, plan, 1, 3, 4)


def _short_of_coal(game, reason: str, at_the_mine: int):
    """石炭を reason のわけで買えなかった発電所と、在庫が at_the_mine ある炭鉱。
    (島, 発電所がいま要る石炭) を返す。"""
    island = _coal_island(game)
    plant = next(f for f in island.facilities if f.kind == "thermal_power_plant")
    mine = next(f for f in island.facilities if f.kind == "mine" and f.recipe == "coal")
    plant.stock.clear()
    mine.stock.clear()
    if at_the_mine:
        stock.add(mine.stock, "coal", at_the_mine, 0, game.defs.goods)
    plant.economy["short"] = {"coal": reason}
    needs = dict(Market()._input_needs(context(game), plant, game.config.get("power.good")))
    return island, needs["coal"]


def _released(game, island):
    offers = {}

    def sell(good, qty, limit):
        offers[good] = (qty, limit)
        return object()

    Market()._release_orders(island, context(game), sell, {}, set())
    return offers


def test_a_standing_mine_locks_the_reserve_only_when_off(game, switch):
    """作り手の手元に何も無ければ、入なら、要る量に余分を足して、いつもの値段で出す。"""
    island, need = _short_of_coal(game, "supply", 0)
    switch(False)
    assert _released(game, island) == {}
    switch(True)
    turns = game.config.get("household.usual_price_turns")
    usual = usual_price(island, "coal", turns) or island.economy.prices["coal"]
    assert _released(game, island) == {"coal": (math.ceil(need * 1.01), usual)}


def test_only_what_the_makers_lack_is_released(game, switch):
    """作り手の手元の分は作り手が売る。足りる量があれば、放出は始まらない。"""
    switch(True, margin=0)
    island, need = _short_of_coal(game, "supply", 1000)
    assert _released(game, island)["coal"][0] == need - 1000
    island, need = _short_of_coal(game, "supply", 10**9)
    assert _released(game, island) == {}


def test_a_plant_priced_out_of_the_makers_coal_gets_no_release(game, switch):
    """値段で買えなかった分は、作り手の売りを横取りしないように出さない。"""
    switch(True)
    island, _ = _short_of_coal(game, "price", 0)
    assert _released(game, island) == {}


@pytest.mark.parametrize("on", [False, True])
def test_the_reserve_restarts_the_mine_and_the_power_plant(game, switch, monkeypatch, on):
    """石炭が 1 度切れた島。切では、倉庫の石炭が 1 つも出ず停電が続く。入なら、倉庫の石炭で発電所が
    動き出し、炭鉱に電気が戻る。"""
    switch(on)
    world = WorldState(turn=0, seed=1, islands={1: _coal_island(game)})
    island = world.islands[1]
    for _ in range(6):
        game.engine.run_turn(world)
    monkeypatch.setitem(game.config.raw["foreign_merchant"], "enabled", False)
    for f in island.facilities:
        f.stock.pop("coal", None)
    before = stock.total(island.warehouse, "coal")
    dark = []
    for _ in range(8):
        game.engine.run_turn(world)
        dark.append(island.stats["power.shortage"])
    if on:
        assert max(dark[-4:]) < 0.05
        assert stock.total(island.warehouse, "coal") < before
    else:
        assert min(dark) > 0.95
        assert stock.total(island.warehouse, "coal") == before


@pytest.mark.parametrize(("margin", "falls"), [(0, False), (0.01, True)])
def test_a_little_extra_brings_the_price_back_to_the_usual_one(game, switch, margin, falls):
    """要る量ちょうどを並べると、上がってきた値段は買い手の指値でもう 1 割上がる。余分が少しあれば、
    いつもの値段に戻る。"""
    from hakoniwa_core.market import auction

    switch(True, margin)
    island, need = _short_of_coal(game, "supply", 0)
    price = island.economy.prices["coal"]
    turns = game.config.get("household.usual_price_turns")
    island.economy.price_history["coal"] = [round(price * 1.1**k) for k in range(turns)]
    now = island.economy.prices["coal"] = island.economy.price_history["coal"][-1]
    qty, usual = _released(game, island)["coal"]
    assert usual < now * 0.9
    buys = [auction.Order(need, round(now * 1.1), 0)]
    # 財の市場に値幅はない（MK-02）。範囲は 1 から、一番高い指値まで
    result = auction.clear(buys, [auction.Order(qty, usual, 0)], now, bounds=(1, round(now * 1.1)))
    assert result.bought == [need]
    assert result.price == (usual if falls else round(now * 1.1))
