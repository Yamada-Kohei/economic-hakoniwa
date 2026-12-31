"""板寄せで次のターンの電子機器に足りなかった自動化の工場は、売れ残りを言い値で買う（MI-74。
`automation.pays_ask`、台帳 W-474）。"""

from __future__ import annotations

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger, stock
from hakoniwa_core.defs.kinds import AUTOMATED, DIGITAL, ELECTRONICS
from hakoniwa_core.economy import Payer, facility_entity, funds, payer_of
from hakoniwa_core.economy.freight import Routes
from hakoniwa_core.economy.prices import input_limit
from hakoniwa_core.market import auction
from hakoniwa_core.modules.firms import ABROAD, EntryExit, _price_to_fill
from hakoniwa_core.modules.market import (
    CLEARING,
    ELECTRONICS_LEFT,
    MERCHANT,
    Book,
    Market,
    Party,
    gross_cost,
)
from hakoniwa_core.state import (
    ACCOUNTING_SELF,
    ACCOUNTING_TREASURY,
    OWNER_PRIVATE,
    OWNER_STATE,
)
from hakoniwa_core.trade import orders
from hakoniwa_core.units import from_milli, money_of
from tests.core.test_recession_round1 import context
from tests.core.test_return_when_short import ctx_of, plant, review
from tests.core.test_return_when_short import on_sale as on_sale  # noqa: F401
from tests.core.test_rules import add, make_island, with_economy
from tests.core.test_rules import game as game  # noqa: F401

PRICE, ASK = 100, 160
CB = Payer(ledger.CB)


def _plant(game, treasury=False, kind="consumer_goods_factory", recipe=AUTOMATED, have=0.0):
    """電子機器を使う作り方の施設が 1 つある島。have は手元の電子機器（全力の 1 ターン分に対する
    割合）。電子機器のほかの原料は、ただ同然で買える。"""
    island = make_island(game)
    island.regime["economy"] = "market"
    f = add(
        island,
        kind,
        6,
        5,
        owner=OWNER_STATE if treasury else OWNER_PRIVATE,
        accounting=ACCOUNTING_TREASURY if treasury else ACCOUNTING_SELF,
        recipe=recipe,
    )
    chosen = fac.recipe_of(game.defs, f)
    use = chosen["inputs"].get(ELECTRONICS, 0)
    if have:
        stock.add(f.stock, ELECTRONICS, int(use * have), 0, game.defs.goods)
    with_economy(game, island)
    island.facilities = [f]
    f.workers = fac.workers_of(game.defs, f)
    f.operating_rate = fac.FULL
    f.economy.update(target=fac.FULL, wanted=f.workers, wage=0)
    island.economy.prices.update(dict.fromkeys(chosen["inputs"], 1))
    island.economy.prices.update(dict.fromkeys(chosen["outputs"], PRICE))
    island.economy.prices[ELECTRONICS] = PRICE
    ledger.create(island, ledger.GOV, ledger.TREASURY, ledger.CB, 10**12, "test")
    ledger.pay(island, ledger.GOV, facility_entity(f.id), 10**9, "test")
    return island, f, use


def _late(game, island, asks, official=None):
    """asks（値札, 量）が 1 つも売れなかった板寄せの後の、2 巡目。"""
    sells = [(auction.Order(qty, ask), Party(MERCHANT, MERCHANT, CB)) for ask, qty in asks]
    book = Book(buys=[], sells=sells)
    results = {ELECTRONICS: auction.clear([], [o for o, _ in sells], PRICE)}
    island.scratch[CLEARING] = ((ledger.GOV, None), Routes(island, game.defs))
    Market()._fuel_reserves_after_clearing(
        island, context(game), {ELECTRONICS: book}, results, {}, official or {}, {}
    )
    return results[ELECTRONICS]


def _have(f):
    return stock.total(f.stock, ELECTRONICS)


@pytest.fixture
def on(game, monkeypatch):
    monkeypatch.setitem(game.config.get("automation"), "pays_ask", True)


def test_off_leaves_the_dear_electronics_unsold(game, monkeypatch):
    monkeypatch.setitem(game.config.get("automation"), "pays_ask", False)
    island, f, use = _plant(game)
    _late(game, island, [(ASK, 10 * use)])
    assert _have(f) == 0


