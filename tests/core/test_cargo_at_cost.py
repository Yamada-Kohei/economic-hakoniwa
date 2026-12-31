"""商社の荷の値打ちは、売れるまで買った値段で数える（FX-106。trade.cargo_at_cost。既定は入）。

公開世界の掲示板 t/25 #164（エンガラ共和国）: 島の値段が圏の約 18 倍の輸送船を圏で買った月に、海の
上の荷を島の値段で在庫に数えたので、GDP が 9.1 億から 25.2 億に跳ね、商社のもうけと法人税も増えた。

- 入なら、買った月の付加価値ともうけは 0 で、差益は売れた月に出る。GDP の分と損益の分は別に入れる
- 運賃・港の使用料・関税は荷の仕入れ値に入る（関税だけは、払った月の GDP に入る）
- 沈んだ・傷んだ・廃棄した・取り立てられた荷は、島の値段によらず平均の仕入れ値で減る。ただし、
  売れ残りの処分（値下げの段の売りと廃棄。FX-20）で出た損は、商社の損益だけの損にして、GDP からは
  引かない
- 動いている世界で、前のターンの終わりと次の市場の段の初めの間に数え漏れがなく、GDP の両側が合う
- 切なら何も覚えず、前と同じ（島のその月の値段で数える）
"""

from __future__ import annotations

import copy
from types import SimpleNamespace

import pytest

from hakoniwa_core import ledger, stock
from hakoniwa_core.economy import books, entity_of, facility_entity
from hakoniwa_core.military import occupation
from hakoniwa_core.modules import firms
from hakoniwa_core.modules import trade as trade_stage
from hakoniwa_core.modules.accounts import Accounts
from hakoniwa_core.modules.market import Market
from hakoniwa_core.modules.records import Records
from hakoniwa_core.modules.trade import check
from hakoniwa_core.state import OWNER_STATE, TradeRecord
from hakoniwa_core.trade import blocs, port_of, shipping_of, traders, traders_of, world_state
from hakoniwa_core.units import money_of, part
from tests.core.test_trade import _context, game, run, traded  # noqa: F401
from tests.core.trader_helpers import ensure_trader

SHIP = "transport_ship"  # 重さが 0 なので、運賃も港の使用料もかからない
CARGO = "coal"
BLOC_PRICE = 500_000_000  # 圏の値段（決済通貨。買い手はその通貨の島）
HOME_PRICE = 20 * BLOC_PRICE  # 島の値段（売り買いのないまま上がった形）
ONE = 1000  # 1 単位


@pytest.fixture
def switches(game, monkeypatch):  # noqa: F811
    """切り替えを入れ替える（既定はどちらも入）。荷の数え方だけを見るため、船の値段の上げ止め（FX-110）は
    切にする（入だと、船の荷を島の値段で数える所が上限の値段になる）。"""
    carrier = game.config.raw["trade"]["foreign_carrier"]
    monkeypatch.setitem(carrier, "caps_ship_price", False)

    def put(gdp: bool = False, profit: bool = False) -> None:
        settings = game.config.raw["trade"]["cargo_at_cost"]
        monkeypatch.setitem(settings, "gdp", gdp)
        monkeypatch.setitem(settings, "profit", profit)

    return put


