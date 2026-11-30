"""民営工場の実績と撤退の判定（W-296）。"""

from __future__ import annotations

import pytest

from hakoniwa_core import ledger, stock
from hakoniwa_core.economy import books, facility_entity
from hakoniwa_core.game import Game, load_game
from hakoniwa_core.modules.accounts import Accounts
from hakoniwa_core.modules.firms import EntryExit
from hakoniwa_core.state import ACCOUNTING_SELF, OWNER_PRIVATE, Facility, WorldState
from tests.core.test_finance import context
from tests.core.test_rules import add, make_island, with_economy

type Factory = tuple[Game, WorldState, Facility]


@pytest.fixture
def factory() -> Factory:
    game = load_game()
    island = make_island(game)
    plant = add(
        island,
        "consumer_goods_factory",
        6,
        6,
        owner=OWNER_PRIVATE,
        accounting=ACCOUNTING_SELF,
        operating_rate=500,
    )
    with_economy(game, island)
    return game, WorldState(turn=0, seed=1, islands={island.id: island}), plant


def settle_month(
    game: Game,
    world: WorldState,
    plant: Facility,
    items: dict[str, int],
    *,
    stocking: bool = False,
) -> int:
    """実際の売買・給与などを記帳し、同じターンの決算と撤退を順に動かす。"""
    island = world.islands[1]
    island.scratch.clear()
    island.books.clear()
    for key, amount in items.items():
        books.add(island, plant.id, key, amount)
    if stocking:
        stock.add(plant.stock, "wood", 1000, world.turn + 1, game.defs.goods)
        books.stock_moved(island, plant.id, "wood", 1000)
    Accounts().run_island(island, context(game, world, "accounts"))
    result = next(b for b in island.books if b.facility == plant.id)
    EntryExit()._exits(island, context(game, world, "entry_exit"))
    world.turn += 1
    return result.items.get(books.PROFIT, 0)


@pytest.mark.parametrize("enabled", [False, True])
def test_profitable_factory_at_negative_market_outlook(
    factory: Factory, monkeypatch: pytest.MonkeyPatch, enabled: bool
) -> None:
    """市場の価格では赤字でも、実際の売上で変動費を賄えている。"""
    game, world, plant = factory
    settings = game.config.get("firms")
    monkeypatch.setitem(settings, "exit_use_actual_margin", enabled)
    world.islands[1].economy.prices["consumer_goods"] = 1
    items = {books.SALES: 500_000, books.PURCHASES: 20_000, books.WAGES: 10_000}

    for month in range(1, settings["exit_loss_turns"] + 1):
        assert settle_month(game, world, plant, items) > 0
        assert plant.economy["loss_streak"] == (0 if enabled else month)
    assert ("closing" in plant.economy) is not enabled


def test_positive_margin_with_financing_cost_and_stocked_inputs(
    factory: Factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """翌月分の原料仕入れと利払いで現金と決算が赤字でも、操業で変動費は賄える。"""
    game, world, plant = factory
    settings = game.config.get("firms")
    monkeypatch.setitem(settings, "exit_use_actual_margin", True)
    world.islands[1].economy.prices.update({"consumer_goods": 1, "wood": 4_000})
    items = {
        books.SALES: 4_000,
        books.PURCHASES: 5_000,
        books.WAGES: 1_000,
        books.INTEREST: -4_000,
    }
    assert settle_month(game, world, plant, items, stocking=True) < 0
    assert plant.economy["ebitda"][-1] < 0
    assert plant.economy["loss_streak"] == 0


@pytest.mark.parametrize(
    ("outlook", "cash_short", "closes"),
    [(1, False, True), (10**9, False, False), (10**9, True, True)],
)
def test_repeated_operating_losses(
    factory: Factory, monkeypatch: pytest.MonkeyPatch, outlook: int, cash_short: bool, closes: bool
) -> None:
    """実績赤字が続いても、今後の採算と当座の資金があれば操業を続ける。"""
    game, world, plant = factory
    island = world.islands[1]
    settings = game.config.get("firms")
    monkeypatch.setitem(settings, "exit_use_actual_margin", True)
    island.economy.prices["consumer_goods"] = outlook
    entity = facility_entity(plant.id)
    if cash_short:
        ledger.pay(island, entity, ledger.GOV, ledger.money(island, entity), "dividend")
    else:
        ledger.pay(island, ledger.GOV, entity, 10**9, "capital_injection")
    items = {books.SALES: 1_000, books.PURCHASES: 2_000, books.WAGES: 1_000}

    # 古い保存データの全力の見込みによる赤字回数は、実績と混ぜない。
    plant.economy["loss_streak"] = settings["exit_loss_turns"] - 1
    for month in range(1, settings["exit_loss_turns"] + 1):
        assert settle_month(game, world, plant, items) < 0
        assert plant.economy["loss_streak"] == month
        if month < settings["exit_loss_turns"]:
            assert "closing" not in plant.economy
    assert ("closing" in plant.economy) is closes


def test_factory_without_sales_or_production_still_closes_after_idle_turns(
    factory: Factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    game, world, plant = factory
    settings = game.config.get("firms")
    monkeypatch.setitem(settings, "exit_use_actual_margin", True)
    plant.kind = "food_factory"
    plant.operating_rate = 0
    plant.status = "funds:grain"
    plant.stock.clear()

    for month in range(1, settings["exit_idle_turns"] + 1):
        settle_month(game, world, plant, {})
        assert plant.economy["idle_turns"] == month
        assert plant.economy["loss_streak"] == 0
    assert plant.economy["closing"] == settings["exit_idle_turns"]


def test_missing_book_and_switching_back_break_the_loss_streak(
    factory: Factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    game, world, plant = factory
    island = world.islands[1]
    settings = game.config.get("firms")
    monkeypatch.setitem(settings, "exit_use_actual_margin", True)
    island.economy.prices["consumer_goods"] = 1
    items = {books.WAGES: 1_000}
    settle_month(game, world, plant, items)
    assert plant.economy["loss_streak"] == 1

    island.books.clear()
    EntryExit()._exits(island, context(game, world, "entry_exit"))
    assert plant.economy["loss_streak"] == 0
    world.turn += 1

    settle_month(game, world, plant, items)
    settle_month(game, world, plant, items)
    assert plant.economy["loss_streak"] == 2
    monkeypatch.setitem(settings, "exit_use_actual_margin", False)
    settle_month(game, world, plant, items)
    assert plant.economy["loss_streak"] == 1
