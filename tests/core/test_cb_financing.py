"""中央銀行の引き受け制限と、そのターンの予算・入札・国債の支払いを確かめる。"""

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger
from hakoniwa_core.economy import BONDS, Payer, debt, funds
from hakoniwa_core.economy.households import jobless_layer
from hakoniwa_core.modules.bonds import Bonds, BudgetFinancing, set_bond_policy
from hakoniwa_core.modules.fiscal import Budget
from hakoniwa_core.modules.labor import Payroll
from hakoniwa_core.modules.population import FARMING
from hakoniwa_core.state import WorldState
from hakoniwa_core.trade import abroad
from hakoniwa_core.trade import money as fxmoney
from tests.core.test_finance import books_ok, context, open_books
from tests.core.test_rules import add, make_island
from tests.core.test_rules import game as game  # noqa: F401


@pytest.fixture
def rule(game, monkeypatch):
    monkeypatch.setitem(game.config.raw["bonds"]["cb_financing"], "enabled", True)
    monkeypatch.setitem(game.config.raw["fiscal"], "reserve_margin", 0)


def _country(game, cpi=110):
    island = make_island(game)
    island.regime["economy"] = "market"
    island.economy.started = 0
    island.economy.cpi_history = [100] * 12 + [cpi]
    island.policy.bond_unsold = "underwrite"
    island.policy.cb_independent = False
    world = WorldState(seed=1, turn=12, islands={island.id: island})
    ctx = context(game, world)
    ctx.before = world
    return world, island, ctx


def _fund_budget(island, ctx):
    stage = BudgetFinancing()
    stage.resolve({island.id: stage.collect(island, ctx)}, ctx)
    Budget().run_island(island, ctx)


@pytest.mark.parametrize(("cpi", "expected"), [(104, [80, 100]), (105, [80, 100]), (106, [])])
def test_line_applies_to_unsold_and_direct_underwriting(game, rule, cpi, expected):
    _, island, ctx = _country(game, cpi)
    set_bond_policy(island, {"issue": 80, "underwrite": 100}, ctx)
    _fund_budget(island, ctx)
    Bonds().run_island(island, ctx)
    assert list(debt.holdings_of(island, ledger.CB).values()) == expected
    assert "underwrite_order" not in island.economy.finance


def test_disabled_rule_allows_high_inflation_underwriting(game):
    assert game.config.get("bonds.cb_financing.enabled") is False
    _, island, ctx = _country(game)
    set_bond_policy(island, {"issue": 80, "underwrite": 100}, ctx)
    _fund_budget(island, ctx)
    Bonds().run_island(island, ctx)
    assert list(debt.holdings_of(island, ledger.CB).values()) == [80, 100]
    assert "bonds.cb_financing_cut" not in island.stats
    assert "bonds.cb_financing_short" not in island.stats


@pytest.mark.parametrize(("cash", "construction", "short"), [(330, 50, 0), (250, 0, 30)])
def test_same_turn_budget_cuts_discretionary_commitments(game, rule, cash, construction, short):
    _, island, ctx = _country(game)
    essential = {
        "civil_servants": 41,
        "state_facilities": 43,
        "education": 35,
        "security": 32,
        "unemployment": 53,
        "defense_personnel": 39,
        "price_subsidy": 37,
    }
    discretionary = ["construction", "housing", "subsidies", "warehouse", "defense_procurement"]
    island.economy.spending = {**essential, **dict.fromkeys(discretionary, 110)}
    island.policy.budget.update(dict.fromkeys(essential.keys() | set(discretionary), 1_200))
    ledger.pay(island, ledger.CB, ledger.GOV, cash, "tax_income")

    _fund_budget(island, ctx)
    assert island.stats["bonds.cb_financing_cut"] == 500 - construction
    assert island.stats.get("bonds.cb_financing_short", 0) == short
    assert not island.bonds
    if not short:
        for item, amount in essential.items():
            payer = Payer(ledger.GOV, item)
            assert funds.available(island, payer) >= amount
            funds.pay(island, payer, ledger.CB, amount, "tax_income")
    # 途中の新しい税収があっても、発注枠はこのターンの配分を超えない。
    ledger.pay(island, ledger.CB, ledger.GOV, 1_000, "tax_income")
    assert {item: funds.available(island, Payer(ledger.GOV, item)) for item in discretionary} == {
        **dict.fromkeys(discretionary, 0),
        "construction": construction,
    }
    assert island.policy.budget["construction"] == 1_200


def test_domestic_bank_buys_at_ordinary_auction_before_budget_cut(game, rule):
    _, island, ctx = _country(game)
    facility = add(island, "bank", 5, 5)
    bank = ledger.bank_entity(facility.id)
    island.economy.banks.append(facility.id)
    ledger.pay(island, ledger.CB, bank, 100, "bond_interest")
    island.economy.spending = {"civil_servants": 50, "construction": 100}
    island.policy.budget["construction"] = 1_200
    expected, _ = Bonds._auction(island, ctx, 150, 500)
    assert 50 < expected[bank] < 150

    _fund_budget(island, ctx)
    assert debt.holdings_of(island, ledger.CB) == {}
    assert sum(debt.holdings_of(island, bank).values()) == expected[bank]
    assert island.stats["bonds.cb_financing_cut"] == 150 - expected[bank]
    assert funds.available(island, Payer(ledger.GOV, "construction")) == expected[bank] - 50


