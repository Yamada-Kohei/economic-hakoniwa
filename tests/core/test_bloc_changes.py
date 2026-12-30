"""貿易圏の同名作成（W-373）と決済通貨の変更（W-370）。"""

from __future__ import annotations

from copy import deepcopy

import pytest

from hakoniwa_core import autoplan, ledger
from hakoniwa_core.economy import entity_of
from hakoniwa_core.game import load_game
from hakoniwa_core.modules import trade
from hakoniwa_core.state import ORDER_DONE, ORDER_FAILED
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.trade import (
    blocs,
    fx,
    island_state,
    setup,
    ships,
    traders,
    traders_of,
    world_state,
)
from hakoniwa_core.units import BASIS, QUANTITY_SCALE
from tests.core.test_trade import _context

TAKEN = "reason_bloc_name_taken"


@pytest.fixture(scope="module")
def game():
    return load_game()


@pytest.fixture
def world(game):
    world = generate_world(7, 4, game.config, game.defs)
    for island in world.islands.values():
        setup.prepare(island, game.defs, game.config, world.turn)
    return world


@pytest.mark.parametrize("name", ["Sea A", "Ｓｅａ Ａ", "sEA a", "  Sea A　", "Sea　   A"])
def test_duplicate_bloc_name(game, world, name):
    blocs.create(world, world.islands[1], "Sea A", False, 0)
    autoplan.queue_orders(world.islands[2], [("create_bloc", {"name": name})])
    game.engine.run_turn(world)
    (order,) = world.islands[2].orders
    assert (order.status, order.reason) == (ORDER_FAILED, TAKEN)
    assert [b["name"] for b in blocs.blocs(world)] == ["Sea A"]


def test_first_creation_wins(game, world):
    for i, name in [(2, "sea a"), (1, "Ｓea  A"), (3, "Sea B")]:
        autoplan.queue_orders(world.islands[i], [("create_bloc", {"name": name})])
    game.engine.run_turn(world)
    assert [world.islands[i].orders[0].status for i in (1, 2, 3)] == [
        ORDER_DONE,
        ORDER_FAILED,
        ORDER_DONE,
    ]
    assert world.islands[2].orders[0].reason == TAKEN
    assert [(b["id"], b["name"]) for b in blocs.blocs(world)] == [(1, "Ｓea  A"), (2, "Sea B")]


def test_plan_recognizes_equivalent_name(game, world, monkeypatch):
    monkeypatch.setattr(autoplan, "BLOC_NAMES", ("Sea A",))
    blocs.create(world, world.islands[1], "ＳＥＡ　 a", True, 0)
    plans = autoplan.plan_trade(world, game.defs, game.config)
    assert plans == {i: [("join_bloc", {"bloc": 1})] for i in (2, 3, 4)}
    # 旧世界に表記違いの圏が並んでいるときは、従来の完全一致を優先する。
    legacy = blocs.blocs(world)
    legacy.append({**legacy[0], "id": 2})
    legacy[0]["name"] = "Sea A"
    assert autoplan.plan_trade(world, game.defs, game.config)[2] == [("join_bloc", {"bloc": 1})]


@pytest.mark.parametrize(
    ("lang", "message"),
    [
        ("ja", "同じ名前の貿易圏がもうあります。別の名前を付けてください"),
        ("en", "A trade bloc with this name already exists. Choose another name."),
    ],
)
def test_bloc_name_reason(game, lang, message):
    assert game.defs.locales[lang]["messages"][TAKEN] == message


