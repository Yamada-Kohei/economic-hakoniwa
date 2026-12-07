"""W-290: 片側の注文だけでは約定しない月も、指値を市場の値段に残す。"""

from __future__ import annotations

import pytest

from hakoniwa_core import ledger
from hakoniwa_core.economy import Payer
from hakoniwa_core.market import auction
from hakoniwa_core.modules.market import FACILITY, HOUSEHOLD, Book, Market, Party
from hakoniwa_core.state.model import PRICE_CARRY, PRICE_QUOTE
from tests.core.test_recession_round1 import context
from tests.core.test_rules import game as game  # noqa: F401  （試験の部品を使い回す）
from tests.core.test_rules import make_island, with_economy

GOOD = "consumer_goods"


def _record(game, island, book):
    reference = island.economy.prices[GOOD]
    result = auction.clear([o for o, _ in book.buys], [o for o, _ in book.sells], reference)
    island.markets = []
    Market._record(island, context(game), {GOOD: book}, {GOOD: result}, {})
    return island.markets[0]


@pytest.mark.parametrize(
    ("side", "limits", "expected"),
    [
        ("buys", (960, 1050), 1050),
        ("buys", (1050, 1200), 1100),
        ("sells", (1040, 960), 960),
        ("sells", (960, 800), 900),
    ],
)
@pytest.mark.parametrize("enabled", [False, True])
def test_only_one_side_uses_the_best_limit_within_the_band(
    game, monkeypatch, side, limits, expected, enabled
):
    monkeypatch.setitem(game.config.raw["market"], "one_sided_quote", enabled)
    monkeypatch.setattr(Market, "_supply_floors", lambda *_: [2000])
    island = make_island(game)
    island.regime["economy"] = "market"
    island.economy.prices[GOOD] = 1000
    party = Party(HOUSEHOLD, "hh:general", Payer("hh:general"))
    book = Book(**{side: [(auction.Order(100, limit), party) for limit in limits]})
    record = _record(game, island, book)
    assert record.volume == 0
    if enabled:
        assert record.kind == PRICE_QUOTE
        assert record.price == island.economy.prices[GOOD] == expected
    else:
        assert record.kind == PRICE_CARRY
        assert record.price == 1000
        assert island.economy.prices[GOOD] == (1100 if side == "buys" else 1000)


@pytest.mark.parametrize(
    "case", ["planned", "cap", "floor", "treasury", "clearance", "expiring", "no_limit"]
)
def test_one_sided_quotation_leaves_controlled_and_special_sales_alone(game, monkeypatch, case):
    monkeypatch.setitem(game.config.raw["market"], "one_sided_quote", True)
    island = make_island(game)
    island.regime["economy"] = "planned" if case == "planned" else "mixed"
    with_economy(game, island)
    island.economy.prices[GOOD] = 1000
    if case == "cap":
        island.policy.price_cap[GOOD] = 1200
    if case == "floor":
        island.policy.price_floor[GOOD] = 800
    payer = Payer(ledger.GOV if case == "treasury" else "fac:1")
    seller = Party(
        FACILITY, "fac:1", payer, clearance=case == "clearance", expiring=case == "expiring"
    )
    book = Book(sells=[(auction.Order(100, None if case == "no_limit" else 940), seller)])
    record = _record(game, island, book)
    assert record.kind == PRICE_CARRY
    assert record.price == island.economy.prices[GOOD] == 1000


@pytest.mark.parametrize(
    ("floors", "entering", "expected"),
    [
        ([], None, 1000),  # 作る施設も参入も輸入もない財は、買いの指値だけでは上がらない
        ([900], None, 1100),  # 作れる施設がいれば（原料待ちなどで作っていなくても）止めない
        ([2000], None, 1100),  # 今の値段では作れない施設は、作れる値段へ上がる
        ([], 1500, 1100),  # 参入に見合う値段が今より上なら上がる
    ],
)
@pytest.mark.parametrize("enabled", [False, True])
def test_bid_only_quote_rises_only_toward_a_supplier(
    game, monkeypatch, floors, entering, expected, enabled
):
    """W-330: 売りのない月の買いの指値だけの気配は、売り手の候補が 1 つもなければ値段を上げない。"""
    from hakoniwa_core.modules import firms

    monkeypatch.setitem(game.config.raw["market"], "one_sided_quote", True)
    monkeypatch.setitem(game.config.raw["market"], "quote_rise_needs_supplier", enabled)
    monkeypatch.setattr(Market, "_supply_floors", lambda *_: list(floors))
    monkeypatch.setattr(firms, "entry_price", lambda *_: entering)
    island = make_island(game)
    island.regime["economy"] = "market"
    island.economy.prices[GOOD] = 1000
    party = Party(FACILITY, "fac:1", Payer("fac:1"))
    book = Book(buys=[(auction.Order(100, 1100), party)])
    record = _record(game, island, book)
    assert record.volume == 0
    want = expected if enabled else 1100
    assert record.price == island.economy.prices[GOOD] == want
    assert record.kind == (PRICE_QUOTE if want != 1000 else PRICE_CARRY)


