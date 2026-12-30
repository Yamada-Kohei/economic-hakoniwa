"""次のターンに買う圏・売る圏を、書いたばかりの圏の様子で選び直す（FX-107。切り替え
trade.fresh_bloc_choice、2026-12-23 から既定は入）。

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
from tests.core.trader_helpers import ensure_trader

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
    f = ensure_trader(game, island)
    traders.entry(f, "steel").update(dir=traders.IMPORT, m=4_000, bm=2)
    traders.entry(f, "wood").update(dir=traders.EXPORT, x=3_000, bx=1)
    return world, island, f


def _rows(f):
    return {
        good: (item["dir"], item.get("x", 0), item.get("m", 0), item.get("bx"), item.get("bm"))
        for good, item in traders.goods_of(f).items()
    }


def _choose(game, island, turn=None, gone=()):  # noqa: F811
    found = traders.prospects(island, game.defs, game.config)
    return traders.choose_blocs(island, game.defs, game.config, found, turn, gone)


def test_default_is_on(game):  # noqa: F811
    assert game.config.get("trade.fresh_bloc_choice") is True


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


@pytest.mark.parametrize("fresh", [True, False])
@pytest.mark.parametrize("economy", ["market", "planned"])
def test_a_fully_embargoed_bloc_comes_last(game, warmed, monkeypatch, economy, fresh):  # noqa: F811
    """どの加盟国とも禁輸の圏では、買いも売りも約定しない。安く買える・高く売れる圏でも後回しに
    して、ほかの圏を選ぶ。切なら今までの選び方のまま。どの圏とも禁輸なら、選び方は禁輸のないときと
    同じ（選べる圏が 1 つの島の商社も、その圏に出し続ける）。"""
    monkeypatch.setitem(game.config.raw["trade"], "fresh_bloc_choice", fresh)
    _, island, _ = _scene(game, warmed, economy)
    state = island_state(island)["blocs"]
    state["2"]["supply"] = ["steel"]  # 鋼鉄は圏 2 のほうが安く、木材も圏 2 のほうが高い

    def chosen():
        found = traders.prospects(island, game.defs, game.config)
        return found["steel"].import_bloc, found["wood"].export_bloc

    assert chosen() == (2, 2)
    state["2"]["embargoed"] = ["steel", "wood"]
    assert chosen() == ((1, 1) if fresh else (2, 2))
    state["1"]["embargoed"] = ["steel", "wood"]
    assert chosen() == (2, 2)
    del state["1"]
    assert chosen() == (2, 2)


@pytest.mark.parametrize("fresh", [True, False])
def test_an_open_bloc_without_supply_beats_an_embargoed_one(game, warmed, monkeypatch, fresh):  # noqa: F811
    """開いている圏は、前のターンに売りがなくても、待てば売りが出ることがある。どの加盟国とも禁輸の
    圏は、売りがあっても安くても約定しないので、その後にする。どの圏とも禁輸なら、売りのあった圏を先に
    選ぶ今までの順のまま（ネオンの見直し #9786）。"""
    monkeypatch.setitem(game.config.raw["trade"], "fresh_bloc_choice", fresh)
    _, island, _ = _scene(game, warmed)
    state = island_state(island)["blocs"]

    def chosen():
        return traders.prospects(island, game.defs, game.config)["steel"].import_bloc

    state["1"]["supply"], state["2"]["embargoed"] = [], ["steel"]
    for supply in ([], ["steel"]):  # 値段は圏 2 のほうが安い
        state["2"]["supply"] = supply
        assert chosen() == (1 if fresh else 2)
    state["1"].update(supply=["steel"], embargoed=["steel"])
    state["2"]["supply"] = []
    assert chosen() == 1


def test_exports_leave_the_bloc_that_shut_them_out(game, warmed, monkeypatch):  # noqa: F811
    """荷を売りに出した圏がどの加盟国とも禁輸になれば、売れ残った荷もほかの圏へ出し直す。"""
    monkeypatch.setitem(game.config.raw["trade"], "fresh_bloc_choice", True)
    _, island, f = _scene(game, warmed)
    traders.entry(f, "wood")["held"] = [500, 500]
    island_state(island)["blocs"]["1"]["embargoed"] = ["wood"]
    _choose(game, island)
    assert _rows(f)["wood"][3] == 2


def test_a_halted_trader_keeps_its_blocs(game, warmed):  # noqa: F811
    """暴動・災害・占領で止まっている商社は選び直さない（狙う量の見直しと同じ。FX-51）。"""
    world, island, f = _scene(game, warmed)
    f.ext["halted_until"] = world.turn
    before = _rows(f)
    _choose(game, island, world.turn)
    assert _rows(f) == before


