"""向きの替わる財の荷の残りを、商社が島の市場で売り切り、多すぎる分は圏に出す。

trade.clear_leftover_cargo（FX-121、台帳 W-438）。商社は財ごとに輸入か輸出の 1 つの向きで、荷が
残っている間は向きを変えない。島の値段が下がって輸入が引き合わなくなると、残りの荷は仕入れ値を
下限に島の作り手の安い売りの後ろに並んで売れず、わずかな残りが島の売れ残りの輸出を何ターンも
塞いだ（公開世界の島 2 の機械 1.5 台。国内では約 1,769 台が売れ残っていた）。買い手が少しでも
いるので、島に買い手のいない荷を輸出し直す決まり（FX-105）は効かない。逆に、島の値段が上がって
輸入が引き合う財に輸出の荷が残ると、足りない物の輸入が塞がれた。入なら、買いたい量の
trade.leftover_share 倍までを次のターンの島の市場で値段を問わず売り切り、残った荷は圏に出す
（輸入の荷は、3 ターンを待たずに輸出し直す）。
"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core import stock
from hakoniwa_core.game import load_game
from hakoniwa_core.market import auction
from hakoniwa_core.modules.market import GROUP_PRIVATE, GROUP_TRADER
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.state.model import PRICE_QUOTE, MarketRecord
from hakoniwa_core.trade import traders
from tests.core.test_trade import run

GOOD = "machinery"
HOME = 100  # 島の値段
HELD = 1_500  # 荷の残り
ISLAND = 1_900_000  # 島の売り手（機械工場）が売りに出した機械
DEMAND = 470_000  # 島の買いたい量
LIMITS = {"import_limit": HOME, "import_start": HOME}  # 圏で払える一番高い値段
DEAR = {**LIMITS, "import_price": HOME * 3}  # 輸入は引き合わない
CHEAP = {**LIMITS, "import_price": HOME // 2}  # 輸入が引き合う
MARKS = {traders.LEFTOVER, traders.NO_BUYERS, *traders.REEXPORT_KEYS}


@pytest.fixture(scope="module")
def game():
    return load_game()


@pytest.fixture(scope="module")
def base(game):
    world = generate_world(1, 6, game.config, game.defs)
    run(game, world, 30)
    return world


@pytest.fixture
def switched_off(game, monkeypatch):
    monkeypatch.setitem(game.config.raw["trade"], "clear_leftover_cargo", False)


@pytest.fixture
def switched_on(game, monkeypatch):
    monkeypatch.setitem(game.config.raw["trade"], "clear_leftover_cargo", True)


def leftover(
    world, game, monkeypatch, *, way=traders.IMPORT, held=HELD, demand=DEMAND, good=GOOD, **terms
):
    """市場経済の島の商社に、向き way の荷の残りを持たせる。島の売り手は ISLAND を売りに出して売れ
    残る。輸入の荷（高く仕入れた）なら輸出が引き合い輸入は引き合わず、輸出の荷なら逆にする。terms は
    見込み（Prospect）の差し替え。"""
    for island in world.islands.values():
        found = traders.traders_of(island, game.config, world.turn)
        if island.regime["economy"] == "planned" or not found:
            continue
        f = found[0]
        traders.goods_of(f).clear()
        f.stock.clear()
        stock.add(f.stock, good, held, world.turn, game.defs.goods)
        item = traders.entry(f, good)
        item.update(dir=way, m=0, held=[held, held * HOME * 3 // 1000], bm=1, bx=1)
        island.economy.prices[good] = HOME
        island.markets = [r for r in island.markets if r.good != good]
        sold = min(demand, ISLAND)
        island.markets.append(MarketRecord(good, HOME, sold, demand, ISLAND + held, PRICE_QUOTE))
        # 商社の売り（手元の荷）は島の売り手に数えない（home_supply）
        island.scratch[traders.FOREIGN_SUPPLY] = {good: (held, 0)}
        given = {
            "export_limit": HOME * 5 if way == traders.IMPORT else HOME // 2,
            **(DEAR if way == traders.IMPORT else CHEAP),
        }
        prospect(monkeypatch, island, good, **{**given, **terms})
        return island, f, item
    raise AssertionError("市場経済の島に商社がない")


def prospect(monkeypatch, island, good=GOOD, **terms):
    """財 good の輸出と輸入の見込みを terms に差し替える。"""
    blocs = {"export_bloc": 1, "import_bloc": 1}
    money = {"export_currency": island.id, "import_currency": island.id}
    p = traders.Prospect(good, **{**blocs, **money, **terms})
    monkeypatch.setattr(traders, "prospects", lambda *a, **k: {good: p})


def another_trader(island, f, game, world, held, good=GOOD):
    """商社 f と同じ島に、同じ向きの荷を held だけ持つ商社をもう 1 社足す。"""
    other = copy.deepcopy(f)
    other.id = max(g.id for g in island.facilities) + 1
    other.stock.clear()
    stock.add(other.stock, good, held, world.turn, game.defs.goods)
    traders.goods_of(other)[good]["held"] = [held, held * HOME * 3 // 1000]
    island.facilities.append(other)
    return other


def end_of_trade(game, world, island):
    """貿易の段の終わりの見直しを 1 回する。"""
    island.stats.clear()
    traders.update_targets(island, game.defs, game.config, {}, {}, world.turn)


def orders(game, world, island, f, good=GOOD, side="sell"):
    """次の市場の段で、商社が good に出す注文の (量, 指値, 次のターンへ持ち越す, アウトレット)。"""
    found = traders.home_orders(island, game.defs, game.config, world.turn)
    mine = [o for o in found if o.facility is f and o.good == good and o.side == side]
    return [(o.qty, o.limit, o.keeps, o.clearance) for o in mine]


def test_switch_is_on_by_default(game):
    assert game.config.get("trade.clear_leftover_cargo") is True


def test_switched_off_the_leftover_waits_behind_the_island_sellers(
    game, base, monkeypatch, switched_off
):
    """切なら前のまま: 状態を書かず、輸出し直す荷にもせず、仕入れ値を下限に売る。"""
    world = copy.deepcopy(base)
    island, f, item = leftover(world, game, monkeypatch)
    end_of_trade(game, world, island)
    assert item["dir"] == traders.IMPORT and not MARKS & set(item)
    ((qty, limit, _, clearance),) = orders(game, world, island, f)
    assert qty == HELD and limit > HOME and not clearance


def test_the_import_leftover_is_sold_out_on_the_island(game, base, monkeypatch, switched_on):
    """輸入の荷の残りは、次のターンの島の市場に値段を問わず出す。島で売れなかった分は同じ
    ターンに圏へ出せるよう、輸出し直す荷にもする。向きと仕入れ値はまだ変えない。"""
    world = copy.deepcopy(base)
    island, f, item = leftover(world, game, monkeypatch)
    item[traders.OUTLET] = {"turns": 2, "line": 0}  # 持ちすぎの値下げの途中
    end_of_trade(game, world, island)
    assert item[traders.LEFTOVER] == HELD
    assert item[traders.REEXPORT] == HELD and item[traders.REEXPORT_BLOC] == 1
    assert traders.OUTLET not in item and traders.NO_BUYERS not in item
    assert item["dir"] == traders.IMPORT and item["held"] == [HELD, HELD * HOME * 3 // 1000]
    assert orders(game, world, island, f) == [(HELD, None, True, False)]


def test_once_it_is_gone_the_trader_exports_the_island_surplus(
    game, base, monkeypatch, switched_on
):
    world = copy.deepcopy(base)
    island, f, item = leftover(world, game, monkeypatch)
    end_of_trade(game, world, island)
    f.stock.clear()  # 島の市場で売り切った
    item["held"] = [0, 0]
    end_of_trade(game, world, island)
    assert item["dir"] == traders.EXPORT and item["x"] > 0
    assert not MARKS & set(item)


def test_more_than_a_share_of_the_demand_goes_to_the_bloc(game, base, monkeypatch, switched_on):
    """島の買いたい量の leftover_share 倍を超える荷は、島へ出さずに圏へ輸出し直す。"""
    world = copy.deepcopy(base)
    island, f, item = leftover(world, game, monkeypatch, demand=1_000)
    end_of_trade(game, world, island)
    share = round(1_000 * game.config.get("trade.leftover_share"))
    assert 0 < share < HELD
    assert item[traders.LEFTOVER] == share
    assert item[traders.REEXPORT] == HELD
    assert orders(game, world, island, f) == [(share, None, True, False)]


def test_traders_share_one_room_on_the_island(game, base, monkeypatch, switched_on):
    """商社が 2 社以上いても、島へ値段を問わず出すのは、合わせて買いたい量の leftover_share 倍まで
    （商社ごとに出すと、2 社で買いたい量に届き、値段が値幅の下端まで下がる。ネオン #10208）。枠は
    荷の少ない商社から等分し、使い切らない分は荷の多い商社へ回す。"""
    world = copy.deepcopy(base)
    island, f, item = leftover(world, game, monkeypatch, demand=1_000)
    room = round(1_000 * game.config.get("trade.leftover_share"))
    others = [another_trader(island, f, game, world, held) for held in (100, HELD * 2)]
    end_of_trade(game, world, island)
    few, many = (traders.goods_of(g)[GOOD] for g in others)
    assert few[traders.LEFTOVER] == 100
    assert item[traders.LEFTOVER] == many[traders.LEFTOVER] == (room - 100) // 2
    # 枠を超えた分は、どの商社も圏へ出す
    assert item[traders.REEXPORT] == HELD and many[traders.REEXPORT] == HELD * 2


def test_the_traders_own_export_buys_are_not_buyers(game, base, monkeypatch, switched_on):
    """輸出の荷を売り切る量は、商社自身の輸出の買いを除いた、島の買い手の買いたい量で決める
    （輸出の買いは次のターンには出ない。入れると、買いたい量より多く出て値段が下端まで下がる。
    ネオン #10208）。"""
    world = copy.deepcopy(base)
    island, f, item = leftover(world, game, monkeypatch, way=traders.EXPORT, demand=1_100)
    island.markets[-1].buyers = {
        GROUP_TRADER: [1_000, 1_000, 0, 0],
        GROUP_PRIVATE: [100, 100, 0, 0],
    }
    end_of_trade(game, world, island)
    assert item[traders.LEFTOVER] == round(100 * game.config.get("trade.leftover_share"))


