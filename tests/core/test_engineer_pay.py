"""技術者の賃金の目安、募集と入れ替わり、参入の見込み（LB-52・FM-101）。"""

import pytest

from hakoniwa_core import autoplan
from hakoniwa_core import facilities as fac
from hakoniwa_core.economy import ENGINEERS, engineer_pay, equipment, prices, stocks
from hakoniwa_core.economy import producer_services as ps
from hakoniwa_core.modules import firms, labor, market, migration, records
from hakoniwa_core.state import ACCOUNTING_SELF, OWNER_STATE, Facility
from tests.core.test_power_staffing import _paid, _set, _short_of_engineers
from tests.core.test_recession_round1 import context
from tests.core.test_rules import add, make_island, with_economy
from tests.core.test_rules import game as game  # noqa: F401

KIND = "machinery_plant"


def switches(game, patch, cap=True, falls=False, entry=False):
    patch.setitem(game.config.get("labor"), "engineer_pay_cap", cap)
    patch.setitem(game.config.get("labor"), "engineer_pay_falls", falls)
    patch.setitem(game.config.get("firms"), "entry_engineer_pay", entry)


def workplace(game, hired=5, seats=10, pay=2000, left=0, kind=KIND):
    island = make_island(game)
    island.regime["economy"] = "market"
    f = add(island, kind, 5, 6, owner=OWNER_STATE, accounting="treasury")
    with_economy(game, island)
    island.economy.average_wage = 1000
    island.economy.workers[fac.ENGINEER] = 100
    island.scratch["engineers_left"] = left
    island.economy.cpi_history = [100] * 13
    f.economy.update(wage=1000, engineer_wage=pay, engineers=hired, engineers_wanted=seats)
    return island, f, context(game, f.id)


def extra(island, kind, x, y):
    f = Facility(id=island.next_facility_id(), kind=kind, x=x, y=y, built=True, recipe="default")
    island.facilities.append(f)
    return f


def test_on_by_default(game):
    assert game.config.get("labor.engineer_pay_cap")
    assert game.config.get("labor.engineer_pay_falls")
    assert game.config.get("firms.entry_engineer_pay")


def test_old_rules_when_off(game, monkeypatch):
    switches(game, monkeypatch, cap=False)
    island, f, ctx = workplace(game, pay=40000)
    # 従来の scale_price は 40000 × 1.015 を切り捨てる。
    assert labor.engineer_wage_update(island, f, ctx) == 40599
    f.economy["engineers"] = 10
    island.scratch["engineers_left"] = 50
    assert labor.engineer_wage_update(island, f, ctx) == 40000
    f.economy["engineers"] = 0
    assert labor.engineer_wage_update(island, f, ctx) == 41200
    assert ps.entry_pay(island, game.defs, game.config, KIND) is None


@pytest.mark.parametrize(
    ("hired", "seats", "expected"),
    [(0, 0, 2000), (12, 10, 2000), (10, 10, 2000), (5, 10, 3000), (0, 10, 4000)],
)
def test_reference(game, hired, seats, expected):
    island, plant, _ = workplace(game, hired, seats, kind="thermal_power_plant")
    for n, reason in enumerate(("closing", "foreclosed", "occupied")):
        other = extra(island, KIND, 7 + n, 6)
        other.economy.update(engineers_wanted=100, engineers=1)
        (other.ext if reason == "occupied" else other.economy)[reason] = 1
    assert engineer_pay.reference(island, game.config) == expected
    plant.economy["engineer_wage"] *= 10
    island.scratch["engineer_wage"] = 20000
    assert engineer_pay.reference(island, game.config) == expected


def test_reference_caps_each_facility_and_refreshes(game, monkeypatch):
    switches(game, monkeypatch, entry=True)
    island, f, ctx = workplace(game, 20, 10)
    other = extra(island, KIND, 8, 6)
    other.economy.update(engineers_wanted=10, engineers=0)
    assert engineer_pay.reference(island, game.config) == 3000
    island.scratch[labor.CREWS] = (15000, 10)
    labor.Payroll().run_island(island, ctx)
    assert island.economy.average_wage == 1500
    assert island.scratch[engineer_pay.REFERENCE] == 4500
    monkeypatch.setattr(engineer_pay, "vacancies", lambda _: pytest.fail("数え直し"))
    assert ps.entry_pay(island, ctx.defs, ctx.config, f.kind) == 4500


