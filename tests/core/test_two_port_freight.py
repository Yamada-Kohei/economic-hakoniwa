"""港が 2 つあるときの島の中の運賃（W-317。公開世界 倭国さん #31/24）。

動いている港はどれも荷の出入り口になり、島の中の運賃は取引の相手に一番近い港から数える。
前は、動いている港のうち番号の一番小さい港からいつも数えたので、2 つ目の港は荷役の枠を足すだけ
だった。
"""

from __future__ import annotations

from hakoniwa_core.economy import freight
from hakoniwa_core.market import auction
from hakoniwa_core.modules.market import Book, Market, Order, Party
from hakoniwa_core.trade import ports_of, site_of, sites_of
from tests.core.test_port_lookup import _island, _more
from tests.core.test_trade import game, traded  # noqa: F401


def _two_ports(game, traded):  # noqa: F811
    """港のある島に、島の東の端（最初の港から遠く、東の産地に近い）に 2 つ目の港を足す。"""
    _, island = _island(game, traded)
    first = ports_of(island, game.config)[0]
    (second,) = _more(island, first, 1)
    second.x, second.y = 22, 15
    return island, first, second


def test_sites_of_lists_every_working_port_in_order(game, traded):  # noqa: F811
    island, first, second = _two_ports(game, traded)
    assert sites_of(island, game.config) == ((first.x, first.y), (second.x, second.y))
    assert site_of(island, game.config) == (first.x, first.y)  # 従来の「代表の港」は同じ


def test_sites_fall_back_to_the_capital_without_a_port(game, traded):  # noqa: F811
    _, island = _island(game, traded)
    for f in ports_of(island, game.config):
        island.facilities.remove(f)
    assert sites_of(island, game.config) == (island.capital,)


def test_routes_reach_takes_the_nearest_of_several_origins(game, traded):  # noqa: F811
    island, first, second = _two_ports(game, traded)
    routes = freight.Routes(island, game.defs)
    a, b = (first.x, first.y), (second.x, second.y)
    goal = (21, 14)  # 東の牧場。2 つ目の港の方が近い
    near, far = routes.between(b, goal), routes.between(a, goal)
    assert near is not None and far is not None and near < far
    assert routes.reach([a, b], [goal]) == near
    assert routes.reach([a], [goal]) == far
    assert routes.reach([a, b], [goal, a]) == 0  # 目的地のどれかが出発と同じなら 0
    assert routes.to_homes([a, b]) == min(routes.to_homes(a), routes.to_homes(b))


def _beside_a_seller(island, game, trader, first):  # noqa: F811
    """商社が買う財の売り手のうち最初の港から一番近いものの、隣の陸のマス（そこまで道がある）。"""
    calc = freight._Rates(island, game.defs, game.config)
    routes = freight.Routes(island, game.defs)
    home = (first.x, first.y)
    sellers = [
        (d, (other.x, other.y))
        for good, _, sell in calc.trade.goods[trader.id]
        if not sell
        for other, _ in calc.trade.sellers.get(good, [])
        if other.id != trader.id and (d := routes.between(home, (other.x, other.y))) is not None
    ]
    assert sellers  # 商社は何かを買っている
    _, (x, y) = min(sellers)
    for pos in ((x, y - 1), (x + 1, y), (x - 1, y), (x, y + 1)):
        near = routes.between(pos, (x, y))
        if near is not None and near < routes.between(home, (x, y)):
            return pos
    raise AssertionError("売り手の隣に港を置けるマスがない")


def test_trader_freight_counts_from_the_nearest_port(game, traded):  # noqa: F811
    island, first, second = _two_ports(game, traded)
    trader = next(
        f for f in island.facilities if f.kind == game.config.get("trade.trader_facility")
    )
    assert freight.positions(trader) == [(first.x, first.y)]  # 港が 1 つなら今まで通り
    # 2 つ目の港は、商社が買う財の一番近い売り手のすぐ隣に置く（回した世界の取引の相手は
    # 島の育ち方で変わるので、決まったマスではなく今の相手から選ぶ）
    second.x, second.y = _beside_a_seller(island, game, trader, first)
    one = freight.rates_of(island, game.defs, game.config, [trader])[trader.id]
    trader.economy["site"] = [first.x, first.y]
    trader.economy["sites"] = [[first.x, first.y], [second.x, second.y]]
    island.scratch.clear()
    both = freight.rates_of(island, game.defs, game.config, [trader])[trader.id]
    trader.economy["site"] = [second.x, second.y]
    trader.economy.pop("sites")
    island.scratch.clear()
    only_second = freight.rates_of(island, game.defs, game.config, [trader])[trader.id]
    assert both <= min(one, only_second)  # どちらの港だけより高くならない
    assert both < one  # 売り手の隣の 2 つ目の港が使われて、運賃が下がる


def test_pairs_match_a_port_trade_to_the_nearer_port(game, traded):  # noqa: F811
    """東の売り手と、西の売り手がいて、商社の買いは 2 つの港のどちらかから数える。東の売り手が
    先に割り当てられる（最初の港だけから数えると、西の売り手が近い）。"""
    island, first, second = _two_ports(game, traded)
    routes = freight.Routes(island, game.defs)
    sites = sites_of(island, game.config)
    # 東の牧場と、西の伐採所（建国の施設。場所は種類で探す）
    east, west = (
        next((f.x, f.y) for f in island.facilities if f.kind == kind)
        for kind in ("ranch", "lumber_camp")
    )
    assert routes.between((first.x, first.y), west) < routes.between((first.x, first.y), east)

    def party(pos):
        f = next(f for f in island.facilities if (f.x, f.y) == pos)
        return Party("seller", "x", None, facility=f)

    book = Book()
    buyer = Party("trader", "t", None, site=sites[0], sites=sites)
    book.buys.append((Order(10, 100), buyer))
    book.sells.append((Order(10, 100), party(east)))
    book.sells.append((Order(10, 100), party(west)))
    result = auction.Result(
        price=100, volume=10, demand=10, supply=20, low=90, high=110, bought=[10], sold=[5, 5]
    )
    pairs = Market._pairs(island, book, result, routes)
    # 港が 2 つあれば、買い手の港から一番近い売り手（東の牧場・西の伐採所のうち近い方）が先
    nearest = min(
        range(2),
        key=lambda s: routes.reach(
            list(sites), [(book.sells[s][1].facility.x, book.sells[s][1].facility.y)]
        ),
    )
    assert pairs[0][1] == nearest
    # 1 つ目の港だけで数えると、割り当ては西の売り手が先になる
    solo = Party("trader", "t", None, site=sites[0])
    book_solo = Book(buys=[(Order(10, 100), solo)], sells=list(book.sells))
    assert Market._pairs(island, book_solo, result, routes)[0][1] == 1
