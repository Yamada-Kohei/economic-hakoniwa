"""国営の施設は、市場で買いきれなかった原料を国の倉庫から使う（2026-10-31。公開の世界で、石炭の出ない
国の国営の火力発電所が倉庫の石炭を使えず、建国の数ターン後に電力が全く足りなくなった）。"""

from __future__ import annotations

import pytest

from hakoniwa_core import stock
from hakoniwa_core.founding import found_island
from hakoniwa_core.state import OWNER_PRIVATE, OWNER_STATE, Facility, WorldState
from tests.core.test_founding import game as game  # noqa: F401  （試験の部品を使い回す）
from tests.core.test_founding import plan_for


def _run(game, economy, turns=6, release=True):
    plan = plan_for(game, economy=economy, resources=["iron_ore"])  # 石炭の出ない国
    world = WorldState(
        turn=0, seed=1, islands={1: found_island(game.defs, game.config, plan, 1, 3, 4)}
    )
    island = world.islands[1]
    island.policy.warehouse_release = release
    before = stock.total(island.warehouse, "coal")
    shortage, gaps = [], []
    island_ = world.islands[1]
    island_.ext["_coal_bought"] = 0
    for _ in range(turns):
        game.engine.run_turn(world)
        island_.ext["_coal_bought"] += island_.stats.get("volume.coal", 0)
        # 発電が足りずに届かなかった割合だけを見る（値段が上がって家庭が控えた分は入れない。LB-47）
        shortage.append(world.islands[1].stats.get("power.short_supply", 0))
        gaps.append(abs(world.islands[1].stats.get("gdp.gap", 0)))
    # 倉庫から渡した分も、GDP の生産の側と支出の側が合う
    assert max(gaps) < 0.001
    return world.islands[1], before, shortage


def test_state_power_plant_burns_the_warehouse_coal(game):
    island, before, shortage = _run(game, "mixed", turns=10, release=False)
    plant = next(f for f in island.facilities if f.kind == "thermal_power_plant")
    assert plant.owner == OWNER_STATE
    # 倉庫の石炭を使ったか、市場で石炭を買えた（片側の気配 W-290 が入ると、買いの指値が値段に映り、
    # 海外の商人の石炭が市場で買えるようになる）
    assert stock.total(island.warehouse, "coal") < before or island.ext["_coal_bought"] > 0
    assert max(shortage[1:]) == 0  # 初めのターン（動き出し）の後は電力が足りる


def test_private_power_plant_does_not_take_from_the_warehouse(game):
    """民営の発電所は倉庫から直に使わない（備蓄の放出の決まりを止めると、倉庫の石炭は減らない）。"""
    island, before, _ = _run(game, "market", turns=10, release=False)
    plant = next(f for f in island.facilities if f.kind == "thermal_power_plant")
    assert plant.owner == OWNER_PRIVATE
    assert stock.total(island.warehouse, "coal") == before


def test_private_power_plant_buys_the_released_coal(game):
    """市場経済の島の民営の発電所は、建国のときに燃料を数ターン分持ち、切れたら備蓄の放出の決まりで
    国の倉庫の石炭を市場で買う。"""
    island, before, shortage = _run(game, "market", turns=12)
    assert stock.total(island.warehouse, "coal") < before or island.ext["_coal_bought"] > 0
    # 放出は前のターンに買えなかった施設を見て始める（MK-39）ので、建国の石炭が尽きるころに
    # 少し足りなくなることがある（1 ターン目に電気が全部売れて、石炭を早く使い切ると起きる）。
    # その後も燃料は切れない（新しい工場が動き出した月に、発電が遅れることはある）。足りない分は、
    # 全部のターンを合わせて 1 ターンの電力の 1 割まで
    assert sum(shortage[1:]) < 0.1
    plant = next(f for f in island.facilities if f.kind == "thermal_power_plant")
    assert stock.total(plant.stock, "coal") > 0
    if stock.total(island.warehouse, "coal") < before:  # 倉庫から出したなら、放出の決まりで
        assert any(e.kind == "warehouse_released" for e in island.log) or island.economy.ext.get(
            "warehouse_released"
        )


