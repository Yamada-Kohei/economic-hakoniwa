from __future__ import annotations

import hashlib
import json

import pytest

from hakoniwa_core.game import Game
from hakoniwa_core.measure import SCENARIOS, queue_scenario_orders
from hakoniwa_core.state import ORDER_PENDING, LogEntry, WorldState
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.state.serialize import world_to_dict
from server.game import get_game
from server.orders.models import Order
from server.turns.models import TurnLog
from server.turns.services import run_turn
from server.world.models import World
from server.world.repository import WorldRepository, create_island, order_from_row
from server.world.services import get_or_create_world


def _queue_same_orders(state: WorldState, game: Game) -> None:
    """標準の計画で作った命令を、同じ内容と DB の番号で両方の世界に並べる。"""
    before = {i.id: len(i.orders) for i in state.islands.values()}
    queue_scenario_orders(state, SCENARIOS["open"], game.defs, game.config)
    queued = [(i.id, order) for i in state.islands.values() for order in i.orders[before[i.id] :]]
    rows = Order.objects.bulk_create(
        [
            Order(island_id=island_id, seq=order.seq, kind=order.kind, payload=order.payload)
            for island_id, order in queued
        ]
    )
    for (_, order), row in zip(queued, rows, strict=True):
        order.id = row.id


def _without_negative_zero(value):
    """-0.0 を 0.0 にそろえる。PostgreSQL の jsonb は数を numeric で持つので -0.0 の符号が落ちる。

    -0.0 と 0.0 は計算では同じ値なので、保存から続けた世界の中身は変わらない。指紋（JSON の文字）
    だけが "-0.0" と "0.0" で割れるので、比べる前に両方をそろえる。
    """
    if isinstance(value, float) and value == 0.0:
        return 0.0
    if isinstance(value, dict):
        return {k: _without_negative_zero(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_without_negative_zero(v) for v in value]
    return value


def _digest(state: WorldState) -> str:
    """world_digest と同じ作りで、-0.0 だけそろえた指紋。"""
    data = json.dumps(
        _without_negative_zero(world_to_dict(state)), sort_keys=True, ensure_ascii=False
    )
    return hashlib.sha256(data.encode()).hexdigest()


def _load_for_digest(world: World) -> WorldState:
    """DB の次ターン用の状態に、指紋に入る別表の履歴を戻す。"""
    state = WorldRepository(world).load()
    completed = Order.objects.filter(island__world=world).exclude(status=ORDER_PENDING)
    for row in completed:
        state.islands[row.island_id].orders.append(order_from_row(row))
    for island in state.islands.values():
        island.orders.sort(key=lambda order: (order.seq, order.id))
    logs = TurnLog.objects.filter(island__world=world, turn=world.turn).order_by("id")
    for row in logs:
        state.islands[row.island_id].log.append(LogEntry(row.kind, row.args))
    return state


@pytest.mark.django_db
def test_db_save_resumes_open_scenario_with_the_same_turn_digests() -> None:
    world = get_or_create_world(seed=1)
    game = get_game()
    for island in generate_world(world.seed, 4, game.config, game.defs).islands.values():
        create_island(world, island)
    repo = WorldRepository(world)
    continuous = repo.load()
    checkpoint = 30

    for turn in range(1, 61):
        _queue_same_orders(continuous, game)
        game.engine.run_turn(continuous)
        if turn < checkpoint:
            continue
        if turn == checkpoint:
            repo.save(continuous)
        else:
            result = run_turn(force=True)
            assert result.ran and result.turn == turn

        restored = _load_for_digest(World.objects.get(pk=world.pk))
        assert _digest(restored) == _digest(continuous), f"ターン {turn}"
