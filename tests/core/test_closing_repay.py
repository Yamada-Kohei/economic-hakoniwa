"""閉める施設の借入を企業が返す（FM-89。切り替え firms.closing_repay。W-80 の下調べ、2026-12-20）。

閉鎖を終える民営の施設は、預金で先に未払いの賃金と税を払い、借入と未払いの残りに預金が足りなければ、
属する民営の企業の預金で全部を払えるときだけ企業から回して返し、倒産させずに閉じる。企業でも全部を
払えなければ今までどおり倒産（動かさない差し押さえ）。切なら前のまま。
"""

from __future__ import annotations

import copy
from dataclasses import replace

from hakoniwa_core import ledger
from hakoniwa_core.economy import (
    GENERAL,
    OWNERS,
    SEIZED,
    arrears,
    banks,
    companies,
    facility_entity,
    household,
    receivership,
)
from hakoniwa_core.modules.firms import EntryExit, firm_repays_closing
from tests.core.test_finance import context, island_of
from tests.core.test_finance import game as game  # noqa: F401  （試験の部品を使い回す）
from tests.core.test_finance import warmed as warmed  # noqa: F401
from tests.core.test_receivership import _working

LOAN = 10_000_000


def _closing(game, warmed, monkeypatch, on, firm_money, wages=0, money=0):
    """借入 LOAN を持ち、預金が money で、未払い賃金 wages のある、閉鎖の終わりに来た民営の施設。
    属する企業の預金は firm_money にそろえる。"""
    monkeypatch.setitem(game.config.raw["firms"]["closing_repay"], "enabled", on)
    world = copy.deepcopy(warmed)
    island = island_of(world, "market")
    f = _working(game, world, island)
    number = companies.private_firm_of(island, f)
    assert number is not None
    entity = facility_entity(f.id)
    bank = banks.active_banks(island)[0]
    banks.lend(island, bank, entity, LOAN, banks.CONSTRUCTION, 12, world.turn, 500)
    owners = household(OWNERS)
    ledger.pay(island, entity, owners, ledger.money(island, entity), "equity_return")
    ledger.pay(island, owners, entity, money, "test_top_up")
    arrears.add_wages(island, entity, household(GENERAL), wages)
    firm = companies.entity(number)
    have = ledger.money(island, firm)
    if have > firm_money:
        ledger.pay(island, firm, owners, have - firm_money, "test_take")
    else:
        ledger.pay(island, owners, firm, firm_money - have, "test_top_up")
    assert ledger.money(island, firm) == firm_money
    f.economy["closing"] = world.turn
    f.economy[receivership.SALE_BOOK] = banks.book_capital(f)
    late = replace(
        context(game, world, "entry_exit"), turn=world.turn + game.config.get("firms.sale_turns")
    )
    return island, f, number, late


def _debt(island, f):
    return banks.debt_of(island, facility_entity(f.id))


def test_switched_off_a_closing_facility_with_a_loan_left_goes_bankrupt(game, warmed, monkeypatch):  # noqa: F811
    """切なら前のまま: 企業に預金があっても、施設の預金で借入を返しきれなければ倒産（動かさない
    差し押さえ）。"""
    island, f, number, late = _closing(game, warmed, monkeypatch, False, 3 * LOAN)
    EntryExit._finish_closing(island, late, f)
    assert isinstance(f.economy.get(SEIZED), dict) and f.economy[SEIZED]["run"] is False
    assert ledger.money(island, companies.entity(number)) == 3 * LOAN
    assert companies.DEFAULTED in companies.record(island, number)


