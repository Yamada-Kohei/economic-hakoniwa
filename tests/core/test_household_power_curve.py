"""家計は電気を買える分だけ買う（LB-47、power.household_curve）と、払えない電力の統計（UI-89）。

前は家計の層ごとに1本の注文で、指値は「使う額 × power.household_share ÷ 要る量」だった。電気料金が
これを少しでも超えると層の全員が1つも買わなかった（LAN の世界 8003 の島3 で停電 98% が約 50
ターン）。入の時に電気に使える額は、必需品の予算の power.household_necessity_share まで。
"""

from __future__ import annotations

import copy
import dataclasses

import pytest

from hakoniwa_core.economy import Payer, funds, household, needs, retail
from hakoniwa_core.economy import plan as planning
from hakoniwa_core.economy.households import consumption, food_cost
from hakoniwa_core.economy.stats import inflation
from hakoniwa_core.market import auction
from hakoniwa_core.modules.market import Market, elastic_orders
from hakoniwa_core.modules.production import Production, _Buyer
from hakoniwa_core.state.generate import generate_world
from tests.core.test_finance import context
from tests.core.test_trade import run

POWER = "electricity"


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


def settings(game, curve, share=None):
    """share は家計が電気代に使える割合。切なら使う額の（household_share）、入なら必需品の予算の
    （household_necessity_share）。"""
    raw = copy.deepcopy(game.config.raw)
    raw["power"]["household_curve"] = curve
    if share is not None:
        raw["power"]["household_necessity_share" if curve else "household_share"] = share
    return dataclasses.replace(game.config, raw=raw)


def produce(game, base, config, economy="market", tax=None):
    """島を写して生産の段だけを回し、(島, 回す前の層ごとの電気の予算) を返す。"""
    world = copy.deepcopy(base)
    island = next(i for i in world.islands.values() if i.regime["economy"] == economy)
    if tax is not None:
        island.policy.consumption_tax = tax
    island.stats = {}
    island.scratch.pop("household_power", None)  # 前のターンの払った額
    ctx = dataclasses.replace(context(game, world, "production"), config=config)
    budgets = Production._household_budgets(island, ctx)
    Production().run_island(island, ctx)
    return island, budgets


def test_households_buy_what_they_can_when_the_bill_tops_their_share(game, base):
    """電気料金が使える割合で払える値段を超えても、層の全員が 0 にはならず、払える分だけ買う。"""
    # 割合は電気料金が払える値段を超える大きさにする（発電所の働き手を電力会社 1 社分にして電気の
    # 原価がおよそ半分になったので、切の 0.02 では払えてしまう）
    off, _ = produce(game, base, settings(game, False, share=0.01))
    on, _ = produce(game, base, settings(game, True, share=0.03))
    assert off.stats["power.household.general"] == 0  # 前の形: 指値が料金を下回り、全員が 0
    assert 0 < on.stats["power.household.general"] < 1
    assert on.stats["power.used"] > off.stats["power.used"]
    # 発電は売れ残っているので電力不足でなく、払えない分に数える
    assert on.stats["power.short_supply"] == off.stats["power.short_supply"] == 0
    assert 0 < on.stats["power.household_unaffordable"] < off.stats["power.household_unaffordable"]


@pytest.mark.parametrize(
    ("offered", "short", "unaffordable"),
    [
        (500, 500, 0),  # 全部売れた: 届かなかった量はみな不足
        (600, 400, 50),  # 足りないうえに、料金が高くて 50 だけ売れ残った: 不足は不足のまま
        (1200, 0, 450),  # 足りている: 家計が払えずに買えなかった量
    ],
)
def test_what_counts_as_short_and_as_unaffordable(offered, short, unaffordable):
    """不足は、要る量に発電が足りない分。払えない分は、お金があれば売れ残った発電で足りた分（UI-89）。"""
    home = household("general")
    buyers = [
        _Buyer("fac:1", Payer("fac:1"), 200),
        _Buyer(home, Payer(home), 800, layer="general", curve=[(800, 1100)]),
    ]
    orders = [auction.Order(200, 1100, 5), auction.Order(350, 1000, 4)]  # 家計が払えるのは 350 まで
    result = auction.clear(orders, [auction.Order(offered, 900)], 1000, 1000, None)
    notice, got = {"home": 0, "unaffordable": 0, "short": 0}, {}
    Production._note_homes(notice, got, buyers, [0, 1], orders, result.bought, result)
    assert notice == {"home": 800, "short": short, "unaffordable": unaffordable}
    assert got == {"general": min(350, offered - 200)}


def test_a_shortage_stays_a_shortage_when_some_power_is_left_unsold(game, base):
    """発電が要る量に足りない島では、家計が払えずに発電が売れ残っても、足りない分を不足に数える。

    前は、発電が少しでも売れ残ると不足を 0 とし、届かなかった分をみな「払えない」に数えた
    （2026-12-28 に直した）。"""
    small = copy.deepcopy(base)
    for island in small.islands.values():
        for f in island.facilities:
            if f.kind.endswith("power_plant"):
                f.workers //= 2  # 人手が半分になり、発電は要る量に足りない
    stats = produce(game, small, settings(game, True, share=0.005))[0].stats
    need, offered, used = (stats[f"power.{k}"] for k in ("demand", "capacity", "used"))
    assert used < offered < need
    assert stats["power.short_supply"] == pytest.approx((need - offered) / need)
    assert stats["power.household_unaffordable"] > 0


