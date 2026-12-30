"""LB-50（power.owners_keep_food、W-238 の残りの 2 回目）: 資本家階級は電気代を、手元のお金から
層の1ターンの食べ物の額を残した残りで払う。3 版（2026-12-21）から、残す額は市場の段と同じ見方
（今の値段の値幅の上端、前のターンの市場の段の層の取り分の内で一番安く満たす献立。市場の段の
owners_food_keep）で数え、統計 power.owners_keep_food は残したために電気の取り置きから削った額。

生産の段（電気代）は市場の段（食べ物）より前で、資本家階級の所得は市場の段より後に入る。切では、
預金が使う額の見込みより少ないと電気代が食べ物の額まで使い、飢えた（記録だけの回し
w238-owners-why-1220 の入・種 2 の島 26、T210〜213）。"""

from __future__ import annotations

import copy
import dataclasses

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger
from hakoniwa_core.economy import OWNERS, household
from hakoniwa_core.economy.households import food_cost
from hakoniwa_core.modules.market import OWNERS_FOOD_CAPS, owners_food_keep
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


def produce(game, base, config, extra, economy="market", prepare=None):
    """島を写し、資本家階級の預金を「残す食べ物の額（owners_food_keep）+ extra」にして生産の段だけを
    回す。prepare(島) は回す前に島を直す。(島, 残す額, 回した後の資本家階級の預金) を返す。"""
    world = copy.deepcopy(base)
    island = next(i for i in world.islands.values() if i.regime["economy"] == economy)
    if prepare is not None:
        prepare(island)
    island.stats = {}
    island.scratch.pop("household_power", None)  # 前のターンの払った額
    owners = household(OWNERS)
    ctx = dataclasses.replace(context(game, world, "production"), config=config)
    food = owners_food_keep(island, ctx)
    money = ledger.money(island, owners)
    target = food + extra
    if money > target:
        ledger.pay(island, owners, ledger.GOV, money - target, "subsidy")
    elif money < target:
        ledger.pay(island, ledger.GOV, owners, target - money, "subsidy")
    Production().run_island(island, ctx)
    return island, food, ledger.money(island, owners)


def test_switch_is_on_by_default(game):
    assert game.config.get("power.owners_keep_food") is True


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
    # 残したために電気の取り置きから削った額: 切で電気に払った額以上で、残す額まで（3 版）
    assert food - after_off <= on.stats["power.owners_keep_food"] <= food
    assert "power.owners_keep_food" not in off.stats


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
    assert "power.owners_keep_food" not in on.stats  # 削った額がなければ数えない（3 版）


def test_other_layers_keep_their_power(game, base):
    """ほかの層の電気の買い方は変えない（同じ網で約定する値段が同じなら、届く割合も同じ）。"""
    off, _, _ = produce(game, base, settings(game, False), 0)
    on, _, _ = produce(game, base, settings(game, True), 0)
    for layer in ("general", "engineers"):
        key = f"power.household.{layer}"
        if key in off.stats:
            assert on.stats[key] == off.stats[key]


# --- 3 版（2026-12-21、ネオンの見直し #9563 の 2・4）--------------------------------------------


def test_planned_islands_with_official_power_prices_are_left_alone(game, base):
    """計画経済の公定価格の島は、入でも電気の買い方を変えない（市場の段より前に払う電気代も公定
    価格で、配給の順位で分ける）。資本家階級のいない島なので、市場経済の島の層を写して置く。"""
    donor = next(i for i in base.islands.values() if i.regime["economy"] == "market")

    def with_owners(island):
        island.economy.households[OWNERS] = copy.deepcopy(donor.economy.households[OWNERS])

    off, food, after_off = produce(game, base, settings(game, False), 0, "planned", with_owners)
    on, _, after_on = produce(game, base, settings(game, True), 0, "planned", with_owners)
    assert food > 0
    assert on.stats.get("power.household.owners") == off.stats.get("power.household.owners")
    assert after_on == after_off
    assert "power.owners_keep_food" not in on.stats


def test_keep_is_the_cheapest_food_at_the_top_of_the_band(game, base):
    """残す額は、売りの量の縛りがなければ、一番安い食料を今の値段の値幅の上端（市場の段の家計の
    指値。値段の 1.1 倍）で買う額（2 版は前の値段の 1.0 倍の food_cost）。"""
    world = copy.deepcopy(base)
    island = next(i for i in world.islands.values() if i.regime["economy"] == "market")
    island.economy.ext.pop(OWNERS_FOOD_CAPS, None)
    ctx = context(game, world, "production")
    keep = owners_food_keep(island, ctx)
    food = food_cost(island, game.defs, game.config, island.economy.households[OWNERS]["persons"])
    assert food * 1.09 <= keep <= food * 1.11


def test_keep_follows_last_turns_share_of_the_food_on_sale(game, base):
    """前のターンの市場の段の取り分に一番安い食料がなければ、ほかの食料で満たす額を残す（売りに出た
    魚が足りず穀物で買った independent 種 2 の島 5 の T12 の形）。"""
    world = copy.deepcopy(base)
    island = next(i for i in world.islands.values() if i.regime["economy"] == "market")
    ctx = context(game, world, "production")
    prices = island.economy.prices
    foods = [g for g, d in game.defs.goods.items() if "food" in d and prices.get(g, 0) > 0]
    cheapest = min(foods, key=lambda g: (prices[g] / game.defs.goods[g]["food"]["nutrition"], g))
    prices[cheapest] = prices[cheapest] * 8 // 10  # 運賃の差で一番安い食料が替わらないようにする
    plenty = 10**15
    island.economy.ext[OWNERS_FOOD_CAPS] = {g: plenty for g in foods}
    whole = owners_food_keep(island, ctx)
    island.economy.ext[OWNERS_FOOD_CAPS] = {g: plenty for g in foods if g != cheapest}
    without = owners_food_keep(island, ctx)
    island.economy.ext.pop(OWNERS_FOOD_CAPS)
    assert owners_food_keep(island, ctx) == whole  # 記録がなければ縛りなし
    assert without > whole


