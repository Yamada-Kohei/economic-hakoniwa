"""1 つずつ数える財を 1 単位ずつ売り買いする（MK-52。2026-12-08 本人「小数点以下で売られるって
意味わかんなくない」「自動車も同じようにしてほしい」）: 板寄せの約定は 1 単位の倍、施設の作る量は
作りかけを持ち越し、1 単位に満たない買いは買い手ごとに持ち越す（hakoniwa_core/lots.py）。
"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core import lots, stock
from hakoniwa_core.economy import Payer, facility_entity
from hakoniwa_core.market.auction import Order, clear
from hakoniwa_core.modules.market import Book, Market, Party, gross_cost
from hakoniwa_core.trade import orders
from hakoniwa_core.units import QUANTITY_SCALE
from tests.core.test_ship_orders import _setup
from tests.core.test_ship_orders import base as base  # noqa: F401
from tests.core.test_ship_orders import game as game  # noqa: F401

MILLI = QUANTITY_SCALE


def test_lot_sizes_come_from_goods_definitions(game):
    goods = game.defs.goods
    assert lots.size(goods, "transport_ship") == 1  # 輸送船はまだそろえない（mk5253-1208）
    assert lots.size(goods, "automobile") == MILLI
    assert lots.size(goods, "auto_parts") == MILLI
    assert lots.size(goods, "steel") == 1  # 重さの財はそろえない
    assert lots.lot_of(game.config, goods, "automobile") == MILLI
    off = copy.deepcopy(game.config)
    off.raw["market"]["whole_units"] = False
    assert lots.lot_of(off, goods, "automobile") == 1


def test_auction_fills_whole_lots_only():
    # 前は 0.4 隻の買いと 0.13 隻の売りで 0.13 隻が約定した
    tiny = clear([Order(400)], [Order(130)], 100, lot=MILLI)
    assert tiny.volume == 0 and tiny.bought == [0] and tiny.sold == [0]
    # 3 隻の売りを、2.6 隻と 1.4 隻の買い（同じ順位）に分ける: どれも 1 隻の倍
    result = clear([Order(2600), Order(1400)], [Order(3000)], 100, lot=MILLI)
    assert result.volume == 3 * MILLI
    assert sum(result.bought) == 3 * MILLI
    assert all(q % MILLI == 0 for q in result.bought + result.sold)
    # 1 単位に満たない注文は値段も決めない（約定の値段は残りの注文で決まる）
    priced = clear([Order(500, 200), Order(MILLI, 105)], [Order(MILLI, 95)], 100, lot=MILLI)
    assert priced.bought == [0, MILLI] and priced.price in (95, 105)


def test_auction_lot_keeps_order_numbers_for_custom_allocation():
    seen = []

    def rule(volume, side):
        seen.extend(i for i, _, _ in side)
        return {i: min(q, volume) if i == side[-1][0] else 0 for i, q, _ in side}

    result = clear(
        [Order(300), Order(2000), Order(2000)],
        [Order(MILLI)],
        100,
        allocate_buys=rule,
        lot=MILLI,
    )
    assert sorted(seen) == [1, 2]  # 1 単位に満たない 0 番は外し、番号は元の並びのまま
    assert result.bought == [0, 0, MILLI]


def test_work_in_progress_turns_into_whole_units():
    class F:
        economy: dict = {}

    f = F()
    f.economy = {}
    done = [lots.finish(f, "transport_ship", 250, MILLI) for _ in range(5)]
    assert done == [0, 0, 0, MILLI, 0]  # 1/4 隻ずつ作って 4 ターン目に 1 隻仕上がる
    assert lots.wip(f, "transport_ship") == 250
    assert lots.finish(f, "steel", 250, 1) == 250  # そろえない財はそのまま


def test_small_buys_add_up_to_one_unit():
    carried, placed = 0, []
    for _ in range(10):
        whole, carried = lots.whole_order(carried, 100, MILLI)  # 毎ターン 0.1 隻
        placed.append(whole)
    assert placed == [0] * 9 + [MILLI]
    assert carried == 0


def test_market_carries_small_buys_per_buyer(game, base):  # noqa: F811
    world, island, f, yard = _setup(game, base)
    good = "transport_ship"
    payer = Payer(facility_entity(f.id))  # お金のある海運業
    book = Book()
    party = Party("facility", f"fac:{f.id}", payer)
    book.buys.append((Order(100, 1000), party))
    for turn in range(9):
        book.buys[0] = (Order(100, 1000), party)
        Market._whole_buys(island, good, book, MILLI)
        assert book.buys[0][0].quantity == 0, turn
    book.buys[0] = (Order(100, 1000), party)
    party.reserved = 100  # 0.1 隻分の取り置き。1 隻にするには 10 倍要る
    Market._whole_buys(island, good, book, MILLI)
    assert book.buys[0][0].quantity == MILLI
    assert party.reserved >= gross_cost(1000, MILLI, 0, 0)  # 1 隻を指値で払える
    # 注文を出さなかったターンは持ち越しを消す
    Market._whole_buys(island, good, Book(), MILLI)
    assert not lots.carry_table(island, good)


def test_yard_counts_work_in_progress_toward_the_order(game, base):  # noqa: F811
    world, island, f, yard = _setup(game, base)
    config = game.config
    good = config.get("trade.ship_good")
    turn = world.turn + 1
    orders.place(island, game.defs, config, f, turn)
    (order,) = yard.economy[orders.ORDERS]
    yard.economy[lots.WIP] = {good: 750}  # 3/4 隻作ったが、まだ在庫にない
    stock.add(yard.stock, good, MILLI, turn, game.defs.goods)  # 売れ残りの 1 隻
    orders.run(island, game.defs, config, turn + 1)
    assert order["qty"] == 2 * MILLI
    assert order["built"] == 1750  # 在庫の 1 隻と作りかけの 3/4 隻
    # 取り置くのは在庫の分だけ（作りかけは在庫にない）。在庫の 1 隻は売りに出さない
    assert orders.reserved(config, yard, good) == MILLI


@pytest.mark.parametrize("good", ["automobile", "auto_parts"])
def test_lot_goods_documented_in_goods_yaml(game, good):
    assert game.defs.goods[good]["lot"] == 1


@pytest.mark.parametrize("qty", [1, 7, 333, 999])
def test_topped_up_reserve_covers_one_whole_unit(game, base, qty):  # noqa: F811
    """持ち越しで 1 単位に増やした買いの取り置きは、切り捨ての端数があっても 1 単位を指値で払う
    額に届く（mk52-whole-1208 で、割合で増やした取り置きが足りず FundsError になった）。"""
    world, island, f, yard = _setup(game, base)
    good = "automobile"
    payer = Payer(facility_entity(f.id))
    limit, freight, tax = 1_234_567, 1500, 1000
    party = Party("facility", f"fac:{f.id}", payer, freight, tax)
    party.reserved = gross_cost(limit, qty, freight, tax)
    lots.carry_table(island, good)[f"facility:fac:{f.id}"] = MILLI - qty
    book = Book()
    book.buys.append((Order(qty, limit), party))
    Market._whole_buys(island, good, book, MILLI)
    assert book.buys[0][0].quantity == MILLI
    assert party.reserved >= gross_cost(limit, MILLI, freight, tax)


def test_bloc_shipments_are_at_least_one_shown_unit(game):  # noqa: F811
    """圏の市場の荷の 1 口（MK-53）: 最低でも見せる単位の 1 単位（display_scale 25 の木材は計算の
    40）で、そこから上は刻まない。1 つずつ数える財は lot の倍。船に積まない財（自分で航海して届く
    輸送船）には最低の量を置かない。trade.min_shipment が 0 なら lot だけ。"""
    config, goods = copy.deepcopy(game.config), game.defs.goods
    assert config.get("trade.min_shipment") == 1  # 既定は入（2026-12-31、cargo-hand-1231）
    unit = MILLI // goods["wood"]["display_scale"]
    assert lots.shipment(config, goods, "wood") == lots.Parcel(unit, 1)
    assert lots.shipment(config, goods, "automobile") == lots.Parcel(MILLI, MILLI)
    assert lots.shipment(config, goods, "transport_ship") == lots.ANY
    config.raw["trade"]["min_shipment"] = 0
    assert lots.shipment(config, goods, "wood") == lots.ANY
    assert lots.shipment(config, goods, "automobile") == lots.Parcel(MILLI, MILLI)
    config.raw["trade"]["min_shipment"] = 1.5
    assert lots.shipment(config, goods, "wood") == lots.Parcel(unit * 3 // 2, 1)
    assert lots.shipment(config, goods, "automobile") == lots.Parcel(2 * MILLI, MILLI)


def test_what_fits_in_a_shipment():
    """1 口に出せる量: 最低の量に満たなければ 0、それ以上はそのまま（刻みがあれば刻みの倍）。"""
    assert [lots.Parcel(40).fit(q) for q in (-5, 0, 39, 40, 41, 105)] == [0, 0, 0, 40, 41, 105]
    whole = lots.Parcel(MILLI, MILLI)
    assert [whole.fit(q) for q in (999, 1_000, 2_999)] == [0, 1_000, 2_000]
    assert [lots.ANY.fit(q) for q in (0, 1, 7)] == [0, 1, 7]