class Scene:
    """1 つの圏で、決済通貨の島（buyer）の商社が、ほかの加盟国（seller）の商社から荷を買う場面。

    段を全部は回さず、月の初め（open）と、荷の動きと、決算と記録の段（close）だけを動かす。"""

    def __init__(self, game, base):  # noqa: F811
        self.game = game
        self.world = copy.deepcopy(base)
        [self.bloc] = blocs.blocs(self.world)
        self.buyer = self.world.islands[self.bloc["currency"]]
        other = next(i for i in self.bloc["members"] if i != self.buyer.id)
        self.seller = self.world.islands[other]
        self.trader = ensure_trader(game, self.buyer)
        self.exporter = ensure_trader(game, self.seller)
        # 前の月の荷が残ると、新しい荷の仕入れ値と混ざる。手元と海上の荷を空にして始める。
        world_state(self.world)["shipments"] = []
        for f in (self.trader, self.exporter):
            f.stock.clear()
            traders.goods_of(f).clear()
        self.entity = entity_of(game.config, self.trader)
        self.buyer.policy.corporate_tax = 2000
        ledger.pay(self.buyer, ledger.CB, self.entity, 10 * BLOC_PRICE, "trade")
        self.open()

    def open(self) -> None:
        """月の初め: 前の月の流れを消し、荷が動く前の仕入れ値を覚える（市場の段の初めと同じ）。"""
        for island in self.world.islands.values():
            island.scratch.clear()
            island.stats.clear()
            island.books.clear()
            island.journal.clear()
            island.scratch["opening_accounts"] = dict(island.accounts)
            traders.open_cargo_book(island, self.game.config)
        self.round = trade_stage._Round(self.world, _context(self.game, self.world))

    def close(self) -> SimpleNamespace:
        """決算と記録の段を動かし、買い手の島の GDP と、買い手の商社の帳簿を返す。"""
        ctx = _context(self.game, self.world)
        Accounts().run_island(self.buyer, ctx)
        Records().run_island(self.buyer, ctx)
        stats = self.buyer.stats
        assert stats["gdp.gap"] == 0
        book = next(b for b in self.buyer.books if b.facility == self.trader.id).items
        return SimpleNamespace(
            gdp=stats["gdp"],
            stock=stats["gdp.spend.inventory"],
            profit=book.get(books.PROFIT, 0),
            tax=book.get(books.TAX, 0),
            items=book,
        )

    def buy(self, good: str, qty: int, price: int = BLOC_PRICE) -> int:
        """圏で買う（輸出する側の商社に荷を持たせて約定させる）。仕入れ値に入った額を返す。"""
        turn, goods = self.world.turn, self.game.defs.goods
        self.exporter.stock.pop(good, None)
        stock.add(self.exporter.stock, good, qty, turn, goods)
        traders.entry(self.exporter, good)["held"] = [qty, 1]
        before = traders.cargo_book(self.trader)
        self._settle(good, qty, price, *self._sides(good))
        return traders.cargo_book(self.trader) - before

    def sell_bloc(self, good: str, qty: int, price: int) -> int:
        """圏で売る（買うのは、前に買った相手の商社）。売った分の仕入れ値を返す。"""
        before = traders.cargo_book(self.trader)
        self._settle(good, qty, price, *reversed(self._sides(good)))
        return before - traders.cargo_book(self.trader)

    def _sides(self, good: str) -> list:
        """圏の注文の形にした、この島の商社と相手の商社。"""
        other = entity_of(self.game.config, self.exporter)
        return [
            trade_stage._Bid(self.buyer.id, self.trader, self.entity, good),
            trade_stage._Bid(self.seller.id, self.exporter, other, good),
        ]

    def _settle(self, good: str, qty: int, price: int, bid, ask) -> None:
        result = SimpleNamespace(bought=[qty], sold=[qty])
        matched, _ = self.round._settle_bloc(self.bloc, good, price, result, [bid], [ask])
        assert matched == qty

    def shipment(self) -> dict:
        """いちばん新しい荷を、運ぶ途中の荷の一覧から外して渡す。"""
        return world_state(self.world)["shipments"].pop()

    def land(self) -> None:
        """いちばん新しい荷を買い手の港で下ろす。"""
        self.round._deliver(self.buyer, self.shipment(), port_of(self.buyer, self.game.config))

    def unload(self, *shipments: dict) -> None:
        """渡した荷だけが港に着いた月の、荷下ろしの段を動かす。"""
        world_state(self.world)["shipments"] = [{**s, "arrive": self.world.turn} for s in shipments]
        self.round._unload()

    def costs(self) -> int:
        """この月に、買い手の商社が払った運賃・使用料・関税。"""
        items = books.facility_items(self.buyer).get(self.trader.id, {})
        return items.get(books.FREIGHT, 0) + items.get(books.TARIFF, 0)

    def paid(self) -> int:
        """この月に、買い手の商社が荷のために払った額の全部（代金・運賃・使用料・関税）。"""
        items = books.facility_items(self.buyer).get(self.trader.id, {})
        return items.get(books.PURCHASES, 0) + self.costs()

    def sell_home(self, good: str, qty: int, price: int) -> int:
        """島の市場で海運業に売る（約定の記録を置き、市場の段の終わりの記録付けを動かす）。売った分の
        仕入れ値を返す。"""
        before = traders.cargo_book(self.trader)
        amount = money_of(price, qty)
        taker = shipping_of(self.buyer, self.game.config)
        assert stock.take(self.trader.stock, good, qty) == qty
        books.stock_moved(self.buyer, self.trader.id, good, -qty)
        books.stock_moved(self.buyer, taker.id, good, qty)
        books.add(self.buyer, taker.id, books.PURCHASES, amount)
        books.add(self.buyer, self.trader.id, books.SALES, amount)
        ledger.pay(self.buyer, ledger.CB, self.entity, amount, "sale")
        names = facility_entity(taker.id), facility_entity(self.trader.id)
        self.buyer.trades = [TradeRecord(good, *names, qty, amount)]
        Market._trade_settled(self.buyer, _context(self.game, self.world), {})
        return before - traders.cargo_book(self.trader)


