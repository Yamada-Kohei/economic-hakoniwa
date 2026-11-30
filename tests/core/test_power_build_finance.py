"""発電所の建て増し資金が足りないときの記録と利益の留保（W-271）。"""

from __future__ import annotations

from copy import deepcopy

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger
from hakoniwa_core.economy import OWNERS, POWER_INVEST_SHORT, companies, household
from hakoniwa_core.game import load_game
from hakoniwa_core.modules.companies import FirmsFunds
from hakoniwa_core.modules.firms import EntryExit
from hakoniwa_core.modules.market import MISSED
from hakoniwa_core.state import ACCOUNTING_SELF, OWNER_PRIVATE
from tests.core.test_finance import books_ok, context, open_books
from tests.core.test_rules import add, home, make_island, run, with_economy


@pytest.fixture
def prospect():
    game = load_game()
    island = make_island(game, terrain={(4, 5): "mountain"})
    island.regime["economy"] = "market"
    home(game, island, 6, 6, 30000, level="city")
    plant = add(
        island, "thermal_power_plant", 5, 6, owner=OWNER_PRIVATE, accounting=ACCOUNTING_SELF
    )
    add(island, "mine", 4, 5, recipe="coal")
    with_economy(game, island, groundwork=True)
    world = run(game, island, ["employment"])
    island.tile(6, 6).ext["employed"] -= 1000  # 建て増しに雇える人手
    number = companies.new_firm(island, OWNER_PRIVATE, world.turn)
    companies.join(island, plant, number)
    materials = game.defs.facilities[plant.kind]["construction"]["materials"]
    island.economy.finance["supply"] = {g: [q] for g, q in materials.items()}
    island.economy.prices["electricity"] *= 60  # 採算と返済の審査は通る場面
    island.economy.price_history["electricity"] = [island.economy.prices["electricity"]]
    plant.economy[MISSED] = [1000] * game.config.get("firms.invest_turns")
    return game, world, island, plant, number


def test_shortfall_is_recorded_and_reduces_next_dividend(prospect, monkeypatch):
    game, world, island, plant, number = prospect
    monkeypatch.setitem(game.config.get("firms"), "power_build", True)
    owners = household(OWNERS)
    ledger.pay(island, owners, ledger.GOV, ledger.money(island, owners), "dividend")
    open_books(island)
    ctx = context(game, world)
    EntryExit()._invest(island, ctx)
    block = island.economy.finance["entry_block"]
    assert block["reason"] == "owners_short"
    assert island.stats["firms.power_entry_block.owners_short"] == 1
    short = block["args"]["need"] - block["args"]["have"]
    assert plant.economy[POWER_INVEST_SHORT] == short > 0
    assert not island.journal

    firm = companies.entity(number)
    ledger.pay(island, ledger.GOV, firm, 10**7, "subsidy")
    profits = {plant.id: {"profit": 10**7}}
    off = deepcopy(island)
    with monkeypatch.context() as disabled:
        disabled.setitem(game.config.get("firms"), "power_build", False)
        FirmsFunds()._run_firm(off, ctx, number, companies.record(off, number), profits)
    rec = companies.record(island, number)
    FirmsFunds()._run_firm(island, ctx, number, rec, profits)
    paid = companies.record(off, number)["dividend"]
    assert paid > 0
    assert island.stats["firms.invest_retained"] == min(paid, short)
    assert ledger.money(island, firm) - ledger.money(off, firm) == paid - rec["dividend"]
    books_ok(game, island)


@pytest.mark.parametrize(("enabled", "economy"), [(False, "market"), (True, "mixed")])
def test_existing_signal_cannot_expand_when_disabled_or_prohibited(prospect, enabled, economy):
    game, world, island, plant, _ = prospect
    game.config.get("firms")["power_build"] = enabled
    island.regime["economy"] = economy
    open_books(island)
    EntryExit()._invest(island, context(game, world))
    assert not fac.pending_expansions(island, plant)
    assert "firms.power_invested" not in island.stats
    assert not island.journal
