"""MI-73（W-478、military.buy_by_estimate）: 軍の買いは、公共事業の資材と同じ積算の値段から始め、
足りなければ、今の値段の military.buy_limit 倍までで買える一番低い値段へ上げる。"""

import copy

import pytest

from hakoniwa_core import ledger, stock
from hakoniwa_core.economy import Payer, facility_entity, funds
from hakoniwa_core.economy.freight import Routes
from hakoniwa_core.economy.prices import SITE_USUAL, material_limit
from hakoniwa_core.game import load_game
from hakoniwa_core.market.auction import Order, clear
from hakoniwa_core.military import army, forces, supply
from hakoniwa_core.military.forces import BUDGET_PERSONNEL, BUDGET_PROCUREMENT
from hakoniwa_core.modules.market import (
    CLEARING,
    FACILITY,
    MERCHANT,
    Book,
    Market,
    Party,
    gross_cost,
)
from hakoniwa_core.modules.military import AMMUNITION, FOOD, FUEL, Military, food_need
from hakoniwa_core.units import QUANTITY_SCALE, money_of, to_basis
from tests.core.test_military_war import plain_tiles, put_unit
from tests.core.test_military_war import world as world  # noqa: F401
from tests.core.test_recession_round1 import context
from tests.core.test_rules import add, home, make_island, with_economy
from tests.core.test_rules import game as game  # noqa: F401

PRICE = 1000
PLAIN = 1050  # 積算の値段: いつもの値段（始めは今の値段）の一番上の段
TOP = 2000  # 上げてよい上限: 今の値段の military.buy_limit 倍


@pytest.fixture(params=[True, False], ids=["on", "off"])
def arm(request, game, monkeypatch):
    monkeypatch.setitem(game.config.get("military"), "buy_by_estimate", request.param)
    return request.param


@pytest.fixture
def on(game, monkeypatch):
    monkeypatch.setitem(game.config.get("military"), "buy_by_estimate", True)


def _island(game, money=10**9):
    """どの財も 1 単位 1,000 の島。国防費の 2 つの項目は、どちらも 1 か月 money まで。"""
    island = make_island(game)
    home(game, island, 5, 5, 6000)
    with_economy(game, island)
    island.regime["economy"] = "market"
    for good in (AMMUNITION, FOOD, FUEL, "weapons"):
        island.economy.prices[good] = PRICE
        island.economy.price_history[good] = [PRICE]
        island.economy.bought_history.pop(good, None)
    ledger.pay(island, ledger.CB, ledger.GOV, 4 * money, "trade")
    funds.open_treasury(island, {}, [], {BUDGET_PERSONNEL: money, BUDGET_PROCUREMENT: money})
    return island


def _sell(qty, ask):
    return Order(qty, ask, 1), Party(MERCHANT, MERCHANT, Payer(ledger.CB))


def _factory(game, island, qty, limit, rank=1):
    """軍のほかの買い手（燃料を買う工場）。rank は注文の優先順位（軍の注文は 0）。"""
    f = add(island, "food_factory", 7, 7)
    payer = Payer(facility_entity(f.id))
    ledger.pay(island, ledger.CB, payer.entity, 10 * gross_cost(limit, qty, 0, 0), "trade")
    party = Party(FACILITY, payer.entity, payer, 0, 0, f)
    party.reserved = gross_cost(limit, qty, 0, 0)
    funds.commit(island, payer, party.reserved)
    return Order(qty, limit, rank), party


def _turn(game, island, good, sells, buys=(), turn=1):
    """軍の段の並べた注文と、sells・buys で、good の 1 ターン分の板寄せをする。"""
    market, ctx = Market(), context(game, turn)
    books: dict[str, Book] = {}
    market._warehouse_orders(island, ctx, books)
    book = books.setdefault(good, Book())
    book.buys += buys
    book.sells += sells
    island.scratch[CLEARING] = (market._transport_entity(island, ctx), Routes(island, ctx.defs))
    results = {}
    market._clear(island, ctx, good, books, {}, {}, results, {})
    market._warehouse_results(island, ctx, books, results)
    Market._adapt_materials(island, ctx, books, results)
    return results[good]


def _order(game, island, good, want, budget=BUDGET_PROCUREMENT, wait=False):
    Military._order(island, context(game, 1), good, want, budget, wait)


def _bought(island, good):
    row = island.ext[forces.KEY]["purchases"][good]
    return row["wanted"], row["filled"], row["why"]


