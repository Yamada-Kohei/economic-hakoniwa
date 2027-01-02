"""圏の市場の荷を最低 1 単位にする（MK-53、台帳 W-337。切り替え trade.min_shipment）。

1 単位に満たない荷だけを出さずに、次のターンの荷に足す。1 単位を超えた荷の量はそのまま（10.5 トンは
10.5 トンで運ぶ）。商社の手元に残った端は「売り切った後の残り」とみる: 売れ残りと読むと、売り切った
ときに多めに狙う決まりが働かず、狙う量も切り捨てた量へ寄り続けて、圏を通る荷が減っていった（測り
mk5253-1208 で着いた量が 0.87 倍）。
"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core import lots, stock
from hakoniwa_core.allocation import by_priority
from hakoniwa_core.market import auction
from hakoniwa_core.market.auction import Order
from hakoniwa_core.modules import trade as trade_stage
from hakoniwa_core.modules.trade import FOREIGN
from hakoniwa_core.state.model import PRICE_QUOTE, MarketRecord
from hakoniwa_core.trade import blocs, traders, unit_weight
from hakoniwa_core.trade import money as fxmoney
from hakoniwa_core.units import QUANTITY_SCALE
from tests.core.test_trade import game, traded  # noqa: F401
from tests.core.test_trade_finance import _importer, _round

GOOD = "steel"
HOME = 100  # 島の値段
SUPPLY = 500_000  # 島の売り手が売りに出した量
LOT = 40  # 見せる単位の 1 トン（display_scale 25）
UNIT = lots.Parcel(LOT)  # 最低 1 トンで、そこから上は刻まない荷


@pytest.fixture
def whole(game, monkeypatch):  # noqa: F811
    """荷は最低 1 単位（見せる単位）。"""
    monkeypatch.setitem(game.config.raw["trade"], "min_shipment", 1)


def test_the_tail_exists_only_when_switched_on(game, monkeypatch):  # noqa: F811
    """切なら、商社は端を見ない（1 つずつ数える財も、前の形のまま）。"""
    goods = game.defs.goods
    monkeypatch.setitem(game.config.raw["trade"], "min_shipment", 0)
    assert lots.parcel(game.config, goods, GOOD) == lots.ANY
    assert lots.parcel(game.config, goods, "automobile") == lots.ANY
    monkeypatch.setitem(game.config.raw["trade"], "min_shipment", 1)
    assert lots.parcel(game.config, goods, GOOD) == UNIT
    assert lots.parcel(game.config, goods, "automobile") == lots.Parcel(1_000, 1_000)
    # 船は自分で航海して届くので、荷の最低の量を置かない（1 隻たまるまで待たせると、船を買い替え
    # られない島が出る）
    assert lots.parcel(game.config, goods, "transport_ship") == lots.ANY


def _exporter(game, traded, monkeypatch, *, left, x=10_000, sold=9_990, good=GOOD):  # noqa: F811
    """圏へ good を輸出している市場経済の商社。このターンに圏で sold 売れ、手元に left 残った。"""
    world = copy.deepcopy(traded[0])
    for island in world.islands.values():
        found = traders.traders_of(island, game.config, world.turn)
        if found and not traders.is_planned(island):
            break
    else:
        raise AssertionError("市場経済の島に商社がない")
    f = found[0]
    traders.goods_of(f).clear()
    f.stock.clear()
    if left:
        stock.add(f.stock, good, left, world.turn, game.defs.goods)
    item = traders.entry(f, good)
    item.update(dir=traders.EXPORT, x=x, held=[left, left * HOME], bx=1)
    traders.state_of(f)["turn"] = {"exported": {good: sold}}
    island.economy.prices[good] = HOME
    island.markets = [r for r in island.markets if r.good != good]
    island.markets.append(MarketRecord(good, HOME, 0, 0, SUPPLY, PRICE_QUOTE))
    island.scratch.pop(traders.FOREIGN_SUPPLY, None)
    prospect = traders.Prospect(
        good, export_bloc=1, export_currency=island.id, export_limit=HOME * 5
    )
    monkeypatch.setattr(traders, "prospects", lambda *a, **k: {good: prospect})
    return world, island, f, item


def _update(game, world, island):  # noqa: F811
    traders.update_targets(island, game.defs, game.config, {}, {}, world.turn)


@pytest.mark.parametrize(("left", "grows"), [(0, True), (LOT - 1, True), (LOT, False)])
def test_a_tail_counts_as_sold_out(game, traded, monkeypatch, whole, left, grows):  # noqa: F811
    """1 単位に満たない端だけが残ったら売り切ったとみて、次は多めに狙う。1 単位残れば売れ残り。"""
    world, island, _, item = _exporter(game, traded, monkeypatch, left=left)
    _update(game, world, island)
    assert (item["x"] > 10_000) is grows


def test_the_old_reading_when_switched_off(game, traded, monkeypatch):  # noqa: F811
    """切なら前のまま: 少しでも残れば売れ残りとみる（端は出ない）。"""
    monkeypatch.setitem(game.config.raw["trade"], "min_shipment", 0)
    world, island, _, item = _exporter(game, traded, monkeypatch, left=LOT - 1)
    _update(game, world, island)
    assert item["x"] <= 10_000


def test_the_target_stays_while_a_flow_adds_up(game, traded, monkeypatch, whole):  # noqa: F811
    """1 ターンに 1 単位も流れない小さな輸出は、1 単位たまるまで売れなくても狙う量を下げない。"""
    world, island, _, item = _exporter(game, traded, monkeypatch, left=LOT - 10, x=15, sold=0)
    _update(game, world, island)
    assert item["x"] == 15


def test_a_tail_that_would_have_sold_is_sold_out(game, traded, monkeypatch, whole):  # noqa: F811
    """買いのある圏で 1 単位たまるのを待っている端は、切なら売れた端なので、切と同じに次は多めに狙う
    （狙わないと、島の品不足で端しか買えないターンの多い魚だけが細る）。港や船で出せなかった端は、
    切でも売れないので、狙う量を保つだけ。"""

    def aims(why):
        world, island, _, item = _exporter(game, traded, monkeypatch, left=LOT - 10, sold=0)
        item.update(why=why)
        _update(game, world, island)
        return item["x"]

    assert aims(trade_stage.WHY_LOT) > 10_000
    for why in (trade_stage.WHY_BUYERS, trade_stage.WHY_SHIPS, trade_stage.WHY_CAPACITY):
        assert aims(why) == 10_000


def test_a_tail_nobody_buys_is_waited_for_only_a_while(game, traded, monkeypatch, whole):  # noqa: F811
    """圏に買いの注文が 1 つもないターンの端は、売れ残ったターンに数える。小さな買い手も 1 単位
    たまるまで注文を出さないので、数ターンは狙う量を保ち、続くなら売れ残りとみて下げる。"""
    clearance = game.config.get("trade.clearance_turns")

    def aims(why, age):
        world, island, _, item = _exporter(game, traded, monkeypatch, left=LOT - 10, x=15, sold=0)
        item.update(why=why, age=age)
        _update(game, world, island)
        return item["x"], item["age"]

    for age in range(clearance):
        assert aims(trade_stage.WHY_BUYERS, age) == (15, age + 1)
    lowered, age = aims(trade_stage.WHY_BUYERS, clearance)
    assert lowered < 15 and age == clearance + 1
    # 買いのある圏で 1 単位たまるのを待っている端は、売れ残りに数えない
    raised, age = aims(trade_stage.WHY_LOT, clearance)
    assert raised > 15 and age == 0


def test_the_tail_is_added_to_the_next_cargo(game, traded, monkeypatch, whole):  # noqa: F811
    """端は狙う量から引かずに、狙う量の全部を島の市場で買う（引くと、毎ターン端の分だけ少なく流れる）。"""
    world, island, f, item = _exporter(game, traded, monkeypatch, left=LOT - 1, x=1_000)

    def bought():
        orders = traders.home_orders(island, game.defs, game.config, world.turn)
        return sum(o.qty for o in orders if o.facility is f and o.good == GOOD)

    assert bought() == 1_000
    monkeypatch.setitem(game.config.raw["trade"], "min_shipment", 0)
    assert bought() == 1_000 - (LOT - 1)


def test_cargo_above_a_unit_counts_in_full(game, traded, monkeypatch, whole):  # noqa: F811
    """1 単位を超えた売れ残りは、端も含めてそのまま売りに出し、次に買う量から引く。"""
    world, island, f, item = _exporter(game, traded, monkeypatch, left=LOT + 7, x=1_000)
    orders = traders.home_orders(island, game.defs, game.config, world.turn)
    assert sum(o.qty for o in orders if o.facility is f and o.good == GOOD) == 1_000 - (LOT + 7)


def test_a_tail_that_spoils_first_is_not_waited_for(game, traded, monkeypatch, whole):  # noqa: F811
    """島の売り手の量が 1 単位に満たず、次の貿易の段の前に端が傷むなら、待っても 1 単位にならない:
    売れ残りとみて狙う量を下げる（待つと見続けると、毎ターン買っては傷ませる）。傷んだ物は市場の段の
    終わりに捨てるので、貿易の段に残っている端は、次のターンの市場の段の終わりに捨てられるかで見る。
    島に売り手がいるのに端しか買えなかったターン（島の品不足）は、狙う量を下げない（下げると、傷む
    物〔魚など〕の輸出だけが細っていく）。"""
    stages = game.config.raw["stages"]
    assert stages.index("market") < stages.index("trade")
    life = game.defs.goods["fish"]["shelf_life"]

    def aims(age, supply):
        world, island, f, item = _exporter(
            game, traded, monkeypatch, left=LOT - 10, x=15, sold=0, good="fish"
        )
        island.markets[-1] = MarketRecord("fish", HOME, 0, 0, supply, PRICE_QUOTE)
        f.stock["fish"] = [[world.turn - age, LOT - 10]]
        _update(game, world, island)
        stock.spoil(f.stock, world.turn + 1, game.defs.goods)  # 次のターンの市場の段の終わり
        return item["x"], stock.total(f.stock, "fish")

    assert aims(life - 2, LOT - 1) == (15, LOT - 10)
    lower, left = aims(life - 1, LOT - 1)
    assert lower < 15 and left == 0
    assert aims(life - 1, LOT) == (15, 0)


def test_a_tail_does_not_hold_the_direction(game, traded, monkeypatch, whole):  # noqa: F811
    """荷が残っている間は向きを変えないが、圏に出せない端だけなら、引き合う向きに変える。"""
    for left, turned in ((LOT - 1, traders.IMPORT), (LOT, traders.EXPORT)):
        world, island, _, item = _exporter(game, traded, monkeypatch, left=left)
        found = traders.prospects(island)
        found[GOOD].export_limit = 1  # 輸出は引き合わなくなり、輸入が引き合う
        found[GOOD].import_bloc, found[GOOD].import_currency = 1, island.id
        found[GOOD].import_price, found[GOOD].import_limit = 10, HOME
        found[GOOD].import_start = HOME  # 仕入れを始める値（FX-111）でも引き合う
        island.markets[-1] = MarketRecord(GOOD, HOME, 0, 5_000, 0, PRICE_QUOTE)
        _update(game, world, island)
        assert item["dir"] == turned


def test_a_tail_of_reexports_goes_back_to_the_island(game):  # noqa: F811
    """輸出し直す荷の、圏に出せない端は、島の市場に戻す（残すと、輸入が止まったままになる）。"""

    def after(held, parcel):
        item = {traders.REEXPORT: 500, traders.REEXPORT_BLOC: 1}
        traders.keep_reexport(game.config, item, 460, held, {"1": {}}, parcel)
        return item.get(traders.REEXPORT)

    assert after(LOT + 7, UNIT) == LOT + 7
    assert after(LOT, UNIT) == LOT
    assert after(LOT - 1, UNIT) is None
    assert after(LOT - 1, lots.ANY) == LOT - 1  # 切なら前のまま


def test_waiting_is_not_a_failed_sale(game, traded, monkeypatch, whole):  # noqa: F811
    """1 単位たまるのを待つ端は、売れ残ったターン数に数えない（数えると、指値を外したり、島の市場に
    戻したりする）。輸出をやめた後の端と、1 単位を超える売れ残りは数える。"""
    for left, x, age in ((LOT - 1, 15, 0), (LOT, 15, 5), (LOT - 1, 0, 5)):
        world, island, _, item = _exporter(game, traded, monkeypatch, left=left, x=x, sold=0)
        item["age"] = 4
        if not x:  # 輸出が引き合わなくなった
            traders.prospects(island)[GOOD].export_limit = 1
        _update(game, world, island)
        assert item["age"] == age


def test_a_tail_does_not_tie_the_trader_to_the_bloc(game, traded, monkeypatch, whole):  # noqa: F811
    """売れ残った荷がある間は、前のターンに売りに出した圏のまま。圏に出せない端だけなら、荷がないのと
    同じで、一番高く売れる圏を選び直せる。"""
    for left, listed in ((LOT, {GOOD: 1}), (LOT - 1, {})):
        _, island, f, _ = _exporter(game, traded, monkeypatch, left=left)
        got = traders._listed_exports(island, game.defs, game.config)
        assert {g: b for g, b in got.items() if g == GOOD} == listed


# --- 輸入の注文 -----------------------------------------------------------------------------


def test_small_orders_try_the_next_bloc_one_unit_at_a_time():
    """いくつもの圏に分ける注文（FX-108）: 1 つずつ数える財では、様子見の分（1 割）が 1 単位に届か
    ない小さな注文は分けない。荷の最低の量を決めるときは、様子見を 1 単位にして、2 単位からの注文を
    分ける。1 単位に満たない残りは 1 つ目の圏に足す。"""

    def split(want, small=True, likely=9_000):
        item = {"bm": 1, traders.SOURCES: [[1, 0], [2, likely]]}
        return traders.split_import(item, want, UNIT, small)

    assert split(5 * LOT, small=False) == {1: 5 * LOT}
    assert split(5 * LOT) == {1: LOT, 2: 4 * LOT}
    assert split(2 * LOT + 7) == {1: LOT, 2: LOT + 7}
    assert split(3 * LOT + 7, likely=LOT) == {1: LOT + 7, 2: 2 * LOT}
    assert split(2 * LOT - 1) == {1: 2 * LOT - 1}
    assert split(20 * LOT) == split(20 * LOT, small=False) == {1: 2 * LOT, 2: 18 * LOT}


def _order(game, traded, m, carry=0, money=None):  # noqa: F811
    """1 ターンに m 流れる輸入の注文を 1 回出す。(注文の量, 次のターンへためた量) を返す。money は
    使える決済通貨（なければ商社の持ち高）。"""
    order, item, _ = _ordered(game, traded, m, carry, money)
    return order.quantity if order is not None else 0, item.get(traders.CARRY, 0)


def _clear_marks(item):
    """試しの世界で付いた、値下げ中・輸出し直し・2 番目の圏の印を消す（値下げ中は注文しない）。"""
    for key in (traders.OUTLET, traders.REEXPORT, traders.SOURCES):
        item.pop(key, None)


def _ordered(game, traded, m, carry=0, money=None, pays=None):  # noqa: F811
    """_order の中身。(注文, 財の帳簿, (島, 財, 注文したターン)) を返す。pays を渡せば、使える決済
    通貨は、指値でおよそ pays 買える額にする。"""
    world = copy.deepcopy(traded[0])
    island, f, _ = _importer(game, world)
    good, item = next(
        (g, i)
        for g, i in sorted(traders.goods_of(f).items())
        if i.get("dir") == traders.IMPORT
        and i.get("bm") is not None
        and i["m"] > 0
        and lots.parcel(game.config, game.defs.goods, g) in (lots.ANY, UNIT)
    )
    _clear_marks(item)
    item.update(m=m, hold=item["held"][0])
    if carry:
        item[traders.CARRY] = carry
    r = _round(game, world)
    bloc = blocs.find(world, item["bm"])
    entity = trade_stage.entity_of(game.config, f)
    left = traders.capacity(game.config, f)
    if pays is not None:
        terms, _ = r._import_terms(island, good, bloc)
        money = terms.limit * pays // QUANTITY_SCALE
    purse = {} if money is None else {(island.id, entity, bloc["currency"]): money}
    order = r._import_order(island, f, entity, item, good, bloc, left, purse)
    return order, item, (island, good, r.turn)


def test_import_orders_below_a_unit_are_saved_up(game, traded, whole):  # noqa: F811
    """1 単位に満たない注文は出さずにためて、1 単位になったターンに、たまった分を注文する。1 単位を
    超える注文は、量をそろえずにそのまま出す。"""
    assert _order(game, traded, m=3 * LOT + 7) == (3 * LOT + 7, 0)
    assert _order(game, traded, m=15) == (0, 15)
    assert _order(game, traded, m=15, carry=15) == (0, 30)
    assert _order(game, traded, m=15, carry=30)[0] == 45


def test_a_saved_order_stays_until_it_is_bought(game, traded, whole):  # noqa: F811
    """ためた 1 単位は、荷を買えるまで残す（お金か売り手が足りなかったターンに、初めからため直さ
    ない）。1 ターンに 1 単位より多く流れる注文は、毎ターン出し直せるので、ためない。"""
    assert _order(game, traded, m=15, carry=30, money=1) == (0, LOT)
    assert _order(game, traded, m=15, carry=LOT) == (LOT + 15, LOT)
    assert _order(game, traded, m=3 * LOT, money=1) == (0, 0)
    assert _order(game, traded, m=3 * LOT, carry=LOT) == (4 * LOT, 0)


def test_an_order_cut_below_a_unit_is_a_blocked_import(game, traded, monkeypatch):  # noqa: F811
    """お金などで 1 単位に届かず出せなかった注文は、輸入できなかったと書く（W-200。市場の段が、
    品切れの値段を輸入の値段で頭打ちにしない）。1 単位たまるのを待つだけの注文は、輸入できると
    見る。"""

    def tried(size, **order):
        monkeypatch.setitem(game.config.raw["trade"], "min_shipment", size)
        placed, item, (island, good, turn) = _ordered(game, traded, **order)
        for f in traders.traders_of(island, game.config):  # 輸入するのは、この商社だけにする
            if traders.goods_of(f).get(good) is not item:
                traders.goods_of(f).pop(good, None)
        assert item[traders.IMPORT_TRY][0] == turn
        blocked = traders.import_blocked(island, game.config, good, turn + 1)
        return placed is not None, item[traders.IMPORT_TRY][1], blocked

    assert tried(1, m=3 * LOT, pays=LOT * 3 // 4) == (False, 0, True)
    assert tried(1, m=15) == (False, 15, False)
    assert tried(1, m=3 * LOT) == (True, 3 * LOT, False)
    placed, qty, blocked = tried(0, m=3 * LOT, pays=LOT * 3 // 4)  # 切なら端も出せる
    assert placed and 0 < qty < LOT and not blocked


def test_foreign_money_is_bought_for_a_whole_unit(game, traded, monkeypatch):  # noqa: F811
    """外貨は 1 ターンに流れる分まで前もって買う（FX-66）。流れが 1 単位に満たないときは 1 単位の分
    まで（足りないまま毎ターン待つと、いつまでも買えない）。"""

    def planned(size, carry):
        monkeypatch.setitem(game.config.raw["trade"], "min_shipment", size)
        world = copy.deepcopy(traded[0])
        island, f, _ = _importer(game, world)
        for good, item in list(traders.goods_of(f).items()):
            if item.get("dir") != traders.IMPORT:
                continue
            if lots.shipment(game.config, game.defs.goods, good) not in (lots.ANY, UNIT):
                traders.goods_of(f).pop(good)  # 1 台ずつ数える財は、1 口の量が違う
                continue
            _clear_marks(item)
            item.update(m=15, hold=item["held"][0])
            if carry:
                item[traders.CARRY] = carry
        # 0 は、扱える重さや船が足りず、このターンには運べない財
        return {first for _, first, *_ in _round(game, world)._import_plan(island, f, {}) if first}

    # 空の集合（どの財も運べず、何も見込まない）では通らない
    assert planned(0, 0) == {15}
    assert planned(1, 15) == {30}  # 1 単位たまるまでは、ためた分
    assert planned(1, 30) == {LOT}  # 1 単位になったら 1 単位の分


def test_import_orders_are_not_rounded_when_switched_off(game, traded, monkeypatch):  # noqa: F811
    monkeypatch.setitem(game.config.raw["trade"], "min_shipment", 0)
    assert _order(game, traded, m=15) == (15, 0)


# --- 売り手の数え方 -------------------------------------------------------------------------


def _stage(game, traded, tail, x=1_000):  # noqa: F811
    """買い手 1 社と、輸出を x 狙って荷を tail だけ持つ売り手 1 社だけの圏。(世界, 財, 圏, 売り手の
    財の帳簿) を返す。"""
    world = copy.deepcopy(traded[0])
    island, f, _ = _importer(game, world)
    terms = _round(game, world)._import_terms

    def outbids(good, bloc):  # 買い手の指値が圏の値段より高い（値段が買いの方へ動く余地がある）
        found, _ = terms(island, good, bloc)
        return found is not None and found.limit > blocs.reference(world, bloc, good)

    good = next(
        g
        for g, i in sorted(traders.goods_of(f).items())
        if i.get("dir") == traders.IMPORT
        and i["m"] > 0
        and lots.parcel(game.config, game.defs.goods, g) in (lots.ANY, UNIT)
        and outbids(g, blocs.find(world, i["bm"]))
    )
    bloc = blocs.find(world, traders.goods_of(f)[good]["bm"])
    for other in world.islands.values():
        for t in traders.traders_of(other, game.config):
            if t is not f:
                traders.goods_of(t).pop(good, None)
                t.stock.pop(good, None)
    # 加盟国の値段の平均を今の圏の値段より下に置く（売り手のいる市場なら買いの指値の方へ上がり、
    # 売り手がいなければ平均の方へ下がるので、値段の動く向きで見分けられる）。買い手の島の値段も、
    # 輸入がまだ引き合う所まで下げる
    prices = island.economy.prices
    while outbids(good, bloc):
        lowest = prices[good]
        prices[good] = lowest * 9 // 10
    prices[good] = lowest
    for m in bloc["members"]:
        member = world.islands[m]
        if m != island.id:
            member.economy.prices[good] = blocs.reference(world, bloc, good) // 2
        # 平均に入るのは、島の市場に商社のほかの買い手がいた国だけ（FX-101）。買い手のいない国には
        # 1 単位だけ買う人を置く（どの国にもいないと、平均がなく、値段が動かないか消えてしまう）
        if good not in trade_stage.market_buyers(member):
            member.markets = [r for r in member.markets if r.good != good]
            price = member.economy.prices[good]
            member.markets.append(MarketRecord(good, price, 0, 1, 0, PRICE_QUOTE))
    # 買い手には圏の決済通貨を十分に持たせる（外貨が足りない世界でも、買いの注文が出るように）
    entity = traders.fx_entity(game.config, f)
    fxmoney.holdings(island).setdefault(entity, {})[str(bloc["currency"])] = [10**9, 10**9]
    f.stock.pop(good, None)  # 買い手の手元の荷をなくし、要る量の全部を注文させる
    _clear_marks(traders.goods_of(f)[good])
    traders.goods_of(f)[good].update(m=10 * LOT, hold=20 * LOT, held=[0, 0])
    seller = next(
        world.islands[m]
        for m in bloc["members"]
        if m != island.id and traders.traders_of(world.islands[m], game.config)
    )
    t = traders.traders_of(seller, game.config)[0]
    if tail:
        stock.add(t.stock, good, tail, world.turn, game.defs.goods)
    item = traders.entry(t, good)
    item.update(dir=traders.EXPORT, x=x, held=[tail, tail], bx=bloc["id"])
    return world, good, bloc, item


def _market(game, traded, tail, x=1_000):  # noqa: F811
    """_stage の圏の市場を 1 回開く。(財, 前の値段, 圏, 板寄せの売り手の数) を返す。"""
    world, good, bloc, _ = _stage(game, traded, tail, x)
    before = blocs.reference(world, bloc, good)
    _, sellers = _round(game, world)._blocs()
    return good, before, bloc, sellers.get((bloc["id"], good), 0)


def test_a_seller_waiting_for_a_whole_unit_is_still_a_seller(game, traded, whole):  # noqa: F811
    """1 単位たまるのを待つ売り手がいれば、売り手のいる市場とみる: 品不足なら値段は買いの指値の方へ
    動き（FX-94 の「売り手がいなければ、加盟国の値段の平均へ寄せる」に当たらない）、次のターンの
    商社にも、売りのある圏に見える。"""
    good, before, bloc, sellers = _market(game, traded, LOT - 1)
    assert good not in bloc["supply"] and bloc["demand"][good] > 0
    assert sellers == 1 and good in blocs.on_sale(bloc)
    raised = bloc["prices"][good]
    assert raised > before
    # 荷のない商社と、輸出をやめた商社の端は数えない（値段は加盟国の値段の平均へ）
    for tail, x in ((0, 1_000), (LOT - 1, 0)):
        good, _, bloc, sellers = _market(game, traded, tail, x)
        assert bloc["demand"][good] > 0
        assert sellers == 0 and good not in blocs.on_sale(bloc)
        assert bloc["prices"][good] < before


def test_a_seller_held_up_by_the_port_is_not_waiting(game, traded, monkeypatch, whole):  # noqa: F811
    """港に積む余裕がなくて出せない端は、1 単位たまるのを待っているのではないので、数えない。"""
    monkeypatch.setattr(trade_stage._Round, "_port_room", lambda *a: 0)
    good, _, bloc, sellers = _market(game, traded, LOT - 1)
    assert sellers == 0 and good not in blocs.on_sale(bloc)


def test_the_reason_says_a_cargo_is_waiting(game, traded, monkeypatch):  # noqa: F811
    """1 単位たまるのを待っている商社は、わけを財に書く（貿易の画面）。お金が足りずに 1 単位に
    届かない買い手、荷のない売り手、輸出をやめた売り手のわけは、これではない。切なら書かない。"""

    def sells(size, tail, x=1_000):
        monkeypatch.setitem(game.config.raw["trade"], "min_shipment", size)
        world, _, _, item = _stage(game, traded, tail, x)
        _round(game, world)._blocs()
        return item.get("why") == trade_stage.WHY_LOT

    assert sells(1, LOT - 1)
    assert not sells(1, 0) and not sells(1, LOT - 1, x=0) and not sells(0, LOT - 1)

    def buys(size, **order):
        monkeypatch.setitem(game.config.raw["trade"], "min_shipment", size)
        return _ordered(game, traded, **order)[1].get("why")

    assert buys(1, m=15) == trade_stage.WHY_LOT
    assert buys(1, m=3 * LOT, pays=LOT * 3 // 4) in (trade_stage.WHY_MONEY, trade_stage.WHY_FUNDS)
    assert buys(1, m=3 * LOT) != trade_stage.WHY_LOT and buys(0, m=15) != trade_stage.WHY_LOT


@pytest.mark.parametrize(("cap", "waits"), [(0, 0), (LOT - 1, 0), (LOT, 1)])
def test_a_seller_under_an_export_ban_is_not_waiting(
    game,  # noqa: F811
    traded,  # noqa: F811
    monkeypatch,
    whole,
    cap,
    waits,
):
    """輸出の上限（W-348。0 なら輸出の禁止）の残りが 1 単位に足りない島の売り手は、待っても出せない
    ので数えない（数えると、荷の出ない売り手が圏の値段を押し上げる）。"""
    monkeypatch.setattr(trade_stage.policy, "export_cap", lambda island, good: cap)
    good, _, bloc, sellers = _market(game, traded, LOT - 1)
    assert sellers == waits and (good in blocs.on_sale(bloc)) is bool(waits)


def test_a_reexport_under_an_export_cap_is_never_a_tail(game, traded, monkeypatch, whole):  # noqa: F811
    """輸出し直す荷も、輸出の上限（W-348）の残りが 1 単位に足りなければ売りに出さない（出すと、注文
    より多い 1 単位が割り当たる）。1 単位からは、上限まで端の付いた量のまま出す。"""
    world, good, bloc, item = _stage(game, traded, 10 * LOT)
    item.update(dir=traders.IMPORT, bm=bloc["id"], x=0)
    item[traders.REEXPORT], item[traders.REEXPORT_BLOC] = 10 * LOT, bloc["id"]
    for cap, qty in ((None, 10 * LOT), (LOT + 7, LOT + 7), (LOT - 1, 0)):
        monkeypatch.setattr(trade_stage.policy, "export_cap", lambda island, good, cap=cap: cap)
        _, sells, _, _ = _round(game, world)._bloc_orders(bloc, bloc["members"], good, {}, {})
        assert sum(o.quantity for o in sells) == qty


@pytest.mark.parametrize(
    ("sells", "tails", "price"),
    [
        ([Order(400, 1_000)], [], 1_000),  # 圏の今の値段で売る計画経済の国だけなら、動かない
        ([Order(400, 1_000)], [Order(LOT - 1, 950)], 950),  # 初めは自分の費用まで
        ([Order(400, 1_000)], [Order(LOT - 1, None)], 900),  # 売れ残りが続けば値幅の下端まで
        ([Order(400, None)], [Order(LOT - 1, 950)], 900),
        ([], [Order(LOT - 1, None)], 1_050),  # 端だけの圏は、加盟国の値段の平均へ寄せる
    ],
)
def test_a_tail_lowers_the_price_when_nobody_buys(sells, tails, price):
    """買いが 1 つもない圏では、売りに出さなかった端の指値も値下がりに数える（数えないと、圏の今の
    値段で売る計画経済の国の荷だけが残って値段が下がらず、買い手が戻らない）。"""
    result = auction.clear([], sells, 1_000, 1_000)
    found = trade_stage.bloc_price(result, [], sells, 1_000, None, lambda: 1_050, True, tails)
    assert found == price


def test_the_price_ignores_a_tail_when_somebody_buys():
    """買いがあれば、値段は売りに出た荷と買いだけで決まる。"""
    buys, sells = [Order(100, 1_100)], [Order(400, 1_000)]
    result = auction.clear(buys, sells, 1_000, 1_000)
    prices = {
        trade_stage.bloc_price(result, buys, sells, 1_000, None, lambda: 1_050, True, tails)
        for tails in ([], [Order(LOT - 1, None)])
    }
    assert prices == {result.price}


def _traders_in(world, game, good, direction):  # noqa: F811
    """財 good の向きが direction の (島, 商社) の並び。"""
    return [
        (island, f)
        for island in world.islands.values()
        for f in traders.traders_of(island, game.config)
        if traders.goods_of(f).get(good, {}).get("dir") == direction
    ]


def test_a_tail_nobody_buys_is_unsold(game, traded, monkeypatch, whole):  # noqa: F811
    """計画経済の国の荷だけが売りに出て、買いが 1 つもない圏: 端を持つ商社の売れ残りが値段を下げ、
    わけは「1 単位たまるのを待っている」でなく「圏の買いが足りない」になる。"""

    def after(tail):
        world, good, bloc, item = _stage(game, traded, tail)
        [(planned, f)] = _traders_in(world, game, good, traders.IMPORT)
        monkeypatch.setattr(traders, "is_planned", lambda island: island is planned)
        traders.goods_of(f)[good].update(dir=traders.EXPORT, bx=bloc["id"], x=1_000, m=0, hold=0)
        stock.add(f.stock, good, 10 * LOT, world.turn, game.defs.goods)
        item["age"] = game.config.get("trade.clearance_turns")
        before = blocs.reference(world, bloc, good)
        _round(game, world)._blocs()
        assert not bloc["demand"].get(good) and bloc["supply"][good] == 10 * LOT
        return before, bloc["prices"][good], item.get("why"), item.get(trade_stage.MARKET_WHY)

    before, price, why, _ = after(0)
    assert price == before and why is None
    before, price, why, market = after(LOT - 1)
    width = round(game.config.get("trade.bloc_band") * 10_000)
    assert price == auction.band(before, width)[0]
    assert why == market == trade_stage.WHY_BUYERS


def test_a_tail_above_the_price_is_unsold(game, traded, monkeypatch, whole):  # noqa: F811
    """買いがあっても、指値が圏の値段より高い端は、切でも売れない: わけは「1 単位たまるのを待って
    いる」でなく「圏の買いが足りない」になり、売れ残ったターンに数える。"""

    def why(cost):
        world, good, bloc, item = _stage(game, traded, LOT - 1)
        monkeypatch.setattr(traders, "unit_cost", lambda f, g: cost)
        _round(game, world)._blocs()
        assert bloc["demand"][good] > 0
        return item.get("why")

    assert why(1) == trade_stage.WHY_LOT
    assert why(10**9) == trade_stage.WHY_BUYERS


def test_a_tail_is_sold_out_only_if_all_of_it_would_sell(game, traded, whole):  # noqa: F811
    """端も一緒に売りに出した板寄せをしてみて、全部売れる端だけを「売り切った」とみる。買いの指値が
    届かない端も、売りが余って一部しか売れない端も、売れ残り（指値と圏の値段を比べるだけだと、余った
    売りと量で分ける端まで、売り切ったと読む）。"""
    world, good, bloc, item = _stage(game, traded, LOT - 1)
    [(seller, f)] = _traders_in(world, game, good, traders.EXPORT)
    stage, key = _round(game, world), (bloc["id"], good)
    tail = trade_stage._Bid(seller.id, f, "x", good)

    def why(limit, buys, sells):
        stage.tails[key] = [(auction.Order(LOT - 1, limit), tail)]
        item.update(why=trade_stage.WHY_LOT)
        stage._idle_tails(key, buys, sells, 1_000, 1_000)
        return item["why"]

    buys, few, many = (
        [auction.Order(10 * LOT, 1_050)],
        [auction.Order(5 * LOT, 900)],
        [auction.Order(100 * LOT, 900)],
    )
    for limit in (900, 1_000, None):
        assert why(limit, buys, few) == why(limit, buys, []) == trade_stage.WHY_LOT
        assert why(limit, buys, many) == trade_stage.WHY_BUYERS  # 値段が値幅の下端で、量で分ける
        assert why(limit, [], few) == trade_stage.WHY_BUYERS  # 買いが 1 つもない
    assert why(1_080, buys, []) == trade_stage.WHY_BUYERS  # 買いの指値が届かない


def test_a_buyer_under_an_embargo_sees_the_tail(game, traded, whole):  # noqa: F811
    """禁輸をしている国の買いも、端を持って待つ売り手と組める（組める売り手がいないとみて注文を
    外すと、買いのない圏に見えて値段が上がらない）。"""
    world, good, bloc, _ = _stage(game, traded, LOT - 1)
    [(buyer, _)] = _traders_in(world, game, good, traders.IMPORT)
    [(seller, _)] = _traders_in(world, game, good, traders.EXPORT)
    other = next(m for m in bloc["members"] if m not in (buyer.id, seller.id))
    before = blocs.reference(world, bloc, good)
    buyer.policy.embargoes = {str(other): []}
    _round(game, world)._blocs()
    assert bloc["demand"][good] > 0 and bloc["prices"][good] > before


# --- 板寄せの割り当て -----------------------------------------------------------------------


def _dealt(amount, side, turns=4_000):
    """turns ターン配った、相手ごとの平均。毎ターン、配る量は 0 か 1 単位から注文の量まで。"""
    total = dict.fromkeys((i for i, _, _ in side), 0)
    for turn in range(turns):
        got = lots.in_turns(by_priority, LOT, turn)(amount, side)
        assert all(got[i] == 0 or LOT <= got[i] <= qty for i, qty, _ in side)
        assert sum(got.values()) == amount
        for i, qty in got.items():
            total[i] += qty
    return {i: qty / turns for i, qty in total.items()}


@pytest.mark.parametrize(
    ("amount", "orders"),
    [
        (3_000, [30_000, 150, LOT]),  # 大きな買い手と、ごく小さな買い手
        (105, [100, 100, 70]),  # 1 単位をやっと超える買い手と、小さな買い手
        (300, [100, 100, 100, 100, 90, 80, 70, 60, 50]),  # 小さな買い手だけ
        (900, [1_000, 45, 45]),  # 注文が 1 単位をやっと超える、小さな買い手
    ],
)
def test_small_shares_come_as_whole_units_in_turns(amount, orders):
    """取り分が 1 単位に満たない買い手には、端を配る代わりに、取り分に見合う回数だけ 1 単位を配る。
    長い目で見た取り分は、どの買い手も比例配分のまま。"""
    side = [(i, qty, 0) for i, qty in enumerate(orders)]
    assert min(by_priority(amount, side).values()) < LOT
    mean = _dealt(amount, side)
    for i, qty, _ in side:
        assert mean[i] == pytest.approx(amount * qty / sum(orders), rel=0.03)


@pytest.mark.parametrize("amount", [LOT, 3 * LOT + 5, 3 * LOT + 39])
def test_no_small_buyer_is_left_out_for_good(amount):
    """みんなの取り分が 1 単位に満たず、量が 1 単位で割り切れなくても、並びの終わりの買い手まで
    同じだけ順番が回る（端数は、順番の来た買い手に足す）。"""
    side = [(i, 100, 0) for i in range(50)]
    mean = _dealt(amount, side)
    assert min(mean.values()) > 0.9 * amount / 50 and max(mean.values()) < 1.1 * amount / 50


def test_shares_of_a_unit_or_more_are_left_alone():
    """どの取り分も 1 単位からなら、比例配分のまま。小さな買い手がいるときも、替わるのはいちばん
    多い買い手の取り分だけ（1 口の分だけ動く）。最低の量がない（切の）ときは、元の決まり。"""
    side = [(0, 500, 0), (1, 300, 0)]
    assert lots.in_turns(by_priority, LOT, 7)(400, side) == by_priority(400, side)
    side += [(i, 50, 0) for i in range(2, 6)]
    fair = by_priority(700, side)
    assert fair[2] < LOT
    for turn in range(60):
        got = lots.in_turns(by_priority, LOT, turn)(700, side)
        assert got[1] == fair[1] and abs(got[0] - fair[0]) < 2 * LOT
    assert lots.in_turns(by_priority, 1, 7) is by_priority


def test_nobody_gets_more_than_they_ordered():
    """切り分けた 1 口が注文の量を超えたら、超えた分は、荷の渡る相手の注文の残りに回す（残りが
    なければ配らない）。1 単位に満たない注文と、1 単位に満たない量は、だれにも配らない。"""
    for turn in range(60):
        deal = lots.in_turns(by_priority, LOT, turn)
        got = deal(159, [(i, LOT, 0) for i in range(30)])
        assert set(got.values()) == {0, LOT} and sum(got.values()) == 3 * LOT
        got = deal(500, [(0, 480, 0), (1, 300, 0), *((i, LOT, 0) for i in range(2, 6))])
        assert (
            sum(got.values()) == 500 and got[0] <= 480 and {got[i] for i in range(2, 6)} <= {0, LOT}
        )
        assert deal(LOT - 1, [(0, 100, 0), (1, 100, 0)]) == {0: 0, 1: 0}
        assert deal(100, [(0, 200, 0), (1, LOT - 1, 0)]) == {0: 100, 1: 0}


# --- 船への割り当て -------------------------------------------------------------------------


def test_no_ship_carries_less_than_a_unit(game, traded, monkeypatch, whole):  # noqa: F811
    """どの船にも 1 単位から載せる。空きが 1 単位に満たない船には載せず、残りがあれば次の船（最後は
    外国の船）に 1 単位は残す。"""
    world = copy.deepcopy(traded[0])
    [bloc] = blocs.blocs(world)
    buyer, seller = world.islands[1], world.islands[2]
    r = _round(game, world)
    assert unit_weight(game.defs, GOOD) > 0

    def loads(qty, mine, theirs):
        room = {1: mine, 2: theirs}
        monkeypatch.setattr(r, "_room_on", lambda carrier, *a: room.get(carrier.id, 0))
        return r._carriage(bloc, buyer, seller, GOOD, qty)

    assert loads(400, 135, 119) == [(buyer, 135), (seller, 119), (FOREIGN, 146)]
    assert loads(400, LOT - 1, 119) == [(seller, 119), (FOREIGN, 281)]
    assert loads(150, 135, 0) == [(buyer, 110), (FOREIGN, LOT)]  # 15 だけ残さない
    # 外国の船が切なら、1 単位を残すのは、後の船に載せられるときだけ
    monkeypatch.setattr(r, "_foreign_on", lambda: False)
    assert loads(150, 135, 119) == [(buyer, 110), (seller, LOT)]
    assert loads(150, 135, LOT - 1) == [(buyer, 135)]


# --- 世界で ---------------------------------------------------------------------------------


def test_every_cargo_is_at_least_a_unit(game, traded, monkeypatch, whole):  # noqa: F811
    """世界を何ターンか進めても、圏の荷はどれも 1 単位からで、ためる注文は 1 単位まで。1 単位を
    超える荷は、端の付いた量のまま運ぶ。"""
    world = copy.deepcopy(traded[0])
    seen: list[tuple[str, int]] = []
    ship = trade_stage._Round._ship

    def spy(self, seller, buyer, good, batches, *args, **kwargs):
        if "bloc" in args:
            seen.append((good, sum(q for _, q in batches)))
        return ship(self, seller, buyer, good, batches, *args, **kwargs)

    monkeypatch.setattr(trade_stage._Round, "_ship", spy)
    for _ in range(6):
        game.engine.run_turn(world)
        for island in world.islands.values():
            for f in traders.traders_of(island, game.config):
                for good, item in traders.goods_of(f).items():
                    least = lots.parcel(game.config, game.defs.goods, good).least
                    assert 0 <= item.get(traders.CARRY, 0) <= least
    assert seen
    assert all(q >= lots.parcel(game.config, game.defs.goods, g).least for g, q in seen)
    assert any(q % LOT for _, q in seen)