@pytest.fixture
def market(world):
    """旧通貨 1 = 新通貨 100 = 買い手の通貨 100。島 3 は加盟、島 4 は圏外。"""
    old, new, member, outside = world.islands.values()
    blocs.create(world, old, "北", True, 0)
    (bloc,) = blocs.blocs(world)
    for island in (new, member):
        blocs.join(world, island, bloc)
    fx.rates(new)["1"] = 100 * BASIS
    bloc.update(
        prices={"coal": 100},
        fixed={"crude_oil": 40},
        supply={"coal": 3000},
        volume={"coal": 2000},
        history={"coal": [90, 100]},
    )
    blocs.create(world, outside, "南", True, 0)
    island_state(outside)["blocs"] = {"2": blocs.view_of(world, blocs.find(world, 2), 4)}
    references = {"coal": 90}  # _view が複数の島で共用する場合も 1 度だけ直す
    for buyer, key in ((member, "blocs"), (outside, traders.FAR)):
        fx.rates(buyer).update({"1": 100 * BASIS, "2": BASIS})
        buyer.economy.prices["coal"] = 10_600
        view = blocs.view_of(world, bloc, buyer.id)
        view.update(charter={"coal": 5}, charter_share={"coal": BASIS})
        view[blocs.PLANNED_IMPORT_REFERENCES] = references
        state = island_state(buyer)
        state[key] = {"1": view}
        state[traders.CHARTER] = {
            "1:coal": [[0, 0, 0], [10, 2000, 2000], [5, 1000]],
            "11:coal": [[8, 1000, 500]],
        }
    island_state(member)[traders.PRICE_AVERAGE] = {"1": {"coal": 120}, "11": {"coal": 75}}
    return bloc


def _switch(world, bloc, leave):
    if leave:
        blocs.leave(world.islands[1], bloc)
        blocs.settle_leaves(world)
    else:
        assert blocs.settings(world, bloc, None, 2) is None
    assert bloc["currency"] == 2


@pytest.mark.parametrize("leave", [False, True])
def test_views_and_export_average(world, market, leave):
    _switch(world, market, leave)
    assert market["prices"] == {"coal": 10_000}
    assert market["fixed"] == {"crude_oil": 4000}
    assert market["history"] == {}
    for i in (3, 4):
        view = traders.view_for(world.islands[i], 1)
        assert view["currency"] == 2
        assert view["prices"] == market["prices"]
        assert view["fixed"] == market["fixed"]
        assert view[blocs.PLANNED_IMPORT_REFERENCES] == {"coal": 9000}
        assert view["charter"] == {"coal": 500}
        assert view["charter_share"] == {"coal": BASIS}
        assert view["members"] == 3 and view["supply"] == ["coal"]
    assert island_state(world.islands[3])[traders.PRICE_AVERAGE] == {
        "1": {"coal": 12_000},
        "11": {"coal": 75},
    }


@pytest.mark.parametrize("leave", [False, True])
def test_charter_history(world, market, leave):
    _switch(world, market, leave)
    for i in (3, 4):
        assert island_state(world.islands[i])[traders.CHARTER] == {
            "1:coal": [[0, 0, 0], [1000, 2000, 2000], [500, 1000]],
            "11:coal": [[8, 1000, 500]],
        }


def test_currency_change_without_recent_view(world, market):
    """圏外からの購入をやめた島にも運賃は残る。逆向きの換算で 0 は増やさない。"""
    state = island_state(world.islands[4])
    del state[traders.FAR]
    state[traders.CHARTER]["1:coal"] = [[500, 1000, 1000], [0, 0, 0]]
    fx.rates(world.islands[2])["1"] = BASIS // 100
    contract = {"currency": 1, "price": 500}
    world_state(world)["contracts"].append(contract)
    blocs.change_currency(world, market, 2)
    assert state[traders.CHARTER]["1:coal"] == [[5, 1000, 1000], [0, 0, 0]]
    assert traders.FAR not in state
    assert contract == {"currency": 1, "price": 500}


