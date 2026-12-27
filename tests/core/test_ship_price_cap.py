"""輸送船の値段の上げ止め（FX-110。W-330 の 4 回目、公開世界の掲示板 t/25 #164）: 海運業は、外国の船
（FX-88）を借りるより高くつく値段では船を買わない（trade.foreign_carrier.caps_ship_price）。外国の船の
運賃は、島の中でつり上がった船の値段を映さない。"""

from __future__ import annotations

import copy
from types import SimpleNamespace

import pytest

from hakoniwa_core.economy import books, start
from hakoniwa_core.economy import plan as planning
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.economy.stats import price_level
from hakoniwa_core.exploration import base_resources
from hakoniwa_core.gate import GDP_GAP
from hakoniwa_core.market import auction
from hakoniwa_core.modules.accounts import Accounts
from hakoniwa_core.modules.trade import _Round, check
from hakoniwa_core.state import MarketRecord
from hakoniwa_core.state.model import PRICE_CARRY, PRICE_QUOTE, PRICE_TRADE
from hakoniwa_core.trade import blocs, orders, reentry, shipping_of, ships, traders, traders_of
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.trade import money as fxmoney
from hakoniwa_core.units import BASIS, QUANTITY_SCALE, money_of, round_money
from tests.core.test_recession_round1 import context
from tests.core.test_ship_orders import _setup, base  # noqa: F401
from tests.core.test_trade import game, traded  # noqa: F401
from tests.core.test_trade import run as run_world

WIDTH = BASIS // 10  # 値幅 10%


@pytest.fixture
def capped(game, monkeypatch):  # noqa: F811
    monkeypatch.setitem(game.config.raw["trade"]["foreign_carrier"], "caps_ship_price", True)


def _island(game, traded, economy="market", times=None):  # noqa: F811
    """貿易の始まった世界の島 1。times なら、船の値段をその倍（外国の値段を 1 とする）にする。"""
    world = copy.deepcopy(traded[0])
    island = world.islands[1]
    island.regime["economy"] = economy
    if times is not None:
        ship = game.config.get("trade.ship_good")
        abroad = ships.abroad_price(island, game.defs, game.config)
        island.economy.prices[ship] = round_money(abroad * times)
    return island


def _price(game, island):  # noqa: F811
    return island.economy.prices[game.config.get("trade.ship_good")]


def test_default_is_on(game):  # noqa: F811
    assert game.config.get("trade.foreign_carrier.caps_ship_price") is True


def test_the_price_abroad_is_the_starting_price_times_the_price_level(game, traded):  # noqa: F811
    """外国の船の値段は初めの値段 × 島の物価（海外の商人と同じ）で、島の船の値段では動かない。"""
    island = _island(game, traded, times=20)
    start_price = initial_prices(game.defs, game.config, base_resources(island))
    expected = start_price[game.config.get("trade.ship_good")] * price_level(
        island.economy, game.config
    )
    assert abs(ships.abroad_price(island, game.defs, game.config) - expected) <= 1


def test_the_limit_is_where_owning_costs_as_much_as_hiring(game, capped, traded):  # noqa: F811
    """払う一番高い値段の船を休まず使う運賃は、外国の船の運賃（満船時の運賃 × rate）と同じになる
    （満船時の運賃は 1 未満を切り捨てるので、違いは rate まで）。それより安い船なら、自分の船の
    ほうが安い。"""
    config, defs = game.config, game.defs
    island = _island(game, traded, times=20)
    top = ships.most_to_pay(island, defs, config)
    run_cost = ships._ship_run_cost(island, config)
    life = config.get("trade.ship_life")
    rate = config.get("trade.foreign_carrier.rate")
    foreign = ships.full_rate(island, defs, config) * rate
    assert abs(ships._rate(config, run_cost, top / life, 1.0) - foreign) <= rate
    assert ships.abroad_price(island, defs, config) < top < _price(game, island)


