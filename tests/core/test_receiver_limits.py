"""管財人の運転資金の歯止めと管財人の期限（BK-56・FM-78。W-338。2026-12-17）。

切り替え firms.receiver_limits.enabled（既定は切）が入のとき、管財人の運転資金（BK-50）の利子は
余り（次の支払いを超えた預金）から払い、払えない分は残高に足さず銀行の利益にも数えない。余りで
元金を先に返し、「預金 ＋ 在庫 ＋ 今の売り値」（枠）を超えて貸さず、超えた分は先に銀行の損として
消す。差し押さえから firms.receiver_limits.loan_turns たっても返しきれない管財人の施設は清算に
移り、動かさない差し押さえの施設は firms.sale_turns のうちに売れなければ、売れない在庫を持って
いても取り壊す。
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger
from hakoniwa_core.economy import (
    OWNERS,
    banks,
    books,
    facility_entity,
    household,
    in_receivership,
    is_stopped,
    receivership,
)
from hakoniwa_core.economy.start import next_payments
from hakoniwa_core.modules import failures
from hakoniwa_core.modules.banking import Banking
from hakoniwa_core.modules.firms import EntryExit
from tests.core.test_finance import books_ok, context, open_books, run
from tests.core.test_finance import game as game  # noqa: F401  （試験の部品を使い回す）
from tests.core.test_finance import warmed as warmed  # noqa: F401
from tests.core.test_receivership import _setup, _working


@pytest.fixture
def limits(game, monkeypatch):  # noqa: F811
    """歯止めを入にする（試験が済めば元に戻る）。"""
    monkeypatch.setitem(game.config.raw["firms"]["receiver_limits"], "enabled", True)
    return game.config


def _seize(game, world, island, earning=False):
    """預金を持ち主に返してから倒産させた管財人の施設（次の支払いの分を管財人の運転資金で借りた所）。"""
    f = _working(game, world, island, earning)
    entity = facility_entity(f.id)
    ledger.pay(island, entity, household(OWNERS), ledger.money(island, entity), "equity_return")
    failures.bankrupt(island, context(game, world, "failures"), f)
    assert in_receivership(f)
    return f


def _unsold_output(game, f):
    """施設の作る物の売れ残りの在庫（在庫を売っている間は「動かない」に数えない。firms の
    _exit_signal）。"""
    good = next(iter(fac.recipe_of(game.defs, fac.steady(f))["outputs"]))
    return {good: [[0, 10_000]]}


def _service(game, world, island):
    Banking()._service_loans(
        island, context(game, world, "banking"), {b: [0, 0] for b in banks.bank_list(island)}
    )


def _flow(island, bank, item):
    """銀行のこのターンの収支の項目（economy/books.py）。"""
    return books.facility_items(island).get(banks.bank_number(bank), {}).get(item, 0)


def test_switch_is_off_by_default(game):  # noqa: F811
    """既定は切（入にするのは測りの後。CONTRIBUTING の GT-44）。"""
    assert receivership.limits_on(game.config) is False
    assert game.config.get("firms.receiver_limits.loan_turns") == 24


def _charge(game, world, island, f):
    """管財人の運転資金の今月の利子を、銀行の段の利払いと同じ額で取る。(利子の額, 払った額) を
    返す。"""
    ctx = context(game, world, "banking")
    rate_of = ctx.formula("loan_rate")
    due = paid = 0
    for loan in receivership.loans_of(island, facility_entity(f.id)):
        loan.rate = rate_of(island, ctx, loan.lender, loan.borrower)
        interest = ledger.interest(banks.outstanding(island, loan), loan.rate)
        due += interest
        paid += receivership.charge_interest(island, ctx, loan, interest)
    return due, paid


def test_unpaid_interest_is_kept_off_the_balance_and_profit(game, warmed, limits):  # noqa: F811
    """余りがなければ利子は払わず、残高に足さず、銀行の利益にも数えない。差し押さえの記録に未収の
    利子として銀行ごとに覚える（未収利息の不計上）。銀行の段の利払いも、入ならこの形で取る。"""
    world, island = _setup(game, warmed)
    f = _seize(game, world, island)
    entity = facility_entity(f.id)
    ctx = context(game, world, "banking")
    assert receivership.spare(island, ctx, f) == 0  # 借りた分は次の支払いに充てる
    before = receivership.owed(island, f)
    lenders = {x.lender for x in receivership.loans_of(island, entity)}
    profit = {b: _flow(island, b, books.INTEREST) for b in lenders}
    open_books(island)
    due, paid = _charge(game, world, island, f)
    books_ok(game, island)
    assert due > 0 and paid == 0
    assert receivership.owed(island, f) == before
    memo = f.economy["foreclosed"][receivership.UNPAID]
    assert set(memo) == lenders and sum(memo.values()) == due
    assert {b: _flow(island, b, books.INTEREST) for b in lenders} == profit
    # 銀行の段の利払いでも、残高は増えず、遅れにもならず、未収の利子が増える
    _service(game, world, island)
    assert receivership.owed(island, f) == before
    assert all(x.arrears == 0 for x in receivership.loans_of(island, entity))
    assert sum(f.economy["foreclosed"][receivership.UNPAID].values()) > due


def test_interest_is_paid_from_spare_cash(game, warmed, limits):  # noqa: F811
    """次の支払いを超えた預金があれば、その中から利子を払い、銀行の利子の収入に数える。"""
    world, island = _setup(game, warmed)
    f = _seize(game, world, island)
    entity = facility_entity(f.id)
    owed = receivership.owed(island, f)
    ledger.pay(island, household(OWNERS), entity, owed, "capital_injection")
    lenders = {x.lender for x in receivership.loans_of(island, entity)}
    income = {b: _flow(island, b, books.INTEREST) for b in lenders}
    money = ledger.money(island, entity)
    open_books(island)
    due, paid = _charge(game, world, island, f)
    books_ok(game, island)
    assert paid == due > 0
    assert money - ledger.money(island, entity) == paid
    assert receivership.owed(island, f) == owed  # 利子は残高に足さない
    assert not f.economy["foreclosed"].get(receivership.UNPAID)
    assert sum(_flow(island, b, books.INTEREST) - income[b] for b in lenders) == paid


def test_spare_cash_repays_the_receiver_loan_first(game, warmed, limits):  # noqa: F811
    """次の支払いを超えた預金で、管財人の運転資金の元金を先に返す（キャッシュスイープ）。"""
    world, island = _setup(game, warmed)
    f = _seize(game, world, island)
    entity = facility_entity(f.id)
    owed = receivership.owed(island, f)
    extra = owed // 2
    ledger.pay(island, household(OWNERS), entity, extra, "capital_injection")
    ctx = context(game, world, "banking")
    open_books(island)
    receivership.fund(island, ctx, f)
    books_ok(game, island)
    assert receivership.owed(island, f) == owed - extra
    assert ledger.money(island, entity) == next_payments(island, game.defs, game.config, f)
    assert in_receivership(f)


def test_new_receiver_loans_stay_within_the_estate(game, warmed, limits):  # noqa: F811
    """新しく貸すのは、預金・在庫・今の売り値の和（枠）から残高を引いた分まで（ボローイングベース）。
    枠を超える分は借りられないまま残る（期限の前は清算に移さない）。"""
    world, island = _setup(game, warmed)
    f = _seize(game, world, island)
    entity = facility_entity(f.id)
    ctx = context(game, world, "banking")
    seized = f.economy["foreclosed"]
    # 運転資金を使い切り、在庫も売り値もほとんどない施設にする
    ledger.pay(island, entity, household(OWNERS), ledger.money(island, entity), "equity_return")
    f.stock = {}
    seized["book"] = 0
    owed = receivership.owed(island, f)
    room = receivership.cover(island, game.config, f, ctx.turn) - owed
    assert room <= 0
    short = next_payments(island, game.defs, game.config, f)
    assert short > 0
    left = receivership.fund(island, ctx, f)
    # 枠を超えた分は先に消すので、残高は枠まで下がり、新しくは貸さない
    assert receivership.owed(island, f) <= receivership.cover(island, game.config, f, ctx.turn)
    assert left == short
    assert in_receivership(f)


def test_loan_above_the_estate_is_written_down_and_recovered_when_sold(game, warmed, limits):  # noqa: F811
    """残高が枠を超えた分は、その月に貸し手の損として消し（部分直接償却）、額を覚える。売れたときは
    残っている元金、先に消した分（貸し倒れの戻り）、未収の利子（利子の収入）の順に、前からの請求より
    先に返す。"""
    world, island = _setup(game, warmed)
    f = _seize(game, world, island)
    entity = facility_entity(f.id)
    ctx = context(game, world, "banking")
    owed = receivership.owed(island, f)
    # 余りがないので、1 か月分の利子は未収の利子になる
    unpaid, _ = _charge(game, world, island, f)
    assert unpaid > 0
    # 借りたお金を賃金に使い切ったとみて、在庫も売り値も小さくする
    ledger.pay(island, entity, household(OWNERS), ledger.money(island, entity), "equity_return")
    f.stock = {}
    f.economy["foreclosed"]["book"] = 0
    lenders = sorted({x.lender for x in receivership.loans_of(island, entity)})
    losses = {b: _flow(island, b, books.WRITE_OFF) for b in lenders}
    open_books(island)
    written = receivership.write_down(island, ctx, f)
    books_ok(game, island)
    left = receivership.owed(island, f)
    assert written == owed - left > 0
    assert left <= receivership.cover(island, game.config, f, ctx.turn)
    memo = f.economy["foreclosed"][receivership.WRITTEN]
    assert sum(memo.values()) == written
    assert sum(_flow(island, b, books.WRITE_OFF) - losses[b] for b in lenders) == written
    assert sum(f.economy["foreclosed"][receivership.UNPAID].values()) == unpaid
    # 十分な値段で売れる
    price = (left + written + unpaid) * 2
    ledger.pay(island, household(OWNERS), entity, price, "capital_injection")
    own = ledger.money(island, entity) - price
    income = {b: _flow(island, b, books.INTEREST) for b in lenders}
    losses = {b: _flow(island, b, books.WRITE_OFF) for b in lenders}
    open_books(island)
    seized = failures.close_foreclosure(island, f, own + price, "foreclosure_sale")
    books_ok(game, island)
    assert not receivership.loans_of(island, entity)
    assert not seized.get(receivership.WRITTEN) and not seized.get(receivership.UNPAID)
    assert sum(losses[b] - _flow(island, b, books.WRITE_OFF) for b in lenders) == written
    assert sum(_flow(island, b, books.INTEREST) - income[b] for b in lenders) == unpaid


def test_receivership_past_its_term_moves_to_liquidation(game, warmed, limits):  # noqa: F811
    """差し押さえから firms.receiver_limits.loan_turns たっても管財人の運転資金を返しきれない
    施設は、動かすのをやめて清算に移り（会社更生の廃止から破産へ）、firms.sale_turns のうちに
    売れなければ、売れない在庫を持っていても取り壊す。"""
    world, island = _setup(game, warmed)
    f = _seize(game, world, island)
    ctx = context(game, world, "banking")
    term = game.config.get("firms.receiver_limits.loan_turns")
    seized = f.economy["foreclosed"]
    seized["since"] = ctx.turn - term
    assert receivership.owed(island, f) > 0
    open_books(island)
    receivership.fund(island, ctx, f)
    books_ok(game, island)
    assert not in_receivership(f) and is_stopped(f)
    assert f.economy["target"] == 0
    end = seized[receivership.WIND_UP]
    assert end == ctx.turn + game.config.get("firms.sale_turns")
    assert any(e.kind == "receivership_converted" for e in island.log)
    assert island.stats["firms.receiver_converted"] == 1
    # 売れない在庫を持ったまま止まっていても、取り壊す時までは売りに出したまま残る
    f.stock = _unsold_output(game, f)
    f.operating_rate = 0
    exit_ctx = context(game, world, "entry_exit")
    EntryExit()._foreclosures(island, replace(exit_ctx, turn=end - 1))
    assert f in island.facilities and "foreclosed" in f.economy
    EntryExit()._foreclosures(island, replace(exit_ctx, turn=end))
    assert f not in island.facilities
    assert any(e.kind == "foreclosure_demolished" for e in island.log)


def test_receivership_that_pays_its_own_way_keeps_running_after_its_term(game, warmed, limits):  # noqa: F811
    """運転資金を返しきって自分の稼ぎで次の支払いを払える管財人の施設は、期限の後も動かし、売りに
    出し続ける（立て直しの見込みのある事業を壊さない）。"""
    world, island = _setup(game, warmed)
    f = _seize(game, world, island)
    entity = facility_entity(f.id)
    ctx = context(game, world, "banking")
    owed = receivership.owed(island, f)
    ledger.pay(island, household(OWNERS), entity, owed, "capital_injection")
    f.economy["foreclosed"]["since"] = ctx.turn - game.config.get(
        "firms.receiver_limits.loan_turns"
    )
    receivership.fund(island, ctx, f)
    assert receivership.owed(island, f) == 0
    assert in_receivership(f)


def test_stopped_seizure_with_unsold_stock_is_demolished_only_when_switched_on(
    game,
    warmed,
    monkeypatch,  # noqa: F811
):
    """閉鎖の途中で倒産した動かさない差し押さえの施設は、在庫を売っている間は動かないに数えないので、
    切のときは売れない在庫があると取り壊されない。入のときは firms.sale_turns で取り壊す。"""
    world, island = _setup(game, warmed)
    f = _working(game, world, island)
    f.economy["closing"] = world.turn
    failures.bankrupt(island, context(game, world, "failures"), f)
    assert is_stopped(f)
    f.stock = _unsold_output(game, f)
    f.operating_rate = 0
    ctx = context(game, world, "entry_exit")
    late = replace(ctx, turn=ctx.turn + game.config.get("firms.sale_turns"))
    EntryExit()._foreclosures(island, ctx)
    EntryExit()._foreclosures(island, late)
    assert f in island.facilities  # 切: 前のまま
    monkeypatch.setitem(game.config.raw["firms"]["receiver_limits"], "enabled", True)
    EntryExit()._foreclosures(island, ctx)  # 取り壊す時を決める
    assert f.economy["foreclosed"][receivership.WIND_UP] == late.turn
    EntryExit()._foreclosures(island, late)
    assert f not in island.facilities


def test_turns_with_the_limits_keep_the_books(game, warmed, monkeypatch):  # noqa: F811
    """入のまま何ターンか回しても帳簿が合い（記録の段が毎ターン確かめる）、管財人の運転資金は利子で
    膨らまない。"""
    monkeypatch.setitem(game.config.raw["firms"]["receiver_limits"], "enabled", True)
    monkeypatch.setitem(game.config.raw["firms"]["receiver_limits"], "loan_turns", 2)
    world, island = _setup(game, warmed)
    f = _seize(game, world, island)
    entity = facility_entity(f.id)
    lent = receivership.owed(island, f)
    run(game, world, 4)
    assert "foreclosed" not in f.economy or not in_receivership(f) or f not in island.facilities
    if f in island.facilities and "foreclosed" in f.economy:
        # 残っていれば、残高は貸した額を超えない（利子を残高に足さない。新しくは枠の中でだけ貸す）
        assert receivership.owed(island, f) <= max(
            lent, receivership.cover(island, game.config, f, world.turn)
        )
    assert not any(x.purpose == banks.RECEIVER and x.arrears for x in island.loans)
    assert ledger.money(island, entity) >= 0
