"""商社が、島で売れている輸入の財の仕入れを止めない（FX-111。trade.steady_import、台帳 9b W-254）。

荷が足りている島では、商社の売りで島の値段が売りの下限（FX-63。取り分なし）まで下がる。輸入が
引き合うかは取り分（trade.trader_cut）を引いて見るので、売れているのに「引き合わない」となって持つ量が
0・狙う量が毎ターン 2 割減り、荷が切れてから小さい量で立ち上げ直していた（記録だけの回し
w254-dig2-1222）。入なら:

- 持ちすぎの線までの荷は、下限に取り分を乗せた値から売る。線を超えた荷は今までどおり
- その値で売れてから trade.clearance_turns ターンのうちは仕入れを続ける（引き合うかと圏の指値は
  取り分を引かずに見る。trade.steady_keep_cut が入なら、指値は取り分を引いたまま）。扱っていない
  財を始めるのは、取り分が残るときだけ
- trade.steady_goods に書いた財だけに当てる形と、島の作り手で足りる財には当てない形
  （trade.steady_home_cover。家計が買うのを後に回せる財は trade.steady_luxury_cover）もある
"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core import facilities, stock
from hakoniwa_core.economy import freight
from hakoniwa_core.game import load_game
from hakoniwa_core.modules import trade as trade_stage
from hakoniwa_core.state import MarketRecord
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.trade import blocs, island_state, traders, traders_of
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.units import BASIS, part, round_money, to_basis

from .test_trade import run
from .test_trader_ask import _round
from .trader_helpers import ensure_trader, set_market


@pytest.fixture(scope="module")
def game():
    """FX-111 の切り替えを、どれも切にそろえた設定。試験ごとに、見る物だけを入にする。"""
    game = load_game()
    off = {"steady_import": False, "steady_keep_cut": False}
    covers = {"steady_home_cover": 0.0, "steady_luxury_cover": 0.0}
    game.config.raw["trade"].update(off | covers)
    return game


@pytest.fixture(scope="module")
def traded(game):
    world = generate_world(7, 4, game.config, game.defs)
    run(game, world, 30)
    return world


@pytest.fixture
def switched_on(game, monkeypatch):
    monkeypatch.setitem(game.config.raw["trade"], "steady_import", True)


@pytest.fixture
def importer(game, traded):
    """市場経済の島の商社が、圏で鋼鉄を仕入れて島で売る。圏の決済通貨は島の通貨（外貨に直す計算も
    見る試験は、use_foreign_money で替える）。"""
    world = copy.deepcopy(traded)
    island = next(i for i in world.islands.values() if not traders.is_planned(i))
    f = ensure_trader(game, island, world.turn + 1)
    good = "steel"
    [bloc] = blocs.blocs(world)
    bloc["currency"] = island.id
    bloc["prices"][good] = 100_000
    view = dict(currency=island.id, members=len(bloc["members"]), cells=1, supply=[good])
    view["prices"] = {good: bloc["prices"][good]}
    island_state(island)["blocs"] = {str(bloc["id"]): view}
    island_state(island).pop(traders.PRICE_AVERAGE, None)
    island.economy.prices[good] = 200_000
    island.markets = [MarketRecord(good, 200_000, 1000, 5000, 1500, "trade")]
    # 運賃を引いた手取りを見分けられるように、商社の運賃を 2% にする（ターンを回すと数え直される）。
    freight.facility_rates(island, game.defs, game.config)[f.id] = to_basis(0.02)
    traders.goods_of(f).pop(good, None)
    f.stock.pop(good, None)
    item = traders.entry(f, good)
    item.update(dir=traders.IMPORT, bm=bloc["id"], m=1000)
    return world, island, f, good, item


def use_foreign_money(world, island, good):
    """圏の決済通貨を、1 単位が自国通貨 2 単位の外貨に替える（値段の値打ちは同じ）。"""
    [bloc] = blocs.blocs(world)
    currency = next(i for i in world.islands if i != island.id)
    fxrates.rates(island)[str(currency)] = 2 * BASIS
    for shown in (bloc, traders.view_for(island, bloc["id"])):
        shown["currency"] = currency
        shown["prices"][good] //= 2


def line_of(game, good, m):
    turns = stock.target_turns(game.config.get("market.inventory_turns"), game.defs.goods, good)
    return round(m * turns * game.config.get("market.clearance_ratio"))


def hold_stock(game, world, f, good, item, qty, unit_value):
    """商社に、傷みかけでない荷 qty（仕入れ値 unit_value）を持たせる。"""
    f.stock.pop(good, None)
    stock.add(f.stock, good, qty, world.turn, game.defs.goods)
    item["held"] = [qty, unit_value * qty // 1000]
    item["transit"] = 0


def asks(game, world, island, f, good):
    return [
        o
        for o in traders.home_orders(island, game.defs, game.config, world.turn + 1)
        if o.facility is f and o.good == good and o.side == "sell" and o.limit is not None
    ]


def with_cut(game, value):
    cut = to_basis(game.config.get("trade.trader_cut"))
    return value * BASIS // (BASIS - cut) + 1


def home_for(game, p):
    """圏の今の値段でちょうど引き合う島の値段: (取り分なし, 取り分あり)。間の値段では、取り分を
    引かなければ引き合い、引けば引き合わない。"""
    assert p.import_floor > 0, "圏に売りがない"
    cut = to_basis(game.config.get("trade.trader_cut"))
    return p.import_floor * (BASIS - cut) // BASIS, p.import_floor


def test_the_defaults_keep_the_goods_the_island_cannot_make():
    """2026-12-30 から既定で入（W-364）: どの財にも当て、指値の取り分は残す。島の作り手で足りる
    財と、島に作り手のいる消費財・嗜好品・自動車は続けない。"""
    trade = load_game().config.get("trade")
    assert (trade["steady_import"], trade["steady_goods"]) == (True, [])
    assert trade["steady_keep_cut"] is True
    assert (trade["steady_home_cover"], trade["steady_luxury_cover"]) == (1.0, 0.01)


# --- 切なら前のまま ---------------------------------------------------------------------------


def test_switched_off_sales_leave_no_mark(game, importer):
    world, island, f, good, item = importer
    item["m"] = 1000
    traders.record_home_sales(island, game.defs, game.config, f, good, (500, 500, 0, 0))
    assert traders.STEADY not in item
    assert traders.steady_goods(island, game.config) == set()
    item[traders.STEADY] = 3  # 入のときに付いた印が残っていても、切なら見ない
    assert traders.steady_goods(island, game.config) == set()
    assert not traders.prospects(island, game.defs, game.config)[good].steady


# --- 売り値: 持ちすぎの線までは取り分を乗せる -------------------------------------------------


def test_the_usual_stock_is_offered_with_the_cut_and_the_excess_without(
    game, importer, monkeypatch
):
    world, island, f, good, item = importer
    item["m"] = 1000
    line = line_of(game, good, 1000)
    price = island.economy.prices[good]
    floor = price * 99 // 100  # 値幅の中に収まる下限
    monkeypatch.setattr(traders, "sell_floor", lambda *a: floor)
    asked = with_cut(game, floor)
    hold_stock(game, world, f, good, item, line, floor)
    assert [o.limit for o in asks(game, world, island, f, good)] == [floor]  # 切
    monkeypatch.setitem(game.config.raw["trade"], "steady_import", True)
    assert [o.limit for o in asks(game, world, island, f, good)] == [asked]
    assert asked - part(asked, to_basis(game.config.get("trade.trader_cut"))) >= floor
    # 持ちすぎの線を超えた荷は、前のとおり取り分なしの下限で売る
    hold_stock(game, world, f, good, item, line + 1, floor)
    assert [o.limit for o in asks(game, world, island, f, good)] == [floor]
    # 値下げを始めた後の線は、始めたときの線
    item[traders.OUTLET] = {"turns": 1, "line": line + 1}
    assert [o.limit for o in asks(game, world, island, f, good)] == [asked]
    # やめるところの財（狙う量 0）の荷は、値下げを始めたときの線の内でも、早く売り切る
    item["m"] = 0
    assert [o.limit for o in asks(game, world, island, f, good)] == [floor]


def test_the_ask_stays_within_the_band(game, importer, monkeypatch, switched_on):
    """取り分を乗せた値が値幅の上端より高ければ、上端で売る（売れずに残らないように）。"""
    world, island, f, good, item = importer
    item["m"] = 1000
    price = island.economy.prices[good]
    monkeypatch.setattr(traders, "sell_floor", lambda *a: price * 2)
    hold_stock(game, world, f, good, item, 1000, price * 2)
    (order,) = asks(game, world, island, f, good)
    _, high = traders.auction.band(price, to_basis(game.config.get("market.band")))
    assert order.limit == high


def test_a_scrap_under_one_unit_is_also_offered_in_the_outlet(game, importer, monkeypatch):
    """1 単位に届かない売れ残りの端数は、ふだんの指値で売れ残れば、アウトレットで値段を問わずに
    売り切る（一番高い買いのわずかに上の値で売りに出続けると、売れないまま、品不足の値上がりも
    止まる）。端数だけのターンは売る荷がないのと同じで、続ける印は付かない。"""
    world, island, f, good, item = importer
    item["m"] = 1000
    price = island.economy.prices[good]
    floor = price * 99 // 100
    monkeypatch.setattr(traders, "sell_floor", lambda *a: floor)

    def offers(qty):
        hold_stock(game, world, f, good, item, qty, floor)
        return [(o.qty, o.limit, o.clearance) for o in asks(game, world, island, f, good)]

    assert offers(999) == [(999, floor, False)]  # 切
    monkeypatch.setitem(game.config.raw["trade"], "steady_import", True)
    asked = with_cut(game, floor)
    assert offers(999) == [(999, 1, True), (999, asked, False)]
    assert offers(1000) == [(1000, asked, False)]
    traders.record_home_sales(island, game.defs, game.config, f, good, (999, 999, 0, 0))
    assert traders.STEADY not in item
    traders.record_home_sales(island, game.defs, game.config, f, good, (1000, 999, 0, 0))
    assert item[traders.STEADY] == game.config.get("trade.clearance_turns")


def test_a_scrap_sold_in_the_outlet_does_not_move_the_price(
    game, importer, monkeypatch, switched_on
):
    """ふだんの指値で売れなかった端数はそのターンのうちにアウトレットで売れ、島の値段は、端数を
    アウトレットに出さなかったときと同じ。"""
    record, orders = traders.record_home_sales, traders.home_orders
    _, home, _, good, _ = importer
    price = home.economy.prices[good]

    def turn(outlet):
        world, island, f, _, item = copy.deepcopy(importer)
        # 通常の値段で買う 1 単位は倉庫から。商社の端数には半額の買いだけが残る。
        stock.add(island.warehouse, good, 1000, world.turn, game.defs.goods)
        hold_stock(game, world, f, good, item, 500, 2 * price)
        seen = []

        def recorded(here, defs, config, trader, g, sales):
            if trader is f and g == good:
                seen.append(tuple(sales))
            return record(here, defs, config, trader, g, sales)

        def offered(*args):
            return [
                o for o in orders(*args) if o.facility is not f or o.good != good or not o.clearance
            ]

        with monkeypatch.context() as patch:
            bids = [(1000, price), (500, price // 2)]
            set_market(patch, island, f, good, price, bids=bids)
            # 仕入れ直しの値が安くても、端数が通常の板で売れないようにする。
            floor = traders.sell_floor

            def sell_floor(trader, g, *args):
                return 2 * price if trader is f and g == good else floor(trader, g, *args)

            patch.setattr(traders, "sell_floor", sell_floor)
            patch.setattr(traders, "record_home_sales", recorded)
            if not outlet:
                patch.setattr(traders, "home_orders", offered)
            game.engine.run_turn(world)
        cut = 500 if outlet else 0
        assert seen == [(500, 0, cut, cut)]
        if outlet:
            assert 0 < island.stats[f"clearance.paid.{good}"] <= price // 4
        return island.economy.prices[good]

    assert turn(True) == turn(False) == price


def test_the_cut_is_given_up_when_nothing_sells_at_it(game, importer, monkeypatch, switched_on):
    """取り分を乗せた値で clearance_turns ターン続けて 1 つも売れなければ、取り分なしの下限で売る。
    島の値段が取り分を乗せた値に戻って売れるか、荷がなくなれば、また取り分を乗せる。"""
    world, island, f, good, item = importer
    turns = game.config.get("trade.clearance_turns")
    price = island.economy.prices[good]
    floor = price * 99 // 100
    monkeypatch.setattr(traders, "sell_floor", lambda *a: floor)
    asked = with_cut(game, floor)
    item.update(m=1000, restock=floor)
    hold_stock(game, world, f, good, item, 1000, floor)

    def ask():
        return [o.limit for o in asks(game, world, island, f, good)]

    def sell(sold, at):
        island.economy.prices[good] = at
        traders.record_home_sales(island, game.defs, game.config, f, good, (1000, sold, 0, 0))
        island.economy.prices[good] = price
        return item.get(traders.STEADY)

    for _ in range(turns):
        assert ask() == [asked]
        assert sell(0, price) is None
    assert ask() == [floor]
    # 下限まで下げて売れても、続ける印は付かず、次も下限で売る
    assert sell(10, floor) is None
    assert ask() == [floor]
    # 島の値段が取り分を乗せた値に運賃を足した額に届いて売れれば、印を付けて元の売り方に戻す
    # （板に出す指値は運賃を足した値なので、運賃の分が足りないとまた売れ残る。ネオン #9802）
    rate = freight.facility_rates(island, game.defs, game.config)[f.id]
    assert rate > 0
    assert sell(10, asked) is None
    assert sell(10, -(-asked * BASIS // (BASIS - rate)) + 1) == turns
    assert ask() == [asked]
    for _ in range(turns):
        sell(0, price)
    assert ask() == [floor]
    traders.record_home_sales(island, game.defs, game.config, f, good, (0, 0, 0, 0))  # 荷がない
    assert ask() == [asked]


# --- 続ける印: 取り分を乗せた値で売れてから clearance_turns ターン -----------------------------


def test_a_sale_keeps_the_good_for_the_clearance_turns(game, importer, switched_on):
    _, island, f, good, item = importer
    turns = game.config.get("trade.clearance_turns")
    item["m"] = 1000
    line = line_of(game, good, 1000)

    def sell(*sales):
        traders.record_home_sales(island, game.defs, game.config, f, good, sales)
        return item.get(traders.STEADY)

    assert sell(line, 0, 0, 0) is None  # 売れなければ付かない
    assert sell(line, 1, 0, 0) == turns
    assert good in traders.steady_goods(island, game.config)
    item["transit"] = 100
    assert sell(0, 0, 0, 0) == turns  # 運ぶ途中の荷が着くのを待つターンは数えない
    item["transit"] = 0
    assert sell(line, 0, 0, 0) == turns - 1  # 売れないターンは減らす
    assert sell(line, 5, 0, 0) == turns  # また売れれば戻す
    # 持ちすぎの線を超えて取り分なしで出したターンは、売れれば減らさず、戻しもしない
    assert sell(line, 0, 0, 0) == turns - 1
    for _ in range(turns + 1):
        assert sell(line + 1, line + 1, 0, 0) == turns - 1
    for left in range(turns - 2, 0, -1):
        assert sell(line, 0, 0, 0) == left
    assert sell(line, 0, 0, 0) is None
    assert good not in traders.steady_goods(island, game.config)
    assert sell(line + 1, line + 1, 0, 0) is None  # 線を超えた荷が売れただけでは付かない
    item["m"] = 0  # やめるところの財の荷が売れても付かない
    assert sell(1, 1, 0, 0) is None


def test_the_mark_runs_out_when_nothing_is_in_hand_or_on_the_way(game, importer, switched_on):
    """圏の値段が高い、外貨がないなどで仕入れられず、手元にも運ぶ途中にも荷がないターンが続けば、続ける
    印は外れる（売り注文が出ないからと印だけが残らない。ネオン #9763）。"""
    _, island, f, good, item = importer
    turns = game.config.get("trade.clearance_turns")
    item.update(m=1000, held=[0, 0], transit=0)
    item[traders.STEADY] = turns
    for left in range(turns - 1, 0, -1):
        traders.record_home_sales(island, game.defs, game.config, f, good, (0, 0, 0, 0))
        assert item[traders.STEADY] == left
    traders.record_home_sales(island, game.defs, game.config, f, good, (0, 0, 0, 0))
    assert traders.STEADY not in item


