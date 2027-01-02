"""子育ての手当（PO-77・FS-34。台帳 W-510。切り替え population.child_allowance.enabled、既定は切）。

子ども 1 人に毎月、平均賃金の決めた割合を国庫から家計へ払う。生まれる割合は、実際に払えた割合の
分だけ上がる（上限まで払って 1 割増）。
"""

from __future__ import annotations

import copy
import dataclasses

import pytest

from hakoniwa_core import ledger
from hakoniwa_core.economy import (
    CHILD_ALLOWANCE,
    CONSTRUCTION,
    Payer,
    arrears,
    debt,
    family,
    funds,
    household,
)
from hakoniwa_core.game import load_game
from hakoniwa_core.modules.fiscal import Budget
from hakoniwa_core.modules.population import Population
from hakoniwa_core.orders import check_order
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.units import BASIS, part, to_basis
from tests.core.test_finance import books_ok, context, open_books, order, run

WARMUP = 6
ORDER = "set_labor_policy"


@pytest.fixture(scope="module")
def game():
    game = load_game()
    game.config.get("population.child_allowance")["enabled"] = False  # 入の試験は switched で
    return game


@pytest.fixture(scope="module")
def warmed(game):
    """標準の計画で WARMUP ターン回した 3 島の世界。試験ごとに写して使う。"""
    world = generate_world(1, 3, game.config, game.defs)
    run(game, world, WARMUP)
    return world


@pytest.fixture
def world(warmed):
    return copy.deepcopy(warmed)


@pytest.fixture
def island(world):
    island = world.islands[1]
    debt.underwrite(island, 1_000_000_000, 12, 200, world.turn)  # 国庫にお金を足す
    open_books(island)
    return island


@pytest.fixture
def switched(game, monkeypatch):
    """切り替えを入にする（試験の間だけ）。"""
    monkeypatch.setitem(game.config.get("population.child_allowance"), "enabled", True)
    return game


def _top(game):
    return to_basis(game.config.get("population.child_allowance.max"))


# --- 命令と切り替え ------------------------------------------------------------------------


def test_the_order_is_refused_while_the_switch_is_off(game, island):
    found = check_order(game.defs, game.registry, island, ORDER, {"child_allowance": 5})
    assert not found.ok and found.reason == "reason_child_allowance_off"
    assert check_order(game.defs, game.registry, island, ORDER, {"unemployment_benefit": 5}).ok


def test_the_order_sets_the_rate_up_to_the_limit(switched, world):
    game, island = switched, world.islands[1]
    top = game.config.get("population.child_allowance.max") * 100
    found = check_order(game.defs, game.registry, island, ORDER, {"child_allowance": top + 0.1})
    assert not found.ok and found.reason == "reason_child_allowance_max"
    assert found.args == {"max": top}
    benefit = island.policy.unemployment_benefit
    assert order(game, world, island, ORDER, {"child_allowance": top}).status == "done"
    assert island.policy.child_allowance == _top(game)
    assert island.policy.unemployment_benefit == benefit  # ほかの項目は変わらない
    entry = next(e for e in island.log if e.kind == "child_allowance_set")
    assert entry.args == {"child_allowance": top}


def test_a_rate_left_from_before_the_switch_went_off_pays_nothing(game, island):
    island.policy.child_allowance = _top(game)
    family.pay(island, game.config)
    assert "child_allowance.paid" not in island.stats
    assert family.birth_factor(island, game.config) == 1.0


def test_the_founding_rate_comes_from_the_settings(switched, monkeypatch):
    monkeypatch.setitem(switched.config.get("fiscal"), "child_allowance", 0.1)
    world = generate_world(1, 1, switched.config, switched.defs)
    switched.engine.run_turn(world)
    assert world.islands[1].policy.child_allowance == to_basis(0.1)


# --- 払い ----------------------------------------------------------------------------------


def test_it_pays_every_household_by_its_people(switched, island):
    game, economy = switched, island.economy
    island.policy.child_allowance = _top(game)
    persons = {n: h["persons"] for n, h in economy.households.items()}
    children = int(sum(persons.values()) * game.config.get("education.children"))
    want = children * part(economy.average_wage, _top(game))
    before = {n: ledger.money(island, household(n)) for n in persons}
    money = funds.government_money(island)
    income = dict(island.scratch.get("income", {}))
    family.pay(island, game.config)
    got = {n: ledger.money(island, household(n)) - before[n] for n in persons}
    assert sum(got.values()) == want == money - funds.government_money(island) > 0
    for name, count in persons.items():
        assert got[name] == pytest.approx(want * count / sum(persons.values()), abs=2)
    assert {n: v - income.get(n, 0) for n, v in island.scratch["income"].items()} == got
    assert island.stats["child_allowance.paid"] == want
    assert island.stats["child_allowance.unpaid"] == 0
    assert funds.spent(island)[CHILD_ALLOWANCE] == want
    assert family.birth_factor(island, game.config) == pytest.approx(1.1)
    books_ok(game, island)


