"""農場の段階（W-190。FM-50・FM-51）: 手作業 → 機械化 → 近代化。肥料のない畑（FM-53）。"""

from __future__ import annotations

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core import stock
from hakoniwa_core.economy import equipment
from hakoniwa_core.game import load_game
from hakoniwa_core.state import OrderState
from hakoniwa_core.state.generate import generate_world


@pytest.fixture(scope="module")
def game():
    return load_game()


@pytest.fixture
def world(game):
    world = generate_world(3, 3, game.config, game.defs)
    game.engine.run_turn(world)
    return world


def order(game, world, island, kind, payload):
    island.orders = [OrderState(id=1, seq=1, kind=kind, payload=payload)]
    game.engine.run_turn(world)
    return island.orders[0]


def _state_farm(world):
    for island in world.islands.values():
        for f in island.facilities:
            if f.kind == "farm" and f.built and f.owner == "state" and fac.on_map(f):
                return island, f
    raise AssertionError("国営の農場がない")


def _finish(game, world, island, farm, turns=40):
    for _ in range(turns):
        if not any(fac.expansion_of(f) == farm.id for f in island.facilities):
            return
        game.engine.run_turn(world)


# --- 定義 -----------------------------------------------------------------------------------


def test_grade_recipes_follow_the_real_ratios(game):
    recipes = game.defs.facilities["farm"]["recipes"]
    manual = recipes["default"]["outputs"]["grain"]
    mech = recipes["default_mechanized"]
    modern = recipes["fertilized_modern"]
    assert mech["outputs"]["grain"] == pytest.approx(manual * 1.1, abs=1)
    assert mech["labor"] == pytest.approx(0.34)  # 約 3 分の 1
    assert mech["inputs"]["fuel"] > 0
    # 手作業・肥料なしから見て全部で約 2 倍（日本の米 1.7 倍・インドの小麦 3 倍の間）
    assert 1.9 < modern["outputs"]["grain"] / manual < 2.4
    assert modern["inputs"]["chemicals"] == 2 * recipes["fertilized"]["inputs"]["chemicals"]
    assert [r["grade"] for r in (recipes["default"], mech, modern)] == [0, 1, 2]


def test_grade_recipes_are_not_chosen_for_entry_or_prices(game):
    from hakoniwa_core.defs.kinds import is_variant

    recipes = game.defs.facilities["farm"]["recipes"]
    assert not is_variant("default", recipes["default"])
    assert is_variant("default_mechanized", recipes["default_mechanized"])


def test_regrade_keeps_the_crop(game):
    defs = game.defs
    assert fac.regrade(defs, "farm", "cotton", 1) == "cotton_mechanized"
    assert fac.regrade(defs, "farm", "cotton_fertilized", 1) == "cotton_fertilized_mechanized"
    assert fac.regrade(defs, "farm", "default", 2) == "fertilized_modern"
    assert fac.regrade(defs, "farm", "luxury_crop", 2) == "luxury_crop_fertilized_modern"


# --- 工事 -----------------------------------------------------------------------------------


def test_build_on_a_state_farm_raises_the_grade(game, world):
    island, farm = _state_farm(world)
    before = fac.workers_of(game.defs, farm)
    payload = {"facility": "farm", "x": farm.x, "y": farm.y}
    done = order(game, world, island, "build", payload)
    assert done.status == "done", done.reason
    site = next(f for f in island.facilities if fac.expansion_of(f) == farm.id)
    assert site.ext[fac.GRADE_TO] == 1
    assert fac.materials_of(game.defs, site) == dict(
        game.defs.facilities["farm"]["grade_steps"][0]["materials"]
    )
    assert farm.built and fac.grade_of(farm) == 0  # 工事の間も手作業で動く
    _finish(game, world, island, farm)
    assert fac.grade_of(farm) == 1
    assert farm.recipe.endswith("_mechanized")
    assert fac.size_of(farm) == 1
    assert fac.workers_of(game.defs, farm) < before * 0.5
    kit = equipment.kit_of(game.defs, farm)
    assert kit["machinery"] > 0 and kit["steel"] > 0
    assert any(e.kind == "grade_done" for e in island.log)