def quiet(game, base):  # noqa: F811
    """荷の動かない月。"""
    return Scene(game, base).close()


# --- 買った月と売れた月 -----------------------------------------------------------------


def test_both_switches_are_on_by_default(game):  # noqa: F811
    assert game.config.get("trade.cargo_at_cost") == {"gdp": True, "profit": True}


def test_cargo_is_valued_at_the_island_price_when_switched_off(game, traded, switches):  # noqa: F811
    """切なら、買った月に、まだ売れていない差益が GDP ともうけと法人税に入る（12-22 までの形）。"""
    switches(False, False)
    scene = Scene(game, traded[0])
    scene.buyer.economy.prices[SHIP] = HOME_PRICE
    base = Scene(game, traded[0])
    base.buyer.economy.prices[SHIP] = HOME_PRICE
    still = base.close()
    assert scene.buy(SHIP, ONE) == BLOC_PRICE
    assert traders.CARGO_OPENING not in scene.buyer.scratch
    assert traders.cargo_changes(scene.buyer, game.config) == {}
    month = scene.close()
    assert month.gdp - still.gdp == HOME_PRICE - BLOC_PRICE
    assert month.profit - still.profit == HOME_PRICE - BLOC_PRICE
    assert month.tax > still.tax


@pytest.mark.parametrize(("gdp", "profit"), [(True, False), (False, True), (True, True)])
def test_margin_counts_when_the_cargo_is_sold(game, traded, switches, gdp, profit):  # noqa: F811
    """入なら、圏で買った月の GDP（gdp）と商社のもうけ・法人税（profit）は、買わない月と同じ。着いて
    島で売れた月に、売り値と仕入れ値の差が出る。片方だけ入れると、もう片方は今までの形のまま。"""
    switches(gdp, profit)
    still = quiet(game, traded[0])
    scene = Scene(game, traded[0])
    scene.buyer.economy.prices[SHIP] = HOME_PRICE
    scene.buy(SHIP, ONE)
    margin = HOME_PRICE - BLOC_PRICE
    bought = scene.close()
    assert bought.gdp - still.gdp == (0 if gdp else margin)
    assert bought.profit - still.profit == (0 if profit else margin)
    assert (bought.tax == still.tax) is profit

    scene.open()
    scene.land()
    assert scene.sell_home(SHIP, ONE, HOME_PRICE) == BLOC_PRICE
    sold = scene.close()
    # 市場の段で値段が動かない場面なので、切の側は売れた月に 0（買った月に数え終えている）
    assert sold.items[books.INVENTORY] == (-BLOC_PRICE if profit else -HOME_PRICE)
    assert sold.stock - still.stock == (margin if gdp else 0)
    assert sold.gdp - still.gdp == (margin if gdp else 0)
    assert traders.cargo_book(scene.trader) == traders.cargo_book(
        Scene(game, traded[0]).trader
    )  # 荷を売り切れば、仕入れ値も残らない


