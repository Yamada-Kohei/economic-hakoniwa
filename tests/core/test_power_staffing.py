"""発電所は、送電網の買いたい量に決めた余裕を足した量を、同じ割合で受け持つように雇う（MK-57、
power.staffing、台帳 W-254）。

切の形（式 power_target）は、買いたい量 ÷ 傷みを引いた全部の力 + market.target_step を、傷みを引く
前の力に掛けて雇うので、傷んだ島ほど余分に雇い、売れない分の賃金で要る火力まで赤字になって閉じた。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger, nature
from hakoniwa_core.economy import Payer, facility_entity, funds, productivity
from hakoniwa_core.economy import plan as planning
from hakoniwa_core.game import load_game
from hakoniwa_core.modules import employment, labor, production
from tests.core.test_rules import add, home, make_island, run, with_economy


@pytest.fixture(scope="module")
def game():
    return load_game()


def _set(game, monkeypatch, enabled=True, **over):
    staffing = {"enabled": enabled, "reserve": 0.3} | over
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


def _island(game, economy="market", terrain=None):
    """傷んだ火力と水力が 1 つずつと、電気を使う工場 1 つの島。"""
    island = make_island(game, terrain)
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
        out += fac.outputs_of(game.defs, f)[power] * rate  # 産出量は生産性を掛けた量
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


def test_plants_staff_for_the_water_of_the_next_month(game, monkeypatch):
    """川の水が減る前のターンに、減る分まで火力が受け持つ（雇った人は次のターンに働く。今の月の水で
    数えると、乾季に入った月に、人も燃料も足りずに停電する）。"""
    made = {}
    for seen in (True, False):
        _set(game, monkeypatch)
        if not seen:
            monkeypatch.setattr(nature, "next_month_output", lambda *args: args[-1])
        ridge = {(x, y): "mountain" for x in range(2, 9) for y in (8, 9)}
        island, thermal, hydro = _island(game, terrain=ridge)
        island.ext[nature.CLIMATE] = "tropical"
        factory = island.facilities[2]
        factory.ext[fac.SIZE] = 4
        factory.workers = fac.workers_of(game.defs, factory)
        hydro.economy["ask"]["electricity"] = 1  # 水力から先に売れる
        hydro.ext[nature.LAKE] = 600  # 1 月は湖の水で平均の流れを出せ、2 月には空になる
        run(game, island, ["production"])  # 1 月
        now = hydro.ext[nature.FLOW]["release"]
        need = island.stats["power.demand"] * 1000 * 1.3  # 余裕 power.staffing.reserve まで
        nature.start_flow(island, game.defs, hydro, 2)
        assert hydro.ext[nature.FLOW]["release"] < now / 2
        productivity.update(island, game.defs, game.config, hydro)
        made[seen] = _makeable(game, (thermal, hydro)) / need
    assert made[True] == pytest.approx(1.0, abs=0.02)
    assert made[False] < 0.9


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


@pytest.mark.parametrize("mark", ["closing", "foreclosed"])
def test_a_closing_plant_is_not_counted(game, monkeypatch, mark):
    """閉鎖の途中と差し押さえで止まった発電所は力に数えず、残りの発電所が買いたい量と余裕を
    受け持つ（数えると、閉じ終わるまでほかの発電所が少なく雇って停電が続く）。"""
    _set(game, monkeypatch)
    island, thermal, hydro = _island(game)
    run(game, island, ["production"])
    both = thermal.economy["target"]
    island, thermal, hydro = _island(game)
    hydro.economy[mark] = {"since": 0} if mark == "foreclosed" else 1
    hydro.workers = 0
    run(game, island, ["production"])
    assert thermal.economy["target"] > both


HOME = "5,5"  # 発電所と工場が人を集める町


def _short_plant(game, wages, economy="market", accounting="self_supporting"):
    """要る 30 人のうち 24 人しか雇えなかった火力（賃金 1,000）と、同じ町から 40 人ずつ雇う工場
    （賃金は wages の順）。1 つの工場から 1 ターンに移るのは labor.poach_limit の 4 人まで。"""
    island = make_island(game)
    island.regime["economy"] = economy
    plant = add(island, "thermal_power_plant", 5, 6, accounting=accounting)
    rivals = [add(island, "machinery_plant", 5 + i, 4) for i in range(len(wages))]
    with_economy(game, island)
    for f in island.facilities:
        f.workers, f.economy["staff"] = 0, {}
    for f, wage in zip(rivals, wages, strict=True):
        f.workers = f.economy["wanted"] = 40
        f.economy |= {"wage": wage, "staff": {HOME: 40}}
    plant.workers = 24
    plant.economy |= {"wage": 1000, "wanted": 30, "staff": {HOME: 24}}
    return island, plant


@pytest.mark.parametrize(
    ("wages", "wage"),
    [
        ([990, 1045, 1100], 1100),  # 6 人には工場 2 つ。1,045 の工場の人は 5% 高ければ移る
        ([1100, 990, 1045], 1100),  # 並び順によらない
        ([900, 900, 1500], 948),  # 安い工場 2 つで足りる
        ([1045], 1100),  # 全部合わせても足りなければ、移る人が一番多くなる賃金
        ([], 0),
    ],
)
def test_wage_that_brings_the_missing_workers(game, wages, wage):
    island, plant = _short_plant(game, wages)
    ctx = SimpleNamespace(defs=game.defs, config=game.config)
    assert employment.wage_to_fill(island, ctx, plant) == wage
    plant.economy["wanted"] = 24
    assert employment.wage_to_fill(island, ctx, plant) == 0


def _paid(island):
    """施設の番号 → このターンに払った賃金（一般, 技術者）。"""
    return {
        f.id: (f.economy.get("wage", 0), f.economy.get("engineer_wage", 0))
        for f in island.facilities
    }


def _raised(game, monkeypatch, wages, over, **kw):
    """賃金の段の最後の見直しの後の、発電所の賃金。"""
    _set(game, monkeypatch, **over)
    island, plant = _short_plant(game, wages, **kw)
    ctx = SimpleNamespace(defs=game.defs, config=game.config)
    labor.Payroll._fill_plants(island, ctx, _paid(island))
    assert plant.economy.get("engineer_wage", 10**9) >= plant.economy["wage"]
    return plant.economy["wage"]


@pytest.mark.parametrize(
    ("over", "kw", "wage"),
    [
        ({"max_raise": 0.2}, {}, 1158),
        ({"max_raise": 0.1}, {}, 1100),  # 1 ターンの上げ幅の上限
        ({"max_raise": 0}, {}, 1000),
        ({"max_raise": 0.2, "enabled": False}, {}, 1000),
        ({"max_raise": 0.2}, {"economy": "planned"}, 1000),  # 国が賃金を決める島
        ({"max_raise": 0.2}, {"accounting": "treasury"}, 1158),
    ],
)
def test_a_short_plant_raises_its_wage_at_once(game, monkeypatch, over, kw, wage):
    monkeypatch.setattr(labor, "variable_profit", lambda *_: 10**9)
    assert _raised(game, monkeypatch, [1100, 1100], over, **kw) == wage


def test_a_plant_pays_only_what_it_earns(game, monkeypatch):
    """独立採算の発電所は変動費の利益が残る所まで。国庫直轄は公共の予算で払うので縛らない。"""
    plant = _short_plant(game, [])[1]
    workers = fac.workers_of(game.defs, plant) - fac.engineers_of(game.defs, plant)
    monkeypatch.setattr(labor, "variable_profit", lambda *_: 1030 * workers)
    over = {"max_raise": 0.2}
    assert _raised(game, monkeypatch, [1100, 1100], over) == 1030
    assert _raised(game, monkeypatch, [1100, 1100], over, accounting="treasury") == 1158


def test_two_short_plants_do_not_depend_on_their_order(game, monkeypatch):
    """人手の足りない発電所が 2 つあっても、どちらもこのターンに決まった賃金を見て上げるので、施設の
    並び順では変わらない（ネオンの見直し #10053）。"""
    _set(game, monkeypatch, max_raise=0.2)
    monkeypatch.setattr(labor, "variable_profit", lambda *_: 10**9)
    ctx = SimpleNamespace(defs=game.defs, config=game.config)
    found = []
    for swap in (False, True):
        island, plant = _short_plant(game, [1100])
        other = add(island, "thermal_power_plant", 6, 6, accounting="self_supporting")
        other.workers = 24
        other.economy |= {**plant.economy, "wage": 1010, "staff": {HOME: 24}}
        if swap:
            island.facilities.reverse()
        labor.Payroll._fill_plants(island, ctx, _paid(island))
        found.append((plant.economy["wage"], other.economy["wage"]))
    assert found[0] == found[1]
    assert found[0][0] > 1000 and found[0][1] > 1010


