"""国営の施設の休止と再開（FM-102。2026-12-30、W-347）: 命令の確かめ・見回りの人と解雇手当・産出と
買い物が止まること・作る力の数えから外れること・再開したターンの雇用。"""

from __future__ import annotations

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger, nature, stock, stops
from hakoniwa_core.defs.kinds import ELECTRONICS
from hakoniwa_core.economy import (
    OWNERS,
    arrears,
    banks,
    books,
    companies,
    dismissal,
    engineer_pay,
    facility_entity,
    household,
    in_receivership,
    is_shut,
    is_stopped,
    plan,
)
from hakoniwa_core.economy.households import jobless_layer
from hakoniwa_core.economy.start import next_payments
from hakoniwa_core.modules.employment import Employment
from hakoniwa_core.modules.failures import bankrupt
from hakoniwa_core.modules.firms import EntryExit, privatize, privatize_firm
from hakoniwa_core.modules.market import input_cost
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
    island.regime["economy"] = regime
    home(game, island, 5, 6, 20000)
    have = {"iron_ore": 400_000, "coal": 200_000, "steel": 30_000}
    mill = add(island, "steel_mill", 6, 6, accounting=ACCOUNTING_SELF, stock={**have, **stock_of})
    with_economy(game, island)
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


@pytest.mark.parametrize("cap", [None, 0])
def test_planned_economy_pays_no_severance_and_keeps_nobody_else(game, cap):
    island, mill, full = _mill(game, regime="planned")
    outlook = dismissal.pause_outlook(island, game.defs, game.config, mill, 1)
    crew = fac.watch_crew(game.defs, mill, fac.pause_share(game.config))
    assert outlook == (crew, full - crew, 0)
    if cap is not None:  # 人員の枠（PL-59）が見回りの人数より小さくても、見回りの人は残す
        mill.ext[plan.STAFF_CAP] = cap
    run(game, island, STAGES, orders=[_order(mill)])
    # 計画経済の国営施設は人を抱え込む（PL-57）が、休止なら見回りの人だけにする
    assert mill.workers == crew
    assert plan.STAFF_CAPPED not in mill.ext
    assert island.stats.get("labor.severance", 0) == 0


def test_severance_the_facility_cannot_pay_is_owed_to_its_people(game):
    island, mill, _ = _mill(game)
    entity = facility_entity(mill.id)
    ledger.pay(island, entity, ledger.GOV, ledger.money(island, entity), "equity_return")
    run(game, island, STAGES, orders=[_order(mill)])
    # 払えなくても休止にはなる（見回りの人も、遅配で少し辞める）
    assert 0 < mill.workers <= fac.pause_crew(game.defs, mill)
    assert arrears.total(island, entity) >= island.stats["labor.severance"] > 0


@pytest.mark.parametrize("later", [False, True])
def test_demolishing_a_paused_facility_still_pays_severance(game, later):
    """休止の後の取り壊しでも、その時にいる人の全員に手当を払う（同じターンに休止と取り壊しを
    並べて、手当を無しにすることはできない）。"""
    island, mill, full = _mill(game)
    mill.economy["wage"] = 1000
    months = dismissal.terms(island, game.defs, game.config)["months"]
    demolish = ("demolish", {"x": mill.x, "y": mill.y})
    people = full
    if later:
        run(game, island, STAGES, orders=[_order(mill)])
        people = fac.pause_crew(game.defs, mill)
        assert people < full
    else:
        _pause(game, mill)  # このターンに休止の命令が済んで、まだ全員いる
    run(game, island, STAGES, orders=[demolish])
    assert mill not in island.facilities
    left = people - dismissal.natural_leavers(game.config, people)
    wage = mill.economy["wage"]
    assert left * wage * months <= island.stats["labor.severance"] <= people * wage * months


def test_fixed_term_workers_leave_first_without_severance(game):
    island, mill, full = _mill(game)
    config = game.config
    newcomers = full // 2
    mill.economy[dismissal.FIXED_TERM] = [newcomers]
    mill.economy["wage"] = 1000
    run(game, island, STAGES, orders=[_order(mill)])
    crew = fac.pause_crew(game.defs, mill)
    months = dismissal.terms(island, game.defs, config)["months"]
    cut = full - dismissal.natural_leavers(config, full) - crew
    assert island.stats["labor.term_ended"] == newcomers
    assert island.stats["labor.dismissed"] == cut - newcomers
    assert island.stats["labor.severance"] == round((cut - newcomers) * 1000 * months)
    assert dismissal.FIXED_TERM not in mill.economy