def test_a_later_fall_in_price_is_not_left_in_gdp(game, traded, switches):  # noqa: F811
    """買った後に島の値段が下がって売れたら、数える差益は実際に売れた値段の分だけ（切なら、買った月の
    高い値段で数えた差益が残る）。"""
    totals = {}
    for on in (False, True):
        switches(on, on)
        still = quiet(game, traded[0])
        scene = Scene(game, traded[0])
        scene.buyer.economy.prices[SHIP] = HOME_PRICE
        scene.buy(SHIP, ONE)
        total = scene.close().gdp - still.gdp
        scene.open()
        scene.land()
        low = 2 * BLOC_PRICE
        scene.buyer.economy.prices[SHIP] = low
        scene.sell_home(SHIP, ONE, low)
        totals[on] = total + scene.close().gdp - still.gdp
    assert totals[True] == BLOC_PRICE  # 売り値（仕入れ値の 2 倍）− 仕入れ値
    assert totals[False] == HOME_PRICE - BLOC_PRICE


# --- 運賃・港の使用料・関税 ---------------------------------------------------------------


def test_landing_costs_join_the_cargo(game, traded, switches):  # noqa: F811
    """運賃は船出の月に、港の使用料と関税は着いた月に、払った額だけ荷の仕入れ値が増える（もうけは
    動かない）。着いた月は商社の在庫の出入りが無くても数える。GDP には、その月に働いた船と港の売上
    と、関税が入る。"""
    switches(True, True)
    still = quiet(game, traded[0])
    scene = Scene(game, traded[0])
    qty, price = 10 * ONE, 1_000_000
    scene.bloc["no_tariff"] = False
    scene.buyer.policy.tariffs[CARGO] = 1000
    held = scene.buy(CARGO, qty, price)
    freight = held - money_of(price, qty)
    assert freight > 0
    month = scene.close()
    assert month.profit == still.profit
    assert month.items[books.FREIGHT] == still.items.get(books.FREIGHT, 0) + freight

    scene.open()
    scene.land()
    assert scene.trader.id not in books.stock_flows(scene.buyer)
    cost = traders.cargo_changes(scene.buyer, game.config)[scene.trader.id]
    tariff = part(money_of(price, qty), 1000)
    fee = cost - tariff
    assert fee > 0
    landed = scene.close()
    assert landed.items[books.TARIFF] == tariff
    assert landed.profit == still.profit
    assert landed.gdp - still.gdp == fee + tariff


# --- 売れずに無くなる荷 -------------------------------------------------------------------


