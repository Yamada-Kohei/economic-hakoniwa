"""鉄くずと都市鉱山（W-58 の E35。設計書 5 施設と企業 FM-88。切り替え recycling.enabled、
2026-12-21 に既定を入にした）。

切のときは定義に鉄くず・銅くず・回収業者・電炉がなく、何も書かない。入のときは、捨てた物（設備の
傷み・取り除いた施設・廃車・使い終えた電子機器・寿命の船）の金属を島の都市鉱山にため、回収業者が
1 ターンに recycling.reach の割合まで集め、集めない分は年 recycling.loss の割合で失われる。
回収業者の参入・建て増し・作り方の見直しと電炉の原料の見積もりは、たまった量でなく、直近に捨てた量
から見込む続けて集められる量で見る（ネオンの見直し #9589）。
"""

from __future__ import annotations

import copy
import dataclasses

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger, stock, stops
from hakoniwa_core.autoplan import _feasible, _producers, _users
from hakoniwa_core.config import default_config_path, load_config
from hakoniwa_core.dates import TURNS_PER_YEAR, world_calendar
from hakoniwa_core.defs import load_defs
from hakoniwa_core.defs.kinds import AUTOMATED, ELECTRONICS, is_recycled
from hakoniwa_core.economy import equipment, facility_entity, needs, recycling, trucks
from hakoniwa_core.economy import plan as planning
from hakoniwa_core.economy.freight import GoodsRate
from hakoniwa_core.economy.prices import (
    add_missing_prices,
    charge_limit,
    initial_prices,
    variable_profit,
)
from hakoniwa_core.economy.start import init_facility
from hakoniwa_core.exploration import base_resources
from hakoniwa_core.game import Game
from hakoniwa_core.modules import build_registry, construction
from hakoniwa_core.modules.employment import Employment
from hakoniwa_core.modules.infrastructure import machines
from hakoniwa_core.modules.market import Market, gross_cost
from hakoniwa_core.modules.production import Production
from hakoniwa_core.state import ACCOUNTING_SELF, OWNER_PRIVATE, Facility
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.trade import ship_exit, ships
from hakoniwa_core.turn import Engine
from tests.core.test_balance_round4 import _ctx_of
from tests.core.test_rules import add, home, make_island, run, with_economy
from tests.core.test_rules import game as base_game  # noqa: F401  （試験の部品を使い回す）
from tests.core.test_trade import run as run_world

IRON = "iron_scrap"


def _game(on: bool, mill_charge: bool = True) -> Game:
    config = load_config(default_config_path())
    config.raw["recycling"]["enabled"] = on
    config.raw["recycling"]["mill_charge"] = mill_charge
    defs = load_defs(config)
    registry = build_registry(defs)
    return Game(config, defs, registry, Engine(defs, config, registry), world_calendar(config))


@pytest.fixture(scope="module")
def recycle():
    return _game(True)


@pytest.fixture(scope="module")
def off():
    """切の世界（既定を入にする前の形。切で作った世界を比べる）。"""
    return _game(False)


def _add(game, island, kind, x, y, recipe="default", **kw) -> Facility:
    """入の定義で施設を置く（値段も入の定義で引く）。"""
    f = Facility(id=island.next_facility_id(), kind=kind, x=x, y=y, recipe=recipe, built=True, **kw)
    island.facilities.append(f)
    prices = initial_prices(game.defs, game.config)
    init_facility(island, game.defs, game.config, f, prices, island.economy.average_wage)
    return f


def _island(game):
    return with_economy(game, make_island(game))


def _two_yards(game):
    island = _island(game)
    a = _add(game, island, "scrap_yard", 6, 6, owner=OWNER_PRIVATE)
    b = _add(game, island, "scrap_yard", 8, 6, owner=OWNER_PRIVATE)
    full = sum(fac.outputs_of(game.defs, y)[IRON] for y in (a, b))
    return island, a, b, full


def _fill(island, config, reachable: float) -> None:
    """1 ターンに手の届く鉄くずが reachable（1000 分の 1）になるだけ、都市鉱山に置く。"""
    island.economy.ext[recycling.URBAN_MINE] = {
        IRON: round(reachable / config.get("recycling.reach"))
    }


def _kept(config) -> float:
    """業者が十分いるとき、捨てた量のうち続けて集められる割合（約 0.9）。"""
    reach = config.get("recycling.reach")
    return reach / (reach + config.get("recycling.loss") / TURNS_PER_YEAR)


def _flow(island, config, steady: float, good: str = IRON) -> None:
    """続けて集められるくず good の見込み（recycling.sustained）が steady（1000 分の 1）になるだけ、
    直近 recycling.flow_turns ターンに同じ量を捨てたことにする。"""
    per_turn = round(steady / _kept(config))
    flows = island.economy.ext.setdefault(recycling.FLOW, {})
    flows[good] = [per_turn] * config.get("recycling.flow_turns")


def test_it_is_on_by_default(base_game):  # noqa: F811
    defs = base_game.defs
    assert base_game.config.get("recycling.enabled") is True
    assert {"iron_scrap", "copper_scrap"} <= set(defs.goods)
    assert {"scrap_yard", "electric_furnace"} <= set(defs.facilities)
    assert "scrap" in defs.facilities["copper_smelter"]["recipes"]


def test_the_definitions_when_off(off):
    defs = off.defs
    assert off.config.get("recycling.enabled") is False
    assert not {"iron_scrap", "copper_scrap"} & set(defs.goods)
    assert not {"scrap_yard", "electric_furnace"} & set(defs.facilities)
    assert "scrap" not in defs.facilities["copper_smelter"]["recipes"]


def test_nothing_is_written_when_off(off):
    island = _island(off)
    recycling.discard(island, off.config, {"machinery": 5000})
    recycling.close_turn(island, off.config)
    assert recycling.URBAN_MINE not in island.economy.ext
    assert not [key for key in island.stats if key.startswith("recycling.")]


def test_the_definitions_when_on(recycle):
    defs = recycle.defs
    assert {"iron_scrap", "copper_scrap"} <= set(defs.goods)
    yard = defs.facilities["scrap_yard"]
    assert yard["urban_mine"] and set(yard["recipes"]) == {"default", "copper"}
    assert is_recycled(defs.facilities["electric_furnace"]["recipes"]["default"])
    smelter = defs.facilities["copper_smelter"]["recipes"]
    assert is_recycled(smelter["scrap"]) and not is_recycled(smelter["default"])


def test_the_metal_content_follows_the_recipes(recycle):
    """捨てた物 1 単位の金属は、作るときに使った鋼鉄（と銅）の量。"""
    defs, config = recycle.defs, recycle.config

    def recipe(kind):
        return defs.facilities[kind]["recipes"]["default"]

    def steel_per(kind, good):
        return recipe(kind)["inputs"]["steel"] / recipe(kind)["outputs"][good]

    def iron(good):
        return recycling.content(config, good)[IRON]

    assert recycling.content(config, "steel") == {IRON: 1}
    assert iron("machinery") == pytest.approx(steel_per("machinery_plant", "machinery"))
    cars = recipe("automobile_plant")
    parts_per_car = cars["inputs"]["auto_parts"] / cars["outputs"]["automobile"]
    per_car = steel_per("auto_parts_plant", "auto_parts") * parts_per_car + steel_per(
        "automobile_plant", "automobile"
    )
    assert iron("automobile") == pytest.approx(per_car)
    # 船は解体の決まり（FX-95 の steel_per_ship）と同じく、造船所の鋼鉄だけ
    assert iron("transport_ship") == pytest.approx(steel_per("shipyard", "transport_ship"))
    chips = recipe("electronics_plant")
    made = chips["outputs"]["electronics"]
    assert recycling.content(config, "electronics")["copper_scrap"] == pytest.approx(
        chips["inputs"]["copper"] / made
    )
    assert iron("electronics") == pytest.approx(
        chips["inputs"]["machinery"] / made * iron("machinery")
    )


def test_a_ship_holds_more_metal_in_a_bigger_country(recycle):
    """大きな貨物船（scale.GROWN）は、1 隻が国の大きさの倍だけ大きい。"""
    bigger = dataclasses.replace(
        recycle.config, raw={**recycle.config.raw, "scale": {"people": 20}}
    )
    ship = "transport_ship"
    assert recycling.content(bigger, ship)[IRON] == pytest.approx(
        20 * recycling.content(recycle.config, ship)[IRON]
    )
    assert recycling.content(bigger, "machinery") == recycling.content(recycle.config, "machinery")


def test_initial_prices_ignore_the_recycled_recipes(off, recycle):
    """鉄鋼・銅の初めの値段は鉱石から作る原価で決まり、入でも変わらない。くずは回収業者の原価から。"""
    before = initial_prices(off.defs, off.config)
    on = initial_prices(recycle.defs, recycle.config)
    assert {good: on[good] for good in before} == before
    assert 0 < on[IRON] < on["steel"]
    assert 0 < on["copper_scrap"]


def test_island_prices_count_only_what_the_resources_can_make(off, recycle):
    """鉄鉱石のない島で、鉄くずの回収と電炉の道を「島で作れる物」に数えない（数えると、鋼鉄を使う物の
    島の初めの値段が切のときと変わる）。画面の「島で作れる物」には数える。"""
    oil = ["crude_oil"]
    assert "steel" in fac.producible_goods(recycle.defs, oil)
    assert "steel" not in fac.producible_goods(recycle.defs, oil, recycled=False)
    assert fac.producible_goods(off.defs, oil) == fac.producible_goods(
        recycle.defs, oil, recycled=False
    )
    before = initial_prices(off.defs, off.config, oil)
    on = initial_prices(recycle.defs, recycle.config, oil)
    assert {good: on[good] for good in before} == before


