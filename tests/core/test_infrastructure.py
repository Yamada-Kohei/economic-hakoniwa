"""フェーズ2-3 のインフラ・公共事業・教育・技術者を、小さな手作りの島で確かめる。"""

from __future__ import annotations

import pytest

from hakoniwa_core import autoplan, infra, stock
from hakoniwa_core import facilities as fac
from hakoniwa_core.economy import EDUCATION, freight, funds, groundwork, productivity
from hakoniwa_core.economy.households import family_of, set_workers
from hakoniwa_core.economy.prices import material_limit
from hakoniwa_core.modules import infrastructure as public_works
from hakoniwa_core.modules.infrastructure import Works
from hakoniwa_core.orders import check_order
from hakoniwa_core.turn.context import StageContext
from hakoniwa_core.units import money_of, part, to_basis
from tests.core.test_rules import (
    add,
    freight_island,
    home,
    make_island,
    run,
    with_economy,
    without_roads,
)
from tests.core.test_rules import game as game  # noqa: F401  （試験の部品を使い回す）

ROAD = "road"
WORKS = ["employment", "construction", "payroll", "market", "infrastructure"]


def wear(game, kind: str) -> int:
    return round(game.defs.infrastructure[kind]["wear"] * infra.FULL)


# --- 建国と移し替えの初めの値 ---------------------------------------------------------


def test_groundwork_sets_roads_water_school_and_engineers(game):
    island = make_island(game)
    home(game, island, 5, 6, 8000, level="city")
    add(island, "farm", 9, 9)
    island.tile(9, 11).infra["power"] = 1  # フェーズ1・2 の送電線
    with_economy(game, island, groundwork=True)
    assert island.economy.ext["version"] == groundwork.VERSION
    # 送電線は送電網 100%、施設と町のマスとその周りは道路 60%、都市のマスは上下水道 80%
    assert island.tile(9, 11).infra["power"] == [infra.FULL, infra.FULL]
    for x, y in ((9, 9), (10, 10), (5, 6), (4, 7)):
        assert infra.level(island.tile(x, y), ROAD) == 600
    assert infra.level(island.tile(12, 3), ROAD) == 0
    assert infra.water(game.defs, island.tile(5, 6)) == 800
    # 首都の近くに学校が建った状態で1つ、教育水準 60%、教育費の予算、技術者
    schools = [f for f in island.facilities if f.kind == "school"]
    assert len(schools) == 1 and schools[0].built
    assert island.economy.education == 600
    assert island.policy.budget[EDUCATION] > 0
    assert island.economy.workers[fac.ENGINEER] > 0
    # 2度目は何もしない
    groundwork.prepare(island, game.defs, game.config)
    assert sum(1 for f in island.facilities if f.kind == "school") == 1


# --- 工事の命令と公共事業 ------------------------------------------------------------


def test_order_queues_land_tiles_once(game):
    island = make_island(game)
    home(game, island, 5, 6, 2000)
    with_economy(game, island)
    without_roads(island)
    payload = {"kind": ROAD, "tiles": [[3, 3], [4, 3], [0, 0]]}  # (0, 0) は海
    run(game, island, ["execute_orders"], orders=[("build_infrastructure", payload)])
    assert infra.queue(island) == [[ROAD, 3, 3], [ROAD, 4, 3]]
    assert [e.args["count"] for e in island.log if e.kind == "infrastructure_ordered"] == [2]
    # 並んでいるマスと海だけなら、命令は通らない
    again = check_order(game.defs, game.registry, island, "build_infrastructure", payload)
    assert not again.ok
    unknown = {"kind": "canal", "tiles": [[5, 5]]}
    assert not check_order(game.defs, game.registry, island, "build_infrastructure", unknown).ok


