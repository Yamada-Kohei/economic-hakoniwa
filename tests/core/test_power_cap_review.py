"""標準の計画の電気料金の上限の見直し（GT-51、台帳 9b の W-254。切り替え
autoplan.power_cap_review、2026-12-30 から既定で入）: 標準の計画が付けた上限を、民営の発電所が
建てられる島で 1 年に 1 度まで、新しい火力の原価に合わせて上げ下げする。"""

from __future__ import annotations

import pytest

from hakoniwa_core import autoplan
from hakoniwa_core.dates import TURNS_PER_YEAR
from hakoniwa_core.economy.prices import initial_prices, unit_cost
from hakoniwa_core.exploration import base_resources
from hakoniwa_core.game import load_game
from hakoniwa_core.modules.firms import average_prices
from hakoniwa_core.state.generate import generate_world

THERMAL = "thermal_power_plant"


@pytest.fixture(scope="module")
def game():
    return load_game()


@pytest.fixture
def world(game):
    world = generate_world(1, 6, game.config, game.defs)
    game.engine.run_turn(world)
    return world


@pytest.fixture
def on(game, monkeypatch):
    monkeypatch.setitem(game.config.raw["autoplan"], "power_cap_review", True)


def _of(world, economy):
    return next(i for i in world.islands.values() if i.regime["economy"] == economy)


def _power(game):
    return game.config.get("power.good")


def _floor(game, island):
    initial = initial_prices(game.defs, game.config, base_resources(island))[_power(game)]
    return int(initial * autoplan.POWER_CAP)


def _short_at(game, island, cap, hits=6, turns=6):
    """直近 turns ターンの電気の値段を上限にし、そのうち hits ターンは売れた量を買いたい量の
    8 割にする。"""
    power = _power(game)
    island.economy.price_history[power] = [cap] * turns
    island.economy.finance.setdefault("demand", {})[power] = [1000] * turns
    island.economy.finance.setdefault("sold", {})[power] = [800] * hits + [1000] * (turns - hits)


def _capped(game, island, cap=None):
    cap = _floor(game, island) if cap is None else cap
    island.policy.price_cap[_power(game)] = cap
    return cap


def test_the_switch_is_on_by_default(game):
    assert game.config.get("autoplan.power_cap_review") is True


def test_off_keeps_the_first_cap(game, world, monkeypatch):
    """切なら今までどおり 1 度だけ（上限を付けた後は見直さない）。"""
    island = _of(world, "market")
    cap = _capped(game, island)
    _short_at(game, island, cap)
    monkeypatch.setitem(game.config.raw["autoplan"], "power_cap_review", False)
    monkeypatch.setattr(autoplan, "_thermal_cost", lambda *a, **k: cap * 10)
    assert autoplan._price_cap_order(island, game.defs, game.config, 100) is None


def test_the_first_cap_is_the_same_with_the_switch_on(game, world, on):
    """上限がまだなければ、入でも今までどおり初めの値段の 2 倍を付ける。"""
    island = _of(world, "market")
    power = _power(game)
    island.policy.price_cap.pop(power, None)
    floor = _floor(game, island)
    island.economy.prices[power] = floor + 1
    got = autoplan._price_cap_order(island, game.defs, game.config, 100)
    assert got == ("set_price_cap", {"good": power, "price": floor})


def test_raises_to_the_thermal_cost_when_short_at_the_cap(game, world, on, monkeypatch):
    island = _of(world, "market")
    cap = _capped(game, island)
    _short_at(game, island, cap)
    cost = cap  # 見直しの値 = 原価 × 1.2 × 1.25 = 上限の 1.5 倍
    monkeypatch.setattr(autoplan, "_thermal_cost", lambda *a, **k: cost)
    target = int(cost * game.config.get("firms.cost_ratio") * autoplan.POWER_CAP_ROOM)
    got = autoplan._price_cap_order(island, game.defs, game.config, 100)
    assert got == ("set_price_cap", {"good": _power(game), "price": target})
    assert island.ext[autoplan.POWER_CAP_KEY] == [100, target, cap]


def test_one_review_raises_at_most_the_step(game, world, on, monkeypatch):
    island = _of(world, "market")
    cap = _capped(game, island)
    _short_at(game, island, cap)
    monkeypatch.setattr(autoplan, "_thermal_cost", lambda *a, **k: cap * 10)
    got = autoplan._price_cap_order(island, game.defs, game.config, 100)
    assert got[1]["price"] == int(cap * autoplan.POWER_CAP_STEP)


def test_reviews_once_a_year(game, world, on, monkeypatch):
    island = _of(world, "market")
    cap = _capped(game, island)
    _short_at(game, island, cap)
    monkeypatch.setattr(autoplan, "_thermal_cost", lambda *a, **k: cap * 10)
    first = autoplan._price_cap_order(island, game.defs, game.config, 100)[1]["price"]
    _capped(game, island, first)  # 命令が通った後
    _short_at(game, island, first)
    later = 100 + TURNS_PER_YEAR
    assert autoplan._price_cap_order(island, game.defs, game.config, later - 1) is None
    again = autoplan._price_cap_order(island, game.defs, game.config, later)
    assert again[1]["price"] == int(first * autoplan.POWER_CAP_STEP)