# --- 引き合うかと圏の指値: 続けている財は取り分を引かない --------------------------------------


@pytest.mark.parametrize("foreign", [False, True], ids=["own_money", "foreign_money"])
def test_steady_goods_are_judged_and_bid_without_the_cut(game, importer, switched_on, foreign):
    world, island, f, good, item = importer
    if foreign:
        use_foreign_money(world, island, good)
    before = traders.prospects(island, game.defs, game.config)
    assert before[good].import_start == before[good].import_limit and not before[good].steady
    item[traders.STEADY] = 1
    after = traders.prospects(island, game.defs, game.config)
    assert after[good].steady
    assert after[good].import_start == before[good].import_start
    assert after[good].import_limit > before[good].import_limit
    assert after[good].import_rate > before[good].import_rate  # 外貨もその分高いレートまで買う
    for other, p in after.items():  # ほかの財の見込みは変わらない
        if other != good:
            assert p == before[other]
    # 圏に出す注文の指値も同じ見方（圏の値幅の上端まで）
    bloc = blocs.find(world, after[good].import_bloc)
    r = _round(game, world)
    r.found[island.id] = before
    old, _ = r._import_terms(island, good, bloc)
    r.found[island.id] = after
    new, _ = r._import_terms(island, good, bloc)
    assert old is not None and new is not None
    assert new.limit >= old.limit
    assert new.cost == old.cost  # 原価の見積もりは変えない
    # 値幅の上端に当たらない島の値段では、見込みの指値と同じ額になり、圏の値段に届く
    island.economy.prices[good] = sum(home_for(game, after[good])) // 2
    p = traders.prospects(island, game.defs, game.config)[good]
    r.found[island.id] = {good: p}
    terms, _ = r._import_terms(island, good, bloc)
    assert p.import_bloc == bloc["id"]
    assert terms.limit == p.import_limit > p.import_price >= p.import_start


