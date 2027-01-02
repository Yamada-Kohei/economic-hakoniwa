"""MI-75（W-489、military.hold_on_sale）: 軍の買いは、いま売りに出ている量の分だけお金を取り置く。
作り手のいない装備の注文が、国防費の装備の分を押さえたまま使われずに月が終わらない。"""

import copy

import pytest

from hakoniwa_core import ledger, stock
from hakoniwa_core.economy import funds
from hakoniwa_core.economy.freight import Routes
from hakoniwa_core.game import load_game
from hakoniwa_core.market.auction import Order
from hakoniwa_core.military.forces import BUDGET_PROCUREMENT
from hakoniwa_core.modules.market import (
    ARMY_LEFT_OUT,
    CLEARING,
    IMPORTED,
    STORE,
    UNPLACED,
    WANTED,
    Book,
    Market,
    Party,
    gross_cost,
)
from hakoniwa_core.modules.military import AMMUNITION, FOOD, FUEL, Military
from hakoniwa_core.units import QUANTITY_SCALE
from tests.core.test_army_bids import PLAIN, PRICE, _bought, _island, _order, _sell
from tests.core.test_recession_round1 import context
from tests.core.test_rules import add
from tests.core.test_rules import game as game  # noqa: F401

WEAPONS = "weapons"


def _switch(game, monkeypatch, hold):
    monkeypatch.setitem(game.config.get("military"), "buy_by_estimate", True)
    monkeypatch.setitem(game.config.get("military"), "hold_on_sale", hold)


@pytest.fixture(params=[True, False], ids=["on", "off"])
def arm(request, game, monkeypatch):
    _switch(game, monkeypatch, request.param)
    return request.param


@pytest.fixture
def on(game, monkeypatch):
    _switch(game, monkeypatch, True)


def _month(game, island, sells):
    """軍の並べた注文と、財ごとの売り sells で、1 か月分の板寄せをする。"""
    market, ctx = Market(), context(game, 1)
    books: dict[str, Book] = {}
    market._warehouse_orders(island, ctx, books)
    for good, rows in sells.items():
        books.setdefault(good, Book()).sells += rows
    if game.config.get("military")["hold_on_sale"]:
        market._fit_army_orders(island, books)
    held = sum(
        p.reserved
        for book in books.values()
        for _, p in book.buys
        if p.payer.item == BUDGET_PROCUREMENT
    )
    island.scratch[CLEARING] = (market._transport_entity(island, ctx), Routes(island, ctx.defs))
    results = {}
    for good in sorted(books):
        market._clear(island, ctx, good, books, {}, {}, results, {})
    market._warehouse_results(island, ctx, books, results)
    return books, results, held


def test_arms_nobody_sells_do_not_hold_the_money(game, arm):
    """部隊の武器を作る人がいない月: 切なら、武器の注文がお金を全部押さえ、売れ残っている弾薬を
    1 つも買えない。入なら、弾薬を買う。足りないわけも、予算でなく「売り手がいない」。"""
    island = _island(game, money=2_100_000)
    Military()._supplies(island, context(game, 1), {WEAPONS: 3_000_000}, {AMMUNITION: 10**9})
    _month(game, island, {AMMUNITION: [_sell(1_500_000, PRICE)]})
    assert _bought(island, AMMUNITION)[1] == (1_500_000 if arm else 0)
    why = "no_sellers" if arm else f"budget_{BUDGET_PROCUREMENT}"
    assert _bought(island, WEAPONS) == (3_000_000, 0, why)


def test_what_nobody_sells_is_still_wanted(game, arm):
    """作り手の見込みが読む「買いたかった量」は、切で注文していた量のまま（武器を作り始める人が
    いなくならない）。"""
    island = _island(game, money=2_100_000)
    Military()._supplies(island, context(game, 1), {WEAPONS: 3_000_000}, {AMMUNITION: 10**9})
    books, results, _ = _month(game, island, {AMMUNITION: [_sell(1_500_000, PRICE)]})
    ordered = sum(o.quantity for o, _ in books[WEAPONS].buys) if WEAPONS in books else 0
    left = island.scratch.get(WANTED, {}).get(WEAPONS, 0)
    assert (ordered, left) == ((0, 2_000_000) if arm else (2_000_000, 0))
    assert WEAPONS not in results or results[WEAPONS].supply == 0


