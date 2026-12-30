"""MK-54（W-355）: 家計が売りに出た量の取り分で止まって注文しなかった好みの食料を、買えなかった量に
数える切り替え（market.food_unmet_signal）。

公開の世界の島 2（T308〜T319）で、加工食品が売り切れても家計は取り分までしか注文せず残りを穀物に
回したので、買えなかった量が 0 のまま値段が動かず、食品工場の払える穀物の値段も上がらなかった。"""

from __future__ import annotations

import copy
from types import SimpleNamespace

import pytest

from hakoniwa_core.economy import GENERAL, Payer, facility_entity, freight, funds, household, retail
from hakoniwa_core.economy.prices import initial_prices, unit_floor
from hakoniwa_core.market import auction
from hakoniwa_core.market.auction import Order
from hakoniwa_core.modules.market import (
    CLEARING,
    FACILITY,
    FOOD_UNPLACED_LIMIT,
    FOOD_UNPLACED_SPARE,
    HOUSEHOLD,
    Book,
    FoodMenu,
    Market,
    Party,
    food_orders,
    food_prefs,
    food_unmet,
    held_back_buys_leftover,
)
from hakoniwa_core.modules.population import FED, HUNGER
from hakoniwa_core.state import ACCOUNTING_SELF, OWNER_PRIVATE, WorldState
from hakoniwa_core.units import BASIS, QUANTITY_SCALE, to_basis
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


def test_a_planned_island_records_no_held_back_food(
    game,  # noqa: F811
    warmed,  # noqa: F811
    monkeypatch,
):
    """計画経済の島は、MK-54 が入でも、planning.food_queue（PL-65）が切なら、取り分で止まった食料を
    数えない（売りに出ていない物だけを行列と生産目標に数える。ネオンの見直し #9567。入のときは
    test_planned_food_queue.py）。"""
    monkeypatch.setitem(game.config.get("planning"), "food_queue", False)
    world = copy.deepcopy(warmed)
    island = island_of(world, "planned")
    for state in island.economy.households.values():
        state[FED] = 1000
        state[HUNGER] = 0.0
    offered = {"grain": 10**12, "fish": 10**12, "meat": 10**12, "food": Q}
    base, unplaced_off, _ = _orders(game, world, copy.deepcopy(island), offered, False, monkeypatch)
    placed, unplaced, target = _orders(game, world, island, offered, True, monkeypatch)
    assert placed == base
    assert unplaced == unplaced_off
    assert FOOD_UNPLACED_LIMIT not in target.scratch
    assert FOOD_UNPLACED_SPARE not in target.scratch
    assert not any(k.endswith(".food_unmet") for k in target.stats)


def test_unused_shares_of_other_layers_offset_the_signal():
    """層ごとの取り分の使い残し（家計に残る売りの量 − 層が注文した量の合計）で埋まる分は
    数えない。使い残しの量は、売れ残りを売れたとみるかの見極めに残す。"""
    island = make_namespace()
    menu = type("Menu", (), {"limits": {"food": 120}})()
    Market._food_unplaced(island, menu, {"food": 100}, {"food": 900}, {"food": 950})
    assert island.scratch["unplaced"]["food"] == 50
    assert island.scratch[FOOD_UNPLACED_LIMIT]["food"] == 120
    assert island.scratch[FOOD_UNPLACED_SPARE]["food"] == 50
    island = make_namespace()
    Market._food_unplaced(island, menu, {"food": 100}, {"food": 900}, {"food": 1000})
    assert "food" not in island.scratch.get("unplaced", {})
    assert "food" not in island.scratch.get(FOOD_UNPLACED_LIMIT, {})
    assert "food" not in island.scratch.get(FOOD_UNPLACED_SPARE, {})
    # 飢えた層がほかの層の取り分まで注文した（注文の合計が家計に残る売りの量より多い）ときは、使い
    # 残しは 0 で、止まった量は全部数える（ネオンの確かめ #9642 の任意の試験）
    island = make_namespace()
    Market._food_unplaced(island, menu, {"food": 100}, {"food": 1200}, {"food": 950})
    assert island.scratch["unplaced"]["food"] == 100
    assert island.scratch[FOOD_UNPLACED_LIMIT]["food"] == 120
    assert island.scratch[FOOD_UNPLACED_SPARE]["food"] == 0