def test_warehouse_keeps_building_materials_and_the_grain_reserve(game):
    """工事の資材（木材・鋼鉄など）と国の穀物の備蓄は、国営の工場の原料に回さない。"""
    from hakoniwa_core.economy import reserve
    from hakoniwa_core.modules.market import Market
    from tests.core.test_recession_round1 import context

    plan = plan_for(game, economy="planned", resources=["iron_ore"])
    island = found_island(game.defs, game.config, plan, 1, 3, 4)
    for f in island.facilities:  # 原料の手元をなくす（どの工場も倉庫から取りたくなる）
        f.stock.clear()
    held = {g: stock.total(island.warehouse, g) for g in island.warehouse}
    Market()._supply_facilities_from_warehouse(island, context(game))
    after = {g: stock.total(island.warehouse, g) for g in held}
    assert after["coal"] < held["coal"]  # 発電所の燃料は使う
    for good in ("wood", "steel", "machinery", "building_materials"):
        assert after[good] == held[good], good
    target = reserve.target(island, game.defs, game.config)
    assert after["grain"] >= min(held["grain"], target)


# --- MK-64（W-420）: 軍の施設と現場だけが工事に使う財は、国の工事が使う分だけを残す ---


def _planned(game, good, amount):
    """計画経済の島（施設は全部国営）で、施設の手元と倉庫を空にし、倉庫に good だけを入れる。"""
    plan = plan_for(game, economy="planned", resources=["iron_ore"])
    island = found_island(game.defs, game.config, plan, 1, 3, 4)
    for f in island.facilities:
        f.stock.clear()
    island.warehouse.clear()
    stock.add(island.warehouse, good, amount, 0, game.defs.goods)
    island.economy.prices.setdefault(good, 1000)
    return island


def _given(game, island, kind, recipe, good):
    """市場の後に倉庫から渡す所を 1 回だけ動かし、(要る量, 施設の手元の量) を返す。"""
    from hakoniwa_core.modules.market import Market
    from tests.core.test_recession_round1 import context

    plant = next(f for f in island.facilities if f.kind == kind)
    assert plant.owner == OWNER_STATE and plant.built
    plant.recipe = recipe
    ctx = context(game)
    need = dict(Market()._input_needs(ctx, plant, "power"))[good]
    Market()._supply_facilities_from_warehouse(island, ctx)
    return need, stock.total(plant.stock, good)


def _switch(monkeypatch, game, on):
    monkeypatch.setitem(game.config.get("market"), "works_keep_needed", on)


@pytest.mark.parametrize("on", [False, True])
@pytest.mark.parametrize(
    ("kind", "recipe", "good"),
    [
        ("thermal_power_plant", "fuel", "fuel"),
        ("consumer_goods_factory", "automated", "electronics"),
    ],
)
def test_state_plants_use_the_warehouse_fuel_and_electronics(
    game, monkeypatch, kind, recipe, good, on
):
    """森の伐採と埋め立ての現場だけが工事に使う燃料と、軍の施設だけが使う電子機器は、入なら国営の
    施設の原料に渡る。切なら前と同じで渡らない。"""
    _switch(monkeypatch, game, on)
    island = _planned(game, good, 5_000_000)
    need, held = _given(game, island, kind, recipe, good)
    assert need > 0 and held == (need if on else 0)


def test_the_warehouse_keeps_what_state_works_still_need(game, monkeypatch):
    """工事中の現場がこれから使う燃料と、命令の列で待っている伐採の燃料は、発電所に渡さずに残す。"""
    from hakoniwa_core.state import ORDER_PENDING, OrderState

    _switch(monkeypatch, game, True)
    clearing = game.config.get("clearing.facility")
    fuel = game.defs.facilities[clearing]["construction"]["materials"]["fuel"]
    island = _planned(game, "fuel", 2 * fuel + 1000)
    site = Facility(id=island.next_facility_id(), kind=clearing, x=0, y=0, owner=OWNER_STATE)
    island.facilities.append(site)
    waiting = OrderState(id=1, seq=1, kind="clear_forest", payload={"x": 1, "y": 0})
    island.orders.append(waiting)
    assert waiting.status == ORDER_PENDING
    need, held = _given(game, island, "thermal_power_plant", "fuel", "fuel")
    assert need > 1000 and held == 1000  # 現場の分と待っている命令の分を除いた残りだけ
    assert stock.total(island.warehouse, "fuel") == 2 * fuel


