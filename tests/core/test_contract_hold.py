"""売りの二国間契約の分を、市場の段で国の倉庫から取り分ける（trade.contract_hold。掲示板 #31/35）。

前は契約の不足を「倉庫の在庫 − 契約の量」で数えた後、同じ在庫を市場の段で国内に売り（船で届いた
腐る物は売り切れるまで市場に出す）、残りは傷んで捨てられ、貿易の段で倉庫が空になって契約が
1 トンも届かなかった（公開世界 T124・T223 の倭国の肉）。
"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core import stock, trade
from hakoniwa_core.modules.trade import check
from hakoniwa_core.trade import contracts, traders
from hakoniwa_core.units import QUANTITY_SCALE
from tests.core.test_trade import game as game  # noqa: F401
from tests.core.test_trade import run
from tests.core.test_trade import traded as traded  # noqa: F401
from tests.core.test_warehouse_standing import island_for, orders

Q = QUANTITY_SCALE


def _meat_contract(game, world, qty):
    seller, buyer = world.islands[1], world.islands[2]
    payload = {
        "partner": buyer.id,
        "side": "sell",
        "good": "meat",
        "quantity": qty,
        "price": seller.economy.prices["meat"],
        "turns": 6,
    }
    assert contracts.propose(world, seller, payload, world.turn) is None
    c = contracts.contracts(world)[-1]
    assert contracts.accept(world, buyer, c, world.turn) is None
    run(game, world, 1)  # 次のターンから効く（島の側の契約の写しも作られる）
    return seller, c


@pytest.mark.parametrize("hold", [True, False])
def test_imported_meat_on_sale_still_reaches_the_export_contract(game, traded, monkeypatch, hold):
    """契約で輸入した肉（市場に出す傷みやすい物）を倉庫に置いたまま、別の契約で同じ量を輸出する。
    取り分けがないと、市場の段で国内に売られて契約が届かない（倭国の T223）。"""
    monkeypatch.setitem(game.config.raw["trade"], "contract_hold", hold)
    world = copy.deepcopy(traded[0])
    seller, c = _meat_contract(game, world, 50)
    stock.add(seller.warehouse, "meat", 50 * Q, world.turn, game.defs.goods)
    trade.send_to_market(seller, "meat", 50 * Q)
    before = c["delivered"]
    run(game, world, 1)
    sent = c["delivered"] - before
    if hold:
        assert sent == 50 * Q and c["short"] == 0, (sent, c["short"], c.get("short_why"))
        assert traders.contract_held(seller, "meat") == 0  # 貿易の段で倉庫に戻して届けた
    else:
        assert sent < 50 * Q and c.get("short_why") == "goods"
    assert check(world) == []


def _island_with_contract(game, good="meat", qty=500):
    island = island_for(game)
    island.economy.prices[good] = 10000
    trade.island_state(island)["contracts"] = [
        {"side": "sell", "active": True, "good": good, "qty": qty * Q, "price": 9000}
    ]
    return island


def test_hold_takes_only_what_survives_the_night_up_to_the_contract(game):
    island = _island_with_contract(game)
    turn = 10
    life = game.defs.goods["meat"]["shelf_life"]
    stock.add(island.warehouse, "meat", 300 * Q, turn - life, game.defs.goods)  # 今夜捨てられる
    stock.add(island.warehouse, "meat", 800 * Q, turn, game.defs.goods)
    traders.hold_for_contracts(island, game.defs, game.config, turn)
    assert traders.contract_held(island, "meat") == 500 * Q
    held = trade.island_state(island)[traders.CONTRACT_HOLD]["meat"]
    assert all(made == turn for made, _ in held)
    assert stock.total(island.warehouse, "meat") == 600 * Q
    # 2 回目は足りない分だけ（もう足りている）
    traders.hold_for_contracts(island, game.defs, game.config, turn)
    assert traders.contract_held(island, "meat") == 500 * Q
    # 取り分けた分は倉庫にあるのと同じに数え、市場で買い足さない
    assert "meat" not in traders.contract_supply_plan(island, game.config, game.defs.goods, turn)
    traders.release_contract_hold(island)
    assert stock.total(island.warehouse, "meat") == 1100 * Q
    assert traders.CONTRACT_HOLD not in trade.island_state(island)


def test_plan_does_not_count_stock_thrown_away_tonight(game):
    island = _island_with_contract(game)
    turn = 10
    life = game.defs.goods["meat"]["shelf_life"]
    stock.add(island.warehouse, "meat", 300 * Q, turn - life, game.defs.goods)
    stock.add(island.warehouse, "meat", 100 * Q, turn, game.defs.goods)
    # 予算の段の見積もり（ターンなし）は今までどおり倉庫の全部を数える
    assert traders.contract_supply_plan(island, game.config)["meat"][0] == 100 * Q
    missing, _ = traders.contract_supply_plan(island, game.config, game.defs.goods, turn)["meat"]
    assert missing == 400 * Q


def test_held_stock_is_not_put_on_the_market(game):
    island = _island_with_contract(game, qty=60)
    stock.add(island.warehouse, "meat", 100 * Q, 1, game.defs.goods)
    trade.send_to_market(island, "meat", 100 * Q)
    traders.hold_for_contracts(island, game.defs, game.config, 1)
    book = orders(game, island)["meat"]
    assert sum(o.quantity for o, _ in book.sells) == 40 * Q


def test_switched_off_holds_nothing(game, monkeypatch):
    monkeypatch.setitem(game.config.raw["trade"], "contract_hold", False)
    island = _island_with_contract(game)
    stock.add(island.warehouse, "meat", 800 * Q, 1, game.defs.goods)
    traders.hold_for_contracts(island, game.defs, game.config, 1)
    assert traders.contract_held(island, "meat") == 0
    assert stock.total(island.warehouse, "meat") == 800 * Q