def test_a_small_shortage_no_longer_doubles_the_price(game, arm):
    """弾薬の売りが注文に 1 割足りない月: 切なら値段は指値（2 倍）そのもの、入なら積算の値段。"""
    island = _island(game)
    _order(game, island, AMMUNITION, 10_000)
    result = _turn(game, island, AMMUNITION, [_sell(9_000, 980)])
    assert result.volume == 9_000  # どちらも、出ている物は全部買う
    assert result.price == (PLAIN if arm else TOP)
    assert _bought(island, AMMUNITION) == (10_000, 9_000, "few_sellers")


def test_the_army_pays_the_asking_price_without_waiting(game, on):
    """作り手の値札が積算の値段より高ければ、その月のうちに値札まで上げて買う（2 倍にはしない）。"""
    island = _island(game)
    _order(game, island, AMMUNITION, 10_000)
    result = _turn(game, island, AMMUNITION, [_sell(4_000, 1_300), _sell(3_000, 1_400)])
    assert (result.price, result.volume) == (1_400, 7_000)
    assert _bought(island, AMMUNITION) == (10_000, 7_000, "few_sellers")
    assert SITE_USUAL not in island.economy.ext or not island.economy.ext[SITE_USUAL]


@pytest.mark.parametrize(
    ("want", "price", "volume"),
    [(4_000, 1_300, 4_000), (5_000, 1_400, 5_000), (9_000, 1_400, 7_000)],
)
def test_the_limit_is_the_lowest_price_that_is_enough(game, on, want, price, volume):
    """安い売り手だけで足りるなら、その値札まで。上限（今の値段の 2 倍）より高い売りは買わない。"""
    island = _island(game)
    _order(game, island, AMMUNITION, want)
    sells = [_sell(4_000, 1_300), _sell(3_000, 1_400), _sell(5_000, TOP + 1)]
    result = _turn(game, island, AMMUNITION, sells)
    assert (result.price, result.volume) == (price, volume)


def test_the_order_uses_the_whole_monthly_budget(game, arm):
    """値段の動かない月: 切なら量 × 2 倍の指値のお金を取り置くので半分、入なら 95% まで使う。"""
    island = _island(game, money=1_050_000)
    _order(game, island, AMMUNITION, 10_000_000)
    result = _turn(game, island, AMMUNITION, [_sell(5_000_000, PRICE)])
    spent = gross_cost(result.price, result.volume, 0, 0)
    assert result.price == PRICE
    assert spent == (1_000_000 if arm else 525_000)
    wanted, filled, why = _bought(island, AMMUNITION)
    assert (filled, why) == (result.volume, "budget_defense_procurement")


def test_a_higher_price_buys_only_what_the_money_allows(game, on):
    """値札まで上げるとお金が足りない月は、その値段で買える量に減らす（取り置きを超えて払わない）。"""
    island = _island(game, money=2_100_000)
    _order(game, island, AMMUNITION, 2_000_000)
    result = _turn(game, island, AMMUNITION, [_sell(5_000_000, 1_500)])
    assert (result.price, result.volume) == (1_500, 1_400_000)
    assert gross_cost(1_500, 1_400_000, 0, 0) == 2_100_000
    # 値札まで上げるより、積算の値段のままのほうが多く買えるなら、上げない
    island = _island(game, money=2_100_000)
    _order(game, island, AMMUNITION, 2_000_000)
    sells = [_sell(1_800_000, PRICE), _sell(5_000_000, 1_500)]
    result = _turn(game, island, AMMUNITION, sells)
    assert (result.price, result.volume) == (PLAIN, 1_800_000)


def test_soldiers_eat_before_the_other_buyers_at_the_price_they_offer(game, on):
    """兵の食べ物は、ほかの買い手の指値の 1 つ上まで上げて買う。足りているなら上げない。"""
    for offered, bid in [(5_000, 1_101), (6_000, PLAIN)]:
        island = _island(game)
        _order(game, island, FOOD, 1_000, BUDGET_PERSONNEL)
        rival = _factory(game, island, 5_000, 1_100)
        ctx = context(game, 1)
        books: dict[str, Book] = {}
        Market()._warehouse_orders(island, ctx, books)
        book = books[FOOD]
        book.buys.append(rival)
        Market._raise_army_bids(island, book, [_sell(offered, PRICE)[0]], TOP)
        assert book.buys[0][0].limit == bid