def test_what_the_units_need_still_comes_first(game, on):
    """武器が少しだけ売りに出た月は、その分を先に買い、残りのお金で弾薬を買う。予算は超えない。"""
    money = 2_100_000
    island = _island(game, money=money)
    Military()._supplies(island, context(game, 1), {WEAPONS: 3_000_000}, {AMMUNITION: 10**9})
    sells = {WEAPONS: [_sell(400_000, PRICE)], AMMUNITION: [_sell(9_000_000, PRICE)]}
    _, _, held = _month(game, island, sells)
    rest = (money - gross_cost(PLAIN, 400_000, 0, 0)) * QUANTITY_SCALE // PLAIN
    assert held <= money
    assert _bought(island, WEAPONS) == (3_000_000, 400_000, "few_sellers")
    assert _bought(island, AMMUNITION)[1:] == (rest, f"budget_{BUDGET_PROCUREMENT}")
    assert island.scratch[UNPLACED][WEAPONS] == 1_600_000  # 切なら注文していた 200 万との差


def test_money_for_the_asking_price_is_kept_for_what_comes_first(game, arm):
    """武器の値札が積算の値段より高い月も、武器は切と同じだけ買える。後ろの備蓄が先にお金を使って、
    値札まで上げるお金が無くなる事はない。残りで弾薬を買えるのは、入だけ。"""
    money = 2_100_000
    island = _island(game, money=money)
    Military()._supplies(island, context(game, 1), {WEAPONS: 3_000_000}, {AMMUNITION: 10**9})
    sells = {WEAPONS: [_sell(400_000, 1_500)], AMMUNITION: [_sell(9_000_000, PRICE)]}
    _, results, held = _month(game, island, sells)
    assert held <= money
    assert (results[WEAPONS].price, _bought(island, WEAPONS)[1]) == (1_500, 400_000)
    rest = (money - gross_cost(1_500, 400_000, 0, 0)) * QUANTITY_SCALE // PLAIN
    assert _bought(island, AMMUNITION)[1] == (rest if arm else 0)


def test_arms_too_dear_to_buy_hold_no_more_than_the_estimate(game, arm):
    """武器の売りがどれも上限（今の値段の 2 倍）より高い月は、1 つも買えない。取り置くのは積算の
    値段の分だけで、2 倍の額を押さえて弾薬の注文を減らす事はない（ネオン #10490 の 2）。"""
    money = 105_000
    island = _island(game, money=money)
    Military()._supplies(island, context(game, 1), {WEAPONS: 40_000}, {AMMUNITION: 60_000})
    sells = {WEAPONS: [_sell(90_000, 2 * PRICE + 1)], AMMUNITION: [_sell(300_000, PRICE)]}
    _, _, held = _month(game, island, sells)
    assert held == gross_cost(PLAIN, 40_000, 0, 0) + gross_cost(PLAIN, 60_000, 0, 0) == money
    assert _bought(island, WEAPONS) == (40_000, 0, "limit")
    assert _bought(island, AMMUNITION)[:2] == (60_000, 60_000)


def test_what_the_budget_cannot_pay_is_not_a_shortage(game, on):
    """武器を高い値札で買ってお金が減り、弾薬の注文を減らした月: 弾薬は売りが余っているので、
    減らした分を、品不足（買いたかったのに売りの無い量）にも、作り手の値上げの上限にも数えない
    （同じ見直しの 1）。"""
    money = 105_000
    island = _island(game, money=money)
    Military()._supplies(island, context(game, 1), {WEAPONS: 40_000}, {AMMUNITION: 60_000})
    sells = {WEAPONS: [_sell(40_000, 1_800)], AMMUNITION: [_sell(300_000, PRICE)]}
    _, _, held = _month(game, island, sells)
    rest = (money - gross_cost(1_800, 40_000, 0, 0)) * QUANTITY_SCALE // PLAIN
    assert held <= money
    assert _bought(island, WEAPONS)[:2] == (40_000, 40_000)
    assert _bought(island, AMMUNITION)[1] == rest < 60_000
    assert not island.scratch.get(UNPLACED) and not island.scratch.get(ARMY_LEFT_OUT)


def test_two_orders_of_one_good_share_what_is_on_sale(game, on):
    """訓練の弾薬と備蓄の弾薬のように注文が 2 つあっても、合わせて売りに出ている量まで。"""
    island = _island(game)
    _order(game, island, AMMUNITION, 1_000)
    _order(game, island, AMMUNITION, 9_000)
    books, _, _ = _month(game, island, {AMMUNITION: [_sell(3_000, PRICE)]})
    assert [o.quantity for o, _ in books[AMMUNITION].buys] == [1_000, 2_000]
    assert _bought(island, AMMUNITION) == (9_000, 3_000, "few_sellers")


