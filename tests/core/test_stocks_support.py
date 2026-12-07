"""株主が企業を支える増資（設計書 16 SM-35）。
今の値段で採算の合う施設が運転資金に足りず、銀行からも借りられず、持ち主の企業の預金も尽きた
とき、資本家階級が企業に増資して出す（暮らしの分を残した預金から。新しい株を受け取る）。
"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core import ledger
from hakoniwa_core.economy import banks, facility_entity, is_bank, is_self_supporting, shares
from hakoniwa_core.economy import companies as co
from hakoniwa_core.economy.start import next_payments
from hakoniwa_core.modules.banking import Banking, in_business
from tests.core.test_balance_round7 import base as base  # noqa: F401
from tests.core.test_balance_round7 import game as game  # noqa: F401
from tests.core.test_stocks_market import (  # noqa: F401
    OWNERS_NAME,
    context,
    fund_owners,
    give,
    market_island,
    switch,
)


def dry_site(game, base):  # noqa: F811
    """市場経済の島の、民営の企業の施設 1 つ。企業と施設の預金を 0 にする。"""
    world = copy.deepcopy(base)
    island = market_island(world)
    ctx = context(game, world, "banking")
    for f in sorted(island.facilities, key=lambda f: f.id):
        number = co.private_firm_of(island, f)
        if number is None or not f.built or is_bank(game.config, f):
            continue
        if not is_self_supporting(f) or not in_business(f):
            continue
        if next_payments(island, game.defs, game.config, f) > 0:
            break
    else:
        raise AssertionError("民営の企業の施設がない")
    give(island, co.entity(number), 0)
    give(island, facility_entity(f.id), 0)
    return island, ctx, f, number


@pytest.fixture
def refused(monkeypatch):
    """銀行は貸さない（審査に通らない）。採算は viable で決める。"""

    def set_up(viable: bool) -> None:
        monkeypatch.setattr(
            Banking, "_borrow", lambda self, island, ctx, f, amount, *a, **k: amount
        )
        monkeypatch.setattr(Banking, "_viable", staticmethod(lambda island, ctx, f: viable))

    return set_up


def run(island, ctx):
    Banking()._working_capital(island, ctx, {b: [0, 0] for b in banks.bank_list(island)})


def test_owners_put_new_capital_into_a_firm_whose_site_ran_dry(game, base, switch, refused):  # noqa: F811
    switch()
    refused(True)
    island, ctx, f, number = dry_site(game, base)
    rec = co.record(island, number)
    shares.materialize(island, number, game.config.get("stocks.par"))
    need = next_payments(island, game.defs, game.config, f)
    fund_owners(game, island, 2 * need)
    held, owners = shares.held(rec, OWNERS_NAME), ledger.money(island, OWNERS_NAME)
    run(island, ctx)
    # 資本家階級が足りない分を企業に払い込み、企業が施設に出資する。新しい株は資本家階級に付く
    assert ledger.money(island, facility_entity(f.id)) == need
    assert ledger.money(island, co.entity(number)) == 0
    assert ledger.money(island, OWNERS_NAME) == owners - need
    assert shares.held(rec, OWNERS_NAME) > held
    assert shares.problems(island) == []


def test_owners_keep_what_they_need_to_live_on(game, base, switch, refused):  # noqa: F811
    switch()
    refused(True)
    island, ctx, f, number = dry_site(game, base)
    give(island, OWNERS_NAME, 0)
    run(island, ctx)
    assert ledger.money(island, facility_entity(f.id)) == 0


def test_no_new_capital_for_a_site_that_does_not_pay(game, base, switch, refused):  # noqa: F811
    switch()
    refused(False)
    island, ctx, f, number = dry_site(game, base)
    rec = co.record(island, number)
    fund_owners(game, island, 2 * next_payments(island, game.defs, game.config, f))
    before = shares.issued(rec)
    run(island, ctx)
    assert ledger.money(island, facility_entity(f.id)) == 0
    assert shares.issued(rec) == before


def test_switched_off_the_firm_gets_nothing_from_its_owners(game, base, refused, monkeypatch):  # noqa: F811
    monkeypatch.setitem(game.config.get("stocks"), "enabled", False)
    refused(True)
    island, ctx, f, number = dry_site(game, base)
    rec = co.record(island, number)
    fund_owners(game, island, 2 * next_payments(island, game.defs, game.config, f))
    before = shares.issued(rec)
    run(island, ctx)
    assert ledger.money(island, facility_entity(f.id)) == 0
    assert shares.issued(rec) == before