def test_the_missing_workers_come_the_next_month(game, monkeypatch):
    """失業者のいない町で人手の足りない火力は、賃金を 1 度上げると次のターンに要る人数がそろう。"""
    short = {}
    for limit in (0, 0.1):
        _set(game, monkeypatch, max_raise=limit)
        island = make_island(game)
        island.regime["economy"] = "market"
        home(game, island, 5, 5, 20000)
        kinds = ["thermal_power_plant", *["machinery_plant"] * 3]
        everyone = [
            add(island, kind, 4 + i, 6, accounting="self_supporting")
            for i, kind in enumerate(kinds)
        ]
        with_economy(game, island)
        for f in everyone:
            ledger.pay(island, ledger.GOV, facility_entity(f.id), 10**9, "capital_injection")
            f.stock = {good: [[0, 10**9]] for good in fac.recipe_of(game.defs, f)["inputs"]}
            f.workers = fac.workers_of(game.defs, f)
            f.economy |= {"wage": 1000, "target": fac.FULL, "staff": {HOME: f.workers}}
        plant = everyone[0]
        plant.workers = plant.economy["staff"][HOME] = plant.workers * 8 // 10
        tile = island.tile(5, 5)  # 町の働き手は、今の働き手とちょうど同じ人数
        jobs = sum(f.workers for f in everyone)
        while fac.labor_force(game.defs, island, tile, fac.labor_share(game.defs, island)) > jobs:
            tile.population -= 1
        run(game, island, ["employment", "payroll"])
        assert plant.workers < plant.economy["wanted"]
        run(game, island, ["employment"])
        short[limit] = plant.economy["wanted"] - plant.workers
    assert short[0] > 0
    assert short[0.1] == 0


