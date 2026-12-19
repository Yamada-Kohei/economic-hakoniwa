"""MK-54（W-355）: 家計が売りに出た量の取り分で止まって注文しなかった好みの食料を、買えなかった量に
数える切り替え（market.food_unmet_signal）。

公開の世界の島 2（T308〜T319）で、加工食品が売り切れても家計は取り分までしか注文せず残りを穀物に
回したので、買えなかった量が 0 のまま値段が動かず、食品工場の払える穀物の値段も上がらなかった。"""

from __future__ import annotations

import copy
from types import SimpleNamespace

import pytest

from hakoniwa_core.economy import GENERAL, freight, funds, household, retail
from hakoniwa_core.economy.prices import initial_prices, unit_floor
from hakoniwa_core.market import auction
from hakoniwa_core.modules.market import (
    CLEARING,
    FOOD_UNPLACED_LIMIT,
    FoodMenu,
    Market,
    food_orders,
    food_prefs,
    food_unmet,
)
from hakoniwa_core.modules.population import FED, HUNGER
from hakoniwa_core.state import ACCOUNTING_SELF, OWNER_PRIVATE, WorldState
from hakoniwa_core.units import QUANTITY_SCALE, to_basis
from tests.core.test_finance import context, island_of
from tests.core.test_finance import game as game  # noqa: F401
from tests.core.test_finance import warmed as warmed  # noqa: F401
from tests.core.test_rules import add, home, make_island, with_economy

Q = QUANTITY_SCALE
NEED = 1_000_000


def _menu(game, income=1.0) -> FoodMenu:
    defs = game.defs
    start = initial_prices(defs, game.config)
    foods = sorted(g for g, d in defs.goods.items() if "food" in d)
    qualities = {g: defs.goods[g]["food"].get("quality", 0) for g in foods}
    return FoodMenu(
        values={
            g: start[g] / (defs.goods[g]["food"]["nutrition"] * (1 + qualities[g])) for g in foods
        },
        nutritions={g: int(defs.goods[g]["food"]["nutrition"] * 1000) for g in foods},
        qualities=qualities,
        unit={g: start[g] for g in foods},
        limits={g: start[g] for g in foods},
        rate=0,
        tax=0,
        elasticity=game.config.get("household.food_elasticity"),
        prefs=food_prefs(defs, game.config, income),
    )


