"""国営の施設の休止と再開（FM-102。2026-12-30、W-347）: 命令の確かめ・見回りの人と解雇手当・産出と
買い物が止まること・作る力の数えから外れること・再開したターンの雇用。"""

from __future__ import annotations

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger, nature, stock, stops
from hakoniwa_core.economy import (
    arrears,
    dismissal,
    facility_entity,
    household,
    is_shut,
    is_stopped,
    plan,
)
from hakoniwa_core.economy.households import jobless_layer
from hakoniwa_core.modules.firms import EntryExit
from hakoniwa_core.modules.planning import admin_power
from hakoniwa_core.modules.politics import police_coverage
from hakoniwa_core.orders import check_order
from hakoniwa_core.state import ACCOUNTING_SELF, OWNER_PRIVATE, OWNER_STATE
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.trade import orders as ship_orders
from tests.core.test_recession_round1 import context
from tests.core.test_rules import add, home, make_island, run, with_economy
from tests.core.test_rules import game as game  # noqa: F401  （試験の部品を使い回す）
from tests.core.test_trade import run as run_world

STAGES = ["execute_orders", "employment", "production", "payroll"]


def _order(f, **more):
    return ("pause_facility", {"x": f.x, "y": f.y, **more})


def _pause(game, f, turn=1):
    f.ext[fac.PAUSED] = {"turn": turn, "crew": fac.pause_share(game.config)}


def _mill(game, regime="mixed", **stock_of):
    """町の横の国営の製鉄所が、全力の人数で働いている島。"""
    island = make_island(game)
    home(game, island, 5, 6, 20000)
    have = {"iron_ore": 400_000, "coal": 200_000, "steel": 30_000}
    mill = add(island, "steel_mill", 6, 6, accounting=ACCOUNTING_SELF, stock={**have, **stock_of})
    with_economy(game, island)
    island.regime["economy"] = regime
    full = fac.workers_of(game.defs, mill)
    mill.workers = full
    mill.economy["staff"] = {"5,6": full}
    return island, mill, full


def _reason(game, island, f, **more):
    kind, payload = _order(f, **more)
    got = check_order(game.defs, game.registry, island, kind, payload)
    return None if got.ok else got.reason


def test_the_order_says_why_it_cannot_be_used(game):
    island, mill, _ = _mill(game)
    bank = next(f for f in island.facilities if f.kind == "bank")
    site = add(island, "farm", 8, 8, built=False)
    works = add(island, "farm", 9, 8, owner=OWNER_PRIVATE, accounting=ACCOUNTING_SELF)
    assert _reason(game, island, mill) is None
    assert _reason(game, island, mill, resume=True) == "reason_not_paused"
    empty = check_order(game.defs, game.registry, island, "pause_facility", {"x": 12, "y": 12})
    assert empty.reason == "reason_no_facility"
    assert _reason(game, island, works) == "reason_not_state_owned"
    assert _reason(game, island, site) == "reason_under_construction"
    assert _reason(game, island, bank) == "reason_not_pausable"
    _pause(game, mill)
    assert _reason(game, island, mill) == "reason_already_paused"
    assert _reason(game, island, mill, resume=True) is None
    # 閉鎖の途中（居抜きで売りに出している）の施設は休止できない
    mill.ext.pop(fac.PAUSED)
    mill.economy["closing"] = 1
    assert _reason(game, island, mill) == "reason_not_pausable"


@pytest.mark.parametrize(
    ("kind", "ok"),
    [
        ("government_office", True),
        ("police", True),
        ("school", True),
        ("university", True),
        ("thermal_power_plant", True),
        ("mine", True),
        ("farm", True),
        ("port", False),
        ("shop", False),
        ("monument_founding", False),
        ("exploration_team", False),
        ("barracks", False),
    ],
)
def test_which_kinds_can_be_paused(game, kind, ok):
    island = make_island(game)
    f = add(island, kind, 6, 6, recipe=next(iter(game.defs.facilities[kind]["recipes"])))
    assert (_reason(game, island, f) is None) == ok


def test_a_shipyard_with_ships_on_order_cannot_be_paused(game):
    island = make_island(game)
    yard = add(island, "shipyard", 6, 6)
    assert _reason(game, island, yard) is None
    yard.economy[ship_orders.ORDERS] = [{"buyer": 1, "qty": 2000, "built": 500}]
    assert _reason(game, island, yard) == "reason_pause_ship_orders"
    yard.economy[ship_orders.ORDERS][0]["built"] = 2000  # 造り終えた
    assert _reason(game, island, yard) is None


