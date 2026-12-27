"""前注文の値段と造船所の採算（FX-117、W-389。trade.order_price、2026-12-28 から既定で入）: 作り終
えていない注文のある造船所は、輸送船を、島の値段と頼まれた値段の高いほうで見て、材料を買うかや賃金・借入・直しを
決める。注文の値段は、造る費用に 1 割を足した見積もりより安くしない（海運業の払う上限 FX-110 が天
井）。海運業は、期日に届けられなかったばかりの造船所と、材料の当てのない造船所には頼まず、市場で買
う。
"""

from __future__ import annotations

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core import stock
from hakoniwa_core.economy import (
    OWNERS,
    SEIZED,
    arrears,
    banks,
    equipment,
    facility_entity,
    household,
    payer_of,
    producer_services,
    receivership,
)
from hakoniwa_core.economy import companies as co
from hakoniwa_core.economy import freight as freight_rates
from hakoniwa_core.economy.prices import initial_prices, variable_profit
from hakoniwa_core.game import load_game
from hakoniwa_core.modules.banking import Banking
from hakoniwa_core.modules.companies import FirmsFunds
from hakoniwa_core.modules.firms import ABROAD, EntryExit, average_prices
from hakoniwa_core.modules.market import BIDS, Book, Market
from hakoniwa_core.modules.production import Production, _Buyer, _Run
from hakoniwa_core.state import OWNER_PRIVATE
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.trade import orders
from hakoniwa_core.units import QUANTITY_SCALE, round_money
from tests.core.test_balance_round4 import _ctx_of
from tests.core.test_balance_round7b import join
from tests.core.test_finance import context
from tests.core.test_ship_orders import _set_money, _setup
from tests.core.test_trade import run


@pytest.fixture(scope="module")
def game():
    return load_game()


@pytest.fixture(scope="module")
def base(game):
    """貿易の始まった2島（2ターン回した）。試験ごとに写す。"""
    world = generate_world(7, 2, game.config, game.defs)
    run(game, world, 2)
    return world


def _switch(monkeypatch, game, on):
    monkeypatch.setitem(game.config.raw["trade"]["order_price"], "enabled", on)