def test_lost_cargo_leaves_at_its_average_cost(game, traded, switches):  # noqa: F811
    """沈んだ・傷んだ・廃棄した・取り立てられた荷は、島の値段によらず、平均の仕入れ値の分だけ減る。"""
    switches(True, True)
    ctx = _context(game, traded[0])

    scene = Scene(game, traded[0])  # 沈む: 運ぶ途中の荷が消える
    scene.buyer.economy.prices[CARGO] = 10**9
    # 手元に同量の安い荷を置く。沈んだ便の代金と運賃だけでなく、全体の平均で減る。
    stock.add(scene.trader.stock, CARGO, 4 * ONE, scene.world.turn, game.defs.goods)
    traders.entry(scene.trader, CARGO)["held"] = [4 * ONE, 800_000]
    held = scene.buy(CARGO, 4 * ONE, 1_000_000)
    assert held > 800_000
    scene.open()
    scene.round._sink_cargo(scene.buyer, scene.shipment())
    loss = (800_000 + held) // 2
    assert traders.cargo_changes(scene.buyer, game.config)[scene.trader.id] == -loss

    def month(good, batches, qty, value, transit=0):
        """商社に 1 つの財だけを持たせた月。"""
        scene = Scene(game, traded[0])
        scene.buyer.economy.prices[good] = 10**9
        scene.trader.stock[good] = batches
        traders.entry(scene.trader, good).update(held=[qty, value], transit=transit)
        scene.open()
        return scene, lambda: traders.cargo_changes(scene.buyer, game.config)[scene.trader.id]

    life = game.defs.goods["grain"]["shelf_life"]  # 傷む: 5000 のうち古い 4000
    scene, change = month("grain", [[0, 4000], [life, 1000]], 5000, 50_000)
    Market._spoil(scene.buyer, SimpleNamespace(turn=life, defs=game.defs, config=game.config))
    assert change() == -40_000

    scene, change = month(CARGO, [[0, 2000]], 2000, 30_000)  # 廃棄: 全部
    item = traders.entry(scene.trader, CARGO)
    item["age"] = game.config.get("trade.dispose_write_off")
    assert traders._write_off(scene.buyer, game.config, scene.trader, CARGO, item)
    assert change() == -30_000

    # 取り立て: 商社の記録（held）はまだ減っていないが、無くなった分は除いて数える
    scene, change = month("fuel", [[0, 3000]], 4000, 80_000, transit=1000)
    f = scene.trader
    tile = scene.buyer.tile(f.x, f.y)
    got = occupation.requisition(scene.world, ctx, scene.buyer, tile, {"fuel": 2000})
    assert got == {"fuel": 2000}
    assert traders.entry(f, "fuel")["held"] == [4000, 80_000]
    assert change() == -40_000
    traders._forget_lost(f)  # 貿易の段の終わりに記録から外しても、数えは変わらない
    assert traders.entry(f, "fuel")["held"] == [2000, 40_000]
    assert change() == -40_000


@pytest.mark.parametrize(("gdp", "profit"), [(True, False), (False, True), (True, True)])
def test_scrapping_unsold_cargo_is_a_loss_but_does_not_lower_gdp(
    game,  # noqa: F811
    traded,  # noqa: F811
    switches,
    gdp,
    profit,
):
    """売れ残りの輸送船を廃棄した月は、商社の損益に仕入れ値の全部が損に出るが、GDP は下がらない
    （測り w330-ship-cap2-1222 で、5〜8 億 D の船を廃棄した月に、島の GDP がマイナスになった）。
    同じ月にほかの荷が売れた差益は、どちらにも出る。片方だけ入れると、もう片方は、廃棄した船の
    その月の島の値段の分だけ減る。"""
    switches(gdp, profit)
    still = quiet(game, traded[0])
    scene = Scene(game, traded[0])
    prices = scene.buyer.economy.prices
    prices[SHIP], prices[CARGO] = BLOC_PRICE, 3_000_000
    ship = scene.buy(SHIP, 2 * ONE)
    scene.land()
    scene.buy(CARGO, ONE, 1_000_000)
    scene.land()
    scene.close()

    scene.open()
    prices[SHIP] = BLOC_PRICE // 5  # 売れないまま値段が下がった
    margin = 3_000_000 - scene.sell_home(CARGO, ONE, 3_000_000)
    assert margin > 0
    item = traders.entry(scene.trader, SHIP)
    item["age"] = game.config.get("trade.dispose_write_off")
    assert traders._write_off(scene.buyer, game.config, scene.trader, SHIP, item)
    month = scene.close()
    left = 2 * prices[SHIP]  # 廃棄した船の、その月の島の値段
    assert month.gdp - still.gdp == (margin if gdp else -left)
    assert month.stock - still.stock == month.gdp - still.gdp
    assert month.profit - still.profit == (margin - ship if profit else -left)

    scene.open()  # 次の月には残らない
    assert scene.close().gdp == still.gdp


