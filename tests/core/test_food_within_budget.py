"""MK-55（household.food_within_budget、W-238 の残り）: 飢えていない層が好みの献立へ寄せるのを、
寄せた献立を指値で全部買っても使える額に収まる所までにする。お金の足りない家計は、量を減らす前に
安い食料へ替える。2 版（W-238 の残りの 2 回目）から、飢えている層の段の注文
（hungry_food_orders）も、好みの献立を指値で全部買えなければ一番安い献立へ寄せる。"""

from __future__ import annotations

import pytest

from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.game import load_game
from hakoniwa_core.modules.market import (
    FoodMenu,
    _hungry_cost,
    cheaper_hungry_basket,
    food_cheapest,
    food_orders,
    food_prefs,
    gross_cost,
    hungry_basket,
    hungry_food_orders,
    upgrade_cap,
)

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


# --- 2 版: 飢えている層 -------------------------------------------------------------------


def hungry_fed(orders, menu):
    """飢えた家計の段の注文のうち、指値が見込みの値段（menu.unit。指値の上端の 1 割下）以上の段が
    約定したときに食べられる栄養。"""
    return sum(q * menu.nutritions[g] // 1000 for g, q, lim in orders if lim >= menu.unit[g])


def hungry_bounds(menu):
    """飢えた家計の好みの献立と、一番安い献立を、指値で全部買う額。"""
    plenty = 10**12
    caps = dict.fromkeys(menu.values, plenty)

    def at_limit(basket):
        return sum(gross_cost(menu.limits[g], q, menu.rate, menu.tax[g]) for g, q in basket.items())

    best = hungry_basket(NEED, caps, caps, menu)
    cheap = food_cheapest(NEED, menu.values, menu.costs(), menu.nutritions, caps)
    return caps, at_limit(cheap), at_limit(best)


def test_hungry_short_budget_buys_cheaper_food_instead_of_less_food(game):
    """飢えている層の食費の限りが、一番安い献立と好みの献立の間なら、切は好みの献立の段の指値を下げて
    要る量の一部しか買えず、入は一番安い献立へ寄せて要る量を全部買う（指値で払っても食費の限りを超えない）。"""
    menu = rich_menu(game)
    steps = game.config.get("household.hungry")["steps"]
    caps, low, high = hungry_bounds(menu)
    assert low < high
    budget = low + (high - low) // 3
    off = hungry_food_orders(NEED, caps, caps, menu, budget, steps)
    on = hungry_food_orders(NEED, caps, caps, menu, budget, steps, within_budget=True)
    assert hungry_fed(off, menu) < NEED * 0.8
    assert hungry_fed(on, menu) >= NEED * 0.999
    assert _hungry_cost(on, menu) <= budget


def test_hungry_budget_below_the_cheapest_food_buys_the_cheapest_food(game):
    """一番安い献立も指値で全部は買えない額なら、入は一番安い献立の段で買う（好みの献立より
    多く食べる）。"""
    menu = rich_menu(game)
    steps = game.config.get("household.hungry")["steps"]
    caps, low, _ = hungry_bounds(menu)
    budget = low * 3 // 4
    off = hungry_food_orders(NEED, caps, caps, menu, budget, steps)
    on = hungry_food_orders(NEED, caps, caps, menu, budget, steps, within_budget=True)
    assert hungry_fed(off, menu) < hungry_fed(on, menu) < NEED
    assert _hungry_cost(on, menu) <= budget


def test_hungry_enough_money_keeps_the_same_orders(game):
    """好みの献立を指値で全部買える食費なら、入でも切と同じ注文。"""
    menu = rich_menu(game)
    steps = game.config.get("household.hungry")["steps"]
    caps, _, high = hungry_bounds(menu)
    for budget in (high, 2 * high):
        off = hungry_food_orders(NEED, caps, caps, menu, budget, steps)
        on = hungry_food_orders(NEED, caps, caps, menu, budget, steps, within_budget=True)
        assert on == off


def test_cheaper_hungry_basket_uses_only_what_is_offered(game):
    """一番安い献立は売りに出ている量の内で詰める（売りに出ていない財は買わない）。"""
    menu = rich_menu(game)
    caps, low, high = hungry_bounds(menu)
    cheapest = min(menu.values, key=lambda g: (menu.costs()[g], g))
    offered = {g: (10**12 if g != cheapest else 0) for g in menu.values}
    best = hungry_basket(NEED, offered, offered, menu)
    basket = cheaper_hungry_basket(NEED, best, offered, menu, low)
    assert basket.get(cheapest, 0) == 0
    got = sum(q * menu.nutritions[g] // 1000 for g, q in basket.items())
    assert got >= NEED