# --- 技術者（4 版。power.staffing.engineers） -------------------------------------


def test_the_switches_are_on_by_default(game):
    assert game.config.get("power.staffing.enabled") is True
    assert game.config.get("power.staffing.engineers") is True
    assert employment.engineers_move(game.config)


@pytest.mark.parametrize(
    ("staffing", "moves"),
    [
        ({"enabled": True, "engineers": True}, True),
        ({"enabled": False, "engineers": True}, False),  # 発電所の雇い方が入のときだけ
        ({"enabled": True}, False),  # 切り替えのない古い設定
    ],
)
def test_engineers_move_only_with_the_staffing_of_plants(game, monkeypatch, staffing, moves):
    monkeypatch.setitem(game.config.get("power"), "staffing", staffing)
    assert employment.engineers_move(game.config) is moves


def _short_of_engineers(game, wages, economy="market", accounting="self_supporting"):
    """技術者の席 40 のうち 25 しか埋まらない火力（技術者の賃金 2,000）と、技術者を 50 人ずつ雇う
    工場（技術者の賃金は wages の順）。1 つの工場から 1 ターンに移るのは 5 人まで。"""
    island = make_island(game)
    island.regime["economy"] = economy
    plant = add(island, "thermal_power_plant", 5, 6, accounting=accounting)
    own = {"accounting": "self_supporting"}
    rivals = [add(island, "machinery_plant", 5 + i, 4, **own) for i in range(len(wages))]
    with_economy(game, island)
    for f in island.facilities:
        f.workers = 0
    for f, wage in zip(rivals, wages, strict=True):
        f.workers = 400
        f.economy |= {"wage": 1000, "engineer_wage": wage}
        f.economy |= {"engineers": 50, "engineers_wanted": 50}
    plant.workers = 385
    plant.economy |= {"wage": 1000, "engineer_wage": 2000, "wanted": 385}
    plant.economy |= {"engineers": 25, "engineers_wanted": 40}
    island.economy.workers[fac.ENGINEER] = 25 + 50 * len(wages)
    return island, plant, rivals