@pytest.mark.parametrize("disposing", [False, True])
@pytest.mark.parametrize("way", ["sell_home", "sell_bloc"])
def test_selling_off_leftovers_below_cost_does_not_lower_gdp(
    game,  # noqa: F811
    traded,  # noqa: F811
    switches,
    way,
    disposing,
):
    """値下げの段に入った売れ残り（trade.dispose）が、島か圏で仕入れ値より安く売れた月も、廃棄と同じで、
    損は商社の損益だけに出る。ふだんの売り（disposing が False）で仕入れ値を割った損は、GDP からも
    引く。どちらも、高く売れた分の差益は GDP に入る。"""
    switches(True, True)
    still = quiet(game, traded[0])
    scene = Scene(game, traded[0])
    scene.buy(SHIP, 2 * ONE)
    scene.land()
    scene.close()

    low, high = BLOC_PRICE // 5, 3 * BLOC_PRICE // 2
    if disposing:  # 値下げの段（初めは、始めたときの島の値段の半分）
        item = traders.entry(scene.trader, SHIP)
        item.update(x=0, m=0, age=game.config.get("trade.dispose")[0][0])
        assert traders._dispose_price(game.config, item, 2 * low, 2 * ONE) == low
    for price in (low, high):
        scene.open()
        scene.buyer.economy.prices[SHIP] = price
        assert getattr(scene, way)(SHIP, ONE, price) == BLOC_PRICE
        month = scene.close()
        margin = price - BLOC_PRICE
        assert month.profit - still.profit == margin
        assert month.gdp - still.gdp == (max(0, margin) if disposing else margin)


@pytest.mark.parametrize("stopped", [False, True])
@pytest.mark.parametrize("how", ["sunk", "taken"])
def test_costs_of_landed_cargo_do_not_leak_into_the_lost_cargo(
    game,  # noqa: F811
    traded,  # noqa: F811
    switches,
    how,
    stopped,
):
    """同じ品の便が 2 つあり、片方が沈むか取り立てられた月に、もう片方が着く: 減るのは無くなった荷の
    仕入れ値だけで、着いた荷の使用料と関税は残った荷に全部付く（ネオンの見直し #9717）。止まって
    差し押さえられた商社（貿易の段の終わりに記録を見直さない）でも、次の月に着く便でも同じ。"""
    switches(True, True)
    scene = Scene(game, traded[0])
    scene.bloc["no_tariff"] = False
    good = "fuel"  # 占領軍が取り立てる財
    scene.buyer.policy.tariffs[good] = 1000
    qty = 10 * ONE
    cost = scene.buy(good, qty, 1_000_000)
    lost = scene.shipment()
    assert scene.buy(good, qty, 1_000_000) == cost
    first = scene.shipment()
    scene.buy(good, qty, 1_000_000)
    second = scene.shipment()
    if stopped:
        scene.trader.ext["halted_until"] = scene.world.turn + 5
        scene.trader.economy["foreclosed"] = {"since": scene.world.turn}
        assert scene.trader not in traders_of(scene.buyer, game.config)

    def change():
        return traders.cargo_changes(scene.buyer, game.config)[scene.trader.id]

    if how == "taken":
        scene.open()
        scene.unload(lost)
        assert change() == scene.costs() > 0

    scene.open()
    if how == "sunk":
        scene.round._sink_cargo(scene.buyer, lost)
    else:
        f = scene.trader
        ctx = _context(game, scene.world)
        tile = scene.buyer.tile(f.x, f.y)
        got = occupation.requisition(scene.world, ctx, scene.buyer, tile, {good: qty})
        assert got == {good: qty}
        # 3 便の平均の仕入れ値で減る（着いた 1 便だけが使用料と関税を払っている）
        cost = traders.entry(f, good)["held"][1] // 3
    scene.unload(first)
    assert scene.costs() > 0
    assert change() == scene.costs() - cost

    scene.open()
    scene.unload(second)
    assert change() == scene.costs() > 0