def test_planned_islands_price_scrap_when_an_old_world_is_switched_on(off, recycle):
    """切で動いてきた世界を入にすると、計画経済の島の公定価格に、その最初のターンから鉄くず・銅くずが
    原価で入り、ほかの財の公定価格は変わらない（ネオンの見直し #9701。前は次の確かめまで入らな
    かった）。燃料を作れず、くずの原価を解けない島でも、確かめで作る施設のない財の値段
    （market.initial_prices.default）に落ちない。"""
    defs, config = recycle.defs, recycle.config
    world = generate_world(1, 6, off.config, off.defs)
    run_world(off, world, 2)
    planned = [i for i in world.islands.values() if planning.is_planned(i, off.defs)]
    makes_fuel = {"fuel" in fac.producible_goods(defs, base_resources(i)) for i in planned}
    assert makes_fuel == {True, False}  # 原価を解ける島と、解けない島
    before = {i.id: dict(planning.official(i)) for i in planned}
    assert all(IRON not in prices for prices in before.values())
    # 入にしたターンに、ほかの財だけを名指しした改定の命令で原価を先に解いても抜けない
    named = copy.deepcopy(planned[0])
    add_missing_prices(named, defs, config)
    planning.revise(named, defs, config, ["coal"])
    assert IRON not in planning.official(named)
    planning.prepare(named, defs, config, world.turn + 1)
    assert planning.official(named)[IRON] == planning.state_of(named)["costs"][IRON]
    run_world(recycle, world, 1)
    first = initial_prices(defs, config)
    for island in planned:
        prices = planning.official(island)
        assert world.turn < planning.state_of(island)["review"]  # 確かめのターンはまだ
        assert {good: prices[good] for good in before[island.id]} == before[island.id]
        for good in (IRON, "copper_scrap"):
            assert prices[good] == island.economy.prices[good]
            assert prices[good] == pytest.approx(first[good], rel=0.2)
        planning.review(island, defs, config, world.turn)
        assert planning.official(island)[IRON] == pytest.approx(first[IRON], rel=0.2)


def test_the_standard_plan_builds_no_yard_and_no_furnace(recycle):
    """標準の計画（autoplan）は回収業者も電炉も銅くずの作り方も選ばない（入れるのは 2 回目）。"""
    island = make_island(recycle)
    island.resources.append("copper_ore")
    defs, config = recycle.defs, recycle.config
    assert ("electric_furnace", "default") not in list(_producers(defs, config, island, "steel"))
    assert not list(_producers(defs, config, island, IRON))
    assert ("copper_smelter", "scrap") not in list(_producers(defs, config, island, "copper"))
    assert not list(_users(defs, config, island, IRON))


def test_the_standard_plan_does_not_count_on_scrap(off, recycle):
    """標準の計画が「島の中で原料を作れる」と見る作り方は、入でも切と同じ（くずからたどらない）。前は
    入だと、銅鉱石のない島でも銅が、鉄鉱石のない島でも鋼鉄が作れる物になり、国がアルミ版で建てていた
    電子機器工場を銅の版で建てて、銅を待ったまま動かなかった（2026-12-22、電子機器が手に入る世界の
    短い試し）。"""
    recipes = [(k, r) for k, f in off.defs.facilities.items() for r in f["recipes"]]
    ores = ("bauxite", "coal", "copper_ore", "crude_oil", "iron_ore", "stone")
    for held in ({*ores}, *({*ores} - {gone} for gone in ores), {"bauxite", "stone"}, set()):
        plain, on = make_island(off), make_island(recycle)
        plain.resources, on.resources = sorted(held), sorted(held)
        seen = {pair: _feasible(off.defs, plain, *pair) for pair in recipes}
        assert {pair: _feasible(recycle.defs, on, *pair) for pair in recipes} == seen, held
    on.resources = ["bauxite", "coal", "crude_oil", "iron_ore"]  # 銅鉱石のない島
    made = [rname for _, rname in _producers(recycle.defs, recycle.config, on, "electronics")]
    assert made == ["aluminium"]


def test_discards_fill_the_urban_mine_and_some_of_it_is_lost(recycle):
    island, config = _island(recycle), recycle.config
    recycling.discard(island, config, {"machinery": 3000, "steel": 1000, "food": 5000})
    assert recycling.pool(island) == {IRON: 7000}  # 機械 3 × 2 ＋ 鋼鉄 1。食料は入らない
    recycling.close_turn(island, config)
    lost = round(7000 * config.get("recycling.loss") / TURNS_PER_YEAR)
    assert lost > 0
    assert recycling.pool(island) == {IRON: 7000 - lost}
    assert island.stats[f"recycling.discarded.{IRON}"] == 7.0
    assert island.stats[f"recycling.lost.{IRON}"] == lost / 1000
    assert island.stats[f"recycling.urban_mine.{IRON}"] == (7000 - lost) / 1000
    assert recycling.DISCARDED not in island.economy.ext
    recycling.close_turn(island, config)  # 次のターンは捨てた量 0
    assert island.stats[f"recycling.discarded.{IRON}"] == 0