# --- 休止の間のお金 ---------------------------------------------------------------------------


def test_a_paused_facility_needs_only_the_watch_crews_wages(game):
    """次の支払いの見込みは見回りの人の賃金だけ。国の予算を分ける時の材料の見込みも 0（どちらも
    全力の分のままだと、要らない運転資金を借りたり、学校の教育費を食べたりする）。"""
    island, mill, _ = _mill(game)
    school = add(island, "school", 7, 7)
    ctx = context(game)
    home(game, island, 6, 7, 20000)
    run(game, island, STAGES)
    assert next_payments(island, game.defs, game.config, mill) > 0
    whole = next_payments(island, game.defs, game.config, mill)
    assert input_cost(island, ctx, school, 0, on_hand=False) > 0
    _pause(game, school)
    run(game, island, STAGES, orders=[_order(mill)])
    assert school.workers == fac.pause_crew(game.defs, school)
    crew = fac.pause_crew(game.defs, mill)
    payments = next_payments(island, game.defs, game.config, mill)
    assert payments == crew * mill.economy["wage"] < whole
    assert input_cost(island, ctx, school, 0, on_hand=False) == 0
    assert Employment._power_per_worker(island, ctx, school) == 0


@pytest.mark.parametrize("regime", ["mixed", "planned"])
def test_the_state_carries_a_paused_facility_through_its_debts(game, regime):
    """休止の間は稼がないので、払い残した手当も、借入の返済も、国が出資して払わせる。新しくは
    借りず（銀行が審査なしで貸し、返済も借り換えで埋める計画経済の島でも）、返済の遅れで
    差し押さえられて休止が終わる事も無い。"""
    island, mill, _ = _mill(game, regime=regime)
    entity = facility_entity(mill.id)
    mill.stock.clear()  # 売る物も無い
    ledger.pay(island, entity, ledger.GOV, ledger.money(island, entity), "equity_return")
    bank = banks.active_banks(island)[0]
    amount = 1_000_000
    turns = game.config.get("loans.arrears_limit") + 1
    banks.lend(island, bank, entity, amount, banks.WORKING, turns, 0, 0)
    ledger.pay(island, entity, ledger.GOV, amount, "equity_return")
    stages = [*STAGES, "banking", "failures"]
    run(game, island, stages, orders=[_order(mill)])
    owed = [arrears.total(island, entity)]
    debt = [banks.debt_of(island, entity)]
    assert owed[0] > 0
    for _ in range(turns):
        run(game, island, stages)
        owed.append(arrears.total(island, entity))
        debt.append(banks.debt_of(island, entity))
        assert fac.is_paused(mill)
        assert mill.workers == fac.pause_crew(game.defs, mill)
    assert debt == sorted(debt, reverse=True) and debt[-1] == 0  # 借り足さずに返し終わる
    assert owed[1:] == [0] * len(owed[1:])  # 次のターンに、国の出資で払い終わる


def test_resuming_brings_the_money_to_start_with(game):
    """休止の間は見回りの人の賃金しか持たないので、再開の時に、国が次の支払いの分を出資する。
    払い残し（未払いの賃金と税）は雇用の段の初めに先に払うので、その分も足す。"""
    island = make_island(game)
    home(game, island, 5, 6, 20000)
    camp = add(island, "lumber_camp", 6, 6, accounting=ACCOUNTING_SELF)
    with_economy(game, island)
    run(game, island, STAGES)
    workers = camp.workers
    run(game, island, STAGES, orders=[_order(camp)])
    entity = facility_entity(camp.id)
    ledger.pay(island, entity, ledger.GOV, ledger.money(island, entity), "equity_return")
    owed = workers * camp.economy["wage"]  # 1 ターンの賃金と同じ額ずつ
    arrears.add_wages(island, entity, household(jobless_layer(island)), owed)
    arrears.add_tax(island, entity, owed)
    run(game, island, STAGES, orders=[_order(camp, resume=True)])
    assert camp.workers == workers and camp.operating_rate > 0
    assert arrears.total(island, entity) == arrears.total(island, entity, "tax_arrears") == 0
    # 施設の帳簿にも、受け取った出資が載る
    got = island.scratch["flows"]["facilities"][camp.id][books.CAPITAL]
    assert got >= 3 * owed


