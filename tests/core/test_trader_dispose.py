"""狙う量が 0 で売れ残り続ける商社の荷は、値下げして売る（FX-20、公開世界の要望 #25/119）。
本番では輸出の荷（ボーキサイトは 157 ターン）が、島に戻した後も前の値段の 1 割引きより下がらず、
売れ残り続けた。"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core import stock
from hakoniwa_core.economy import Payer
from hakoniwa_core.game import load_game
from hakoniwa_core.market import auction
from hakoniwa_core.modules.market import FACILITY, Book, Market, Party
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.trade import traders
from hakoniwa_core.units import QUANTITY_SCALE
from tests.core.test_trade import run

GOOD = "coal"
TURN = 31  # 下の base の次のターン


@pytest.fixture(scope="module")
def game():
    return load_game()


@pytest.fixture(scope="module")
def base(game):
    world = generate_world(1, 6, game.config, game.defs)
    run(game, world, 30)
    return world


def leftover(world, game, direction, age, x=0, m=0):
    """市場経済の島の商社に、売れ残った荷を 1 つだけ持たせる。"""
    for island in world.islands.values():
        if island.regime["economy"] == "planned":
            continue
        found = traders.traders_of(island, game.config, world.turn)
        if found:
            f = found[0]
            goods = traders.goods_of(f)
            goods.clear()
            f.stock.clear()
            stock.add(f.stock, GOOD, 1000, world.turn, game.defs.goods)
            item = traders.entry(f, GOOD)
            item.update(dir=direction, x=x, m=m, age=age, held=[1000, 1000])
            island.economy.prices[GOOD] = 10000
            return island
    raise AssertionError("商社がない")


def sells(island, game, turn):
    return [
        (o.limit, o.clearance)
        for o in traders.home_orders(island, game.defs, game.config, turn)
        if o.good == GOOD and o.side == "sell"
    ]


@pytest.mark.parametrize("direction", [traders.EXPORT, ""])
@pytest.mark.parametrize(("age", "price"), [(12, 5000), (24, 1000)])
def test_idle_leftovers_are_discounted_at_home(game, base, direction, age, price):
    world = copy.deepcopy(base)
    island = leftover(world, game, direction, age)
    assert sells(island, game, world.turn) == [(9000, False), (price, True)]
    # 基準は値下げを始めたときの値段（後で島の値段が下がっても掛け直さない）
    island.economy.prices[GOOD] = 5000
    assert sells(island, game, world.turn)[1] == (min(4500, price), True)


def test_goods_still_traded_are_not_discounted(game, base):
    world = copy.deepcopy(base)
    island = leftover(world, game, traders.EXPORT, 30, x=500)
    assert all(not clearance for _, clearance in sells(island, game, world.turn))


def _switch(game, monkeypatch, on=True):
    monkeypatch.setitem(game.config.raw["trade"], "returned_cargo_keeps", on)


def test_fresh_leftovers_ask_a_price_by_default(game, base, monkeypatch):
    """島に戻した輸出の荷は、既定で指値つき（台帳 W-381）。切なら前のまま指値なし。"""
    island = leftover(copy.deepcopy(base), game, traders.EXPORT, 8)
    [(price, clearance)] = sells(island, game, TURN)
    assert price is not None and not clearance
    _switch(game, monkeypatch, on=False)
    assert sells(island, game, TURN) == [(None, False)]


@pytest.mark.parametrize(("book", "limit"), [(12000, 10000), (9500, 9500), (4000, 9000)])
def test_returned_cargo_asks_its_cost_or_the_island_price(game, base, monkeypatch, book, limit):
    """島に戻した輸出の荷は、仕入れ値と今の島の値段の安い方（値幅の下端まで）を指値に売る（台帳
    W-381。輸入の荷 FX-63 と同じ形）。切なら前のまま指値なし。"""
    island = leftover(copy.deepcopy(base), game, traders.EXPORT, 8)
    f = traders.traders_of(island, game.config)[0]
    traders.entry(f, GOOD)["held"] = [1000, book]
    _switch(game, monkeypatch, on=False)
    assert sells(island, game, TURN) == [(None, False)]
    _switch(game, monkeypatch)
    assert sells(island, game, TURN) == [(limit, False)]


def test_returned_cargo_is_marked_down_only_in_the_outlet(game, base, monkeypatch):
    """売れ残りが続けば全部をアウトレットにも出し、下限の半分まで下げる。ふだんの売りの指値は下げず、
    輸出し直す荷には替えない。狙う量が 0 で長く残れば、値下げの段の値段まで下げる。"""
    _switch(game, monkeypatch)
    config, defs = game.config, game.defs
    island = leftover(copy.deepcopy(base), game, traders.EXPORT, 8, x=500)
    f = traders.traders_of(island, config)[0]
    item = traders.entry(f, GOOD)
    item["held"] = [1000, 12000]
    left = (1000, 0, 0, 0)
    for _ in range(config.get("trade.clearance_turns")):
        assert sells(island, game, TURN) == [(10000, False)]
        traders.record_home_sales(island, defs, config, f, GOOD, left)
    left = (1000, 0, 1000, 0)
    seen = []
    for _ in range(20):
        usual, outlet = sells(island, game, TURN)
        assert usual == (10000, False)
        seen.append(outlet[0])
        traders.record_home_sales(island, defs, config, f, GOOD, left)
    assert seen[:3] == [10000, 9000, 8100] and seen[-1] == 5000
    assert traders.REEXPORT not in item
    item.update(x=0, age=24)  # 狙う量が 0 で 24 ターン: 値下げの段（1 割）の方が安い
    assert sells(island, game, TURN) == [(10000, False), (1000, True)]
    # 売り切れるか、圏で売れ始めて島に出さなくなれば、値下げをやめる
    traders.record_home_sales(island, defs, config, f, GOOD, (0, 0, 0, 0))
    assert traders.OUTLET not in item


def test_only_what_spoils_tonight_and_planned_islands_sell_without_a_limit(game, base, monkeypatch):
    """指値なしは、今夜傷む分だけ。計画経済の島は公定価格で売るので、残りも指値なしのまま、持ち越せる
    印を付ける。"""
    _switch(game, monkeypatch)
    world = copy.deepcopy(base)
    island = leftover(world, game, traders.EXPORT, 8)
    f = traders.traders_of(island, game.config)[0]
    for made, qty in ((world.turn - game.defs.goods["meat"]["shelf_life"], 300), (world.turn, 700)):
        stock.add(f.stock, "meat", qty, made, game.defs.goods)
    traders.entry(f, "meat").update(dir=traders.EXPORT, x=0, m=0, age=8, held=[1000, 10**9])
    price = island.economy.prices["meat"]

    def offers():
        found = traders.home_orders(island, game.defs, game.config, world.turn)
        return [(o.good, o.qty, o.limit, o.keeps) for o in found if o.side == "sell"]

    meat = [("meat", 300, None, False), ("meat", 700, price, False)]
    assert offers() == [(GOOD, 1000, 9000, False), *meat]
    island.ext["plan"] = {"prices": dict(island.economy.prices)}  # 公定価格のある島
    meat[1] = ("meat", 700, None, True)
    assert offers() == [(GOOD, 1000, None, True), *meat]


def test_returned_cargo_does_not_pull_the_island_price_down(game, base, monkeypatch):
    """公開世界の銅と同じ形: 島の買う量の 6 倍の荷が戻ると、前は値段が毎ターン値幅ずつ下がった。
    入なら、荷のない世界と同じ値段で動く。島で足りている財で見る（足りない財なら、荷が売れた分だけ
    値段が上がらずに済む）。"""

    def prices(good, on, returned):
        """3 ターンの値段と、その間に買い残し（買いたい量の 1% より多く）があったか。"""
        _switch(game, monkeypatch, on)
        world = copy.deepcopy(base)
        island = leftover(world, game, "", 0)
        f = traders.traders_of(island, game.config)[0]
        traders.goods_of(f).clear()
        f.stock.clear()
        if returned:
            demand = next(m.demand for m in island.markets if m.good == good)
            qty, price = demand * 6, island.economy.prices[good]
            stock.add(f.stock, good, qty, world.turn, game.defs.goods)
            held = [qty, qty * price // QUANTITY_SCALE]
            traders.entry(f, good).update(dir=traders.EXPORT, x=0, m=0, age=6, held=held)
        found, short = [], False
        for _ in range(3):
            run(game, world, 1)
            found.append(island.economy.prices[good])
            m = next(m for m in island.markets if m.good == good)
            short = short or m.volume < m.demand * 99 // 100
        return found, short

    for good in ("steel", "iron_ore", "wood"):  # どの財が足りているかは、世界の道すじで変わる
        alone, short = prices(good, True, False)
        if not short:
            break
    assert not short
    # 荷が工場より先に売れる月は、値段がわずかに動きうる。切なら、2 か月で 5% より多く下がる
    assert prices(good, True, True)[0] == pytest.approx(alone, rel=0.01)
    assert min(prices(good, False, True)[0][:2]) < min(alone) * 0.95


@pytest.mark.parametrize(("keeps", "sold"), [(False, [0, 100]), (True, [60, 40])])
def test_returned_cargo_keeps_what_the_factory_bought(game, base, keeps, sold):
    """工場が買った分を、同じ値段で売れ残った島の売りに回すのは、今夜捨てられる売りだけ（台帳
    W-381）。前は、戻した石炭が約定しても、鉱山が売れ残る間は 1 つも売れない事になっていた。"""
    island = leftover(copy.deepcopy(base), game, traders.EXPORT, 8)
    trader = next(f for f in island.facilities if f.kind == "trading")
    maker = next(f for f in island.facilities if f.kind != "trading")
    orders = [auction.Order(60), auction.Order(200, 950)]
    book = Book(
        buys=[(auction.Order(100, 1000), Party(FACILITY, "fac:0", Payer("fac:0")))],
        sells=[
            (orders[0], Party(FACILITY, "fac:1", Payer("fac:1"), facility=trader, keeps=keeps)),
            (orders[1], Party(FACILITY, "fac:2", Payer("fac:2"), facility=maker)),
        ],
    )
    result = auction.clear([o for o, _ in book.buys], orders, 1000)
    assert result.sold == [60, 40]
    Market._late_to_eaters(book, result)
    assert result.sold == sold


def test_very_old_leftovers_are_written_off(game, base):
    world = copy.deepcopy(base)
    island = leftover(world, game, "", 35)
    f = traders.traders_of(island, game.config, world.turn)[0]
    traders.update_targets(island, game.defs, game.config, {}, {}, world.turn)
    assert stock.total(f.stock, GOOD) == 0
    assert any(e.kind == "trader_written_off" for e in island.log)
