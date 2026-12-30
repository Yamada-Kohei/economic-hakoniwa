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


def _stop_other_works(island, site):
    """ほかの工事を止める。建設の段だけをじかに回すので、ほかの工事が仕上がると、雇用の段が取り置いて
    いない賃金を払おうとする（labor.pay_finishing_crew）。"""
    for f in island.facilities:
        if not f.built and f is not site:
            f.workers = 0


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


def test_a_stopped_port_gives_no_room(game, traded, monkeypatch):  # noqa: F811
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
    # 港が全部止まった島は、はしけ（trade.lighter、12-06 から既定は入）の分だけ。切なら 0
    lighter = game.config.get("trade.lighter.capacity") * QUANTITY_SCALE
    assert ships.port_room(island_copy, game.config, {}) in (0, lighter)
    monkeypatch.setitem(game.config.raw["trade"]["lighter"], "enabled", False)
    assert ships.port_room(island_copy, game.config, {}) == 0


def _cargo(island, ids, load, turn):
    """island に今のターンに着く、重さ load の石炭の荷（国の倉庫に下ろす）。"""
    return [
        {
            "id": i,
            "kind": "market",
            "ref": 0,
            "from": island.id,
            "to": island.id,
            "facility": None,
            "good": "coal",
            "batches": [[turn, QUANTITY_SCALE]],
            "load": load,
            "loaded": turn,
            "arrive": turn,
            "ship": False,
            "oneway": 1,
        }
        for i in ids
    ]


def _unloaded(world, game, island, loaded, cargo_loads):  # noqa: F811
    """先に loaded を積んだ後で、荷 cargo_loads を下ろすターンと、次のターン。下ろせずに残った荷の
    番号をターンごとに返す。"""
    from hakoniwa_core.modules import trade as trade_stage

    ctx = _context(game, world)
    first = trade_stage._Round(world, ctx)
    first.state["shipments"] = _cargo(island, [101, 102, 103], cargo_loads, ctx.turn)
    first.islands[island.id].port_used = loaded
    first._unload()
    left_first = [s["id"] for s in first.state["shipments"]]
    second = trade_stage._Round(world, ctx)
    second._unload()
    return left_first, [s["id"] for s in second.state["shipments"]]


def test_shared_room_is_the_same_for_a_bigger_port_and_two_ports(game, traded):  # noqa: F811
    """会議の表: 枠の 6 割を積んだ後に、枠の 2 割ずつの荷を 3 つ下ろすと、2 つが下りて 1 つは次の
    ターンに 1 回だけ下りる。規模 2 の 1 港でも、規模 1 の 2 港でも同じ。"""
    one = game.config.get("trade.port_capacity") * ships.MILLI
    pool = 2 * one
    results = []
    for two_ports in (False, True):
        world, island = _island(game, copy.deepcopy(traded))
        port = _port(island, game.config)
        if two_ports:
            (other,) = _more(island, port, 1)
            other.x += 1
        else:
            port.ext[fac.SIZE] = 2
        results.append(_unloaded(world, game, island, pool * 6 // 10, pool * 2 // 10))
    assert results[0] == results[1] == ([103], [])


def test_crane_raises_the_port_capacity_once(game, traded):  # noqa: F811
    """荷役のクレーン（W-310）: 1 つの港に 1 回。済むと扱える量が 1.25 倍。規模の建て増しには
    数えない。"""
    from hakoniwa_core.modules.construction import _merge_expansion

    world, island = _island(game, traded)
    port = _port(island, game.config)
    ctx = _context(game, world)
    before = ships.port_capacity(game.config, port)
    assert fac.crane_problem(game.defs, island, port.x, port.y) is None
    site = start_expansion(island, ctx, port, crane=True)
    spec = game.defs.facilities[port.kind]["crane"]
    assert fac.materials_of(game.defs, site) == spec["materials"]
    assert fac.construction_labor(game.defs, site) == spec["labor"]
    assert fac.pending_expansions(island, port) == 0
    assert fac.crane_problem(game.defs, island, port.x, port.y)[0] == "reason_crane_done"
    site.built = True
    _merge_expansion(island, site, ctx)
    assert site not in island.facilities
    assert ships.port_capacity(game.config, port) == round(before * 1.25)
    assert fac.size_of(port) == 1


def test_crane_takes_the_turns_of_its_own_definition(game, traded):  # noqa: F811
    # 全員と資材がそろえば、クレーンの工期（3 ターン）で済む。前は進みを港の工事の人手（500 人）で
    # 数えていたので、クレーンの人手（300 人）がそろっても 1 ターンに 6 割で、5 ターンかかった
    from hakoniwa_core.modules.construction import Construction

    world, island = _island(game, traded)
    port = _port(island, game.config)
    ctx = _context(game, world)
    site = start_expansion(island, ctx, port, crane=True)
    spec = game.defs.facilities[port.kind]["crane"]
    site.stock = {g: [[0, q]] for g, q in spec["materials"].items()}
    _stop_other_works(island, site)
    turns = 0
    while site in island.facilities:
        site.workers = fac.construction_labor(game.defs, site)
        Construction().run_island(island, ctx)
        turns += 1
    assert turns == spec["turns"] == 3
    assert port.ext[fac.CRANE]


def test_second_expansion_slows_down_when_a_part_of_the_crew_is_missing(game, traded):  # noqa: F811
    # 2 回目の建て増しは人手が 1.5 倍（W-310）。3 分の 2 しか集まらない月は、3 分の 2 だけ進む。
    # 前は進みを 1 回目の人手で数えていたので、3 分の 2 でも全速で進んだ（W-431）
    from hakoniwa_core.modules.construction import Construction

    world, island = _island(game, traded)
    port = _port(island, game.config)
    ctx = _context(game, world)
    port.ext[fac.SIZE] = 2
    site = start_expansion(island, ctx, port)
    site.stock = {g: [[0, q]] for g, q in fac.materials_of(game.defs, site).items()}
    _stop_other_works(island, site)
    crew = fac.construction_labor(game.defs, site)
    site.workers = crew * 2 // 3
    Construction().run_island(island, ctx)
    assert site.progress == fac.FULL * site.workers // crew < fac.FULL
    before = site.progress
    site.workers = crew  # 全員そろえば、1 ターンに 1 ターン分
    Construction().run_island(island, ctx)
    assert site.progress == before + fac.FULL


def test_crane_materials_use_the_same_units_as_construction(game):  # noqa: F811
    """公開世界 #31/21: クレーンの資材が 1000 分の 1 のまま（機械 0.1 台・鋼鉄 0.2 トン）だった。"""
    crane = game.defs.facilities["port"]["crane"]["materials"]
    assert crane == {"machinery": 2000, "steel": 8000}
