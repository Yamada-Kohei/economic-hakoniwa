"""つまずいたターンの計算し直し（GT-54・GT-55）: どの手を、どの順に試すか。

ここは、決めた所で落ちる偽物の計算で、手の選び方だけを見る。本物の計算で国や段を外す所は
test_turn_relief.py、通った後の始末は test_turn_aftercare.py。
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from hakoniwa_core.game import load_game
from hakoniwa_core.state import IslandState, OrderState, WorldState
from hakoniwa_core.turn import rerun
from hakoniwa_core.turn.relief import NONE, Fault, Relief, Stumbled

MOVES = frozenset({"diplomacy", "operations", "trade", "bonds", "stocks", "migration"})


@pytest.fixture(scope="module")
def game():
    return load_game()


class Fake:
    """faults(relief) が返した所で落ちる計算。国は 8 つで、どの国も、この月に命令を 2 つ動かす。"""

    def __init__(self, game, faults, ran=range(1, 9)):
        self.registry, self.stages, self.config = game.registry, game.engine.stages, game.config
        self.faults, self.ran = faults, ran
        self.tried: list[Relief] = []

    def world(self) -> WorldState:
        islands = {i: IslandState(i, f"島{i}", i, 0, 1, []) for i in range(1, 9)}
        for i, island in islands.items():
            ran = 11 if i in self.ran else None
            island.orders = [
                OrderState(n, n, "x", {}, executed_turn=ran) for n in (i * 10, i * 10 + 1)
            ]
        return WorldState(turn=10, seed=1, islands=islands)

    def run_turn(self, world, relief):
        self.tried.append(relief)
        if faults := self.faults(relief):
            raise Stumbled(faults)
        world.turn += 1
        return SimpleNamespace(turn=world.turn, seconds={})

    def go(self, tries=9, unsavable=lambda world: ()):
        left = iter(range(tries - 1, -1, -1))
        return rerun.run(self, self.world, lambda: next(left), unsavable)


def fault(stage, island=None, *suspects, line=1, order=None, queued=False):
    suspects = suspects or (() if island is None else (island,))
    return Fault(stage, island, "IndexError", f"a.py:{line}", "", suspects, order, queued)


def steps(tried):
    """計算ごとに、外した物が前の計算とどう変わったか（Relief の空でない項目）。"""
    names = ("order", "orders", "no_trade", "resting", "handed", "closed")
    return [{n: sorted(getattr(r, n)) for n in names if getattr(r, n)} for r in tried]


def test_a_clean_turn_is_computed_once(game):
    fake = Fake(game, lambda relief: [])
    out = fake.go()
    assert (out.tries, out.relief, out.faults, out.world.turn) == (1, NONE, [], 11)
    assert fake.tried == [NONE]


def test_an_order_is_failed_first_then_the_orders_then_the_country_rests(game):
    fake = Fake(
        game, lambda r: [] if 3 in r.resting else [fault("execute_orders", 3, order=(3, 30))]
    )
    out = fake.go()
    assert steps(fake.tried) == [
        {},
        {"order": [(3, 30)]},
        {"orders": [3]},
        {"resting": [3]},
    ]
    assert out.relief == Relief(resting=frozenset({3})) and out.tries == 4


def test_a_country_that_ran_no_orders_goes_straight_to_rest(game):
    fake = Fake(game, lambda r: [] if 3 in r.resting else [fault("market", 3)], ran=())
    assert fake.go().relief == Relief(resting=frozenset({3}))
    assert len(fake.tried) == 2


def test_a_new_place_keeps_the_step_that_worked(game):
    """初めのつまずきを越えた手は残して、別の所の手を上から試す。"""

    def faults(r):
        if 2 not in r.orders:
            return [fault("market", 2)]
        return [] if 5 in r.resting else [fault("banking", 5)]

    fake = Fake(game, faults)
    assert fake.go().relief == Relief(orders=frozenset({2}), resting=frozenset({5}))
    assert steps(fake.tried) == [
        {},
        {"orders": [2]},
        {"orders": [2, 5]},
        {"orders": [2], "resting": [5]},
    ]


def test_every_country_that_fell_in_a_stage_is_handled_at_once(game):
    bad = {1, 4, 6}
    fake = Fake(game, lambda r: [fault("market", i) for i in sorted(bad - r.resting)])
    assert fake.go().relief == Relief(resting=frozenset(bad))
    assert len(fake.tried) == 3


def test_a_fourth_country_falling_for_no_order_stops_the_turn(game):
    """4 か国以上が、命令のせいでなく一度に落ちたら、広い不具合とみて止める（帳簿の確かめは別）。"""
    fake = Fake(game, lambda r: [fault("market", i) for i in (1, 2, 3, 4) if i not in r.resting])
    with pytest.raises(rerun.GaveUp) as e:
        fake.go()
    assert e.value.tries == 2 and "market" in str(e.value)


@pytest.mark.parametrize("tries", [9, 5])
def test_the_big_jump_does_not_pick_a_step_over_the_country_limit(game, tries):
    """3 か国を休ませた後の 4 か国目は、残りの回数が少なくても、数の限りのない「命令を失敗」を使う
    （ネオンの見直し #9985 の 1）。"""

    def faults(r):
        if bad := {1, 2, 3} - r.resting:
            return [fault("market", i) for i in sorted(bad)]
        return [] if 4 in r.orders else [fault("execute_orders", 4, order=(4, 40))]

    fake = Fake(game, faults)
    out = fake.go(tries)
    assert out.relief == Relief(resting=frozenset({1, 2, 3}), orders=frozenset({4}))
    assert out.tries == 5