def test_second_order_while_building_and_at_the_top_fail(game, world):
    island, farm = _state_farm(world)
    payload = {"facility": "farm", "x": farm.x, "y": farm.y}
    order(game, world, island, "build", payload)
    again = order(game, world, island, "build", payload)
    assert again.status == "failed" and again.reason.startswith("reason_grade_pending")
    _finish(game, world, island, farm)
    order(game, world, island, "build", payload)
    _finish(game, world, island, farm)
    assert fac.grade_of(farm) == 2 and farm.recipe == "fertilized_modern"
    top = order(game, world, island, "build", payload)
    assert top.status == "failed" and top.reason.startswith("reason_grade_top")


def test_private_farm_cannot_be_raised_by_order(game, world):
    island, farm = _state_farm(world)
    farm.owner = "private"
    problem = fac.expansion_problem(game.defs, island, farm)
    assert problem is not None and problem[0] == "reason_private_expand"


def test_only_recipes_of_the_current_grade_can_be_chosen(game, world):
    island, farm = _state_farm(world)
    assert fac.switch_problem(game.defs, island, farm, "default_mechanized")[0] == (
        "reason_recipe_grade"
    )
    assert fac.switch_problem(game.defs, island, farm, "cotton") is None


# --- 機械の傷み（FM-51）---------------------------------------------------------------------


def _mechanized(game, world):
    island, farm = _state_farm(world)
    order(game, world, island, "build", {"facility": "farm", "x": farm.x, "y": farm.y})
    _finish(game, world, island, farm)
    assert fac.grade_of(farm) == 1
    return island, farm


def test_worn_machines_bring_the_fields_back_to_hand_work(game, world):
    island, farm = _mechanized(game, world)
    defs = game.defs
    full_workers = fac.workers_of(defs, farm)
    full = fac.recipe_of(defs, farm)
    farm.economy[fac.MACHINES] = 500  # 機械の半分が傷んだ
    half = fac.recipe_of(defs, farm)
    assert half["labor"] > full["labor"]  # 人手が戻る
    assert fac.workers_of(defs, farm) > full_workers
    assert half["inputs"]["fuel"] < full["inputs"]["fuel"]  # 燃料も機械の分だけ
    farm.economy[fac.MACHINES] = 0
    manual = fac.recipe_of(defs, farm)
    assert manual.get("labor", 1.0) == pytest.approx(1.0)
    assert "fuel" not in manual["inputs"]
    assert fac.workers_of(defs, farm) == defs.facilities["farm"]["workers"]


def test_worn_machines_do_not_stall_the_farm(game, world):
    """機械の傷みは稼働率の上限（設備の割合）に入れない。傷んだ分だけ手作業に戻る（FM-51）。"""
    island, farm = _mechanized(game, world)
    defs = game.defs
    have = equipment.holdings(defs, farm)
    equipment._store(defs, farm, have)
    condition = equipment.condition(farm)
    have["machinery"] = 0
    equipment._store(defs, farm, have)
    assert fac.machine_ratio(farm) == 0
    assert equipment.condition(farm) == condition  # 農場そのものは止まらない
    assert equipment.needs_repair(defs, game.config, farm)


def test_machines_are_repaired_to_new_not_to_the_operating_target(game, world):
    island, farm = _mechanized(game, world)
    defs = game.defs
    have = equipment.holdings(defs, farm)
    have["machinery"] = have["machinery"] // 2
    equipment._store(defs, farm, have)
    farm.economy["target"] = 500
    wants = equipment.wants(defs, game.config, farm)
    assert wants["machinery"] == equipment.kit_of(defs, farm)["machinery"] - have["machinery"]


# --- 通しの動き -------------------------------------------------------------------------------


