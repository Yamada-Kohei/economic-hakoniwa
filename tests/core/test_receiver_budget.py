"""管財人の資金計画と、賃金を払えない管財の清算（BK-57・FM-79・FM-80。W-339。2026-12-19）。

切り替え firms.receiver_limits.budget（既定は切。歯止めの firms.receiver_limits.enabled が入のとき
だけ効く）が入のとき、作り方に産出のある施設の管財人の運転資金は、次の雇用の段の初めに何より先に払う
差し押さえの後の未払いの賃金と税を次の支払いに足した額（来月の資金計画）で見る。その足りない分は、
変動費の利益が出ていて、枠に収まり、貸し手が全部を貸せるときだけ一度に貸し、一部なら貸さない（一部
だけ貸すと翌月の初めに未払い賃金に消え、原料と電気を買えない）。差し押さえの後の賃金か税を払えずに
残し、全額を借りられない月が firms.receiver_limits.unpaid_turns 続けば清算に移る。清算に移した月は、
預金の全部で運転資金を返し、働き手を全員解雇し、海運業はその月に取り壊す（ネオンの見直し #9128）。
"""

from __future__ import annotations

import copy
from dataclasses import replace

import pytest

from hakoniwa_core import ledger
from hakoniwa_core.economy import (
    GENERAL,
    OWNERS,
    STATE_FACILITIES,
    Payer,
    arrears,
    banks,
    dismissal,
    facility_entity,
    funds,
    household,
    in_receivership,
    is_stopped,
    receivership,
)
from hakoniwa_core.economy.start import next_payments
from hakoniwa_core.modules import failures
from hakoniwa_core.modules.employment import settle_arrears
from hakoniwa_core.modules.firms import EntryExit
from hakoniwa_core.trade import reentry, shipping_of
from tests.core.test_finance import books_ok, context, open_books, run
from tests.core.test_finance import game as game  # noqa: F401  （試験の部品を使い回す）
from tests.core.test_finance import warmed as warmed  # noqa: F401
from tests.core.test_receiver_limits import _age, _seize, _strip
from tests.core.test_receivership import _setup, _working

SEIZED = "foreclosed"


@pytest.fixture
def budget(game, monkeypatch):  # noqa: F811
    """歯止めと資金計画を入にする（試験が済めば元に戻る）。"""
    limits = game.config.raw["firms"]["receiver_limits"]
    monkeypatch.setitem(limits, "enabled", True)
    monkeypatch.setitem(limits, "budget", True)
    return game.config


def _spent(island, f):
    """借りた運転資金を使い切った所（預金を持ち主に返す）。"""
    entity = facility_entity(f.id)
    ledger.pay(island, entity, household(OWNERS), ledger.money(island, entity), "equity_return")


def _unpaid(island, f, wages, taxes=0):
    """差し押さえの後に払えなかった賃金と税（次の雇用の段の初めに何より先に払う分）を残す。"""
    entity = facility_entity(f.id)
    arrears.add_wages(island, entity, household(GENERAL), wages)
    arrears.add_tax(island, entity, taxes)


def _stat(island, key):
    return island.stats.get(key, 0)


def test_budget_is_off_by_default_and_needs_the_limits(game, monkeypatch):  # noqa: F811
    """既定は切（入にするのは測りの後。CONTRIBUTING の GT-44）。歯止め（BK-56）が切なら、budget だけ
    入でも効かない。"""
    config = game.config
    assert config.get("firms.receiver_limits.budget") is False
    assert config.get("firms.receiver_limits.unpaid_turns") == 3
    assert receivership.budget_on(config) is False
    monkeypatch.setitem(config.raw["firms"]["receiver_limits"], "budget", True)
    assert receivership.budget_on(config) is False
    monkeypatch.setitem(config.raw["firms"]["receiver_limits"], "enabled", True)
    assert receivership.budget_on(config) is True


