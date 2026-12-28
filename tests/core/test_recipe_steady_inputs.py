"""作り方の見直しで、今より多く使う原料が「続けて買えるか」も見る（MK-61、台帳 W-394。切り替え
firms.recipe_steady_inputs、2026-12-27 から既定で入）。

切のときは、直近に売りに出た量 − 買いたい量 だけで見る。売れ残った在庫は毎ターン売りに出るので、
溜まった在庫を毎ターン来る量と取り違え、数ターンで原料が切れて止まる作り方に替えていた。
"""

from __future__ import annotations

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core.game import load_game
from hakoniwa_core.modules.firms import ABROAD, SPARE, EntryExit
from hakoniwa_core.modules.market import GROUP_MERCHANT, GROUP_PRIVATE
from hakoniwa_core.state import ACCOUNTING_SELF, OWNER_PRIVATE, MarketRecord
from tests.core.test_balance_round4 import _ctx_of, _farm_island
from tests.core.test_rules import add

KIND, GOOD = "consumer_goods_factory", "chemicals"


@pytest.fixture(scope="module")
def game():
    return load_game()


@pytest.fixture
def plant(game):
    """木と鋼鉄で作っている民営の消費財工場が 1 つある島。"""
    island, _ = _farm_island(game)
    f = add(island, KIND, 7, 7, recipe="default", owner=OWNER_PRIVATE)
    f.accounting = ACCOUNTING_SELF
    return island, f


@pytest.fixture
def switch(game, monkeypatch):
    def turn(value):
        monkeypatch.setitem(game.config.raw["firms"], "recipe_steady_inputs", value)

    return turn


def need(game):
    """化学品の作り方が 1 ターンに使う化学品。"""
    return game.defs.facilities[KIND]["recipes"]["chemicals"]["inputs"][GOOD]


def market(island, supply, sold, abroad=0, resting=None, short=0):
    """化学品の直近 6 ターンの記録を置く（数か、ターンごとの数の並び）。"""

    def rows(value):
        return list(value) if isinstance(value, list) else [value] * 6

    finance = island.economy.finance
    for key, value in (("supply", supply), ("sold", sold), ("shortages", short), (ABROAD, abroad)):
        finance.setdefault(key, {})[GOOD] = rows(value)
    demand = [s + q for s, q in zip(rows(sold), rows(short), strict=True)]
    finance.setdefault("demand", {}).update({GOOD: demand, "consumer_goods": [10**6] * 6})
    finance.setdefault(SPARE, {})[GOOD] = [resting or {}] * 6


def choices(game, island, f):
    """今の値段で比べられる作り方（原料の余りで外されなかった物）。"""
    ctx, prices = _ctx_of(game, island), dict(island.economy.prices)
    return set(EntryExit._recipe_profits(island, ctx, f, prices, set(game.defs.goods), 0))


def test_switch_is_on_by_default(game):
    assert game.config.get("firms.recipe_steady_inputs") is True


def test_a_pile_is_not_a_steady_supply(game, plant, switch):
    """作り手が続けて出せない在庫だけでは、切なら替えられ、入なら替えない。次の見直しまでもつだけの
    在庫があれば、入でも替えられる。"""
    island, f = plant
    n, turns = need(game), game.config.get("firms.recipe_turns")
    market(island, supply=2 * n, sold=0)
    switch(False)
    assert "chemicals" in choices(game, island, f)
    switch(True)
    assert "chemicals" not in choices(game, island, f)
    market(island, supply=turns * n, sold=0)
    assert "chemicals" in choices(game, island, f)


def test_resting_makers_can_supply_more(game, plant, switch):
    """作り手が売れ行きに合わせて休ませている力は、買い手が増えれば出てくる。原料が足りずに
    止まっている力は出てこない。"""
    island, f = plant
    n = need(game)
    switch(True)
    market(island, supply=2 * n, sold=n, resting={"": n})
    assert "chemicals" in choices(game, island, f)
    market(island, supply=2 * n, sold=n, resting={"crude_oil": n})
    assert "chemicals" not in choices(game, island, f)


