"""育てた世界は書き換えても次の試験や別の設定に影響しない。"""

from hakoniwa_core.game import load_game
from tests.core.grown import grown


def test_grown_copies_world_and_history_and_separates_settings():
    game = load_game()
    calls = []

    def advance(game, world, turns):
        calls.append(turns)
        for _ in range(turns):
            game.engine.run_turn(world)
        return ([world.turn],)

    world, history = grown(game, 7, 2, 1, advance)
    world.islands[1].tiles[0].population = -1
    history.clear()
    again, records = grown(game, 7, 2, 1, advance)
    assert again.islands[1].tiles[0].population >= 0
    assert records == [1] and calls == [1]
    game.config.raw["stocks"]["enabled"] = not game.config.get("stocks.enabled")
    grown(game, 7, 2, 1, advance)
    grown(game, 7, 2, 2, advance)
    assert calls == [1, 1, 2]
