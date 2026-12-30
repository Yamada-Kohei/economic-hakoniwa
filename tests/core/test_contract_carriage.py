"""契約の荷の船（SH-01〜SH-10。trade.contract_carriage。公開世界の掲示板 t/25 #168、タブ 19）。

入なら、二国間契約と物の援助の荷を、手配する国の自分の船、圏の荷を積み終わって空いているほかの国の船、
外国の船の順に載せる。海運業は、板寄せの後の売れ残りからも燃料を買う。2026-12-28 から既定
で入。
"""

from __future__ import annotations

import copy
from dataclasses import replace

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger, stock
from hakoniwa_core.diplomacy import war
from hakoniwa_core.economy import (
    GENERAL,
    Payer,
    arrears,
    banks,
    books,
    companies,
    facility_entity,
    funds,
    household,
    payer_of,
    power_fuel,
)
from hakoniwa_core.economy.freight import GoodsRate, Routes, facility_rates, fee
from hakoniwa_core.economy.start import fuel_to_buy, next_payments
from hakoniwa_core.market import auction
from hakoniwa_core.modules import trade as trade_stage
from hakoniwa_core.modules.banking import Banking
from hakoniwa_core.modules.market import CLEARING, FACILITY, Book, Market, Party
from hakoniwa_core.modules.trade import FOREIGN, check, gov_payer
from hakoniwa_core.modules.trade.carriage import _Job
from hakoniwa_core.state import (
    ACCOUNTING_SELF,
    ACCOUNTING_TREASURY,
    OWNER_PRIVATE,
    OWNER_STATE,
    Facility,
)
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.trade import (
    blocs,
    contracts,
    island_state,
    orders,
    shipping_of,
    ships,
    traders,
    traders_of,
    weight,
    world_state,
)
from hakoniwa_core.trade import cells as route_cells
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.trade import money as fxmoney
from hakoniwa_core.trade.contracts import CARRIED, FREIGHT_LOG
from hakoniwa_core.turn.relief import Relief
from hakoniwa_core.units import QUANTITY_SCALE, money_of, part, qty_for, to_basis
from tests.core.test_ship_orders import _set_money, _set_owners_spare
from tests.core.test_trade import _blockade, _context, game, run, traded  # noqa: F401
from tests.core.test_trade_charter import _empty, _round
from tests.core.trader_helpers import ensure_trader

MILLI = QUANTITY_SCALE


@pytest.fixture
def carriage_on(game, monkeypatch):  # noqa: F811
    monkeypatch.setitem(game.config.raw["trade"]["contract_carriage"], "enabled", True)


@pytest.fixture
def carriage_off(game, monkeypatch):  # noqa: F811
    monkeypatch.setitem(game.config.raw["trade"]["contract_carriage"], "enabled", False)


@pytest.fixture(scope="module")
def two_islands(game):  # noqa: F811
    """貿易の始まった 2 島（2 ターン回した）。試験ごとに写す。"""
    world = generate_world(7, 2, game.config, game.defs)
    run(game, world, 2)
    return world


def test_default_is_on(game):  # noqa: F811
    assert game.config.get("trade.contract_carriage.enabled") is True


# --- 船の燃料を板寄せの後の売れ残りから（SH-08） ---------------------------------------------


def _mine(game, island) -> Facility:  # noqa: F811
    used = {(f.x, f.y) for f in island.facilities}
    x, y = next((t.x, t.y) for t in island.tiles if (t.x, t.y) not in used and t.terrain != "sea")
    number = max(f.id for f in island.facilities) + 1
    mine = Facility(number, "mine", x, y, OWNER_PRIVATE, ACCOUNTING_SELF, built=True)
    mine.recipe = "coal"
    island.facilities.append(mine)
    return mine


def _dry(game, world, money=10**8):  # noqa: F811
    """島 1 の海運業の手元の燃料を空にし、お金を money だけ足す。返すのは島と海運業。"""
    island = world.islands[1]
    f = shipping_of(island, game.config)
    for good in game.config.get("trade.ship_fuel"):
        f.stock.pop(good, None)
    ledger.pay(island, ledger.GOV, facility_entity(f.id), money, "capital_injection")
    return island, f


def _leftovers(game, world, asks):  # noqa: F811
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


def _second_round(game, world, books, results, rate=0):  # noqa: F811
    """板寄せの後の燃料の買い足し。rate は、市場から港までの運賃の率（万分率）。"""
    island = world.islands[1]
    ctx = _context(game, world)
    island.scratch[CLEARING] = ((ledger.GOV, None), Routes(island, game.defs))
    rates = facility_rates(island, game.defs, game.config)
    island.scratch["freight_household"] = rate
    Market()._fuel_reserves_after_clearing(island, ctx, books, results, rates, {}, {})


def test_ships_buy_leftover_fuel_at_the_sellers_ask(game, two_islands, carriage_on):  # noqa: F811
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
    # 足りたので、買えなかったわけを消す。買い足しのわけ（1 つ目の言い値では足りなかった）も残さない
    assert "coal" not in f.economy["short"] and "fuel_restock_short" not in f.economy
    assert island.stats["trade.ship_fuel_late.coal"] == goal / MILLI