def test_a_review_that_gave_way_to_another_policy_is_tried_again(game, world, on, monkeypatch):
    """1 ターンに出す政策の命令は 1 つだけ。見直しの命令がほかの政策に譲って通らなかったターンは、
    上限が前の値のままなので、1 年待たずに次のターンにもう一度見る（前は「遊ぶ人が替えた上限」と
    読み違え、見直しがずっと止まった）。"""
    island = _of(world, "market")
    cap = _capped(game, island)
    _short_at(game, island, cap)
    monkeypatch.setattr(autoplan, "_thermal_cost", lambda *a, **k: cap * 10)
    first = autoplan._price_cap_order(island, game.defs, game.config, 100)
    assert first is not None
    assert autoplan._price_cap_order(island, game.defs, game.config, 101) == first
    # 2 度目の見直し（前の見直しは通っている）が譲ったときも同じ
    raised = _capped(game, island, first[1]["price"])
    _short_at(game, island, raised)
    second = autoplan._price_cap_order(island, game.defs, game.config, 101 + TURNS_PER_YEAR)
    assert second[1]["price"] > raised
    later = 102 + TURNS_PER_YEAR
    assert autoplan._price_cap_order(island, game.defs, game.config, later) == second
    # 遊ぶ人が別の値に替えたら、もう触らない
    _capped(game, island, raised + 7)
    _short_at(game, island, raised + 7)
    assert autoplan._price_cap_order(island, game.defs, game.config, later + 100) is None


def test_needs_shortage_turns_at_the_cap(game, world, on, monkeypatch):
    """上限に張り付いて足りないターンが firms.shortage_turns（3）に届かなければ上げない。"""
    island = _of(world, "market")
    cap = _capped(game, island)
    monkeypatch.setattr(autoplan, "_thermal_cost", lambda *a, **k: cap * 10)
    _short_at(game, island, cap, hits=2)
    assert autoplan._price_cap_order(island, game.defs, game.config, 100) is None
    _short_at(game, island, cap, hits=3)
    assert autoplan._price_cap_order(island, game.defs, game.config, 100) is not None


def test_a_price_below_the_cap_is_not_a_shortage_at_the_cap(game, world):
    island = _of(world, "market")
    power = _power(game)
    cap = _capped(game, island)
    _short_at(game, island, cap)
    island.economy.price_history[power] = [int(cap * 0.9)] * 6  # 上限の 95% に届かない
    assert not autoplan._short_at_cap(island, game.config, power, cap)
    island.economy.price_history[power] = [int(cap * autoplan.POWER_CAP_NEAR) + 1] * 6
    assert autoplan._short_at_cap(island, game.config, power, cap)
    island.economy.finance["demand"][power] = []
    assert not autoplan._short_at_cap(island, game.config, power, cap)  # 記録がまだない


def test_waits_for_a_state_power_plant_being_built(game, world, on, monkeypatch):
    island = _of(world, "market")
    cap = _capped(game, island)
    _short_at(game, island, cap)
    monkeypatch.setattr(autoplan, "_thermal_cost", lambda *a, **k: cap * 10)
    monkeypatch.setattr(autoplan, "_power_site", lambda *a, **k: True)
    assert autoplan._price_cap_order(island, game.defs, game.config, 100) is None


def test_power_site_sees_only_a_state_power_plant_under_construction(game, world):
    island = _of(world, "mixed")  # 混合経済の発電所は国が持つ
    power = _power(game)
    plant = next(f for f in island.facilities if f.kind == THERMAL)
    assert plant.owner == "state" and plant.built
    assert not autoplan._power_site(island, game.defs, power)
    plant.built = False
    assert autoplan._power_site(island, game.defs, power)
    plant.owner = "private"
    assert not autoplan._power_site(island, game.defs, power)


def test_lowers_when_the_cost_falls_but_not_below_the_first_cap(game, world, on, monkeypatch):
    island = _of(world, "market")
    floor = _floor(game, island)
    raised = int(floor * 1.4)
    _capped(game, island, raised)
    island.ext[autoplan.POWER_CAP_KEY] = [0, raised, floor]
    _short_at(game, island, raised, hits=0)  # 足りている
    monkeypatch.setattr(autoplan, "_thermal_cost", lambda *a, **k: floor / 10)
    got = autoplan._price_cap_order(island, game.defs, game.config, TURNS_PER_YEAR)
    assert got[1]["price"] == floor
    # 少しの下がり（5% 以内）では下げない
    _capped(game, island, raised)
    island.ext[autoplan.POWER_CAP_KEY] = [0, raised, floor]
    ratio = game.config.get("firms.cost_ratio") * autoplan.POWER_CAP_ROOM
    monkeypatch.setattr(autoplan, "_thermal_cost", lambda *a, **k: raised * 0.97 / ratio)
    assert autoplan._price_cap_order(island, game.defs, game.config, TURNS_PER_YEAR) is None


