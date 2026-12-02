"""W-200: 品切れの財の値段の探りで、島の商社が輸入しようとしてどれも注文を出せなかった財は、
輸入が引き合う値段で上げ止めない（market.import_floor_needs_order）。"""

from __future__ import annotations

import pytest

from hakoniwa_core.market import auction
from hakoniwa_core.modules import firms
from hakoniwa_core.modules.market import Market
from hakoniwa_core.state import WorldState
from hakoniwa_core.trade import traders
from hakoniwa_core.units import to_basis
from tests.core.test_finance import context
from tests.core.test_finance import game as game  # noqa: F401  （試験の部品を使い回す）
from tests.core.test_rules import add, home, make_island, with_economy

GOOD = "meat"
TURN = 10


def _setup(game, monkeypatch, enabled, record, entering=1500):
    """肉を作る施設がなく、商社が 1 つの島。輸入が引き合う値段は今の値段より安く、新しい牧場が
    参入に見合う値段（entering）は今の値段より高い。"""
    island = make_island(game)
    home(game, island, 9, 9, 4000)
    with_economy(game, island)
    trader = add(island, "trading", 4, 4)
    item = traders.entry(trader, GOOD)
    item["dir"] = traders.IMPORT
    if record is not None:
        item[traders.IMPORT_TRY] = record
    # 市場の段のターンが TURN（context は世界のターンの次のターンを進める）
    ctx = context(game, WorldState(turn=TURN - 1, seed=1, islands={island.id: island}), "test")
    assert ctx.turn == TURN
    prices = island.economy.prices
    prices[GOOD] = 1000
    seen = traders.Prospect(GOOD)
    seen.import_floor = 800  # 輸入なら今の値段より安く入る見込み
    monkeypatch.setattr(traders, "traders_of", lambda *_a, **_k: [trader])
    monkeypatch.setattr(traders, "prospects", lambda *_a, **_k: {GOOD: seen})
    monkeypatch.setattr(Market, "_supply_floors", staticmethod(lambda *_a, **_k: []))
    monkeypatch.setattr(firms, "entry_price", lambda *_a, **_k: entering)
    monkeypatch.setitem(game.config.get("market"), "import_floor_needs_order", enabled)
    island.scratch["wanted"] = {GOOD: 5000}
    return island, ctx


def _raised(game):
    return auction.band(1000, to_basis(game.config.get("market.band")))[1]


@pytest.mark.parametrize(
    ("enabled", "record", "rises"),
    [
        (False, [TURN - 1, 0], False),  # 切: 前のとおり、輸入の値段で上げ止まる
        (True, [TURN - 1, 0], True),  # 入: 注文を出せなかったので輸入は来ない → 上がる
        (True, [TURN - 1, 5000], False),  # 入: 注文を出せた島は前のとおり（副作用なし）
        (True, [TURN - 2, 0], False),  # 入: 前のターンに輸入しようとしていなければ前のとおり
        (True, None, False),  # 入: 輸入しようとした記録がなければ前のとおり
    ],
)
def test_import_floor_counts_only_when_traders_could_order(
    game, monkeypatch, enabled, record, rises
):
    island, ctx = _setup(game, monkeypatch, enabled, record)
    Market._record(island, ctx, {}, {}, {})
    assert island.economy.prices[GOOD] == (_raised(game) if rises else 1000)


def test_no_other_candidate_keeps_the_price(game, monkeypatch):
    """輸入を外すと作り始める候補がなくなる財は、前のとおり上がり続けない（誰も作れない）。"""
    island, ctx = _setup(game, monkeypatch, True, [TURN - 1, 0], entering=None)
    Market._record(island, ctx, {}, {}, {})
    assert island.economy.prices[GOOD] == 1000


def test_import_floor_above_the_price_still_lifts_it(game, monkeypatch):
    """輸入が引き合う値段が今の値段以上なら、注文を出せなかった島でも上げは止まらない（候補が
    なくなって上がらなくなることはない）。"""
    island, ctx = _setup(game, monkeypatch, True, [TURN - 1, 0])
    island.economy.prices[GOOD] = 700
    Market._record(island, ctx, {}, {}, {})
    assert (
        island.economy.prices[GOOD]
        == auction.band(700, to_basis(game.config.get("market.band")))[1]
    )


def test_import_blocked_needs_every_trader_to_fail(game, monkeypatch):
    """商社が 2 つで、片方が注文を出せていれば輸入は来るので、止められていると見ない。"""
    island = make_island(game)
    with_economy(game, island)
    a = add(island, "trading", 4, 4)
    b = add(island, "trading", 5, 5)
    for f, qty in ((a, 0), (b, 300)):
        item = traders.entry(f, GOOD)
        item["dir"] = traders.IMPORT
        item[traders.IMPORT_TRY] = [TURN - 1, qty]
    monkeypatch.setattr(traders, "traders_of", lambda *_a, **_k: [a, b])
    assert not traders.import_blocked(island, game.config, GOOD, TURN)
    traders.goods_of(b)[GOOD][traders.IMPORT_TRY] = [TURN - 1, 0]
    assert traders.import_blocked(island, game.config, GOOD, TURN)
