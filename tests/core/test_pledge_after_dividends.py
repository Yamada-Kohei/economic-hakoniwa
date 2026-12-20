"""株担保の借入の返済を、配当の入った後に払う（W-238。loans.pledge_after_dividends）。

銀行の段は市場の段の後にあり、配当はさらに後に入る。資本家階級は銀行の段で預金が足りずに遅れ、
3 回続いて焦げ付いていた（9 ターン目に半分ほどの島。
担保の株は借入の数十倍あり、ターンの終わりには足りていた）。"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core import ledger
from hakoniwa_core.economy import OWNERS, banks, household
from hakoniwa_core.modules.banking import PLEDGE_LATER, Banking, settle_pledge_later
from tests.core.test_finance import context, island_of
from tests.core.test_finance import game as game  # noqa: F401
from tests.core.test_finance import warmed as warmed  # noqa: F401


def _short_owners(game, world):
    """資本家階級に 1 ターンで返す株担保の借入を持たせ、銀行の段の前に手持ちを 1 だけ残す。"""
    island = island_of(world, "market")
    owners = household(OWNERS)
    bank = banks.active_banks(island)[0]
    banks.lend(island, bank, owners, 10**6, banks.PLEDGE, 1, world.turn - 1, 0)
    loan = banks.loans_by_borrower(island, owners)[-1]
    money = ledger.money(island, owners)
    ledger.pay(island, owners, ledger.GOV, money - 1, "subsidy")
    island.scratch.clear()
    return island, owners, loan


@pytest.mark.parametrize("on", [False, True])
def test_pledge_short_at_banking_is_paid_after_dividends(game, warmed, monkeypatch, on):  # noqa: F811
    monkeypatch.setitem(game.config.get("loans"), "pledge_after_dividends", on)
    world = copy.deepcopy(warmed)
    island, owners, loan = _short_owners(game, world)
    ctx = context(game, world, "banking")
    Banking()._service_loans(island, ctx, {b: [0, 0] for b in banks.bank_list(island)})
    if not on:
        assert loan.arrears == 1  # 切では銀行の段で遅れる
        return
    assert loan.arrears == 0  # 入では銀行の段では遅れにしない
    left = island.scratch[PLEDGE_LATER][loan.id]
    assert left > 0
    # 配当が入った（政府から戻す形で手持ちを足す）後の参入と退出の段の初めに払う
    ledger.pay(island, ledger.GOV, owners, 2 * left, "subsidy")
    before = banks.outstanding(island, loan)
    settle_pledge_later(island, context(game, world, "entry_exit"))
    assert loan.arrears == 0
    assert banks.outstanding(island, loan) == before - min(left, before)
    assert PLEDGE_LATER not in island.scratch


def test_pledge_still_short_after_dividends_counts_arrears(game, warmed, monkeypatch):  # noqa: F811
    monkeypatch.setitem(game.config.get("loans"), "pledge_after_dividends", True)
    world = copy.deepcopy(warmed)
    island, owners, loan = _short_owners(game, world)
    Banking()._service_loans(
        island, context(game, world, "banking"), {b: [0, 0] for b in banks.bank_list(island)}
    )
    settle_pledge_later(island, context(game, world, "entry_exit"))
    assert loan.arrears == 1  # 配当の後でも足りなければ遅れ


# --- BK-58（loans.pledge_keep_food。W-238 の残り）: 次のターンの食べ物の額は残す ---------------


def _owners_food(game, island):  # noqa: F811
    from hakoniwa_core.economy.households import food_cost

    persons = island.economy.households[OWNERS]["persons"]
    return food_cost(island, game.defs, game.config, persons)


@pytest.mark.parametrize("on", [False, True])
def test_pledge_paid_after_dividends_keeps_next_turns_food(game, warmed, monkeypatch, on):  # noqa: F811
    monkeypatch.setitem(game.config.get("loans"), "pledge_after_dividends", True)
    monkeypatch.setitem(game.config.get("loans"), "pledge_keep_food", on)
    world = copy.deepcopy(warmed)
    island, owners, loan = _short_owners(game, world)
    food = _owners_food(game, island)
    assert food > 0
    Banking()._service_loans(
        island, context(game, world, "banking"), {b: [0, 0] for b in banks.bank_list(island)}
    )
    # 前からある資本家階級の株担保の借入も、銀行の段で払えずに後払いになっている
    by_id = {x.id: x for x in island.loans}
    later = island.scratch[PLEDGE_LATER]
    due = sum(min(left, banks.outstanding(island, by_id[i])) for i, left in later.items())
    # 配当で、後払いの額は払えるが食べ物の額を残すと足りない手持ちになる
    ledger.pay(island, ledger.GOV, owners, due + food // 2, "subsidy")
    settle_pledge_later(island, context(game, world, "entry_exit"))
    money = ledger.money(island, owners)
    behind = [by_id[i] for i in later if by_id[i].arrears > 0]
    if not on:
        assert not behind  # 切では全部払い、手元は食べ物の額より少ない
        assert money < food
        return
    assert money >= food  # 入では食べ物の額を残し
    assert behind  # 払いきれなかった借入は遅れ
    assert island.stats["loans.pledge_food_kept"] > 0


def test_banking_stage_keeps_food_for_owners_pledge(game, warmed, monkeypatch):  # noqa: F811
    monkeypatch.setitem(game.config.get("loans"), "pledge_after_dividends", False)
    monkeypatch.setitem(game.config.get("loans"), "pledge_keep_food", True)
    world = copy.deepcopy(warmed)
    island, owners, loan = _short_owners(game, world)
    food = _owners_food(game, island)
    ledger.pay(island, ledger.GOV, owners, food + 5, "subsidy")
    Banking()._service_loans(
        island, context(game, world, "banking"), {b: [0, 0] for b in banks.bank_list(island)}
    )
    # 銀行の段でも株担保の借入は食べ物の額を残して払い、払いきれない分は遅れ（ほかの借入、
    # 例えば住宅ローンは今までどおりなので、手元そのものは見ない）
    assert loan.arrears == 1
    assert island.stats["loans.pledge_food_kept"] > 0


def test_pay_loan_leaves_what_it_is_told_to_keep(game, warmed):  # noqa: F811
    world = copy.deepcopy(warmed)
    island, owners, loan = _short_owners(game, world)  # 手持ちは 1
    ledger.pay(island, ledger.GOV, owners, 100, "subsidy")
    Banking._pay_loan(island, loan, 10, 1_000, keep=60)
    assert ledger.money(island, owners) == 60  # 101 のうち 41 だけ払う
    assert loan.arrears == 1
    assert island.stats["loans.pledge_food_kept"] == 60


def test_keep_food_leaves_other_borrowers_alone(game, warmed, monkeypatch):  # noqa: F811
    from hakoniwa_core.modules.banking import pledge_keep

    monkeypatch.setitem(game.config.get("loans"), "pledge_keep_food", True)
    world = copy.deepcopy(warmed)
    island = island_of(world, "market")
    ctx = context(game, world, "banking")
    assert pledge_keep(island, ctx, household(OWNERS)) > 0
    f = next(x for x in island.facilities if x.built)
    assert pledge_keep(island, ctx, f"fac:{f.id}") == 0
    monkeypatch.setitem(game.config.get("loans"), "pledge_keep_food", False)
    assert pledge_keep(island, ctx, household(OWNERS)) == 0


# --- BK-58 の統計の数え方（3 版、2026-12-21。ネオンの見直し #9563 の 1）--------------------------


def test_keep_food_switch_is_off_by_default(game):  # noqa: F811
    loans = game.config.get("loans")
    assert loans["pledge_keep_food"] is False
    assert loans["pledge_keep_food_turns"] == 2


def _keep_and_short(game, world, extra_loans=0):  # noqa: F811
    """資本家階級の手元を「残す額の半分 + 1」にし、払えない株担保の借入を持たせる。"""
    from hakoniwa_core.economy import funds
    from hakoniwa_core.economy.funds import Payer
    from hakoniwa_core.modules.banking import pledge_keep

    island, owners, loan = _short_owners(game, world)
    bank = banks.active_banks(island)[0]
    for _ in range(extra_loans):
        banks.lend(island, bank, owners, 10**6, banks.PLEDGE, 1, world.turn - 1, 0)
    ledger.pay(island, owners, ledger.GOV, ledger.money(island, owners) - 1, "subsidy")
    keep = pledge_keep(island, context(game, world, "banking"), owners)
    assert keep > 0
    ledger.pay(island, ledger.GOV, owners, keep // 2, "subsidy")
    return island, owners, keep, funds.available(island, Payer(owners))


def test_kept_food_is_not_counted_once_per_loan(game, warmed, monkeypatch):  # noqa: F811
    """払えない借入がいくつあっても、残したために払わなかった額は手元を超えない（2 版は借入ごとに同
    じ手元で数え、借入の数だけ重ねた）。"""
    monkeypatch.setitem(game.config.get("loans"), "pledge_after_dividends", False)
    monkeypatch.setitem(game.config.get("loans"), "pledge_keep_food", True)
    world = copy.deepcopy(warmed)
    island, owners, keep, money = _keep_and_short(game, world, extra_loans=2)
    assert money < keep
    Banking()._service_loans(
        island, context(game, world, "banking"), {b: [0, 0] for b in banks.bank_list(island)}
    )
    assert island.stats["loans.pledge_food_kept"] == money  # 手元を全部残した（1 回だけ数える）


def test_kept_food_is_counted_after_dividends_only(game, warmed, monkeypatch):  # noqa: F811
    """配当の後に払う形では、残したために払わなかった額は最後の払いでだけ数える。銀行の段では数えず、
    配当で後払いを全部払っても食べ物の額が残れば 0（2 版は銀行の段で数えた分が残った）。"""
    monkeypatch.setitem(game.config.get("loans"), "pledge_after_dividends", True)
    monkeypatch.setitem(game.config.get("loans"), "pledge_keep_food", True)
    world = copy.deepcopy(warmed)
    island, owners, keep, _ = _keep_and_short(game, world, extra_loans=1)
    Banking()._service_loans(
        island, context(game, world, "banking"), {b: [0, 0] for b in banks.bank_list(island)}
    )
    assert "loans.pledge_food_kept" not in island.stats
    by_id = {x.id: x for x in island.loans}
    later = island.scratch[PLEDGE_LATER]
    due = sum(min(left, banks.outstanding(island, by_id[i])) for i, left in later.items())
    ledger.pay(island, ledger.GOV, owners, due + 2 * keep, "subsidy")
    settle_pledge_later(island, context(game, world, "entry_exit"))
    assert island.stats.get("loans.pledge_food_kept", 0) == 0
    assert all(by_id[i].arrears == 0 for i in later)


def test_kept_food_after_dividends_is_counted_once(game, warmed, monkeypatch):  # noqa: F811
    """配当の後でも払いきれなければ、残したために払わなかった額は、その時の手元から数えて 1 回だけ
    （借入が 2 つでも手元を超えない）。"""
    monkeypatch.setitem(game.config.get("loans"), "pledge_after_dividends", True)
    monkeypatch.setitem(game.config.get("loans"), "pledge_keep_food", True)
    world = copy.deepcopy(warmed)
    island, owners, keep, money = _keep_and_short(game, world, extra_loans=1)
    Banking()._service_loans(
        island, context(game, world, "banking"), {b: [0, 0] for b in banks.bank_list(island)}
    )
    from hakoniwa_core.economy import funds
    from hakoniwa_core.economy.funds import Payer

    left = funds.available(island, Payer(owners))
    assert 0 < left < keep  # 銀行の段では残す額を割らずに払い、手元は残す額より少ない
    settle_pledge_later(island, context(game, world, "entry_exit"))
    assert island.stats["loans.pledge_food_kept"] == left
