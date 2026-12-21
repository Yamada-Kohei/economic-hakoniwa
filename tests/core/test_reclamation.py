"""浅瀬の埋め立て（設計書 08 IN-45）: 命令 reclaim と段 reclamation
（hakoniwa_core/modules/reclamation）。"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core import geo, nature, stock
from hakoniwa_core.autoplan import queue_orders
from hakoniwa_core.economy import debt, freight
from hakoniwa_core.economy import plan as planning
from hakoniwa_core.game import load_game
from hakoniwa_core.modules import construction, reclamation
from hakoniwa_core.modules.construction import Construction
from hakoniwa_core.modules.production import Production
from hakoniwa_core.modules.reclamation import Reclamation
from hakoniwa_core.orders import check_order
from hakoniwa_core.state import ORDER_DONE, Facility
from hakoniwa_core.turn.context import StageContext
from hakoniwa_core.units import money_of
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


def is_land(game, island, pos):
    return fac.is_land(game.defs, island.tile(*pos).terrain)


def free_shallows(game, island):
    """埋め立てられる浅瀬のマス（陸に上下左右で接し、何も建っておらず、港の出口でもない）。"""
    return [
        t
        for t in island.tiles
        if t.terrain == "shallows"
        and reclamation.problem(island, game.defs, game.config, t.x, t.y) is None
    ]


def check(game, island, x, y):
    return check_order(game.defs, game.engine.registry, island, "reclaim", {"x": x, "y": y})


def ctx_of(game, world, stage):
    return StageContext(
        defs=game.defs,
        config=game.config,
        registry=game.engine.registry,
        formulas={},
        turn=world.turn + 1,
        seed=world.seed,
        stage=stage,
        before=world,
    )


def start(game, world):
    island = world.islands[1]
    tile = free_shallows(game, island)[0]
    island.orders.clear()
    queue_orders(island, [("reclaim", {"x": tile.x, "y": tile.y})])
    game.engine.run_turn(world)
    assert island.orders[-1].status == ORDER_DONE
    site = island.facility_at(tile.x, tile.y)
    assert site is not None and site.kind == "reclamation_site" and not site.built
    return tile, site


def test_only_empty_shallows_touching_land_can_be_reclaimed(game, world):
    island = world.islands[1]
    tile = free_shallows(game, island)[0]
    assert check(game, island, tile.x, tile.y).ok
    assert any(is_land(game, island, p) for p in geo.neighbors4(island, (tile.x, tile.y)))
    sea = next(t for t in island.tiles if t.terrain == "sea")
    found = check(game, island, sea.x, sea.y)
    assert found.reason == "reason_reclaim_not_shallows" and found.args == {"terrain": "sea"}
    plain = next(
        t for t in island.tiles if t.terrain == "plain" and island.facility_at(t.x, t.y) is None
    )
    found = check(game, island, plain.x, plain.y)
    assert found.reason == "reason_reclaim_not_shallows" and found.args == {"terrain": "plain"}
    # 沖（上下左右に陸のないマス）は浅瀬でも埋め立てられない（陸から順に埋める）
    far = next(
        t
        for t in island.tiles
        if t.terrain == "sea"
        and not any(is_land(game, island, p) for p in geo.neighbors4(island, (t.x, t.y)))
    )
    far.terrain = "shallows"
    assert check(game, island, far.x, far.y).reason == "reason_reclaim_not_coast"
    assert check(game, island, 999, 0).reason == "reason_out_of_bounds"


def test_a_harbor_keeps_its_way_to_the_sea(game, world):
    """港などの上下左右の海が埋め立てるマスだけになる埋め立ては断る。ほかの海が残れば埋め立てられる。"""
    island = world.islands[1]
    tile, land = next(
        (t, p)
        for t in free_shallows(game, island)
        for p in geo.neighbors4(island, (t.x, t.y))
        if is_land(game, island, p) and island.facility_at(*p) is None
    )
    others = [
        q
        for q in geo.neighbors4(island, land)
        if q != (tile.x, tile.y) and island.facility_at(*q) is None
    ]
    for q in geo.neighbors4(island, land):
        if q != (tile.x, tile.y):
            island.tile(*q).terrain = "plain"
    port = Facility(id=island.next_facility_id(), kind="port", x=land[0], y=land[1])
    island.facilities.append(port)
    found = check(game, island, tile.x, tile.y)
    assert found.reason == "reason_reclaim_cuts_harbor"
    assert found.args == {"facility": "port", "fx": land[0], "fy": land[1]}
    island.tile(*others[0]).terrain = "shallows"
    assert check(game, island, tile.x, tile.y).ok


def _harbor_with_two_shallows(game, island):
    """港を、上下左右の陸でないマスがちょうど浅瀬 2 つ（どちらも埋め立てられる）の陸のマスに置く。
    (港, 浅瀬 A, 浅瀬 B)。"""
    for land in sorted(
        (t.x, t.y)
        for t in island.tiles
        if fac.is_land(game.defs, t.terrain) and island.facility_at(t.x, t.y) is None
    ):
        shallows = [
            q
            for q in geo.neighbors4(island, land)
            if island.tile(*q).terrain == "shallows" and island.facility_at(*q) is None
        ]
        if len(shallows) < 2:
            continue
        a, b = shallows[:2]
        for q in geo.neighbors4(island, land):
            if q not in (a, b) and not is_land(game, island, q):
                island.tile(*q).terrain = "plain"
        if any(reclamation.problem(island, game.defs, game.config, *q) is not None for q in (a, b)):
            continue
        port = Facility(id=island.next_facility_id(), kind="port", x=land[0], y=land[1])
        island.facilities.append(port)
        return port, a, b
    raise AssertionError("浅瀬 2 つに接した陸のマスがない")


def _site_at(island, pos):
    """埋め立ての現場（工事中）を pos に置く。"""
    site = Facility(
        id=island.next_facility_id(),
        kind="reclamation_site",
        x=pos[0],
        y=pos[1],
        owner="state",
        built=False,
    )
    island.facilities.append(site)
    return site


def test_two_sites_cannot_close_a_harbor_between_them(game, world):
    """埋め立ての現場のある浅瀬は海に数えない（ネオンの見直し #9629）。港の海が浅瀬 A と B だけの
    とき、A の工事中に B は埋め立てられない（前は A がまだ浅瀬なので通り、両方済むと港が海を
    失った）。"""
    island = world.islands[1]
    port, a, b = _harbor_with_two_shallows(game, island)
    assert check(game, island, *a).ok and check(game, island, *b).ok
    _site_at(island, a)
    found = check(game, island, *b)
    assert found.reason == "reason_reclaim_cuts_harbor"
    assert found.args == {"facility": "port", "fx": port.x, "fy": port.y}


def test_a_harbor_cannot_rely_on_shallows_under_reclamation(game, world):
    """海が埋め立ての工事中の浅瀬だけの陸のマスには、港を建てられない（済むと海を失うので）。"""
    island = world.islands[1]
    port, a, b = _harbor_with_two_shallows(game, island)
    island.facilities.remove(port)
    island.tile(*b).terrain = "plain"
    land = (port.x, port.y)
    assert fac.placement_problem(game.defs, island, "port", *land, expand=True) != (
        "reason_not_coastal",
        {"facility": "port"},
    )
    _site_at(island, a)
    assert fac.placement_problem(game.defs, island, "port", *land, expand=True) == (
        "reason_not_coastal",
        {"facility": "port"},
    )


def test_freight_reaches_a_site_on_the_shallows(game, world):
    """浅瀬の工事の現場は、運賃の道では道のない陸のマスと同じ重み（ネオンの見直し #9629。前は海と
    同じ 0 で、拠点からの道のりが無く運賃がいつも上限だった）。済んだら運賃の道を計算し直す。"""
    tile, site = start(game, world)
    island = world.islands[1]
    pos = (tile.x, tile.y)
    freight.forget(island)
    weights = freight._weights(island, game.defs)
    assert weights[pos[1] * island.size + pos[0]] == 10
    land = next(p for p in geo.neighbors4(island, pos) if is_land(game, island, p))
    routes = freight.Routes(island, game.defs)
    assert routes.between(land, pos) == routes.between(pos, land) is not None
    assert pos in freight.distances(island, game.defs, game.config)
    # ほかのマスの重みは、現場の無いときと同じ
    island.facilities.remove(site)
    freight.forget(island)
    without = freight._weights(island, game.defs)
    i = pos[1] * island.size + pos[0]
    assert without[i] == 0 and without[:i] + without[i + 1 :] == weights[:i] + weights[i + 1 :]
    island.facilities.append(site)
    # 済んだら運賃の道と率を捨てる（地形と施設が変わる）
    freight.facility_rates(island, game.defs, game.config)
    freight._weights(island, game.defs)
    site.progress = fac.total_progress(game.defs, site)
    Reclamation().run_island(island, ctx_of(game, world, "reclamation"))
    assert freight.WEIGHTS not in island.scratch and "freight_rates" not in island.scratch


def test_orders_in_the_same_turn_drop_stale_freight_paths(game, world):
    """同じターンの命令の段で、前の命令（立ち退きの運賃など）が運賃の道を作った後に埋め立てを始める
    か現場を取り壊すと、運賃の道と率を捨てる（ネオンの確かめ #9646。前は古い重みがそのターンだけ
    残った）。"""
    island = world.islands[1]
    tile = free_shallows(game, island)[0]
    i = tile.y * island.size + tile.x
    ctx = ctx_of(game, world, "execute_orders")
    freight.facility_rates(island, game.defs, game.config)
    assert freight._weights(island, game.defs)[i] == 0
    reclamation.reclaim(island, {"x": tile.x, "y": tile.y}, ctx)
    assert freight.WEIGHTS not in island.scratch and "freight_rates" not in island.scratch
    assert freight._weights(island, game.defs)[i] == 10
    freight.facility_rates(island, game.defs, game.config)
    construction.demolish(island, {"x": tile.x, "y": tile.y}, ctx)
    assert island.facility_at(tile.x, tile.y) is None and tile.terrain == "shallows"
    assert freight.WEIGHTS not in island.scratch and "freight_rates" not in island.scratch
    assert freight._weights(island, game.defs)[i] == 0


def test_a_site_on_the_shallows_does_not_relay_the_grid(game, world):
    """浅瀬の工事の現場は送電網を中継しない（ネオンの見直し #9629。平地になってから線を引く）。"""
    tile, site = start(game, world)
    island = world.islands[1]
    assert (tile.x, tile.y) not in Production._grids(island, game.defs)