def test_firm_repays_the_loan_of_a_closing_facility(game, warmed, monkeypatch):  # noqa: F811
    """入なら、企業の預金で全部を払えるときは企業が返し、施設は倒産させずに閉じる（企業は融資の
    実績を失わない）。"""
    island, f, number, late = _closing(game, warmed, monkeypatch, True, 3 * LOAN, money=LOAN // 4)
    owed = _debt(island, f)
    EntryExit._finish_closing(island, late, f)
    assert f not in island.facilities
    assert any(e.kind == "facility_closed" for e in island.log)
    assert not any(e.kind == "facility_bankrupt" for e in island.log)
    assert companies.DEFAULTED not in companies.record(island, number)
    assert not banks.loans_by_borrower(island, facility_entity(f.id))
    assert island.stats["firms.closing_repaid"] == owed - LOAN // 4
    # 回した分だけ企業の預金が減る（取り除くときに在庫の代金などの残りは出資者の企業に戻る）
    assert ledger.money(island, companies.entity(number)) >= 3 * LOAN - (owed - LOAN // 4)


def test_firm_that_cannot_pay_it_all_gives_nothing(game, warmed, monkeypatch):  # noqa: F811
    """入でも、企業の預金で全部を払えなければ回さず、今までどおり倒産（不足は企業への債権）。"""
    island, f, number, late = _closing(game, warmed, monkeypatch, True, LOAN // 2)
    EntryExit._finish_closing(island, late, f)
    assert isinstance(f.economy.get(SEIZED), dict)
    assert ledger.money(island, companies.entity(number)) == LOAN // 2
    assert "firms.closing_repaid" not in island.stats


def test_unpaid_wages_come_before_the_loan(game, warmed, monkeypatch):  # noqa: F811
    """入なら、閉鎖を終える施設は預金で先に未払いの賃金を払う（借入より先。倒産と取り除きと同じ順）。
    切では借入を先に返し、賃金は差し押さえの請求に残っていた。"""
    wages = LOAN // 5
    off = _closing(game, warmed, monkeypatch, False, 0, wages=wages, money=wages)
    island, f, _, late = off
    EntryExit._finish_closing(island, late, f)
    assert sum(f.economy[SEIZED]["claims"][arrears.WAGES].values()) == wages

    island, f, _, late = _closing(game, warmed, monkeypatch, True, 0, wages=wages, money=wages)
    EntryExit._finish_closing(island, late, f)
    assert arrears.total(island, facility_entity(f.id)) == 0
    assert sum(f.economy[SEIZED]["claims"][arrears.WAGES].values()) == 0


def test_firm_pays_wages_and_taxes_left_on_the_facility_with_the_loan(game, warmed, monkeypatch):  # noqa: F811
    """入なら、施設の預金で未払いの賃金と税を払いきれないときも、企業は借入と未払いの残りを
    まとめて全部回し、回した後にもう一度未払いの賃金と税を払う（借入より先）。施設は倒産させずに
    閉じる（ネオンの見直し #9601 の 1 番: companies.draw の後の 2 回目の arrears.settle の道）。"""
    wages, tax, money = LOAN // 5, LOAN // 20, LOAN // 10
    island, f, number, late = _closing(
        game, warmed, monkeypatch, True, 3 * LOAN, wages=wages, money=money
    )
    entity = facility_entity(f.id)
    arrears.add_tax(island, entity, tax)
    owed = _debt(island, f)
    firm_repays_closing(island, f)
    # 回した直後に未払いの賃金と税は払い終え、施設の預金には借入の分だけが残る
    assert arrears.total(island, entity) == 0
    assert arrears.total(island, entity, arrears.TAX_ARREARS) == 0
    assert ledger.money(island, entity) == owed
    assert island.stats["firms.closing_repaid"] == owed + wages + tax - money
    EntryExit._finish_closing(island, late, f)
    assert f not in island.facilities
    assert not any(e.kind == "facility_bankrupt" for e in island.log)
    assert companies.DEFAULTED not in companies.record(island, number)
    assert island.stats["firms.closing_repaid"] == owed + wages + tax - money


def test_firm_keeps_the_amount_of_its_own_unpaid_tax(game, warmed, monkeypatch):  # noqa: F811
    """入でも、企業に未払いの法人税があれば、その分は回さずに残す（companies.spare）。預金から
    未払いの税を引いた分で全部を払えなければ回さず倒産、払えれば回して閉じ、企業の未払いの税は
    そのまま残る（ネオンの見直し #9601 の 1 番: 企業の未払いの税の道）。"""
    tax = LOAN // 4
    owners = household(OWNERS)

    island, f, number, late = _closing(game, warmed, monkeypatch, True, 0)
    firm = companies.entity(number)
    owed = _debt(island, f)
    arrears.add_tax(island, firm, tax)
    ledger.pay(island, owners, firm, owed + tax - 1, "test_top_up")
    EntryExit._finish_closing(island, late, f)
    assert isinstance(f.economy.get(SEIZED), dict)
    assert "firms.closing_repaid" not in island.stats
    assert ledger.money(island, firm) == owed + tax - 1
    assert arrears.total(island, firm, arrears.TAX_ARREARS) == tax

    island, f, number, late = _closing(game, warmed, monkeypatch, True, 0)
    firm = companies.entity(number)
    owed = _debt(island, f)
    arrears.add_tax(island, firm, tax)
    ledger.pay(island, owners, firm, owed + tax, "test_top_up")
    EntryExit._finish_closing(island, late, f)
    assert f not in island.facilities
    assert island.stats["firms.closing_repaid"] == owed
    assert arrears.total(island, firm, arrears.TAX_ARREARS) == tax
    assert ledger.money(island, firm) >= tax
