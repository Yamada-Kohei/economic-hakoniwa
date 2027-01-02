"""病院（PO-76・GT-61。台帳 W-510。切り替え population.health.enabled、既定は切）。

国が年の予算の医療費で動かす病院が、届く範囲に住む人を受け持ち、届いたマスの亡くなる割合（飢えは
別）を下げる。届いた割合は、病院ごとに受け持てる人数を近くの人の数で割って、マスごとに足す。
"""

from __future__ import annotations

import copy
import dataclasses
import math

import pytest

from hakoniwa_core import autoplan, ledger, scale, stops
from hakoniwa_core import facilities as fac
from hakoniwa_core.config import default_config_path, load_config
from hakoniwa_core.dates import TURNS_PER_YEAR
from hakoniwa_core.defs import load_defs
from hakoniwa_core.economy import (
    CONSTRUCTION,
    HEALTH,
    Payer,
    debt,
    engineer_pay,
    funds,
    health,
    is_public_service,
    public_cost,
)
from hakoniwa_core.game import Game, world_calendar
from hakoniwa_core.geo import distance
from hakoniwa_core.modules import build_registry
from hakoniwa_core.modules.fiscal import Budget
from hakoniwa_core.modules.population import Population
from hakoniwa_core.orders import check_order
from hakoniwa_core.state import Facility, OrderState
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.turn import Engine
from tests.core.test_finance import context, run

KIND = "hospital"
WARMUP = 6


def _game(on: bool) -> Game:
    config = load_config(default_config_path())
    config.raw["population"]["health"]["enabled"] = on
    defs = load_defs(config)
    registry = build_registry(defs)
    return Game(config, defs, registry, Engine(defs, config, registry), world_calendar(config))


@pytest.fixture(scope="module")
def game():
    return _game(True)


@pytest.fixture(scope="module")
def plain():
    return _game(False)


@pytest.fixture(scope="module")
def warmed(plain):
    """標準の計画で WARMUP ターン回した 3 島（切の世界。病院は無い）。試験ごとに写して使う。"""
    world = generate_world(1, 3, plain.config, plain.defs)
    run(plain, world, WARMUP)
    return world


@pytest.fixture
def world(warmed):
    return copy.deepcopy(warmed)


@pytest.fixture
def island(world):
    return world.islands[1]


def _site(game, island, near=None):
    """病院を建てられるマスのうち、near（書かなければ首都）にいちばん近いマス。"""
    x, y = near or island.capital
    free = [
        (t.x, t.y)
        for t in island.tiles
        if fac.placement_problem(game.defs, island, KIND, t.x, t.y) is None
    ]
    return min(free, key=lambda p: (max(abs(p[0] - x), abs(p[1] - y)), p[1], p[0]))


def _hospital(island, pos, size=1, rate=fac.FULL, built=True):
    f = Facility(id=island.next_facility_id(), kind=KIND, x=pos[0], y=pos[1], built=built)
    f.operating_rate = rate
    if size > 1:
        f.ext[fac.SIZE] = size
    island.facilities.append(f)
    return f


def _people(island, homes):
    """人の住むマスを homes（マス → 人数）だけにする。"""
    for tile in island.tiles:
        tile.population = homes.get((tile.x, tile.y), 0)


# --- 切り替え ------------------------------------------------------------------------------


def test_the_hospital_is_defined_only_with_the_switch_on(plain, game):
    assert KIND not in plain.defs.facilities
    assert KIND in game.defs.facilities


def test_the_orders_are_refused_where_the_switch_is_off(plain, game, island):
    pos = _site(game, island)
    build = {"facility": KIND, "x": pos[0], "y": pos[1]}
    assert not check_order(plain.defs, plain.registry, island, "build", build).ok
    refused = check_order(plain.defs, plain.registry, island, "set_budget", {HEALTH: 100})
    assert not refused.ok and refused.reason == "reason_health_off"
    assert HEALTH not in funds.budget_items(plain.config)
    assert check_order(game.defs, game.registry, island, "build", build).ok
    assert check_order(game.defs, game.registry, island, "set_budget", {HEALTH: 100}).ok
    assert HEALTH in funds.budget_items(game.config)