@pytest.mark.parametrize("case", ["off", "no_foreign_carrier", "official_price"])
def test_no_limit_without_ships_to_hire_or_with_an_official_price(
    game,  # noqa: F811
    traded,  # noqa: F811
    monkeypatch,
    case,
):
    settings = game.config.raw["trade"]["foreign_carrier"]
    monkeypatch.setitem(settings, "caps_ship_price", case != "off")
    monkeypatch.setitem(settings, "enabled", case != "no_foreign_carrier")
    island = _island(game, traded, times=20)
    ship = game.config.get("trade.ship_good")
    if case == "official_price":
        island.regime["economy"] = "planned"
        monkeypatch.setattr(planning, "official", lambda _: {ship: _price(game, island)})
    assert ships.most_to_pay(island, game.defs, game.config) is None
    assert ships.ship_value(island, game.defs, game.config) == _price(game, island)
    # 外国の船の運賃は、今までどおり島の船の値段から数える
    wear = _price(game, island) / game.config.get("trade.ship_life")
    run_cost = ships._ship_run_cost(island, game.config)
    assert ships.full_rate(island, game.defs, game.config) == ships._rate(
        game.config, run_cost, wear, 1.0
    )


@pytest.mark.parametrize("floor", [0, 10**12])  # 圏に船の売りがない・ある
@pytest.mark.parametrize("times", [1, 20])
def test_market_bid_stops_at_the_limit(game, capped, traded, monkeypatch, floor, times):  # noqa: F811
    """圏に売りがあっても、上げ止めより高くは買いに出ない（前は値幅の上端で買いに出続けた）。"""
    from hakoniwa_core.modules.market import Market

    ship = game.config.get("trade.ship_good")
    monkeypatch.setattr(
        traders, "prospects", lambda *_a, **_k: {ship: SimpleNamespace(import_floor=floor)}
    )
    island = _island(game, traded, times=times)
    island.markets = [MarketRecord(ship, _price(game, island), 0, 1000, 0)]
    price = _price(game, island)
    usual = auction.band(price, WIDTH)[1] if floor else price
    top = ships.most_to_pay(island, game.defs, game.config)
    limit = Market._ship_limit(island, context(game), ship, WIDTH)
    assert limit == min(usual, top)
    assert (limit == top) == (times == 20)


def _record_month(game, island, buys, sells=(), discount=False):  # noqa: F811
    """船の注文 buys・sells（(量, 指値) の列）だけの月の後の、島の船の値段と市場の記録。discount
    なら sells は値引きの売り（MK-41）で、いくらで約定しても島の値段は前のまま。"""
    from hakoniwa_core.economy import Payer
    from hakoniwa_core.modules.market import FACILITY, Book, Market, Party

    ship, before = game.config.get("trade.ship_good"), _price(game, island)
    parties = [
        [
            (auction.Order(q, limit), Party(FACILITY, f"fac:{side}", Payer(f"fac:{side}")))
            for q, limit in rows
        ]
        for side, rows in enumerate((buys, sells), 1)
    ]
    book = Book(buys=parties[0], sells=parties[1])
    books_, results = {}, {}
    if buys or sells:
        orders_ = [[o for o, _ in rows] for rows in parties]
        bounds = (1, before) if discount else None
        books_[ship], results[ship] = book, auction.clear(*orders_, before, bounds=bounds)
    if discount:
        island.scratch["clearance"] = {ship: before}
    island.markets = []
    Market._record(island, context(game), books_, results, {})
    record = next((r for r in island.markets if r.good == ship), None)
    return _price(game, island), record


@pytest.mark.parametrize("case", ["bid_at_limit", "no_order", "sellers_only"])
def test_a_price_nobody_pays_falls_to_the_limit_at_once(game, capped, traded, case):  # noqa: F811
    """約定がなく、上げ止めより高い買いもない月は、つり上がった島の値段が上げ止めまで一度に下りる。"""
    island = _island(game, traded, times=20)
    before, top = _price(game, island), ships.most_to_pay(island, game.defs, game.config)
    buys = [(1000, top)] if case == "bid_at_limit" else []
    sells = [(1000, auction.band(before, WIDTH)[0])] if case != "no_order" else []
    after, record = _record_month(game, island, buys, sells)
    assert after == top < auction.band(before, WIDTH)[0]
    assert record is None or (record.price, record.volume) == (top, 0)