def test_without_buyers_it_goes_to_the_bloc_at_once(game, base, monkeypatch, switched_on):
    """島に買い手がいなければ、3 ターン数える決まり（FX-105）を待たずに全部を輸出し直す。"""
    world = copy.deepcopy(base)
    island, f, item = leftover(world, game, monkeypatch, demand=0)
    end_of_trade(game, world, island)
    assert traders.LEFTOVER not in item
    assert item[traders.REEXPORT] == HELD
    assert orders(game, world, island, f) == []


def test_turns_with_buyers_are_not_counted_as_turns_without(game, base, monkeypatch, switched_on):
    """売り切る間も、島に買い手のいたターンは FX-105 の「買い手のいないターン」に数えない（数えると
    その後に買い手が 1 ターン来ないだけで、残りの荷を全部輸出し直した。ネオン #10208）。"""
    world = copy.deepcopy(base)
    island, f, item = leftover(world, game, monkeypatch)
    for _ in range(game.config.get("trade.clearance_turns")):
        end_of_trade(game, world, island)
        assert traders.NO_BUYERS not in item
    for key in traders.REEXPORT_KEYS:
        item.pop(key, None)
    prospect(monkeypatch, island, **{**DEAR, "export_limit": HOME})  # どちらも引き合わない
    island.markets[-1].demand = 0
    end_of_trade(game, world, island)
    assert item[traders.NO_BUYERS] == 1 and traders.REEXPORT not in item


