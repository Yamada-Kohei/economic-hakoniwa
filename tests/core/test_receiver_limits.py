"""管財人の運転資金の歯止めと管財人の期限（BK-56・FM-78。W-338。2026-12-17）。

切り替え firms.receiver_limits.enabled（既定は切）が入のとき、管財人の運転資金（BK-50）の利子は
余り（次の支払いを超えた預金）から貸し手ごとの割合で払い、払えない分は残高に足さず銀行の利益にも
数えない。余りで元金を先に返し、「預金 ＋ 在庫 ＋ 今の売り値」（枠）を超えて貸さず、超えた分は先に
銀行の損として消す。先に消した元金も法律の上の元金として、貸す枠・返す割合・期限に数える（ネオンの
見直し #9018・#9019）。差し押さえから firms.receiver_limits.loan_turns たっても返しきれない管財人の
施設は清算に移り、動かさない差し押さえの施設は firms.sale_turns のうちに売れなければ、売れない在庫を
持っていても取り壊す（海運業の船団は国の倉庫へ）。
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
from hakoniwa_core.modules.accounts import Accounts
from hakoniwa_core.modules.banking import Banking
from hakoniwa_core.modules.firms import EntryExit
from hakoniwa_core.trade import reentry, shipping_of
from hakoniwa_core.units import part
from tests.core.test_finance import books_ok, context, open_books, run
from tests.core.test_finance import game as game  # noqa: F401  （試験の部品を使い回す）
from tests.core.test_finance import warmed as warmed  # noqa: F401
from tests.core.test_receivership import _setup, _working


def _switch(game, monkeypatch, on):
    """歯止めの切と入を置く（試験が済めば元に戻る）。来月の資金計画（BK-57）は、どちらでも切にする
    （tests/core/test_receiver_budget.py で見る）。"""
    limits = game.config.raw["firms"]["receiver_limits"]
    monkeypatch.setitem(limits, "enabled", on)
    monkeypatch.setitem(limits, "budget", False)


@pytest.fixture
def limits(game, monkeypatch):  # noqa: F811
    """歯止めを入にする（試験が済めば元に戻る）。"""
    _switch(game, monkeypatch, True)
    return game.config


def _seize(game, world, island, earning=False):
    """預金を持ち主に返してから倒産させた管財人の施設（次の支払いの分を管財人の運転資金で借りた所）。
    この月の決算で払う法人税の分（tax_ahead）は別の試験で見るので、税率は 0 にする。"""
    f = _working(game, world, island, earning)
    entity = facility_entity(f.id)
    ledger.pay(island, entity, household(OWNERS), ledger.money(island, entity), "equity_return")
    failures.bankrupt(island, context(game, world, "failures"), f)
    assert in_receivership(f)
    island.policy.corporate_tax = 0
    return f


def _age(game, seized, turn):
    """歯止めの下で差し押さえてから、管財人の期限（firms.receiver_limits.loan_turns）がたった所。"""
    old = turn - game.config.get("firms.receiver_limits.loan_turns")
    seized["since"] = seized[receivership.LIMITS_FROM] = old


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
    """既定は切（入の世界は品切れの月が増えたので、12-28 に切のまま残すと決めた）。"""
    assert receivership.limits_on(game.config) is False
    assert game.config.get("firms.receiver_limits.loan_turns") == 24


def _charge(game, world, island, f):
    """管財人の運転資金の今月の利子を、銀行の段の利払いと同じ額で取る。(利子の額, 払った額) を
    返す。"""
    ctx = context(game, world, "banking")
    rows = _interest(game, world, island, f)
    paid = receivership.charge_interest(island, ctx, rows)
    return sum(i for _, i in rows), paid


def _interest(game, world, island, f):
    """管財人の運転資金の今月の利子 [(融資, 利子)]（銀行の段の利払いと同じ額）。"""
    ctx = context(game, world, "banking")
    rate_of = ctx.formula("loan_rate")
    rows = []
    for loan in receivership.loans_of(island, facility_entity(f.id)):
        loan.rate = rate_of(island, ctx, loan.lender, loan.borrower)
        rows.append((loan, ledger.interest(banks.outstanding(island, loan), loan.rate)))
    return rows


def _late(island, bank, item):
    """銀行の次の月の決算に入れる項目（決算の後の段で入った分。books.LATE）。"""
    return banks.facility_of(island, bank).economy.get(books.LATE, {}).get(item, 0)


def _strip(island, f, price=0):
    """施設の預金と在庫をなくし、今の売り値を price ほどにする（枠を預金 ＋ 在庫 ＋ 売り値で小さく
    する）。"""
    entity = facility_entity(f.id)
    ledger.pay(island, entity, household(OWNERS), ledger.money(island, entity), "equity_return")
    f.stock = {}
    f.economy["foreclosed"]["book"] = price * 2  # 初めの売り値は帳簿の値打ちの 0.5 倍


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


def test_spare_cash_leaves_the_corporate_tax_of_the_month(game, warmed, limits):  # noqa: F811
    """余りで返すときは、この月の決算の段で払う法人税の分も残す。残さないと、もうかっている施設ほど
    決算の後の預金が次の支払いに足りず、次の月に電気と原料を買えない。繰り越した赤字の分は、税に
    ならないので残さない。"""
    world, island = _setup(game, warmed)
    f = _seize(game, world, island)
    # 在庫の増減がない月で見る（在庫が増えた分の税は、見込みに入らない。tax_ahead の説明）
    books.stock_flows(island).pop(f.id, None)
    entity = facility_entity(f.id)
    ctx = context(game, world, "banking")
    owed = receivership.owed(island, f)
    need = next_payments(island, game.defs, game.config, f)
    assert ledger.money(island, entity) == need
    # この月の売上が、ほかの費用と、運転資金の半分の利益を出した
    items = books.facility_items(island).get(f.id, {})
    cost = -books.operating_margin(items) - items.get(books.INTEREST, 0)
    profit = owed // 2
    books.add(island, f.id, books.SALES, cost + profit)
    ledger.pay(island, household(OWNERS), entity, profit, "capital_injection")
    island.policy.corporate_tax = 3_000
    carry = game.config.get("firms.loss_carry_turns")
    # 繰り越した赤字の 1 つ目は、もう使えない
    f.economy["losses"] = [[ctx.turn - carry, profit], [ctx.turn - 1, profit // 3]]
    tax = part(profit - profit // 3, 3_000)
    assert receivership.tax_ahead(island, ctx, f) == 0  # この月の決算が済んだ後（倒産の段）
    island.books.clear()
    assert receivership.tax_ahead(island, ctx, f) == tax > 0
    open_books(island)
    receivership.fund(island, ctx, f)
    books_ok(game, island)
    assert ledger.money(island, entity) == need + tax
    assert receivership.owed(island, f) == owed - (profit - tax)
    # 決算の段で税を払っても、次の支払いの分の預金が残る（減価償却の分だけ多めに残す。在庫が減価償却
    # より大きく増えた月だけは、払う税が見込みを上回る〔tax_ahead〕ので、在庫の動かない月で見る）
    books.stock_flows(island).pop(f.id, None)
    Accounts().run_island(island, replace(ctx, stage="accounts"))
    (book,) = (b for b in island.books if b.facility == f.id)
    assert 0 < book.items[books.TAX] <= tax
    assert ledger.money(island, entity) >= need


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
    # 十分な値段で売れる。売れるのは決算の後の段なので、戻りと利子は銀行の次の月の決算に入れる
    price = (left + written + unpaid) * 2
    ledger.pay(island, household(OWNERS), entity, price, "capital_injection")
    own = ledger.money(island, entity) - price
    open_books(island)
    seized = failures.close_foreclosure(island, f, own + price, "foreclosure_sale")
    books_ok(game, island)
    assert not receivership.loans_of(island, entity)
    assert not seized.get(receivership.WRITTEN) and not seized.get(receivership.UNPAID)
    assert sum(_late(island, b, books.WRITE_OFF) for b in lenders) == -written
    assert sum(_late(island, b, books.INTEREST) for b in lenders) == unpaid


def test_excess_from_before_the_switch_is_written_down_over_the_term(game, warmed, monkeypatch):  # noqa: F811
    """切から入に替えた世界の、前から差し押さえている施設の、返ってくる見込みを超えた残高は、入に替えた
    月に一度に消さず、期限までの月に割って消す。期限の前の月までに全部消える。"""
    world, island = _setup(game, warmed)
    f = _seize(game, world, island)  # 切のときに差し押さえた
    seized = f.economy["foreclosed"]
    ctx = context(game, world, "banking")
    term = game.config.get("firms.receiver_limits.loan_turns")
    seized["since"] = ctx.turn - 10 * term
    _strip(island, f)
    owed = receivership.owed(island, f)
    monkeypatch.setitem(game.config.raw["firms"]["receiver_limits"], "enabled", True)
    monkeypatch.setattr(receivership, "viable", lambda island, ctx, f: False)  # 新しくは貸さない
    left = [owed]
    for turn in range(ctx.turn, ctx.turn + term):
        open_books(island)
        receivership.fund(island, replace(ctx, turn=turn), f)
        books_ok(game, island)
        left.append(receivership.owed(island, f))
    cuts = [a - b for a, b in zip(left, left[1:], strict=False)]
    excess = owed - left[-1]
    assert in_receivership(f)
    assert left[-1] <= receivership.cover(island, game.config, f, ctx.turn + term - 1)
    assert excess > 0 and max(cuts) - min(cuts) <= term  # どの月もほぼ同じ額（端数だけの差）
    assert receivership.legal_owed(island, f) == owed  # 請求は残る


def test_receivership_past_its_term_moves_to_liquidation(game, warmed, limits):  # noqa: F811
    """差し押さえから firms.receiver_limits.loan_turns たっても管財人の運転資金を返しきれない
    施設は、動かすのをやめて清算に移り（会社更生の廃止から破産へ）、firms.sale_turns のうちに
    売れなければ、売れない在庫を持っていても取り壊す。"""
    world, island = _setup(game, warmed)
    f = _seize(game, world, island)
    ctx = context(game, world, "banking")
    seized = f.economy["foreclosed"]
    _age(game, seized, ctx.turn)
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


def test_term_starts_when_the_limits_are_switched_on(game, warmed, monkeypatch):  # noqa: F811
    """切から入に替えた世界の、前から差し押さえている施設は、入に替えたターンから期限を数える。替えた月に
    前からの分が一度に清算へ移って全員を解雇しない。売り値は差し押さえたターンからのまま。歯止めの下で
    差し押さえた施設は、差し押さえたターンから数える。期限に着いても、残っているのが前からの元金と利子
    だけで、次の支払いを払えれば動かし続け、入にしてから貸した分が残っていれば清算に移す。"""
    _switch(game, monkeypatch, False)
    world, island = _setup(game, warmed)
    f = _seize(game, world, island)  # 切のときに差し押さえた
    seized = f.economy["foreclosed"]
    ctx = context(game, world, "banking")
    term = game.config.get("firms.receiver_limits.loan_turns")
    seized["since"] = ctx.turn - 10 * term
    assert receivership.owed(island, f) > 0 and receivership.LIMITS_FROM not in seized
    price = receivership.asking_price(game.config, f, ctx.turn)
    assert price == receivership.floor_price(game.config, seized["book"])
    _switch(game, monkeypatch, True)
    for turn in (ctx.turn, ctx.turn + term - 1):
        receivership.fund(island, replace(ctx, turn=turn), f)
        assert in_receivership(f) and seized[receivership.LIMITS_FROM] == ctx.turn
        assert receivership.legal_owed(island, f) > 0
        assert receivership.asking_price(game.config, f, turn) == price
    unpaid, _ = _charge(game, world, island, f)
    assert sum(seized[receivership.UNPAID].values()) == unpaid > 0
    receivership.fund(island, replace(ctx, turn=ctx.turn + term), f)
    assert in_receivership(f)
    assert receivership.limited_owed(island, f) == 0 < receivership.legal_owed(island, f)
    # 入にしてから貸した分を使ってしまい、返せない
    entity = facility_entity(f.id)
    assert receivership.lend(island, ctx, f, 1_000) == 0
    ledger.pay(island, entity, household(OWNERS), 1_000, "equity_return")
    receivership.fund(island, replace(ctx, turn=ctx.turn + term + 1), f)
    assert not in_receivership(f) and is_stopped(f)
    assert island.stats["firms.receiver_converted"] == 1


def test_lending_from_before_the_switch_does_not_fill_the_room(game, warmed, monkeypatch):  # noqa: F811
    """切から入に替えた世界の、前から差し押さえている施設は、前からの元金が枠を超えていても、入にして
    から貸した分だけで枠を見る（前からの元金も数えると、その施設だけ 1 円も借りられず、足りない月が
    1 度あれば動けなくなる）。前からの元金は請求として残り、返した分は、入にしてから貸した分から先に
    減らす。"""
    _switch(game, monkeypatch, False)
    world, island = _setup(game, warmed)
    f = _seize(game, world, island)  # 切のときに差し押さえた
    entity = facility_entity(f.id)
    seized = f.economy["foreclosed"]
    ctx = context(game, world, "banking")
    seized["since"] = ctx.turn - 100
    old = receivership.owed(island, f)
    _strip(island, f)
    seized["book"] = old  # 売り値は下限の、帳簿の値打ちの 0.1 倍まで下がっている
    room = receivership.cover(island, game.config, f, ctx.turn)
    short = next_payments(island, game.defs, game.config, f)
    assert 0 < room < min(old, short)
    _switch(game, monkeypatch, True)
    monkeypatch.setattr(receivership, "viable", lambda island, ctx, f: True)
    open_books(island)
    assert receivership.fund(island, ctx, f) == short - room  # 枠の全部を借りた
    books_ok(game, island)
    assert seized[receivership.BEFORE] == old
    assert receivership.legal_owed(island, f) == old + room
    assert receivership.limited_owed(island, f) == room
    # 借りた分を使い切れば、同じ枠では借り直せない
    ledger.pay(island, entity, household(OWNERS), ledger.money(island, entity), "equity_return")
    later = replace(ctx, turn=ctx.turn + 1)
    assert receivership.fund(island, later, f) == next_payments(island, game.defs, game.config, f)
    assert receivership.limited_owed(island, f) == room
    # 余りが出れば、入にしてから貸した分、前からの元金の順に減る
    need = next_payments(island, game.defs, game.config, f)
    ledger.pay(island, household(OWNERS), entity, need + room + old // 2, "capital_injection")
    receivership.fund(island, replace(ctx, turn=ctx.turn + 2), f)
    assert receivership.limited_owed(island, f) == 0
    assert seized[receivership.BEFORE] == receivership.legal_owed(island, f) == old - old // 2


def test_receivership_that_pays_its_own_way_keeps_running_after_its_term(game, warmed, limits):  # noqa: F811
    """運転資金を返しきって自分の稼ぎで次の支払いを払える管財人の施設は、期限の後も動かし、売りに
    出し続ける（立て直しの見込みのある事業を壊さない）。"""
    world, island = _setup(game, warmed)
    f = _seize(game, world, island)
    entity = facility_entity(f.id)
    ctx = context(game, world, "banking")
    owed = receivership.owed(island, f)
    ledger.pay(island, household(OWNERS), entity, owed, "capital_injection")
    _age(game, f.economy["foreclosed"], ctx.turn)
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
    _switch(game, monkeypatch, False)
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
    _switch(game, monkeypatch, True)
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


# --- ネオンの見直し（#9018・#9019）で足した境目 ------------------------------------------


def _written_and_unpaid(game, world, island):
    """未収の利子 1 か月分と、枠（残高の 4 分の 1 の売り値だけ）を超えた分を先に償却した管財人の
    施設。(施設, 残っている元金, 償却した元金, 未収の利子) を返す。"""
    f = _seize(game, world, island)
    unpaid, _ = _charge(game, world, island, f)
    _strip(island, f, receivership.owed(island, f) // 4)
    written = receivership.write_down(island, context(game, world, "banking"), f)
    left = receivership.owed(island, f)
    assert unpaid > 0 and written > 0 and left > 0
    return f, left, written, unpaid


@pytest.mark.parametrize("stop", ["written", "interest"])
def test_close_pays_in_order_when_the_money_runs_out(game, warmed, limits, stop):  # noqa: F811
    """売れたときのお金が途中で尽きても、残っている元金 → 先に償却した元金 → 未収の利子の順に返し、
    後ろの順位と前からの請求（未払い賃金・税・前からの貸し手）には回らない（BK-56 の⑤）。"""
    world, island = _setup(game, warmed)
    f, left, written, unpaid = _written_and_unpaid(game, world, island)
    entity = facility_entity(f.id)
    (bank,) = {x.lender for x in receivership.loans_of(island, entity)}
    pool = left + written // 2 if stop == "written" else left + written + unpaid // 2
    ledger.pay(island, household(OWNERS), entity, pool * 2, "capital_injection")
    money = ledger.money(island, entity)
    open_books(island)
    seized = failures.close_foreclosure(island, f, pool, "foreclosure_sale")
    books_ok(game, island)
    assert not receivership.loans_of(island, entity)  # 残っていた元金は返しきった
    assert ledger.money(island, entity) == money - pool  # 前からの請求には回らない
    if stop == "written":
        assert seized[receivership.WRITTEN] == {bank: written - written // 2}
        assert seized[receivership.UNPAID] == {bank: unpaid}
        assert _late(island, bank, books.WRITE_OFF) == -(written // 2)
        assert _late(island, bank, books.INTEREST) == 0
    else:
        assert not seized.get(receivership.WRITTEN)
        assert seized[receivership.UNPAID] == {bank: unpaid - unpaid // 2}
        assert _late(island, bank, books.WRITE_OFF) == -written
        assert _late(island, bank, books.INTEREST) == unpaid // 2


def test_written_down_principal_still_counts_against_new_loans(game, warmed, limits):  # noqa: F811
    """先に償却した元金も法律の上の請求として残るので、売り値や在庫が戻っても、新しく貸すのは
    枠から「残高 ＋ 償却した額」を引いた分まで（BK-56 の③。ネオンの 1-a）。"""
    world, island = _setup(game, warmed)
    f = _seize(game, world, island, earning=True)
    ctx = context(game, world, "banking")
    _strip(island, f)
    written = receivership.write_down(island, ctx, f)
    left = receivership.owed(island, f)
    assert written > 0 and left < written
    short = next_payments(island, game.defs, game.config, f)
    assert short > 0
    # 売り値が戻って枠が残高を超えても（残高だけを引けば貸せる）、償却した額を引くと貸す余地はない
    f.economy["foreclosed"]["book"] = written  # 売り値は償却した額の半分
    assert receivership.cover(island, game.config, f, ctx.turn) > left
    assert receivership.fund(island, ctx, f) == short
    assert receivership.owed(island, f) == left
    # 償却した額を入れてもなお支払いの足りない分の枠があれば、その分は貸す
    f.economy["foreclosed"]["book"] = (written + left + short) * 4
    assert receivership.fund(island, ctx, f) == 0
    assert receivership.owed(island, f) == left + short


def test_write_down_beside_a_government_advance_happens_once_and_close_splits_by_legal_principal(
    game,
    warmed,
    limits,  # noqa: F811
):
    """政府の立替（ADVANCE）と銀行の運転資金が並ぶとき、枠が同じなら償却は 1 回だけ（冪等。ネオンの
    4-a）。売れたときは、銀行の法律の上の元金（残高 ＋ 償却した額）と政府の立替の割合で分ける
    （先に償却した銀行を後回しにしない。2-a）。"""
    world, island = _setup(game, warmed)
    f = _seize(game, world, island)
    entity = facility_entity(f.id)
    ctx = context(game, world, "banking")
    seized = f.economy["foreclosed"]
    lent = receivership.owed(island, f)
    (bank,) = {x.lender for x in receivership.loans_of(island, entity)}
    # 銀行が貸せなかった月に政府が同じ額を立て替えた（どちらも賃金に使い切った）
    ledger.pay(island, ledger.GOV, entity, lent, "receiver_advance")
    seized[receivership.ADVANCE] = lent
    _strip(island, f, lent)  # 枠は法律の上の元金の半分
    assert receivership.cover(island, game.config, f, ctx.turn) == lent
    open_books(island)
    first = receivership.write_down(island, ctx, f)
    assert first == lent - lent // 2  # 銀行が返してもらえる見込みは枠の半分
    assert receivership.write_down(island, ctx, f) == 0  # 枠が同じなら次は消さない
    books_ok(game, island)
    assert seized[receivership.ADVANCE] == lent  # 政府の立替は消さない
    assert seized[receivership.WRITTEN] == {bank: first}
    # 枠の額で売れると、銀行と政府は法律の上の元金（どちらも lent）の割合で半分ずつ受け取る
    ledger.pay(island, household(OWNERS), entity, lent, "capital_injection")
    treasury = ledger.money(island, ledger.GOV)
    open_books(island)
    seized = failures.close_foreclosure(island, f, lent, "foreclosure_sale")
    books_ok(game, island)
    assert ledger.money(island, ledger.GOV) - treasury == lent - lent // 2
    assert not receivership.loans_of(island, entity)  # 銀行の残高（lent // 2）は返しきった
    assert seized[receivership.WRITTEN] == {bank: first}  # 償却した分までは戻らない


@pytest.mark.parametrize("cash", ["none", "written", "all"])
def test_term_counts_written_down_and_unpaid_claims(game, warmed, limits, cash):  # noqa: F811
    """残高が 0 でも、先に償却した元金か未収の利子が残っていれば、期限で清算に移る（ネオンの 3-a）。
    余りがあれば、償却した元金（貸し倒れの戻り）、未収の利子（利子の収入）の順に返し、返しきれば
    期限の後も動かし続ける。償却した元金だけを返しきり、未収の利子が残るときも清算に移る（ネオンの
    確かめ #9023 の気づき）。"""
    world, island = _setup(game, warmed)
    ctx = context(game, world, "banking")
    f = _seize(game, world, island)
    entity = facility_entity(f.id)
    unpaid, _ = _charge(game, world, island, f)
    _strip(island, f)
    written = receivership.write_down(island, ctx, f)
    # 残った帳簿の残高（売り値の下限の分）は返し終えた
    left = receivership.owed(island, f)
    ledger.pay(island, household(OWNERS), entity, left, "capital_injection")
    assert receivership.repay(island, f, left) == left
    assert receivership.owed(island, f) == 0 and written > 0 and unpaid > 0
    seized = f.economy["foreclosed"]
    (bank,) = seized[receivership.WRITTEN]
    need = next_payments(island, game.defs, game.config, f)
    extra = {"none": 0, "written": written, "all": written + unpaid}[cash]
    ledger.pay(island, household(OWNERS), entity, need + extra, "capital_injection")
    _age(game, seized, ctx.turn)
    losses, income = _flow(island, bank, books.WRITE_OFF), _flow(island, bank, books.INTEREST)
    open_books(island)
    receivership.fund(island, ctx, f)
    books_ok(game, island)
    if cash == "none":
        assert not in_receivership(f)  # 返しきれていない請求があるので清算へ
        return
    assert not seized.get(receivership.WRITTEN)
    assert _flow(island, bank, books.WRITE_OFF) - losses == -written  # 銀行の段は決算の前
    if cash == "written":
        # 元金は返しきり、次の支払いの分の預金も残る（足りない分も元金もない）。
        # 未収の利子だけで清算へ
        assert ledger.money(island, entity) == need
        assert receivership.legal_owed(island, f) == 0
        assert seized[receivership.UNPAID] == {bank: unpaid}
        assert _flow(island, bank, books.INTEREST) == income
        assert not in_receivership(f)
        return
    assert in_receivership(f)
    assert not seized.get(receivership.UNPAID)
    assert _flow(island, bank, books.INTEREST) - income == unpaid


