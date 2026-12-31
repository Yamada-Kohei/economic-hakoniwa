"""FX-134（台帳 W-475）: 中央銀行の受け身の注文で決まったレートを、約定した量の分だけ動かす
（fx.rate_moves_by_size。既定は切）。

- 切では、厚みの 1 億分の 1 の売りが 1 つあるだけでも、レートは受け身の注文の 1 段（値幅の 1/5 ＝
  0.4%）動く。ほとんど売り買いのない通貨の組のレートが、毎月同じ向きに動き続けた
- 入なら、その段の注文のうち約定した割合だけ、一つ手前の段から動かす。段をちょうど使い切る量なら
  切と同じ値段になる
- 民間の注文の指値は越えない（約定した注文が、受け取ってよい・払ってよい値段より悪くならない）

世界は作っただけの 2 島（ターンを回さない）で、為替の板だけを確かめる。
"""

from __future__ import annotations

import pytest

from hakoniwa_core import ledger
from hakoniwa_core.economy import Payer, entity_of
from hakoniwa_core.game import load_game
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.trade import money as fxmoney

CURRENCY = 2
DEPTH = 1_000_000  # 市場の厚み。受け身の注文の 1 段は 200,000
REFERENCE = 10_000
STEP = 40  # 受け身の注文の段の間（値幅 2% の 1/5）


@pytest.fixture(scope="module")
def game():
    return load_game()


@pytest.fixture
def world(game):
    return generate_world(7, 2, game.config, game.defs)


def _clear(game, world, *, sells=(), buys=(), by_size, depth=DEPTH):
    """(量, 指値) の注文を出して板寄せし、(新しいレート, 売り手の受け取り, 約定した量) を返す。"""
    island = world.islands[1]
    fxrates.ensure(world, island, CURRENCY)
    fxrates.rates(island)[str(CURRENCY)] = REFERENCE
    width = fxrates.band_width(game.config)
    firms = [e for f in island.facilities if (e := entity_of(game.config, f)) != ledger.GOV]
    seller, buyer = sorted(set(firms))[:2]
    book = fxrates.Book(depth=depth, by_size=by_size)
    issuer = (CURRENCY, ledger.CB)
    fxmoney.transfer(world, CURRENCY, issuer, (1, ledger.CB), 10 * DEPTH, "trade")
    for qty, floor in sells:
        fxmoney.transfer(world, CURRENCY, issuer, (1, seller), qty, "trade")
        fxrates.add_sell(book, seller, Payer(seller), qty, REFERENCE, width, floor, single=True)
    ledger.pay(island, ledger.CB, buyer, 10 * DEPTH, "trade")
    for qty, limit in buys:
        fxrates.add_buy(
            island, book, buyer, Payer(buyer), qty, REFERENCE, width, limit, single=True
        )
    before = ledger.money(island, seller)
    rate, volume, _, _ = fxrates.clear(world, island, CURRENCY, book, width)
    assert fxrates.rate(island, CURRENCY) == rate
    return rate, ledger.money(island, seller) - before, volume


def test_a_sliver_of_a_sale_moves_the_rate_a_whole_step_when_switched_off(game, world):
    assert _clear(game, world, sells=[(5, None)], by_size=False)[0] == REFERENCE - STEP


def test_a_sliver_of_a_sale_leaves_the_rate_alone_when_switched_on(game, world):
    rate, received, volume = _clear(game, world, sells=[(5, None)], by_size=True)
    assert (rate, received, volume) == (REFERENCE, 5, 5)


@pytest.mark.parametrize(
    ("qty", "off", "on"),
    [
        (100_000, STEP, STEP // 2),  # 1 段目の半分
        (200_000, STEP, STEP),  # 1 段目をちょうど使い切る
        (300_000, 2 * STEP, STEP + STEP // 2),  # 2 段目の半分
        (1_000_000, 5 * STEP, 5 * STEP),  # 厚みの全部（値幅の端）
    ],
)
def test_the_rate_moves_in_proportion_to_the_amount(game, world, qty, off, on):
    assert _clear(game, world, sells=[(qty, None)], by_size=False)[0] == REFERENCE - off
    rate, received, _ = _clear(game, world, sells=[(qty, None)], by_size=True)
    assert rate == REFERENCE - on
    assert received == qty * rate // REFERENCE  # 払いも、動いた後のレートで


@pytest.mark.parametrize(("qty", "on"), [(5, 0), (100_000, STEP // 2), (300_000, 60)])
def test_a_purchase_moves_the_rate_up_the_same_way(game, world, qty, on):
    assert _clear(game, world, buys=[(qty, None)], by_size=False)[0] > REFERENCE
    assert _clear(game, world, buys=[(qty, None)], by_size=True)[0] == REFERENCE + on


def test_private_limits_are_not_crossed(game, world):
    """段の途中の指値の売りが残っているなら、その指値で止まる（それより高い値段なら、その売りも
    約定していた）。約定した売りは、受け取ってよい値段より高く売れる。"""
    waiting = REFERENCE - 25
    rate, _, volume = _clear(game, world, sells=[(100_000, None), (50, waiting)], by_size=True)
    assert (rate, volume) == (waiting, 100_000)


def test_sales_and_purchases_offset_each_other(game, world):
    """動くのは、民間の売りと買いを差し引いて、中央銀行が受け持った分だけ。"""
    orders = {"sells": [(150_000, None)], "buys": [(100_000, None)]}
    assert _clear(game, world, **orders, by_size=True)[0] == REFERENCE - STEP // 4


def test_a_rate_set_by_private_orders_is_kept(game, world):
    """中央銀行の注文のない板（市場の厚みがまだない）で、民間の指値で決まった値段は、切と同じ。"""
    orders = {"sells": [(50_000, REFERENCE - 90)], "buys": [(80_000, REFERENCE - 90)], "depth": 0}
    assert _clear(game, world, **orders, by_size=False)[0] == REFERENCE - 90
    assert _clear(game, world, **orders, by_size=True)[0] == REFERENCE - 90