def test_costs_of_cargo_without_a_record_are_spent_when_paid(game, traded, switches, monkeypatch):  # noqa: F811
    """荷を待つ決まり（FM-83）が切のとき、止まった差し押さえの商社を国が買い取ると荷の記録が消える。
    その後に着いた便の使用料と関税は、払った月の費用で終わる。量のない荷の仕入れ値として残り、次に
    同じ品を買った月に在庫の増えとして戻ることはない（ネオンの見直し #9717・#9729）。"""
    switches(True, True)
    monkeypatch.setitem(game.config.raw["firms"], "receiver_awaits_cargo", False)
    scene = Scene(game, traded[0])
    scene.buy(CARGO, 10 * ONE, 1_000_000)
    shipment = scene.shipment()
    firms.restart(scene.buyer, _context(game, scene.world), scene.trader, OWNER_STATE, 1, False)
    assert traders.goods_of(scene.trader) == {}
    scene.open()
    scene.unload(shipment)
    assert scene.costs() > 0
    assert traders.entry(scene.trader, CARGO)["held"] == [0, 0]
    assert traders.cargo_changes(scene.buyer, game.config)[scene.trader.id] == 0

    scene.open()
    scene.buy(CARGO, 10 * ONE, 1_000_000)
    assert traders.cargo_changes(scene.buyer, game.config)[scene.trader.id] == scene.paid()


def test_costs_left_without_cargo_are_cleared(game, traded, switches):  # noqa: F811
    """量のない荷に残った額は、次に買った荷の仕入れ値に混ざる前に消す（#9729）: 切の間に残った世界を
    途中で入にした月は市場の段の初めに（島の市場での仕入れは、荷下ろしより前にある）、引き取り契約の
    荷を同じ月の市場で売り切って代金だけが後から付いた月は荷下ろしの前に。"""
    scene = Scene(game, traded[0])
    held = traders.entry(scene.trader, CARGO)["held"]

    def change():
        return traders.cargo_changes(scene.buyer, game.config)[scene.trader.id]

    held[:] = [0, 22_330]
    switches(True, True)
    scene.open()
    traders.bought_home(scene.trader, CARGO, ONE, 5_000)
    stock.add(scene.trader.stock, CARGO, ONE, scene.world.turn, game.defs.goods)
    assert held == [ONE, 5_000]
    assert change() == 5_000

    sold = stock.take(scene.trader.stock, CARGO, ONE)
    assert traders.sold_home(scene.trader, CARGO, sold) == 5_000
    scene.open()
    held[:] = [0, 5_000]
    scene.unload()
    assert held == [0, 0]
    assert change() == 0


def test_stopped_and_seized_traders_are_counted_too(game, traded, switches):  # noqa: F811
    """止まっている商社や差し押さえられた商社の荷も、月の初めと終わりの両方で数える（どちらかだけに
    数えると、荷の全部がその月の在庫の増減に出る）。"""
    switches(True, True)
    scene = Scene(game, traded[0])
    held = scene.buy(CARGO, ONE, 1_000_000)
    scene.trader.ext["halted_until"] = scene.world.turn + 5
    scene.trader.economy["foreclosed"] = scene.world.turn
    assert scene.trader not in traders_of(scene.buyer, game.config)
    assert traders.cargo_changes(scene.buyer, game.config)[scene.trader.id] == held
    scene.open()
    assert traders.cargo_changes(scene.buyer, game.config)[scene.trader.id] == 0
    scene.round._sink_cargo(scene.buyer, scene.shipment())
    assert traders.cargo_changes(scene.buyer, game.config)[scene.trader.id] == -held


