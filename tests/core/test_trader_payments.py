"""商社は、外貨を買う前に、その月に銀行へ払う分を残す（FX-125。W-449。2026-12-30）。

切り替え trade.trader_keeps_payments（既定は入）が入のとき、商社が外貨を買う前に残すお金（賃金と
輸出の仕入れの見込み。FX-61）に、その月の利子と、借り換えの効かない元金を足す。残す分は両替の間
取り置き、銀行へ払う分は貿易の段の終わりまで取り置く（港の使用料や運賃に先に使わない）。手元の
お金が足りなければ、外貨を値幅の下端の 1 つの指値で売って作る。切のとき、指値が前のレートより高い
分だけ、残すはずのお金まで外貨に替わり、わずかな利子を払えない月が 3 回続いて倒産する商社があった。
"""

from __future__ import annotations

import copy
import math

import pytest

from hakoniwa_core import ledger
from hakoniwa_core.economy import banks, entity_of, funds
from hakoniwa_core.economy.funds import Payer
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.trade import money as fxmoney
from hakoniwa_core.trade import traders
from hakoniwa_core.units import BASIS, part, to_basis
from tests.core.test_trade_finance import _importers, _round
from tests.core.test_trade_finance import game as game  # noqa: F401  （試験の部品を使い回す）
from tests.core.test_trade_finance import traded as traded  # noqa: F401


@pytest.fixture
def pays(game, monkeypatch):  # noqa: F811
    """銀行へ払う分を残す決まりを入にする（試験が済めば元に戻る）。"""
    monkeypatch.setitem(game.config.raw["trade"], "trader_keeps_payments", True)
    return game.config


def _wages(game, island, f):  # noqa: F811
    """fx.keep_turns ターン分の賃金。"""
    wage = island.economy.average_wage or game.config.get("labor.initial_wage")
    each = traders.workers_wanted(game.config, game.defs, f) * wage
    return each * game.config.get("fx.keep_turns")


