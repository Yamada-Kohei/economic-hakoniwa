"""森の伐採（開墾）: 命令 clear_forest と段 clearing（hakoniwa_core/modules/clearing）。"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core import stock
from hakoniwa_core.autoplan import queue_orders
from hakoniwa_core.game import load_game
from hakoniwa_core.modules.clearing import TIMBER_DONE, Clearing, timber_total
from hakoniwa_core.orders import check_order
from hakoniwa_core.state import ORDER_DONE
from hakoniwa_core.turn.context import StageContext
from tests.core.test_gate import make_world


@pytest.fixture(scope="module")
def game():
    return load_game()


@pytest.fixture(scope="module")
def started(game):
    world = make_world(game, 3, ["coal", "iron_ore"])
    for _ in range(2):
        game.engine.run_turn(world)
    return world


@pytest.fixture
def world(started):
    return copy.deepcopy(started)


def free_tile(island, terrain):
    used = {fac.position(f) for f in island.facilities}
    return next(t for t in island.tiles if t.terrain == terrain and (t.x, t.y) not in used)


def check(game, island, x, y):
    return check_order(game.defs, game.engine.registry, island, "clear_forest", {"x": x, "y": y})


def ctx_of(game, world):
    return StageContext(
        defs=game.defs,
        config=game.config,
        registry=game.engine.registry,
        formulas={},
        turn=world.turn + 1,
        seed=world.seed,
        stage="clearing",
        before=world,
    )


def start(game, world):
    island = world.islands[1]
    tile = free_tile(island, "forest")
    island.orders.clear()
    queue_orders(island, [("clear_forest", {"x": tile.x, "y": tile.y})])
    game.engine.run_turn(world)
    assert island.orders[-1].status == ORDER_DONE
    site = island.facility_at(tile.x, tile.y)
    assert site is not None and site.kind == "forest_clearing" and not site.built
    return tile, site


def test_only_an_empty_forest_tile_can_be_cleared(game, world):
    island = world.islands[1]
    forest = free_tile(island, "forest")
    assert check(game, island, forest.x, forest.y).ok
    plain = free_tile(island, "plain")
    found = check(game, island, plain.x, plain.y)
    assert found.reason == "reason_clear_not_forest" and found.args == {"terrain": "plain"}
    camp = next(f for f in island.facilities if f.kind == "lumber_camp")
    assert check(game, island, camp.x, camp.y).reason == "reason_tile_occupied"
    assert check(game, island, 999, 0).reason == "reason_out_of_bounds"


def test_the_site_is_a_state_works_paid_like_other_construction(game, world):
    tile, site = start(game, world)
    island = world.islands[1]
    assert site.owner == "state"
    assert any(e.kind == "clearing_started" for e in island.log)
    assert not any(e.kind == "construction_started" for e in island.log)
    # 2 つ目は同じマスに置けない
    assert check(game, island, tile.x, tile.y).reason == "reason_tile_occupied"


def test_the_tile_becomes_plain_and_the_timber_goes_to_the_warehouse(game, world):
    tile, site = start(game, world)
    island = world.islands[1]
    timber = timber_total(game.defs, game.config, site)
    # 林業場の働き手 1 人・1 か月の産出 × 現場の人手 × 工期
    camp = game.defs.facilities["lumber_camp"]
    per_worker = camp["recipes"]["default"]["outputs"]["wood"] / fac.workers_needed(
        game.defs, "lumber_camp"
    )
    cdef = game.defs.facilities["forest_clearing"]["construction"]
    assert timber["wood"] == pytest.approx(per_worker * cdef["labor"] * cdef["turns"], abs=1)
    before = stock.total(island.warehouse, "wood")
    total = fac.total_progress(game.defs, site)
    stage = Clearing()
    site.progress = total // 2
    stage.run_island(island, ctx_of(game, world))
    half = stock.total(island.warehouse, "wood") - before
    assert half == timber["wood"] * site.ext[TIMBER_DONE] // total
    assert tile.terrain == "forest" and site in island.facilities
    site.progress = total
    stage.run_island(island, ctx_of(game, world))
    assert stock.total(island.warehouse, "wood") - before == timber["wood"]
    assert tile.terrain == "plain"
    assert site not in island.facilities
    done = [e for e in island.log if e.kind == "forest_cleared"]
    assert done and done[-1].args["good"] == "wood"
    # 平地になったマスには農場が建てられる
    assert fac.placement_problem(game.defs, island, "farm", tile.x, tile.y) is None


def test_the_works_run_through_the_turns_to_the_end(game, world):
    tile, site = start(game, world)
    island = world.islands[1]
    turns = game.defs.facilities["forest_clearing"]["construction"]["turns"]
    for _ in range(turns + 6):
        if island.facility_at(tile.x, tile.y) is None:
            break
        game.engine.run_turn(world)
    assert island.facility_at(tile.x, tile.y) is None
    assert tile.terrain == "plain"


def test_demolishing_the_site_leaves_the_forest(game, world):
    tile, site = start(game, world)
    island = world.islands[1]
    queue_orders(island, [("demolish", {"x": tile.x, "y": tile.y})])
    game.engine.run_turn(world)
    assert island.facility_at(tile.x, tile.y) is None
    assert tile.terrain == "forest"


def test_npc_clears_one_forest_near_homes_when_no_plain_is_left(game, world):
    """標準の計画（NPC ユーザー）: 平地の空きがなく施設を建てられない時、森を 1 マス切り開く。"""
    from hakoniwa_core.autoplan import _clearing_order

    island = world.islands[1]
    order = _clearing_order(island, game.defs, game.config, "farm")
    assert order is not None and order[0] == "clear_forest"
    x, y = order[1]["x"], order[1]["y"]
    assert island.tile(x, y).terrain == "forest" and island.facility_at(x, y) is None
    assert check(game, island, x, y).ok
    # 伐採中は次を出さない（1 島に 1 つずつ）
    queue_orders(island, [order])
    game.engine.run_turn(world)
    assert _clearing_order(island, game.defs, game.config, "farm") is None


def test_npc_keeps_a_share_of_the_forest(game, world):
    from hakoniwa_core.autoplan import _clearing_order

    island = world.islands[1]
    land = [t for t in island.tiles if game.defs.terrain[t.terrain].get("land")]
    keep = int(len(land) * game.config.get("clearing.npc_keep_forest"))
    woods = [t for t in island.tiles if t.terrain == "forest"]
    for t in woods[keep:]:
        t.terrain = "plain"
    assert _clearing_order(island, game.defs, game.config, "farm") is None


def test_the_plan_clears_forest_only_when_no_plain_site_is_free(game, world, monkeypatch):
    """建てたい施設の平地が島のどこにもない時だけ、建てる命令の代わりに伐採の命令を出す。"""
    from hakoniwa_core import autoplan

    island = world.islands[1]
    for name in ("_labor_policy_order", "_budget_order", "_tax_order", "_price_cap_order"):
        monkeypatch.setattr(autoplan, name, lambda *a, **k: None)
    for name in ("_zone_order", "_commercial_order", "_water_order", "_grade_order"):
        monkeypatch.setattr(autoplan, name, lambda *a, **k: None)
    monkeypatch.setattr(autoplan, "_price_review_orders", lambda *a, **k: [])
    island.facilities = [f for f in island.facilities if f.built]  # 工事の数の上限に掛けない
    plan = autoplan._plan_rest(island, game.defs, game.config, world.turn + 1)
    assert "build" in [k for k, _ in plan] and "clear_forest" not in [k for k, _ in plan]
    monkeypatch.setattr(autoplan, "_site_for", lambda *a, **k: None)
    plan = autoplan._plan_rest(island, game.defs, game.config, world.turn + 1)
    assert [k for k, _ in plan] == ["clear_forest"]
    monkeypatch.setitem(game.config.raw["clearing"], "npc", False)
    assert autoplan._plan_rest(island, game.defs, game.config, world.turn + 1) == []
