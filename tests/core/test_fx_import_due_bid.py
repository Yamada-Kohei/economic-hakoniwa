"""FX-102（W-352）: 商社の輸入の外貨のこのターンの払い（fx.import_due_bid。既定は切）。

- 入なら、商社は輸入の外貨のうちこのターンに払う分を段に分けず、値幅の上端と輸入が引き合う一番高い
  レートの低いほうの 1 本の指値で買う。次のターンからの分は今までどおり 5 段
- 持ち高と買ってよい量（cap）は、まず全部の財のこのターンの分へ（引き合うレートの高い財から）、
  次に次のターンからの分へ同じ順で当てる
- 売りが中央銀行の受け身の売りだけの板でも、このターンの分は全部約定する（切なら段の一番下が
  届かない）
- 賃金の自国通貨が足りないときに売るのは足りない分だけで、残りは輸入の見込みまで持つ（切なら
  全部売る）

世界は作っただけの 2 島（ターンを回さない）で、注文と板寄せの形だけを確かめる。
"""

from __future__ import annotations

import pytest

from hakoniwa_core import ledger
from hakoniwa_core.economy import Payer, entity_of
from hakoniwa_core.game import load_game
from hakoniwa_core.market import auction
from hakoniwa_core.modules import trade as trade_stage
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.trade import money as fxmoney
from hakoniwa_core.units import BASIS

REFERENCE = 10_000  # 前のレート（1 単位の外貨が自国通貨 1 単位）


@pytest.fixture(scope="module")
def game():
    return load_game()


@pytest.fixture
def world(game):
    return generate_world(7, 2, game.config, game.defs)


def _buyer(game, world):
    """島 1 と、島 2 の通貨と、お金を十分に持つ民営の施設の主体（商社の代わりに注文を出す）。"""
    island = world.islands[1]
    entity = next(e for f in island.facilities if (e := entity_of(game.config, f)) != ledger.GOV)
    ledger.pay(island, ledger.CB, entity, 10**12, "trade")
    fxrates.ensure(world, island, 2)
    return island, 2, entity


def _give_fx(world, island, currency, entity, amount):
    """発行した島の中央銀行から、主体に外貨を持たせる（非居住者の預金）。"""
    fxmoney.transfer(world, currency, (currency, ledger.CB), (island.id, entity), amount, "trade")


def _orders(game, island, currency, entity, needs, now=None, short=0, cap=None, book=None):
    """商社の 1 つの通貨の注文を出し、(板, その主体の買い, その主体の売り) を返す。"""
    book = book if book is not None else fxrates.Book(depth=10_000)
    width = fxrates.band_width(game.config)
    trade_stage._Round._fx_orders(
        island,
        book,
        entity,
        Payer(entity),
        currency,
        needs,
        None,
        short,
        REFERENCE,
        width,
        0,
        False,
        cap,
        now,
    )
    buys = [o for o, who, _ in book.buys if who == entity]
    sells = [o for o, who, _ in book.sells if who == entity]
    return book, buys, sells


def _top(game, limit):
    return min(auction.band(REFERENCE, fxrates.band_width(game.config))[1], limit)


def test_the_switch_is_off_by_default(game):
    assert game.config.get("fx.import_due_bid") is False


def test_add_buy_single_is_one_order_at_the_top(game, world):
    """single なら段に分けず、値幅の上端と limit の低いほうの 1 本の指値（優先はふつう）。"""
    island, _, entity = _buyer(game, world)
    width = fxrates.band_width(game.config)
    limit = REFERENCE + 150
    book = fxrates.Book(depth=10_000)
    got = fxrates.add_buy(
        island, book, entity, Payer(entity), 4_000, REFERENCE, width, limit, single=True
    )
    assert got == 4_000
    assert [(o.quantity, o.limit, o.priority) for o, _, _ in book.buys] == [
        (4_000, _top(game, limit), 0)
    ]
    tiers = fxrates.Book(depth=10_000)
    fxrates.add_buy(island, tiers, entity, Payer(entity), 4_000, REFERENCE, width, limit)
    assert len(tiers.buys) == fxrates.TIERS
    assert min(o.limit for o, _, _ in tiers.buys) == REFERENCE  # 段の一番下は前のレートちょうど


