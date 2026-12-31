"""W-470（MK-69）: 売り手のいない財の値段の上げ探りを、安い指値の買い注文で止めない。

島に 1 軒だけの漁港が閉じた後、食品工場の安い買い注文だけが板に残り、その指値が毎月の値段になって、
家計が買いたがっていても値段が上がらず、新しい漁港の見込みが何年も赤字のままだった。"""

from __future__ import annotations

import pytest

from hakoniwa_core.economy import Payer
from hakoniwa_core.market import auction
from hakoniwa_core.modules import firms
from hakoniwa_core.modules.firms import ABSENT, EntryExit, average_prices
from hakoniwa_core.modules.market import FACILITY, WANTED, Book, Market, Party
from hakoniwa_core.state import MarketRecord
from hakoniwa_core.state.model import PRICE_CARRY, PRICE_QUOTE, Facility
from tests.core.test_recession_round1 import context
from tests.core.test_rules import game as game  # noqa: F401  （試験の部品を使い回す）
from tests.core.test_rules import make_island, with_economy

GOOD = "fish"


def _month(game, island, limit, wanted, owner="private"):
    """食品工場の指値 limit の買いが 1 つと、売りに出れば買いたい量 wanted だけがある月。"""
    f = Facility(id=1, kind="food_factory", x=0, y=0, owner=owner, accounting="self_supporting")
    party = Party(FACILITY, "fac:1", Payer("fac:1"), facility=f)
    book = Book(buys=[(auction.Order(100, limit), party)])
    result = auction.clear([o for o, _ in book.buys], [], island.economy.prices[GOOD])
    if wanted:
        island.scratch[WANTED] = {GOOD: wanted}
    island.markets = []
    Market._record(island, context(game), {GOOD: book}, {GOOD: result}, {})
    island.scratch.clear()
    return island.markets[0]


@pytest.fixture
def island(game, monkeypatch):
    monkeypatch.setitem(game.config.raw["market"], "one_sided_quote", True)
    monkeypatch.setattr(Market, "_supply_floors", lambda *_: [])
    island = make_island(game)
    island.regime["economy"] = "market"
    island.economy.prices[GOOD] = 1000
    return island


@pytest.mark.parametrize(
    ("enabled", "wanted", "limit", "entry", "expected", "kind"),
    [
        (False, 500, 950, 2000, 950, PRICE_QUOTE),  # 切: 工場の指値が値段になり、上がらない
        (True, 500, 950, 2000, 1100, PRICE_CARRY),  # 入: 作り手が来る値段へ値幅 1 つ分上がる
        (True, 0, 950, 2000, 950, PRICE_QUOTE),  # ほかに買いたい人がいなければ今までどおり
        (True, 500, 950, None, 1000, PRICE_CARRY),  # 来る作り手がいなければ上げないが、下げもしない
        (True, 500, 950, 900, 1000, PRICE_CARRY),  # 見合う値段の 1 割増し（990）より高ければ止まる
        (True, 500, 950, 950, 1100, PRICE_CARRY),  # 見合う値段より高くても、1 割増しまでは上げる
        (True, 500, 1050, 2000, 1100, PRICE_QUOTE),  # 気配が上げた月も、合わせて値幅 1 つ分まで
        (True, 500, 1050, None, 1050, PRICE_QUOTE),  # 気配の上げは今までどおり
    ],
)
def test_low_bid_does_not_stop_the_search_for_a_maker(
    game, monkeypatch, island, enabled, wanted, limit, entry, expected, kind
):
    monkeypatch.setitem(game.config.raw["market"], "search_past_bids", enabled)
    monkeypatch.setattr(firms, "entry_price", lambda *_: entry)
    record = _month(game, island, limit, wanted)
    assert record.volume == 0
    assert island.economy.prices[GOOD] == expected
    assert record.kind == kind


def test_price_climbs_month_by_month_until_a_maker_pays(game, monkeypatch, island):
    """工場の指値が毎月付いても、値段は作り手が来る値段まで上がり、そこで止まる。"""
    monkeypatch.setitem(game.config.raw["market"], "search_past_bids", True)
    monkeypatch.setattr(firms, "entry_price", lambda *_: 1200)
    seen = []
    for _ in range(6):
        _month(game, island, 950, 500)
        seen.append(island.economy.prices[GOOD])
    assert seen == [1100, 1210, 1331, 1331, 1331, 1331]  # 1200 の 1 割増しの 1320 を超えて止まる


