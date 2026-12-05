"""NPC ユーザーの電気と燃料の見通しの係（hakoniwa_core/npc/power.py。2026-12-05）。

試験の世界は test_finance の 3 島（島 2 は石炭を持たない）を、標準の計画で 40 ターン回した物。"""

from __future__ import annotations

import copy

from hakoniwa_core import npc
from hakoniwa_core.npc import power
from hakoniwa_core.npc.calendar import Calendar
from hakoniwa_core.npc.mind import Context
from hakoniwa_core.npc.personas import AUTOPLAN_REASON
from hakoniwa_core.state import ORDER_PENDING
from hakoniwa_core.state.serialize import world_to_dict
from hakoniwa_core.trade import island_state
from hakoniwa_core.trade import tenders as trade_tenders
from tests.core.test_finance import game as game  # noqa: F401  （試験の部品を使い回す）
from tests.core.test_finance import warmed as warmed  # noqa: F401

NO_COAL = 2  # 試験の世界で石炭を持たない島


def _steam(world, ids):
    for i in ids:
        world.islands[i].ext[npc.MEMORY_KEY] = {
            "version": npc.MEMORY_VERSION,
            "persona": npc.STEAM,
        }


def _clear_pending(island):
    island.orders = [o for o in island.orders if o.status != ORDER_PENDING]


def _bloc_sells(island, goods, prices=None):
    """島が加盟国 2 つの貿易圏に入っていて、前のターンにその圏の市場に goods の売りがあった形。"""
    island_state(island)["blocs"] = {
        "1": {
            "members": 2,
            "currency": island.id,
            "supply": sorted(goods),
            "prices": dict(prices or {}),
        }
    }


def _ctx(game, world, ids, turn):  # noqa: F811
    memory = {i: {"version": npc.MEMORY_VERSION, "persona": npc.STEAM} for i in ids}
    return Context(world, game.defs, game.config, Calendar(turn), frozenset(ids), memory)


def test_forecast_uses_the_median_growth_after_two_years():
    assert power.forecast({}, 0, 1000) == 1000
    # 1 年分の伸びだけでは伸ばさない（建国の 1 年目は施設が一度に建つ）
    assert power.forecast({"0": 500}, 1, 1000) == 1000
    # 伸び 10%・10%・100% の中央値 10% で 5 年
    hist = {"0": 1000, "1": 1100, "2": 1210}
    assert power.forecast(hist, 3, 2420) == round(2420 * 1.1**5)
    # 縮んでいれば今のまま（0 を下回らない）
    assert power.forecast({"0": 2000, "1": 1500}, 2, 1000) == 1000


def test_steam_plans_leave_the_world_unchanged_and_repeat(game, warmed):  # noqa: F811
    world = copy.deepcopy(warmed)
    ids = sorted(world.islands)
    _steam(world, ids)
    before = world_to_dict(world)
    a = npc.plan_world(world, ids, game.defs, game.config, turn=49)
    assert world_to_dict(world) == before
    b = npc.plan_world(copy.deepcopy(world), ids, game.defs, game.config, turn=49)
    assert {i: (p.orders, p.memory) for i, p in a.items()} == {
        i: (p.orders, p.memory) for i, p in b.items()
    }
    for p in a.values():
        assert len(p.reasons) == len(p.orders)
        assert "power" in p.memory and p.memory["power"]["plan"]["year"] == Calendar(49).year


def test_plants_count_fuel_by_where_it_comes_from(game, warmed):  # noqa: F811
    world = copy.deepcopy(warmed)
    island = world.islands[NO_COAL]
    coal_plants = [
        f for f in island.facilities if f.kind == "thermal_power_plant" and f.recipe == "default"
    ]
    assert coal_plants and "coal" not in island.resources
    _bloc_sells(island, set())
    counted = [p for p in power.plants(world, island, game.defs, game.config) if p.fuel == "coal"]
    assert counted and all(p.source == "none" and p.output == 0 for p in counted)
    _bloc_sells(island, {"coal"})
    counted = [p for p in power.plants(world, island, game.defs, game.config) if p.fuel == "coal"]
    assert all(p.source == "market" and p.output > 0 for p in counted)