def test_this_turns_payment_is_one_order_and_the_rest_keeps_the_tiers(game, world):
    island, currency, entity = _buyer(game, world)
    limit = REFERENCE + 150
    needs = [(10_000, limit)]
    _, off, _ = _orders(game, island, currency, entity, needs)
    assert len(off) == fxrates.TIERS and sum(o.quantity for o in off) == 10_000
    _, on, _ = _orders(game, island, currency, entity, needs, now=[4_000])
    single = [o for o in on if o.quantity == 4_000 and o.limit == _top(game, limit)]
    assert len(single) == 1
    rest = [o for o in on if o is not single[0]]
    assert len(rest) == fxrates.TIERS and sum(o.quantity for o in rest) == 6_000
    assert min(o.limit for o in rest) == REFERENCE


def test_holdings_go_to_this_turns_payment_first(game, world):
    """1 つの財の中では、持ち高をこのターンの分から先に当て、足りない分だけを 1 本の指値で買う。"""
    island, currency, entity = _buyer(game, world)
    _give_fx(world, island, currency, entity, 3_000)
    limit = REFERENCE + 150
    _, on, _ = _orders(game, island, currency, entity, [(10_000, limit)], now=[4_000])
    assert sum(o.quantity for o in on) == 7_000
    assert [o.quantity for o in on if o.limit == _top(game, limit)][0] == 1_000
    assert len(on) == 1 + fxrates.TIERS


def test_this_turns_payments_of_every_good_come_before_later_turns(game, world):
    """持ち高は、まず全部の財のこのターンの分へ（引き合うレートの高い財から）、次に次のターンからの
    分へ当てる。レートの高い財の先の分に持ち高を使い切って、ほかの財のこのターンの分が残らない。"""
    island, currency, entity = _buyer(game, world)
    _give_fx(world, island, currency, entity, 3_000)
    cheap, dear = REFERENCE + 100, REFERENCE + 180
    needs = [(5_000, cheap), (5_000, dear)]
    _, on, _ = _orders(game, island, currency, entity, needs, now=[2_000, 2_000])
    # dear のこのターンの 2,000 は持ち高で埋まり、cheap のこのターンの分は残りの 1,000 で埋まって
    # 足りない 1,000 を 1 本で買う。次のターンからの分（どちらも 3,000）は段
    singles = [(o.quantity, o.limit) for o in on if o.quantity == 1_000]
    assert singles == [(1_000, _top(game, cheap))]
    assert sum(o.quantity for o in on) == 1_000 + 3_000 + 3_000
    assert len(on) == 1 + 2 * fxrates.TIERS


def test_the_cap_buys_every_goods_payment_before_later_turns(game, world):
    """買ってよい量（FX-61 の 1 ターン分と使えるお金）も、全部の財のこのターンの分から先に使う。
    切の形（財ごとに先の分まで）なら、レートの高い財の先の分が使い、安い財のこのターンの分は買えない。"""
    island, currency, entity = _buyer(game, world)
    cheap, dear = REFERENCE + 100, REFERENCE + 180
    needs = [(5_000, cheap), (5_000, dear)]
    _, off, _ = _orders(game, island, currency, entity, needs, cap=4_000)
    assert all(o.limit <= _top(game, dear) for o in off)
    assert sum(o.quantity for o in off if o.limit > _top(game, cheap)) > 0
    assert sum(o.quantity for o in off) == 4_000
    _, on, _ = _orders(game, island, currency, entity, needs, now=[2_000, 2_000], cap=4_000)
    assert sorted((o.quantity, o.limit) for o in on) == [
        (2_000, _top(game, cheap)),
        (2_000, _top(game, dear)),
    ]


def test_the_spending_cap_goes_to_this_turns_payment_first(game, world):
    island, currency, entity = _buyer(game, world)
    limit = REFERENCE + 150
    _, on, _ = _orders(game, island, currency, entity, [(10_000, limit)], now=[4_000], cap=3_000)
    assert [(o.quantity, o.limit) for o in on] == [(3_000, _top(game, limit))]


