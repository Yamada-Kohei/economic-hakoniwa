"""標準の計画が、止まっている工場を建て増さない（autoplan._restrained。切り替えは既定で切）。"""

from __future__ import annotations

import copy

import pytest
import yaml

from hakoniwa_core import autoplan
from hakoniwa_core.state import Facility
from tests.core.test_finance import game as game  # noqa: F401  （試験の部品を使い回す）
from tests.core.test_finance import warmed as warmed  # noqa: F401

MACHINES = ("machinery_plant", "default")


@pytest.fixture
def island(game, warmed):
    """鋼鉄を作れる島（写し）。島の施設の止まりは消し、試験で置いた施設だけが効くようにする。"""
    world = copy.deepcopy(warmed)
    for candidate in world.islands.values():
        if list(autoplan._producers(game.defs, game.config, candidate, "steel")):
            for f in candidate.facilities:
                f.status = ""
                if f.built:
                    f.operating_rate = 1000
            return candidate
    pytest.skip("鋼鉄を作れる島がない")


NAMES = ("stalled_inputs", "stalled_power", "stalled_feed", "unsold_stop", "power_room")


@pytest.fixture(autouse=True)
def switches(game, monkeypatch):
    """どの試験も切り替えを全部切にしてから始め、要る物だけ入にする。"""
    for name in NAMES:
        monkeypatch.setitem(game.config.raw["autoplan"], name, False)

    def turn_on(*names):
        for name in names:
            monkeypatch.setitem(game.config.raw["autoplan"], name, True)

    return turn_on


def _plant(island, kind, status, rate=0, recipe="default"):
    f = Facility(
        id=max(f.id for f in island.facilities) + 1,
        kind=kind,
        x=-1,
        y=-1,
        recipe=recipe,
        built=True,
        status=status,
        operating_rate=rate,
    )
    island.facilities.append(f)
    return f


def _restrained(game, island, candidates):
    return list(autoplan._restrained(island, game.defs, game.config, iter(candidates)))


def test_only_the_stalled_switches_are_on_by_default(game):
    """原料待ち・電気待ちで止める形（2 回目の測りで合格）だけを既定で入にする。"""
    with open(game.config.base_dir / "game.yaml", encoding="utf-8") as fh:
        defaults = yaml.safe_load(fh)["autoplan"]
    assert {k for k in NAMES if defaults[k]} == {"stalled_inputs", "stalled_power"}


def test_all_switches_off_change_nothing(game, island):
    _plant(island, "machinery_plant", "input:steel")
    assert _restrained(game, island, [MACHINES, MACHINES]) == [MACHINES, MACHINES]


def test_a_plant_waiting_for_steel_sends_the_plan_to_steel_makers(game, island, switches):
    switches("stalled_inputs")
    _plant(island, "machinery_plant", "input:steel")
    got = _restrained(game, island, [MACHINES])
    assert MACHINES not in got
    makers = list(autoplan._producers(game.defs, game.config, island, "steel"))
    assert got and all(c in makers for c in got)


def test_a_plant_short_of_money_is_not_doubled_and_nothing_takes_its_place(game, island, switches):
    switches("stalled_inputs")
    _plant(island, "machinery_plant", "funds:steel")
    assert _restrained(game, island, [MACHINES]) == []


def test_a_recipe_that_does_not_use_the_missing_input_is_still_built(game, island, switches):
    switches("stalled_inputs")
    _plant(island, "machinery_plant", "input:electronics", recipe="automated")
    assert _restrained(game, island, [MACHINES]) == [MACHINES]
    assert _restrained(game, island, [("machinery_plant", "automated")]) != [
        ("machinery_plant", "automated")
    ]


def test_a_plant_cut_back_for_lack_of_sales_is_not_doubled(game, island, switches):
    switches("unsold_stop")
    plant = _plant(island, "machinery_plant", "target", rate=600)
    assert _restrained(game, island, [MACHINES]) == []
    plant.operating_rate = 900  # 85% を超えていれば増やしてよい
    assert _restrained(game, island, [MACHINES]) == [MACHINES]


def test_a_plant_whose_power_does_not_fit_waits_for_a_power_plant(
    game, island, switches, monkeypatch
):
    switches("power_room")
    power = game.config.get("power.good")
    need = game.defs.facilities["machinery_plant"]["recipes"]["default"]["inputs"][power]

    def flows(slack):
        monkeypatch.setattr(
            autoplan, "_flows", lambda *a: ({power: 10 * need + slack}, {power: 10 * need})
        )

    flows(need)
    assert _restrained(game, island, [MACHINES]) == [MACHINES]
    flows(need - 1)
    got = _restrained(game, island, [MACHINES])
    assert MACHINES not in got
    plants = list(autoplan._producers(game.defs, game.config, island, power))
    assert all(c in plants for c in got)


def test_a_plant_waiting_for_power_sends_the_plan_to_power_plants(game, island, switches):
    _plant(island, "machinery_plant", "power")
    switches("stalled_inputs")
    assert _restrained(game, island, [MACHINES]) == [
        MACHINES
    ]  # 電気待ちは stalled_power だけで見る
    switches("stalled_power")
    got = _restrained(game, island, [MACHINES])
    assert MACHINES not in got
    power = game.config.get("power.good")
    plants = list(autoplan._producers(game.defs, game.config, island, power))
    assert got and all(c in plants for c in got)


def test_upstream_makers_that_cannot_sell_are_not_thickened(game, island, switches):
    switches("stalled_inputs")
    _plant(island, "machinery_plant", "input:steel")
    makers = list(autoplan._producers(game.defs, game.config, island, "steel"))
    for kind, rname in makers:
        _plant(island, kind, "target", rate=500, recipe=rname)
    assert _restrained(game, island, [MACHINES]) == []


def test_feed_puts_the_input_makers_first_but_still_builds_the_plant(game, island, switches):
    switches("stalled_feed")
    _plant(island, "machinery_plant", "input:steel")
    got = _restrained(game, island, [MACHINES])
    makers = list(autoplan._producers(game.defs, game.config, island, "steel"))
    assert got[-1] == MACHINES and len(got) > 1
    assert all(c in makers for c in got[:-1])
