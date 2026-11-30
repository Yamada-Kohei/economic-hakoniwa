"""W-271 の建て増しを市場経済の島で、通常のターン進行から確かめる。"""

from __future__ import annotations

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger, stock
from hakoniwa_core.economy import OWNERS, companies, equipment, household, owner_entity
from hakoniwa_core.economy.prices import unit_floor
from hakoniwa_core.state import ACCOUNTING_SELF, OWNER_PRIVATE, OrderState, WorldState
from hakoniwa_core.units import round_money, to_milli
from tests.core.test_rules import add, home, make_island, with_economy
from tests.core.test_rules import game as game  # noqa: F401


def _short_grid(game):
    island = make_island(game)
    island.regime["economy"] = "market"
    for x, y in ((6, 6), (7, 6), (7, 7), (6, 7)):
        home(game, island, x, y, 35_000, level="city")
    plant = add(
        island,
        "thermal_power_plant",
        5,
        6,
        stock={"coal": to_milli(400)},
        owner=OWNER_PRIVATE,
        accounting=ACCOUNTING_SELF,
    )
    # 燃料と資材の売り手。着工すれば、工事はいつもの市場で資材を買って進む。
    for kind, x, y in (
        ("mine", 4, 6),
        ("building_materials_plant", 5, 7),
        ("steel_mill", 6, 5),
        ("machinery_plant", 7, 5),
    ):
        recipes = game.defs.facilities[kind]["recipes"]
        recipe = "coal" if kind == "mine" else next(iter(recipes))
        goods = recipes[recipe]["outputs"]
        add(island, kind, x, y, recipe=recipe, stock=dict.fromkeys(goods, to_milli(500)))
    with_economy(game, island, groundwork=True)
    number = companies.new_firm(island, OWNER_PRIVATE, 0, "power")
    companies.join(island, plant, number)

    condition = 450
    plant.economy[equipment.CONDITION] = condition
    plant.economy[equipment.EQUIPMENT] = {
        good: fac.scale(quantity, condition)
        for good, quantity in equipment.kit_of(game.defs, plant).items()
    }
    prices = island.economy.prices
    power = game.config.get("power.good")
    cost = unit_floor(game.defs, game.config, plant, power, prices, plant.economy["wage"], 0)
    tariff = 6 * cost
    prices[power] = tariff
    island.economy.price_history[power] = [tariff]
    plant.economy["ask"][power] = tariff

    # 高い電気料金で買い注文が途切れないよう、島の家計に貯蓄がある状態から始める。
    people = sum(h["persons"] for h in island.economy.households.values())
    for layer, h in island.economy.households.items():
        if layer != OWNERS:
            savings = 10**9 * h["persons"] // people
            ledger.create(
                island, ledger.GOV, ledger.TREASURY, ledger.CB, savings, "capital_injection"
            )
            ledger.pay(island, ledger.GOV, household(layer), savings, "capital_injection")

    stock.add(island.warehouse, "grain", to_milli(6_400), 0, game.defs.goods)
    island.orders.append(
        OrderState(
            id=1,
            seq=1,
            kind="set_warehouse_standing",
            payload={"good": "grain", "quantity": 400, "kind": "sell", "limit": 0},
        )
    )
    return WorldState(turn=0, seed=1, islands={1: island}), island, plant


@pytest.mark.parametrize("enabled", [False, True])
def test_power_build_expands_a_worn_private_plant_during_a_shortage(game, monkeypatch, enabled):
    settings = game.config.get("firms")
    monkeypatch.setitem(settings, "power_build", enabled)
    # ふつうの参入の枠は閉め、売り逃しを見た建て増しの道を通す。
    monkeypatch.setitem(settings, "entries_per_turn", 0)
    world, island, plant = _short_grid(game)
    company = owner_entity(plant)
    equity = ledger.account(household(OWNERS), ledger.EQUITY, company)
    assert ledger.money(island, company) == 0

    builds = blocked = shortage = 0
    step = round_money(game.config.get("market.target_step") * fac.FULL + 0.5)
    for _ in range(24):
        game.engine.run_turn(world)
        stats = island.stats
        shortage += stats["power.demand"] > stats["power.capacity"] > 0
        blocked += stats.get("firms.power_entry_block.no_signal", 0)
        started = stats.get("firms.power_invested", 0)
        if started:
            builds += started
            assert stats["firms.invested"] >= started
            assert equipment.condition(plant) + step < equipment.level(game.config, plant)
            assert any(j.kind == "capital_injection" and j.debit == equity for j in island.journal)

    assert shortage >= game.config.get("firms.invest_turns")
    if enabled:
        assert blocked > 0
        assert builds == 1
        assert fac.size_of(plant) == 2
    else:
        assert blocked == builds == fac.pending_expansions(island, plant) == 0
        assert fac.size_of(plant) == 1
