"""製油所の化学品寄りの作り方の自動化（MI-71。公開世界の掲示板 t/25 #206、切り替え
automation.petrochemical_version、既定は入）。

切のときは定義に入らない。入のときは、化学品寄りの作り方（petrochemical。FM-76）と同じ投入と産出に、
標準の作り方の自動化（automated）と同じ電子機器を足し、一般の労働者を同じ割合に減らした作り方
petrochemical_automated が入る。電子機器を使っている製油所が、化学品寄りに替えても人手が増えない。
"""

from __future__ import annotations

import pytest

from hakoniwa_core import autoplan
from hakoniwa_core import facilities as fac
from hakoniwa_core.autoplan import _producers
from hakoniwa_core.config import default_config_path, load_config
from hakoniwa_core.dates import world_calendar
from hakoniwa_core.defs import load_defs
from hakoniwa_core.defs.kinds import AUTOMATED, AUTOMATES, ELECTRONICS, is_variant
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.game import Game
from hakoniwa_core.modules import build_registry
from hakoniwa_core.modules.firms import ABROAD, EntryExit
from hakoniwa_core.modules.market import Market
from hakoniwa_core.modules.production import Production, change_recipe, check_change_recipe
from hakoniwa_core.state import ACCOUNTING_SELF, OWNER_PRIVATE, OWNER_STATE
from hakoniwa_core.turn import Engine
from tests.core.test_balance_round4 import _ctx_of
from tests.core.test_rules import add, home, make_island, with_economy
from tests.core.test_rules import game as base_game  # noqa: F401  （試験の部品を使い回す）

KIND = "refinery"
PETRO = "petrochemical"
NAME = "petrochemical_automated"
INPUTS = ("crude_oil", ELECTRONICS)
PRODUCTS = ("fuel", "chemicals")
# 公開の世界の T368 の倭国の値段の比（掲示板 t/25 #206。化学品 8,500 両・石油燃料 5,800 両）
DEAR = 8500 / 5800


def _game(on: bool, cracking: bool = True) -> Game:
    config = load_config(default_config_path())
    config.raw["firms"]["refinery_cracking"] = cracking
    config.raw["automation"]["petrochemical_version"] = on
    defs = load_defs(config)
    registry = build_registry(defs)
    return Game(config, defs, registry, Engine(defs, config, registry), world_calendar(config))


@pytest.fixture(scope="module")
def versions():
    return _game(True)


@pytest.fixture(scope="module")
def plain():
    return _game(False)


def test_it_is_on_by_default(base_game):  # noqa: F811
    assert base_game.config.get("automation.petrochemical_version") is True
    assert NAME in base_game.defs.facilities[KIND]["recipes"]


def test_turning_it_on_adds_only_the_new_recipe(plain, versions):
    """入にしても、ほかの作り方と並びは切と同じ。足すのは製油所の 1 つだけ。"""
    for kind, spec in versions.defs.facilities.items():
        off, on = plain.defs.facilities[kind]["recipes"], spec["recipes"]
        assert [n for n in on if n != NAME] == list(off), kind
        assert all(on[n] == off[n] for n in off), kind
        assert (NAME in on) == (kind == KIND), kind


@pytest.mark.parametrize("on", [False, True])
def test_it_goes_away_with_the_chemical_version(on):
    """化学品寄りの作り方（firms.refinery_cracking）が切なら、この作り方も定義に入らない（元の作り方が
    無いと読み込みで落ちるので、一緒に外す）。"""
    recipes = _game(on, cracking=False).defs.facilities[KIND]["recipes"]
    assert set(recipes) == {"default", AUTOMATED}


def test_the_recipe_is_the_chemical_version_automated_like_the_standard_one(versions):
    """投入と産出は化学品寄り。足す電子機器と一般の労働者の割合は、標準の作り方の自動化と同じ。"""
    defs = versions.defs
    recipes = defs.facilities[KIND]["recipes"]
    base, petro, auto, both = (recipes[n] for n in ("default", PETRO, AUTOMATED, NAME))
    extra = auto["inputs"][ELECTRONICS] - base["inputs"].get(ELECTRONICS, 0)
    assert extra > 0
    assert both["inputs"] == {
        **petro["inputs"],
        ELECTRONICS: petro["inputs"].get(ELECTRONICS, 0) + extra,
    }
    assert both["outputs"] == petro["outputs"]
    assert both["labor"] == auto["labor"] < 1
    assert both[AUTOMATES] == PETRO
    assert fac.workers_needed(defs, KIND, NAME) == fac.workers_needed(defs, KIND, AUTOMATED)
    assert fac.workers_needed(defs, KIND, NAME) < fac.workers_needed(defs, KIND, PETRO)
    assert is_variant(NAME, both)


def test_the_chemical_version_and_automation_stay_separate_choices(versions):
    """化学品寄りにして動く売り上げと原料の代金は、自動化してもしなくても同じ（2 つの選び方が別々に
    なるだけで、どちらかが得になる決まりは足さない）。"""
    defs = versions.defs
    prices = initial_prices(defs, versions.config)
    recipes = defs.facilities[KIND]["recipes"]

    def value(name: str) -> int:
        recipe = recipes[name]
        sales = sum(prices[g] * q for g, q in recipe["outputs"].items())
        return sales - sum(prices[g] * q for g, q in recipe["inputs"].items())

    assert value(PETRO) - value("default") == value(NAME) - value(AUTOMATED)


