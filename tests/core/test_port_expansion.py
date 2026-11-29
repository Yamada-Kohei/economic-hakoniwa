"""港の建て増しと 2 つ目の港（W-310。会議 2026-11-29「港の建て増しと荷役の投資」）。

- 港は国に 2 つまで建てられ、1 つは規模 3 まで建て増せる。2 回目の建て増しは資材と人手が 1.5 倍
- 扱える量は島の港を合わせた 1 つの枠。1 港を規模 2 にしても、2 港にしても同じ
- 扱った量（働く人を決める記録）と港の使用料は、扱える量で分ける
"""

from __future__ import annotations

import copy

from hakoniwa_core import facilities as fac
from hakoniwa_core.modules.construction import start_expansion
from hakoniwa_core.trade import ports_of, ships
from hakoniwa_core.units import QUANTITY_SCALE
from tests.core.test_port_lookup import _island, _more
from tests.core.test_trade import _context, game, traded  # noqa: F401


def _port(island, config):
    return ports_of(island, config)[0]


def test_port_can_be_expanded_to_size_three(game, traded):  # noqa: F811
    _, island = _island(game, traded)
    port = _port(island, game.config)
    assert fac.max_size(game.defs, port.kind) == 3
    assert fac.expansion_problem(game.defs, island, port) is None
    port.ext[fac.SIZE] = 3
    assert fac.expansion_problem(game.defs, island, port)[0] == "reason_expand_full"


def test_second_expansion_costs_half_again(game, traded):  # noqa: F811
    world, island = _island(game, traded)
    port = _port(island, game.config)
    base = game.defs.facilities[port.kind]["construction"]
    ctx = _context(game, world)
    first = start_expansion(island, ctx, port)
    assert fac.materials_of(game.defs, first) == base["materials"]
    assert fac.construction_labor(game.defs, first) == base["labor"]
    # 1 回目の工事中に 2 回目を始めると、2 回目の倍率になる
    second = start_expansion(island, ctx, port)
    assert fac.materials_of(game.defs, second) == {
        g: round(q * 1.5) for g, q in base["materials"].items()
    }
    assert fac.construction_labor(game.defs, second) == round(base["labor"] * 1.5)


def test_two_ports_share_one_room_like_one_port_of_size_two(game, traded):  # noqa: F811
    _, island = _island(game, traded)
    port = _port(island, game.config)
    one = game.config.get("trade.port_capacity")
    port.ext[fac.SIZE] = 2
    assert ships.island_capacity(island, game.config) == 2 * one
    used = {"port_used": {island.id: one * ships.MILLI * 3 // 2}}
    expanded = ships.port_room(island, game.config, used)
    port.ext.pop(fac.SIZE)
    (other,) = _more(island, port, 1)
    other.x += 1
    assert ships.island_capacity(island, game.config) == 2 * one
    assert ships.port_room(island, game.config, used) == expanded == one * ships.MILLI // 2


def test_handled_cargo_is_split_by_capacity(game, traded):  # noqa: F811
    _, island = _island(game, traded)
    port = _port(island, game.config)
    port.ext[fac.SIZE] = 2
    (other,) = _more(island, port, 1)
    other.ext.pop(fac.SIZE)
    other.economy["handled"] = []
    port.economy["handled"] = []
    ships.close_port(island, game.config, 30 * QUANTITY_SCALE + 1)
    assert port.economy["handled"] == [20 * QUANTITY_SCALE + 1]
    assert other.economy["handled"] == [10 * QUANTITY_SCALE]


def test_a_stopped_port_gives_no_room(game, traded):  # noqa: F811
    _, island = _island(game, traded)
    port = _port(island, game.config)
    alone = ships.island_capacity(island, game.config)
    (other,) = _more(island, port, 1)
    assert ships.island_capacity(island, game.config) == 2 * alone
    other.built = False
    assert ships.island_capacity(island, game.config) == alone
    island_copy = copy.deepcopy(island)
    for f in ports_of(island_copy, game.config):
        f.built = False
    assert ships.port_room(island_copy, game.config, {}) == 0