def test_interest_is_split_among_lenders_when_cash_is_short(game, warmed, limits):  # noqa: F811
    """2 行が貸していて余りが利子に足りないとき、融資の番号の順の先着でなく、利子の割合で払う
    （ネオンの 5-a）。"""
    world, island = _setup(game, warmed, "mixed")
    f = _seize(game, world, island)
    entity = facility_entity(f.id)
    ctx = context(game, world, "banking")
    (first,) = {x.lender for x in receivership.loans_of(island, entity)}
    other = next(b for b in banks.active_banks(island) if b != first)
    lent = receivership.owed(island, f)
    rate = ctx.formula("loan_rate")(island, ctx, other, entity, lent)
    banks.lend(island, other, entity, lent, banks.RECEIVER, 1, ctx.turn, rate, 10**9)
    rows = _interest(game, world, island, f)
    assert {x.lender for x, _ in rows} == {first, other} and all(i > 0 for _, i in rows)
    due = sum(i for _, i in rows)
    need = next_payments(island, game.defs, game.config, f)
    ledger.pay(island, entity, household(OWNERS), ledger.money(island, entity), "equity_return")
    ledger.pay(island, household(OWNERS), entity, need + due // 2, "capital_injection")
    income = {b: _flow(island, b, books.INTEREST) for b in (first, other)}
    open_books(island)
    paid = receivership.charge_interest(island, ctx, rows)
    books_ok(game, island)
    assert paid == due // 2
    memo = f.economy["foreclosed"][receivership.UNPAID]
    for loan, interest in rows:
        got = _flow(island, loan.lender, books.INTEREST) - income[loan.lender]
        assert 0 < got < interest  # どちらも一部だけ受け取る
        assert got + memo[loan.lender] == interest
        assert abs(got - interest * paid // due) <= 1


def test_converted_shipping_receivership_leaves_its_fleet_to_the_warehouse(game, warmed, limits):  # noqa: F811
    """期限で清算に移った管財人の海運業を取り壊すときも、船団は組のまま国の倉庫へ移す（W-308 の 1。
    管財人が動かしている間しか当たらない道を通らないと、船が消える。ネオンの 3-b）。"""
    world, island = _setup(game, warmed)
    config = game.config
    assert reentry.enabled(config)
    f = shipping_of(island, config)
    assert f is not None and f.built
    batches = [[world.turn - 10, 1000]]
    f.economy["fleet"] = [list(b) for b in batches]
    failures.bankrupt(island, context(game, world, "failures"), f)
    assert in_receivership(f)
    receivership.convert(island, context(game, world, "banking"), f)
    assert not reentry.in_path(config, f)
    end = f.economy["foreclosed"][receivership.WIND_UP]
    good = config.get("trade.ship_good")
    before = sum(q for _, q in island.warehouse.get(good, []))
    EntryExit()._foreclosures(island, replace(context(game, world, "entry_exit"), turn=end))
    assert f not in island.facilities
    assert sum(q for _, q in island.warehouse.get(good, [])) - before == 1000
    assert any(since == batches[0][0] for since, _ in island.warehouse[good])  # 組のまま
    assert any(e.kind == "shipping_fleet_to_warehouse" for e in island.log)
