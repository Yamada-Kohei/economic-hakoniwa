"""売れ行きの見込みに使う「市場に買えなかった人」の量（market.unmet_without_stockpile）。

市場の記録の需要は国の倉庫の買い足し（food_reserve の refill_not_demand）と燃料の備えの買いを
除いた量なのに、約定量はそれを含む。そのまま引くと買い足しの多いターンにマイナスになり、売り切れた
施設がそのマイナスを売れ行きに足して見込みが 0 未満になり、品不足なのに作る量を 0 まで下げた
（公開の世界の島 2 の穀物 T221〜T226。国営高坂第二農場が止まった）。
"""

from __future__ import annotations

import pytest

from hakoniwa_core.modules import market as market_mod
from hakoniwa_core.state import MarketRecord
from hakoniwa_core.state.generate import generate_world
from tests.core.test_finance import game as game  # noqa: F401  （試験の部品を使い回す）
from tests.core.test_shortage_response import _two_camps


@pytest.fixture
def off(game, monkeypatch):
    monkeypatch.setitem(game.config.raw["market"], "unmet_without_stockpile", False)
    return game


def _refill_turn(game):
    """材木場が出した分を売り切り、国の倉庫の買い足しがほかの売りを多く買ったターン。

    需要（買い足しを除く）は全力の 1.5 倍、約定量（買い足しを含む）は全力の 3 倍、買い足しを除いた
    約定量は全力の 1 倍なので、本当の買えなかった量は全力の半分（記録の差は全力の −1.5 倍）。"""
    world = generate_world(1, 3, game.config, game.defs)
    island, ctx, camp, other, full = _two_camps(game, world)
    island.facilities = [camp]
    half = full // 2
    camp.economy.update(target=500, expected={"wood": half}, sales={"wood": [half, half, 0]})
    # 値段は変動費の下限を少し超えるだけ（増産の上乗せ market.expand_margin が効かない。公開の世界の
    # 穀物と同じ）。_two_camps は下限の 2 倍 ＋ 10 にしている
    price = (island.economy.prices["wood"] - 10) // 2 * 11 // 10
    island.economy.prices["wood"] = price
    island.markets = [MarketRecord("wood", price, full * 3, full * 3 // 2, full * 3)]
    island.scratch[market_mod.UNMET] = {"wood": (full * 3 // 2, full * 3, full * 3 // 2 - full)}
    return island, ctx, camp, full


def test_sold_out_farm_raises_target_despite_refill_buys(game):
    """入（既定）: 買い足しの分を除いた本当の買えなかった量を足すので、売り切れた施設は増やす。"""
    island, ctx, camp, full = _refill_turn(game)
    record = island.markets[0]
    assert market_mod.unmet_demand(island, game.config, record) == full // 2
    goal = market_mod.operating_target(island, camp, ctx)
    assert goal > 500
    assert camp.economy["expected"]["wood"] > full // 2


def test_old_rule_subtracts_refill_buys(off, game):
    """切: 記録の差（マイナス）を足して見込みが 0 未満になり、売り切れたのに目標を下げる。"""
    island, ctx, camp, full = _refill_turn(game)
    assert market_mod.unmet_demand(island, game.config, island.markets[0]) < 0
    goal = market_mod.operating_target(island, camp, ctx)
    assert goal < 500
    assert camp.economy["expected"]["wood"] < 0


def test_negative_estimate_from_old_version_is_reset(game):
    """前の版でマイナスになった見込みは 0 から見直す（売れた分と同じだけ戻り、止まり続けない）。"""
    world = generate_world(1, 3, game.config, game.defs)
    island, ctx, camp, other, full = _two_camps(game, world)
    island.facilities = [camp]
    tenth = full // 10
    camp.economy.update(target=0, expected={"wood": -full}, sales={"wood": [tenth, tenth, 0]})
    price = island.economy.prices["wood"]
    island.markets = [MarketRecord("wood", price, tenth, tenth, tenth)]
    island.scratch[market_mod.UNMET] = {"wood": (tenth, tenth, 0)}
    assert market_mod.operating_target(island, camp, ctx) > 0
    assert camp.economy["expected"]["wood"] >= 0


def test_stale_market_scratch_is_not_used(game):
    """記録を差し替えた後は、前の記録の本当の量を読まず、記録の差（0 未満にしない）を使う。"""
    world = generate_world(1, 3, game.config, game.defs)
    island, ctx, camp, other, full = _two_camps(game, world)
    island.scratch[market_mod.UNMET] = {"wood": (full, full, 0)}
    record = MarketRecord("wood", 1, full, full * 2, full)
    assert market_mod.unmet_demand(island, game.config, record) == full


def test_without_market_scratch_never_negative(game):
    """市場の段の記録がない（直に呼んだ）ときも、記録の差を 0 未満にしない。"""
    world = generate_world(1, 3, game.config, game.defs)
    island, ctx, camp, other, full = _two_camps(game, world)
    island.scratch.pop(market_mod.UNMET, None)
    record = MarketRecord("wood", 1, full * 3, full, full * 3)
    assert market_mod.unmet_demand(island, game.config, record) == 0
    assert market_mod.unmet_demand(island, game.config, None) == 0
