"""MK-56（W-359）: 船で国の倉庫に届いて売りに出た傷みやすい食料（契約で買った魚・肉など）の売りの
指値を、欲しい量と売りの量で決める切り替え（market.landed_ask_by_demand）。

公開の世界の島 2 の魚（T310〜T330）は、欲しい量が売りの何十倍もあるのに、毎ターン 1 割ずつ 393 から
65.4 まで下がった。家計が売りに出た量の取り分（切り捨て）までしか頼まず、買いの合計が 599.95、売りが
600.0 で、板寄せが余りと見て、値段を問わない売りの下端で約定していた。"""

from __future__ import annotations

import copy
from types import SimpleNamespace

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger, stock
from hakoniwa_core.autoplan import plan_turn, queue_orders
from hakoniwa_core.economy import GENERAL, OWNERS, freight, funds, household, retail
from hakoniwa_core.market import auction
from hakoniwa_core.modules.market import (
    CLEARING,
    FOOD_HELD_BACK,
    IMPORTED,
    STORE,
    Book,
    Market,
    Party,
    landed_ask,
    price_update,
)
from hakoniwa_core.modules.population import FED, HUNGER
from hakoniwa_core.state import WorldState
from hakoniwa_core.trade import send_to_market
from hakoniwa_core.units import QUANTITY_SCALE, to_basis
from tests.core.test_finance import context, island_of
from tests.core.test_finance import game as game  # noqa: F401  （試験の部品を使い回す）
from tests.core.test_finance import warmed as warmed  # noqa: F401
from tests.core.test_rules import home, make_island, with_economy

Q = QUANTITY_SCALE
PRICE = 1000
SALE = 600 * Q  # 売りに出ている量
WANT = 24_000 * Q  # 取り分がなければ家計が頼む量
GRAIN = 60 * Q  # 試しの島の家計が 1 ターンに食べる分より多い穀物


@pytest.fixture
def switched(game, monkeypatch):  # noqa: F811
    def switch(enabled):
        monkeypatch.setitem(game.config.get("market"), "landed_ask_by_demand", enabled)

    return switch


def _band(game):
    return auction.band(PRICE, to_basis(game.config.get("market.band")))


def _ask(game, bids, held_back=0, on_sale=SALE, others=()):
    """届いた荷 on_sale と、ほかの売り手 others（指値, 量）の売りがある板で決めた指値。"""
    ctx = SimpleNamespace(config=game.config)
    low, _ = _band(game)
    sells = [(0, on_sale), *others]
    return landed_ask(bids, sells, held_back, PRICE, low, lambda *a: price_update(*a, ctx))


