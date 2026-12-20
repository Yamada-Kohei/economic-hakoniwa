"""MK-55（household.food_within_budget、W-238 の残り）: 飢えていない層が好みの献立へ寄せるのを、
寄せた献立を指値で全部買っても使える額に収まる所までにする。お金の足りない家計は、量を減らす前に
安い食料へ替える。"""

from __future__ import annotations

import pytest

from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.game import load_game
from hakoniwa_core.modules.market import FoodMenu, food_orders, food_prefs, gross_cost, upgrade_cap

NEED = 1_000_000


@pytest.fixture(scope="module")
def game():
    return load_game()


def rich_menu(game):
    """島の初めの値段の献立。好みは所得の高い層（肉・魚・加工食品が多い）、指値は値段の 1 割上。"""
    defs, config = game.defs, game.config
    start = initial_prices(defs, config)
    foods = sorted(g for g, d in defs.goods.items() if "food" in d)
    qualities = {g: defs.goods[g]["food"].get("quality", 0) for g in foods}
    return FoodMenu(
        values={
            g: start[g] / (defs.goods[g]["food"]["nutrition"] * (1 + qualities[g])) for g in foods
        },
        nutritions={g: int(defs.goods[g]["food"]["nutrition"] * 1000) for g in foods},
        qualities=qualities,
        unit={g: start[g] for g in foods},
        limits={g: start[g] * 11 // 10 for g in foods},
        rate=0,
        tax=0,
        elasticity=config.get("household.food_elasticity"),
        prefs=food_prefs(defs, config, config.get("household.food_target_rich_income")),
    )


def fed(plan, menu):
    return sum(q * menu.nutritions[g] // 1000 for g, (q, _) in plan.items())


def cost(plan, menu):
    return sum(gross_cost(lim, q, menu.rate, menu.tax[g]) for g, (q, lim) in plan.items())


def bounds(menu):
    """一番安い献立と好みの献立を指値で全部買う額。"""
    plenty = 10**12
    caps = dict.fromkeys(menu.values, plenty)
    cheap = food_orders(NEED, caps, menu, 0, plenty)
    best = food_orders(NEED, caps, menu, plenty, plenty)
    return caps, cost(cheap, menu), cost(best, menu)


def test_switch_is_off_by_default(game):
    assert game.config.get("household.food_within_budget") is False


def test_short_budget_buys_cheaper_food_instead_of_less_food(game):
    """使える額が一番安い献立と好みの献立の間なら、切は好みの献立を同じ割合で減らして要る量に届かず、
    入は安い食料へ替えて要る量を全部買う（指値で払っても使える額を超えない）。"""
    menu = rich_menu(game)
    caps, low, high = bounds(menu)
    assert low < high
    budget = low + (high - low) // 3
    plenty = 10**12
    off = food_orders(NEED, caps, menu, plenty, budget)
    on = food_orders(NEED, caps, menu, plenty, budget, within_budget=True)
    assert fed(off, menu) < NEED * 0.9
    assert fed(on, menu) >= NEED * 0.999
    assert cost(on, menu) <= budget


def test_budget_below_the_cheapest_food_cuts_the_cheapest_food(game):
    """一番安い献立も買えない額なら、入は一番安い献立を同じ割合で減らす（好みの献立を減らすより多く
    食べられる）。"""
    menu = rich_menu(game)
    caps, low, _ = bounds(menu)
    budget = low * 3 // 4
    plenty = 10**12
    off = food_orders(NEED, caps, menu, plenty, budget)
    on = food_orders(NEED, caps, menu, plenty, budget, within_budget=True)
    assert fed(off, menu) < fed(on, menu) < NEED
    assert cost(on, menu) <= budget


def test_enough_money_keeps_the_same_orders(game):
    """好みの献立を指値で全部買える額なら、入でも切と同じ注文。"""
    menu = rich_menu(game)
    caps, _, high = bounds(menu)
    plenty = 10**12
    for food_budget in (plenty, high // 2):
        off = food_orders(NEED, caps, menu, food_budget, high)
        on = food_orders(NEED, caps, menu, food_budget, high, within_budget=True)
        assert on == off


def test_upgrade_cap_is_proportional_between_the_two_menus():
    """指値で数えた額の間の割合と同じ割合の所を、見込みの値段で数えた上限にする。"""
    cheap, best = {"grain": 10_000}, {"food": 10_000}
    menu = FoodMenu(
        values={"grain": 1.0, "food": 3.0},
        nutritions={"grain": 1000, "food": 1000},
        qualities={},
        unit={"grain": 100, "food": 300},  # 見込みの値段で 1000 と 3000
        limits={"grain": 110, "food": 330},  # 指値で 1100 と 3300
        rate=0,
        tax=0,
        elasticity=1.0,
    )
    assert upgrade_cap(cheap, best, menu, 500) == 1000  # 一番安い献立も買えない: 寄せない
    assert upgrade_cap(cheap, best, menu, 3300) == 3000  # 好みの献立を買える: どこまでも
    assert upgrade_cap(cheap, best, menu, 2200) == 2000  # 指値で半分の所 → 見込みでも半分の所
