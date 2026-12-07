"""公募増資（株式市場の段 1 の 1d。設計書 16 SM-15・16）。
上場企業が新しい施設の出資を新しい株で集める: 参入の段で予告し、次の月の段 stocks で売り出し、
売れた分だけ払い込む（わずかしか売れなければ取りやめ）。
"""

from __future__ import annotations

import pytest

from hakoniwa_core import ledger
from hakoniwa_core.economy import GENERAL, OWNERS, shares, stocks
from hakoniwa_core.economy import companies as co
from hakoniwa_core.modules.firms import EntryExit
from hakoniwa_core.modules.stocks import Quote, Stocks
from tests.core.test_balance_round7 import base as base  # noqa: F401
from tests.core.test_balance_round7 import game as game  # noqa: F401
from tests.core.test_finance import books_ok, open_books
from tests.core.test_stocks_households import market, set_spare
from tests.core.test_stocks_market import (  # noqa: F401
    GENERAL_NAME,
    OWNERS_NAME,
    give,
    listed_firm,
    run_month,
    switch,
)


@pytest.fixture(autouse=True)
def no_household_orders(monkeypatch):
    """注文は試験が手で作る（家計の層の注文は使う試験だけが戻す）。"""
    import hakoniwa_core.modules.stocks as module

    monkeypatch.setattr(module, "SOURCES", [])


def plan_for(game, island, ctx, kind, need, rate=1.0, exclude=None):  # noqa: F811
    return stocks.offering_plan(
        island, game.defs, game.config, ctx.turn, kind, lambda n: need, lambda n: rate, exclude
    )


def kind_of(island, number):
    return sorted(f.kind for f in co.members(island, number))[0]


# --- 公募できる企業と条件（SM-15） ---------------------------------------------------


