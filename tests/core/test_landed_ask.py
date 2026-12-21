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
from hakoniwa_core.economy import GENERAL, freight, funds, household, retail
from hakoniwa_core.market import auction
from hakoniwa_core.modules.market import (
    CLEARING,
    FOOD_HELD_BACK,
    IMPORTED,
    STORE,
    Book,
    Market,
    Party,
    food_held_back,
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


@pytest.fixture
def switched(game, monkeypatch):  # noqa: F811
    def switch(enabled):
        monkeypatch.setitem(game.config.get("market"), "landed_ask_by_demand", enabled)

    return switch


def _band(game):
    return auction.band(PRICE, to_basis(game.config.get("market.band")))


def _ask(game, bids, held_back=0, on_sale=SALE):
    ctx = SimpleNamespace(config=game.config)
    low, _ = _band(game)
    return landed_ask(bids, on_sale, held_back, PRICE, low, lambda *a: price_update(*a, ctx))


def test_short_supply_raises_the_ask_like_a_sold_out_seller(game):  # noqa: F811
    """足りないときは、売り切れた売り手の希望価格と同じ式で、足りない割合だけ上げる。"""
    low, high = _band(game)
    bids = [(high, SALE - 50, True)]  # 取り分の切り捨てで、買いは売りにほんの少し届かない
    ask = _ask(game, bids, held_back=WANT)
    wanted = SALE - 50 + WANT
    ctx = SimpleNamespace(config=game.config)
    assert ask == price_update(PRICE, SALE, SALE, (wanted - SALE) / wanted, ctx)
    assert PRICE < ask <= high
    assert ask > _ask(game, bids, held_back=SALE // 10) > PRICE  # 足りない割合が大きいほど上がる
    assert _ask(game, [(high, SALE, True)]) == PRICE  # ちょうど足りていれば動かさない


def test_surplus_lowers_the_ask_by_the_surplus_share(game):  # noqa: F811
    """余るときは余る割合だけ下げ、値段を問わない売りの指値（値幅の下端）で止める。"""
    low, high = _band(game)
    assert _ask(game, [(high, SALE * 97 // 100, True)]) == PRICE * 97 // 100
    assert _ask(game, [(high, SALE // 2, True)]) == low
    assert _ask(game, []) == low


def test_the_ask_never_prices_out_buyers_who_can_buy_today(game):  # noqa: F811
    """値段を問わずに売れば買えた買い手が、買えなくなる値段までは上げない。"""
    _, high = _band(game)
    most = (high, SALE - 100 * Q, True)
    # 飢えた家計の安い段は、足りないときも買えるままにする
    assert _ask(game, [most, (930, 100 * Q, True)], held_back=WANT) == 930
    # 売りの量に届かない所の段は、今までも買えないので見ない
    full = (high, SALE, True)
    assert _ask(game, [full, (930, 100 * Q, True)], held_back=WANT) > PRICE
    # 工場や商社は、今の値段以上を付けた分だけ見る（足りない物の値段を安い指値に合わせて下げない）
    assert _ask(game, [most, (1020, 100 * Q, False)], held_back=WANT) == 1020
    assert _ask(game, [most, (930, 100 * Q, False)], held_back=WANT) > 1020
    # 余るときは、安い指値の工場にも売る（腐らせない）
    some = (high, SALE * 98 // 100, True)
    assert _ask(game, [some, (930, 100 * Q, False)]) == 930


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
        got = Market._landed_asks(island, ctx, "grain", book, low, high)
        assert got[0] == ask if stockpile else PRICE < got[0] <= ask


def _clear_cargo(game, regime="market", cap=None):
    """国の倉庫に届いた魚 600 トンを売りに出し、家計が取り分まで（599.95 トン）を値幅の上端で頼んだ
    ターンの板寄せと払い。"""
    good = "fish"
    island = make_island(game)
    island.regime["economy"] = regime
    home(game, island, 5, 6, 6000)
    with_economy(game, island)
    island.economy.prices[good] = PRICE
    if cap is not None:
        island.policy.price_cap[good] = cap
    island.accounts[household(GENERAL)] = 10 * PRICE * SALE // Q
    world = WorldState(seed=1, turn=0, islands={island.id: island})
    stock.add(island.warehouse, good, SALE, world.turn, game.defs.goods)
    send_to_market(island, good, SALE)
    ctx = context(game, world, "market")
    market, books, results = Market(), {}, {}
    market._warehouse_orders(island, ctx, books)
    _, high = _band(game)
    market._household_buy(island, books, good, SALE - 50, high, 0, 0, GENERAL, 8)
    island.scratch[FOOD_HELD_BACK] = {good: WANT}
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


def test_price_controls_and_planned_islands_keep_their_prices(game, switched):  # noqa: F811
    """混合経済の値段の上限は超えない（上限の値段で売れる）。計画経済の島の売り方は変えない。"""
    switched(True)
    low, _ = _band(game)
    capped, _ = _clear_cargo(game, "mixed", cap=PRICE + 10)
    assert (capped.price, capped.volume) == (PRICE + 10, SALE - 50)
    planned, _ = _clear_cargo(game, "planned")
    assert (planned.price, planned.volume) == (low, SALE - 50)


def test_unused_shares_of_other_layers_come_off_the_held_back_amount():
    """ほかの層が頼まずに残した売りの量で埋まる分は、止まった量に数えない。"""
    assert food_held_back({"fish": 100}, {"fish": 900}, {"fish": 950}) == {"fish": 50}
    assert food_held_back({"fish": 100}, {"fish": 900}, {"fish": 1000}) == {"fish": 0}
    # 飢えた層がほかの層の分まで頼むと、注文の合計が残りの量を超える
    assert food_held_back({"fish": 100}, {"fish": 1200}, {"fish": 1000}) == {"fish": 100}


def _household_turn(game, world, economy="market", cargo=True):
    """家計の注文だけを組む。魚は 1 単位しか売りに出ておらず、ほかの食料はたっぷりある。"""
    island = copy.deepcopy(island_of(world, economy))
    for state in island.economy.households.values():
        state[FED] = 1000
        state[HUNGER] = 0.0
    island.scratch.clear()
    island.scratch["freight_household"] = 0
    retail.prepare(island, game.config)
    party = _cargo_party() if cargo else Party(STORE, ledger.GOV, None)
    books = {"fish": Book([], [(auction.Order(Q), party)])}
    offered = {"grain": 10**12, "meat": 10**12, "food": 10**12, "fish": Q}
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


def _contract_meat(game, world, turns):  # noqa: F811
    """市場経済の島から漁港・牧場・商社をなくし、契約の肉が毎ターン、欲しい量の 8 分の 1 だけ届く
    形で回す。ターンごとの肉の値段と、売れた量の合計を返す。"""
    world = copy.deepcopy(world)
    island = island_of(world, "market")
    prices, sold, landed = [], 0, 0
    for _ in range(1 + turns):
        for f in [f for f in island.facilities if f.kind in ("fishing_port", "ranch", "trading")]:
            fac.vacate(island, f)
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
