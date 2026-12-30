"""為替の板の約定は、注文のときに取り置いたお金から払う（FX-29）。

国のお金のうち市中銀行に預けた分（FS-24）は、銀行の準備預金の残りまでしか引き出せない。同じ板の先の
約定で銀行が準備預金を使うと、国が「いま使えるお金」は、注文のときより減ることがある。
"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core import ledger
from hakoniwa_core.economy import Payer, banks, funds
from hakoniwa_core.economy.start import invest
from hakoniwa_core.market import auction
from hakoniwa_core.modules.firms import open_bank
from hakoniwa_core.state import OWNER_STATE
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.trade import money as fxmoney
from hakoniwa_core.trade.setup import _office_spot
from hakoniwa_core.units import BASIS
from tests.core.test_balance_round5 import _treasury
from tests.core.test_finance import books_ok, context, island_of, open_books
from tests.core.test_finance import warmed as warmed  # noqa: F401  （試験の部品を使い回す）
from tests.core.test_trade import game as game  # noqa: F401

TRADE = Payer(ledger.GOV, "trade")
TREASURY, DEPOSIT, FREE = 4_000_000, 6_000_000, 1_000_000
WIDTH = 200


def _set_up(game, warmed):
    """国庫と銀行への預け金を持ち、FREE だけを残して、ほかの項目に取り置いた島。"""
    world = copy.deepcopy(warmed)
    island, issuer = island_of(world, "market"), island_of(world, "mixed")
    # 次のターンの初めと同じく、前の注文の取り置きと約定の記録を残さない。
    island.scratch.clear()
    island.trades.clear()
    # 新しい銀行に出資し、準備預金を出資と国の預け金だけにする。
    spot = _office_spot(island, game.defs, game.config)
    assert spot is not None
    bank = ledger.bank_entity(open_bank(island, context(game, world), spot, OWNER_STATE).id)
    capital = 1_000_000
    _treasury(island, TREASURY + DEPOSIT + capital)
    invest(island, ledger.GOV, bank, capital)
    assert funds.deposit_surplus(island, TREASURY, {bank: 1}) == DEPOSIT
    assert banks.reserves_of(island, bank) == capital + DEPOSIT
    others = {"civil_servants": TREASURY + DEPOSIT - FREE}
    funds.open_treasury(island, others, game.config.get("fiscal.payment_order"), {})
    # 賃金の比に左右されず、約定ごとに自国通貨の端数が出るレートにする。
    fxrates.rates(island)[str(issuer.id)] = BASIS + 123
    fxrates.rates(issuer)[str(island.id)] = fxrates.inverse(BASIS + 123)
    fxmoney.transfer(  # 中央銀行に、売る外貨を持たせる
        world, issuer.id, (issuer.id, ledger.CB), (island.id, ledger.CB), 10**9, "trade"
    )
    open_books(island)
    return world, island, issuer.id, bank


def test_government_order_is_paid_after_a_bank_used_its_reserves(game, warmed):
    world, island, currency, bank = _set_up(game, warmed)
    rate = fxrates.rate(island, currency)
    assert funds.available(island, TRADE) == FREE
    # 銀行の買いは、自分の準備預金と、国から預かった分の半分を使う大きさ
    spend = (banks.reserves_of(island, bank) - DEPOSIT // 2) * BASIS // rate
    book = fxrates.Book(depth=10**9)
    fxrates.add_buy(island, book, bank, Payer(bank), spend, rate, WIDTH, single=True)
    wanted = fxrates.add_buy(island, book, ledger.GOV, TRADE, 10**9, rate, WIDTH, due=True)
    assert funds.available(island, TRADE) < 10  # 国は、使えるお金の全部を取り置いた
    held = fxmoney.holding(island, ledger.GOV, currency)
    price, _, _, _ = fxrates.clear(world, island, currency, book, WIDTH)

    assert funds.spendable(island) < TREASURY + DEPOSIT - FREE  # 引き出せる額が減っている
    assert fxmoney.holding(island, ledger.GOV, currency) == held + wanted
    assert ledger.money(island, ledger.GOV) == TREASURY - wanted * price // BASIS
    assert funds.spent(island) == {"trade": wanted * price // BASIS}
    assert funds._committed(island)[ledger.GOV] == funds._committed(island)[bank] == 0
    assert fxmoney.reconcile(world) == []
    books_ok(game, island)


@pytest.mark.parametrize("depth", [30_000, 10**9])  # 売りが足りない板と、余る板
def test_only_the_unused_part_of_several_holds_is_given_back(game, warmed, depth):
    """国の注文が 1 つの板に何本あっても、払った額のほかは戻り、ほかの段の取り置きには触れない。"""
    world, island, currency, _ = _set_up(game, warmed)
    rate = fxrates.rate(island, currency)
    high = auction.band(rate, WIDTH)[1]
    funds.commit(island, Payer(ledger.GOV, "civil_servants"), 123_456)
    book = fxrates.Book(depth=depth)
    for shape in ({"due": True}, {"single": True}, {}):
        fxrates.add_buy(island, book, ledger.GOV, TRADE, 20_000, rate, WIDTH, **shape)
    held = sum(amount for _, amount in book.held)
    before = fxmoney.holding(island, ledger.GOV, currency)
    price, _, _, _ = fxrates.clear(world, island, currency, book, WIDTH)

    got = fxmoney.holding(island, ledger.GOV, currency) - before
    if depth < 60_000:
        assert got == depth and price == high  # 売りの分だけ、一番高い指値で約定した
    else:  # 指値より安く約定した（一番低い段は前のレートなので、中央銀行の売りに届かない）
        assert got == 60_000 - 20_000 // fxrates.TIERS and price < high
    paid = funds.spent(island)[TRADE.item]
    assert 0 <= got * price // BASIS - paid < len(island.trades) and paid < held
    assert ledger.money(island, ledger.GOV) == TREASURY - paid
    assert funds._committed(island)[ledger.GOV] == 123_456
    books_ok(game, island)


def test_money_held_for_an_order_that_did_not_trade_is_given_back(game, warmed):
    world, island, currency, _ = _set_up(game, warmed)
    rate = fxrates.rate(island, currency)
    book = fxrates.Book()  # 売りの出ない板
    assert fxrates.add_buy(island, book, ledger.GOV, TRADE, 10_000, rate, WIDTH) == 10_000
    assert funds.available(island, TRADE) < FREE
    fxrates.clear(world, island, currency, book, WIDTH)
    assert funds.available(island, TRADE) == FREE and funds.spent(island) == {}