def test_essential_shortfall_leaves_no_discretionary_room_even_after_rounding(game, rule):
    _, island, ctx = _country(game)
    island.economy.spending = {"civil_servants": 2, "state_facilities": 3, "construction": 100}
    island.policy.budget["construction"] = 1_200
    ledger.pay(island, ledger.CB, ledger.GOV, 1, "tax_income")

    _fund_budget(island, ctx)
    assert island.stats["bonds.cb_financing_short"] == 4
    assert island.stats["bonds.cb_financing_cut"] == 100
    assert funds.available(island, Payer(ledger.GOV, "construction")) == 0


def test_current_benefit_rate_is_reserved_before_construction(game, rule):
    _, island, ctx = _country(game)
    tile = island.tile(5, 5)
    tile.population = 100
    # 村の自給分が入らない定義にして、雇用前のすべての一般労働者を手当の対象にする。
    tile.ext[FARMING] = False
    island.economy.banks.append(add(island, "bank", 6, 5).id)
    layer = jobless_layer(island)
    island.economy.households[layer] = {}
    island.economy.average_wage = 10
    island.policy.unemployment_benefit = 5_000
    expected = 5 * fac.labor_force(game.defs, island, tile)
    assert expected > 0
    island.economy.spending = {"construction": 100}
    island.policy.budget["construction"] = 1_200
    ledger.pay(island, ledger.CB, ledger.GOV, expected + 30, "tax_income")

    _fund_budget(island, ctx)
    Payroll._benefits(island, ctx)
    assert funds.spent(island)["unemployment"] == expected
    assert funds.available(island, Payer(ledger.GOV, "construction")) == 30
    assert island.stats["bonds.cb_financing_cut"] == 70


def test_refinancing_and_interest_are_paid_once_before_discretionary_budget(game, rule):
    _, island, ctx = _country(game)
    bank = ledger.bank_entity(add(island, "bank", 5, 5).id)
    for term, face in [(6, 12_000), (24, 24_000)]:
        bond = debt.issue_bond(island, face, term, 1_200, ctx.turn - 6)
        ledger.create(island, bank, ledger.bond_item(bond.id), ledger.GOV, face, "bond_issue")
        debt.bought(island, bank, bond.id, face)
    maturing, continuing = island.bonds
    island.economy.spending = {"civil_servants": 100}
    ledger.pay(island, ledger.CB, ledger.GOV, 100, "tax_income")
    open_books(island)
    set_bond_policy(island, {"underwrite": 100_000}, ctx)

    _fund_budget(island, ctx)
    assert funds.spent(island)[BONDS] == 12_360
    assert funds.available(island, Payer(ledger.GOV, "civil_servants")) == 100
    assert "bonds.cb_financing_short" not in island.stats
    Bonds().run_island(island, ctx)
    received = {
        kind: sum(
            e.amount for e in island.journal if e.kind == kind and e.debit == ledger.reserve(bank)
        )
        for kind in ("bond_redemption", "bond_interest")
    }
    assert received == {"bond_redemption": 12_000, "bond_interest": 360}
    assert debt.outstanding(island, maturing) == 0
    assert debt.holders(island, continuing) == {bank: 24_000}
    assert sum(debt.holdings_of(island, ledger.CB).values()) == 12_360
    assert "default_turn" not in island.economy.finance
    books_ok(game, island)


def test_foreign_order_budget_is_shared_between_early_and_late_auctions(game, rule, monkeypatch):
    world, island, ctx = _country(game)
    holder = make_island(game)
    holder.id = 2
    holder.economy.started = 0
    world.islands[holder.id] = holder
    fxmoney.transfer(
        world, island.id, (island.id, ledger.CB), (holder.id, ledger.GOV), 300, "fx_exchange"
    )
    island.economy.spending = {"construction": 60}
    island.policy.budget["construction"] = 1_200

    def bids(world, ctx, **kwargs):
        cash = fxmoney.holding(holder, ledger.GOV, island.id)
        return {island.id: [abroad.Bid(holder.id, ledger.GOV, budget=min(cash, 100), target=100)]}

    monkeypatch.setattr(abroad, "orders", bids)
    _fund_budget(island, ctx)
    assert debt.holdings_of(island, abroad.holder_name(holder.id, ledger.GOV)) == {1: 60}
    funds.pay(island, Payer(ledger.GOV, "construction"), ledger.CB, 60, "tax_income")
    Bonds().resolve({}, ctx)
    assert sum(debt.holdings_of(island, abroad.holder_name(holder.id, ledger.GOV)).values()) == 100
    assert [(entry.kind, entry.args["amount"]) for entry in holder.log] == [
        ("foreign_bonds_bought", 100)
    ]