@pytest.mark.parametrize("treasury", [False, True])
def test_a_short_factory_buys_next_turns_need_at_the_ask(game, on, treasury):
    island, f, use = _plant(game, treasury)
    payer = payer_of(game.defs, game.config, f)
    assert input_limit(game.defs, game.config, f, ELECTRONICS, island.economy.prices, 0, 0) > ASK
    before = funds.available(island, payer)
    f.economy["short"] = {ELECTRONICS: "price"}
    result = _late(game, island, [(ASK, 10 * use)])
    assert _have(f) == use
    assert before - funds.available(island, payer) == gross_cost(ASK, use, 0, 0)
    assert result.price == PRICE  # 約定の値段の記録は動かさない（払うのは言い値）
    assert island.trades[-1].amount == money_of(ASK, use)
    assert island.stats["automation.late"] == from_milli(use)
    assert f.economy["short"] == {ELECTRONICS: "price"}  # 次のターンの指値は今までどおり上がる


@pytest.mark.parametrize(
    ("kind", "recipe"),
    [("shipyard", "aluminium_automated"), ("refinery", "petrochemical_automated")],
)
def test_other_automated_recipes_buy_too(game, on, kind, recipe):
    island, f, use = _plant(game, kind=kind, recipe=recipe)
    _late(game, island, [(ASK, 10 * use)])
    assert use > 0 and _have(f) == use


def test_only_the_missing_part_of_the_plan(game, on):
    """手元の分と、操業目標の下がった分は買わない。"""
    island, f, use = _plant(game, have=0.25)
    f.economy["target"] = 750
    _late(game, island, [(ASK, 10 * use)])
    assert _have(f) == fac.scale(use, 750)
    island, f, use = _plant(game, have=1.0)
    _late(game, island, [(ASK, 10 * use)])
    assert _have(f) == use and "automation.late" not in island.stats


def test_never_pays_more_than_it_can_earn(game, on):
    island, f, use = _plant(game)
    most = input_limit(game.defs, game.config, f, ELECTRONICS, island.economy.prices, 0, 0)
    _late(game, island, [(most + 1, 10 * use)])
    assert _have(f) == 0


def test_a_yard_with_an_order_counts_the_ordered_price(game, on):
    """前注文のある造船所は、ふだんの注文と同じく、頼まれた値段で採算を見る（FX-117）。"""
    island, f, use = _plant(game, kind="shipyard")
    prices, ship = island.economy.prices, game.config.get("trade.ship_good")
    most = input_limit(game.defs, game.config, f, ELECTRONICS, prices, 0, 0)
    _late(game, island, [(most + 1, 10 * use)])
    assert _have(f) == 0
    f.economy[orders.ORDERS] = [{"qty": 1000, "built": 0, "price": 2 * prices[ship]}]
    _late(game, island, [(most + 1, 10 * use)])
    assert _have(f) == use