def test_the_order_starts_a_state_works(game, world):
    tile, site = start(game, world)
    island = world.islands[1]
    assert site.owner == "state"
    assert any(
        e.kind == "reclamation_started" and e.args == {"x": tile.x, "y": tile.y} for e in island.log
    )
    assert not any(e.kind == "construction_started" for e in island.log)
    assert check(game, island, tile.x, tile.y).reason == "reason_tile_occupied"


def test_the_finished_site_turns_the_shallows_into_plain(game, world):
    tile, site = start(game, world)
    island = world.islands[1]
    total = fac.total_progress(game.defs, site)
    stage = Reclamation()
    site.progress = total - 1
    stage.run_island(island, ctx_of(game, world, "reclamation"))
    assert tile.terrain == "shallows" and site in island.facilities
    site.progress = total
    stage.run_island(island, ctx_of(game, world, "reclamation"))
    assert tile.terrain == "plain"
    fertility = round(game.config.get("reclamation.fertility") * nature.FULL)
    assert tile.ext[nature.FERTILITY] == fertility
    assert site not in island.facilities
    done = [e for e in island.log if e.kind == "reclaimed"]
    assert done and done[-1].args == {"x": tile.x, "y": tile.y}
    # 平地になったマスには農場が建てられ、隣の浅瀬は陸に接したので続けて埋め立てられる
    assert fac.placement_problem(game.defs, island, "farm", tile.x, tile.y) is None
    for p in geo.neighbors4(island, (tile.x, tile.y)):
        if island.tile(*p).terrain == "shallows":
            found = reclamation.problem(island, game.defs, game.config, *p)
            assert found is None or found[0] != "reason_reclaim_not_coast"


