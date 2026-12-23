"""株主が企業を支える増資（設計書 16 SM-35）。
今の値段で採算の合う施設が運転資金に足りず、銀行からも借りられず、持ち主の企業の預金も尽きた
とき、資本家階級が企業に増資して出す（暮らしの分を残した預金から。新しい株を受け取る）。
"""

from __future__ import annotations

import copy

import pytest

import hakoniwa_core.modules.banking as banking
from hakoniwa_core import ledger
from hakoniwa_core.economy import banks, facility_entity, is_bank, is_self_supporting, shares
from hakoniwa_core.economy import companies as co
from hakoniwa_core.economy.dismissal import HELD
from hakoniwa_core.economy.start import next_payments
from hakoniwa_core.modules.banking import Banking, in_business
from hakoniwa_core.state import OWNER_PRIVATE
from tests.core.test_balance_round7 import game as game  # noqa: F401
from tests.core.test_stocks_market import (  # noqa: F401
    GENERAL_NAME,
    OWNERS_NAME,
    base,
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
    """銀行は貸さない（審査に通らない）。全力で動いたときの変動費の利益は profit とみる。"""

    def set_up(profit: int) -> None:
        monkeypatch.setattr(
            Banking, "_borrow", lambda self, island, ctx, f, amount, *a, **k: amount
        )
        monkeypatch.setattr(banking, "variable_profit", lambda *a, **k: profit)

    return set_up


def run(island, ctx):
    Banking()._working_capital(island, ctx, {b: [0, 0] for b in banks.bank_list(island)})


def ready(game, base, switch, refused, profit=10**9):  # noqa: F811
    """入の島で、資本家階級だけが株主の企業の施設が運転資金に足りず、資本家階級は出せる。"""
    switch()
    refused(profit)
    island, ctx, f, number = dry_site(game, base)
    rec = co.record(island, number)
    shares.materialize(island, number, game.config.get("stocks.par"))
    assert shares.sole_holder(island, number) == OWNERS_NAME
    f.economy.pop(HELD, None)
    f.economy["loss_streak"] = 0
    need = next_payments(island, game.defs, game.config, f)
    for other in island.facilities:  # ほかの民営の施設は次の払いに足りる（商社などへ出資しない）
        if other is f or other.owner != OWNER_PRIVATE or not is_self_supporting(other):
            continue
        if not is_bank(game.config, other) and in_business(other):
            entity = facility_entity(other.id)
            payments = next_payments(island, game.defs, game.config, other)
            give(island, entity, max(ledger.money(island, entity), payments))
    fund_owners(game, island, 2 * need)
    return island, ctx, f, number, rec, need


def test_owners_put_new_capital_into_a_firm_whose_site_ran_dry(  # noqa: F811
    game,  # noqa: F811
    base,  # noqa: F811
    switch,  # noqa: F811
    refused,
    monkeypatch,
):
    island, ctx, f, number, rec, need = ready(game, base, switch, refused)
    held = shares.held(rec, OWNERS_NAME)
    pay, paid = ledger.pay, []  # 資本家階級が払った (相手, 額)

    def noted(island, payer, payee, amount, *args, **kwargs):
        if payer == OWNERS_NAME:
            paid.append((payee, amount))
        return pay(island, payer, payee, amount, *args, **kwargs)

    monkeypatch.setattr(ledger, "pay", noted)
    run(island, ctx)
    # 資本家階級が足りない分を企業に払い込み、企業が施設に出資する。新しい株は額面で資本家階級に付く
    # （同じ時に、企業を通さずに持つ商社などへ足す世界もあるので、この企業への払い込みだけを見る）
    assert ledger.money(island, facility_entity(f.id)) == need
    assert ledger.money(island, co.entity(number)) == 0
    assert [amount for payee, amount in paid if payee == co.entity(number)] == [need]
    par = game.config.get("stocks.par")
    assert shares.held(rec, OWNERS_NAME) == held + max(1, need // par)
    assert shares.problems(island) == []


def test_owners_keep_what_they_need_to_live_on(game, base, switch, refused):  # noqa: F811
    island, ctx, f, number, rec, need = ready(game, base, switch, refused)
    give(island, OWNERS_NAME, 0)
    before = shares.issued(rec)
    run(island, ctx)
    assert ledger.money(island, facility_entity(f.id)) == 0
    assert shares.issued(rec) == before


def test_no_new_capital_for_a_site_that_does_not_pay(game, base, switch, refused):  # noqa: F811
    island, ctx, f, number, rec, need = ready(game, base, switch, refused, profit=0)
    before = shares.issued(rec)
    run(island, ctx)
    assert ledger.money(island, facility_entity(f.id)) == 0
    assert shares.issued(rec) == before


def test_wages_of_people_kept_on_count_against_the_profit(game, base, switch, refused):  # noqa: F811
    """解雇の決まりで抱えた人の賃金を引くと赤字の施設には出さない（撤退の決まりと同じ物差し）。"""
    island, ctx, f, number, rec, need = ready(game, base, switch, refused, profit=1000)
    f.economy[HELD] = 10
    f.economy["wage"] = 1000
    fund_owners(game, island, 2 * next_payments(island, game.defs, game.config, f))
    before = shares.issued(rec)
    run(island, ctx)
    assert ledger.money(island, facility_entity(f.id)) == 0
    assert shares.issued(rec) == before


def test_no_new_capital_once_the_losses_have_lasted_to_the_exit(game, base, switch, refused):  # noqa: F811
    """実績の赤字が撤退の月数続いた施設には足さない（手元が足りなければ撤退する決まりを止めない）。"""
    island, ctx, f, number, rec, need = ready(game, base, switch, refused)
    limit = game.config.get("firms.exit_loss_turns")
    f.economy["loss_streak"] = limit
    before = shares.issued(rec)
    run(island, ctx)
    assert ledger.money(island, facility_entity(f.id)) == 0
    assert shares.issued(rec) == before
    f.economy["loss_streak"] = limit - 1
    run(island, ctx)
    assert ledger.money(island, facility_entity(f.id)) == need


def test_no_new_capital_while_others_hold_shares(game, base, switch, refused):  # noqa: F811
    """ほかの株主がいる企業には出さない（資本家階級だけが新しい株を受け取ると、ほかの株主が薄まる）。"""
    island, ctx, f, number, rec, need = ready(game, base, switch, refused)
    shares.move(rec, OWNERS_NAME, GENERAL_NAME, 1)
    before = dict(shares.register(rec))
    run(island, ctx)
    assert ledger.money(island, facility_entity(f.id)) == 0
    assert shares.register(rec) == before


def test_no_new_capital_for_a_listed_firm_even_with_one_holder(game, base, switch, refused):  # noqa: F811
    """上場企業は、株主が資本家階級だけの月でも相手にしない（取引所を通さない増資をしない。値段が
    額面より高いと、1 株に満たない額で株の分割だけが残る）。"""
    island, ctx, f, number, rec, need = ready(game, base, switch, refused)
    rec[shares.LISTED] = ctx.turn
    rec[shares.PRICE] = 3 * game.config.get("stocks.par") + 1
    before = dict(shares.register(rec))
    run(island, ctx)
    assert ledger.money(island, facility_entity(f.id)) == 0
    assert (
        shares.register(rec) == before
        and rec[shares.PRICE] == 3 * game.config.get("stocks.par") + 1
    )


def test_a_ship_order_alone_brings_no_new_capital(game, base, switch, refused):  # noqa: F811
    """採算を見ない出資（船を買いたい海運業）には足さない。"""
    island, ctx, f, number, rec, need = ready(game, base, switch, refused, profit=0)
    f.economy["ships_wanted"] = 1
    before = shares.issued(rec)
    run(island, ctx)
    assert ledger.money(island, facility_entity(f.id)) == 0
    assert shares.issued(rec) == before
    f.economy.pop("ships_wanted")


def test_switched_off_the_firm_gets_nothing_from_its_owners(game, base, refused, monkeypatch):  # noqa: F811
    monkeypatch.setitem(game.config.get("stocks"), "enabled", False)
    refused(10**9)
    island, ctx, f, number = dry_site(game, base)
    rec = co.record(island, number)
    fund_owners(game, island, 2 * next_payments(island, game.defs, game.config, f))
    before = shares.issued(rec)
    run(island, ctx)
    assert ledger.money(island, facility_entity(f.id)) == 0
    assert shares.issued(rec) == before
