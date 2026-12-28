"""船の前注文（FX-60。2026-11-10、W-244）: 島に造船所があれば、海運業は船を市場で買う代わりに
造船所に前もって注文し、手付け・建造の間・引き渡しに分けて払う。届かない注文は取り消して前払いを
返し、海運業が倒産したら前払いは返らない（hakoniwa_core/trade/orders.py）。

資金繰り（FX-103。W-354。trade.order_funding、2026-12-22 から既定で入）: 民営の海運業は代金の全額を
払える隻数だけ注文し、船の代金は運転資金で借りずに持ち主が出す。払えずに取り消した注文は足りない船の記録を
数え直し、造船所の手元の船を回す注文は次のターンに届く見込みにする。
"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger, stock
from hakoniwa_core.economy import (
    OWNERS,
    SEIZED,
    arrears,
    banks,
    facility_entity,
    household,
    payer_of,
)
from hakoniwa_core.economy.households import living_keep, owners_spare
from hakoniwa_core.game import load_game
from hakoniwa_core.modules.accounts import set_accounting
from hakoniwa_core.modules.banking import Banking
from hakoniwa_core.modules.failures import bankrupt
from hakoniwa_core.state import (
    ACCOUNTING_SELF,
    ACCOUNTING_TREASURY,
    OWNER_PRIVATE,
    OWNER_STATE,
    Facility,
)
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.trade import orders, shipping_of, ships
from hakoniwa_core.units import QUANTITY_SCALE, money_of, round_money
from tests.core.test_finance import context
from tests.core.test_trade import run

MILLI = QUANTITY_SCALE


@pytest.fixture(scope="module")
def game():
    return load_game()


@pytest.fixture(scope="module")
def base(game):
    """貿易の始まった2島（2ターン回した）。試験ごとに写す。"""
    world = generate_world(7, 2, game.config, game.defs)
    run(game, world, 2)
    return world


def _setup(game, base):
    """島1に民営の造船所を足し、海運業に船が足りない記録（1.5 隻分）とお金を持たせる。

    船の値段は、造船所の見積もり（造る費用に 1 割を足した額。FX-117）までは上げておく（上げ止めの島
    （FX-110）では、造船所は見積もりより安い注文を受けず、注文の値段が島の値段と違う額になる）。"""
    world = copy.deepcopy(base)
    island = world.islands[1]
    config = game.config
    f = shipping_of(island, config)
    used = {(x.x, x.y) for x in island.facilities}
    x, y = next(
        (t.x, t.y)
        for t in island.tiles
        if (t.x, t.y) not in used and t.terrain in game.defs.facilities["shipyard"]["terrain"]
    )
    number = max(x.id for x in island.facilities) + 1
    yard = Facility(
        id=number,
        kind="shipyard",
        x=x,
        y=y,
        owner=OWNER_PRIVATE,
        accounting=ACCOUNTING_SELF,
        built=True,
    )
    island.facilities.append(yard)
    turns = config.get("trade.cost_turns")
    f.economy["ships_short"] = [1] * turns
    f.economy[orders.SHORT_LOAD] = [config.get("trade.ship_capacity") * 1500] * turns
    f.stock.pop(config.get("trade.ship_good"), None)
    good = config.get("trade.ship_good")
    _, quotes = orders.takers(island, game.defs, config, world.turn + 1)
    quote = quotes.get(yard.id, 0)
    price = island.economy.prices[good] = max(island.economy.prices[good], quote)
    ledger.pay(
        island, ledger.GOV, facility_entity(f.id), money_of(price, 3 * MILLI), "capital_injection"
    )
    return world, island, f, yard


def _money(island, f):
    return ledger.money(island, facility_entity(f.id))


def test_shipping_orders_whole_ships_from_the_island_yard_and_pays_a_deposit(game, base):
    world, island, f, yard = _setup(game, base)
    config = game.config
    price = island.economy.prices[config.get("trade.ship_good")]
    before = _money(island, f)
    placed = orders.place(island, game.defs, config, f, world.turn + 1)
    assert placed == 2 * MILLI  # 1.5 隻分の不足を1隻単位に切り上げる
    (order,) = yard.economy[orders.ORDERS]
    value = money_of(price, 2 * MILLI)
    assert order["paid"] == round_money(value * config.get("trade.order_deposit"))  # お金は切り捨て
    assert before - _money(island, f) == order["paid"]
    # 全力で1ターンに 1/4 隻なので、2隻は8ターン後に届く見込み
    assert order["due"] == world.turn + 1 + 8
    # 注文済みの船は二重に頼まない
    assert orders.place(island, game.defs, config, f, world.turn + 1) == 0
    assert orders.on_order(island, f) == 2 * MILLI


def test_without_a_yard_shipping_buys_on_the_market(game, base):
    world = copy.deepcopy(base)
    island = world.islands[1]
    f = shipping_of(island, game.config)
    assert not orders.yards(island, game.defs, game.config)
    assert orders.place(island, game.defs, game.config, f, world.turn + 1) == -1


def test_yard_sets_ships_aside_takes_progress_payments_and_delivers(game, base):
    world, island, f, yard = _setup(game, base)
    config = game.config
    good = config.get("trade.ship_good")
    turn = world.turn + 1
    orders.place(island, game.defs, config, f, turn)
    (order,) = yard.economy[orders.ORDERS]
    value = money_of(order["price"], order["qty"])
    stock.add(yard.stock, good, MILLI, turn, game.defs.goods)  # 1隻作った
    orders.run(island, game.defs, config, turn + 1)
    assert order["built"] == MILLI
    share = config.get("trade.order_deposit") + config.get("trade.order_progress") / 2
    assert order["paid"] == round(value * share)
    assert orders.reserved(config, yard, good) == MILLI  # 取り置いた船は売りに出さない
    # 次のターンに払う見込み（造船所が全力で作ったときの建造の間の代金）を次の支払いに入れる
    assert f.economy[orders.DUE] > 0
    stock.add(yard.stock, good, MILLI, turn + 1, game.defs.goods)
    orders.run(island, game.defs, config, turn + 2)
    assert orders.ORDERS not in yard.economy  # 引き渡した
    assert stock.total(f.stock, good) == 2 * MILLI
    assert stock.total(yard.stock, good) == 0
    assert "ships_short" not in f.economy  # 足りなかった記録は数え直す


def test_late_order_is_cancelled_and_the_prepayment_is_refunded(game, base):
    world, island, f, yard = _setup(game, base)
    config = game.config
    turn = world.turn + 1
    orders.place(island, game.defs, config, f, turn)
    (order,) = yard.economy[orders.ORDERS]
    paid = order["paid"]
    late = order["due"] + config.get("trade.order_late_turns") + 1
    # 造船所の預金で返しきれない分は造船所の借りに残り、倒産すると請求（貸し手と同じ順）になる
    yard_entity = facility_entity(yard.id)
    held = ledger.money(island, yard_entity)
    ledger.pay(island, yard_entity, ledger.GOV, held - paid // 2, "equity_return")
    before = _money(island, f)
    orders.run(island, game.defs, config, late)
    assert orders.ORDERS not in yard.economy
    assert _money(island, f) - before == paid // 2
    assert yard.economy[orders.REFUNDS] == {facility_entity(f.id): paid - paid // 2}
    bankrupt(island, context(game, world), yard)
    claims = yard.economy[SEIZED]["claims"]
    assert claims[arrears.ORDERS] == {facility_entity(f.id): paid - paid // 2}
    assert orders.REFUNDS not in yard.economy
    # 設備が売れたときの代金は、貸し手と同じ順で額の割合に分けて返す
    left = arrears.pay_claims(
        island,
        ledger.GOV,
        paid,
        {arrears.LOANS: {}, arrears.ORDERS: dict(claims[arrears.ORDERS])},
        lambda _bank, _value: None,
    )
    assert left == paid - (paid - paid // 2)


def _to_state(island, f):
    """海運業を国営の独立採算にする。"""
    f.owner = OWNER_STATE
    assert f.accounting == ACCOUNTING_SELF


def _to_treasury(game, world, island, f):
    """国営の海運業の会計を国庫直轄に替える（預金は国庫に戻り、口座を閉じる）。"""
    place = {"x": f.x, "y": f.y, "accounting": ACCOUNTING_TREASURY}
    set_accounting(island, place, context(game, world, "execute_orders"))
    assert _money(island, f) == 0


def test_order_goes_on_after_the_shipping_line_moves_to_the_treasury(game, base):
    """独立採算で注文した海運業を国庫直轄に替えると、残りの代金は国の費目から払う（前は、閉じた口座から
    払おうとして買い手の不履行になり、前払いを失っていた。FX-116、W-411）。"""
    world, island, f, yard = _setup(game, base)
    config = game.config
    good = config.get("trade.ship_good")
    _to_state(island, f)
    turn = world.turn + 1
    orders.place(island, game.defs, config, f, turn)
    (order,) = yard.economy[orders.ORDERS]
    deposit = order["paid"]
    _to_treasury(game, world, island, f)
    stock.add(yard.stock, good, order["qty"], turn, game.defs.goods)
    before = _money(island, yard)
    orders.run(island, game.defs, config, turn + 1)
    # 費目の取り置きで払える分だけ払い、残りは次のターンに払う（はじめから国庫直轄の海運業と同じ）
    received = _money(island, yard) - before
    assert received > 0 and order["paid"] == deposit + received
    assert order["payer"] == ledger.GOV and orders.on_order(island, f) == order["qty"]


@pytest.mark.parametrize("private", [False, True])
def test_order_is_paid_by_the_shipping_line_after_it_leaves_the_treasury(game, base, private):
    """国庫直轄で注文した海運業を独立採算か民営に替えると、残りの代金は海運業の口座から払う（前は、船は
    海運業の物になるのに、国が払い続けた。W-422）。"""
    world, island, f, yard = _setup(game, base)
    config = game.config
    good = config.get("trade.ship_good")
    own = facility_entity(f.id)
    _to_state(island, f)
    _to_treasury(game, world, island, f)
    turn = world.turn + 1
    orders.place(island, game.defs, config, f, turn)
    (order,) = yard.economy[orders.ORDERS]
    assert order["payer"] == ledger.GOV
    if private:
        f.owner = OWNER_PRIVATE
    f.accounting = ACCOUNTING_SELF
    value = money_of(order["price"], order["qty"])
    ledger.pay(island, ledger.GOV, own, value, "capital_injection")
    stock.add(yard.stock, good, order["qty"], turn, game.defs.goods)
    before, state, deposit = _money(island, f), ledger.money(island, ledger.GOV), order["paid"]
    orders.run(island, game.defs, config, turn + 1)
    assert orders.ORDERS not in yard.economy  # 作り上げてあったので、残りを払って引き渡した
    assert before - _money(island, f) == value - deposit
    assert ledger.money(island, ledger.GOV) == state


def test_refund_goes_to_the_treasury_after_the_shipping_line_moved_there(game, base):
    """会計を替えた後の返金は、注文の取り消し・造船所の借り・差し押さえの請求のどれも、使えない口座で
    なく国庫に入る（FX-116、W-411）。"""
    world, island, f, yard = _setup(game, base)
    config = game.config
    _to_state(island, f)
    turn = world.turn + 1
    orders.place(island, game.defs, config, f, turn)
    (order,) = yard.economy[orders.ORDERS]
    paid, late = order["paid"], order["due"] + config.get("trade.order_late_turns") + 1
    yard_entity, buyer = facility_entity(yard.id), facility_entity(f.id)
    # 替える前に取り消した分の、造船所の借り（海運業の名前で残っている）
    yard.economy[orders.REFUNDS] = {buyer: 1_000}
    ledger.pay(island, ledger.GOV, yard_entity, 10_000, "capital_injection")
    _to_treasury(game, world, island, f)
    before = ledger.money(island, ledger.GOV)
    orders.run(island, game.defs, config, late)
    assert orders.ORDERS not in yard.economy and orders.REFUNDS not in yard.economy
    assert ledger.money(island, ledger.GOV) - before == paid + 1_000
    # 差し押さえの請求
    held = ledger.money(island, yard_entity)
    claims = {arrears.ORDERS: {buyer: 2_000}}
    arrears.pay_claims(island, yard_entity, held, claims, lambda _bank, _value: None)
    assert ledger.money(island, ledger.GOV) - before == paid + 3_000
    assert claims[arrears.ORDERS] == {}
    # 造船所も国庫直轄なら、国が国に返す分は消すだけ
    yard.owner, yard.accounting = OWNER_STATE, ACCOUNTING_TREASURY
    yard.economy[orders.REFUNDS] = {buyer: 1_000}
    orders.run(island, game.defs, config, late + 1)
    assert orders.REFUNDS not in yard.economy
    assert ledger.money(island, ledger.GOV) - before == paid + 3_000
    assert _money(island, f) == 0


def test_order_of_a_bankrupt_shipping_line_is_cancelled_without_refund(game, base):
    world, island, f, yard = _setup(game, base)
    config = game.config
    good = config.get("trade.ship_good")
    turn = world.turn + 1
    orders.place(island, game.defs, config, f, turn)
    stock.add(yard.stock, good, MILLI, turn, game.defs.goods)
    orders.run(island, game.defs, config, turn + 1)
    assert orders.reserved(config, yard, good) == MILLI
    yard_money = ledger.money(island, facility_entity(yard.id))
    f.economy[SEIZED] = {"bank": None, "since": turn + 1, "claims": {}}
    orders.run(island, game.defs, config, turn + 2)
    assert orders.ORDERS not in yard.economy
    assert orders.reserved(config, yard, good) == 0  # 作った船は造船所が市場で売る
    assert ledger.money(island, facility_entity(yard.id)) == yard_money  # 前払いは返らない


def test_yard_adds_the_order_backlog_to_its_operating_target(game, base):
    world, island, f, yard = _setup(game, base)
    config = game.config
    orders.place(island, game.defs, config, f, world.turn + 1)
    limit = round(config.get("market.max_target_change") * fac.FULL)
    goal = orders.production_goal(game.defs, config, yard, 0, 0)
    assert goal == min(fac.FULL, limit)
    assert orders.production_goal(game.defs, config, yard, 300, fac.FULL) == fac.FULL


def test_turns_run_with_orders_and_the_books_balance(game, base):
    """前注文の代金・取り置き・引き渡しを含めてターンが回り、帳簿の確かめ（記録の段）が通る。"""
    world, island, f, yard = _setup(game, base)
    config = game.config
    good = config.get("trade.ship_good")
    run(game, world, 1)
    f = shipping_of(island, config)
    yard = island.facility(yard.id)
    assert f.economy.get("ships_wanted", 0) == 0  # 市場では買わない
    assert yard.economy.get(orders.ORDERS)
    qty = sum(o["qty"] for o in yard.economy[orders.ORDERS])
    stock.add(yard.stock, good, qty, world.turn, game.defs.goods)
    fleet = ships.fleet(f)
    run(game, world, 2)
    f = shipping_of(island, config)
    assert ships.fleet(f) >= fleet + qty - MILLI  # 届いた船は船団に入る（寿命で消えた船を除く）


# --- 資金繰り（FX-103。W-354） -------------------------------------------------------


def _set_money(island, entity, amount):
    """entity の預金をちょうど amount にする（足りない分は国庫から出し、余りは国庫へ戻す）。"""
    have = ledger.money(island, entity)
    if have > amount:
        ledger.pay(island, entity, ledger.GOV, have - amount, "equity_return")
    elif amount > have:
        ledger.pay(island, ledger.GOV, entity, amount - have, "capital_injection")


def _set_owners_spare(game, island, amount):
    """資産を持つ層の出せるお金（暮らしの分を残した預金）を amount にする（暮らしの分は預金で変わる
    ので、寄せ直す）。"""
    owners = household(OWNERS)
    for _ in range(20):
        spare = owners_spare(island, game.defs, game.config)
        if spare == amount:
            break
        _set_money(island, owners, ledger.money(island, owners) - spare + amount)
    assert abs(owners_spare(island, game.defs, game.config) - amount) <= 1000


def _set_owners_room(game, island, amount):
    """資産を持つ層の出せるお金のうち、注文のときに見る分（暮らしの分をもう 1 ターン分残した額。
    FX-103）を amount にする。"""
    owners = household(OWNERS)

    def room():
        return owners_spare(island, game.defs, game.config) - living_keep(
            island, game.defs, game.config
        )

    for _ in range(20):
        if room() == amount:
            break
        _set_money(island, owners, ledger.money(island, owners) - room() + amount)
    assert abs(room() - amount) <= 1000


def _ship_price(game, island):
    return island.economy.prices[game.config.get("trade.ship_good")]


def test_funded_shipping_orders_only_ships_it_can_pay_in_full(game, base, monkeypatch):
    """入なら、民営の海運業は代金の全額を手元の余りと持ち主の出せるお金で払える隻数だけ注文し、
    注文済みの船の払い残しも引く。手付けしか払えない分の手付けは次の支払いに足さない。"""
    monkeypatch.setitem(game.config.raw["trade"], "order_funding", True)
    world, island, f, yard = _setup(game, base)
    config = game.config
    assert f.owner == OWNER_PRIVATE
    price = _ship_price(game, island)
    ship = money_of(price, MILLI)
    entity = facility_entity(f.id)
    turn = world.turn + 1
    # 手元に 1.5 隻分、持ち主は出せない: 足りない船は 2 隻だが、全額を払える 1 隻だけ
    _set_money(island, entity, ship * 3 // 2)
    _set_owners_spare(game, island, 0)
    assert orders.place(island, game.defs, config, f, turn) == MILLI
    (order,) = yard.economy[orders.ORDERS]
    assert order["paid"] == round_money(ship * config.get("trade.order_deposit"))
    # 次の支払いの見込みは、この注文の次のターンの払いだけ（注文しなかった 1 隻の手付けは入れない）
    assert f.economy[orders.DUE] == orders._next_due(game.defs, config, yard, f.id)
    # 手元 1.3 隻分 − 払い残し 0.8 隻分 ＋ 持ち主 0.4 隻分 = 0.9 隻分: もう 1 隻は頼まない
    _set_owners_room(game, island, ship * 2 // 5)
    assert orders.place(island, game.defs, config, f, turn) == 0
    # 持ち主が 0.6 隻分を出せれば 1.1 隻分になり、もう 1 隻頼む
    _set_owners_room(game, island, ship * 3 // 5)
    assert orders.place(island, game.defs, config, f, turn) == MILLI
    assert orders.on_order(island, f) == 2 * MILLI


def test_funded_owners_room_keeps_a_second_turn_of_living(game, base, monkeypatch):
    """入なら、資産を持つ層の出せるお金は、暮らしの分を 2 ターン分残して見る（注文は家計の買い物より
    前の市場の段で決め、出資は同じターンの銀行の段で、家計がこのターンの暮らしの分を使った後の預金
    から、次のターンの暮らしの分を残して出す。ネオンの見直し #9569）。"""
    monkeypatch.setitem(game.config.raw["trade"], "order_funding", True)
    world, island, f, yard = _setup(game, base)
    config = game.config
    ship = money_of(_ship_price(game, island), MILLI)
    _set_money(island, facility_entity(f.id), 0)
    turn = world.turn + 1
    # 暮らしの分を 1 ターン分だけ残した預金がちょうど 1 隻分: 次のターンの暮らしの分が足りず、
    # 頼まない
    _set_owners_spare(game, island, ship)
    assert living_keep(island, game.defs, config) > 0
    assert orders.place(island, game.defs, config, f, turn) == 0
    # 次のターンの暮らしの分も残して 1 隻分を出せれば頼む
    _set_owners_room(game, island, ship)
    assert orders.place(island, game.defs, config, f, turn) == MILLI