def test_mechanized_farm_runs_and_frees_workers(game, world):
    """段階を上げた農場は、少ない人手で動き続け、帳簿が合う。燃料と機械の傷みの買い物が市場に出る。"""
    island, farm = _state_farm(world)
    defs = game.defs
    for _ in range(10):  # 経済を温める
        game.engine.run_turn(world)
    hands = farm.workers
    assert hands > 0
    order(game, world, island, "build", {"facility": "farm", "x": farm.x, "y": farm.y})
    _finish(game, world, island, farm)
    assert fac.grade_of(farm) == 1
    for _ in range(40):
        game.engine.run_turn(world)
    assert farm.built and "closing" not in farm.economy
    assert 0 < farm.workers < hands * 0.6  # 要らなくなった働き手は失業の層へ移った
    assert fac.workers_of(defs, farm) < defs.facilities["farm"]["workers"] * 0.5
    assert farm.operating_rate > 0  # 燃料と機械が手に入り、動いている
    from tests.core.test_finance import books_ok

    books_ok(game, island)


def test_private_farm_raises_its_own_grade_when_it_pays(game):
    """民営の農場は、浮く賃金と増える収穫が建設費に見合い、銀行の審査が通れば自分で上げる（FM-52）。"""
    from dataclasses import replace

    from hakoniwa_core import ledger
    from hakoniwa_core.economy import OWNERS, household
    from hakoniwa_core.modules.firms import EntryExit
    from tests.core.test_finance import books_ok, context

    world = generate_world(3, 3, game.config, game.defs)
    for _ in range(40):
        game.engine.run_turn(world)
    island = world.islands[1]
    assert island.regime["economy"] == "market"
    farm = next(f for f in island.facilities if f.kind == "farm" and f.owner == "private")
    ctx = context(game, world)
    # 島の資本家階級の預金は小さいので、機械の代金を出せるようにしておく（増資の経路を通る）
    ledger.pay(island, ledger.GOV, household(OWNERS), 20_000_000, "subsidy")
    every = game.config.get("firms.recipe_turns")
    ctx = replace(ctx, turn=ctx.turn + (-(ctx.turn + farm.id)) % every)
    site = next((f for f in island.facilities if fac.expansion_of(f) == farm.id), None)
    if site is None:  # 世界の歩みしだいで、40 ターンのうちに自分で上げ始めていることもある
        EntryExit()._raise_grades(island, ctx)
        site = next((f for f in island.facilities if fac.expansion_of(f) == farm.id), None)
        assert any(e.kind == "grade_started" for e in island.log)
    assert site is not None and site.ext[fac.GRADE_TO] == 1 and site.ext.get("private_entry")
    # 資材は市場で買う。この島の鋼鉄は海外の商人だけが売る高値なので、手元に置いて工事を進める
    for good, qty in fac.materials_of(game.defs, site).items():
        stock.add(site.stock, good, qty, 0, game.defs.goods)
    _finish(game, world, island, farm, turns=60)
    assert fac.grade_of(farm) == 1 and farm.owner == "private"
    for _ in range(20):
        game.engine.run_turn(world)
    assert farm.built and "closing" not in farm.economy
    books_ok(game, island)


def test_the_bank_counts_the_profit_of_the_raised_farm_once(game, monkeypatch):
    """段階を上げる工事の融資の審査は、上げた後の農場の利益で返せるかを見る。今の利益を足さない
    （二重に数えると、本当のおよそ 2 倍の利益で審査が通る）。"""
    from hakoniwa_core.economy.prices import variable_profit
    from hakoniwa_core.modules.firms import EntryExit, average_prices
    from tests.core.test_finance import context

    world = generate_world(3, 3, game.config, game.defs)
    for _ in range(12):
        game.engine.run_turn(world)
    island = world.islands[1]
    farm = next(f for f in island.facilities if f.kind == "farm" and f.owner == "private")
    ctx = context(game, world)
    prices = average_prices(island, game.config.get("firms.price_turns"))
    wage = farm.economy.get("wage", island.economy.average_wage)
    # 今の利益が 0 だと、足していても気付けない
    assert variable_profit(game.defs, game.config, farm, prices, wage, 0) != 0
    seen = []

    def finance(self, island, ctx, amount, earnings, *args, **kwargs):
        seen.append(earnings)
        return ("no_owners", {})

    monkeypatch.setattr(EntryExit, "_finance", finance)
    spot = (farm.x, farm.y)
    EntryExit()._build(island, ctx, "farm", farm.recipe, spot, 10**7, prices, 0, grade=(1, 12_345))
    assert seen == [12_345]