def test_the_engineers_wage_waits_for_the_resumption(game):
    """休止の間は技術者の席が無いので、物価が上がっても、技術者の賃金は動かさない（島の目安のまま）。
    一般の賃金より下がらないのは、ほかの施設と同じ。"""
    island, mill, _ = _mill(game)
    run(game, island, STAGES)
    wage = mill.economy["engineer_wage"] = 2 * mill.economy["wage"]
    island.economy.cpi_history = [100.0] * 12 + [120.0]  # 1 年で 2 割の値上がり
    _pause(game, mill)
    run(game, island, STAGES, turns=4)
    assert mill.economy["engineer_wage"] == wage
    mill.economy["wage"] = wage + 100
    run(game, island, STAGES)
    assert mill.economy["engineer_wage"] == mill.economy["wage"] >= wage + 100
    wage = mill.economy["engineer_wage"] = 2 * mill.economy["wage"]
    mill.ext.pop(fac.PAUSED)
    run(game, island, STAGES)
    assert mill.economy["engineer_wage"] > wage


@pytest.mark.parametrize(("regime", "back"), [("mixed", True), ("planned", False)])
def test_resuming_does_not_hire_at_the_pay_from_before(game, regime, back):
    """平均の何倍にも上がった技術者の賃金は、休止の間に島の目安（LB-52）へ戻り、再開した月は目安で
    雇う（W-473）。国が賃金を決める計画経済の島では、前のまま。"""
    island, mill, _ = _mill(game, regime=regime)
    island.economy.workers[fac.ENGINEER] = 1000
    run(game, island, STAGES)
    assert mill.economy["engineers"] > 0
    high = mill.economy["engineer_wage"] = 10 * mill.economy["wage"]
    run(game, island, STAGES, orders=[_order(mill)])
    assert mill.economy.get("engineers", 0) == 0
    pay = mill.economy["engineer_wage"]
    assert pay == (engineer_pay.reference(island, game.config) if back else high)
    run(game, island, STAGES, orders=[_order(mill, resume=True)])
    assert mill.economy["engineers"] > 0
    assert (mill.economy["engineer_wage"] < high / 3) == back


def test_the_recipe_does_not_fall_back_while_paused(game):
    """電子機器で動かす作り方の施設は、休止の間に電子機器が無くても、作り方を戻さない。再開しても
    電子機器の無いままなら、戻す。"""
    from hakoniwa_core.modules.production import Production

    island, mill, _ = _mill(game)
    fac.switch_recipe(game.defs, mill, "automated", 1)
    assert not stock.total(mill.stock, ELECTRONICS)
    ctx = context(game, 2 + game.config.get("automation.grace_turns"))
    _pause(game, mill)
    Production._fall_back(island, mill, ctx)
    assert mill.recipe == "automated"
    mill.ext.pop(fac.PAUSED)
    for _ in range(game.config.get("automation.grace_turns")):
        ctx.turn += 1
        Production._fall_back(island, mill, ctx)
    assert mill.recipe == "default"


# --- 休止の終わり -----------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["privatize", "privatize_firm"])
def test_making_it_private_ends_the_pause(game, kind):
    sell = {"privatize": privatize, "privatize_firm": privatize_firm}[kind]
    island, mill, _ = _mill(game, regime="market")
    run(game, island, STAGES, orders=[_order(mill)])
    assert fac.is_paused(mill) and is_shut(mill) and not is_stopped(mill)
    owners = household(OWNERS)
    bank = ledger.bank_of(island, owners)
    ledger.create(island, owners, ledger.DEPOSIT, bank, 10**12, "test_top_up")
    payload = {"x": mill.x, "y": mill.y}
    if kind == "privatize_firm":
        firm = companies.state_firm(island, game.defs, mill.kind, 1)
        mill.economy[companies.FIRM] = firm
        payload = {"firm": firm}
    sell(island, payload, context(game, 2))
    assert mill.owner == OWNER_PRIVATE and fac.PAUSED not in mill.ext
    run(game, island, STAGES)
    assert mill.workers > fac.watch_crew(game.defs, mill, fac.pause_share(game.config))


def test_bankruptcy_ends_the_pause(game):
    """返済が遅れて倒産したら、休止は終わり、差し押さえた銀行が動かしながら売る（FM-59）。"""
    island, mill, _ = _mill(game)
    run(game, island, STAGES, orders=[_order(mill)])
    bankrupt(island, context(game, 2), mill)
    assert fac.PAUSED not in mill.ext and in_receivership(mill)
    assert not fac.is_paused(mill) and not is_shut(mill)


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