def test_short_supply_raises_the_ask_like_a_sold_out_seller(game):  # noqa: F811
    """足りないときは、売り切れた売り手の希望価格と同じ式で、足りない割合だけ上げる。"""
    low, high = _band(game)
    bids = [(high, SALE - 50)]  # 取り分の切り捨てで、買いは売りにほんの少し届かない
    ask = _ask(game, bids, held_back=WANT)
    wanted = SALE - 50 + WANT
    ctx = SimpleNamespace(config=game.config)
    assert ask == price_update(PRICE, SALE, SALE, (wanted - SALE) / wanted, ctx)
    assert PRICE < ask <= high
    assert ask > _ask(game, bids, held_back=SALE // 10) > PRICE  # 足りない割合が大きいほど上がる
    assert _ask(game, [(high, SALE)]) == PRICE  # ちょうど足りていれば動かさない


def test_surplus_lowers_the_ask_by_the_surplus_share(game):  # noqa: F811
    """余るときは余る割合だけ下げ、値段を問わない売りの指値（値幅の下端）で止める。"""
    low, high = _band(game)
    assert _ask(game, [(high, SALE * 97 // 100)]) == PRICE * 97 // 100
    assert _ask(game, [(high, SALE // 2)]) == low
    assert _ask(game, []) == low
    # 今の値段ちょうどの値札で売る漁港の分も、今の値段の売りに数える
    assert _ask(game, [(high, 95 * Q)], on_sale=60 * Q, others=[(PRICE, 40 * Q)]) == 950


def test_shares_left_by_other_layers_do_not_hide_the_shortage(game):  # noqa: F811
    """取り分で止まった量は、ほかの層が取り分を使い残していても、欲しい量に全部数える（売り 950 の
    うち 800 が頼まれ、止まった量が 200 なら、欲しい量は 1,000 で 50 足りない）。"""
    _, high = _band(game)
    ctx = SimpleNamespace(config=game.config)
    bids = [(high, 800 * Q)]
    ask = _ask(game, bids, held_back=200 * Q, on_sale=950 * Q)
    assert ask == price_update(PRICE, SALE, SALE, 50 / 1000, ctx) > PRICE
    assert _ask(game, bids, held_back=100 * Q, on_sale=950 * Q) == PRICE * 900 // 950


def test_a_raise_does_not_price_out_buyers_at_the_current_price(game):  # noqa: F811
    """値段を問わずに売れば今の値段で買えた買い手が、値上げで買えなくなる所までは上げない。"""
    _, high = _band(game)
    most = (high, SALE - 100 * Q)
    assert _ask(game, [most, (1020, 100 * Q)], held_back=WANT) == 1020
    # 売りの量に届かない所の買いは、値段を問わずに売っても買えないので見ない
    assert _ask(game, [(high, SALE), (1020, 100 * Q)], held_back=WANT) > 1020


def test_a_raise_stops_below_the_price_tags_that_already_meet_the_demand(game):  # noqa: F811
    """今の値段の荷だけでは足りなくても、少し高い値札の漁港の売りを足せば足りるなら、その値札を
    追い越さない（荷だけが売れ残って傷む）。漁港の分を足しても足りなければ、追い越して上げる。"""
    _, high = _band(game)
    ctx = SimpleNamespace(config=game.config)
    bids = [(high, 700 * Q)]
    port = [(1030, 400 * Q), (1050, 600 * Q)]  # 100 トンの荷のほかに、漁港が 2 つの値札で売る
    assert _ask(game, bids, on_sale=100 * Q, others=port[:1]) == price_update(
        PRICE, Q, Q, 600 / 700, ctx
    )
    assert _ask(game, bids, on_sale=100 * Q, others=port) == 1049
    assert _ask(game, bids, 401 * Q, on_sale=100 * Q, others=port) > 1050  # 止まった量も数える
    # 値上げで買い手が抜けて余る値段までも上げない
    bids = [(high, 450 * Q), (1040, 250 * Q)]
    assert _ask(game, bids, on_sale=100 * Q, others=port[:1]) == 1040


def test_a_raise_keeps_buyers_whom_the_other_sellers_can_serve(game):  # noqa: F811
    """荷だけなら高い指値の買いで売り切れても、ほかの売り手の分も合わせれば買える買い手の指値までで
    止める。"""
    _, high = _band(game)
    bids = [(high, 500 * Q), (1040, 100 * Q)]
    ports = [(1020, 500 * Q)]
    assert _ask(game, bids, WANT, on_sale=100 * Q, others=ports) == 1040
    assert _ask(game, bids, WANT, on_sale=100 * Q) > 1040  # 荷だけなら、どのみち買えない


def test_low_bids_do_not_pull_the_price_down_while_food_is_short(game):  # noqa: F811
    """足りないときは、今の値段に届かない指値（食費の足りない飢えた層の安い段、安い指値の工場）に
    合わせて値段を下げない。余るときは、腐らせないように安い指値にも売る。"""
    _, high = _band(game)
    most = (high, SALE - 100 * Q)
    assert _ask(game, [most, (930, 100 * Q)], held_back=WANT) == _ask(game, [most], held_back=WANT)
    assert _ask(game, [most, (930, 100 * Q)], held_back=WANT) > PRICE
    assert _ask(game, [(high, SALE * 98 // 100), (930, 100 * Q)]) == 930


def _cargo_party():
    return Party(STORE, ledger.GOV, None, layer=IMPORTED)


def test_stock_building_by_the_state_is_not_wanted_food(game, switched):  # noqa: F811
    """国の備蓄の買い足しは、市場の記録の需要と同じく、欲しい量に数えない。"""
    switched(True)
    low, high = _band(game)
    island = make_island(game)
    island.regime["economy"] = "market"
    with_economy(game, island)
    island.economy.prices["grain"] = PRICE
    ctx = context(game, WorldState(seed=1, turn=0, islands={1: island}), "market")
    cargo = (auction.Order(SALE), _cargo_party())
    refill = auction.Order(SALE * 2, high)
    for stockpile, ask in ((True, low), (False, high)):
        buyer = Party(STORE, ledger.GOV, None, stockpile=stockpile)
        book = Book([(refill, buyer)], [cargo])
        got = Market._landed_asks(island, ctx, "grain", book, low, high)[0].limit
        assert got == ask if stockpile else PRICE < got <= ask


def _clear_cargo(game, regime="market", cap=None, poor=0, port=0, held_back=WANT):
    """国の倉庫に届いた魚 600 トンを売りに出し、家計が取り分まで（599.95 トン）を値幅の上端で頼んだ
    ターンの板寄せと払い。poor は、ほかの層が今の値段の 0.93 倍の指値で頼む量、port は、ほかの倉庫の
    売りが今の値段の 1.03 倍の値札で出る量（家計は、その取り分の半分も頼む）。"""
    good = "fish"
    island = make_island(game)
    island.regime["economy"] = regime
    home(game, island, 5, 6, 6000)
    with_economy(game, island)
    island.economy.prices[good] = PRICE
    if cap is not None:
        island.policy.price_cap[good] = cap
    for layer in (GENERAL, OWNERS):
        island.accounts[household(layer)] = 10 * PRICE * SALE // Q
    world = WorldState(seed=1, turn=0, islands={island.id: island})
    stock.add(island.warehouse, good, SALE + port, world.turn, game.defs.goods)
    send_to_market(island, good, SALE)
    ctx = context(game, world, "market")
    market, books, results = Market(), {}, {}
    if port:
        order = {"good": good, "side": "sell", "quantity": port, "limit": PRICE * 103 // 100}
        island.economy.ext["warehouse_orders"] = [order]
    market._warehouse_orders(island, ctx, books)
    _, high = _band(game)
    market._household_buy(island, books, good, SALE - 50 + port // 2, high, 0, 0, GENERAL, 8)
    if poor:
        market._household_buy(island, books, good, poor, PRICE * 93 // 100, 0, 0, OWNERS, 8)
    island.scratch[FOOD_HELD_BACK] = {good: held_back}
    island.scratch[CLEARING] = (
        market._transport_entity(island, ctx),
        freight.Routes(island, game.defs),
    )
    before = ledger.money(island, ledger.GOV)
    market._clear(island, ctx, good, books, {}, {GENERAL: 6000}, results, {})
    for _, buyer in books[good].buys:
        funds.release(island, buyer.payer, buyer.reserved)
    return results[good], ledger.money(island, ledger.GOV) - before


@pytest.mark.parametrize("enabled", [False, True])
def test_landed_fish_follows_the_wanted_amount(game, switched, enabled):  # noqa: F811
    """切なら 1 割安く、入なら足りない分だけ高く約定する。家計の買えた量は同じ。"""
    switched(enabled)
    low, high = _band(game)
    result, income = _clear_cargo(game)
    assert result.volume == SALE - 50
    assert result.price == low if not enabled else PRICE < result.price <= high
    assert income == result.price * (SALE - 50) // Q


def test_a_tiny_cheap_bid_does_not_drag_short_fish_down(game, switched):  # noqa: F811
    """切り捨ての隙間（0.05 トン）に、食費の足りない層の安い小さな注文が入っても、足りない魚の値段は
    下がらない。"""
    switched(True)
    _, high = _band(game)
    result, _ = _clear_cargo(game, poor=40)
    assert PRICE < result.price <= high and result.volume == SALE - 50


def test_landed_fish_is_not_left_unsold_behind_dearer_sellers(game, switched):  # noqa: F811
    """同じ島の少し高い値札の売りで足りているときは、荷がその値札より先に売り切れ、値段はその値札に
    なる。"""
    switched(True)
    result, _ = _clear_cargo(game, port=2 * SALE, held_back=0)
    assert result.price == PRICE * 103 // 100
    assert result.sold[0] == SALE and result.sold[1] == result.volume - SALE > 0


def test_price_controls_and_planned_islands_keep_their_prices(game, switched):  # noqa: F811
    """混合経済の値段の上限は超えない（上限の値段で売れる）。計画経済の島の売り方は変えない。"""
    switched(True)
    low, _ = _band(game)
    capped, _ = _clear_cargo(game, "mixed", cap=PRICE + 10)
    assert (capped.price, capped.volume) == (PRICE + 10, SALE - 50)
    planned, _ = _clear_cargo(game, "planned")
    assert (planned.price, planned.volume) == (low, SALE - 50)


def _household_turn(game, world, economy="market", cargo=True, fish=Q, keep=1, meat=10**12):
    """家計の注文だけを組む。魚は fish しか売りに出ておらず、ほかの食料はたっぷりある（肉は島の
    牧場が meat だけ売る）。一般の層の預金は keep の割合だけ残す。"""
    island = copy.deepcopy(island_of(world, economy))
    for state in island.economy.households.values():
        state[FED] = 1000
        state[HUNGER] = 0.0
    deposits = ledger.money(island, household(GENERAL))
    ledger.pay(island, household(GENERAL), ledger.GOV, int(deposits * (1 - keep)), "grant")
    island.scratch.clear()
    island.scratch["freight_household"] = 0
    retail.prepare(island, game.config)
    party = _cargo_party() if cargo else Party(STORE, ledger.GOV, None)
    books = {"fish": Book([], [(auction.Order(fish), party)])}
    offered = {"grain": 10**12, "meat": meat, "food": 10**12, "fish": fish}
    Market()._household_orders(island, context(game, world, "market"), books, 0, offered)
    placed = {g: sorted((o.quantity, o.limit) for o, _ in b.buys) for g, b in books.items()}
    return placed, island.scratch.get(FOOD_HELD_BACK)


def test_households_tell_how_much_landed_food_they_were_held_back_from(
    game,  # noqa: F811
    warmed,  # noqa: F811
    switched,
):
    """入なら、取り分で止まって頼まなかった量を残す。注文そのものは切と同じ。"""
    switched(False)
    base, held = _household_turn(game, warmed)
    assert held is None
    switched(True)
    placed, held = _household_turn(game, warmed)
    assert placed == base
    assert set(held) == {"fish"} and held["fish"] > Q  # ほかの食料はたっぷりあるので数えない
    # 船で届いた物でない売り（国の倉庫の命令の売りなど）と計画経済の島では数えない
    assert _household_turn(game, warmed, cargo=False)[1] is None
    assert _household_turn(game, warmed, "planned")[1] is None


def test_held_back_food_is_counted_in_full(game, warmed, switched):  # noqa: F811
    """取り分で止まった量 ＝ たっぷり売りに出ていたら頼んだ量 − 今の注文。お金のない層が取り分を
    使い残していても、その分は引かない。"""
    switched(True)
    # 頼んだ量は、売りの量のほぼ全部 → はっきり少ない（一般の層の取り分が残る。割合は回した世界の
    # 物価と層の大きさで 6〜8 割に動くので、使い残しが 1 割より多いことだけを見る）
    for keep, low, high in ((1, 0.97, 1), (0.01, 0.4, 0.9)):
        plenty, none = _household_turn(game, warmed, fish=10**12, keep=keep)
        placed, held = _household_turn(game, warmed, fish=4 * Q, keep=keep)
        ordered = sum(q for q, _ in placed["fish"])
        assert 4 * Q * low <= ordered <= 4 * Q * high
        assert none is None and held == {"fish": sum(q for q, _ in plenty["fish"]) - ordered}


def test_counting_every_food_for_the_shortage_signal_keeps_the_landed_count(
    game,  # noqa: F811
    warmed,  # noqa: F811
    switched,
    monkeypatch,
):
    """取り分で止まった好みの食料を買えなかった量に数える切り替え（MK-54、market.food_unmet_signal）と
    重ねても、船で届いた分の指値に使う量は変わらず、島の売りだけの食料（足りない肉）は入らない。"""
    switched(True)
    alone = _household_turn(game, warmed, meat=Q)
    assert set(alone[1]) == {"fish"}
    monkeypatch.setitem(game.config.get("market"), "food_unmet_signal", True)
    assert _household_turn(game, warmed, meat=Q) == alone


def _contract_meat(game, world, turns):  # noqa: F811
    """市場経済の島から漁港・牧場・商社をなくし、契約の肉が毎ターン、欲しい量の 8 分の 1 だけ届く
    形で回す（飢えないように、穀物はたっぷり届ける）。ターンごとの肉の値段と、売れた量の合計を返す。"""
    world = copy.deepcopy(world)
    island = island_of(world, "market")
    prices, sold, landed = [], 0, 0
    for _ in range(1 + turns):
        for f in [f for f in island.facilities if f.kind in ("fishing_port", "ranch", "trading")]:
            fac.vacate(island, f)
        stock.add(island.warehouse, "grain", GRAIN, world.turn, game.defs.goods)
        send_to_market(island, "grain", GRAIN)
        if landed:
            stock.add(island.warehouse, "meat", landed, world.turn, game.defs.goods)
            send_to_market(island, "meat", landed)
        for i in world.islands.values():
            queue_orders(i, plan_turn(i, game.defs, game.config, world.turn + 1))
        game.engine.run_turn(world)
        record = next(m for m in island.markets if m.good == "meat")
        if landed:
            prices.append(record.price)
            sold += record.volume
        else:  # 初めのターンは肉が売りに出ず、欲しい量だけが記録に残る
            assert record.supply == 0
            landed = record.demand // 8
    return prices, sold


def test_contract_meat_stops_getting_cheaper_while_it_is_short(game, warmed, switched):  # noqa: F811
    """ターンを通して回す: 欲しい量の 8 分の 1 しか届かない契約の肉は、切なら 1 割ずつ下がり、入なら
    上がる。売れる量はほぼ同じ。"""
    turns = 4
    switched(False)
    falling, sold = _contract_meat(game, warmed, turns)
    switched(True)
    rising, sold_on = _contract_meat(game, warmed, turns)
    assert falling == sorted(falling, reverse=True) and falling[-1] < falling[0] * 0.8
    assert rising == sorted(rising) and rising[-1] > rising[0] * 1.1
    assert sold_on >= sold * 0.99