def test_queued_materials_count_hidden_works_and_skip_done_orders(game):
    """命令の列の工事の資材: 地下に造る工事は資材の増える分も数え、済んだ命令は数えない。"""
    from hakoniwa_core.modules import construction
    from hakoniwa_core.state import ORDER_DONE, OrderState

    plan = plan_for(game, economy="planned", resources=["iron_ore"])
    island = found_island(game.defs, game.config, plan, 1, 3, 4)
    base = game.defs.facilities["missile_base"]
    payload = {"facility": "missile_base", "x": 1, "y": 1}
    island.orders = [
        OrderState(id=1, seq=1, kind="build", payload=payload),
        OrderState(id=2, seq=2, kind="build", payload={**payload, "hidden": True}),
        OrderState(id=3, seq=3, kind="build", payload=payload, status=ORDER_DONE),
        OrderState(id=4, seq=4, kind="set_tax", payload={}),
        OrderState(id=5, seq=5, kind="explore", payload={"x": 1, "y": 1, "good": "coal"}),
    ]
    needed = construction.queued_materials(island, game.defs, game.config)
    each = base["construction"]["materials"]["electronics"]
    assert needed["electronics"] == each * (1 + base["hide"]["materials_factor"])
    team = game.defs.facilities[game.config.get("explore.facility")]["construction"]["materials"]
    assert team and needed["wood"] == team["wood"]


@pytest.mark.parametrize("on", [False, True])
def test_ordinary_materials_stay_whole(game, monkeypatch, on):
    """ふだんの工事の資材（木材・鋼鉄・機械・建材）は、入でも丸ごと残す。"""
    from hakoniwa_core.modules.market import Market

    _switch(monkeypatch, game, on)
    kept = Market._construction_goods(game.defs, game.config)
    assert {"wood", "steel", "machinery", "building_materials", "stone"} <= kept
    assert kept.isdisjoint({"fuel", "electronics"}) is on


def _oil_plant_without_fuel(game):
    """民営の石油火力が燃料を買えず、命令の列に森の伐採が待っている市場経済の島。国の倉庫は空。
    (島, 伐採の工事が使う燃料の量) を返す。"""
    from hakoniwa_core.state import OrderState

    clearing = game.config.get("clearing.facility")
    fuel = game.defs.facilities[clearing]["construction"]["materials"]["fuel"]
    plan = plan_for(game, economy="market", resources=["iron_ore"])
    island = found_island(game.defs, game.config, plan, 1, 3, 4)
    island.facilities = [f for f in island.facilities if f.kind != "refinery"]
    plant = next(f for f in island.facilities if f.kind == "thermal_power_plant")
    plant.recipe = "fuel"
    plant.stock.clear()
    plant.economy["short"] = {"fuel": 1000}
    island.warehouse.clear()
    island.economy.prices.setdefault("fuel", 1000)
    island.orders.append(OrderState(id=1, seq=1, kind="clear_forest", payload={"x": 1, "y": 0}))
    return island, fuel


@pytest.mark.parametrize("on", [False, True])
def test_the_release_rule_offers_fuel_the_works_do_not_need(game, monkeypatch, on):
    """民営の発電所が燃料を買えなければ、入なら放出の決まりが、工事の分を残して売りに出す。"""
    from hakoniwa_core.modules.market import Market
    from tests.core.test_recession_round1 import context

    _switch(monkeypatch, game, on)
    island, fuel = _oil_plant_without_fuel(game)
    stock.add(island.warehouse, "fuel", fuel + 1000, 0, game.defs.goods)
    offered = {}

    def sell(good, qty, price):
        offered[good] = qty
        return object()

    Market()._release_orders(island, context(game), sell, {}, set())
    assert offered == ({"fuel": 1000} if on else {})


@pytest.mark.parametrize(("on_sale", "released"), [(0, 500), (300, 200), (700, 0)])
def test_the_release_rule_counts_what_is_already_on_sale(game, monkeypatch, on_sale, released):
    """契約で「市場に出す」と決めた燃料がもう売りに出ていれば、放出の決まりは、それを引いた残りで国の
    工事の分を残す（ネオンの見直し #10039）。"""
    from hakoniwa_core import trade
    from hakoniwa_core.modules.market import Market
    from tests.core.test_recession_round1 import context

    _switch(monkeypatch, game, True)
    island, fuel = _oil_plant_without_fuel(game)
    stock.add(island.warehouse, "fuel", fuel + 500, 0, game.defs.goods)
    trade.send_to_market(island, "fuel", on_sale)
    books = {}
    Market()._warehouse_orders(island, context(game), books)
    assert sum(o.quantity for o, _ in books["fuel"].sells) == on_sale + released