@pytest.mark.parametrize("case", ["off", "higher_bid", "traded", "discount"])
def test_a_price_somebody_pays_moves_as_before(game, traded, monkeypatch, case):  # noqa: F811
    """切の時と、上げ止めより高い買い（商社の輸出など）か約定のある月は、値段の動きは今までどおり。
    値引きの売り（MK-41）だけが上げ止めの内で約定した月も、売買のあった月として記録に残る。"""
    results = []
    for on in (False, True):
        settings = game.config.raw["trade"]["foreign_carrier"]
        monkeypatch.setitem(settings, "caps_ship_price", True)
        island = _island(game, traded, times=20)
        before, top = _price(game, island), ships.most_to_pay(island, game.defs, game.config)
        low, high = auction.band(before, WIDTH)
        monkeypatch.setitem(settings, "caps_ship_price", on and case != "off")
        buys = [(1000, top)] + ([(1000, high)] if case in ("higher_bid", "traded") else [])
        sells = {"traded": [(1000, low)], "discount": [(1000, top)]}.get(case, [])
        after, record = _record_month(game, island, buys, sells, discount=case == "discount")
        results.append((after, record.price, record.volume, record.kind))
    assert results[0] == results[1]
    assert results[0][0] >= low > top
    if case in ("traded", "discount"):
        assert results[1][2:] == (1000, PRICE_TRADE)


@pytest.mark.parametrize("control", ["floor_at_price", "floor_below_price", "cap_below_limit"])
def test_controls_bound_the_drop(game, traded, monkeypatch, control):  # noqa: F811
    """国の決めた値段の下限が上げ止めより上なら、下りるのは下限まで。もう下限にある値段や、上げ止めより
    安い値段は、記録も含めて切の時と同じ。"""
    results = []
    for on in (False, True):
        settings = game.config.raw["trade"]["foreign_carrier"]
        monkeypatch.setitem(settings, "caps_ship_price", True)
        island = _island(game, traded, "mixed", times=1 if control == "cap_below_limit" else 20)
        ship, before = game.config.get("trade.ship_good"), _price(game, island)
        top = ships.most_to_pay(island, game.defs, game.config)
        monkeypatch.setitem(settings, "caps_ship_price", on)
        if control == "cap_below_limit":
            limit = island.policy.price_cap[ship] = before // 2
            assert limit < before < top
            sells = []
        else:
            limit = before if control == "floor_at_price" else before // 2
            island.policy.price_floor[ship] = limit
            assert top < limit
            sells = [(1000, before)]
        after, record = _record_month(game, island, [], sells)
        results.append((after, record and (record.price, record.kind)))
    if control == "floor_below_price":
        assert results == [(before, (before, PRICE_CARRY)), (limit, (limit, PRICE_QUOTE))]
    else:
        assert results[0] == results[1]
        assert results[0][0] == before


def test_freight_does_not_follow_an_inflated_price(game, capped, traded):  # noqa: F811
    """島の船の値段が 20 倍になっても、外国の船の運賃は外国の値段のとき（1 倍）と同じで、自分の船の
    運賃はその外国の船の運賃を超えない（満船時の運賃の、切り捨てた 1 未満の分は除く）。"""
    config, defs = game.config, game.defs
    rates, own = {}, {}
    for times in (1, 20):
        island = _island(game, traded, times=times)
        f = shipping_of(island, config)
        for key in ("costs", "carried", "used", "capital_costs", "fleets", "rate"):
            f.economy.pop(key, None)
        rates[times] = ships.full_rate(island, defs, config)
        used = round(ships.fleet(f) * ships._full_use(config))
        ships.close_turn(island, defs, config, used, 0)
        own[times] = f.economy["rate"]
    assert rates[1] == rates[20]
    assert own[1] < own[20] <= (rates[20] + 1) * config.get("trade.foreign_carrier.rate")


