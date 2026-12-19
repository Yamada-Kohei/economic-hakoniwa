"""民営の工場の引き込みの送電線（FM-84。W-200 の残り・台帳 C6。切り替え firms.grid_hookup、既定は切）。

電力を使う民営の工場が、発電所のある送電網から離れた工業団地のマスに建つと、誰も送電線を引かず
一度も動かずに閉じ、居抜きで買われてはまた閉じた（12-20 の数え: 電力を使う民営の工事の 3〜5%）。
入なら、つなぐ一番短い送電線の資材と人手を工事に足して建設費に入れ、完成のときに送電網を引く。
居抜きの売りでも、つながっていない施設は買わない。
"""

from __future__ import annotations

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core import infra, ledger
from hakoniwa_core.economy import GENERAL, OWNERS, household
from hakoniwa_core.economy.prices import construction_cost, hookup_cost, initial_prices
from hakoniwa_core.game import load_game
from hakoniwa_core.modules import firms
from hakoniwa_core.modules.construction import Construction
from hakoniwa_core.modules.firms import EntryExit, grid_hookup
from hakoniwa_core.modules.production import hookup_line, reaches_power, unplugged_users
from hakoniwa_core.state import OWNER_PRIVATE, Facility
from hakoniwa_core.state.generate import generate_world
from tests.core.test_finance import context, island_of

KIND = "consumer_goods_factory"  # 電力を使う工場


@pytest.fixture(scope="module")
def game():
    return load_game()


@pytest.fixture
def world(game):
    world = generate_world(1, 3, game.config, game.defs)
    game.engine.run_turn(world)
    return world


@pytest.fixture
def switch(game, monkeypatch):
    def turn(on: bool) -> None:
        monkeypatch.setitem(game.config.get("firms"), "grid_hookup", on)

    return turn


def _off_grid(game, island, gap: int):
    """発電所のある送電網から、送電線を gap マス引けばつながる、施設のない陸のマスと、その線。"""
    for tile in sorted(island.tiles, key=lambda t: (t.y, t.x)):
        if not fac.is_land(game.defs, tile.terrain) or island.facility_at(tile.x, tile.y):
            continue
        if infra.carries_power(game.defs, tile):
            continue
        line = hookup_line(island, game.defs, game.config, tile.x, tile.y)
        if line is not None and len(line) == gap:
            return (tile.x, tile.y), line
    raise AssertionError(f"送電線 {gap} マスでつながるマスがない")


def test_hookup_line_reaches_the_powered_grid(game, world):
    """線のマスに送電網を引けば、そのマスに建てる工場は発電所のある送電網につながる。"""
    island = island_of(world, "market")
    for gap in (1, 2):
        pos, line = _off_grid(game, island, gap)
        assert reaches_power(island, game.defs, game.config, KIND, *pos) is False
        for x, y in line:
            assert fac.is_land(game.defs, island.tile(x, y).terrain)
            assert island.facility_at(x, y) is None
        kind = infra.power_kind(game.defs)
        for x, y in line:
            infra.set_level(island.tile(x, y), kind, infra.FULL)
        assert reaches_power(island, game.defs, game.config, KIND, *pos) is True
        assert hookup_line(island, game.defs, game.config, *pos) == []


def test_no_power_plant_means_no_grid(game, world, switch):
    """島に発電所がなければ、送電線を引いてもつながらないので参入しない（わけ no_grid）。"""
    island = island_of(world, "market")
    pos, _ = _off_grid(game, island, 1)
    power = game.config.get("power.good")
    island.facilities[:] = [
        f for f in island.facilities if not fac.recipe_of(game.defs, f)["outputs"].get(power)
    ]
    assert hookup_line(island, game.defs, game.config, *pos) is None
    ctx = context(game, world, "entry_exit")
    switch(True)
    assert grid_hookup(island, ctx, KIND, "default", pos) == ("no_grid", {})


def test_hookup_only_when_needed(game, world, switch):
    """切り替えが切、電力を使わない施設、もうつながっているマスでは引かない。"""
    island = island_of(world, "market")
    ctx = context(game, world, "entry_exit")
    pos, _ = _off_grid(game, island, 1)
    switch(False)
    assert grid_hookup(island, ctx, KIND, "default", pos) is None
    switch(True)
    assert grid_hookup(island, ctx, "lumber_camp", "default", pos) is None  # 電力を使わない
    on_grid, _ = _off_grid(game, island, 0)
    assert grid_hookup(island, ctx, KIND, "default", on_grid) is None


