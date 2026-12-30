"""PL-65（台帳 W-444）: 計画経済の島でも、家計が売りに出た量の取り分で止まって頼まなかった好みの
食料を、行列と買えなかった量に数える切り替え（planning.food_queue）。

切のときは、肉や加工食品が 1 つも売りに出ない月は行列に出るのに、ほしい量の 1 割だけ売りに出た月は、
家計が取り分までしか頼まないので「足りている」と記録された。国営の商社は輸入を増やさず、生産目標も
上がらなかった。"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core import stock
from hakoniwa_core.economy import plan as planning
from hakoniwa_core.economy import retail
from hakoniwa_core.modules.market import (
    FOOD_UNPLACED_LIMIT,
    FOOD_UNPLACED_SPARE,
    HOUSEHOLD,
    UNPLACED,
    Market,
)
from hakoniwa_core.modules.population import FED, HUNGER
from hakoniwa_core.trade import traders
from hakoniwa_core.units import QUANTITY_SCALE
from tests.core.test_finance import context, island_of, run
from tests.core.test_finance import game as game  # noqa: F401
from tests.core.test_finance import warmed as warmed  # noqa: F401

Q = QUANTITY_SCALE
PLENTY = {"grain": 10**12, "fish": 10**12, "meat": 10**12, "food": 10**12}


@pytest.fixture
def switch(game, monkeypatch):  # noqa: F811
    """planning.food_queue（と market.food_unmet_signal）を替える。"""

    def change(queue: bool, signal: bool = True) -> None:
        monkeypatch.setitem(game.config.get("planning"), "food_queue", queue)
        monkeypatch.setitem(game.config.get("market"), "food_unmet_signal", signal)

    return change


def _orders(game, world, economy, offered):  # noqa: F811
    """economy の島で、売りに出た量が offered の月の家計の注文を出し、（家計の注文, 島）を返す。"""
    island = copy.deepcopy(island_of(world, economy))
    for state in island.economy.households.values():
        state[FED] = 1000
        state[HUNGER] = 0.0
    island.scratch.clear()
    island.scratch["freight_household"] = 0
    retail.prepare(island, game.config)
    books: dict = {}
    Market()._household_orders(island, context(game, world, "market"), books, 0, offered)
    placed = {
        good: sorted((o.quantity, o.limit) for o, p in book.buys if p.kind == HOUSEHOLD)
        for good, book in books.items()
    }
    return placed, island


@pytest.mark.parametrize("good", ["food", "meat"])
def test_wants_do_not_drop_when_a_little_is_on_sale(game, warmed, switch, good):  # noqa: F811
    """1 つも売りに出ない月に行列へ書く「買いたい量」と、少しだけ売りに出た月の「頼んだ量と、
    取り分で止まった量の和」が同じになる。切のときは、頼んだ量しか残らない。家計の注文は切でも
    入でも同じ。"""
    switch(True)
    _, none = _orders(game, warmed, "planned", {**PLENTY, good: 0})
    want = none.scratch[planning.DESIRE][good]
    little = {**PLENTY, good: want // 10}
    placed, island = _orders(game, warmed, "planned", little)
    ordered = sum(q for q, _ in placed[good])
    assert 0 < ordered <= want // 10
    held = island.scratch[UNPLACED][good]
    assert ordered + held == pytest.approx(want, rel=0.01)
    assert island.stats[f"market.{good}.food_unmet"] == held
    # 公定価格は売り切れでは動かないので、値上げの上限と売り切れの見なしの控えは残さない
    assert good not in island.scratch.get(FOOD_UNPLACED_LIMIT, {})
    assert good not in island.scratch.get(FOOD_UNPLACED_SPARE, {})
    switch(False)
    placed_off, off = _orders(game, warmed, "planned", little)
    assert placed_off == placed
    assert good not in off.scratch.get(UNPLACED, {})


def test_enough_on_sale_is_not_a_queue(game, warmed, switch):  # noqa: F811
    """たっぷり売りに出ていれば、入でも買えなかった食料は無い。"""
    switch(True)
    _, island = _orders(game, warmed, "planned", PLENTY)
    assert not set(island.scratch.get(UNPLACED, {})) & set(PLENTY)


def test_the_switch_needs_the_market_signal(game, warmed, switch):  # noqa: F811
    """MK-54（market.food_unmet_signal）が切なら、planning.food_queue だけでは何も数えない。"""
    switch(True, signal=False)
    _, island = _orders(game, warmed, "planned", {**PLENTY, "food": Q})
    assert "food" not in island.scratch.get(UNPLACED, {})


def test_market_economies_do_not_change(game, warmed, switch):  # noqa: F811
    """市場経済の島の注文と買えなかった量は、この切り替えで変わらない。"""
    seen = []
    for queue in (False, True):
        switch(queue)
        placed, island = _orders(game, warmed, "market", {**PLENTY, "food": Q})
        keys = (UNPLACED, FOOD_UNPLACED_LIMIT, FOOD_UNPLACED_SPARE)
        seen.append((placed, {k: island.scratch.get(k) for k in keys}))
    assert seen[0] == seen[1]
    assert seen[0][1][UNPLACED]["food"] > 0


@pytest.mark.parametrize("queue", [False, True])
def test_a_short_month_reaches_the_queue_and_the_state_traders(
    game,  # noqa: F811
    warmed,  # noqa: F811
    switch,
    monkeypatch,
    queue,
):
    """肉がほしい量の 1 割だけ売りに出た月: 入なら行列・市場の記録の買えなかった量・国営の商社の
    輸入の目あて・需要の履歴に出る。切なら、どこにも出ず、生産目標は下がる。"""
    switch(queue)
    world = copy.deepcopy(warmed)
    island = island_of(world, "planned")
    usual = next(r for r in island.markets if r.good == "meat").demand
    before = planning.state_of(island)["goals"]["meat"]
    whole = Market.run_island

    def short(self, target, ctx):
        left = usual // 10
        if target.id == island.id:
            for held in (*(f.stock for f in target.facilities), target.warehouse):
                have = stock.total(held, "meat")
                keep = min(left, have)
                stock.take(held, "meat", have - keep)
                left -= keep
        whole(self, target, ctx)

    monkeypatch.setattr(Market, "run_island", short)
    run(game, world, 1)
    record = next(r for r in island.markets if r.good == "meat")
    state = planning.state_of(island)
    assert 0 < record.volume <= usual // 10 + 1
    if queue:
        assert record.unmet > usual // 2
        assert state["queues"]["meat"] > 0.5
        assert traders.home_unmet(island, game.config, record) > usual // 2
        assert state["demand"]["meat"][-1] == pytest.approx(usual, rel=0.2)
    else:  # 前の形: 9 割足りないのに、足りていると記録される
        assert record.unmet == 0
        assert "meat" not in state["queues"]
        assert traders.home_unmet(island, game.config, record) == 0
        assert state["goals"]["meat"] < before