def test_pausing_keeps_only_the_watch_crew_and_pays_severance(game):
    island, mill, full = _mill(game)
    config = game.config
    mill.economy["wage"] = 1000
    crew, leaving, severance = dismissal.pause_outlook(
        island, game.defs, config, mill, context(game).turn
    )
    assert crew == fac.watch_crew(game.defs, mill, fac.pause_share(config)) > 0
    assert (crew + leaving, severance > 0) == (full, True)
    layer = household(jobless_layer(island))
    before = ledger.money(island, layer)
    had = {g: stock.total(mill.stock, g) for g in ("iron_ore", "coal", "steel")}
    target = mill.economy["target"]
    run(game, island, STAGES, orders=[_order(mill)])
    # 解雇の決まりの割合の上限にはよらず、見回りの人だけが残る
    assert mill.workers == crew
    assert mill.economy.get("engineers", 0) == 0
    assert dismissal.HELD not in mill.economy
    # 手当は、自然に辞める人のほかの全員に払う（休止の前に見せた見込みのとおり）
    months = dismissal.terms(island, game.defs, config)["months"]
    cut = full - dismissal.natural_leavers(config, full) - crew
    assert island.stats["labor.dismissed"] == cut
    assert island.stats["labor.severance"] >= round(cut * 1000 * months)
    assert island.stats["labor.severance"] == severance
    assert ledger.money(island, layer) > before
    # 作らず、原料も減らない。操業目標は休止の前のまま
    assert (mill.operating_rate, mill.status) == (0, stops.PAUSED)
    assert {g: stock.total(mill.stock, g) for g in had} == had
    assert mill.economy["target"] == target
    assert [e.args["facility"] for e in island.log if e.kind == "facility_stopped_paused"]
    # 次のターンは、もう手当は無い
    run(game, island, STAGES)
    assert mill.workers == crew
    assert island.stats.get("labor.dismissed", 0) == 0


def test_resuming_hires_and_produces_in_the_same_turn(game):
    island = make_island(game)
    home(game, island, 5, 6, 20000)
    camp = add(island, "lumber_camp", 6, 6, accounting=ACCOUNTING_SELF)  # 電気の要らない施設
    with_economy(game, island)
    run(game, island, STAGES)
    workers, target = camp.workers, camp.economy["target"]
    assert camp.operating_rate > 0
    run(game, island, STAGES, turns=2, orders=[_order(camp)])
    assert (camp.workers, camp.operating_rate) == (fac.pause_crew(game.defs, camp), 0)
    wood = stock.total(camp.stock, "wood")
    run(game, island, STAGES, orders=[_order(camp, resume=True)])
    assert fac.PAUSED not in camp.ext
    # 休止の前の操業目標で、前と同じだけ雇って作る
    assert (camp.workers, camp.economy["target"]) == (workers, target)
    assert camp.operating_rate > 0 and stock.total(camp.stock, "wood") > wood


def test_the_mark_stays_while_a_disaster_also_stops_the_facility(game):
    island, mill, _ = _mill(game)
    mill.ext["halted_until"] = 3
    run(game, island, STAGES, orders=[_order(mill)])
    crew = fac.pause_crew(game.defs, mill)
    assert (mill.workers, mill.status) == (crew, stops.PAUSED)
    # 再開しても、災害の休みが終わるまでは動かない
    run(game, island, STAGES, orders=[_order(mill, resume=True)])
    assert (mill.workers, mill.status) == (0, stops.HALTED)


def test_planned_economy_pays_no_severance_and_keeps_nobody_else(game):
    island, mill, full = _mill(game, regime="planned")
    outlook = dismissal.pause_outlook(island, game.defs, game.config, mill, 1)
    crew = fac.watch_crew(game.defs, mill, fac.pause_share(game.config))
    assert outlook == (crew, full - crew, 0)
    run(game, island, STAGES, orders=[_order(mill)])
    # 計画経済の国営施設は人を抱え込む（PL-57）が、休止なら見回りの人だけにする
    assert mill.workers == crew
    assert island.stats.get("labor.severance", 0) == 0


def test_severance_the_facility_cannot_pay_is_owed_to_its_people(game):
    island, mill, _ = _mill(game)
    entity = facility_entity(mill.id)
    ledger.pay(island, entity, ledger.GOV, ledger.money(island, entity), "equity_return")
    run(game, island, STAGES, orders=[_order(mill)])
    # 払えなくても休止にはなる（見回りの人も、遅配で少し辞める）
    assert 0 < mill.workers <= fac.pause_crew(game.defs, mill)
    assert arrears.total(island, entity) >= island.stats["labor.severance"] > 0


def test_making_it_private_ends_the_pause(game):
    island, mill, _ = _mill(game)
    run(game, island, STAGES, orders=[_order(mill)])
    assert fac.is_paused(mill) and is_shut(mill) and not is_stopped(mill)
    mill.owner = OWNER_PRIVATE
    assert not fac.is_paused(mill) and not is_shut(mill)
    run(game, island, STAGES)
    assert fac.PAUSED not in mill.ext
    assert mill.workers > fac.watch_crew(game.defs, mill, fac.pause_share(game.config))


def test_capacity_counts_leave_out_a_paused_facility(game):
    island, mill, _ = _mill(game)
    island.regime["economy"] = "planned"
    ctx = context(game)

    def counts():
        island.scratch.clear()
        return (
            plan.capacities(island, game.defs, game.config).get("steel", 0),
            EntryExit._capacity(island, ctx).get("steel", 0),
            "steel" in EntryExit._made(island, ctx),
        )

    make, room, made = counts()
    assert make > 0 and room > 0 and made
    _pause(game, mill)
    assert counts() == (0, 0, False)


