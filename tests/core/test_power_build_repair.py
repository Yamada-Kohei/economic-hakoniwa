"""W-271 の民営発電所の修理資材の注文。"""

from dataclasses import replace

import pytest

from hakoniwa_core import ledger
from hakoniwa_core.economy import equipment, facility_entity
from hakoniwa_core.modules.market import REPAIR, Market
from hakoniwa_core.state import ACCOUNTING_SELF, OWNER_PRIVATE
from tests.core.test_recession_round1 import context
from tests.core.test_rules import add, make_island, with_economy
from tests.core.test_rules import game as game  # noqa: F401


@pytest.mark.parametrize("enabled", [False, True])
def test_power_repairs_order_available_materials_when_steel_is_missing(game, enabled):
    island = make_island(game)
    island.regime["economy"] = "market"
    plant = add(
        island, "thermal_power_plant", 6, 5, owner=OWNER_PRIVATE, accounting=ACCOUNTING_SELF
    )
    with_economy(game, island)
    cfg = game.config
    config = replace(cfg, raw={**cfg.raw, "firms": {**cfg.raw["firms"], "power_build": enabled}})
    ctx = replace(context(game), config=config)
    power = config.get("power.good")
    island.economy.prices[power] *= 10
    island.economy.price_history[power] = [island.economy.prices[power]]
    kit = equipment.kit_of(game.defs, plant)
    plant.economy[equipment.EQUIPMENT] = {good: qty // 2 for good, qty in kit.items()}
    plant.economy[equipment.CONDITION] = 500
    ledger.create(island, ledger.GOV, ledger.TREASURY, ledger.CB, 10**9, "test")
    ledger.pay(island, ledger.GOV, facility_entity(plant.id), 10**9, "test")

    needed = equipment.wants(game.defs, config, plant)
    offered = {good: qty for good, qty in needed.items() if good != "steel"}
    books = {}
    Market()._repair_orders(island, ctx, books, {}, offered, {})

    ordered = {
        good: order.quantity
        for good, book in books.items()
        for order, party in book.buys
        if party.kind == REPAIR and party.facility is plant
    }
    assert offered
    assert ordered == (offered if enabled else {})
    assert island.scratch["wanted"]["steel"] == needed["steel"]
