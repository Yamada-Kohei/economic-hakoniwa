"""共同出資（FM-77。firms.pool_equity）: 新しい会社の出資を 1 社でも資本家階級でも出せないとき、
資本家階級が持つ民営の企業の手元の share の割合までを、つながる業種の順・手元の多い順に出し合う。

建国から 2〜3 年、見込みの黒字の工場が出資の不足で建たなかった（ChatGPT の Steam 版 36 か月の
試しの No.20・28）。
"""

from __future__ import annotations

import pytest

from hakoniwa_core import ledger
from hakoniwa_core.economy import OWNERS, household
from hakoniwa_core.economy import companies as co
from hakoniwa_core.modules.firms import ENTRY_POOL, EntryExit
from tests.core.test_finance import books_ok, open_books
from tests.core.test_firm_founding_three import _set_owners, _setup
from tests.core.test_firm_founding_three import base as base  # noqa: F401
from tests.core.test_firm_founding_three import game as game  # noqa: F401


@pytest.fixture
def switch(game, monkeypatch):  # noqa: F811
    def turn_on(value=True, share=0.5) -> None:
        monkeypatch.setitem(
            game.config.get("firms"), "pool_equity", {"enabled": value, "share": share}
        )

    return turn_on


def _private_firms(island):
    return sorted(
        int(k)
        for k, rec in island.economy.firms.items()
        if rec[co.OWNER] == "private" and co.members(island, int(k))
    )


def _set_spare(island, number, amount):
    name = co.entity(number)
    have = ledger.money(island, name)
    if have > amount:
        ledger.pay(island, name, ledger.GOV, have - amount, "subsidy")
    elif have < amount:
        ledger.pay(island, ledger.GOV, name, amount - have, "grant")


def test_off_no_pooling(game, base, switch):  # noqa: F811
    switch(False)
    world, island, ctx, f, number, other = _setup(game, base)
    assert EntryExit._pool_plan(island, ctx, other, 1000, None) == []


def test_pool_takes_up_to_the_share_and_only_when_it_covers(game, base, switch):  # noqa: F811
    """出すのは各社の手元の share まで。合わせても足りなければ出し合わない。同じ種類の施設を持つ
    会社から先に出す。"""
    switch(share=0.5)
    world, island, ctx, f, number, other = _setup(game, base)
    firms = _private_firms(island)
    assert len(firms) >= 2
    for n in firms:
        _set_spare(island, n, 0)
    _set_spare(island, number, 1_000_000)
    rest = next(n for n in firms if n != number)
    _set_spare(island, rest, 4_000_000)
    plan = EntryExit._pool_plan(island, ctx, f.kind, 2_200_000, None)
    # 同じ種類の施設を持つ会社（number）が先、手元の半分まで
    assert plan[0] == (number, 500_000)
    assert dict(plan)[rest] == 1_700_000
    assert sum(a for _, a in plan) == 2_200_000
    # 合わせても半分ずつでは 2,500,000 までなので、それを超えると出し合わない
    assert EntryExit._pool_plan(island, ctx, f.kind, 2_600_000, None) == []
    # 除く会社（居抜きの売りの元の会社）は出さない
    plan = EntryExit._pool_plan(island, ctx, f.kind, 1_000_000, rest)
    assert rest not in dict(plan) or not plan


def test_draw_moves_the_cash_to_the_capitalists_and_the_books_balance(game, base, switch):  # noqa: F811
    switch()
    world, island, ctx, f, number, other = _setup(game, base)
    open_books(island)
    _set_spare(island, number, 3_000_000)
    owners = household(OWNERS)
    before = ledger.money(island, owners)
    island.scratch[ENTRY_POOL] = [(number, 1_200_000)]
    EntryExit._draw_pool(island)
    assert ledger.money(island, owners) - before == 1_200_000
    assert co.spare(island, number) == 1_800_000
    assert island.stats["firms.pooled"] >= 1_200_000
    assert ENTRY_POOL not in island.scratch
    books_ok(game, island)


def test_finance_pools_when_nobody_alone_can_put_up_the_equity(game, base, switch, monkeypatch):  # noqa: F811
    """1 社でも資本家階級でも出せない（choose_investor が None）とき、会社の手元を合わせて出せれば
    資本家階級が新しい会社を起こす組み立てになる。切なら出資の不足のまま。"""
    world, island, ctx, f, number, other = _setup(game, base)
    monkeypatch.setattr(co, "choose_investor", lambda *a, **k: None)
    _set_owners(island, 0)
    for n in _private_firms(island):
        _set_spare(island, n, 50_000_000)
    amount = 2_000_000
    switch(False)
    reason, _ = EntryExit()._finance(island, ctx, amount, 10**12, other)
    assert reason == "owners_short"
    switch()
    plan = EntryExit()._finance(island, ctx, amount, 10**12, other)
    assert isinstance(plan, list)
    assert island.scratch["entry_investor"] == (household(OWNERS), None)
    pool = island.scratch[ENTRY_POOL]
    assert sum(a for _, a in pool) == amount - sum(p for _, p, _ in plan)


def test_pool_equity_is_on_by_default():
    """測り pool-equity-1206 で線 9 本とも合格して既定を入にした（12-06）。"""
    from hakoniwa_core.game import load_game

    spec = load_game().config.get("firms.pool_equity")
    assert spec == {"enabled": True, "share": 0.5}
