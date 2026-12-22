"""契約の荷の船（SH-01〜SH-10。trade.contract_carriage。公開世界の掲示板 t/25 #168、タブ 19）。

入なら、二国間契約と物の援助の荷を、手配する国の自分の船、圏の荷を積み終わって空いているほかの国の船、
外国の船の順に載せる。海運業は、板寄せの後の売れ残りからも燃料を買う。既定は切。
"""

from __future__ import annotations

import copy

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
    facility_entity,
    funds,
    household,
    payer_of,
    power_fuel,
)
from hakoniwa_core.economy.freight import Routes, facility_rates
from hakoniwa_core.economy.start import fuel_to_buy, next_payments
from hakoniwa_core.market import auction
from hakoniwa_core.modules.banking import Banking
from hakoniwa_core.modules.market import CLEARING, FACILITY, Book, Market, Party
from hakoniwa_core.modules.trade import FOREIGN, check, gov_payer
from hakoniwa_core.modules.trade.carriage import _Job
from hakoniwa_core.state import ACCOUNTING_SELF, OWNER_PRIVATE, OWNER_STATE, Facility
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.trade import cells as route_cells
from hakoniwa_core.trade import contracts, orders, shipping_of, ships, weight, world_state
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.trade import money as fxmoney
from hakoniwa_core.trade.contracts import CARRIED, FREIGHT_LOG
from hakoniwa_core.units import QUANTITY_SCALE, money_of
from tests.core.test_ship_orders import _set_money, _set_owners_spare
from tests.core.test_trade import _blockade, _context, game, run, traded  # noqa: F401
from tests.core.test_trade_charter import _empty, _round

MILLI = QUANTITY_SCALE


@pytest.fixture
def carriage_on(game, monkeypatch):  # noqa: F811
    monkeypatch.setitem(game.config.raw["trade"]["contract_carriage"], "enabled", True)


@pytest.fixture(scope="module")
def two_islands(game):  # noqa: F811
    """貿易の始まった 2 島（2 ターン回した）。試験ごとに写す。"""
    world = generate_world(7, 2, game.config, game.defs)
    run(game, world, 2)
    return world


def test_default_is_off(game):  # noqa: F811
    assert game.config.get("trade.contract_carriage.enabled") is False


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


def _second_round(game, world, books, results):  # noqa: F811
    island = world.islands[1]
    ctx = _context(game, world)
    island.scratch[CLEARING] = ((ledger.GOV, None), Routes(island, game.defs))
    island.scratch["freight_household"] = 0
    rates = facility_rates(island, game.defs, game.config)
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


def test_leftover_fuel_is_not_bought_when_the_switch_is_off(game, two_islands):  # noqa: F811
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


def test_next_turns_wages_and_repayments_are_kept_back(game, two_islands, carriage_on):  # noqa: F811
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


def test_the_next_payments_hold_the_fuel(game, two_islands, monkeypatch):  # noqa: F811
    """海運業の次の支払いに、目標の手元に足りない燃料の代金が入る。足りていれば 0、切なら入らない。
    船を注文する前に残すお金（FX-103）には 1 回だけ数える。"""
    world = copy.deepcopy(two_islands)
    island, f = _broke(game, world)
    config, turn = game.config, world.turn + 1
    payer = payer_of(game.defs, config, f)
    assert next_payments(island, game.defs, config, f) == 0  # 切: 何も払わないので、何も届かない
    kept = orders._keep(island, game.defs, config, f, payer, turn)
    monkeypatch.setitem(config.raw["trade"]["contract_carriage"], "enabled", True)
    (good, qty) = next(iter(ships.fuel_wanted(island, config, f).items()))
    need = fuel_to_buy(island, game.defs, config, f)
    assert need == next_payments(island, game.defs, config, f)
    assert need > money_of(island.economy.prices[good], qty) > 0  # 値幅の上端の値段と運賃で見る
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
    f.economy["wanted"], f.economy["wage"] = 10, need // 20
    wages = 10 * f.economy["wage"]
    _set_owners_spare(game, island, 100 * need)
    assert _fund(game, world) == (need if owner == OWNER_PRIVATE else need + wages)
    island, f = _broke(game, world, owner)
    f.economy["wanted"] = 10
    for good, qty in ships.fuel_wanted(island, game.config, f).items():
        stock.add(f.stock, good, qty, world.turn, game.defs.goods)
    assert _fund(game, world) == (0 if owner == OWNER_PRIVATE else wages)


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
    # 1 ターン目は、前からの航海が残っている。その銀行の段で出資を受け、2 ターン目に燃料を買って出る
    assert [load > 0 for load in busy] == [True, on, on]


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


