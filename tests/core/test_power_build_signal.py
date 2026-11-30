"""W-271 の売り逃しの記録を、送電網の電力取引を通して確かめる。"""

from __future__ import annotations

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core.economy import equipment
from hakoniwa_core.game import load_game
from hakoniwa_core.modules.market import MISSED
from tests.core.test_rules import add, home, make_island, run, with_economy


@pytest.fixture(scope="module")
def game():
    return load_game()


def _grid(game, users):
    island = make_island(game)
    island.regime["economy"] = "market"
    home(game, island, 6, 6, 30000, level="city")
    plant = add(
        island,
        "thermal_power_plant",
        5,
        6,
        stock={"coal": 40000},
        owner="private",
        accounting="self_supporting",
    )
    spots = [(6, 5), (7, 5), (7, 6), (7, 7), (6, 7), (5, 7), (5, 5), (8, 6), (8, 5), (8, 7)]
    for x, y in spots[:users]:
        add(
            island,
            "machinery_plant",
            x,
            y,
            stock={"steel": 4000},
            owner="private",
            accounting="self_supporting",
        )
    with_economy(game, island, groundwork=True)
    run(game, island, ["employment"])
    return island, plant


@pytest.mark.parametrize("condition", [fac.FULL, 600])
def test_capacity_shortage_records_missed_sales_only_when_enabled(game, monkeypatch, condition):
    island, plant = _grid(game, 10)
    run(game, island, ["production"])
    assert island.stats["power.demand"] > island.stats["power.capacity"]
    assert MISSED not in plant.economy

    monkeypatch.setitem(game.config.get("firms"), "power_build", True)
    island, plant = _grid(game, 10)
    plant.economy[equipment.CONDITION] = condition
    run(game, island, ["production"])
    assert plant.operating_rate == condition
    assert island.stats["power.used"] == island.stats["power.capacity"]
    market = next(m for m in island.markets if m.good == game.config.get("power.good"))
    full = fac.outputs_of(game.defs, plant)[market.good]
    assert plant.economy[MISSED] == [fac.ratio(market.demand - market.volume, full)]
    assert plant.economy[MISSED][0] > 0


def test_spare_capacity_does_not_leave_a_positive_signal(game, monkeypatch):
    monkeypatch.setitem(game.config.get("firms"), "power_build", True)
    island, plant = _grid(game, 1)
    run(game, island, ["production"])
    assert island.stats["power.capacity"] > island.stats["power.demand"]
    assert plant.economy[MISSED] == [0]
