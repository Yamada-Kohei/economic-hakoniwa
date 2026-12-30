"""国が決めた値段で GDP と国庫の備えがふくらまないこと（UI-136・FS-33、台帳 W-460）。

- planning.gdp_at_cost: 在庫の増減と、国と国営の施設どうしの売り買いを、国の決めた値段（計画経済の
  公定価格、混合経済の値段の下限）と原価の安い方で GDP に数える
- bonds.inside_once: 国庫が国庫直営の施設に払った分（国庫から出ていかない）は、国庫に残す額に、
  次のターンの初めに取り置く分だけ数える
"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core import ledger
from hakoniwa_core.economy import CONSTRUCTION, Payer, books, funds
from hakoniwa_core.economy import plan as planning
from hakoniwa_core.modules.bonds import Bonds
from hakoniwa_core.state import Facility, IslandState
from hakoniwa_core.state.generate import generate_world
from tests.core.test_finance import context
from tests.core.test_trade import run

GOOD = "consumer_goods"


@pytest.fixture(scope="module")
def game():
    from hakoniwa_core.game import load_game

    return load_game()


@pytest.fixture(scope="module")
def base(game):
    """標準の計画で 24 ターン回した 6 島（市場・混合・計画経済が 2 つずつ）。試験ごとに写す。"""
    world = generate_world(1, 6, game.config, game.defs)
    run(game, world, 24)
    return world


@pytest.fixture
def switch(game, monkeypatch):
    def turn_on(section: str, key: str, value: float = True) -> None:
        monkeypatch.setitem(game.config.raw[section], key, value)

    return turn_on


def island_of(world, economy):
    return next(i for i in world.islands.values() if i.regime["economy"] == economy)


def gdp_with_price(game, base, times: int) -> dict[str, float]:
    """計画経済の島の消費財の公定価格を times 倍にして 1 ターン回した、GDP の統計。"""
    world = copy.deepcopy(base)
    island = island_of(world, "planned")
    state = planning.state_of(island)
    price = state["prices"][GOOD] * times
    state["prices"][GOOD] = state.setdefault("manual", {})[GOOD] = price
    game.engine.run_turn(world)
    return {k: v for k, v in island.stats.items() if k.startswith("gdp")}


def test_raising_an_official_price_does_not_lift_gdp(game, base, switch):
    assert game.config.get("planning.gdp_at_cost") is True  # 既定は入
    switch("planning", "gdp_at_cost", False)
    before = gdp_with_price(game, base, 20)["gdp"] / gdp_with_price(game, base, 1)["gdp"]
    switch("planning", "gdp_at_cost")
    usual, raised = gdp_with_price(game, base, 1), gdp_with_price(game, base, 20)
    assert before > 3  # 切なら、売れ残りの消費財が 20 倍の値段で GDP に入る
    assert raised["gdp"] < 1.5 * usual["gdp"]
    for stats in (usual, raised):  # 生産の側と支出の側は合ったまま
        assert stats["gdp"] == stats["gdp.spending"]


def test_sales_between_the_state_and_its_plants_are_counted_at_cost(game):
    """国の倉庫が国営の工場から買った分と、倉庫から工場に渡した分は、原価を超えた額を両側から引く。
    施設どうしの売り買いは、産業の分けだけが動く。"""
    island = IslandState(1, "試験島", 0, 0, 0, [])
    island.facilities = [Facility(1, "consumer_goods_factory", 0, 0), Facility(2, "farm", 0, 0)]
    books.add(island, 1, books.SALES, 100 + 70)
    books.add_sector(island, books.WAREHOUSE, "purchases", 100)
    books.add(island, 2, books.PURCHASES, 70 + 30)
    books.add_sector(island, books.WAREHOUSE, "sales", 30)
    assert books.gdp(island, {}, defs=game.defs) == (70, 70)
    books.note_over_cost(island, 1, "warehouse", 90)  # 100 のうち原価は 10
    books.note_over_cost(island, 1, 2, 60)  # 70 のうち原価は 10
    books.note_over_cost(island, None, 2, 25)  # 30 のうち原価は 5
    assert books.gdp(island, {}, defs=game.defs) == (5, 5)
    assert island.stats["gdp.prod.manufacturing"] == 20
    assert island.stats["gdp.prod.agriculture"] == -15
    assert island.stats["gdp.spend.warehouse"] == 5
    books.note_over_cost(island, 1, "warehouse", 0)
    assert books.gdp(island, {}, defs=game.defs) == (5, 5)


def test_price_table_for_gdp(game, base, switch):
    world = copy.deepcopy(base)
    planned, mixed, market = (island_of(world, e) for e in ("planned", "mixed", "market"))
    costs = planning.state_of(planned)["costs"]
    high = {g: p * 10 for g, p in costs.items()}
    low = {g: max(1, p // 2) for g, p in costs.items()}
    args = game.defs, game.config
    switch("planning", "gdp_at_cost", False)
    assert planning.at_cost(planned, *args, high) is high  # 切なら、渡した表のまま
    switch("planning", "gdp_at_cost")
    assert planning.at_cost(planned, *args, high) == costs
    assert planning.at_cost(planned, *args, low) == low  # 原価より安い公定価格はそのまま
    prices = dict(mixed.economy.prices)
    assert planning.at_cost(mixed, *args, prices) is prices  # 下限のない混合経済の島
    usual = prices[GOOD]
    mixed.scratch.pop("floor_costs", None)
    mixed.policy.price_floor[GOOD] = prices[GOOD] = max(1, usual // 20)
    assert planning.at_cost(mixed, *args, prices) is prices  # 原価までの下限なら、値段のまま
    mixed.scratch.pop("floor_costs", None)
    mixed.policy.price_floor[GOOD] = prices[GOOD] = usual * 20
    scarce = prices | {GOOD: usual * 20 + 1}  # 下限より上の値段は、売り買いで決まった値段
    assert planning.at_cost(mixed, *args, scarce) is scarce
    capped = planning.at_cost(mixed, *args, prices)
    assert capped[GOOD] < prices[GOOD] / 5  # 原価より高い下限に張り付いた財だけ、原価で止まる
    assert {g: p for g, p in capped.items() if g != GOOD} == {
        g: p for g, p in prices.items() if g != GOOD
    }
    market.policy.price_floor[GOOD] = 10**9  # 値段の統制のない体制に残った下限は見ない
    assert planning.at_cost(market, *args, prices) is prices


def test_treasury_keeps_less_of_what_it_pays_itself(game, base, switch):
    """国庫の中の払いは、次のターンの初めに取り置く分（1 ＋ 余裕の割合）だけ残す。"""
    world = copy.deepcopy(base)
    island = island_of(world, "planned")
    ctx = context(game, world)
    island.scratch.pop("fiscal", None)
    payer = Payer(ledger.GOV, CONSTRUCTION)
    funds.pay(island, payer, ledger.GOV, 700, "sale")  # 国庫直営の工場から買った
    assert funds.paid_inside(island) == 700
    assert game.config.get("bonds.inside_once") is False  # 既定は切
    whole = Bonds.treasury_need(island, ctx)
    switch("bonds", "inside_once")
    spare = game.config.get("bonds.buffer_turns") - game.config.get("fiscal.reserve_margin")
    assert whole - Bonds.treasury_need(island, ctx) == round(700 * spare) > 0
    switch("fiscal", "reserve_margin", 1.5)  # 取り置きの余裕が備えより大きければ、減らさない
    assert Bonds.treasury_need(island, ctx) == whole