def test_cap_stops_at_reference(game, monkeypatch):
    switches(game, monkeypatch)
    island, f, ctx = workplace(game)
    assert labor.engineer_wage_update(island, f, ctx) == 2029
    f.economy["engineer_wage"] = 2990
    assert labor.engineer_wage_update(island, f, ctx) == 3000
    island.economy.cpi_history[-1] = 150
    f.economy.update(productivity_year=1000, productivity=1200)
    for pay in (3000, 40000):
        f.economy["engineer_wage"] = pay
        assert labor.engineer_wage_update(island, f, ctx) == pay


@pytest.mark.parametrize(
    ("seats", "general", "expected"),
    [(10, 1000, 4000), (0, 1000, 2000), (10, 5000, 5000), (0, 5000, 5000)],
)
def test_empty_offer(game, monkeypatch, seats, general, expected):
    switches(game, monkeypatch)
    island, f, ctx = workplace(game, 0, seats, 40000)
    f.economy["wage"] = general
    for _ in range(60):
        f.economy["engineer_wage"] = labor.engineer_wage_update(island, f, ctx)
        assert f.economy["engineer_wage"] == expected


def test_first_offer_without_a_previous_wage(game, monkeypatch):
    switches(game, monkeypatch)
    island, f, ctx = workplace(game, 0)
    del f.economy["engineer_wage"]
    f.ext[fac.FINISHED] = ctx.turn
    del f.economy["engineers_wanted"]
    other = extra(island, KIND, 9, 6)
    other.economy.update(engineers_wanted=2, engineers=0)
    labor.Payroll().run_island(island, ctx)
    assert fac.engineer_wage_of(ctx.config, f, 1000) == 2000
    ctx = context(game, ctx.turn + 1)
    f.economy.update(engineers_wanted=10, engineer_wage=2000)
    labor.Payroll().run_island(island, ctx)
    assert f.economy["engineer_wage"] == 4000


@pytest.mark.parametrize(
    ("kind", "expected"), [(KIND, 2000), ("stock_exchange", 2029), ("service_office", 2060)]
)
def test_affordability(game, monkeypatch, kind, expected):
    switches(game, monkeypatch)
    island, f, ctx = workplace(game, kind=kind)
    f.accounting = ACCOUNTING_SELF
    island.scratch[ps.ENGINEER_WAGE_ELSEWHERE] = 6000
    island.economy.prices.clear()
    assert labor.engineer_wage_update(island, f, ctx) == expected


def test_ship_order_prices(game, monkeypatch):
    switches(game, monkeypatch)
    island, f, ctx = workplace(game, kind="shipyard")
    f.accounting = ACCOUNTING_SELF
    seen = {"ship": 9999}
    monkeypatch.setattr(labor.ship_orders, "prices_for", lambda *_: seen)

    def profit(defs, config, plant, used, wage, rate):
        assert used is seen
        return 11 * fac.engineers_of(defs, plant)

    monkeypatch.setattr(labor, "variable_profit", profit)
    assert labor.engineer_wage_update(island, f, ctx) == 2011


@pytest.mark.parametrize("cap", [False, True])
def test_poaching_still_raises_pay(game, monkeypatch, cap):
    switches(game, monkeypatch, cap=cap, falls=cap)
    _set(game, monkeypatch, max_raise=0.2, engineers=True)
    island, plant, _ = _short_of_engineers(game, [2200] * 3, accounting="treasury")
    island.economy.average_wage = 800
    ctx = context(game)
    paid = _paid(island)
    plant.economy["engineer_wage"] = labor.engineer_wage_update(island, plant, ctx)
    if cap:
        assert plant.economy["engineer_wage"] < 2000
    labor.Payroll._fill_plants(island, ctx, paid)
    assert plant.economy["engineer_wage"] == 2316


def test_migration_offer_and_home(game, monkeypatch):
    island, _, ctx = workplace(game, 10)
    island.scratch["engineer_wage"] = 2000
    other = extra(island, KIND, 7, 6)
    other.economy.update(engineers_wanted=3, engineers=0, engineer_wage=4000)
    switches(game, monkeypatch, cap=False)
    assert migration.view_of(island, ctx).offer(ENGINEERS) == 2000
    switches(game, monkeypatch)
    view = migration.view_of(island, ctx)
    assert view.offer(ENGINEERS) == 4000
    assert view.here(ENGINEERS) == 2000
    second = extra(island, KIND, 8, 6)
    second.economy.update(engineers_wanted=2, engineers=1, engineer_wage=3000)
    assert migration.view_of(island, ctx).offer(ENGINEERS) == 3750
    island.regime["economy"] = "planned"
    assert migration.view_of(island, ctx).offer(ENGINEERS) == 2000
    island.regime["economy"] = "market"
    second.ext["occupied"] = True
    other.economy["engineers"] = 3
    assert migration.view_of(island, ctx).offer(ENGINEERS) == 2000


