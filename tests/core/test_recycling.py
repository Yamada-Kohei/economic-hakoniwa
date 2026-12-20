"""鉄くずと都市鉱山（W-58 の E35。設計書 5 施設と企業 FM-88。切り替え recycling.enabled、
既定は切）。

切のときは定義に鉄くず・銅くず・回収業者・電炉がなく、何も書かない。入のときは、捨てた物（設備の
傷み・取り除いた施設・廃車・使い終えた電子機器・寿命の船）の金属を島の都市鉱山にため、回収業者が
1 ターンに recycling.reach の割合まで集め、集めない分は年 recycling.loss の割合で失われる。
"""

from __future__ import annotations

import dataclasses

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core import stops
from hakoniwa_core.autoplan import _producers, _users
from hakoniwa_core.config import default_config_path, load_config
from hakoniwa_core.dates import TURNS_PER_YEAR, world_calendar
from hakoniwa_core.defs import load_defs
from hakoniwa_core.defs.kinds import is_recycled
from hakoniwa_core.economy import equipment, needs, recycling
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.economy.start import init_facility
from hakoniwa_core.game import Game
from hakoniwa_core.modules import build_registry, construction
from hakoniwa_core.modules.production import Production
from hakoniwa_core.state import OWNER_PRIVATE, Facility
from hakoniwa_core.turn import Engine
from tests.core.test_balance_round4 import _ctx_of
from tests.core.test_rules import game as base_game  # noqa: F401  （試験の部品を使い回す）
from tests.core.test_rules import make_island, run, with_economy

IRON = "iron_scrap"


def _game(on: bool) -> Game:
    config = load_config(default_config_path())
    config.raw["recycling"]["enabled"] = on
    defs = load_defs(config)
    registry = build_registry(defs)
    return Game(config, defs, registry, Engine(defs, config, registry), world_calendar(config))


@pytest.fixture(scope="module")
def recycle():
    return _game(True)


def _add(game, island, kind, x, y, recipe="default", **kw) -> Facility:
    """入の定義で施設を置く（tests.core.test_rules.add は切の定義で値段を引くので使わない）。"""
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


def test_it_is_off_by_default(base_game):  # noqa: F811
    defs = base_game.defs
    assert base_game.config.get("recycling.enabled") is False
    assert not {"iron_scrap", "copper_scrap"} & set(defs.goods)
    assert not {"scrap_yard", "electric_furnace"} & set(defs.facilities)
    assert "scrap" not in defs.facilities["copper_smelter"]["recipes"]