def test_funded_deposit_leaves_the_keep(game, base, monkeypatch):
    """入なら、注文のときに今払う手付けは、残すお金（_keep。このターンに買う燃料・同じターンの銀行の
    段で返す借り・次の支払い）を削らない額まで。足りない分は次の支払いの見込みに入り、銀行の段で
    持ち主が出して、次のターンの初めに払う（ネオンの見直し #9569）。"""
    monkeypatch.setitem(game.config.raw["trade"], "order_funding", True)
    world, island, f, yard = _setup(game, base)
    config = game.config
    ship = money_of(_ship_price(game, island), MILLI)
    entity = facility_entity(f.id)
    turn = world.turn + 1
    f.economy["wage"] = ship // 100
    f.economy["wanted"] = 10  # 次の支払いの見込みが 0.1 隻分
    keep = orders._keep(island, game.defs, config, f, payer_of(game.defs, config, f), turn)
    assert keep >= ship // 10  # 次の支払いの 2 ターン分（firms.operating_turns）
    # 手元は残すお金と 0.1 隻分、持ち主は 2 隻分を出せる: 2 隻を頼み、手付け 0.4 隻分のうち今払う
    # のは 0.1 隻分だけ
    _set_money(island, entity, keep + ship // 10)
    _set_owners_room(game, island, 2 * ship)
    assert orders.place(island, game.defs, config, f, turn) == 2 * MILLI
    (order,) = yard.economy[orders.ORDERS]
    assert order["paid"] == ship // 10
    assert _money(island, f) == keep
    deposit = orders._scheduled(config, order, 0)
    assert f.economy[orders.DUE] >= deposit - order["paid"]
    # 銀行の段で持ち主が出し、次のターンの初めに手付けの残りを払う
    lent = {b: [0, 0] for b in banks.bank_list(island)}
    Banking()._working_capital(island, context(game, world, "banking"), lent)
    orders.run(island, game.defs, config, turn + 1)
    assert order["paid"] >= deposit


def test_funded_checks_the_full_price_even_without_a_deposit(game, base, monkeypatch):
    """入なら、手付けの割合を 0 にした設定でも、代金の全額を払える隻数だけ注文する（切なら、手付けが
    0 なら払えるかを見ずに注文する）。"""
    monkeypatch.setitem(game.config.raw["trade"], "order_deposit", 0.0)
    for on in (False, True):
        monkeypatch.setitem(game.config.raw["trade"], "order_funding", on)
        world, island, f, yard = _setup(game, base)
        ship = money_of(_ship_price(game, island), MILLI)
        _set_money(island, facility_entity(f.id), ship * 3 // 2)
        _set_owners_spare(game, island, 0)
        placed = orders.place(island, game.defs, game.config, f, world.turn + 1)
        assert placed == (MILLI if on else 2 * MILLI)


def test_without_funding_shipping_orders_on_the_deposit_alone(game, base, monkeypatch):
    """切なら今までどおり、手付けが払えるかだけを見て注文する（W-354 の起き方）。"""
    monkeypatch.setitem(game.config.raw["trade"], "order_funding", False)
    world, island, f, yard = _setup(game, base)
    ship = money_of(_ship_price(game, island), MILLI)
    _set_money(island, facility_entity(f.id), ship * 3 // 2)
    _set_owners_spare(game, island, 0)
    assert orders.place(island, game.defs, game.config, f, world.turn + 1) == 2 * MILLI


def test_funded_ship_dues_come_from_the_owners_not_working_capital(game, base, monkeypatch):
    """入なら、民営の海運業の船の代金は運転資金で借りず、資産を持つ層が暮らしの分を残して出す。
    切なら、利益の審査に通れば運転資金を借りる（6 ターンで返す借りで、船の代金を借りて遅れた）。"""
    lent_working = {}
    for on in (False, True):
        monkeypatch.setitem(game.config.raw["trade"], "order_funding", on)
        world, island, f, yard = _setup(game, base)
        entity = facility_entity(f.id)
        orders.place(island, game.defs, game.config, f, world.turn + 1)
        f.economy[orders.DUE] = money_of(_ship_price(game, island), MILLI)
        f.economy["ebitda"] = [money_of(_ship_price(game, island), MILLI)] * 6  # 審査に通る
        _set_money(island, entity, 0)
        spare = owners_spare(island, game.defs, game.config)
        assert spare > 0
        owners = household(OWNERS)
        before = ledger.money(island, owners)
        lent = {b: [0, 0] for b in banks.bank_list(island)}
        Banking()._working_capital(island, context(game, world, "banking"), lent)
        loans = [x for x in banks.loans_by_borrower(island, entity) if x.purpose == banks.WORKING]
        lent_working[on] = sum(banks.outstanding(island, x) for x in loans)
        if on:
            assert before - ledger.money(island, owners) == spare  # 暮らしの分は残す
            assert ledger.money(island, entity) == spare
    assert lent_working[False] > 0
    assert lent_working[True] == 0


def test_funded_default_recounts_the_shortage(game, base, monkeypatch):
    """入なら、作り上げたのに払えずに取り消した注文は、足りない船の記録を数え直す（数えたままだと、
    同じターンにまた注文する）。切なら記録は残る。"""
    for on in (False, True):
        monkeypatch.setitem(game.config.raw["trade"], "order_funding", on)
        world, island, f, yard = _setup(game, base)
        config = game.config
        good = config.get("trade.ship_good")
        turn = world.turn + 1
        orders.place(island, game.defs, config, f, turn)
        (order,) = yard.economy[orders.ORDERS]
        stock.add(yard.stock, good, order["qty"], turn, game.defs.goods)  # 作り上げた
        _set_money(island, facility_entity(f.id), 0)
        _set_owners_spare(game, island, 0)
        orders.run(island, game.defs, config, turn + 1)
        assert order["built"] == order["qty"]
        assert order["paid"] < money_of(order["price"], order["qty"])  # 払えない
        before = _money(island, f)
        orders.run(
            island, game.defs, config, order["due"] + config.get("trade.order_late_turns") + 1
        )
        assert orders.ORDERS not in yard.economy  # 買い手の不履行で取り消した
        assert _money(island, f) == before  # 払った分は返らない
        assert ("ships_short" in f.economy) == (not on)
        assert (orders.SHORT_LOAD in f.economy) == (not on)


def test_funded_due_counts_the_ships_the_yard_has_already_built(game, base, monkeypatch):
    """入なら、造船所の手元の船（作り上げて注文に回していない分）で足りる注文は、次のターンに届く
    見込みにする（切なら全力で作る見込みのままで、次のターンに代金の全額が払う額になる）。"""
    for on in (False, True):
        monkeypatch.setitem(game.config.raw["trade"], "order_funding", on)
        world, island, f, yard = _setup(game, base)
        config = game.config
        good = config.get("trade.ship_good")
        turn = world.turn + 1
        stock.add(yard.stock, good, 2 * MILLI, turn - 1, game.defs.goods)  # 売れ残りの 2 隻
        island.log.clear()
        assert orders.place(island, game.defs, config, f, turn) == 2 * MILLI
        (order,) = yard.economy[orders.ORDERS]
        assert order["due"] == (turn + 1 if on else turn + 8)
        (entry,) = [e for e in island.log if e.kind == "ship_order_placed"]
        assert entry.args["turns"] == (1 if on else 8)
        # 次のターンに手元の船が回って作り上げた扱いになり、代金の全額が払う額になる
        orders.run(island, game.defs, config, turn + 1)
        assert order["built"] == order["qty"]


def test_funded_due_right_after_the_order_counts_the_yards_built_ships(game, base, monkeypatch):
    """入なら、注文した直後の次の支払いの見込み（_set_due）も、造船所の手元の船を先に回して数える
    （届く見込みとそろえる。手元の船で作り上がる注文は次のターンに代金の全額が払う額になり、この
    ターンの銀行の段で持ち主がその分を出す。ネオンの見直し #9569）。"""
    monkeypatch.setitem(game.config.raw["trade"], "order_funding", True)
    world, island, f, yard = _setup(game, base)
    config = game.config
    good = config.get("trade.ship_good")
    turn = world.turn + 1
    stock.add(yard.stock, good, 2 * MILLI, turn - 1, game.defs.goods)  # 売れ残りの 2 隻
    assert orders.place(island, game.defs, config, f, turn) == 2 * MILLI
    (order,) = yard.economy[orders.ORDERS]
    value = money_of(order["price"], order["qty"])
    assert f.economy[orders.DUE] == value - order["paid"]


@pytest.mark.parametrize("cash_share", [1.0, 0.5])
def test_funded_deposit_waits_for_the_bank_stage_when_the_cash_is_kept(
    game, base, monkeypatch, cash_share
):
    """入なら、手元が残すお金（_keep）以下のとき、注文のときに今払う手付けは 0 で、残すお金を
    削らない。手付けは次の支払いの見込みに入り、同じターンの銀行の段で持ち主が出して、次のターンの
    初めに払い終える（ネオンの確かめ #9612 の境目）。"""
    monkeypatch.setitem(game.config.raw["trade"], "order_funding", True)
    world, island, f, yard = _setup(game, base)
    config = game.config
    ship = money_of(_ship_price(game, island), MILLI)
    entity = facility_entity(f.id)
    turn = world.turn + 1
    f.economy["wage"] = ship // 100
    f.economy["wanted"] = 10  # 次の支払いの見込みが 0.1 隻分
    keep = orders._keep(island, game.defs, config, f, payer_of(game.defs, config, f), turn)
    cash = round(keep * cash_share)  # ちょうど残す額か、その半分
    _set_money(island, entity, cash)
    _set_owners_room(game, island, 3 * ship)
    assert orders.place(island, game.defs, config, f, turn) == 2 * MILLI
    (order,) = yard.economy[orders.ORDERS]
    assert order["paid"] == 0
    assert _money(island, f) == cash
    deposit = orders._scheduled(config, order, 0)
    assert f.economy[orders.DUE] >= deposit
    lent = {b: [0, 0] for b in banks.bank_list(island)}
    Banking()._working_capital(island, context(game, world, "banking"), lent)
    orders.run(island, game.defs, config, turn + 1)
    assert order["paid"] >= deposit


def test_funded_free_ships_leave_out_the_ships_set_aside_for_earlier_orders(
    game, base, monkeypatch
):
    """入なら、造船所の手元の船のうち、前の注文に作り上げて取り置いた分は、新しい注文の届く見込み
    （_due_turn）と次の支払いの見込み（_next_due）の空きに数えない（_free。ネオンの確かめ #9612 の
    二重に数えない所）。"""
    monkeypatch.setitem(game.config.raw["trade"], "order_funding", True)
    world, island, f, yard = _setup(game, base)
    config = game.config
    good = config.get("trade.ship_good")
    turn = world.turn + 1
    stock.add(yard.stock, good, 2 * MILLI, turn - 1, game.defs.goods)  # 手元の 2 隻
    earlier = {
        "buyer": -1,  # ほかの買い手の前の注文に、作り上げて取り置いた 1 隻
        "payer": "",
        "item": "",
        "qty": MILLI,
        "built": MILLI,
        "price": _ship_price(game, island),
        "paid": 0,
        "placed": turn - 5,
        "due": turn,
    }
    yard.economy[orders.ORDERS] = [earlier]
    assert orders._free(config, yard) == MILLI
    out = orders._out(game.defs, config, yard)
    assert 0 < out < MILLI
    assert orders.place(island, game.defs, config, f, turn) == 2 * MILLI
    order = yard.economy[orders.ORDERS][-1]
    # 空いている手元の船は 1 隻だけなので、残りの 1 隻は全力で作る見込み
    assert order["due"] == turn + -(-MILLI // out)
    # 次の支払いの見込みも、空いた 1 隻と次のターンに作る分までの払い
    built = MILLI + out
    assert f.economy[orders.DUE] == orders._scheduled(config, order, built) - order["paid"]