def test_the_central_bank_alone_fills_this_turns_payment_when_switched_on(game, world):
    """売りが中央銀行の受け身の売りだけの板で、切なら段の一番下（前のレートちょうど）が売りの段
    （前のレートより値幅の 1/5 上から）に届かず約定は多くて 8 割、入ならこのターンの分は全部約定する
    （W-352: 約定の中央値 0.6、最大 0.8）。"""
    island, currency, entity = _buyer(game, world)
    width = fxrates.band_width(game.config)
    need = 4_000

    def filled(now):
        book = fxrates.Book(depth=10_000, borrow_room=10**9, meets_demand=True)
        _orders(game, island, currency, entity, [(need, None)], now=now, book=book)
        fxrates.dealer_orders(island, currency, book, REFERENCE, width)
        result = auction.clear(
            [o for o, _, _ in book.buys], [o for o, _, _ in book.sells], REFERENCE, width
        )
        mine = [k for k, (_, who, _) in enumerate(book.buys) if who == entity]
        return sum(result.bought[k] for k in mine)

    assert filled(None) <= need * 4 // 5
    assert filled([need]) == need


def test_short_of_wages_sells_only_the_shortfall_when_switched_on(game, world):
    """賃金の自国通貨が足りないとき、切なら足りない分を売った後の外貨も全部余りとして売る。入なら
    売るのは足りない分と輸入の見込みを超える分だけで、買い足しはしない。"""
    island, currency, entity = _buyer(game, world)
    _give_fx(world, island, currency, entity, 10_000)
    limit = REFERENCE + 150
    needs = [(8_000, limit)]
    short = 2_000 * REFERENCE // BASIS  # 外貨 2,000 の分の自国通貨が足りない
    _, buys, sells = _orders(game, island, currency, entity, needs, short=short)
    assert not buys and sum(o.quantity for o in sells) == 10_000
    _, buys, sells = _orders(game, island, currency, entity, needs, now=[3_000], short=short)
    assert not buys and sum(o.quantity for o in sells) == 2_000
    _give_fx(world, island, currency, entity, 2_000)  # 見込みを 2,000 超えて持つ
    _, buys, sells = _orders(game, island, currency, entity, needs, now=[3_000], short=short)
    assert not buys and sum(o.quantity for o in sells) == 4_000


def test_short_of_wages_buys_nothing_more_even_below_the_needs(game, world):
    """賃金の自国通貨が足りないとき、入なら足りない分を売った残りが輸入の見込みに届かなくても、
    買い足しはしない（買ってよい量を 0 にする）。買ってよい量（cap）が渡っていても、このターンの
    分が残っていても同じ（ネオンの見直し #9515。上の試しは残りが見込みとちょうど同じなので、
    この止めを通らない）。"""
    island, currency, entity = _buyer(game, world)
    _give_fx(world, island, currency, entity, 5_000)
    limit = REFERENCE + 150
    needs = [(8_000, limit)]
    short = 2_000 * REFERENCE // BASIS  # 外貨 2,000 の分の自国通貨が足りない
    for now in ([3_000], [6_000]):
        for cap in (None, 4_000):
            _, buys, sells = _orders(
                game, island, currency, entity, needs, now=now, short=short, cap=cap
            )
            assert not buys, (now, cap)
            assert sum(o.quantity for o in sells) == 2_000, (now, cap)  # 足りない分だけ売る


def test_a_government_contract_fills_before_this_turns_import_at_the_top(game, world):
    """値幅の上端で売りが足りない板では、政府の契約のこのターンの払い（優先 1）が先に約定し、
    商社のこのターンの分の 1 本（優先はふつう）は残りを受け取る。部分 1 で商社の 1 本に優先を
    付けないのは、付けると政府の契約の払いの優先が薄まるから（ネオンの見直し #9515）。"""
    island, currency, entity = _buyer(game, world)
    ledger.pay(island, ledger.CB, ledger.GOV, 10**12, "trade")
    width = fxrates.band_width(game.config)
    book = fxrates.Book(depth=10_000)
    trade_stage._Round._fx_orders(
        island, book, ledger.GOV, Payer(ledger.GOV), currency, [], None, 0, REFERENCE, width, 3_000
    )
    _orders(game, island, currency, entity, [(4_000, None)], now=[4_000], book=book)
    fxrates.add_sell(book, "seller", Payer("seller"), 5_000, REFERENCE, width)
    buys = [o for o, _, _ in book.buys]
    assert sorted((o.quantity, o.priority) for o in buys) == [(3_000, 1), (4_000, 0)]
    result = auction.clear(buys, [o for o, _, _ in book.sells], REFERENCE, width)
    assert result.price == auction.band(REFERENCE, width)[1]  # 買いが余って値幅の上端
    got: dict[str, int] = {}
    for k, (_, who, _) in enumerate(book.buys):
        got[who] = got.get(who, 0) + result.bought[k]
    assert got == {ledger.GOV: 3_000, entity: 2_000}