@pytest.mark.parametrize("share", [0.15, 0.05, 0.02])
@pytest.mark.parametrize("tax", [None, 2000, 5000])
@pytest.mark.parametrize("economy", ["market", "mixed"])
def test_bill_stays_within_its_part_of_the_necessities(game, base, share, tax, economy):
    """どの値段で約定しても、層が払う額（消費税込み、どの送電網の分も合わせて）は、必需品の予算 ×
    household_necessity_share を超えない。"""
    island, budgets = produce(game, base, settings(game, True, share=share), economy, tax)
    paid = island.scratch.get("household_power", {})
    assert paid
    for layer, amount in paid.items():
        assert amount <= budgets[layer]
    for layer in island.economy.households:  # 取り置きは全部戻っている
        payer = Payer(household(layer))
        assert funds.available(island, payer) >= 0


@pytest.mark.parametrize("economy", ["market", "mixed"])
def test_the_budget_is_counted_like_the_market_stage(game, base, economy):
    """電気の予算は、市場の段が食べ物と衣料に使うのと同じ必需品の予算（使う額から小売りの取り分を
    除いた額で数える）の割合で、使う額の 6% の内。数えるだけで、島の状態は変えない。

    前は使う額の 3 割までで、発電の足りない島では電気代が必需品の予算をほぼ使い切り、食べ物の質を
    上げるお金が残らなかった（2026-12-30 に直した）。"""
    world = copy.deepcopy(base)
    island = next(i for i in world.islands.values() if i.regime["economy"] == economy)
    config = settings(game, True)
    ctx = dataclasses.replace(context(game, world, "production"), config=config)
    before = copy.deepcopy(island.economy), copy.copy(island.scratch.get(retail.PLANNED))
    budgets = Production._household_budgets(island, ctx)
    assert (island.economy, island.scratch.get(retail.PLANNED)) == before
    share = config.get("power.household_necessity_share")
    # 衣料の分と合わせても必需品の予算の 3 割より小さく、残りは食べ物に使える
    assert share + config.get("household.clothing.share") < 0.3
    tax = planning.rate_of(island, config, retail.good_of(config))
    for layer, h in island.economy.households.items():
        spend = consumption(island, layer, config, inflation(island.economy))
        planned = spend - Market._retail_keep(island, ctx, layer, spend, tax)
        assert 0 < planned < spend
        income = needs.real_income(island, config, planned, h["persons"])
        necessities = needs.necessity_budget(config, planned, income)
        assert budgets[layer] == pytest.approx(necessities * share, abs=1)
        assert 0 < budgets[layer] <= spend * 0.06


def test_a_layer_short_of_food_money_still_buys_some_power(game, base):
    """使う額が 1 ターンの食べ物の額に届かない層（失業手当のない島の失業者）も、電気は 0 にならず、
    同じ割合（使う額の 6% の内）まで買う。1 ターンの食べ物の額を先に全部除くと 0 になる。"""
    world = copy.deepcopy(base)
    island = next(i for i in world.islands.values() if i.regime["economy"] == "market")
    config, jobless = settings(game, True), island.economy.households["jobless"]
    jobless["income"] = [0]
    spend = consumption(island, "jobless", config, inflation(island.economy))
    assert 0 < spend < food_cost(island, game.defs, config, jobless["persons"])
    island, budgets = produce(game, world, config)
    assert 0 < budgets["jobless"] <= spend * 0.1
    assert 0 < island.stats["power.household.jobless"] < 1


def test_planned_islands_keep_the_ration(game, base):
    """計画経済の公定価格の島は今のまま（公定価格で要る量を注文し、配給で分ける）。"""
    off, _ = produce(game, base, settings(game, False), "planned")
    on, _ = produce(game, base, settings(game, True), "planned")
    assert on.scratch.get("household_power") == off.scratch.get("household_power")
    assert {k: v for k, v in on.stats.items() if k.startswith("power.")} == {
        k: v for k, v in off.stats.items() if k.startswith("power.")
    }


def test_the_curve_is_on_by_default(game, base):
    """既定は入。切なら前の1本の注文のまま（払える値段の内なら要る量を全部買う）。"""
    assert game.config.get("power.household_curve") is True
    default, _ = produce(game, base, game.config)
    on, _ = produce(game, base, settings(game, True))
    off, _ = produce(game, base, settings(game, False))
    assert default.scratch.get("household_power") == on.scratch.get("household_power")
    assert off.stats["power.household.general"] == 1


def test_band_steps_fill_the_gap_and_the_top_step_is_always_there():
    """値幅の中の段で、倍率の段の間の値段でも払える分を取りこぼさない。上端の段はいつも出す。"""
    want = 10_000
    band = (900, 1100)
    plain = elastic_orders(want, want, 900, 0.2, [0.5, 1.0, 2.0], band, 10**12, 0, 0)
    steps = elastic_orders(
        want, want, 900, 0.2, [0.5, 1.0, 2.0], band, 10**12, 0, 0, (900, 1000, 1100)
    )
    assert [lim for _, lim in plain] == [1100, 900]  # 2 倍の段は上端にまとまる
    assert [lim for _, lim in steps] == [1100, 1000, 900]  # 1000 で約定しても曲線どおり買う
    assert sum(q for q, lim in steps if lim >= 1000) == round(want * (1000 / 900) ** -0.2)
    # 真ん中がずっと安くても、上端の段は出る（電気は持ち越せない）
    top = elastic_orders(want, want, 100, 0.2, [0.5, 1.0, 3.0], band, 10**12, 0, 0, (900, 1100))
    assert top and top[0][1] == 1100 and 0 < top[0][0] < want
    # 予算で払える量より多くは買わない（どの段でも）
    tight = elastic_orders(want, want, 1000, 0.2, [1.0], band, 5_000, 0, 0, (900, 1000, 1100))
    total = 0
    for qty, limit in tight:
        total += qty
        assert total * limit // 1000 <= 5_000