@pytest.mark.parametrize(
    ("terms", "back"),
    [
        ({**CHEAP, "export_limit": HOME}, True),  # 輸入だけがまた引き合う
        ({**CHEAP, "export_limit": HOME * 5}, False),  # どちらも引き合う
        ({**DEAR, "export_limit": HOME}, False),  # どちらも引き合わない
    ],
)
def test_the_cargo_comes_back_when_only_imports_pay_again(
    game, base, monkeypatch, switched_on, terms, back
):
    """1 ターンだけの値段の揺れで輸出し直す荷にした物は、輸入だけがまた引き合えば、すぐ島の売りに
    戻して次の輸入も止めない（戻さないと、2 × clearance_turns ターン港に残り、その間は輸入も
    止まる。ネオン #10208）。どちらも引き合う・引き合わないなら、決めたとおり圏へ出す。"""
    world = copy.deepcopy(base)
    island, f, item = leftover(world, game, monkeypatch)
    end_of_trade(game, world, island)
    assert item[traders.REEXPORT] == HELD and traders.surplus(item)
    prospect(monkeypatch, island, **terms)
    end_of_trade(game, world, island)
    assert item["dir"] == traders.IMPORT and traders.LEFTOVER not in item
    found = orders(game, world, island, f)
    if back:
        assert not MARKS & set(item) and not traders.surplus(item)
        assert found[0][0] == HELD and found[0][1] is not None
    else:
        assert item[traders.REEXPORT] == HELD and found == []


