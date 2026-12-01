"""止まっている発電所を、ほかの発電所の操業目標を決める能力に数えない（W-271。power.target_skips_halted）。

災害・暴動・攻撃で国営の水力が止まっても、能力に数えたままだと需要 ÷ 能力が小さく出て、民営の火力が
操業目標を全力の半分ほどのまま上げず、停電が続いた。"""

from __future__ import annotations

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core.game import load_game
from tests.core.test_rules import add, make_island, run, with_economy


@pytest.fixture(scope="module")
def game():
    return load_game()


def _target(game, monkeypatch, on: bool) -> int:
    monkeypatch.setitem(game.config.get("power"), "target_skips_halted", on)
    island = make_island(game)
    island.regime["economy"] = "market"
    thermal = add(island, "thermal_power_plant", 5, 6, stock={"coal": 800000})
    hydro = add(island, "hydro_power_plant", 6, 6)
    add(
        island,
        "machinery_plant",
        6,
        5,
        stock={"steel": 800000},
        owner="private",
        accounting="self_supporting",
    )
    with_economy(game, island, groundwork=True)
    for f in island.facilities:
        f.workers = fac.workers_of(game.defs, f)
    thermal.economy["target"] = fac.FULL // 2
    hydro.ext["halted_until"] = 10**6  # 災害で止まっている
    run(game, island, ["production"])
    return thermal.economy["target"]


def test_target_ignores_halted_plants(game, monkeypatch):
    off = _target(game, monkeypatch, False)
    on = _target(game, monkeypatch, True)
    # 止まった水力を数えないと、需要 ÷ 能力が大きく出て、火力の操業目標が上がる
    assert on > off