@pytest.mark.parametrize(
    ("wages", "wage"),
    [
        ([1900, 2090, 2200], 2316),  # 15 人には工場 3 つ。2,200 の工場の人は 5% 高ければ移る
        ([2200, 1900, 2090], 2316),  # 並び順によらない
        ([1800, 1800, 1800, 3000], 1895),  # 安い工場 3 つで足りる
        ([2090], 2200),  # 全部合わせても足りなければ、移る人が一番多くなる賃金
        ([], 0),
    ],
)
def test_wage_that_brings_the_missing_engineers(game, wages, wage):
    island, plant, _ = _short_of_engineers(game, wages)
    ctx = SimpleNamespace(defs=game.defs, config=game.config)
    assert employment.engineer_wage_to_fill(island, ctx, plant) == wage
    plant.economy["engineers"] = 40
    assert employment.engineer_wage_to_fill(island, ctx, plant) == 0


@pytest.mark.parametrize("gone", ["closing", "foreclosed", "occupied"])
def test_engineers_who_left_a_stopped_factory_are_not_counted(game, gone):
    """閉鎖中・差し押さえ・占領中の工場は、前にいた技術者の数が残っていても、移ってくる人がいない。"""
    island, plant, rivals = _short_of_engineers(game, [1000, 1900, 2090, 2200])
    ctx = SimpleNamespace(defs=game.defs, config=game.config)
    assert employment.engineer_wage_to_fill(island, ctx, plant) == 2200
    if gone == "occupied":
        rivals[0].ext[gone] = {"by": 2}
    else:
        rivals[0].economy[gone] = {"since": 1}
    assert not employment.hires(game.config, rivals[0])
    assert employment.engineer_wage_to_fill(island, ctx, plant) == 2316


@pytest.mark.parametrize(
    ("over", "kw", "wage"),
    [
        ({"max_raise": 0.2}, {}, 2316),
        ({"max_raise": 0.1}, {}, 2200),  # 1 ターンの上げ幅の上限
        ({"max_raise": 0}, {}, 2000),
        ({"max_raise": 0.2, "enabled": False}, {}, 2000),
        ({"max_raise": 0.2, "engineers": False}, {}, 2000),
        ({"max_raise": 0.2}, {"economy": "planned"}, 2000),  # 国が賃金を決める島
        ({"max_raise": 0.2}, {"accounting": "treasury"}, 2316),
    ],
)
def test_a_plant_raises_the_wage_of_its_engineers(game, monkeypatch, over, kw, wage):
    _set(game, monkeypatch, **{"engineers": True} | over)
    monkeypatch.setattr(labor, "variable_profit", lambda *_: 10**9)
    island, plant, _ = _short_of_engineers(game, [2200] * 3, **kw)
    ctx = SimpleNamespace(defs=game.defs, config=game.config)
    labor.Payroll._fill_plants(island, ctx, _paid(island))
    assert plant.economy["engineer_wage"] == wage
    assert plant.economy["wage"] == 1000  # 一般の席は埋まっているので、一般の賃金は変わらない


def test_a_plant_pays_its_engineers_only_what_it_earns(game, monkeypatch):
    _set(game, monkeypatch, max_raise=0.2, engineers=True)
    ctx = SimpleNamespace(defs=game.defs, config=game.config)
    for accounting, wage in (("self_supporting", 2100), ("treasury", 2316)):
        island, plant, _ = _short_of_engineers(game, [2200] * 3, accounting=accounting)
        profit = 100 * fac.engineers_of(game.defs, plant)
        monkeypatch.setattr(labor, "variable_profit", lambda *_, profit=profit: profit)
        labor.Payroll._fill_plants(island, ctx, _paid(island))
        assert plant.economy["engineer_wage"] == wage


