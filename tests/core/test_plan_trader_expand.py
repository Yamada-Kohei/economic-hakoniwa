"""FX-137（台帳 W-482）: 国営の商社を命令「建設」で建て増せるようにし、扱える重さがいっぱいの月が
続けば、計画経済の島の標準の計画がその命令を出す（trade.plan_trader_expand）。

前は、民営の 2 社目が開く線（FX-22）も建て増し（W-308）も計画経済の島を外していて、国営の商社は
いつまでも 1 社・規模 1 だった。輸出入が増えるといっぱいになり、財の名前の順で後ろの財の輸出が
押し出された。
"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core import autoplan
from hakoniwa_core import facilities as fac
from hakoniwa_core.config import default_config_path, load_config
from hakoniwa_core.dates import world_calendar
from hakoniwa_core.defs import load_defs
from hakoniwa_core.game import Game
from hakoniwa_core.modules import build_registry
from hakoniwa_core.modules.construction import _merge_expansion, build, check_build
from hakoniwa_core.registry import OrderFailed
from hakoniwa_core.state import OWNER_PRIVATE, OWNER_STATE
from hakoniwa_core.trade import setup as trade_setup
from hakoniwa_core.trade import traders
from hakoniwa_core.turn import Engine
from tests.core.test_trade import _context


def _game(on: bool) -> Game:
    config = load_config(default_config_path())
    config.raw["trade"]["plan_trader_expand"] = on
    defs = load_defs(config)
    registry = build_registry(defs)
    return Game(config, defs, registry, Engine(defs, config, registry), world_calendar(config))


@pytest.fixture(scope="module")
def game():
    return _game(True)


@pytest.fixture(scope="module")
def plain():
    return _game(False)


@pytest.fixture
def busy(six_islands_30, game):
    """標準の計画で 30 ターン回した 6 島のうち、計画経済の島の国営の商社が、扱える重さの 9 割を
    1 年扱い続けた形。"""
    world = copy.deepcopy(six_islands_30)
    for island in world.islands.values():
        working = traders.traders_of(island, game.config, world.turn)
        if island.regime["economy"] != "planned" or not working:
            continue
        f = working[0]
        assert f.owner == OWNER_STATE and fac.size_of(f) == 1
        carry(game, f, 0.9)
        return world, island, f
    raise AssertionError("計画経済の島に商社がない")


def carry(game, f, share, turns=None):
    """直近 turns ターン（書かなければ見る長さいっぱい）、扱える重さの share を扱った記録。"""
    turns = game.config.get("trade.entry_turns") if turns is None else turns
    moved = round(traders.capacity(game.config, f) * share)
    traders.state_of(f)["volume"] = [moved] * turns


def wants(game, island) -> bool:
    """標準の計画が、商社の建て増しを候補に挙げるか。"""
    kind = game.config.get("trade.trader_facility")
    return any(k == kind for k, _ in autoplan._candidates(island, game.defs, game.config, 100))


def order(f) -> dict:
    return {"facility": f.kind, "x": f.x, "y": f.y}


def test_a_state_trader_grows_once_by_the_build_order(game, busy):
    """ほかの国営の施設と同じく、建っているマスへの命令「建設」で建て増す。お金は国の建設の予算。"""
    world, island, f = busy
    check_build(island, order(f), game.defs)
    build(island, order(f), _context(game, world))
    site = island.facilities[-1]
    assert fac.expansion_of(site) == f.id and site.owner == OWNER_STATE
    assert "private_entry" not in site.ext  # 持ち主の出資も融資もない
    one = traders.capacity(game.config, f)
    _merge_expansion(island, site, _context(game, world))
    assert traders.capacity(game.config, f) == 2 * one
    with pytest.raises(OrderFailed) as full:
        check_build(island, order(f), game.defs)
    assert full.value.args[0] == "reason_expand_full"  # trade.trader_max_size まで


def test_the_order_is_refused_while_the_switch_is_off(plain, busy):
    _, island, f = busy
    with pytest.raises(OrderFailed) as refused:
        check_build(island, order(f), plain.defs)
    assert refused.value.args[0] == "reason_cannot_expand"
    assert "state_max_size" not in plain.defs.facilities[f.kind]
    assert autoplan._busy_trader(island, plain.defs, plain.config) is None
    assert not wants(plain, island)


def test_the_plan_orders_it_after_a_year_of_heavy_use(game, busy):
    _, island, f = busy
    assert autoplan._busy_trader(island, game.defs, game.config) is f and wants(game, island)
    assert autoplan._site_for(island, game.defs, game.config, f.kind, "default") == (f.x, f.y)
    carry(game, f, game.config.get("trade.entry_threshold"))  # 線ちょうどは超えていない
    assert not wants(game, island)
    carry(game, f, 1.0, turns=game.config.get("trade.entry_turns") - 1)
    assert not wants(game, island)


def test_the_plan_asks_once_and_only_in_planned_economies(game, busy):
    world, island, f = busy
    island.regime["economy"] = "mixed"  # 国営でも、取り逃した儲けで見る W-308 の側
    assert not wants(game, island)
    island.regime["economy"] = "planned"
    build(island, order(f), _context(game, world))
    assert not wants(game, island)  # 工事中は重ねて頼まない


def test_a_private_trader_is_left_to_grow_by_itself(game, busy):
    world, island, f = busy
    f.owner = OWNER_PRIVATE  # 計画経済に変わったばかりで、まだ国有化していない
    assert not wants(game, island)
    with pytest.raises(OrderFailed):
        check_build(island, order(f), game.defs)


def test_the_planned_economy_does_not_build_without_an_order(game, busy):
    """参入と撤退の段（W-308）は、今までどおり計画経済の島の商社を建て増さない。"""
    world, island, f = busy
    traders.state_of(f)["missed_cap"] = [[10**9, 1]] * game.config.get("trade.entry_turns")
    lend = pytest.fail
    grown = trade_setup.expand(island, _context(game, world), True, lend, lambda f: True)
    assert grown is None