def test_it_must_also_be_on_sale_now(game, plant, switch):
    """作り手が休んでいても、今売りに出ている余りがなければ、入でも切でも替えない（作り手が作る量を
    増やすには何ターンもかかる）。"""
    island, f = plant
    n = need(game)
    market(island, supply=n // 4, sold=n // 4, resting={"": 2 * n})
    for on in (False, True):
        switch(on)
        assert "chemicals" not in choices(game, island, f)


def test_fields_look_only_at_what_is_on_sale(game, switch):
    """畑の肥料は、切れても肥料なしの収量になるだけで農場は止まらないので、入でも前の見方のまま。"""
    island, farm = _farm_island(game)
    farm.recipe = "default"
    farm.economy.pop(fac.FIELDS, None)
    n = game.defs.facilities["farm"]["recipes"]["fertilized"]["inputs"][GOOD]
    market(island, supply=2 * n, sold=0)
    island.economy.finance["demand"]["grain"] = [10**6] * 6
    for on in (False, True):
        switch(on)
        assert "fertilized" in choices(game, island, farm)


def test_what_a_facility_can_run_without(game):
    """切れても止まらない原料: 畑の肥料と機械の畑の燃料、店の包装。"""
    for kind, recipe, good, runs in (
        ("farm", "fertilized", "chemicals", True),
        ("farm", "fertilized_modern", "chemicals", True),
        ("farm", "default_mechanized", "fuel", True),
        ("shop", "default", "consumer_goods", True),
        (KIND, "chemicals", GOOD, False),
        ("textile_mill", "default", "cotton", False),
    ):
        assert good in game.defs.facilities[kind]["recipes"][recipe]["inputs"]
        assert fac.runs_without(game.defs, kind, recipe, good) is runs


def test_the_foreign_merchant_brings_the_same_amount_every_turn(game, plant, switch):
    island, f = plant
    n = need(game)
    switch(True)
    market(island, supply=n, sold=0, abroad=n)
    assert "chemicals" in choices(game, island, f)
    market(island, supply=n, sold=0)  # 同じ量でも、島の在庫なら続かない
    assert "chemicals" not in choices(game, island, f)


def test_what_is_added_up(game, plant, switch):
    """在庫の増え方 ＋ 在庫 ÷ 見直しまでのターン数 ＋ 休ませている力 ＋ 商人の売れ残り −
    買えなかった量。"""
    island, _ = plant
    ctx, turns = _ctx_of(game, island), game.config.get("firms.recipe_turns")
    switch(True)
    # 在庫は 0 から 600 まで 1 ターンに 120 ずつ増えた
    market(island, supply=[50 + 120 * k for k in range(6)], sold=50)
    assert EntryExit._steady(island, ctx, GOOD) == pytest.approx(120 + 600 / turns)
    # 減っている在庫は、今の買い手の分も足りていない
    market(island, supply=[650 - 120 * k for k in range(6)], sold=50, resting={"": 200})
    assert EntryExit._steady(island, ctx, GOOD) == pytest.approx(-120 + 200)
    market(island, supply=400, sold=100, abroad=300, short=40)
    assert EntryExit._steady(island, ctx, GOOD) == pytest.approx(300 - 40)
    # 記録のない財は 0
    assert EntryExit._steady(island, ctx, "aluminium") == 0


def test_resting_makers_are_counted_now_when_entry_does_not_record_them(game, plant, switch):
    """参入が使い残しの力を見ない設定（firms.entry_spare が切）なら記録がないので、今の様子で
    数える。"""
    island, f = plant
    switch(True)
    island.economy.finance.pop(SPARE, None)
    f.operating_rate, f.status = 400, "target"
    made = game.defs.facilities[KIND]["recipes"]["default"]["outputs"]["consumer_goods"]
    rest = EntryExit._resting(island, _ctx_of(game, island))["consumer_goods"][""]
    assert 0 < rest <= made * 600 // 1000
    assert EntryExit._steady(island, _ctx_of(game, island), "consumer_goods") == rest


def test_the_merchant_record_is_kept_only_when_switched_on(game, plant, switch):
    island, _ = plant
    ctx, keep = _ctx_of(game, island), game.config.get("firms.price_turns")
    record = MarketRecord(good=GOOD, price=1, volume=30, demand=30, supply=100, kind="trade")
    record.sellers = {GROUP_MERCHANT: [80, 20], GROUP_PRIVATE: [20, 10]}
    island.markets = [record]
    switch(False)
    EntryExit._record_shortages(island, ctx)
    assert ABROAD not in island.economy.finance
    switch(True)
    for _ in range(keep + 2):
        EntryExit._record_shortages(island, ctx)
    assert island.economy.finance[ABROAD][GOOD] == [60] * keep
    island.markets = []  # 商人が来なくなれば 0
    EntryExit._record_shortages(island, ctx)
    assert island.economy.finance[ABROAD][GOOD] == [60] * (keep - 1) + [0]
