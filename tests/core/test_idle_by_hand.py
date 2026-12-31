"""止まっている施設は、安く作れるほうで動き始めるとみる（FM-95、台帳 W-423。切り替え
firms.idle_by_hand、既定は切）。

操業目標が 0 の施設は燃料も肥料も使わないので、手元の割合は「足りている」になる。切のときは、島で
買えない燃料や肥料の費用が値札の下限と採算に入り、燃料の切れた島で、在庫が売れずに止まったままに
なった（手作業なら作れる値段でも）。
"""

from __future__ import annotations

from itertools import product

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core import stock
from hakoniwa_core.economy import GENERAL, freight, funds, household, idle
from hakoniwa_core.economy.prices import initial_prices, unit_floor
from hakoniwa_core.game import load_game
from hakoniwa_core.modules.employment import Employment
from hakoniwa_core.modules.market import CLEARING, Market
from hakoniwa_core.state import ACCOUNTING_SELF, OWNER_PRIVATE, WorldState
from hakoniwa_core.units import QUANTITY_SCALE
from tests.core.test_balance_round4 import _ctx_of, _farm_island
from tests.core.test_finance import context
from tests.core.test_rules import add

Q = QUANTITY_SCALE
WAGE = 1000  # 建国のときの賃金
DEAR = 100  # 島で切れた原料の値段の、初めの値段に対する倍率
CHEAP = 4  # 建国のときの賃金では、肥料はこの値段の 4 分の 1 ほどから見合う
TIMES = (0.1, 1, 8, DEAR)


@pytest.fixture(scope="module")
def game():
    return load_game()


@pytest.fixture(scope="module")
def ordinary(game):
    """建国のときの値段。"""
    return initial_prices(game.defs, game.config)


@pytest.fixture
def switch(game, monkeypatch):
    def turn(on: bool) -> None:
        monkeypatch.setitem(game.config.raw["firms"], idle.SWITCH, on)

    return turn


def stopped(game, ordinary, kind: str = "farm", recipe: str = "cotton_mechanized"):
    """操業目標が 0 で、燃料も肥料も手元にない施設のある島。"""
    island, farm = _farm_island(game)
    f = farm
    if kind != "farm":
        f = add(island, kind, 7, 6, owner=OWNER_PRIVATE)
        f.accounting = ACCOUNTING_SELF
    f.recipe = recipe
    f.economy.pop(fac.FIELDS, None)
    grade = game.defs.facilities[kind]["recipes"][recipe].get("grade", 0)
    if grade:
        f.ext[fac.GRADE] = grade
        f.economy[fac.MACHINES] = fac.FULL
    f.economy.update({"wage": WAGE, "target": 0})
    for good in (fac.FUEL, fac.FERTILIZER):
        f.stock.pop(good, None)
    island.economy.prices.update(ordinary)
    return island, f


def refresh(game, island, f) -> None:
    """雇用の段の初めの見直し。"""
    fac.refresh_fuel(game.defs, f)
    fac.refresh_fertilizer(game.defs, f)
    idle.refresh(island, game.defs, game.config)


def floor_of(game, island, f) -> int:
    """施設 f の作る財の、値札の下限。"""
    [good] = fac.recipe_of(game.defs, f)["outputs"]
    wage = f.economy["wage"]
    return unit_floor(game.defs, game.config, f, good, island.economy.prices, wage, 0)


def new_crop_floor(game, island, f) -> int:
    """畑がみな今の作り方で収穫できるとみた、値札の下限（作物を替えている途中の畑）。"""
    return floor_of(game, island, fac.steady(f))


def shares(f) -> dict[str, int]:
    keys = (fac.FUEL_SHARE, fac.FERTILIZER_SHARE)
    return {key: f.economy[key] for key in keys if key in f.economy}


def grain_market(game, world, island, f, bid) -> int:
    """在庫 3 の農場 f と、bid まで払って 1 を買う家計だけの、1 ターンの穀物の市場。売れた量。"""
    ctx = context(game, world, "market")
    island.scratch.clear()
    island.markets.clear()
    f.stock["grain"] = [[world.turn, 3 * Q]]
    island.accounts[household(GENERAL)] = bid * 1000
    market, books, results = Market(), {}, {}
    market._facility_orders(island, ctx, books, {f.id: 0})
    market._household_buy(island, books, "grain", Q, bid, 0, 0, GENERAL, 8)
    book = {"grain": books["grain"]}
    routes = freight.Routes(island, game.defs)
    island.scratch[CLEARING] = (market._transport_entity(island, ctx), routes)
    market._clear(island, ctx, "grain", book, {}, {GENERAL: 6000}, results, {})
    for _, buyer in book["grain"].buys:
        funds.release(island, buyer.payer, buyer.reserved)
    market._record(island, ctx, book, results, {})
    market._update_prices(island, ctx, book, results)
    world.turn += 1
    return next(m.volume for m in island.markets if m.good == "grain")


def test_switch_is_off_by_default(game):
    assert game.config.get("firms.idle_by_hand") is False


