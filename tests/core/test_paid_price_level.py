"""初めの値段に掛ける物価の高さを、家計が払った代金で決める切り替え（FX-118。records.paid_level_turns、
W-426）: 直近のそのターン数に家計が払った代金 ÷ 同じ物を島の初めの値段で買う代金。海外の商人・外国の
船・物がないときの食料商人の値段と、値段のない新しい財に置く値段が使う。0 なら物価指数。"""

from __future__ import annotations

import copy
import json

import pytest

from hakoniwa_core.economy import stats
from hakoniwa_core.economy.prices import add_missing_prices, initial_prices
from hakoniwa_core.exploration import base_resources
from hakoniwa_core.state import EconomyState
from hakoniwa_core.trade import food_merchant, island_state, merchant, ships
from tests.core.test_finance import game as game  # noqa: F401  （試験の部品を使い回す）
from tests.core.test_finance import island_of, run
from tests.core.test_finance import warmed as warmed  # noqa: F401

GRAIN, CLOTHES = "grain", "clothing"
FIRST = {GRAIN: 100, CLOTHES: 100}  # 初めの値段


@pytest.fixture
def switch(game, monkeypatch):  # noqa: F811
    def put(turns: int) -> None:
        monkeypatch.setitem(game.config.raw["records"], "paid_level_turns", turns)

    return put


class Household:
    """穀物（いつも 100 を 800）と衣料だけを買う家計。month で 1 ターン進め、物価の高さを返す。
    衣料の price は売り手の値段、retail は家計の払う値段（書かなければ同じ）。"""

    def __init__(self, game):  # noqa: F811
        self.game = game
        self.economy = EconomyState()

    def month(self, price: int, amount: int, grain: int = 800, retail: int | None = None) -> float:
        economy, defs, config = self.economy, self.game.defs, self.game.config
        prices, bought = {GRAIN: 100, CLOTHES: price}, {GRAIN: grain, CLOTHES: amount}
        economy.prices = prices
        traded = {g: p for g, p in {**prices, CLOTHES: retail or price}.items() if bought[g]}
        stats.update_cpi(economy, defs, config, prices, bought, traded)
        if stats.paid_level_turns(config):
            stats.keep_spending(economy, defs, config, FIRST, bought)
        return stats.price_level(economy, config)


@pytest.fixture
def household(game):  # noqa: F811
    return Household(game)


def test_the_switch_is_off_by_default(game, warmed):  # noqa: F811
    """既定は切で、記録も残さない。物価の高さは物価指数 ÷ 100（指数のない島は 1）。"""
    assert game.config.get("records.paid_level_turns") == 0
    economy = island_of(warmed, "market").economy
    assert stats.SPENDING not in economy.ext
    assert stats.price_level(economy, game.config) == economy.cpi_history[-1] / 100
    assert stats.price_level(EconomyState(), game.config) == 1.0


def test_the_level_is_what_households_paid_over_the_first_prices(switch, household):
    """直近の 3 ターンに払った代金の合計 ÷ 同じ量を初めの値段で買う代金の合計。買わなかった財の値段
    は入らない。"""
    switch(3)
    assert household.month(100, 200) == 1.0
    assert household.month(300, 100) == (1000 + 800 + 300) / (1000 + 900)
    assert [household.month(900, 0) for _ in range(3)][-1] == 1.0  # 誰も買わない値札
    assert [household.month(300, 100) for _ in range(3)][-1] == (800 + 300) / 900
    assert len(household.economy.ext[stats.SPENDING]) == 3
    levels = [household.month(100, 200) for _ in range(3)]
    assert levels == sorted(levels, reverse=True)
    assert levels[-2] > levels[-1] == 1.0
    assert json.loads(json.dumps(household.economy.ext)) == household.economy.ext


def test_the_lower_of_retail_and_wholesale_counts(switch, household):
    """家計の払う値段と売り手の値段が違う月（計画経済の小売と卸。PL-60）は、安い方で数える。取引税で
    小売が高くなった分も、価格の補助で卸だけが高い分も、物価の高さを押し上げない。"""
    switch(3)
    assert household.month(100, 100) == 1.0
    assert household.month(100, 100, retail=900) == 1.0
    assert household.month(900, 100, retail=100) == 1.0
    assert household.month(200, 100, retail=300) == (900 + 900 + 1000) / (3 * 900)


def test_an_island_can_switch_on_later(switch, household):
    """途中から入にした島は、その次のターンから使う。それまでは物価指数。"""
    switch(0)
    index = [household.month(200, amount) for amount in (900, 100)][-1]
    assert index == household.economy.cpi_history[-1] / 100
    switch(3)
    assert stats.price_level(household.economy, household.game.config) == index
    assert household.month(200, 100) == (800 + 200) / 900


def test_months_without_purchases_are_not_counted(switch, household):
    """家計が何も買わなかったターンは数えず、それまでの物価の高さのまま。"""
    switch(3)
    assert household.month(100, 0, grain=0) == 1.0  # まだ記録がない
    level = household.month(200, 100)
    assert level == (800 + 200) / 900
    assert [household.month(900, 0, grain=0) for _ in range(4)] == [level] * 4


def test_prices_from_abroad_use_the_level(game, warmed, switch):  # noqa: F811
    """海外の商人の売り値と買い値、外国の船の値段、新しい財に置く値段は、初めの値段に物価の高さを
    掛けた値段。"""
    world = copy.deepcopy(warmed)
    island = island_of(world, "market")
    config, defs, turn = game.config, game.defs, world.turn + 1
    island_state(island)["merchant_from"] = turn
    first = initial_prices(defs, config, base_resources(island))
    island.economy.cpi_history[-1] = 500.0
    island.economy.ext[stats.SPENDING] = [[300, 100], [500, 300]]
    switch(3)
    assert stats.price_level(island.economy, config) == 2.0
    for offers, factor in (
        (merchant.offers, config.get("foreign_merchant.multiplier")),
        (merchant.bids, config.get("foreign_merchant.buy_multiplier")),
    ):
        prices = {g: price for g, _, price in offers(island, defs, config, turn)}
        assert prices and all(abs(p - first[g] * factor * 2) <= 1 for g, p in prices.items())
    ship = config.get("trade.ship_good")
    assert ships.abroad_price(island, defs, config) == first[ship] * 2
    del island.economy.prices["steel"]
    assert add_missing_prices(island, defs, config) == ["steel"]
    assert island.economy.prices["steel"] == first["steel"] * 2


def test_islands_run_with_the_switch_on(game, warmed, switch):  # noqa: F811
    """途中から入にした世界も、計画経済の島を含めて続く。物がないときの食料商人も同じ物価の高さを
    覚える。切に戻すと記録を消す。"""
    switch(3)
    world = copy.deepcopy(warmed)
    run(game, world, 1)
    levels = {i: stats.price_level(x.economy, game.config) for i, x in world.islands.items()}
    run(game, world, 1)
    for i, island in world.islands.items():
        economy = island.economy
        rows = economy.ext[stats.SPENDING]
        assert len(rows) == 2 and all(paid > 0 and first > 0 for paid, first in rows)
        assert 0.5 < levels[i] < 2 and levels[i] != economy.cpi_history[-2] / 100
        assert food_merchant.state_of(island)["seen"]["cpi"] == levels[i]
    switch(0)
    run(game, world, 1)
    assert all(stats.SPENDING not in x.economy.ext for x in world.islands.values())
