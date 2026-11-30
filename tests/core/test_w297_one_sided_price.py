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
    monkeypatch.setitem(game.config.raw["market"], "ask_to_variable_cost", enabled)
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
    monkeypatch.setitem(game.config.raw["market"], "ask_to_variable_cost", True)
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