def test_fuel_from_the_bloc_is_secured_by_a_long_tender(game, warmed):  # noqa: F811
    world = copy.deepcopy(warmed)
    island = world.islands[NO_COAL]
    _clear_pending(island)
    _bloc_sells(island, {"coal"}, {"coal": 1234})
    island.economy.prices["coal"] = 0  # 島の市場に値段が無ければ、圏の市場の値段
    ctx = _ctx(game, world, [NO_COAL], 49)  # 年の方針の月
    proposals = power.ministry(ctx)[NO_COAL]
    tenders = [p for p in proposals if p.kind == "open_tender"]
    assert len(tenders) == 1
    t = tenders[0]
    uses = sum(
        p.fuel_use
        for p in power.plants(world, island, game.defs, game.config)
        if p.source == "market" and p.fuel == "coal"
    )
    # 建った火力の分と、今年の計画に入れた石炭の火力の分（この月に着工した分も含む）
    assert t.payload["good"] == "coal"
    assert t.payload["quantity"] * 1000 >= uses > 0
    assert t.payload["quantity"] * 1000 == ctx.memory[NO_COAL]["power"]["tenders"]["coal"]["qty"]
    assert t.payload["cap"] == 1234
    assert t.payload["turns"] == power.HORIZON_YEARS * 12
    assert t.reason and t.ministry == power.NAME
    assert ctx.memory[NO_COAL]["power"]["tenders"]["coal"]["turn"] == 49
    # 出した入札が開いている間と、同じ年のうちは出し直さない
    trade_tenders.tenders(world).append(
        {"id": 1, "buyer": NO_COAL, "good": "coal", "state": trade_tenders.OPEN}
    )
    again = power.ministry(_ctx(game, world, [NO_COAL], 61)).get(NO_COAL, [])
    assert not [p for p in again if p.kind == "open_tender"]


def test_coal_is_explored_when_power_leans_on_imports(game, warmed):  # noqa: F811
    world = copy.deepcopy(warmed)
    island = world.islands[NO_COAL]
    _clear_pending(island)
    _bloc_sells(island, {"coal"}, {"coal": 1000})
    island.resources = [g for g in island.resources if g != "copper_ore"]  # 探せる余地を空ける
    proposals = power.ministry(_ctx(game, world, [NO_COAL], 49))[NO_COAL]
    explore = [p for p in proposals if p.kind == "explore"]
    assert len(explore) == 1 and explore[0].payload["resource"] == "coal"
    tile = island.tile(explore[0].payload["x"], explore[0].payload["y"])
    assert tile.terrain in {"plain", "mountain"}


