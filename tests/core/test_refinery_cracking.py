"""製油所の化学品寄りの作り方 petrochemical（倭国さんの要望 C。切り替え firms.refinery_cracking、
既定は切）。

切のときは定義に入らない。入のときは、産出の合計は同じで燃料を 1 減らして化学品を 1 増やし、電力を
3 割多く使う。民営の製油所は、化学品が燃料より電力の増えた分以上に高いときだけ替える。
"""

from __future__ import annotations

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core.autoplan import _producers
from hakoniwa_core.config import default_config_path, load_config
from hakoniwa_core.dates import world_calendar
from hakoniwa_core.defs import load_defs
from hakoniwa_core.defs.kinds import is_variant
from hakoniwa_core.game import Game
from hakoniwa_core.modules import build_registry
from hakoniwa_core.modules.firms import EntryExit
from hakoniwa_core.modules.market import Market
from hakoniwa_core.modules.production import change_recipe, check_change_recipe
from hakoniwa_core.state import ACCOUNTING_SELF, OWNER_PRIVATE, OWNER_STATE
from hakoniwa_core.turn import Engine
from tests.core.test_balance_round4 import _ctx_of
from tests.core.test_rules import add, home, make_island, with_economy
from tests.core.test_rules import game as base_game  # noqa: F401  （試験の部品を使い回す）


def _game(on: bool) -> Game:
    config = load_config(default_config_path())
    config.raw["firms"]["refinery_cracking"] = on
    defs = load_defs(config)
    registry = build_registry(defs)
    return Game(config, defs, registry, Engine(defs, config, registry), world_calendar(config))


@pytest.fixture(scope="module")
def cracking():
    return _game(True)


def test_it_is_on_by_default(base_game):  # noqa: F811
    """既定は入（2026-12-27。測り switches-on4-1227）。"""
    assert base_game.config.get("firms.refinery_cracking") is True
    recipes = {"default", "automated", "petrochemical", "petrochemical_automated"}  # MI-71 を含む
    assert set(base_game.defs.facilities["refinery"]["recipes"]) == recipes


def test_the_recipe_trades_fuel_for_chemicals_and_costs_more_power(cracking):
    recipes = cracking.defs.facilities["refinery"]["recipes"]
    base, cracked = recipes["default"], recipes["petrochemical"]
    assert cracked["inputs"]["crude_oil"] == base["inputs"]["crude_oil"]
    assert cracked["inputs"]["electricity"] > base["inputs"]["electricity"]
    unit = base["outputs"]["chemicals"] // 2  # 化学品 2 のとき、1 単位
    assert cracked["outputs"]["fuel"] == base["outputs"]["fuel"] - unit
    assert cracked["outputs"]["chemicals"] == base["outputs"]["chemicals"] + unit
    assert sum(cracked["outputs"].values()) == sum(base["outputs"].values())  # 産出の合計は同じ
    # 電子機器の自動化の作り方は、変えない標準の作り方から作る
    assert recipes["automated"]["outputs"] == base["outputs"]


def test_automatic_construction_uses_the_standard_refinery(cracking):
    island = make_island(cracking)
    island.resources.append("crude_oil")
    recipes = cracking.defs.facilities["refinery"]["recipes"]
    assert not is_variant("default", recipes["default"])
    assert is_variant("petrochemical", recipes["petrochemical"])
    candidates = _producers(cracking.defs, cracking.config, island, "chemicals")
    assert list(candidates) == [("refinery", "default")]


def test_state_refinery_switches_by_order(cracking):
    island = make_island(cracking)
    refinery = add(island, "refinery", 6, 6, owner=OWNER_STATE)
    with_economy(cracking, island)
    payload = {"x": refinery.x, "y": refinery.y, "recipe": "petrochemical"}
    ctx = _ctx_of(cracking, island)
    check_change_recipe(island, payload, cracking.defs)
    change_recipe(island, payload, ctx)
    Market._switch_recipes(island, ctx)
    assert refinery.recipe == "petrochemical"


def _island(game, chemicals, fuel):
    island = make_island(game)
    home(game, island, 9, 9, 4000)
    with_economy(game, island)
    refinery = add(island, "refinery", 6, 6, owner=OWNER_PRIVATE)
    refinery.accounting = ACCOUNTING_SELF
    finance = island.economy.finance
    finance["supply"] = {"fuel": [5000] * 6, "chemicals": [5000] * 6, "crude_oil": [90000] * 6}
    finance["demand"] = {"fuel": [5000] * 6, "chemicals": [5000] * 6}
    island.economy.price_history["chemicals"] = [chemicals] * 12
    island.economy.price_history["fuel"] = [fuel] * 12
    island.economy.price_history["crude_oil"] = [island.economy.prices["crude_oil"]] * 12
    return island, refinery


def _review(game, island, refinery, monkeypatch):
    # 原料（原油と電力）は島で手に入る（動いている油井と発電所の代わり）
    monkeypatch.setattr(
        EntryExit,
        "_supplied",
        staticmethod(lambda *_: {"crude_oil", "electricity", "fuel", "chemicals"}),
    )
    turn = (-refinery.id) % game.config.get("firms.recipe_turns")
    EntryExit()._review_recipes(island, _ctx_of(game, island, turn - 1))
    return refinery.ext.get(fac.RECIPE_NEXT)


def test_a_private_refinery_switches_when_chemicals_are_dear(cracking, monkeypatch):
    island, refinery = _island(cracking, chemicals=400_000, fuel=170_000)
    assert _review(cracking, island, refinery, monkeypatch) == "petrochemical"


def test_it_stays_when_the_prices_are_even(cracking, monkeypatch):
    island, refinery = _island(cracking, chemicals=171_290, fuel=171_290)
    assert _review(cracking, island, refinery, monkeypatch) is None
