"""倒れた施設の後の穴（W-254・W-18。firms.failure_gaps、既定は切）。"""

from __future__ import annotations

import pytest

from hakoniwa_core import autoplan, ledger
from hakoniwa_core import facilities as fac
from hakoniwa_core.economy import books, facility_entity
from hakoniwa_core.game import load_game
from hakoniwa_core.modules.firms import EntryExit, _sole_food
from hakoniwa_core.state import ACCOUNTING_SELF, OWNER_PRIVATE, WorldState
from tests.core.test_finance import context
from tests.core.test_rules import add, make_island, with_economy


@pytest.fixture
def game():
    return load_game()


def test_off_by_default(game) -> None:
    assert game.config.get("firms").get("failure_gaps", False) is False


@pytest.mark.parametrize("receiver", [False, True])
def test_receiver_keeps_a_plant_with_a_good_outlook(game, receiver: bool) -> None:
    """W-254: 実績の赤字が続いても、採算の見込みがあれば、管財人のもとの施設は預金が無くても
    取り壊さない（運転資金は管財人が回す）。民営の撤退は今までどおり、預金で次の操業費を払えなければ閉じる。"""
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
    world = WorldState(turn=0, seed=1, islands={island.id: island})
    island.economy.prices["consumer_goods"] = 10**9  # 見込みは黒字
    entity = facility_entity(plant.id)
    ledger.pay(island, entity, ledger.GOV, ledger.money(island, entity), "dividend")
    settings = game.config.get("firms")
    plant.economy["loss_streak"] = settings["exit_loss_turns"] - 1
    plant.economy["loss_streak_actual"] = True
    actual = {plant.id: {books.SALES: 1_000, books.PURCHASES: 2_000, books.WAGES: 1_000}}
    ctx = context(game, world, "entry_exit")
    closes = EntryExit._exit_signal(island, ctx, plant, 0, actual_books=actual, receiver=receiver)
    assert closes is not receiver


def _two_grain_farms(game):
    island = make_island(game)
    a = add(island, "farm", 4, 4, owner=OWNER_PRIVATE, accounting=ACCOUNTING_SELF)
    b = add(island, "farm", 8, 8, owner=OWNER_PRIVATE, accounting=ACCOUNTING_SELF)
    with_economy(game, island)
    return island, a, b


@pytest.mark.parametrize("strict", [False, True])
def test_a_farm_leaving_grain_this_turn_is_not_counted(game, strict: bool) -> None:
    """W-18: もう 1 軒の穀物の農場が同じターンに綿へ替えると決めたら、残る 1 軒は島で最後の穀物の
    作り手（strict）。切は今までどおり、もう 1 軒がまだ穀物を作ると数える。"""
    island, a, b = _two_grain_farms(game)
    a.ext[fac.RECIPE_NEXT] = "cotton"
    assert ("grain" in _sole_food(island, game.defs, b, strict)) is strict


@pytest.mark.parametrize("strict", [False, True])
def test_a_stopped_farm_is_not_counted(game, strict: bool) -> None:
    island, a, b = _two_grain_farms(game)
    a.economy["closing"] = 0
    assert ("grain" in _sole_food(island, game.defs, b, strict)) is strict


@pytest.mark.parametrize("gaps", [False, True])
def test_plan_does_not_count_a_closing_power_plant(game, monkeypatch, gaps: bool) -> None:
    """W-254: 閉鎖の途中の発電所は、標準の計画の発電の見込みに数えない（入）。"""
    monkeypatch.setitem(game.config.get("firms"), "failure_gaps", gaps)
    island = make_island(game)
    plant = add(
        island, "thermal_power_plant", 6, 6, owner=OWNER_PRIVATE, accounting=ACCOUNTING_SELF
    )
    with_economy(game, island)
    power = game.config.get("power.good")
    before, _ = autoplan._flows(island, game.defs, game.config)
    plant.economy["closing"] = 0
    after, _ = autoplan._flows(island, game.defs, game.config)
    if gaps:
        assert after.get(power, 0) < before.get(power, 0)
    else:
        assert after.get(power, 0) == before.get(power, 0)