def test_plan_puts_unpaid_wages_and_taxes_before_next_payments(game, warmed, monkeypatch, budget):  # noqa: F811
    """来月の資金計画は、先に払う差し押さえの後の未払いの賃金と税に次の支払いを足した額。余り（利子と
    返済の元）はそれを超えた預金だけ（BK-57 の①③）。切なら前のまま次の支払いだけで見る。"""
    world, island = _setup(game, warmed)
    f = _seize(game, world, island)
    entity = facility_entity(f.id)
    ctx = context(game, world, "banking")
    payments = next_payments(island, game.defs, game.config, f)
    assert ledger.money(island, entity) == payments  # 差し押さえのときに次の支払いの分を借りた
    wages, taxes = payments // 2, payments // 10
    _unpaid(island, f, wages, taxes)
    assert receivership.arrears_due(island, f) == wages + taxes
    assert receivership.plan(island, ctx, f) == payments + wages + taxes
    extra = payments // 4
    ledger.pay(island, household(OWNERS), entity, wages + taxes + extra, "capital_injection")
    assert receivership.spare(island, ctx, f) == extra
    owed = receivership.owed(island, f)
    open_books(island)
    receivership.fund(island, ctx, f)
    books_ok(game, island)
    # 余りの分だけ返し、未払いの賃金と税と次の支払いの分は預金に残す
    assert receivership.owed(island, f) == owed - extra
    assert ledger.money(island, entity) == payments + wages + taxes
    assert in_receivership(f)
    # 切なら前のまま: 余りは次の支払いを超えた預金の全部
    monkeypatch.setitem(game.config.raw["firms"]["receiver_limits"], "budget", False)
    assert receivership.plan(island, ctx, f) == payments
    assert receivership.spare(island, ctx, f) == wages + taxes