def test_the_leftover_counts_as_sold_only_within_the_unused_shares():
    """売れ残りを売れたとみるのは、取り分で止まった家計がいて、約定価格がその指値以下で、売れ残りが
    ほかの層の使い残しの内のときだけ。"""
    assert held_back_buys_leftover(120, 100, 5, 5)
    assert held_back_buys_leftover(120, 120, 1, 50)
    assert not held_back_buys_leftover(None, 100, 5, 5)  # 止まった家計がいない
    assert not held_back_buys_leftover(120, 121, 5, 5)  # 約定価格が止まった家計の指値より高い
    assert not held_back_buys_leftover(120, 100, 0, 5)  # 売れ残りがない
    assert not held_back_buys_leftover(120, 100, 6, 5)  # 使い残しでは説明できない余り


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


@pytest.mark.parametrize(
    ("signal", "spare", "raised"), [(False, 0, False), (True, 1, True), (True, 0, False)]
)
def test_a_leftover_from_the_shares_does_not_block_the_price_rise(
    game,  # noqa: F811
    signal,
    spare,
    raised,
):
    """取り分の切り捨てで数単位だけ売れ残っても、家計が止まって注文しなかった量があり、売れ残りが
    ほかの層の使い残しの内なら、売り手は売り切れたとみて値上げする（売れた量の記録は変えない）。
    合図がないか、使い残しより多く売れ残ったら今までどおり動かない（売れ残りが、ふだん持っておく
    在庫の内）。"""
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
        island.scratch.setdefault(FOOD_UNPLACED_SPARE, {})[GOOD] = spare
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
    if raised:
        assert after > before
    else:
        assert after == before


