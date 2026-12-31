"""在庫の増え減りで値札を動かす切り替え market.ask_follows_stock（MK-71、台帳 W-477。既定は切）。

切のときは、売れ残りがふだん持つ在庫（1〜2 か月分）の内なら値札を動かさない。売れる量が作る量を
上回って在庫が何か月も減り続けても、売り切れるまで値段が動かず、農場や漁港は人手を取り戻せなかった。
"""

from __future__ import annotations

import pytest

from hakoniwa_core import stock
from hakoniwa_core.economy import GENERAL, freight, funds
from hakoniwa_core.economy.prices import ask_follows_stock, expected_price
from hakoniwa_core.modules.market import CLEARING, Market, stock_change_ask
from hakoniwa_core.modules.production import Production
from hakoniwa_core.state import ACCOUNTING_SELF, OWNER_PRIVATE, WorldState
from hakoniwa_core.trade.traders import CONTRACT_TAKEN
from hakoniwa_core.units import QUANTITY_SCALE
from tests.core.test_finance import context
from tests.core.test_rules import add, home, make_island, with_economy
from tests.core.test_rules import game as game  # noqa: F401  （試験の部品を使い回す）

Q = QUANTITY_SCALE
ASK = 300_000  # 作る費用より高い値札
BID = ASK * 3 // 2  # 家計が払ってよい値段


@pytest.fixture
def switch(game, monkeypatch):  # noqa: F811
    def turn(on: bool) -> None:
        monkeypatch.setitem(game.config.get("market"), "ask_follows_stock", on)

    return turn


def _site(game, kind, good, expected):  # noqa: F811
    island = make_island(game)
    home(game, island, 5, 6, 6000)
    f = add(island, kind, 10, 13, owner=OWNER_PRIVATE, accounting=ACCOUNTING_SELF)
    with_economy(game, island)
    f.accounting = ACCOUNTING_SELF
    f.economy["expected"] = {good: expected * Q}
    f.economy["ask"][good] = ASK
    island.economy.prices[good] = ASK
    return WorldState(seed=1, turn=5, islands={island.id: island}), island, f


def _month(game, world, island, f, good, *, made, held=0, wanted, old=0, aside=0):  # noqa: F811
    """その月に made を作り、前からの在庫 held（old はこの月に傷む分）と一緒に売りに出す。
    aside は、市場の前に国が契約の荷として取り置いた分（held から出す）。

    家計は wanted だけ、BID までの値段で買う。売りと板寄せと値札の見直しは実際の市場の処理で回す。
    家計のお金は、月の終わりに元へ戻す。
    """
    ctx = context(game, world, "market")
    purse = dict(island.accounts)
    island.scratch.clear()
    island.markets.clear()
    turn = world.turn
    batches = [[turn - 1, (held - aside) * Q], [turn, made * Q]]
    f.economy[CONTRACT_TAKEN] = {good: aside * Q}
    if old:
        life = game.defs.goods[good]["shelf_life"]
        batches.insert(0, [turn - life + 1, old * Q])
    f.stock = {good: [b for b in batches if b[1] > 0]}
    island.scratch[stock.MADE_NOW] = {(f.id, good): made * Q}
    market = Market()
    books = {}
    market._facility_orders(island, ctx, books, {})
    market._household_buy(island, books, good, wanted * Q, BID, 0, 0, GENERAL, 8)
    routes = freight.Routes(island, game.defs)
    island.scratch[CLEARING] = (market._transport_entity(island, ctx), routes)
    results = {}
    market._clear(island, ctx, good, books, {}, {GENERAL: 6000}, results, {})
    for _, buyer in books[good].buys:
        funds.release(island, buyer.payer, buyer.reserved)
    market._record(island, ctx, {good: books[good]}, results, {})
    market._update_prices(island, ctx, {good: books[good]}, results)
    island.accounts = purse
    return f.economy["ask"][good]


def test_switch_is_off_by_default(game):  # noqa: F811
    assert game.config.get("market")["ask_follows_stock"] is False