@pytest.mark.parametrize(
    ("supply", "floor", "enabled", "expected"),
    [
        (0, 0, False, 1100),  # 切: いつも値幅の上端
        (0, 0, True, 1000),  # 島にも圏にも売りが無い船は、今の値段で買いに出る
        (5, 0, True, 1100),  # 前の月に島に売りがあれば値幅の上端
        (0, 1500, True, 1100),  # 圏に売りがあれば（輸入が引き合う値段がある）値幅の上端
    ],
)
def test_ship_bid_stays_at_the_price_when_nobody_sells(
    game, monkeypatch, supply, floor, enabled, expected
):
    """W-330 の 3 回目: 誰も売っていない船を値幅の上端で買いに出ない
    （market.ship_bid_needs_seller）。"""
    from types import SimpleNamespace

    from hakoniwa_core.state import MarketRecord
    from hakoniwa_core.trade import traders

    ship = game.config.get("trade.ship_good")
    monkeypatch.setitem(game.config.raw["market"], "ship_bid_needs_seller", enabled)
    monkeypatch.setattr(
        traders,
        "prospects",
        lambda *_a, **_k: {ship: SimpleNamespace(import_floor=floor)},
    )
    island = make_island(game)
    island.economy.prices[ship] = 1000
    island.markets = [MarketRecord(ship, 1000, 0, 100, supply)]
    from hakoniwa_core.units import BASIS

    width = BASIS // 10  # 値幅 10%
    assert Market._ship_limit(island, context(game), ship, width) == expected


@pytest.mark.parametrize(
    ("owner", "enabled", "floors", "expected"),
    [
        ("state", False, [], 1100),  # 切: 国営の施設の買いも気配に数える
        ("state", True, [900], 1100),  # 候補の 3 倍より安いうちは上げる（売り手を呼ぶ）
        ("state", True, [300], 1000),  # どの候補の 3 倍よりも高くなったら上げない
        ("state", True, [], 1000),  # 売り手の候補がないなら上げない
        ("private", True, [], 1100),  # 民営の施設の買いは今までどおり
    ],
)
def test_bid_only_quote_caps_state_firms(game, monkeypatch, owner, enabled, floors, expected):
    """W-333: 買いだけの月の気配を国営の独立採算の施設の買いだけが上げたときは、売り手の候補が
    いて、前の値段が一番高い候補の値段の market.state_quote_candidate_ratio 倍より安いときだけ
    上げる（market.quote_without_state_firms）。政府の出資で足りない分を埋めてもらえる買い手が、
    売り手の出てこない財を値幅の上端で買い続けて値段を毎月 1 割ずつ上げない。"""
    from hakoniwa_core.modules import firms
    from hakoniwa_core.state.model import Facility

    monkeypatch.setitem(game.config.raw["market"], "one_sided_quote", True)
    monkeypatch.setitem(game.config.raw["market"], "quote_without_state_firms", enabled)
    monkeypatch.setitem(game.config.raw["market"], "state_quote_candidate_ratio", 3)
    monkeypatch.setattr(Market, "_supply_floors", lambda *_: list(floors))
    monkeypatch.setattr(firms, "entry_price", lambda *_: None)
    island = make_island(game)
    island.regime["economy"] = "mixed"
    island.economy.prices[GOOD] = 1000
    f = Facility(id=1, kind="steel_mill", x=0, y=0, owner=owner, accounting="self_supporting")
    party = Party(FACILITY, "fac:1", Payer("fac:1"), facility=f)
    book = Book(buys=[(auction.Order(100, 1100), party)])
    record = _record(game, island, book)
    assert record.volume == 0
    assert record.price == island.economy.prices[GOOD] == expected
    assert record.kind == (PRICE_QUOTE if expected > 1000 else PRICE_CARRY)


def test_capped_state_quote_keeps_a_private_bid(game, monkeypatch):
    """国営の施設の買いの上げを止めても、民営の買いの指値が前の値段より高ければそこまで上げる。"""
    from hakoniwa_core.modules import firms
    from hakoniwa_core.state.model import Facility

    monkeypatch.setitem(game.config.raw["market"], "one_sided_quote", True)
    monkeypatch.setitem(game.config.raw["market"], "quote_without_state_firms", True)
    monkeypatch.setattr(Market, "_supply_floors", lambda *_: [])
    monkeypatch.setattr(firms, "entry_price", lambda *_: None)
    island = make_island(game)
    island.regime["economy"] = "mixed"
    island.economy.prices[GOOD] = 1000
    state = Facility(id=1, kind="steel_mill", x=0, y=0, owner="state", accounting="self_supporting")
    private = Facility(id=2, kind="steel_mill", x=1, y=0, owner="private")
    book = Book(
        buys=[
            (auction.Order(100, 1100), Party(FACILITY, "fac:1", Payer("fac:1"), facility=state)),
            (auction.Order(100, 1040), Party(FACILITY, "fac:2", Payer("fac:2"), facility=private)),
        ]
    )
    record = _record(game, island, book)
    assert record.price == island.economy.prices[GOOD] == 1040
    assert record.kind == PRICE_QUOTE