def test_a_stockpile_of_goods_others_need_waits_like_public_works(game, on):
    """食べ物の備蓄は、高ければ待ち、売りがあるのに 3 か月買えなければ今の相場で積算し直す。"""
    island = _island(game)
    turns = game.config.get("household.reprice_turns")
    for turn in range(1, turns + 1):
        _order(game, island, FOOD, 1_000, wait=True)
        assert _turn(game, island, FOOD, [_sell(5_000, 1_300)], turn=turn).volume == 0
        assert _bought(island, FOOD) == (1_000, 0, "wait")
        assert "military_buy_short" not in [e.kind for e in island.log]  # 待つだけなら知らせない
        island.scratch.clear()
        island.ext[forces.KEY].pop("purchases")
        island.economy.prices[FOOD] = PRICE  # 売り買いの間の気配は、ここでは動かさない
        island.economy.price_history[FOOD] = [PRICE]
    assert material_limit(island, game.config, FOOD, to_basis(0.1)) == 1_300
    _order(game, island, FOOD, 1_000, wait=True)
    result = _turn(game, island, FOOD, [_sell(5_000, 1_300)], turn=turns + 1)
    assert (result.price, result.volume) == (1_300, 1_000)


def test_waiting_does_not_hide_why_the_soldiers_food_was_short(game, on):
    """兵の食べ物と備蓄の食べ物は 1 行に出す。兵の分が足りなかったわけがあれば、それを残す。"""
    island = _island(game)
    for why, shown in [(None, "wait"), ("few_sellers", "few_sellers")]:
        island.ext.pop(forces.KEY, None)
        forces.record_purchase(island, 1, FOOD, 100, 50, why)
        forces.record_purchase(island, 1, FOOD, 900, 0, forces.WAIT)
        assert _bought(island, FOOD) == (1_000, 50, shown)
        assert forces.new_shortages(island) == ([] if why is None else [FOOD])


def _notices(game, island, turn, wants, personnel=10**6, procurement=3_000):
    """食べ物の軍の注文（欲しい量・予算・待つか）を 1 ターン分出し、出た知らせの中身を返す。"""
    island.log.clear()
    island.warehouse.pop(FOOD, None)  # 前のターンに買った分は、もう使った
    island.ext.get(forces.KEY, {}).pop("purchases", None)
    caps = {BUDGET_PERSONNEL: personnel, BUDGET_PROCUREMENT: procurement}
    funds.open_treasury(island, {}, [], caps)
    for want, budget, wait in wants:
        _order(game, island, FOOD, want, budget, wait)
    _turn(game, island, FOOD, [_sell(50_000, 980)], turn=turn)
    return [e.args for e in island.log if e.kind == "military_buy_short"]


def test_the_same_shortage_is_told_once_while_it_lasts(game, arm):
    """兵の食べ物は買えて、備蓄だけが足りない月が続く時、知らせは初めの月に 1 回だけ（W-483）。"""
    island = _island(game)
    soldiers = (1_000, BUDGET_PERSONNEL, False)
    both = [soldiers, (6_000, BUDGET_PROCUREMENT, False)]
    told = _notices(game, island, 1, both)
    assert [(a["amount"], a["reason"]) for a in told] == [
        (5.0, "military_why_budget_defense_procurement")
    ]
    assert told[0]["filled"] == _bought(island, FOOD)[1] / 1_000 - 1  # 足りた兵の分は入れない
    assert _notices(game, island, 2, both) == _notices(game, island, 3, both) == []
    assert _notices(game, island, 4, [soldiers]) == []  # 足りた月をはさめば、また知らせる
    assert len(_notices(game, island, 5, both)) == 1
    assert _notices(game, island, 6, []) == []  # 注文の要らなかった月も、足りた月
    assert len(_notices(game, island, 7, both)) == 1


def test_two_short_orders_of_one_good_make_one_notice(game, arm):
    """兵の食べ物と備蓄が違うわけで足りない月も、知らせは 1 行。わけは、先に出した兵の分。"""
    island = _island(game)
    both = [(4_000, BUDGET_PERSONNEL, False), (9_000, BUDGET_PROCUREMENT, False)]
    told = _notices(game, island, 1, both, personnel=3_000)
    assert [(a["amount"], a["reason"]) for a in told] == [
        (9.0, "military_why_budget_defense_personnel")
    ]
    assert told[0]["filled"] == _bought(island, FOOD)[1] / 1_000
    assert _bought(island, FOOD)[2] == "budget_defense_personnel"
    assert _notices(game, island, 2, both, personnel=3_000) == []


