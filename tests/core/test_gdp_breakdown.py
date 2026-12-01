"""GDP の内訳が帳簿の項目と、記録の段で残す合計に合うことを確かめる。"""

from __future__ import annotations

import pytest

from hakoniwa_core.economy import books
from hakoniwa_core.game import Game, load_game
from hakoniwa_core.state import Facility, IslandState
from hakoniwa_core.state.generate import generate_world


@pytest.fixture(scope="module")
def game() -> Game:
    return load_game()


def test_gdp_parts_keep_signed_values_and_existing_totals(game: Game) -> None:
    kinds = (
        "farm",
        "mine",
        "building_materials_plant",
        "hydro_power_plant",
        "contractor",
        "shop",
        "transport",
        "trading",
        "exploration_team",
        "bank",
    )
    island = IslandState(1, "試験島", 0, 0, 0, [])
    island.facilities = [Facility(i, kind, 0, 0) for i, kind in enumerate(kinds, start=1)]
    for facility, sales in {1: 36, 2: 30, 3: 40, 5: 23, 6: 35, 7: 3, 8: 6, 9: 7}.items():
        books.add(island, facility, books.SALES, sales)
    books.add(island, 1, books.PURCHASES, 5)
    books.add(island, 1, books.ELECTRICITY, 6)
    books.add(island, 1, books.FREIGHT, 2)
    books.add(island, 3, books.PURCHASES, 12)
    books.add(island, 10, books.INTEREST, 37)
    inventory = {1: 3, 2: -2, 4: -4, 99: -8}  # 在庫だけが動いた施設と、残っていない施設も含む。
    flows = {
        books.HOUSEHOLDS: {"goods": 100, "electricity": 20, "freight": 10, "housing": 18},
        books.CONSTRUCTION: {"materials": 40, "freight": 6, "wages": 11, "contracted": 23},
        books.WAREHOUSE: {"purchases": 30, "sales": 65},
        books.GOVERNMENT: {"wages": 5, "goods": 8, "freight": 2},
        books.TRADE: {"exports": 90, "imports": 115},
        books.SUBSISTENCE: {"sales": 13},
    }
    for sector, items in flows.items():
        for item, amount in items.items():
            books.add_sector(island, sector, item, amount)

    totals = books.gdp(island, inventory)
    assert totals == (173, 172)
    assert books.gdp(island, inventory, defs=game.defs) == totals
    assert island.stats == {
        "gdp.prod.agriculture": 26,
        "gdp.prod.mining": 28,
        "gdp.prod.manufacturing": 28,
        "gdp.prod.power": -4,
        "gdp.prod.construction": 34,
        "gdp.prod.services": 35,
        "gdp.prod.transport_trade": 9,
        "gdp.prod.government": 12,
        "gdp.prod.household_production": 13,
        "gdp.prod.other": -8,
        "gdp.spend.households": 130,
        "gdp.spend.government": 15,
        "gdp.spend.housing": 18,
        "gdp.spend.construction": 80,
        "gdp.spend.inventory": -11,
        "gdp.spend.warehouse": -35,
        "gdp.spend.exports": 90,
        "gdp.spend.imports": -115,
    }


def test_recorded_gdp_parts_sum_to_each_total(game: Game) -> None:
    world = generate_world(1, 2, game.config, game.defs)
    for _ in range(2):
        game.engine.run_turn(world)
        for island in world.islands.values():
            stats = island.stats
            for prefix, total, number in (
                ("gdp.prod.", "gdp", 10),
                ("gdp.spend.", "gdp.spending", 8),
            ):
                parts = [amount for key, amount in stats.items() if key.startswith(prefix)]
                assert len(parts) == number
                assert sum(parts) == stats[total]