def test_grade_checks_look_at_the_return_after_tax_and_at_short_inputs(monkeypatch):
    """段階を上げる工事の採算の確かめ（FM-92。firms.grade_checks）: 入（既定）なら、もうけ率は
    法人税を引いた後で見て、上の段階の燃料が品切れ続きの島では上げない。切なら前と同じ。"""
    from hakoniwa_core.modules.firms import EntryExit, average_prices
    from tests.core.test_finance import context

    game = load_game()
    assert game.config.get("firms.grade_checks") is True
    monkeypatch.setitem(game.config.raw["firms"], "grade_checks", False)
    game.config.raw["firms"]["recipe_turns"] = 1
    world = generate_world(3, 3, game.config, game.defs)
    for _ in range(12):
        game.engine.run_turn(world)
    island = world.islands[1]
    farm = next(f for f in island.facilities if f.kind == "farm" and f.owner == "private")
    farm.ext.pop(fac.GRADE, None)
    farm.recipe = fac.regrade(game.defs, "farm", farm.recipe, 0)
    farm.economy.pop("entered", None)
    ctx = context(game, world)
    prices = average_prices(island, game.config.get("firms.price_turns"))
    step = fac.grade_steps(game.defs, "farm")[0]
    upper = fac.regrade(game.defs, "farm", farm.recipe, 1)
    look = (island, ctx, farm, upper, step, prices, 0)
    before = EntryExit()._grade_return(*look)
    island.policy.corporate_tax = 2_000  # 20%
    assert EntryExit()._grade_return(*look) == before
    monkeypatch.setitem(game.config.raw["firms"], "grade_checks", True)
    after = EntryExit()._grade_return(*look)
    assert after[0] == pytest.approx(before[0] * 0.8) and after[1] == before[1]

    # 民営の農場 1 つだけを見て、工事を決めたか（_build を呼んだか）を数える
    tried = []
    monkeypatch.setattr(EntryExit, "_grade_return", lambda *a, **k: (float("inf"), 0))
    monkeypatch.setattr(EntryExit, "_build", lambda *a, **k: tried.append(1) or ("no_owners", {}))
    monkeypatch.setattr(EntryExit, "_threshold", staticmethod(lambda *a: 0.1))
    monkeypatch.setattr(
        EntryExit, "_supplied", lambda *a: {fac.FUEL, "chemicals", *step["materials"]}
    )
    island.facilities = [farm]
    fuel = game.defs.facilities["farm"]["recipes"][upper]["inputs"][fac.FUEL]
    turns = game.config.get("firms.price_turns")
    island.economy.finance["shortages"] = {fac.FUEL: [fuel] * turns}
    EntryExit()._raise_grades(island, ctx)
    assert tried == []  # 燃料が品切れ続き
    monkeypatch.setitem(game.config.raw["firms"], "grade_checks", False)
    EntryExit()._raise_grades(island, ctx)
    assert tried == [1]  # 切なら前と同じ（見ない）
    monkeypatch.setitem(game.config.raw["firms"], "grade_checks", True)
    island.economy.finance["shortages"] = {fac.FUEL: [0] * turns}
    EntryExit()._raise_grades(island, ctx)
    assert tried == [1, 1]


def test_private_farm_stays_manual_when_wages_are_low(game):
    """賃金が安く人が余る島では、機械化のもうけ率が参入に要る利益率に届かず、上げない（FM-52）。"""
    from hakoniwa_core.modules.firms import EntryExit, average_prices
    from tests.core.test_finance import context

    world = generate_world(3, 3, game.config, game.defs)
    for _ in range(40):
        game.engine.run_turn(world)
    island = world.islands[1]
    farm = next(f for f in island.facilities if f.kind == "farm" and f.owner == "private")
    ctx = context(game, world)
    prices = average_prices(island, game.config.get("firms.price_turns"))
    step = fac.grade_steps(game.defs, "farm")[0]
    upper = fac.regrade(game.defs, "farm", farm.recipe, 1)
    farm.economy["wage"] = 1006
    dear = EntryExit()._grade_return(island, ctx, farm, upper, step, prices, 0)[0]
    farm.economy["wage"] = 100
    cheap = EntryExit()._grade_return(island, ctx, farm, upper, step, prices, 0)[0]
    threshold = EntryExit._threshold(island, ctx)
    assert dear > threshold > cheap


