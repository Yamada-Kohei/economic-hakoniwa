"""関門の「島で作る財の品不足」の判定（GT-46 の広げ、GT-52）。

値段が目安の上に外れても落ちにしないのは、作り手がみな全力の近くで動いて売り切れ、それでも足りない
間（とその後の 12 ターン）だけ。作り手が止まっている・絞っている・売れ残りがある財の外れは、今まで
どおり落ちる。
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core.economy import equipment
from hakoniwa_core.state import MarketRecord
from tests.core.test_gate import MERCHANT_CALM, _excuse_tight, _tight_goods
from tests.core.test_rules import add, make_island, with_economy
from tests.core.test_rules import game as base_game  # noqa: F401  （試験の部品を使い回す）


@pytest.fixture
def scene(base_game):  # noqa: F811
    """製油所 1 つと、化学品を使う自動車部品工場のある島。化学品は売り切れて、なお足りない。"""
    island = with_economy(base_game, make_island(base_game))
    maker = add(island, "refinery", 6, 6)
    add(island, "auto_parts_plant", 8, 6)
    maker.operating_rate = fac.FULL
    island.markets = [MarketRecord("chemicals", 100, volume=250, demand=900, supply=250)]
    return island, maker


def _judge(game, island):
    return _tight_goods(game.defs, game.config, island)


def test_makers_near_full_with_unmet_buyers_are_short_of_plant(base_game, scene):  # noqa: F811
    island, maker = scene
    assert _judge(base_game, island) == {"chemicals"}
    use = base_game.config.get("firms.invest_use")
    maker.operating_rate = int(fac.FULL * use)  # 企業が設備を増やす合図と同じ線
    assert _judge(base_game, island) == {"chemicals"}
    # 設備が 7 割に傷んだ作り手は、7 割で動けば全力
    maker.economy[equipment.CONDITION] = fac.FULL * 7 // 10
    maker.operating_rate = fac.FULL * 7 // 10
    assert _judge(base_game, island) == {"chemicals"}


@pytest.mark.parametrize(
    "why", ["idle", "second", "unsold", "met", "unused", "ruined", "ruined, others sell"]
)
def test_other_high_prices_are_still_judged(base_game, scene, why):  # noqa: F811
    """作り手が低く動いている・もう 1 つの作り手が止まっている・売れ残りがある・買い手が足りている・
    原料に使う施設がない・設備が傷み切って何も売りに出ない（倉庫や輸入の売りだけが売り切れた）財は、
    設備の足りない品不足ではない。"""
    island, maker = scene
    record = island.markets[0]
    if why == "idle":
        maker.operating_rate = fac.FULL * 8 // 10
    elif why == "second":
        add(island, "refinery", 8, 8).operating_rate = 0
    elif why == "unsold":
        record.volume = 200
    elif why == "met":
        record.demand = 250
    elif why.startswith("ruined"):
        maker.economy[equipment.CONDITION] = maker.operating_rate = 0
        record.supply = record.volume = 100 if "others" in why else 0
    else:
        island.facilities = [maker]
    assert _judge(base_game, island) == set()


def test_only_prices_above_the_range_are_excused():
    """品不足の間と、その後の 12 ターンの高い値段だけを外し、安い値段と、間の外の外れは残す。"""
    end = 10 + MERCHANT_CALM
    rec = SimpleNamespace(
        price_ratio={
            "chemicals": {9: 5.0, 10: 6.0, 11: 0.1, end: 4.5, end + 1: 4.4},
            "steel": {10: 5.0},
        }
    )
    notes = _excuse_tight(rec, {"chemicals": {10}})
    assert rec.price_ratio == {"chemicals": {9: 5.0, 11: 0.1, end + 1: 4.4}, "steel": {10: 5.0}}
    assert len(notes) == 1 and "6.00 倍" in notes[0] and f"2 ターン（T10〜T{end}）" in notes[0]
