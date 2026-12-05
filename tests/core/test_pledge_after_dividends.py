"""株担保の借入の返済を、配当の入った後に払う（W-238。loans.pledge_after_dividends）。

銀行の段は市場の段の後にあり、配当はさらに後に入る。資本家階級は銀行の段で預金が足りずに遅れ、
3 回続いて焦げ付いていた（9 ターン目に半分ほどの島。
担保の株は借入の数十倍あり、ターンの終わりには足りていた）。"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core import ledger
from hakoniwa_core.economy import OWNERS, banks, household
from hakoniwa_core.modules.banking import PLEDGE_LATER, Banking, settle_pledge_later
from tests.core.test_finance import context, island_of
from tests.core.test_finance import game as game  # noqa: F401
from tests.core.test_finance import warmed as warmed  # noqa: F401


def _short_owners(game, world):
    """資本家階級に 1 ターンで返す株担保の借入を持たせ、銀行の段の前に手持ちを 1 だけ残す。"""
    island = island_of(world, "market")
    owners = household(OWNERS)
    bank = banks.active_banks(island)[0]
    banks.lend(island, bank, owners, 10**6, banks.PLEDGE, 1, world.turn - 1, 0)
    loan = banks.loans_by_borrower(island, owners)[-1]
    money = ledger.money(island, owners)
    ledger.pay(island, owners, ledger.GOV, money - 1, "subsidy")
    island.scratch.clear()
    return island, owners, loan


@pytest.mark.parametrize("on", [False, True])
def test_pledge_short_at_banking_is_paid_after_dividends(game, warmed, monkeypatch, on):  # noqa: F811
    monkeypatch.setitem(game.config.get("loans"), "pledge_after_dividends", on)
    world = copy.deepcopy(warmed)
    island, owners, loan = _short_owners(game, world)
    ctx = context(game, world, "banking")
    Banking()._service_loans(island, ctx, {b: [0, 0] for b in banks.bank_list(island)})
    if not on:
        assert loan.arrears == 1  # 切では銀行の段で遅れる
        return
    assert loan.arrears == 0  # 入では銀行の段では遅れにしない
    left = island.scratch[PLEDGE_LATER][loan.id]
    assert left > 0
    # 配当が入った（政府から戻す形で手持ちを足す）後の参入と退出の段の初めに払う
    ledger.pay(island, ledger.GOV, owners, 2 * left, "subsidy")
    before = banks.outstanding(island, loan)
    settle_pledge_later(island, context(game, world, "entry_exit"))
    assert loan.arrears == 0
    assert banks.outstanding(island, loan) == before - min(left, before)
    assert PLEDGE_LATER not in island.scratch


def test_pledge_still_short_after_dividends_counts_arrears(game, warmed, monkeypatch):  # noqa: F811
    monkeypatch.setitem(game.config.get("loans"), "pledge_after_dividends", True)
    world = copy.deepcopy(warmed)
    island, owners, loan = _short_owners(game, world)
    Banking()._service_loans(
        island, context(game, world, "banking"), {b: [0, 0] for b in banks.bank_list(island)}
    )
    settle_pledge_later(island, context(game, world, "entry_exit"))
    assert loan.arrears == 1  # 配当の後でも足りなければ遅れ
