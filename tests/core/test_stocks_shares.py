"""株数と株主の名簿（株式市場の段 1 の 1a。設計書 16 SM-01〜03・18・21。economy/shares.py）。

民営の企業の持ち分を株数で持ち、配当・残った財産・国有化の代金を株数の割合で分ける。株主が
資本家階級 1 人だけの企業は、名簿を入れる前と同じに動く。
"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core import ledger
from hakoniwa_core.economy import GENERAL, OWNERS, banks, facility_entity, household, shares
from hakoniwa_core.economy import companies as co
from hakoniwa_core.modules.companies import FirmsFunds, dissolve
from hakoniwa_core.modules.firms import EntryExit, nationalize_firm
from hakoniwa_core.modules.upgrade import Upgrade
from hakoniwa_core.state import OWNER_PRIVATE, OWNER_STATE
from tests.core.test_balance_round7 import game as game  # noqa: F401
from tests.core.test_balance_round7 import market_island, private_members
from tests.core.test_finance import books_ok, context, open_books
from tests.core.test_stocks_market import base as base  # noqa: F401

OWNERS_NAME = household(OWNERS)
GENERAL_NAME = household(GENERAL)


def private_firms(island):
    return sorted(
        int(key) for key, rec in island.economy.firms.items() if rec[co.OWNER] == OWNER_PRIVATE
    )


def sell_quarter(island, number):
    """試験のために、資本家階級の持ち株の 4 分の 1 を一般の層へ移す（名簿と出資の勘定）。"""
    rec = co.record(island, number)
    count = shares.held(rec, OWNERS_NAME) // 4
    assert count > 0
    shares.transfer(island, number, OWNERS_NAME, GENERAL_NAME, count, "equity_transfer")
    return count


# --- 名簿だけ ---------------------------------------------------------------------


def test_split_follows_share_counts_and_always_adds_up():
    """株数の割合で分け、端数は余りの大きい株主から足して、合計は必ず元の額になる。"""
    table = {"hh:owners": 3, "hh:general": 1}
    assert shares.split(100, table) == [("hh:general", 25), ("hh:owners", 75)]
    assert shares.split(0, table) == [("hh:general", 0), ("hh:owners", 0)]
    # 端数: 10 を 1:1:1 に分けると 4・3・3（同じ余りなら名前の順に 1 足す）
    three = {"hh:a": 1, "hh:b": 1, "hh:c": 1}
    assert shares.split(10, three) == [("hh:a", 4), ("hh:b", 3), ("hh:c", 3)]
    # 余りの大きい株主から足す
    assert shares.split(10, {"hh:a": 1, "hh:b": 2}) == [("hh:a", 3), ("hh:b", 7)]
    for amount in (1, 7, 999, 123_456_789):
        parts = shares.split(amount, {"hh:a": 7, "hh:b": 11, "gov": 5, "firm:3": 1})
        assert sum(p for _, p in parts) == amount
    # 株主が 1 人なら全部がその人（名簿を入れる前と同じ）
    assert shares.split(12_345, {"hh:owners": 987}) == [("hh:owners", 12_345)]
    with pytest.raises(ValueError):
        shares.split(10, {})


def test_issue_retire_and_move_keep_the_issued_total():
    rec = {co.OWNER: OWNER_PRIVATE}
    assert shares.register(rec) == {} and shares.issued(rec) == 0
    shares.issue(rec, "hh:owners", 100)
    shares.issue(rec, "firm:2", 50)
    shares.move(rec, "hh:owners", "hh:general", 30)
    assert shares.register(rec) == {"hh:owners": 70, "firm:2": 50, "hh:general": 30}
    assert shares.issued(rec) == 150
    shares.retire(rec, "firm:2", 50)
    assert "firm:2" not in shares.register(rec) and shares.issued(rec) == 100
    assert not shares.is_listed(rec)  # 上場は 1b から（SM-03）
    with pytest.raises(ValueError):
        shares.retire(rec, "hh:general", 31)  # 持っていない株は消せない
    with pytest.raises(ValueError):
        shares.issue(rec, "hh:owners", 0)
    with pytest.raises(ValueError):
        shares.issue(rec, "cb", 1)  # 中央銀行は株を持てない（SM-02）
    for holder in ("hh:jobless", "firm:9", "gov", "bank:4", "nr:3:hh:owners"):
        assert shares.can_hold(holder)


def test_problems_reports_a_broken_register(game, base):  # noqa: F811
    world = copy.deepcopy(base)
    island = market_island(world)
    assert shares.problems(island) == []
    number = private_firms(island)[0]
    rec = co.record(island, number)
    rec[shares.ISSUED] += 1
    assert any("出した株" in p for p in shares.problems(island))
    rec[shares.ISSUED] -= 1
    state = next(r for r in island.economy.firms.values() if r[co.OWNER] == OWNER_STATE)
    state[shares.SHARES] = {"gov": 1}
    state[shares.ISSUED] = 1
    assert any("国営企業" in p for p in shares.problems(island))


# --- 資本家階級が 1 人で持つ世界（今までと同じ） -------------------------------------------


def test_every_private_firm_has_a_register_held_by_the_capitalists(game, base):  # noqa: F811
    """回した世界の民営の企業はみな名簿を持ち、株主は資本家階級だけ。出資の勘定のある企業の株数は
    「払い込んだ額 ÷ 額面」より多い（増資のたびに 1 株以上足す）か、増資のたびに切り捨てる端数の
    分だけ少ない。国営企業は名簿を持たない。"""
    par = game.config.get("stocks.par")
    seen = all_issued = all_paid = 0
    for i in base.island_ids():
        island = base.islands[i]
        if not island.has_economy:
            continue
        assert shares.problems(island) == []
        for key, rec in island.economy.firms.items():
            if rec[co.OWNER] != OWNER_PRIVATE:
                assert shares.SHARES not in rec
                assert co.shareholders(island, int(key)) == {ledger.GOV: 1}
                continue
            table = shares.register(rec)
            assert set(table) == {OWNERS_NAME}, (i, key, table)
            assert shares.sole_holder(island, int(key)) == OWNERS_NAME
            assert shares.controlling(island, int(key)) == OWNERS_NAME
            paid = sum(shares.paid_in(island, int(key)).values())
            # 1 回に切り捨てる端数は 1 株より小さい。回数は、多くても回した月の数とみる
            assert shares.issued(rec) >= max(1, paid // par - base.turn)
            seen += 1
            all_issued += shares.issued(rec)
            all_paid += paid
    assert seen > 0
    # 切り捨てた端数は、全部の企業を合わせても 1% に届かない
    assert all_issued >= all_paid * 99 // (par * 100)


def test_migration_gives_old_firms_their_shares(game, base):  # noqa: F811
    """移し替え: 名簿のない企業（この仕組みの前から続く企業）に、資本家階級の株を
    「帳簿の出資の額 ÷ 額面」だけ付ける。出資の勘定が残っていない企業は純資産 ÷ 額面。2 度目は
    何もしない。"""
    world = copy.deepcopy(base)
    island = market_island(world)
    par = game.config.get("stocks.par")
    firms = private_firms(island)
    for number in firms:
        rec = co.record(island, number)
        rec.pop(shares.SHARES, None)
        rec.pop(shares.ISSUED, None)
        # 名簿がなくても、今までどおり資本家階級が 1 人で持つとみる
        assert co.shareholders(island, number) == {OWNERS_NAME: 1}
    # 出資の勘定が残っていない企業を 1 つ作る
    bare = next(n for n in firms if shares.paid_in(island, n))
    value = shares.paid_in(island, bare)[OWNERS_NAME]
    ledger.cancel(island, OWNERS_NAME, ledger.EQUITY, co.entity(bare), value, "equity_loss")
    worths = co.net_worths(island)
    Upgrade().run_island(island, context(game, world))
    for number in firms:
        rec = co.record(island, number)
        paid = sum(shares.paid_in(island, number).values())
        want = paid // par if number != bare else worths[bare] // par
        assert shares.register(rec) == {OWNERS_NAME: max(1, want)}, number
    assert shares.ensure(island, par) == 0
    assert shares.problems(island) == []


def test_collateral_is_the_sum_of_net_worths_when_the_capitalists_hold_everything(game, base):  # noqa: F811
    world = copy.deepcopy(base)
    island = market_island(world)
    worths = co.net_worths(island)
    assert set(worths) == set(private_firms(island))
    assert co.owners_collateral(island) == sum(worths.values()) > 0
    assert shares.holding_worth(island, GENERAL_NAME) == 0


def test_new_firm_gets_shares_for_the_money_put_in(game, base):  # noqa: F811
    """新しい企業の株数は「出資の額 ÷ 額面」。ただ 1 人の株主が足す増資も額面で数える。"""
    world = copy.deepcopy(base)
    island = market_island(world)
    par = game.config.get("stocks.par")
    f = private_members(game, island)[0]
    old = co.firm_of(f)
    entity = facility_entity(f.id)
    # 施設を企業から外し、資本家階級が施設の株をじかに持つ形にしてから、新しい企業に入れる
    value = ledger.balance(island, ledger.account(co.entity(old), ledger.EQUITY, entity))
    assert value > 0
    ledger.transfer(island, ledger.EQUITY, entity, co.entity(old), OWNERS_NAME, value, "test")
    co.leave(island, f)
    number = co.new_firm(island, OWNER_PRIVATE, world.turn)
    co.join(island, f, number, par)
    rec = co.record(island, number)
    assert shares.register(rec) == {OWNERS_NAME: max(1, value // par)}
    assert shares.paid_in(island, number) == {OWNERS_NAME: value}
    # 増資（農場の集約化で、足りない分を資本家階級が企業に足す形）
    open_books(island)
    before = shares.issued(rec)
    got = shares.subscribe(island, number, OWNERS_NAME, 250 * par, par)
    assert got == 250 and shares.issued(rec) == before + 250
    assert shares.paid_in(island, number) == {OWNERS_NAME: value + 250 * par}
    books_ok(game, island)


# --- 株主が複数いる企業 -------------------------------------------------------------


def test_transfer_moves_shares_and_the_paid_in_equity_together(game, base):  # noqa: F811
    world = copy.deepcopy(base)
    island = market_island(world)
    number = next(n for n in private_firms(island) if shares.paid_in(island, n))
    rec = co.record(island, number)
    total = shares.issued(rec)
    paid = shares.paid_in(island, number)[OWNERS_NAME]
    open_books(island)
    count = sell_quarter(island, number)
    assert shares.register(rec) == {OWNERS_NAME: total - count, GENERAL_NAME: count}
    assert shares.issued(rec) == total
    moved = shares.paid_in(island, number)
    assert moved[GENERAL_NAME] == paid * count // total
    assert sum(moved.values()) == paid
    assert shares.sole_holder(island, number) is None
    assert shares.controlling(island, number) == OWNERS_NAME
    # 株の値打ちは持ち株の割合で数える
    worth = co.net_worths(island)[number]
    assert shares.holding_worth(island, GENERAL_NAME) == worth * count // total
    assert shares.problems(island) == []
    books_ok(game, island)


def test_dividend_is_paid_per_share(game, base):  # noqa: F811
    """配当は株数の割合で株主に払い、家計の層の所得に入る（SM-18）。株主が資本家階級だけの企業は
    今までどおり全部が資本家階級へ。"""
    world = copy.deepcopy(base)
    island = market_island(world)
    ctx = context(game, world)
    probe = copy.deepcopy(island)
    FirmsFunds().run_island(probe, ctx)
    paying = [n for n in private_firms(probe) if co.record(probe, n).get("dividend", 0) > 3]
    assert paying, "配当を出す企業がない"
    number = paying[0]
    dividend = co.record(probe, number)["dividend"]
    count = sell_quarter(island, number)
    total = shares.issued(co.record(island, number))
    open_books(island)
    FirmsFunds().run_island(island, ctx)
    assert co.record(island, number)["dividend"] == dividend
    paid = {
        (e.debit.split("/")[0]): e.amount
        for e in island.journal
        if e.kind == "dividend" and e.credit.startswith(f"{co.entity(number)}/")
    }
    table = {OWNERS_NAME: total - count, GENERAL_NAME: count}
    want = dict(shares.split(dividend, table, ctx.turn))  # 端数を取る株主はターンで替わる
    assert paid == want
    assert paid[GENERAL_NAME] > 0 and sum(paid.values()) == dividend
    books_ok(game, island)


def test_nationalizing_a_firm_pays_each_holder_by_shares(game, base):  # noqa: F811
    world = copy.deepcopy(base)
    island = market_island(world)
    f = private_members(game, island)[0]
    number = co.firm_of(f)
    ctx = context(game, world)
    working = [m for m in co.members(island, number) if m.built and "foreclosed" not in m.economy]
    price = sum(banks.net_assets(island, m, facility_entity(m.id)) for m in working)
    price += ledger.money(island, co.entity(number))
    ledger.pay(island, GENERAL_NAME, ledger.GOV, price, "test_top_up")
    count = sell_quarter(island, number)
    total = shares.issued(co.record(island, number))
    open_books(island)
    before = {h: ledger.money(island, h) for h in (OWNERS_NAME, GENERAL_NAME)}
    nationalize_firm(island, {"firm": number}, ctx)
    paid = next(e.args["price"] for e in island.log if e.kind == "firm_nationalized_into")
    got = {h: ledger.money(island, h) - before[h] for h in before}
    table = {OWNERS_NAME: total - count, GENERAL_NAME: count}
    assert got == dict(shares.split(paid, table, ctx.turn))
    assert str(number) not in island.economy.firms  # 名簿は企業と一緒に消える（SM-21）
    assert shares.paid_in(island, number) == {}
    books_ok(game, island)


def test_a_dissolved_firm_returns_what_is_left_by_shares(game, base):  # noqa: F811
    """施設のなくなった企業は、残った預金を株数の割合で株主に返し、出資の持ち物と名簿が消える。"""
    world = copy.deepcopy(base)
    island = market_island(world)
    ctx = context(game, world)
    number = co.new_firm(island, OWNER_PRIVATE, world.turn)
    rec = co.record(island, number)
    name = co.entity(number)
    for holder, count in ((OWNERS_NAME, 3), (GENERAL_NAME, 1)):
        shares.issue(rec, holder, count)
        ledger.create(island, holder, ledger.EQUITY, name, count * 1000, "capital_injection")
    ledger.pay(island, ledger.GOV, name, 1001, "grant")
    open_books(island)
    before = {h: ledger.money(island, h) for h in (OWNERS_NAME, GENERAL_NAME)}
    dissolve(island, ctx)
    assert str(number) not in island.economy.firms
    got = {h: ledger.money(island, h) - before[h] for h in before}
    assert got == {OWNERS_NAME: 751, GENERAL_NAME: 250}
    assert shares.paid_in(island, number) == {}
    books_ok(game, island)


def test_new_shares_of_a_firm_with_other_holders_are_priced_at_net_worth(game, base):  # noqa: F811
    """ほかの株主がいる企業の増資は、1 株あたりの純資産で株数を数える（前からの株主を薄めない）。
    ただ 1 人の株主が足す増資は額面。"""
    world = copy.deepcopy(base)
    island = market_island(world)
    par = game.config.get("stocks.par")
    worths = co.net_worths(island)
    number = max(private_firms(island), key=lambda n: worths[n])
    rec = co.record(island, number)
    assert shares.issue_terms(island, number, par, [OWNERS_NAME]) == shares.Terms(par, 1, True)
    sell_quarter(island, number)
    terms = shares.issue_terms(island, number, par, [OWNERS_NAME])
    assert terms == shares.Terms(worths[number], shares.issued(rec), False)
    before = dict(shares.register(rec))
    amount = worths[number] // 10
    got = shares.subscribe(island, number, OWNERS_NAME, amount, par)
    # 純資産の 1 割を払い込むと、払い込みの前の株数の 1 割ほどの新しい株（切り捨て）
    after = shares.register(rec)
    times = after[GENERAL_NAME] // before[GENERAL_NAME]  # 先に株を分けたときの倍率
    assert after[GENERAL_NAME] == before[GENERAL_NAME] * times
    assert got == amount * sum(before.values()) * times // worths[number]
    assert after[OWNERS_NAME] == before[OWNERS_NAME] * times + got


# --- ネオンの見直し（掲示板 #8522）で塞いだ穴 -----------------------------------------


def two_holder_firm(game, base):  # noqa: F811
    """純資産のいちばん大きい民営の企業の株の 4 分の 1 を一般の層へ移した島。"""
    world = copy.deepcopy(base)
    island = market_island(world)
    worths = co.net_worths(island)
    number = max(private_firms(island), key=lambda n: worths[n])
    sell_quarter(island, number)
    return island, number, worths[number]


def test_a_payment_below_one_share_buys_nothing_and_moves_no_money(game, base):  # noqa: F811
    """ほかの株主がいる企業では、1 株に満たない払い込みで株は出ない（1 の払い込みを繰り返して会社を
    取れない）。お金も動かない。"""
    island, number, worth = two_holder_firm(game, base)
    par = game.config.get("stocks.par")
    rec = co.record(island, number)
    terms = shares.prepare_issue(island, number, par, [GENERAL_NAME])
    assert terms.value <= terms.count * par  # 先に株を分けて、1 株の値打ちは額面以下
    one = -(-terms.value // terms.count)  # 1 株を受け取れるいちばん小さい額
    table = dict(shares.register(rec))
    money = ledger.money(island, GENERAL_NAME)
    paid = dict(shares.paid_in(island, number))
    for _ in range(50):
        assert shares.subscribe(island, number, GENERAL_NAME, one - 1, par) == 0
    assert shares.register(rec) == table
    assert ledger.money(island, GENERAL_NAME) == money
    assert shares.paid_in(island, number) == paid
    # 端数のある払い込みは切り捨てで、払い込んだ人が損をするのは 1 株の値打ちより小さい
    amount = one * 20 - 1
    got = shares.subscribe(island, number, GENERAL_NAME, amount, par)
    assert got == amount * terms.count // terms.value
    assert amount - got * terms.value / terms.count < one


def test_a_firm_with_no_net_worth_gives_almost_all_to_the_new_money(game, base, monkeypatch):  # noqa: F811
    """純資産が 0 以下の企業にほかの株主が払い込むと、前からの株に値打ちはないので、払い込んだ人が
    ほぼ全部を持つ（額面で出して前からの株主に払い込みが流れることはない）。純資産 0 と 1 で株数が
    飛ばない。"""
    island, number, _ = two_holder_firm(game, base)
    par = game.config.get("stocks.par")
    rec = co.record(island, number)
    before = shares.issued(rec)
    counts = {}
    for worth in (0, 1):
        monkeypatch.setattr(co, "net_worths", lambda _island, w=worth: {number: w})
        terms = shares.issue_terms(island, number, par, [GENERAL_NAME])
        assert terms == shares.Terms(1, before, False)
        counts[worth] = terms.shares_for(100_000)
    assert counts[0] == counts[1] == 100_000 * before
    # 払い込んだ人の持ち分は 100000 / 100001 より大きい
    assert counts[0] * 100_001 >= (counts[0] + before) * 100_000


def test_moving_shares_to_someone_who_cannot_hold_them_changes_nothing(game, base):  # noqa: F811
    island, number, _ = two_holder_firm(game, base)
    rec = co.record(island, number)
    table, total = dict(shares.register(rec)), shares.issued(rec)
    paid = dict(shares.paid_in(island, number))
    for target in ("fac:1", "cb", co.entity(number)):
        with pytest.raises(ValueError):
            shares.transfer(island, number, OWNERS_NAME, target, 5, "equity_transfer")
    # 自分から自分へも、持ち株と株数は確かめる
    with pytest.raises(ValueError):
        shares.transfer(island, number, GENERAL_NAME, GENERAL_NAME, total + 1, "equity_transfer")
    with pytest.raises(ValueError):
        shares.transfer(island, number, GENERAL_NAME, GENERAL_NAME, -1, "equity_transfer")
    assert shares.transfer(island, number, GENERAL_NAME, GENERAL_NAME, 1, "equity_transfer") == 0
    money = ledger.money(island, "fac:1")
    with pytest.raises(ValueError):
        shares.subscribe(island, number, "fac:1", 10_000, 1000)
    assert ledger.money(island, "fac:1") == money
    assert shares.register(rec) == table and shares.issued(rec) == total
    assert shares.paid_in(island, number) == paid
    assert shares.problems(island) == []
    rec[shares.SHARES][co.entity(number)] = 1
    rec[shares.ISSUED] += 1
    assert any("自分の株" in text for text in shares.problems(island))


def test_a_firm_that_holds_a_facility_becomes_a_holder_when_it_joins_another_firm(
    game,  # noqa: F811
    base,  # noqa: F811
):
    """ほかの企業が株を持つ施設を企業に入れると、その企業が入る先の企業の株主になる（企業が株主の
    企業を国有化して工事中の施設を返した後、持ち分が消えない）。"""
    world = copy.deepcopy(base)
    island = market_island(world)
    par = game.config.get("stocks.par")
    f = private_members(game, island)[0]
    old = co.firm_of(f)
    entity = facility_entity(f.id)
    value = ledger.balance(island, ledger.account(co.entity(old), ledger.EQUITY, entity))
    half = value // 2
    assert half > 0
    # 施設の株を、もとの企業と資本家階級が半分ずつじかに持つ形にしてから、新しい企業に入れる
    ledger.transfer(island, ledger.EQUITY, entity, co.entity(old), OWNERS_NAME, half, "test")
    co.leave(island, f)
    number = co.new_firm(island, OWNER_PRIVATE, world.turn)
    open_books(island)
    co.join(island, f, number, par)
    rec = co.record(island, number)
    assert shares.paid_in(island, number) == {co.entity(old): value - half, OWNERS_NAME: half}
    table = shares.register(rec)
    assert set(table) == {co.entity(old), OWNERS_NAME}
    assert abs(table[co.entity(old)] - table[OWNERS_NAME]) <= 1
    assert ledger.balance(island, ledger.account(co.entity(old), ledger.EQUITY, entity)) == 0
    assert shares.problems(island) == []
    books_ok(game, island)


def test_old_equity_is_counted_before_new_shares_are_issued(game, base):  # noqa: F811
    """名簿のない企業（移し替えの前）に増資するときは、先に前からの出資の分の株を名簿に書く。"""
    world = copy.deepcopy(base)
    island = market_island(world)
    par = game.config.get("stocks.par")
    number = private_firms(island)[0]
    rec = co.record(island, number)
    old = max(1, sum(shares.paid_in(island, number).values()) // par)
    assert old > 1
    del rec[shares.SHARES], rec[shares.ISSUED]
    # 値段を見るだけでは名簿は書き換わらない
    shares.issue_terms(island, number, par, [GENERAL_NAME])
    assert shares.register(rec) == {}
    assert shares.subscribe(island, number, OWNERS_NAME, 10 * par, par) == 10
    assert shares.register(rec) == {OWNERS_NAME: old + 10}


def test_a_one_share_firm_is_split_before_another_holder_comes_in(game, base):  # noqa: F811
    """出資 0 で始まって 1 株だけの企業に後から入る人の株数が、切り捨てで大きくずれない（先に
    今の株を分ける）。"""
    world = copy.deepcopy(base)
    island = market_island(world)
    par = game.config.get("stocks.par")
    worths = co.net_worths(island)
    number = max(private_firms(island), key=lambda n: worths[n])
    rec = co.record(island, number)
    rec[shares.SHARES], rec[shares.ISSUED] = {OWNERS_NAME: 1}, 1
    amount = worths[number] // 3
    got = shares.subscribe(island, number, GENERAL_NAME, amount, par)
    table = shares.register(rec)
    assert table[OWNERS_NAME] == -(-worths[number] // par)
    # 払い込んだ額 ÷（純資産 + 払い込んだ額）= 1/4 ほどの持ち分
    share = got / (got + table[OWNERS_NAME])
    assert abs(share - amount / (worths[number] + amount)) < 0.001


def test_the_odd_unit_of_a_split_goes_round_the_holders():
    """端数を取る株主は、余りが同じなら順に替わる（毎月同じ株主が取らない）。"""
    table = {"hh:general": 500, "hh:owners": 500}
    assert shares.split(101, table, 0) == [("hh:general", 51), ("hh:owners", 50)]
    assert shares.split(101, table, 1) == [("hh:general", 50), ("hh:owners", 51)]
    assert shares.split(101, table, 2) == [("hh:general", 51), ("hh:owners", 50)]
    for turn in range(7):
        assert sum(p for _, p in shares.split(10, {"hh:a": 1, "hh:b": 1, "hh:c": 1}, turn)) == 10
    with pytest.raises(ValueError):
        shares.split(10, {"hh:a": 2, "hh:b": -1})


def test_pooling_leaves_out_firms_with_other_holders(game, base, monkeypatch):  # noqa: F811
    """共同出資（FM-77）の「資本家階級へ資本を戻す」形は、株主が資本家階級だけの企業に限る
    （株式市場が入なら、ほかの株主がいる企業は出した企業が株を持つ形で入る。SM-17、段 1 の 1d。
    その形は test_stocks_pool.py。ここは株式市場が切の世界）。"""
    monkeypatch.setitem(game.config.get("firms"), "pool_equity", {"enabled": True, "share": 0.5})
    monkeypatch.setitem(game.config.get("stocks"), "enabled", False)
    world = copy.deepcopy(base)
    island = market_island(world)
    ctx = context(game, world)
    f = private_members(game, island)[0]
    rich = [n for n in private_firms(island) if co.members(island, n) and co.spare(island, n) > 1]
    assert rich
    plan = EntryExit._pool_plan(island, ctx, f.kind, 1, None)
    assert plan and plan[0][0] in rich
    for number in rich:
        if shares.held(co.record(island, number), OWNERS_NAME) >= 4:
            sell_quarter(island, number)
    left = [n for n in rich if shares.sole_holder(island, n) == OWNERS_NAME]
    plan = EntryExit._pool_plan(island, ctx, f.kind, 1, None)
    assert {n for n, _ in plan} <= set(left)


# --- 比べの道具 -------------------------------------------------------------------


def test_same_snapshots_ignores_only_the_register(tmp_path):
    """tools/measure/same_snapshots.py: 名簿の欄だけが違う写しは「同じ」、ほかが 1 つでも違えば
    「違う」。株主が資本家階級だけでない写しは、比べの前提が崩れているので「違う」。"""
    import json
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "measure"))
    import same_snapshots

    def snapshot(firm, stat=1):
        island = {"id": 1, "economy": {"firms": {"1": firm, "2": {"owner": "state"}}}}
        return {"world": {"islands": [island]}, "stats": {"1": {"gdp": stat}}}

    def write(name, data):
        path = tmp_path / name
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    old = write("old.json", snapshot({"owner": "private", "dividend": 5}))
    held = {"owner": "private", "dividend": 5, "shares": {"hh:owners": 7}, "issued": 7}
    assert same_snapshots.compare(old, write("new.json", snapshot(held)))[0]
    changed = dict(held, dividend=6)
    same, lines = same_snapshots.compare(old, write("changed.json", snapshot(changed)))
    assert not same and any("dividend" in line for line in lines)
    assert not same_snapshots.compare(old, write("stat.json", snapshot(held, stat=2)))[0]
    mixed = dict(held, shares={"hh:owners": 6, "hh:general": 1})
    same, lines = same_snapshots.compare(old, write("mixed.json", snapshot(mixed)))
    assert not same and any("資本家階級だけでない" in line for line in lines)
    broken = dict(held, issued=8)
    assert not same_snapshots.compare(old, write("broken.json", snapshot(broken)))[0]