@pytest.mark.parametrize(("hired", "target"), [(5, 3000), (10, 2000)])
@pytest.mark.parametrize("growth", [False, True])
def test_turnover_only(game, monkeypatch, hired, target, growth):
    switches(game, monkeypatch, falls=True)
    island, f, ctx = workplace(game, hired, pay=target * 20)
    if growth:
        island.economy.cpi_history[-1] = 150
        f.economy.update(productivity_year=1000, productivity=1200)
    assert labor.engineer_wage_update(island, f, ctx) == target * 20 - target * 19 // 100
    monkeypatch.setitem(ctx.config.get("labor"), "attrition", 0)
    assert labor.engineer_wage_update(island, f, ctx) == target * 20


def test_turnover_floor(game, monkeypatch):
    switches(game, monkeypatch, falls=True)
    island, f, ctx = workplace(game, 10)
    for pay in (1500, 2000):
        f.economy["engineer_wage"] = pay
        assert labor.engineer_wage_update(island, f, ctx) == pay
    f.economy.update(wage=3000, engineer_wage=3001)
    assert labor.engineer_wage_update(island, f, ctx) == 3000


@pytest.mark.parametrize(
    ("left", "expected"), [(5, 3000), (6, 2997), (10, 2985), (20, 2955), (50, 2910)]
)
def test_surplus_rate(game, monkeypatch, left, expected):
    switches(game, monkeypatch, falls=True)
    island, f, ctx = workplace(game, 10, pay=3000, left=left)
    island.economy.average_wage = 1500
    assert labor.engineer_wage_update(island, f, ctx) == expected


def test_lower_of_both_can_cross_reference(game, monkeypatch):
    switches(game, monkeypatch, falls=True)
    island, f, ctx = workplace(game, 10, pay=10000, left=10)
    island.economy.average_wage = 1500
    assert labor.engineer_wage_update(island, f, ctx) == 9930
    island.scratch["engineers_left"] = 50
    assert labor.engineer_wage_update(island, f, ctx) == 9700
    f.economy["engineers"] = 5
    assert labor.engineer_wage_update(island, f, ctx) == 9945
    f.economy.update(engineers=10, engineer_wage=3001)
    for _ in range(30):
        f.economy["engineer_wage"] = labor.engineer_wage_update(island, f, ctx)
    assert f.economy["engineer_wage"] == 2000


def test_office_pay(game, monkeypatch):
    switches(game, monkeypatch, falls=True, entry=True)
    island, f, ctx = workplace(game, 0, pay=40000, kind="service_office")
    island.scratch[ps.ENGINEER_WAGE_ELSEWHERE] = 6000
    assert labor.engineer_wage_update(island, f, ctx) == 4000
    island.scratch[ps.ENGINEER_WAGE_ELSEWHERE] = 2500
    assert labor.engineer_wage_update(island, f, ctx) == 2500
    island.scratch[ps.ENGINEER_WAGE_ELSEWHERE] = 6000
    f.economy.update(engineers=10, engineer_wage=3000)
    assert labor.engineer_wage_update(island, f, ctx) == 2990
    island.scratch["engineers_left"] = 50
    assert labor.engineer_wage_update(island, f, ctx) == 2910