# --- 標準の計画（FM-52）---------------------------------------------------------------------


def _warehouse_for(game, island, grade):
    step = fac.grade_steps(game.defs, "farm")[grade]
    for good, qty in step["materials"].items():
        stock.add(island.warehouse, good, qty, 0, game.defs.goods)
    if grade == 0:  # 機械化は燃料のある島だけ
        stock.add(island.warehouse, fac.FUEL, 1000, 0, game.defs.goods)


def test_autoplan_mechanizes_state_farms_only_when_hands_are_short(game, world):
    from hakoniwa_core import autoplan

    island, farm = _state_farm(world)
    # 段階のある施設は番号の順に上げるので、農場だけを残す（牧場などは W-208 の試験で見る）
    graded = {k for k in game.defs.facilities if fac.grade_steps(game.defs, k)} - {"farm"}
    island.facilities = [f for f in island.facilities if f.kind not in graded]
    _warehouse_for(game, island, 0)
    island.stats["labor"] = 1000
    island.stats["unemployment"] = 0.2  # 人が余っている
    assert autoplan._grade_order(island, game.defs, game.config) is None
    natural = game.config.get("labor.natural_unemployment")
    island.stats["unemployment"] = natural * 0.2  # 人手が足りない
    for f in island.facilities:  # 国の施設が雇いきれない人数
        if f.built:
            f.workers = 0
    order = autoplan._grade_order(island, game.defs, game.config)
    assert order == ("build", {"facility": "farm", "x": farm.x, "y": farm.y})


def test_autoplan_needs_the_materials_and_one_site_at_a_time(game, world):
    from hakoniwa_core import autoplan

    island, farm = _state_farm(world)
    island.stats.update(labor=1000, unemployment=0.0)
    for f in island.facilities:
        if f.built:
            f.workers = 0
    island.warehouse.clear()
    made = autoplan._made(island, game.defs)
    step = fac.grade_steps(game.defs, "farm")[0]
    if any(g not in made for g in step["materials"]):
        assert autoplan._grade_order(island, game.defs, game.config) is None  # 資材がない
    _warehouse_for(game, island, 0)
    assert autoplan._grade_order(island, game.defs, game.config) is not None
    order(game, world, island, "build", {"facility": "farm", "x": farm.x, "y": farm.y})
    assert autoplan._grade_order(island, game.defs, game.config) is None  # 工事の間は次を出さない


def test_autoplan_skips_a_state_farm_that_was_built_small(game, world):
    """小さく建てた農場（FM-85）は、国有化しても段階を上げられない。標準の計画は、断られる命令を出さずに
    次の国営の農場を見る（W-386）。"""
    from hakoniwa_core import autoplan

    island, farm = _state_farm(world)
    other = next(f for f in island.facilities if f.kind == "farm" and f.id != farm.id)
    other.owner = "state"
    graded = {k for k in game.defs.facilities if fac.grade_steps(game.defs, k)}
    island.facilities = [
        f for f in island.facilities if f.kind not in graded or f.id in (farm.id, other.id)
    ]
    first, second = sorted((farm, other), key=lambda f: f.id)
    _warehouse_for(game, island, 0)
    island.stats.update(labor=1000, unemployment=0.0)
    for f in island.facilities:
        if f.built:
            f.workers = 0
    place = {"facility": "farm", "x": first.x, "y": first.y}
    assert autoplan._grade_order(island, game.defs, game.config) == ("build", place)
    first.ext[fac.PART] = 500
    place = {"facility": "farm", "x": second.x, "y": second.y}
    assert autoplan._grade_order(island, game.defs, game.config) == ("build", place)
    second.ext[fac.PART] = 500
    assert autoplan._grade_order(island, game.defs, game.config) is None


