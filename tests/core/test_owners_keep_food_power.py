"""LB-50（power.owners_keep_food、W-238 の残りの 2 回目）: 資本家階級は電気代を、手元のお金から
層の人数分の1ターンの食べ物の額（いちばん安い食べ物、税と運賃込み。BK-58 と同じ数え方）を残した
残りで払う。

生産の段（電気代）は市場の段（食べ物）より前で、資本家階級の所得は市場の段より後に入る。切では、
預金が使う額の見込みより少ないと電気代が食べ物の額まで使い、飢えた（記録だけの回し
w238-owners-why-1220 の入・種 2 の島 26、T210〜213）。"""

from __future__ import annotations

import copy
import dataclasses

import pytest

from hakoniwa_core import ledger
from hakoniwa_core.economy import OWNERS, household
from hakoniwa_core.economy.households import food_cost
from hakoniwa_core.modules.production import Production
from hakoniwa_core.state.generate import generate_world
from tests.core.test_finance import context
from tests.core.test_trade import run


@pytest.fixture(scope="module")
def game():
    from hakoniwa_core.game import load_game

    return load_game()


@pytest.fixture(scope="module")
def base(game):
    """標準の計画で 12 ターン回した6島（市場・混合・計画経済が2つずつ）。試験ごとに写す。"""
    world = generate_world(1, 6, game.config, game.defs)
    run(game, world, 12)
    return world


def settings(game, keep, curve=False):
    raw = copy.deepcopy(game.config.raw)
    raw["power"]["owners_keep_food"] = keep
    raw["power"]["household_curve"] = curve
    return dataclasses.replace(game.config, raw=raw)


def produce(game, base, config, extra, economy="market"):
    """島を写し、資本家階級の預金を「1ターン分の食べ物の額 + extra」にして生産の段だけを回す。
    (島, 食べ物の額, 回した後の資本家階級の預金) を返す。"""
    world = copy.deepcopy(base)
    island = next(i for i in world.islands.values() if i.regime["economy"] == economy)
    island.stats = {}
    island.scratch.pop("household_power", None)  # 前のターンの払った額
    owners = household(OWNERS)
    persons = island.economy.households[OWNERS]["persons"]
    food = food_cost(island, game.defs, config, persons)
    money = ledger.money(island, owners)
    target = food + extra
    if money > target:
        ledger.pay(island, owners, ledger.GOV, money - target, "subsidy")
    elif money < target:
        ledger.pay(island, ledger.GOV, owners, target - money, "subsidy")
    ctx = dataclasses.replace(context(game, world, "production"), config=config)
    Production().run_island(island, ctx)
    return island, food, ledger.money(island, owners)


def test_switch_is_off_by_default(game):
    assert game.config.get("power.owners_keep_food") is False


@pytest.mark.parametrize("curve", [False, True])
@pytest.mark.parametrize("economy", ["market", "mixed"])
def test_owners_pay_the_power_bill_after_keeping_food(game, base, curve, economy):
    """手元に食べ物の額しかない資本家階級: 切は電気代で食べ物の額を割り、入は食べ物の額を残して
    電気を買わない。"""
    off, food, after_off = produce(game, base, settings(game, False, curve), 0, economy)
    on, _, after_on = produce(game, base, settings(game, True, curve), 0, economy)
    assert food > 0
    assert off.stats["power.household.owners"] > 0
    assert after_off < food
    assert after_on == food
    assert on.stats["power.household.owners"] == 0
    assert on.stats["power.owners_keep_food"] == food


@pytest.mark.parametrize("curve", [False, True])
def test_owners_still_buy_power_with_the_money_above_food(game, base, curve):
    """食べ物の額を超える分では入でも電気を買い、食べ物の額は手元に残る。"""
    _, food, _ = produce(game, base, settings(game, False, curve), 0)
    extra = food // 2
    off, _, after_off = produce(game, base, settings(game, False, curve), extra)
    on, _, after_on = produce(game, base, settings(game, True, curve), extra)
    assert 0 < on.stats["power.household.owners"] <= off.stats["power.household.owners"]
    assert food <= after_on < food + extra
    assert after_off <= after_on


def test_plenty_of_money_buys_the_same_power(game, base):
    """食べ物の額と電気代を払っても余る預金なら、入でも切と同じに買う（電気の量・払った額が同じ）。"""
    _, food, _ = produce(game, base, settings(game, False), 0)
    extra = 100 * food
    off, _, after_off = produce(game, base, settings(game, False), extra)
    on, _, after_on = produce(game, base, settings(game, True), extra)
    assert on.stats["power.household.owners"] == off.stats["power.household.owners"] > 0
    assert after_on == after_off


def test_other_layers_keep_their_power(game, base):
    """ほかの層の電気の買い方は変えない（同じ網で約定する値段が同じなら、届く割合も同じ）。"""
    off, _, _ = produce(game, base, settings(game, False), 0)
    on, _, _ = produce(game, base, settings(game, True), 0)
    for layer in ("general", "engineers"):
        key = f"power.household.{layer}"
        if key in off.stats:
            assert on.stats[key] == off.stats[key]
