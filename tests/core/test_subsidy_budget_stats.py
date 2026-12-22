"""補助金の払うはずだった額と払えなかった額の統計（UI-115。subsidy.wanted・subsidy.unpaid・
subsidy.capped）。

払い方（補助金の予算の月割りから払い、足りなければ比例で減らす。FM-27）は変えず、画面が「予算が 0 か
足りず払われていない」と、上限と国庫のどちらで止まったかを知らせるための記録だけを足したことを
確かめる。
"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger
from hakoniwa_core.autoplan import plan_turn, queue_orders
from hakoniwa_core.economy import (
    SUBSIDIES,
    SUBSIDY_CAPPED,
    SUBSIDY_UNPAID,
    SUBSIDY_WANTED,
    Payer,
    books,
    count_subsidy,
    entity_of,
    funds,
    is_bank,
    is_self_supporting,
)
from hakoniwa_core.game import load_game
from hakoniwa_core.modules import construction
from hakoniwa_core.modules import trade as trade_stage
from hakoniwa_core.modules.accounts import Accounts
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.units import QUANTITY_SCALE
from tests.core.test_finance import context


@pytest.fixture(scope="module")
def game():
    return load_game()


@pytest.fixture(scope="module")
def started(game):
    """標準の計画で 3 ターン回した 2 島の世界（島 1 は市場経済で、民営の消費財工場がある）。"""
    world = generate_world(1, 2, game.config, game.defs)
    run(game, world, 3)
    return world


def run(game, world, turns):
    for _ in range(turns):
        for island in world.islands.values():
            queue_orders(island, plan_turn(island, game.defs, game.config, world.turn + 1))
        game.engine.run_turn(world)


def _subsidized(game, started, budget, bailouts=0):
    """島 1 の消費財に売上の 10% の生産補助を出し（bailouts があれば初めの bailouts 個の施設に救済
    補助も）、補助金の年の予算を budget にして 1 ターン回す。"""
    world = copy.deepcopy(started)
    island = world.islands[1]
    production = {"kind": "production", "good": "consumer_goods", "rate": 1000}
    island.policy.subsidies = [{**production, "until": world.turn + 12}] + [
        {"kind": "bailout", "x": f.x, "y": f.y, "rate": 1, "until": world.turn + 12}
        for f in island.facilities[:bailouts]
    ]
    island.policy.budget["subsidies"] = budget
    run(game, world, 1)
    return island.stats


def test_nothing_is_paid_without_a_budget_and_all_of_it_is_counted(game, started):
    stats = _subsidized(game, started, 0)
    assert stats[SUBSIDY_WANTED] > 0
    assert stats[SUBSIDY_UNPAID] == stats[SUBSIDY_WANTED]
    assert stats[SUBSIDY_CAPPED] == stats[SUBSIDY_WANTED]  # 上限 0 で止まった
    assert not stats.get("spent.subsidies")


def test_the_monthly_cap_pays_part_and_the_rest_is_counted(game, started):
    stats = _subsidized(game, started, 1200)  # 1 ターンの上限 100
    paid = stats["spent.subsidies"]
    assert 99 <= paid <= 100  # 払い先（消費財工場）が 2 つの月は、比例で分けた端数の 1 を残す
    assert stats[SUBSIDY_UNPAID] == stats[SUBSIDY_WANTED] - paid
    assert stats[SUBSIDY_CAPPED] == stats[SUBSIDY_UNPAID]


def test_the_cap_is_told_apart_even_when_shares_round_down(game, started):
    """払い先が多いと、比例で減らした端数の切り捨てで使った額が上限に届かない。それでも上限で
    止まったと数える（使った額と上限を比べるだけでは国庫が足りないと取り違える）。"""
    stats = _subsidized(game, started, 1_200_000, bailouts=40)  # 1 ターンの上限 100,000
    assert stats[SUBSIDY_UNPAID] > 0
    assert stats["spent.subsidies"] <= 100_000
    assert stats[SUBSIDY_CAPPED] == stats[SUBSIDY_UNPAID]


def test_a_short_treasury_is_not_counted_as_the_cap(game, started, monkeypatch):
    """国庫が足りずに払えなかった分は、上限で止まった額に数えない。"""
    available = funds.available

    def empty(island, payer, capped=True):  # 補助金の予算の払い手だけ、国庫が空の形にする
        return 0 if payer.item == SUBSIDIES else available(island, payer, capped)

    monkeypatch.setattr(funds, "available", empty)
    stats = _subsidized(game, started, 10**12)
    assert stats[SUBSIDY_UNPAID] == stats[SUBSIDY_WANTED] > 0
    assert SUBSIDY_CAPPED not in stats


def test_a_large_budget_leaves_nothing_unpaid(game, started):
    stats = _subsidized(game, started, 10**12)
    assert stats[SUBSIDY_UNPAID] == 0
    assert SUBSIDY_CAPPED not in stats
    assert stats["spent.subsidies"] == stats[SUBSIDY_WANTED]


def test_count_subsidy_adds_up_and_skips_nothing_wanted(started):
    island = copy.deepcopy(started).islands[1]
    island.stats.clear()
    count_subsidy(island, 0, 0)
    assert SUBSIDY_WANTED not in island.stats
    count_subsidy(island, 500, 200)  # 完成のときの設備投資補助の差など
    count_subsidy(island, 300, 300)
    assert island.stats[SUBSIDY_WANTED] == 800
    assert island.stats[SUBSIDY_UNPAID] == 300
    assert SUBSIDY_CAPPED not in island.stats
    count_subsidy(island, 400, 100, capped=True)
    count_subsidy(island, 50, 50, capped=True)  # 払えたなら上限の分は足さない
    assert island.stats[SUBSIDY_UNPAID] == 600
    assert island.stats[SUBSIDY_CAPPED] == 300


def _capped(game, started, cap):
    """島 1 の補助金の予算の 1 ターンの上限を cap にした世界と、島 1 の独立採算の施設（国庫は
    足りる）。"""
    world = copy.deepcopy(started)
    island = world.islands[1]
    island.stats.clear()
    island.scratch["fiscal"] = {"reserved": {}, "used": {SUBSIDIES: 0}, "caps": {SUBSIDIES: cap}}
    payer = Payer(ledger.GOV, SUBSIDIES)
    assert funds.available(island, payer, capped=False) > 10_000
    f = next(
        f
        for f in island.facilities
        if is_self_supporting(f)
        and not is_bank(game.config, f)
        and fac.recipe_of(game.defs, f)["outputs"]
    )
    return world, island, f


def _pay_export(game, world, island, f):
    """独立採算の商社への輸出補助（1 単位 5 を 100 単位で 500）。"""
    island.policy.export_subsidies = {"steel": 5}
    round_ = trade_stage._Round(world, context(game, world, "trade"))
    round_._export_subsidy(island, f, entity_of(game.config, f), "steel", 100 * QUANTITY_SCALE)


def _pay_production(game, world, island, f):
    """生産補助（売上 5,000 の 10% で 500）。"""
    ctx = context(game, world, "accounts")
    good = sorted(fac.recipe_of(game.defs, f)["outputs"])[0]
    island.policy.subsidies = [
        {"kind": "production", "good": good, "rate": 1000, "until": ctx.turn}
    ]
    Accounts._subsidies(island, ctx, [(f, {books.SALES: 5_000})])


def _pay_capital(game, world, island, f):
    """民営の工場の完成のときの設備投資補助の差（設備 5,000 の 10% で 500）。"""
    f.ext["subsidy_rate"] = 1000
    f.ext["subsidy_paid"] = 0
    f.economy["capital"] = 5_000
    construction._start_private(island, context(game, world, "construction"), f)


PAYERS = [_pay_export, _pay_production, _pay_capital]


@pytest.mark.parametrize("pay", PAYERS)
def test_every_subsidy_paid_from_the_budget_counts_alike(game, started, pay):
    """生産補助・設備投資補助・独立採算の商社への輸出補助は、どれも払うはずだった額・払えなかった
    額・上限で止まった額を同じ統計に数える（ネオンの見直し #9519。前は輸出補助が subsidy.capped
    にだけ入り、上限で止まった額 ≤ 払えなかった額 ≤ 払うはずだった額 が崩れた）。"""
    world, island, f = _capped(game, started, 100)
    pay(game, world, island, f)
    stats = island.stats
    assert stats[SUBSIDY_WANTED] == 500
    assert stats[SUBSIDY_UNPAID] == 400
    assert stats[SUBSIDY_CAPPED] == 400
    assert funds.spent(island) == {SUBSIDIES: 100}


@pytest.mark.parametrize("pay", PAYERS)
def test_the_limit_is_read_before_paying(game, started, pay, monkeypatch):
    """予算の上限と国庫のどちらで止まったかは、払う前に見る（払うと市中銀行の準備が動き、国庫の
    引き出せる額が変わることがある。ネオンの見直し #9519）。払った後に見ると上限で止まったように
    変わる形にしても、払う前に見た「国庫が足りない」のまま数える。"""
    pay_money, kinds = funds.pay, []

    def pay_and_note(island, payer, payee, amount, kind, committed=False):
        kinds.append(kind)
        pay_money(island, payer, payee, amount, kind, committed)

    def limit_of(island, payer):
        return funds.BUDGET_LIMIT if kinds else funds.TREASURY_LIMIT

    monkeypatch.setattr(funds, "pay", pay_and_note)
    monkeypatch.setattr(funds, "limit_of", limit_of)
    world, island, f = _capped(game, started, 100)
    pay(game, world, island, f)
    assert kinds
    assert island.stats[SUBSIDY_UNPAID] == 400
    assert SUBSIDY_CAPPED not in island.stats


def test_a_treasury_trader_export_subsidy_stays_out_of_the_budget(game, started):
    """国庫直轄の商社の輸出補助は補助金の予算を使わず帳簿にだけ残すので、予算が 0 でも全部を
    帳簿に残し、補助金の予算の統計には数えない（ネオンの見直し #9519）。"""
    world, island, f = _capped(game, started, 0)
    island.policy.export_subsidies = {"steel": 5}
    round_ = trade_stage._Round(world, context(game, world, "trade"))
    round_._export_subsidy(island, f, ledger.GOV, "steel", 100 * QUANTITY_SCALE)
    assert island.stats["trade.export_subsidies"] == 500
    assert not [name for name in island.stats if name.startswith("subsidy.")]
    assert not funds.spent(island)
