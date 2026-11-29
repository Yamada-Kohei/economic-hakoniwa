"""国債の発行枠と、支払いの優先順位を国債・予算の段で確かめる。"""

import json

import pytest

from hakoniwa_core import ledger
from hakoniwa_core.economy import Payer, debt, deficit, funds
from hakoniwa_core.modules.bonds import Bonds, set_bond_policy
from hakoniwa_core.modules.fiscal import Budget
from hakoniwa_core.state import WorldState
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.state.serialize import world_from_dict, world_to_dict
from tests.core.test_finance import context, run
from tests.core.test_rules import add, make_island
from tests.core.test_rules import game as game  # noqa: F401


def _set_rule(game, monkeypatch, *, window_turns=12, max_ratio=0.25):
    bonds = game.config.raw["bonds"]
    monkeypatch.setitem(
        bonds,
        "deficit_rule",
        {"enabled": True, "window_turns": window_turns, "max_ratio": max_ratio},
    )
    monkeypatch.setitem(bonds, "buffer_turns", 0)


def _country(game, turn=7):
    island = make_island(game)
    island.regime["economy"] = "market"
    island.economy.started = 0
    world = WorldState(seed=1, turn=turn - 1, islands={island.id: island})
    return world, island, context(game, world)


def _issued(island):
    return sum(
        e.amount
        for e in island.journal
        if e.kind == "bond_issue" and e.debit == ledger.TREASURY_ACCOUNT
    )


@pytest.mark.parametrize(
    ("taxes", "allocations"),
    [
        (1_000, {"civil_servants": 120, "state_facilities": 80, "construction": 50, "housing": 0}),
        (400, {"civil_servants": 60, "state_facilities": 40, "construction": 0, "housing": 0}),
    ],
)
def test_policy_spending_is_cut_in_payment_order_before_auction(
    game, monkeypatch, taxes, allocations
):
    _set_rule(game, monkeypatch)
    monkeypatch.setitem(game.config.raw["fiscal"], "reserve_margin", 0)
    _, island, ctx = _country(game)
    spending = {"civil_servants": 120, "state_facilities": 80, "construction": 100, "housing": 100}
    ledger.pay(island, ledger.CB, ledger.GOV, taxes, "tax_income")
    # 税以外の国庫歳入は、発行枠を増やさない。
    ledger.pay(island, ledger.CB, ledger.GOV, 500, "cb_payment")
    for item, amount in spending.items():
        funds.pay(island, Payer(ledger.GOV, item), "bank:1", amount, "wage")
    ledger.pay(island, ledger.GOV, ledger.CB, ledger.money(island, ledger.GOV), "bond_interest")

    calls = []
    auction = Bonds._auction

    def record_auction(island, ctx, face, wanted, foreign):
        calls.append(face)
        return auction(island, ctx, face, wanted, foreign)

    monkeypatch.setattr(Bonds, "_auction", staticmethod(record_auction))
    Bonds().run_island(island, ctx)
    assert calls == [sum(allocations.values())]
    assert _issued(island) == sum(allocations.values())
    assert island.scratch["deficit_rule_cut"] == {
        item: amount - allocations[item]
        for item, amount in spending.items()
        if amount > allocations[item]
    }

    # 次の月には国庫の不足として、高い項目から取り置き、同順位は比例配分する。
    ctx.turn += 1
    island.economy.spending = spending
    island.policy.budget.update(construction=12_000, housing=12_000)
    island.scratch.clear()
    Budget().run_island(island, ctx)
    assert {
        item: funds.available(island, Payer(ledger.GOV, item)) for item in spending
    } == allocations


def test_central_bank_purchases_share_one_rolling_limit_after_loading(game, monkeypatch):
    _set_rule(game, monkeypatch, window_turns=2)
    world, island, ctx = _country(game)
    # 買い手の市中銀行はない。入札の売れ残りも直接引き受けも中央銀行が買う。
    stage = Bonds()
    ledger.pay(island, ledger.CB, ledger.GOV, 400, "tax_income")
    set_bond_policy(island, {"issue": 80, "underwrite": 100}, ctx)
    stage.run_island(island, ctx)
    assert list(debt.holdings_of(island, ledger.CB).values()) == [80, 20]
    deficit.record(island, ctx)

    world.turn = ctx.turn
    world = world_from_dict(json.loads(json.dumps(world_to_dict(world))))
    island = world.islands[island.id]
    ctx = context(game, world)
    ledger.pay(island, ledger.CB, ledger.GOV, 200, "tax_corporate")
    set_bond_policy(island, {"underwrite": 100}, ctx)
    stage.run_island(island, ctx)
    assert _issued(island) == 50  # (400 + 200) / 4 − 100
    deficit.record(island, ctx)

    ctx.turn += 1
    island.scratch.clear()
    island.journal.clear()
    ledger.pay(island, ledger.CB, ledger.GOV, 400, "tax_consumption")
    set_bond_policy(island, {"issue": 150}, ctx)
    stage.run_island(island, ctx)
    assert _issued(island) == 100  # (200 + 400) / 4 − 50。最初の月の税と発行は窓から外れる。


def test_maturing_principal_and_interest_are_funded_outside_the_limit(game, monkeypatch):
    _set_rule(game, monkeypatch, max_ratio=0)
    _, island, ctx = _country(game)
    island.policy.cb_independent = True
    island.policy.bond_unsold = "cut"
    facility = add(island, "bank", 5, 5)
    island.economy.banks.append(facility.id)
    bank = f"bank:{facility.id}"
    for term, face in [(6, 12_000), (24, 24_000)]:
        bond = debt.issue_bond(island, face, term, 1_200, ctx.turn - 6)
        ledger.create(island, bank, ledger.bond_item(bond.id), ledger.GOV, face, "bond_issue")
        debt.bought(island, bank, bond.id, face)
    maturing, continuing = island.bonds
    island.journal.clear()
    set_bond_policy(island, {"issue": 100_000}, ctx)

    Budget().run_island(island, ctx)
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
    assert "default_turn" not in island.economy.finance
    assert ledger.money(island, ledger.GOV) >= ledger.interest(continuing.face, continuing.rate)
    deficit.record(island, ctx)
    assert island.economy.finance[deficit.HISTORY] == [[ctx.turn, 0, 0]]


def test_off_matches_the_legacy_configuration_for_the_same_seed(game, monkeypatch):
    bonds = game.config.raw["bonds"]
    assert bonds["deficit_rule"]["enabled"] is False

    def play():
        world = generate_world(3, 1, game.config, game.defs)

        def borrow(island):
            return [("set_bond_policy", {"underwrite": 50_000})] if island.has_economy else []

        run(game, world, 4, extra=borrow)
        island = next(iter(world.islands.values()))
        assert any(
            e.kind == "bonds_underwritten" and e.args["amount"] == 50_000 for e in island.log
        )
        assert deficit.HISTORY not in island.economy.finance
        return world_to_dict(world), island.stats, island.journal

    expected = play()
    monkeypatch.delitem(bonds, "deficit_rule")
    assert play() == expected
