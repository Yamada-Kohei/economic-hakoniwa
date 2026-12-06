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


# --- 見直しで直した所（PR #849 のネオンの見直し） -------------------------------------


def test_nationalizing_a_firm_passes_its_holdings_to_its_shareholders(
    game,  # noqa: F811
    base,  # noqa: F811
    switch,  # noqa: F811
    monkeypatch,
):
    """企業を 1 社だけ国有化するときも、その企業が持つほかの企業の株は株主に渡る（消えた企業が
    名簿に残らない）。"""
    from hakoniwa_core.modules.firms import nationalize_firm

    world, island, ctx, number = mixed_firm(game, base, switch, monkeypatch)
    other = pure_firm(island, number)
    target = co.record(island, other)
    held = shares.held(target, OWNERS_NAME)
    moved = held // 2
    shares.transfer(island, other, OWNERS_NAME, co.entity(number), moved, "equity_transfer")
    rec = co.record(island, number)
    rec[stocks.PRICES] = [1000, 1000]
    mine = dict(shares.register(rec))
    price = _firm_price(island, number, _working_members(island, number))
    give(island, ledger.GOV, max(ledger.money(island, ledger.GOV), price + 1_000_000))
    open_books(island)
    nationalize_firm(island, {"firm": number}, ctx)
    assert co.record(island, number) is None
    table = shares.register(target)
    assert co.entity(number) not in table and sum(table.values()) == held
    got = table[GENERAL_NAME]
    assert abs(got - moved * mine[GENERAL_NAME] // sum(mine.values())) <= 1
    assert shares.problems(island) == []
    books_ok(game, island)


def test_cross_holdings_do_not_depend_on_the_firm_numbers(game, base, switch, monkeypatch):  # noqa: F811
    """持ち合いの輪の中の持ち株は 0 と数える。輪の外から輪の中の企業を持つ分はふつうに数え、
    企業の番号の順で変わらない。"""
    world, island, ctx, number = mixed_firm(game, base, switch, monkeypatch)
    firms = [number]
    while len(firms) < 3:
        firms.append(
            next(
                n
                for n in sorted(int(k) for k in island.economy.firms)
                if n not in firms
                and co.members(island, n)
                and co.record(island, n)[co.OWNER] == OWNER_PRIVATE
            )
        )
    a, b, c = sorted(firms)
    for n in firms:  # どれも非上場にして、純資産で数える
        stocks.delist(co.record(island, n))
    own = {a: 100_000, b: 200_000, c: 50_000}

    def cross(first, second, outsider):
        """first と second が互いの株を半分ずつ持ち、outsider が second の株を 4 分の 1 持つ。"""
        for holder, target, share in (
            (first, second, 2),
            (second, first, 2),
            (outsider, second, 4),
        ):
            rec = co.record(island, target)
            source = max(
                (h for h in shares.register(rec) if h.startswith("hh:")),
                key=lambda h: shares.held(rec, h),
            )
            count = shares.issued(rec) // share
            shares.transfer(island, target, source, co.entity(holder), count, "equity_transfer")

    cross(a, b, c)
    values = co.stake_values(island, own)
    assert values[a] == 0 and values[b] == 0  # 輪の中の持ち株は数えない
    issued = shares.issued(co.record(island, b))
    assert values[c] == own[b] * (issued // 4) // issued  # 輪の外からは、ふつうに数える
    # 輪に入っていない持ち方は今までどおり（子会社の持ち株も入れる）
    assert co._rings({1: [2], 2: [3], 3: []}) == {}
    assert co._rings({1: [2], 2: [1], 3: [1]}) == {1: 1, 2: 1}
    assert co._rings({5: [5]}) == {5: 5}


def test_a_bank_does_not_offer_its_shares_twice_at_a_listing(game, base, switch):  # noqa: F811
    """上場の月、銀行が担保で取った株は売り出しに加わらず、全部を指値なしで 1 回だけ売りに出る。"""
    from hakoniwa_core.economy import banks
    from hakoniwa_core.modules.stocks import bank_quotes, listing_book

    world, island, ctx, number, venue = listed_firm(game, base, switch)
    rec = co.record(island, number)
    stocks.delist(rec)  # まだ上場していない企業にする
    bank = banks.bank_list(island)[0]
    count = shares.held(rec, OWNERS_NAME) // 5
    shares.transfer(island, number, OWNERS_NAME, bank, count, "equity_transfer")
    book = listing_book(island, ctx, number, co.net_worths(island)[number])
    assert all(q.holder != bank for q in book.sells)
    bank_quotes(island, number, book)
    offered = sum(q.quantity for q in book.sells if q.holder == bank)
    assert offered == count * book.times


def test_the_switch_to_planning_pays_out_after_arrears_and_takes_back_cash(
    game,  # noqa: F811
    base,  # noqa: F811
    switch,  # noqa: F811
    monkeypatch,
):
    """計画経済に替えるとき、上場企業の株主には、企業の未払いの税を払った上で平均の時価総額が
    渡る。企業の預金が多ければその分だけ国の払う額が減り、国債は国庫の出た純額だけ増える。"""
    from hakoniwa_core.economy import arrears, debt, household
    from hakoniwa_core.modules import politics as politics_stage

    grown = {}
    for extra, tax in ((0, 0), (700_000, 0), (0, 300_000)):
        world, island, ctx, number, venue = listed_firm(game, base, switch)
        layer = next(x for x in sorted(island.economy.households) if x not in ("owners", "general"))
        holder = household(layer)
        rec = co.record(island, number)
        name = co.entity(number)
        count = shares.held(rec, OWNERS_NAME) // 4
        shares.transfer(island, number, OWNERS_NAME, holder, count, "equity_transfer")
        rec[stocks.PRICE] = 1000
        rec[stocks.PRICES] = [1000]
        issued = shares.issued(rec)
        give(island, name, ledger.money(island, name) + extra)
        if tax:
            ledger.create(island, ledger.GOV, arrears.TAX_ARREARS, name, tax, "tax_arrears")
        assert politics_stage._market_targets(island) == {number: 1000 * issued}
        before = ledger.money(island, holder)
        bonds = debt.total_debt(island)
        open_books(island)
        politics_stage._nationalize_all(island, ctx)
        books_ok(game, island)
        assert co.record(island, number) is None
        assert arrears.total(island, name, arrears.TAX_ARREARS) == 0
        got = ledger.money(island, holder) - before
        assert abs(got - 1000 * count) <= 1, (extra, tax, got)
        grown[extra, tax] = debt.total_debt(island) - bonds
        assert island.log[-1].args["price"] == grown[extra, tax] > 0
    # 企業の預金が多い分だけ、国の払う額（国債）が減る。未払いの税の分は、国が企業に足して払う
    assert grown[700_000, 0] == grown[0, 0] - 700_000
    assert grown[0, 300_000] == grown[0, 0] + 300_000
