"""半農半町（PO-71。population.half_farming）: 村が町に育っても、村の家は畑を持ったまま町になり、
仕事のない人は自給の農家に数える（町の仕事を失った人も畑に戻る）。毎ターン、仕事のある人とその家族の
give_up_months 分の 1 が畑を手放し、手放した畑は戻らない。

切だと、村が町になったとたんに村の仕事のない働き手がみな町の仕事を探す失業者になり、建国から
3 年で失業が 3% から 18% に上がった（NEC の 3 年の試し、2026-12-06）。
"""

from __future__ import annotations

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core.modules.population import (
    FARMING,
    HALF_FARMING,
    refresh_farming,
    settle_half_farming,
    subsistence_persons,
    tile_jobless,
)
from tests.core.test_phase3_3 import game as game  # noqa: F401  （試験の部品を使い回す）
from tests.core.test_rules import home, make_island


@pytest.fixture
def switch(game, monkeypatch):  # noqa: F811
    monkeypatch.setitem(game.config.get("population"), "farming_by_housing", True)

    def turn_on(value=True, months=24) -> None:
        monkeypatch.setitem(
            game.config.get("population"),
            "half_farming",
            {"enabled": value, "give_up_months": months},
        )

    return turn_on


def _grown_village(game, population=2000, employed=0):  # noqa: F811
    """村の住宅地を建て、印を決めてから町の段階へ育てる（段階の変わった次の refresh_farming で
    町に決め直される）。"""
    island = make_island(game)
    house = home(game, island, 6, 6, population, level="village")
    tile = island.tile(6, 6)
    tile.ext["employed"] = employed
    refresh_farming(game.defs, game.config, island)
    assert tile.ext[FARMING] is True
    house.ext["level"] = "town"
    return island, tile


def test_off_the_grown_town_has_no_farmers(game, switch):  # noqa: F811
    switch(False)
    island, tile = _grown_village(game)
    before = subsistence_persons(game.defs, island, tile)
    assert before > 0  # 村のうちは自給の農家
    refresh_farming(game.defs, game.config, island)
    assert tile.ext[FARMING] is False
    assert HALF_FARMING not in tile.ext
    assert subsistence_persons(game.defs, island, tile) == 0


def test_on_the_village_farmers_keep_farming_after_it_grows(game, switch):  # noqa: F811
    switch()
    island, tile = _grown_village(game)
    before = subsistence_persons(game.defs, island, tile)
    jobless_before = tile_jobless(game.defs, island, tile)
    refresh_farming(game.defs, game.config, island)
    assert tile.ext[FARMING] is False  # 町にはなる
    assert tile.ext[HALF_FARMING] == tile.population  # 村の家はみな畑を持ったまま
    assert subsistence_persons(game.defs, island, tile) == before
    assert tile_jobless(game.defs, island, tile) == jobless_before  # 失業者は一度に増えない


def test_working_people_give_up_their_fields_little_by_little(game, switch):  # noqa: F811
    """仕事のある人とその家族の give_up_months 分の 1 が毎ターン畑を手放す。手放した畑は戻らず、
    仕事を失った人は残った畑の分まで畑に戻る。"""
    switch(months=4)
    island, tile = _grown_village(game)
    refresh_farming(game.defs, game.config, island)
    share = fac.labor_share(game.defs, island)
    force = fac.labor_force(game.defs, island, tile, share)
    held = tile.ext[HALF_FARMING]

    tile.ext["employed"] = force // 2  # 半分が町の仕事に就いた
    settle_half_farming(game.defs, game.config, island)
    gave_up = held - tile.ext[HALF_FARMING]
    assert gave_up == pytest.approx(force // 2 / share / 4, abs=0.01)

    tile.ext["employed"] = 0  # 仕事を失うと、残った畑の分まで畑に戻る
    settle_half_farming(game.defs, game.config, island)
    left = tile.ext[HALF_FARMING]
    assert left == pytest.approx(held - gave_up, abs=0.01)  # 仕事がなければ手放さない
    assert subsistence_persons(game.defs, island, tile) == int(left)
    assert tile_jobless(game.defs, island, tile) > 0  # 手放した分の人は失業者

    tile.ext["employed"] = force  # みな勤めが続けば、やがて消える
    for _ in range(4):
        settle_half_farming(game.defs, game.config, island)
    assert HALF_FARMING not in tile.ext
    assert subsistence_persons(game.defs, island, tile) == 0


def test_switching_off_clears_the_farmers(game, switch):  # noqa: F811
    switch()
    island, tile = _grown_village(game)
    refresh_farming(game.defs, game.config, island)
    assert tile.ext.get(HALF_FARMING)
    switch(False)
    refresh_farming(game.defs, game.config, island)
    assert HALF_FARMING not in tile.ext
    assert subsistence_persons(game.defs, island, tile) == 0


def test_the_world_runs_with_the_switch_on(game, switch):  # noqa: F811
    """入にして標準の計画で回しても止まらない（帳簿は記録の段が確かめる）。"""
    from hakoniwa_core.state.generate import generate_world
    from tests.core.test_finance import run

    switch()
    world = generate_world(1, 3, game.config, game.defs)
    run(game, world, 6)
    for island in world.islands.values():
        assert island.stats["subsistence"] >= island.stats.get("subsistence.half", 0) >= 0


def test_half_farming_is_on_by_default():
    """測り half-farming-1206 で線 9 本とも合格して既定を入にした（12-06）。"""
    from hakoniwa_core.game import load_game

    spec = load_game().config.get("population.half_farming")
    assert spec == {"enabled": True, "give_up_months": 24}