def test_short_power_starts_a_plant_and_the_standard_plan_does_not_double_it(
    game,
    warmed,  # noqa: F811
):
    world = copy.deepcopy(warmed)
    ids = sorted(world.islands)
    for i in ids:
        _clear_pending(world.islands[i])
    # 島 1 の要る量を大きく見せる: 去年までの記録で伸びが毎年 2 倍
    now = power.demand_now(world.islands[1], game.defs, game.config)
    year = Calendar(49).year
    _steam(world, ids)
    world.islands[1].ext[npc.MEMORY_KEY]["power"] = {
        "demand": {str(year - 2): now // 4, str(year - 1): now // 2}
    }
    plans = npc.plan_world(world, ids, game.defs, game.config, turn=49)
    plan1 = plans[1]
    ours = [
        (k, p)
        for (k, p), r in zip(plan1.orders, plan1.reasons, strict=True)
        if r != AUTOPLAN_REASON and k == "build"
    ]
    assert ours, plan1.reasons
    kinds = {"thermal_power_plant", "hydro_power_plant"}
    assert ours[0][1]["facility"] in kinds
    builds = [p for k, p in plan1.orders if k == "build" and p["facility"] in kinds]
    assert len(builds) == 1  # 標準の計画の発電所の着工は同じ月に重ねない
    memory = plan1.memory["power"]
    assert memory["building_turn"] == 49
    assert memory["plan"]["target"] > memory["plan"]["have"]


def test_nothing_is_added_while_orders_wait(game, warmed):  # noqa: F811
    world = copy.deepcopy(warmed)
    island = world.islands[NO_COAL]
    from hakoniwa_core.state import OrderState

    island.orders.append(OrderState(id=999, seq=999, kind="set_taxes", payload={}))
    assert power.ministry(_ctx(game, world, [NO_COAL], 49)) == {}


def _fuel_not_arriving(island, game):  # noqa: F811
    """島の石炭の火力に「燃料の残りが少ない」の知らせ（UI-87）が出ている形。"""
    from hakoniwa_core.economy import power_fuel_notice

    for f in island.facilities:
        if f.kind == "thermal_power_plant" and f.recipe == "default" and f.built:
            f.economy[power_fuel_notice.NOTICES] = {
                "active": [{"kind": power_fuel_notice.LOW, "args": {"good": "coal"}}]
            }


def test_imports_that_stop_arriving_are_not_counted_and_replanned_at_once(
    game,
    warmed,  # noqa: F811
):
    """複数の島が同じ圏の石炭を当てにしていて、同時に届かなくなった場面（Codex の意見 ②）。前の
    月の圏の売りがあっても、届いていない火力は数えず、年を待たずに見直し、その石炭に頼る火力は
    もう建てない。"""
    world = copy.deepcopy(warmed)
    ids = [1, NO_COAL]
    for i in ids:
        island = world.islands[i]
        _clear_pending(island)
        island.resources = [g for g in island.resources if g not in ("coal", "copper_ore")]
        _bloc_sells(island, {"coal"}, {"coal": 1000})
        _fuel_not_arriving(island, game)
    ctx = _ctx(game, world, ids, 50)  # 年の方針の月ではない
    for i in ids:
        ctx.memory[i]["power"] = {"plan": {"year": 4, "turn": 49, "builds": [], "have": 0}}
    out = power.ministry(ctx)
    for i in ids:
        island = world.islands[i]
        counted = [
            p for p in power.plants(world, island, game.defs, game.config) if p.fuel == "coal"
        ]
        assert counted and all(p.source == "short" and p.output == 0 for p in counted)
        assert not [
            o
            for o in power.options(world, island, game.defs, game.config)
            if o.fuel == "coal" and o.source == "market"
        ]
        plan = ctx.memory[i]["power"]["plan"]
        assert plan["turn"] == 50  # 年を待たずに立て直した
        assert all(r != "thermal_power_plant" or rec != "default" for r, rec in plan["builds"])
        reasons = [p.reason for p in out.get(i, [])]
        assert any("燃料が届かない" in r for r in reasons), reasons


def test_fuel_that_arrives_keeps_counting(game, warmed):  # noqa: F811
    world = copy.deepcopy(warmed)
    island = world.islands[NO_COAL]
    _bloc_sells(island, {"coal"})
    for f in island.facilities:
        if f.kind == "thermal_power_plant":
            f.status = ""
            f.economy.pop("fuel_notices", None)
    counted = [p for p in power.plants(world, island, game.defs, game.config) if p.fuel == "coal"]
    assert counted and all(p.source == "market" for p in counted)


def test_each_fuel_is_tendered_at_most_once_a_year(game, warmed):  # noqa: F811
    """燃料が届かずに毎月見直す間も、石炭と石油燃料を交互に毎月入札しない（npc-power2-1205 で
    1 つの島が 40 年に 57 回出し、行政力を使って標準の計画の命令を遅らせた）。"""
    world = copy.deepcopy(warmed)
    island = world.islands[NO_COAL]
    _bloc_sells(island, {"coal", "fuel"}, {"coal": 1000, "fuel": 2000})
    memory = {"tenders": {}}
    plan = {"builds": [["thermal_power_plant", "fuel"]]}
    counted = power.plants(world, island, game.defs, game.config)
    opened = []
    for turn in range(49, 49 + 12):
        for p in power._secure_fuel(
            world, island, game.defs, game.config, turn, counted, plan, memory, "x"
        ):
            opened.append((turn, p.payload["good"]))
    goods = [g for _, g in opened]
    assert sorted(goods) == sorted(set(goods))  # 燃料ごとに 1 年に 1 回まで
    assert len({t for t, _ in opened}) == len(opened)  # 1 か月に 1 つまで