@pytest.mark.parametrize("tries,used", [(3, ["orders", "resting"]), (2, ["resting"])])
def test_the_biggest_step_is_used_only_when_the_rest_do_not_fit(game, tries, used):
    """残りの回数に全部の手が収まるなら、途中の手を飛ばさない。"""
    fake = Fake(game, lambda r: [] if 3 in r.resting else [fault("market", 3)])
    assert fake.go(tries).relief == Relief(resting=frozenset({3}))
    assert [list(s) for s in steps(fake.tried)[1:]] == [[name] for name in used]


def test_the_trade_stage_ladder(game):
    fake = Fake(
        game,
        lambda r: (
            [] if "trade" in r.closed else [fault("trade", None, 5, 7, order=(5, 50), queued=True)]
        ),
    )
    assert fake.go(tries=20).relief == Relief(closed=frozenset({"trade"}))
    assert steps(fake.tried) == [
        {},
        {"order": [(5, 50)]},
        {"orders": [5]},
        {"orders": [7]},
        {"handed": ["trade"]},
        {"no_trade": [5]},
        {"no_trade": [7]},
        {"closed": ["trade"]},
    ]


def test_steps_that_can_do_nothing_are_skipped(game):
    """渡された命令がなければ「段の命令を全部失敗」を、命令の動いていない国なら「命令を失敗」を飛ばす。"""
    fake = Fake(
        game, lambda r: [] if "stocks" in r.closed else [fault("stocks", None, 5)], ran=(1, 2)
    )
    assert fake.go().relief == Relief(closed=frozenset({"stocks"}))
    assert len(fake.tried) == 2


def test_the_last_tries_close_the_stage(game):
    """手が残りの回数より多くなったら（残り 2 回から）、途中を飛ばして、段を閉じる。"""
    fake = Fake(
        game,
        lambda r: (
            [] if "trade" in r.closed else [fault("trade", None, 5, 7, order=(5, 50), queued=True)]
        ),
    )
    assert fake.go(tries=4).relief == Relief(closed=frozenset({"trade"}))
    assert steps(fake.tried) == [{}, {"order": [(5, 50)]}, {"closed": ["trade"]}]