def test_hookup_materials_and_labor_per_tile(game, world, switch):
    """資材と人手は送電網の 1 マス分 × マスの数。鋼鉄が手に入らなければ木の柱（fallback）。"""
    island = island_of(world, "market")
    ctx = context(game, world, "entry_exit")
    switch(True)
    spec = game.defs.infrastructure[infra.power_kind(game.defs)]
    for gap in (1, 2):
        pos, line = _off_grid(game, island, gap)
        found = grid_hookup(island, ctx, KIND, "default", pos)
        assert found["tiles"] == [list(p) for p in line]
        assert found["materials"] == {g: q * gap for g, q in spec["materials"].items()}
        assert found["labor"] == round(spec["labor"] * gap)
        wood_only = grid_hookup(island, ctx, KIND, "default", pos, {"wood", "building_materials"})
        assert wood_only["materials"] == {g: q * gap for g, q in spec["fallback"].items()}
        assert grid_hookup(island, ctx, KIND, "default", pos, {"wood"}) == (
            "materials",
            {"goods": ["steel"]},
        )
        prices = initial_prices(game.defs, game.config)
        assert hookup_cost(found, prices, 100) > 0


def test_build_carries_the_line_and_lays_it_when_done(game, world, switch):
    """参入の工事は送電線の資材と人手を持ち、完成のときに線のマスへ送電網を引く。"""
    island = island_of(world, "market")
    defs, config = game.defs, game.config
    ctx = context(game, world, "entry_exit")
    switch(True)
    pos, line = _off_grid(game, island, 2)
    hookup = grid_hookup(island, ctx, KIND, "default", pos)
    prices = initial_prices(defs, config)
    wage = island.economy.average_wage
    capital = round(construction_cost(defs, KIND, prices, wage) + hookup_cost(hookup, prices, wage))
    owners, general = household(OWNERS), household(GENERAL)
    ledger.pay(island, general, owners, ledger.money(island, general) // 2, "layer_transfer")
    before = {f.id for f in island.facilities}
    # 融資の審査は、元手の額の利益があるとして通す（この試験が見るのは送電線の記録）
    failure = EntryExit()._build(
        island, ctx, KIND, "default", pos, capital, prices, 0, earnings=capital, hookup=hookup
    )
    assert failure is None, failure
    f = next(f for f in island.facilities if f.id not in before)
    turns = -(-fac.total_progress(defs, f) // fac.FULL)
    assert f.ext[fac.HOOKUP]["tiles"] == [list(p) for p in line]
    assert f.ext[fac.HOOKUP]["labor"] == -(-hookup["labor"] // turns)
    assert fac.site_labor(f) >= f.ext[fac.HOOKUP]["labor"]
    for good, qty in hookup["materials"].items():
        assert fac.materials_of(defs, f)[good] >= qty
    Construction._complete(island, f, context(game, world, "construction"))
    assert fac.HOOKUP not in f.ext
    for x, y in line:
        assert infra.level(island.tile(x, y), infra.power_kind(defs)) == infra.FULL
    assert f.id not in unplugged_users(island, defs, config.get("power.good"))


def test_sale_skips_unplugged_facilities(game, world, switch, monkeypatch):
    """居抜きの売り: 発電所のある送電網につながっていない施設は、入なら値を付けずに飛ばす。"""
    island = island_of(world, "market")
    defs = game.defs
    pos, _ = _off_grid(game, island, 1)
    f = Facility(
        id=island.next_facility_id(),
        kind=KIND,
        x=pos[0],
        y=pos[1],
        recipe="default",
        owner=OWNER_PRIVATE,
        built=True,
    )
    f.economy["closing"] = world.turn
    island.facilities.append(f)
    assert f.id in unplugged_users(island, defs, game.config.get("power.good"))
    seen = []

    def asking_price(config, facility, turn):
        seen.append(facility.id)
        return None

    monkeypatch.setattr(firms.receivership, "asking_price", asking_price)
    ctx = context(game, world, "entry_exit")
    switch(False)
    EntryExit()._sell_on_sale(island, ctx, 1)
    assert f.id in seen
    seen.clear()
    switch(True)
    EntryExit()._sell_on_sale(island, ctx, 1)
    assert f.id not in seen