def _kept(game, island, f):  # noqa: F811
    """賃金と輸出の仕入れの見込み（FX-61 で残すお金）。"""
    keep, wages = game.config.get("fx.keep_turns"), _wages(game, island, f)
    return max(wages, (wages // keep + traders.spend_estimate(f)) * (keep - 1))


def _hold(island, entity, amount):
    """商社の手元のお金を、ちょうど amount にする。"""
    money = ledger.money(island, entity)
    if money > amount:
        ledger.pay(island, entity, ledger.GOV, money - amount, "capital_injection")
    else:
        ledger.pay(island, ledger.CB, entity, amount - money, "capital_injection")


def _need(game, world, island, f, currency):  # noqa: F811
    """輸入の見込みに要るお金（自国通貨）。"""
    need = sum(q for _, q, _, _, _ in _round(game, world)._import_plan(island, f, {}))
    return fxrates.to_own(island, currency, need)


def _borrower(game, traded):  # noqa: F811
    """運転資金の借りと、輸入の見込みの 1 割ほどのお金を持つ商社。(世界, 島, 商社, 主体, 払う分)

    賃金に比べて輸入の見込みの一番大きい商社を選ぶ（見込みがわずかだと、その分の借りの利子が
    1 に届かず、払う分が 0 になる）。"""
    world = copy.deepcopy(traded)
    island, f, currency = max(
        _importers(game, world),
        key=lambda found: _need(game, world, *found) / _wages(game, found[0], found[1]),
    )
    entity = entity_of(game.config, f)
    rate = 600
    lender = banks.active_banks(island)[0]
    own = _need(game, world, island, f, currency)
    banks.lend(island, lender, entity, own, banks.WORKING, 6, world.turn, rate)
    bill = banks.debt_service(island, entity, world.turn + 1)
    assert bill > 0
    # 外貨の持ち高は空にする（足りない分を、手元のお金で買いに行く形）
    held = fxmoney.holding(island, entity, currency)
    if held:
        fxmoney.move(world, island, currency, entity, ledger.CB, held, "trade")
    _hold(island, entity, _kept(game, island, f) + bill + own // 10)
    return world, island, f, entity, currency, bill


def test_the_switch_is_on_by_default(game):  # noqa: F811
    assert game.config.get("trade.trader_keeps_payments") is True


def test_the_exchange_leaves_the_payments_to_the_bank(game, traded, pays):  # noqa: F811
    """入なら、残すお金（賃金・仕入れの見込みと、銀行へ払う分）は外貨に替わらない。"""
    world, island, f, entity, currency, bill = _borrower(game, traded)
    _round(game, world)._fx()
    assert fxmoney.holding(island, entity, currency) > 0  # 余りでは外貨を買う
    assert ledger.money(island, entity) >= _kept(game, island, f) + bill


def test_without_the_switch_the_exchange_can_use_the_money_set_aside(  # noqa: F811
    game,  # noqa: F811
    traded,  # noqa: F811
    monkeypatch,
):
    """切なら前のまま: 買いの指値は前のレートより高いので、残すはずの分まで外貨に替わる。"""
    monkeypatch.setitem(game.config.raw["trade"], "trader_keeps_payments", False)
    world, island, f, entity, currency, bill = _borrower(game, traded)
    _round(game, world)._fx()
    assert fxmoney.holding(island, entity, currency) > 0
    assert ledger.money(island, entity) < _kept(game, island, f) + bill


def test_the_payments_stay_set_aside_until_the_end_of_the_trade_stage(game, traded, pays):  # noqa: F811
    """銀行へ払う分は、貿易の段の間ほかの払いに使えず、段の終わりに使えるように戻る。"""
    world, island, f, entity, _, bill = _borrower(game, traded)
    r = _round(game, world)
    r._fx()
    money = ledger.money(island, entity)
    assert funds.available(island, Payer(entity)) == money - bill
    assert (island.id, Payer(entity), bill) in r.bills

    world, island, f, entity, _, bill = _borrower(game, traded)
    _round(game, world).run()
    assert ledger.money(island, entity) >= bill
    assert funds.available(island, Payer(entity)) == ledger.money(island, entity)


def test_a_trader_without_money_sells_currency_for_the_payments(game, traded, pays):  # noqa: F811
    """賃金と銀行へ払う分に手元のお金が足りなければ、外貨を売って足りない分を作る。"""
    world, island, f, entity, currency, bill = _borrower(game, traded)
    amount = fxrates.to_foreign(island, currency, 4 * bill)
    fxmoney.transfer(world, currency, (currency, ledger.CB), (island.id, entity), amount, "trade")
    held = fxmoney.holding(island, entity, currency)
    wages = _wages(game, island, f)
    _hold(island, entity, wages)  # 賃金の分だけがある
    _round(game, world)._fx()
    assert fxmoney.holding(island, entity, currency) < held
    assert ledger.money(island, entity) >= wages + bill


def test_principal_over_the_limit_counts_as_a_payment(game, traded, pays):  # noqa: F811
    """運転資金の元金は、担保の値打ち × loans.trade_ratio を超える分だけ数える（それより内は
    借り換えられる。BK-59）。払う分だけ担保も減るので、超える分を 1 − loans.trade_ratio で割る。"""
    world, island, f, entity, _, _ = _borrower(game, traded)
    r = _round(game, world)
    (loan,) = banks.loans_by_borrower(island, entity)
    balance = banks.outstanding(island, loan)
    loan.repay_from = r.turn + 1  # まだ返す時期でない: 利子だけ
    interest = r._bank_bill(island, f, 0)
    assert 0 < interest < loan.installment

    loan.repay_from = r.turn
    ratio = game.config.get("loans.trade_ratio")
    cover = sum(traders.trade_collateral(island, f))
    enough = math.ceil(balance / ratio) + interest - cover  # 残高がちょうど枠に入る額
    assert r._bank_bill(island, f, enough + 1000) == interest  # 全部を借り換えられる
    short = loan.installment // 10
    bill = r._bank_bill(island, f, enough - short)
    # 端数の 1 が 1 / (1 − ratio) 倍になる分だけ、ずれてよい
    assert bill - interest == pytest.approx(short * ratio / (1 - ratio), abs=1 + 1 / (1 - ratio))
    # 多くても、このターンに返す元金まで
    assert r._bank_bill(island, f, enough - loan.installment) == interest + loan.installment


def test_the_part_that_cannot_be_rolled_over_is_rounded_up(game, traded, pays, monkeypatch):  # noqa: F811
    """銀行の段は 1 でも足りなければ遅れに数えるので、枠に入らない分は切り上げて見積もる:
    払った後の借りは、払った後の担保の枠にいつも収まる。"""
    monkeypatch.setitem(game.config.raw["loans"], "trade_ratio", 0.7)  # 1 ÷ 0.3 は割り切れない
    world, island, f, entity, _, _ = _borrower(game, traded)
    r = _round(game, world)
    (loan,) = banks.loans_by_borrower(island, entity)
    balance = banks.outstanding(island, loan)
    loan.repay_from = r.turn + 1  # まだ返す時期でない: 利子だけ
    interest = r._bank_bill(island, f, 0)
    loan.repay_from = r.turn
    ratio = to_basis(0.7)
    cover = sum(traders.trade_collateral(island, f))
    enough = balance * BASIS // ratio + interest - cover  # 残高がちょうど枠に入る額
    for short in range(1, 12):
        spendable = enough - short
        bill = r._bank_bill(island, f, spendable)
        room = part(cover + spendable - bill, ratio)
        assert balance - (bill - interest) <= room


def test_without_rolling_over_the_whole_principal_is_kept(game, traded, pays, monkeypatch):  # noqa: F811
    """借り換えの決まり（BK-59）が切なら、返す時期に入った運転資金の元金を全部残す。"""
    monkeypatch.setitem(game.config.raw["loans"], "trade_rollover", False)
    world, island, f, entity, _, _ = _borrower(game, traded)
    r = _round(game, world)
    (loan,) = banks.loans_by_borrower(island, entity)
    loan.repay_from = r.turn + 1
    interest = r._bank_bill(island, f, 10**12)
    loan.repay_from = r.turn
    assert r._bank_bill(island, f, 10**12) == interest + loan.installment


def test_a_planned_trader_keeps_nothing(game, traded, pays, monkeypatch):  # noqa: F811
    """計画経済の商社（払えない分は銀行が借り換える）は、取り置かない。"""
    world, island, f, entity, _, _ = _borrower(game, traded)
    monkeypatch.setattr(traders, "is_planned", lambda x: x.id == island.id)
    r = _round(game, world)
    r._fx()
    assert not [x for x in r.bills if x[0] == island.id]
