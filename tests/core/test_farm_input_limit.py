"""燃料と肥料に払える値段は、燃料と肥料が足りているとみた作り方で見る（FM-82。公開世界の掲示板
t/25 #133。切り替え market.supplied_input_limit、既定は切）。

燃料を全部切らして手作業に戻った機械化の農場は、今の作り方には燃料が要らないので払える値段が 0 に
なり、独立採算の農場は燃料の値段が下がっても買い直さず、手作業のままだった。
"""

from __future__ import annotations

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core import stock
from hakoniwa_core.economy.prices import SUPPLIED_LIMIT, input_limit
from hakoniwa_core.game import load_game
from hakoniwa_core.modules.market import Market
from hakoniwa_core.state import ACCOUNTING_SELF, ACCOUNTING_TREASURY
from hakoniwa_core.state.generate import generate_world
from tests.core.test_finance import context


@pytest.fixture(scope="module")
def game():
    return load_game()


@pytest.fixture
def world(game):
    world = generate_world(3, 3, game.config, game.defs)
    game.engine.run_turn(world)
    return world


@pytest.fixture
def switch(game, monkeypatch):
    def turn(on: bool) -> None:
        monkeypatch.setitem(game.config.get("market"), SUPPLIED_LIMIT, on)

    return turn


def _farm(world):
    for island in world.islands.values():
        for f in island.facilities:
            if f.kind == "farm" and f.built and fac.on_map(f):
                return island, f
    raise AssertionError("農場がない")


def _mechanize(game, farm):
    farm.ext[fac.GRADE] = 1
    farm.recipe = fac.regrade(game.defs, "farm", farm.recipe, 1)
    farm.economy.pop(fac.FIELDS, None)
    farm.economy[fac.MACHINES] = fac.FULL
    farm.economy["target"] = fac.FULL


def _limit(game, island, farm, good):
    wage = farm.economy.get("wage", island.economy.average_wage)
    return input_limit(game.defs, game.config, farm, good, island.economy.prices, wage, 0)


def _fill(game, farm, good, share):
    """手元の good を、全部の畑の分の share 倍にして、手元の割合を決め直す。"""
    farm.stock.pop(good, None)
    need = fac.recipe_of(game.defs, farm, fuelled=False)["inputs"][good]
    if share:
        stock.add(farm.stock, good, need * share // fac.FULL, 0, game.defs.goods)
    fac.refresh_fuel(game.defs, farm)
    fac.refresh_fertilizer(game.defs, farm)


def test_fuel_limit_does_not_depend_on_the_fuel_on_hand(game, world, switch):
    island, farm = _farm(world)
    _mechanize(game, farm)
    switch(True)
    _fill(game, farm, fac.FUEL, fac.FULL)
    full = _limit(game, island, farm, fac.FUEL)
    assert full > 0
    for share in (0, fac.FULL // 2):
        _fill(game, farm, fac.FUEL, share)
        assert farm.economy[fac.FUEL_SHARE] < fac.FULL
        assert _limit(game, island, farm, fac.FUEL) == full
    # 切なら前のまま: 燃料を全部切らした畑には燃料に払える値段がない
    switch(False)
    _fill(game, farm, fac.FUEL, 0)
    assert _limit(game, island, farm, fac.FUEL) == 0


def test_a_self_supporting_farm_bids_for_fuel_after_running_out(game, world, switch):
    """燃料を全部切らした独立採算の農場も、燃料の買いの指値を出す（切では 0 で注文を出さない）。"""
    island, farm = _farm(world)
    _mechanize(game, farm)
    farm.accounting = ACCOUNTING_SELF
    _fill(game, farm, fac.FUEL, 0)
    ctx = context(game, world)
    prices = island.economy.prices
    switch(False)
    assert Market._bid(ctx, farm, fac.FUEL, prices, 0) == (0, 0)
    switch(True)
    usual, most = Market._bid(ctx, farm, fac.FUEL, prices, 0)
    assert 0 < usual <= most
    assert usual <= prices[fac.FUEL] + prices[fac.FUEL] // 5  # ふだんは今の値段の値幅増しまで
    farm.accounting = ACCOUNTING_TREASURY  # 国庫直轄は前から今の値段で出していた
    switch(False)
    assert Market._bid(ctx, farm, fac.FUEL, prices, 0)[0] > 0


def test_fertilizer_limit_does_not_depend_on_the_fertilizer_on_hand(game, world, switch):
    island, farm = _farm(world)
    farm.ext.pop(fac.GRADE, None)
    farm.recipe = "fertilized"
    farm.economy.pop(fac.FIELDS, None)
    farm.economy["target"] = fac.FULL
    switch(True)
    _fill(game, farm, fac.FERTILIZER, fac.FULL)
    full = _limit(game, island, farm, fac.FERTILIZER)
    assert full > 0
    _fill(game, farm, fac.FERTILIZER, 0)
    assert farm.economy[fac.FERTILIZER_SHARE] == 0
    assert _limit(game, island, farm, fac.FERTILIZER) == full
    switch(False)
    assert _limit(game, island, farm, fac.FERTILIZER) == 0


def test_other_inputs_keep_the_current_recipe(game, world, switch):
    """燃料と肥料のほかの投入財（電力など）は、切り替えによらず今の作り方で見る。"""
    island, farm = _farm(world)
    _mechanize(game, farm)
    _fill(game, farm, fac.FUEL, 0)
    power = game.config.get("power.good")
    switch(False)
    before = _limit(game, island, farm, power)
    switch(True)
    assert _limit(game, island, farm, power) == before
