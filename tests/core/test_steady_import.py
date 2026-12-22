"""商社が、島で売れている輸入の財の仕入れを止めない（FX-111。trade.steady_import、台帳 9b W-254）。

荷が足りている島では、商社の売りで島の値段が売りの下限（FX-63。取り分なし）まで下がる。輸入が
引き合うかは取り分（trade.trader_cut）を引いて見るので、売れているのに「引き合わない」となって持つ量が
0・狙う量が毎ターン 2 割減り、荷が切れてから小さい量で立ち上げ直していた（記録だけの回し
w254-dig2-1222）。入なら:

- 持ちすぎの線までの荷は、下限に取り分を乗せた値から売る。線を超えた荷は今までどおり
- その値で売れてから trade.clearance_turns ターンのうちは仕入れを続ける（引き合うかと圏の指値は
  取り分を引かずに見る）。扱っていない財を始めるのは、取り分が残るときだけ
"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core import stock
from hakoniwa_core.economy import freight
from hakoniwa_core.game import load_game
from hakoniwa_core.modules import trade as trade_stage
from hakoniwa_core.state import MarketRecord
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.trade import blocs, traders, traders_of
from hakoniwa_core.units import BASIS, part, to_basis

from .test_trade import run
from .test_trader_ask import _importer, _round


@pytest.fixture(scope="module")
def game():
    return load_game()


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
    """輸入している財がある市場経済の島と商社、その財と財の状態（値下げや輸出し直しの途中でない）。"""
    world = copy.deepcopy(traded)
    island, f, good, item = _importer(game, world)
    for key in (traders.OUTLET, traders.REEXPORT, traders.REEXPORT_BLOC, traders.STEADY):
        item.pop(key, None)
    return world, island, f, good, item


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


# --- 切なら前のまま ---------------------------------------------------------------------------


def test_the_switch_is_off_by_default(game):
    assert game.config.get("trade.steady_import") is False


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


def test_a_scrap_sold_in_the_outlet_does_not_move_the_price(game, traded, monkeypatch, switched_on):
    """ふだんの指値で売れなかった端数はそのターンのうちにアウトレットで売れ、島の値段は、端数を
    アウトレットに出さなかったときと同じ。"""
    record, orders = traders.record_home_sales, traders.home_orders

    def turn(where, good, outlet):
        """端数 0.5 単位だけを持たせて 1 ターン進める: (値引きで売れた量, 島の値段)。"""
        world = copy.deepcopy(traded)
        island = world.islands[where[0]]
        f = island.facility(where[1])
        item = traders.goods_of(f)[good]
        for key in (traders.OUTLET, traders.REEXPORT, traders.REEXPORT_BLOC):
            item.pop(key, None)
        hold_stock(game, world, f, good, item, 500, island.economy.prices[good])
        seen = [0, 0]

        def recorded(island_, defs, config, f_, good_, sales):
            if (island_.id, f_.id, good_) == (*where, good):
                seen[:] = sales[3], island_.economy.prices[good]
            return record(island_, defs, config, f_, good_, sales)

        def offered(*args):
            return [o for o in orders(*args) if outlet or not o.clearance]

        monkeypatch.setattr(traders, "record_home_sales", recorded)
        monkeypatch.setattr(traders, "home_orders", offered)
        game.engine.run_turn(world)
        return seen

    for island in traded.islands.values():
        if traders.is_planned(island):
            continue
        for f in traders_of(island, game.config):
            for good, item in sorted(traders.goods_of(f).items()):
                if item.get("dir") != traders.IMPORT or not item.get("m"):
                    continue
                sold, price = turn((island.id, f.id), good, True)
                if sold:
                    assert price == turn((island.id, f.id), good, False)[1]
                    return
    pytest.skip("ふだんの指値で売れない端数がない")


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
    # 持ちすぎの線を超えて取り分なしで出したターンは、売れても戻さない
    assert sell(line + 1, line + 1, 0, 0) == turns - 1
    for left in range(turns - 2, 0, -1):
        assert sell(line, 0, 0, 0) == left
    assert sell(line, 0, 0, 0) is None
    assert good not in traders.steady_goods(island, game.config)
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


def test_steady_goods_are_judged_and_bid_without_the_cut(game, importer, switched_on):
    world, island, f, good, item = importer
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


def test_goods_without_a_margin_are_ordered_after_the_others(
    game, importer, monkeypatch, switched_on
):
    """限られた決済通貨と扱える重さは、前の圏の値段で儲けの残る財の、足りない分を埋める注文までに
    先に配る。儲けの残らない財（圏の値段が高いターンの、続けている財）は、余りだけを使う（ネオン
    #9763）。"""
    world, island, f, good, item = importer
    r = _round(game, world)
    r.ids = [island.id]
    bloc = blocs.find(world, item["bm"])
    bloc["currency"] = next(i for i in world.islands if i != island.id)  # 外貨で払う
    weights = {g: traders.unit_weight(game.defs, g) for g in game.defs.goods}
    other = next(g for g in sorted(weights) if g != good and weights[g] == weights[good])
    for x in traders_of(island, game.config):
        traders.goods_of(x).clear()
    for g in (good, other):  # 引き合う財 other と、儲けの残らない財 good だけを扱う
        traders.entry(f, g).update(dir=traders.IMPORT, bm=bloc["id"], m=1000, hold=5000)
        f.stock.pop(g, None)
    want = traders.import_want(game.config, traders.goods_of(f)[good])
    assert want > 1000  # 流れる分 1000 と、足りない分を埋める注文

    def terms(island_, g, bloc_):
        return trade_stage._ImportTerms(1000, 0, 0, 1000, 100 if g == other else 0, 0), None

    monkeypatch.setattr(r, "_import_terms", terms)
    monkeypatch.setattr(r, "_import_room", lambda *a, **k: (a[3], None, 0))

    def alloc(units):
        """決済通貨か扱える重さが units 単位分だけのときの (引き合う財, 儲けの残らない財) の量。"""
        out = []
        for money, weight in ((units, 10**9), (10**9, units * weights[good] // 1000)):
            monkeypatch.setattr(trade_stage.fxmoney, "holding", lambda *a, m=money: m)
            monkeypatch.setattr(traders, "capacity", lambda *a, w=weight: w)
            r._allocate()
            out.append(tuple(r.alloc[(island.id, f.id, g, bloc["id"])].qty for g in (other, good)))
        return out

    assert alloc(want * 2) == [(want, want)] * 2  # 足りていればそのまま
    assert alloc(want) == [(want, 0)] * 2  # 引き合う財の、足りない分を埋める注文までが先
    assert alloc(want + want // 2) == [(want, want // 2)] * 2  # 余りは儲けの残らない財へ
    monkeypatch.setitem(game.config.raw["trade"], "steady_import", False)
    assert alloc(want) == [(want - 1000, 1000)] * 2  # 切なら、流れる分は両方とも先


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


# --- 世界を回す -------------------------------------------------------------------------------


def test_a_world_runs_with_the_switch_on(game, switched_on):
    """30 ターン回しても、お金と荷の確かめ（trade_check の段）を通り、続ける印が付く。"""
    world = generate_world(7, 4, game.config, game.defs)
    seen = 0

    def count(w):
        nonlocal seen
        for island in w.islands.values():
            for f in traders_of(island, game.config):
                for item in traders.goods_of(f).values():
                    left = item.get(traders.STEADY)
                    if left is None:
                        continue
                    assert 0 < left <= game.config.get("trade.clearance_turns")
                    assert item["dir"] == traders.IMPORT
                    assert not traders.is_planned(island)
                    seen += 1

    run(game, world, 30, each_turn=count)
    assert seen > 0