def test_a_short_treasury_pays_what_it_can_and_owes_nothing(switched, island, monkeypatch):
    """払いきれなければ払えた分だけ。生まれる割合も払えた分だけ上がり、残りは借りに残さない。"""
    game = switched
    island.policy.child_allowance = _top(game)
    want = family.monthly_cost(island, game.config, _top(game))
    half = want // 2
    monkeypatch.setattr(funds, "available", lambda island, payer: half)
    owed = arrears.total(island, ledger.GOV)
    family.pay(island, game.config)
    assert island.stats["child_allowance.paid"] == half
    assert island.stats["child_allowance.unpaid"] == want - half
    births = game.config.get("population.child_allowance.births")
    share = _top(game) / BASIS * half / want
    assert family.birth_factor(island, game.config) == pytest.approx(1 + births * share)
    assert arrears.total(island, ledger.GOV) == owed
    books_ok(game, island)


def test_it_is_set_aside_before_public_works(switched, island):
    """国庫が足りないとき、手当は公共事業より先、昔の未払い賃金より後に取り置く。"""
    listed = funds.items(switched.config.get("fiscal.payment_order"))
    assert listed.index("arrears") < listed.index(CHILD_ALLOWANCE) < listed.index(CONSTRUCTION)
    money = funds.government_money(island)
    wants = {CHILD_ALLOWANCE: money, CONSTRUCTION: money}
    funds.open_treasury(island, wants, switched.config.get("fiscal.payment_order"), {})
    assert funds.available(island, Payer(ledger.GOV, CONSTRUCTION)) == 0
    assert funds.available(island, Payer(ledger.GOV, CHILD_ALLOWANCE)) > 0


def _short_of_money(island):
    """公共事業の見積もりが国庫より大きい国にする（前のターンに、国庫の 2 倍を使った）。"""
    money = funds.government_money(island)
    island.policy.budget[CONSTRUCTION] = money * 12 * 3
    island.economy.spending = {CONSTRUCTION: money * 2}


def test_the_allowance_is_set_aside_when_the_treasury_is_short(switched, world, island):
    """始めた月から、要る額を取り置く。前のターンの額（0）だけを見ると、後ろの公共事業が国庫を全部
    取り置いて、手当はいつまでも払われない（ネオンの見直し #10545）。"""
    island.policy.child_allowance = _top(switched)
    _short_of_money(island)
    Budget().run_island(island, context(switched, world))
    want = family.monthly_cost(island, switched.config, _top(switched))
    assert funds.available(island, Payer(ledger.GOV, CHILD_ALLOWANCE)) >= want > 0
    family.pay(island, switched.config)
    assert island.stats["child_allowance.paid"] == want
    assert island.stats["child_allowance.unpaid"] == 0


def test_nothing_is_set_aside_after_the_allowance_ends(switched, world, island):
    """やめた月は、前の月に払っていても取り置かない（その分を公共事業に使える）。"""
    _short_of_money(island)
    island.economy.spending[CHILD_ALLOWANCE] = 1_000_000
    Budget().run_island(island, context(switched, world))
    assert funds.available(island, Payer(ledger.GOV, CHILD_ALLOWANCE)) == 0


# --- 生まれる人 ----------------------------------------------------------------------------


def test_births_rise_by_the_paid_rate_and_deaths_do_not(switched, world):
    game = switched
    births, deaths, more = {}, {}, {}
    for paid in (0.0, game.config.get("population.child_allowance.max")):
        births[paid] = deaths[paid] = more[paid] = 0
        for turn in range(24):  # 端数のくじを変えて、2 年分を足す
            island = copy.deepcopy(world.islands[1])
            island.scratch[family.PAID] = paid
            ctx = dataclasses.replace(context(game, world, "population"), turn=turn)
            Population().run_island(island, ctx)
            births[paid] += island.stats["population.births"]
            deaths[paid] += island.stats["population.deaths"]
            more[paid] += island.stats["child_allowance.births"]
    assert births[0.1] == pytest.approx(births[0.0] * 1.1, rel=0.02) and births[0.0] > 0
    # 統計「手当で増えた出生数」は、生まれた人のうち手当の分（1.1 倍なら 11 分の 1）
    assert more[0.0] == 0 and more[0.1] == pytest.approx(births[0.1] / 11, rel=0.01)
    assert deaths[0.1] == pytest.approx(deaths[0.0], rel=0.01)


def test_a_turn_pays_the_allowance_and_raises_births(switched, world):
    """命令からターンの統計まで: 払った額・生まれる人・帳簿（合わなければ記録の段で止まる）。"""
    game = switched
    plain = copy.deepcopy(world)
    for island in (world.islands[1], plain.islands[1]):
        debt.underwrite(island, 1_000_000_000, 12, 200, world.turn)
    top = game.config.get("population.child_allowance.max") * 100
    order(game, world, world.islands[1], ORDER, {"child_allowance": top})
    order(game, plain, plain.islands[1], ORDER, {"child_allowance": 0})
    after, before = world.islands[1].stats, plain.islands[1].stats
    assert after["child_allowance.paid"] > 0 and after["child_allowance.unpaid"] == 0
    assert "child_allowance.paid" not in before
    assert after["population.births"] > before["population.births"]
