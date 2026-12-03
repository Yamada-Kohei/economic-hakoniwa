"""W-273: 商社は、決済通貨の手持ちか稼ぎのある圏を先に選ぶ（掲示板 #25 の 62 番、倭国さん）。"""

from __future__ import annotations

import copy

from hakoniwa_core import ledger
from hakoniwa_core.trade import island_state, traders_of
from hakoniwa_core.trade import money as fxmoney
from hakoniwa_core.trade import traders as trade_traders
from tests.core.test_finance import game as game  # noqa: F401  （試験の部品を使い回す）
from tests.core.test_finance import island_of
from tests.core.test_finance import warmed as warmed  # noqa: F401


def _bloc(currency: int, price: int) -> dict:
    return {
        "name": "圏",
        "currency": currency,
        "members": 2,
        "rep": currency,
        "cells": 2,
        "prices": {"steel": price},
        "supply": ["steel"],
        "short": [],
    }


def _setup(warmed):
    world = copy.deepcopy(warmed)
    island = island_of(world, "market")
    other = next(i for i in world.islands.values() if i.id != island.id)
    island_state(island).setdefault("fx", {}).clear()
    price = island.economy.prices["steel"]
    # 圏 1 は外国の通貨で安い（引き合いは大きい）、圏 2 は自国の通貨で少し高い
    island_state(island)["blocs"] = {
        "1": _bloc(other.id, price // 4),
        "2": _bloc(island.id, price // 2),
    }
    return world, island, other


def test_imports_skip_a_bloc_whose_currency_the_island_cannot_pay(game, warmed):
    """売りのある圏の中で、決済通貨の手持ちも稼ぎもない圏は後回しにする（引き合いが大きくても、為替の
    板で外貨を買えず止まるため）。手持ちができれば、引き合いの大きい圏に戻る。"""
    _, island, other = _setup(warmed)
    p = trade_traders.prospects(island, game.defs, game.config)["steel"]
    assert p.import_bloc == 2 and p.import_payable
    fxmoney._add(island, ledger.CB, other.id, 1_000_000, 1_000_000)
    p = trade_traders.prospects(island, game.defs, game.config)["steel"]
    assert p.import_bloc == 1 and p.import_payable


def test_export_earnings_make_the_currency_payable(game, warmed):
    """島の商社がその通貨の圏へ輸出していれば（稼ぎの見込み）、その圏も払える圏に数える。"""
    _, island, other = _setup(warmed)
    assert other.id not in trade_traders.payable_currencies(island, game.config)
    f = traders_of(island, game.config)[0]
    item = trade_traders.entry(f, "wood")
    item["dir"], item["bx"], item["x"] = trade_traders.EXPORT, 1, 5_000
    assert other.id in trade_traders.payable_currencies(island, game.config)
    assert trade_traders.prospects(island, game.defs, game.config)["steel"].import_bloc == 1


def test_one_bloc_is_still_chosen_when_its_currency_is_not_held(game, warmed):
    """払える圏がなくても、売りのある圏があればそこで輸入を狙う（為替の板で外貨を買いに行く）。"""
    _, island, other = _setup(warmed)
    del island_state(island)["blocs"]["2"]
    p = trade_traders.prospects(island, game.defs, game.config)["steel"]
    assert p.import_bloc == 1 and not p.import_payable
