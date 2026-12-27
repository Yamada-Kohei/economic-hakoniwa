"""設計書 18 の段 1: 荷の重さ × 道のりで数える運賃（game.yaml の freight.weight。既定は入）。

- 切にすると、率が 1 つの整数のまま（財ごとの率も、拠点の港も、家計の財ごとの率の記録もない）
- 入なら、1 トンを 1 マス運ぶ運賃 = 運送業の賃金 ÷（labor_share × load）を、売り手と買い手が半分ずつ
  払う。率は財ごとで、重さのない財は 0、遠い荷は上限で止まる
- 割り増しは上限を掛けた後に掛け、運送業の求人（payroll）と釣り合う
"""

from __future__ import annotations

import copy
from types import SimpleNamespace

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core.economy import entity_of, freight
from hakoniwa_core.economy import plan as planning
from hakoniwa_core.economy.households import food_cost
from hakoniwa_core.economy.prices import (
    input_limit,
    material_limit,
    subsidized_floor,
    unit_floor,
    variable_profit,
)
from hakoniwa_core.game import load_game
from hakoniwa_core.market import auction
from hakoniwa_core.market.auction import Order
from hakoniwa_core.modules import infrastructure, market
from hakoniwa_core.modules.firms import EntryExit
from hakoniwa_core.modules.market import (
    FACILITY,
    OWNERS_FOOD_CAPS,
    FoodMenu,
    Market,
    Party,
    cheaper_hungry_basket,
    gross_cost,
    owners_food_keep,
    upgrade_cap,
)
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.trade import offtake, ports_of, unit_tons
from hakoniwa_core.units import BASIS, QUANTITY_SCALE, money_of, part, to_basis
from tests.core.test_finance import context
from tests.core.test_rules import add, freight_island, home, make_island, run, with_economy
from tests.core.test_trade import run as run_world


@pytest.fixture(scope="module")
def game():
    return load_game()


@pytest.fixture
def on(game):
    assert game.config.get("freight.weight.enabled") is True  # 既定で入
    return game


@pytest.fixture
def off(game, monkeypatch):
    monkeypatch.setitem(game.config.raw["freight"]["weight"], "enabled", False)
    return game


def rate_at(game, island, good, tiles):
    """財 good を tiles マス運ぶ片側の率を、式のとおりに手で出す（1万分の1、四捨五入）。"""
    haul = freight.haul_cost(island, game.config)
    per_unit = haul * unit_tons(game.defs, good) * tiles / 2
    return int(per_unit / island.economy.prices[good] * BASIS + 0.5)


# --- 切 ---------------------------------------------------------------------------------


def test_switching_off_keeps_one_rate(off):
    island, far, plant, near, goods = freight_island(off)
    port = add(island, "port", 13, 5)
    assert (port.x, port.y) not in freight.hubs(island, off.defs, off.config)
    rates, household = freight.compute(island, off.defs, off.config)
    assert not any(isinstance(r, freight.GoodsRate) for r in [*rates.values(), household])
    assert freight.on(rates[far.id], "wood") == freight.on(rates[far.id], "grain") == rates[far.id]
    run(off, island, ["market"])
    assert "household_goods" not in island.economy.freight
    assert freight.last_household(island, "grain") == island.economy.freight["household"]


# --- 率 ---------------------------------------------------------------------------------


