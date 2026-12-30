"""港が 2 つあるときの島の中の運賃（W-317。公開世界 倭国さん #31/24）。

動いている港はどれも荷の出入り口になり、島の中の運賃は取引の相手に一番近い港から数える。
前は、動いている港のうち番号の一番小さい港からいつも数えたので、2 つ目の港は荷役の枠を足すだけ
だった。
"""

from __future__ import annotations

from hakoniwa_core.economy import freight
from hakoniwa_core.market import auction
from hakoniwa_core.modules.market import Book, Market, Order, Party
from hakoniwa_core.state import Facility
from hakoniwa_core.trade import ports_of, site_of, sites_of, traders
from tests.core.test_port_lookup import _island
from tests.core.test_trade import game, traded  # noqa: F401
from tests.core.test_trade_charter import _round
from tests.core.trader_helpers import ensure_trader


def _two_ports(game, traded):  # noqa: F811
    """島の南と東に港を置く。東の港は東の産地に近く、南の港からは遠い。"""
    world, island = _island(game, traded)
    kind = game.config.get("trade.port_facility")
    island.facilities = [f for f in island.facilities if f.kind != kind]
    number = island.next_facility_id()
    first = Facility(number, kind, 21, 20, built=True)
    second = Facility(number + 1, kind, 22, 15, built=True)
    island.facilities.extend([first, second])
    island.scratch.clear()
    return world, island, first, second


def test_sites_of_lists_every_working_port_in_order(game, traded):  # noqa: F811
    _, island, first, second = _two_ports(game, traded)
    assert sites_of(island, game.config) == ((first.x, first.y), (second.x, second.y))
    assert site_of(island, game.config) == (first.x, first.y)  # 従来の「代表の港」は同じ


def test_sites_fall_back_to_the_capital_without_a_port(game, traded):  # noqa: F811
    _, island = _island(game, traded)
    for f in ports_of(island, game.config):
        island.facilities.remove(f)
    assert sites_of(island, game.config) == (island.capital,)


def test_routes_reach_takes_the_nearest_of_several_origins(game, traded):  # noqa: F811
    _, island, first, second = _two_ports(game, traded)
    routes = freight.Routes(island, game.defs)
    a, b = (first.x, first.y), (second.x, second.y)
    goal = (21, 14)  # 東の牧場。2 つ目の港の方が近い
    near, far = routes.between(b, goal), routes.between(a, goal)
    assert near is not None and far is not None and near < far
    assert routes.reach([a, b], [goal]) == near
    assert routes.reach([a], [goal]) == far
    assert routes.reach([a, b], [goal, a]) == 0  # 目的地のどれかが出発と同じなら 0
    assert routes.to_homes([a, b]) == min(routes.to_homes(a), routes.to_homes(b))


def _wood_sellers(island):
    """道路の整備に左右されないよう、道のない陸に東西 2 か所の伐採所を置く。"""
    for tile in island.tiles:
        tile.infra.clear()
    island.scratch.clear()
    number = island.next_facility_id()
    east = Facility(number, "lumber_camp", 20, 14, built=True)
    west = Facility(number + 1, "lumber_camp", 18, 19, built=True)
    return east, west


def test_trader_freight_counts_from_the_nearest_port(game, traded):  # noqa: F811
    world, island, first, second = _two_ports(game, traded)
    trader = ensure_trader(game, island)
    # 木材を 1 単位買う。どちらの伐採所でも間に合い、運賃の率が上限に届かない値段。
    traders.goods_of(trader).clear()
    traders.entry(trader, "wood").update({"dir": traders.EXPORT, "x": 1_000})
    island.economy.prices["wood"] = 50_000
    east, west = _wood_sellers(island)
    island.facilities = [first, second, trader, east, west]
    trade = _round(game, world)

    def rate(use_first, use_second):
        first.built, second.built = use_first, use_second
        trade._site(island)
        island.scratch.clear()
        return freight.rate_of(island, game.defs, game.config, trader)

    one = rate(True, False)
    assert freight.positions(trader) == [(first.x, first.y)]
    both = rate(True, True)
    only_second = rate(False, True)
    # 西の伐採所から最初の港へ運ぶより、東の伐採所から 2 つ目の港へ運ぶ方が安い。
    assert 0 < both == only_second < one


def test_pairs_match_a_port_trade_to_the_nearer_port(game, traded):  # noqa: F811
    """港が 2 つなら東の売り手が、最初の港だけなら西の売り手が先に割り当てられる。"""
    _, island, _, _ = _two_ports(game, traded)
    east, west = _wood_sellers(island)
    routes = freight.Routes(island, game.defs)
    sites = sites_of(island, game.config)
    a, b = (east.x, east.y), (west.x, west.y)
    assert routes.between(sites[0], b) < routes.between(sites[0], a)
    assert routes.between(sites[1], a) < routes.between(sites[0], b)
    book = Book()
    buyer = Party("trader", "t", None, site=sites[0], sites=sites)
    book.buys.append((Order(10, 100), buyer))
    for seller in (east, west):
        book.sells.append((Order(10, 100), Party("seller", "x", None, facility=seller)))
    result = auction.Result(
        price=100, volume=10, demand=10, supply=20, low=90, high=110, bought=[10], sold=[5, 5]
    )
    pairs = Market._pairs(island, book, result, routes)
    assert pairs[0][1] == 0
    # 1 つ目の港だけで数えると、割り当ては西の売り手が先になる
    solo = Party("trader", "t", None, site=sites[0])
    book_solo = Book(buys=[(Order(10, 100), solo)], sells=list(book.sells))
    assert Market._pairs(island, book_solo, result, routes)[0][1] == 1