def test_fields_without_fertilizer_and_leftover_floors_stay_in_the_farms_grade(game):
    """肥料のない畑への戻りも、売り値の下限も、農場の今の段階の作り方の中で選ぶ（手作業の農場に
    機械化の作り方を持ち込まない）。"""
    from hakoniwa_core.modules.market import Market
    from hakoniwa_core.state import Facility

    defs = game.defs
    power = game.config.get("power.good")
    cases = (
        (0, "cotton", "fertilized", "default"),
        (1, "cotton_mechanized", "fertilized_mechanized", "default_mechanized"),
    )
    for grade, crop, fertilized, plain in cases:
        f = Facility(id=1, kind="farm", x=0, y=0, owner="state", recipe=crop, built=True)
        if grade:
            f.ext[fac.GRADE] = grade
        f.economy[fac.FIELDS] = {fertilized: 600, crop: 400}
        f.stock = {}
        stock.add(f.stock, "fuel", 100_000, 0, defs.goods)  # 燃料はある。足りないのは化学品だけ
        fac.fit_fields(defs, f, power)
        assert f.economy[fac.FIELDS] == {plain: 600, crop: 400}, grade
    hand = Facility(id=2, kind="farm", x=1, y=0, owner="state", recipe="cotton", built=True)
    prices = {g: 1000 for g in defs.goods}
    manual_only = Market._leftover_floor(defs, game.config, hand, "cotton", prices, 0)
    hand.ext[fac.GRADE] = 1
    hand.recipe = "cotton_mechanized"
    mech_only = Market._leftover_floor(defs, game.config, hand, "cotton", prices, 0)
    assert manual_only > 0 and mech_only > 0 and manual_only != mech_only


def test_autoplan_does_not_mechanize_an_island_without_fuel(game, world):
    from hakoniwa_core import autoplan

    island, _ = _state_farm(world)
    island.stats.update(labor=1000, unemployment=0.0)
    for f in island.facilities:
        if f.built:
            f.workers = 0
    _warehouse_for(game, island, 0)
    assert autoplan._grade_order(island, game.defs, game.config) is not None
    island.warehouse.pop(fac.FUEL, None)
    if fac.FUEL not in autoplan._made(island, game.defs):
        assert autoplan._grade_order(island, game.defs, game.config) is None