def test_a_waiting_month_neither_tells_nor_forgets(game, on):
    """待っただけの月は知らせず、前のわけを覚えたまま。続きの同じわけは、もう一度は知らせない。"""
    island = _island(game)
    short = [(6_000, BUDGET_PROCUREMENT, False)]
    assert len(_notices(game, island, 1, short)) == 1
    forces.state_of(island).pop("purchases")
    forces.record_purchase(island, 2, FOOD, 900, 0, forces.WAIT)
    assert forces.new_shortages(island) == []
    assert _notices(game, island, 3, short) == []


def test_which_orders_wait(game, arm):
    """軍事品と、部隊が次のターンに使う燃料と、兵の食べ物は待たない。燃料と食べ物の備蓄は待つ。
    部隊にいま要る物を、備蓄の目標より先に注文する。"""
    island = _island(game)
    needed = {"weapons": 3_000, FUEL: 1_000}
    reserve = {AMMUNITION: 5_000, FUEL: 4_000, FOOD: 2_000}
    Military()._supplies(island, context(game, 1), needed, reserve)
    orders = [
        (o["good"], o["quantity"], o["limit"], o.get("reach"))
        for o in island.economy.ext["warehouse_orders"]
    ]
    if arm:
        assert orders == [
            (FUEL, 1_000, PLAIN, TOP),
            ("weapons", 3_000, PLAIN, TOP),
            (AMMUNITION, 5_000, PLAIN, TOP),
            (FOOD, 2_000, PLAIN, 0),
            (FUEL, 3_000, PLAIN, 0),
        ]
    else:  # 前と同じ: 財ごとに 1 つ、今の値段の 2 倍
        assert orders == [
            (AMMUNITION, 5_000, TOP, None),
            (FOOD, 2_000, TOP, None),
            (FUEL, 4_000, TOP, None),
            ("weapons", 3_000, TOP, None),
        ]


def test_the_units_arms_come_before_a_stockpile_that_never_fills(game, arm):
    """何年も届かない弾薬の備蓄の目標があっても、部隊の武器は国防費の中で買える。切なら、名前の順で
    先の弾薬の注文がお金を全部取り置き、武器は 1 つも買えない。"""
    island = _island(game, money=2_100_000)
    needed, reserve = {"weapons": 1_000_000}, {AMMUNITION: 10**9}
    Military()._supplies(island, context(game, 1), needed, reserve)
    books: dict[str, Book] = {}
    Market()._warehouse_orders(island, context(game, 1), books)
    bids = [
        sum(order.quantity for order, _ in books[good].buys) if good in books else 0
        for good in ("weapons", AMMUNITION)
    ]
    assert bids == ([1_000_000, 1_000_000] if arm else [0, 1_050_000])


def test_the_units_abroad_are_supplied_without_waiting(game, on):
    """外国の島の部隊は、国の倉庫から船で運ぶ分でしか補えない。部隊が持てる 3 ターン分をまとめて
    積み出しても 2 ターン分が残るように、5 ターン分は待たず、弾薬の備蓄より先に買う（備蓄の目標
    より多くは買わない）。残りは待つ。"""
    island = _island(game)
    forces.state_of(island, game.config)["abroad_use"] = {FOOD: 300, FUEL: 100}
    reserve = {AMMUNITION: 5_000, FOOD: 2_000, FUEL: 450}
    Military()._supplies(island, context(game, 1), {FUEL: 50}, reserve)
    orders = [
        (o["good"], o["quantity"], o["reach"]) for o in island.economy.ext["warehouse_orders"]
    ]
    assert orders == [
        (FOOD, 1_500, TOP),
        (FUEL, 450, TOP),
        (AMMUNITION, 5_000, TOP),
        (FOOD, 500, 0),
    ]


