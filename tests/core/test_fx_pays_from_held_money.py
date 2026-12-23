"""為替の板の約定は、注文のときに取り置いたお金から払う（FX-29）。

国のお金のうち市中銀行に預けた分（FS-24）は、銀行の準備預金の残りまでしか引き出せない。同じ板の先の
約定で銀行が準備預金を使うと、国が「いま使えるお金」は、注文のときより減ることがある。
"""

from __future__ import annotations

import copy

from hakoniwa_core import ledger
from hakoniwa_core.economy import Payer, banks, funds
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.trade import money as fxmoney
from hakoniwa_core.units import BASIS
from tests.core.test_balance_round5 import _treasury
from tests.core.test_finance import books_ok, island_of, open_books
from tests.core.test_finance import warmed as warmed  # noqa: F401  （試験の部品を使い回す）
from tests.core.test_trade import game as game  # noqa: F401

TRADE = Payer(ledger.GOV, "trade")
TREASURY, DEPOSIT, FREE = 4_000_000, 6_000_000, 1_000_000
WIDTH = 200


def _set_up(game, warmed):
    """国庫と銀行への預け金を持ち、FREE だけを残して、ほかの項目に取り置いた島。"""
    world = copy.deepcopy(warmed)
    island, issuer = island_of(world, "market"), island_of(world, "mixed")
    bank = banks.active_banks(island)[0]
    _treasury(island, TREASURY + DEPOSIT)
    assert funds.deposit_surplus(island, TREASURY, {bank: 1}) == DEPOSIT
    others = {"civil_servants": TREASURY + DEPOSIT - FREE}
    funds.open_treasury(island, others, game.config.get("fiscal.payment_order"), {})
    fxrates.ensure(world, island, issuer.id)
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


def test_money_held_for_an_order_that_did_not_trade_is_given_back(game, warmed):
    world, island, currency, _ = _set_up(game, warmed)
    rate = fxrates.rate(island, currency)
    book = fxrates.Book()  # 売りの出ない板
    assert fxrates.add_buy(island, book, ledger.GOV, TRADE, 10_000, rate, WIDTH) == 10_000
    assert funds.available(island, TRADE) < FREE
    fxrates.clear(world, island, currency, book, WIDTH)
    assert funds.available(island, TRADE) == FREE and funds.spent(island) == {}