def test_ships_are_ordered_at_the_limit(game, capped, base):  # noqa: F811
    """島の造船所への注文も上げ止めの値段で出す（造る費用がその値段に収まる造船所だけが受ける）。"""
    config, defs = game.config, game.defs
    world, island, f, yard = _setup(game, base)
    island.regime["economy"] = "market"
    ship = config.get("trade.ship_good")
    island.economy.prices[ship] *= 20
    turn = world.turn + 1
    top = ships.most_to_pay(island, defs, config)
    assert orders._cost(island, defs, config, yard, turn) <= top
    assert orders.place(island, defs, config, f, turn) > 0
    (order,) = yard.economy[orders.ORDERS]
    assert order["price"] == top


@pytest.mark.parametrize("times", [None, 0.99, 1, 2])
def test_a_yard_that_costs_more_than_the_limit_takes_no_order(game, capped, base, times):  # noqa: F811
    """造る費用が上げ止めの値段より高い造船所は、島の値段がいくらでも（None = いつもの値段、上限の
    すぐ下、ちょうど上限、上限の 2 倍）注文を受けず、海運業は市場で買う形（輸入の船を待つ）に
    なる。"""
    config, defs = game.config, game.defs
    world, island, f, yard = _setup(game, base)
    island.regime["economy"] = "market"
    ship = config.get("trade.ship_good")
    island.economy.prices["steel"] *= 100
    turn = world.turn + 1
    top = ships.most_to_pay(island, defs, config)
    assert island.economy.prices[ship] < top
    if times is not None:
        island.economy.prices[ship] = round_money(top * times)
    assert orders._cost(island, defs, config, yard, turn) > top
    assert orders.place(island, defs, config, f, turn) == -1
    assert orders.ORDERS not in yard.economy


def test_an_order_is_never_below_the_cost_of_building(game, capped, base):  # noqa: F811
    """造る費用が島の値段より高く上限より安い造船所は、造る費用にもうけを足した見積もり（FX-117）の値段で
    受ける（造船所が赤字で受けない。市場の売りと同じ）。見積もりが島の値段より安ければ、今までどおり島の
    値段。"""
    config, defs = game.config, game.defs
    ship = config.get("trade.ship_good")
    for dear in (True, False):
        world, island, f, yard = _setup(game, base)
        island.regime["economy"] = "market"
        turn = world.turn + 1
        cost = orders._cost(island, defs, config, yard, turn)
        quote = orders.quote(config, cost, ships.most_to_pay(island, defs, config))
        assert cost < quote < ships.most_to_pay(island, defs, config)
        market = island.economy.prices[ship] = round_money(cost * (0.8 if dear else 1.2))
        assert orders.place(island, defs, config, f, turn) > 0
        (order,) = yard.economy[orders.ORDERS]
        assert order["price"] == (quote if dear else market)


def test_a_yard_without_workers_still_counts_wages(game, capped, base):  # noqa: F811
    """人を雇う前の造船所（賃金の記録がない）の造る費用は、島の平均賃金で数える。"""
    config, defs = game.config, game.defs
    world, island, f, yard = _setup(game, base)
    turn = world.turn + 1
    yard.economy["wage"] = island.economy.average_wage
    usual = orders._cost(island, defs, config, yard, turn)
    yard.economy.pop("wage")
    assert orders._cost(island, defs, config, yard, turn) == usual