def test_buys_the_cheap_offers_first_and_keeps_the_next_wages(game, on):
    island, f, use = _plant(game)
    payer = payer_of(game.defs, game.config, f)
    before, half = funds.available(island, payer), use // 2
    _late(game, island, [(ASK, 10 * use), (130, half)])
    assert _have(f) == use
    paid = gross_cost(130, half, 0, 0) + gross_cost(ASK, use - half, 0, 0)
    assert before - funds.available(island, payer) == paid

    island, f, use = _plant(game)
    f.economy["wage"] = 1
    wages = f.economy["wanted"]
    spare = gross_cost(ASK, use // 4, 0, 0)
    ledger.pay(
        island, payer.entity, ledger.GOV, funds.available(island, payer) - wages - spare, "test"
    )
    island.economy.prices["consumer_goods"] = 10**6  # 賃金を払っても採算は合う
    _late(game, island, [(ASK, 10 * use)])
    assert 0 < _have(f) <= use // 4
    assert funds.available(island, payer) >= wages


@pytest.mark.parametrize(
    ("kind", "recipe"),
    [("consumer_goods_factory", "default"), ("school", DIGITAL), ("shipyard", "warship")],
)
def test_other_facilities_do_not_buy(game, on, kind, recipe):
    """人手の多い作り方の工場、学校と大学（今の値段の少し上までしか払わず、切れたら戻る）、部品として
    製品に入る電子機器の買い手は、今までどおり。"""
    island, f, use = _plant(game, treasury=True, kind=kind, recipe=recipe)
    _late(game, island, [(ASK, 10 * max(use, 1000))])
    assert _have(f) == 0


def test_a_factory_that_will_not_run_does_not_buy(game, on):
    island, f, use = _plant(game)
    f.economy["closing"] = {"turns": 1}
    _late(game, island, [(ASK, 10 * use)])
    assert _have(f) == 0
    island, f, use = _plant(game, treasury=True)
    f.ext[fac.PAUSED] = {"turn": 0, "crew": fac.pause_share(game.config)}
    _late(game, island, [(ASK, 10 * use)])
    assert _have(f) == 0


def test_official_price_is_left_alone(game, on):
    island, f, use = _plant(game)
    _late(game, island, [(ASK, 10 * use)], official={ELECTRONICS: PRICE})
    assert _have(f) == 0


# --- 民営の作り方の見直し -------------------------------------------------------------------


def test_what_is_left_after_the_purchases_is_noted_for_the_review(game, on, monkeypatch):
    """買い足しの後も売れ残っている分を、言い値の安い順に覚える。公定価格の財と、切のときは覚えない。"""
    island, _, use = _plant(game)
    _late(game, island, [(ASK, 5 * use), (130, use // 2), (ASK, use)])
    assert island.scratch[ELECTRONICS_LEFT] == [(ASK, 6 * use - (use - use // 2))]
    island, _, use = _plant(game)
    _late(game, island, [(ASK, 10 * use)], official={ELECTRONICS: PRICE})
    assert ELECTRONICS_LEFT not in island.scratch
    monkeypatch.setitem(game.config.get("automation"), "pays_ask", False)
    island, _, use = _plant(game)
    _late(game, island, [(ASK, 10 * use)])
    assert ELECTRONICS_LEFT not in island.scratch


def test_the_price_of_a_new_need_is_the_last_offer_it_reaches():
    offers = [(100, 50), (130, 50), (200, 500)]
    assert [_price_to_fill(offers, need) for need in (50, 51, 101, 9999)] == [100, 130, 200, 200]
    assert _price_to_fill([], 50) == 0


def _by_hand(game, wage=1.0):
    """人手の多い作り方の民営の消費財工場と、電子機器を price で買うときの、見直しが見る
    （自動化の利益, 人手の多い作り方の利益）。"""
    island, f = plant(game)
    fac.switch_recipe(game.defs, f, "default", -100)
    f.economy["wage"] = int(f.economy["wage"] * wage)
    island.economy.finance[ABROAD] = {ELECTRONICS: [10**6] * 6}  # 商人が毎ターン売れ残す（MK-61）
    review(game, island, f)  # 市場の記録をそろえる

    def profits(price):
        prices = {**island.economy.prices, ELECTRONICS: price}
        setting = game.config.raw["automation"]
        was, setting["pays_ask"] = setting["pays_ask"], False
        seen = EntryExit._recipe_profits(
            island, ctx_of(game, island, 1), f, prices, set(game.defs.goods), 0
        )
        setting["pays_ask"] = was
        return seen[AUTOMATED], seen["default"]

    return island, f, profits


def _asks(quote):
    return (quote * n // 10 for n in range(10, 100))


def test_the_review_counts_the_price_it_would_pay(game, on, on_sale, monkeypatch):  # noqa: F811
    """島の値段では自動化が得でも、売れ残りの言い値で見て、人手の多い作り方より得でなければ替えない。
    切なら、島の値段で見て替える。"""
    island, f, profits = _by_hand(game)
    quote, plenty = island.economy.prices[ELECTRONICS], 10**9
    dear = next(a for a in _asks(quote) if 0 < profits(a)[0] < profits(a)[1])  # 黒字だが得でない
    for left, chosen in (
        ([(quote, plenty)], AUTOMATED),
        ([(quote // 2, plenty)], AUTOMATED),
        ([(dear, plenty)], "default"),
        ([(quote, 1), (dear, plenty)], "default"),  # 安い分だけでは足りない
        ([], AUTOMATED),  # 売れ残りの記録が無ければ、今までどおり島の値段で見る
    ):
        island.scratch[ELECTRONICS_LEFT] = left
        assert review(game, island, f) == chosen, left
    island.scratch[ELECTRONICS_LEFT] = [(dear, plenty)]
    monkeypatch.setitem(game.config.get("automation"), "pays_ask", False)
    assert review(game, island, f) == AUTOMATED


def test_the_review_never_starts_an_automation_that_cannot_pay(game, on, on_sale, monkeypatch):  # noqa: F811
    """人手の多い作り方がもっと大きな赤字でも、買える値段で赤字の自動化へは替えない（替えても、
    採算の上限より高い電子機器は買えずに止まる）。もう自動化している工場は、そのまま残る。"""
    island, f, profits = _by_hand(game, wage=1.2)
    quote = island.economy.prices[ELECTRONICS]
    dear = next(a for a in _asks(quote) if profits(a)[0] < 0)
    assert profits(quote)[0] > 0 > profits(dear)[0] > profits(dear)[1]
    island.scratch[ELECTRONICS_LEFT] = [(dear, 10**9)]
    assert review(game, island, f) == "default"
    monkeypatch.setitem(game.config.get("automation"), "pays_ask", False)
    assert review(game, island, f) == AUTOMATED
    monkeypatch.setitem(game.config.get("automation"), "pays_ask", True)
    fac.switch_recipe(game.defs, f, AUTOMATED, -100)
    assert review(game, island, f) == AUTOMATED