@pytest.mark.parametrize(
    ("cap", "entry", "elsewhere", "expected"),
    [
        (True, True, 6000, 4000),  # 相場が目安より高い
        (True, True, 2500, 2500),
        (True, True, 0, 2000),  # 相場がない: 初めの倍率
        (False, True, 6000, 6000),
        (True, False, 6000, 6000),
    ],
)
def test_office_estimate_matches_its_offer(game, monkeypatch, cap, entry, elsewhere, expected):
    """LB-52 と FM-101 が両方入の時だけ、事業所の見積もりと定価も、募集と同じ低い方で数える。"""
    switches(game, monkeypatch, cap=cap, entry=entry)
    island, f, ctx = workplace(game, 0, pay=2000, kind="service_office")
    if elsewhere:
        island.scratch[ps.ENGINEER_WAGE_ELSEWHERE] = elsewhere
    defs, config = ctx.defs, ctx.config
    pay = ps.entry_pay(island, defs, config, f.kind)
    assert pay == (expected if entry and elsewhere else None)
    seen = ps.at_going_pay(island, config, f, defs)
    assert fac.engineer_wage_of(config, seen, 1000) == expected
    if cap and entry:
        assert labor.engineer_wage_update(island, f, ctx) == expected
    low = ps.quote(island, defs, config, f, ctx.turn)
    monkeypatch.setattr(ps, "opening_pay", lambda *_: 9000)
    assert ps.quote(island, defs, config, f, ctx.turn) > low


def test_planned_is_unchanged(game, monkeypatch):
    switches(game, monkeypatch, falls=True, entry=True)
    island, f, ctx = workplace(game, 10, pay=40000, left=50)
    island.regime["economy"] = "planned"
    f.economy.update(productivity_year=1000, productivity=1200)
    assert labor.engineer_wage_update(island, f, ctx) == 48000
    assert ps.entry_pay(island, ctx.defs, ctx.config, f.kind) is None


def payroll_cost(defs, kind, pay):
    staff = defs.facilities[kind]["staff"]
    return staff["general"] * 1000 + staff["engineer"] * pay


@pytest.mark.parametrize(
    ("entry", "hired", "expected"), [(False, 0, 2000), (True, 0, 4000), (True, 10, 2000)]
)
def test_entry_uses_reference(game, monkeypatch, entry, hired, expected):
    switches(game, monkeypatch, cap=False, entry=entry)
    island, f, ctx = workplace(game, hired)
    island.policy.corporate_tax = 0
    island.scratch["engineer_wage"] = 7000
    defs, config = game.defs, game.config
    cost = payroll_cost(defs, KIND, expected)
    recipe = defs.facilities[KIND]["recipes"]["default"]
    qty = recipe["outputs"]["machinery"]
    capital = 100000
    wear = equipment.yearly_wear(defs, config, KIND, {})
    assert (
        firms.entry_return(island, ctx, KIND, "default", {}, 0, capital)
        == (-12 * cost - wear) / capital
    )
    assert firms.inner_cost(island, ctx, KIND, "default", "machinery", {}) == round(
        cost * 1000 / qty
    )
    pay = ps.entry_pay(island, defs, config, KIND)
    unit = prices.unit_cost(defs, config, KIND, recipe, {}, 1000, engineer_wage=pay)
    assert unit == (cost + prices.capital_cost(defs, config, KIND, {}, 1000)) * 1000 / qty
    # 組が使う鋼材の単価と、使う側の工場の利益をそれぞれ手で出す。
    steel = defs.facilities["steel_mill"]["recipes"]["default"]["outputs"]["steel"]
    price = round(payroll_cost(defs, "steel_mill", expected) * 1000 / steel)
    makers = {"steel": ("steel_mill", "default")}
    inner, extra, _ = firms.group_inner(island, ctx, KIND, "default", makers, {})
    assert inner["steel"] == price and extra > 0
    profit = -cost - recipe["inputs"]["steel"] * price // 1000
    assert firms.group_earnings(island, ctx, KIND, "default", makers, {}, 0, capital) == round(
        profit * extra / (capital + extra)
    )


def test_build_loan_and_start(game, monkeypatch):
    switches(game, monkeypatch, entry=True)
    island, _, ctx = workplace(game, 0)
    cost = payroll_cost(ctx.defs, KIND, 4000)
    stage = firms.EntryExit()

    def inspect(island, ctx, amount, earnings, *args, **kwargs):
        return amount, earnings

    monkeypatch.setattr(stage, "_finance", inspect)
    result = stage._build(island, ctx, KIND, "default", (9, 9), 10000, {}, 0)
    assert result == (11000 + cost * firms.opening_turns(ctx.config), -cost)


