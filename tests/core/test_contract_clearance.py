"""MK-66（W-443）: 契約で国の倉庫に届いて市場に出した傷まない荷が持ちすぎになったら、超えた分を、
作り手の売れ残り（MK-41）や商社の輸入の荷（FX-64）と同じアウトレットで値引きして売る切り替え
（market.contract_clearance）。

公開の世界の島 2 の石油燃料（T375〜T378。島では作っていない）は、契約で毎ターン 1,500 トン届き、
売れ残りが 351 → 1,485 トンと増えても、毎ターン島の今の値段 7,719 で売りに出すだけで、もっと安ければ
買う家計には売れなかった。"""

from __future__ import annotations

import copy
from dataclasses import replace
from types import SimpleNamespace

import pytest

from hakoniwa_core import ledger, stock, trade
from hakoniwa_core.economy import SEIZED, facility_entity, standing
from hakoniwa_core.economy.freight import Routes
from hakoniwa_core.market import auction
from hakoniwa_core.market.auction import Order
from hakoniwa_core.modules import trade as trade_stage
from hakoniwa_core.modules.market import (
    CLEARANCE,
    CLEARING,
    CONTRACT_PRIORITY,
    FACILITY,
    HOUSEHOLD,
    IMPORTED,
    MERCHANT,
    STORE,
    Book,
    Market,
    Party,
    Payer,
    buys_for_abroad,
    curve_cost,
)
from hakoniwa_core.state import Facility, WorldState
from hakoniwa_core.trade import contracts, send_to_market, to_market, traders
from hakoniwa_core.units import QUANTITY_SCALE, money_of, to_basis, unit_price
from tests.core.test_contract_carriage import _dry
from tests.core.test_finance import context
from tests.core.test_playtest5_fixes import _contract, _no_warehouse_sales
from tests.core.test_rules import add, make_island, with_economy
from tests.core.test_trade import game as game  # noqa: F401  （試験の部品を使い回す）
from tests.core.test_trade import run as run_world
from tests.core.test_trade import traded as traded  # noqa: F401

Q = QUANTITY_SCALE
GOOD = "fuel"
PRICE = 1000
COST = 700
USUAL = (100, 1200)  # 島の今の値段で毎ターン買う家計（量, 指値）
POOR = (50, 850)  # 島の今の値段では高くて買えない家計


@pytest.fixture
def switched(game, monkeypatch):  # noqa: F811
    def switch(enabled):
        monkeypatch.setitem(game.config.get("market"), "contract_clearance", enabled)

    return switch


def _island(game, regime="market"):  # noqa: F811
    island = make_island(game)
    island.regime["economy"] = regime
    with_economy(game, island)
    island.economy.prices[GOOD] = PRICE
    return island


def _land(game, island, qty, cost=COST):  # noqa: F811
    """契約の荷が着いた: 国の倉庫に入り、市場に出す量に足す（1 単位の仕入れ値 cost）。"""
    stock.add(island.warehouse, GOOD, qty * Q, 0, game.defs.goods)
    send_to_market(island, GOOD, qty * Q, None if cost is None else cost * qty)


def _open(game, island):  # noqa: F811
    """市場の段の初め: 国の倉庫の売りだけを並べた板。"""
    ctx = context(game, WorldState(seed=1, turn=0, islands={island.id: island}), "market")
    island.scratch.clear()
    island.scratch[CLEARING] = (None, None)
    books = {}
    Market()._warehouse_orders(island, ctx, books)
    return ctx, books