def test_initial_prices_and_the_standard_plan_do_not_use_it(plain, versions, monkeypatch):
    """初めの値段は切と同じ。標準の計画は（島で作れても）この作り方を建てる候補にしない。"""
    assert initial_prices(versions.defs, versions.config) == initial_prices(
        plain.defs, plain.config
    )
    monkeypatch.setattr(autoplan, "_feasible", lambda *_args: True)  # どの作り方も作れる島と見る
    island = make_island(versions)
    for good in PRODUCTS:
        candidates = set(_producers(versions.defs, versions.config, island, good))
        assert (KIND, "default") in candidates
        assert (KIND, NAME) not in candidates


def test_a_state_refinery_switches_by_order(versions):
    island = make_island(versions)
    refinery = add(island, KIND, 6, 6, owner=OWNER_STATE, recipe=AUTOMATED)
    with_economy(versions, island)
    payload = {"x": refinery.x, "y": refinery.y, "recipe": NAME}
    ctx = _ctx_of(versions, island)
    check_change_recipe(island, payload, versions.defs)
    change_recipe(island, payload, ctx)
    Market._switch_recipes(island, ctx)
    assert refinery.recipe == NAME


def test_it_falls_back_to_the_chemical_version_without_electronics(versions):
    """電子機器が手元にないまま grace_turns ターンたつと、自動化する前の化学品寄りの作り方に戻る
    （標準の作り方には戻らない）。"""
    island = make_island(versions)
    home(versions, island, 5, 6, 6000)
    with_economy(versions, island)
    refinery = add(island, KIND, 9, 9, recipe=PETRO)
    grace = versions.config.get("automation.grace_turns")
    fac.switch_recipe(versions.defs, refinery, NAME, 20)
    ctx = _ctx_of(versions, island)
    for ctx.turn in range(20, 20 + grace):
        Production._fall_back(island, refinery, ctx)
        assert refinery.recipe == NAME  # 替えてから grace ターンは戻らない
    ctx.turn = 20 + grace
    Production._fall_back(island, refinery, ctx)
    assert refinery.recipe == PETRO
    assert island.log[-1].kind == "recipe_fell_back"


def _review(game: Game, monkeypatch, recipe: str, dear: float, goods=INPUTS) -> str | None:
    """作り方 recipe で動く民営の製油所が、化学品が石油燃料の dear 倍の島で、見直しで選ぶ作り方。
    島で手に入る原料は goods と電力。"""
    island = make_island(game)
    home(game, island, 9, 9, 4000)
    with_economy(game, island)
    refinery = add(island, KIND, 6, 6, owner=OWNER_PRIVATE)
    refinery.accounting = ACCOUNTING_SELF
    if recipe != refinery.recipe:
        fac.switch_recipe(game.defs, refinery, recipe, -100)
    finance = island.economy.finance
    # 原料はどれも島で余るほど売りに出て（次の見直しまで続けて買える。MK-61）、製品には買い手がいる
    finance["supply"] = {g: [10**7] * 6 for g in (*INPUTS, *PRODUCTS)}
    finance["demand"] = {**{g: [1000] * 6 for g in INPUTS}, **{g: [10**6] * 6 for g in PRODUCTS}}
    finance["sold"] = {g: [1000] * 6 for g in (*INPUTS, *PRODUCTS)}
    finance[ABROAD] = {g: [0] * 6 for g in (*INPUTS, *PRODUCTS)}
    fuel = island.economy.prices["fuel"]
    island.economy.price_history["fuel"] = [fuel] * 12
    island.economy.price_history["chemicals"] = [round(fuel * dear)] * 12
    supplied = {*goods, "electricity", *PRODUCTS}
    monkeypatch.setattr(EntryExit, "_supplied", staticmethod(lambda *_: supplied))
    turn = (-refinery.id) % game.config.get("firms.recipe_turns")
    EntryExit()._review_recipes(island, _ctx_of(game, island, turn - 1))
    return refinery.ext.get(fac.RECIPE_NEXT)


def test_an_automated_refinery_takes_up_the_chemical_version(plain, versions, monkeypatch):
    """電子機器を使っている製油所は、切では化学品が高くても化学品寄りに替えない（替えると電子機器を
    やめることになり、増えるもうけより人手の費用が増える。掲示板 #206）。入なら、電子機器を使った
    まま替える。"""
    assert _review(plain, monkeypatch, AUTOMATED, DEAR) is None
    assert _review(versions, monkeypatch, AUTOMATED, DEAR) == NAME


def test_it_stays_when_chemicals_are_not_dearer(versions, monkeypatch):
    assert _review(versions, monkeypatch, AUTOMATED, 1.0) is None


def test_without_electronics_on_the_island_it_is_not_chosen(versions, monkeypatch):
    choice = _review(versions, monkeypatch, "default", 3.0, goods=("crude_oil",))
    assert choice == PETRO
