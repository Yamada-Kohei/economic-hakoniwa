"""海外の商人の節目を島の出来事に残す（FX-27・UI-135）。"""

import pytest

from hakoniwa_core.game import load_game
from hakoniwa_core.log import format_log
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.trade import island_state, merchant


@pytest.fixture(scope="module")
def game():
    return load_game()


def test_merchant_events_occur_only_on_the_two_boundary_turns(game):
    world = generate_world(7, 2, game.config, game.defs)
    game.engine.run_turn(world)
    first, second = world.islands.values()
    # 次の月はそれぞれ減り始める 1 ターン前、去る 1 ターン前。
    island_state(first)["merchant_from"] = world.turn + 1 - 120
    island_state(second)["merchant_from"] = world.turn + 1 - 239
    for offset in range(3):
        game.engine.run_turn(world)
        for island, kind, args, ja, en in (
            (
                first,
                "merchant_tapering",
                {"turns": 119},
                "海外の商人が、持ってくる量と買っていく量を減らし始めました"
                "（あと 119 ターンで来なくなります）",
                "Foreign merchants have started bringing and buying less "
                "(they will stop coming in 119 turns)",
            ),
            (
                second,
                "merchant_left",
                {},
                "海外の商人が来なくなりました",
                "Foreign merchants have stopped coming",
            ),
        ):
            events = [
                (e.kind, e.args)
                for e in island.log
                if e.kind in ("merchant_tapering", "merchant_left")
            ]
            assert events == ([(kind, args)] if offset == 1 else [])
            if events:
                assert format_log(game.defs, kind, args, "ja") == ja
                assert format_log(game.defs, kind, args, "en") == en


@pytest.mark.parametrize(
    ("settings", "expected"),
    [
        ({"turns": 0}, []),
        ({"enabled": False}, []),
        ({"taper_from": 240}, ["merchant_left"]),
        ({"taper_from": 300}, ["merchant_left"]),
    ],
)
def test_no_event_for_an_absent_merchant_or_a_missing_taper(game, monkeypatch, settings, expected):
    island = generate_world(7, 1, game.config, game.defs).islands[1]
    island_state(island)["merchant_from"] = 5
    for name, value in settings.items():
        monkeypatch.setitem(game.config.raw["foreign_merchant"], name, value)
    assert [
        event.kind
        for turn in range(4, 308)
        if (event := merchant.event(island, game.config, turn)) is not None
    ] == expected
