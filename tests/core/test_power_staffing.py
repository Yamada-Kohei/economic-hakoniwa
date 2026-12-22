"""発電所は、送電網の買いたい量に決めた余裕を足した量を、同じ割合で受け持つように雇う（MK-57、
power.staffing、台帳 W-254）。

切の形（式 power_target）は、買いたい量 ÷ 傷みを引いた全部の力 + market.target_step を、傷みを引く
前の力に掛けて雇うので、傷んだ島ほど余分に雇い、売れない分の賃金で要る火力まで赤字になって閉じた。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core import stops
from hakoniwa_core.economy import plan as planning
from hakoniwa_core.game import load_game
from hakoniwa_core.modules import production
from tests.core.test_rules import add, make_island, run, with_economy


@pytest.fixture(scope="module")
def game():
    return load_game()


def _set(game, monkeypatch, enabled=True, **over):
    staffing = {"enabled": enabled, "reserve": 0.3, "recruit": 1.5} | over
    monkeypatch.setitem(game.config.get("power"), "staffing", staffing)


@pytest.mark.parametrize(
    ("demand", "plants", "reserve", "level"),
    [
        (1000, [(1000, 1000), (1000, 1000)], 0.0, 500),
        (1000, [(1000, 1000), (1000, 1000)], 0.3, 650),
        # 傷みは 1 回だけ数える: 半分まで傷んだ発電所も、同じ割合で足りるなら同じ割合
        (1000, [(1000, 500), (1000, 1000)], 0.0, 500),
        # 足りなければ、傷んだ発電所は動ける所まで、残りをほかが受け持つ
        (1200, [(1000, 500), (1000, 1000)], 0.0, 700),
        (3000, [(1000, 500), (1000, 1000)], 0.0, 1000),
        (0, [(1000, 1000)], 0.3, 100),  # 買い手がいなくても market.target_step は残す
        (1000, [], 0.3, 1000),  # 数えられる発電所がない
    ],
)
def test_level(game, monkeypatch, demand, plants, reserve, level):
    _set(game, monkeypatch, reserve=reserve)
    ctx = SimpleNamespace(config=game.config)
    assert production.power_level(demand, plants, ctx) == level


def _island(game, economy="market"):
    """傷んだ火力と水力が 1 つずつと、電気を使う工場 1 つの島。"""
    island = make_island(game)
    island.regime["economy"] = economy
    thermal = add(island, "thermal_power_plant", 5, 6, stock={"coal": 800000})
    hydro = add(island, "hydro_power_plant", 6, 6)
    add(
        island,
        "machinery_plant",
        6,
        5,
        stock={"steel": 800000},
        owner="private",
        accounting="self_supporting",
    )
    with_economy(game, island, groundwork=True)
    for f in island.facilities:
        f.workers = fac.workers_of(game.defs, f)
    for f in (thermal, hydro):
        f.economy["target"] = fac.FULL
        f.economy["condition"] = 800
    return island, thermal, hydro


def _makeable(game, plants):
    """次のターンに、操業目標のとおり雇えたときに出せる量。"""
    power = game.config.get("power.good")
    out = 0.0
    for f in plants:
        rate = min(f.economy["target"], fac.equipment_cap(f)) / fac.FULL
        out += fac.outputs_of(game.defs, f)[power] * fac.productivity_of(f) / fac.FULL * rate
    return out


def test_plants_share_the_demand_and_the_reserve(game, monkeypatch):
    made = {}
    for reserve in (None, 0.0, 0.3):
        _set(game, monkeypatch, reserve is not None, reserve=reserve or 0.0)
        island, thermal, hydro = _island(game)
        run(game, island, ["production"])
        assert thermal.economy["target"] == hydro.economy["target"] < fac.equipment_cap(hydro)
        made[reserve] = _makeable(game, (thermal, hydro))
    assert made[0.3] / made[0.0] == pytest.approx(1.3, abs=0.01)
    assert made[None] > made[0.3]  # 切は、傷みを二重に見込んで余分に雇う


def test_official_prices_keep_the_old_rule(game, monkeypatch):
    """計画経済の公定価格の島は、切り替えによらず前の形のまま。"""
    targets = []
    for enabled in (False, True):
        _set(game, monkeypatch, enabled)
        island, thermal, _ = _island(game, "planned")
        planning.start(island, game.config, 0)
        run(game, island, ["production"])
        targets.append(thermal.economy["target"])
    assert targets[0] == targets[1]


def test_a_plant_short_of_workers_recruits_more(game, monkeypatch):
    """人がいなくて雇えなかった発電所だけ、雇えた割合で割り戻して多めに募集する（1.5 倍まで）。"""
    _set(game, monkeypatch)
    ctx = SimpleNamespace(config=game.config, defs=game.defs)
    _, thermal, _ = _island(game)
    whole = fac.workers_of(game.defs, thermal)

    def after(hired, cause):
        thermal.workers = whole * hired // 1000
        return production.recruited(production._Run(thermal, None, 0, cause), 500, ctx)

    thermal.economy.update(target=500, condition=1000)
    assert after(400, stops.WORKERS) == 625
    assert after(250, stops.WORKERS) == 750  # 上限
    assert after(0, stops.WORKERS) == 750
    assert after(500, stops.WORKERS) == 500
    assert after(400, stops.WAGES) == 500  # 賃金を払うお金がない


def test_a_halted_plant_is_covered_by_the_others(game, monkeypatch):
    """災害で止まった発電所は力に数えず、動いている発電所が買いたい量と余裕を受け持つ。"""
    _set(game, monkeypatch)
    island, thermal, hydro = _island(game)
    run(game, island, ["production"])
    both = thermal.economy["target"]
    island, thermal, hydro = _island(game)
    hydro.ext["halted_until"] = 10**6
    run(game, island, ["production"])
    assert thermal.economy["target"] > both