def test_a_halted_trader_forgets_only_the_bloc_it_left(game, warmed):  # noqa: F811
    """止まっている商社の欄にも、抜けた圏は残さない（W-388）。残っている圏は選び直さない。最後の圏を
    抜けた島の商社にも残らない。"""
    world, island, f = _scene(game, warmed)
    f.ext["halted_until"] = world.turn
    state = island_state(island)["blocs"]
    state["3"] = _bloc(island.id, ["steel"], {"wood": state["2"]["prices"]["wood"] * 2})
    del state["2"]
    traders.entry(f, "steel")["bx"] = 2
    _choose(game, island, world.turn, gone={2})
    rows = _rows(f)
    assert rows["steel"][3:] == (1, 1)  # どちらも圏 2 だった
    assert rows["wood"][3] == 1  # 圏 3 のほうが高いが、止まっている間は替えない
    state.clear()
    _choose(game, island, world.turn, gone={1, 3})
    assert {row[3:] for row in _rows(f).values()} == {(None, None)}


def test_one_bloc_changes_nothing(game, warmed):  # noqa: F811
    """圏が 1 つの島で、商社がその圏だけを使っていれば、見込みも出し直さない。"""
    _, island, f = _scene(game, warmed)
    del island_state(island)["blocs"]["2"]
    traders.entry(f, "steel")["bm"] = 1
    before = _rows(f)
    found = traders.prospects(island, game.defs, game.config)
    assert traders.choose_blocs(island, game.defs, game.config, found) is found
    assert _rows(f) == before


def test_a_bloc_that_is_gone_is_dropped_at_once(game, warmed):  # noqa: F811
    """圏を抜けた・圏がなくなったターンは、残りの圏が 1 つでも、すぐその圏へ替える。"""
    _, island, f = _scene(game, warmed)
    del island_state(island)["blocs"]["2"]
    traders.entry(f, "steel")["bx"] = 2  # 輸入の荷でも、輸出し直す圏に使うことがある（resale_bloc）
    _choose(game, island, gone={2})
    assert _rows(f)["steel"][3:] == (1, 1)  # 買う圏は 2 だった
    _, island, f = _scene(game, warmed)
    del island_state(island)["blocs"]["1"]
    _choose(game, island)
    assert _rows(f)["wood"][3] == 2  # 売る圏は 1 だった


def _overlap(world):
    """1 つの圏の加盟国をそのまま入れた 2 つ目の圏を足す（どの島も 2 つの圏に入る）。1 つ目の圏の
    代表でない国を代表にし、その国の通貨を決済通貨にする。"""
    [bloc] = blocs.blocs(world)
    other = copy.deepcopy(bloc)
    rep = next(m for m in bloc["members"] if m != bloc["rep"])
    other.update(id=SECOND_ID, name="second", currency=rep, rep=rep)
    blocs.blocs(world).append(other)


def _seesaw(monkeypatch):
    """島に書く圏の様子で、どの財も、売りのある圏をターンごとに 2 つの圏の間で入れ替える（育った
    世界で、たまたま入れ替わるのを待たない）。"""
    from hakoniwa_core.modules.trade import _Round

    write = _Round._view

    def view(self, bloc, island_id, here):
        seen = write(self, bloc, island_id, here)
        sells = (bloc["id"] == SECOND_ID) == bool(self.turn % 2)
        seen["supply"] = sorted(seen["prices"]) if sells else []
        return seen

    monkeypatch.setattr(_Round, "_view", view)


def _stale(game, world):  # noqa: F811
    """次のターンに買う圏が、いまの圏の様子で選ぶ圏と食い違う注文の数と、輸入の注文の数。計画経済の
    島は、輸出の計画（PL-62）で払える決済通貨が替わるので、計画を立てる時に見る（下の試験）。"""
    stale = total = 0
    for island in world.islands.values():
        if traders.is_planned(island):
            continue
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
    _seesaw(monkeypatch)
    old, new = copy.deepcopy(traded[0]), copy.deepcopy(traded[0])
    _overlap(old)
    _overlap(new)
    stale, total = _run(game, new, TURNS, True, monkeypatch)
    assert total > 0 and stale == 0
    stale, total = _run(game, old, TURNS, False, monkeypatch)
    assert total > 0 and stale > 0


def test_the_export_plan_sees_the_new_blocs(game, traded, monkeypatch):  # noqa: F811
    """計画経済の島の輸出の計画（PL-62）は、選び直した後の圏を読む（稼ぐ通貨と、輸入の荷に取って
    おく重さを、次のターンに注文を出す圏で数える）。売りのある圏がターンごとに入れ替わる中で見る。"""
    from hakoniwa_core.modules import trade as trade_stage

    seen = []
    update = trade_stage.export_plan.update

    def spy(world, island, defs, config, turn, *args):
        if traders.is_planned(island):
            found = traders.prospects(island, defs, config)
            for f in traders_of(island, config, turn):
                for good, item in traders.goods_of(f).items():
                    p = found.get(good)
                    if item.get("dir") == traders.IMPORT and p and p.import_bloc is not None:
                        seen.append(item["bm"] == p.import_bloc)
        update(world, island, defs, config, turn, *args)

    monkeypatch.setattr(trade_stage.export_plan, "update", spy)
    _seesaw(monkeypatch)
    for fresh in (True, False):
        world = copy.deepcopy(traded[0])
        _overlap(world)
        seen.clear()
        _run(game, world, TURNS, fresh, monkeypatch)
        assert seen and all(seen) is fresh


