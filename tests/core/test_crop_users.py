"""原料にしか使わない作物（綿）を、島の工場の使える量で選ぶ（W-269。会議 2026-11-29）。

繊維工場は綿がないと操業目標を下げて注文が細り、注文の量だけで見ると農場はいつまでも綿に替えない。
切り替え firms.crop_users（市場の島の見直し）と planning.crop_inputs（計画の島の標準の計画）。
"""

from __future__ import annotations

import pytest

from hakoniwa_core.game import load_game
from hakoniwa_core.modules import firms
from hakoniwa_core.state import OWNER_STATE
from tests.core.test_rules import add, home, make_island, with_economy


@pytest.fixture()
def game():
    return load_game()


def _island(game, regime):
    """穀物の農場 2 つと繊維工場 1 つの島。綿の注文は細く（工場の全力の 1 割）、服はよく売れる。"""
    island = make_island(game)
    island.regime["economy"] = regime
    home(game, island, 4, 4, 1000, "village")
    home(game, island, 9, 9, 4000)
    with_economy(game, island)
    first = add(island, "farm", 6, 6, owner=OWNER_STATE)
    add(island, "farm", 7, 6, owner=OWNER_STATE)
    add(island, "textile_mill", 8, 6, owner=OWNER_STATE)
    finance = island.economy.finance
    mill = game.defs.facilities["textile_mill"]["recipes"]["default"]
    finance["supply"] = {
        "grain": [90_000_000] * 6,
        "cotton": [100] * 6,
        "clothing": [0] * 6,
    }  # 輸入が少しだけ
    finance["demand"] = {
        "grain": [9_000] * 6,
        "cotton": [mill["inputs"]["cotton"] // 10] * 6,
        "clothing": [mill["outputs"]["clothing"]] * 6,
    }
    for good in ("grain", "cotton"):
        island.economy.price_history[good] = [island.economy.prices[good]]
    island.economy.price_history["grain"] = [island.economy.prices["grain"] // 4]
    island.economy.price_history["cotton"] = [island.economy.prices["cotton"] * 3]
    island.stats["food.ratio"] = 1.0
    return island, first


def _choices(game, island, farm):
    turn = next(t for t in range(1, 30) if not (t + farm.id) % 12)
    found = firms.state_crop_choices(island, game.defs, game.config, turn)
    return ["cotton" in game.defs.facilities["farm"]["recipes"][r]["outputs"] for _, r in found]


def _on(game, name):
    section, key = name.split(".")
    game.config.raw[section][key] = True


def test_market_island_switches_to_cotton_for_its_mill_only_with_the_switch(game):
    island, farm = _island(game, "market")
    assert _choices(game, island, farm) == []
    _on(game, "firms.crop_users")
    assert _choices(game, island, farm) == [True]


def test_planned_island_plan_grows_cotton_for_its_mill_only_with_the_switch(game):
    island, farm = _island(game, "planned")
    assert _choices(game, island, farm) == []
    _on(game, "planning.crop_inputs")
    assert _choices(game, island, farm) == [True]
    # 倉庫に工場の使える量があれば、替えない
    used = game.defs.facilities["textile_mill"]["recipes"]["default"]["inputs"]["cotton"]
    island.warehouse["cotton"] = [[0, used]]
    assert _choices(game, island, farm) == []
