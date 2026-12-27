"""肥料に払える値段は、肥料なしで作るより得になる値段まで（MK-62、台帳 W-394。切り替え
market.fertilizer_gain_limit、2026-12-27 から既定で入）。

肥料ありの畑は、肥料が切れても肥料なしの収量になるだけで止まらない（FM-53）。切のときは、農場全体の
変動費の利益が 0 になる値段まで肥料を買い上げるので、化学品の値段が、増える収穫の値打ちの何倍にも
なっていた。
"""

from __future__ import annotations

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core.economy.prices import GAIN_LIMIT, input_limit, variable_profit
from hakoniwa_core.game import load_game
from hakoniwa_core.modules.market import Market
from hakoniwa_core.state import ACCOUNTING_SELF, ACCOUNTING_TREASURY
from tests.core.test_balance_round4 import _ctx_of, _farm_island
from tests.core.test_rules import add

GOOD = fac.FERTILIZER
WAGE = 100


@pytest.fixture(scope="module")
def game():
    return load_game()


@pytest.fixture
def farm(game):
    """肥料ありで穀物を作っている農場のある島。"""
    island, f = _farm_island(game)
    f.recipe = "fertilized"
    f.economy.pop(fac.FIELDS, None)
    f.economy.update({"wage": WAGE, "target": fac.FULL})
    island.economy.prices.update({"grain": 20_000, GOOD: 50_000})
    return island, f


@pytest.fixture
def switch(game, monkeypatch):
    def turn(on: bool) -> None:
        monkeypatch.setitem(game.config.get("market"), GAIN_LIMIT, on)

    return turn


def limit(game, island, f, good=GOOD):
    return input_limit(game.defs, game.config, f, good, island.economy.prices, WAGE, 0)


def profits(game, island, f, price):
    """肥料がこの値段のときの、肥料ありと肥料なしの変動費の利益。"""
    prices = {**island.economy.prices, GOOD: price}
    return [
        variable_profit(game.defs, game.config, g, prices, WAGE, 0)
        for g in (fac.supplied(f), fac.unfertilized(f))
    ]


def test_switch_is_on_by_default(game):
    assert game.config.get("market")[GAIN_LIMIT] is True


@pytest.mark.parametrize("recipe", ["fertilized", "cotton_fertilized", "fertilized_modern"])
def test_the_limit_is_where_fertilizer_stops_paying(game, farm, switch, recipe):
    """上限の値段で、肥料ありと肥料なしの利益が同じになる。切の上限より低い。近代化した畑の肥料なし
    は、機械化した畑の肥料なし。"""
    island, f = farm
    f.recipe = recipe
    f.ext[fac.GRADE] = game.defs.facilities["farm"]["recipes"][recipe].get("grade", 0)
    f.economy[fac.MACHINES] = fac.FULL
    island.economy.prices.update({"cotton": 40_000, "fuel": 20_000})
    switch(False)
    whole = limit(game, island, f)
    switch(True)
    most = limit(game, island, f)
    assert 0 < most < whole
    with_it, without = profits(game, island, f, most)
    assert without > 0
    assert with_it == pytest.approx(without, rel=0.001)
    # 切の上限では、農場全体の利益が 0 になる
    assert profits(game, island, f, whole)[0] == pytest.approx(0, abs=without * 0.001)


def test_a_field_that_loses_without_fertilizer_pays_up_to_zero_profit(game, farm, switch):
    """肥料なしで作ると損な畑は、肥料がなければ作らないので、切と同じ上限（肥料ありの利益が 0）。"""
    island, f = farm
    plain = game.defs.facilities["farm"]["recipes"]["default"]["outputs"]["grain"]
    wages = fac.labor_cost(game.defs, game.config, "farm", WAGE, f)
    # 肥料なしの売上が賃金の 95% になる値段（肥料ありなら賃金を上回る）
    island.economy.prices["grain"] = wages * 1000 * 95 // 100 // plain
    assert profits(game, island, f, 0)[1] < 0 < profits(game, island, f, 0)[0]
    found = []
    for on in (False, True):
        switch(on)
        found.append(limit(game, island, f))
    assert found[0] == found[1] > 0


def test_the_limit_does_not_depend_on_what_is_on_hand(game, farm, switch):
    island, f = farm
    switch(True)
    full = limit(game, island, f)
    for share in (0, fac.FULL // 2):
        f.economy[fac.FERTILIZER_SHARE] = share
        assert limit(game, island, f) == full


def test_who_must_have_chemicals_is_not_affected(game, farm, switch):
    """化学品が切れると止まる工場は、切でも入でも、利益が 0 になる値段まで払える。"""
    island, _ = farm
    mill = add(island, "consumer_goods_factory", 7, 7, recipe="chemicals")
    island.economy.prices["consumer_goods"] = 200_000
    found = []
    for on in (False, True):
        switch(on)
        found.append(limit(game, island, mill))
    assert found[0] == found[1] > 0


def test_bids(game, farm, switch):
    """独立採算の農場は、ふだんの指値も上限まで。国庫直轄の農場は、ふだんは今の値段で買い、買い負けた
    ときの買い上がりだけが上限まで。"""
    island, f = farm
    ctx, prices = _ctx_of(game, island), island.economy.prices
    switch(True)
    most = limit(game, island, f)
    prices[GOOD] = 2 * most  # 値打ちより高い
    f.accounting = ACCOUNTING_SELF
    assert Market._bid(ctx, f, GOOD, prices, 0) == (most, most)
    f.accounting = ACCOUNTING_TREASURY
    assert Market._bid(ctx, f, GOOD, prices, 0) == (2 * most, most)
