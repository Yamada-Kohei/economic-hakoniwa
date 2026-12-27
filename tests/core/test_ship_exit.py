"""余った船の手放し（W-298。切り替え trade.ship_exit.enabled、既定は切）。

船余りが続くとき、寿命の min_age 割を過ぎた古い船から 1 ターンに per_turn 隻まで解体する。船体の鋼は
国の倉庫に戻って市場に出て、国が鋼の値段で海運業から買い取る。
"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core import ledger, stock
from hakoniwa_core.economy import facility_entity
from hakoniwa_core.state import ACCOUNTING_TREASURY
from hakoniwa_core.trade import ship_exit, shipping_of, ships, to_market
from hakoniwa_core.units import QUANTITY_SCALE
from tests.core.test_trade import game, traded  # noqa: F401

ONE = QUANTITY_SCALE


@pytest.fixture
def on(game, monkeypatch):  # noqa: F811
    monkeypatch.setitem(game.config.raw["trade"]["ship_exit"], "enabled", True)


def _idle_island(game, traded, fleet):  # noqa: F811
    """船余りが続いている島（航海に出た船は 0、船が足りなかった記録もない）。"""
    world = copy.deepcopy(traded[0])
    island = world.islands[1]
    f = shipping_of(island, game.config)
    turns = game.config.get("trade.ship_exit.idle_turns")
    f.economy["fleet"] = [list(row) for row in fleet]
    f.economy["busy"] = {}
    f.economy["capital"] = 6000
    f.economy["depreciated"] = 3000
    f.economy[ship_exit.EXIT_USED] = [0] * turns
    f.economy[ship_exit.EXIT_SHORT] = [0] * turns
    f.economy["ships_wanted"] = 0
    # 共同出資（FM-77）の入った世界は国庫が小さく、鋼の値段のままだと買い取れないことがあるので、
    # 鋼を安くして国庫で払える額にする（試験の世界の都合。払えない時の試験は値段を自分で上げる）
    island.economy.prices["steel"] = max(1, island.economy.prices.get("steel", 1) // 10)
    # 前のターンの終わりに残った国庫の取り置きと予算の月割りの残り（ターンの中だけの物）は
    # 持ち越さない。残りの額は温めた世界の育ち方で変わり、手放しの決まりとは関係がない
    island.scratch.pop("fiscal", None)
    return world, island, f


def _old(game, world):  # noqa: F811
    return world.turn - int(game.config.get("trade.ship_life") * 0.9)


def test_it_is_on_by_default_and_does_nothing_when_off(game, traded, monkeypatch):  # noqa: F811
    assert game.config.get("trade.ship_exit.enabled") is True  # 2026-12-04 に既定を入にした
    monkeypatch.setitem(game.config.raw["trade"]["ship_exit"], "enabled", False)
    world, island, f = _idle_island(game, traded, [[_old(game, traded[0]), 3 * ONE]])
    assert ship_exit.exit_idle(island, game.defs, game.config, world.turn) == 0
    assert ships.fleet(f) == 3 * ONE


def test_an_idle_old_ship_is_scrapped_and_paid_for_by_the_steel(game, traded, on):  # noqa: F811
    world, island, f = _idle_island(game, traded, [[_old(game, traded[0]), 3 * ONE]])
    entity = facility_entity(f.id)
    gov, own = ledger.money(island, ledger.GOV), ledger.money(island, entity)
    steel = to_market(island).get("steel", 0)
    gone = ship_exit.exit_idle(island, game.defs, game.config, world.turn)
    assert gone == ONE  # 1 ターンに 1 隻まで
    assert ships.fleet(f) == 2 * ONE
    paid = ledger.money(island, entity) - own
    assert paid > 0
    assert ledger.money(island, ledger.GOV) <= gov  # 国が払った（国庫からの払い戻しで増えない）
    assert to_market(island).get("steel", 0) > steel  # 鋼は国の倉庫から市場に出る
    assert stock.total(island.warehouse, "steel") > 0
    # 設備の額と償却済みの額から、解体した船の割合（3 隻のうち 1 隻）を除く
    assert (f.economy["capital"], f.economy["depreciated"]) == (4000, 2000)
    assert island.stats["trade.ships_exited"] == ONE
    assert island.log[-1].kind == "ships_exited"


def test_a_treasury_run_fleet_leaves_the_money_in_the_treasury(game, traded, on):  # noqa: F811
    """国庫直轄の海運業（計画経済の島の既定）は口座を持たないので、代金は国庫に残る（前は、使う人の
    いない施設の名前の口座に入っていた。W-411）。"""
    world, island, f = _idle_island(game, traded, [[_old(game, traded[0]), 3 * ONE]])
    f.accounting = ACCOUNTING_TREASURY
    entity = facility_entity(f.id)
    gov, own = ledger.money(island, ledger.GOV), ledger.money(island, entity)
    assert ship_exit.exit_idle(island, game.defs, game.config, world.turn) == ONE
    assert island.log[-1].args["price"] > 0
    assert ledger.money(island, ledger.GOV) == gov
    assert ledger.money(island, entity) == own
    assert stock.total(island.warehouse, "steel") > 0


def test_the_steel_comes_from_the_shipyard_recipe(game):  # noqa: F811
    per_ship = ship_exit.steel_per_ship(game.defs, game.config)
    recipe = game.defs.facilities["shipyard"]["recipes"]["default"]
    assert per_ship == recipe["inputs"]["steel"] * ONE // recipe["outputs"]["transport_ship"]
    assert per_ship > 0


def test_ships_in_use_and_the_last_ship_are_kept(game, traded, on):  # noqa: F811
    old = _old(game, traded[0])
    world, island, f = _idle_island(game, traded, [[old, 3 * ONE]])
    # 直近に 2 隻が航海に出ていた: 2 隻 + keep_ships(1) = 3 隻なので、余りはない
    f.economy[ship_exit.EXIT_USED][5] = 2 * game.config.get("trade.ship_capacity") * ONE
    assert ship_exit.spare_ships(island, game.config, f) == 0
    assert ship_exit.exit_idle(island, game.defs, game.config, world.turn) == 0
    f.economy[ship_exit.EXIT_USED] = [0] * len(f.economy[ship_exit.EXIT_USED])
    f.economy["fleet"] = [[old, ONE]]  # 1 隻だけの船団は、使っていなくても残す
    assert ship_exit.exit_idle(island, game.defs, game.config, world.turn) == 0


def test_young_ships_are_not_scrapped(game, traded, on):  # noqa: F811
    world, island, f = _idle_island(game, traded, [[traded[0].turn, 4 * ONE]])
    assert ship_exit.spare_ships(island, game.config, f) == 3 * ONE
    assert ship_exit.exit_idle(island, game.defs, game.config, world.turn) == 0


def test_nothing_is_scrapped_while_ships_are_short_or_on_order(game, traded, on):  # noqa: F811
    old = _old(game, traded[0])
    world, island, f = _idle_island(game, traded, [[old, 3 * ONE]])
    f.economy[ship_exit.EXIT_SHORT][5] = 1  # 窓の途中の 1 ターンでも足りなければ解体しない
    assert ship_exit.exit_idle(island, game.defs, game.config, world.turn) == 0
    f.economy[ship_exit.EXIT_SHORT] = [0] * len(f.economy[ship_exit.EXIT_SHORT])
    f.economy["ships_wanted"] = ONE
    assert ship_exit.exit_idle(island, game.defs, game.config, world.turn) == 0
    f.economy["ships_wanted"] = 0
    f.economy[ship_exit.EXIT_USED] = [0] * 3  # idle_turns に満たない記録では決めない
    assert ship_exit.exit_idle(island, game.defs, game.config, world.turn) == 0


def test_the_oldest_ships_go_first(game, traded, on):  # noqa: F811
    turn = traded[0].turn
    oldest, old = turn - 290, turn - 200
    world, island, f = _idle_island(game, traded, [[old, 2 * ONE], [oldest, 2 * ONE]])
    assert ship_exit.exit_idle(island, game.defs, game.config, world.turn) == ONE
    assert sorted(f.economy["fleet"]) == [[oldest, ONE], [old, 2 * ONE]]


def test_a_treasury_that_cannot_pay_keeps_the_ship(game, traded, on):  # noqa: F811
    world, island, f = _idle_island(game, traded, [[_old(game, traded[0]), 3 * ONE]])
    island.economy.prices["steel"] = 10**12  # 国庫では払えない値段
    assert ship_exit.exit_idle(island, game.defs, game.config, world.turn) == 0
    assert ships.fleet(f) == 3 * ONE
    assert stock.total(island.warehouse, "steel") == stock.total(
        traded[0].islands[1].warehouse, "steel"
    )


def test_close_turn_keeps_the_use_history_only_when_on(game, traded, on):  # noqa: F811
    world = copy.deepcopy(traded[0])
    island = world.islands[1]
    f = shipping_of(island, game.config)
    f.economy.pop(ship_exit.EXIT_USED, None)
    keep = game.config.get("trade.ship_exit.idle_turns")
    for _ in range(keep + 5):
        ships.close_turn(island, game.defs, game.config, 0, 0)
    assert len(f.economy[ship_exit.EXIT_USED]) == keep


def test_a_margin_over_the_peak_and_whole_ships_only(game, traded, on):  # noqa: F811
    old = _old(game, traded[0])
    # 直近に 2 隻が航海に出ていた: 2 × 1.25 を切り上げて 3 隻 + keep_ships(1) = 4 隻が要る
    world, island, f = _idle_island(game, traded, [[old, 5 * ONE + 400]])
    f.economy[ship_exit.EXIT_USED][5] = 2 * game.config.get("trade.ship_capacity") * ONE
    assert ship_exit.spare_ships(island, game.config, f) == ONE  # 5.4 - 4 = 1.4 → 整数の 1 隻
    f.economy["fleet"] = [[old, 4 * ONE + 900]]
    assert ship_exit.spare_ships(island, game.config, f) == 0  # 端数だけ余っても手放さない
