"""次のターンに買う圏・売る圏を、書いたばかりの圏の様子で選び直す（FX-107。切り替え
trade.fresh_bloc_choice、既定は切）。

商社の圏は、貿易の段が圏の様子を書く前に選ぶので、切では次のターンの注文が 2 つ前のターンの様子で
選んだ圏に出る。2 つ以上の圏に入っている島だけで効き、圏が 1 つの島では何も変わらない。"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core.autoplan import plan_turn, queue_orders
from hakoniwa_core.modules.trade import check
from hakoniwa_core.simulate import world_digest
from hakoniwa_core.trade import blocs, island_state, traders, traders_of
from hakoniwa_core.trade import money as fxmoney
from tests.core.test_finance import island_of
from tests.core.test_finance import warmed as warmed  # noqa: F401  （試験の部品を使い回す）
from tests.core.test_trade import game, traded  # noqa: F401

TURNS = 6
SECOND_ID = 99


def _bloc(currency: int, supply: list[str], prices: dict[str, int]) -> dict:
    return {
        "name": "圏",
        "currency": currency,
        "members": 2,
        "rep": currency,
        "cells": 2,
        "prices": prices,
        "supply": supply,
        "short": [],
    }


def _scene(game, warmed, economy="market"):  # noqa: F811
    """圏 1・2（決済通貨はどちらも島の通貨）に入った島と、輸入の荷（鋼鉄）と輸出の荷（木材）を扱う
    商社。先月は圏 2 で買い、圏 1 で売っていた。今月は、鋼鉄の売りは圏 1 だけにあり、木材は圏 2 の
    ほうが高い。"""
    world = copy.deepcopy(warmed)
    island = island_of(world, economy)
    steel, wood = island.economy.prices["steel"], island.economy.prices["wood"]
    state = island_state(island)
    state.pop("far_blocs", None)
    state["blocs"] = {
        "1": _bloc(island.id, ["steel"], {"steel": steel // 2, "wood": wood * 4}),
        "2": _bloc(island.id, [], {"steel": steel // 4, "wood": wood * 8}),
    }
    for f in traders_of(island, game.config):
        traders.goods_of(f).clear()
    f = traders_of(island, game.config)[0]
    traders.entry(f, "steel").update(dir=traders.IMPORT, m=4_000, bm=2)
    traders.entry(f, "wood").update(dir=traders.EXPORT, x=3_000, bx=1)
    return world, island, f


def _rows(f):
    return {
        good: (item["dir"], item.get("x", 0), item.get("m", 0), item.get("bx"), item.get("bm"))
        for good, item in traders.goods_of(f).items()
    }


def _choose(game, island, turn=None):  # noqa: F811
    found = traders.prospects(island, game.defs, game.config)
    return traders.choose_blocs(island, game.defs, game.config, found, turn)


def test_default_is_off(game):  # noqa: F811
    assert game.config.get("trade.fresh_bloc_choice") is False


@pytest.mark.parametrize("economy", ["market", "planned"])
def test_the_blocs_follow_the_views_just_written(game, warmed, economy):  # noqa: F811
    """買う圏は今月売りのあった圏へ、売る圏は一番高く売れる圏へ移る。向きと狙う量は変えない。計画
    経済の島の商社も同じ。"""
    _, island, f = _scene(game, warmed, economy)
    _choose(game, island)
    rows = _rows(f)
    assert rows["steel"] == (traders.IMPORT, 0, 4_000, None, 1)
    assert rows["wood"] == (traders.EXPORT, 3_000, 0, 2, None)


def test_unsold_exports_stay_in_the_bloc_they_were_offered_in(game, warmed):  # noqa: F811
    """売れ残った荷がある間は、その荷を売りに出した圏で売り続ける（今の選び方のまま）。"""
    _, island, f = _scene(game, warmed)
    traders.entry(f, "wood")["held"] = [500, 500]
    _choose(game, island)
    assert _rows(f)["wood"][3] == 1


def test_a_halted_trader_keeps_its_blocs(game, warmed):  # noqa: F811
    """暴動・災害・占領で止まっている商社は選び直さない（狙う量の見直しと同じ。FX-51）。"""
    world, island, f = _scene(game, warmed)
    f.ext["halted_until"] = world.turn
    before = _rows(f)
    _choose(game, island, world.turn)
    assert _rows(f) == before


def test_one_bloc_changes_nothing(game, warmed):  # noqa: F811
    """選べる圏が 1 つの島では、選び直さない（なくなった圏の番号もそのまま残る。update_targets が
    次に直す）。"""
    _, island, f = _scene(game, warmed)
    del island_state(island)["blocs"]["2"]
    before = _rows(f)
    _choose(game, island)
    assert _rows(f) == before


def _overlap(world):
    """1 つの圏の加盟国をそのまま入れた 2 つ目の圏を足す（どの島も 2 つの圏に入る）。1 つ目の圏の
    代表でない国を代表にし、その国の通貨を決済通貨にする。"""
    [bloc] = blocs.blocs(world)
    other = copy.deepcopy(bloc)
    rep = next(m for m in bloc["members"] if m != bloc["rep"])
    other.update(id=SECOND_ID, name="second", currency=rep, rep=rep)
    blocs.blocs(world).append(other)


def _stale(game, world):  # noqa: F811
    """次のターンに買う圏が、いまの圏の様子で選ぶ圏と食い違う注文の数と、輸入の注文の数。"""
    stale = total = 0
    for island in world.islands.values():
        found = traders.prospects(island, game.defs, game.config)
        for f in traders_of(island, game.config, world.turn):
            for good, item in traders.goods_of(f).items():
                p = found.get(good)
                if item.get("dir") != traders.IMPORT or not item["m"] or p is None:
                    continue
                if p.import_bloc is None:
                    continue
                total += 1
                stale += item["bm"] != p.import_bloc
    return stale, total


def _run(game, world, turns, fresh, monkeypatch):  # noqa: F811
    monkeypatch.setitem(game.config.raw["trade"], "fresh_bloc_choice", fresh)
    stale = total = 0
    for _ in range(turns):
        for island in world.islands.values():
            queue_orders(island, plan_turn(island, game.defs, game.config, world.turn + 1))
        game.engine.run_turn(world)
        assert check(world) == []
        assert fxmoney.reconcile(world) == []
        s, t = _stale(game, world)
        stale, total = stale + s, total + t
    return stale, total


def test_the_trade_stage_leaves_no_stale_bloc(game, traded, monkeypatch):  # noqa: F811
    """貿易の段を通すと、入なら次のターンの輸入の注文はどれも、書いたばかりの圏の様子で選ぶ圏に出る。
    切では、先月の様子で選んだ圏が残る注文がある。"""
    old, new = copy.deepcopy(traded[0]), copy.deepcopy(traded[0])
    _overlap(old)
    _overlap(new)
    stale, total = _run(game, new, TURNS, True, monkeypatch)
    assert total > 0 and stale == 0
    stale, total = _run(game, old, TURNS, False, monkeypatch)
    assert total > 0 and stale > 0


def test_a_world_with_one_bloc_is_unchanged(game, traded, monkeypatch):  # noqa: F811
    """どの島も圏が 1 つの世界（測りの標準の世界）では、入れても計算は 1 つも変わらない。"""
    old, new = copy.deepcopy(traded[0]), copy.deepcopy(traded[0])
    _run(game, old, TURNS, False, monkeypatch)
    _run(game, new, TURNS, True, monkeypatch)
    assert world_digest(old) == world_digest(new)