def test_a_world_without_hospitals_is_the_same_with_the_switch_on(plain, game, world):
    """入にしても、病院を建てない世界の計算は変わらない（統計の 2 つの項目が増えるだけ）。"""
    other = copy.deepcopy(world)
    for _ in range(4):
        plain.engine.run_turn(world)
        game.engine.run_turn(other)
    for key, before in world.islands.items():
        after = other.islands[key]
        assert after.stats.pop("health.reach") == 0 and after.stats.pop("health.saved") == 0
        for island in (before, after):
            island.scratch = {}  # ターンの中だけの覚え（予算の月割りの項目に医療費が増える）
        assert dataclasses.asdict(after) == dataclasses.asdict(before)


# --- 届く割合 ------------------------------------------------------------------------------


def test_a_hospital_is_shared_by_the_people_within_reach(game, island):
    spec = game.defs.facilities[KIND]["health"]
    x, y = _site(game, island, (8, 8))
    near, edge, far = (x + 1, y), (x - spec["radius"], y), (x + spec["radius"] + 1, y)
    _people(island, {near: spec["capacity"], edge: spec["capacity"], far: 500})
    f = _hospital(island, (x, y))
    assert health.reach(island, game.defs) == pytest.approx({near: 0.5, edge: 0.5})  # 遠い町は 0
    f.operating_rate = fac.FULL // 2  # 半分だけ動けば、届くのも半分
    assert health.reach(island, game.defs) == pytest.approx({near: 0.25, edge: 0.25})
    f.operating_rate = 0
    assert health.reach(island, game.defs) == {}
    f.operating_rate, f.ext[fac.SIZE] = fac.FULL, 3  # 3 つ分に建て増すと余る。1 より多くは届かない
    assert health.reach(island, game.defs) == {near: 1.0, edge: 1.0}
    total = 2 * spec["capacity"] + 500
    assert health.share(island, health.reach(island, game.defs)) == pytest.approx(
        2 * spec["capacity"] / total
    )


def test_hospitals_add_up_where_their_areas_overlap(game, island):
    capacity = game.defs.facilities[KIND]["health"]["capacity"]
    x, y = _site(game, island, (8, 8))
    _people(island, {(x + 1, y): capacity * 4})
    _hospital(island, (x, y))
    _hospital(island, (x + 2, y))
    assert health.reach(island, game.defs) == pytest.approx({(x + 1, y): 0.5})


def test_the_plan_counts_sites_under_construction_at_full_speed(game, island):
    capacity = game.defs.facilities[KIND]["health"]["capacity"]
    x, y = _site(game, island, (8, 8))
    home = (x + 1, y)
    _people(island, {home: capacity * 4})
    _hospital(island, (x, y), built=False, rate=0)
    assert health.reach(island, game.defs) == {}
    assert health.reach(island, game.defs, full=True) == pytest.approx({home: 0.25})