def test_a_ship_is_worth_no_more_than_the_limit_in_the_books(game, capped, base, monkeypatch):  # noqa: F811
    """島の値段がまだ高いうちに、上限の値段で造船所から届いた船。値段の差は海運業のもうけにも GDP
    にも数えない（届いた月に税と配当が掛からない）。商社が圏で買った船も、造船所の作った船も同じ
    （商社の船は、荷を買った値段で数える FX-106 が切のときの形。入なら荷の帳簿の値で数える）。"""
    for name in ("gdp", "profit"):
        monkeypatch.setitem(game.config.raw["trade"]["cargo_at_cost"], name, False)
    world, island, f, yard = _setup(game, base)
    config, defs = game.config, game.defs
    ship = config.get("trade.ship_good")
    island.economy.prices[ship] = 20 * ships.abroad_price(island, defs, config)
    top = ships.most_to_pay(island, defs, config)
    orders.place(island, defs, config, f, world.turn + 1)
    (order,) = yard.economy[orders.ORDERS]
    trader = traders_of(island, config)[0]
    books.stock_moved(island, f.id, ship, order["qty"])
    books.stock_moved(island, trader.id, ship, 2 * order["qty"])
    booked = Accounts._book_inventory(island, context(game))
    assert booked[f.id] == money_of(order["price"], order["qty"])
    assert booked[trader.id] == money_of(top, 2 * order["qty"])
    Accounts().run_island(island, context(game))
    values = island.scratch["inventory_changes"]
    assert values[f.id] == money_of(top, order["qty"])
    assert values[trader.id] == money_of(top, 2 * order["qty"])
    others = {g: p for g, p in island.economy.prices.items() if g != ship}
    assert {**others, ship: top} == ships.stock_prices(island, defs, config)


def _quoted(game, traded, market, bloc):  # noqa: F811
    """島の船の値段が上限の market 倍、圏の船の値段が（島の通貨で）上限の bloc 倍の島。"""
    config, defs = game.config, game.defs
    ship = config.get("trade.ship_good")
    island = _island(game, traded)
    settings = config.raw["trade"]["foreign_carrier"]
    kept, settings["caps_ship_price"] = settings["caps_ship_price"], True
    top = ships.most_to_pay(island, defs, config)
    settings["caps_ship_price"] = kept
    island.economy.prices[ship] = round_money(top * market)
    for view in traders.views(island).values():
        rate = fxrates.rate(island, view["currency"])
        view["prices"][ship] = round_money(top * bloc * BASIS / rate)
        view["supply"] = [*view.get("supply", ()), ship]
    return island


def test_importers_look_at_what_shipping_pays(game, capped, traded):  # noqa: F811
    """商社が船を輸入するか見る島の値段は、海運業の払う上限まで（つり上がった値段で売れると見て、高い
    船を抱え込まない）。"""
    config, defs = game.config, game.defs
    ship = config.get("trade.ship_good")
    high, at_top, dear = (
        traders.prospects(_quoted(game, traded, market, bloc), defs, config, only=ship)[ship]
        for market, bloc in ((20, 0.5), (1, 0.5), (20, 5))
    )
    assert traders.importable(high)
    assert (high.import_limit, high.import_rate) == (at_top.import_limit, at_top.import_rate)
    assert not traders.importable(dear)


@pytest.mark.parametrize("bloc", [5, 40])  # 圏の値段が上限と島の値段の間・島の値段より高い
def test_exporters_look_at_the_market_price(game, traded, monkeypatch, bloc):  # noqa: F811
    """商社が船を輸出するか見る島の値段は、市場の値段のまま（買い手の払う上限では仕入れられない）。
    島の値段が上限の 20 倍で圏が 5 倍なら輸出は引き合わず、向きも輸出にならない。外貨の売りの下限に
    使う率も切と同じ。"""
    config, defs = game.config, game.defs
    ship = config.get("trade.ship_good")
    settings = config.raw["trade"]["foreign_carrier"]
    seen = []
    for on in (False, True):
        monkeypatch.setitem(settings, "caps_ship_price", on)
        island = _quoted(game, traded, market=20, bloc=bloc)
        price = _price(game, island)
        island.markets = [MarketRecord(ship, price, 0, 1000, 1000)]  # 島に船の売りがある
        for f in traders_of(island, config):
            traders.goods_of(f).pop(ship, None)
        p = traders.prospects(island, defs, config, only=ship)[ship]
        traders.update_targets(island, defs, config, {}, {}, 40)
        ways = {traders.goods_of(f).get(ship, {}).get("dir") for f in traders_of(island, config)}
        assert (traders.EXPORT in ways) == (bloc == 40)
        seen.append((ways, p.export_rate, p.export_limit, p.export_bloc))
    if bloc == 40:  # 圏のほうが高ければ、輸出の見込みは切と同じまま
        assert seen[0] == seen[1]
    else:
        assert seen[0][1:] == seen[1][1:]