def test_does_not_lower_while_short(game, world, on, monkeypatch):
    island = _of(world, "market")
    floor = _floor(game, island)
    raised = int(floor * 1.4)
    _capped(game, island, raised)
    island.ext[autoplan.POWER_CAP_KEY] = [0, raised, floor]
    _short_at(game, island, raised)
    monkeypatch.setattr(autoplan, "_thermal_cost", lambda *a, **k: floor / 10)
    assert autoplan._price_cap_order(island, game.defs, game.config, TURNS_PER_YEAR) is None


def test_a_cap_the_player_set_is_left_alone(game, world, on, monkeypatch):
    island = _of(world, "market")
    cap = _capped(game, island, _floor(game, island) + 7)  # 命令で替えた上限
    _short_at(game, island, cap)
    monkeypatch.setattr(autoplan, "_thermal_cost", lambda *a, **k: cap * 10)
    assert autoplan._price_cap_order(island, game.defs, game.config, 100) is None


@pytest.mark.parametrize("economy", ["planned", "mixed"])
def test_islands_where_private_firms_cannot_build_power_plants_are_left_alone(
    game, world, on, economy, monkeypatch
):
    """計画経済は公定価格、混合経済の発電所は国が持つ（regimes.yaml の state_owned）ので
    見直さない（燃料が手に入っても）。"""
    island = _of(world, economy)
    cap = _capped(game, island)
    _short_at(game, island, cap)
    monkeypatch.setattr(autoplan.trade_traders, "imported", lambda *a, **k: {"coal", "fuel"})
    assert autoplan._thermal_cost(island, game.defs, game.config, _power(game)) is None
    assert autoplan._price_cap_order(island, game.defs, game.config, 100) is None


def test_a_planned_island_is_left_alone_even_with_a_thermal_cost(game, world, on, monkeypatch):
    """計画経済の電気は公定価格で、上限は効かない（production の段）ので見直さない。"""
    island = _of(world, "planned")
    cap = _capped(game, island)
    _short_at(game, island, cap)
    monkeypatch.setattr(autoplan, "_thermal_cost", lambda *a, **k: cap * 10)
    assert autoplan._price_cap_order(island, game.defs, game.config, 100) is None


def test_thermal_cost_is_the_private_entry_cost_of_the_cheapest_fuel_at_hand(
    game, world, monkeypatch
):
    """民営の参入が値段の合図に使うのと同じ原価（直近の平均の値段・平均賃金の unit_cost）で、燃料を
    島で作っているか商社が輸入している作り方だけを見る。"""
    island = _of(world, "market")
    power = _power(game)
    recipes = game.defs.facilities[THERMAL]["recipes"]
    prices = average_prices(island, game.config.get("firms.price_turns"))
    wage = island.economy.average_wage

    def cost(rname):
        return unit_cost(game.defs, game.config, THERMAL, recipes[rname], prices, wage)

    monkeypatch.setattr(autoplan, "_made", lambda *a, **k: set())
    monkeypatch.setattr(autoplan.trade_traders, "imported", lambda *a, **k: set())
    assert autoplan._thermal_cost(island, game.defs, game.config, power) is None
    monkeypatch.setattr(autoplan.trade_traders, "imported", lambda *a, **k: {"coal"})
    assert autoplan._thermal_cost(island, game.defs, game.config, power) == cost("default")
    monkeypatch.setattr(autoplan.trade_traders, "imported", lambda *a, **k: {"coal", "fuel"})
    got = autoplan._thermal_cost(island, game.defs, game.config, power)
    assert got == min(cost("default"), cost("fuel"))
    # 石炭が高ければ、後に並ぶ作り方（燃料油）の原価
    prices["coal"] = prices["coal"] * 100
    monkeypatch.setattr(autoplan, "average_prices", lambda *a, **k: dict(prices))
    assert cost("fuel") < cost("default")
    assert autoplan._thermal_cost(island, game.defs, game.config, power) == cost("fuel")


def test_the_order_runs_through_the_game_orders(game, world, on, monkeypatch):
    """出した命令が、ゲームの命令としてそのまま通る（遊ぶ人と同じ命令）。"""
    island = _of(world, "market")
    cap = _capped(game, island)
    _short_at(game, island, cap)
    monkeypatch.setattr(autoplan, "_thermal_cost", lambda *a, **k: cap)
    order = autoplan._price_cap_order(island, game.defs, game.config, world.turn)
    autoplan.queue_orders(island, [order])
    game.engine.run_turn(world)
    assert island.policy.price_cap[_power(game)] == order[1]["price"]
    assert "price_cap_set" in [e.kind for e in island.log]
