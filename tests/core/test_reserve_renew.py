"""W-328: 国の穀物の備蓄の入れ替えの買い直しと、買い足しを品不足に数えない直し。

公開世界（12-02 のクロード連邦 T212〜219）では、備蓄が 59,987 → 28,154 と減り、国の倉庫の
買い残し 16,025 が「穀物の買えなかった量」に見えた。家計は全部買えていた。入れ替えの売りは
前の値段を指値に毎ターン約定するのに、買い直しの指値は直近 12 ターンの平均（いつもの値段）で、
売り手が費用で値段を張り付けている間は値段が平均より少し高く、1 つも約定しなかった。
"""

from __future__ import annotations

import pytest

from hakoniwa_core import stock
from hakoniwa_core.economy import reserve
from hakoniwa_core.market import auction
from hakoniwa_core.modules.market import Book, Market, Party
from tests.core.test_recession_round1 import reserve_island, reserve_orders
from tests.core.test_rules import game as game  # noqa: F401  （試験の部品を使い回す）


def aged_island(game, monkeypatch, **flags):
    """いつもの値段（平均 1,000）より値段が 1,050 に上がっていて、古い組がある備蓄の島。"""
    for key, value in flags.items():
        monkeypatch.setitem(game.config.get("food_reserve"), key, value)
    island = reserve_island(game)
    spec = game.config.get("food_reserve")
    life = game.defs.goods["grain"]["shelf_life"]
    goal = reserve.target(island, game.defs, game.config)
    stock.add(island.warehouse, "grain", goal // 4, 0, game.defs.goods)  # 古い組
    stock.add(island.warehouse, "grain", goal // 4, 10, game.defs.goods)
    island.economy.price_history["grain"] = [1000] * 12
    island.economy.prices["grain"] = 1050
    return island, goal, life - spec["rotate"]


def test_renewal_is_bought_back_at_the_last_price_when_it_is_on(game, monkeypatch):
    island, goal, turn = aged_island(game, monkeypatch, renew_at_market=True)
    sells, books_by_good = reserve_orders(game, island, turn)
    assert sells == [("grain", goal // 4, 1050)]  # 古い組は前の値段で売る
    buys = [(o.quantity, o.limit) for o, _ in books_by_good["grain"].buys]
    short = goal - 2 * (goal // 4)
    # 入れ替えで売った分は前の値段まで、目安に足りない分はいつもの値段まで
    assert buys == [(goal // 4, 1050), (int(short * 0.25), 1000)]


def test_renewal_is_bought_at_the_usual_price_when_it_is_off(game, monkeypatch):
    island, goal, turn = aged_island(game, monkeypatch, renew_at_market=False)
    _, books_by_good = reserve_orders(game, island, turn)
    ((order, _),) = books_by_good["grain"].buys
    assert order.limit == 1000  # 今までどおり（値段がいつもの値段より高いと約定しない）


@pytest.mark.parametrize("on", [False, True])
def test_stockpile_buy_is_left_out_of_the_demand_signal(game, monkeypatch, on):
    island, _, turn = aged_island(game, monkeypatch, refill_not_demand=on)
    _, books_by_good = reserve_orders(game, island, turn)
    book = books_by_good["grain"]
    assert all(p.stockpile is on for _, p in book.buys)
    # 家計の買い 100 は約定、国の倉庫の買い 500 は約定せず（指値が売りに届かない）
    house = Party("household", "hh:general", book.buys[0][1].payer, layer="general")
    book.buys.append((auction.Order(100, 1100), house))
    result = auction.Result(
        price=1050,
        volume=100,
        demand=sum(o.quantity for o, _ in book.buys),
        supply=1000,
        low=945,
        high=1155,
        bought=[0] * (len(book.buys) - 1) + [100],
        sold=[100],
    )
    seen = Market._consumption_result(book, result)
    stock_orders = sum(o.quantity for o, p in book.buys if p.stockpile)
    assert seen.unfilled_demand == (0 if on else result.unfilled_demand)
    assert (result.demand - seen.demand) == (stock_orders if on else 0)
    assert isinstance(book, Book)
