"""標準の計画の発電の見込み（W-254。planning.power_capacity）。"""

from __future__ import annotations

import pytest

from hakoniwa_core import autoplan
from hakoniwa_core import facilities as fac
from hakoniwa_core.game import load_game
from hakoniwa_core.state import ACCOUNTING_SELF, OWNER_PRIVATE
from tests.core.test_rules import add, make_island, with_economy


@pytest.fixture
def game():
    return load_game()


def test_off_by_default(game) -> None:
    assert game.config.get("planning").get("power_capacity", False) is False


@pytest.mark.parametrize("on", [False, True])
def test_stopped_and_worn_plants_count_less(game, monkeypatch, on: bool) -> None:
    """入: 閉鎖の途中の発電所は数えず、設備が半分傷んだ発電所は半分だけ数える。切は今までどおり
    全力で数える。"""
    monkeypatch.setitem(game.config.get("planning"), "power_capacity", on)
    island = make_island(game)
    plant = add(
        island, "thermal_power_plant", 6, 6, owner=OWNER_PRIVATE, accounting=ACCOUNTING_SELF
    )
    with_economy(game, island)
    power = game.config.get("power.good")
    full, _ = autoplan._flows(island, game.defs, game.config)
    assert full.get(power, 0) > 0
    plant.economy["condition"] = fac.FULL // 2
    worn, _ = autoplan._flows(island, game.defs, game.config)
    plant.economy["closing"] = 0
    closing, _ = autoplan._flows(island, game.defs, game.config)
    if on:
        assert worn[power] == pytest.approx(full[power] / 2, abs=1)
        assert closing.get(power, 0) == 0
    else:
        assert worn[power] == closing[power] == full[power]