def test_the_forecast_leaves_out_people_already_reached(game, island):
    """新しく届く人の見込みは、今ある病院と工事中の病院の分を引いた数。"""
    capacity = game.defs.facilities[KIND]["health"]["capacity"]
    x, y = _site(game, island, (8, 8))
    _people(island, {(x + 1, y): capacity * 3 // 2})
    sites = [(x, y), (x + 2, y)]
    assert health.newly_reached(island, game.defs, KIND, sites) == dict.fromkeys(sites, capacity)
    _hospital(island, (x, y), built=False)
    assert health.newly_reached(island, game.defs, KIND, sites) == dict.fromkeys(
        sites, capacity // 2
    )


def test_an_occupied_hospital_reaches_nobody(game, island):
    """占領されたマスの病院は、その月から数えない（前の月の稼働率が残っていても）。"""
    f = _hospital(island, _site(game, island))
    assert health.reach(island, game.defs) and health.planned(island, game.defs, game.config)
    f.ext["occupied"] = True
    assert health.reach(island, game.defs) == health.reach(island, game.defs, full=True) == {}
    assert health.planned(island, game.defs, game.config) == {}


def _free(game, island):
    """病院を新しく建てる所に選べるマス（工業団地などに指定していない空き地）。"""
    return [
        (t.x, t.y)
        for t in island.tiles
        if t.zone == fac.ZONE_NONE
        and fac.placement_problem(game.defs, island, KIND, t.x, t.y) is None
    ]


def _crowded(game, island, site, others):
    """site に病院が建ち、そこに受け持てる人数の 3 倍の人が住み、空き地は others だけの島にする。"""
    _hospital(island, site)
    _people(island, {site: game.defs.facilities[KIND]["health"]["capacity"] * 3})
    for t in island.tiles:
        if (t.x, t.y) not in (site, *others):
            t.zone = "industrial"


def test_an_empty_far_site_does_not_hide_an_expansion(game, island):
    """人のいない遠くに空き地が残っていても、町の病院の建て増しを勧める（ネオンの見直し #10545）。
    遠くの村に少しだけ届く空き地より、町の建て増しが先。"""
    spec = game.defs.facilities[KIND]["health"]
    near = _site(game, island)
    far = max(_free(game, island), key=lambda p: distance(p, near))
    assert distance(far, near) > 2 * spec["radius"]
    _crowded(game, island, near, [far])
    assert health.best_sites(island, game.defs, KIND, 3) == [(near, spec["capacity"])]
    island.tile(*far).population = village = spec["capacity"] // 10
    assert health.best_sites(island, game.defs, KIND, 3) == [
        (near, spec["capacity"]),
        (far, village),
    ]


def test_a_new_site_comes_before_an_expansion_that_reaches_as_many(game, island):
    capacity = game.defs.facilities[KIND]["health"]["capacity"]
    near = _site(game, island)
    beside = min((p for p in _free(game, island) if p != near), key=lambda p: distance(p, near))
    assert distance(beside, near) <= game.defs.facilities[KIND]["health"]["radius"]
    _crowded(game, island, near, [beside])
    assert health.best_sites(island, game.defs, KIND, 1) == [(beside, capacity)]


# --- 効き目 --------------------------------------------------------------------------------


def test_deaths_fall_by_the_reached_share_but_births_do_not_change(game, world):
    """亡くなる人は、届いた割合 × saves だけ減る。助かった人の統計は、減った分と合う。"""
    treated = copy.deepcopy(world)
    island = treated.islands[1]
    f = _hospital(island, _site(game, island), size=100)
    reached = health.reach(island, game.defs)
    share = 100 * health.share(island, reached)  # 人が生まれ、移る前の割合
    ctx = context(game, world, "population")
    Population().run_island(world.islands[1], ctx)
    Population().run_island(island, ctx)
    before, after = world.islands[1].stats, island.stats
    tiles = sum(1 for t in island.tiles if t.population > 0)
    saves = game.config.get("population.health.saves")
    assert max(reached.values()) == 1.0 and f.operating_rate == fac.FULL
    assert after["health.reach"] == pytest.approx(share, abs=0.1)
    lost = before["population.deaths"] - after["population.deaths"]
    assert lost == pytest.approx(after["health.saved"], abs=tiles)  # 端数はマスごとにくじで丸める
    assert after["health.saved"] == pytest.approx(
        before["population.deaths"] * saves * after["health.reach"] / 100, rel=0.35
    )
    assert after["population.births"] == pytest.approx(before["population.births"], abs=tiles)


# --- お金と人手 ----------------------------------------------------------------------------


def _order(island, kind, payload):
    island.orders = [OrderState(id=1, seq=1, kind=kind, payload=payload)]


def test_it_runs_on_the_health_budget_and_stops_without_it(game, world):
    island = world.islands[1]
    debt.underwrite(island, 100_000_000, 12, 200, world.turn)  # 国庫が足りないせいにしない
    f = _hospital(island, _site(game, island), rate=0)
    defs = game.defs
    month = fac.workers_of(defs, f) * island.economy.average_wage
    _order(island, "set_budget", {HEALTH: month * TURNS_PER_YEAR * 3})
    for _ in range(4):
        game.engine.run_turn(world)
    assert f.operating_rate == fac.FULL, f.status
    assert island.stats["health.reach"] > 0
    paid = island.economy.spending[HEALTH]
    assert month <= paid <= month * 3  # 賃金と薬
    _order(island, "set_budget", {HEALTH: 0})  # 予算を切ると、その月から届かなくなる
    for _ in range(2):
        game.engine.run_turn(world)
    assert f.operating_rate == 0 and island.stats["health.reach"] == 0
    assert not island.economy.spending.get(HEALTH)


def test_the_month_it_opens_is_set_aside_when_the_treasury_is_short(game, world, island):
    """開いた月は、前のターンの医療費が 0。後ろの公共事業が国庫を全部取り置く国でも、病院を全力で
    動かす 1 か月分を、年の予算の月割りまで取り置く（ネオンの見直し #10545）。"""
    debt.underwrite(island, 1_000_000_000, 12, 200, world.turn)
    f = _hospital(island, _site(game, island), rate=0)
    money = funds.government_money(island)
    month = public_cost.month(island, game.defs, game.config, f)
    payer = Payer(ledger.GOV, HEALTH)
    for budget, want in ((month * 2, month), (month // 2, month // 2)):
        island.policy.budget.update({HEALTH: budget * TURNS_PER_YEAR, CONSTRUCTION: money * 36})
        island.economy.spending = {CONSTRUCTION: money * 2}
        Budget().run_island(island, context(game, world, "budget"))
        assert funds.available(island, payer) == want > 0
    f.built = False  # 工事中は取り置かない
    Budget().run_island(island, context(game, world, "budget"))
    assert funds.available(island, payer) == 0


def _staffed(game, world, engineers):
    """医療費も国庫も足りる島の病院を、技術者が engineers 人いる島で 3 か月動かす。"""
    island = world.islands[1]
    debt.underwrite(island, 100_000_000, 12, 200, world.turn)
    f = _hospital(island, _site(game, island), rate=0)
    island.economy.workers[fac.ENGINEER] = engineers
    month = fac.workers_of(game.defs, f) * island.economy.average_wage
    _order(island, "set_budget", {HEALTH: month * TURNS_PER_YEAR * 4})
    for _ in range(3):
        game.engine.run_turn(world)
    return island, f


def test_it_hires_engineers_at_the_pay_other_facilities_give(game, world):
    """医者の代わりの技術者の席があり、賃金はほかの施設が付けている技術者の賃金の平均。医療費から払う。"""
    island, f = _staffed(game, world, 10_000)
    seats = fac.engineers_of(game.defs, f)
    assert seats > 0
    assert f.economy["engineers"] == f.economy["engineers_wanted"] == seats
    assert f.operating_rate == fac.FULL, f.status
    others = [
        g for g in island.facilities if g is not f and g.built and g.economy.get("engineers", 0) > 0
    ]
    assert others and f.economy["engineer_wage"] >= f.economy["wage"]
    engineers = sum(g.economy["engineers"] for g in [*others, f])
    assert island.stats["engineers.seated"] == engineers  # 席に就いた技術者の統計にも入る
    wages = (f.workers - seats) * f.economy["wage"] + seats * f.economy["engineer_wage"]
    assert island.economy.spending[HEALTH] >= wages


def test_it_slows_down_without_engineers(game, world):
    """技術者が 1 人もいなければ、labor.engineer_floor までしか動けず、わけに技術者と出る。"""
    _, f = _staffed(game, world, 0)
    assert not f.economy.get("engineers")
    assert f.workers == fac.workers_of(game.defs, f)  # 席は一般の人で埋まる
    assert f.operating_rate == round(game.config.get("labor.engineer_floor") * fac.FULL)
    assert f.status == stops.ENGINEERS


def test_the_going_pay_leaves_out_hospitals_and_never_falls_below_the_general_pay(game, island):
    defs, config = game.defs, game.config
    for f in island.facilities:
        f.economy.pop("engineers", None)
    ratio = config.get("labor.engineer_wage_ratio")
    ward = _hospital(island, _site(game, island))
    ward.economy.update(engineers=15, engineer_wage=9_000)  # 病院の賃金は、相場に数えない
    assert engineer_pay.public_pay(island, defs, config, 1_000) == 1_000 * ratio
    a, b = [f for f in island.facilities if f.built and not is_public_service(defs, f)][:2]
    a.economy.update(engineers=10, engineer_wage=1_500)
    b.economy.update(engineers=30, engineer_wage=1_900)
    assert engineer_pay.public_pay(island, defs, config, 1_000) == 1_800
    assert engineer_pay.public_pay(island, defs, config, 2_000) == 2_000


def test_the_budget_of_a_site_counts_the_pay_it_will_give_engineers(game, island):
    """工事中の病院の医療費は、開いた月に技術者へ払う賃金（ほかの施設が今付けている賃金の平均）で見積もる。"""
    defs, config = game.defs, game.config
    wage = island.economy.average_wage
    site = _hospital(island, _site(game, island), built=False, rate=0)
    before = public_cost.month(island, defs, config, site)
    for f in island.facilities:
        if f.economy.get("engineers") and "engineer_wage" in f.economy:
            f.economy["engineer_wage"] = wage * 5
    assert engineer_pay.outlook(island, defs, config, site, wage) == wage * 5
    after = public_cost.month(island, defs, config, site)
    ratio = config.get("labor.engineer_wage_ratio")
    assert after - before > fac.engineers_of(defs, site) * wage * (5 - ratio) / 2
    yearly = after * TURNS_PER_YEAR * autoplan.EDUCATION_MARGIN
    assert autoplan._service_cost(island, defs, config, "health") == int(yearly)
    site.economy["engineer_wage"] = wage * 2  # 開いた後は、自分の記録の賃金
    assert engineer_pay.outlook(island, defs, config, site, wage) == wage * 2


# --- 標準の計画（GT-61） ---------------------------------------------------------------------


def _ready(game, island):
    """学校・資材・技術者がそろい、資材を待つ工事もなく、病院だけが足りない島にする。"""
    defs = game.defs
    island.facilities = [f for f in island.facilities if f.built]
    island.economy.infra = {}
    school = next(f for f in island.facilities if defs.facilities[f.kind].get("education"))
    school.ext[fac.SIZE] = 100
    for good in defs.facilities[KIND]["construction"]["materials"]:
        island.warehouse[good] = [[0, 10**9]]
    island.economy.workers[fac.ENGINEER] = 10**6


def _wanted(game, island):
    return [kind for kind, _ in autoplan._health(island, game.defs, game.config)]


def test_the_standard_plan_builds_one_at_a_time_until_enough_people_are_reached(game, island):
    _ready(game, island)
    assert _wanted(game, island) == [KIND]
    site = _hospital(island, _site(game, island), built=False)
    assert _wanted(game, island) == []  # 工事中の病院があるあいだは待つ
    site.built = True
    people = sum(health.residents(island).values())
    capacity = game.defs.facilities[KIND]["health"]["capacity"]
    reached = health.share(island, health.reach(island, game.defs, full=True))
    assert _wanted(game, island) == ([KIND] if reached < autoplan.HEALTH_TARGET else [])
    site.ext[fac.SIZE] = 1 + people // capacity
    _people(island, {(site.x, site.y): people})
    assert _wanted(game, island) == []  # 8 割に届いた


def test_the_standard_plan_makes_food_and_household_goods_before_the_hospital(game, island):
    """病院を先に建てると、食品工場や牧場の工事が遅れて食事の質が落ち、かえって人が亡くなる。"""
    _ready(game, island)
    kinds = [k for k, _ in autoplan._candidates(island, game.defs, game.config, WARMUP + 1)]
    makers = {
        kind
        for good in ("food", "meat")
        for kind, _ in autoplan._producers(game.defs, game.config, island, good)
    }
    assert makers & set(kinds[: kinds.index(KIND)])


def test_the_standard_plan_waits_for_schools_and_engineers(game, plain, island):
    _ready(game, island)
    island.economy.workers[fac.ENGINEER] = 0
    assert _wanted(game, island) == []
    _ready(game, island)
    for f in island.facilities:
        if game.defs.facilities[f.kind].get("education"):
            f.ext.pop(fac.SIZE, None)
    people = sum(health.residents(island).values())
    _people(island, {island.capital: people * 100})  # 学校の定員が足りない
    assert _wanted(game, island) == []
    _ready(game, island)
    assert _wanted(plain, island) == []  # 切の世界では建てない


def _chosen(game, island):
    """標準の計画が病院を建てるマス。"""
    return autoplan._site_for(island, game.defs, game.config, KIND, "default")


def test_the_standard_plan_picks_the_place_that_reaches_the_most_people(game, island):
    spec = game.defs.facilities[KIND]["health"]
    big = _site(game, island, (0, 0))
    small = _site(game, island, (island.size, island.size))
    assert distance(big, small) > 2 * spec["radius"]
    _people(island, {big: spec["capacity"], small: spec["capacity"] // 4})
    first = _chosen(game, island)
    assert distance(first, big) <= spec["radius"]
    _hospital(island, first)
    second = _chosen(game, island)
    assert distance(second, small) <= spec["radius"]
    _hospital(island, second)
    assert _chosen(game, island) is None  # もう足りている


def test_the_standard_plan_leaves_places_where_a_hospital_would_stand_idle(game, island):
    """新しく届く人が、受け持てる人数の HOSPITAL_FILL に届かない所には、建てない。"""
    _ready(game, island)
    spec = game.defs.facilities[KIND]["health"]
    home = _site(game, island)
    enough = math.ceil(spec["capacity"] * autoplan.HOSPITAL_FILL)
    _people(island, {home: enough})
    assert _wanted(game, island) == [KIND]
    assert distance(_chosen(game, island), home) <= spec["radius"]
    _people(island, {home: enough - 1})
    assert _wanted(game, island) == [] and _chosen(game, island) is None


def test_the_standard_plan_sets_the_health_budget(game, plain, island):
    turn = autoplan.BUDGET_TURNS * 10
    found = autoplan._budget_order(island, plain.defs, plain.config, turn)
    assert found is None or HEALTH not in found[1]
    f = _hospital(island, _site(game, island))
    kind, payload = autoplan._budget_order(island, game.defs, game.config, turn)
    month = fac.workers_of(game.defs, f) * island.economy.average_wage
    assert kind == "set_budget" and payload[HEALTH] > month * TURNS_PER_YEAR


def test_the_standard_plan_funds_its_first_hospital_without_waiting_for_the_review(
    game, plain, island
):
    """医療費は建国のとき 0 なので、見直しのターンまで待つと、建った病院が何か月も動けない。"""
    turn = autoplan.BUDGET_TURNS * 10 + 1
    assert autoplan._budget_order(island, game.defs, game.config, turn) is None  # 病院が無い
    f = _hospital(island, _site(game, island))
    f.built = False
    kind, payload = autoplan._budget_order(island, game.defs, game.config, turn)
    assert kind == "set_budget" and list(payload) == [HEALTH] and payload[HEALTH] > 0
    island.policy.budget[HEALTH] = payload[HEALTH]
    assert autoplan._budget_order(island, game.defs, game.config, turn) is None  # 次は見直しの時
    assert autoplan._budget_order(island, plain.defs, plain.config, turn) is None  # 切の世界


# --- 国の大きさ ----------------------------------------------------------------------------


def test_the_capacity_grows_with_the_size_of_countries_but_the_radius_does_not(game, monkeypatch):
    monkeypatch.setenv(scale.ENV, "20")
    small, large = game.defs, _game(True).defs
    assert large.facilities[KIND]["health"] == {
        "capacity": 20 * small.facilities[KIND]["health"]["capacity"],
        "radius": small.facilities[KIND]["health"]["radius"],
    }
    assert fac.workers_needed(large, KIND) == 20 * fac.workers_needed(small, KIND)
    assert fac.engineers_needed(large, KIND) == 20 * fac.engineers_needed(small, KIND) > 0