def _ordered(game, base):
    """島1の造船所に船を頼み、その後に島の船の値段だけが、頼まれた値段の 10 分の 1 に下がった形に
    する（売れ残りだけが並ぶ市場。W-389）。頼まれた値段は、造る費用の 1.3 倍。"""
    world, island, f, yard = _setup(game, base)
    good = game.config.get("trade.ship_good")
    yard.economy["wage"] = island.economy.average_wage
    yard.economy["target"] = fac.FULL
    assert orders.place(island, game.defs, game.config, f, world.turn + 1) > 0
    (order,) = yard.economy[orders.ORDERS]
    order["price"] = round_money(
        1.3 * orders._cost(island, game.defs, game.config, yard, world.turn + 1)
    )
    island.economy.prices[good] = max(1, order["price"] // 10)
    return world, island, f, yard, order


def _profit(game, island, yard, prices):
    rate = freight_rates.facility_rates(island, game.defs, game.config).get(yard.id, 0)
    return variable_profit(game.defs, game.config, yard, prices, yard.economy["wage"], rate)


# --- 採算を見る値段の表 ----------------------------------------------------------------


def test_default_is_on(game):
    assert game.config.get("trade.order_price.enabled") is True


def test_off_keeps_the_island_prices(game, base, monkeypatch):
    """切なら、注文があっても島の値段の表をそのまま使う（計算は変わらない）。"""
    _switch(monkeypatch, game, False)
    _, island, _, yard, _ = _ordered(game, base)
    prices = island.economy.prices
    assert orders.prices_for(game.defs, game.config, yard, prices) is prices


def test_yard_sees_the_price_of_its_oldest_unfinished_order(game, base, monkeypatch):
    """入なら、作り終えていない一番古い注文の値段と島の値段の、高いほうで見る。ほかの財とほかの施設は
    そのまま。"""
    _switch(monkeypatch, game, True)
    _, island, f, yard, order = _ordered(game, base)
    good = game.config.get("trade.ship_good")
    prices = island.economy.prices

    def seen(facility=yard):
        return orders.prices_for(game.defs, game.config, facility, prices)

    assert seen() == {**prices, good: order["price"]}
    assert prices[good] == order["price"] // 10  # 元の表は変えない
    for other in island.facilities:
        if other.id != yard.id:
            assert seen(other) is prices
    # 作り終えた注文は見ない（残りの代金を待つだけ）。次に作る注文があれば、その値段で見る
    order["built"] = order["qty"]
    assert seen() is prices
    yard.economy[orders.ORDERS].append({**order, "built": 0, "price": order["price"] * 2})
    assert seen()[good] == order["price"] * 2
    # 島の値段のほうが高ければ、島の値段で見る（注文が済めば市場でも売れる）
    prices[good] = order["price"] * 3
    assert seen() is prices
    # 軍艦などに作り方を替えた造船所は、輸送船を作らないので見ない
    prices[good] = 1
    yard.recipe = "frigate"
    assert seen() is prices


# --- 注文の値段 ----------------------------------------------------------------------


def test_quote_adds_a_tenth_up_to_what_shipping_pays(game, monkeypatch):
    """入なら、見積もりは造る費用に 1 割を足した値段。海運業の払う上限（FX-110）は超えない。切なら
    費用のまま。"""
    config, top = game.config, 1_000_000
    _switch(monkeypatch, game, False)
    assert orders.quote(config, 500_000, top) == 500_000
    _switch(monkeypatch, game, True)
    assert orders.quote(config, 500_000, top) == 550_000
    assert orders.quote(config, 950_000, top) == top
    assert orders.quote(config, top, top) == top


@pytest.mark.parametrize("on", [False, True], ids=["off", "on"])
def test_takers_quote_only_where_the_price_is_capped(game, base, monkeypatch, on):
    """見積もりを出すのは、船の値段の上げ止め（FX-110）の働く島だけ。働かない島では費用を見ないので、
    もうけも足さず、注文の値段は島の値段のまま（ネオンの見直し #10017）。"""
    _switch(monkeypatch, game, on)
    world, island, f, yard = _setup(game, base)
    good, turn = game.config.get("trade.ship_good"), world.turn + 1
    cost = orders._cost(island, game.defs, game.config, yard, turn)
    quoted = {yard.id: round_money(cost * 1.1) if on else cost}
    assert orders.takers(island, game.defs, game.config, turn) == ([yard], quoted)
    carrier = game.config.raw["trade"]["foreign_carrier"]
    monkeypatch.setitem(carrier, "caps_ship_price", False)
    assert orders.takers(island, game.defs, game.config, turn) == ([yard], {})
    island.economy.prices[good] = price = cost // 10
    assert orders.place(island, game.defs, game.config, f, turn) > 0
    assert yard.economy[orders.ORDERS][0]["price"] == price


def test_order_is_placed_at_the_quote_unless_the_island_price_is_higher(game, base, monkeypatch):
    """注文の 1 隻の値段は、島の船の値段と見積もりの高いほう。"""
    good = game.config.get("trade.ship_good")
    placed = {}
    for on in (False, True):
        _switch(monkeypatch, game, on)
        for island_price in ("low", "high"):
            world, island, f, yard = _setup(game, base)
            turn = world.turn + 1
            cost = orders._cost(island, game.defs, game.config, yard, turn)
            island.economy.prices[good] = cost // 10 if island_price == "low" else cost * 6 // 5
            assert orders.place(island, game.defs, game.config, f, turn) > 0
            placed[on, island_price] = yard.economy[orders.ORDERS][0]["price"]
    assert placed[False, "low"] == cost
    assert placed[True, "low"] == round_money(cost * 1.1)
    assert placed[False, "high"] == placed[True, "high"] == cost * 6 // 5


# --- 頼む造船所を選ぶ ------------------------------------------------------------------


@pytest.mark.parametrize("on", [False, True], ids=["off", "on"])
def test_shipping_turns_to_the_market_after_a_yard_fails_to_deliver(game, base, monkeypatch, on):
    """期日に届けられずに注文を取り消した造船所には、入なら、trade.order_late_turns ターンの間は頼ま
    ず、市場で買う。切なら、取り消したその月に同じ造船所へまた頼む。"""
    _switch(monkeypatch, game, on)
    world, island, f, yard = _setup(game, base)
    defs, config = game.defs, game.config
    late = config.get("trade.order_late_turns")

    def place(turn):
        orders.run(island, defs, config, turn)
        return orders.place(island, defs, config, f, turn)

    assert place(world.turn + 1) > 0
    failed = yard.economy[orders.ORDERS][0]["due"] + late + 1  # 1 隻も造れないまま期日を過ぎた
    if not on:
        assert place(failed) > 0
        assert orders.LATE not in yard.economy
        return
    assert place(failed) == place(failed + late - 1) == -1  # -1 は「市場で買う」
    assert yard.economy[orders.LATE] == failed
    assert place(failed + late) > 0
    assert orders.LATE not in yard.economy


def test_country_cannot_order_until_a_ship_comes_even_if_the_yard_is_asked_again(
    game, base, monkeypatch
):
    """取り消した後、市場で 1 隻も買えないまま、12 ターン待って同じ造船所へ頼み直しても、船が入るま
    では「船を頼めない国」（SH-24。契約の荷の足りない船を、貸している国に数える）のまま。"""
    _switch(monkeypatch, game, True)
    monkeypatch.setitem(game.config.raw["trade"]["contract_carriage"], "enabled", True)
    world, island, f, yard = _setup(game, base)
    defs, config = game.defs, game.config
    late = config.get("trade.order_late_turns")
    assert orders.place(island, defs, config, f, world.turn + 1) > 0
    failed = yard.economy[orders.ORDERS][0]["due"] + late + 1
    asked = []
    for turn in range(failed, failed + late + 4):
        orders.run(island, defs, config, turn)
        orders.place(island, defs, config, f, turn)
        assert orders.cannot_order(island, config, turn)
        asked.append(orders.on_order(island, f) > 0)
    assert asked == [False] * late + [True] * 4


@pytest.mark.parametrize("on", [False, True], ids=["off", "on"])
def test_ship_is_bid_for_on_the_market_while_the_yard_is_not_asked(game, base, monkeypatch, on):
    """頼まない間は、造船所のない島と同じく、市場に船の買いを出す（ターンを通して回す）。"""
    _switch(monkeypatch, game, on)
    world, island, f, yard = _setup(game, base)
    yard.economy[orders.LATE] = world.turn
    run(game, world, 1)
    assert (f.economy["ships_wanted"] > 0) is on
    assert (orders.ORDERS in yard.economy) is not on


def test_late_yard_with_a_finished_ship_is_asked_again(game, base, monkeypatch):
    """期日に届けられなかった造船所でも、渡せる船が手元にできれば頼む。"""
    _switch(monkeypatch, game, True)
    world, island, _, yard = _setup(game, base)
    good, turn = game.config.get("trade.ship_good"), world.turn + 1
    yard.economy[orders.LATE] = turn

    def asked():
        return orders.takers(island, game.defs, game.config, turn)[0]

    stock.add(yard.stock, good, QUANTITY_SCALE - 1, turn, game.defs.goods)
    assert asked() == []
    stock.add(yard.stock, good, 1, turn, game.defs.goods)
    assert asked() == [yard]


@pytest.mark.parametrize("on", [False, True], ids=["off", "on"])
@pytest.mark.parametrize("capped", [False, True], ids=["official", "capped"])
def test_yard_without_materials_is_not_asked(game, base, monkeypatch, on, capped):
    """入なら、船 1 隻を造る原料のどれかが、手元の分に、造る間（4 ターン）に島の市場で買える分を足し
    ても足りない造船所には頼まない（船の値段の上げ止めの働かない島でも同じ）。切なら見ない。"""
    _switch(monkeypatch, game, on)
    monkeypatch.setitem(game.config.raw["trade"]["foreign_carrier"], "caps_ship_price", capped)
    world, island, _, yard = _setup(game, base)
    good, turn = game.config.get("trade.ship_good"), world.turn + 1
    recipe = fac.recipe_of(game.defs, yard)
    assert recipe["outputs"][good] * 4 == QUANTITY_SCALE
    needs = {g: qty for g, qty in recipe["inputs"].items() if g != game.config.get("power.good")}
    assert set(needs) == {"steel", "machinery"}
    supply = island.economy.finance["supply"]

    def asked():
        return orders.takers(island, game.defs, game.config, turn)[0] == [yard]

    supply |= {g: [0, qty] for g, qty in needs.items()}  # 前のターンに、1 ターンに使う分の売り
    assert asked()
    for g, qty in needs.items():
        supply[g] = [0, qty - 1]  # 4 ターンでは 4 足りない
        assert asked() is not on
        stock.add(yard.stock, g, 4, turn, game.defs.goods)
        assert asked()
        supply[g] = [qty, 0]  # 前のターンには売りがなかった
        assert asked() is not on
        stock.add(yard.stock, g, 4 * qty - 4, turn, game.defs.goods)  # 1 隻分が手元にある
        assert asked()
        stock.take(yard.stock, g, 2 * qty)
        assert asked() is not on
        yard.economy["wip"] = {good: QUANTITY_SCALE // 2}  # 半分まで造ってあれば、残りの分で足りる
        assert asked()
        del yard.economy["wip"], yard.stock[g]
        supply[g] = [0, qty]
    island.economy.finance["supply"] = {}  # 市場の記録がまだない島では見ない
    assert asked()


def test_failed_yard_is_not_counted_as_a_place_to_add_ships(game, base, monkeypatch):
    """契約の荷の船（SH-24）が足りない船を数える先も同じ見方で選ぶ: 海運業が今は頼まない造船所しかな
    い島は、船を増やせる国に数えない。"""
    _switch(monkeypatch, game, True)
    world, island, f, yard = _setup(game, base)
    f.economy.pop("ships_short")
    turn = world.turn + 1
    assert orders.can_add_ships(island, game.defs, game.config, turn)
    yard.economy[orders.LATE] = turn
    assert not orders.can_add_ships(island, game.defs, game.config, turn)


# --- 採算を見る所 ----------------------------------------------------------------------


@pytest.fixture(params=[False, True], ids=["off", "on"])
def seen(request, game, base, monkeypatch):
    """（入か, 世界, 島, 造船所, 注文）。島の値段では赤字、頼まれた値段では黒字になる造船所。"""
    _switch(monkeypatch, game, request.param)
    world, island, _, yard, order = _ordered(game, base)
    good = game.config.get("trade.ship_good")
    prices = island.economy.prices
    assert _profit(game, island, yard, prices) < 0
    assert _profit(game, island, yard, {**prices, good: order["price"]}) > 0
    return request.param, world, island, yard, order


def test_yard_buys_materials_for_the_ordered_ship(game, seen):
    """材料の買いの指値は、入なら今の値段の値幅の上まで出す。切なら、島の船の値段では引き合わないので
    買わない（割高で止まる）。"""
    on, world, island, yard, _ = seen
    ctx = context(game, world)
    books: dict[str, Book] = {}
    Market()._facility_orders(island, ctx, books, {})
    limits = yard.economy[BIDS]["limits"]
    for good in ("steel", "machinery"):
        assert (limits.get(good, 0) > island.economy.prices[good]) is on
    bought = [o for o, party in books.get("steel", Book()).buys if party.facility is yard]
    assert bool(bought) is on
    assert (yard.economy.get("short", {}).get("steel") == "price") is not on


def test_yard_pays_for_power_while_it_builds_the_ordered_ship(game, seen):
    """電気の買いの指値も同じ。"""
    on, world, island, yard, _ = seen
    power = game.config.get("power.good")
    payer = payer_of(game.defs, game.config, yard)
    buyer = _Buyer(facility_entity(yard.id), payer, 1, _Run(yard, {}, fac.FULL, ""))
    price = island.economy.prices[power]
    limit = Production._power_limit(island, context(game, world), buyer, price, power)
    assert (limit >= price) is on


def test_yard_raises_wages_only_as_far_as_the_order_pays(game, seen):
    """人が足りなければ賃金を上げるが、上げるのは採算の合う賃金まで。島の船の値段で見ると上げられない。"""
    on, world, island, yard, _ = seen
    wage = yard.economy["wage"]
    yard.economy["wanted"], yard.workers = 1000, 100
    raised = game.engine.formulas["wage_update"](island, yard, context(game, world))
    assert (raised > wage) is on


def test_banks_owners_and_receivers_keep_a_yard_with_a_paying_order(game, seen):
    """銀行の審査（できたばかりの施設は値段から見込む）・持ち主の出資・管財人の運転資金も同じ。"""
    on, world, island, yard, _ = seen
    ctx = context(game, world)
    _set_money(island, facility_entity(yard.id), 10**9)
    yard.economy["entered"] = world.turn
    bank = banks.bank_list(island)[0]
    assert Banking._creditworthy(island, ctx, yard, 10**6, [(500, bank)]) is on
    assert Banking._viable(island, ctx, yard) is on
    yard.economy[SEIZED] = {}
    assert receivership.viable(island, ctx, yard) is on


def test_yard_with_a_paying_order_does_not_leave_for_losses(game, seen):
    """撤退の見込み: 島の船の値段で見た赤字が続くと閉めるが、頼まれた値段で採算が合えば続ける。"""
    on, world, island, yard, _ = seen
    yard.operating_rate = fac.FULL
    yard.economy["loss_streak"] = game.config.get("firms.exit_loss_turns")
    assert EntryExit._exit_signal(island, context(game, world), yard, 0) is not on
    assert (yard.economy["loss_streak"] == 0) is on


def test_worn_yard_is_repaired_when_the_order_pays(game, seen):
    """設備の直しと保守も、頼まれた値段で採算を見る。"""
    on, world, island, yard, _ = seen
    have = equipment.holdings(game.defs, yard)
    equipment._store(game.defs, yard, {g: q // 2 for g, q in have.items()})
    assert equipment.needs_repair(game.defs, game.config, yard)
    ctx = context(game, world)
    assert (yard.id in {f.id for f, _, _ in Market._repairs(island, ctx)}) is on
    # 保守に払える値段は、設備の値打ちを、稼ぎで賄える割合まで割り引いて決める（採算が合えば
    # 割り引かない）
    prices = average_prices(island, game.config.get("firms.price_turns"))
    start = initial_prices(game.defs, game.config)
    whole = producer_services.upkeep_steps(game.defs, game.config, yard, start, prices)
    asked = [r[2:] for r in Market._upkeep_requests(island, ctx, 1) if r[1] is yard]
    assert (asked == whole) is on


def test_firms_support_a_yard_with_a_paying_order(game, seen, monkeypatch):
    """企業の中では、兄弟の施設の手元の余りを回す先になり、立て直しで閉める施設に選ばれない。"""
    on, world, island, yard, _ = seen
    ctx = context(game, world)
    mill = next(
        f
        for f in island.facilities
        if f.built
        and f.owner == OWNER_PRIVATE
        and co.eligible(game.defs, game.config, f)
        and f.id != yard.id
    )
    join(island, mill, yard)
    number = co.firm_of(yard)
    name = facility_entity(yard.id)
    _set_money(island, name, 0)
    arrears.add_wages(island, name, household(OWNERS), 1000)
    asked = []
    monkeypatch.setattr(
        co, "draw", lambda island, f, amount, ctx=None: asked.append((f.id, ctx is not None)) or 0
    )
    FirmsFunds()._run_firm(island, ctx, number, co.record(island, number), {})
    assert [siblings for f, siblings in asked if f == yard.id][-1] is on
    FirmsFunds._close_worst(island, ctx, number, [yard])
    assert ("closing" in yard.economy) is not on


def test_private_yard_finishes_its_orders_before_changing_recipes(game, seen, monkeypatch):
    """頼まれた船を造り終えるまで、民営の造船所は、軍艦に買い手がいても作り方を替えない（替えると、受
    けた注文が 1 隻も進まずに期日を過ぎる。ネオンの見直し #10017）。造り終えたら見直す。"""
    on, _, island, yard, order = seen
    inputs = ("steel", "machinery", "electronics")
    # 原料はどれも島で余るほど売りに出て（次の見直しまで続けて買える。MK-61）、軍艦には買い手がいる
    island.economy.finance |= {
        "supply": {g: [10**7] * 6 for g in inputs},
        "sold": {g: [1000] * 6 for g in inputs},
        ABROAD: {g: [0] * 6 for g in inputs},
        "demand": {**{g: [1000] * 6 for g in inputs}, "warship": [10**6] * 6},
    }
    supplied = {*inputs, game.config.get("power.good")}
    monkeypatch.setattr(EntryExit, "_supplied", staticmethod(lambda *_: supplied))
    turn = (-yard.id) % game.config.get("firms.recipe_turns")

    def chosen():
        ctx = _ctx_of(game, island, turn - 1)
        return {f.id: recipe for f, recipe in EntryExit._recipe_choices(island, ctx, OWNER_PRIVATE)}

    assert chosen().get(yard.id) == (None if on else "warship")
    order["built"] = order["qty"]
    assert chosen().get(yard.id) == "warship"