def hand_board(game, sellers, extra, spare, *, limit_below_price=False):
    """手で組んだ板（約定価格は今の値段 = 費用の下限の 2 倍）で希望価格を見直す。sellers は売り手
    ごとの (希望価格 ÷ 費用の下限, 売りの量, 売れた量)。希望価格 ÷ 費用の下限が None の売り手は、
    約定価格と、止まった家計の指値（値幅の上端）から運賃を引いた値段の真ん中に置く（約定価格より
    高く、値上げの上限より低い）。取り分で止まった家計の買えなかった量 extra と、ほかの層の使い残し
    spare を置く。止まった家計の指値は値幅の上端（limit_below_price なら約定価格の 1 つ下）。
    売り手の施設と、見直しの前の希望価格を、売り手の並びで返す。"""
    island = make_island(game)
    island.regime["economy"] = "market"
    home(game, island, 5, 6, 6000)
    factories = [
        add(
            island,
            "consumer_goods_factory",
            10,
            13,
            owner=OWNER_PRIVATE,
            accounting=ACCOUNTING_SELF,
        )
        for _ in sellers
    ]
    with_economy(game, island)
    world = WorldState(seed=1, turn=0, islands={island.id: island})
    ctx = context(game, world, "market")
    wage = factories[0].economy["wage"]
    full = unit_floor(game.defs, game.config, factories[0], GOOD, island.economy.prices, wage, 0)
    price = 2 * full  # 費用の下限より上（下限で止まらない）
    island.economy.prices[GOOD] = price
    low, high = auction.band(price, to_basis(game.config.get("market.band")))
    rates = freight.facility_rates(island, game.defs, game.config)
    book = Book()
    for f, (times, offered, _) in zip(factories, sellers, strict=True):
        f.accounting = ACCOUNTING_SELF
        f.economy["expected"] = {GOOD: 20 * Q}
        if times is None:
            ask = (price + high * (BASIS - rates.get(f.id, 0)) // BASIS) // 2
            assert price < ask < high * (BASIS - rates.get(f.id, 0)) // BASIS
        else:
            ask = round(times * full)
        f.economy["ask"][GOOD] = ask
        seller = Party(FACILITY, facility_entity(f.id), Payer(facility_entity(f.id)), facility=f)
        book.sells.append((Order(offered, ask), seller))
    volume = sum(done for _, _, done in sellers)
    buyer = Party(HOUSEHOLD, household(GENERAL), Payer(household(GENERAL)), layer=GENERAL)
    book.buys.append((Order(volume, high), buyer))
    result = auction.Result(
        price=price,
        volume=volume,
        demand=volume,
        supply=sum(offered for _, offered, _ in sellers),
        low=low,
        high=high,
        bought=[volume],
        sold=[done for _, _, done in sellers],
    )
    if extra:
        island.scratch["unplaced"] = {GOOD: extra}
        island.scratch[FOOD_UNPLACED_LIMIT] = {GOOD: price - 1 if limit_below_price else high}
        island.scratch[FOOD_UNPLACED_SPARE] = {GOOD: spare}
    before = [f.economy["ask"][GOOD] for f in factories]
    Market()._update_prices(island, ctx, {GOOD: book}, {GOOD: result})
    return factories, before


def _hand_market(game, sellers, extra, spare, *, limit_below_price=False):
    """hand_board の売り手ごとの (見直しの前, 後) の希望価格。"""
    factories, before = hand_board(game, sellers, extra, spare, limit_below_price=limit_below_price)
    return list(zip(before, [f.economy["ask"][GOOD] for f in factories], strict=True))


@pytest.mark.parametrize(("extra", "spare", "raised"), [(Q, 6, True), (4, 6, True), (Q, 5, False)])
def test_sellers_count_the_leftover_as_sold_together_or_not_at_all(
    game,  # noqa: F811
    extra,
    spare,
    raised,
):
    """同じ指値で 3 単位ずつ売れ残った売り手が 2 つあると、売れ残りの合計 6 がほかの層の使い残しの
    内ならどちらも売り切れたとみて値上げし、超えたらどちらも売れたとみない（前は買えなかった量までを
    施設の番号の若い順に売れたとみたので、買えなかった量 4 では番号の若い売り手だけが値上げした。
    ネオンの見直し #9567）。"""
    sellers = [(2, 3 * Q, 3 * Q - 3), (2, 3 * Q, 3 * Q - 3)]
    for before, after in _hand_market(game, sellers, extra, spare):
        assert (after > before) is raised
        if not raised:
            assert after == before


def test_held_back_food_below_the_price_raises_no_seller(game):  # noqa: F811
    """止まった家計の指値が約定価格より低ければ、売れ残りが使い残しの内でも売れたとみず、どの売り手
    も値上げしない（その値段では買わないので。指値が値幅の上端なら同じ板で値上げする。ネオンの確かめ
    #9642 の任意の試験）。"""
    sellers = [(2, 3 * Q, 3 * Q - 3), (2, 3 * Q, 3 * Q - 3)]
    for before, after in _hand_market(game, sellers, Q, 6, limit_below_price=True):
        assert after == before
    for before, after in _hand_market(game, sellers, Q, 6):
        assert after > before


def test_a_seller_asking_above_the_price_is_not_raised_by_the_held_back_food(game):  # noqa: F811
    """希望価格が約定価格より高くて売れ残った売り手は、止まった家計がいても売れたとみない（値上げの
    上限まで間があっても値上げしない）。同じ板で約定価格以下の端数だけ売れ残った売り手は値上げする
    （ネオンの見直し #9567）。"""
    sellers = [(2, 3 * Q, 3 * Q - 1), (None, 3 * Q, 0)]
    (cheap_before, cheap_after), (dear_before, dear_after) = _hand_market(game, sellers, Q, 1)
    assert cheap_after > cheap_before
    assert dear_after <= dear_before
