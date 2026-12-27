"""要望B（品切れの伝わり方）の買い手の側（market.shortage_bids、既定で入）: 前のターンに supply で
買えなかった原料も、price のときと同じく指値を1ターンに値幅ずつ上げる（上限は input_limit）。

売り手の側（島の買えなかった量を、増やせる施設に分けて増産する）は、2026-12-02 の測りで崩れと長い
品切れが増えたので採らない。材木場 2 つの場面 `_two_camps` は、ほかの試験も使う。
"""

from __future__ import annotations

import copy

from hakoniwa_core import facilities as fac
from hakoniwa_core.economy.prices import subsidized_floor
from hakoniwa_core.modules import market as market_mod
from hakoniwa_core.state import MarketRecord
from hakoniwa_core.state.generate import generate_world
from tests.core.test_finance import context, island_of, run
from tests.core.test_finance import game as game  # noqa: F401  （試験の部品を使い回す）


def _two_camps(game, world):
    """同じ島に材木場を2つ（片方は写し）置き、木材の値段を採算条件の上にした場面。"""
    island = island_of(world, "mixed")
    f = next(f for f in island.facilities if f.kind == "lumber_camp")
    f.economy["wage"] = game.config.get("labor.initial_wage")
    ctx = context(game, world)
    full = fac.outputs_of(game.defs, f)["wood"]
    floor = subsidized_floor(
        island,
        game.defs,
        game.config,
        f,
        "wood",
        island.economy.prices,
        f.economy["wage"],
        0,
        ctx.turn,
    )
    island.economy.prices["wood"] = floor * 2 + 10
    other = copy.deepcopy(f)
    other.id = 9999
    island.facilities = [f, other]
    for camp in (f, other):
        camp.stock.clear()
    island.markets = [MarketRecord("wood", island.economy.prices["wood"], full, full * 2, full)]
    return island, ctx, f, other, full


def test_buyer_raises_bid_after_supply_shortage(game, monkeypatch):
    """supply で買えなかった原料も指値が上がる（切ではふだんの指値のまま）。"""
    world = generate_world(1, 3, game.config, game.defs)
    run(game, world, 10)
    base = island_of(world, "market")
    ctx = context(game, world)
    limits = {}
    for enabled in (False, True):
        island = copy.deepcopy(base)
        monkeypatch.setitem(game.config.raw["market"], "shortage_bids", enabled)
        f = next(f for f in island.facilities if f.kind == "thermal_power_plant")
        f.economy["short"] = {"coal": "supply"}
        f.stock.clear()
        usual, most = market_mod.Market._bid(ctx, f, "coal", island.economy.prices, 0)
        last = usual + max(1, (most - usual) // 2)
        f.economy[market_mod.BIDS] = {"turn": ctx.turn - 1, "limits": {"coal": last}}
        books: dict = {}
        market_mod.Market()._facility_orders(island, ctx, books, {})
        buys = [o.limit for o, p in books.get("coal", market_mod.Book()).buys if p.facility is f]
        assert len(buys) == 1
        limits[enabled] = (buys[0], usual, most)
    off_limit, usual, most = limits[False]
    on_limit = limits[True][0]
    assert off_limit == usual  # 切: supply では買い上がらない
    assert usual < on_limit <= most  # 入: 上がるが、採算の上限は超えない


def test_bids_side_is_on_by_default(game):
    """2026-12-04 に買い手の側（market.shortage_bids）を既定で入にした。"""
    assert game.config.get("market").get("shortage_bids") is True
