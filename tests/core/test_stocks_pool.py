"""共同出資の持ち方（株式市場の段 1 の 1d。設計書 16 SM-17）。
株主が資本家階級だけでない企業（上場企業など）が共同出資に出すときは、資本家階級へ資本を戻さず、
出した企業が新しい企業の株を出した額の割合で持つ。
"""

from __future__ import annotations

from hakoniwa_core import ledger
from hakoniwa_core.economy import companies as co
from hakoniwa_core.economy import facility_entity, shares, stocks
from hakoniwa_core.economy.start import invest
from hakoniwa_core.modules.companies import dissolve
from hakoniwa_core.modules.firms import ENTRY_POOL, EntryExit, _firm_price, _working_members
from hakoniwa_core.state import ACCOUNTING_SELF, OWNER_PRIVATE, Facility
from tests.core.test_balance_round7 import base as base  # noqa: F401
from tests.core.test_balance_round7 import game as game  # noqa: F401
from tests.core.test_finance import books_ok, open_books
from tests.core.test_stocks_market import (  # noqa: F401
    GENERAL_NAME,
    OWNERS_NAME,
    give,
    listed_firm,
    switch,
)


def mixed_firm(game, base, switch, monkeypatch):  # noqa: F811
    """上場企業 number の株の 4 分の 1 を一般の層が持つ島（共同出資は入）。"""
    world, island, ctx, number, venue = listed_firm(game, base, switch)
    monkeypatch.setitem(game.config.get("firms"), "pool_equity", {"enabled": True, "share": 0.5})
    rec = co.record(island, number)
    count = shares.held(rec, OWNERS_NAME) // 4
    shares.transfer(island, number, OWNERS_NAME, GENERAL_NAME, count, "equity_transfer")
    return world, island, ctx, number


def new_site(island, like):
    """建て始めたばかりの民営の施設（参入の段が出資の前に作る形）。"""
    f = Facility(
        id=island.next_facility_id(),
        kind=like.kind,
        x=like.x,
        y=like.y,
        recipe=like.recipe,
        owner=OWNER_PRIVATE,
        accounting=ACCOUNTING_SELF,
        economy={"capital": 0},
        ext={"private_entry": True},
    )
    island.facilities.append(f)
    return f


def pure_firm(island, number):
    return next(
        n
        for n in sorted(int(k) for k in island.economy.firms)
        if n != number
        and co.members(island, n)
        and shares.sole_holder(island, n) == OWNERS_NAME
        and co.record(island, n)[co.OWNER] == OWNER_PRIVATE
    )


def test_firms_with_other_holders_join_the_pool_when_the_market_is_on(
    game,  # noqa: F811
    base,  # noqa: F811
    switch,  # noqa: F811
    monkeypatch,
):
    world, island, ctx, number = mixed_firm(game, base, switch, monkeypatch)
    kind = sorted(f.kind for f in co.members(island, number))[0]
    for key in island.economy.firms:
        give(island, co.entity(int(key)), 0)
    give(island, co.entity(number), 1_000_000)
    assert EntryExit._pool_plan(island, ctx, kind, 400_000, None) == [(number, 400_000)]
    switch(enabled=False)  # 株式市場が切なら、今までどおり株主が資本家階級だけの企業に限る
    assert EntryExit._pool_plan(island, ctx, kind, 400_000, None) == []


def test_a_pooling_firm_with_other_holders_holds_the_new_firm(
    game,  # noqa: F811
    base,  # noqa: F811
    switch,  # noqa: F811
    monkeypatch,
):
    """株主の混ざった企業は新しい施設にじかに出資し、新しい企業の株を出した額の割合で持つ。株主が
    資本家階級だけの企業は、今までどおり資本家階級へ資本を戻す。"""
    world, island, ctx, number = mixed_firm(game, base, switch, monkeypatch)
    other = pure_firm(island, number)
    par = game.config.get("stocks.par")
    give(island, co.entity(number), 3_000_000)
    give(island, co.entity(other), 3_000_000)
    give(island, OWNERS_NAME, 0)
    site = new_site(island, co.members(island, number)[0])
    entity = facility_entity(site.id)
    worth = co.net_worths(island)[number]
    open_books(island)
    island.scratch[ENTRY_POOL] = [(number, 1_000_000), (other, 600_000)]
    direct = EntryExit._draw_pool(island, entity)
    assert direct == 1_000_000
    assert ledger.money(island, entity) == 1_000_000
    assert ledger.money(island, OWNERS_NAME) == 600_000  # 資本家階級だけの企業の分は戻る
    assert island.stats["firms.pooled"] >= 1_600_000
    invest(island, OWNERS_NAME, entity, 600_000)
    EntryExit._join_pooled(island, ctx, site, direct)
    born = co.firm_of(site)
    assert born is not None and born not in (number, other)
    rec = co.record(island, born)
    assert shares.register(rec) == {
        co.entity(number): 1_000_000 // par,
        OWNERS_NAME: 600_000 // par,
    }
    assert not shares.is_listed(rec)
    # 出した企業の純資産は変わらない（預金が、新しい企業の株の値打ちに替わった）
    stake = co.stake_values(island)[number]
    assert abs(stake - 1_000_000) <= par
    assert abs(co.net_worths(island)[number] - worth) <= par
    assert shares.problems(island) == []
    books_ok(game, island)
    # じかに出資していない施設は、その場では企業に入れない（次の月の企業の段が入れる）
    plain = new_site(island, site)
    EntryExit._join_pooled(island, ctx, plain, 0)
    assert co.firm_of(plain) is None


