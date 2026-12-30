"""FM-105（台帳 W-461）: 計画経済の島でも、発電所の燃料の備えの買い（FM-63）を、国営の商社が
見る買いたい量と、輸入を始める・増やす合図に入れる切り替え（power.fuel_reserve_in_plan）。

切のときは、備えを満たした発電所が燃やした分の補充も備えの買いで出すので、国営の商社には「石炭を
買いたい人がいない」と見える。持つ量が 0 になって注文が止まり、着くまでの数か月の後に石炭が
切れていた。"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core.economy import power_fuel
from hakoniwa_core.economy.power_fuel import Reserves
from hakoniwa_core.market import auction  # noqa: F401
from hakoniwa_core.modules.market import Market
from hakoniwa_core.state import MarketRecord
from hakoniwa_core.trade import traders
from tests.core.test_fuel_reserve_demand import _sold_first
from tests.core.test_plan_fx_priority import _importing, island_of
from tests.core.test_plan_fx_priority import base as base  # noqa: F401
from tests.core.test_plan_fx_priority import game as game  # noqa: F401
from tests.core.test_plan_import_hold import NEED, _at_sea
from tests.core.test_plan_import_hold import hold as hold  # noqa: F401
from tests.core.test_power_fuel_reserve import _plant
from tests.core.test_recession_round1 import context


@pytest.mark.parametrize(
    ("demand", "plan", "seen"),
    [(True, True, True), (True, False, False), (False, True, False)],
    ids=["on", "off", "needs-fm97"],
)
def test_reserve_buys_are_noted_on_planned_islands(  # noqa: PLR0913
    game,  # noqa: F811
    monkeypatch,
    demand,
    plan,
    seen,
):
    """入なら、計画経済の島でも、備えの買いをこのターンの控えに書く。"""
    monkeypatch.setitem(game.config.raw["power"], "fuel_reserve_in_demand", demand)
    monkeypatch.setitem(game.config.raw["power"], "fuel_reserve_in_plan", plan)
    island, _, use = _plant(game)
    island.regime["economy"] = "planned"
    book, results = _sold_first(game, island, use * 2, use)
    books = {"coal": book}
    official = {"coal": 100}
    Market()._fuel_reserves_after_clearing(island, context(game), books, results, {}, official, {})
    assert any(party.fuel_reserve for _, party in book.buys)
    Market._record(island, context(game), books, results, {})
    assert (power_fuel.RESERVES in island.scratch) is seen


@pytest.fixture
def review(game, base, hold):  # noqa: F811
    """石炭を輸入する計画経済の島の、月ごとの狙う量の見直し。買い手は発電所の備えの買いだけ。"""
    hold(True)
    world = copy.deepcopy(base)
    island = island_of(world, "planned")
    _, f, _ = _importing(game, world, island, {"coal": NEED})
    item = traders.goods_of(f)["coal"]
    for view in traders.views(island).values():  # 圏には、いつも買える値段の売りがある
        view["prices"]["coal"] = 1000
        view["supply"] = sorted({*view.get("supply", ()), "coal"})
        view.get("planned_import_references", {}).pop("coal", None)

    def change(sold, short=0, seen=True):
        island.markets = [m for m in island.markets if m.good != "coal"]
        price = island.economy.prices.get("coal", 1000)
        island.markets.append(MarketRecord("coal", price, sold, 0, sold, unmet=0))
        island.scratch.setdefault(traders.FOREIGN_SUPPLY, {})["coal"] = (sold, sold)
        island.scratch.pop(power_fuel.RESERVES, None)
        if seen:
            noted = Reserves(sold + short, short, sold + short)
            island.scratch[power_fuel.RESERVES] = {"coal": noted}
        traders.state_of(f)["turn"] = {"sold": {"coal": sold}}
        traders.update_targets(island, game.defs, game.config, {}, {}, world.turn)
        return item

    return item, change


def test_the_flow_goes_on_when_only_the_reserve_is_refilled(game, review):  # noqa: F811
    """備えの買いだけが買い手の月: 控えがなければ持つ量は 0 になり、注文が止まる。控えがあれば、
    燃やした分の補充に合わせて頼み続ける。"""
    item, change = review
    _at_sea(item, 4 * NEED)
    change(NEED, seen=False)
    assert item["hold"] == 0
    assert traders.import_want(game.config, item, planned=True) == 0
    _at_sea(item, 4 * NEED)
    change(NEED)
    assert item["m"] == NEED
    assert item["hold"] > 6 * NEED  # 着くまで 5 か月 ＋ 在庫の目安
    assert traders.import_want(game.config, item, planned=True) == NEED


def test_an_unfilled_reserve_starts_the_import(game, review):  # noqa: F811
    """売り切れて備えを補えなかった月は、手元の燃料がまだあっても、輸入を始める合図になる。"""
    item, change = review
    for seen, way in ((False, None), (True, traders.IMPORT)):
        item.update({"dir": None, "m": NEED // 10, "held": [0, 0], "transit": 0})
        change(0, short=NEED, seen=seen)
        assert item["dir"] == way
        assert (item["m"] > NEED // 10) is seen