def test_food_unmet_counts_the_preferred_food_held_back_by_the_offer(game):  # noqa: F811
    """取り分が止めた好みの食料の量は、その財だけ要る量いっぱい売りに出ていたとしたときの注文
    （売りに出ていない食料の買いたい量と同じ式）から、今の注文を引いた量。"""
    menu = _menu(game)
    budget = 10**12
    plenty = dict.fromkeys(menu.values, 2 * NEED)
    free = food_orders(NEED, plenty, menu, budget, budget)["food"][0]
    caps = {**plenty, "food": free // 4}
    plan = food_orders(NEED, caps, menu, budget, budget)
    assert abs(plan["food"][0] - free // 4) <= 1  # 取り分で止まり、残りはほかの食料に回した
    more = food_unmet(NEED, caps, plan, sorted(caps), menu, budget, budget)
    assert set(more) == {"food"}
    assert abs(more["food"] - (free - plan["food"][0])) <= 1
    # 取り分が止めなければ 0（数えない）
    plan = food_orders(NEED, plenty, menu, budget, budget)
    assert food_unmet(NEED, plenty, plan, sorted(plenty), menu, budget, budget) == {}


def test_food_unmet_follows_the_food_budget(game):  # noqa: F811
    """食費で好みの献立へ寄せられない層（一番安い献立しか買えない）は、加工食品の取り分が止めても
    買いたい量は増えない（予算の中の注文と同じ式で数える）。"""
    menu = _menu(game)
    plenty = dict.fromkeys(menu.values, 2 * NEED)
    caps = {**plenty, "food": 1}
    tight = 1  # 食費の上限が一番安い献立の費用より低い
    plan = food_orders(NEED, caps, menu, tight, 10**12)
    assert food_unmet(NEED, caps, plan, sorted(caps), menu, tight, 10**12) == {}


def _orders(game, world, island, offered, enabled, monkeypatch):
    monkeypatch.setitem(game.config.get("market"), "food_unmet_signal", enabled)
    ctx = context(game, world, "market")
    island.scratch.clear()
    island.scratch["freight_household"] = 0
    retail.prepare(island, game.config)
    books: dict = {}
    Market()._household_orders(island, ctx, books, 0, offered)
    placed = {g: sorted((o.quantity, o.limit) for o, p in book.buys) for g, book in books.items()}
    return placed, dict(island.scratch.get("unplaced", {})), island


@pytest.mark.parametrize("enabled", [False, True])
def test_households_record_preferred_food_held_back_by_a_small_offer(
    game,  # noqa: F811
    warmed,  # noqa: F811
    monkeypatch,
    enabled,
):
    """加工食品が少ししか売りに出ていないとき、入なら止まった分を買えなかった量に数え、注文して
    いれば付けた指値（値幅の上端）を残す。注文そのものは切と同じ（合図だけを足す）。"""
    world = copy.deepcopy(warmed)
    island = island_of(world, "market")
    for state in island.economy.households.values():
        state[FED] = 1000
        state[HUNGER] = 0.0
    offered = {"grain": 10**12, "fish": 10**12, "meat": 10**12, "food": Q}
    base, unplaced_off, _ = _orders(game, world, copy.deepcopy(island), offered, False, monkeypatch)
    placed, unplaced, target = _orders(game, world, island, offered, enabled, monkeypatch)
    assert placed == base
    assert "food" not in unplaced_off
    if enabled:
        assert unplaced["food"] > 0
        assert target.stats["market.food.food_unmet"] == unplaced["food"]
        width = to_basis(game.config.get("market.band"))
        top = auction.band(island.economy.prices["food"], width)[1]
        assert target.scratch[FOOD_UNPLACED_LIMIT]["food"] == top
        assert "grain" not in unplaced  # たっぷり売りに出ている物は数えない
    else:
        assert "food" not in unplaced
        assert FOOD_UNPLACED_LIMIT not in target.scratch


def test_unused_shares_of_other_layers_offset_the_signal():
    """層ごとの取り分の使い残し（家計に残る売りの量 − 層が注文した量の合計）で埋まる分は
    数えない。"""
    island = make_namespace()
    menu = type("Menu", (), {"limits": {"food": 120}})()
    Market._food_unplaced(island, menu, {"food": 100}, {"food": 900}, {"food": 950})
    assert island.scratch["unplaced"]["food"] == 50
    assert island.scratch[FOOD_UNPLACED_LIMIT]["food"] == 120
    island = make_namespace()
    Market._food_unplaced(island, menu, {"food": 100}, {"food": 900}, {"food": 1000})
    assert "food" not in island.scratch.get("unplaced", {})
    assert "food" not in island.scratch.get(FOOD_UNPLACED_LIMIT, {})


def make_namespace():
    return SimpleNamespace(scratch={}, stats={})


GOOD = "consumer_goods"


def _seller(game):
    island = make_island(game)
    island.regime["economy"] = "market"
    home(game, island, 5, 6, 6000)
    factory = add(
        island, "consumer_goods_factory", 10, 13, owner=OWNER_PRIVATE, accounting=ACCOUNTING_SELF
    )
    with_economy(game, island)
    factory.accounting = ACCOUNTING_SELF
    factory.economy["target"] = 200
    factory.economy["expected"] = {GOOD: 20 * Q}
    world = WorldState(seed=1, turn=0, islands={island.id: island})
    return world, island, factory


@pytest.mark.parametrize("signal", [False, True])
def test_a_leftover_from_the_shares_does_not_block_the_price_rise(game, signal):  # noqa: F811
    """取り分の切り捨てで数単位だけ売れ残っても、家計が止まって注文しなかった量があれば、売り手は
    売り切れたとみて値上げする（売れた量の記録は変えない）。合図がなければ今までどおり動かない
    （売れ残りが、ふだん持っておく在庫の内）。"""
    world, island, factory = _seller(game)
    ctx = context(game, world, "market")
    factory.stock = {GOOD: [[world.turn, 3 * Q]]}
    wage = factory.economy["wage"]
    full = unit_floor(game.defs, game.config, factory, GOOD, island.economy.prices, wage, 0)
    ask = 2 * full  # 費用の下限より上（下限で止まらない）
    island.economy.prices[GOOD] = ask
    factory.economy["ask"][GOOD] = ask
    island.accounts[household(GENERAL)] = 10**12
    market = Market()
    books: dict = {}
    market._facility_orders(island, ctx, books, {factory.id: 0})
    book = books[GOOD]
    order = next(o for o, p in book.sells if not p.clearance)
    limit = 2 * order.limit
    market._household_buy(island, books, GOOD, order.quantity - 1, limit, 0, 0, GENERAL, 8)
    if signal:
        island.scratch.setdefault("unplaced", {})[GOOD] = Q
        island.scratch.setdefault(FOOD_UNPLACED_LIMIT, {})[GOOD] = limit
    island.scratch[CLEARING] = (
        market._transport_entity(island, ctx),
        freight.Routes(island, game.defs),
    )
    results: dict = {}
    market._clear(island, ctx, GOOD, books, {}, {GENERAL: 6000}, results, {})
    for _, buyer in book.buys:
        funds.release(island, buyer.payer, buyer.reserved)
    market._record(island, ctx, {GOOD: book}, results, {})
    before = factory.economy["ask"][GOOD]
    market._update_prices(island, ctx, {GOOD: book}, results)
    after = factory.economy["ask"][GOOD]
    sales = factory.economy["sales"][GOOD]
    assert sales[0] == order.quantity and sales[1] == order.quantity - 1
    if signal:
        assert after > before
    else:
        assert after == before