def test_state_trader_selling_below_cost_breaks_even_with_the_subsidy(
    game,  # noqa: F811
    traded,  # noqa: F811
    switches,
    monkeypatch,
):
    """計画経済の島の国営の商社が公定価格で仕入れ値より安く売った月は、価格差の補給金（FX-52）で損益が
    0 になる（仕入れ値で数えるので、補給金と在庫の評価が二重にならない）。残りの赤字まで国庫が埋める
    FX-133 は切にして、価格差の分だけを見る。"""
    switches(True, True)
    monkeypatch.setitem(game.config.raw["trade"], "planned_loss_cover", False)

    def prepare():
        scene = Scene(game, traded[0])
        scene.buyer.ext["plan"] = {"prices": {SHIP: BLOC_PRICE // 5}}  # 公定価格のある島
        scene.trader.owner = OWNER_STATE
        return scene

    base = prepare()
    base.close()
    base.open()
    still = base.close()
    scene = prepare()
    low = BLOC_PRICE // 5
    scene.buyer.economy.prices[SHIP] = low
    scene.buy(SHIP, ONE)
    scene.close()
    scene.open()
    scene.land()
    ledger.pay(scene.buyer, ledger.CB, ledger.GOV, 2 * BLOC_PRICE, "trade")
    assert scene.sell_home(SHIP, ONE, low) == BLOC_PRICE
    month = scene.close()
    assert month.items[books.SUBSIDY] == BLOC_PRICE - low
    assert month.profit == still.profit


# --- 動いている世界 ----------------------------------------------------------------------


def test_running_world_loses_nothing_between_turns(
    game,  # noqa: F811
    traded,  # noqa: F811
    switches,
    monkeypatch,
):
    """両方入で何ターンか回す（売れ残りの値下げと廃棄を早める）: 商社ごとの在庫の増減は、損益では
    荷の仕入れ値の増減そのもので、GDP では処分で出た損の分だけ多い。前のターンの終わりから次の
    市場の段までに数え漏れがなく、GDP の両側が毎ターン合う。"""
    switches(True, True)
    monkeypatch.setitem(game.config.raw["trade"], "dispose", [[1, 0.1]])
    monkeypatch.setitem(game.config.raw["trade"], "dispose_write_off", 2)
    world = copy.deepcopy(traded[0])
    kind = game.config.get("trade.trader_facility")
    # 今持っている荷の仕入れ値を 2 倍にしておく（世界の育ち方しだいで、仕入れ値を割って売れる荷が
    # 1 つも無いことがあるので、値下げの売りで損が出る荷を必ず用意する）
    for island in world.islands.values():
        for f in traders_of(island, game.config):
            for item in traders.goods_of(f).values():
                if item.get("held"):
                    item["held"][1] *= 2
    last: dict[tuple[int, int], int] = {}
    seen, sold_off, scrapped = [], [], []
    note = traders.note_disposal

    def watch(island, config, f, good, cost, received=None):
        before = island.scratch.get(traders.CARGO_DISPOSED, {}).get(f.id, 0)
        note(island, config, f, good, cost, received)
        lost = island.scratch.get(traders.CARGO_DISPOSED, {}).get(f.id, 0) - before
        (scrapped if received is None else sold_off).append(lost)

    monkeypatch.setattr(traders, "note_disposal", watch)

    def keep(w):
        assert check(w) == []
        for island in w.islands.values():
            opening = island.scratch[traders.CARGO_OPENING]
            lost = island.scratch.get(traders.CARGO_DISPOSED, {})
            changes = island.scratch["inventory_changes"]
            books_ = {b.facility: b.items for b in island.books}
            for f in (f for f in island.facilities if f.kind == kind):
                now = traders.cargo_book(f)
                if f.id not in books_:  # 建て直した商社の、決算がまだ無い月（荷も無い）
                    assert now == 0
                    continue
                assert books_[f.id].get(books.INVENTORY, 0) == now - opening[f.id]
                assert changes[f.id] == now - opening[f.id] + lost.get(f.id, 0)
                assert opening[f.id] == last.get((island.id, f.id), opening[f.id])
                last[island.id, f.id] = now
                seen.append(changes[f.id])
            assert island.stats["gdp.gap"] == 0

    for _ in range(4):  # 廃棄まで進む荷があるかは世界の道筋で変わるので、出るまで半年ずつ回す
        run(game, world, 6, keep)
        if any(scrapped) and any(sold_off):
            break
    assert any(seen)
    assert any(sold_off), "値下げの段の売りで損が出ていない"
    assert any(scrapped), "廃棄が起きていない"