def test_leaving_a_bloc_leaves_no_trace_of_it(game, traded, monkeypatch):  # noqa: F811
    """2 つの圏の 1 つを抜けた島の商社には、抜けたターンの終わりに、抜けた圏が残らない（圏の外から
    買う道 W-324 は切って、選べる圏を 1 つにする）。"""
    monkeypatch.setitem(game.config.raw["trade"], "far_import", False)
    world = copy.deepcopy(traded[0])
    _overlap(world)
    _run(game, world, 2, True, monkeypatch)
    second = blocs.find(world, SECOND_ID)
    second["leaving"] = [m for m in second["members"] if m != second["rep"]]
    left = list(second["leaving"])
    # 抜ける前の鋼鉄の売りは第 2 圏だけ。狙う量の見直しでも前月の様子なら
    # 第 2 圏を選ぶので、抜けた後の選び直しが必要になる。
    assert left
    for island_id in left:
        island = world.islands[island_id]
        f = ensure_trader(game, island, world.turn + 1)
        for key, view in traders.views(island).items():
            if int(key) == SECOND_ID:
                view["prices"]["steel"] = island.economy.prices["steel"] // 2
                view["supply"] = ["steel"]
            else:
                view["supply"] = [g for g in view["supply"] if g != "steel"]
        # 使っていない向きの欄（bx）にも、抜ける圏を残しておく
        item = traders.entry(f, "steel")
        item.update(dir=traders.IMPORT, m=4000, x=0, bm=SECOND_ID, bx=SECOND_ID)
    _run(game, world, 1, True, monkeypatch)
    for island_id in left:
        island = world.islands[island_id]
        assert str(SECOND_ID) not in traders.views(island)
        firms = traders_of(island, game.config, world.turn)
        assert any("steel" in traders.goods_of(f) for f in firms)
        for f in firms:
            for _, _, _, bx, bm in _rows(f).values():  # 使っていない向きの欄にも残らない
                assert SECOND_ID not in (bx, bm)


@pytest.mark.parametrize("far", [False, True])
def test_a_left_bloc_goes_even_without_another_choice(game, warmed, far):  # noqa: F811
    """圏 2 を抜けて、残った圏 1 に値段のない財（選べる圏がない）でも、圏 2 は残らない。圏の外の圏に
    なった圏 2 に鋼鉄の売りがあれば（far。W-324）、鋼鉄の買う圏としてだけ残り、売りのない木材の欄
    には残らない。"""
    world, island, f = _scene(game, warmed)
    state = island_state(island)
    gone = state["blocs"].pop("2")
    state["blocs"]["1"]["prices"] = {}
    traders.entry(f, "steel").update(bx=2)
    traders.entry(f, "wood").update(bx=2, bm=2)
    if far:
        gone["supply"] = ["steel"]
        state["far_blocs"] = {"2": gone}
    _choose(game, island, gone={2})
    rows = _rows(f)
    assert rows["steel"][3:] == (None, 2 if far else None)
    assert rows["wood"][3:] == (None, None)
    # 狙う量と向きは変えない
    assert rows["steel"][:3] == (traders.IMPORT, 0, 4_000)
    assert rows["wood"][:3] == (traders.EXPORT, 3_000, 0)


def test_leaving_the_last_bloc_leaves_nothing(game, warmed):  # noqa: F811
    """最後の圏を抜けて見込みが空になった島の商社にも、抜けた圏は残らない。"""
    _, island, f = _scene(game, warmed)
    island_state(island)["blocs"] = {}
    traders.entry(f, "steel").update(bx=1)
    traders.entry(f, "wood").update(bm=2)
    assert _choose(game, island, gone={1, 2}) == {}
    assert {row[3:] for row in _rows(f).values()} == {(None, None)}


def test_an_outside_bloc_stays_while_its_sellers_rest(game, warmed):  # noqa: F811
    """抜けた圏と違い、圏の外から買う圏（W-324）は、ほかに選べる圏がなければ、売りが 1 か月消えた
    だけでは消さない（圏を抜けない世界の計算を変えない）。"""
    _, island, f = _scene(game, warmed)
    state = island_state(island)
    del state["blocs"]["2"]
    state["blocs"]["1"]["prices"] = {}
    _choose(game, island)
    assert _rows(f)["steel"][4] == 2


def test_a_world_with_one_bloc_is_unchanged(game, traded, monkeypatch):  # noqa: F811
    """どの島も圏が 1 つの世界（測りの標準の世界）では、入れても計算は 1 つも変わらない。"""
    old, new = copy.deepcopy(traded[0]), copy.deepcopy(traded[0])
    _run(game, old, TURNS, False, monkeypatch)
    _run(game, new, TURNS, True, monkeypatch)
    assert world_digest(old) == world_digest(new)
