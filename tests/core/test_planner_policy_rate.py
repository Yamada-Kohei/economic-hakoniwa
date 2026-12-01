"""標準の計画が、中央銀行が独立していない島の政策金利を式で決める（W-323。central_bank.planner_follows_rule）。

遊び手のいない国（測りの世界の島）では、中央銀行が独立していないと、標準の計画が金利を決めず、物価が
上がり続けても初めの 3% のまま動かなかった（small 種 2 の島 4 で 280 ターン）。"""

from __future__ import annotations

import pytest

from hakoniwa_core import autoplan
from hakoniwa_core.game import load_game
from hakoniwa_core.state.generate import generate_world


@pytest.fixture(scope="module")
def game():
    return load_game()


def _island(game):
    world = generate_world(1, 2, game.config, game.defs)
    island = next(i for i in world.islands.values() if not i.policy.cb_independent)
    island.economy.finance["unemployment"] = game.config.get("labor.natural_unemployment")
    return island


@pytest.mark.parametrize("on", [False, True])
def test_planner_raises_the_rate_when_prices_rise(game, monkeypatch, on):
    monkeypatch.setitem(game.config.get("central_bank"), "planner_follows_rule", on)
    monkeypatch.setattr("hakoniwa_core.modules.central_bank.inflation", lambda economy: 0.20)
    island = _island(game)
    orders = autoplan._monetary_orders(island, game.defs, game.config)
    if not on:
        assert orders == []
        return
    assert orders and orders[0][0] == "set_monetary_policy"
    assert orders[0][1]["policy_rate"] > island.policy.policy_rate * 100 / 10000


def test_planner_leaves_an_independent_bank_alone(game, monkeypatch):
    monkeypatch.setitem(game.config.get("central_bank"), "planner_follows_rule", True)
    monkeypatch.setattr("hakoniwa_core.modules.central_bank.inflation", lambda economy: 0.20)
    island = _island(game)
    island.policy.cb_independent = True
    assert autoplan._monetary_orders(island, game.defs, game.config) == []
