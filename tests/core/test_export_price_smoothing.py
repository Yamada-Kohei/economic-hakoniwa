"""輸出の値段のならし（W-331。切り替え trade.export_price_smoothing、既定は切）。

商社が輸出の引き合う値段を、その時の圏の値段でなく、圏の値段の turns ターンの指数平均で見る。
"""

from __future__ import annotations

import copy

from hakoniwa_core.trade import island_state, traders
from tests.core.test_trade import game, traded  # noqa: F401


def _island(traded):  # noqa: F811
    world = copy.deepcopy(traded[0])
    return next(i for i in world.islands.values() if traders.views(i))


def test_it_is_off_by_default_and_keeps_no_average(game, traded):  # noqa: F811
    assert game.config.get("trade.export_price_smoothing") == {"enabled": False, "turns": 4}
    island = _island(traded)
    traders.keep_price_average(island, game.config)
    assert traders.PRICE_AVERAGE not in island_state(island)
    key, view = next(iter(traders.views(island).items()))
    good, price = next(iter(view["prices"].items()))
    assert traders.export_price(island, key, good, price) == price


def test_the_average_moves_a_quarter_of_the_way_each_turn(game, traded, monkeypatch):  # noqa: F811
    monkeypatch.setitem(game.config.raw["trade"]["export_price_smoothing"], "enabled", True)
    island = _island(traded)
    key, view = next(iter(traders.views(island).items()))
    good = next(g for g, p in view["prices"].items() if p and p > 0)
    view["prices"][good] = 1000
    traders.keep_price_average(island, game.config)  # 初めは今の値段
    assert traders.export_price(island, key, good, 1000) == 1000
    view["prices"][good] = 600  # 荷が着いて圏の値段が下がった
    traders.keep_price_average(island, game.config)
    assert traders.export_price(island, key, good, 600) == 900  # 1000 + (600 − 1000) ÷ 4
    view["prices"][good] = 600
    traders.keep_price_average(island, game.config)
    assert traders.export_price(island, key, good, 600) == 825
    # 切に戻すと平均を消し、今の値段で見る
    monkeypatch.setitem(game.config.raw["trade"]["export_price_smoothing"], "enabled", False)
    traders.keep_price_average(island, game.config)
    assert traders.export_price(island, key, good, 600) == 600


def test_the_export_limit_uses_the_average(game, traded, monkeypatch):  # noqa: F811
    monkeypatch.setitem(game.config.raw["trade"]["export_price_smoothing"], "enabled", True)
    island = _island(traded)
    found = traders.prospects(island, game.defs, game.config)
    good, p = next((g, p) for g, p in sorted(found.items()) if p.export_bloc is not None)
    key = str(p.export_bloc)
    view = traders.views(island)[key]
    now = view["prices"][good]
    island_state(island)[traders.PRICE_AVERAGE] = {key: {good: now * 2}}
    raised = traders.prospects(island, game.defs, game.config)[good]
    assert raised.export_limit > p.export_limit  # ならした値段が高ければ、引き合う値段も高い
