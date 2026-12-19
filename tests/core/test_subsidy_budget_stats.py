"""補助金の払うはずだった額と払えなかった額の統計（UI-115。subsidy.wanted・subsidy.unpaid・
subsidy.capped）。

払い方（補助金の予算の月割りから払い、足りなければ比例で減らす。FM-27）は変えず、画面が「予算が 0 か
足りず払われていない」と、上限と国庫のどちらで止まったかを知らせるための記録だけを足したことを
確かめる。
"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core.autoplan import plan_turn, queue_orders
from hakoniwa_core.economy import (
    SUBSIDIES,
    SUBSIDY_CAPPED,
    SUBSIDY_UNPAID,
    SUBSIDY_WANTED,
    count_subsidy,
    funds,
)
from hakoniwa_core.game import load_game
from hakoniwa_core.state.generate import generate_world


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
    assert stats["spent.subsidies"] == 100
    assert stats[SUBSIDY_UNPAID] == stats[SUBSIDY_WANTED] - 100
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