def test_rate_is_the_freight_of_the_weight_over_the_price(on):
    """遠くの林業場の木材 10 は 2 マス先の建材工場へ。首都のそばの林業場は、1 マス先の消費財工場へ
    8 と、10 マス先の建材工場へ 2（近い相手から埋める数え方は切と同じ）。"""
    island, far, plant, near, goods = freight_island(on)
    config = on.config
    wage = next(f for f in island.facilities if f.kind == "transport").economy["wage"]
    assert freight.haul_cost(island, config) == wage / (0.6 * config.get("freight.weight.load"))
    rates, _ = freight.compute(island, on.defs, config)
    assert freight.on(rates[far.id], "wood") == rate_at(on, island, "wood", 2)
    assert freight.on(rates[near.id], "wood") == rate_at(on, island, "wood", (8 * 1 + 2 * 10) / 10)
    # 同じ工場でも、重い木材の仕入れと軽くて高い消費財の売りで率が違う
    buys, sells = freight.on(rates[goods.id], "wood"), freight.on(rates[goods.id], "consumer_goods")
    assert buys > 20 * sells
    assert sells < rates[goods.id] < buys  # 1 つの率が要る所は、金額で平均した率
    # 値段が 2 倍なら率は半分で、1 単位の運賃は同じ（運賃は値段でなく重さで決まる）
    island.economy.prices["wood"] *= 2
    again, _ = freight.compute(island, on.defs, config)
    assert freight.on(again[far.id], "wood") == rate_at(on, island, "wood", 2)
    assert abs(2 * freight.on(again[far.id], "wood") - freight.on(rates[far.id], "wood")) <= 1


def test_goods_without_weight_pay_nothing(on):
    """電力・サービス・小売り・自分で動く船は 0（陸でつながらない所でも）。"""
    island, *_ = freight_island(on)
    island.tiles[15 * island.size + 15].terrain = "plain"
    alone = add(island, "lumber_camp", 15, 15)
    rates, household = freight.compute(island, on.defs, on.config)
    for good in ("electricity", "services", "retail", "transport_ship"):
        assert unit_tons(on.defs, good) == 0
        assert freight.on(rates[alone.id], good) == freight.on(household, good) == 0


def test_far_or_cheap_loads_stop_at_the_cap_and_the_surcharge_comes_after(on):
    """拠点にも行けない荷と、値段が運賃に見合わない荷は上限の率。割り増しは上限の後に掛けるので、
    受け取った運賃を割り増しで割り戻す payroll が、上限で止まった荷の分だけ求人を減らさない。"""
    island, far, plant, near, goods = freight_island(on)
    top = 2000
    island.tiles[15 * island.size + 15].terrain = "plain"
    alone = add(island, "lumber_camp", 15, 15)
    island.economy.prices["wood"] = 1  # ただ同然の荷
    rates, household = freight.compute(island, on.defs, on.config)
    assert freight.on(rates[alone.id], "wood") == freight.on(rates[far.id], "wood") == top
    assert freight.on(household, "wood") == top
    island.economy.freight["surcharge"] = 15_000
    raised, raised_household = freight.compute(island, on.defs, on.config)
    assert freight.on(raised[alone.id], "wood") == freight.on(raised[far.id], "wood") == 3000
    assert freight.on(raised_household, "wood") == 3000  # 後から数え足した財にも掛かる
    assert int(raised[goods.id]) == part(int(rates[goods.id]), 15_000)
    island.economy.freight["paid"] = part(1_000_000, 3000)
    crowded = freight.payroll(island, on.config)
    island.economy.freight.update(surcharge=BASIS, paid=part(1_000_000, top))
    assert crowded == freight.payroll(island, on.config)


@pytest.mark.parametrize("price", [0, None])
def test_goods_without_a_price_stop_at_the_cap(on, price):
    """値段が 0 の財と値段の記録がない財は、0 で割らずに上限の率（重さのない財は 0 のまま）。"""
    island, far, plant, near, goods = freight_island(on)
    for good in ("wood", "electricity"):
        if price is None:
            island.economy.prices.pop(good)
        else:
            island.economy.prices[good] = price
    rates, household = freight.compute(island, on.defs, on.config)
    assert freight.on(rates[far.id], "wood") == freight.on(household, "wood") == 2000
    assert freight.on(rates[far.id], "electricity") == freight.on(household, "electricity") == 0