def test_the_construction_stage_leaves_the_finished_site_to_reclamation(game, world):
    """建設の段は済んだ現場を建った施設にしない（段 reclamation が平地にして取り除く）。"""
    tile, site = start(game, world)
    island = world.islands[1]
    for good, qty in fac.materials_of(game.defs, site).items():
        stock.add(site.stock, good, qty, world.turn, game.defs.goods)
    site.workers = fac.construction_labor(game.defs, site)
    site.progress = fac.total_progress(game.defs, site) - 1
    Construction().run_island(island, ctx_of(game, world, "construction"))
    assert site.progress == fac.total_progress(game.defs, site)
    assert site in island.facilities and not site.built
    Reclamation().run_island(island, ctx_of(game, world, "reclamation"))
    assert tile.terrain == "plain" and island.facility_at(tile.x, tile.y) is None


def test_a_turn_finishes_the_site(game, world):
    tile, site = start(game, world)
    island = world.islands[1]
    site.progress = fac.total_progress(game.defs, site)
    game.engine.run_turn(world)
    assert tile.terrain == "plain" and island.facility_at(tile.x, tile.y) is None


def test_demolishing_the_site_leaves_the_shallows(game, world):
    tile, site = start(game, world)
    island = world.islands[1]
    queue_orders(island, [("demolish", {"x": tile.x, "y": tile.y})])
    game.engine.run_turn(world)
    assert island.facility_at(tile.x, tile.y) is None
    assert tile.terrain == "shallows"


