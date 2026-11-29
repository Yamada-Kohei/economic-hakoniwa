"""発電所が1つも売れなかったときの理由（no_demand と power_price の境目）。

需要はあるのに、ほかの安い発電所で需要が埋まって自所だけ売れ残った発電所にも、既定の
no_demand（送電網に電気を使う所がない）が付いていた（掲示板 #7086 の点検・#7088 の実測）。
買い注文が網に出ているのに売れなかったら power_price、買い注文が1つもない網では
no_demand のままにする。stops.py の表では両者は同じ扱いなので、計算は変わらない。
"""

from __future__ import annotations

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core.game import load_game
from tests.core.test_rules import add, make_island, run, with_economy


@pytest.fixture(scope="module")
def game():
    return load_game()


def _island(game, with_user: bool):
    """市場経済の島。住宅は置かない（家計の買い手を混ぜないため）。

    発電所2つ（火力・水力）と、電力を要る民営（独立採算）の機械工場。働き手は満数に
    直接置き、生産の段だけ回す。
    """
    island = make_island(game)
    island.regime["economy"] = "market"
    thermal = add(island, "thermal_power_plant", 5, 6, stock={"coal": 800000})
    hydro = add(island, "hydro_power_plant", 6, 6) if with_user else None
    factory = None
    if with_user:
        factory = add(
            island,
            "machinery_plant",
            6,
            5,
            stock={"steel": 800000},
            owner="private",
            accounting="self_supporting",
        )
    with_economy(game, island, groundwork=True)
    for f in island.facilities:
        f.workers = fac.workers_of(game.defs, f)
    run(game, island, ["production"])
    return island, thermal, hydro, factory


def test_plant_unsold_because_cheaper_plant_filled_demand_is_power_price(game):
    """需要は火力だけで全量埋まり、水力は値段で売れ残る。理由は power_price。"""
    island, thermal, hydro, factory = _island(game, with_user=True)
    assert factory.operating_rate == 1000
    assert island.stats["power.demand"] > 0
    assert island.stats["power.used"] == island.stats["power.demand"]  # 需要は全量売れた
    assert thermal.operating_rate > 0  # 火力は売れた
    assert (hydro.operating_rate, hydro.status) == (0, "power_price")


def test_plant_on_a_grid_without_any_buyer_stays_no_demand(game):
    """買い手のいない網の発電所は、今までどおり no_demand。"""
    island, thermal, _, _ = _island(game, with_user=False)
    assert island.stats["power.demand"] == 0
    assert (thermal.operating_rate, thermal.status) == (0, "no_demand")