def test_the_tag_moves_with_the_change_in_stock(game):  # noqa: F811
    ctx = context(game, WorldState(seed=1, turn=5, islands={}), "market")
    k, band = game.config.get("market.price_speed"), game.config.get("market.band")
    assert stock_change_ask(ASK, 100, 100.0, ctx) == ASK
    # 100 売れて 80 しか作れない月は k × 20 ÷ 100 だけ上げ、逆の月は同じ割合だけ下げる
    assert stock_change_ask(ASK, 80, 100.0, ctx) == pytest.approx(ASK * (1 + k * 0.2), abs=1)
    assert stock_change_ask(ASK, 100, 80.0, ctx) == pytest.approx(ASK * (1 - k * 0.2), abs=1)
    # 1 か月に値幅まで。何も作らず何も売れなければ動かさない
    assert stock_change_ask(ASK, 0, 100.0, ctx) == pytest.approx(ASK * (1 + band), abs=1)
    assert stock_change_ask(ASK, 100, 0.0, ctx) == pytest.approx(ASK * (1 - band), abs=1)
    assert stock_change_ask(ASK, 0, 0.0, ctx) == ASK


@pytest.mark.parametrize("on", [False, True])
def test_a_shrinking_stock_raises_the_tag_before_it_runs_out(game, switch, on):  # noqa: F811
    """月に 20 売れて 16 しか作れない農場。在庫は 2 か月分の目安の内で減っていく。"""
    switch(on)
    world, island, f = _site(game, "farm", "grain", 20)
    asks = [ASK]
    for held in (24, 20, 16, 12):  # 売れ残り 20 → 16 → 12 → 8（どれも目安 40 の内）
        asks.append(_month(game, world, island, f, "grain", made=16, held=held, wanted=20))
    if on:
        assert all(b > a for a, b in zip(asks, asks[1:], strict=False))
        assert asks[1] == pytest.approx(ASK * (1 + 0.2 * 4 / 20), rel=0.001)
    else:
        assert asks == [ASK] * 5


@pytest.mark.parametrize("on", [False, True])
def test_a_growing_stock_lowers_the_tag(game, switch, on):  # noqa: F811
    """月に 16 売れて 20 作る月は、在庫が目安の内で増えるので下げる。"""
    switch(on)
    world, island, f = _site(game, "farm", "grain", 20)
    ask = _month(game, world, island, f, "grain", made=20, held=4, wanted=16)
    assert ask == (pytest.approx(ASK * (1 - 0.2 * 4 / 20), rel=0.001) if on else ASK)


def test_a_lasting_shortage_reads_the_same_as_before(game, switch):  # noqa: F811
    """在庫を持ち越さずに毎月売り切れる所は、切と同じだけ上がる（買えなかった割合で決まる）。"""
    asks = []
    for on in (False, True):
        switch(on)
        world, island, f = _site(game, "farm", "grain", 20)
        asks.append(_month(game, world, island, f, "grain", made=20, wanted=30))
    assert asks[0] == asks[1] > ASK


@pytest.mark.parametrize("on", [False, True])
def test_using_up_the_last_of_the_stock_raises_the_tag(game, switch, on):  # noqa: F811
    """買いたい人みなに売れたが、在庫を使い切った月。切では、だれも買えなかったわけでないので動かない。"""
    switch(on)
    world, island, f = _site(game, "farm", "grain", 20)
    ask = _month(game, world, island, f, "grain", made=16, held=4, wanted=20)
    assert ask == (pytest.approx(ASK * (1 + 0.2 * 4 / 20), rel=0.001) if on else ASK)


def test_a_tag_above_the_market_comes_down_only_to_the_market(game, switch):  # noqa: F811
    """値札が 7% 高くて 1 つも売れなかった農場は、値幅（10%）まででなく、売れた値段まで下げる。"""
    switch(True)
    world, island, f = _site(game, "farm", "grain", 20)
    rival = add(island, "farm", 12, 13, owner=OWNER_PRIVATE, accounting=ACCOUNTING_SELF)
    with_economy(game, island)
    rival.accounting = ACCOUNTING_SELF
    rival.economy.update({"expected": {"grain": 20 * Q}, "ask": {"grain": round(ASK * 0.93)}})
    rival.stock = {"grain": [[world.turn, 20 * Q]]}
    f.economy["ask"]["grain"] = ASK
    ctx = context(game, world, "market")
    kept = dict(rival.stock)
    island.scratch.clear()
    f.stock = {"grain": [[world.turn, 20 * Q]]}
    rival.stock = kept
    island.scratch[stock.MADE_NOW] = {(f.id, "grain"): 20 * Q, (rival.id, "grain"): 20 * Q}
    market, books, results = Market(), {}, {}
    market._facility_orders(island, ctx, books, {})
    market._household_buy(island, books, "grain", 15 * Q, BID, 0, 0, GENERAL, 8)
    routes = freight.Routes(island, game.defs)
    island.scratch[CLEARING] = (market._transport_entity(island, ctx), routes)
    market._clear(island, ctx, "grain", books, {}, {GENERAL: 6000}, results, {})
    price = results["grain"].price
    assert f.economy.get("ask")["grain"] == ASK > price
    market._update_prices(island, ctx, {"grain": books["grain"]}, results)
    assert ASK * 0.9 < f.economy["ask"]["grain"] <= price


