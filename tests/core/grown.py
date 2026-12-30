"""標準の計画で育てた世界を、同じ pytest ワーカーの中だけで共有する。"""

from __future__ import annotations

import copy
import json

from hakoniwa_core.state.generate import generate_world

_worlds = {}


def grown(game, seed, islands, turns, advance):
    """同じ設定・育て方の結果を毎回別の写しで返す。履歴があれば世界と一緒に写す。"""
    config = game.config
    key = (
        seed,
        islands,
        turns,
        advance,
        config.base_dir,
        config.stages,
        json.dumps(config.raw, ensure_ascii=False),
    )
    saved = _worlds.get(key)
    if saved is None or saved[0] != game.defs:
        world = generate_world(seed, islands, config, game.defs)
        history = advance(game, world, turns)
        saved = _worlds[key] = (game.defs, world if history is None else (world, *history))
    return copy.deepcopy(saved[1])
