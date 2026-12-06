"""株を担保にした借入と上場株（株式市場の段 1 の 1d。設計書 16 SM-20）。
担保の上場株は時価で数える。焦げ付いたら、銀行が担保の上場株を取り、次の月から取引所で売る。
"""

from __future__ import annotations

import pytest

from hakoniwa_core.economy import banks, books, shares, stocks
from hakoniwa_core.economy import companies as co
from hakoniwa_core.modules.banking import Banking
from hakoniwa_core.modules.stocks import Quote, Stocks
from tests.core.test_balance_round7 import base as base  # noqa: F401
from tests.core.test_balance_round7 import game as game  # noqa: F401
from tests.core.test_finance import books_ok, open_books
from tests.core.test_firm_founding_three import _clear_pledges
from tests.core.test_stocks_market import (  # noqa: F401
    GENERAL_NAME,
    OWNERS_NAME,
    listed_firm,
    run_month,
    switch,
)


@pytest.fixture(autouse=True)
def no_household_orders(monkeypatch):
    """注文は試験が手で作る。"""
    import hakoniwa_core.modules.stocks as module

    monkeypatch.setattr(module, "SOURCES", [])


def pledged_island(game, base, switch, amount=None):  # noqa: F811
    """資本家階級が、上場株を持ち、株を担保に借りている島。amount を省くと借りられるだけ借りる。"""
    world, island, ctx, number, venue = listed_firm(game, base, switch)
    _clear_pledges(island)
    bank = banks.active_banks(island)[0]
    ratio = game.config.get("firms.pledge_ratio")
    if amount is None:
        amount = int(co.owners_collateral(island, True) * ratio)
    turns = game.config.get("firms.pledge_turns")
    loan = banks.lend(island, bank, OWNERS_NAME, amount, banks.PLEDGE, turns, ctx.turn, 0)
    return world, island, ctx, number, bank, loan


def test_listed_collateral_is_counted_at_the_market_price(game, base, switch):  # noqa: F811
    """担保の上場株は時価で数える。株価が下がると担保が減り、追い証が出る。"""
    world, island, ctx, number, bank, loan = pledged_island(game, base, switch)
    rec = co.record(island, number)
    held = shares.held(rec, OWNERS_NAME)
    book, market = co.owners_collateral(island), co.owners_collateral(island, True)
    assert Banking._margin_call(island, ctx) == 0
    rec[stocks.PRICE] = 400
    assert co.owners_collateral(island) == book  # 純資産で数える側は変わらない
    assert co.owners_collateral(island, True) == market - 600 * held
    ratio = game.config.get("firms.pledge_ratio")
    call = Banking._margin_call(island, ctx)
    assert call == banks.outstanding(island, loan) - int((market - 600 * held) * ratio) > 0
    # 上場をやめた株は、また純資産で数える
    stocks.delist(rec)
    assert co.owners_collateral(island, True) == book


def test_the_bank_takes_listed_shares_and_sells_them(game, base, switch):  # noqa: F811
    """焦げ付いた借入は、銀行が残りの額の分の上場株を取って全額を損として消し、次の月に取引所で
    売る。売れた代金は貸し倒れの戻りになる。"""
    world, island, ctx, number, bank, loan = pledged_island(game, base, switch, amount=500_000)
    config = game.config
    rec = co.record(island, number)
    held = shares.held(rec, OWNERS_NAME)
    assert held > 500
    loan.arrears = config.get("loans.arrears_limit")
    open_books(island)
    Banking._write_off_mortgage(island, ctx, loan)
    taken = shares.held(rec, bank)
    assert taken == 500_000 // 1000 and shares.held(rec, OWNERS_NAME) == held - taken
    assert banks.outstanding(island, loan) == 0
    assert island.stats["loans.pledge_seized"] == 500_000
    assert island.stats["loans.pledge_write_off"] == 500_000
    books_ok(game, island)
    # 次の月: 銀行は全部を指値なしで売りに出す
    plan = Stocks().collect(island, ctx)
    quotes = [q for q in plan.books[number].sells if q.holder == bank]
    assert [(q.quantity, q.limit) for q in quotes] == [(taken, None)]
    before = banks.net_worth(island, config, bank, ctx.turn)
    outcome = run_month(island, ctx, number, [Quote(GENERAL_NAME, taken, 900)], [])
    assert outcome.volume == taken and outcome.price == 900
    assert shares.held(rec, bank) == 0 and shares.held(rec, GENERAL_NAME) == taken
    fee = stocks.trade_fee(config, taken * 900)
    # 銀行の自己資本は、売れた代金から手数料を引いた分だけ増える
    assert banks.net_worth(island, config, bank, ctx.turn) - before == taken * 900 - fee
    late = banks.facility_of(island, bank).economy[books.LATE]
    assert late == {books.WRITE_OFF: -taken * 900, books.PURCHASES: fee}
    assert shares.problems(island) == []
    books_ok(game, island)


def test_without_listed_shares_the_loan_is_only_written_off(game, base, switch):  # noqa: F811
    world, island, ctx, number, bank, loan = pledged_island(game, base, switch, amount=500_000)
    rec = co.record(island, number)
    stocks.delist(rec)
    loan.arrears = game.config.get("loans.arrears_limit")
    Banking._write_off_mortgage(island, ctx, loan)
    assert banks.outstanding(island, loan) == 0
    assert shares.held(rec, bank) == 0 and "loans.pledge_seized" not in island.stats


def test_seized_shares_follow_the_bank_into_its_successor(game, base, switch):  # noqa: F811
    world, island, ctx, number, bank, loan = pledged_island(game, base, switch, amount=500_000)
    rec = co.record(island, number)
    stocks.seize(island, OWNERS_NAME, bank, 200_000)
    assert shares.held(rec, bank) == 200
    shares.hand_over(island, bank, "bank:999")  # 銀行の引き継ぎ・合併が呼ぶ
    assert shares.held(rec, bank) == 0 and shares.held(rec, "bank:999") == 200
    assert shares.issued(rec) == sum(shares.register(rec).values())