def test_a_dissolved_firm_passes_its_holdings_to_its_shareholders(
    game,  # noqa: F811
    base,  # noqa: F811
    switch,  # noqa: F811
    monkeypatch,
):
    """ほかの企業の株を持つ企業が消えるとき、持ち株は株主に株数の割合で渡る。"""
    world, island, ctx, number = mixed_firm(game, base, switch, monkeypatch)
    other = pure_firm(island, number)
    holder = co.entity(number)
    target = co.record(island, other)
    held = shares.held(target, OWNERS_NAME)
    moved = held // 2
    shares.transfer(island, other, OWNERS_NAME, holder, moved, "equity_transfer")
    assert shares.stakes(island, holder) == {other: moved}
    mine = shares.register(co.record(island, number))
    total = sum(mine.values())
    open_books(island)
    for f in co.members(island, number):  # 施設のなくなった企業にする
        co.leave(island, f)
    dissolve(island, ctx)
    assert co.record(island, number) is None
    table = shares.register(target)
    assert holder not in table and sum(table.values()) == held
    got = table[GENERAL_NAME]
    assert abs(got - moved * mine[GENERAL_NAME] // total) <= 1
    assert table[OWNERS_NAME] == held - got
    assert shares.problems(island) == []
    books_ok(game, island)


def test_the_takeover_price_leaves_out_the_holdings(game, base, switch, monkeypatch):  # noqa: F811
    """上場企業の国有化の値段（平均の時価総額）から、企業が持つほかの企業の株の値打ちを引く
    （国は買わず、企業が消えるときに株主に渡る）。"""
    world, island, ctx, number = mixed_firm(game, base, switch, monkeypatch)
    other = pure_firm(island, number)
    rec = co.record(island, number)
    rec[stocks.PRICES] = [1000, 1000]
    working = _working_members(island, number)
    full = _firm_price(island, number, working)
    assert full == stocks.average_cap(island, number)
    count = shares.held(co.record(island, other), OWNERS_NAME) // 2
    shares.transfer(island, other, OWNERS_NAME, co.entity(number), count, "equity_transfer")
    stake = co.stake_values(island)[number]
    assert stake > 0
    assert _firm_price(island, number, working) == max(0, full - stake)


# --- 計画経済に替えるときの買い取りの値段（SM-22） -----------------------------------


def planned_payout(game, base, switch, monkeypatch, price):  # noqa: F811
    """上場企業の株の 4 分の 1 を技術者の層が持つ島を計画経済に替え、技術者の層が受け取った額と
    持っていた株数を返す。値段の記録は price だけ。"""
    from hakoniwa_core.economy import household
    from hakoniwa_core.modules import politics as politics_stage

    world, island, ctx, number, venue = listed_firm(game, base, switch)
    layer = next(x for x in sorted(island.economy.households) if x not in ("owners", "general"))
    name = household(layer)
    rec = co.record(island, number)
    count = shares.held(rec, OWNERS_NAME) // 4
    shares.transfer(island, number, OWNERS_NAME, name, count, "equity_transfer")
    rec[stocks.PRICE] = price
    rec[stocks.PRICES] = [price]
    before = ledger.money(island, name)
    open_books(island)
    politics_stage.change_economy(island, {"economy": "planned"}, ctx)
    books_ok(game, island)
    assert co.record(island, number) is None
    assert not any(rec[co.OWNER] == OWNER_PRIVATE for rec in island.economy.firms.values())
    assert stocks.staff_wanted(island, game.config, game.defs, venue) == 0  # 取引所は閉じる
    return ledger.money(island, name) - before, count


def test_the_switch_to_planning_pays_the_average_market_value(game, base, switch, monkeypatch):  # noqa: F811
    """計画経済に替えるとき、上場企業の株主には平均の時価総額が株数の割合で渡る。帳簿の値段より
    高くても安くても同じ。"""
    for price in (5000, 1000, 40):
        got, count = planned_payout(game, base, switch, monkeypatch, price)
        assert abs(got - price * count) <= max(10, price * count // 200), (price, got, count)