def test_a_listed_firm_can_raise_what_its_cash_does_not_cover(game, base, switch):  # noqa: F811
    world, island, ctx, number, venue = listed_firm(game, base, switch)
    config = game.config
    rec = co.record(island, number)
    rec[stocks.EARNINGS] = [shares.issued(rec) * 5] * 12  # 利益利回りは年 6%（値段 1000）
    kind = kind_of(island, number)
    for key in island.economy.firms:  # ほかの企業は上場の条件を外す（公募できるのは上場企業だけに）
        if int(key) != number:
            island.economy.firms[key][stocks.EARNINGS] = [-1] * 12
    cap = stocks.market_cap(island, number)
    give(island, co.entity(number), 100_000)
    need = 100_000 + cap // 10
    # 集めるのは「出す出資 − 企業の手元」に、企業が払う売買の手数料を足した額（手取りで届く）
    amount = stocks.raise_for(config, cap // 10)
    assert amount > cap // 10
    assert amount - stocks.trade_fee(config, amount) >= cap // 10
    assert plan_for(game, island, ctx, kind, need) == (number, amount)
    # 手元で足りる企業は公募しない
    assert plan_for(game, island, ctx, kind, 100_000) is None
    # 時価総額の stocks.offering_cap を超える額は集めない
    too_much = 100_000 + int(cap * config.get("stocks.offering_cap")) + 1
    assert plan_for(game, island, ctx, kind, too_much) is None
    # 出資の見込みの利益率が、今の株の利益利回りを stocks.offering_margin だけ上回るときだけ
    worth = co.net_worths(island)[number]
    rate = stocks.earnings_yield(island, config, number, worth)
    margin = config.get("stocks.offering_margin")
    assert plan_for(game, island, ctx, kind, need, rate + margin + 0.001) is not None
    assert plan_for(game, island, ctx, kind, need, rate + margin - 0.001) is None
    # 除く企業・予告中の企業・取りやめたばかりの企業は公募しない
    assert plan_for(game, island, ctx, kind, need, exclude=number) is None
    stocks.announce_offering(island, number, cap // 10, kind, ctx.turn)
    assert rec[stocks.OFFERING] == {"amount": cap // 10, "kind": kind, "turn": ctx.turn}
    assert stocks.WANTS not in rec  # もう上場している
    assert plan_for(game, island, ctx, kind, need) is None
    del rec[stocks.OFFERING]
    rec[stocks.OFFER_STOP] = ctx.turn - config.get("stocks.offering_retry_turns") + 1
    assert plan_for(game, island, ctx, kind, need) is None
    rec[stocks.OFFER_STOP] -= 1
    assert plan_for(game, island, ctx, kind, need) is not None
    # 切り替えが切なら何もしない
    switch(enabled=False)
    assert plan_for(game, island, ctx, kind, need) is None


def test_a_firm_that_could_list_announces_and_asks_to_list(game, base, switch):  # noqa: F811
    """まだ上場していない企業は、上場の条件を満たせば、お金が要る印を付けて次の月に上場し、一緒に
    新しい株を出す（SM-06・07）。"""
    world, island, ctx, number, venue = listed_firm(game, base, switch)
    rec = co.record(island, number)
    del rec[shares.LISTED]
    del rec[stocks.PRICE]
    kind = kind_of(island, number)
    for key in island.economy.firms:
        if int(key) != number:
            island.economy.firms[key][stocks.EARNINGS] = [-1] * 12
    config = game.config
    give(island, co.entity(number), 0)
    worth = co.net_worths(island)[number]
    assert stocks.meets_listing(island, config, number, ctx.turn, worth)
    # 上場の料金を今の預金で払えない企業は、公募を予告しない（次の月に上場できない）
    assert plan_for(game, island, ctx, kind, 50_000) is None
    value = stocks.fair_value(island, config, number, stocks.base_premium(config), worth)
    fee = stocks.listing_fee(config, value * shares.issued(rec))
    assert fee > 0
    have = 10 * fee
    give(island, co.entity(number), have)
    worth = co.net_worths(island)[number]
    value = stocks.fair_value(island, config, number, stocks.base_premium(config), worth)
    fee = stocks.listing_fee(config, value * shares.issued(rec))
    assert 0 < fee < have
    # 集める額は、上場の料金を払った後の手元で数え、売買の手数料の分を足す
    found = plan_for(game, island, ctx, kind, have + 50_000)
    assert found == (number, stocks.raise_for(config, 50_000 + fee))
    stocks.announce_offering(island, number, 50_000, kind, ctx.turn)
    assert rec[stocks.WANTS] == ctx.turn and stocks.OFFERING in rec


def test_an_unlisted_firm_that_cannot_list_does_not_announce_again(game, base, switch):  # noqa: F811
    """予告の次の月に上場できなかった企業の公募は取りやめ、しばらく出し直さない（毎月予告し直して
    ほかの企業の公募や共同出資をふさがない）。"""
    world, island, ctx, number, venue = listed_firm(game, base, switch, listings_per_turn=0)
    rec = co.record(island, number)
    del rec[shares.LISTED]
    del rec[stocks.PRICE]
    stocks.announce_offering(island, number, 50_000, kind_of(island, number), ctx.turn - 1)
    assert stocks.WANTS in rec
    stage = Stocks()
    plan = stage.collect(island, ctx)
    assert number not in plan.books
    stage.apply(island, stage.resolve({island.id: plan}, ctx)[island.id], ctx)
    assert stocks.OFFERING not in rec and stocks.WANTS not in rec
    assert rec[stocks.OFFER_STOP] == ctx.turn
    assert not stocks.can_offer(island, game.config, number, ctx.turn)
    assert [e.kind for e in island.log if e.kind == "stock_offering_dropped"]


def test_a_delisted_firm_drops_its_offering(game, base, switch, monkeypatch):  # noqa: F811
    """予告の次の月に上場をやめる企業の公募は、取りやめの記録を残して消える。"""
    world, island, ctx, number, venue, rec = offered(game, base, switch)
    monkeypatch.setattr(stocks, "delist_reason", lambda *a, **k: "delist_no_facility")
    stage = Stocks()
    plan = stage.collect(island, ctx)
    stage.apply(island, stage.resolve({island.id: plan}, ctx)[island.id], ctx)
    assert not shares.is_listed(rec)
    assert stocks.OFFERING not in rec and rec[stocks.OFFER_STOP] == ctx.turn
    assert [e.kind for e in island.log if e.kind == "stock_offering_dropped"]


# --- 売り出しと払い込み（SM-15） -----------------------------------------------------


def test_a_listed_firm_also_raises_the_fee_for_staying_listed(game, base, switch):  # noqa: F811
    """上場企業の公募は、払い込みの月に払う上場を続ける料金も集める額に入れる（全部売れたのに、料金を
    払った後の手元が出資に足りなくならないように。SM-15）。"""
    rate = game.config.get("stocks.annual_fee")
    assert rate > 0
    world, island, ctx, number, venue = listed_firm(game, base, switch, annual_fee=rate)
    config = game.config
    rec = co.record(island, number)
    rec[stocks.EARNINGS] = [shares.issued(rec) * 5] * 12
    kind = kind_of(island, number)
    for key in island.economy.firms:
        if int(key) != number:
            island.economy.firms[key][stocks.EARNINGS] = [-1] * 12
    firm = co.entity(number)
    cap = stocks.market_cap(island, number)
    give(island, firm, 100_000)
    short = 200_000
    assert short < cap * config.get("stocks.offering_cap")
    need = co.spare(island, number) + short
    found = plan_for(game, island, ctx, kind, need)
    assert found is not None and found[0] == number
    amount = found[1]
    assert amount > stocks.raise_for(config, short)  # 売買の手数料だけの額より多く集める
    # 次の月に全部売れる: 手数料と上場を続ける料金を払った後も、出資に足りる
    stocks.announce_offering(island, number, amount, kind, ctx.turn - 1)
    open_books(island)
    price = stocks.offer_price(config, 1000)
    count = -(-amount // price)
    assert ledger.money(island, GENERAL_NAME) > 2 * count * price
    outcome = run_month(island, ctx, number, [Quote(GENERAL_NAME, count, price)], [])
    assert outcome.volume == count
    upkeep = stocks.upkeep_fee(config, stocks.market_cap(island, number))
    assert upkeep > 0
    assert co.spare(island, number) >= need
    assert shares.problems(island) == []
    books_ok(game, island)


def offered(game, base, switch, amount=200_000, **values):  # noqa: F811
    world, island, ctx, number, venue = listed_firm(game, base, switch, **values)
    rec = co.record(island, number)
    stocks.announce_offering(island, number, amount, kind_of(island, number), ctx.turn - 1)
    return world, island, ctx, number, venue, rec


def test_new_shares_are_paid_in_when_they_sell(game, base, switch):  # noqa: F811
    world, island, ctx, number, venue, rec = offered(game, base, switch)
    config = game.config
    open_books(island)
    price = stocks.offer_price(config, 1000)
    assert price == int(1000 * (1 - config.get("stocks.offering_discount")))
    count = -(-200_000 // price)
    firm = co.entity(number)
    cash, general = ledger.money(island, firm), ledger.money(island, GENERAL_NAME)
    issued, owners = shares.issued(rec), shares.held(rec, OWNERS_NAME)
    plan = Stocks().collect(island, ctx)
    book = plan.books[number]
    assert book.offering == count
    assert [(q.holder, q.quantity, q.limit) for q in book.sells] == [(firm, count, price)]
    # 全部売れる買いを出す: 払い込み、株が増え、代金は企業に入る
    outcome = run_month(island, ctx, number, [Quote(GENERAL_NAME, count, price)], [])
    assert outcome.volume == count and outcome.price == price
    assert shares.issued(rec) == issued + count and shares.held(rec, GENERAL_NAME) == count
    assert shares.held(rec, OWNERS_NAME) == owners  # 前からの株主の株数は変わらない
    paid = count * price
    fee = stocks.trade_fee(config, paid)
    assert ledger.money(island, firm) == cash + paid - fee
    assert ledger.money(island, GENERAL_NAME) == general - paid - fee
    account = ledger.account(GENERAL_NAME, ledger.EQUITY, firm)
    assert ledger.balance(island, account) == paid
    assert stocks.OFFERING not in rec and stocks.OFFER_STOP not in rec
    assert rec[stocks.PRICE] == price
    stats = island.stats
    assert stats["stocks.raised"] == paid and stats["stocks.fees"] == 2 * fee
    assert stats["stocks.volume"] == 0  # 新しい株は売り買いの株数に数えない
    assert [e.args["shares"] for e in island.log if e.kind == "stock_offered"] == [count]
    assert shares.problems(island) == []
    books_ok(game, island)


def test_an_offering_that_sells_in_part_issues_what_was_sold(game, base, switch):  # noqa: F811
    """売れ残った公募は、売れた分だけ新しい株を出す。しばらく出し直さない。"""
    world, island, ctx, number, venue, rec = offered(game, base, switch)
    config = game.config
    open_books(island)
    price = stocks.offer_price(config, 1000)
    count = -(-200_000 // price)
    sold = count // 2
    assert sold >= stocks.offering_floor(config, count)
    firm = co.entity(number)
    cash, general = ledger.money(island, firm), ledger.money(island, GENERAL_NAME)
    issued = shares.issued(rec)
    outcome = run_month(island, ctx, number, [Quote(GENERAL_NAME, sold, price)], [])
    assert outcome.volume == sold and outcome.price == price
    assert shares.issued(rec) == issued + sold and shares.held(rec, GENERAL_NAME) == sold
    paid = sold * price
    fee = stocks.trade_fee(config, paid)
    assert ledger.money(island, firm) == cash + paid - fee
    assert ledger.money(island, GENERAL_NAME) == general - paid - fee
    assert ledger.balance(island, ledger.account(GENERAL_NAME, ledger.EQUITY, firm)) == paid
    assert stocks.OFFERING not in rec and rec[stocks.OFFER_STOP] == ctx.turn
    assert not stocks.can_offer(island, config, number, ctx.turn + 1)
    assert rec[stocks.PRICE] == price
    assert island.stats["stocks.raised"] == paid and island.stats["stocks.fees"] == 2 * fee
    logged = [e for e in island.log if e.kind.startswith("stock_offer")]
    assert [e.kind for e in logged] == ["stock_offered_part"]
    assert logged[0].args["shares"] == sold and logged[0].args["offered"] == count
    assert logged[0].args["amount"] == paid
    assert shares.problems(island) == []
    books_ok(game, island)


def test_an_offering_that_hardly_sells_is_cancelled(game, base, switch):  # noqa: F811
    """売れた株数が売り出した数の stocks.offering_min に届かない公募は取りやめ（お金も株も
    動かない）。"""
    world, island, ctx, number, venue, rec = offered(game, base, switch)
    config = game.config
    price = stocks.offer_price(config, 1000)
    count = -(-200_000 // price)
    floor = stocks.offering_floor(config, count)
    assert 1 < floor < count
    firm = co.entity(number)
    cash, general = ledger.money(island, firm), ledger.money(island, GENERAL_NAME)
    table = dict(shares.register(rec))
    # 下限に 1 株足りない買い: 取りやめ
    outcome = run_month(island, ctx, number, [Quote(GENERAL_NAME, floor - 1, price)], [])
    assert outcome.volume == floor - 1
    assert shares.register(rec) == table
    assert ledger.money(island, firm) == cash and ledger.money(island, GENERAL_NAME) == general
    assert stocks.OFFERING not in rec and rec[stocks.OFFER_STOP] == ctx.turn
    assert rec[stocks.PRICE] == 1000  # 成り立たなかった値段を残さない
    assert island.stats["stocks.raised"] == 0 and island.stats["stocks.fees"] == 0
    assert [e.kind for e in island.log if e.kind.startswith("stock_offer")] == [
        "stock_offering_cancelled"
    ]
    assert not stocks.can_offer(island, config, number, ctx.turn + 1)
    # 買い手がいない月も取りやめ。公募の指値は気配に数えない（値段は前のまま）
    stocks.announce_offering(island, number, 200_000, kind_of(island, number), ctx.turn - 1)
    del rec[stocks.OFFER_STOP]
    run_month(island, ctx, number, [], [])
    assert rec[stocks.PRICE] == 1000 and rec[stocks.OFFER_STOP] == ctx.turn
    # 下限ちょうどなら出す。stocks.offering_min が 1 なら、全部売れたときだけ
    stocks.announce_offering(island, number, 200_000, kind_of(island, number), ctx.turn - 1)
    del rec[stocks.OFFER_STOP]
    run_month(island, ctx, number, [Quote(GENERAL_NAME, floor, price)], [])
    assert shares.held(rec, GENERAL_NAME) == floor
    switch(offering_min=1.0)
    assert stocks.offering_floor(config, count) == count


def test_a_buyer_short_of_money_gets_the_shares_it_can_pay_for(game, base, switch):  # noqa: F811
    """買い手のお金が足りない分は出さない（払える株数だけ払い込む）。"""
    world, island, ctx, number, venue, rec = offered(game, base, switch)
    config = game.config
    from tests.core.test_stocks_households import ENGINEERS_NAME

    price = stocks.offer_price(config, 1000)
    count = -(-200_000 // price)
    can = count // 2
    cost = can * price
    give(island, ENGINEERS_NAME, cost + stocks.trade_fee(config, cost))
    issued = shares.issued(rec)
    run_month(island, ctx, number, [Quote(ENGINEERS_NAME, count, price)], [])
    assert shares.held(rec, ENGINEERS_NAME) == can and shares.issued(rec) == issued + can
    assert ledger.money(island, ENGINEERS_NAME) == 0
    assert rec[stocks.OFFER_STOP] == ctx.turn
    assert shares.problems(island) == []


def test_a_buyer_without_the_money_cancels_the_offering(game, base, switch):  # noqa: F811
    world, island, ctx, number, venue, rec = offered(game, base, switch)
    price = stocks.offer_price(game.config, 1000)
    count = -(-200_000 // price)
    from tests.core.test_stocks_households import ENGINEERS_NAME

    give(island, ENGINEERS_NAME, 1000)
    table = dict(shares.register(rec))
    run_month(island, ctx, number, [Quote(ENGINEERS_NAME, count, price)], [])
    assert shares.register(rec) == table and rec[stocks.OFFER_STOP] == ctx.turn
    assert ledger.money(island, ENGINEERS_NAME) == 1000


def test_an_offering_announced_this_month_waits_for_the_next(game, base, switch):  # noqa: F811
    world, island, ctx, number, venue = listed_firm(game, base, switch)
    rec = co.record(island, number)
    stocks.announce_offering(island, number, 200_000, kind_of(island, number), ctx.turn)
    plan = Stocks().collect(island, ctx)
    assert plan.books[number].offering == 0 and plan.books[number].sells == []
    run_month(island, ctx, number, [], [])
    assert rec[stocks.OFFERING]["turn"] == ctx.turn  # 予告は残る（売り出すのは次の月）


def test_households_subscribe_at_the_offer_price(game, base, switch, monkeypatch):  # noqa: F811
    """家計の層は、公募の値段が値踏みより安ければ、回せるお金で応じる（SM-13 の段の注文に公募の
    値段の段が入る）。"""
    import hakoniwa_core.modules.stocks as module

    monkeypatch.setattr(module, "SOURCES", [module.household_orders])
    world, island, ctx, number, venue = market(game, base, switch)
    rec = co.record(island, number)
    rec[stocks.EARNINGS] = [shares.issued(rec) * 20] * 12  # 値踏みは値段 1000 より高い
    stocks.announce_offering(island, number, 100_000, kind_of(island, number), ctx.turn - 1)
    set_spare(game, island, GENERAL, 8_000_000)
    firm = co.entity(number)
    cash, issued = ledger.money(island, firm), shares.issued(rec)
    open_books(island)
    stage = Stocks()
    plan = stage.collect(island, ctx)
    price = stocks.offer_price(game.config, 1000)
    bids = [q for q in plan.books[number].buys if q.holder == GENERAL_NAME and q.limit >= price]
    assert sum(q.quantity for q in bids) >= plan.books[number].offering
    stage.apply(island, stage.resolve({island.id: plan}, ctx)[island.id], ctx)
    count = plan.books[number].offering
    assert shares.issued(rec) == issued + count
    assert ledger.money(island, firm) > cash and island.stats["stocks.raised"] >= 100_000
    assert shares.problems(island) == []
    books_ok(game, island)


# --- 出資を集める順（SM-16） ---------------------------------------------------------


def test_entry_announces_an_offering_before_pooling(game, base, switch, monkeypatch):  # noqa: F811
    """1 社でも資本家階級でも出せないとき、上場企業が公募を予告する（この月は建てない）。切り替えが
    切なら、今までどおり出資の不足。"""
    world, island, ctx, number, venue = listed_firm(game, base, switch)
    config = game.config
    rec = co.record(island, number)
    kind = kind_of(island, number)
    monkeypatch.setattr(co, "choose_investor", lambda *a, **k: None)
    monkeypatch.setitem(config.get("firms"), "pool_equity", {"enabled": False, "share": 0.5})
    give(island, OWNERS_NAME, 0)
    for key in island.economy.firms:
        give(island, co.entity(int(key)), 0)
        if int(key) != number:
            island.economy.firms[key][stocks.EARNINGS] = [-1] * 12
    amount = stocks.market_cap(island, number) // 5
    switch(enabled=False)
    reason, _ = EntryExit()._finance(island, ctx, amount, 10**12, kind)
    assert reason == "owners_short" and stocks.OFFERING not in rec
    switch()
    # 居抜きの買い取りの出資には、公募も、資本家階級が株を売る道も使わない（新しい施設だけ）
    reason, _ = EntryExit()._finance(island, ctx, amount, 10**12, kind, buyout=True)
    assert reason == "owners_short" and stocks.OFFERING not in rec
    assert stocks.RAISE not in island.economy.finance
    reason, args = EntryExit()._finance(island, ctx, amount, 10**12, kind)
    assert reason == "offering_announced"
    offer = rec[stocks.OFFERING]
    assert offer["kind"] == kind and offer["turn"] == ctx.turn
    assert 0 < offer["amount"] <= amount and args["amount"] == offer["amount"]
    assert [e.kind for e in island.log if e.kind == "stock_offering_announced"]
    # 予告中は次の公募を予告しない（ほかに公募できる企業がなければ出資の不足）
    reason, _ = EntryExit()._finance(island, ctx, amount, 10**12, kind)
    assert reason == "owners_short"
    # 見込みの利益が小さく、融資の返済の余裕の審査に通らない事業は公募しない
    del rec[stocks.OFFERING]
    reason, _ = EntryExit()._finance(island, ctx, amount, 0, kind)
    assert reason == "owners_short" and stocks.OFFERING not in rec


def test_a_firm_lists_and_sells_new_shares_in_the_same_month(game, base, switch):  # noqa: F811
    """お金が要って上場する企業は、上場の月に、今の株主の売り出しと一緒に新しい株も出す（SM-07）。
    新しい株は、株を分けた後の 1 株で数える。"""
    world, island, ctx, number, venue = listed_firm(game, base, switch)
    rec = co.record(island, number)
    del rec[shares.LISTED]
    del rec[stocks.PRICE]
    for key in island.economy.firms:
        if int(key) != number:
            island.economy.firms[key][stocks.EARNINGS] = [-1] * 12
    stocks.announce_offering(island, number, 300_000, kind_of(island, number), ctx.turn - 1)
    firm = co.entity(number)
    open_books(island)
    plan = Stocks().collect(island, ctx)
    book = plan.books[number]
    assert book.listing and book.offering > 0
    price = stocks.offer_price(game.config, book.reference)
    assert book.offering == -(-300_000 // price)
    floated = sum(q.quantity for q in book.sells if q.holder != firm)
    before = shares.issued(rec) * book.times
    cash = ledger.money(island, firm)
    total = floated + book.offering
    outcome = run_month(island, ctx, number, [Quote(GENERAL_NAME, total, book.reference)], [])
    assert outcome.volume == total
    assert shares.is_listed(rec) and stocks.WANTS not in rec and stocks.OFFERING not in rec
    assert shares.issued(rec) == before + book.offering
    assert shares.held(rec, GENERAL_NAME) == total
    assert ledger.money(island, firm) > cash  # 新しい株の代金 − 上場の料金 − 手数料
    assert island.stats["stocks.raised"] == book.offering * outcome.price
    assert island.stats["stocks.volume"] == floated
    assert shares.problems(island) == []
    books_ok(game, island)


def test_an_offering_is_dropped_when_the_exchange_is_closed(game, base, switch):  # noqa: F811
    """予告の次の月に取引所が動いていなければ、上場企業の公募は取りやめ（しばらく出し直さない）。"""
    world, island, ctx, number, venue, rec = offered(game, base, switch)
    venue.workers = 0  # 職員のいない取引所は動かない
    rec[stocks.PRICES] = [900, 1000]
    stage = Stocks()
    plan = stage.collect(island, ctx)
    assert not plan.open and plan.books == {}
    stage.apply(island, stage.resolve({island.id: plan}, ctx)[island.id], ctx)
    assert stocks.OFFERING not in rec and rec[stocks.OFFER_STOP] == ctx.turn
    assert [e.kind for e in island.log if e.kind == "stock_offering_dropped"]
    # 取引所が動かなかった月の値段は、国有化の値段の平均に数えない
    assert rec[stocks.PRICES] == [900, 1000]


def test_capitalists_sell_shares_to_fund_a_new_firm(game, base, switch, monkeypatch):  # noqa: F811
    """資本家階級が新しい会社の出資に足りなかった月は、足りない額を覚え、次の月に上場株をその額の分
    だけ売りに出す（公募と同じ割引の指値。投げ売りにしない。SM-16）。"""
    world, island, ctx, number, venue = listed_firm(game, base, switch)
    config = game.config
    rec = co.record(island, number)
    kind = kind_of(island, number)
    monkeypatch.setattr(co, "choose_investor", lambda *a, **k: None)
    monkeypatch.setitem(config.get("firms"), "pool_equity", {"enabled": False, "share": 0.5})
    monkeypatch.setitem(config.get("stocks"), "offering_cap", 0.0)  # 公募はさせない
    give(island, OWNERS_NAME, 0)
    finance = island.economy.finance
    switch(enabled=False)
    reason, args = EntryExit()._finance(island, ctx, 400_000, 10**12, kind)
    assert reason == "owners_short" and stocks.RAISE not in finance
    switch(offering_cap=0.0, asset_floor=0.0)
    rec[stocks.EARNINGS] = [shares.issued(rec) * 5] * 12  # 資本家階級の値踏みは値段より少し高い
    reason, args = EntryExit()._finance(island, ctx, 400_000, 10**12, kind)
    assert reason == "owners_short"
    short = args["need"] - args["have"]
    assert finance[stocks.RAISE] == {"amount": short, "turn": ctx.turn}
    # 同じ月にもっと小さい不足があれば、小さい方だけ売る。大きい不足では書き換えない
    stocks.note_owners_raise(island, config, short + 5, ctx.turn)
    assert finance[stocks.RAISE]["amount"] == short
    stocks.note_owners_raise(island, config, 90_000, ctx.turn)
    assert finance[stocks.RAISE]["amount"] == 90_000
    # この月はまだ売らない。次の月の板に、割引の指値の売りが出る
    assert stocks.owners_raise(island, ctx.turn) == 0
    finance[stocks.RAISE]["turn"] = ctx.turn - 1
    import hakoniwa_core.modules.stocks as module

    monkeypatch.setattr(module, "SOURCES", [module.household_orders])
    fund_plan = Stocks().collect(island, ctx)
    worth = co.net_worths(island)[number]
    value = stocks.fair_value(island, config, number, stocks.premium_of(config, OWNERS), worth)
    assert 1000 < value < 1300
    price = stocks.offer_price(config, value)  # 自分の値踏みを割り引いた値段より安くは売らない
    sells = [q for q in fund_plan.books[number].sells if q.holder == OWNERS_NAME and not q.quoted]
    assert [(q.quantity, q.limit) for q in sells] == [(-(-90_000 // price), price)]
    # 値踏みが値幅のずっと上なら、売りに出さない
    rec[stocks.EARNINGS] = [shares.issued(rec) * 50] * 12
    high_plan = Stocks().collect(island, ctx)
    assert not [q for q in high_plan.books[number].sells if not q.quoted]
    rec[stocks.EARNINGS] = [shares.issued(rec) * 5] * 12
    # 買い手がいなければ売れず、値段も動かない。覚えた額は消える
    monkeypatch.setattr(module, "SOURCES", [])
    held = shares.held(rec, OWNERS_NAME)
    outcome = run_month(island, ctx, number, [], sells)
    assert outcome.volume == 0 and rec[stocks.PRICE] == 1000
    assert shares.held(rec, OWNERS_NAME) == held and stocks.RAISE not in finance


def test_capitalists_do_not_buy_while_they_raise_money(game, base, switch, monkeypatch):  # noqa: F811
    """出資のお金を作るために株を売る月は、資本家階級は預金で株を買わない。"""
    import hakoniwa_core.modules.stocks as module

    world, island, ctx, number, venue = listed_firm(game, base, switch, asset_floor=0.0)
    rec = co.record(island, number)
    rec[stocks.EARNINGS] = [shares.issued(rec) * 20] * 12  # 値踏みは値段よりずっと高い
    count = shares.held(rec, OWNERS_NAME) // 2
    shares.transfer(island, number, OWNERS_NAME, GENERAL_NAME, count, "equity_transfer")
    give(island, OWNERS_NAME, 50_000_000)
    monkeypatch.setattr(module, "SOURCES", [module.household_orders])
    plan = Stocks().collect(island, ctx)
    assert [q for q in plan.books[number].buys if q.holder == OWNERS_NAME]
    island.economy.finance[stocks.RAISE] = {"amount": 90_000, "turn": ctx.turn - 1}
    plan = Stocks().collect(island, ctx)
    assert not [q for q in plan.books[number].buys if q.holder == OWNERS_NAME]


# --- 国有化の値段（SM-22） -----------------------------------------------------------


def test_a_listed_firm_is_nationalized_at_the_average_market_value(game, base, switch):  # noqa: F811
    """上場企業の国有化の値段は、直近の月々の値段の平均で数えた時価総額。株主に株数の割合で払う。
    上場していない企業は今までどおり純資産。"""
    from hakoniwa_core.modules.firms import _firm_price, _working_members, nationalize_firm

    world, island, ctx, number, venue = listed_firm(game, base, switch, takeover_turns=3)
    config = game.config
    rec = co.record(island, number)
    working = _working_members(island, number)
    book = _firm_price(island, number, working)  # 値段の記録がまだない: 純資産
    assert stocks.average_cap(island, number) is None and book > 0
    for price in (700, 1000, 1200, 800):  # 直近 3 か月だけ残る
        rec[stocks.PRICE] = price
        stocks.record_price(config, rec)
    assert rec[stocks.PRICES] == [1000, 1200, 800]
    issued = shares.issued(rec)
    assert stocks.average_cap(island, number) == 1000 * issued
    assert _firm_price(island, number, working) == 1000 * issued != book
    # 段 stocks は、売り買いのない月もその月の値段を記録する
    run_month(island, ctx, number, [], [])
    assert rec[stocks.PRICES] == [1200, 800, 800]
    price = _firm_price(island, number, working)
    count = shares.held(rec, OWNERS_NAME) // 4
    shares.transfer(island, number, OWNERS_NAME, GENERAL_NAME, count, "equity_transfer")
    give(island, ledger.GOV, price + 1_000_000)
    owners, general = ledger.money(island, OWNERS_NAME), ledger.money(island, GENERAL_NAME)
    open_books(island)
    nationalize_firm(island, {"firm": number}, ctx)
    got = ledger.money(island, GENERAL_NAME) - general
    assert abs(got - price * count // issued) <= 1
    assert got + ledger.money(island, OWNERS_NAME) - owners == price
    assert co.record(island, number) is None
    books_ok(game, island)


def test_a_split_keeps_the_market_value(game, base, switch):  # noqa: F811
    """上場した後に株を分けると、1 株の値段の記録も同じだけ割る（時価総額と国有化の値段は同じ）。
    上場企業が新しい株を出すときは市場の値段で数える。"""
    world, island, ctx, number, venue = listed_firm(game, base, switch)
    rec = co.record(island, number)
    rec[stocks.PRICE] = 3000
    rec[stocks.PRICES] = [2400, 3000]
    cap, average = stocks.market_cap(island, number), stocks.average_cap(island, number)
    issued = shares.issued(rec)
    terms = shares.issue_terms(island, number, game.config.get("stocks.par"), [GENERAL_NAME])
    assert terms == shares.Terms(3000 * issued, issued, False)
    assert terms.shares_for(30_000) == 10
    # 1 株の値段が額面より高いので、新しい株を出す前に株を分ける
    terms = shares.prepare_issue(island, number, game.config.get("stocks.par"), [GENERAL_NAME])
    assert shares.issued(rec) == issued * 3
    assert rec[stocks.PRICE] == 1000 and rec[stocks.PRICES] == [800, 1000]
    assert stocks.market_cap(island, number) == cap
    assert stocks.average_cap(island, number) == average
    assert terms.shares_for(30_000) == 30
