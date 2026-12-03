"""標準の計画の公定価格の改定（測りの世界の遊び手のいない国だけ。2026-12-03 本人「三十年おきで
いい」）: 計画経済の島で PRICE_REVIEW_YEARS 年ごとに、作っている財は原価に、輸入している財は
仕入れ直しの値に改める命令を出す。"""

from __future__ import annotations

import pytest

from hakoniwa_core import autoplan
from hakoniwa_core import facilities as fac
from hakoniwa_core.dates import TURNS_PER_YEAR
from hakoniwa_core.economy import plan as planning
from hakoniwa_core.game import load_game
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.trade import traders

PERIOD = autoplan.PRICE_REVIEW_YEARS * TURNS_PER_YEAR


@pytest.fixture(scope="module")
def game():
    return load_game()


@pytest.fixture
def world(game):
    world = generate_world(1, 6, game.config, game.defs)
    game.engine.run_turn(world)  # 経済のある島にして、公定価格を決める
    return world


def _of(world, economy):
    return next(i for i in world.islands.values() if i.regime["economy"] == economy)


def test_period_is_thirty_years():
    assert PERIOD == 360


def test_planned_island_revises_every_thirty_years(game, world):
    island = _of(world, "planned")
    assert planning.official(island)
    orders = autoplan._price_review_orders
    assert orders(island, game.defs, game.config, 10) == []  # 初めて見たターンから数える
    assert orders(island, game.defs, game.config, 10 + PERIOD - 1) == []
    first = orders(island, game.defs, game.config, 10 + PERIOD)
    assert first[0] == ("review_official_prices", {"goods": []})
    assert orders(island, game.defs, game.config, 11 + PERIOD) == []  # 次は 30 年後
    assert orders(island, game.defs, game.config, 10 + 2 * PERIOD)[0][0] == "review_official_prices"


def test_imported_goods_get_the_restock_price(game, world, monkeypatch):
    island = _of(world, "planned")
    made = {g for f in island.facilities if f.built for g in fac.recipe_of(game.defs, f)["outputs"]}
    official = planning.official(island)
    imported = next(g for g in sorted(official) if g not in made)
    home = next(g for g in sorted(official) if g in made)
    found = {
        imported: traders.Prospect(imported, restock={1: official[imported] * 250, 2: 999_999_999}),
        home: traders.Prospect(home, restock={1: official[home] * 250}),
    }
    monkeypatch.setattr(autoplan.trade_traders, "prospects", lambda *a, **k: found)
    island.ext[autoplan.PRICE_REVIEW_KEY] = 0
    got = autoplan._price_review_orders(island, game.defs, game.config, PERIOD)
    assert got == [
        ("review_official_prices", {"goods": []}),
        ("set_official_price", {"good": imported, "price": official[imported] * 250}),
    ]  # 島で作っている財は原価で改め、仕入れ直しの値にはしない


def test_orders_run_through_the_game_orders(game, world):
    """出した命令が、ゲームの命令としてそのまま通る（遊ぶ人と同じ命令）。"""
    island = _of(world, "planned")
    island.ext[autoplan.PRICE_REVIEW_KEY] = world.turn - PERIOD
    autoplan.queue_orders(
        island, autoplan._price_review_orders(island, game.defs, game.config, world.turn)
    )
    game.engine.run_turn(world)
    kinds = [e.kind for e in island.log]
    assert "official_prices_reformed" in kinds
    assert not [e for e in island.log if e.kind == "order_failed"]


def test_market_and_mixed_islands_do_not_revise(game, world):
    for economy in ("market", "mixed"):
        island = _of(world, economy)
        assert autoplan._price_review_orders(island, game.defs, game.config, 10**6) == []
        assert autoplan.PRICE_REVIEW_KEY not in island.ext