def test_the_plan_moves_the_paused_share_to_other_state_facilities(game, monkeypatch):
    island, mill, _ = _mill(game, regime="planned")
    add(island, "steel_mill", 8, 8, accounting=ACCOUNTING_SELF)
    make = fac.outputs_of(game.defs, mill)["steel"]
    monkeypatch.setattr(plan, "goal_of", lambda island, config, good: make)

    def share():
        island.scratch.clear()
        return plan.fill_share(island, game.defs, game.config, "steel")

    assert share() == fac.FULL // 2  # 2 つの製鉄所で半分ずつ
    _pause(game, mill)
    assert share() == fac.FULL


def test_a_paused_hydro_plant_leaves_its_water_to_the_others(game):
    island = make_island(game, terrain={(7, 7): "mountain", (6, 7): "mountain"})
    one = add(island, "hydro_power_plant", 6, 6)
    two = add(island, "hydro_power_plant", 8, 6)
    spec = nature.water_spec(fac.recipe_of(game.defs, one))
    shared = nature.water_share(island, game.defs, spec, one.x, one.y)
    _pause(game, two)
    assert nature.water_share(island, game.defs, spec, one.x, one.y) > shared


def test_other_power_plants_cover_a_paused_one(game):
    def target(paused):
        island = make_island(game)
        thermal = add(island, "thermal_power_plant", 5, 6, stock={"coal": 800000})
        hydro = add(island, "hydro_power_plant", 6, 6)
        user = {"stock": {"steel": 800000}, "owner": OWNER_PRIVATE, "accounting": ACCOUNTING_SELF}
        add(island, "machinery_plant", 6, 5, **user)
        with_economy(game, island, groundwork=True)
        for f in island.facilities:
            f.workers = fac.workers_of(game.defs, f)
        thermal.economy["target"] = hydro.economy["target"] = fac.FULL // 2
        if paused:
            _pause(game, hydro)
        run(game, island, ["production"])
        return thermal.economy["target"], hydro.economy["target"], hydro.operating_rate

    running, paused = target(False), target(True)
    assert paused[0] > running[0]  # 残りの発電所の操業目標が上がる
    assert paused[1:] == (fac.FULL // 2, 0)  # 休止の前の目標は動かさない


def test_a_paused_office_gives_only_the_base_admin_power(game):
    island = make_island(game)
    home(game, island, 5, 6, 60000, level="city")
    office = add(island, "government_office", 5, 5)
    with_economy(game, island)
    stages = ["execute_orders", "employment"]
    run(game, island, stages)
    base = game.config.get("orders.base_admin_power")
    full = fac.workers_of(game.defs, office)
    assert office.workers == full
    office.workers = full * 10  # 省庁をたくさん建てた国
    assert admin_power(island, context(game)) > base
    office.workers = full
    run(game, island, stages, orders=[_order(office)])
    assert office.workers == fac.pause_crew(game.defs, office) < full
    office.workers = full * 10
    assert admin_power(island, context(game)) == base
    # 行政力は base_admin_power を下回らないので、いつでも再開できる
    run(game, island, stages, orders=[_order(office, resume=True)])
    assert not fac.is_paused(office)


def test_a_paused_police_station_does_not_keep_order(game):
    island = make_island(game)
    home(game, island, 5, 6, 4000)
    station = add(island, "police", 6, 6)
    station.workers = 1
    assert police_coverage(island, context(game)) > 0
    _pause(game, station)
    assert police_coverage(island, context(game)) == 0


def test_whole_turns_with_paused_facilities(game):
    """休止と再開をはさんでターンが回り、帳簿の確かめ（記録の段）が通る。休止の間は原料を買わず、
    できた物は売り続ける。"""
    world = generate_world(7, 3, game.config, game.defs)
    run_world(game, world, 2)
    start = world.turn
    chosen = {}
    for island in world.islands.values():
        for f in island.facilities:
            if f.owner == OWNER_STATE and f.x >= 0 and _reason(game, island, f) is None:
                chosen.setdefault(island.id, []).append(f.id)
    assert any(len(ids) > 3 for ids in chosen.values())

    def extra(island):
        turn = world.turn + 1
        fs = [island.facility(n) for n in chosen[island.id][:3]]
        if turn == start + 1:
            return [_order(f) for f in fs]
        if turn == start + 5:
            return [_order(f, resume=True) for f in fs if fac.is_paused(f)]
        return []

    seen = {}

    def each(w):
        for island in w.islands.values():
            for n in chosen[island.id]:
                f = island.facility(n)
                if f is None or not fac.is_paused(f):
                    seen.pop(n, None)
                    continue
                assert f.workers <= fac.pause_crew(game.defs, f)
                assert (f.operating_rate, f.status) == (0, stops.PAUSED)
                inputs = set(fac.recipe_of(game.defs, f)["inputs"])
                now = {g: stock.total(f.stock, g) for g in inputs}
                past = seen.get((island.id, n))
                assert past is None or all(now[g] <= past[g] for g in now)
                seen[(island.id, n)] = now

    run_world(game, world, 8, each_turn=each, extra=extra)
    assert seen  # 行政力の足りる国では、休止になった施設がある