def test_many_countries_on_one_line_move_on_to_the_stage(game):
    """世界の段の同じ行でほかの国もつまずいたら、効かなかった手は飛ばし、4 か国めは段ごとの手に。"""

    def faults(r):
        waiting = [i for i in (1, 2, 3, 4, 5) if i not in r.no_trade]
        if "trade" in r.closed or not waiting:
            return []
        return [fault("trade", None, waiting[0], line=9)]

    fake = Fake(game, faults)
    assert fake.go().relief == Relief(closed=frozenset({"trade"}))
    assert steps(fake.tried) == [
        {},
        {"orders": [1]},
        {"no_trade": [1]},
        {"no_trade": [1, 2]},
        {"no_trade": [1, 2, 3]},
        {"closed": ["trade"]},
    ]


def test_ledger_faults_try_trade_rest_before_a_full_rest(game):
    fake = Fake(game, lambda r: [] if r.closed >= MOVES else [fault("records", 3)])
    assert fake.go().relief == Relief(closed=MOVES)
    assert steps(fake.tried) == [
        {},
        {"orders": [3]},
        {"no_trade": [3]},
        {"resting": [3]},
        {"closed": sorted(MOVES)},
    ]


def test_ledger_faults_in_many_countries_are_one_place(game):
    """帳簿の確かめで 4 か国以上が一度に落ちたら、国ではなく世界の段を疑う。"""
    fake = Fake(
        game, lambda r: [] if r.closed >= MOVES else [fault("records", i) for i in range(1, 7)]
    )
    assert fake.go().relief == Relief(closed=MOVES)
    assert steps(fake.tried) == [{}, {"orders": [1, 2, 3, 4, 5, 6]}, {"closed": sorted(MOVES)}]


def test_the_world_check_closes_trade_then_every_moving_stage(game):
    fake = Fake(game, lambda r: [] if r.closed >= MOVES else [fault("trade_check")])
    assert fake.go().relief == Relief(closed=MOVES)
    assert steps(fake.tried) == [{}, {"closed": ["trade"]}, {"closed": sorted(MOVES)}]


def test_checks_are_never_closed(game):
    """帳簿が前のターンから崩れていれば、どの手でも通らない。確かめの段は閉じずに止まる（GT-55）。"""
    for stage, island in (("records", 3), ("trade_check", None)):
        fake = Fake(game, lambda r, at=(stage, island): [fault(*at)])
        with pytest.raises(rerun.GaveUp):
            fake.go()
        assert not any(r.closed & {"records", "trade_check"} for r in fake.tried)


def test_values_that_cannot_be_saved_count_as_a_ledger_fault(game):
    """最後まで通っても、保存できない値があれば、その国の帳簿の確かめで落ちたのと同じ手で計算し直す。"""
    fake = Fake(game, lambda r: [])
    out = fake.go(unsavable=lambda world: [] if fake.tried[-1].no_trade else [fault("records", 3)])
    assert out.relief == Relief(no_trade=frozenset({3})) and out.tries == 3


def test_it_gives_up_when_no_tries_are_left(game):
    fake = Fake(game, lambda r: [fault("market", 3)])
    with pytest.raises(rerun.GaveUp, match="2 回計算しても"):
        fake.go(tries=2)
    assert len(fake.tried) == 2


def test_the_broken_world_is_dropped_before_the_next_one_is_made(game):
    """大きい世界を 2 つ持たない（例外の記録も、途中まで動いた世界をつかまない）。"""
    import gc
    import weakref

    alive = []
    fake = Fake(game, lambda r: [] if 3 in r.resting else [fault("market", 3)])

    def make():
        gc.collect()
        assert not any(ref() is not None for ref in alive)
        world = fake.world()
        alive.append(weakref.ref(world.islands[1]))
        return world

    rerun.run(fake, make, lambda: 5)
    assert len(alive) == 3