def test_nothing_is_written_when_off(base_game):  # noqa: F811
    island = _island(base_game)
    recycling.discard(island, base_game.config, {"machinery": 5000})
    recycling.close_turn(island, base_game.config)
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
    per_car = steel_per("auto_parts_plant", "auto_parts") + steel_per(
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


def test_initial_prices_ignore_the_recycled_recipes(base_game, recycle):  # noqa: F811
    """鉄鋼・銅の初めの値段は鉱石から作る原価で決まり、入でも変わらない。くずは回収業者の原価から。"""
    off = initial_prices(base_game.defs, base_game.config)
    on = initial_prices(recycle.defs, recycle.config)
    assert {good: on[good] for good in off} == off
    assert 0 < on[IRON] < on["steel"]
    assert 0 < on["copper_scrap"]


def test_island_prices_count_only_what_the_resources_can_make(base_game, recycle):  # noqa: F811
    """鉄鉱石のない島で、鉄くずの回収と電炉の道を「島で作れる物」に数えない（数えると、鋼鉄を使う物の
    島の初めの値段が切のときと変わる）。画面の「島で作れる物」には数える。"""
    oil = ["crude_oil"]
    assert "steel" in fac.producible_goods(recycle.defs, oil)
    assert "steel" not in fac.producible_goods(recycle.defs, oil, recycled=False)
    assert fac.producible_goods(base_game.defs, oil) == fac.producible_goods(
        recycle.defs, oil, recycled=False
    )
    off = initial_prices(base_game.defs, base_game.config, oil)
    on = initial_prices(recycle.defs, recycle.config, oil)
    assert {good: on[good] for good in off} == off


def test_the_standard_plan_builds_no_yard_and_no_furnace(recycle):
    """標準の計画（autoplan）は回収業者も電炉も銅くずの作り方も選ばない（入れるのは 2 回目）。"""
    island = make_island(recycle)
    island.resources.append("copper_ore")
    defs, config = recycle.defs, recycle.config
    assert ("electric_furnace", "default") not in list(_producers(defs, config, island, "steel"))
    assert not list(_producers(defs, config, island, IRON))
    assert ("copper_smelter", "scrap") not in list(_producers(defs, config, island, "copper"))
    assert not list(_users(defs, config, island, IRON))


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


def test_worn_equipment_is_counted(recycle):
    island = _island(recycle)
    mill = _add(recycle, island, "steel_mill", 6, 6)
    before = equipment.holdings(recycle.defs, mill)
    sink: dict[str, int] = {}
    equipment.wear(recycle.defs, recycle.config, mill, island.economy.prices, sink)
    after = equipment.holdings(recycle.defs, mill)
    assert sink == {g: before[g] - after[g] for g in before if before[g] > after[g]}
    assert sink.get("machinery", 0) > 0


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


def test_the_yards_take_what_they_collect_from_the_mine(recycle, monkeypatch):
    island, a, b, full = _two_yards(recycle)
    config = recycle.config
    _fill(island, config, full / 4)
    _ready(recycle, island, a, b)
    # 電力は送電網から足りるだけ届く（発電所を置く代わり）
    monkeypatch.setattr(Production, "_power_market", lambda self, *args: {})
    before = recycling.pool(island)[IRON]
    reachable = recycling.available(island, config, IRON)
    run(recycle, island, ["production"])
    made = round(island.stats[f"production.{IRON}"] * 1000)
    assert 0 < made <= reachable
    assert recycling.pool(island)[IRON] == before - made
    assert a.status == stops.SCRAP


def test_new_yards_need_scrap_within_reach(recycle):
    island = _island(recycle)
    defs, config = recycle.defs, recycle.config
    out = defs.facilities["scrap_yard"]["recipes"]["default"]["outputs"][IRON]
    need = config.get("recycling.entry_share")
    _fill(island, config, out * need * 0.9)
    assert not recycling.entry_room(island, defs, config, "scrap_yard", "default")
    _fill(island, config, out * need * 1.1)
    assert recycling.entry_room(island, defs, config, "scrap_yard", "default")
    assert not recycling.entry_room(island, defs, config, "scrap_yard", "copper")  # 銅くずはない
    # 回収業者のほかは見ない
    assert recycling.entry_room(island, defs, config, "electric_furnace", "default")


def test_entry_counts_yards_only_as_far_as_they_reach(recycle):
    """民営の参入の見積もりは、回収業者を手の届く割合の分だけ数える。くずが足りず回収業者も
    これ以上建たない島には、電炉が建たない（FM-88。全力で数えた 1 回目の試しでは、くずの集まる
    量より大きな電炉が建ち、ほとんど動かなかった）。"""
    from hakoniwa_core.modules.firms import EntryExit

    island, a, b, full = _two_yards(recycle)
    defs, config = recycle.defs, recycle.config
    ctx = _ctx_of(recycle, island)
    furnace = defs.facilities["electric_furnace"]["recipes"]["default"]
    need = config.get("firms.entry_gap") * furnace["inputs"][IRON]
    _fill(island, config, need * 0.8)  # 電炉 1 つの参入に要る空きに届かない
    capacity = EntryExit._capacity(island, ctx)
    assert capacity[IRON] == pytest.approx(need * 0.8, rel=0.01)
    assert not EntryExit._expandable(island, ctx, IRON)  # 回収業者も建たない
    assert EntryExit._inputs_capped(island, ctx, furnace, capacity, {}, {}, {}) == IRON
    _fill(island, config, full * 2)  # くずが多ければ、回収業者は全力で数える
    capacity = EntryExit._capacity(island, ctx)
    assert capacity[IRON] == sum(fac.outputs_of(defs, y)[IRON] for y in (a, b))
    assert EntryExit._inputs_capped(island, ctx, furnace, capacity, {}, {}, {}) is None


def test_the_standard_plan_counts_a_furnace_by_what_it_made(recycle):
    """標準の計画は、電炉を前のターンに動いた割合の分だけの作り手と見て、動ききっていない電炉が
    あっても製鉄所を建てる妨げにしない（FM-88。くずの集まる量で動くので）。ふつうの製鉄所は
    これまでどおり。"""
    from hakoniwa_core.autoplan import _flows, _underused

    island = _island(recycle)
    island.resources.append("crude_oil")  # 回収業者の燃料を島で作れる
    defs, config = recycle.defs, recycle.config
    furnace = _add(recycle, island, "electric_furnace", 6, 6, owner=OWNER_PRIVATE)
    furnace.operating_rate = fac.FULL
    furnace.status = ""
    whole = _flows(island, defs, config)[0].get("steel", 0)
    assert whole > 0
    furnace.operating_rate = fac.FULL // 4
    furnace.status = stops.TARGET
    assert _flows(island, defs, config)[0].get("steel", 0) == pytest.approx(whole / 4, abs=1)
    assert not _underused(island, defs, config, "steel_mill", "default")
    mill = _add(recycle, island, "steel_mill", 8, 6)
    mill.operating_rate = fac.FULL // 4
    mill.status = stops.TARGET
    assert _underused(island, defs, config, "steel_mill", "default")