def test_goods_in_the_states_own_warehouse_are_not_on_sale(game, on):
    """国の倉庫から出した売りは、軍の注文がもう引いてある物なので、買える量に数えない。国が自分で
    燃料を売っている間は、お金が無くて出していなかった反対の注文を足さない。"""
    island = _island(game, money=1_050_000)
    needed, reserve = {WEAPONS: 3_000_000}, {FOOD: 1_000, FUEL: 1_000}
    Military()._supplies(island, context(game, 1), needed, reserve)

    def own(qty, layer=None):
        payer = funds.Payer("gov", "warehouse")
        return Order(qty, PRICE, 0), Party(STORE, "gov", payer, layer=layer)

    sells = {
        FOOD: [own(5_000, IMPORTED), _sell(400, PRICE)],
        FUEL: [own(5_000), _sell(400, PRICE)],
    }
    market, ctx = Market(), context(game, 1)
    books: dict[str, Book] = {}
    market._warehouse_orders(island, ctx, books)
    for good, rows in sells.items():
        books.setdefault(good, Book()).sells += rows
    market._fit_army_orders(island, books)
    assert [o.quantity for o, _ in books[FOOD].buys] == [400]
    assert books[FUEL].buys == []


def test_an_army_that_can_buy_all_it_wants_changes_nothing(game, arm):
    """売りも予算も足りる月は、注文も取り置きも、切と同じ。"""
    island = _island(game)
    Military()._supplies(island, context(game, 1), {WEAPONS: 3_000, FUEL: 500}, {FOOD: 1_000})
    wants = {WEAPONS: 3_000, FUEL: 500, FOOD: 1_000}
    _, results, held = _month(game, island, {good: [_sell(10_000, PRICE)] for good in wants})
    assert held == sum(gross_cost(PLAIN, qty, 0, 0) for qty in wants.values())
    assert {good: results[good].volume for good in wants} == wants
    assert not island.scratch.get(WANTED) and not island.scratch.get(UNPLACED)


def test_the_makers_see_the_same_market():
    """欲しい物が 1 つだけの国（弾薬の備蓄に何年も届かない）では、お金を回す先が無いので、どの財の
    値段も、作り手の値札も、切と同じまま。値札は、軍の指値より上へは上がらない。"""
    from tests.core.test_gate import make_world, run_with_plan
    from tests.core.test_military_forces import run_orders

    base = load_game()
    settled = make_world(base, 3, ["coal", "iron_ore"])
    run_with_plan(base, settled, 24)
    # 国庫に余裕のある国: 足りないと、軍の取り置きで公共事業の資材が買えず、空いたお金の回る先に
    # なる（24 ターンでどれだけ貯まるかは、試しの世界の動きで変わる）
    ledger.pay(settled.islands[1], ledger.CB, ledger.GOV, 1_000_000_000, "trade")
    seen = {}
    for hold in (False, True):
        game = load_game()
        game.config.raw["military"].update(buy_by_estimate=True, hold_on_sale=hold)
        world = copy.deepcopy(settled)
        island = world.islands[1]
        tile = next(
            t
            for t in island.tiles
            if t.terrain == "plain" and island.facility_at(t.x, t.y) is None and not t.population
        )
        plant = add(island, "arms_plant", tile.x, tile.y)
        plant.recipe = AMMUNITION
        reserve = {"annual": 1_200_000_000, "personnel_share": 10, "reserve": {AMMUNITION: 1_000}}
        run_orders(game, world, [("set_defense", reserve), ("recruit", {"count": 20})])
        rows = []
        for month in range(7):
            plant.economy.pop("closing", None)
            if month % 4 != 3:  # 売りの無い月もはさむ
                stock.add(plant.stock, AMMUNITION, 5 * QUANTITY_SCALE, world.turn, game.defs.goods)
            run_with_plan(game, world, 1)
            record = next(m for m in island.markets if m.good == AMMUNITION)
            ask = plant.economy["ask"][AMMUNITION]
            row = (record.price, record.volume, record.supply, ask)
            rows.append((row, dict(island.economy.prices)))
        seen[hold] = rows
    assert seen[True] == seen[False]