def test_public_works_build_a_queued_road_from_the_warehouse(game):
    island = make_island(game)
    home(game, island, 5, 6, 6000)
    with_economy(game, island)
    without_roads(island)
    infra.enqueue(island, ROAD, [(3, 3)])
    # 石材を作れない島なので、道路は代わりの資材（建材）で作る
    fallback = game.defs.infrastructure[ROAD]["fallback"]["building_materials"]
    stock.add(island.warehouse, "building_materials", 10_000, 0, game.defs.goods)
    run(game, island, WORKS)  # 1ターン目は、国の倉庫から工事の資材が移るだけ
    assert infra.level(island.tile(3, 3), ROAD) == 0
    run(game, island, WORKS)
    tile = island.tile(3, 3)
    assert infra.level(tile, ROAD) == infra.FULL - wear(game, ROAD)  # 工事の後に傷む
    assert infra.keep(tile, ROAD) == infra.FULL
    assert infra.queue(island) == []
    assert island.stats["works.workers"] > 0
    used = 10_000 - stock.total(island.warehouse, "building_materials")
    assert used >= fallback


def test_roads_wear_and_are_kept_up(game):
    island = make_island(game)
    home(game, island, 5, 6, 6000)
    with_economy(game, island)
    tile = island.tile(5, 6)  # 町のマスは道路 60%
    run(game, island, ["infrastructure"])
    assert infra.level(tile, ROAD) == 600 - wear(game, ROAD)
    assert infra.keep(tile, ROAD) == 600
    stock.add(island.warehouse, "building_materials", 10_000, 0, game.defs.goods)
    run(game, island, WORKS, turns=3)
    # 維持の工事が、傷んだ分を毎ターン目標まで戻す（そのターンの終わりにまた傷む）
    assert infra.level(tile, ROAD) == 600 - wear(game, ROAD)
    assert stock.total(island.warehouse, "building_materials") < 10_000


def _ctx(game, stage: str = "employment") -> StageContext:
    return StageContext(
        defs=game.defs,
        config=game.config,
        registry=game.registry,
        formulas=game.engine.formulas,
        turn=2,
        seed=0,
        stage=stage,
        before=None,
    )


def _queued_worn_road(game):
    """維持の目標 60% から 50% まで傷んだ道路を、工事の列に並べた島（IN-28）。"""
    island = make_island(game)
    home(game, island, 5, 6, 6000)
    with_economy(game, island)
    tile = island.tile(5, 6)
    infra.set_level(tile, ROAD, 500, 600)
    infra.enqueue(island, ROAD, [(5, 6)])
    return island, tile


def test_queued_tiles_are_kept_up_to_the_target_and_new_works_take_the_rest(game):
    # 並んだマスを維持から外していたので、新しい工事の順番を待つ間ずっと傷んだ（島 22 の (18,11)）
    island, tile = _queued_worn_road(game)
    works = Works(island, _ctx(game))
    upkeep = [i for i in works.upkeep() if (i.x, i.y) == (5, 6) and i.kind == ROAD]
    build = [i for i in works.build() if (i.x, i.y) == (5, 6)]
    assert [i.amount for i in upkeep] == [100]  # 目標まで
    assert [i.amount for i in build] == [400]  # 目標から 100% まで（step の上限は今どおり）
    # 次のターンの見積もりでも、同じマスを二重に数えない（傷みの分は維持の方）
    ahead_up = [i for i in works.upkeep(ahead=True) if (i.x, i.y) == (5, 6) and i.kind == ROAD]
    ahead_build = [i for i in works.build(ahead=True) if (i.x, i.y) == (5, 6)]
    assert ahead_up[0].amount + ahead_build[0].amount == infra.FULL - (500 - wear(game, ROAD))
    assert ahead_build[0].amount == 400


def _progress_with(game, island, items, workers: int, stock_qty: int = 10_000) -> None:
    stock.add(public_works.works_stock(island), "building_materials", stock_qty, 0, game.defs.goods)
    island.scratch[public_works.WORKS] = {"items": items, "hired": workers}
    public_works.progress(island, _ctx(game, "construction"))