@pytest.mark.parametrize(("entry", "expected"), [(False, 40000), (True, 2000)])
def test_buyer_of_a_stopped_plant_pays_the_going_rate(game, monkeypatch, entry, expected):
    """止まっている施設は、買われると前の賃金を捨てて動き出すので、審査と運転資金も目安で見る。管財人が
    動かしている施設は、今の賃金を引き継ぐ。"""
    switches(game, monkeypatch, entry=entry)
    island, f, ctx = workplace(game, 0, pay=40000)
    f.economy["closing"] = 1
    seen = []

    def inspect(island, ctx, amount, earnings, *args, **kwargs):
        seen.append(earnings)
        return "stop", {}

    stage = firms.EntryExit()
    monkeypatch.setattr(stage, "_finance", inspect)
    monkeypatch.setattr(firms.receivership, "asking_price", lambda *_: 1000)
    assert not stage._buy_on_sale(island, ctx, f, {}, 1000, {})
    assert seen == [-payroll_cost(ctx.defs, KIND, expected)]
    assert f.economy["engineer_wage"] == 40000
    monkeypatch.setattr(firms, "in_receivership", lambda _: True)
    assert not stage._buy_on_sale(island, ctx, f, {}, 1000, {})
    assert seen[1] == -payroll_cost(ctx.defs, KIND, 40000)


@pytest.mark.parametrize(("entry", "expected"), [(False, 2000), (True, 4000)])
def test_exchange_opens_with_money_for_the_going_rate(game, monkeypatch, entry, expected):
    """取引所の運転資金は、開いた後の募集と同じ賃金で数える。"""
    switches(game, monkeypatch, entry=entry)
    island, _, ctx = workplace(game, 0)
    turns = ctx.config.get("stocks.exchange_capital_turns")
    need = payroll_cost(ctx.defs, "stock_exchange", expected) * turns
    assert stocks.exchange_capital(island, ctx.defs, ctx.config) == need


@pytest.mark.parametrize("small", [True, False])
def test_entry_price_signal(game, monkeypatch, small):
    switches(game, monkeypatch, entry=True)
    island, _, ctx = workplace(game, 0)
    stage = firms.EntryExit
    monkeypatch.setitem(ctx.config.get("firms.small_entry"), "enabled", small)
    monkeypatch.setattr(stage, "_threshold", staticmethod(lambda *_: 0.1))
    monkeypatch.setattr(stage, "_supplied", staticmethod(lambda *_: {"steel", "electricity"}))
    monkeypatch.setattr(stage, "_site", lambda *_: ((8, 8), 0))
    monkeypatch.setattr(firms, "grid_hookup", lambda *_: None)
    monkeypatch.setattr(firms, "average_prices", lambda *_: {})
    monkeypatch.setattr(firms, "private_allowed", lambda defs, i, k: k == KIND)
    seen = []

    def fill(island, ctx, kind, recipe, shortages, demand, capacity, table, cost):
        seen.append(cost)
        return 0

    monkeypatch.setattr(stage, "_plant_fill", staticmethod(fill))
    firms.entry_price(island, ctx, "machinery")
    qty = ctx.defs.facilities[KIND]["recipes"]["default"]["outputs"]["machinery"]
    capital = prices.capital_cost(ctx.defs, ctx.config, KIND, {}, 1000)
    assert seen == [(payroll_cost(ctx.defs, KIND, 4000) + capital) * 1000 / qty]


def test_thermal_cost(game, monkeypatch):
    switches(game, monkeypatch, entry=True)
    island, _, ctx = workplace(game, 0)
    kind = "thermal_power_plant"
    monkeypatch.setattr(autoplan, "_made", lambda *_: {"coal"})
    monkeypatch.setattr(autoplan, "private_allowed", lambda defs, i, k: k == kind)
    monkeypatch.setattr(autoplan, "average_prices", lambda *_: {})
    cost = autoplan._thermal_cost(island, ctx.defs, ctx.config, "electricity")
    qty = ctx.defs.facilities[kind]["recipes"]["default"]["outputs"]["electricity"]
    capital = prices.capital_cost(ctx.defs, ctx.config, kind, {}, 1000)
    assert cost == (payroll_cost(ctx.defs, kind, 4000) + capital) * 1000 / qty


