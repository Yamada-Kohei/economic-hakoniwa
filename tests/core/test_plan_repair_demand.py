"""標準の計画の使う量に設備の修理の資材を入れる（W-180 の機械の品切れ。planning.repair_demand）。"""

from __future__ import annotations

import pytest

from hakoniwa_core import autoplan
from hakoniwa_core.game import load_game
from tests.core.test_rules import add, make_island, with_economy


@pytest.fixture
def game():
    return load_game()


def test_off_by_default(game) -> None:
    assert game.config.get("planning").get("repair_demand", False) is False


@pytest.mark.parametrize("on", [False, True])
def test_repair_materials_count_as_demand(game, monkeypatch, on: bool) -> None:
    """機械の工場の無い島でも、傷む設備（機械を含む）を持つ施設があれば、入では機械の使う量が出る
    （作り直しの候補になる）。切は作り方の投入財だけなので、機械を使う作り方が無ければ 0。"""
    monkeypatch.setitem(game.config.get("planning"), "repair_demand", on)
    island = make_island(game)
    add(island, "steel_mill", 6, 6)
    with_economy(game, island)
    _, demand = autoplan._flows(island, game.defs, game.config)
    assert (demand.get("machinery", 0) > 0) is on