def test_a_queued_tile_with_only_upkeep_hands_goes_back_to_the_target(game):
    island, tile = _queued_worn_road(game)
    works = Works(island, _ctx(game))
    upkeep = [i for i in works.upkeep() if (i.x, i.y) == (5, 6) and i.kind == ROAD]
    build = [i for i in works.build() if (i.x, i.y) == (5, 6)]
    # 雇えたのは維持の分だけ（新しい工事に人が回らない）
    _progress_with(game, island, upkeep + build, workers=-(-upkeep[0].labor // 1000))
    assert infra.level(tile, ROAD) == 600
    assert infra.keep(tile, ROAD) == 600
    assert infra.queued(island, ROAD, 5, 6)  # 改良の工事は列に残る


def test_new_works_ahead_of_upkeep_fill_below_the_target_without_waste(game):
    # 計画経済で新しい工事の優先度が高いと、新しい工事が先に進む。目標より下の分をまず埋め、
    # 後の維持は上げる分がなければ人手も資材も使わない
    island, tile = _queued_worn_road(game)
    works = Works(island, _ctx(game))
    upkeep = [i for i in works.upkeep() if (i.x, i.y) == (5, 6) and i.kind == ROAD]
    build = [i for i in works.build() if (i.x, i.y) == (5, 6)]
    per = game.defs.infrastructure[ROAD]["fallback"]["building_materials"]
    workers = -(-build[0].labor // 1000)  # 新しい工事の分（400）だけの人手
    _progress_with(game, island, build + upkeep, workers=workers, stock_qty=10_000)
    assert infra.level(tile, ROAD) == 900  # 50% から 400 上がる
    used = 10_000 - stock.total(public_works.works_stock(island), "building_materials")
    assert used == -(-per * 400 // infra.FULL)  # 維持の分の資材は使っていない


def test_new_works_ahead_of_upkeep_with_enough_hands_finish_the_tile(game):
    # 新しい工事が先に目標より下を埋めたら、後の維持の人手と資材は残りを 100% へ上げる（二重に
    # 払わない）
    island, tile = _queued_worn_road(game)
    works = Works(island, _ctx(game))
    upkeep = [i for i in works.upkeep() if (i.x, i.y) == (5, 6) and i.kind == ROAD]
    build = [i for i in works.build() if (i.x, i.y) == (5, 6)]
    per = game.defs.infrastructure[ROAD]["fallback"]["building_materials"]
    workers = -(-(build[0].labor + upkeep[0].labor) // 1000)
    _progress_with(game, island, build + upkeep, workers=workers, stock_qty=10_000)
    assert infra.level(tile, ROAD) == infra.FULL
    used = 10_000 - stock.total(public_works.works_stock(island), "building_materials")
    assert used == -(-per * 500 // infra.FULL)
    assert not infra.queued(island, ROAD, 5, 6)


def test_a_tile_rises_at_most_one_step_a_turn_with_upkeep_and_new_works(game):
    # 工期 2 の上下水道が 0% まで傷んで（目標 60%）並んでいても、1ターンに上がるのは 50% まで
    island, _ = _queued_worn_road(game)
    tile = island.tile(5, 6)
    infra.set_level(tile, "water", 0, 600)
    infra.enqueue(island, "water", [(5, 6)])
    works = Works(island, _ctx(game))
    step = works.step("water")
    upkeep = [i for i in works.upkeep() if (i.x, i.y) == (5, 6) and i.kind == "water"]
    build = [i for i in works.build() if (i.x, i.y, i.kind) == (5, 6, "water")]
    assert [i.amount for i in upkeep] == [step]
    assert build == []
    for good in game.defs.infrastructure["water"]["fallback"]:
        stock.add(public_works.works_stock(island), good, 10_000, 0, game.defs.goods)
    _progress_with(game, island, upkeep, workers=10_000)
    assert infra.level(tile, "water") == step


def test_a_queued_tile_kept_at_full_is_not_called_stalled_while_upkeep_moves_it(game):
    # 目標 100% のまま傷んだマス（ミサイルなど）を並べると、新しい工事の分はなく維持が戻す
    island = make_island(game)
    home(game, island, 5, 6, 6000)
    with_economy(game, island)
    tile = island.tile(5, 6)
    infra.set_level(tile, ROAD, 200, infra.FULL)
    infra.enqueue(island, ROAD, [(5, 6)])
    works = Works(island, _ctx(game))
    assert [i for i in works.build() if (i.x, i.y) == (5, 6)] == []
    upkeep = [i for i in works.upkeep() if (i.x, i.y) == (5, 6) and i.kind == ROAD]
    public_works.works_state(island)["stalled"] = 1
    _progress_with(game, island, upkeep, workers=upkeep[0].labor // 2000)  # 半分の人手
    assert infra.level(tile, ROAD) == 600
    assert infra.queued(island, ROAD, 5, 6)
    assert "stalled" not in public_works.works_state(island)  # 進んでいるので止まりではない


def _works_state(game, island, labor: int, held: int, reach=None) -> dict:
    """雇用の段の途中（公共事業の量を決め、held 人分の賃金を取り置いた後）の状態を作る。"""
    wage = island.economy.average_wage
    funds.commit(island, public_works.PAYER, held * wage)
    state = {
        "items": [],
        "labor": labor * 1000,
        "held": held,
        "wage": wage,
        "have": {},
        "reach": reach,
        "why": "",
    }
    island.scratch[public_works.WORKS] = state
    return state


def test_works_with_no_one_to_hire_say_workers_and_give_back_the_wages(game):
    # 人手不足なのに「公共事業費が足りず」と出していた（むすび四角騎士団領の苦情）
    island = make_island(game)
    home(game, island, 5, 6, 6000)
    with_economy(game, island)
    before = funds.available(island, public_works.PAYER)
    state = _works_state(game, island, labor=5, held=5)
    staff = public_works.hire(island, {}, [(5, 6)])
    assert staff == {}
    assert state["hired"] == 0
    assert state["why"] == "workers"
    assert funds.available(island, public_works.PAYER) == before  # 取り置きは戻る
    assert public_works.works_state(island)["reach"] == 0


def test_works_take_shop_workers_when_no_one_is_jobless(game):
    island = make_island(game)
    home(game, island, 5, 6, 6000)
    with_economy(game, island)
    state = _works_state(game, island, labor=5, held=5)
    asked = []

    def poach(missing):
        asked.append(missing)
        return {(5, 6): 3}

    staff = public_works.hire(island, {(5, 6): 1}, [(5, 6)], poach=poach, poachable=3)
    assert asked == [4]  # 失業者 1 人を雇った残り
    assert staff == {(5, 6): 4}
    assert state["hired"] == 4
    assert state["why"] == "workers"
    assert public_works.works_state(island)["reach"] == 1 + 3


def test_works_hold_wages_only_for_the_workers_they_could_reach(game):
    # 雇えない作業員の賃金で公共事業費の月割りを埋めない（後ろの工事を止めない）
    island = make_island(game)
    home(game, island, 5, 6, 6000)
    with_economy(game, island)
    without_roads(island)
    stock.add(island.warehouse, "building_materials", 10_000, 0, game.defs.goods)
    infra.enqueue(island, ROAD, [(3, 3), (4, 3)])
    run(game, island, WORKS)  # 国の倉庫から工事の資材が移る
    public_works.works_state(island)["reach"] = 2
    island.scratch.pop(public_works.WORKS, None)
    ctx = StageContext(
        defs=game.defs,
        config=game.config,
        registry=game.registry,
        formulas=game.engine.formulas,
        turn=2,
        seed=0,
        stage="employment",
        before=None,
    )
    wage = island.economy.average_wage
    before = funds.available(island, public_works.PAYER)
    wanted = public_works.plan(island, ctx, upkeep=False, wage=wage)
    state = island.scratch[public_works.WORKS]
    assert wanted > 2
    assert state["held"] == 2
    holds = sum(state["holds"])
    assert before - funds.available(island, public_works.PAYER) == 2 * wage + holds
    # 雇うときに人がいれば、残っている公共事業費で取り置きを超えて雇う
    staff = public_works.hire(island, {(5, 6): 10_000}, [(5, 6)])
    assert sum(staff.values()) == wanted
    assert state.get("why") == ""


# --- 次のターンの資材の代金の見込み（IN-46、W-406） -------------------------------------------


def _held_for_materials(game, monkeypatch, on: bool, level: int) -> tuple[int, int]:
    """道路が level まで傷んだ町のマスのある島で、雇用の段が維持の資材に取り置く額と、同じターンの
    市場の段で本当に買う維持の資材の代金（同じ指値）。工事の資材は、このターンの維持の分だけある。"""
    monkeypatch.setitem(game.config.raw["infrastructure"], "estimate_after_work", on)
    island = make_island(game)
    home(game, island, 5, 6, 6000)
    maker = add(island, "farm", 12, 9)
    with_economy(game, island)
    without_roads(island)
    infra.set_level(island.tile(5, 6), ROAD, level, 600)
    maker.economy["sales"] = {"building_materials": [10**9, 0, 0]}
    good = "building_materials"
    ctx = _ctx(game)
    now = Works(island, ctx).upkeep()
    need = sum(i.materials.get(good, 0) for i in now)
    stock.add(public_works.works_stock(island), good, need, 0, game.defs.goods)
    public_works.plan(island, ctx, upkeep=True, wage=1)
    held = sum(public_works.holds(island))
    island.scratch[public_works.WORKS]["hired"] = 10**6
    public_works.progress(island, _ctx(game, "construction"))
    # 市場の段で買い足す量を、雇用の段の見込みと同じ値段と運賃で数える
    wants = public_works.wants(island, _ctx(game, "market"), True)
    limit = material_limit(island, game.config, good, to_basis(game.config.get("market.band")))
    cost = money_of(limit, wants.get(good, 0))
    return held, cost + part(cost, freight.last_household(island, good))


@pytest.mark.parametrize("level", [595, 550, 300])
def test_the_hold_for_next_turns_materials_counts_the_work_done_this_turn(game, monkeypatch, level):
    held, spent = _held_for_materials(game, monkeypatch, True, level)
    assert spent > 0
    assert held == spent  # このターンに直す分を引いて、次のターンの分だけを取り置く
    before, same = _held_for_materials(game, monkeypatch, False, level)
    assert same == spent
    assert before > 1.5 * spent  # 切: このターンに直す分をもう一度数えていた


def test_a_new_road_finished_this_turn_needs_no_materials_next_turn(game):
    island, tile = _queued_worn_road(game)
    works = Works(island, _ctx(game))
    ahead = works.build(ahead=True)
    assert [(i.x, i.y) for i in ahead] == [(5, 6)]
    up = 600 - infra.level(tile, ROAD)
    assert works.after(ahead, {(ROAD, 5, 6): up + 400}) == []  # 仕上がって列から外れる
    left = works.after(ahead, {(ROAD, 5, 6): up + 100})  # 70% まで上がるなら、残りは 30%
    assert [i.amount for i in left] == [300 + wear(game, ROAD)]
    assert works.after(ahead, {}) == ahead


# --- 効き目 ---------------------------------------------------------------------------


def test_infrastructure_and_education_change_productivity(game):
    island = make_island(game)
    home(game, island, 5, 6, 4000)
    farm = add(island, "farm", 9, 9)  # インフラ 0.3・教育 0.2
    with_economy(game, island)
    without_roads(island)
    # 交通 0% なら 1 + 0.3 ×（0.7 − 1）、教育 60% は 1
    assert productivity.update(island, game.defs, game.config, farm) == 910
    for x in range(8, 11):
        for y in range(8, 11):
            infra.set_level(island.tile(x, y), ROAD, infra.FULL)
    assert productivity.update(island, game.defs, game.config, farm) == 1060
    island.economy.education = infra.FULL
    assert productivity.update(island, game.defs, game.config, farm) == round(1.06 * 1.04 * 1000)


def test_roads_shorten_freight(game):
    island, far, plant, _, _ = freight_island(game)  # 道路なし
    before = freight.compute(island, game.defs, game.config)[0][far.id]
    for y in (10, 11, 12):  # 林業場 (12, 12) から建材工場 (12, 10) までの道
        infra.set_level(island.tile(12, y), ROAD, infra.FULL)
    freight.forget(island)
    after = freight.compute(island, game.defs, game.config)[0][far.id]
    assert after == before // 2  # 道路 100% のマスを越える重さは 0.5


# --- 教育と技術者 ----------------------------------------------------------------------


def test_school_moves_education_toward_its_goal(game):
    """教育水準は働き手のうち学んだ人の割合（回3）。子どもたちの学んだ割合が通う年数で、働き手が
    働く年数で入れ替わるので、学校を建てても止めても数十年かけて動く（上がるのも下がるのも同じ
    速さ）。"""
    settings = game.config.get("education")
    school_turns = settings["school_years"] * 12
    work_turns = settings["working_years"] * 12
    island = make_island(game)
    home(game, island, 5, 6, 20_000)  # 子ども 3,000 人（学校1つの定員）
    with_economy(game, island, groundwork=True)
    school = next(f for f in island.facilities if f.kind == "school")
    school.operating_rate = fac.FULL
    run(game, island, ["education"])
    schooled = 0.6 + 0.4 / school_turns
    assert island.economy.ext["schooled"] == pytest.approx(schooled, abs=1e-6)
    assert island.economy.ext["education_stock"] == pytest.approx(
        0.6 + (schooled - 0.6) / work_turns, abs=1e-6
    )
    assert island.economy.education == 600
    assert island.stats["education.goal"] == 100
    for _ in range(12 * 10):  # 10年たつと、学んだ子どもが働き手に入って上がり始める
        run(game, island, ["education"])
    risen = island.economy.education
    assert 600 < risen < 700
    schooled = island.economy.ext["schooled"]
    school.operating_rate = (
        0  # 休校: 子どもの学んだ割合は下がり始めるが、働き手はすぐには下がらない
    )
    for _ in range(12):
        run(game, island, ["education"])
    assert island.economy.ext["schooled"] < schooled
    assert risen <= island.economy.education < risen + 20  # 前に学んだ若い人がまだ入ってくる


def test_university_trains_engineers_and_some_retire(game):
    island = make_island(game)
    home(game, island, 5, 6, 20_000)
    university = add(island, "university", 9, 9)
    with_economy(game, island, groundwork=True)
    university.operating_rate = fac.FULL
    pool = island.economy.workers[fac.ENGINEER]
    rate = game.config.get("education.retire_rate")
    run(game, island, ["education"])
    assert island.economy.workers[fac.ENGINEER] == pool + 10 - int(pool * rate)
    assert island.stats["engineers.trained"] == 10
    layer = island.economy.households["engineers"]
    assert layer["persons"] == family_of(
        game.defs, fac.ENGINEER, island.economy.workers[fac.ENGINEER]
    )


def test_engineers_take_their_seats_and_spare_ones_fill_general_jobs(game):
    island = make_island(game)
    home(game, island, 5, 6, 8000)  # 一般の労働者 4,000 人
    plant = add(island, "machinery_plant", 6, 5, stock={"steel": 4000})  # 一般 1,350・技術者 150
    far = add(island, "farm", 12, 12)  # 通勤圏の外
    with_economy(game, island)  # 技術者 0
    run(game, island, ["employment"])
    # 技術者がいなければ席は埋まらず、稼働率の上限は 0.6
    assert plant.economy["engineers_wanted"] == 150 and "engineers" not in plant.economy
    assert fac.engineer_cap(game.config, plant) == 600
    assert far.workers == 0
    set_workers(island, game.defs, fac.ENGINEER, 400)
    run(game, island, ["employment"])
    assert plant.economy["engineers"] == 150
    assert fac.engineer_cap(game.config, plant) == fac.FULL
    assert plant.economy["engineer_wage"] == 2 * plant.economy["wage"]
    # 余った 250 人は、通勤圏の外の農場の一般の席にも就く
    assert far.economy["engineers_general"] == 250
    assert far.workers == 250


def test_fewer_students_enter_university_when_engineers_are_jobless(game):
    island = make_island(game)
    home(game, island, 5, 6, 8000)  # 一般の労働者 4,000 人で、どの施設の一般の席も埋まる
    add(island, "machinery_plant", 6, 5, stock={"steel": 4000})  # 技術者の席 150
    university = add(island, "university", 7, 6)
    with_economy(game, island)
    university.operating_rate = fac.FULL
    set_workers(island, game.defs, fac.ENGINEER, 176)
    run(game, island, ["employment", "education"])
    # 26 人が席に就けず、失業率 14.8%。上限 30% の半分ほどなので、入学は半分ほど
    jobless = 26 / 176
    share = 1 - jobless / game.config.get("education.intake_unemployment")
    assert island.stats["engineers.trained"] == int(10 * share) == 5
    set_workers(island, game.defs, fac.ENGINEER, 400)  # 失業率が上限を超えると、入学はない
    run(game, island, ["employment", "education"])
    assert island.stats["engineers.trained"] == 0


# --- 標準の計画 ------------------------------------------------------------------------


def test_plan_keeps_the_machinery_a_steel_mill_waits_for(game):
    island = make_island(game)
    home(game, island, 5, 6, 8000)
    add(island, "steel_mill", 9, 9, built=False)  # 機械 5 を待つ。島に鋼鉄と機械を作る施設はない
    with_economy(game, island)
    island.warehouse = {}
    for good, qty in (("machinery", 5000), ("steel", 20_000), ("building_materials", 200_000)):
        stock.add(island.warehouse, good, qty, 0, game.defs.goods)
    # 倉庫の機械は製鉄所の分しかないので、機械を使う発電所は建てない（製鉄所と機械工場が
    # 互いの鋼鉄と機械を待って止まるので）。機械を作る機械工場は建ててよい
    assert not autoplan._materials_ok(island, game.defs, game.config, "thermal_power_plant")
    assert autoplan._materials_ok(island, game.defs, game.config, "machinery_plant")
    stock.add(island.warehouse, "machinery", 5000, 0, game.defs.goods)
    assert autoplan._materials_ok(island, game.defs, game.config, "thermal_power_plant")


def test_plan_keeps_the_machinery_to_start_the_steel_chain(game):
    island = make_island(game)
    home(game, island, 5, 6, 8000)
    with_economy(game, island)
    island.warehouse = {}
    for good, qty in (("machinery", 8000), ("steel", 20_000), ("building_materials", 200_000)):
        stock.add(island.warehouse, good, qty, 0, game.defs.goods)
    # 製鉄所がまだないので、製鉄所を建てる分の機械 5 は残す。機械 5 を使う消費財工場は建てない
    keep = autoplan._chain_keep(island, game.defs, game.config)
    assert keep["machinery"] == 5000 and keep["steel"] == 10_000
    assert not autoplan._materials_ok(island, game.defs, game.config, "consumer_goods_factory")
    assert autoplan._materials_ok(island, game.defs, game.config, "steel_mill")
    assert autoplan._materials_ok(island, game.defs, game.config, "bank")  # 機械 1 なら残りで足りる


def test_plan_starts_the_steel_chain_from_the_steel_mill(game):
    island = make_island(game)  # 石炭と鉄鉱石の島
    home(game, island, 5, 6, 8000)
    with_economy(game, island)
    island.warehouse = {}
    for good, qty in (("machinery", 20_000), ("steel", 40_000), ("building_materials", 200_000)):
        stock.add(island.warehouse, good, qty, 0, game.defs.goods)

    def starters():
        return [kind for kind, _ in autoplan._chain_starters(island, game.defs, game.config)]

    # 鋼鉄も機械も島で作っていない。上流の製鉄所を先に（機械工場が初めの鋼鉄を使い切ると、
    # 製鉄所の機械が出てこない。W-274）
    assert starters() == ["steel_mill"]
    add(island, "steel_mill", 9, 9, built=False)
    assert starters() == ["machinery_plant"]  # 製鉄所の工事が始まったら、機械工場
    add(island, "machinery_plant", 10, 9, built=False)
    assert starters() == []
    # 鉄鉱石のない島では製鉄所を動かせないので、口火は切らない
    island.resources = ["coal"]
    island.facilities = [f for f in island.facilities if f.built]
    assert starters() == []


def test_plan_builds_the_mine_before_the_steel_mill(game):
    island = make_island(game)  # 石炭と鉄鉱石の島
    home(game, island, 5, 6, 8000)
    with_economy(game, island)

    def order(kind):
        return list(autoplan._raw_first(island, game.defs, game.config, iter([(kind, "default")])))

    # 島で掘っていない鉱業資源を使う施設は、鉱山を先に（W-274）
    mill = ("steel_mill", "default")
    assert order("steel_mill") == [("mine", "coal"), ("mine", "iron_ore"), mill]
    add(island, "mine", 12, 12, recipe="coal", built=False)  # 工事中の鉱山も掘っていると見る
    assert order("steel_mill") == [("mine", "iron_ore"), mill]
    assert order("machinery_plant") == [("machinery_plant", "default")]  # 鉱業資源を使わない


def test_plan_waits_for_machinery_made_from_the_first_steel(game):
    island = make_island(game)
    home(game, island, 5, 6, 8000)
    add(island, "machinery_plant", 9, 9, stock={"steel": 4000})  # 初めの倉庫の鋼鉄で動いている
    with_economy(game, island)
    island.warehouse = {}
    for good, qty in (("machinery", 2000), ("building_materials", 200_000)):
        stock.add(island.warehouse, good, qty, 0, game.defs.goods)
    # 島の機械は、製鉄所がないと鋼鉄が尽きて止まる。島で作っているとは見ず、倉庫に製鉄所の分
    # （機械 5）がそろうまで着工しない（種 2 の 1 島で工事が 93% で止まった。W-274）
    assert not autoplan._materials_ok(island, game.defs, game.config, "steel_mill")
    stock.add(island.warehouse, "machinery", 3000, 0, game.defs.goods)
    assert autoplan._materials_ok(island, game.defs, game.config, "steel_mill")
    # 機械工場の機械を当てにする施設のうち、製鉄所のほかは今までどおり（島で作っている）
    island.warehouse = {}
    stock.add(island.warehouse, "building_materials", 200_000, 0, game.defs.goods)
    assert autoplan._materials_ok(island, game.defs, game.config, "consumer_goods_factory")


def test_plan_builds_building_materials_before_a_university_it_cannot_supply(game):
    island = make_island(game)
    home(game, island, 5, 6, 8000)
    add(island, "machinery_plant", 9, 9, stock={"steel": 4000})  # 技術者が要る（島の技術者は 0）
    with_economy(game, island)
    island.warehouse = {}
    stock.add(island.warehouse, "wood", 100_000, 0, game.defs.goods)
    # 建材を作る施設がなく倉庫にもないので、大学より先に建材工場
    got = list(autoplan._education(island, game.defs, game.config))
    assert any(kind == "building_materials_plant" for kind, _ in got)
    assert all(kind != "university" for kind, _ in got)


def test_power_lines_use_wood_while_the_steel_mill_is_not_running(game):
    island = make_island(game)
    home(game, island, 5, 6, 6000)
    mill = add(island, "steel_mill", 9, 9)
    with_economy(game, island)
    island.warehouse = {}
    stock.add(island.warehouse, "wood", 10_000, 0, game.defs.goods)
    ctx = StageContext(
        defs=game.defs,
        config=game.config,
        registry=game.registry,
        formulas=game.engine.formulas,
        turn=1,
        seed=0,
        stage="test",
        before=None,
    )
    spec = game.defs.infrastructure["power"]
    # 送電網につながらず動いていない製鉄所の鋼鉄は当てにせず、木の柱でつなぐ
    mill.operating_rate = 0
    assert Works(island, ctx).materials("power") == dict(spec["fallback"])
    island.scratch.clear()  # 次のターン
    mill.operating_rate = fac.FULL
    assert Works(island, ctx).materials("power") == dict(spec["materials"])