def test_what_can_be_kept_up_follows_the_discards_not_the_pile(recycle):
    """続けて集められる量の見込みは、直近 recycling.flow_turns ターンに捨てた量の平均 × reach ÷
    （reach ＋ 1 ターンに失われる割合）。都市鉱山にたまった量は見ない（ネオンの見直し #9589:
    たまった量 × reach は、つり合ったときに集まる量の最大 10 倍に見える）。"""
    island, config = _island(recycle), recycle.config
    keep = config.get("recycling.flow_turns")
    _fill(island, config, 1_000_000)  # 長年たまった都市鉱山
    assert recycling.sustained(island, config, IRON) == 0  # 捨てた記録がなければ 0
    recycling.discard(island, config, {"steel": 6000})
    recycling.close_turn(island, config)
    assert island.economy.ext[recycling.FLOW] == {IRON: [6000]}
    assert recycling.sustained(island, config, IRON) == round(6000 * _kept(config))
    assert 0.89 < _kept(config) < 0.91
    for _ in range(keep):  # その後は捨てない
        recycling.close_turn(island, config)
    assert island.economy.ext[recycling.FLOW][IRON] == [0] * keep  # 直近の分だけ残す
    assert recycling.sustained(island, config, IRON) == 0
    for _ in range(keep // 2):
        recycling.discard(island, config, {"steel": 2000})
        recycling.close_turn(island, config)
    assert recycling.sustained(island, config, IRON) == round(1000 * _kept(config))


def test_worn_equipment_is_counted(recycle):
    island = _island(recycle)
    mill = _add(recycle, island, "steel_mill", 6, 6)
    before = equipment.holdings(recycle.defs, mill)
    sink: dict[str, int] = {}
    equipment.wear(recycle.defs, recycle.config, mill, island.economy.prices, sink)
    after = equipment.holdings(recycle.defs, mill)
    assert sink == {g: before[g] - after[g] for g in before if before[g] > after[g]}
    assert sink.get("machinery", 0) > 0


def test_the_accounts_stage_sends_worn_equipment_to_the_mine(recycle):
    """決算の段を通して: 傷んだ設備の金属が都市鉱山に入り、捨てた量の記録も残る。"""
    island = _island(recycle)
    _add(recycle, island, "steel_mill", 6, 6)
    run(recycle, island, ["accounts"])
    thrown = round(island.stats[f"recycling.discarded.{IRON}"] * 1000)
    assert thrown > 0
    assert island.economy.ext[recycling.FLOW] == {IRON: [thrown]}
    assert recycling.pool(island)[IRON] == thrown - round(
        island.stats[f"recycling.lost.{IRON}"] * 1000
    )


def test_spent_electronics_go_to_the_mine_as_copper_and_iron(recycle, monkeypatch):
    """電子機器を使う作り方（自動化）で使い終えた電子機器は、銅くずと鉄くずになる（銅くずの入口。
    測りでは電子機器が使われず、通っていなかった。ネオンの見直し #9591）。"""
    island, config = _island(recycle), recycle.config
    plant = _add(recycle, island, "building_materials_plant", 6, 6, recipe=AUTOMATED)
    plant.stock = {
        "stone": [[0, 400_000]],
        "wood": [[0, 100_000]],
        ELECTRONICS: [[0, 10_000]],
    }
    plant.workers = fac.workers_of(recycle.defs, plant)
    monkeypatch.setattr(Production, "_power_market", lambda self, *args: {})
    run(recycle, island, ["production"])
    used = 10_000 - stock.total(plant.stock, ELECTRONICS)
    assert used > 0
    per = recycling.content(config, ELECTRONICS)
    assert recycling.pool(island) == {
        "copper_scrap": round(used * per["copper_scrap"]),
        IRON: round(used * per[IRON]),
    }


def _produce(game, monkeypatch, kind, recipe, goods):
    """施設 kind を作り方 recipe で 1 ターン動かす（投入は goods を 100 ずつ）。島と、使った
    電子機器の量（1000 分の 1）を返す。"""
    island = _island(game)
    plant = _add(game, island, kind, 6, 6, recipe=recipe)
    plant.stock = {good: [[0, 100_000]] for good in goods}
    plant.workers = fac.workers_of(game.defs, plant)
    monkeypatch.setattr(Production, "_power_market", lambda self, *args: {})
    run(game, island, ["production"])
    return island, 100_000 - stock.total(plant.stock, ELECTRONICS)


def test_the_aluminium_automation_spends_electronics_too(recycle, monkeypatch):
    """アルミ版の自動化（MI-70）も自動化の作り方で、使い終えた電子機器は都市鉱山に入る（両方を入に
    した形。前は作り方の名前 automated と digital だけを見ていて、入らなかった）。"""
    assert "aluminium_automated" in recycle.defs.facilities["auto_parts_plant"]["recipes"]
    goods = ("steel", "aluminium", "chemicals", "clothing", "machinery", ELECTRONICS)
    island, used = _produce(recycle, monkeypatch, "auto_parts_plant", "aluminium_automated", goods)
    assert used > 0
    per = recycling.content(recycle.config, ELECTRONICS)
    assert recycling.pool(island) == {
        "copper_scrap": round(used * per["copper_scrap"]),
        IRON: round(used * per[IRON]),
    }


def test_electronics_built_into_a_warship_wait_for_the_ship(recycle, monkeypatch):
    """部品として製品に入る電子機器（軍艦の作り方）は、作るときには都市鉱山に入れない（製品を捨てる
    ときに、製品の金属として入る）。"""
    goods = ("steel", "machinery", ELECTRONICS)
    island, used = _produce(recycle, monkeypatch, "shipyard", "warship", goods)
    assert used > 0
    assert recycling.pool(island) == {}


def test_ships_at_the_end_of_their_life_go_to_the_mine_but_surplus_ships_do_not(recycle):
    """寿命で解体した船の鉄は都市鉱山へ。余った船の手放し（FX-95）の船は鋼を国の倉庫へ直に戻す
    ので、都市鉱山には入れない（二重に数えない。ネオンの見直し #9591）。"""
    island, config = _island(recycle), recycle.config
    fleet = _add(recycle, island, config.get("trade.shipping_facility"), 6, 6)
    life = config.get("trade.ship_life")
    fleet.economy["fleet"] = [[0, 2000], [life, 1000]]
    assert ships.scrap(island, config, life) == 2000
    per_ship = recycling.content(config, "transport_ship")[IRON]
    assert recycling.pool(island) == {IRON: round(2000 * per_ship)}
    # 余った古い船の手放し（試験の島は国庫が空なので、鋼の値段 0 で買い取りの額を 0 にする）
    island, turn = _island(recycle), 1000
    fleet = _add(recycle, island, config.get("trade.shipping_facility"), 6, 6)
    idle = config.get("trade.ship_exit.idle_turns")
    fleet.economy.update(
        {
            "fleet": [[turn - int(life * 0.9), 3000]],
            "busy": {},
            "ships_wanted": 0,
            ship_exit.EXIT_USED: [0] * idle,
            ship_exit.EXIT_SHORT: [0] * idle,
        }
    )
    island.economy.prices["steel"] = 0
    assert ship_exit.exit_idle(island, recycle.defs, config, turn) == 1000
    assert stock.total(island.warehouse, "steel") > 0
    assert recycling.pool(island) == {}


def test_worn_trucks_and_machines_go_to_the_mine(recycle):
    """運送業のトラックと土木業者の重機の傷んだ分（雇用の段）も都市鉱山へ。"""
    island, config = _island(recycle), recycle.config
    hauler = next(f for f in island.facilities if f.kind == config.get("freight.facility"))
    hauler.economy[trucks.TRUCKS] = 600_000
    trucks.commission(island, config, hauler)
    gone = 600_000 - hauler.economy[trucks.TRUCKS]
    assert gone > 0
    car = recycling.content(config, "automobile")[IRON]
    assert recycling.pool(island) == {IRON: round(gone * car)}
    builder = _add(recycle, island, config.get("contractor.facility"), 8, 6)
    builder.economy[machines.MACHINES] = 60_000
    machines.commission(island, config, builder)
    worn = 60_000 - builder.economy[machines.MACHINES]
    assert worn > 0
    assert recycling.pool(island) == {IRON: round(gone * car) + worn * 2}


def test_a_firm_taken_down_leaves_its_metal(recycle):
    """民営の施設を取り除く所（modules/firms の remove_facility。閉鎖と倒産）も残った設備の金属を
    都市鉱山へ入れる。"""
    from hakoniwa_core.modules.firms import remove_facility

    island = _island(recycle)
    mill = _add(recycle, island, "steel_mill", 6, 6, owner=OWNER_PRIVATE)
    kit = equipment.holdings(recycle.defs, mill)
    remove_facility(island, _ctx_of(recycle, island), mill)
    assert mill not in island.facilities
    assert recycling.pool(island) == {IRON: kit["machinery"] * 2}
    # 土木業者は設備を持たないが、持っていた重機の鉄は残る（ネオンの見直し #9589）
    builder = _add(recycle, island, recycle.config.get("contractor.facility"), 8, 6)
    builder.economy[machines.MACHINES] = 3_000
    remove_facility(island, _ctx_of(recycle, island), builder)
    assert recycling.pool(island) == {IRON: kit["machinery"] * 2 + 3_000 * 2}
    # 農場の economy["machines"] は機械化の割合で、重機ではない（数えない）
    farm = _add(recycle, island, "farm", 10, 6)
    farm.economy[fac.MACHINES] = fac.FULL
    before = recycling.pool(island)[IRON]
    recycling.scrap_facility(island, recycle.defs, recycle.config, farm)
    assert recycling.pool(island)[IRON] - before == sum(
        round(qty * recycling.content(recycle.config, g).get(IRON, 0))
        for g, qty in equipment.holdings(recycle.defs, farm).items()
    )


def test_a_removed_facility_leaves_its_metal(recycle):
    island = _island(recycle)
    mill = _add(recycle, island, "steel_mill", 6, 6)
    kit = equipment.holdings(recycle.defs, mill)
    expect = sum(
        round(qty * recycling.content(recycle.config, good).get(IRON, 0))
        for good, qty in kit.items()
    )
    construction.remove(island, mill, _ctx_of(recycle, island))
    assert mill not in island.facilities
    assert expect > 0
    assert recycling.pool(island)[IRON] == expect


def test_scrapped_cars_go_to_the_urban_mine(recycle):
    island, config = _island(recycle), recycle.config
    layer = sorted(island.economy.households)[0]
    island.economy.households[layer][needs.CARS] = 500_000  # 500 台
    worn = needs.wear_per_turn(config, 500_000)
    needs.close_cars(island, config)
    assert worn > 0
    assert island.economy.households[layer][needs.CARS] == 500_000 - worn
    assert recycling.pool(island)[IRON] == round(
        worn * recycling.content(config, "automobile")[IRON]
    )


def test_yards_share_what_they_can_reach(recycle):
    island, a, b, full = _two_yards(recycle)
    defs, config = recycle.defs, recycle.config
    _fill(island, config, full / 4)  # 島の業者の全力の 4 分の 1 だけ手が届く
    share = recycling.share(island, defs, config, a)
    assert share == pytest.approx(fac.FULL / 4, abs=2)
    assert recycling.share(island, defs, config, b) == share
    assert recycling.reach_crew(island, defs, config, a) == fac.scale(
        fac.workers_of(defs, a), share
    )
    _fill(island, config, full * 2)
    assert recycling.share(island, defs, config, a) == fac.FULL
    assert recycling.reach_crew(island, defs, config, a) is None


def test_yards_closing_or_seized_do_not_share(recycle):
    """閉鎖の途中と差し押さえで止まった回収業者は、手の届くくずを分ける相手に数えない。"""
    island, a, b, full = _two_yards(recycle)
    defs, config = recycle.defs, recycle.config
    _fill(island, config, full / 4)
    both = recycling.share(island, defs, config, a)
    b.economy["closing"] = 1
    assert recycling.share(island, defs, config, a) == pytest.approx(2 * both, abs=2)
    assert recycling.capacity(island, defs, IRON) == fac.outputs_of(defs, a)[IRON]


def _ready(game, island, *yards):
    """燃料を置き、雇用の段と同じく、手の届くくずの分だけ雇ったことにする。"""
    for y in yards:
        y.stock = {"fuel": [[0, 10_000]]}
        crew = recycling.reach_crew(island, game.defs, game.config, y)
        if crew is not None:
            y.workers = y.economy["wanted"] = crew


def test_a_yard_short_of_scrap_says_so(recycle):
    island, a, b, full = _two_yards(recycle)
    defs, config = recycle.defs, recycle.config
    _fill(island, config, full / 4)
    _ready(recycle, island, a, b)
    found = Production._prepare(island, a, _ctx_of(recycle, island), config.get("power.good"))
    assert found.cause == stops.SCRAP
    assert found.rate <= recycling.share(island, defs, config, a)


def test_a_yard_held_back_by_sales_keeps_the_usual_reason(recycle):
    """売れ行き（操業目標）で手の届く量より少なく雇ったなら、わけは scrap ではない。"""
    island, a, b, full = _two_yards(recycle)
    defs, config = recycle.defs, recycle.config
    power = config.get("power.good")
    _fill(island, config, full / 2)
    _ready(recycle, island, a, b)
    a.economy["target"] = fac.FULL // 10
    a.workers = a.economy["wanted"] = fac.labor_demand(defs, a, 0, power)
    found = Production._prepare(island, a, _ctx_of(recycle, island), power)
    assert found.cause != stops.SCRAP
    assert found.rate <= fac.FULL // 10


def _hiring_yards(game, monkeypatch):
    """町の近くに回収業者 2 つを置いてお金の経済を始めた島（雇用の段から通して動かす試験用）。
    電力は送電網から足りるだけ届く（発電所を置く代わり）。"""
    island = make_island(game)
    island.regime["economy"] = "market"
    home(game, island, 7, 7, 30_000, level="city")
    a = add(island, "scrap_yard", 6, 6, owner=OWNER_PRIVATE, stock={"fuel": 10_000})
    b = add(island, "scrap_yard", 8, 6, owner=OWNER_PRIVATE, stock={"fuel": 10_000})
    with_economy(game, island)  # 置いた施設は入の定義の値段で始める
    monkeypatch.setattr(Production, "_power_market", lambda self, *args: {})
    full = sum(fac.outputs_of(game.defs, y)[IRON] for y in (a, b))
    return island, a, b, full


def test_the_yards_hire_and_collect_what_they_can_reach(recycle, monkeypatch):
    """雇用の段から生産の段まで通して: 回収業者は手の届く分の人だけ雇い（_wanted）、その分だけ
    集めて都市鉱山から引き、止まったわけは scrap（ネオンの見直し #9591）。"""
    island, a, b, full = _hiring_yards(recycle, monkeypatch)
    defs, config = recycle.defs, recycle.config
    _fill(island, config, full / 4)
    crew = recycling.reach_crew(island, defs, config, a)
    assert crew is not None and crew < fac.workers_of(defs, a)
    before = recycling.pool(island)[IRON]
    reachable = recycling.available(island, config, IRON)
    run(recycle, island, ["employment", "production"])
    made = round(island.stats[f"production.{IRON}"] * 1000)
    assert 0 < made <= reachable
    assert recycling.pool(island)[IRON] == before - made
    for y in (a, b):
        assert y.workers == crew
        assert y.status == stops.SCRAP


def test_scrap_arriving_after_hiring_is_not_a_worker_shortage(recycle, monkeypatch):
    """雇用の段で手の届く分に合わせて少なく雇った後、生産の段までに都市鉱山が増えて全力まで届く
    ようになっても（トラックと重機の廃車は雇用の段で入る）、止まったわけは働き手不足でなく scrap
    （ネオンの見直し #9589 の 2）。"""
    island, a, b, full = _hiring_yards(recycle, monkeypatch)
    defs, config = recycle.defs, recycle.config
    _fill(island, config, full / 4)
    original = Production.run_island

    def more_scrap_first(self, island, ctx):
        recycling.discard(island, config, {"steel": full * 100})
        assert recycling.share(island, defs, config, a) == fac.FULL
        original(self, island, ctx)

    monkeypatch.setattr(Production, "run_island", more_scrap_first)
    run(recycle, island, ["employment", "production"])
    assert a.workers < fac.workers_of(defs, a)
    assert (a.status, b.status) == (stops.SCRAP, stops.SCRAP)


def test_hiring_remembers_the_crew_held_back_for_scrap(recycle):
    """雇用の段（Employment._wanted）は、手の届くくずで売れ行きの人数より少なく雇うときだけ、その
    人数をそのターンの島の一時の記録に残す。"""
    island, a, b, full = _two_yards(recycle)
    defs, config = recycle.defs, recycle.config
    power = config.get("power.good")
    ctx = _ctx_of(recycle, island)
    a.stock = {"fuel": [[0, 10_000]]}  # 燃料があれば売れ行きの分（全力）を雇いたい
    need = fac.labor_demand(defs, a, ctx.turn, power)
    _fill(island, config, full / 4)
    crew = recycling.reach_crew(island, defs, config, a)
    assert crew is not None and 0 < crew < need
    assert Employment._wanted(island, ctx, a, 1000) == crew
    assert recycling.held_crew(island, a) == crew
    _fill(island, config, full * 2)
    assert Employment._wanted(island, ctx, a, 1000) == need
    assert recycling.held_crew(island, a) is None


def test_a_yard_does_not_switch_to_scrap_it_cannot_collect(recycle):
    """回収業者の作り方の見直し（_recipe_profits）は、続けて集められるくずで動ける割合を利益に
    掛けて比べ、その割合が recycling.entry_share に届かない作り方へは替えない。銅くずが捨てられて
    いない島で、銅くずが高くても銅くずの作り方に替えて止まらない（ネオンの見直し #9589 の 1）。
    銅くずの作り方のまま銅くずが来なくなれば、鉄くずの作り方のほうが利益が大きく見える。"""
    from hakoniwa_core.modules.firms import EntryExit

    island = _island(recycle)
    defs, config = recycle.defs, recycle.config
    yard = _add(recycle, island, "scrap_yard", 6, 6, owner=OWNER_PRIVATE)
    out = fac.outputs_of(defs, yard)[IRON]
    _flow(island, config, out * 2)
    island.economy.finance["demand"] = {"copper_scrap": [5000], IRON: [5000]}
    prices = dict(island.economy.prices)
    prices["copper_scrap"] = prices[IRON] * 10  # 銅くずが高く、島で品切れ
    ctx = _ctx_of(recycle, island)
    args = (prices, {"fuel", "electricity"}, 0, set(), {"copper_scrap"}, {})
    assert "copper" not in EntryExit._recipe_profits(island, ctx, yard, *args)
    _flow(island, config, out * 2, good="copper_scrap")  # 銅くずも捨てられるようになると替えられる
    profits = EntryExit._recipe_profits(island, ctx, yard, *args)
    assert profits["copper"] > profits["default"] > 0
    island.economy.ext[recycling.FLOW]["copper_scrap"] = [0]  # 銅くずが来なくなった
    fac.switch_recipe(defs, yard, "copper", 0)
    profits = EntryExit._recipe_profits(island, ctx, yard, *args)
    assert profits["copper"] == 0 < profits["default"]


def test_new_yards_need_scrap_that_keeps_coming(recycle):
    """新しい回収業者は、続けて集められるくずで、今の業者とあわせて全力の recycling.entry_share
    より多く動けるときだけ建つ。都市鉱山にたまった量では建たない。"""
    island = _island(recycle)
    defs, config = recycle.defs, recycle.config
    out = defs.facilities["scrap_yard"]["recipes"]["default"]["outputs"][IRON]
    need = config.get("recycling.entry_share")
    _fill(island, config, out * 100)  # たまった分は多いが、
    assert not recycling.entry_room(island, defs, config, "scrap_yard", "default")  # 捨てる量 0
    _flow(island, config, out * need * 0.9)
    assert not recycling.entry_room(island, defs, config, "scrap_yard", "default")
    _flow(island, config, out * need * 1.1)
    assert recycling.entry_room(island, defs, config, "scrap_yard", "default")
    assert not recycling.entry_room(island, defs, config, "scrap_yard", "copper")  # 銅くずはない
    _add(recycle, island, "scrap_yard", 6, 6, owner=OWNER_PRIVATE)  # 1 つ建つと、
    assert not recycling.entry_room(island, defs, config, "scrap_yard", "default")  # 2 つ目は待つ
    _flow(island, config, out * 2 * need * 1.1)
    assert recycling.entry_room(island, defs, config, "scrap_yard", "default")
    site = _add(recycle, island, "scrap_yard", 8, 6, owner=OWNER_PRIVATE)
    site.built = False  # 工事中の業者も数える（前の業者の工事を待たずに参入を見るので）
    assert recycling.building(island, defs, IRON) == out
    assert not recycling.entry_room(island, defs, config, "scrap_yard", "default")
    _flow(island, config, out * 3 * need * 1.1)
    assert recycling.entry_room(island, defs, config, "scrap_yard", "default")
    # くずを使わない施設は見ない
    assert recycling.entry_room(island, defs, config, "steel_mill", "default")


def test_a_yard_is_small_beside_what_an_island_throws_away(recycle):
    """回収業者 1 つの全力（規模 1）は、国の大きさの倍 20 の世界で 1 ターンに鉄くず 5。島で
    捨てる鉄くず（測り e35-recycling-1220 で 1 ターン 7〜30）より小さく、くずが増えれば建て増す
    （現実の業者も製鉄所よりずっと小さく、1 つの地域にいくつもある）。産出 1 トンあたりの働き手は
    240 人。"""
    yard = recycle.defs.facilities["scrap_yard"]
    out = yard["recipes"]["default"]["outputs"][IRON]
    assert out * 20 == 5_000  # 試験は国の大きさの倍 1（tests/conftest.py）
    assert yard["recipes"]["copper"]["outputs"]["copper_scrap"] == out
    assert fac.workers_needed(recycle.defs, "scrap_yard") * 1000 / out == pytest.approx(240)


def test_a_furnace_needs_scrap_that_keeps_coming(recycle):
    """電炉（くずを使う作り方）は、続けて集められるくずから島の使い手が全力で使う量を引いた
    空きが、新しい電炉（建て増しなら増やす分）の全力の使う量の firms.entry_gap 倍あるときだけ
    建つ。回収業者をまだ建てられても、続けて集められる量より多くは集まらない（回収業者を 10 分の 1
    にした短い試しで、12 島に電炉が 11〜13 建ち、全力の 1〜2 割しか動かなかった）。"""
    island = _island(recycle)
    defs, config = recycle.defs, recycle.config
    use = defs.facilities["electric_furnace"]["recipes"]["default"]["inputs"][IRON]
    gap = config.get("firms.entry_gap")
    _fill(island, config, use * 100)  # たまった分は多いが、捨てる量は 0
    assert not recycling.entry_room(island, defs, config, "electric_furnace", "default")
    _flow(island, config, use * gap * 0.9)
    assert recycling.entry_room(island, defs, config, "scrap_yard", "default")  # 業者は建てられる
    assert not recycling.entry_room(island, defs, config, "electric_furnace", "default")
    _flow(island, config, use * gap * 1.1)
    assert recycling.entry_room(island, defs, config, "electric_furnace", "default")
    furnace = _add(recycle, island, "electric_furnace", 6, 6, owner=OWNER_PRIVATE)
    assert recycling.in_use(island, defs, IRON) == use
    # 建った電炉の使う分を引くと、次の電炉（建て増しも同じ）の空きはない
    assert not recycling.entry_room(island, defs, config, "electric_furnace", "default")
    _flow(island, config, use + use * gap * 1.1)
    assert recycling.entry_room(island, defs, config, "electric_furnace", "default")
    furnace.economy["closing"] = 1  # 閉じる途中の電炉は使い手に数えない
    assert recycling.in_use(island, defs, IRON) == 0
    # 銅くずの精錬も同じ（銅くずは捨てられていない）
    assert not recycling.entry_room(island, defs, config, "copper_smelter", "scrap")
    assert recycling.entry_room(island, defs, config, "copper_smelter", "default")


def test_a_furnace_enters_beside_idle_ore_mills(recycle):
    """くずを溶かす作り方（電炉と銅くずの精錬）の参入では、今ある施設の使い残しの力（FM-91）を
    見ない（FM-88）。くずから作るほうが安いので、鉱石の製鉄所に売れ残りがあっても、新しい電炉は
    売れる。鉱石から作る施設の参入は、これまでどおり使い残しで止まる。"""
    from hakoniwa_core.modules.firms import EntryExit

    island = _island(recycle)
    defs, config = recycle.defs, recycle.config
    ctx = _ctx_of(recycle, island)
    turns = config.get("firms.price_turns")
    for kind, recipe, good, waits in (
        ("electric_furnace", "default", "steel", False),
        ("steel_mill", "default", "steel", True),
        ("copper_smelter", "scrap", "copper", False),
        ("copper_smelter", "default", "copper", True),
    ):
        spec = defs.facilities[kind]["recipes"][recipe]
        qty = spec["outputs"][good]
        idle = {good: [{"": qty * 2}] * turns}  # 今ある作り手が、売れ残って力を余らせている
        args = ({}, {good: [qty] * turns}, {good: qty}, {good: 10**9}, 1)
        free = EntryExit._plant_fill(island, ctx, kind, spec, *args, None)
        assert free == pytest.approx(0.5)
        held = EntryExit._plant_fill(island, ctx, kind, spec, *args, idle)
        assert held == (0 if waits else free), (kind, recipe)


def test_entry_counts_yards_only_as_far_as_the_scrap_keeps_coming(recycle):
    """民営の参入の見積もりは、回収業者を続けて集められるくずで動ける割合の分だけ数える。くずが
    足りず回収業者もこれ以上建たない島には、電炉が建たない（FM-88。全力で数えた 1 回目の試しでは、
    くずの集まる量より大きな電炉が建ち、ほとんど動かなかった）。都市鉱山にたまった量では数えない
    （たまった分を集め終えると足りなくなる。ネオンの見直し #9589、small の種 8 の島 4）。"""
    from hakoniwa_core.modules.firms import EntryExit

    island, a, b, full = _two_yards(recycle)
    defs, config = recycle.defs, recycle.config
    ctx = _ctx_of(recycle, island)
    furnace = defs.facilities["electric_furnace"]["recipes"]["default"]
    out = fac.outputs_of(defs, a)[IRON]
    room = config.get("recycling.entry_share") * (full + out)  # 3 つ目の業者が建つのに要る量
    _fill(island, config, full * 2)  # 今は全力で集められるほどたまっているが、
    _flow(island, config, room * 0.8)  # 続けて集められる量では業者 2 つも全力で動けない
    assert recycling.share(island, defs, config, a) == fac.FULL
    capacity = EntryExit._capacity(island, ctx)
    assert capacity[IRON] == pytest.approx(room * 0.8, rel=0.01)
    assert not EntryExit._expandable(island, ctx, IRON)  # 回収業者も建たない
    assert capacity[IRON] < config.get("firms.entry_gap") * furnace["inputs"][IRON]
    assert EntryExit._inputs_capped(island, ctx, furnace, capacity, {}, {}, {}) == IRON
    _flow(island, config, full * 2)  # 捨てる量が多ければ、回収業者は全力で数える
    capacity = EntryExit._capacity(island, ctx)
    assert capacity[IRON] == sum(fac.outputs_of(defs, y)[IRON] for y in (a, b))
    assert EntryExit._inputs_capped(island, ctx, furnace, capacity, {}, {}, {}) is None


def test_a_yard_does_not_wait_for_the_one_before(recycle):
    """回収業者の参入は、店（FM-69）と同じく、前の業者の工事と開店の後の 6 ターンを待たない。合図
    から、動いている業者と工事中の業者の全力を引いた残りで決める（1 つ建つごとに待つと、くずがあり
    電炉が空いていても業者がなかなか増えない）。今の業者の全力を引いてあるので、使い残しの力
    （FM-91）は見ない。"""
    from hakoniwa_core.modules.firms import EntryExit

    island = _island(recycle)
    defs, config = recycle.defs, recycle.config
    ctx = _ctx_of(recycle, island)
    recipe = defs.facilities["scrap_yard"]["recipes"]["default"]
    qty = recipe["outputs"][IRON]
    turns = config.get("firms.price_turns")
    _flow(island, config, qty * 100)  # くずは十分に出ている
    site = _add(recycle, island, "scrap_yard", 6, 6, owner=OWNER_PRIVATE)
    site.built = False
    site.ext["private_entry"] = True  # 民営の工事
    assert IRON not in EntryExit._pipeline(island, ctx)  # 業者の工事は次の業者を止めない
    assert IRON in EntryExit._pipeline(island, ctx, yards=True)

    def fill(shortages, demand, prices):
        return EntryExit._yard_fill(island, ctx, recipe, shortages, demand, prices, 1)

    # 品切れの合図: ターンごとの足りない量から工事中の業者の全力を引いた残り
    assert fill({IRON: [qty * 3] * turns}, {}, {}) == pytest.approx(1.0)
    assert fill({IRON: [qty] * turns}, {}, {}) == 0
    # 値段の合図: 買いたい量から、動いている業者と工事中の業者の全力を引いた残り
    _add(recycle, island, "scrap_yard", 8, 6, owner=OWNER_PRIVATE)
    demand, dear = {IRON: [qty * 5 // 2] * turns}, {IRON: 10**6}
    assert fill({}, demand, dear) == pytest.approx(0.5)
    # 使い残しの力の記録があっても、回収業者の合図は消えない（ほかの施設は消える）
    idle = {IRON: [{"": qty}] * turns}
    args = (recipe, {}, demand, {IRON: qty}, dear, 1)
    kept = EntryExit._plant_fill(island, ctx, "scrap_yard", *args, idle)
    assert kept == pytest.approx(0.5)
    assert EntryExit._fill(*args, config.get("firms"), idle) == 0
    # 資材を待つ業者の工事があっても次を止めない（店は止める）。工事中の分は合図からもう引いてある
    site.ext["waiting"] = ["machinery"]
    assert fill({}, demand, dear) == pytest.approx(0.5)
    _add(recycle, island, "scrap_yard", 10, 6, owner=OWNER_PRIVATE)
    assert fill({}, demand, dear) == 0


def test_new_yards_count_only_the_scrap_the_others_leave(recycle):
    """回収業者の参入は、使い手がどれだけ買いたくても、続けて集められるくずから今の業者と工事中の
    業者の全力を引いた残りまでしか売れると見ない（値段の合図も品切れの合図も）。くずをもう集め
    きれる業者がいる島には、電炉や製鉄所がくずをもっと欲しがっていても、次の業者は建たない
    （ネオンの見直し #9778）。今の業者の全力は設備の傷んだ分を除いて数える。"""
    from hakoniwa_core.modules.firms import EntryExit

    island, a, b, full = _two_yards(recycle)
    defs, config = recycle.defs, recycle.config
    ctx = _ctx_of(recycle, island)
    recipe = defs.facilities["scrap_yard"]["recipes"]["default"]
    qty = recipe["outputs"][IRON]
    turns = config.get("firms.price_turns")
    dear = ({}, {IRON: [qty * 50] * turns}, {IRON: 10**6}, 1)  # 値段の合図
    short = ({IRON: [qty * 50] * turns}, {}, {}, 1)  # 品切れの合図

    def fills():
        return [EntryExit._yard_fill(island, ctx, recipe, *args) for args in (dear, short)]

    _flow(island, config, full * 3)
    assert fills() == [1.0, 1.0]  # くずが余っていれば、合図のとおり
    _flow(island, config, full + qty * 0.4)
    assert fills() == pytest.approx([0.4, 0.4], abs=0.01)  # 残りは業者 1 つの全力の 4 割
    _flow(island, config, full)
    assert fills() == pytest.approx([0.0, 0.0], abs=0.01)
    _flow(island, config, full * 0.9)
    assert fills() == [0.0, 0.0]
    # 参入の決まり（entry_share）は通っていても、残りがなければ建たない
    assert recycling.entry_room(island, defs, config, "scrap_yard", "default")
    a.economy["condition"] = fac.FULL // 2  # 傷んで半分しか動けない業者の、残り半分は空き
    assert recycling.capacity(island, defs, IRON) == full
    assert recycling.capacity(island, defs, IRON, worn=True) == full * 3 // 4
    assert fills() == pytest.approx([0.3, 0.3], abs=0.01)  # 業者 2 つの全力の 0.9 − 0.75
    b.built = False  # 工事中の業者も全力で引く
    assert fills() == pytest.approx([0.3, 0.3], abs=0.01)


def test_a_small_yard_needs_scrap_the_others_leave_too(recycle, monkeypatch):
    """小さく建てる道（FM-85）も、回収業者はくずの残りまで（ネオンの見直し #9828 の確かめ）。業者が
    まだ工事中だけの島は「島に作る所がない」に当たるので、小さな業者の大きさが出る。くずの足りない
    電炉がほしがっていても、続けて集められるくずが工事中の業者の全力までなら、小さな業者も建たず、
    売りに出ないくずの値段を上げる先（entry_price）も出ない。残りに収まる大きさなら建つ。"""
    from hakoniwa_core.modules import firms
    from hakoniwa_core.modules.firms import EntryExit

    island, a, b, full = _two_yards(recycle)
    island.regime["economy"] = "market"  # 民間が建てられる島
    defs, config = recycle.defs, recycle.config
    ctx = _ctx_of(recycle, island)
    qty = defs.facilities["scrap_yard"]["recipes"]["default"]["outputs"][IRON]
    turns = config.get("firms.price_turns")
    for y in (a, b):
        y.built = False
    furnace = _add(recycle, island, "electric_furnace", 10, 6, owner=OWNER_PRIVATE)
    furnace.status = f"{stops.INPUT}:{IRON}"  # くずが足りれば使う量は、工事中の業者の全力より多い
    assert recycling.needed(island, defs, IRON) > full + qty
    # くずは高く、買いたい量の記録は業者 1 つの全力の 2 割（小さく建てる大きさは 250）
    island.economy.price_history.pop(IRON, None)
    island.economy.prices[IRON] = 10**6
    island.economy.finance["demand"] = {IRON: [qty // 5] * turns}
    # 残りのほかの決まりはどれも通るようにして、くずの残りだけで決まるようにする
    built = []
    monkeypatch.setattr(firms, "private_allowed", lambda _d, _i, kind: kind == "scrap_yard")
    monkeypatch.setattr(firms, "needs_site_work", lambda *_: False)
    monkeypatch.setattr(firms, "grid_hookup", lambda *_: None)
    monkeypatch.setattr(EntryExit, "_threshold", staticmethod(lambda *_: 0.1))
    monkeypatch.setattr(EntryExit, "_supplied", staticmethod(lambda *_: set(defs.goods)))
    monkeypatch.setattr(EntryExit, "_site", lambda *_: ((12, 6), 0))
    monkeypatch.setattr(
        EntryExit, "_build", lambda *_, portion=fac.FULL, **__: built.append(portion)
    )
    monkeypatch.setattr(
        ctx, "formula", lambda _name: lambda _i, _c, _k, _r, prices, *_: float(prices[IRON])
    )

    def entry(steady: float):
        _flow(island, config, steady)
        assert recycling.entry_room(island, defs, config, "scrap_yard", "default")
        built.clear()
        EntryExit()._try_enter(island, ctx, [], shops=False)
        return built, firms.entry_price(island, ctx, IRON) is not None

    assert entry(full * 0.9) == ([], False)
    assert entry(full + qty * 0.3) == ([250], True)  # 全力の業者には残りが足りない
    assert entry(full * 3) == ([fac.FULL], True)


def test_yards_expand_only_into_the_scrap_the_others_leave(recycle, monkeypatch):
    """回収業者の建て増しも、くずの残り（続けて集められる量 − 今の業者の全力）まで（FM-88。ネオンの
    見直し #9816）。都市鉱山にたまったくずで業者が全力で動き、売り逃しが続いていても、くずをもう
    集めきれる業者がいる島では建て増さない。たまった分を集め終えると、くずを分け合って倒れる。"""
    from hakoniwa_core.modules.firms import EntryExit
    from hakoniwa_core.modules.market import MISSED

    island, a, b, full = _two_yards(recycle)
    defs, config = recycle.defs, recycle.config
    ctx = _ctx_of(recycle, island)
    qty = fac.recipe_of(defs, a)["outputs"][IRON]
    turns = config.get("firms.invest_turns")
    for y in (a, b):
        y.accounting = ACCOUNTING_SELF
        y.economy[MISSED] = [fac.FULL] * turns  # 毎ターン、全力の分だけ売り逃した
    _fill(island, config, full * 10)  # 手の届くくずは、今は余るほどたまっている
    assert recycling.share(island, defs, config, a) == fac.FULL
    # 残りのほかの決まりはどれも通るようにして、見込みの利益率 1 × 売れる見込みの割合が、要る利益率
    # 0.5 を超えるかだけで決める
    built = []
    spots = {(y.x, y.y) for y in (a, b)}
    monkeypatch.setattr(EntryExit, "_threshold", staticmethod(lambda *_: 0.5))
    monkeypatch.setattr(EntryExit, "_supplied", staticmethod(lambda *_: set(defs.goods)))
    monkeypatch.setattr(EntryExit, "_expansion_spots", staticmethod(lambda *_: spots))
    monkeypatch.setattr(EntryExit, "_build", lambda _s, _i, _c, kind, *_, **__: built.append(kind))
    monkeypatch.setattr(ctx, "formula", lambda _name: lambda *_: 1.0)

    def expansions(steady: float) -> int:
        _flow(island, config, steady)
        assert recycling.entry_room(island, defs, config, "scrap_yard", "default")
        built.clear()
        EntryExit()._invest(island, ctx)
        return len(built)

    assert expansions(full * 3) == 1  # くずが余っていれば、売り逃しのとおり（1 ターンに 1 つ）
    assert expansions(full + qty * 0.6) == 1
    assert expansions(full + qty * 0.4) == 0  # 増やす分の 4 割しか動けず、採算に届かない
    assert expansions(full * 0.9) == 0  # 参入の決まり（entry_share）は通っても、残りがない


def test_a_furnace_brings_a_yard_only_for_the_scrap_the_others_leave(recycle):
    """電炉の原料のくずが品切れ続きのとき、いっしょに候補にする回収業者も、くずの残りまで（FM-88。
    ネオンの見直し #9816）。くずをもう集めきれる業者がいる島では、業者を足しても品切れは減らない。
    ほかの原料の作り手は、これまでどおり。"""
    from hakoniwa_core.modules.firms import EntryExit

    island, _, _, full = _two_yards(recycle)
    island.regime["economy"] = "market"  # 民間が建てられる島
    defs, config = recycle.defs, recycle.config
    ctx = _ctx_of(recycle, island)
    furnace = defs.facilities["electric_furnace"]["recipes"]["default"]
    qty = defs.facilities["scrap_yard"]["recipes"]["default"]["outputs"][IRON]
    turns = config.get("firms.price_turns")

    def makers(steady: float, recipe=furnace, good=IRON):
        _flow(island, config, steady)
        short = {good: [recipe["inputs"][good]] * turns}
        return EntryExit()._short_makers(island, ctx, recipe, 1.0, short, set(defs.goods), set())

    assert makers(full * 3) == [("scrap_yard", "default", 1.0)]
    assert makers(full + qty * 0.4) == [("scrap_yard", "default", pytest.approx(0.4, abs=0.01))]
    assert makers(full * 0.9) == []
    # 参入の決まり（entry_share）は通っていても、残りがなければ足さない
    assert recycling.entry_room(island, defs, config, "scrap_yard", "default")
    plant = defs.facilities["consumer_goods_factory"]["recipes"]["default"]
    good = next(iter(plant["inputs"]))
    assert makers(0, plant, good) == makers(full * 3, plant, good) != []


def test_the_first_yard_beside_a_furnace_always_has_scrap(recycle):
    """回収業者のいない島でくずを使う施設といっしょに建つ初めの業者は、くずの残りを別に見なくても、
    いつも全力で動ける: 使う施設の参入の決まり（続けて集められるくずの空きが、その施設の全力の使う
    量の firms.entry_gap 倍ある）が、業者 1 つの全力より大きい。"""
    defs, gap = recycle.defs, recycle.config.get("firms.entry_gap")
    yard = defs.facilities["scrap_yard"]["recipes"].values()
    users = [
        (kind, name, good)
        for kind, fdef in defs.facilities.items()
        for name, spec in fdef["recipes"].items()
        for good in spec["inputs"]
        if is_recycled(spec) and recycling.collected(defs, good)
    ]
    assert {kind for kind, _, _ in users} == {"electric_furnace", "copper_smelter"}
    for kind, name, good in users:
        use = defs.facilities[kind]["recipes"][name]["inputs"][good]
        assert use * gap >= max(spec["outputs"].get(good, 0) for spec in yard), (kind, name)


def test_yards_count_what_a_starved_furnace_needs(recycle):
    """くずの足りない電炉は、動けた割合に 1 割を足した分までしか注文しない（market の
    operating_target）ので、買いたい量の記録には足りない分がほとんど出ない。回収業者の参入は、くずの
    品切れか高さで止まった電炉を全力の使う量で、鋼鉄が売れ残って作る量を下げた電炉を動いた割合の
    分で見る。"""
    from hakoniwa_core.modules.firms import EntryExit

    island = _island(recycle)
    defs, config = recycle.defs, recycle.config
    ctx = _ctx_of(recycle, island)
    furnace = _add(recycle, island, "electric_furnace", 6, 6, owner=OWNER_PRIVATE)
    use = fac.recipe_of(defs, furnace)["inputs"][IRON]
    furnace.operating_rate = 100
    for status, needed in (
        (f"{stops.INPUT}:{IRON}", use),
        (f"{stops.INPUT_PRICE}:{IRON}", use),
        (f"{stops.INPUT}:electricity", use // 10),  # 電気の足りない電炉は、くずがあっても動けない
        (stops.TARGET, use // 10),
        ("", use // 10),
    ):
        furnace.status = status
        assert recycling.needed(island, defs, IRON) == needed, status
    recipe = defs.facilities["scrap_yard"]["recipes"]["default"]
    qty = recipe["outputs"][IRON]
    order = use * 2 // 10  # 動けた割合 ＋ 1 割の注文は、今の業者の全力より少ない
    assert order < qty < use
    args = ({}, {IRON: [order] * config.get("firms.price_turns")}, {IRON: 10**6}, 1)
    _add(recycle, island, "scrap_yard", 8, 6, owner=OWNER_PRIVATE)
    _flow(island, config, qty * 100)  # くずは十分に出ている
    furnace.status = stops.TARGET
    assert EntryExit._yard_fill(island, ctx, recipe, *args) == 0
    furnace.status = f"{stops.INPUT}:{IRON}"
    assert EntryExit._yard_fill(island, ctx, recipe, *args) == pytest.approx(1.0)
    furnace.economy["closing"] = 1  # 閉じる途中の電炉は使い手に数えない
    assert recycling.needed(island, defs, IRON) == 0


def test_the_standard_plan_counts_a_furnace_by_what_it_made(recycle):
    """標準の計画は、電炉を前のターンに動いた割合の分だけの作り手と見て、動ききっていない電炉が
    あっても製鉄所を建てる妨げにしない（FM-88。くずの集まる量で動くので）。ふつうの製鉄所は
    これまでどおり。"""
    from hakoniwa_core.autoplan import _flows, _underused

    island = _island(recycle)
    defs, config = recycle.defs, recycle.config
    furnace = _add(recycle, island, "electric_furnace", 6, 6, owner=OWNER_PRIVATE)
    furnace.operating_rate = fac.FULL
    furnace.status = ""
    whole = _flows(island, defs, config)[0].get("steel", 0)
    assert whole > 0
    furnace.operating_rate = fac.FULL // 4
    furnace.status = stops.TARGET
    assert _flows(island, defs, config)[0].get("steel", 0) == pytest.approx(whole / 4, abs=1)
    furnace.built = False  # 工事中の電炉は数えない
    assert _flows(island, defs, config)[0].get("steel", 0) == 0
    furnace.built = True
    assert not _underused(island, defs, config, "steel_mill", "default")
    mill = _add(recycle, island, "steel_mill", 8, 6)
    mill.operating_rate = fac.FULL // 4
    mill.status = stops.TARGET
    assert _underused(island, defs, config, "steel_mill", "default")


# --- 製鉄所の転炉に混ぜる鉄くず（定義の charge、切り替え recycling.mill_charge） ---


def _mill(game, island, **kw):
    mill = _add(game, island, "steel_mill", 8, 6, **kw)
    mill.economy["target"] = fac.FULL
    return mill


def _scrap_in(game, mill, share):
    """上限まで混ぜるのに要る鉄くずの share / 1000 倍を手元に置き、混ぜる割合を決め直す。"""
    whole = fac.recipe_of(game.defs, fac.with_charge(mill, fac.FULL))["inputs"][IRON]
    mill.stock.pop(IRON, None)
    if share:
        stock.add(mill.stock, IRON, whole * share // fac.FULL, 0, game.defs.goods)
    fac.refresh_charge(game.defs, mill, order=True)
    return whole


def test_mills_mix_scrap_only_when_both_switches_are_on(recycle, off):
    """混ぜる鉄くずの定義は、recycling.enabled と recycling.mill_charge がどちらも入のときだけ残る。
    作り方そのものは変わらない。"""
    alone = _game(True, mill_charge=False)
    assert fac.charge_of(recycle.defs, "steel_mill")["good"] == IRON
    for game in (off, alone):
        assert fac.charge_of(game.defs, "steel_mill") is None
        assert (
            game.defs.facilities["steel_mill"]["recipes"]
            == (recycle.defs.facilities["steel_mill"]["recipes"])
        )
    assert {k for k, d in recycle.defs.facilities.items() if "charge" in d} == {"steel_mill"}
    # 混ぜていた世界を、mill_charge を切にして読み直しても、ふだんの作り方に戻る
    mill = _mill(recycle, _island(recycle))
    _scrap_in(recycle, mill, fac.FULL)
    assert fac.recipe_of(recycle.defs, mill)["inputs"][IRON] > 0
    plain = alone.defs.facilities["steel_mill"]["recipes"]["default"]["inputs"]
    assert fac.recipe_of(alone.defs, mill)["inputs"] == plain
    assert fac.workers_of(alone.defs, mill) == fac.workers_of(alone.defs, fac.with_charge(mill, 0))


def test_a_mill_makes_a_fifth_of_its_steel_from_scrap(recycle):
    """手元に鉄くずがある分だけ、作る鋼鉄の 2 割までを鉄くずから作る。産出と電気は変わらず、その分の
    鉄鉱石・石炭と、鉄を作る段の人手（半分）が減る。鋼 1 にくず 1.1 は電炉と同じ。"""
    island = _island(recycle)
    defs = recycle.defs
    mill = _mill(recycle, island)
    plain = defs.facilities["steel_mill"]["recipes"]["default"]
    crew = fac.workers_of(defs, mill)
    assert fac.recipe_of(defs, mill)["inputs"] == plain["inputs"]
    whole = _scrap_in(recycle, mill, fac.FULL)
    mixed = fac.recipe_of(defs, mill)
    assert mixed["outputs"] == plain["outputs"]
    assert mixed["inputs"]["electricity"] == plain["inputs"]["electricity"]
    for good in ("iron_ore", "coal"):
        assert mixed["inputs"][good] == plain["inputs"][good] * 8 // 10
    assert whole == plain["outputs"]["steel"] * 2 // 10 * 11 // 10 == mixed["inputs"][IRON]
    furnace = defs.facilities["electric_furnace"]["recipes"]["default"]
    assert furnace["inputs"][IRON] * 10 == furnace["outputs"]["steel"] * 11
    engineers = defs.facilities["steel_mill"]["staff"][fac.ENGINEER]  # 技術者は減らない
    assert fac.workers_of(defs, mill) == pytest.approx(engineers + (crew - engineers) * 0.9, abs=1)
    _scrap_in(recycle, mill, fac.FULL // 2)  # 半分しか買えなければ、半分だけ混ぜる
    half = fac.recipe_of(defs, mill)
    assert half["inputs"]["iron_ore"] == plain["inputs"]["iron_ore"] * 9 // 10
    assert half["inputs"][IRON] == pytest.approx(whole / 2, abs=1)
    _scrap_in(recycle, mill, 0)
    assert fac.recipe_of(defs, mill)["inputs"] == plain["inputs"]


def test_a_mill_never_stops_for_want_of_scrap(recycle):
    """鉄くずは手元になくても動く消耗品と同じ: 端数で足りなくても操業を縛らず、注文する鉄鉱石と
    石炭も、混ぜる見込みの分を先に減らさない（くずが買えなかったターンに鉄鉱石まで足りなくならない
    ように）。"""
    island = _island(recycle)
    defs, config = recycle.defs, recycle.config
    power = config.get("power.good")
    mill = _mill(recycle, island)
    plain = defs.facilities["steel_mill"]["recipes"]["default"]["inputs"]
    for good in ("iron_ore", "coal"):
        stock.add(mill.stock, good, plain[good], 0, defs.goods)
    for target in (333, 667, 901, fac.FULL):
        mill.economy["target"] = target
        for share in (1, 334, 777, fac.FULL):
            _scrap_in(recycle, mill, share)
            ratio, short = fac.input_ratio(defs, mill, power)
            assert (ratio, short) == (fac.FULL, None), (target, share)
    mill.economy["target"] = fac.FULL
    _scrap_in(recycle, mill, 0)
    ordered = fac.recipe_of(defs, mill, fuelled=False)["inputs"]
    assert {g: ordered[g] for g in ("iron_ore", "coal")} == {
        g: plain[g] for g in ("iron_ore", "coal")
    }
    assert ordered[IRON] > 0


def test_a_mill_pays_for_scrap_only_what_it_saves(recycle):
    """混ぜる鉄くずに払うのは、混ぜても混ぜなくても変動費の利益が同じになる値段まで。鉄鉱石と石炭が
    高いほど高く、国庫直轄の製鉄所も同じ（ふつうの原料は、国庫直轄なら採算を割っても買う）。"""
    island = _island(recycle)
    defs, config = recycle.defs, recycle.config
    ctx = _ctx_of(recycle, island)
    mill = _mill(recycle, island)
    wage, prices = mill.economy["wage"], dict(island.economy.prices)

    def limit(table):
        return charge_limit(defs, config, mill, IRON, table, wage, 0)

    most = limit(prices)
    assert most > 0

    def profit(share, scrap):
        g = fac.with_charge(mill, share)
        return variable_profit(defs, config, g, {**prices, IRON: scrap}, wage, 0)

    assert profit(fac.FULL, most) == pytest.approx(profit(0, most), abs=2)
    assert profit(fac.FULL, most * 9 // 10) > profit(0, most)
    assert profit(fac.FULL, most * 11 // 10) < profit(0, most)
    assert limit({**prices, "iron_ore": prices["iron_ore"] * 2}) > most
    assert limit({**prices, IRON: prices[IRON] * 3}) == pytest.approx(most, abs=2)
    dear = {**prices, IRON: most * 2}
    fac.refresh_charge(defs, mill, order=True)
    assert Market._bid(ctx, mill, IRON, dear, 0, False)[0] == pytest.approx(most, abs=2)


def test_a_mill_counts_scrap_freight_at_its_own_rate(recycle):
    """運賃の率が財ごとに違っても（重さの運賃。freight.weight）、鉄くずに払える値段は、くずの代金に
    くずの率で掛けた運賃で数える。上限は運賃込みなので、くずの率だけが上がっても変わらず、減らせる
    鉄鉱石の率が上がれば高くなる。"""
    island = _island(recycle)
    defs, config = recycle.defs, recycle.config
    mill = _mill(recycle, island)
    wage, prices = mill.economy["wage"], dict(island.economy.prices)

    def limit(**rates):
        rate = GoodsRate(300, {**dict.fromkeys(defs.goods, 300), **rates})
        return charge_limit(defs, config, mill, IRON, prices, wage, rate)

    flat = charge_limit(defs, config, mill, IRON, prices, wage, 300)
    assert limit() == flat > 0
    assert limit(**{IRON: 5000}) == pytest.approx(flat, abs=2)
    assert limit(iron_ore=5000) > flat * 1.05


def test_a_mill_gives_up_scrap_first_when_short_of_money(recycle):
    """お金が足りなければ、混ぜる鉄くずを先にあきらめて鉄鉱石と石炭を買う（どの原料も同じ割合で
    減らすと、くずのせいで鉄鉱石が足りず、作る鋼鉄が減る）。"""
    island = _island(recycle)
    mill = _mill(recycle, island, owner=OWNER_PRIVATE, accounting=ACCOUNTING_SELF)
    entity = facility_entity(mill.id)
    bank = ledger.bank_of(island, entity)
    fac.refresh_charge(recycle.defs, mill, order=True)
    assert ledger.money(island, entity) == 0

    def buys():
        """買い注文（財 → 量）と、その代金の合計。取り置いたお金は戻す。"""
        books = {}
        Market()._facility_orders(island, _ctx_of(recycle, island), books, {})
        island.scratch.pop("committed", None)
        orders = {g: o for g, b in books.items() for o, party in b.buys if party.facility is mill}
        cost = sum(gross_cost(o.limit, o.quantity, 0, 0) for o in orders.values())
        return {g: o.quantity for g, o in orders.items()}, cost

    ledger.create(island, entity, ledger.DEPOSIT, bank, 10**9, "test")
    everything, cost = buys()
    assert set(everything) == {IRON, "iron_ore", "coal"}
    ledger.cancel(island, entity, ledger.DEPOSIT, bank, 10**9 - cost + 1, "test")  # 1 だけ足りない
    assert buys()[0] == {g: q for g, q in everything.items() if g != IRON}


def test_a_mill_orders_scrap_where_yards_can_come(recycle):
    """製鉄所が鉄くずの注文を出すのは、島で直近に売りに出ているか、民営の回収業者がこれから建てられる
    だけのくずが出ている島だけ。注文がなければ、電炉のない島ではくずの値段が動かず、業者がいつまでも
    建たない。くずの出ない若い島と、民間が建てられない計画経済の島では、買えない注文を出し続けない。"""
    island = _island(recycle)
    defs, config = recycle.defs, recycle.config
    mill = _mill(recycle, island)
    out = defs.facilities["scrap_yard"]["recipes"]["default"]["outputs"][IRON]

    def orders():
        recycling.refresh_charges(island, defs, config)
        return bool(fac.recipe_of(defs, mill, fuelled=False)["inputs"].get(IRON))

    island.regime["economy"] = "market"
    assert not orders()  # くずが出ていない
    _flow(island, config, out)
    assert orders()
    island.regime["economy"] = "planned"
    assert not orders()  # 民間の回収業者が建てられない
    island.economy.finance["supply"] = {IRON: [0, 0, 500]}
    assert orders()  # 売りに出ていれば買う
    mill.built = False
    assert not orders()


def test_yards_count_the_scrap_a_mill_could_mix(recycle):
    """回収業者の参入は、製鉄所が上限まで混ぜる量 × 動いた割合を使い手の要る量に足す（今は混ぜて
    いなくても）。電炉の参入の空きは、製鉄所が今混ぜている分だけを引く（くずが無くても鉄鉱石で
    動くので）。"""
    island = _island(recycle)
    defs = recycle.defs
    mill = _mill(recycle, island)
    whole = fac.recipe_of(defs, fac.with_charge(mill, fac.FULL))["inputs"][IRON]
    mill.operating_rate, mill.status = fac.FULL // 2, stops.TARGET
    assert recycling.needed(island, defs, IRON) == whole // 2
    assert recycling.in_use(island, defs, IRON) == 0
    _scrap_in(recycle, mill, fac.FULL)
    assert recycling.needed(island, defs, IRON) == whole // 2
    assert recycling.in_use(island, defs, IRON) == whole // 2
    mill.economy["closing"] = 1
    assert recycling.needed(island, defs, IRON) == recycling.in_use(island, defs, IRON) == 0


def test_the_standard_plan_counts_a_mixing_mill_as_an_ordinary_mill(recycle):
    """標準の計画は、鉄くずを混ぜている製鉄所を、混ぜない作り方で数える（鉄鉱石と石炭のある島）。
    回収業者を建てないので鉄くずを島で作れる物に入れず、混ぜた作り方のままで見ると、原料の手に
    入らない施設と取り違えて作る鋼鉄を 0 と数え、製鉄所を余計に建てる。鉄鉱石のない島の製鉄所は、
    混ぜていても作り手に数えない（鉄くずだけでは動かない）。"""
    from hakoniwa_core.autoplan import _flows

    island = _island(recycle)
    defs, config = recycle.defs, recycle.config
    island.resources = sorted({*island.resources, "iron_ore", "coal"})
    mill = _mill(recycle, island)
    plain = _flows(island, defs, config)
    steel = defs.facilities["steel_mill"]["recipes"]["default"]["outputs"]["steel"]
    assert plain[0]["steel"] == steel
    _scrap_in(recycle, mill, fac.FULL)
    assert fac.recipe_of(defs, mill)["inputs"][IRON] > 0
    assert _flows(island, defs, config) == plain
    island.resources = [r for r in island.resources if r != "iron_ore"]
    assert _flows(island, defs, config)[0]["steel"] == 0


def test_a_mixing_mill_can_still_turn_to_automation(recycle):
    """民営の製鉄所の作り方の見直しは、今の原料を、鉄くずを混ぜない作り方で見る。混ぜて減った分の
    鉄鉱石と石炭を、替える先の作り方で新しく要る分と取り違えると、鉄鉱石に余りのない島で、鉄くずを
    混ぜている製鉄所だけが自動化できなくなる。"""
    from hakoniwa_core.modules.firms import ABROAD, EntryExit

    island = _island(recycle)
    defs = recycle.defs
    mill = _mill(recycle, island, owner=OWNER_PRIVATE)
    recipe = defs.facilities["steel_mill"]["recipes"][AUTOMATED]
    even = {g: [q] for g, q in recipe["inputs"].items() if g != ELECTRONICS}  # 売り買いがつり合う
    extra = recipe["inputs"][ELECTRONICS] * 2  # 海外の商人が毎ターン売れ残す（続けて買える。MK-61）
    finance = island.economy.finance
    finance["demand"] = {**even, "steel": [recipe["outputs"]["steel"]]}
    finance["supply"] = {**even, ELECTRONICS: [extra]}
    finance["sold"] = {**even, ELECTRONICS: [0]}
    finance[ABROAD] = {**{g: [0] for g in even}, ELECTRONICS: [extra]}
    ctx = _ctx_of(recycle, island)
    prices = {**island.economy.prices, "steel": 10**8}  # 自動化しても黒字（MI-74）
    args = (prices, set(recipe["inputs"]), 0, set(), set(), {})
    plain = EntryExit._recipe_profits(island, ctx, mill, *args)
    assert set(plain) == {"default", AUTOMATED}
    _scrap_in(recycle, mill, fac.FULL)
    assert fac.recipe_of(defs, mill)["inputs"]["iron_ore"] < recipe["inputs"]["iron_ore"]
    assert EntryExit._recipe_profits(island, ctx, mill, *args) == plain
    fac.switch_recipe(defs, mill, AUTOMATED, 0)  # 自動化の作り方でも、同じ割合まで混ぜる
    _scrap_in(recycle, mill, fac.FULL)
    mixed = fac.recipe_of(defs, mill)
    assert mixed["inputs"]["iron_ore"] == recipe["inputs"]["iron_ore"] * 8 // 10
    assert mixed["inputs"][ELECTRONICS] == recipe["inputs"][ELECTRONICS]
    assert mixed["outputs"] == recipe["outputs"]