def test_receiver_lends_the_whole_plan_at_once(game, warmed, budget):  # noqa: F811
    """足りない分（資金計画 − 預金）を一度に貸す。翌月の初めに未払いの賃金と税を払っても、次の支払い
    （賃金と原料と電気）の分が預金に残る（BK-57 の②。前は次の支払いの分しか貸さず、全部が未払い
    賃金に消えた）。"""
    world, island = _setup(game, warmed)
    f = _seize(game, world, island)
    entity = facility_entity(f.id)
    ctx = context(game, world, "banking")
    seized = f.economy[SEIZED]
    _spent(island, f)
    payments = next_payments(island, game.defs, game.config, f)
    _unpaid(island, f, payments // 2, payments // 10)
    short = receivership.plan(island, ctx, f)
    seized["book"] = short * 100  # 枠（売り値）は十分にある
    assert receivership.capacity(island, ctx, f) >= short
    seized[receivership.UNPAID_MONTHS] = 2  # 前の月まで 2 か月、払えずに借りられなかった
    owed = receivership.owed(island, f)
    open_books(island)
    left = receivership.fund(island, ctx, f)
    books_ok(game, island)
    assert left == 0
    assert receivership.owed(island, f) == owed + short
    assert ledger.money(island, entity) == short
    assert receivership.UNPAID_MONTHS not in seized
    assert _stat(island, "receivership.unfunded") == 0
    # 翌月の雇用の段の初めに未払いの賃金と税を払っても、次の支払いの分が残る
    open_books(island)
    settle_arrears(island)
    books_ok(game, island)
    assert receivership.arrears_due(island, f) == 0
    assert ledger.money(island, entity) == payments


@pytest.mark.parametrize("why", ["room", "capacity", "viable"])
def test_nothing_is_lent_unless_the_whole_plan_fits(game, warmed, monkeypatch, budget, why):  # noqa: F811
    """変動費の利益が出ていないか、枠に収まらないか、貸し手が全部を貸せなければ何も貸さず、払えずに
    残した賃金があるので清算までの月を数える（BK-57 の②・FM-79）。切なら前のまま、枠と貸し手の
    貸せる分だけ一部を貸す。"""
    world, island = _setup(game, warmed)
    f = _seize(game, world, island)
    ctx = context(game, world, "banking")
    seized = f.economy[SEIZED]
    payments = next_payments(island, game.defs, game.config, f)
    legal = receivership.legal_owed(island, f)
    _spent(island, f)
    _unpaid(island, f, payments // 2)
    short = receivership.plan(island, ctx, f)
    seized["book"] = short * 100
    if why == "room":  # 売り値が法律の上の元金と次の支払いの半分ほどしかない
        _strip(island, f, legal + payments // 2)
        assert 0 < receivership.cover(island, game.config, f, ctx.turn) - legal < payments
    elif why == "capacity":  # 最初に貸す銀行が次の支払いの半分しか貸せず、ほかの銀行は貸せない
        first = receivership._lenders(island, game.config, seized, ctx.turn)[0]
        piece = payments // 2
        monkeypatch.setattr(
            receivership, "_room", lambda island, config, bank, turn: piece if bank == first else 0
        )
        assert receivership.capacity(island, ctx, f) == piece
    else:  # 抱えた人の賃金が全力の変動費の利益を超える
        monkeypatch.setattr(receivership, "viable", lambda island, ctx, f: False)
    owed = receivership.owed(island, f)
    open_books(island)
    left = receivership.fund(island, ctx, f)
    books_ok(game, island)
    assert left == short
    assert receivership.owed(island, f) == owed
    assert seized[receivership.UNPAID_MONTHS] == 1
    assert _stat(island, "receivership.unfunded") == 1
    assert in_receivership(f)
    if why == "viable":
        return
    # 切なら前のまま: 足りない分は次の支払いだけで見て、一部を貸す
    monkeypatch.setitem(game.config.raw["firms"]["receiver_limits"], "budget", False)
    open_books(island)
    left = receivership.fund(island, replace(ctx, turn=ctx.turn + 1), f)
    books_ok(game, island)
    lent = receivership.owed(island, f) - owed
    assert 0 < lent < payments
    assert left == payments - lent


def test_receivership_that_cannot_pay_wages_moves_to_liquidation(game, warmed, monkeypatch, budget):  # noqa: F811
    """差し押さえの後の賃金を払えずに残し、資金計画の全額を借りられない月が
    firms.receiver_limits.unpaid_turns 続けば、動かすのをやめて清算に移る（FM-79。会社更生の廃止
    から破産へ）。ログと統計は期限（FM-78）と同じで、firms.receiver_unpaid にも数える。"""
    world, island = _setup(game, warmed)
    f = _seize(game, world, island)
    ctx = context(game, world, "banking")
    seized = f.economy[SEIZED]
    _spent(island, f)
    monkeypatch.setattr(receivership, "viable", lambda island, ctx, f: False)
    months = game.config.get("firms.receiver_limits.unpaid_turns")
    converted = _stat(island, "firms.receiver_converted")
    for i in range(months):
        assert in_receivership(f)
        _unpaid(island, f, 1_000 * (i + 1))  # その月の賃金も払えない
        open_books(island)
        receivership.fund(island, replace(ctx, turn=ctx.turn + i), f)
        books_ok(game, island)
        if i < months - 1:
            assert seized[receivership.UNPAID_MONTHS] == i + 1
    end = ctx.turn + months - 1
    assert not in_receivership(f) and is_stopped(f)
    assert f.economy["target"] == 0
    assert seized[receivership.WIND_UP] == end + game.config.get("firms.sale_turns")
    assert receivership.UNPAID_MONTHS not in seized
    assert sum(e.kind == "receivership_converted" for e in island.log) == 1
    assert _stat(island, "firms.receiver_converted") == converted + 1
    assert _stat(island, "firms.receiver_unpaid") == 1
    assert _stat(island, "receivership.unfunded") == months


def test_excess_from_before_the_switch_is_gone_before_an_early_demolition(  # noqa: F811
    game,  # noqa: F811
    warmed,  # noqa: F811
    monkeypatch,
):
    """切から入に替えた世界の、前から差し押さえている施設が、期限の前に清算へ移ったら（FM-79）、返って
    くる見込みを超えた残高は、取り壊す前の月までに割って消しきる（残した分が、取り壊す月に一度に
    貸し倒れにならない）。清算に移った月も、消すのは 1 か月分だけ。ネオンの見直し #9892。"""
    world, island = _setup(game, warmed)
    f = _seize(game, world, island)  # 切のときに差し押さえた
    seized = f.economy[SEIZED]
    ctx = context(game, world, "banking")
    limits = game.config.raw["firms"]["receiver_limits"]
    seized["since"] = ctx.turn - 10 * limits["loan_turns"]
    _strip(island, f)
    monkeypatch.setitem(limits, "enabled", True)
    monkeypatch.setitem(limits, "budget", True)
    monkeypatch.setattr(receivership, "viable", lambda island, ctx, f: False)
    months, sale = limits["unpaid_turns"], game.config.get("firms.sale_turns")
    assert months + sale < limits["loan_turns"]
    left = [receivership.owed(island, f)]
    for i in range(months + sale - 1):  # 取り壊すターンの前の月まで
        if in_receivership(f):
            _unpaid(island, f, 1_000 * (i + 1))
        open_books(island)
        receivership.fund(island, replace(ctx, turn=ctx.turn + i), f)
        books_ok(game, island)
        left.append(receivership.owed(island, f))
    assert seized[receivership.WIND_UP] == ctx.turn + months - 1 + sale
    cuts = [a - b for a, b in zip(left, left[1:], strict=False)]
    before, later = cuts[:months], cuts[months:]
    assert min(before) > 0 and max(before) - min(before) <= limits["loan_turns"]
    assert min(later) > max(before) and max(later) - min(later) <= sale
    value = receivership.cover(island, game.config, f, ctx.turn + months + sale - 2)
    assert left[-1] <= value


def test_unpaid_months_restart_when_the_plan_is_met_or_nothing_is_unpaid(
    game,
    warmed,
    monkeypatch,
    budget,  # noqa: F811
):
    """資金計画の全額が預金でそろった月と、払えずに残した賃金も税もない月で数え直す（続いた月だけ
    数える）。"""
    world, island = _setup(game, warmed)
    f = _seize(game, world, island)
    entity = facility_entity(f.id)
    ctx = context(game, world, "banking")
    seized = f.economy[SEIZED]
    _spent(island, f)
    monkeypatch.setattr(receivership, "viable", lambda island, ctx, f: False)
    months = game.config.get("firms.receiver_limits.unpaid_turns")
    _unpaid(island, f, 1_000)
    turn = ctx.turn
    for _ in range(months - 1):
        receivership.fund(island, replace(ctx, turn=turn), f)
        turn += 1
    assert seized[receivership.UNPAID_MONTHS] == months - 1
    # 持ち主が資金計画の全額を入れた月（預金でそろう）で数え直す
    plan = receivership.plan(island, ctx, f)
    ledger.pay(island, household(OWNERS), entity, plan, "capital_injection")
    receivership.fund(island, replace(ctx, turn=turn), f)
    turn += 1
    assert receivership.UNPAID_MONTHS not in seized
    # また足りなくなれば 1 から数える（清算には移らない）
    _spent(island, f)
    receivership.fund(island, replace(ctx, turn=turn), f)
    turn += 1
    assert seized[receivership.UNPAID_MONTHS] == 1 and in_receivership(f)
    # 未払いの賃金と税を払い終えた月は、借りられなくても数え直す
    ledger.pay(
        island,
        household(OWNERS),
        entity,
        receivership.arrears_due(island, f),
        "capital_injection",
    )
    settle_arrears(island)
    assert receivership.arrears_due(island, f) == 0 and ledger.money(island, entity) == 0
    unfunded = _stat(island, "receivership.unfunded")
    receivership.fund(island, replace(ctx, turn=turn), f)
    assert receivership.UNPAID_MONTHS not in seized and in_receivership(f)
    assert _stat(island, "receivership.unfunded") == unfunded + 1


def test_wages_unpaid_before_the_seizure_are_left_to_the_claims(game, warmed, monkeypatch, budget):  # noqa: F811
    """差し押さえの前の未払い賃金は差し押さえのときに請求の記録へ移るので、資金計画にも清算までの
    月にも入れない（差し押さえの後に払えなかった分だけ数える）。"""
    world, island = _setup(game, warmed)
    f = _working(game, world, island)
    _spent(island, f)
    _unpaid(island, f, 50_000)
    monkeypatch.setattr(receivership, "viable", lambda island, ctx, f: False)
    open_books(island)
    failures.bankrupt(island, context(game, world, "failures"), f)
    books_ok(game, island)
    seized = f.economy[SEIZED]
    assert in_receivership(f)
    assert receivership.arrears_due(island, f) == 0
    assert seized["claims"][arrears.WAGES][household(GENERAL)] >= 50_000
    assert receivership.UNPAID_MONTHS not in seized
    assert receivership.owed(island, f) == 0  # 審査に通らないので貸さない
    assert _stat(island, "receivership.unfunded") == 1


def test_term_looks_at_the_plan(game, warmed, monkeypatch, budget):  # noqa: F811
    """期限（FM-78）の「次の支払いに足りない」も資金計画で見る（BK-57 の④）。運転資金を返しきって、
    次の支払いの分の預金はあっても、先に払う未払い賃金の分が足りなければ、期限で清算に移り、その月の
    うちに全員を解雇する（FM-80）。切なら前のまま動かし続ける。運転資金が残っていると、それだけで
    期限の清算に当たり、資金計画を見ているかを確かめられない（ネオンの見直し #9133 の 2）。"""
    world, island = _setup(game, warmed)
    f = _seize(game, world, island)
    entity = facility_entity(f.id)
    ctx = context(game, world, "banking")
    seized = f.economy[SEIZED]
    payments = next_payments(island, game.defs, game.config, f)
    # 持ち主が入れたお金（次の支払いを超えた余り）で運転資金を返しきる
    ledger.pay(island, household(OWNERS), entity, receivership.owed(island, f), "capital_injection")
    receivership.fund(island, ctx, f)
    assert receivership.legal_owed(island, f) == 0 and not seized.get(receivership.UNPAID)
    assert ledger.money(island, entity) == payments
    _unpaid(island, f, payments // 2)  # 次の支払い ≦ 預金 < 資金計画
    later = replace(ctx, turn=ctx.turn + 1)
    _age(game, seized, later.turn)
    # 切: 運転資金を返しきり、次の支払いの分の預金があるので動かし続ける
    monkeypatch.setitem(game.config.raw["firms"]["receiver_limits"], "budget", False)
    _, island_off, f_off = copy.deepcopy((world, island, f))
    receivership.fund(island_off, later, f_off)
    assert in_receivership(f_off) and f_off.workers == f.workers
    # 入: 先に払う未払い賃金の分まで入れた資金計画に足りないので、期限で清算に移る
    monkeypatch.setitem(game.config.raw["firms"]["receiver_limits"], "budget", True)
    open_books(island)
    receivership.fund(island, later, f)
    books_ok(game, island)
    assert not in_receivership(f) and is_stopped(f)
    assert f.workers == 0  # 期限で移した月も、そのうちに全員を解雇する（FM-80）
    assert receivership.arrears_due(island, f) == 0
    assert _stat(island, "firms.receiver_unpaid") == 0  # 期限の清算（FM-78）
    assert _stat(island, "firms.receiver_converted") == 1


def test_turns_with_the_budget_keep_the_books(game, warmed, monkeypatch):  # noqa: F811
    """入のまま何ターンか回しても帳簿が合い（記録の段が毎ターン確かめる）、管財人の運転資金は遅れに
    ならず、施設の預金は負にならない。"""
    limits = game.config.raw["firms"]["receiver_limits"]
    monkeypatch.setitem(limits, "enabled", True)
    monkeypatch.setitem(limits, "budget", True)
    monkeypatch.setitem(limits, "unpaid_turns", 1)
    world, island = _setup(game, warmed)
    f = _seize(game, world, island)
    entity = facility_entity(f.id)
    _unpaid(island, f, next_payments(island, game.defs, game.config, f))
    run(game, world, 4)
    assert not any(x.purpose == "receiver" and x.arrears for x in island.loans)
    assert ledger.money(island, entity) >= 0


# --- ネオンの見直し（#9128）で足した境目 ------------------------------------------------


def _claimed_wages(seized):
    return sum((seized.get("claims") or {}).get(arrears.WAGES, {}).values())


def test_liquidation_month_repays_the_receiver_loan_first_and_lets_everyone_go(
    game,
    warmed,
    monkeypatch,
    budget,  # noqa: F811
):
    """清算に移した月（FM-80）は、預金の全部で運転資金を返してから、働き手を全員解雇し（手当は残った
    預金から、足りない分は未払い賃金）、差し押さえの後の未払いの賃金と税を請求の記録に移す。次の雇用の
    段の前に売れても、買い手は前の働き手を引き継がない（#9128 の 1-b・2-b）。動かさない施設の余りは
    預金の全部（未払いの賃金と税を残さない。1-a）。手当がかかるように、解雇の決まりをふつう（手当は
    2 か月分）にし、有期の人を外す（市場経済の島の既定は弱いで、手当がない。ネオンの見直し #9133
    の 1）。"""
    world, island = _setup(game, warmed)
    f = _seize(game, world, island)
    entity = facility_entity(f.id)
    ctx = context(game, world, "banking")
    seized = f.economy[SEIZED]
    island.policy.dismissal = dismissal.NORMAL
    f.economy.pop(dismissal.FIXED_TERM, None)
    assert f.workers > 0 and dismissal.covered(island, game.defs, game.config, f, ctx.turn)
    f.economy[dismissal.HELD] = 1
    monkeypatch.setattr(receivership, "viable", lambda island, ctx, f: False)
    _unpaid(island, f, 1_000, 500)
    owed, money = receivership.owed(island, f), ledger.money(island, entity)
    assert 0 < money <= owed  # 差し押さえのときに借りた次の支払いの分が預金にある
    claimed, taxes = _claimed_wages(seized), seized["claims"].get(arrears.TAXES, 0)
    severance = _stat(island, "labor.severance")
    seized[receivership.UNPAID_MONTHS] = game.config.get("firms.receiver_limits.unpaid_turns") - 1
    open_books(island)
    receivership.fund(island, ctx, f)
    books_ok(game, island)
    assert not in_receivership(f) and is_stopped(f)
    assert (
        receivership.owed(island, f) == owed - money
    )  # 預金の全部を、手当より先に運転資金に返した
    assert ledger.money(island, entity) == 0
    assert f.workers == 0 and dismissal.HELD not in f.economy
    paid = _stat(island, "labor.severance") - severance
    assert paid > 0  # 全員を解雇して手当がかかった
    assert receivership.arrears_due(island, f) == 0  # 次の雇用の段の初めに払う分は残さない
    # 手当は預金から 1 円も出ず、全部が未払い賃金として請求の記録へ移る（未払いの税も）
    assert _claimed_wages(seized) == claimed + 1_000 + paid
    assert seized["claims"][arrears.TAXES] == taxes + 500
    assert seized[receivership.WIND_UP] == ctx.turn + game.config.get("firms.sale_turns")
    # 動かさない施設の余りは預金の全部（未払いの賃金と税があっても残さない）
    ledger.pay(island, household(OWNERS), entity, 5_000, "capital_injection")
    _unpaid(island, f, 2_000)
    assert receivership.spare(island, ctx, f) == 5_000


def test_term_conversion_without_the_budget_keeps_the_old_month(game, warmed, monkeypatch):  # noqa: F811
    """切（歯止めだけ入）なら、期限で清算に移した月は前のまま: 預金も働き手も次のターンまで残る。"""
    limits = game.config.raw["firms"]["receiver_limits"]
    monkeypatch.setitem(limits, "enabled", True)
    monkeypatch.setitem(limits, "budget", False)
    world, island = _setup(game, warmed)
    f = _seize(game, world, island)
    entity = facility_entity(f.id)
    ctx = context(game, world, "banking")
    workers = f.workers
    _age(game, f.economy[SEIZED], ctx.turn)
    receivership.fund(island, ctx, f)
    assert not in_receivership(f)
    assert f.workers == workers and ledger.money(island, entity) > 0


def test_term_comes_first_and_is_not_counted_twice(game, warmed, monkeypatch, budget):  # noqa: F811
    """期限（FM-78）を先に見るので、期限に着いた月は貸さず、清算までの月（FM-79）も数えない。3 か月
    目と重なっても、清算に移るのは 1 回で、firms.receiver_unpaid には数えない（#9128 の 2-a）。"""
    world, island = _setup(game, warmed)
    f = _seize(game, world, island)
    ctx = context(game, world, "banking")
    seized = f.economy[SEIZED]
    _spent(island, f)
    _unpaid(island, f, 1_000)
    monkeypatch.setattr(receivership, "viable", lambda island, ctx, f: False)
    seized[receivership.UNPAID_MONTHS] = game.config.get("firms.receiver_limits.unpaid_turns") - 1
    _age(game, seized, ctx.turn)
    converted = _stat(island, "firms.receiver_converted")
    receivership.fund(island, ctx, f)
    assert not in_receivership(f)
    assert sum(e.kind == "receivership_converted" for e in island.log) == 1
    assert _stat(island, "firms.receiver_converted") == converted + 1
    assert _stat(island, "firms.receiver_unpaid") == 0
    assert _stat(island, "receivership.unfunded") == 0


def test_no_receiver_loan_while_every_bank_awaits_resolution(game, warmed, monkeypatch, budget):  # noqa: F811
    """島の銀行がみな破綻して処理を待つ月は、銀行も政府も貸さない（BK-50 の「破綻から処理までの
    ターンは新しく貸さない」。政府が立て替えると、処理で切り捨てる破綻した銀行の預金に入る。#9128 の
    3-a）。島に銀行がなければ、政府の出せる額の内で全額を立て替えるか、立て替えない。"""
    world, island = _setup(game, warmed)
    f = _seize(game, world, island)
    entity = facility_entity(f.id)
    ctx = context(game, world, "banking")
    seized = f.economy[SEIZED]
    _spent(island, f)
    _unpaid(island, f, 1_000)
    seized["book"] = receivership.plan(island, ctx, f) * 100
    owed = receivership.owed(island, f)
    monkeypatch.setattr(banks, "active_banks", lambda island: [])
    assert banks.bank_list(island)
    assert receivership.capacity(island, ctx, f) == 0
    open_books(island)
    receivership.fund(island, ctx, f)
    books_ok(game, island)
    assert receivership.owed(island, f) == owed and receivership.ADVANCE not in seized
    assert seized[receivership.UNPAID_MONTHS] == 1
    # 島に銀行がなければ、政府の出せる額が貸せる額。資金計画の全額を出せれば一度に立て替える
    monkeypatch.setattr(banks, "bank_list", lambda island: [])
    gov = funds.available(island, Payer(ledger.GOV, STATE_FACILITIES))
    assert receivership.capacity(island, ctx, f) == max(0, gov)
    short = receivership.plan(island, ctx, f)  # 預金は 0
    assert 0 < short <= gov
    open_books(island)
    left = receivership.fund(island, replace(ctx, turn=ctx.turn + 1), f)
    books_ok(game, island)
    assert left == 0 and seized[receivership.ADVANCE] == short
    assert ledger.money(island, entity) == short
    assert receivership.UNPAID_MONTHS not in seized
    # 全額を出せなければ、1 円も立て替えない（ネオンの見直し #9133 の 4）
    _spent(island, f)
    gov = funds.available(island, Payer(ledger.GOV, STATE_FACILITIES))
    _unpaid(island, f, gov)
    rest = receivership.plan(island, ctx, f)
    assert rest > gov
    seized["book"] = rest * 100
    open_books(island)
    left = receivership.fund(island, replace(ctx, turn=ctx.turn + 2), f)
    books_ok(game, island)
    assert left == rest and seized[receivership.ADVANCE] == short
    assert ledger.money(island, entity) == 0
    assert seized[receivership.UNPAID_MONTHS] == 1


def test_facilities_without_outputs_keep_the_old_receivership(game, warmed, budget):  # noqa: F811
    """作り方に産出のない施設（海運業・商社など）は、審査（BK-50）にいつも通らず管財人が前から貸さない
    ので、資金計画に未払いを足さず、清算までの月も数えない（前のまま。#9128 の 3-c の 1）。"""
    world, island = _setup(game, warmed)
    config = game.config
    f = shipping_of(island, config)
    assert f is not None and f.built
    failures.bankrupt(island, context(game, world, "failures"), f)
    assert in_receivership(f)
    ctx = context(game, world, "banking")
    seized = f.economy[SEIZED]
    assert not receivership.budgeted(ctx, f)
    assert not receivership.viable(island, ctx, f)
    _unpaid(island, f, 1_000)
    assert receivership.plan(island, ctx, f) == next_payments(island, game.defs, config, f)
    for i in range(config.get("firms.receiver_limits.unpaid_turns") + 1):
        receivership.fund(island, replace(ctx, turn=ctx.turn + i), f)
    assert in_receivership(f)
    assert receivership.UNPAID_MONTHS not in seized
    assert _stat(island, "receivership.unfunded") == 0
    assert _stat(island, "firms.receiver_unpaid") == 0


def test_converted_shipping_is_wound_up_in_the_same_month(game, warmed, budget):  # noqa: F811
    """清算に移した海運業は、売りの輪にも国の引き取りにも入らず後継の会社も置けないので、売りに出す
    月を待たずに、その月の参入と撤退の段で取り壊し、船団を組のまま国の倉庫へ移す（#9128 の 3-c の
    2。W-308 の 1）。"""
    world, island = _setup(game, warmed)
    config = game.config
    assert reentry.enabled(config)
    f = shipping_of(island, config)
    assert f is not None and f.built
    f.economy["fleet"] = [[world.turn - 10, 1000]]
    failures.bankrupt(island, context(game, world, "failures"), f)
    ctx = context(game, world, "banking")
    receivership.convert(island, ctx, f)
    assert f.workers == 0
    assert f.economy[SEIZED][receivership.WIND_UP] == ctx.turn
    good = config.get("trade.ship_good")
    before = sum(q for _, q in island.warehouse.get(good, []))
    EntryExit()._foreclosures(island, context(game, world, "entry_exit"))
    assert f not in island.facilities
    assert sum(q for _, q in island.warehouse.get(good, [])) - before == 1000
    assert shipping_of(island, config) is None  # 後継の会社を置ける


def test_unpaid_wages_after_a_covered_month_are_counted(game, warmed, budget):  # noqa: F811
    """資金計画の全額がそろった次の月にまた未払いの賃金か税があれば receivership.relapsed に数える
    （解雇手当や見込みを超えた支払いが資金計画を削った分を測りで見る。#9128 の観察点）。そろわ
    なかった月の次は数えない。"""
    world, island = _setup(game, warmed)
    f = _seize(game, world, island)  # 差し押さえの月に資金計画の全額を借りた
    ctx = context(game, world, "banking")
    seized = f.economy[SEIZED]
    assert seized[receivership.COVERED] == ctx.turn
    _spent(island, f)
    _unpaid(island, f, 1_000)
    seized["book"] = receivership.plan(island, ctx, f) * 100
    receivership.fund(island, replace(ctx, turn=ctx.turn + 1), f)
    assert _stat(island, "receivership.relapsed") == 1
    assert seized[receivership.COVERED] == ctx.turn + 1  # また全額を借りた
    _spent(island, f)
    _strip(island, f)  # 枠がなく、次は借りられない
    receivership.fund(island, replace(ctx, turn=ctx.turn + 2), f)
    assert receivership.COVERED not in seized
    receivership.fund(island, replace(ctx, turn=ctx.turn + 3), f)
    assert _stat(island, "receivership.relapsed") == 2  # 全額を借りた次の月の 1 回だけ足した


# --- ネオンの試験の見直し（#9133）で足した境目 -------------------------------------------


def _lent_by(island, f, bank):
    """bank が管財人の施設 f に貸している管財人の運転資金の残り。"""
    entity = facility_entity(f.id)
    loans = receivership.loans_of(island, entity)
    return sum(banks.outstanding(island, x) for x in loans if x.lender == bank)


@pytest.mark.parametrize("enough", [True, False])
def test_two_banks_lend_the_whole_plan_together_or_not_at_all(
    game,
    warmed,
    monkeypatch,
    budget,  # noqa: F811
    enough,
):
    """島に銀行が 2 行あれば、最初の銀行だけでは足りなくても、2 行の貸せる額の和に資金計画の足りない
    分が収まれば、2 行から合わせて全額を借りる。和でも足りなければ、どちらの銀行も 1 円も貸さない
    （BK-57 の②。#9128 の 1、ネオンの見直し #9133 の 3）。"""
    world, island = _setup(game, warmed, "mixed")
    f = _seize(game, world, island)
    entity = facility_entity(f.id)
    ctx = context(game, world, "banking")
    seized = f.economy[SEIZED]
    _spent(island, f)
    _unpaid(island, f, next_payments(island, game.defs, game.config, f) // 2)
    short = receivership.plan(island, ctx, f)
    seized["book"] = short * 100  # 枠（売り値）は十分にある
    first, second = receivership._lenders(island, game.config, seized, ctx.turn)
    rooms = {first: short // 2, second: short - short // 2 if enough else short // 4}
    monkeypatch.setattr(
        receivership, "_room", lambda island, config, bank, turn: rooms.get(bank, 0)
    )
    assert receivership.capacity(island, ctx, f) == sum(rooms.values())
    before = {bank: _lent_by(island, f, bank) for bank in rooms}
    open_books(island)
    left = receivership.fund(island, ctx, f)
    books_ok(game, island)
    lent = {bank: _lent_by(island, f, bank) - before[bank] for bank in rooms}
    if enough:
        assert left == 0 and lent == rooms
        assert ledger.money(island, entity) == short
        assert receivership.UNPAID_MONTHS not in seized
    else:
        assert left == short and lent == {first: 0, second: 0}
        assert ledger.money(island, entity) == 0
        assert seized[receivership.UNPAID_MONTHS] == 1