def _turn(game, island, buys=(USUAL, POOR), others=(), rounds=None):  # noqa: F811
    """1 ターンの市場（払いはしない）: 国の倉庫の売りとほかの売り others を、家計 buys が買う。
    返すのは（ふだんの売り, 値引きの売り）で、どちらも（出した量, 指値, 売れた量）。なければ
    None。rounds には、約定した板寄せごとの（売り手の種類, 値段, 約定量）を足す。"""
    ctx, books = _open(game, island)
    book, market, results = books.setdefault(GOOD, Book()), Market(), {}

    def settle(island, ctx, good, book, result, *_):
        if rounds is not None:
            kinds = {p.kind for (_, p), sold in zip(book.sells, result.sold, strict=True) if sold}
            rounds.append((kinds, result.price, result.volume // Q))
        return {}

    market._settle = settle  # type: ignore[method-assign]
    for n, (qty, limit, *who) in enumerate(buys):  # 買い手（と順位）を書かなければ家計
        party = who[0] if who else Party(HOUSEHOLD, f"hh:{n}", Payer(f"hh:{n}"))
        book.buys.append((Order(qty * Q, limit, *who[1:]), party))
    book.sells.extend(others)
    market._clear(island, ctx, GOOD, books, {}, {}, results, {})
    result = results[GOOD]
    sold = market._imports_sold(books, results)
    stock.take(island.warehouse, GOOD, sold.get(GOOD, 0))
    market._imports_left(island, sold)
    market._contract_sales(island, ctx, books, results)
    island.economy.prices[GOOD] = island.scratch.get(CLEARANCE, {}).get(GOOD, result.price)
    found = {}
    for (order, party), done in zip(books[GOOD].sells, result.sold, strict=True):
        if party.kind == STORE and party.layer == IMPORTED:
            found[party.clearance] = (order.quantity // Q, order.limit, done // Q)
    return found.get(False), found.get(True)


def _glut(game, island):  # noqa: F811
    """持ちすぎの線（売れ行き 100 の 4 倍）を超えたまま、値引きの始まるターンの手前まで回す。"""
    _land(game, island, 1000)
    for _ in range(game.config.get("market.clearance_turns")):
        shop, cut = _turn(game, island)
        assert shop[1:] == (PRICE, 100) and cut is None
        _land(game, island, 100)


def test_switch_is_on_by_default(game):  # noqa: F811
    assert game.config.get("market.contract_clearance") is True


def test_the_excess_is_sold_off_to_the_buyers_who_could_not_pay(game, switched):  # noqa: F811
    """線を超えたまま決めたターン続いたら、超えた分だけを値引きでも出す。始めは値幅の下端、売れ残る
    たびに値幅ずつ下げる。ふだんの売りと島の値段は、値引きのないときと同じ。"""
    switched(True)
    island = _island(game)
    _glut(game, island)
    line = 400
    asks = []
    for _ in range(4):
        shop, cut = _turn(game, island)
        assert shop[1:] == (PRICE, 100) and island.economy.prices[GOOD] == PRICE
        assert cut[0] == shop[0] - line
        asks.append(cut[1:])
        _land(game, island, 100)
    # 900 では買い手（指値 850）に届かず、810 で売れる。売れたら、それより下げない
    assert asks[0] == (900, 0) and asks[1] == (810, 50)
    assert all(limit <= 810 for limit, _ in asks[2:])


def test_the_sell_off_starts_at_the_cost_and_stops_at_half_of_it(game, switched):  # noqa: F811
    """指値は仕入れ値（値幅の下端の方が高ければ下端）から、仕入れ値の clearance_floor 倍まで。島の
    値段より高くは出さない。"""
    switched(True)
    floor = game.config.get("market.clearance_floor")
    for cost, first in ((950, 950), (COST, 900), (1500, PRICE)):
        island = _island(game)
        _land(game, island, 1000, cost)
        cuts = [_turn(game, island, buys=())[1] for _ in range(60)]
        asks = [cut[1] for cut in cuts if cut is not None]
        assert asks[0] == first and asks[-1] == min(PRICE, round(cost * floor))
        assert all(a >= b for a, b in zip(asks, asks[1:], strict=False))
        assert all(sold == 0 for _, _, sold in filter(None, cuts))


def test_a_cheaper_cargo_lowers_the_ask_one_step_at_a_time(game, switched):  # noqa: F811
    """止まりの値に着いたら、値下げの段を進めない。長く売れ残った後に安い荷が着いて止まりの値が下がっても、
    指値は一度に落ちず、値幅ずつ下がる（ネオンの見直し #10249）。"""
    switched(True)
    island = _island(game)
    _land(game, island, 1000, 900)
    for _ in range(40):
        _, cut = _turn(game, island, buys=())
    assert cut == (1000, 450, 0)
    _land(game, island, 1000, 300)  # 仕入れ値の平均は 600 になる
    asks = [cut[1], *(_turn(game, island, buys=())[1][1] for _ in range(10))]
    assert asks[-1] == 300
    keep = 1 - game.config.get("market.band")
    assert all(b >= int(a * keep) for a, b in zip(asks, asks[1:], strict=False))


def test_it_ends_when_the_glut_is_gone(game, switched):  # noqa: F811
    switched(True)
    island = _island(game)
    _glut(game, island)
    _turn(game, island)
    assert {"line", "turns", "start", "steps"} <= set(trade.market_book(island)[GOOD])
    shop, _ = _turn(game, island, buys=((600, 1200),))  # 大口の買い手が来て、残りが線の内に入った
    assert shop[2] == 600
    assert set(trade.market_book(island)[GOOD]) == {"cost", "expected"}
    assert _turn(game, island)[1] is None
    left = to_market(island)[GOOD]
    _turn(game, island, buys=((left // Q, 1200),))  # 売り切れたら、控えを消す
    assert trade.market_book(island) == {} and trade.MARKET_BOOK not in island.ext[trade.KEY]


def test_only_what_is_left_of_the_contract_goods_is_sold_off(game, switched):  # noqa: F811
    """値引きで出すのは、契約の荷の売れ残りまで。国の倉庫のほかの売り（命令の売り）の残りを安く
    売らない。命令の売りの指値も変えない。"""
    switched(True)
    island = _island(game)
    _glut(game, island)
    held = to_market(island)[GOOD] // Q
    stock.add(island.warehouse, GOOD, 500 * Q, 0, game.defs.goods)
    order = {"good": GOOD, "side": "sell", "quantity": 500 * Q, "limit": 1100}
    island.economy.ext["warehouse_orders"] = [order]
    _, books = _open(game, copy.deepcopy(island))
    assert [(p.layer, p.clearance, o.limit) for o, p in books[GOOD].sells] == [
        (IMPORTED, False, PRICE),
        (None, False, 1100),
        (IMPORTED, True, 900),
    ]
    shop, cut = _turn(game, island, buys=((held - 30, 1050), (500, 950)))
    assert shop == (held, PRICE, held - 30)
    assert cut == (30, 900, 30)  # 買いたい人はまだいるが、契約の荷の残りは 30 だけ
    assert stock.total(island.warehouse, GOOD) == 500 * Q and to_market(island) == {}


def _maker(stock_, ask, cut, limit):
    """島の作り手 1 軒の売り: 在庫 stock_ をみな ask で出し、超えた分 cut を limit で出し直す。"""
    party = Party(FACILITY, "fac:9", Payer("fac:9"))
    return [
        (Order(stock_ * Q, ask), party),
        (Order(cut * Q, limit), replace(party, clearance=True)),
    ]


def test_the_makers_goods_are_sold_off_first(game, switched):  # noqa: F811
    """値引きの売り場では、島の作り手（と商社）の荷が先。国の荷の指値の方が安くても、作り手の値引きの
    売れた量と値段は国の荷の無い時と同じで、国の荷は、それでも買えなかった買い手にだけ売れる。"""
    seen = {}
    for enabled in (True, False):
        switched(True)
        island = _island(game)
        _glut(game, island)
        switched(enabled)
        seen[enabled] = rounds = []
        buys = (USUAL, (50, 950))
        shop, cut = _turn(game, island, buys, _maker(40, 1150, 30, 940), rounds)
        assert shop[1:] == (PRICE, 100)
        paid = sum(money_of(price, qty * Q) for _, price, qty in rounds[1:])
        assert island.stats[f"clearance.sold.{GOOD}"] == sum(qty for _, _, qty in rounds[1:])
        assert island.stats[f"clearance.paid.{GOOD}"] == paid
        assert (cut and cut[1:]) == ((900, 20) if enabled else None)
    usual, maker, state = seen[True]
    assert [usual, maker] == seen[False]
    assert maker[0] == {FACILITY} and 940 <= maker[1] <= 950 and maker[2] == 30
    assert state[0] == {STORE} and 900 <= state[1] <= 950 and state[2] == 20


def test_dear_goods_of_the_makers_do_not_stop_the_state_ones(game, switched):  # noqa: F811
    """作り手の値引きが買い手に高すぎて 1 つも売れなくても、国の荷は、その買い手に売れる。"""
    switched(True)
    island = _island(game)
    _glut(game, island)
    rounds = []
    _, cut = _turn(game, island, (USUAL, (50, 950)), _maker(40, 1150, 30, 980), rounds)
    assert [r[0] for r in rounds] == [{STORE}, {STORE}] and cut[1:] == (900, 50)


@pytest.mark.parametrize("who", ["trader", "merchant"])
def test_the_state_goods_are_not_sold_off_abroad(game, switched, who):  # noqa: F811
    """国の荷の値引きは、島の外へ売る買い手（商社の輸出の買い・海外の商人）には売らない。指値が
    一番高くても、島の中の買い手だけが買える。作り手の値引きは、外へ売る買い手も買える。"""
    switched(True)
    if who == "trader":
        f = Facility(id=5, kind=game.config.get("trade.trader_facility"), x=0, y=0, built=True)
        party = Party(FACILITY, "fac:5", Payer("fac:5"), facility=f)
    else:
        party = Party(MERCHANT, MERCHANT, Payer(ledger.CB))
    buys = (USUAL, (80, 980, party), POOR)
    for others, sold in (((), 0), (_maker(40, 1150, 30, 940), 30)):
        island = _island(game)
        _glut(game, island)
        _turn(game, island)  # 値引きの指値が、家計の指値（850）に届くまで下げる
        rounds = []
        _, cut = _turn(game, island, buys, others, rounds)
        assert cut[1:] == (810, POOR[0])  # 国の荷は、家計だけが買った
        assert [qty for _, _, qty in rounds[1:]] == ([sold] if sold else []) + [POOR[0]]


@pytest.mark.parametrize("who", ["reserve", "receiver", "ship"])
def test_the_fuel_top_ups_do_not_take_the_sell_off(game, traded, switched, monkeypatch, who):  # noqa: F811
    """板寄せの後の燃料の買い足し（発電所の備え FM-63・管財人の発電所 FM-103・船 SH-08）は、売れ残り
    を安い順に買う。国の荷は、値引きの指値でなく島の今の値段で並ぶので、それより安い作り手の荷が先に
    売れ、だれがいくらで買うかは値引きの無い時と同じ。"""
    switched(True)
    monkeypatch.setitem(game.config.get("power"), "fuel_pays_ask", True)
    if who == "ship":
        world = copy.deepcopy(traded[0])
        island, buyer = _dry(game, world)
        island.economy.prices[GOOD] = PRICE
        to_market(island).pop(GOOD, None)
    else:
        island = _island(game)
        buyer = add(island, "thermal_power_plant", 6, 5, recipe="fuel")
        buyer.workers, buyer.operating_rate = 550, 10_000
        buyer.economy.update(target=10_000, wanted=550, engineers=50, wage=0)
        if who == "receiver":
            buyer.economy[SEIZED] = {"run": True}
        ledger.create(island, ledger.GOV, ledger.TREASURY, ledger.CB, 10**12, "test")
        ledger.pay(island, ledger.GOV, facility_entity(buyer.id), 10**9, "test")
    maker = add(island, "refinery", 7, 5, stock={GOOD: Q // 10})
    seller = Party(FACILITY, facility_entity(maker.id), Payer(ledger.GOV), facility=maker)
    _glut(game, island)
    seen = {}
    for enabled in (True, False):
        here = copy.deepcopy(island)
        ctx, books = _open(game, here)
        here.trades.clear()
        own = replace(seller, facility=next(f for f in here.facilities if f.id == maker.id))
        cuts = [row for row in books[GOOD].sells if row[1].clearance]
        assert [(p.kind, o.limit) for o, p in cuts] == [(STORE, 900)]
        shop = [row for row in books[GOOD].sells if not row[1].clearance]
        books[GOOD].sells[:] = [
            *shop,
            (Order(Q // 10, PRICE - 50), own),
            *(cuts if enabled else []),
        ]
        here.scratch[CLEARING] = ((ledger.GOV, None), Routes(here, game.defs))
        here.scratch["freight_household"] = 0
        results = {GOOD: auction.clear([], [o for o, _ in books[GOOD].sells], PRICE)}
        Market()._fuel_reserves_after_clearing(here, ctx, books, results, {}, {}, {})
        trades = [(t.seller, t.buyer, t.quantity, t.amount) for t in here.trades]
        seen[enabled] = trades, [order for order, _ in books[GOOD].buys]
    assert seen[True] == seen[False]
    assert {t[0] for t in trades} == {facility_entity(maker.id), ledger.GOV}
    assert {t[1] for t in trades} == {facility_entity(buyer.id)}


def test_the_export_contracts_do_not_take_the_sell_off(game, switched):  # noqa: F811
    """輸出の契約で売る分の政府の買い（W-309）も、売れ残りを安い順に買う。国の荷は値引きの指値では
    並ばないので、作り手のふだんの荷が先に売れ、払う値段も値引きの無い時と同じ。"""
    seen = {}
    gov = Party(STORE, ledger.GOV, Payer(ledger.GOV, traders.CONTRACT_SUPPLY))
    maker = (Order(150 * Q, 950), Party(FACILITY, "fac:9", Payer("fac:9")))
    for enabled in (True, False):
        switched(True)
        island = _island(game)
        _glut(game, island)
        switched(enabled)
        seen[enabled] = rounds = []
        buys = (USUAL, (60, 1100, gov, CONTRACT_PRIORITY))
        shop, cut = _turn(game, island, buys, [maker], rounds)
        assert shop == (1000, PRICE, 10)
        assert (cut and cut[1:]) == ((900, 0) if enabled else None)
    assert seen[True] == seen[False]
    assert seen[True][1] == ({FACILITY, STORE}, PRICE, 60)


def test_a_household_never_pays_more_than_it_set_aside_over_the_rounds(
    game,  # noqa: F811
    switched,
):
    """段ごとの注文が 1 つの取り置きを分け合う家計は、ふだんの板寄せ・作り手の値引き・国の荷の
    値引きの 3 回で買っても、取り置きより多く払わない。"""
    switched(True)
    island = _island(game)
    _glut(game, island)
    ctx, books = _open(game, island)
    tiers = [(10 * Q, 1200), (10 * Q, 990), (10 * Q, 950)]
    head = Party(HOUSEHOLD, "hh:0", Payer("hh:0"))
    head.reserved = curve_cost(tiers, 0, 0)
    book, market, paid = books[GOOD], Market(), []
    book.buys.extend(
        (Order(qty, limit), head if n == 0 else replace(head, reserved=0, pool=head))
        for n, (qty, limit) in enumerate(tiers)
    )
    book.sells.extend(_maker(40, 1150, 5, 980))

    def settle(island, ctx, good, book, result, *_):
        cost = sum(money_of(result.price, qty) for qty in result.bought)
        paid.append(cost)
        head.reserved -= cost
        return {}

    market._settle = settle  # type: ignore[method-assign]
    results = {}
    market._clear(island, ctx, GOOD, books, {}, {}, results, {})
    assert len(paid) == 3 and all(cost > 0 for cost in paid)
    assert head.reserved >= 0
    assert 15 * Q < sum(results[GOOD].bought) <= 30 * Q


@pytest.mark.parametrize(
    ("want", "shop", "cut"), [(300, 700, (300, 900)), (700, 300, None), (1000, None, None)]
)
def test_what_the_standing_buy_takes_is_not_sold_off(
    game,  # noqa: F811
    switched,
    want,
    shop,
    cut,
):
    """国の倉庫の決まった買いは、市場に出した契約の荷から先に取る。値引きで出すのは、残った売りの
    うち線を超えた分だけで、線の内に収まれば出さない（値下げも始めない。ネオンの見直し #10249）。"""
    switched(True)
    island = _island(game)
    _glut(game, island)
    assert to_market(island)[GOOD] == 1000 * Q
    assert trade.market_book(island)[GOOD]["line"] == 400 * Q
    payload = {"good": GOOD, "kind": "buy", "quantity": want, "limit": PRICE}
    ctx = context(game, WorldState(seed=1, turn=0, islands={island.id: island}), "market")
    standing.execute(island, payload, ctx)
    _, books = _open(game, island)
    sells = {p.clearance: (o.quantity // Q, o.limit) for o, p in books[GOOD].sells}
    assert sells.get(False) == (None if shop is None else (shop, PRICE))
    assert sells.get(True) == cut
    assert ("start" in trade.market_book(island)[GOOD]) == (cut is not None)
    assert not books[GOOD].buys


@pytest.mark.parametrize("way", ["standing", "used"])
def test_the_record_goes_when_the_goods_run_out(game, switched, way):  # noqa: F811
    """契約の荷が、国の決まった買いに全部充てられるか、工事などに使われて倉庫から無くなったら、その
    ターンのうちに控えも消す。後から入った、引き取った在庫だけには効かない（ネオンの見直し
    #10254 の確かめ）。"""
    switched(True)
    island = _island(game)
    _glut(game, island)
    assert trade.market_book(island)[GOOD]["line"] == 400 * Q
    if way == "standing":
        payload = {"good": GOOD, "kind": "buy", "quantity": 1000, "limit": PRICE}
        ctx = context(game, WorldState(seed=1, turn=0, islands={island.id: island}), "market")
        standing.execute(island, payload, ctx)
    else:
        stock.take(island.warehouse, GOOD, stock.total(island.warehouse, GOOD))
    assert _turn(game, island) == (None, None)
    assert to_market(island) == {} and trade.market_book(island) == {}
    assert trade.MARKET_BOOK not in island.ext[trade.KEY]
    standing.settings(island).clear()
    _land(game, island, 1000, cost=None)
    for _ in range(game.config.get("market.clearance_turns") + 2):
        shop, cut = _turn(game, island)
        assert shop[1] == PRICE and cut is None
    assert trade.market_book(island) == {}


@pytest.mark.parametrize("case", ["off", "ratio", "planned", "cap", "floor", "unknown"])
def test_nothing_is_sold_off_when_the_rule_does_not_apply(
    game,  # noqa: F811
    switched,
    monkeypatch,
    case,
):
    """切のとき・値引きを止めたとき・計画経済の島・値段の上限か下限のある財・仕入れ値の分からない
    荷だけのときは、売れ残っても島の今の値段で出すだけ。"""
    switched(case != "off")
    if case == "ratio":
        monkeypatch.setitem(game.config.get("market"), "clearance_ratio", 0)
    island = _island(
        game, {"planned": "planned", "cap": "mixed", "floor": "mixed"}.get(case, "market")
    )
    if case == "cap":
        island.policy.price_cap[GOOD] = PRICE * 2
    if case == "floor":
        island.policy.price_floor[GOOD] = PRICE // 2
    for _ in range(10):
        # 切のときは、貿易の段が仕入れ値を渡さない（_landed_cost）
        _land(game, island, 300, cost=None if case in ("off", "unknown") else COST)
        shop, cut = _turn(game, island)
        assert shop[1:] == (PRICE, 100) and cut is None


def test_switching_off_ends_the_sell_off_at_once(game, switched):  # noqa: F811
    switched(True)
    island = _island(game)
    _glut(game, island)
    assert _turn(game, island)[1] is not None
    switched(False)
    assert _turn(game, island)[1] is None
    assert set(trade.market_book(island)[GOOD]) == {"cost", "expected"}


@pytest.mark.parametrize("rises", [True, False])
def test_the_line_rises_only_with_the_sales(game, switched, monkeypatch, rises):  # noqa: F811
    """線は、数え始めたときのまま見て、売れ行きが落ちても下げない（在庫が全部値引きに回らない
    ように）。clearance_line_rises が入なら、売れ行きが戻った分だけ上げる（MK-58 に同じ）。"""
    switched(True)
    monkeypatch.setitem(game.config.get("market"), "clearance_line_rises", rises)
    island = _island(game)
    _glut(game, island)
    entry = trade.market_book(island)[GOOD]
    assert entry["line"] == 400 * Q
    _turn(game, island, buys=((20, 1200),))
    assert entry["expected"] == 60 * Q and entry["line"] == 400 * Q
    _turn(game, island, buys=((200, 1200),))
    assert entry["expected"] == 130 * Q and entry["line"] == (520 if rises else 400) * Q


def test_the_cost_is_the_average_of_what_is_left_and_what_arrived(game, switched):  # noqa: F811
    """払った額の分からない物（閉じた施設の在庫、もらった物）は、着いたときの島の値段で数える。"""
    switched(True)
    island = _island(game)
    _land(game, island, 100, cost=600)
    _land(game, island, 300, cost=800)
    assert trade.market_book(island)[GOOD]["cost"] == 750
    _land(game, island, 400, cost=None)
    assert trade.market_book(island)[GOOD]["cost"] == (750 + PRICE) // 2
    other = _island(game)
    _land(game, other, 100, cost=None)  # 引き取った在庫だけなら控えない
    assert trade.market_book(other) == {}
    _land(game, other, 100, cost=600)
    assert trade.market_book(other)[GOOD]["cost"] == (PRICE + 600) // 2


@pytest.mark.parametrize(("enabled", "paid"), [(False, False), (True, False), (True, True)])
def test_the_unsold_contract_goods_hold_the_quote_down(
    game,  # noqa: F811
    switched,
    enabled,
    paid,
):
    """買い手が 1 人もいないターンの片側だけの気配（W-290）は、ほかの売り手の高い値札へ向けて値段を
    上げる。入なら、島の今の値段で売れ残っている契約の荷も数え、上げない。契約の荷の無い財（閉じた
    施設から引き取った在庫だけ）は、入でも切と同じ（二国間の契約の無い世界の計算を変えない）。"""
    switched(enabled)
    island = _island(game)
    _land(game, island, 1000, cost=COST if paid else None)
    ctx, books = _open(game, island)
    maker = Party(FACILITY, "fac:9", Payer("fac:9"))
    books[GOOD].sells.append((Order(100 * Q, PRICE * 2), maker))
    result = auction.Result(PRICE, 0, 0, 1100 * Q, 1, 10**12, [], [0, 0])
    quote, _ = Market._one_sided_quote(island, ctx, GOOD, books[GOOD], result, 0)
    _, high = auction.band(PRICE, to_basis(game.config.get("market.band")))
    assert quote == (PRICE if paid else high)


def _run(
    game,  # noqa: F811
    world,
    monkeypatch,
    delivery=contracts.MARKET,
    good="steel",
    turns=10,
    times=2,
):
    """島 2 が、欲しい量（25 以上とみる）の times 倍を、島の値段の 6 割の契約で毎ターン買う。"""
    _no_warehouse_sales(monkeypatch)
    world = copy.deepcopy(world)
    seller, buyer = world.islands[1], world.islands[2]
    to_market(buyer).pop(good, None)  # 前からある売り物（閉じた施設から引き取った在庫）は除く
    stock.add(seller.warehouse, good, 10**6 * Q, world.turn, game.defs.goods)
    price = buyer.economy.prices[good] * 6 // 10
    wanted = next((m.demand for m in buyer.markets if m.good == good), 0)
    payload = {
        "partner": seller.id,
        "side": "buy",
        "good": good,
        "quantity": times * max(25, wanted // Q),
        "price": price,
        "currency": buyer.id,
        "turns": turns,
        "delivery": delivery,
    }
    assert contracts.propose(world, buyer, payload, world.turn) is None
    c = contracts.contracts(world)[-1]
    assert contracts.accept(world, seller, c, world.turn) is None
    rows = []

    def keep(w):
        here = w.islands[2]
        moving = trade.world_state(w)["shipments"]
        ships = [s for s in moving if s["kind"] == "contract" and s["ref"] == c["id"]]
        rows.append(
            SimpleNamespace(
                costs=[s.get("cost") for s in ships],
                sizes=[sum(q for _, q in s["batches"]) for s in ships],
                left=to_market(here).get(good, 0),
                book=copy.deepcopy(trade.market_book(here).get(good)),
                price=here.economy.prices[good],
                cut=here.stats.get(f"clearance.sold.{good}", 0),
            )
        )

    run_world(game, world, turns, keep)
    return rows, price


def test_the_trade_stage_hands_over_what_the_state_paid(
    game,  # noqa: F811
    traded,  # noqa: F811
    switched,
    monkeypatch,
):
    """荷には、代金と買い手の払った運賃を書いて運び、着いたら 1 単位の仕入れ値として控える。切なら
    何も書かない。"""
    switched(True)
    rows, price = _run(game, traded[0], monkeypatch)
    costs = [(c, q) for r in rows for c, q in zip(r.costs, r.sizes, strict=True)]
    assert costs and all(c is not None for c, _ in costs)
    assert all(price <= unit_price(c, q) <= price * 2 for c, q in costs)
    arrived = [r for r in rows if r.book is not None]
    assert arrived and all(price <= r.book["cost"] <= price * 2 for r in arrived)
    switched(False)
    rows, _ = _run(game, traded[0], monkeypatch)
    assert all(c is None for r in rows for c in r.costs)
    assert all(r.book is None for r in rows) and any(r.left for r in rows)


def test_goods_kept_in_the_warehouse_are_not_counted(
    game,  # noqa: F811
    traded,  # noqa: F811
    switched,
    monkeypatch,
):
    switched(True)
    rows, _ = _run(game, traded[0], monkeypatch, delivery=contracts.WAREHOUSE)
    assert all(r.book is None and r.left == 0 for r in rows)


@pytest.mark.parametrize(
    ("good", "sells"), [("consumer_goods", True), ("building_materials", False)]
)
def test_a_whole_run_sells_off_the_excess_only_at_home(
    game,  # noqa: F811
    traded,  # noqa: F811
    switched,
    monkeypatch,
    good,
    sells,
):
    """ターンを通して回す: 入なら、持ちすぎの分が、島の値段では買えなかった島の人に値引きで売れる
    （消費財）。安ければ買うのがおもに海外の商人の財（建材）は、値引きで売りに出しても、島の外へ売る
    人は 1 つも買えない。

    荷は 4 倍ずつ: 値札の近い売り手で分け合う（MK-68）と荷も毎ターン売れるので、2 倍では 10 ターンの
    うちに持ちすぎの線を超えない。"""
    settle, taken = Market._settle, []  # 契約の荷の値引きの回で買われた量（島の外へ売る人か, 量）

    def watched(self, island, ctx, name, book, result, *rest):
        if name == good and any(p.clearance and p.kind == STORE for _, p in book.sells):
            for (_, party), got in zip(book.buys, result.bought, strict=True):
                taken.append((buys_for_abroad(ctx.config, party), got))
        return settle(self, island, ctx, name, book, result, *rest)

    monkeypatch.setattr(Market, "_settle", watched)
    switched(True)
    rows, _ = _run(game, traded[0], monkeypatch, good=good, turns=10, times=4)
    switched(False)
    plain, _ = _run(game, traded[0], monkeypatch, good=good, turns=10, times=4)
    sold, usual = (sum(r.cut for r in seen) for seen in (rows, plain))
    if sells:
        # 初めて値引きで売れた月は、2 つの世界の違いがその売りだけなので、売れた分だけ残りが少ない。
        # その後は島の値段の進み方も替わり、残りの大小は揺れる（値引きで売れるのは荷のごく一部）
        first = next(k for k, r in enumerate(rows) if r.cut != plain[k].cut)
        assert sold > usual and rows[first].left < plain[first].left
    else:
        # 島の値段に少し届かない島の人（修理・国の工事）は買うので、切と同じになるとは限らない
        assert rows[-1].book["turns"] >= game.config.get("market.clearance_turns")
    assert not any(got for abroad, got in taken if abroad)


def test_what_was_paid_is_none_for_gifts_and_perishables(game, traded, switched):  # noqa: F811
    switched(True)
    world = copy.deepcopy(traded[0])
    c = _contract(world, world.islands[1], world.islands[2], "steel", 1, 5)
    round_ = SimpleNamespace(config=game.config, defs=game.defs, world=world)
    paid = trade_stage._Round._landed_cost
    buyer = world.islands[2]
    assert paid(round_, buyer, "steel", 2 * Q, c["id"], 30) == c["price"] * 2 + 30
    assert paid(round_, buyer, "meat", 2 * Q, c["id"], 30) is None
    c["price"] = 0  # 物の援助
    assert paid(round_, buyer, "steel", 2 * Q, c["id"], 30) is None