@pytest.mark.parametrize(
    ("entry", "pay", "expected"), [(False, 7000, 2000), (True, 7000, 7000), (True, None, 4000)]
)
def test_recipe_keeps_own_pay(game, monkeypatch, entry, pay, expected):
    switches(game, monkeypatch, entry=entry)
    island, f, ctx = workplace(game, 0, pay=pay)
    if pay is None:
        del f.economy["engineer_wage"]
    profits = firms.EntryExit._recipe_profits(island, ctx, f, {}, set(), 0)
    assert profits["default"] == -payroll_cost(ctx.defs, KIND, expected)
    assert f.economy.get("engineer_wage") == pay

    # 同じ施設で別の財を作れる例。変動費のうち投入財の値段と設備の傷みは 0。
    island, f, ctx = workplace(game, 0, pay=pay, kind="arms_plant")
    if pay is None:
        del f.economy["engineer_wage"]
    recipe = ctx.defs.facilities[f.kind]["recipes"]["ammunition"]
    cost = payroll_cost(ctx.defs, f.kind, expected)
    floors = market.Market._supply_floors(island, ctx, "ammunition", {}, {})
    assert floors == [cost * 1000 // recipe["outputs"]["ammunition"]]
    assert f.economy.get("engineer_wage") == pay


def test_surplus_includes_inflation_but_not_productivity(game, monkeypatch):
    switches(game, monkeypatch, falls=True)
    island, f, ctx = workplace(game, 10, pay=3000, left=20)
    island.economy.average_wage = 1500
    island.economy.cpi_history[-1] = 112
    f.economy.update(productivity_year=1000, productivity=1200)
    # 余りの −1.5% と物価の +0.5%。入れ替わりは目安ちょうどなので 0。
    assert labor.engineer_wage_update(island, f, ctx) == 2970


def test_small_surplus_under_high_inflation_is_a_raise(game, monkeypatch):
    """技術者の余りが小さく、物価の分を足すと上げになる月は、下げの月として扱わない。"""
    switches(game, monkeypatch, falls=True)
    island, f, ctx = workplace(game, 10, pay=2500, left=6)
    island.economy.average_wage = 1500  # 目安は 3000
    island.economy.cpi_history[-1] = 112
    # 余りの −0.1% と物価の +0.5%
    assert labor.engineer_wage_update(island, f, ctx) == 2510
    f.economy.update(productivity_year=1000, productivity=1012)
    grown = labor.engineer_wage_update(island, f, ctx)
    assert grown > 2510  # 施設の月の生産性の分も乗る
    # 事業所は、相場より高い賃金をそこからさらに上げない（PS-15）
    island, office, ctx = workplace(game, 10, pay=2500, left=6, kind="service_office")
    island.economy.average_wage = 1500
    island.economy.cpi_history[-1] = 112
    island.scratch[ps.ENGINEER_WAGE_ELSEWHERE] = 2200
    assert labor.engineer_wage_update(island, office, ctx) == 2500


def test_migration_without_engineers_or_seats(game, monkeypatch):
    switches(game, monkeypatch)
    island, _, ctx = workplace(game, 0, 0)
    island.economy.workers[fac.ENGINEER] = 0
    view = migration.view_of(island, ctx)
    assert view.offer(ENGINEERS) == view.here(ENGINEERS) == 2000


def test_service_office_new_offer_is_capped_in_payroll(game, monkeypatch):
    switches(game, monkeypatch)
    island, office, ctx = workplace(game, 0, pay=40000, kind="service_office")
    island.scratch[ps.ENGINEER_WAGE_ELSEWHERE] = 9000
    labor.Payroll().run_island(island, ctx)
    assert office.economy["engineer_wage"] == 4000


@pytest.mark.parametrize(
    ("cap", "pay", "expected"),
    [(True, None, None), (True, 40000, 2000), (False, None, None), (False, 40000, 40000)],
)
def test_a_paused_plant_goes_back_to_the_reference(game, monkeypatch, cap, pay, expected):
    """国が休止にした施設（FM-102）には技術者の席が無いので、募集の賃金を新しく付けない。前の賃金は、
    雇用が 0 の施設と同じに目安へ戻し、再開した月に高い賃金で雇い直さない。"""
    switches(game, monkeypatch, cap=cap)
    island, f, ctx = workplace(game, 0, seats=0, pay=pay)
    f.ext[fac.PAUSED] = {"turn": 1, "crew": 50}
    if pay is None:
        del f.economy["engineer_wage"]
    labor.Payroll().run_island(island, ctx)
    assert f.economy.get("engineer_wage") == expected


def conceding(game, patch, margin, share=0.3, pay=20000, hired=10, kind=KIND):
    """採算が 1 か月 margin × 技術者の席 の施設（LB-54）。目安は 2000。"""
    switches(game, patch, falls=True)
    patch.setitem(game.config.get("labor"), "engineer_pay_concession", share)
    island, f, ctx = workplace(game, hired, pay=pay, kind=kind)
    f.accounting = ACCOUNTING_SELF
    seats = fac.engineers_of(game.defs, f)
    patch.setattr(labor, "margin_after_wear", lambda *_: margin * seats)
    return island, f, ctx


@pytest.mark.parametrize(
    ("share", "margin", "expected"),
    [
        (0, -5000, 19820),  # 切: 入れ替わる人の分（LB-52）だけ
        (0.3, 0, 19820),  # 採算が合う
        (0.3, -1000, 19000),  # 採算の合う所まで
        (0.3, -100, 19820),  # 入れ替わりの分の方が大きい
        (0.3, -9000, 14000),  # 1 か月に 3 割まで
        (1, -9000, 11000),
        (1, -50000, 2000),  # 目安より下げない
    ],
)
def test_a_losing_plant_talks_its_engineers_down(game, monkeypatch, share, margin, expected):
    island, f, ctx = conceding(game, monkeypatch, margin, share)
    assert labor.engineer_wage_update(island, f, ctx) == expected


def test_who_does_not_talk_pay_down(game, monkeypatch):
    """国庫直轄（赤字は国が払う）・計画経済・産出のない施設と、目安までの賃金は、話し合いで下げない。"""
    island, f, ctx = conceding(game, monkeypatch, -50000, 1)
    f.accounting = "treasury"
    assert labor.engineer_wage_update(island, f, ctx) == 19820
    f.accounting = ACCOUNTING_SELF
    island.regime["economy"] = "planned"
    assert labor.engineer_wage_update(island, f, ctx) == 20000
    island.regime["economy"] = "market"
    f.economy["engineer_wage"] = 2000
    assert labor.engineer_wage_update(island, f, ctx) == 2000
    f.economy.update(wage=3000, engineer_wage=20000)
    assert labor.engineer_wage_update(island, f, ctx) == 3000  # 一般の賃金より下げない
    island, office, ctx = conceding(game, monkeypatch, -50000, 1, kind="service_office")
    island.scratch[ps.ENGINEER_WAGE_ELSEWHERE] = 2000
    assert labor.engineer_wage_update(island, office, ctx) == 19820


def test_the_margin_is_the_yardstick_of_the_lowest_ask(game, monkeypatch):
    """採算は、売り値の下限（変動費と設備の傷み）と同じ物差し: 値段が下限のとき、ちょうど 0。"""
    island, f, _ = workplace(game, 10, pay=9000)
    defs, config = game.defs, game.config
    seen = dict(island.economy.prices)
    for _ in range(60):
        seen["machinery"] = prices.unit_floor(defs, config, f, "machinery", seen, 1000, 0)
    out = fac.outputs_of(defs, f)["machinery"]
    margin = prices.margin_after_wear(defs, config, f, seen, 1000, 0)
    assert abs(margin) <= out / 1000 + 2
    seen["machinery"] += 100
    assert prices.margin_after_wear(defs, config, f, seen, 1000, 0) > margin
    # 生産補助の分は、売り値に足して見る
    assert prices.margin_after_wear(defs, config, f, seen, 1000, 0, 1000) > margin


def test_planned_recipe_keeps_old_cost(game, monkeypatch):
    switches(game, monkeypatch, entry=True)
    island, f, ctx = workplace(game, 0, pay=7000)
    island.regime["economy"] = "planned"
    profits = firms.EntryExit._recipe_profits(island, ctx, f, {}, set(), 0)
    assert profits["default"] == -payroll_cost(ctx.defs, KIND, 2000)


@pytest.mark.parametrize("reason", ["closing", "foreclosed", "occupied"])
def test_statistics_leave_out_halted_plants(game, reason):
    """止まった施設に残った前の技術者の数は、統計の人数と平均賃金に入れない。"""
    island, f, _ = workplace(game, 5, 10, 2000)
    f.workers = 50
    halted = extra(island, KIND, 8, 6)
    halted.economy.update(wage=1000, engineer_wage=90000, engineers=40, engineers_wanted=40)
    (halted.ext if reason == "occupied" else halted.economy)[reason] = 1
    halted.workers = 0
    stats = records._engineers(island, game.defs, game.config)
    assert stats["engineers.seated"] == 5
    assert stats["engineers.wage"] == 2000
