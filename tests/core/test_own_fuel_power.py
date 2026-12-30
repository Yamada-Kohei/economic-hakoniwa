"""FM-106 `power.own_fuel`: 燃料を作る施設の自家発電（2026-12-31、台帳 W-468）。
燃料の切れた発電所と、電気の無い炭鉱・製油所が、どちらも動けずに止まったままになる行き詰まりを、
自分の燃料で抜け出す。"""

from __future__ import annotations

import math

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core import stock
from hakoniwa_core.economy import power_fuel
from hakoniwa_core.founding import found_island
from hakoniwa_core.modules.production import Production
from hakoniwa_core.state import WorldState
from tests.core.test_founding import game as game  # noqa: F401  （試験の部品を使い回す）
from tests.core.test_founding import plan_for

POWER = "electricity"


@pytest.fixture
def switch(monkeypatch, game):
    """自家発電の切り替えを入れ替える（試験が終わると戻る）。"""

    def put(on: bool) -> None:
        spec = {"enabled": on, "share": 0.5, "efficiency": 0.8}
        monkeypatch.setitem(game.config.raw["power"], "own_fuel", spec)

    return put


def _own(game, kind: str, recipe: str, rate: int, served: int):
    recipe_of = game.defs.facilities[kind]["recipes"][recipe]
    return power_fuel.own_power(game.defs, game.config, recipe_of, rate, served, POWER)


@pytest.mark.parametrize(
    ("kind", "recipe", "good", "fuel_per_power"),
    [("mine", "coal", "coal", 4 / 30), ("refinery", "default", "fuel", 3 / 30)],
)
def test_fuel_makers_run_at_half_on_their_own_fuel(
    game, switch, kind, recipe, good, fuel_per_power
):
    """電気が 1 つも来なくても全力の半分まで動き、足りない電気の分だけ自分の燃料を燃やす。"""
    switch(True)
    need = game.defs.facilities[kind]["recipes"][recipe]["inputs"][POWER]
    rate, burned = _own(game, kind, recipe, 1000, 0)
    assert rate == 500
    assert burned == {good: math.ceil(need / 2 * fuel_per_power / 0.8)}
    # 燃やすのは作る分の 1 割に届かない
    assert burned[good] < 0.1 * game.defs.facilities[kind]["recipes"][recipe]["outputs"][good] / 2
    # 送電網から来た分は、そのまま使う。人手などで半分も動けない施設は、動ける分だけ
    part = _own(game, kind, recipe, 1000, 300)
    assert part[0] == 500 and 0 < part[1][good] < burned[good]
    assert _own(game, kind, recipe, 200, 0)[0] == 200


def test_nothing_changes_with_enough_power_or_without_fuel_to_burn(game, switch):
    switch(True)
    assert _own(game, "mine", "coal", 1000, 500) == (500, {})
    assert _own(game, "mine", "coal", 1000, 1000) == (1000, {})
    assert _own(game, "mine", "iron_ore", 1000, 0) == (0, {})
    # 動くのに電気の要らない作り方（今は無い）は、燃やす物も増やす分も無い
    dry = {"inputs": {}, "outputs": {"coal": 1000}}
    assert power_fuel.own_power(game.defs, game.config, dry, 1000, 0, POWER) == (0, {})
    switch(False)
    assert _own(game, "mine", "coal", 1000, 0) == (0, {})


@pytest.mark.parametrize("on", [False, True])
def test_a_mine_off_the_grid_runs_on_its_own_coal(game, switch, monkeypatch, on):
    """送電網につながっていない炭鉱も、電気の市場では 0 と数えるので、入なら自分の石炭で動く。"""
    switch(on)
    plan = plan_for(game, economy="market", resources=["coal", "iron_ore"])
    island = found_island(game.defs, game.config, plan, 1, 3, 4)
    world = WorldState(turn=0, seed=1, islands={1: island})
    for _ in range(4):
        game.engine.run_turn(world)
    mine = next(f for f in island.facilities if f.recipe == "coal")
    grids = Production._grids

    def cut(*args):  # 炭鉱のマスだけ、ほかとつながらない網にする
        return {**grids(*args), fac.position(mine): 10**6}

    monkeypatch.setattr(Production, "_grids", staticmethod(cut))
    game.engine.run_turn(world)
    assert (mine.operating_rate > 0) == on  # この島の炭鉱が動くつもりだった分（半分より少ない）
    assert (mine.status == "no_grid") != on


@pytest.mark.parametrize("on", [False, True])
def test_a_country_without_any_coal_left_comes_back(game, switch, monkeypatch, on):
    """石炭が、発電所にも炭鉱にも国の倉庫にも無くなった島。切では停電のまま、入なら炭鉱が自分で掘り始め、
    発電所に石炭が届いて元に戻る。"""
    switch(on)
    plan = plan_for(game, economy="market", resources=["coal", "iron_ore"])
    island = found_island(game.defs, game.config, plan, 1, 3, 4)
    world = WorldState(turn=0, seed=1, islands={1: island})
    for _ in range(6):
        game.engine.run_turn(world)
    monkeypatch.setitem(game.config.raw["foreign_merchant"], "enabled", False)
    for f in island.facilities:
        f.stock.pop("coal", None)
    island.warehouse.pop("coal", None)
    mine = next(f for f in island.facilities if f.recipe == "coal")
    dark, stopped = [], []
    for _ in range(8):
        game.engine.run_turn(world)
        dark.append(island.stats["power.shortage"])
        stopped.append(mine.status == "power")
    # 動くつもりが半分より少ない間は、電気が来なくてもその分だけ動き、「電力不足」にならない
    assert any(stopped) != on
    if on:
        assert max(dark[-4:]) < 0.05
        assert stock.total(island.warehouse, "coal") == 0
    else:
        assert min(dark) > 0.95
