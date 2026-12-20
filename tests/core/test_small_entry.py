"""FM-85「小さく建てる」（W-288。切り替え firms.small_entry、既定は切）: 島に作る所のない物を、
島の買いたい量・足りない量に合う大きさの工場で建て、売り逃した分だけ全力の 1 つ分まで大きくする。"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core.economy import equipment
from hakoniwa_core.modules import firms
from hakoniwa_core.modules.construction import Construction, _merge_expansion
from hakoniwa_core.modules.firms import (
    EntryExit,
    group_inner,
    group_size,
    maker_part,
    small_growth,
    small_part,
    small_unit,
)
from hakoniwa_core.state import OWNER_PRIVATE, Facility
from tests.core.test_balance_round7 import base as base
from tests.core.test_balance_round7 import game as game
from tests.core.test_balance_round7 import market_island
from tests.core.test_finance import context

MILL = "textile_mill"


@pytest.fixture
def sample(game, base):
    world = copy.deepcopy(base)
    return market_island(world), context(game, world)


def mill_recipe(game):
    return game.defs.facilities[MILL]["recipes"]["default"]


def small_mill(part, built=True, fid=900):
    f = Facility(id=fid, kind=MILL, x=2, y=2, owner=OWNER_PRIVATE, built=built)
    f.ext[fac.PART] = part
    return f


def test_switch_is_off_by_default_and_the_unit_is_an_eighth(game):
    assert game.config.get("firms.small_entry")["enabled"] is False
    assert small_unit(game.config) == 125


def test_full_facilities_scale_as_before(game):
    """PART のない施設は、前と同じ規模倍の計算のまま。"""
    f = Facility(id=1, kind=MILL, x=0, y=0)
    f.ext[fac.SIZE] = 3
    assert fac.part_of(f) == fac.FULL
    assert fac.units(f) == 3
    assert fac.scaled(f, 7) == 21
    assert fac.scaled(f, 1.5) == pytest.approx(4.5)
    assert fac.by_part(7, fac.FULL) == 7
    defs = game.defs
    assert fac.progress_labor(defs, f) == defs.facilities[MILL]["construction"]["labor"]
    assert equipment.kit_of(defs, f) == {
        g: q * 3 for g, q in defs.facilities[MILL]["construction"]["materials"].items()
    }


def test_small_facility_scales_to_its_share(game):
    """小さく建てた施設は、作り方・人数・工事の人手・資材・設備がその大きさの分。原料は切り上げ、
    産出は切り捨て（小さくしても、ただで物が増えない）。"""
    defs = game.defs
    f = small_mill(125)
    assert fac.units(f) == pytest.approx(0.125)
    assert fac.scaled(f, 100) == 13  # 人数・人手は切り上げ
    assert fac.scaled(f, 2.0) == pytest.approx(0.25)
    recipe = mill_recipe(game)
    small = fac.recipe_of(defs, f)
    for g, q in recipe["inputs"].items():
        assert small["inputs"][g] == -(-q * 125 // fac.FULL)
    for g, q in recipe["outputs"].items():
        assert small["outputs"][g] == q * 125 // fac.FULL
    assert fac.parted(recipe, 125) is fac.parted(recipe, 125)  # 作り直さない
    assert fac.workers_of(defs, f) == -(-fac.workers_needed(defs, MILL) * 125 // fac.FULL)
    labor = defs.facilities[MILL]["construction"]["labor"]
    assert fac.construction_labor(defs, f) == -(-labor * 125 // fac.FULL)
    assert fac.progress_labor(defs, f) == fac.construction_labor(defs, f)
    materials = defs.facilities[MILL]["construction"]["materials"]
    assert fac.materials_of(defs, f) == {g: round(q * 0.125) for g, q in materials.items()}
    assert equipment.kit_of(defs, f) == {g: round(q * 0.125) for g, q in materials.items()}


def test_small_site_is_built_in_the_full_time_with_its_small_crew(game, sample):
    """小さな工事は、その大きさの人手（と資材）で全力の工事と同じ速さで進む（人手を 1/8 にして、
    進みを全力の人手で割ると 8 倍遅くなり、お金が尽きて工事をやめていた。試しで見つけた）。"""
    island, ctx = sample
    defs = game.defs
    site = small_mill(125, built=False, fid=island.next_facility_id())
    site.workers = fac.construction_labor(defs, site)
    site.stock = {g: [[ctx.turn, q]] for g, q in fac.step_materials(defs, site).items() if q > 0}
    island.facilities = [site]
    Construction().run_island(island, ctx)
    assert site.progress == fac.FULL
    assert not site.built


def test_small_part_sizes_to_island_demand(game):
    defs = game.defs
    recipe = mill_recipe(game)
    q = recipe["outputs"]["clothing"]
    turns = game.config.get("firms.price_turns")
    demand = {"clothing": [q // 5] * turns}  # 全力の 2 割
    assert small_part(defs, MILL, recipe, {}, demand, {}, 125) == 250
    # 足りない量のほうが大きければ、そちらで
    shortages = {"clothing": [q * 2 // 5] * turns}
    assert small_part(defs, MILL, recipe, shortages, demand, {}, 125) == 500
    # 島に作る所がある・合図がない・全力の 1 つ分に届くなら、小さく建てない
    assert small_part(defs, MILL, recipe, {}, demand, {"clothing": 1}, 125) is None
    assert small_part(defs, MILL, recipe, {}, {}, {}, 125) is None
    assert small_part(defs, MILL, recipe, {}, {"clothing": [q] * turns}, {}, 125) is None
    # 町の中の店と、島に建てられる数の決まった施設（鉱山）は小さく建てない
    shop = defs.facilities["shop"]["recipes"]["default"]
    assert small_part(defs, "shop", shop, {}, {"retail": [1] * turns}, {}, 125) is None
    mine = defs.facilities["mine"]["recipes"]["coal"]
    assert small_part(defs, "mine", mine, {}, {"coal": [1] * turns}, {}, 125) is None


def test_small_fill_catches_what_the_full_signal_misses(game):
    """全力の 1 つ分の半分に届かない品切れは全力の工場の合図にならない（W-288 の衣料 0 の島）。
    小さく建てる大きさの作り方で見れば、売れる見込みの割合がつく。"""
    defs, config = game.defs, game.config
    recipe = mill_recipe(game)
    q = recipe["outputs"]["clothing"]
    turns = config.get("firms.price_turns")
    settings = config.get("firms")
    shortages = {"clothing": [q // 5] * turns}
    full = EntryExit._fill(recipe, shortages, {}, {}, {}, 1, settings)
    assert full == 0
    small = EntryExit._small_fill(defs, config, MILL, recipe, full, shortages, {}, {}, {}, 1)
    fill, portion = small
    assert portion == 250
    assert fill == pytest.approx((q // 5) / (q * 250 // fac.FULL))
    # 全力の工場が半分以上売れるなら、全力のまま（小さな工場で全力の参入を置き換えない）
    shortages = {"clothing": [q * 3 // 4] * turns}
    full = EntryExit._fill(recipe, shortages, {}, {}, {}, 1, settings)
    assert full == pytest.approx(0.75)
    assert small_part(game.defs, MILL, recipe, shortages, {}, {}, 125) == 750
    assert EntryExit._small_fill(defs, config, MILL, recipe, full, shortages, {}, {}, {}, 1) == (
        full,
        fac.FULL,
    )
    shortages = {"clothing": [q] * turns}
    full = EntryExit._fill(recipe, shortages, {}, {}, {}, 1, settings)
    assert EntryExit._small_fill(defs, config, MILL, recipe, full, shortages, {}, {}, {}, 1) == (
        full,
        fac.FULL,
    )


def entry_setup(monkeypatch, game, sample):
    """衣料を作る所がなく、全力の 2 割の衣料が足りない市場経済の島。資金・場所の審査は通す。"""
    island, ctx = sample
    island.facilities = [f for f in island.facilities if f.kind != MILL]
    q = mill_recipe(game)["outputs"]["clothing"]
    turns = game.config.get("firms.price_turns")
    island.economy.finance["shortages"] = {"clothing": [q // 5] * turns}
    island.economy.finance["demand"] = {"clothing": [q // 5] * turns}
    monkeypatch.setattr(firms, "average_prices", lambda *a: {})
    monkeypatch.setattr(EntryExit, "_threshold", lambda *a: 0)
    monkeypatch.setattr(EntryExit, "_site", lambda *a: ((3, 3), 0))
    monkeypatch.setattr(EntryExit, "_supplied", lambda *a: set(game.defs.goods))
    monkeypatch.setattr(EntryExit, "_inputs_capped", lambda *a: None)
    monkeypatch.setitem(ctx.formulas, "entry_return", lambda *a: 10 if a[2] == MILL else 0)
    built = []

    def build(self, island, ctx, kind, recipe, pos, *args, **kwargs):
        f = Facility(id=island.next_facility_id(), kind=kind, recipe=recipe, x=-30, y=-30)
        island.facilities.append(f)
        built.append((kind, kwargs.get("portion", fac.FULL)))
        return None

    monkeypatch.setattr(EntryExit, "_build", build)
    return island, ctx, built


def test_entry_builds_a_small_mill_only_when_switched_on(monkeypatch, game, sample):
    island, ctx, built = entry_setup(monkeypatch, game, sample)
    assert not EntryExit()._try_enter(island, ctx, [])
    assert built == []
    monkeypatch.setitem(game.config.raw["firms"]["small_entry"], "enabled", True)
    assert EntryExit()._try_enter(island, ctx, [])
    assert [b for b in built if b[0] == MILL] == [(MILL, 250)]


def test_group_makers_are_sized_to_the_small_user(game, sample):
    """小さく建てる使う工場の原料の工場（FM-72 の組）は、使う量に合う大きさ。1 つ分に届けば全力。"""
    island, ctx = sample
    defs = game.defs
    assert maker_part(defs, "auto_parts_plant", 0.5, 250, 125) == 125
    assert maker_part(defs, "auto_parts_plant", 3.0, 500, 125) == fac.FULL
    assert maker_part(defs, "mine", 0.1, 250, 125) == fac.FULL  # 小さく建てられない
    auto = defs.facilities["automobile_plant"]["recipes"]["default"]
    mrecipe = defs.facilities["auto_parts_plant"]["recipes"]["default"]
    makers = {"auto_parts": ("auto_parts_plant", "default")}
    prices = firms.average_prices(island, game.config.get("firms.price_turns"))
    need = group_size(defs, auto, "auto_parts", mrecipe)
    _, full, _ = group_inner(island, ctx, "automobile_plant", "default", makers, prices)
    one = full / -(-need // 1)  # 原料の工場 1 つの建設費
    _, small, _ = group_inner(island, ctx, "automobile_plant", "default", makers, prices, 250)
    mpart = maker_part(defs, "auto_parts_plant", need, 250, 125)
    pieces = 1 if mpart < fac.FULL else -(-need * 250 // fac.FULL)
    assert small == pytest.approx(one * pieces * mpart / 250)


def test_small_growth_follows_missed_sales():
    """売り逃した量（その施設の全力に対する 1000 分の 1）を全力の 1 つ分に直し、刻みに切り上げた
    大きさだけ建て増す（全力の 1 つ分まで）。"""
    assert small_growth(small_mill(250), [800, 800], 125) == (250, pytest.approx(0.8))
    assert small_growth(small_mill(875), [1000] * 3, 125) == (125, pytest.approx(1.0))
    assert small_growth(small_mill(500), [100] * 3, 125) == (125, pytest.approx(0.4))


def merge(island, ctx, before, grown):
    target = small_mill(before, fid=island.next_facility_id())
    target.economy["target"] = 800
    island.facilities = [target]
    site = Facility(
        id=island.next_facility_id(), kind=MILL, x=-2, y=-2, owner=OWNER_PRIVATE, built=False
    )
    site.ext[fac.EXPANDS] = target.id
    site.ext[fac.SITE] = [2, 2]
    site.ext[fac.PART] = grown
    island.facilities.append(site)
    island.log.clear()
    _merge_expansion(island, site, ctx)
    assert island.facilities == [target]
    return target


def test_growth_site_adds_its_share_and_becomes_full_at_one_unit(game, sample):
    island, ctx = sample
    target = merge(island, ctx, 250, 125)
    assert target.ext[fac.PART] == 375 and fac.SIZE not in target.ext
    assert target.economy["target"] == 800 * 250 // 375  # 作る量を一度に跳ねさせない
    grown = [e for e in island.log if e.kind == "facility_grown"]
    assert [e.args["share"] for e in grown] == [round(375 * 100 / fac.FULL)]
    target = merge(island, ctx, 875, 125)
    assert fac.PART not in target.ext and fac.size_of(target) == 1
    assert [e.args["share"] for e in island.log if e.kind == "facility_grown"] == [100]


def test_small_facility_is_not_expanded_by_orders(game, sample):
    """小さく建てた施設は、命令の建て増し（全力の 1 つ分ずつ）をしない。売れ行きで大きくなる。"""
    island, _ = sample
    f = small_mill(500)
    assert fac.expansion_problem(game.defs, island, f) == (
        "reason_small_expand",
        {"facility": MILL},
    )