def test_goods_sold_on_their_last_day_count_as_sold(game, switch):  # noqa: F811
    """魚は 2 か月しか持たない。先月の残りが売れて今月の分が同じだけ残るなら、在庫は同じ。"""
    switch(True)
    world, island, f = _site(game, "fishing_port", "fish", 20)
    ask = _month(game, world, island, f, "fish", made=20, old=4, wanted=20)
    assert f.economy["late_sales"]["fish"] == [4 * Q, 4 * Q]
    assert f.economy["sales"]["fish"][:2] == [20 * Q, 16 * Q]
    assert ask == ASK


def test_goods_set_aside_for_a_contract_count_as_sold(game, switch):  # noqa: F811
    """月に 20 作り、8 を国の契約に渡し、12 を市場で売る農場。在庫は同じなので値札も動かない。"""
    switch(True)
    world, island, f = _site(game, "farm", "grain", 20)
    assert _month(game, world, island, f, "grain", made=20, held=12, aside=8, wanted=12) == ASK
    assert f.economy["sales"]["grain"][:2] == [24 * Q, 12 * Q]


@pytest.mark.parametrize(
    ("kind", "good", "moves"),
    [
        ("food_factory", "food", True),  # 加工食品
        ("fishing_port", "fish", True),
        ("consumer_goods_factory", "consumer_goods", False),
        ("steel_mill", "steel", False),
    ],
)
def test_only_raw_materials_and_foods_follow_the_stock(game, switch, kind, good, moves):  # noqa: F811
    """原料と食べ物だけ。ほかの工場の物の値札は、入でも切と同じに動く。"""
    asks = []
    for on in (False, True):
        switch(on)
        world, island, f = _site(game, kind, good, 40)
        asks.append(_month(game, world, island, f, good, made=20, held=4, wanted=16))
        f.economy["ask"][good] = ASK
        asks.append(_month(game, world, island, f, good, made=16, held=8, wanted=20))
    assert (asks[2] < asks[0] and asks[3] > asks[1]) if moves else asks[:2] == asks[2:]


def test_the_goods_that_follow_the_stock(game, switch):  # noqa: F811
    switch(False)
    assert not [g for g in game.defs.goods if ask_follows_stock(game.defs, game.config, g)]
    switch(True)
    goods = {g for g in game.defs.goods if ask_follows_stock(game.defs, game.config, g)}
    assert {"grain", "fish", "meat", "food", "wood", "coal", "crude_oil", "iron_scrap"} <= goods
    assert not goods & {"steel", "fuel", "consumer_goods", "clothing", "machinery", "automobile"}


def test_production_leaves_the_amount_made(game):  # noqa: F811
    world, island, f = _site(game, "farm", "grain", 20)
    Production().run_island(island, context(game, world, "production"))
    made = island.scratch[stock.MADE_NOW]
    for (fid, good), amount in made.items():
        assert island.facility(fid) is not None and amount >= 0
        assert stock.total(island.facility(fid).stock, good) >= amount


def test_farmers_foresee_the_price_of_a_shrinking_stock(game, switch):  # noqa: F811
    """先の値段の見込み（作付けの見直し）も市場と同じ決まりで動く: 在庫が減るターンは上がる。"""
    island = make_island(game)
    with_economy(game, island)
    finance = island.economy.finance
    island.economy.price_history["grain"] = [ASK] * 3
    # 月に 100 売れて 90 しか来ない。持ち越しは 60 → 50 → 40（目安 200 の内）
    finance["demand"] = {"grain": [100 * Q] * 3}
    finance["sold"] = {"grain": [100 * Q] * 3}
    finance["supply"] = {"grain": [160 * Q, 150 * Q, 140 * Q]}
    seen = []
    for on in (False, True):
        switch(on)
        seen.append(expected_price(island, "grain", 3, game.defs, game.config))
    assert seen[0] == ASK
    assert seen[1] == pytest.approx(ASK * (1 + 0.2 * 0.1) ** 3, rel=0.001)