def test_ship_fuel_is_not_counted_as_the_reserves_of_power_plants(
    game,  # noqa: F811
    two_islands,
    carriage_on,
    monkeypatch,
):
    """海運業が売れ残りから買う燃料は、2 つの売り手に分けて頼んでも、発電所の燃料の備えの買いの控え
    （FM-97）には入らない（ネオンの見直し #10121）。"""
    monkeypatch.setitem(game.config.raw["power"], "fuel_reserve_in_demand", True)
    world = copy.deepcopy(two_islands)
    island, f = _dry(game, world)
    price = island.economy.prices["coal"]
    turns, per_ship = (game.config.get(f"trade.{k}") for k in ("fuel_turns", "ship_fuel"))
    goal = round(ships.fleet(f) * turns * per_ship["coal"])
    asks = [("coal", 12 * price, goal * 2), ("coal", 10 * price, goal // 4)]
    books, results = _leftovers(game, world, asks)
    _second_round(game, world, books, results)
    assert stock.total(f.stock, "coal") == goal
    assert sum(party.fuel_reserve for _, party in books["coal"].buys) == 2
    Market._record(island, _context(game, world), books, results, {})
    assert island.scratch[power_fuel.RESERVES] == {}


def test_leftover_fuel_is_not_bought_when_the_switch_is_off(game, two_islands, carriage_off):  # noqa: F811
    world = copy.deepcopy(two_islands)
    island, f = _dry(game, world)
    price = island.economy.prices["coal"]
    books, results = _leftovers(game, world, [("coal", price, 100 * MILLI)])
    _second_round(game, world, books, results)
    assert stock.total(f.stock, "coal") == 0
    assert not any(k.startswith("trade.ship_fuel_late") for k in island.stats)


def test_the_fuel_that_runs_a_ship_cheapest_goes_first(game, two_islands, carriage_on):  # noqa: F811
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


def test_the_fuel_pays_the_freight_of_its_own_weight(game, two_islands, carriage_on):  # noqa: F811
    """島の中の運賃は、家計の買い物の平均の率でなく、その燃料の率（重さの運賃。LF-02）で払う。1 隻を
    走らせる費用を比べる時も同じなので、値段が安くても、重くて運賃の高い燃料は後になる。"""
    world = copy.deepcopy(two_islands)
    island, f = _dry(game, world)
    turns, per_ship = (game.config.get(f"trade.{k}") for k in ("fuel_turns", "ship_fuel"))
    coal = island.economy.prices["coal"]
    oil = int(coal * per_ship["coal"] / per_ship["fuel"] * 1.2)  # 代金だけなら石炭が安い
    rate = GoodsRate(9_000, {"coal": 5_000, "fuel": 1_000})
    books, results = _leftovers(
        game, world, [("coal", coal, 1000 * MILLI), ("fuel", oil, 1000 * MILLI)]
    )
    before = ledger.money(island, facility_entity(f.id))
    _second_round(game, world, books, results, rate)
    goal = round(ships.fleet(f) * turns * per_ship["fuel"])
    assert (stock.total(f.stock, "coal"), stock.total(f.stock, "fuel")) == (0, goal)
    cost = money_of(oil, goal)
    assert before - ledger.money(island, facility_entity(f.id)) == cost + part(cost, 1_000)


def test_the_last_coins_go_to_the_fuel_they_can_buy(game, two_islands, carriage_on):  # noqa: F811
    """1 隻の費用の安い燃料を 1 単位も買えないお金でも、1 単位の安い燃料があれば、そちらを買う。"""
    world = copy.deepcopy(two_islands)
    island, f = _dry(game, world, money=0)
    f.economy["wanted"] = 0
    per_ship = game.config.get("trade.ship_fuel")
    ask = 10 * island.economy.prices["coal"]
    dear = int(ask * per_ship["coal"] / per_ship["fuel"] * 0.9)
    _set_money(island, facility_entity(f.id), (ask + dear) // 2 // MILLI)
    books, results = _leftovers(
        game, world, [("coal", ask, 1000 * MILLI), ("fuel", dear, 1000 * MILLI)]
    )
    _second_round(game, world, books, results)
    assert stock.total(f.stock, "fuel") == 0 and stock.total(f.stock, "coal") > 0


def test_fuel_dearer_than_a_foreign_ship_is_left_on_the_shelf(game, two_islands, carriage_on):  # noqa: F811
    """1 隻が 1 ターンに運ぶ荷を外国の船に頼んだ時の運賃から、船員の賃金を引いた額まで。"""
    world = copy.deepcopy(two_islands)
    island, f = _dry(game, world, money=10**10)
    capacity, speed, crew = (
        game.config.get(f"trade.{k}") for k in ("ship_capacity", "ship_speed", "ship_crew")
    )
    cells = route_cells(island, world.islands[2])
    a_turn = capacity * speed * MILLI // (2 * cells)  # 往復するので、運ぶのは航海の半分
    foreign = _round(game, world)._foreign_carrier_freight(island, world.islands[2], a_turn)
    most = foreign - crew * island.economy.average_wage
    assert ships.most_for_fuel(island, game.defs, game.config) == pytest.approx(most, abs=1)
    per_ship = game.config.get("trade.ship_fuel")["coal"]
    over, under = int(most / per_ship) + 1, int(most / per_ship)
    books, results = _leftovers(game, world, [("coal", over, 1000 * MILLI)])
    _second_round(game, world, books, results)
    assert stock.total(f.stock, "coal") == 0
    books, results = _leftovers(game, world, [("coal", under, 1000 * MILLI)])
    _second_round(game, world, books, results)
    assert ships.fuel_short(game.config, f) <= 0


def _in_debt(game, world, owed):  # noqa: F811
    """島 1 の海運業に、毎ターン owed ほど返す借りを持たせ、燃料と使えるお金を空にする。返すのは、
    島・海運業・毎ターン返す額・残す賃金。"""
    island, f = _dry(game, world, money=0)
    name = facility_entity(f.id)
    bank = banks.bank_list(island)[0]
    banks.lend(island, bank, name, 12 * owed, banks.CONSTRUCTION, 12, world.turn - 1, 500)
    f.economy["wanted"] = 60
    due = banks.debt_service(island, name, world.turn + 1)
    assert due > owed
    return island, f, due, f.economy["wanted"] * f.economy["wage"]


def _bill(game, island, f):  # noqa: F811
    """燃料の代金として用意する額（次の支払いに数える額）。運賃の率は 0 で見る（_second_round と同
    じ）。"""
    facility_rates(island, game.defs, game.config)
    island.scratch["freight_household"] = 0
    return fuel_to_buy(island, game.defs, game.config, f)


def test_next_turns_wages_are_kept_back(game, two_islands, carriage_on):  # noqa: F811
    """燃料は、次のターンの船員の賃金を残した余りで買う。"""
    world = copy.deepcopy(two_islands)
    island, f, _, wages = _in_debt(game, world, 1_000)
    payer = payer_of(game.defs, game.config, f)
    price = island.economy.prices["coal"]
    _set_money(island, facility_entity(f.id), wages)
    books, results = _leftovers(game, world, [("coal", price, 1000 * MILLI)])
    _second_round(game, world, books, results)
    assert stock.total(f.stock, "coal") == 0
    _set_money(island, facility_entity(f.id), wages + price // 10)
    _second_round(game, world, books, results)
    assert stock.total(f.stock, "coal") == pytest.approx(MILLI // 10, abs=1)
    assert funds.available(island, payer) == pytest.approx(wages, abs=price // MILLI + 1)


@pytest.mark.parametrize("spare", ["under", "over"])
def test_the_fuel_money_is_used_before_the_repayments(game, two_islands, carriage_on, spare):  # noqa: F811
    """燃料の代金として用意した額（次の支払いに数えた額）までは、返済の分を残さずに使う（SH-25）。
    用意した額を超える分は、返済の分を残した余りで買う。言い値がいくつあっても、使った分は 1 回だけ
    数える。"""
    world = copy.deepcopy(two_islands)
    island, f = _dry(game, world, money=0)
    bill = _bill(game, island, f)
    island, f, due, wages = _in_debt(game, world, 4 * bill)
    name = facility_entity(f.id)
    # under: 手元 − 賃金が返済より少なく、残す形なら 1 トンも買えない
    # over: 返済の分を残しても、用意した額の 2 倍が余る
    have = {"under": due // 2, "over": due + 2 * bill}[spare]
    _set_money(island, name, wages + have)
    price = island.economy.prices["coal"]
    # 言い値はふだんの 10 倍と 12 倍。用意した額では、目標の手元まで買えない
    goal = ships.fuel_wanted(island, game.config, f)["coal"]
    near = qty_for(bill // 2, 10 * price)
    books, results = _leftovers(
        game, world, [("coal", 10 * price, near), ("coal", 12 * price, goal)]
    )
    _second_round(game, world, books, results)
    spent = wages + have - ledger.money(island, name)
    want = {"under": bill, "over": 2 * bill}[spare]
    assert spent == pytest.approx(want, abs=2 * 12 * price // MILLI + 2)
    assert ships.fuel_short(game.config, f) > 0


def test_power_plants_take_leftover_fuel_before_ships(game, two_islands, carriage_on):  # noqa: F811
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


def _broke(game, world, owner=OWNER_PRIVATE):  # noqa: F811
    """島 1 の海運業から燃料とお金をなくす。船は出ないので、船員の賃金もいらない。民営の持ち主は
    資産を持つ層。"""
    island, f = _dry(game, world, 0)
    f.owner = owner
    for key in ("firm", "ships_wanted", orders.DUE):
        f.economy.pop(key, None)
    f.economy["wanted"] = 0
    _set_money(island, facility_entity(f.id), 0)
    return island, f


def _fund(game, world):  # noqa: F811
    """銀行の段の、次の支払いに足りないお金の手当て。返すのは島 1 の海運業の手元。"""
    island = world.islands[1]
    lent = {b: [0, 0] for b in banks.bank_list(island)}
    Banking()._working_capital(island, _context(game, world), lent)
    return ledger.money(island, facility_entity(shipping_of(island, game.config).id))


def _fuel_bill(game, island, f):  # noqa: F811
    """燃料の手元が空の船団が、trade.fuel_turns ターン走る石炭の代金を、設定の数から本体とは別に出す
    （値幅の上端の値段と、市場から石炭を運ぶ運賃で見る）。"""
    config = game.config
    turns, per_ship, band = (
        config.get(k) for k in ("trade.fuel_turns", "trade.ship_fuel", "market.band")
    )
    tons = ships.fleet(f) * turns * per_ship["coal"] / MILLI
    cost = round(tons * island.economy.prices["coal"] * (1 + band))
    facility_rates(island, game.defs, config)  # 家計の荷の率も一緒に置く
    return cost + fee(cost, island.scratch["freight_household"], "coal")


def test_the_next_payments_hold_the_fuel(game, two_islands, carriage_off, monkeypatch):  # noqa: F811
    """海運業の次の支払いに、目標の手元に足りない燃料の代金が入る。足りていれば 0、切なら入らない。
    船を注文する前に残すお金（FX-103）には 1 回だけ数える。"""
    world = copy.deepcopy(two_islands)
    island, f = _broke(game, world)
    config, turn = game.config, world.turn + 1
    payer = payer_of(game.defs, config, f)
    assert next_payments(island, game.defs, config, f) == 0  # 切: 何も払わないので、何も届かない
    kept = orders._keep(island, game.defs, config, f, payer, turn)
    monkeypatch.setitem(config.raw["trade"]["contract_carriage"], "enabled", True)
    [(good, qty)] = ships.fuel_wanted(island, config, f).items()
    need = next_payments(island, game.defs, config, f)
    assert good == "coal" and 0 < need == pytest.approx(_fuel_bill(game, island, f), rel=1e-3)
    assert orders._keep(island, game.defs, config, f, payer, turn) == kept
    stock.add(f.stock, good, qty, world.turn, game.defs.goods)
    assert next_payments(island, game.defs, config, f) == 0


@pytest.mark.parametrize("owner", [OWNER_PRIVATE, OWNER_STATE])
def test_the_owner_pays_for_the_fuel(game, two_islands, carriage_on, owner):  # noqa: F811
    """お金も燃料も尽きた海運業には、持ち主が燃料の代金を出資する。民営の持ち主が、変動費の利益を見ずに
    出すのは燃料の分までで、船員の賃金の不足は埋めない。燃料が足りていれば出さない。"""
    world = copy.deepcopy(two_islands)
    island, f = _broke(game, world, owner)
    need = fuel_to_buy(island, game.defs, game.config, f)
    assert 0 < need == pytest.approx(_fuel_bill(game, island, f), rel=1e-3)
    f.economy["wanted"], f.economy["wage"] = 10, need // 20
    wages = 10 * f.economy["wage"]
    _set_owners_spare(game, island, 100 * need)
    assert _fund(game, world) == (need if owner == OWNER_PRIVATE else need + wages)
    island, f = _broke(game, world, owner)
    f.economy["wanted"] = 10
    for good, qty in ships.fuel_wanted(island, game.config, f).items():
        stock.add(f.stock, good, qty, world.turn, game.defs.goods)
    assert _fund(game, world) == (0 if owner == OWNER_PRIVATE else wages)


@pytest.mark.parametrize("source", ["firm", "bank"])
def test_a_healthy_company_pays_for_the_fuel_itself(game, two_islands, carriage_on, source):  # noqa: F811
    """企業の預金があればそれで、稼いでいて審査に通るなら銀行の運転資金で、燃料の代金を用意する。持ち主
    の出資は、残った分だけ。"""
    world = copy.deepcopy(two_islands)
    island, f = _broke(game, world)
    name, need = facility_entity(f.id), fuel_to_buy(island, game.defs, game.config, f)
    _set_owners_spare(game, island, 0)
    assert _fund(game, world) == 0  # どこにもお金がない
    if source == "firm":
        firm = f.economy["firm"] = companies.new_firm(island, OWNER_PRIVATE, world.turn)
        _set_money(island, companies.entity(firm), 100 * need)
    else:
        f.economy["ebitda"] = [need] * game.config.get("firms.ebitda_turns")
    assert _fund(game, world) == need
    assert banks.debt_of(island, name) == (need if source == "bank" else 0)


def test_the_owner_does_not_pay_when_wages_would_eat_it_all(game, two_islands, carriage_on):  # noqa: F811
    """出しても、次のターンの賃金で全部消えて燃料に少しも届かない時は、持ち主は燃料の代金を出さない（出し
    続けても、燃料の名目で待機の船員の賃金を払うだけになる）。少しでも届くなら出す。燃料の注文より後に払
    う借りの返済と、出資のたびに減る未払いの賃金では止めない。"""
    world = copy.deepcopy(two_islands)
    island, f = _broke(game, world)
    name = facility_entity(f.id)
    need = fuel_to_buy(island, game.defs, game.config, f)
    _set_owners_spare(game, island, 100 * need)
    bank = banks.bank_list(island)[0]
    banks.lend(island, bank, name, 24 * need, banks.CONSTRUCTION, 12, world.turn - 1, 0)
    _set_money(island, name, 0)
    assert banks.debt_service(island, name, world.turn + 1) == 2 * need
    arrears.add_wages(island, name, household(GENERAL), 3 * need)
    f.economy["wanted"], f.economy["wage"] = 1, need
    assert _fund(game, world) == 0
    f.economy["wage"] = need - 1
    assert _fund(game, world) == need


def test_fuel_far_dearer_than_the_old_price_is_reached_in_a_few_turns(  # noqa: F811
    game,  # noqa: F811
    two_islands,  # noqa: F811
    carriage_on,  # noqa: F811
):
    """売り手の言い値が、品切れの間に止まっていた値段の 4 倍でも、止まった値段で見た出資を何ターンか
    重ねれば、船団が走れる燃料がそろう（出資の額は、毎ターン、まだ足りない燃料の分から出し
    直す）。"""
    world = copy.deepcopy(two_islands)
    island, f = _broke(game, world)
    price, turns = island.economy.prices["coal"], game.config.get("trade.fuel_turns")
    held = []
    for _ in range(3):
        _set_owners_spare(game, island, 10**8)
        _fund(game, world)
        books, results = _leftovers(game, world, [("coal", 4 * price, 1000 * MILLI)])
        _second_round(game, world, books, results)
        held.append(turns * (1 - ships.fuel_short(game.config, f) / (ships.fleet(f) * turns)))
    assert held[0] > 1 and held[2] > 3, held  # 船団が何ターン走れるか


@pytest.mark.parametrize("on", [False, True])
def test_ships_with_neither_fuel_nor_money_sail_again(game, traded, monkeypatch, on):  # noqa: F811
    """お金も燃料も尽きた海運業は、入なら持ち主の出した燃料の代金で、すぐにまた船を出す。切では、船が
    出ない → 賃金もいらない → 次の支払いが 0 で借りも出資も受けられない、のまま止まる。"""
    monkeypatch.setitem(game.config.raw["trade"]["contract_carriage"], "enabled", on)
    world = copy.deepcopy(traded[0])
    c = _deal(game, world, 1, 2, 30)
    island = world.islands[2]
    f = shipping_of(island, game.config)
    for good in game.config.get("trade.ship_fuel"):
        f.stock.pop(good, None)
    _set_money(island, facility_entity(f.id), 0)
    busy = []

    def feed(island):
        if island.id == c["seller"]:
            _put(game, world, c, 3 * c["qty"])
        return []

    run(game, world, 3, lambda w: busy.append(ships.busy(f)), feed)
    # 1 ターン目は、前からの航海が残っているかしだい。その銀行の段で出資を受け、2 ターン目に燃料を
    # 買って出る
    assert [load > 0 for load in busy[1:]] == [on, on]


# --- 契約の荷を 2 回に分けて積む（SH-01〜SH-05） -----------------------------------------------
# traded は、4 島が 1 つの貿易圏（通貨は島 1 の物）に入って 36 ターン回した世界。


def _deal(game, world, seller, buyer, units, *, currency=1, price=1_000, good="coal", **more):  # noqa: F811
    """このターンから毎ターン units を届ける契約を足し、売り手の国の倉庫に荷を 3 ターン分置く。"""
    c = {
        "id": 900 + len(contracts.contracts(world)),
        "seller": seller,
        "buyer": buyer,
        "proposer": seller,
        "good": good,
        "qty": units * MILLI,
        "price": price,
        "currency": currency,
        "turns": 99,
        "state": contracts.ACTIVE,
        "created": world.turn,
        "start": world.turn + 1,
        "end": world.turn + 100,
        "delivered": 0,
        "paid": 0,
        "short": 0,
        "delivery": contracts.MARKET,
        **more,
    }
    contracts.contracts(world).append(c)
    _put(game, world, c, 3 * c["qty"])
    for island in (world.islands[seller], world.islands[buyer]):
        if island.id != currency:
            fxrates.ensure(world, island, currency)
    return c


def _put(game, world, c, qty):  # noqa: F811
    """売り手の国の倉庫の、契約の財をちょうど qty にする。"""
    warehouse = world.islands[c["seller"]].warehouse
    stock.take_batches(warehouse, c["good"], stock.total(warehouse, c["good"]))
    stock.add(warehouse, c["good"], qty, world.turn, game.defs.goods)


def _purse(world, island_id, currency, amount):
    """政府が契約に使えるお金を、ちょうど amount にする（外貨は手持ち、自国の通貨は国庫の空き）。"""
    island = world.islands[island_id]
    if island_id == currency:
        spare = funds.available(island, gov_payer()) - amount
        assert spare >= 0
        funds.commit(island, gov_payer(), spare)
        return
    more = amount - fxmoney.holding(island, ledger.GOV, currency)
    ends = (currency, ledger.CB), (island_id, ledger.GOV)
    source, target = ends if more > 0 else ends[::-1]
    fxmoney.transfer(world, currency, source, target, abs(more), "trade")


def _idle(game, world, island_id, load):  # noqa: F811
    """島の船の空きを、重さ load（1000 分の 1 トン）だけにする（ほかはどこかへ出ている）。"""
    f = shipping_of(world.islands[island_id], game.config)
    f.economy["busy"] = {}
    spare = ships.free(game.config, f) - load
    assert spare >= 0
    ships.occupy(f, 10**9, spare)


def _cheapest(game, world, island_id):  # noqa: F811
    """島 island_id の船の運賃を、どの島の船よりも安くする（育った世界の運賃の並びによらない）。"""
    for island in world.islands.values():
        rate = 200 if island.id == island_id else 400
        shipping_of(island, game.config).economy["rate"] = rate


def _load(game, world, between=None):  # noqa: F811
    """このターンの契約の荷だけを積む（圏の市場は開かない）。between は、1 回目の後に見る事。"""
    r = _round(game, world)
    r._contracts()
    if between is not None:
        between(r)
    r.carriage.finish()
    return r


def _loads(c):
    """契約の荷を運んだ船の国と量。"""
    return [(carrier, qty) for carrier, qty, _ in c.get(CARRIED, {}).get("loads", [])]


@pytest.mark.parametrize(("cheap", "dear"), [(1, 4), (4, 1)])
def test_cargo_goes_on_own_ships_then_idle_ships_then_a_foreign_ship(  # noqa: F811
    game,  # noqa: F811
    traded,  # noqa: F811
    carriage_on,  # noqa: F811
    cheap,
    dear,
):
    """自分の船 → 空いているほかの国の船（運賃の安い順。売り手の国が先でも、島の番号順でもない）→
    外国の船。運賃は、手配する買い手の国が契約の通貨で払いきる。"""
    world = copy.deepcopy(traded[0])
    for i, rate in ((cheap, 200), (dear, 400)):
        shipping_of(world.islands[i], game.config).economy["rate"] = rate
    c = _deal(game, world, 1, 2, 90)
    _purse(world, 2, 1, 10**6)
    for i, load in ((1, 5_000), (2, 5_000), (4, 5_000)):
        _idle(game, world, i, load)
    _empty(game, world, 3)
    before = {i: dict(world.islands[i].stats) for i in world.islands}
    r = _load(game, world)
    room = 20 * MILLI  # 5 トンの空きで、隣の島（1 区画）へ 1 ターンに 4 回運べる
    assert _loads(c) == [(2, room), (cheap, room), (dear, room), (FOREIGN.id, 30 * MILLI)]
    assert (c["delivered"], c["short"]) == (90 * MILLI, 0)
    assert r.islands[2].unpaid == 0
    freights = {carrier: freight for carrier, _, freight in c[CARRIED]["loads"]}
    spent = 10**6 - fxmoney.holding(world.islands[2], ledger.GOV, 1)
    assert spent == money_of(1_000, 90 * MILLI) + freights[1] + freights[4] + freights[FOREIGN.id]
    for i in (1, 4):
        got = world.islands[i].stats["trade.charter_income"]
        assert got > before[i].get("trade.charter_income", 0)
    foreign = world.islands[2].stats["trade.foreign_load"]
    assert foreign - before[2].get("trade.foreign_load", 0) == weight(game.defs, "coal", 30 * MILLI)


def test_goods_counted_one_by_one_stay_whole_on_every_ship(game, traded, carriage_on):  # noqa: F811
    """1 つずつ数える財（MK-52。自動車）は、船ごとに 1 台の倍だけ載せる。船の空きの端は次の船に回さ
    ず、残りを次の船に載せる。"""
    world = copy.deepcopy(traded[0])
    c = _deal(game, world, 1, 2, 6, good="automobile", price=100_000)
    _purse(world, 2, 1, 10**7)
    # 隣の島へは 1 ターンに 4 回運べる（1 台 0.06 トン）ので、船の空きは 2.7 台と 1.9 台
    for i, load in ((2, 40), (1, 28)):
        _idle(game, world, i, load)
    for i in (3, 4):
        _empty(game, world, i)
    _load(game, world)
    assert _loads(c) == [(2, 2 * MILLI), (1, MILLI), (FOREIGN.id, 3 * MILLI)]
    assert (c["delivered"], c["short"]) == (6 * MILLI, 0)


def test_a_ship_dearer_than_the_foreign_ship_is_not_borrowed(game, traded, carriage_on):  # noqa: F811
    world = copy.deepcopy(traded[0])
    c = _deal(game, world, 1, 2, 60)
    _purse(world, 2, 1, 10**6)
    for i in (2, 3):
        _empty(game, world, i)
    r = _round(game, world)
    foreign = r._foreign_carrier_freight(world.islands[2], world.islands[1], 60 * MILLI)
    for i in (1, 4):
        shipping_of(world.islands[i], game.config).economy["rate"] = 2 * foreign // 60
    _load(game, world)
    assert _loads(c) == [(FOREIGN.id, 60 * MILLI)]


def test_ships_wait_until_the_bloc_cargo_is_loaded(game, traded, carriage_on):  # noqa: F811
    """圏の市場が開く前は、ほかの国の船に触らない。待つ分の荷・お金・港の枠は取り分けてあり、国庫直轄の
    商社のほかの買い物や、番号の後ろの契約には使わせない。"""
    world = copy.deepcopy(traded[0])
    c = _deal(game, world, 1, 2, 60)
    _purse(world, 2, 1, 10**6)
    _cheapest(game, world, 1)
    _empty(game, world, 2)
    busy = {i: ships.busy(shipping_of(world.islands[i], game.config)) for i in (1, 3, 4)}

    def between(r):
        assert _loads(c) == [] and c["delivered"] == 0
        assert {
            i: ships.busy(shipping_of(world.islands[i], game.config)) for i in (1, 3, 4)
        } == busy
        assert r.carriage.held_goods[(1, "coal")] == 60 * MILLI
        assert r.islands[1].port_used == weight(game.defs, "coal", 60 * MILLI)
        island = world.islands[2]
        held = 10**6 - r._fx_left(island, ledger.GOV, 1)
        job = r.carriage.jobs[0]
        assert held == money_of(1_000, 60 * MILLI) + r.carriage.expected(job, 60 * MILLI)

    r = _load(game, world, between)
    assert _loads(c) == [(1, 60 * MILLI)]
    assert not any(r.held_fx.values()) and not any(r.carriage.held_goods.values())
    # 出した荷の分だけが港の枠に残る
    assert r.islands[1].port_used == weight(game.defs, "coal", 60 * MILLI)


def _one_bloc_cargo(game, world, seller, buyer, good, qty):  # noqa: F811
    """圏の市場に出る荷を、seller の商社が持っている good を、buyer の商社が qty だけ買う 1 つにする
    （育った世界で何が売り買いされているか、商社が残っているかによらない）。"""
    [bloc] = blocs.blocs(world)
    for island in world.islands.values():
        for trader in traders_of(island, game.config):
            traders.goods_of(trader).clear()
    # どちらの島でも、前の商社が倒産していれば新たに開く。前からの在庫も残さない。
    out, into = (ensure_trader(game, world.islands[i], world.turn + 1) for i in (seller, buyer))
    out.stock.pop(good, None)
    into.stock.pop(good, None)
    stock.add(out.stock, good, qty, world.turn, game.defs.goods)
    item = traders.entry(out, good)
    item.update({"dir": traders.EXPORT, "bx": bloc["id"], "x": qty, "held": [qty, 1]})
    traders.entry(into, good).update({"dir": traders.IMPORT, "bm": bloc["id"], "m": qty})
    # 圏での値段は港の使用料より十分に高く、買い手の島では運賃を払っても引き合う。
    bloc["prices"][good] = 10_000
    world.islands[buyer].economy.prices[good] = 100_000


@pytest.mark.parametrize(
    ("units", "scarce", "split"),
    [(99, "port", False), (99, "port", True), (60, "fx", False)],
    ids=["port", "port-split", "fx"],
)
def test_the_bloc_market_leaves_what_the_contract_set_aside(  # noqa: F811
    game,  # noqa: F811
    traded,  # noqa: F811
    carriage_on,  # noqa: F811
    monkeypatch,
    units,
    scarce,
    split,
):
    """間に圏の市場が開いても、船を待つ契約に取り分けた積む港の枠と外貨は残る。圏の荷が使うのは港の枠の
    残りだけ、買い手の国庫直轄の商社が使うのは外貨の残りだけ。split は、商社の外貨を政府のほかの外貨
    と分けて持つ形（FX-115。商社は契約の外貨に手が届かないので、外貨の取り分けは分けない形で見る）。"""
    monkeypatch.setitem(game.config.raw["fx"], "split_treasury_trade", split)

    # 買い手は、商社のある外国（育った世界で、商社がつぶれている島がありうる）
    buyer = next(i for i in (2, 4) if traders_of(traded[0].islands[i], game.config))

    def bloc_market(signed, left):
        """圏の市場で使った売り手の港の枠と買い手の外貨、契約。left は、買い手の外貨のうち、契約の
        代金と運賃の見込みを除いた残り。"""
        world = copy.deepcopy(traded[0])
        island = world.islands[buyer]
        _one_bloc_cargo(game, world, 3, buyer, "wood", 10 * MILLI)
        for trader in traders_of(island, game.config):
            trader.owner, trader.accounting = OWNER_STATE, ACCOUNTING_TREASURY
        c = _deal(game, world, 3, buyer, units)
        for i in (buyer, 3):
            _empty(game, world, i)
        r = _round(game, world)
        job = _Job(c, world.islands[3], island, island, c["qty"], 1)
        need = money_of(c["price"], c["qty"]) + r.carriage.expected(job, c["qty"])
        _purse(world, buyer, 1, need + left)
        if split:
            fxmoney.move(world, island, 1, ledger.GOV, fxmoney.GOV_POCKET, left, "fx_treasury")
        if not signed:
            contracts.contracts(world).remove(c)

        def purse():
            """買い手の政府の、契約の分と貿易の分を合わせた外貨。"""
            holders = ledger.GOV, fxmoney.GOV_POCKET
            return sum(fxmoney.holding(island, h, 1) for h in holders)

        before = purse()
        r._contracts()
        loaded = r.islands[3].port_used
        r._blocs()
        used = {"port": r.islands[3].port_used - loaded, "fx": before - purse()}
        r.carriage.finish()
        return used, c

    # 外貨の残りは、圏の荷を全部買うと使う額の半分
    left = bloc_market(False, 10**9)[0]["fx"] // 2
    free, _ = bloc_market(False, left)
    kept, c = bloc_market(True, left)
    # 売り手の港は 1 ターンに 100 トンまで（圏の荷の重さは、財ごとに 0.001 トンまで切り上がる）
    room = {"port": (100 - units) * MILLI + 10, "fx": left}[scarce]
    assert 0 < kept[scarce] <= room < free[scarce]
    assert (c["delivered"], c["short"]) == (units * MILLI, 0)


def test_money_left_by_one_contract_carries_the_next(game, traded, carriage_on):  # noqa: F811
    """前の契約が見込みより安い船に載って余った外貨は、同じターンに、後ろの契約が使う。"""
    world = copy.deepcopy(traded[0])
    first, second = _deal(game, world, 1, 2, 60), _deal(game, world, 3, 2, 10)
    _empty(game, world, 2)
    r = _round(game, world)
    job = _Job(first, world.islands[1], world.islands[2], world.islands[2], first["qty"], 1)
    _purse(world, 2, 1, money_of(1_000, first["qty"]) + r.carriage.expected(job, first["qty"]))
    waits = []
    _load(game, world, lambda r: waits.extend(job.goods for job in r.carriage.jobs))
    assert waits == [60 * MILLI, 0]  # 1 回目では、後ろの契約の分のお金がない
    assert (first["delivered"], second["delivered"]) == (60 * MILLI, 10 * MILLI)
    assert FOREIGN.id not in {carrier for carrier, _ in _loads(first) + _loads(second)}


def test_a_contract_that_cannot_pay_freight_does_not_hold_the_goods(game, traded, carriage_on):  # noqa: F811
    """代金しか払えない契約は、荷も港の枠も取り分けない。同じ荷を待つ後ろの契約が使える。"""
    world = copy.deepcopy(traded[0])
    poor = _deal(game, world, 1, 2, 60)
    rich = _deal(game, world, 1, 4, 60)
    _put(game, world, rich, 60 * MILLI)  # 2 つの契約に、1 つの分の荷しかない
    _purse(world, 2, 1, 0)
    _purse(world, 4, 1, 10**6)
    for i in (2, 4):
        _empty(game, world, i)

    def between(r):
        assert r.carriage.held_goods == {(1, "coal"): 60 * MILLI}
        assert [job.goods for job in r.carriage.jobs] == [0, 60 * MILLI]

    _load(game, world, between)
    assert poor["delivered"] == 0 and rich["delivered"] == 60 * MILLI


@pytest.mark.parametrize("why", ["money", "freight", "fx"])
def test_what_stopped_the_cargo_is_told_apart(game, traded, carriage_on, why):  # noqa: F811
    """お金で止まったわけ: 代金だけでも足りない（money）、運賃を足すと足りない（freight）、自国の通
    貨なら足りるのに外貨を買えなかった（fx）。どれも、払いきれる分だけを届けて、払い漏らさない。"""
    world = copy.deepcopy(traded[0])
    currency = 1 if why == "fx" else 2
    price = {"money": 40_000, "freight": 1_000, "fx": 1_000}[why]
    c = _deal(game, world, 1, 2, 60, currency=currency, price=price)
    for i in world.islands:
        _empty(game, world, i)
    r = _round(game, world)
    due = money_of(price, 60 * MILLI)
    freight = r._foreign_carrier_freight(world.islands[2], world.islands[1], 60 * MILLI)
    _purse(world, 2, currency, {"money": due // 2, "freight": due + freight // 2, "fx": due}[why])
    if why == "fx":
        assert funds.available(world.islands[2], gov_payer()) > 2 * (due + freight)
    r = _load(game, world)
    assert c["short_why"] == why
    assert 0 < c["delivered"] < 60 * MILLI
    assert c["delivered"] + c["short"] == 60 * MILLI
    assert r.islands[2].unpaid == 0


def _with_margin(game, freight):  # noqa: F811
    """運賃の見込みに足す余裕（値段が 1 ターンに動ける幅、端数は切り捨て）を足した額。"""
    return freight + part(freight, to_basis(game.config.get("market.band")))


def test_a_steady_contract_is_not_short_while_the_freight_rises(game, traded, carriage_on):  # noqa: F811
    """借りた船の運賃が毎月上がっても、代金と運賃を払える契約の荷は残らない。前のターンと同じ額だけを用意
    すると、上がった分の外貨が毎月足りず、少しずつ残る。"""
    world = copy.deepcopy(traded[0])
    c = _deal(game, world, 1, 2, 60)
    _empty(game, world, 2)
    freights = []

    def feed(island):
        if island.id == 1:
            _put(game, world, c, 2 * c["qty"])
        return []

    def each(w):
        assert (c["short"], w.turn) == (0, w.turn)
        freights.append(sum(freight for _, _, freight in c[CARRIED]["loads"]))

    run(game, world, 8, each, extra=feed)
    assert freights[-1] > 1.1 * freights[0]  # 8 か月で、1 か月の余裕より大きく上がる


def test_the_freight_forecast_does_not_sink_when_money_runs_out(game, traded, carriage_on):  # noqa: F811
    """運賃を払えないターンが続いても、記録には「残りを全部運ぶのに要る運賃」が残る。払えた額（0）を
    残すと見込みが下がり、用意する外貨も減って、いつまでも運べない。"""
    world = copy.deepcopy(traded[0])
    c = _deal(game, world, 1, 2, 60)
    for i in world.islands:
        _empty(game, world, i)
    _purse(world, 2, 1, 0)
    full = _round(game, world)._foreign_carrier_freight(
        world.islands[2], world.islands[1], 60 * MILLI
    )
    full = fxrates.to_foreign(world.islands[2], 1, full)
    turns = game.config.get("trade.contract_carriage.freight_turns")
    for n in range(turns + 2):
        r = _load(game, world)
        assert c["delivered"] == 0
        assert c[FREIGHT_LOG] == [[full, 60 * MILLI]] * min(n + 1, turns)
        world.turn += 1
    ready = _with_margin(game, full)
    dues = {}
    freights = r.carriage.add_freight_dues([c], dues)
    assert dues == {2: {1: ready}} and freights == {(2, 1): ready}


def test_the_forecast_follows_a_rising_freight(game, traded, carriage_on):  # noqa: F811
    """見込みは、直近の平均（荷の量で重みを付ける）と前のターンの高いほうに、値段が 1 ターンに動ける
    幅の余裕を足した額。記録がなければ外国の船の運賃で見る。"""
    world = copy.deepcopy(traded[0])
    c = _deal(game, world, 1, 2, 60)
    carriage = _round(game, world).carriage
    job = _Job(c, world.islands[1], world.islands[2], world.islands[2], c["qty"], 1)
    first = carriage.expected(job, 60 * MILLI)
    assert first == _with_margin(game, carriage._foreign(job).freight(60 * MILLI))
    c[FREIGHT_LOG] = [[1_000, 10 * MILLI], [3_000, 10 * MILLI]]
    assert carriage.expected(job, 20 * MILLI) == _with_margin(game, 6_000)  # 上がる間は前のターン
    c[FREIGHT_LOG] = [[10_000, 50 * MILLI], [1_000, 10 * MILLI]]  # 下がったら、合計 ÷ 荷の合計
    assert carriage.expected(job, 60 * MILLI) == _with_margin(game, 11_000)


def test_freight_is_set_aside_only_for_contracts_that_move(game, traded, carriage_on, monkeypatch):  # noqa: F811
    """計算し直しで外した国（タブ 12 GT-54）との契約は、この月は動かないので、運賃も用意しない。"""
    asked = []  # 契約のために用意する外貨
    reserve = trade_stage._Round._from_reserve

    def seen(self, island, currency, amount):
        asked[-1].append(amount)
        return reserve(self, island, currency, amount)

    monkeypatch.setattr(trade_stage._Round, "_from_reserve", seen)
    for sellers, out in (((1,), ()), ((1, 3), ()), ((1, 3), (3,))):
        world = copy.deepcopy(traded[0])
        contracts.contracts(world).clear()
        for seller in sellers:
            _deal(game, world, seller, 2, 60)
        _idle(game, world, 2, 0)
        relief = Relief(no_trade=frozenset(out))
        asked.append([])
        trade_stage._Round(world, replace(_context(game, world), relief=relief))._fx()
    [alone], [both], [left] = asked
    price = money_of(1_000, 60 * MILLI)
    assert left == alone > price  # 代金と運賃
    assert both > alone + price


@pytest.mark.parametrize("split", [False, True], ids=["one", "split"])
def test_the_freight_is_covered_from_the_trade_part_too(  # noqa: F811
    game,  # noqa: F811
    traded,  # noqa: F811
    carriage_on,  # noqa: F811
    monkeypatch,
    split,
):
    """国庫直轄の商社の外貨を分けて持つ形（FX-115）でも、外国の船の運賃は契約の代金と同じ扱い:
    政府の分に外貨が無ければ、貿易の分から回して払い、荷は止まらない。"""
    monkeypatch.setitem(game.config.raw["fx"], "split_treasury_trade", split)
    world = copy.deepcopy(traded[0])
    contracts.contracts(world).clear()
    home = world.islands[2]
    for trader in traders_of(home, game.config):
        trader.owner, trader.accounting = OWNER_STATE, ACCOUNTING_TREASURY
    c = _deal(game, world, 1, 2, 60)
    for i in (1, 2, 3, 4):  # どの国の船も空いていないので、外国の船で運ぶ
        _empty(game, world, i)
    price = money_of(c["price"], c["qty"])
    _purse(world, 2, 1, 5 * price)
    if split:
        fxmoney.move(world, home, 1, ledger.GOV, fxmoney.GOV_POCKET, 5 * price, "fx_treasury")
        island_state(home)[fxmoney.SPLIT] = 1  # もう分けて持っている
    r = _round(game, world)
    r._fx()
    record = r.contract_fx[(2, 1)]
    assert record.need > price  # 代金と運賃の見込み
    assert record.had >= record.need and record.reserve == record.short() == 0
    assert fxmoney.holding(home, ledger.GOV, 1) >= record.need
    r._contracts()
    r.carriage.finish()
    assert (c["delivered"], c["short"]) == (c["qty"], 0)
    assert r.islands[2].ship_short  # 外国の船に回した


def test_ships_are_short_only_when_no_country_could_carry(game, traded, carriage_on, monkeypatch):  # noqa: F811
    """海運業の「船が足りない」は、外国の船に回した分と、船がなくて運べなかった分だけ（SH-05）。"""
    for case in ("borrowed", "foreign", "poor", "none"):
        world = copy.deepcopy(traded[0])
        c = _deal(game, world, 1, 2, 60)
        _purse(world, 2, 1, 0 if case == "poor" else 10**6)
        _empty(game, world, 2)
        if case != "borrowed":
            for i in (1, 3, 4):
                _empty(game, world, i)
        foreign = game.config.raw["trade"]["foreign_carrier"]
        monkeypatch.setitem(foreign, "enabled", case != "none")
        here = _load(game, world).islands[2]
        assert here.ship_short is (case in ("foreign", "none")), case
        assert (here.ship_short_load > 0) is (case in ("foreign", "none")), case
        assert c.get("short_why") == {"poor": "fx", "none": "ships"}.get(case), case


@pytest.mark.parametrize("over", [0, 1])
def test_a_jammed_port_borrows_no_ships_and_asks_for_none(game, traded, carriage_on, over):  # noqa: F811
    """買い手の港で、1 ターンに積み下ろしできる重さより多い荷が下ろされるのを沖で待っている間は、ほ
    かの国は船を貸さない（貸した船も沖で待ち続ける）。外国の船に回しても「船が足りない」に数えない
    （船を足しても、沖で待つ船が増えるだけ）。"""
    room = ships.island_capacity(traded[0].islands[2], game.config) * MILLI
    for lent in (True, False):
        world = copy.deepcopy(traded[0])
        c = _deal(game, world, 1, 2, 60)
        _purse(world, 2, 1, 10**6)
        _cheapest(game, world, 1)
        for i in (2,) if lent else world.islands:
            _empty(game, world, i)
        now = world.turn + 1  # 貿易の段のターン
        world_state(world)["shipments"] = [
            {"id": 10**9, "to": 2, "arrive": now, "load": room + over},
            {"id": 10**9 + 1, "to": 2, "arrive": now + 1, "load": room},  # まだ海の上
            {"id": 10**9 + 2, "to": 1, "arrive": now, "load": room},  # 売り手の港の沖
        ]
        here = _load(game, world).islands[2]
        assert _loads(c) == [(1 if lent and not over else FOREIGN.id, 60 * MILLI)]
        assert here.ship_short is (not lent and not over)


def test_ships_without_fuel_are_not_short_of_ships(game, traded, carriage_on):  # noqa: F811
    """燃料があれば自分の空いた船で運べた分は、外国の船に回しても「船が足りない」に数えない（SH-05）。
    空いた船は、契約が 2 つあっても 1 回だけ数える。"""
    config = game.config
    for units, short in ((20, False), (40, True)):  # 毎ターン、2 つの契約で 2 倍を届ける
        world = copy.deepcopy(traded[0])
        for _ in range(2):
            _deal(game, world, 1, 2, units)
        _purse(world, 2, 1, 10**7)
        for i in (1, 3, 4):
            _empty(game, world, i)
        buyer, seller = world.islands[2], world.islands[1]
        f = shipping_of(buyer, config)
        for good in config.get("trade.ship_fuel"):
            f.stock.pop(good, None)
        r = _round(game, world)
        # 空いている船は、40 単位を運べる分
        load = weight(game.defs, "coal", 40 * MILLI)
        _idle(game, world, 2, r._held_by(buyer, seller, load))
        here = _load(game, world).islands[2]
        carried = [_loads(c) for c in contracts.contracts(world)[-2:]]
        assert carried == [[(FOREIGN.id, units * MILLI)]] * 2
        assert here.ship_short is short, units
        # 足りないのは 2 つ目の契約の分だけ
        need = load * 2 * route_cells(buyer, seller) // config.get("trade.ship_speed")
        assert here.ship_short_load == (need if short else 0)


def test_a_third_countrys_ship_is_paid_at_its_own_rate(game, traded, carriage_on):  # noqa: F811
    """契約の通貨を使ったことのない国の船でも、運賃を 1 対 1 で直さない。使った時だけ、その国にレー
    トを置く。"""
    world = copy.deepcopy(traded[0])
    c = _deal(game, world, 1, 2, 60, currency=2, price=100)
    lender = world.islands[4]
    assert not fxrates.has_rate(lender, 2)
    fxrates.rates(lender)["1"] = 50_000  # 島 4 の通貨は、島 1 の通貨の 5 分の 1 の値打ち
    fxrates.rates(world.islands[2])["1"] = 10_000
    for i in (1, 2, 3):
        _empty(game, world, i)
    r = _load(game, world)
    [(carrier, qty, freight)] = c[CARRIED]["loads"]
    assert (carrier, qty) == (4, 60 * MILLI)
    assert fxrates.rate(lender, 2) == 50_000
    own = r._freight(lender, world.islands[2], world.islands[1], weight(game.defs, "coal", qty))
    assert freight == own // 5


def test_the_sender_pays_the_freight_of_aid(game, traded, carriage_on):  # noqa: F811
    """物の援助の運賃は、送る国が自国の通貨で払い、国の消費（政府の運賃）に数える（SH-02）。"""
    world = copy.deepcopy(traded[0])
    donor, taker = world.islands[1], world.islands[2]
    payload = {"partner": 2, "good": "coal", "quantity": 60, "turns": 8}
    contracts.aid(world, donor, payload, world.turn)
    c = contracts.contracts(world)[-1]
    _put(game, world, c, c["qty"])
    _empty(game, world, 1)
    money = ledger.money(taker, ledger.GOV)
    before = books.sector(donor, books.GOVERNMENT).get("freight", 0)
    _load(game, world)
    [(carrier, qty, freight)] = c[CARRIED]["loads"]
    assert carrier in (2, 3, 4) and qty == 60 * MILLI and freight > 0
    assert ledger.money(taker, ledger.GOV) == money
    port = ships.fee_for(donor, game.config, weight(game.defs, "coal", qty))
    assert books.sector(donor, books.GOVERNMENT)["freight"] - before == freight + port


def _spent_on_cargo(island):
    """国の倉庫の仕入れ（売り手が払う運賃を足す所）と、政府の運賃（積む港の使用料を足す所）。"""
    return (
        books.sector(island, books.WAREHOUSE).get("purchases", 0),
        books.sector(island, books.GOVERNMENT).get("freight", 0),
    )


def test_a_seller_who_carries_pays_from_the_price(game, traded, carriage_on):  # noqa: F811
    """売り手が運ぶ契約: 値段は運賃込みで、買い手は代金だけを払う。売り手は受け取る代金から運賃を払
    い、国の倉庫の仕入れの費用に数える。手持ちがなくても、代金で運賃を払えるだけ運ぶ。"""
    world = copy.deepcopy(traded[0])
    c = _deal(game, world, 1, 2, 60, currency=2, price=3_000, carriage=contracts.BY_SELLER)
    for i in world.islands:
        _empty(game, world, i)
    _purse(world, 1, 2, 0)
    before = _spent_on_cargo(world.islands[1])
    dues = {}
    _round(game, world).carriage.add_freight_dues([c], dues)
    assert dues == {}  # 運賃は受け取る代金で払えるので、外貨を買わない
    r = _load(game, world)
    [(carrier, qty, freight)] = c[CARRIED]["loads"]
    assert (carrier, qty) == (FOREIGN.id, 60 * MILLI)
    assert r.islands[1].unpaid == r.islands[2].unpaid == 0
    left = fxmoney.holding(world.islands[1], ledger.GOV, 2)
    assert left == money_of(3_000, qty) - freight
    load = weight(game.defs, "coal", qty)
    own = r._foreign_carrier_freight(world.islands[2], world.islands[1], load, world.islands[1])
    port = ships.fee_for(world.islands[1], game.config, load)
    after = _spent_on_cargo(world.islands[1])
    assert [b - a for a, b in zip(before, after, strict=True)] == pytest.approx([own, port], abs=2)
    # 代金が運賃に足りない契約は、足りない分だけ外貨を用意する。そのお金がなければ、少しも運べない
    c["price"] = 100
    freights = _round(game, world).carriage.add_freight_dues([c], dues)
    assert freights == {(1, 2): _with_margin(game, freight)}
    assert dues == {1: {2: _with_margin(game, freight) - money_of(100, qty)}}
    _purse(world, 1, 2, 0)
    _load(game, world)
    assert (c["short_why"], c["short"]) == ("fx", 60 * MILLI)  # 国庫にはあるが、外貨がない
    _purse(world, 1, 1, 0)
    _load(game, world)
    assert (c["short_why"], c["short"]) == ("freight", 60 * MILLI)


def test_the_record_shows_the_freight_that_own_ships_really_got(game, traded, carriage_on):  # noqa: F811
    """自分の船の運賃は、代金を払った残りのお金で払えるだけ。画面に出す記録も、払えた額にする。"""
    world = copy.deepcopy(traded[0])
    c = _deal(game, world, 1, 2, 10, currency=2)
    ships.occupy(shipping_of(world.islands[2], game.config), 10**9, 0)
    _purse(world, 2, 2, money_of(1_000, 10 * MILLI) + 5)
    r = _load(game, world)
    assert c[CARRIED]["loads"] == [[2, 10 * MILLI, 5]]
    assert r.islands[2].unpaid > 0


@pytest.mark.parametrize(
    ("waits_for", "delivered", "margin", "over"),
    [(60, 60, True, 0), (0, 60, True, 1), (0, 60, False, 0), (0, 0, False, 1)],
)
def test_a_seller_in_the_red_waits_only_for_what_the_price_can_pay(  # noqa: F811
    game,  # noqa: F811
    traded,  # noqa: F811
    carriage_on,  # noqa: F811
    waits_for,
    delivered,
    margin,
    over,
):
    """売り手の国庫の手持ちが、ほかに取り置いた額より少ない時は、受け取る代金からその足りない分を引い
    た残りで運賃の見込みと港の使用料を払いきれる契約だけが、荷と港の枠を取り分ける。積む時は、見込み
    でなく実際の運賃を払いきれればよい。"""
    world = copy.deepcopy(traded[0])
    c = _deal(game, world, 1, 2, 60, price=9_000, carriage=contracts.BY_SELLER)
    for i in world.islands:
        _empty(game, world, i)
    _purse(world, 2, 1, 10**6)
    carriage = _round(game, world).carriage
    job = _Job(c, world.islands[1], world.islands[2], world.islands[1], c["qty"], 1)
    freight = carriage._foreign(job).freight(job.want)
    costs = _with_margin(game, freight) if margin else freight
    costs += carriage._port_fee(job, job.want)
    _purse(world, 1, 1, 0)
    lack = money_of(9_000, job.want) - costs + over
    shipping = shipping_of(world.islands[1], game.config)
    ledger.pay(world.islands[1], ledger.GOV, facility_entity(shipping.id), lack, "test")
    waits = []
    _load(game, world, lambda r: waits.append(r.carriage.jobs[0].goods))
    assert waits == [waits_for * MILLI]
    assert (c["delivered"], c["short"]) == (delivered * MILLI, (60 - delivered) * MILLI)


@pytest.mark.parametrize(("pays", "ships_of"), [(48, ()), (60, (3, 4))])
def test_more_cargo_can_fill_the_hole_in_the_sellers_treasury(  # noqa: F811
    game,  # noqa: F811
    traded,  # noqa: F811
    carriage_on,  # noqa: F811
    pays,
    ships_of,
):
    """売り手の国庫の手持ちが取り置きに足りない時、荷が少ないと代金が穴に消えて運賃を払えず、多いと
    払える。買い手が 48 単位までしか払えない時も、20 単位ずつの空いた船に分けて載せる時も、払いきれ
    る一番多い量を運ぶ（少ない量から見て、0 と決めない）。"""
    world = copy.deepcopy(traded[0])
    c = _deal(game, world, 1, 2, 60, price=9_000, carriage=contracts.BY_SELLER)
    if ships_of:
        _cheapest(game, world, ships_of[0])
    for i in world.islands:
        if i in ships_of:
            _idle(game, world, i, 5_000)
        else:
            _empty(game, world, i)
    _purse(world, 2, 1, money_of(9_000, pays * MILLI))
    carriage = _round(game, world).carriage
    job = _Job(c, world.islands[1], world.islands[2], world.islands[1], c["qty"], 1)
    _purse(world, 1, 1, 0)
    left = pays * 3 // 4 * MILLI  # この量の代金で、やっと穴と運賃を払いきれる
    hole = money_of(9_000, left) - carriage.expected(job, left) - carriage._port_fee(job, left)
    shipping = shipping_of(world.islands[1], game.config)
    ledger.pay(world.islands[1], ledger.GOV, facility_entity(shipping.id), hole, "test")
    waits = []
    r = _load(game, world, lambda r: waits.append(r.carriage.jobs[0].goods))
    assert waits == [pays * MILLI]
    assert (c["delivered"], c["short"]) == (pays * MILLI, (60 - pays) * MILLI)
    assert [carrier for carrier, _ in _loads(c)] == [*ships_of, FOREIGN.id]
    assert r.islands[1].unpaid == r.islands[2].unpaid == 0


def test_a_blockade_is_recorded_once(game, traded, carriage_on):  # noqa: F811
    world = copy.deepcopy(traded[0])
    c = _deal(game, world, 1, 2, 10)
    _blockade(game, world, world.islands[3], world.islands[2])
    world.turn += 1  # 宣戦の次のターンから
    marks = len([e for e in world.islands[2].log if e.kind == "contract_short"])
    _load(game, world, lambda r: r.carriage.jobs[0].goods == 0 or pytest.fail("荷を取り分けた"))
    assert (c["short_why"], c["short"], _loads(c)) == ("blockade", 10 * MILLI, [])
    assert len([e for e in world.islands[2].log if e.kind == "contract_short"]) == marks + 1


@pytest.mark.parametrize("fleet", ["all", "none"])
def test_books_agree_with_contracts_on_other_ships(game, traded, carriage_on, fleet):  # noqa: F811
    """ほかの国の船・外国の船・売り手の船で運ぶ契約と援助を続けても、外貨と帳簿の突き合わせ、GDP の
    生産の側と支出の側、国際収支が毎ターン合う。"""
    world = copy.deepcopy(traded[0])
    deals = [
        _deal(game, world, 1, 2, 30, price=9_000),
        _deal(game, world, 2, 3, 30, currency=2, price=9_000, carriage=contracts.BY_SELLER),
        _deal(game, world, 4, 1, 30, currency=1, price=9_000, carriage=contracts.BY_SELLER),
        _deal(game, world, 3, 4, 30, currency=3, price=9_000),
    ]
    contracts.aid(
        world,
        world.islands[3],
        {"partner": 1, "good": "coal", "quantity": 20, "turns": 9},
        world.turn,
    )
    deals.append(contracts.contracts(world)[-1])
    for i in world.islands if fleet == "none" else (1, 2):
        _empty(game, world, i)
    for i in (3, 4) if fleet == "all" else ():  # 圏の荷を積んだ後にも、貸す船と燃料が残る
        f = shipping_of(world.islands[i], game.config)
        ships.add_ships(f, 20 * MILLI, world.turn)
        stock.add(f.stock, "fuel", 1000 * MILLI, world.turn, game.defs.goods)

    def feed(island):
        for c in deals:
            if c["seller"] == island.id:
                stock.add(island.warehouse, "coal", c["qty"], world.turn, game.defs.goods)
        return []

    def each(w):
        assert check(w) == []
        assert fxmoney.reconcile(w) == []
        for i in w.islands.values():
            assert i.stats["gdp"] == i.stats["gdp.spending"], (w.turn, i.id)
            assert i.stats["bop.current"] == i.stats["bop.financial"], (w.turn, i.id)

        used.append([{carrier for carrier, _ in _loads(c)} for c in deals])

    used = []
    run(game, world, 5, each, extra=feed)
    assert all(c["delivered"] > 0 for c in deals)
    for own, lent, *rest in used:
        if fleet == "none":  # どの島にも船がないので、全部が外国の船
            assert own == lent == {FOREIGN.id}
            assert all(carriers == {FOREIGN.id} for carriers in rest)
        else:  # 船のない 2 の島が手配する 2 つは、3・4 の島の船。ほかは手配する国の自分の船
            assert own and own <= {3, 4} and lent and lent <= {3, 4}
            assert rest == [{4}, {4}, {3}]


def test_the_switch_can_be_turned_on_and_off_in_a_running_world(game, traded, monkeypatch):  # noqa: F811
    """切で始めた契約と物の援助を、途中で入にして、また切に戻す。切の間に出た荷（手配した国の印がない）
    も入の間に出た荷も届き、船は荷を下ろすと空き、帳簿と外貨が毎ターン合う。援助の運賃は、入の間だけ送る
    国が払う。"""
    world = copy.deepcopy(traded[0])
    deal = _deal(game, world, 1, 2, 60)
    contracts.aid(
        world,
        world.islands[3],
        {"partner": 2, "good": "coal", "quantity": 20, "turns": 9},
        world.turn,
    )
    gift = contracts.contracts(world)[-1]
    _empty(game, world, 2)
    donor, rows = world.islands[3], []

    def feed(island):
        for c in (deal, gift):
            if c["seller"] == island.id:
                _put(game, world, c, 2 * c["qty"])
        return []

    def each(w):
        assert check(w) == []
        assert fxmoney.reconcile(w) == []
        afloat = world_state(w)["shipments"]
        for i, island in w.islands.items():
            busy = shipping_of(island, game.config).economy.get("busy", {})
            assert set(busy) <= {str(s["id"]) for s in afloat if s.get("carrier", s["to"]) == i}
        [aid] = [s for s in afloat if s["kind"] == "contract" and s["ref"] == gift["id"]][-1:]
        rows.append((aid.get("arranger"), books.sector(donor, books.GOVERNMENT).get("freight", 0)))
        assert deal["short"] == gift["short"] == 0, (w.turn, deal.get("short_why"))

    for on in (False, True, False):
        monkeypatch.setitem(game.config.raw["trade"]["contract_carriage"], "enabled", on)
        run(game, world, 2, each, extra=feed)
    assert [arranger for arranger, _ in rows] == [None, None, 3, 3, None, None]
    freight = [paid for _, paid in rows]
    assert min(freight[2:4]) > max(freight[:2] + freight[4:])


def test_nothing_is_left_on_the_contract_when_the_switch_is_off(game, traded, carriage_off):  # noqa: F811
    world = copy.deepcopy(traded[0])
    c = _deal(game, world, 1, 2, 30, price=9_000)
    assert _round(game, world).carriage is None
    run(game, world, 2)
    assert c["delivered"] > 0
    assert CARRIED not in c and FREIGHT_LOG not in c


def test_countries_at_war_or_embargoing_or_not_lending_are_not_asked(game, traded, carriage_on):  # noqa: F811
    world = copy.deepcopy(traded[0])
    seller, buyer = world.islands[1], world.islands[2]

    def lenders():
        carriage = _round(game, world).carriage
        return [o.id for o in carriage._lenders(seller, buyer, buyer, "coal")]

    assert lenders() == [1, 3, 4]
    war.declare(world, 3, 2, world.turn)  # 次のターン（貿易の段のターン）から戦う
    world.islands[4].policy.embargoes["1"] = []
    assert lenders() == [1]
    world.islands[1].policy.lend_ships = False
    assert lenders() == []


@pytest.mark.parametrize(
    ("groups", "expected"),
    [
        ([[1, 2, 3, 4]], [1, 3, 4]),
        ([[1, 3], [2, 4]], [1, 3, 4]),  # 別々の圏の 2 国の契約なら、両方の圏の国
        ([[1, 3]], [1, 3]),  # 買い手は圏の外
        ([[3, 4]], [1]),  # どちらとも同じ圏にいない国の船は、空いていても借りない
        ([], [1]),
    ],
)
def test_only_the_partner_and_the_members_of_either_bloc_lend(  # noqa: F811
    game,  # noqa: F811
    traded,  # noqa: F811
    carriage_on,  # noqa: F811
    groups,
    expected,
):
    world = copy.deepcopy(traded[0])
    [bloc] = blocs.blocs(world)
    world_state(world)["blocs"] = [
        {**copy.deepcopy(bloc), "id": bloc["id"] + n, "members": members}
        for n, members in enumerate(groups)
    ]
    seller, buyer = world.islands[1], world.islands[2]
    lenders = _round(game, world).carriage._lenders(seller, buyer, buyer, "coal")
    assert [o.id for o in lenders] == expected