@pytest.mark.parametrize("on", [False, True])
def test_market_records_the_owners_share_only_when_on(game, base, monkeypatch, on):
    """入のときだけ、市場の段が資本家階級の食料の取り分を次のターンのために残す（切は状態を変えない）。"""
    monkeypatch.setitem(game.config.get("power"), "owners_keep_food", on)
    world = copy.deepcopy(base)
    for island in world.islands.values():  # base は既定（入）で回した世界なので、前の分を消しておく
        island.economy.ext.pop(OWNERS_FOOD_CAPS, None)
    run(game, world, 1)
    for island in world.islands.values():
        h = island.economy.households.get(OWNERS)
        recorded = island.economy.ext.get(OWNERS_FOOD_CAPS)
        if not on or h is None:
            assert recorded is None
            continue
        assert recorded and all(q > 0 for q in recorded.values())


def test_kept_on_grid_counts_only_what_each_grid_cut():
    """統計の数え方（ネオンの確かめ #9595）: 送電網ごとに、その網の注文の直前の使えるお金で数え、
    前の網までに削った額を持ち回る。どの網でも削らなければ 0 で、削った額の和は残す額を超えない。
    送電網が 1 つなら前の数え方 min(D, A) − min(D, max(0, A − K)) と同じ。"""
    from hakoniwa_core.modules.production import _kept_on_grid

    # 網が 2 つ: 初め 1000・残す額 400・網ごとに 500 を頼み、網 1 で 100 を払って残りの取り置き
    # が戻る
    first = _kept_on_grid(0, 1000, 500, 400)
    second = _kept_on_grid(first, 900, 500, 400)
    # 前は初めのお金と注文の合計で min(1000, 1000) − min(1000, 600) = 400 と数えた
    assert first == second == 0
    # どちらの網でも削る: 初め 500・残す額 400・網ごとに 300 を頼み、網 1 で 100 を払う
    first = _kept_on_grid(0, 500, 300, 400)
    second = _kept_on_grid(first, 400, 300, 400)
    assert (first, second) == (200, 200)
    assert first + second <= 400
    for avail, wanted, keep in ((1000, 500, 400), (500, 800, 400), (300, 200, 400), (0, 100, 50)):
        old = min(wanted, avail) - min(wanted, max(0, avail - keep))
        assert _kept_on_grid(0, avail, wanted, keep) == old


def test_kept_on_grid_when_the_cash_is_below_the_keep_from_the_start():
    """境目（ネオンの確かめ #9617）: 初めから手元のお金 300 が残す額 400 に届かず、送電網 3 つが
    それぞれ 200 を頼む。どの網でも買えず取り置きが戻るので使えるお金は 300 のまま、削った額は
    200・100・0 で、和は手元のお金 300（残す額 400 や頼んだ額の和 600 ではない）。"""
    from hakoniwa_core.modules.production import _kept_on_grid

    done, cuts = 0, []
    for _ in range(3):
        cut = _kept_on_grid(done, 300, 200, 400)
        cuts.append(cut)
        done += cut
    assert cuts == [200, 100, 0]
    assert done == 300


@pytest.mark.parametrize("curve", [False, True])
@pytest.mark.parametrize("short", [False, True])
def test_two_grids_cut_no_more_than_the_cash_and_the_keep(game, base, monkeypatch, curve, short):
    """送電網が 2 つの島を生産の段に通す（ネオンの確かめ #9617）: 2 つ目の網の分を足しても、削った額
    （power.owners_keep_food）は手元のお金と残す額を超えない。島の住宅を半分ずつ 2 つの網に分け、
    手元のお金はちょうど残す額か、切で払う電気代の 4 分の 1（1 つの網の頼む額にも届かない。前の網で
    削った分を持ち回らなければ、2 つの網で手元のお金の 2 倍を削ったと数える）。"""
    housing = fac.housing_kind(game.config)
    grids = Production.__dict__["_grids"].__func__
    split_used = []

    def split(island, defs):
        grid_of = grids(island, defs)
        homes = sorted((f.x, f.y) for f in island.facilities if f.kind == housing and fac.on_map(f))
        cut = homes[len(homes) // 2]
        out = {pos: g * 2 + (pos >= cut) for pos, g in grid_of.items()}
        split_used.append({out[pos] for pos in homes})
        return out

    monkeypatch.setattr(Production, "_grids", staticmethod(split))
    _, food, _ = produce(game, base, settings(game, False, curve), 0)
    plenty = 100 * food
    _, _, after_off = produce(game, base, settings(game, False, curve), plenty)
    bill = food + plenty - after_off  # 切で払う電気代（2 つの網の和）
    assert bill > 0
    extra = bill // 4 - food if short else 0
    on, keep, after_on = produce(game, base, settings(game, True, curve), extra)
    assert all(len(used) >= 2 for used in split_used)  # 住宅が 2 つの網にある
    cash = keep + extra
    cut = on.stats["power.owners_keep_food"]
    assert 0 < cut <= min(cash, keep)
    assert after_on == cash  # 残す額に届かない手元のお金は電気に使わない