def test_state_bids_still_stop_without_a_seller_to_come(game, monkeypatch, island):
    """国営の施設の買いだけで値段が上がり続けない決まり（W-333）は、そのまま効く。"""
    monkeypatch.setitem(game.config.raw["market"], "search_past_bids", True)
    monkeypatch.setitem(game.config.raw["market"], "quote_without_state_firms", True)
    monkeypatch.setattr(firms, "entry_price", lambda *_: None)
    _month(game, island, 1100, 500, owner="state")
    assert island.economy.prices[GOOD] == 1000


@pytest.mark.parametrize("enabled", [False, True])
def test_the_ceiling_of_state_bids_is_unchanged(game, monkeypatch, island, enabled):
    """国営の施設の買いが上げてよい所（一番高い候補の値段の 3 倍）は、1 割増しで数えない。"""
    monkeypatch.setitem(game.config.raw["market"], "search_past_bids", enabled)
    monkeypatch.setitem(game.config.raw["market"], "quote_without_state_firms", True)
    monkeypatch.setattr(firms, "entry_price", lambda *_: 400)
    island.economy.prices[GOOD] = 1210  # 400 の 3 倍と、440 の 3 倍の間
    _month(game, island, 5000, 500, owner="state")
    assert island.economy.prices[GOOD] == 1210


@pytest.mark.parametrize(("cap", "expected"), [(0, 1100), (3000, 1000)])
def test_prices_the_state_controls_are_left_as_before(game, monkeypatch, island, cap, expected):
    """国が上限を決めた財は、入でも、参入に見合う値段ちょうど（950）で探り終わる。"""
    monkeypatch.setitem(game.config.raw["market"], "search_past_bids", True)
    monkeypatch.setattr(firms, "entry_price", lambda *_: 950)
    island.regime["economy"] = "mixed"
    if cap:
        island.policy.price_cap[GOOD] = cap
    _month(game, island, 950, 500)
    assert island.economy.prices[GOOD] == expected


@pytest.mark.parametrize(("cap", "seen"), [(0, [GOOD]), (3000, [])])
def test_controlled_goods_keep_the_usual_average(game, monkeypatch, island, cap, seen):
    monkeypatch.setitem(game.config.raw["market"], "search_past_bids", True)
    island.regime["economy"] = "mixed"
    if cap:
        island.policy.price_cap[GOOD] = cap
    for _ in range(3):
        island.markets = [MarketRecord(GOOD, 1000, 0, 500, 0)]
        EntryExit._record_shortages(island, context(game))
    assert island.economy.finance[ABSENT] == seen


@pytest.mark.parametrize("enabled", [False, True])
def test_goods_nobody_offers_are_seen_at_the_price_of_today(game, monkeypatch, enabled):
    """3 か月続けて売りに出なかった財は、前の売り手がいた頃の値段との平均でなく今の値段で見る。"""
    monkeypatch.setitem(game.config.raw["market"], "search_past_bids", enabled)
    island = make_island(game)
    with_economy(game, island)
    ctx = context(game)
    turns = game.config.get("firms.price_turns")
    history = [1000, 1000, 1000, 1100, 1210, 1331]

    def month(supply):
        island.markets = [MarketRecord(GOOD, 1331, 0, 500, supply)]
        EntryExit._record_shortages(island, ctx)
        island.economy.prices[GOOD] = history[-1]
        island.economy.price_history[GOOD] = list(history)
        return average_prices(island, turns)[GOOD]

    mean = sum(history) // len(history)
    assert month(200) == mean  # 売りに出ていた月
    assert [month(0), month(0)] == [mean, mean]  # 売りが無くなって 2 か月まで
    assert month(0) == (1331 if enabled else mean)  # 3 か月目から
    assert (ABSENT in island.economy.finance) == enabled
    assert month(200) == mean  # また売りに出たら、いつもの平均に戻る
    monkeypatch.setitem(game.config.raw["market"], "search_past_bids", False)
    month(0)
    assert ABSENT not in island.economy.finance  # 切に戻せば、印も残らない
