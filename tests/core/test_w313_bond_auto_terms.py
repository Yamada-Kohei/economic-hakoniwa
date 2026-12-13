"""W-313（ST-8）: 国債の自動発行の満期分散（bonds.diversified_auto_terms）の単体試験。"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core import ledger
from hakoniwa_core.autoplan import plan_turn, queue_orders
from hakoniwa_core.economy import banks, debt
from hakoniwa_core.economy.start import default_policy
from hakoniwa_core.game import load_game
from hakoniwa_core.modules.bonds import UNDERWRITE, Bonds
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.units import BASIS
from tests.core.test_finance import books_ok, context, island_of, open_books, order


@pytest.fixture(scope="module")
def game():
    return load_game()


def _enable_diversified(monkeypatch, game, enabled: bool = True) -> None:
    monkeypatch.setitem(game.config.raw["bonds"]["diversified_auto_terms"], "enabled", enabled)


def test_default_off_keeps_single_1y_term(game):
    """既定（切）は従来の 1 年債 100% をそのまま返す。"""
    assert debt.diversified_auto_terms_on(game.config) is False
    assert debt.auto_terms(game.config) == {"bond_1y": 1.0}
    policy = default_policy(game.defs, game.config, 10_000)
    assert policy.bond_terms == {"bond_1y": BASIS}


def test_enabled_returns_diversified_terms(monkeypatch, game):
    """入にすると既定の満期割合が 1年 30%・5年 50%・10年 20% になる。"""
    _enable_diversified(monkeypatch, game, True)
    assert debt.diversified_auto_terms_on(game.config) is True
    assert debt.auto_terms(game.config) == {"bond_1y": 0.3, "bond_5y": 0.5, "bond_10y": 0.2}
    policy = default_policy(game.defs, game.config, 10_000)
    assert policy.bond_terms == {"bond_1y": 3000, "bond_5y": 5000, "bond_10y": 2000}


@pytest.mark.parametrize("clear_policy", [False, True])
def test_raise_funds_splits_in_short_to_long_order(monkeypatch, game, clear_policy):
    """入時の raise_funds は 1y → 5y → 10y の順に 30/50/20 で発行し、端数を末尾に載せる。"""
    _enable_diversified(monkeypatch, game, True)
    world = generate_world(1, 3, game.config, game.defs)
    island = island_of(world, "market")
    if clear_policy:
        island.policy.bond_terms = {}
    ctx = context(game, world)
    open_books(island)
    before_count = len(island.bonds)

    raised = Bonds().raise_funds(island, ctx, 100_003, "bonds_issued")

    assert raised == 100_003
    new_bonds = island.bonds[before_count:]
    assert [(b.term, b.face) for b in new_bonds] == [
        (12, 30_000),
        (60, 50_001),
        (120, 20_002),
    ]
    books_ok(game, island)


def test_raise_funds_absorbs_short_terms_first_when_bank_budget_tight(monkeypatch, game):
    """入札予算が発行額より少ないときは、短期（1y）から先に市中が吸収し、長期（10y）が残る。"""
    _enable_diversified(monkeypatch, game, True)
    world = generate_world(1, 3, game.config, game.defs)
    island = island_of(world, "market")
    island.policy.cb_independent = False
    island.policy.bond_unsold = UNDERWRITE
    bank = banks.active_banks(island)[0]

    # 入札予算（超過準備 - keep）がちょうど 50,000 程度になるよう、他銀行を除き準備を調整する
    assert len(banks.active_banks(island)) == 1
    ctx = context(game, world)
    # 建国直後の余剰準備と留保分を考慮し、入札予算がちょうど 50,000 になるよう調整する
    from hakoniwa_core.modules.bonds import auction_budget

    cur_budget = auction_budget(island, ctx, bank)
    target_budget = 50_000
    assert cur_budget > target_budget
    excess_reduce = cur_budget - target_budget
    ledger.post(
        island,
        ledger.issued(ledger.CB, ledger.RESERVE),
        ledger.reserve(bank),
        excess_reduce,
        "cb_loan",
    )
    assert auction_budget(island, ctx, bank) == target_budget

    open_books(island)
    before_count = len(island.bonds)
    raised = Bonds().raise_funds(island, ctx, 100_000, "bonds_issued")
    assert raised == 100_000

    new_bonds = island.bonds[before_count:]
    assert [b.term for b in new_bonds] == [12, 60, 120]
    b1y, b5y, b10y = new_bonds
    h1y = debt.holders(island, b1y)
    h5y = debt.holders(island, b5y)
    h10y = debt.holders(island, b10y)

    # 1年債（30,000）は全額を市中銀行が落札、5年債（50,000）は残り予算で一部落札＋中銀引き受け、
    # 10年債（20,000）は全額が中銀引き受けになる
    assert h1y.get(bank, 0) == 30_000 and h1y.get(ledger.CB, 0) == 0
    assert h5y.get(bank, 0) > 0 and h5y.get(ledger.CB, 0) > 0
    assert h10y.get(bank, 0) == 0 and h10y.get(ledger.CB, 0) == 20_000
    books_ok(game, island)


def test_make_up_still_uses_shortest_term(monkeypatch, game):
    """非常時の中銀買い支え（_make_up）は分散設定が入でも最短期間（1年債）で発行する。"""
    _enable_diversified(monkeypatch, game, True)
    world = generate_world(1, 3, game.config, game.defs)
    island = island_of(world, "market")
    ctx = context(game, world)
    open_books(island)
    before_count = len(island.bonds)

    Bonds()._make_up(island, ctx, 12_345)

    new_bonds = island.bonds[before_count:]
    assert len(new_bonds) == 1
    assert new_bonds[0].term == 12
    assert new_bonds[0].face == 12_345
    assert debt.holders(island, new_bonds[0]) == {ledger.CB: 12_345}
    books_ok(game, island)


def test_set_bond_policy_overrides_diversified_default(monkeypatch, game):
    """入の世界でもプレイヤーが set_bond_policy で割合を上書きでき、変更前後のログが正しい。"""
    _enable_diversified(monkeypatch, game, True)
    world = generate_world(1, 3, game.config, game.defs)
    island = island_of(world, "market")
    assert island.policy.bond_terms == {"bond_1y": 3000, "bond_5y": 5000, "bond_10y": 2000}

    order(game, world, island, "set_bond_policy", {"terms": {"bond_5y": 1, "bond_10y": 3}})

    assert island.policy.bond_terms == {"bond_5y": 2500, "bond_10y": 7500}
    entry = next(e for e in island.log if e.kind == "bond_terms_set")
    assert entry.args["terms_before"] == [["bond_1y", 30], ["bond_5y", 50], ["bond_10y", 20]]
    assert entry.args["terms"] == [["bond_5y", 25], ["bond_10y", 75]]


def test_short_simulation_off_vs_on_smoke(monkeypatch, game):
    """small 種 1 を 24 ターン回し、切（1年債のみ）と入（3期間分散）を比べる。"""

    def _run_24(enabled: bool):
        _enable_diversified(monkeypatch, game, enabled)
        world = generate_world(1, 4, game.config, game.defs)
        for _ in range(24):
            for island in world.islands.values():
                queue_orders(island, plan_turn(island, game.defs, game.config, world.turn + 1))
            game.engine.run_turn(world)
        total_face = 0
        due_12t = 0
        issued_terms: set[int] = set()
        for island in world.islands.values():
            for b in island.bonds:
                face = debt.outstanding(island, b)
                if face <= 0:
                    continue
                total_face += face
                if debt.remaining(b, world.turn) <= 12:
                    due_12t += face
                if b.issued > 0:
                    issued_terms.add(b.term)
        return copy.deepcopy(issued_terms), due_12t / total_face

    terms_off, ratio_off = _run_24(False)
    terms_on, ratio_on = _run_24(True)

    assert terms_off == {12}
    assert terms_on == {12, 60, 120}
    assert ratio_on < ratio_off
