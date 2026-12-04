"""NPC ユーザーの頭の骨組み（hakoniwa_core/npc。2026-12-05）。

性格「標準」は標準の計画と同じ命令を出し、世界の状態を書き換えず、覚えを返す。同じ世界から同じ
命令になる。"""

from __future__ import annotations

import copy

from hakoniwa_core import autoplan, npc
from hakoniwa_core.npc.calendar import Calendar
from hakoniwa_core.state.serialize import world_to_dict
from tests.core.test_finance import game as game  # noqa: F401  （試験の部品を使い回す）
from tests.core.test_finance import warmed as warmed  # noqa: F401


def _autoplan_orders(game, world, ids):  # noqa: F811
    turn = world.turn + 1
    out = {i: list(autoplan.plan_turn(world.islands[i], game.defs, game.config, turn)) for i in ids}
    for table in (
        autoplan.plan_trade(world, game.defs, game.config),
        autoplan.plan_war(world, game.defs, game.config),
    ):
        for i, orders in table.items():
            if i in out:
                out[i] += orders
    return out


def test_standard_persona_matches_the_standard_plan(game, warmed):  # noqa: F811
    world = copy.deepcopy(warmed)
    ids = sorted(world.islands)
    plans = npc.plan_world(copy.deepcopy(world), ids, game.defs, game.config)
    expected = _autoplan_orders(game, copy.deepcopy(world), ids)
    assert {i: p.orders for i, p in plans.items()} == expected
    for p in plans.values():
        assert len(p.reasons) == len(p.orders)


def test_plan_world_leaves_the_world_as_it_was(game, warmed):  # noqa: F811
    world = copy.deepcopy(warmed)
    before = world_to_dict(world)
    npc.plan_world(world, sorted(world.islands), game.defs, game.config)
    assert world_to_dict(world) == before


def test_same_world_same_orders_and_memory(game, warmed):  # noqa: F811
    a = npc.plan_world(copy.deepcopy(warmed), sorted(warmed.islands), game.defs, game.config)
    b = npc.plan_world(copy.deepcopy(warmed), sorted(warmed.islands), game.defs, game.config)
    assert {i: (p.orders, p.memory) for i, p in a.items()} == {
        i: (p.orders, p.memory) for i, p in b.items()
    }


def test_memory_is_versioned_and_only_npc_islands_get_plans(game, warmed):  # noqa: F811
    world = copy.deepcopy(warmed)
    ids = sorted(world.islands)
    plans = npc.plan_world(world, ids[:1], game.defs, game.config)
    assert set(plans) == {ids[0]}
    memory = plans[ids[0]].memory
    assert memory["version"] == npc.MEMORY_VERSION
    assert memory["persona"] == npc.STANDARD
    assert memory["last_turn"] == world.turn + 1
    # 古い版の覚えは初めの覚えに読み替える
    world.islands[ids[0]].ext[npc.MEMORY_KEY] = {"version": -1, "persona": "nothing"}
    again = npc.plan_world(world, ids[:1], game.defs, game.config)[ids[0]].memory
    assert again["version"] == npc.MEMORY_VERSION and again["persona"] == npc.STANDARD


def test_calendar():
    assert Calendar(1).year_start and Calendar(1).quarter_start and Calendar(1).plan_start
    assert Calendar(4).quarter_start and not Calendar(4).year_start
    assert not Calendar(2).quarter_start
    assert Calendar(13).year_start and not Calendar(13).plan_start
    assert Calendar(61).plan_start
    assert Calendar(12).months_until_year_start() == 1