@pytest.mark.parametrize("leave", [False, True])
@pytest.mark.parametrize("buyer_id", [3, 4])
def test_prospect_and_fx_bid(game, world, market, monkeypatch, leave, buyer_id):
    """取り分と港の使用料を除き、指値を値幅の内側（前のレートの 1.01 倍）に置く。"""
    monkeypatch.setitem(game.config.raw["trade"], "trader_cut", 0)
    monkeypatch.setattr(ships, "port_fee", lambda *_: 0)
    buyer = world.islands[buyer_id]
    (company,) = traders_of(buyer, game.config)
    traders.entry(company, "coal").update(dir=traders.IMPORT, bm=1, m=QUANTITY_SCALE)
    ledger.pay(buyer, ledger.CB, entity_of(game.config, company), 10**8, "trade")
    bids = []

    def record(w, island, currency, book, width):
        if island.id == buyer_id:
            bids.extend(
                (currency, o.limit)
                for o, who, _ in book.buys
                if who == traders.fx_entity(game.config, company)
            )
        return fx.rate(island, currency), 0, 0, 0

    monkeypatch.setattr(fx, "clear", record)
    before = traders.prospects(buyer, game.defs, game.config, only="coal")["coal"]
    control = deepcopy(world)
    trade._Round(control, _context(game, control))._fx()
    assert bids == [(1, 101 * BASIS)]
    bids.clear()
    _switch(world, market, leave)
    turn = trade._Round(world, _context(game, world))
    turn._fx()
    after = turn.found[buyer_id]["coal"]
    assert bids == [(2, 101 * BASIS // 100)]
    assert after.import_currency == 2
    assert after.import_rate * 100 == before.import_rate
    assert after.import_price == before.import_price * 100
    assert after.import_floor == before.import_floor
    assert after.restock == before.restock == {1: 10_500}


def test_freight_paid_in_the_month_the_currency_changes(game, world, market):
    """決済通貨の国が抜けた月に払った運賃も、その月の記録から新しい通貨になる。"""
    for i in (3, 4):  # この月の買い物で、船に荷が載るほかの分を混ぜない
        island_state(world.islands[i]).pop(traders.CHARTER)
    turn = trade._Round(world, _context(game, world))
    turn.islands[3].charter[(1, "coal")] = [10, 2000, 2000]
    blocs.leave(world.islands[1], market)
    turn.run()
    assert market["currency"] == 2
    assert island_state(world.islands[3])[traders.CHARTER] == {"1:coal": [[1000, 2000, 2000]]}
    view = traders.view_for(world.islands[3], 1)
    assert view["currency"] == 2 and view["charter"] == {"coal": 500}


def test_planned_economy_compares_prices_in_its_own_money(game, world, market):
    """決済通貨の違う圏の値段は、今のレートで自国通貨に直して、安い方から輸入する（W-441）。"""
    buyer = world.islands[3]
    buyer.ext["plan"] = {"prices": dict(buyer.economy.prices)}  # 公定価格のある島
    assert traders.is_planned(buyer)
    cheap = blocs.view_of(world, blocs.find(world, 2), buyer.id)  # 決済通貨は島 4 の通貨
    cheap.update(members=2, prices={"coal": 500}, supply=["coal"], volume={"coal": 2000})
    views = island_state(buyer)["blocs"]
    views["1"].pop(blocs.PLANNED_IMPORT_REFERENCES)
    views["2"] = cheap
    fx.rates(buyer).update({"1": 100 * BASIS, "4": BASIS})
    # 圏 1 は 100（自国通貨で 10,000）、圏 2 は 500（自国通貨で 500）
    found = traders.prospects(buyer, game.defs, game.config, only="coal")["coal"]
    assert (found.import_bloc, found.import_currency, found.import_price) == (2, 4, 500)
    fx.rates(buyer)["1"] = BASIS  # 圏 1 は自国通貨でも 100
    found = traders.prospects(buyer, game.defs, game.config, only="coal")["coal"]
    assert (found.import_bloc, found.import_price) == (1, 100)
    # 自国通貨で 1 に満たない値段でも（圏 1 は 0.3、圏 2 は 0.1）、安い方を選ぶ
    fx.rates(buyer).update({"1": 30, "4": 2})
    found = traders.prospects(buyer, game.defs, game.config, only="coal")["coal"]
    assert (found.import_bloc, found.import_price) == (2, 500)