@pytest.mark.parametrize(
    ("kind", "recipe"),
    [
        ("farm", "cotton_mechanized"),
        ("ranch", "default_mechanized"),
        ("fishing_port", "default_mechanized"),
        ("lumber_camp", "default_modern"),
    ],
)
def test_a_stopped_facility_without_fuel_asks_the_price_of_hand_work(
    game, ordinary, switch, kind, recipe
):
    """燃料が何十倍にもなった島の、止まっている機械の施設: 切では下限に燃料の費用が入る。入では
    手作業で作る値段になる。"""
    island, f = stopped(game, ordinary, kind, recipe)
    island.economy.prices[fac.FUEL] *= DEAR
    switch(False)
    refresh(game, island, f)
    assert shares(f) == {}  # 目標 0 に対しては「足りている」
    machine = floor_of(game, island, f)
    switch(True)
    refresh(game, island, f)
    assert shares(f) == {fac.FUEL_SHARE: 0}
    assert fac.FUEL not in fac.recipe_of(game.defs, f)["inputs"]
    hand = floor_of(game, island, f)
    assert hand < machine
    # 燃料を買う量は、全部の機械の畑の分のまま（買えれば機械に戻る。FM-51）
    assert fac.recipe_of(game.defs, f, fuelled=False)["inputs"][fac.FUEL] > 0
    island.economy.prices[fac.FUEL] = 1
    assert floor_of(game, island, f) == hand  # 燃料の値段によらない


def test_ordinary_prices_change_nothing(game, ordinary, switch):
    """燃料がふだんの値段なら機械のほうが、肥料が安ければ肥料ありのほうが安いので、切と同じ。"""
    switch(True)
    for kind, recipe in (
        ("farm", "cotton_mechanized"),
        ("farm", "fertilized"),
        ("farm", "fertilized_modern"),
        ("ranch", "default_modern"),
        ("fishing_port", "default_mechanized"),
        ("lumber_camp", "default_modern"),
    ):
        island, f = stopped(game, ordinary, kind, recipe)
        island.economy.prices[fac.FERTILIZER] //= CHEAP
        refresh(game, island, f)
        assert shares(f) == {}, (kind, recipe)


def test_a_modern_farm_chooses_fuel_and_fertilizer_apart(game, ordinary, switch):
    """近代化した畑は、燃料と肥料のうち、高すぎる方だけを使わない作り方でみる。"""
    switch(True)
    for dear, expected in (
        ((fac.FUEL,), {fac.FUEL_SHARE: 0}),
        ((fac.FERTILIZER,), {fac.FERTILIZER_SHARE: 0}),
        ((fac.FUEL, fac.FERTILIZER), {fac.FUEL_SHARE: 0, fac.FERTILIZER_SHARE: 0}),
    ):
        island, f = stopped(game, ordinary, recipe="fertilized_modern")
        island.economy.prices[fac.FERTILIZER] //= CHEAP
        for good in dear:
            island.economy.prices[good] = ordinary[good] * DEAR
        refresh(game, island, f)
        assert shares(f) == expected, dear


def test_the_floor_never_rises(game, ordinary, switch):
    """安いほうを取るので、どの値段でも、下限は切より高くならない。"""
    for recipe in ("cotton_mechanized", "cotton_fertilized", "cotton_fertilized_modern"):
        island, f = stopped(game, ordinary, recipe=recipe)
        prices = island.economy.prices
        for fuel, chemicals, pay in product(TIMES, TIMES, (0.5, 1, 4)):
            f.economy["wage"] = int(pay * WAGE)
            prices[fac.FUEL] = int(ordinary[fac.FUEL] * fuel)
            prices[fac.FERTILIZER] = int(ordinary[fac.FERTILIZER] * chemicals)
            floors = []
            for on in (False, True):
                switch(on)
                refresh(game, island, f)
                floors.append(floor_of(game, island, f))
            assert floors[1] <= floors[0], (recipe, fuel, chemicals, pay)


def test_a_running_facility_keeps_the_rule_of_its_stock(game, ordinary, switch):
    """動いている施設は、今までどおり手元の割合で決まる（FM-51・FM-53）。燃料が高くても、手元に
    あれば機械で動く。"""
    switch(True)
    island, f = stopped(game, ordinary, recipe="cotton_fertilized_modern")
    f.economy["target"] = fac.FULL // 2
    for good in (fac.FUEL, fac.FERTILIZER):
        island.economy.prices[good] *= DEAR
    refresh(game, island, f)
    assert shares(f) == {fac.FUEL_SHARE: 0, fac.FERTILIZER_SHARE: 0}  # 手元に 1 つもない
    need = fac.recipe_of(game.defs, f, fuelled=False)["inputs"]
    for good in (fac.FUEL, fac.FERTILIZER):
        stock.add(f.stock, good, need[good], 0, game.defs.goods)
    refresh(game, island, f)
    assert shares(f) == {}


