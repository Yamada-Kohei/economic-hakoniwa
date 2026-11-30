"""株担保の借入の返済を、家計の買い物の前に取り置く（W-238。loans.pledge_first）。

銀行の段は市場の段の後にあり、配当はさらに後に入る。資本家階級が買い物で預金を使うと、返済の段で
足りずに遅れ、9 ターン目に半分ほどの島で焦げ付いた（ターンの終わりには足りていた）。"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core import ledger
from hakoniwa_core.economy import OWNERS, Payer, banks, funds, household, retail
from hakoniwa_core.economy.households import pledge_service
from hakoniwa_core.modules.market import Market
from tests.core.test_finance import context, island_of
from tests.core.test_finance import game as game  # noqa: F401
from tests.core.test_finance import warmed as warmed  # noqa: F401


def _left_after_orders(game, world) -> tuple[int, int]:
    """資本家階級が買い物の注文を出した後に使えるお金と、株担保の借入の返済の額。"""
    island = island_of(world, "market")
    owners = household(OWNERS)
    bank = banks.active_banks(island)[0]
    money = ledger.money(island, owners)
    # 手持ちを預けた借入だけにする（借りた額をそのまま次のターンに返す。1 ターンで返す借入）
    ledger.pay(island, owners, ledger.GOV, money, "subsidy")
    banks.lend(island, bank, owners, money, banks.PLEDGE, 1, world.turn - 1, 0)
    service = pledge_service(island, OWNERS)
    assert service > 0
    ctx = context(game, world, "market")
    island.scratch.clear()
    island.scratch["freight_household"] = 0
    retail.prepare(island, game.config)
    Market()._household_orders(island, ctx, {}, 0, {"grain": 10**8, "food": 10**8})
    # 返済の額（利子を含む）が手持ちを少し超えることがあるので、取り置けるのは手持ちまで
    return funds.available(island, Payer(owners)), min(service, money)


@pytest.mark.parametrize("on", [False, True])
def test_owners_keep_the_pledge_repayment_before_shopping(game, warmed, monkeypatch, on):  # noqa: F811
    monkeypatch.setitem(game.config.get("loans"), "pledge_first", on)
    left, service = _left_after_orders(game, copy.deepcopy(warmed))
    if on:
        assert left >= service
    else:
        assert left < service  # 切では買い物で使い、返済の段の前に足りなくなる