def test_a_persistent_surplus_is_still_reexported(game, base, monkeypatch, switched_on):
    """持ちすぎの分を輸出し直す荷（FX-64）は、輸入が引き合う間に決めた物なので、戻さない。"""
    world = copy.deepcopy(base)
    island, f, item = leftover(world, game, monkeypatch, **{**CHEAP, "export_limit": HOME})
    item.update({traders.REEXPORT: 500, traders.REEXPORT_BLOC: 1, traders.REEXPORT_AGE: 0})
    end_of_trade(game, world, island)
    assert item[traders.REEXPORT] == 500 and traders.REEXPORT_TURN not in item


def test_without_reexports_the_rest_stays_as_before(game, base, monkeypatch, switched_on):
    """輸出し直す決まり（FX-105）が切なら、島で売り切る分のほかは前のとおり仕入れ値を下限に売る。"""
    monkeypatch.setitem(game.config.raw["trade"], "reexport_unsold_imports", False)
    world = copy.deepcopy(base)
    island, f, item = leftover(world, game, monkeypatch, demand=1_000)
    end_of_trade(game, world, island)
    assert traders.REEXPORT not in item
    first, rest = orders(game, world, island, f)
    assert first == (item[traders.LEFTOVER], None, True, False)
    assert rest[0] == HELD - first[0] and rest[1] > HOME


def test_the_export_leftover_is_sold_out_before_importing(game, base, monkeypatch, switched_on):
    """逆の向き: 輸入が引き合い輸出が引き合わない財の輸出の荷の残りも、島の市場で売り切ってから
    輸入に替わる。売り切るターンは、輸出の荷を買い足さない。"""
    world = copy.deepcopy(base)
    # 島の値段が値幅の内だけ下がれば輸出が引き合う（切なら、残りを持ったまま買い足す）
    island, f, item = leftover(
        world, game, monkeypatch, way=traders.EXPORT, export_limit=HOME - 5, demand=1_000
    )
    item["x"] = 10_000
    end_of_trade(game, world, island)
    share = round(1_000 * game.config.get("trade.leftover_share"))
    assert item[traders.LEFTOVER] == share and traders.REEXPORT not in item
    assert item["dir"] == traders.EXPORT
    assert orders(game, world, island, f) == [(share, None, True, False)]
    assert orders(game, world, island, f, side="buy") == []
    f.stock.clear()
    item["held"] = [0, 0]
    end_of_trade(game, world, island)
    assert item["dir"] == traders.IMPORT and item["m"] > 0
    assert not MARKS & set(item)


def test_export_banned_leftovers_all_come_back_to_the_island(game, base, monkeypatch, switched_on):
    """輸出の上限を 0 にした財の荷は圏に出せない（W-348）ので、売り切る分を超えた残りも、前のとおり
    島の市場に戻して売る。"""
    world = copy.deepcopy(base)
    island, f, item = leftover(world, game, monkeypatch, way=traders.EXPORT, demand=1_000)
    monkeypatch.setattr(traders.policy, "export_banned", lambda island, good: True)
    end_of_trade(game, world, island)
    first, *rest = orders(game, world, island, f)
    assert first == (item[traders.LEFTOVER], None, True, False)
    assert max(qty for qty, _, _, _ in rest) == HELD - first[0]
    assert all(limit is not None for _, limit, _, _ in rest)