def test_mechanized_fields_without_fuel_work_by_hand_instead_of_stalling(game, world):
    """燃料が手元にない機械の畑は手作業で動き、農場は止まらない（FM-51）。燃料は全部の機械の畑の分を
    買い続ける。"""
    island, farm = _state_farm(world)
    farm.ext[fac.GRADE] = 1
    farm.recipe = fac.regrade(game.defs, "farm", farm.recipe, 1)
    farm.economy[fac.MACHINES] = fac.FULL
    farm.economy["target"] = fac.FULL
    farm.stock.pop(fac.FUEL, None)
    fac.refresh_fuel(game.defs, farm)
    assert farm.economy[fac.FUEL_SHARE] == 0
    now = fac.recipe_of(game.defs, farm)
    assert fac.FUEL not in now["inputs"]  # 手作業の作り方
    assert fac.input_ratio(game.defs, farm, game.config.get("power.good"))[0] == fac.FULL
    full = fac.recipe_of(game.defs, farm, fuelled=False)
    assert full["inputs"][fac.FUEL] > 0  # 買う量は全部の畑の分
    need = full["inputs"][fac.FUEL]
    stock.add(farm.stock, fac.FUEL, need // 2, 0, game.defs.goods)
    fac.refresh_fuel(game.defs, farm)
    assert fac.FULL // 2 - 1 <= farm.economy[fac.FUEL_SHARE] <= fac.FULL // 2
    assert fac.input_ratio(game.defs, farm, game.config.get("power.good"))[0] == fac.FULL
    stock.add(farm.stock, fac.FUEL, need, 0, game.defs.goods)
    fac.refresh_fuel(game.defs, farm)
    assert fac.FUEL_SHARE not in farm.economy
    assert fac.recipe_of(game.defs, farm)["inputs"][fac.FUEL] == need


@pytest.mark.parametrize("machines", [600, 850, 993])
@pytest.mark.parametrize("fuel", [200, 700, 950])
def test_worn_machines_short_of_fuel_go_back_to_hand_work(game, world, machines, fuel):
    """機械が一部だけ残っている農場も、燃料が足りない分の畑は手作業で動き、農場は止まらない（FM-51、
    W-456）。機械で動く畑は、機械の割合 × 燃料の手元の割合。"""
    _, farm = _state_farm(world)
    farm.ext[fac.GRADE] = 1
    farm.recipe = fac.regrade(game.defs, "farm", farm.recipe, 1)
    farm.economy[fac.MACHINES] = machines
    farm.economy["target"] = fac.FULL
    farm.stock.pop(fac.FUEL, None)
    need = fac.recipe_of(game.defs, farm, fuelled=False)["inputs"][fac.FUEL]
    held = need * fuel // fac.FULL
    stock.add(farm.stock, fac.FUEL, held, 0, game.defs.goods)
    fac.refresh_fuel(game.defs, farm)
    assert farm.economy[fac.FUEL_SHARE] == fac.ratio(held, need)
    now = fac.recipe_of(game.defs, farm)
    assert held * 0.98 - 2 <= now["inputs"][fac.FUEL] <= held  # 手元の燃料をほぼ全部使い、足りる
    assert fac.input_ratio(game.defs, farm, game.config.get("power.good"))[0] == fac.FULL
    assert fac.recipe_of(game.defs, farm, fuelled=False)["inputs"][fac.FUEL] == need  # 買う量は同じ


def test_fields_without_fertilizer_grow_the_plain_crop_instead_of_stalling(game, world):
    """肥料ありの作り方の農場は、肥料（化学品）が手元にない割合の畑を同じ作物の肥料なしの作り方で
    動かし、止まらない（FM-53。近代化の畑は機械化の肥料なしになる）。肥料は全部の畑の分を買い続ける。"""
    island, farm = _state_farm(world)
    for grade, recipe, plain in (
        (0, "fertilized", "default"),
        (2, "fertilized_modern", "default_mechanized"),
    ):
        farm.ext[fac.GRADE] = grade
        if grade == 0:
            farm.ext.pop(fac.GRADE)
        farm.recipe = recipe
        farm.economy.pop(fac.FIELDS, None)
        farm.economy["target"] = fac.FULL
        farm.stock.pop(fac.FERTILIZER, None)
        stock.add(farm.stock, fac.FUEL, 10**6, 0, game.defs.goods)
        fac.refresh_fuel(game.defs, farm)
        fac.refresh_fertilizer(game.defs, farm)
        assert farm.economy[fac.FERTILIZER_SHARE] == 0
        now = fac.recipe_of(game.defs, farm)
        assert fac.FERTILIZER not in now["inputs"]
        recipes = game.defs.facilities["farm"]["recipes"]
        assert now["outputs"]["grain"] == recipes[plain]["outputs"]["grain"]
        power = game.config.get("power.good")
        assert fac.input_ratio(game.defs, farm, power)[0] == fac.FULL
        need = fac.recipe_of(game.defs, farm, fuelled=False)["inputs"][fac.FERTILIZER]
        assert need == recipes[recipe]["inputs"][fac.FERTILIZER]  # 買う量は全部の畑の分
        stock.add(farm.stock, fac.FERTILIZER, need // 2, 0, game.defs.goods)
        fac.refresh_fertilizer(game.defs, farm)
        assert fac.FULL // 2 - 1 <= farm.economy[fac.FERTILIZER_SHARE] <= fac.FULL // 2
        stock.add(farm.stock, fac.FERTILIZER, need, 0, game.defs.goods)
        fac.refresh_fertilizer(game.defs, farm)
        assert fac.FERTILIZER_SHARE not in farm.economy
        assert fac.recipe_of(game.defs, farm)["inputs"][fac.FERTILIZER] == need