def test_cargo_goes_on_own_ships_then_idle_ships_then_a_foreign_ship(game, traded, carriage_on):  # noqa: F811
    """自分の船 → 空いているほかの国の船（運賃の安い順）→ 外国の船。運賃は、手配する買い手の国が
    契約の通貨で払いきる。"""
    world = copy.deepcopy(traded[0])
    c = _deal(game, world, 1, 2, 90)
    _purse(world, 2, 1, 10**6)
    for i, load in ((1, 5_000), (2, 5_000), (4, 5_000)):
        _idle(game, world, i, load)
    _empty(game, world, 3)
    before = {i: dict(world.islands[i].stats) for i in world.islands}
    r = _load(game, world)
    room = 20 * MILLI  # 5 トンの空きで、隣の島（1 区画）へ 1 ターンに 4 回運べる
    assert _loads(c) == [(2, room), (1, room), (4, room), (FOREIGN.id, 30 * MILLI)]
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
    job = _Job(c, world.islands[1], world.islands[2], world.islands[2], c["qty"], 1)
    assert r.carriage.expected(job, 60 * MILLI) == full
    dues = {}
    freights = r.carriage.add_freight_dues([c], dues)
    assert dues == {2: {1: full}} and freights == {(2, 1): full}


def test_the_forecast_follows_a_rising_freight(game, traded, carriage_on):  # noqa: F811
    """見込みは、直近の平均と前のターンの高いほう。記録がなければ外国の船の運賃。"""
    world = copy.deepcopy(traded[0])
    c = _deal(game, world, 1, 2, 60)
    carriage = _round(game, world).carriage
    job = _Job(c, world.islands[1], world.islands[2], world.islands[2], c["qty"], 1)
    first = carriage.expected(job, 60 * MILLI)
    assert first == carriage._foreign(job).freight(60 * MILLI)
    c[FREIGHT_LOG] = [[1_000, 10 * MILLI], [3_000, 10 * MILLI]]
    assert carriage.expected(job, 20 * MILLI) == 6_000  # 上がっている間は、前のターン
    c[FREIGHT_LOG] = [[3_000, 10 * MILLI], [1_000, 10 * MILLI]]
    assert carriage.expected(job, 20 * MILLI) == 4_000  # 下がったら、平均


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


def test_a_seller_who_carries_pays_from_the_price(game, traded, carriage_on):  # noqa: F811
    """売り手が運ぶ契約: 値段は運賃込みで、買い手は代金だけを払う。売り手は受け取る代金から運賃を払
    い、国の倉庫の仕入れの費用に数える。手持ちがなくても、代金で運賃を払えるだけ運ぶ。"""
    world = copy.deepcopy(traded[0])
    c = _deal(game, world, 1, 2, 60, currency=2, price=3_000, carriage=contracts.BY_SELLER)
    for i in world.islands:
        _empty(game, world, i)
    _purse(world, 1, 2, 0)
    before = books.sector(world.islands[1], books.WAREHOUSE).get("purchases", 0)
    dues = {}
    _round(game, world).carriage.add_freight_dues([c], dues)
    assert dues == {}  # 運賃は受け取る代金で払えるので、外貨を買わない
    r = _load(game, world)
    [(carrier, qty, freight)] = c[CARRIED]["loads"]
    assert (carrier, qty) == (FOREIGN.id, 60 * MILLI)
    assert r.islands[1].unpaid == r.islands[2].unpaid == 0
    left = fxmoney.holding(world.islands[1], ledger.GOV, 2)
    assert left == money_of(3_000, qty) - freight
    assert books.sector(world.islands[1], books.WAREHOUSE)["purchases"] > before
    # 代金が運賃に足りない契約は、足す分のお金が国庫になければ、少しも運べない
    c["price"] = 100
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


@pytest.mark.parametrize("over", [0, 1])
def test_a_seller_in_the_red_waits_only_for_what_the_price_can_pay(  # noqa: F811
    game,  # noqa: F811
    traded,  # noqa: F811
    carriage_on,  # noqa: F811
    over,
):
    """売り手の国庫の手持ちが、ほかに取り置いた額より少ない時は、受け取る代金からその足りない分を引い
    た残りで運賃と港の使用料を払いきれる契約だけが、荷と港の枠を取り分ける。"""
    world = copy.deepcopy(traded[0])
    c = _deal(game, world, 1, 2, 60, price=9_000, carriage=contracts.BY_SELLER)
    for i in world.islands:
        _empty(game, world, i)
    _purse(world, 2, 1, 10**6)
    carriage = _round(game, world).carriage
    job = _Job(c, world.islands[1], world.islands[2], world.islands[1], c["qty"], 1)
    costs = carriage.expected(job, job.want) + carriage._port_fee(job, job.want)
    _purse(world, 1, 1, 0)
    lack = money_of(9_000, job.want) - costs + over
    shipping = shipping_of(world.islands[1], game.config)
    ledger.pay(world.islands[1], ledger.GOV, facility_entity(shipping.id), lack, "test")
    waits = []
    _load(game, world, lambda r: waits.append(r.carriage.jobs[0].goods))
    assert waits == [0 if over else 60 * MILLI]
    assert (c["delivered"], c["short"]) == ((0, 60 * MILLI) if over else (60 * MILLI, 0))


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

    run(game, world, 5, each, extra=feed)
    assert all(c["delivered"] > 0 for c in deals)
    carriers = {s.get("carrier", s["to"]) for s in world_state(world)["shipments"]}
    assert fleet == "none" or carriers - {None}


def test_nothing_is_left_on_the_contract_when_the_switch_is_off(game, traded):  # noqa: F811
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