@pytest.mark.parametrize(
    ("way", "terms"),
    [
        (traders.IMPORT, CHEAP),  # 輸入がまだ引き合う
        (traders.IMPORT, {"export_limit": HOME}),  # 輸出も引き合わない
        (traders.IMPORT, {"export_bloc": None}),  # 売る圏がない（輸出の上限が 0 の財も。W-348）
        (traders.EXPORT, {"export_limit": HOME * 5}),  # 輸出がまだ引き合う
        (traders.EXPORT, DEAR),  # 輸入も引き合わない
    ],
)
def test_only_when_just_the_other_way_pays(game, base, monkeypatch, switched_on, way, terms):
    """前のターンに売り切ると決めた荷も、今の向きがまた引き合うか、逆の向きが引き合わなくなれば、
    ふだんの扱いに戻す。"""
    world = copy.deepcopy(base)
    island, f, item = leftover(world, game, monkeypatch, way=way, **terms)
    item[traders.LEFTOVER] = HELD
    end_of_trade(game, world, island)
    assert item["dir"] == way and not MARKS & set(item)
    assert all(limit is not None for _, limit, _, _ in orders(game, world, island, f))


def test_goods_still_selling_keep_coming(game, base, monkeypatch, switched_on):
    """仕入れを続けている財（FX-111）は、値段が揺れても輸入の向きのまま。続ける印が切れて（取り分を
    乗せた値で 3 ターン売れない）から向きを替える。"""
    world = copy.deepcopy(base)
    island, f, item = leftover(world, game, monkeypatch)
    monkeypatch.setattr(traders, "not_kept", lambda *a: set())
    item[traders.STEADY] = 1
    end_of_trade(game, world, island)
    assert item["dir"] == traders.IMPORT and not MARKS & set(item)
    item.pop(traders.STEADY)
    end_of_trade(game, world, island)
    assert item[traders.LEFTOVER] == item[traders.REEXPORT] == HELD


def test_without_an_island_surplus_nothing_changes(game, base, monkeypatch, switched_on):
    """島の売り手が売りに出していない財は、輸出する物がないので替えない。"""
    world = copy.deepcopy(base)
    island, f, item = leftover(world, game, monkeypatch)
    island.markets[-1].supply = HELD  # 売りは商社の荷だけ
    end_of_trade(game, world, island)
    assert item["dir"] == traders.IMPORT and not MARKS & set(item)


def test_planned_islands_keep_their_way(game, base, monkeypatch, switched_on):
    """計画経済の島の商社は、もともと公定価格で値段を問わず売るので替えない。"""
    world = copy.deepcopy(base)
    island, f, item = leftover(world, game, monkeypatch)
    monkeypatch.setattr(traders, "is_planned", lambda island: True)
    end_of_trade(game, world, island)
    assert not MARKS & set(item)


def test_cargo_at_sea_keeps_the_direction_until_it_lands(game, base, monkeypatch, switched_on):
    """売り切るのは手元に着いた荷だけ。運ぶ途中の荷が残る間は、輸入の向きのまま待つ。"""
    world = copy.deepcopy(base)
    island, f, item = leftover(world, game, monkeypatch)
    item["held"][0] += 500
    item["transit"] = 500
    end_of_trade(game, world, island)
    assert item[traders.LEFTOVER] == HELD
    f.stock.clear()  # 手元の分は売り切り、500 はまだ海の上
    item["held"] = [500, 150]
    end_of_trade(game, world, island)
    assert item["dir"] == traders.IMPORT and not MARKS & set(item)


def test_food_spoiling_tonight_is_offered_as_such(game, base, monkeypatch, switched_on):
    """今夜傷む食料は、その場で食べる家計に先に回す売りとし、持ち越せる分と分けて出す（W-297）。"""
    world = copy.deepcopy(base)
    island, f, item = leftover(world, game, monkeypatch, good="fish")
    end_of_trade(game, world, island)
    monkeypatch.setattr(stock, "expiring", lambda *a, **k: 400)
    found = orders(game, world, island, f, "fish")
    assert found == [(400, None, False, False), (HELD - 400, None, True, False)]


def test_spoiling_food_is_not_offered_twice(game, base, monkeypatch, switched_on):
    """売り切る分に入れた今夜傷む食料を、残りの荷の売りでもう一度数えない。"""
    monkeypatch.setitem(game.config.raw["trade"], "reexport_unsold_imports", False)
    world = copy.deepcopy(base)
    island, f, item = leftover(world, game, monkeypatch, good="fish", demand=1_000)
    end_of_trade(game, world, island)
    share = item[traders.LEFTOVER]
    monkeypatch.setattr(stock, "expiring", lambda *a, **k: share + 100)
    found = orders(game, world, island, f, "fish")
    assert found[:2] == [(share, None, False, False), (100, None, False, False)]
    assert found[2][0] == HELD - share - 100 and found[2][1] is not None