def _assigned(game, monkeypatch, wages, engineers=True, economy="market", kinds=None):
    """雇用の段の技術者の割り当ての後の、(火力の技術者, 工場ごとの技術者)。"""
    _set(game, monkeypatch, engineers=engineers)
    island, plant, rivals = _short_of_engineers(game, wages, economy)
    for f, kind in zip(rivals, kinds or [], strict=False):
        f.kind = kind
        f.recipe = next(iter(game.defs.facilities[kind]["recipes"]))
    ctx = SimpleNamespace(defs=game.defs, config=game.config)
    plans = [(f, f.economy["wage"]) for f in (plant, *rivals)]
    seats = {f.id: f.economy["engineers_wanted"] for f, _ in plans}
    extra = {f.id: f.economy["engineer_wage"] - wage for f, wage in plans}
    payers = {f.id: Payer(facility_entity(f.id)) for f, _ in plans}
    money = {}
    for f, _ in plans:  # 技術者の席の上乗せの分は、雇用の段が席の数だけ取り置いてある
        ledger.pay(island, ledger.GOV, facility_entity(f.id), 10**6, "capital_injection")
        money[f.id] = funds.available(island, payers[f.id])
        funds.commit(island, payers[f.id], seats[f.id] * extra[f.id])
    out = employment.Employment()._assign_engineers(island, ctx, plans, seats)
    assert sum(out.values()) == 25 + 50 * len(wages)
    for f, _ in plans:  # 取り置きは、埋まった席の分だけが残る
        held = money[f.id] - funds.available(island, payers[f.id])
        assert held == out[f.id] * extra[f.id]
    return out[plant.id], [out[f.id] for f in rivals]


@pytest.mark.parametrize(
    ("wages", "kw", "plant", "rivals"),
    [
        ([1900, 1900, 1900, 1900], {}, 40, [45, 45, 45, 50]),  # 1 つから 1 割まで、足りたら止める
        ([1901, 1900, 2500], {}, 30, [50, 45, 50]),  # 5% 以上安い工場からだけ
        ([1900, 1800, 1700, 1600], {}, 40, [50, 45, 45, 45]),  # 安い工場から
        ([1900, 1900], {"engineers": False}, 25, [50, 50]),
        ([1900, 1900], {"economy": "planned"}, 25, [50, 50]),
        ([1900, 1900], {"kinds": ["thermal_power_plant"]}, 30, [50, 45]),  # 発電所からは移らない
    ],
)
def test_engineers_move_to_a_short_plant(game, monkeypatch, wages, kw, plant, rivals):
    assert _assigned(game, monkeypatch, wages, **kw) == (plant, rivals)


def test_engineers_come_back_after_retiring(game, monkeypatch):
    """大学のない国で技術者が引退していっても、発電所の席は、賃金を上げてほかの工場から埋める。"""
    share = {}
    for engineers in (False, True):
        _set(game, monkeypatch, max_raise=0.1, engineers=engineers)
        island = make_island(game)
        island.regime["economy"] = "market"
        home(game, island, 5, 5, 20000)
        kinds = ["thermal_power_plant", *["machinery_plant"] * 3]
        everyone = [
            add(island, kind, 4 + i, 6, accounting="self_supporting")
            for i, kind in enumerate(kinds)
        ]
        with_economy(game, island)
        for f in everyone:
            ledger.pay(island, ledger.GOV, facility_entity(f.id), 10**10, "capital_injection")
            f.stock = {good: [[0, 10**9]] for good in fac.recipe_of(game.defs, f)["inputs"]}
            f.workers = fac.workers_of(game.defs, f)
            f.economy |= {"wage": 1000, "target": fac.FULL, "staff": {HOME: f.workers}}
            f.economy["engineers"] = fac.engineers_of(game.defs, f)
        plant = everyone[0]
        plant.economy["engineers"] = plant.economy["engineers"] // 2  # 半分が引退した
        island.economy.workers[fac.ENGINEER] = sum(f.economy["engineers"] for f in everyone)
        for _ in range(4):
            run(game, island, ["employment", "payroll"])
        share[engineers] = plant.economy["engineers"] / plant.economy["engineers_wanted"]
    assert share[False] <= 0.55
    assert share[True] >= 0.95