def test_the_estimate_counts_wages_and_materials_at_todays_prices(game, world):
    island = world.islands[1]
    est = reclamation.estimate(island, game.defs, game.config)
    spec = game.defs.facilities["reclamation_site"]["construction"]
    turns = spec["turns"] * planning.build_factor(island, game.defs)
    assert est.turns == turns and est.labor == spec["labor"]
    wages = round(spec["labor"] * turns * island.economy.average_wage)
    prices = island.economy.prices
    goods = sum(money_of(prices.get(g, 0), q) for g, q in spec["materials"].items())
    assert est.cost == wages + goods and est.cost > 0
    assert est.gdp == debt.annual_gdp(island.economy)


def test_the_estimate_pays_at_least_the_minimum_wage(game, world):
    """見込みの賃金は工事の作業員に払う額（平均賃金。最低賃金より下げない。ネオンの見直し
    #9629）。"""
    island = world.islands[1]
    island.policy.minimum_wage = island.economy.average_wage * 2
    est = reclamation.estimate(island, game.defs, game.config)
    spec = game.defs.facilities["reclamation_site"]["construction"]
    wages = round(spec["labor"] * est.turns * island.policy.minimum_wage)
    prices = island.economy.prices
    goods = sum(money_of(prices.get(g, 0), q) for g, q in spec["materials"].items())
    assert est.cost == wages + goods


def test_the_materials_need_no_quarry(game):
    """埋め立ての資材は採石場のない島でも手に入る物だけ（海外の商人が売る燃料・機械・建材）。"""
    materials = game.defs.facilities["reclamation_site"]["construction"]["materials"]
    assert "stone" not in materials
    assert set(materials) <= {"fuel", "machinery", "building_materials"}