def test_a_leftover_below_the_demand_does_not_pull_the_price_down():
    """leftover_share を 1 より小さくし、枠を島の商社みなで 1 つにしたわけ: 値段を問わない売りが
    買いたい量より少なければ、値段は島の売り手の指値で決まる。買いたい量に届くと（商社 2 社が半分
    ずつ出した量でも）、値幅の下端まで下がる。"""
    buys = [auction.Order(1_000, 120)]
    home = auction.Order(3_000, 98)
    small = auction.clear(buys, [home, auction.Order(500, None)], HOME)
    assert (small.price, small.sold) == (98, [500, 500])
    for enough in (1_000, 1_500):
        large = auction.clear(buys, [home, auction.Order(enough, None)], HOME)
        assert (large.price, large.sold[0]) == (90, 0)


def in_glut(game, base, turns=3):
    """荷の残りを持たせずに turns ターン回し、どのターンも売りが買いの 2 倍以上ある (島, 財)。買いに
    波のある財（工事の始まった月の建材など）では、高い残りも切のまま売り切れる。"""
    world, kept = copy.deepcopy(base), None
    for _ in range(turns):
        run(game, world, 1)
        now = {
            (island.id, m.good)
            for island in world.islands.values()
            for m in island.markets
            if m.supply >= 2 * m.demand
        }
        kept = now if kept is None else kept & now
    return kept


def stranded(world, game, glut):
    """回した世界で、商社が島の売れ残りを輸出している財を 1 つ選び（引き合いの一番大きい物）、荷を
    わずかな輸入の残りに替える。傷む財（魚・肉など）は選ばない。切でも、残りが数ターンで傷んで
    捨てられ、輸出に戻るため。glut（in_glut）は、この後も売りが余り続ける財。"""
    best = None
    for island in world.islands.values():
        if traders.is_planned(island):
            continue
        found = traders.prospects(island, game.defs, game.config)
        records = {m.good: m for m in island.markets}
        for f in traders.traders_of(island, game.config, world.turn):
            for good, item in traders.goods_of(f).items():
                p, record = found.get(good), records.get(good)
                home = traders.home_price(island, game.config, good)
                if (
                    "shelf_life" in game.defs.goods[good]
                    or item.get("dir") != traders.EXPORT
                    or record is None
                    or not traders.exportable(p, home)
                    or traders.importable(p)
                    or record.supply < 2 * record.demand
                    or (island.id, good) not in glut
                ):
                    continue
                margin = p.export_limit / home
                if best is None or margin > best[0]:
                    best = (margin, island, f, good, record)
    assert best is not None, "輸出している財が見つからない"
    _, island, f, good, record = best
    qty = max(1, record.demand // 100)
    item = traders.goods_of(f)[good]
    stock.take(f.stock, good, stock.total(f.stock, good))
    stock.add(f.stock, good, qty, world.turn, game.defs.goods)
    item.clear()
    traders.entry(f, good).update(
        dir=traders.IMPORT, held=[qty, qty * 3 * island.economy.prices[good] // 1000], bm=1
    )
    return f, good


@pytest.mark.parametrize("on", [True, False])
def test_in_a_running_world_exports_start_again(game, base, monkeypatch, on):
    """回している世界で: 入なら、残りを 1 ターンで売り切って輸出に戻る。切なら、輸入の向きのまま
    残りが塞ぎ続ける。

    売れない荷を全部すぐ値下げに回す決まり（FX-111。test_steady_import.py で見る）は切にする。
    入だと、選ばれる財によっては、切でも値下げで売り切れて輸出に戻る。"""
    monkeypatch.setitem(game.config.raw["trade"], "clear_leftover_cargo", on)
    monkeypatch.setitem(game.config.raw["trade"], "steady_import", False)
    glut = in_glut(game, base)
    world = copy.deepcopy(base)
    f, good = stranded(world, game, glut)
    run(game, world, 3)
    item = traders.goods_of(f).get(good, {})
    if on:
        assert item["dir"] == traders.EXPORT and item["x"] > 0
    else:
        assert item["dir"] == traders.IMPORT and item["held"][0] > 0