def test_food_that_spoils_this_turn_is_not_in_stock(game, arm):
    """まとめて買った食べ物は、持ち越せる期間の終わりに全部いっぺんに捨てられる。軍は、このターン
    の終わりに捨てられる分を、持っている分に数えずに買い足す。切なら、捨てられてから買う。"""
    life = game.defs.goods[FOOD]["shelf_life"]
    for made, spoils in [(0, True), (1, False)]:
        island = _island(game)
        ctx = context(game, life)
        assert ctx.turn == life
        stock.add(island.warehouse, FOOD, 800, made, game.defs.goods)
        stock.add(island.warehouse, FOOD, 100, ctx.turn, game.defs.goods)
        Military._order(island, ctx, FOOD, 1_000, BUDGET_PERSONNEL)
        (order,) = island.economy.ext["warehouse_orders"]
        assert order["quantity"] == (900 if arm and spoils else 100)


def test_the_money_for_spoiling_food_is_kept_before_wages(game, arm):
    """兵の食べ物を買い足すお金は賃金より先に残す（W-184）。このターンの終わりに捨てられる分も、
    買い足す量に数える（先にその分から食べる）。"""
    island = _island(game)
    forces.state_of(island, game.config)["volunteers"] = 1_000
    need = food_need(island, game.config)
    ctx = context(game, game.defs.goods[FOOD]["shelf_life"])
    stock.add(island.warehouse, FOOD, 3 * need, 0, game.defs.goods)
    held = Military._food_hold(island, ctx)
    assert held == (money_of(TOP, 2 * need) if arm else 0)
    stock.add(island.warehouse, FOOD, 2 * need, 1, game.defs.goods)
    assert Military._food_hold(island, ctx) == 0


def test_what_the_units_abroad_use_is_remembered(game, arm, world):  # noqa: F811
    tile = plain_tiles(world.islands[2], 1)[0]
    unit = put_unit(game, world, 1, "infantry", tile.x, tile.y, at=2)
    ctx = context(game, world)
    supply.run(world, ctx)
    use = supply.per_turn(ctx, unit)
    state = forces.state_of(world.islands[1])
    assert use[FOOD] > 0
    assert state.get("abroad_use") == ({g: use[g] for g in (FOOD, FUEL)} if arm else None)
    army.remove(world, unit)
    supply.run(world, ctx)
    assert "abroad_use" not in state


def test_the_reserve_does_not_outbid_the_people(game, on):
    """国の備蓄の買いは、ほかの買い手の指値より上げない（同じ島の人の食べ物を買い占めない）。"""
    island = _island(game)
    _order(game, island, FOOD, 100_000, wait=True)
    rival = _factory(game, island, 5_000, 1_100)
    result = _turn(game, island, FOOD, [_sell(5_000, PRICE)], [rival])
    assert result.price <= 1_100
    assert result.bought == [0, 5_000]
    assert _bought(island, FOOD)[1] == 0


def test_two_orders_of_one_good_share_the_limit(game, on):
    """訓練の弾薬と備蓄の弾薬のように注文が 2 つあっても、指値は同じ（軍どうしで競り上げない）。"""
    island = _island(game)
    _order(game, island, AMMUNITION, 1_000)
    _order(game, island, AMMUNITION, 4_000)
    result = _turn(game, island, AMMUNITION, [_sell(3_000, 1_200)])
    assert (result.price, result.volume) == (1_200, 3_000)
    assert _bought(island, AMMUNITION) == (4_000, 3_000, "few_sellers")


def test_official_prices_and_price_caps_hold(game, on):
    """値段の上限（混合経済）を決めた財は、上限より高く買わない。"""
    island = _island(game)
    island.regime["economy"] = "mixed"
    island.policy.price_cap[AMMUNITION] = 1_200
    _order(game, island, AMMUNITION, 10_000)
    result = _turn(game, island, AMMUNITION, [_sell(4_000, 1_200), _sell(4_000, 1_300)])
    assert (result.price, result.volume) == (1_200, 4_000)


@pytest.mark.parametrize(("rank", "army"), [(0, 1_000), (5, 0)])
def test_buyers_at_the_price_cap_share_with_the_army(game, arm, rank, army):
    """値段の上限を決めた財を、ほかの買い手が上限で買うとき、軍も上限で指し、切と同じ割当ルール
    （優先順位の高い順、同じ順位の中は量に比例）で分け合う。積算の値段のまま、1 つも買えずに
    終わらない。"""
    island = _island(game)
    island.regime["economy"] = "mixed"
    island.policy.price_cap[FUEL] = 1_200
    _order(game, island, FUEL, 3_000)
    rival = _factory(game, island, 9_000, 1_500, rank)
    result = _turn(game, island, FUEL, [_sell(4_000, PRICE)], [rival])
    assert (result.price, result.bought) == (1_200, [army, 4_000 - army])


