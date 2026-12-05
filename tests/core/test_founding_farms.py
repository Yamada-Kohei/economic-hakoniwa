"""建国の農場の数から村の自給農家の分を引く（founding.food_fit_subsistence。12-06 別の PC の 3 年の
試しで、全住民の食べる量で農場を置くと穀物が余り、値段が費用を割って農場が止まった）。"""

from __future__ import annotations

import pytest

from hakoniwa_core.game import load_game
from hakoniwa_core.state.generate import generate_world


@pytest.fixture(scope="module")
def game():
    return load_game()


def _farms(game, seed: int) -> int:
    world = generate_world(seed, 2, game.config, game.defs)
    return sum(1 for i in world.islands.values() for f in i.facilities if f.kind == "farm")


def test_default_is_off(game):
    assert game.config.get("founding.food_fit_subsistence") is False


def test_subsistence_farmers_need_fewer_farms(game, monkeypatch):
    before = [_farms(game, seed) for seed in (1, 2)]
    monkeypatch.setitem(game.config.raw["founding"], "food_fit_subsistence", True)
    after = [_farms(game, seed) for seed in (1, 2)]
    assert all(a <= b for a, b in zip(after, before, strict=True))
    assert sum(after) < sum(before)