def test_a_trader_winding_up_does_not_keep_the_good(game, importer, switched_on):
    """管財人が運ぶ途中の荷を待って畳む商社（FM-83）は仕入れないので、続けている財に数えない。"""
    _, island, f, good, item = importer
    for other in traders_of(island, game.config):
        for x in traders.goods_of(other).values():
            x.pop(traders.STEADY, None)
    item[traders.STEADY] = 3
    f.economy[traders.SEIZED] = {"turn": 1, "run": True}  # 管財人が動かしている商社は仕入れる
    assert f in traders_of(island, game.config)
    assert good in traders.steady_goods(island, game.config)
    f.economy[traders.SEIZED][traders.AWAIT_CARGO] = 1
    assert f in traders_of(island, game.config)
    assert good not in traders.steady_goods(island, game.config)


# --- 狙う量と持つ量 ---------------------------------------------------------------------------


def in_the_cut_band(game, importer):
    """島の値段を、取り分なしなら引き合い、取り分を引くと引き合わない所に置く。島に買い手がいて、
    このターンは荷がなく（売り切った）、売れた量は狙う量と同じ。"""
    world, island, f, good, item = importer
    p = traders.prospects(island, game.defs, game.config)[good]
    low, high = home_for(game, p)
    island.economy.prices[good] = (low + high) // 2
    item.update(m=1000, hold=3000, held=[500, 500 * low // 1000], transit=0)
    f.stock.pop(good, None)
    stock.add(f.stock, good, 500, world.turn, game.defs.goods)
    island.markets = [m for m in island.markets if m.good != good]
    island.markets.append(
        MarketRecord(good, island.economy.prices[good], 1000, 5000, 1500, "trade")
    )
    island.scratch[traders.TRUE_SHORT] = {}
    traders.state_of(f)["turn"] = {"sold": {good: 1000}}
    q = traders.prospects(island, game.defs, game.config)[good]
    assert q.import_bloc is not None and q.import_start <= q.import_price
    return world, island, f, good, item


def step(game, world, island):
    traders.update_targets(island, game.defs, game.config, {}, {}, world.turn + 1)


def test_in_the_cut_band_a_selling_good_keeps_its_holding(game, importer, switched_on):
    world, island, f, good, item = in_the_cut_band(game, importer)
    item[traders.STEADY] = 2
    step(game, world, island)
    assert item["dir"] == traders.IMPORT
    assert item["m"] >= 1000  # 売れた量のまま（買い手が残っていれば探りで増える）
    assert item["hold"] > 0
    assert item[traders.STEADY] == 2  # 数えるのは市場の段の後だけ


@pytest.mark.parametrize("on", [False, True])
def test_in_the_cut_band_a_good_without_sales_is_let_go(game, importer, monkeypatch, on):
    """切のとき、または入でも取り分を乗せた値で売れていない財は、前のとおり持つ量を 0 にして狙う量を
    下げる（取り分が残らない財を新しく始めない）。"""
    monkeypatch.setitem(game.config.raw["trade"], "steady_import", on)
    world, island, f, good, item = in_the_cut_band(game, importer)
    if not on:
        item[traders.STEADY] = 2
    step(game, world, island)
    assert item["hold"] == 0
    assert item["m"] == round(1000 * (1 - game.config.get("trade.target_speed")))
    if not on:
        assert traders.STEADY not in item  # 切に戻せば印も消える


def sell_for(game, island, f, good, offered, sold, turns=None, at=None):
    """荷 offered を出して sold が売れたターンを turns 回記録する。at は売れた島の値段。"""
    price = island.economy.prices[good]
    if at is not None:
        island.economy.prices[good] = at
    for _ in range(turns or game.config.get("trade.clearance_turns")):
        traders.record_home_sales(island, game.defs, game.config, f, good, (offered, sold, 0, 0))
    island.economy.prices[good] = price


@pytest.mark.parametrize("on", [False, True])
def test_the_target_does_not_fall_below_what_sells(game, importer, monkeypatch, on):
    """荷を売り減らす間に狙う量が落ちた財も、売れていれば、狙う量と持ちすぎの線は、直近
    trade.clearance_turns ターンに売れた量の平均まで戻る。荷がなくなる前に、続ける印が付いて注文が
    出る（前は、狙う量 0 の財の線は 0 のままで、荷がなくなるまで注文が出なかった）。"""
    monkeypatch.setitem(game.config.raw["trade"], "steady_import", on)
    world, island, f, good, item = in_the_cut_band(game, importer)
    sold, held = 9000, 20000
    assert sold <= traders.capacity_units(game.defs, game.config, good, f)
    price = island.economy.prices[good]
    item.update(m=0, hold=0, restock=price // 2)
    hold_stock(game, world, f, good, item, held, price)
    island.markets = [m for m in island.markets if m.good != good]
    island.markets.append(MarketRecord(good, price, sold, sold, held, "trade"))
    sell_for(game, island, f, good, held, sold)
    assert item[traders.OUTLET]["line"] == 0  # 持ちすぎとみて、注文を止めている
    assert traders.surplus(item) and traders.STEADY not in item
    traders.state_of(f)["turn"] = {"sold": {good: sold}}
    step(game, world, island)
    if not on:
        assert traders.SALES not in item
        assert item["m"] < sold and item[traders.OUTLET]["line"] == 0
        return
    assert item["m"] == sold
    assert item[traders.OUTLET]["line"] == line_of(game, good, sold)
    # 次に売れれば、線の中のふだんの在庫として続ける印が付き、持つ量まで注文する
    sell_for(game, island, f, good, held, sold, turns=1)
    assert item[traders.STEADY] == game.config.get("trade.clearance_turns")
    assert not traders.surplus(item)
    traders.state_of(f)["turn"] = {"sold": {good: sold}}
    step(game, world, island)
    assert item["hold"] > 0
    assert traders.import_want(game.config, item) > 0


@pytest.mark.parametrize("on", [False, True])
def test_a_month_without_buyers_does_not_empty_the_holding(game, importer, monkeypatch, on):
    """買い手（発電所など）の在庫が満ちて買いが 1 ターン途切れても、直近に売れた量の平均の分は持つ
    （前は、買いたい量が減ったターンの分しか持たず、途切れたターンは注文が止まって、何か月か後に荷が
    切れた）。"""
    monkeypatch.setitem(game.config.raw["trade"], "steady_import", on)
    world, island, f, good, item = in_the_cut_band(game, importer)
    price = island.economy.prices[good]
    island.economy.prices[good] = price * 2  # 取り分が残る値段（切でも仕入れが引き合う）
    item.update(m=9000, restock=price // 2)
    hold_stock(game, world, f, good, item, 9000, price)
    sell_for(game, island, f, good, 9000, 9000)
    flows = []
    for demand in (9000, 1000, 0):
        island.markets = [m for m in island.markets if m.good != good]
        sold = min(9000, demand)
        island.markets.append(MarketRecord(good, price * 2, sold, demand, 9000, "trade"))
        item["m"] = 9000
        traders.state_of(f)["turn"] = {"sold": {good: sold}}
        step(game, world, island)
        turns = traders.holding_turns(island, game.defs, game.config, item, good)
        flows.append(item["hold"] / turns)
    if on:
        assert flows == [pytest.approx(9000, rel=0.001)] * 3
    else:
        assert flows == [pytest.approx(x, rel=0.001) for x in (9000, 1000, 0)]


def test_sales_under_the_cost_do_not_hold_the_target(game, importer, switched_on):
    """仕入れ直しの値に届かない値段で売れた量は数えない（投げ売りで売れても、仕入れは戻さない）。"""
    world, island, f, good, item = in_the_cut_band(game, importer)
    price = island.economy.prices[good]
    item.update(m=10000, restock=price)
    hold_stock(game, world, f, good, item, 20000, price)
    sell_for(game, island, f, good, 20000, 9000, at=price // 2)
    assert traders.SALES not in item
    sell_for(game, island, f, good, 20000, 9000, at=price * 2)
    assert item[traders.SALES] == [9000] * game.config.get("trade.clearance_turns")


def test_leftovers_do_not_push_the_price_down(game, importer, monkeypatch):
    """狙う量が 0 のまま長く残った輸入の荷は、仕入れ値と今の島の値段の安い方で売りに出し、値下げは
    アウトレットだけでする（前は毎ターン値幅の下端で出したので、買い手のない月に島の値段が下がり
    続けた。輸送船の値段が初めの 1〜2 割まで落ち、買い手がいる月に売り手がいなくなった）。"""
    world, island, f, good, item = importer
    price = island.economy.prices[good]
    low, _ = traders.auction.band(price, to_basis(game.config.get("market.band")))
    turns, factor = game.config.get("trade.dispose")[0]
    item.update(m=0, x=0, age=turns)
    hold_stock(game, world, f, good, item, 1000, price * 2)

    def offers():
        item.pop("dispose_ref", None)
        return [(o.limit, o.clearance) for o in asks(game, world, island, f, good)]

    cheap = min(low, round_money(price * factor))
    assert offers() == [(low, False), (cheap, True)]  # 切
    monkeypatch.setitem(game.config.raw["trade"], "steady_import", True)
    assert offers() == [(price, False), (min(price, round_money(price * factor)), True)]
    hold_stock(game, world, f, good, item, 1000, price * 97 // 100)
    assert offers()[0] == (price * 97 // 100, False)  # 仕入れ値の方が安ければ、仕入れ値


@pytest.mark.parametrize("on", [False, True])
def test_cargo_stuck_at_the_floor_is_marked_down(game, importer, monkeypatch, on):
    """取り分を乗せた値で売れず、取り分なしの下限でも同じだけ売れない荷は、線の中でも全部を値下げに
    回す（前は、買い手の値に届かないまま 1 年以上取引が止まった）。"""
    monkeypatch.setitem(game.config.raw["trade"], "steady_import", on)
    # 値下げは、輸出し直せば残る値で止まる（FX-64）。圏の値段によらず見るため、輸出し直さない
    monkeypatch.setattr(traders, "resale_bloc", lambda *a: None)
    world, island, f, good, item = importer
    turns = game.config.get("trade.clearance_turns")
    price = island.economy.prices[good]
    item.update(m=1000, restock=price)
    hold_stock(game, world, f, good, item, 1000, price)

    def turn(sold=0, cut_sold=0):
        cuts = [o for o in asks(game, world, island, f, good) if o.clearance]
        offered = cuts[0].qty if cuts else 0
        sales = (1000, sold, offered, cut_sold)
        traders.record_home_sales(island, game.defs, game.config, f, good, sales)
        return [(o.qty, o.limit) for o in cuts]

    for _ in range(2 * turns):
        assert turn() == []
    seen = [turn() for _ in range(3)]
    if not on:
        assert seen == [[], [], []]
        return
    assert [q for ((q, _),) in seen] == [1000] * 3
    assert seen[0][0][1] > seen[1][0][1] > seen[2][0][1]  # 毎ターン値幅ずつ下げる
    assert traders.import_want(game.config, item) == 0  # 値下げの間は仕入れない
    # ふだんの指値で売れるようになれば、売れた量で引いた線に戻して、値下げをやめる
    island.economy.prices[good] = price * 2
    for _ in range(turns):
        turn(sold=600)
        traders.state_of(f)["turn"] = {"sold": {good: 600}}
        step(game, world, island)
    assert not traders.surplus(item)


def test_the_markdown_ends_when_the_floor_sells(game, importer, switched_on):
    """値下げに回した荷が、取り分なしの下限で売れ始めたら、値下げをやめて下限で売る。取り分はまだ
    乗せない（ネオンの見直し #10045）。"""
    world, island, f, good, item = importer
    turns = game.config.get("trade.clearance_turns")
    price = island.economy.prices[good]
    item.update(m=1000, restock=price)
    hold_stock(game, world, f, good, item, 1000, price)
    sell_for(game, island, f, good, 1000, 0, turns=2 * turns)
    assert item[traders.UNSOLD] == 2 * turns and item[traders.OUTLET]["line"] == 0
    freight_rate = freight.facility_rates(island, game.defs, game.config).get(f.id, 0)
    at = price * BASIS // (BASIS - freight_rate) + 2  # 手取りが、取り分なしの下限に届く値段
    assert at - part(at, freight_rate) < with_cut(game, price)
    for _ in range(turns):
        sell_for(game, island, f, good, 1000, 600, turns=1, at=at)
        assert item[traders.UNSOLD] == turns
        traders.state_of(f)["turn"] = {"sold": {good: 600}}
        item["m"] = 1000
        step(game, world, island)
    assert not traders.surplus(item)  # 線は、売れた量で引いた線に戻ったまま
    assert traders.OUTLET not in item or item[traders.OUTLET]["line"] > 0


def test_a_markdown_under_way_is_not_started_over(game, importer, switched_on):
    """持ちすぎの分の値下げが進んでいる荷を、線の中の分まで値下げに回すとき、始めた値と段は変えない
    （値が一度戻らない。ネオンの見直し #10045）。"""
    world, island, f, good, item = importer
    turns = game.config.get("trade.clearance_turns")
    price = island.economy.prices[good]
    item.update(m=100, restock=price)
    hold_stock(game, world, f, good, item, 5000, price)
    begun = {"turns": turns + 4, "line": 200, "start": price, "steps": 3, "stop": 1, "stuck": 1}
    item[traders.OUTLET] = dict(begun)
    item[traders.UNSOLD] = 2 * turns - 1
    traders.record_home_sales(island, game.defs, game.config, f, good, (5000, 0, 4800, 0))
    after = item[traders.OUTLET]
    assert after["line"] == 0 and after["turns"] == begun["turns"] + 1
    assert after["start"] == price and after["steps"] == 4 and after["stuck"] == 1


@pytest.mark.parametrize("gap", [True, False])
def test_a_good_that_cannot_be_restocked_is_let_go(game, importer, switched_on, gap):
    """続ける印の切れた財は、直近に売れていても、取り分なしでさえ仕入れ直しが引き合わない値段なら、
    前のとおり狙う量を下げる（帳簿の安い荷を売っただけの量に合わせて注文を出し続けない。ネオンの
    見直し #10045）。引き合う値段なら、売れた量まで戻す。"""
    world, island, f, good, item = in_the_cut_band(game, importer)
    item[traders.SALES] = [1000, 1000, 1000]
    assert traders.STEADY not in item
    p = traders.prospects(island, game.defs, game.config)[good]
    low, _ = home_for(game, p)
    if gap:
        island.economy.prices[good] = low * 9 // 10
    step(game, world, island)
    assert (item["m"] < 1000) is gap
    assert item["hold"] == 0


def test_a_new_trader_starts_only_when_the_cut_is_left(game, importer, switched_on):
    """島のほかの商社が続けている財でも、扱っていない商社が始めるのは取り分が残るときだけ。"""
    world, island, f, good, item = in_the_cut_band(game, importer)
    item[traders.STEADY] = 2
    g = copy.deepcopy(f)
    g.id = max(x.id for x in island.facilities) + 1
    g.economy = {**g.economy}
    traders.goods_of(g).clear()
    g.stock.clear()
    island.facilities.append(g)
    step(game, world, island)
    assert item["hold"] > 0
    assert traders.goods_of(g).get(good, {}).get("dir") != traders.IMPORT
    # 島の値段が上がって取り分が残れば、新しい商社も始める
    _, high = home_for(game, traders.prospects(island, game.defs, game.config)[good])
    island.economy.prices[good] = high * 11 // 10
    traders.state_of(f)["turn"] = {"sold": {good: 1000}}
    step(game, world, island)
    assert traders.goods_of(g)[good]["dir"] == traders.IMPORT


def test_a_dear_bloc_price_does_not_shrink_the_target(game, importer, switched_on, monkeypatch):
    """圏の値段が指値（取り分なし）より高いターンも、売れている財の狙う量と持つ量は落とさない（注文が
    約定しないだけ）。売れなくなって印が消えれば、前のとおり下げる。"""
    world, island, f, good, item = in_the_cut_band(game, importer)
    item[traders.STEADY] = 1
    real = traders.prospects

    def dear(*args, **kwargs):
        found = real(*args, **kwargs)
        found[good].import_price = found[good].import_limit * 2
        return found

    monkeypatch.setattr(traders, "prospects", dear)
    step(game, world, island)
    assert item["hold"] > 0 and item["m"] >= 1000
    traders.record_home_sales(island, game.defs, game.config, f, good, (500, 0, 0, 0))
    assert traders.STEADY not in item
    step(game, world, island)
    assert item["hold"] == 0 and item["m"] < 1000


@pytest.mark.parametrize("cut_away", [False, True])
def test_goods_without_a_margin_are_ordered_after_the_others(
    game, importer, monkeypatch, switched_on, cut_away
):
    """限られた決済通貨と扱える重さは、前の圏の値段で儲けの残る財の、足りない分を埋める注文までに
    先に配る。儲けの残らない財（圏の値段が高いターンの、続けている財）と、取り分を引いた指値が圏の
    値段に届かない財（cut_away。儲けの割合は引き合う財より大きくても）は、余りだけを使う
    （ネオン #9763・#10045・#10059）。"""
    world, island, f, good, item = importer
    r = _round(game, world)
    r.ids = [island.id]
    bloc = blocs.find(world, item["bm"])
    bloc["currency"] = next(i for i in world.islands if i != island.id)  # 外貨で払う
    # どちらも 1 単位が 1 トンで、端数まで注文できる財を使う。
    other = "iron_ore"
    weight_per_unit = traders.unit_weight(game.defs, good)
    assert weight_per_unit == traders.unit_weight(game.defs, other) == 1000
    for x in traders_of(island, game.config):
        traders.goods_of(x).clear()
    for g in (good, other):  # 引き合う財 other と、儲けの残らない財 good だけを扱う
        traders.entry(f, g).update(dir=traders.IMPORT, bm=bloc["id"], m=1000, hold=5000)
        f.stock.pop(g, None)
    want = traders.import_want(game.config, traders.goods_of(f)[good])
    assert want > 1000  # 流れる分 1000 と、足りない分を埋める注文

    def terms(island_, g, bloc_):
        profit = 100 if g == other else 200 if cut_away else 0  # 取り分を引く前の儲け
        return trade_stage._ImportTerms(1000, 0, 0, 1000, profit, 0, g == other), None

    monkeypatch.setattr(r, "_import_terms", terms)
    monkeypatch.setattr(r, "_import_room", lambda *a, **k: (a[3], None, 0))

    def alloc(units):
        """決済通貨か扱える重さが units 単位分だけのときの (引き合う財, 儲けの残らない財) の量。"""
        out = []
        for money, weight in ((units, 10**9), (10**9, units)):
            monkeypatch.setattr(trade_stage.fxmoney, "holding", lambda *a, m=money: m)
            monkeypatch.setattr(traders, "capacity", lambda *a, w=weight: w)
            r._allocate()
            out.append(tuple(r.alloc[(island.id, f.id, g, bloc["id"])].qty for g in (other, good)))
        return out

    assert alloc(want * 2) == [(want, want)] * 2  # 足りていればそのまま
    assert alloc(want) == [(want, 0)] * 2  # 引き合う財の、足りない分を埋める注文までが先
    assert alloc(want + want // 2) == [(want, want // 2)] * 2  # 余りは儲けの残らない財へ
    monkeypatch.setitem(game.config.raw["trade"], "steady_import", False)
    # 切なら、流れる分は両方とも先で、埋める注文は儲けの大きい方が先
    assert alloc(want) == [(1000, want - 1000) if cut_away else (want - 1000, 1000)] * 2


def test_the_mark_goes_when_the_trader_turns_away(game, importer, switched_on, monkeypatch):
    """荷を売り切って向きが輸入でなくなれば印を消す（後で輸入に戻ったとき、古い印で始めない）。"""
    world, island, f, good, item = in_the_cut_band(game, importer)
    item[traders.STEADY] = 3
    item["held"] = [0, 0]
    f.stock.pop(good, None)
    monkeypatch.setattr(traders, "prospects", lambda *a, **k: {good: traders.Prospect(good)})
    step(game, world, island)
    assert item["dir"] is None
    assert traders.STEADY not in item


def test_planned_islands_keep_their_way(game, importer, switched_on):
    world, island, f, good, item = importer
    island.ext.setdefault("plan", {})["prices"] = dict(island.economy.prices)
    assert traders.is_planned(island)
    item["m"] = 1000
    traders.record_home_sales(island, game.defs, game.config, f, good, (500, 500, 0, 0))
    assert traders.STEADY not in item
    item[traders.STEADY] = 3
    assert traders.steady_goods(island, game.config) == set()
    hold_stock(game, world, f, good, item, 100, 1000)
    assert {o.limit for o in asks(game, world, island, f, good)} == {0}  # 公定価格で売る


# --- 当て方: 取り分を残す・財を選ぶ・島の作り手で足りる財には当てない --------------------------


def test_with_the_cut_kept_a_steady_good_is_bid_as_before(game, importer, switched_on, monkeypatch):
    """trade.steady_keep_cut が入なら、続けている財の指値も、外貨を買う一番高いレートも、取り分を
    引いたまま（続けていない財と同じ）。圏に出す注文の指値も変わらない。"""
    world, island, f, good, item = importer
    before = traders.prospects(island, game.defs, game.config)[good]
    monkeypatch.setitem(game.config.raw["trade"], "steady_keep_cut", True)
    item[traders.STEADY] = 1
    after = traders.prospects(island, game.defs, game.config)[good]
    assert after.steady and not before.steady
    assert (after.import_limit, after.import_start, after.import_rate) == (
        before.import_limit,
        before.import_start,
        before.import_rate,
    )
    bloc = blocs.find(world, after.import_bloc)
    r = _round(game, world)
    limits = []
    for p in (before, after):
        r.found[island.id] = {good: p}
        terms, _ = r._import_terms(island, good, bloc)
        limits.append(terms.limit)
    assert limits[0] == limits[1]


def test_an_order_out_of_reach_is_not_a_missed_gain(game, importer, switched_on, monkeypatch):
    """取り分を引いた指値が圏の値段に届かない注文は、重さやお金が足りていても約定しないので、商社の
    建て増しと参入の根拠（取り逃した儲け FX-62）に数えない（ネオンの見直し #10045）。"""
    world, island, f, good, item = in_the_cut_band(game, importer)
    item[traders.STEADY] = 1
    r = _round(game, world)
    bloc = blocs.find(world, item["bm"])
    r.found[island.id] = traders.prospects(island, game.defs, game.config)
    counted = {}
    for keep_cut in (False, True):
        monkeypatch.setitem(game.config.raw["trade"], "steady_keep_cut", keep_cut)
        terms, _ = r._import_terms(island, good, bloc)
        assert terms.profit > 0 and terms.reach is not keep_cut
        r.missed = {}
        r._note_missed(island, f, traders.fx_entity(game.config, f), good, terms, 500, 0, 0)
        counted[keep_cut] = bool(r.missed)
    assert counted == {False: True, True: False}


def test_with_the_cut_kept_a_selling_good_still_keeps_its_holding(
    game, importer, switched_on, monkeypatch
):
    """取り分の残らない値段のターンも、注文が約定しないだけで、狙う量と持つ量は落とさない。"""
    monkeypatch.setitem(game.config.raw["trade"], "steady_keep_cut", True)
    world, island, f, good, item = in_the_cut_band(game, importer)
    item[traders.STEADY] = 2
    step(game, world, island)
    assert item["dir"] == traders.IMPORT
    assert item["m"] >= 1000
    assert item["hold"] > 0


def test_only_the_listed_goods_are_kept(game, importer, switched_on, monkeypatch):
    """trade.steady_goods に財を書けば、その財だけを続ける。書いていない財は、売り値も、続ける印も、
    仕入れをやめる所も前のまま。"""
    world, island, f, good, item = importer
    item["m"] = 1000
    floor = island.economy.prices[good] * 99 // 100
    monkeypatch.setattr(traders, "sell_floor", lambda *a: floor)
    hold_stock(game, world, f, good, item, 1000, floor)
    # 売れた量を残すのは、運賃を引いた手取りが仕入れ値に届いたときだけ。
    rate = freight.facility_rates(island, game.defs, game.config)[f.id]
    price = -(-with_cut(game, floor) * BASIS // (BASIS - rate))
    other = next(g for g in traders.tradable_goods(game.defs) if g != good)
    for listed, kept in (([], True), ([good], True), ([other], False)):
        monkeypatch.setitem(game.config.raw["trade"], "steady_goods", listed)
        for key in (traders.STEADY, traders.UNSOLD, traders.SALES):
            item.pop(key, None)
        assert (good in traders.not_kept(island, game.defs, game.config)) is not kept
        want = with_cut(game, floor) if kept else floor
        assert [o.limit for o in asks(game, world, island, f, good)] == [want]
        sell_for(game, island, f, good, 1000, 1000, turns=1, at=price)
        assert (traders.STEADY in item) is kept
        assert (traders.SALES in item) is kept
    # 続けている途中で外した財は、印も消えて、取り分の残らない値段で仕入れをやめる
    world, island, f, good, item = in_the_cut_band(game, importer)
    item.update({traders.STEADY: 2, traders.SALES: [1000, 1000, 1000]})
    step(game, world, island)
    assert traders.STEADY not in item and traders.SALES not in item
    assert item["hold"] == 0


def _makers(game, island, good):
    """島の作り手を消し、good を作る施設を 1 つだけ置く。(施設, 全力の産出)"""
    kind, recipe = next(
        (k, r)
        for k, spec in sorted(game.defs.facilities.items())
        for r in spec.get("recipes", {}).values()
        if set(r.get("outputs", {})) == {good}
    )
    f = copy.deepcopy(next(x for x in island.facilities if x.built))
    f.id, f.kind, f.ext, f.economy, f.status = 99_999, kind, {}, {}, ""
    f.recipe = next(
        name for name, r in game.defs.facilities[kind]["recipes"].items() if r is recipe
    )
    f.stock = {}
    island.facilities = [
        x
        for x in island.facilities
        if good not in facilities.recipe_of(game.defs, x).get("outputs", {})
    ] + [f]
    return f, facilities.recipe_of(game.defs, f)["outputs"][good]


def test_a_good_the_home_makers_can_cover_is_not_kept(game, traded, switched_on, monkeypatch):
    """島の作り手の全力の産出が、島の買いたい量の trade.steady_home_cover 倍に足りれば続けない。
    閉鎖中・差し押さえ中の作り手は数えず、原料・電気・人で止まっている作り手は動けた分だけ数える。"""
    world = copy.deepcopy(traded)
    island = next(i for i in world.islands.values() if not traders.is_planned(i))
    good = "coal"
    f, full = _makers(game, island, good)

    def left_out(demand):
        island.economy.finance["demand"] = {good: [demand] * 6}
        return good in traders.not_kept(island, game.defs, game.config)

    assert not left_out(full)  # 0（既定）なら見ない
    monkeypatch.setitem(game.config.raw["trade"], "steady_home_cover", 1.0)
    assert left_out(full)
    assert not left_out(full + 1)
    monkeypatch.setitem(game.config.raw["trade"], "steady_home_cover", 2.0)
    assert left_out(full // 2) and not left_out(full)
    monkeypatch.setitem(game.config.raw["trade"], "steady_home_cover", 1.0)
    f.economy["condition"] = 500  # 傷んだ設備は、その分だけ
    assert left_out(full // 2) and not left_out(full)
    f.economy = {}
    f.status, f.operating_rate = "workers", 250
    assert left_out(full // 4) and not left_out(full // 2)
    f.status, f.operating_rate = "halted", 0  # 災害や暴動の間は作れない
    assert not left_out(1)
    for status in (
        "target",
        "input_price:iron_ore",
    ):  # 売れ行きや採算で減らしている分は、力に数える
        f.status, f.operating_rate = status, 250
        assert left_out(full)
    for key in ("closing", "foreclosed"):
        f.economy = {key: 1}
        assert not left_out(1)
    f.economy = {}
    f.built = False
    assert not left_out(1)


def test_a_good_that_can_wait_is_not_kept_where_it_is_made(game, traded, switched_on, monkeypatch):
    """家計が買うのを後に回せる財（ぜいたく品と耐久財）は、島の作り手が買いたい量の
    trade.steady_luxury_cover 倍を作れれば続けない。必需品と原料は trade.steady_home_cover のまま
    （W-430）。0 なら、どの財も同じ倍率で見る。"""
    world = copy.deepcopy(traded)
    island = next(i for i in world.islands.values() if not traders.is_planned(i))

    def left_out(good, cover, times):
        """島の買いたい量が作り手の力の times 倍のとき、続ける決まりから外れるか。"""
        monkeypatch.setitem(game.config.raw["trade"], "steady_luxury_cover", cover)
        _, full = _makers(game, island, good)
        island.economy.finance["demand"] = {good: [full * times] * 6}
        return good in traders.not_kept(island, game.defs, game.config)

    for home in (0.0, 1.0):
        monkeypatch.setitem(game.config.raw["trade"], "steady_home_cover", home)
        for good in ("consumer_goods", "automobile"):
            assert left_out(good, 0.01, 1) and left_out(good, 0.01, 100)
            assert not left_out(good, 0.01, 101)  # 百分の 1 に届かない作り手は、いないのと同じ
            assert left_out(good, 0.0, 1) is bool(home)
            assert not left_out(good, 0.0, 2)
        for good in ("steel", "coal"):
            assert left_out(good, 0.01, 1) is bool(home)
            assert not left_out(good, 0.01, 2)
    # 作り手のいない財は、どの倍率でも続ける
    island.facilities = []
    island.economy.finance["demand"] = {"automobile": [1000] * 6}
    monkeypatch.setitem(game.config.raw["trade"], "steady_luxury_cover", 0.01)
    assert not traders.not_kept(island, game.defs, game.config)


def test_a_month_without_buyers_does_not_make_a_small_maker_enough(
    game, traded, switched_on, monkeypatch
):
    """作り手の力は、買いたい量の直近の平均と比べる。買いが 1 ターン途切れただけで、小さな作り手
    1 つで足りると見て、続ける印を消さない（ネオンの見直し #10045）。"""
    monkeypatch.setitem(game.config.raw["trade"], "steady_home_cover", 1.0)
    world = copy.deepcopy(traded)
    island = next(i for i in world.islands.values() if not traders.is_planned(i))
    good = "coal"
    _, full = _makers(game, island, good)
    island.markets = [MarketRecord(good, 1000, 0, 0, 0, "trade")]  # このターンは買い手がない
    island.economy.finance["demand"] = {good: [10 * full] * 5 + [0]}
    assert good not in traders.not_kept(island, game.defs, game.config)
    island.economy.finance["demand"] = {good: [0] * 6}  # 買い手のいない月が続いた
    assert good in traders.not_kept(island, game.defs, game.config)
    island.economy.finance["demand"] = {}  # 記録がまだなければ、このターンの市場で見る
    assert good in traders.not_kept(island, game.defs, game.config)


# --- 世界を回す -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "extra",
    [
        {},
        {"steady_keep_cut": True, "steady_home_cover": 1.0, "steady_luxury_cover": 0.01},
        {"steady_goods": ["coal", "fuel", "food"]},
    ],
)
def test_a_world_runs_with_the_switch_on(game, switched_on, monkeypatch, extra):
    """30 ターン回しても、お金と荷の確かめ（trade_check の段）を通り、続ける印が付く（印の付く月は
    世界の道すじで変わるので、付かなければ 48 ターンまで回す。種は、早く付く世界を選ぶ: 種 7 は、
    売り手のいない財の上げ探り〔MK-69〕を入にすると 62 ターン目まで付かない）。"""
    for key, value in extra.items():
        monkeypatch.setitem(game.config.raw["trade"], key, value)
    world = generate_world(8, 4, game.config, game.defs)
    seen = 0

    def count(w):
        nonlocal seen
        for island in w.islands.values():
            for f in traders_of(island, game.config):
                for good, item in traders.goods_of(f).items():
                    left = item.get(traders.STEADY)
                    if left is None:
                        continue
                    assert good in extra.get("steady_goods", [good])
                    assert 0 < left <= game.config.get("trade.clearance_turns")
                    assert item["dir"] == traders.IMPORT
                    assert not traders.is_planned(island)
                    seen += 1

    run(game, world, 30, each_turn=count)
    while not seen and world.turn < 48:
        run(game, world, 1, each_turn=count)
    assert seen > 0