def test_the_army_matches_a_rival_at_its_highest_bid(game, on):
    """値段の上限のない島で、ほかの買い手が軍の上限（今の値段の 2 倍）ちょうどで買うときも、同じ
    指値まで上げて分け合う。もっと高く指す買い手には譲り、値段だけを上げる事はしない。"""
    for bid, limit, bought in [(TOP, TOP, [1_000, 3_000]), (TOP + 1, PLAIN, [0, 4_000])]:
        island = _island(game)
        _order(game, island, FUEL, 3_000)
        rival = _factory(game, island, 9_000, bid, rank=0)
        ctx = context(game, 1)
        books: dict[str, Book] = {}
        Market()._warehouse_orders(island, ctx, books)
        book = books[FUEL]
        book.buys.append(rival)
        Market._raise_army_bids(island, book, [_sell(4_000, PRICE)[0]], max(TOP, bid))
        assert book.buys[0][0].limit == limit
        cleared = clear([o for o, _ in book.buys], [Order(4_000, PRICE)], PRICE, bounds=(1, bid))
        assert cleared.bought == bought


@pytest.mark.parametrize(("wait", "left"), [(True, 571_428), (False, 400_000)])
def test_what_is_needed_now_keeps_its_money(game, on, wait, left):
    """値札まで上げるとお金が足りない月は、後に並べた備蓄の注文から減らす。積算の値段で待つ備蓄が
    取り置いたお金も、いま要る分に回す。"""
    island = _island(game, money=2_100_000)
    _order(game, island, FUEL, 1_000_000)
    _order(game, island, FUEL, 5_000_000, wait=wait)
    books: dict[str, Book] = {}
    Market()._warehouse_orders(island, context(game, 1), books)
    book = books[FUEL]
    assert [o.quantity for o, _ in book.buys] == [1_000_000, 1_000_000]
    Market._raise_army_bids(island, book, [_sell(5_000_000, 1_500)[0]], TOP)
    limits = [1_500, PLAIN if wait else 1_500]
    assert [(o.limit, o.quantity) for o, _ in book.buys] == [
        (limits[0], 1_000_000),
        (limits[1], left),
    ]
    held = [gross_cost(o.limit, o.quantity, 0, 0) for o, _ in book.buys]
    assert [party.reserved for _, party in book.buys] == held
    payer = book.buys[0][1].payer
    assert funds.available(island, payer) == 2_100_000 - sum(held)


def test_the_price_of_ammunition_stays_near_its_cost_for_years():
    """国だけが買う弾薬が毎月 5 単位しか作れず、備蓄の目標に何年も届かない島。切なら値段は 1 年で
    10 倍を超え、国防費で買える量のほうが減る。入なら費用の上がった分しか上がらず、毎月買える。"""
    from tests.core.test_gate import make_world, run_with_plan
    from tests.core.test_military_forces import run_orders

    base = load_game()
    settled = make_world(base, 3, ["coal", "iron_ore"])
    run_with_plan(base, settled, 24)
    peaks, short = {}, {}
    for on in (False, True):
        game = load_game()
        game.config.raw["military"]["buy_by_estimate"] = on
        world = copy.deepcopy(settled)
        island = world.islands[1]
        tile = next(
            t
            for t in island.tiles
            if t.terrain == "plain" and island.facility_at(t.x, t.y) is None and not t.population
        )
        plant = add(island, "arms_plant", tile.x, tile.y)
        plant.recipe = AMMUNITION
        reserve = {"annual": 1_200_000_000, "personnel_share": 10, "reserve": {AMMUNITION: 1_000}}
        run_orders(game, world, [("set_defense", reserve), ("recruit", {"count": 20})])
        first = island.economy.prices[AMMUNITION]
        peak, missed = first, 0
        for _ in range(12):
            plant.economy.pop("closing", None)
            stock.add(plant.stock, AMMUNITION, 5 * QUANTITY_SCALE, world.turn, game.defs.goods)
            run_with_plan(game, world, 1)
            peak = max(peak, island.economy.prices[AMMUNITION])
            missed += stock.total(plant.stock, AMMUNITION) > QUANTITY_SCALE // 10
        peaks[on], short[on] = peak / first, missed
    assert peaks[False] > 10
    assert peaks[True] < 1.5
    assert short[True] == 0 < short[False]
