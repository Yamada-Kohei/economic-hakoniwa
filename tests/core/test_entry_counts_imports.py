"""島の外から運べない財（電気）の参入は、商社が輸入している原料に空きがあると見る（FM-96。
firms.entry_counts_imports、台帳 W-377・W-254）。

原料の空き（FM-15）は島の作り手の余りだけを数えるので、石炭を輸入に頼る島では、電気が足りずに火力が
もうかる月でも、民営の火力発電所が 1 つも建たなかった。運べる財の工場は、製品のほうを輸入できるので
今までどおり。
"""

from __future__ import annotations

import copy
from types import SimpleNamespace

import pytest

from hakoniwa_core.game import load_game
from hakoniwa_core.modules.firms import EntryExit
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.trade import traders

from .test_trade import run
from .test_trader_ask import _importer


@pytest.fixture(scope="module")
def game():
    return load_game()


@pytest.fixture(scope="module")
def traded(game):
    world = generate_world(7, 4, game.config, game.defs)
    run(game, world, 30)
    return world


@pytest.fixture
def importer(game, traded):
    """輸入している商社のいる市場経済の島と、その商社の財の状態。"""
    world = copy.deepcopy(traded)
    island, f, good, item = _importer(game, world)
    return island, f, good, item


def capped(game, island, kind, recipe="default", **power):
    """島の作り手に空きがなく、作る施設も増やせないときの、参入を止める原料。"""
    used = game.defs.facilities[kind]["recipes"][recipe]
    ctx = SimpleNamespace(config=game.config, defs=game.defs)
    stuck = dict.fromkeys(used["inputs"], False)
    return EntryExit._inputs_capped(island, ctx, used, power, {}, {}, stuck)


def test_the_switch_is_off_by_default(game):
    assert game.config.get("firms.entry_counts_imports") is False


@pytest.mark.parametrize("on", [False, True])
def test_a_power_plant_can_open_on_imported_coal(game, importer, monkeypatch, on):
    island, f, good, item = importer
    monkeypatch.setitem(game.config.raw["firms"], "entry_counts_imports", on)
    traders.goods_of(f)["coal"] = item
    assert capped(game, island, "thermal_power_plant") == (None if on else "coal")


def test_imports_that_have_stopped_are_not_counted(game, importer, monkeypatch):
    island, f, good, item = importer
    monkeypatch.setitem(game.config.raw["firms"], "entry_counts_imports", True)
    for g in ("coal", good):
        traders.goods_of(f).pop(g, None)
    # 狙う量が 0 の財は、残った荷を売り切るだけなので、当てにしない（ネオンの見直し #10045）
    for left in (0, 1000):
        traders.goods_of(f)["coal"] = {**item, "m": 0, "held": [left, *item["held"][1:]]}
        assert capped(game, island, "thermal_power_plant") == "coal"
        assert ("coal" in traders.imported(island, game.config)) is (left > 0)
    traders.goods_of(f)["coal"] = {**item, "m": 1000, "held": [0] * len(item["held"])}
    assert capped(game, island, "thermal_power_plant") is None


def test_other_inputs_still_need_room(game, importer, monkeypatch):
    """輸入していない原料（この商社の扱わない燃料油）は、今までどおり島の空きを見る。"""
    island, f, good, item = importer
    monkeypatch.setitem(game.config.raw["firms"], "entry_counts_imports", True)
    traders.goods_of(f)["coal"] = item
    for other in traders.traders_of(island, game.config):
        traders.goods_of(other).pop("fuel", None)
    assert capped(game, island, "thermal_power_plant", "fuel") == "fuel"
    assert capped(game, island, "thermal_power_plant", "fuel", fuel=10**9) is None


def test_a_factory_of_goods_that_can_be_shipped_still_needs_room(game, importer, monkeypatch):
    """鋼鉄は輸入できるので、製鉄所は輸入の石炭と鉄鉱石を当てに建たない。"""
    island, f, good, item = importer
    monkeypatch.setitem(game.config.raw["firms"], "entry_counts_imports", True)
    for g in ("coal", "iron_ore"):
        traders.goods_of(f)[g] = copy.deepcopy(item)
    assert capped(game, island, "steel_mill", electricity=10**9) == "coal"