@pytest.mark.parametrize("target", [0, fac.FULL])
@pytest.mark.parametrize(
    ("recipe", "fields", "good", "key"),
    [
        # 前の作物の畑はみな蒔き直し、新しい作物はまだ収穫していない
        ("cotton_mechanized", {"default_mechanized": 0}, fac.FUEL, fac.FUEL_SHARE),
        # 前の作物は肥料なし。新しい作物は肥料ありで、まだ収穫していない
        ("cotton_fertilized", {"default": fac.FULL}, fac.FERTILIZER, fac.FERTILIZER_SHARE),
    ],
)
def test_a_farm_changing_its_crop_asks_the_price_of_hand_work(
    game, ordinary, switch, recipe, fields, good, key, target
):
    """作物を替えている途中の畑: 今月収穫する畑は使わない燃料や肥料を、下限と採算は新しい作物の分
    だけ数える。止まっているかによらず、入では安く作れるほうの費用になる。"""
    island, f = stopped(game, ordinary, recipe=recipe)
    f.economy.update({"target": target, fac.FIELDS: dict(fields)})
    island.economy.prices[good] *= DEAR
    switch(False)
    refresh(game, island, f)
    assert shares(f) == {}
    dear, month = new_crop_floor(game, island, f), fac.recipe_of(game.defs, f)
    assert good not in month["inputs"]
    switch(True)
    refresh(game, island, f)
    assert shares(f) == {key: 0}
    assert new_crop_floor(game, island, f) < dear
    assert fac.recipe_of(game.defs, f) == month  # 今月の作り方は変わらない
    island.economy.prices[good] = 1
    refresh(game, island, f)
    assert shares(f) == {}  # 安ければ、新しい作物は使って始めるとみる


def test_a_new_crop_in_harvest_keeps_the_rule_of_the_stock(game, ordinary, switch):
    """新しい作物の収穫が始まれば、動いている畑と同じに、手元の割合で決まる。"""
    switch(True)
    island, f = stopped(game, ordinary, recipe="cotton_fertilized")
    fields = {"default": fac.FULL // 2, "cotton_fertilized": fac.FULL // 2}
    f.economy.update({"target": fac.FULL, fac.FIELDS: fields})
    need = fac.recipe_of(game.defs, f, fuelled=False)["inputs"][fac.FERTILIZER]
    stock.add(f.stock, fac.FERTILIZER, need, 0, game.defs.goods)
    island.economy.prices[fac.FERTILIZER] *= DEAR
    refresh(game, island, f)
    assert shares(f) == {}


def test_a_facility_without_a_wage_is_judged_by_the_average(game, ordinary, switch):
    """賃金の決まっていない施設は、島の平均の賃金でみる（賃金 0 なら手作業がいつも安くなる）。"""
    switch(True)
    for wage in (None, 0):
        island, f = stopped(game, ordinary)
        f.economy["wage"] = wage
        if wage is None:
            del f.economy["wage"]
        island.economy.average_wage = WAGE
        refresh(game, island, f)
        assert shares(f) == {}, wage


def test_an_old_share_is_dropped_when_the_machine_is_cheaper(game, ordinary, switch):
    """前のターンの割合が残っていても、機械のほうが安ければ「足りている」に戻す。"""
    switch(True)
    island, f = stopped(game, ordinary)
    f.economy[fac.FUEL_SHARE] = 0
    idle.refresh(island, game.defs, game.config)
    assert shares(f) == {}


def test_the_tag_of_the_stock_stays_where_the_buyers_are(game, ordinary, switch, monkeypatch):
    """止まっている農場の在庫: 切では、値札が買えない燃料の費用まで上がり、買い手がいるのに 1 つも
    売れない。入では、手作業の費用を割らない買い手に売れ続ける。費用の分だけを見るので、在庫が減った
    月に値札を上げる決まり（MK-71）は切っておく。"""
    monkeypatch.setitem(game.config.raw["market"], "ask_follows_stock", False)
    sold = []
    for on in (False, True):
        switch(on)
        island, f = stopped(game, ordinary, recipe="default_mechanized")
        f.economy[fac.FUEL_SHARE] = 0
        bid = floor_of(game, island, f) * 3 // 2  # 手作業で作っても見合う値段
        f.economy.update({"ask": {"grain": bid}, "expected": {"grain": 10 * Q}})
        world = WorldState(seed=1, turn=0, islands={island.id: island})
        prices = island.economy.prices
        prices["grain"], prices[fac.FUEL] = bid, ordinary[fac.FUEL] * DEAR
        turns = []
        for _ in range(3):
            refresh(game, island, f)
            turns.append(grain_market(game, world, island, f, bid))
        sold.append(turns)
    assert sold == [[0, 0, 0], [Q, Q, Q]]


def test_the_choice_is_made_at_the_start_of_hiring(game, ordinary, switch):
    """雇用の段が、手元の割合を決めた後に選ぶ。"""
    for on, expected in ((False, {}), (True, {fac.FUEL_SHARE: 0})):
        switch(on)
        island, f = stopped(game, ordinary)
        island.economy.prices[fac.FUEL] *= DEAR
        Employment().run_island(island, _ctx_of(game, island))
        assert shares(f) == expected
