"""契約の荷の船（SH-01〜SH-10。trade.contract_carriage。公開世界の掲示板 t/25 #168、タブ 19）。

入なら、二国間契約と物の援助の荷を、手配する国の自分の船、圏の荷を積み終わって空いているほかの国の船、
外国の船の順に載せる。海運業は、板寄せの後の売れ残りからも燃料を買う。既定は切。
"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger, stock
from hakoniwa_core.economy import Payer, banks, facility_entity, funds, payer_of, power_fuel
from hakoniwa_core.economy.freight import Routes, facility_rates
from hakoniwa_core.game import load_game
from hakoniwa_core.market import auction
from hakoniwa_core.modules.market import CLEARING, FACILITY, Book, Market, Party
from hakoniwa_core.state import ACCOUNTING_SELF, OWNER_PRIVATE, Facility
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.trade import shipping_of, ships
from hakoniwa_core.units import QUANTITY_SCALE, money_of
from tests.core.test_trade import _context, run

MILLI = QUANTITY_SCALE


@pytest.fixture(scope="module")
def game():
    return load_game()


@pytest.fixture
def carriage_on(game, monkeypatch):
    monkeypatch.setitem(game.config.raw["trade"]["contract_carriage"], "enabled", True)


@pytest.fixture(scope="module")
def two_islands(game):
    """貿易の始まった 2 島（2 ターン回した）。試験ごとに写す。"""
    world = generate_world(7, 2, game.config, game.defs)
    run(game, world, 2)
    return world


def test_default_is_off(game):
    assert game.config.get("trade.contract_carriage.enabled") is False


# --- 船の燃料を板寄せの後の売れ残りから（SH-08） ---------------------------------------------


def _mine(game, island) -> Facility:
    used = {(f.x, f.y) for f in island.facilities}
    x, y = next((t.x, t.y) for t in island.tiles if (t.x, t.y) not in used and t.terrain != "sea")
    number = max(f.id for f in island.facilities) + 1
    mine = Facility(number, "mine", x, y, OWNER_PRIVATE, ACCOUNTING_SELF, built=True)
    mine.recipe = "coal"
    island.facilities.append(mine)
    return mine


def _dry(game, world, money=10**8):
    """島 1 の海運業の手元の燃料を空にし、お金を money だけ足す。返すのは島と海運業。"""
    island = world.islands[1]
    f = shipping_of(island, game.config)
    for good in game.config.get("trade.ship_fuel"):
        f.stock.pop(good, None)
    ledger.pay(island, ledger.GOV, facility_entity(f.id), money, "capital_injection")
    return island, f


def _leftovers(game, world, asks):
    """ふだんの板寄せで 1 つも売れなかった売りだけの板。asks は（財, 言い値, 量）の一覧。"""
    island = world.islands[1]
    books, results = {}, {}
    for good, ask, quantity in asks:
        mine = _mine(game, island)
        stock.add(mine.stock, good, quantity, world.turn, game.defs.goods)
        seller = Party(
            FACILITY, facility_entity(mine.id), Payer(facility_entity(mine.id)), facility=mine
        )
        books.setdefault(good, Book()).sells.append((auction.Order(quantity, ask), seller))
    for good, book in books.items():
        results[good] = auction.clear([], [o for o, _ in book.sells], island.economy.prices[good])
    return books, results


def _second_round(game, world, books, results):
    island = world.islands[1]
    ctx = _context(game, world)
    island.scratch[CLEARING] = ((ledger.GOV, None), Routes(island, game.defs))
    island.scratch["freight_household"] = 0
    rates = facility_rates(island, game.defs, game.config)
    Market()._fuel_reserves_after_clearing(island, ctx, books, results, rates, {}, {})


def test_ships_buy_leftover_fuel_at_the_sellers_ask(game, two_islands, carriage_on):
    """前のターンの値段より何倍も高い言い値でも、外国の船の運賃より安く走れるなら、言い値の安い順に、
    目標の手元（trade.fuel_turns ターン分）まで買う。約定価格と需要の記録は動かさない。"""
    world = copy.deepcopy(two_islands)
    island, f = _dry(game, world)
    price = island.economy.prices["coal"]
    turns, per_ship = (game.config.get(f"trade.{k}") for k in ("fuel_turns", "ship_fuel"))
    goal = round(ships.fleet(f) * turns * per_ship["coal"])
    near, far = goal // 4, goal * 2
    books, results = _leftovers(
        game, world, [("coal", 12 * price, far), ("coal", 10 * price, near)]
    )
    f.economy["short"] = {"coal": "price"}
    before, signal = ledger.money(island, facility_entity(f.id)), results["coal"].price
    _second_round(game, world, books, results)
    assert stock.total(f.stock, "coal") == goal
    paid = before - ledger.money(island, facility_entity(f.id))
    assert paid == money_of(10 * price, near) + money_of(12 * price, goal - near)
    assert [(t.quantity, t.amount) for t in island.trades[-2:]] == [
        (near, money_of(10 * price, near)),  # 言い値の安い売りから
        (goal - near, money_of(12 * price, goal - near)),
    ]
    assert results["coal"].price == signal and results["coal"].volume == goal
    asked = Market._consumption_result(books["coal"], results["coal"])
    assert (asked.demand, asked.volume) == (0, 0)  # 需要と品不足には数えない
    assert "coal" not in f.economy["short"]  # 足りたので、買えなかったわけを消す
    assert island.stats["trade.ship_fuel_late.coal"] == goal / MILLI


def test_leftover_fuel_is_not_bought_when_the_switch_is_off(game, two_islands):
    world = copy.deepcopy(two_islands)
    island, f = _dry(game, world)
    price = island.economy.prices["coal"]
    books, results = _leftovers(game, world, [("coal", price, 100 * MILLI)])
    _second_round(game, world, books, results)
    assert stock.total(f.stock, "coal") == 0
    assert not any(k.startswith("trade.ship_fuel_late") for k in island.stats)


def test_the_fuel_that_runs_a_ship_cheapest_goes_first(game, two_islands, carriage_on):
    """2 つの燃料は、1 隻を 1 ターン走らせる費用で比べる（1 トンの値段ではない）。"""
    world = copy.deepcopy(two_islands)
    island, f = _dry(game, world)
    per_ship = game.config.get("trade.ship_fuel")
    ask = 10 * island.economy.prices["coal"]
    # 燃料油は 1 トンの値段が石炭より高いが、走る量が少なくて済む分、1 隻の費用は安い
    dear = int(ask * per_ship["coal"] / per_ship["fuel"] * 0.9)
    assert dear > ask
    books, results = _leftovers(
        game, world, [("coal", ask, 1000 * MILLI), ("fuel", dear, 1000 * MILLI)]
    )
    _second_round(game, world, books, results)
    assert stock.total(f.stock, "coal") == 0
    assert stock.total(f.stock, "fuel") > 0
    assert ships.fuel_short(game.config, f) <= 0


def test_fuel_dearer_than_a_foreign_ship_is_left_on_the_shelf(game, two_islands, carriage_on):
    world = copy.deepcopy(two_islands)
    island, f = _dry(game, world, money=10**10)
    most = ships.most_for_fuel(island, game.defs, game.config)
    per_ship = game.config.get("trade.ship_fuel")["coal"]
    over, under = int(most / per_ship) + 1, int(most / per_ship)
    books, results = _leftovers(game, world, [("coal", over, 1000 * MILLI)])
    _second_round(game, world, books, results)
    assert stock.total(f.stock, "coal") == 0
    books, results = _leftovers(game, world, [("coal", under, 1000 * MILLI)])
    _second_round(game, world, books, results)
    assert ships.fuel_short(game.config, f) <= 0


def test_next_turns_wages_and_repayments_are_kept_back(game, two_islands, carriage_on):
    """燃料は、次のターンの賃金と返済の分を残した余りで買う。"""
    world = copy.deepcopy(two_islands)
    island, f = _dry(game, world, money=0)
    name, payer = facility_entity(f.id), payer_of(game.defs, game.config, f)
    bank = banks.bank_list(island)[0]
    banks.lend(island, bank, name, 12_000, banks.CONSTRUCTION, 12, world.turn - 1, 500)
    f.economy["wanted"] = 60
    owed = banks.debt_service(island, name, world.turn + 1)
    assert owed > 0
    kept = f.economy["wanted"] * f.economy["wage"] + owed
    price = island.economy.prices["coal"]
    ledger.pay(island, name, ledger.GOV, funds.available(island, payer) - kept, "test")
    books, results = _leftovers(game, world, [("coal", price, 1000 * MILLI)])
    _second_round(game, world, books, results)
    assert stock.total(f.stock, "coal") == 0
    ledger.pay(island, ledger.GOV, name, price // 10, "test")
    _second_round(game, world, books, results)
    assert stock.total(f.stock, "coal") == pytest.approx(MILLI // 10, abs=1)
    assert funds.available(island, payer) == pytest.approx(kept, abs=price // MILLI + 1)


def test_power_plants_take_leftover_fuel_before_ships(game, two_islands, carriage_on):
    world = copy.deepcopy(two_islands)
    island, f = _dry(game, world)
    plants = [x for x in island.facilities if power_fuel.is_thermal(game.defs, x)]
    assert plants
    for plant in plants:
        plant.workers = game.defs.facilities[plant.kind]["workers"]
        plant.operating_rate = fac.FULL
        plant.economy["target"] = fac.FULL
        ledger.pay(island, ledger.GOV, facility_entity(plant.id), 10**9, "capital_injection")
    held = {p.id: stock.total(p.stock, "coal") for p in plants}
    price = island.economy.prices["coal"]
    books, results = _leftovers(game, world, [("coal", price, 2 * MILLI)])
    _second_round(game, world, books, results)
    got = sum(stock.total(p.stock, "coal") - held[p.id] for p in plants)
    assert got == 2 * MILLI  # 発電所が先に買い、船には残らない
    assert stock.total(f.stock, "coal") == 0
