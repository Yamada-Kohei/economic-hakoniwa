"""工事が仕上がるターンの作業員の人数と賃金（LB-51、切り替え labor.pay_finishing_crew）を、小さな
手作りの島で確かめる。民営の工事が集める、動き出すときの手元の資金（FM-98）も見る。"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger
from hakoniwa_core.economy import (
    CONSTRUCTION,
    ENGINEERS,
    GENERAL,
    OWNERS,
    books,
    facility_entity,
    funds,
    producer_services,
    productivity,
)
from hakoniwa_core.economy.households import household, set_workers
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.economy.start import operating_cost
from hakoniwa_core.modules.firms import EntryExit
from hakoniwa_core.modules.infrastructure import contracts
from hakoniwa_core.units import part
from tests.core.test_balance_round7 import base as base  # noqa: F401  （試験の部品を使い回す）
from tests.core.test_balance_round7 import market_island as warmed_island
from tests.core.test_contractor_sites import farm_site
from tests.core.test_contractors import market_island, private_contractor
from tests.core.test_finance import context
from tests.core.test_rules import add, run
from tests.core.test_rules import game as game  # noqa: F401  （試験の部品を使い回す）

STAGES = ["employment", "construction", "payroll"]
CREW = 200  # 農場の工事の人手（2 ターン）


@pytest.fixture
def paid(game, monkeypatch):
    monkeypatch.setitem(game.config.raw["labor"], "pay_finishing_crew", True)


def last_turn(island, **kw):
    """あと 1 ターンで仕上がる農場の工事。"""
    site = farm_site(island, **kw)
    site.progress = 1000
    return site


def wages(island) -> int:
    return books.sector(island, books.CONSTRUCTION).get("wages", 0)


def used(island) -> int:
    return funds.fiscal_state(island)["used"].get(CONSTRUCTION, 0)


def test_the_switch_is_on_by_default(game):
    assert game.config.get("labor.pay_finishing_crew") is True


def test_switched_off_the_last_month_is_not_paid(game, monkeypatch):
    # 切なら前の計算のまま
    monkeypatch.setitem(game.config.raw["labor"], "pay_finishing_crew", False)
    island = market_island(game)
    site = last_turn(island)
    run(game, island, STAGES)
    assert site.built
    assert wages(island) == 0


def test_the_state_pays_the_crew_in_the_month_it_finishes(game, paid):
    island = market_island(game)
    site = last_turn(island)
    before = used(island)
    run(game, island, STAGES)
    assert site.built and site.workers == 0
    pay = CREW * site.economy["wage"]
    assert wages(island) == pay
    assert used(island) - before == pay  # 公共事業費から
    assert site.economy["capital"] == pay  # 設備の額に入る（資材は初めから置いてある）


@pytest.mark.parametrize(("on", "crew"), [(False, CREW), (True, CREW * 3 // 10)])
def test_the_last_month_hires_only_for_the_work_that_is_left(game, monkeypatch, on, crew):
    # 残りの進みが 3 割なら、入では人手も 3 割。どちらも同じ月に仕上がる
    monkeypatch.setitem(game.config.raw["labor"], "pay_finishing_crew", on)
    for stages in (STAGES[:1], STAGES):
        island = market_island(game)
        site = farm_site(island)
        site.progress = 1700  # 2 ターン（2000）の工事
        run(game, island, stages)
        assert site.workers == (0 if site.built else crew)
    assert site.built
    assert wages(island) == (crew * site.economy["wage"] if on else 0)


def test_the_contractor_is_asked_only_for_the_work_that_is_left(game, paid):
    # 土木業者に頼む分も、残りの分だけ（代金は届けた量で払う。IN-41）
    island = market_island(game)
    private_contractor(game, island)
    site = farm_site(island)
    site.progress = 1700
    run(game, island, [*STAGES, "infrastructure"])
    assert site.built
    assert island.stats["works.contracted_sites"] == CREW * 3 // 10
    assert wages(island) == 0


def test_the_contractor_and_the_sites_own_crew_are_each_paid_once(game, paid):
    # 土木業者が受けきれない分は工事がじかに雇う。仕上がる月も、代金と賃金を 1 度ずつ払う
    island = market_island(game)
    f = private_contractor(game, island)
    site = last_turn(island, private=True)
    entity = facility_entity(site.id)
    ledger.pay(island, ledger.GOV, entity, 10**7, "capital_injection")
    before = ledger.money(island, entity)
    run(game, island, STAGES)
    assert site.built
    done = f.economy[contracts.DELIVERED] // 1000
    assert 0 < done < CREW
    price, pay = books.facility_items(island)[f.id][books.SALES], site.economy["wage"]
    assert books.sector(island, books.CONSTRUCTION)["contracted"] == price > 0
    assert wages(island) == (CREW - done) * pay
    assert before - ledger.money(island, entity) == price + (CREW - done) * pay


def test_spare_engineers_on_the_crew_are_paid_as_engineers(game, paid):
    # 通勤圏の外の工事には、席の無い技術者が作業員として入る。仕上がる月の賃金も技術者の層に払う
    island = market_island(game)
    site = last_turn(island, x=12, y=12)
    set_workers(island, game.defs, fac.ENGINEER, 400)
    layer = household(ENGINEERS)
    before = ledger.money(island, layer)
    run(game, island, STAGES[:2])  # 賃金の段より前に、もう払ってある
    assert site.built
    pay = CREW * site.economy["wage"]
    assert wages(island) == pay
    assert ledger.money(island, layer) - before == pay - part(pay, island.policy.income_tax)


def test_a_site_past_its_term_is_still_finished(game, paid):
    # 工期が短く変わって、進みがもう足りている工事も、人を雇って仕上げる（止まったままにしない）
    island = market_island(game)
    site = farm_site(island)
    site.progress = 2000
    run(game, island, STAGES)
    assert site.built


def test_the_households_get_the_wage_after_the_income_tax(game, monkeypatch):
    # 同じ島を切と入で回し、家計の預金の合計の違いが、作業員の手取りになる
    money = []
    for on in (False, True):
        monkeypatch.setitem(game.config.raw["labor"], "pay_finishing_crew", on)
        island = market_island(game)
        island.policy.unemployment_benefit = 0  # 手当は平均賃金で決まるので、この比べでは止める
        site = last_turn(island)
        run(game, island, STAGES)
        money.append(sum(ledger.money(island, household(k)) for k in island.economy.households))
    pay = CREW * site.economy["wage"]
    assert money[1] - money[0] == pay - part(pay, island.policy.income_tax) > 0


def test_a_company_pays_from_the_sites_own_deposit(game, paid):
    island = market_island(game)
    site = last_turn(island, private=True)
    entity = facility_entity(site.id)
    ledger.pay(island, ledger.GOV, entity, 10**7, "capital_injection")
    before, public = ledger.money(island, entity), used(island)
    run(game, island, STAGES)
    assert site.built
    pay = CREW * site.economy["wage"]
    assert wages(island) == pay
    assert before - ledger.money(island, entity) == pay
    assert used(island) == public


def test_an_expansion_pays_before_it_becomes_part_of_the_building(game, paid):
    # 建て増しの工事は、仕上がると消える。消える前に払い、設備の額は元の施設へ足す
    island = market_island(game)
    farm = add(island, "farm", 6, 6)
    farm.economy["target"] = 0  # 農場そのものは人を雇わない
    site = last_turn(island, x=-1, y=-1)
    site.ext.update({fac.EXPANDS: farm.id, fac.SITE: [6, 6]})
    capital = farm.economy.get("capital", 0)
    run(game, island, STAGES)
    assert site not in island.facilities and fac.size_of(farm) == 2
    pay = CREW * site.economy["wage"]
    assert wages(island) == pay
    assert farm.economy["capital"] - capital == pay


def test_a_site_that_goes_on_is_paid_once(game, paid):
    # 仕上がらない月は、今までどおり賃金の段で 1 度だけ払う
    island = market_island(game)
    site = farm_site(island)
    run(game, island, STAGES)
    assert not site.built
    assert wages(island) == CREW * site.economy["wage"]


def test_the_crew_counts_in_the_average_wage(game, paid):
    island = market_island(game)
    site = last_turn(island)
    farm = add(island, "farm", 7, 7)
    farm.economy["wage"] = 3 * island.economy.average_wage
    run(game, island, STAGES)
    crew, hands = CREW * site.economy["wage"], sum(f.workers for f in island.facilities)
    assert hands > 0
    rest = sum(items.get(books.WAGES, 0) for items in books.facility_items(island).values())
    assert island.economy.average_wage == (crew + rest) // (CREW + hands)


def test_a_private_site_raises_more_opening_money(game, base, monkeypatch):  # noqa: F811
    # FM-98: 建設費の 1 割増しと一緒に集める支払いは、切なら firms.operating_turns ターン分、
    # 入なら firms.opening_turns ターン分
    defs, config = game.defs, game.config
    prices = initial_prices(defs, config)
    kind, capital = "textile_mill", 10**6
    raised = {}
    for on, turns in ((False, "operating_turns"), (True, "opening_turns")):
        monkeypatch.setitem(config.raw["labor"], "pay_finishing_crew", on)
        world = copy.deepcopy(base)
        island, ctx = warmed_island(world), context(game, world)
        owners, general = household(OWNERS), household(GENERAL)
        ledger.pay(island, general, owners, ledger.money(island, general) // 2, "layer_transfer")
        pos = next(
            (t.x, t.y)
            for t in sorted(island.tiles, key=lambda t: (t.y, t.x))
            if fac.is_land(defs, t.terrain) and island.facility_at(t.x, t.y) is None
        )
        probe = productivity.probe(island, defs, config, kind, "default", pos, part=500)
        cost = producer_services.entry_prices(island, defs, config, probe, prices, ctx.turn)
        start = operating_cost(defs, config, probe, cost, island.economy.average_wage, 0)
        before = {f.id for f in island.facilities}
        failure = EntryExit()._build(
            island, ctx, kind, "default", pos, capital, prices, 0, earnings=capital, portion=500
        )
        assert failure is None, failure
        site = next(f for f in island.facilities if f.id not in before)
        raised[on] = ledger.money(island, facility_entity(site.id))
        assert raised[on] == capital + capital // 10 + start * config.get(f"firms.{turns}")
    assert raised[True] > raised[False]