def test_an_import_bid_for_ships_follows_what_shipping_pays(game, capped, traded):  # noqa: F811
    """圏で船を買う指値と原価も、島の船の値段が上限の時と同じ（つり上がった値段では買わない）。"""
    config, defs = game.config, game.defs
    ship = config.get("trade.ship_good")
    world = copy.deepcopy(traded[0])
    bloc = blocs.member_of(world, 1)[0]
    island = world.islands[1]
    island.regime["economy"] = "market"
    bloc["prices"][ship] = ships.abroad_price(island, defs, config)
    top = ships.most_to_pay(island, defs, config)
    terms = []
    for price in (20 * top, top):
        island.economy.prices[ship] = price
        terms.append(_Round(world, context(game))._import_terms(island, ship, bloc))
    assert terms[0][0] is not None
    assert terms[0] == terms[1]


def test_expected_payment_and_new_ships_are_valued_at_the_limit(game, capped, traded):  # noqa: F811
    """次の支払いの見込み・船団に入れた船の設備の額・後を継ぐ会社の元手も、上げ止めの値段で見る。"""
    config, defs = game.config, game.defs
    ship = config.get("trade.ship_good")
    island = _island(game, traded, times=20)
    f = shipping_of(island, config)
    top = ships.most_to_pay(island, defs, config)
    f.economy.pop("ship_order_due", None)
    f.economy["ships_wanted"] = QUANTITY_SCALE
    f.economy[ships.BID] = top
    assert start.ships_to_buy(island, config, f) == top
    island.warehouse.pop(ship, None)
    assert reentry.warehouse_offer(island, defs, config, 1) == ([], top)
    f.stock[ship] = [[1, 500]]
    capital = f.economy.get("capital", 0)
    assert ships.commission(island, defs, config, 1) == 500
    assert f.economy["capital"] - capital == money_of(top, 500)


def test_turns_run_with_an_inflated_price_and_the_books_balance(game, capped, traded):  # noqa: F811
    """船がなく船の値段がつり上がった世界から回しても、お金・外貨・荷の帳簿が合い、買いに出た値段は
    上げ止めを超えず、島の値段は上がらない。"""
    config, defs = game.config, game.defs
    ship = config.get("trade.ship_good")
    world = copy.deepcopy(traded[0])
    before = {}
    for i, island in world.islands.items():
        f = shipping_of(island, config)
        f.economy["fleet"], f.economy["busy"] = [], {}
        f.economy["ships_short"] = [1] * config.get("trade.cost_turns")
        if ship in planning.official(island):
            continue
        before[i] = round_money(ships.abroad_price(island, defs, config) * 20)
        island.economy.prices[ship] = before[i]
    assert before
    bids = []

    def each(w):
        assert check(w) == []
        assert fxmoney.reconcile(w) == []
        assert max(island.stats["gdp.gap"] for island in w.islands.values()) <= GDP_GAP
        for i in before:
            f = shipping_of(w.islands[i], config)
            if f is not None and ships.BID in f.economy:
                bids.append(f.economy[ships.BID] / ships.abroad_price(w.islands[i], defs, config))

    run_world(game, world, 6, each)
    assert bids
    assert max(bids) < 3  # 20 倍の値段では買いに出ない
    assert all(_price(game, world.islands[i]) <= p for i, p in before.items())