def test_islands_without_a_carrier_or_wages_still_have_a_freight(on):
    """運送業のない島・賃金の記録がない運送業は島の平均賃金、それもなければ初めの賃金で数える。運賃は
    運送業がなくても払われ、市場も地図も止まらない。"""
    island, far, *_ = freight_island(on)
    config, per_wage = on.config, on.config.get("freight.labor_share") * 2.0
    carrier = next(f for f in island.facilities if f.kind == "transport")
    carrier.economy.pop("wage")
    island.economy.average_wage = 700
    assert freight.haul_cost(island, config) == pytest.approx(700 / per_wage)
    island.facilities.remove(carrier)
    assert freight.haul_cost(island, config) == pytest.approx(700 / per_wage)
    assert freight.hub_costs(island, on.defs, config)[(9, 7)] == pytest.approx(6 * 700 / per_wage)
    far.stock["wood"] = [[0, 10_000]]
    run(on, island, ["market"])
    assert island.economy.freight["paid"] > 0
    island.economy.average_wage = 0
    first = config.get("labor.initial_wage")
    assert freight.haul_cost(island, config) == pytest.approx(first / per_wage)


def test_sites_count_their_product_as_a_sale_of_the_chosen_recipe(on):
    """工事中の施設の作る物は、選んだ作り方と建てる大きさ（FM-85）の全力の量の売りとして数える。"""
    island, *_ = freight_island(on)
    site = add(island, "consumer_goods_factory", 6, 8, built=False, recipe="wood")
    calc = freight._Rates(island, on.defs, on.config)
    rate = calc.facility(site)
    assert "consumer_goods" not in rate.goods  # 表にあるのは工事の資材だけ
    # 買い手は住民（(5, 6) まで 3 マス）
    assert freight.on(rate, "consumer_goods") == rate_at(on, island, "consumer_goods", 3)
    recipes = on.defs.facilities[site.kind]["recipes"]
    full = {name: r["outputs"]["consumer_goods"] for name, r in recipes.items()}
    calc._cover = lambda f, good, qty, sell, hub: qty
    for name in sorted(full):
        site.recipe = name
        assert calc._other(site, None, "consumer_goods") == full[name]
    site.ext[fac.PART] = 500
    assert calc._other(site, None, "consumer_goods") == -(-full[site.recipe] // 2)


def test_goods_outside_the_table_are_counted_when_asked(on):
    """売り買いの表にない財: ほかの作り方の産物と原料はその作り方の量で、設備を直す資材は 1 単位を
    一番近い売り手まで、商社に残った荷は売りとして数える。"""
    island, far, plant, near, goods = freight_island(on)
    steel = add(island, "steel_mill", 12, 9)  # 建材工場の隣
    calc = freight._Rates(island, on.defs, on.config)
    rate = calc.facility(plant)
    assert set(rate.goods) == {"wood", "building_materials"}
    assert freight.on(rate, "steel") == rate_at(on, island, "steel", 1)
    assert "steel" in rate.goods  # 1 度数えた財は表に残る
    # 建材工場の石材の作り方の原料（売り手がいないので、首都まで 12 マス）
    assert freight.on(rate, "stone") == rate_at(on, island, "stone", 7 + 5)
    # 商社に残った木材は売り: 一番近い買い手（消費財工場まで 1 マス）まで
    trader = add(island, "farm", 6, 8)
    trader.economy["freight_goods"] = [["steel", QUANTITY_SCALE, False]]
    rate = freight._Rates(island, on.defs, on.config).facility(trader)
    assert freight.on(rate, "steel") == rate_at(on, island, "steel", steel.x - 6 + steel.y - 8)
    assert freight.on(rate, "wood") == rate_at(on, island, "wood", 1)


def test_working_ports_are_hubs(on):
    """動いている港は拠点（建設中・止まっている・占領された港は入れない）。"""
    island, *_ = freight_island(on)
    before = freight.hubs(island, on.defs, on.config)
    port = add(island, "port", 13, 5)
    port.x, port.y = 13, 6
    assert ports_of(island, on.config) == [port]
    assert set(freight.hubs(island, on.defs, on.config)) == {*before, (13, 6)}
    port.ext["occupied"] = {"by": 2}
    assert freight.hubs(island, on.defs, on.config) == before
    port.ext.pop("occupied")
    port.economy["closing"] = {"until": 9}  # 閉鎖の途中
    assert freight.hubs(island, on.defs, on.config) == before
    port.economy.pop("closing")
    port.built = False
    assert freight.hubs(island, on.defs, on.config) == before


def test_islands_without_any_hub(on):
    """首都も大きな町も港もない島: 相手のない荷は上限の率、地図には運賃を出さない。"""
    island, far, plant, near, goods = freight_island(on)
    island.capital_x = island.capital_y = None
    assert island.capital is None and freight.hubs(island, on.defs, on.config) == []
    assert freight.hub_costs(island, on.defs, on.config) == {}
    rates, household = freight.compute(island, on.defs, on.config)
    assert freight.on(rates[far.id], "wood") == rate_at(on, island, "wood", 2)
    assert freight.on(rates[plant.id], "stone") == freight.on(household, "steel") == 2000


def test_household_rates_follow_the_nearest_seller_of_each_good(on):
    """家計の率は財ごと: 住んでいるマスから一番近い売り手まで、売り手がいなければ拠点まで。1 つの率
    として見た時は、前のターンに買った額で平均する。"""
    island, *_ = freight_island(on)
    add(island, "farm", 9, 6)  # 住んでいるマス (5, 6) から 4 マス
    _, rate = freight.compute(island, on.defs, on.config)
    grain = freight.on(rate, "grain")
    assert grain == rate_at(on, island, "grain", 4)
    assert freight.on(rate, "consumer_goods") == rate_at(on, island, "consumer_goods", 2)
    assert freight.on(rate, "steel") == rate_at(on, island, "steel", 1)  # 首都 (5, 5) まで
    island.economy.bought_history = {"grain": [5, 1000], "consumer_goods": [0]}
    _, rate = freight.compute(island, on.defs, on.config)
    assert int(rate) == grain


def test_copying_a_rate_does_not_copy_the_island(on):
    island, far, *_ = freight_island(on)
    rates, _ = freight.compute(island, on.defs, on.config)
    assert copy.deepcopy(rates)[far.id] is rates[far.id]


# --- 率を使う所 -------------------------------------------------------------------------


def test_costs_and_limits_use_the_rate_of_each_good(on):
    """変動費・買ってよい一番高い値段・利益は、原料と産物のそれぞれの率で数える。"""
    island, far, plant, *_ = freight_island(on)
    defs, config, prices = on.defs, on.config, island.economy.prices
    dear = freight.GoodsRate(0, {"wood": 1000, "building_materials": 0})
    sold = freight.GoodsRate(0, {"wood": 0, "building_materials": 1000})
    args = (defs, config, plant, "building_materials", prices, 0)
    free = unit_floor(*args, 0)
    assert unit_floor(*args, sold) == free  # 売る物の運賃は、指値に直す所で足す
    assert unit_floor(*args, dear) == unit_floor(*args, 1000) > free
    wood = (defs, config, plant, "wood", prices, 0)
    assert input_limit(*wood, sold) < input_limit(*wood, 0)
    profit = variable_profit(defs, config, plant, prices, 0, 0)
    recipe = defs.facilities[plant.kind]["recipes"][plant.recipe]
    bill = {g: prices[g] * q // QUANTITY_SCALE for g, q in recipe["inputs"].items()}
    assert variable_profit(defs, config, plant, prices, 0, dear) == profit - bill["wood"] // 10


def test_lowest_ask_counts_each_input_with_its_own_rate(on):
    """売り手が受け入れる一番安い値段（輸出の値段まで島の値段を下げる目安）の費用も、原料は原料の率で
    数える。注文が持つのは売る物の率だけなので、そのまま使うと重い木材に消費財の軽い運賃が掛かる。"""
    island, far, plant, near, goods = freight_island(on)
    ctx = SimpleNamespace(defs=on.defs, config=on.config, turn=1)
    rate = freight.facility_rates(island, on.defs, on.config)[goods.id]
    sold = freight.on(rate, "consumer_goods")
    assert freight.on(rate, "wood") > 20 * sold
    party = Party(FACILITY, "", None, sold, 0, goods)
    order = Order(1000, 10**12)
    args = (island, on.defs, on.config, goods, "consumer_goods", island.economy.prices)
    floor, light = (
        subsidized_floor(*args, goods.economy["wage"], r, ctx.turn) for r in (rate, sold)
    )
    assert floor > light
    ask = market._lowest_ask(ctx, island, order, party, "consumer_goods")
    assert ask == -(-floor * BASIS // (BASIS - sold))


def test_grading_a_farm_counts_the_unsold_harvest_with_the_rate_of_the_crop(on):
    """農場の段階を上げる採算で、市場が引き取れない収穫の売上は、その作物の率の運賃を引いて除く。"""
    island, *_ = freight_island(on)
    farm = add(island, "farm", 9, 6)
    ctx = SimpleNamespace(defs=on.defs, config=on.config, turn=1)
    step = fac.grade_steps(on.defs, "farm")[0]
    upper = fac.regrade(on.defs, "farm", farm.recipe, 1)
    prices = island.economy.prices
    # 平均の率は高いが、どの財の率も 0 の農場は、運賃のかからない農場と同じ
    free = freight.GoodsRate(5000, dict.fromkeys(on.defs.goods, 0))
    entry = EntryExit()
    assert entry._extra_outputs(on.defs, farm, upper, step)
    for room in (None, {}):
        with_rates, plain = (
            entry._grade_return(island, ctx, farm, upper, step, prices, r, room) for r in (free, 0)
        )
        assert with_rates == plain


def test_market_charges_each_side_the_rate_of_the_good(on, monkeypatch):
    """約定のたびに、買い手と売り手がその財の自分の率で払い、合計が運送業の収入になる。"""
    island, far, plant, near, goods = freight_island(on)
    add(island, "farm", 9, 6)
    for f, good in ((far, "wood"), (near, "wood"), (goods, "consumer_goods")):
        f.stock[good] = [[0, 10_000]]
    seen = []
    pairs = Market._pairs

    def spy(island, book, result, routes):
        found = pairs(island, book, result, routes)
        for b, s, qty in found:
            amount = result.price * qty // QUANTITY_SCALE
            seen.append((amount, book.buys[b][1], book.sells[s][1]))
        return found

    monkeypatch.setattr(Market, "_pairs", staticmethod(spy))
    rates, household = freight.compute(island, on.defs, on.config)
    run(on, island, ["market"])
    assert island.economy.freight["paid"] == sum(
        part(amount, party.freight) for amount, *sides in seen for party in sides
    )
    wood, sold = freight.on(rates[goods.id], "wood"), freight.on(rates[goods.id], "consumer_goods")
    assert {buyer.freight for _, buyer, _ in seen if buyer.facility is goods} == {wood}
    assert {seller.freight for _, _, seller in seen if seller.facility is goods} == {sold}
    homes = {b.freight for _, b, s in seen if b.kind == "household" and s.facility is goods}
    assert homes == {freight.on(household, "consumer_goods")}
    # 次のターンの、市場の段より前の見積もりのために、買った財の率を残す
    kept = island.economy.freight["household_goods"]
    assert kept["consumer_goods"] == freight.on(household, "consumer_goods")
    assert freight.last_household(island, "grain") == kept["grain"]
    assert freight.last_household(island, "missile") == island.economy.freight["household"]


def test_world_runs_with_freight_by_weight(on):
    """入のまま標準の計画で数ターン回しても、注文の取り置きが足り（足りなければ段が止まる）、どの島の
    運送業も運賃を受け取る。"""
    world = generate_world(1, 3, on.config, on.defs)
    economies = {i.regime["economy"] for i in world.islands.values()}
    assert economies == {"market", "mixed", "planned"}
    run_world(on, world, 4)
    for island in world.islands.values():
        assert island.economy.freight["revenue"] > 0
        kept = island.economy.freight["household_goods"]
        assert kept["grain"] > kept["consumer_goods"]


def test_switching_on_in_the_middle_of_a_world(off, monkeypatch):
    """切のまま進めた世界を途中で入に替える（公開世界の道）: 初めのターンの市場より前の見積もりは、
    前のターンの家計の率 1 つで数え、市場の段から財ごとの率が残る。"""
    world = generate_world(1, 3, off.config, off.defs)
    run_world(off, world, 2)
    monkeypatch.setitem(off.config.raw["freight"]["weight"], "enabled", True)
    for island in world.islands.values():
        before = island.economy.freight
        assert "household_goods" not in before and before["household"] > 0
        assert freight.last_household(island, "grain") == before["household"]
    run_world(off, world, 1)
    for island in world.islands.values():
        kept = island.economy.freight["household_goods"]
        assert freight.last_household(island, "grain") == kept["grain"] > kept["consumer_goods"]
    run_world(off, world, 1)


def test_contract_delivery_pays_the_rate_of_the_good(on, monkeypatch):
    """引き取り契約（trade/offtake.py。既定は切）の納品の取り置きと精算も、契約の財の率で払う。"""
    monkeypatch.setitem(on.config.raw["trade"]["offtake"], "enabled", True)
    island, *_ = freight_island(on)
    mine = add(island, "mine", 9, 6, recipe="coal")
    trader = add(island, on.config.get("trade.trader_facility"), 6, 8)
    mine.stock["coal"] = [[0, 5000]]
    row = {"id": 1, "trader": trader.id, "maker": mine.id, "good": "coal", "qty": 5000, "start": 0}
    offtake.contracts(island).append(row)
    trader.economy["freight_goods"] = [["steel", 100_000, True]]  # 重い荷で平均の率が動く
    rates = freight.facility_rates(island, on.defs, on.config)
    assert freight.on(rates[trader.id], "coal") != rates[trader.id] > 0
    carrier = next(f for f in island.facilities if f.kind == "transport")
    offtake.deliver(island, on.defs, on.config, 1)
    _, high = auction.band(island.economy.prices["coal"], to_basis(on.config.get("market.band")))
    held = high + part(high, freight.on(rates[trader.id], "coal"))
    assert island.scratch[offtake.HELD] == [(1, 5000, money_of(held, 5000))]
    offtake.settle(island, on.defs, on.config, {}, (entity_of(on.config, carrier), carrier.id))
    (trade,) = island.trades
    assert trade.quantity == 5000 and trade.amount > 0
    assert island.economy.freight["paid"] == sum(
        part(trade.amount, freight.on(rates[f.id], "coal")) for f in (trader, mine)
    )


def test_estimates_before_the_market_use_the_last_rate_of_the_good(on):
    """市場の段より前の見積もり（食費）は、前のターンの家計の率のうちその財の率で。"""
    island = make_island(on)
    home(on, island, 5, 6, 3000)
    add(island, "farm", 9, 6)
    with_economy(on, island)
    freight.keep_household(island, freight.GoodsRate(0, {"grain": 0}))
    free = food_cost(island, on.defs, on.config, 1000)
    freight.keep_household(island, freight.GoodsRate(0, {g: 1000 for g in on.defs.goods}))
    dear = food_cost(island, on.defs, on.config, 1000)
    assert free < dear <= free * 1.1 + 1


def test_public_works_estimate_their_materials_with_the_rate_of_each_good(on, monkeypatch):
    """公共事業が前もって取り置く資材の代金も、前のターンの家計の率のうちその資材の率で。"""
    island, *_ = freight_island(on)
    config, qty = on.config, 5 * QUANTITY_SCALE
    maker = add(island, "steel_mill", 12, 9)
    maker.economy["sales"] = {"steel": [10 * qty, 0, 0], "building_materials": [10 * qty, 0, 0]}
    materials = {"steel": qty, "building_materials": qty}
    works = SimpleNamespace(
        upkeep=lambda ahead: [], build=lambda ahead: [SimpleNamespace(materials=materials)]
    )
    ctx = SimpleNamespace(defs=on.defs, config=config, turn=1)
    rates = {"steel": 100, "building_materials": 700}
    freight.keep_household(island, freight.GoodsRate(9000, dict(rates)))
    width = to_basis(config.get("market.band"))
    costs = {g: money_of(material_limit(island, config, g, width), qty) for g in materials}
    assert infrastructure._material_cost(island, ctx, works, False, {}) == sum(
        cost + part(cost, rates[g]) for g, cost in costs.items()
    )


def test_planned_economies_compare_foods_by_the_price_they_pay(on, monkeypatch):
    """計画経済の島の家計が比べる食料の値段は、実際に払う額（卸の値段 ×（1 + 小売との差 + 運賃））。
    価格の補助が付いた主食の運賃を軽く、取引税の高い食料の運賃を重く見ない。"""
    menus = []

    def spy(**kw):
        menus.append(FoodMenu(**kw))
        return menus[-1]

    monkeypatch.setattr(market, "FoodMenu", spy)
    world = generate_world(1, 3, on.config, on.defs)
    run_world(on, world, 1)
    island = next(i for i in world.islands.values() if i.regime["economy"] == "planned")
    retail = planning.state_of(island)[planning.RETAIL]
    whole = planning.official(island)
    retail["grain"], retail["fish"] = max(1, whole["grain"] // 4), whole["fish"] * 2
    assert planning.is_dual(island)
    taxes = planning.rates(island, on.config, on.defs.goods)
    assert taxes["grain"] < -5000 and taxes["fish"] > 5000
    menus.clear()
    run_world(on, world, 1)
    menu = next(m for m in menus if m.tax["grain"] < -5000)
    for good, value in menu.values.items():
        food = on.defs.goods[good]["food"]
        compared = value * food["nutrition"] * (1 + food.get("quality", 0))
        assert int(compared + 1e-6) == menu.unit[good]
        assert freight.on(menu.rate, good) > 0


def test_households_compare_foods_by_the_delivered_price(on, monkeypatch):
    """家計は食料の献立を、家に届く値段（消費税と運賃込み。払う額と同じ）で比べる。率が 1 つの間は、
    値段のまま比べる（どの食料にも同じ率が掛かるので、比べは同じ）。"""
    menus = []

    def spy(**kw):
        menus.append(FoodMenu(**kw))
        return menus[-1]

    monkeypatch.setattr(market, "FoodMenu", spy)
    island, *_ = freight_island(on)
    island.regime["economy"] = "market"
    tax = island.policy.consumption_tax = 1500
    add(island, "farm", 9, 6)
    flat = copy.deepcopy(island)
    run(on, island, ["market"])
    (by_weight,) = menus
    monkeypatch.setitem(on.config.raw["freight"]["weight"], "enabled", False)
    run(on, flat, ["market"])
    assert freight.on(by_weight.rate, "grain") > 0
    for good, plain in menus[1].values.items():
        rate = tax + freight.on(by_weight.rate, good)
        assert by_weight.values[good] == pytest.approx(plain * (BASIS + rate) / BASIS)


def test_food_within_the_budget_is_counted_with_the_rate_of_each_food():
    """食費に収まる所まで好みの献立へ寄せる時（MK-55）の額も、食料ごとの率で数える。"""
    menu = FoodMenu(
        values={"grain": 100.0, "fish": 200.0},
        nutritions={"grain": 1000, "fish": 1000},
        qualities={},
        unit={"grain": 100, "fish": 200},
        limits={"grain": 110, "fish": 220},
        rate=freight.GoodsRate(1000, {"grain": 3000, "fish": 200}),
        tax={"grain": 0, "fish": 0},
        elasticity=1.0,
    )
    qty = 5 * QUANTITY_SCALE
    liked, cheap = {"grain": qty, "fish": qty}, {"grain": 2 * qty}
    whole = gross_cost(110, qty, 3000, 0) + gross_cost(220, qty, 200, 0)
    assert upgrade_cap(cheap, liked, menu, whole) == 5 * 100 + 5 * 200
    assert upgrade_cap(cheap, liked, menu, whole - 1) < 5 * 100 + 5 * 200
    room = {"grain": 2 * qty, "fish": 2 * qty}
    assert cheaper_hungry_basket(10_000, liked, room, room, menu, whole) == liked
    moved = cheaper_hungry_basket(10_000, liked, room, room, menu, whole - 20)
    assert moved["grain"] > qty > moved["fish"]


def test_owners_keep_the_price_of_food_delivered_to_their_homes(on):
    """電気代の前に残す食べ物の額（LB-50）は、家に届く値段の一番安い食料で数える。"""
    world = generate_world(1, 3, on.config, on.defs)
    run_world(on, world, 2)
    island = next(i for i in world.islands.values() if i.regime["economy"] == "market")
    ctx = context(on, world, "production")
    island.economy.ext.pop(OWNERS_FOOD_CAPS, None)  # 前のターンの取り分で縛らない
    rates = island.economy.freight["household_goods"]
    foods = [g for g, d in on.defs.goods.items() if "food" in d]
    rates.update(dict.fromkeys(foods, 0))
    alone = {}  # その食料だけ運賃がかからない時に残す額
    for good in foods:
        rates.update({g: 0 if g == good else 50_000 for g in foods})
        alone[good] = owners_food_keep(island, ctx)
    first, second = sorted(alone, key=alone.get)[:2]
    rates.update(dict.fromkeys(foods, 0))
    assert owners_food_keep(island, ctx) == alone[first] > 0
    rates[first] = 50_000  # 一番安い食料が遠い
    assert owners_food_keep(island, ctx) == alone[second] > alone[first]


def test_owners_compare_foods_with_the_tax_they_pay(on):
    """その献立も、払う額（値段 ×（1 + 消費税 + 運賃））で比べる: 値段が高くて近い魚と、安くて遠い
    穀物は、消費税が上がると順が入れ替わる（運賃だけで比べると、高くつく方を選ぶ）。"""
    world = generate_world(1, 3, on.config, on.defs)
    run_world(on, world, 2)
    island = next(i for i in world.islands.values() if i.regime["economy"] == "market")
    ctx = context(on, world, "production")
    island.economy.ext.pop(OWNERS_FOOD_CAPS, None)
    rates = island.economy.freight["household_goods"]
    foods = {g: d["food"] for g, d in on.defs.goods.items() if "food" in d}
    near = {"fish": (15_100, 0), "grain": (10_000, 5_200)}  # 栄養あたりの値段と、運賃の率
    for good, food in foods.items():
        price, rates[good] = near.get(good, (1_000_000, 0))
        island.economy.prices[good] = round(price * food["nutrition"])

    def keep(tax, only=None):
        island.policy.consumption_tax = tax
        kept = {g: rates[g] for g in foods}
        rates.update({g: 50_000 for g in foods if only is not None and g != only})
        amount = owners_food_keep(island, ctx)
        rates.update(kept)
        return amount

    assert keep(0) == keep(0, "fish") != keep(0, "grain")
    assert keep(1000) == keep(1000, "grain") != keep(1000, "fish")


def test_map_shows_the_freight_of_a_ton_to_the_nearest_hub(on):
    """重ね表示は率でなく、荷 1 トンを拠点まで運ぶ運賃（両側の合計、割り増しを含む）。"""
    island, *_ = freight_island(on)
    haul = freight.haul_cost(island, on.config)
    costs = freight.hub_costs(island, on.defs, on.config)
    assert costs[(5, 5)] == 0
    assert costs[(9, 7)] == pytest.approx(6 * haul)
    assert (0, 0) not in costs  # 海と、拠点に行けないマスは入らない
    island.economy.freight["surcharge"] = 15_000
    costs = freight.hub_costs(island, on.defs, on.config)
    assert costs[(9, 7)] == pytest.approx(9 * haul)
