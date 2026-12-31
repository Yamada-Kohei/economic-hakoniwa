"""直す採算を、直した後の姿で見る（FM-108、台帳 W-476。equipment.judge_as_repaired）。"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core.economy import equipment
from hakoniwa_core.economy import freight as freight_rates
from hakoniwa_core.economy.prices import variable_profit
from hakoniwa_core.modules.firms import EntryExit, average_prices
from hakoniwa_core.modules.market import Market
from hakoniwa_core.state import OWNER_PRIVATE
from tests.core.test_finance import context


@pytest.fixture(scope="module")
def game():
    from hakoniwa_core.game import load_game

    return load_game()


@pytest.fixture
def switch(game, monkeypatch):
    def turn(on):
        monkeypatch.setitem(game.config.raw["equipment"], "judge_as_repaired", on)

    return turn


@pytest.fixture
def worn(game, six_islands_30):
    """機械化した民営の農場。土台の設備は 2 割 5 分、機械は 4 割だけ残っている（どちらも傷みきりの
    線 equipment.scrap の近く）。賃金は、今の姿（6 割が手作業）では直す採算が合わず、機械がそろえば
    合う高さ。(world, island, 農場)。"""
    world = copy.deepcopy(six_islands_30)
    island, f = next(
        (i, f)
        for i in world.islands.values()
        if i.regime.get("economy") != "planned"
        for f in i.facilities
        if f.kind == "farm" and f.owner == OWNER_PRIVATE and f.built and fac.on_map(f)
    )
    f.ext[fac.GRADE] = 1
    f.recipe = fac.regrade(game.defs, "farm", f.recipe, 1)
    f.economy.pop(fac.FIELDS, None)
    f.economy.pop(fac.SOWN, None)
    machines = equipment.machine_goods(game.defs, f)
    have = {
        g: fac.scale(q, 400 if g in machines else 250)
        for g, q in equipment.kit_of(game.defs, f).items()
    }
    equipment._store(game.defs, f, have)
    f.economy["target"] = 300
    f.operating_rate = 250  # 動いている（止まったままで閉じる決まりには当たらない）
    for wage in range(1000, 400000, 500):
        f.economy["wage"] = wage
        now, after = (outlook(game, island, x) for x in (f, bare(f)))
        cost = equipment.yearly_cost(game.defs, game.config, f, prices_of(game, island))
        if now * 12 < cost <= after * 12:
            return world, island, f
    raise AssertionError("今の姿では合わず、直した姿なら合う賃金がない")


def bare(f):
    """機械が新品で、燃料と肥料もそろった姿（試験の側で作る。切り替えに頼らない）。"""
    g = copy.deepcopy(f)
    for key in (fac.MACHINES, fac.FUEL_SHARE, fac.FERTILIZER_SHARE):
        g.economy.pop(key, None)
    return g


def prices_of(game, island):
    return average_prices(island, game.config.get("firms.price_turns"))


def outlook(game, island, f):
    rate = freight_rates.facility_rates(island, game.defs, game.config).get(f.id, 0)
    prices = prices_of(game, island)
    return variable_profit(game.defs, game.config, f, prices, f.economy["wage"], rate)


def repairs(game, world, island, f):
    found = Market._repairs(island, context(game, world, "market"))
    return f.id in {x.id for x, _, _ in found}


def closes(game, world, island, f):
    rate = freight_rates.facility_rates(island, game.defs, game.config).get(f.id, 0)
    return EntryExit._exit_signal(island, context(game, world, "entry_exit"), f, rate)


def test_the_repaired_state_has_new_machines_and_enough_fuel(game, switch, worn):
    _, _, f = worn
    f.economy[fac.FUEL_SHARE] = 100
    f.economy[fac.FERTILIZER_SHARE] = 200
    before = copy.deepcopy(f)
    switch(False)
    assert equipment.as_repaired(game.config, f) is f
    switch(True)
    after = equipment.as_repaired(game.config, f)
    assert fac.recipe_of(game.defs, after) == fac.recipe_of(game.defs, bare(f))
    assert fac.machine_ratio(after) == fac.FULL
    assert f == before  # 施設の中身は変えない


def test_a_farm_with_worn_machines_is_repaired_when_the_repaired_farm_pays(game, switch, worn):
    """費用は機械も含めて直す代金で数えるので、得る利益も直した後の姿で見る。"""
    world, island, f = worn
    switch(False)
    assert not repairs(game, world, island, f)
    switch(True)
    assert repairs(game, world, island, f)


def test_a_farm_that_does_not_pay_even_when_repaired_is_left_to_wear(game, switch, worn):
    world, island, f = worn
    f.economy["wage"] *= 100
    switch(True)
    assert not repairs(game, world, island, f)
    assert closes(game, world, island, f)


def test_a_worn_out_farm_that_pays_when_repaired_does_not_close(game, switch, worn):
    world, island, f = worn
    assert equipment.condition(f) < game.config.get("equipment.scrap") * fac.FULL
    switch(False)
    assert closes(game, world, island, f)
    switch(True)
    assert not closes(game, world, island, f)


def test_one_cheap_month_does_not_close_a_worn_out_farm(game, switch, worn):
    """傷みきりで閉じるかは、直すかを決める所と同じ、直近の平均の値段で見る。"""
    world, island, f = worn
    crop = next(iter(fac.outputs_of(game.defs, f)))
    price = island.economy.prices[crop]
    island.economy.price_history[crop] = [price] * 12
    island.economy.prices[crop] = 1
    switch(True)
    assert not closes(game, world, island, f)
    island.economy.price_history[crop] = [1] * 12
    assert closes(game, world, island, f)


def test_a_month_without_fuel_does_not_stop_repairs(game, switch, worn):
    world, island, f = worn
    f.economy[fac.MACHINES] = 950
    f.economy[fac.FUEL_SHARE] = 0
    switch(False)
    assert not repairs(game, world, island, f)
    switch(True)
    assert repairs(game, world, island, f)
