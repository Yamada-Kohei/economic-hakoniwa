"""W-332: 人手が足りずに作れなかった施設は、作れた分を売り切ったなら売れ行きの見込みを下げない
（market.keep_estimate_when_short）。

small 種 2 の食品工場が、失業ほぼ 0 の島で人が集まらず、作れた量を売れ行きと見て見込みと操業目標が
月ごとに半分になり、雇いたい人数も魚の注文も減って 14 か月の赤字で閉じた。原料そのものが足りない月
（売れ残りのない原料）は今までどおり下げる。
"""

from __future__ import annotations

import pytest

from hakoniwa_core import stops
from hakoniwa_core.modules import market as market_mod
from hakoniwa_core.state import MarketRecord
from hakoniwa_core.state.generate import generate_world
from tests.core.test_finance import game as game  # noqa: F401  （試験の部品を使い回す）
from tests.core.test_shortage_response import _two_camps


def _short_turn(game, status, wood_left):
    """見込みは全力の半分なのに、作れた全力の 1 割を売り切ったターン（買えなかった人は無し）。"""
    world = generate_world(1, 3, game.config, game.defs)
    island, ctx, camp, other, full = _two_camps(game, world)
    island.facilities = [camp]
    half, tenth = full // 2, full // 10
    camp.status = status
    camp.economy.update(target=500, expected={"wood": half}, sales={"wood": [tenth, tenth, 0]})
    price = (island.economy.prices["wood"] - 10) // 2 * 11 // 10
    island.economy.prices["wood"] = price
    island.markets = [MarketRecord("wood", price, tenth, tenth, tenth)]
    island.scratch[market_mod.UNMET] = {"wood": (tenth, tenth, 0)}
    # 原料待ちの status の原料の板（売れ残りの有無）
    island.markets.append(MarketRecord("electricity", 1, 100, 100, 100 + wood_left))
    return island, ctx, camp, half


@pytest.mark.parametrize(
    ("status", "left", "enabled", "kept"),
    [
        (stops.WORKERS, 0, False, False),  # 切: 作れた量に見込みを近づける
        (stops.WORKERS, 0, True, True),  # 人手が足りない: 見込みを下げない
        ("input:electricity", 50, True, True),  # 原料が売れ残っていたのに買えなかった
        ("input:electricity", 0, True, False),  # 原料そのものが足りない: 今までどおり
        ("target", 0, True, False),  # 足りないもののない施設は今までどおり
    ],
)
def test_short_facility_keeps_its_estimate(game, monkeypatch, status, left, enabled, kept):
    monkeypatch.setitem(game.config.raw["market"], "keep_estimate_when_short", enabled)
    island, ctx, camp, half = _short_turn(game, status, left)
    market_mod.operating_target(island, camp, ctx)
    estimate = camp.economy["expected"]["wood"]
    if kept:
        assert estimate == half
    else:
        assert estimate < half
