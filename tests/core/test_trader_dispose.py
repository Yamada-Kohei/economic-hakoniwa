"""狙う量が 0 で売れ残り続ける商社の荷は、値下げして売る（FX-20、公開世界の要望 #25/119）。
本番では輸出の荷（ボーキサイトは 157 ターン）が、島に戻した後も前の値段の 1 割引きより下がらず、
売れ残り続けた。"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core import stock
from hakoniwa_core.game import load_game
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.trade import traders
from tests.core.test_trade import run

GOOD = "coal"


@pytest.fixture(scope="module")
def game():
    return load_game()


@pytest.fixture(scope="module")
def base(game):
    world = generate_world(1, 6, game.config, game.defs)
    run(game, world, 30)
    return world


def leftover(world, game, direction, age, x=0, m=0):
    """市場経済の島の商社に、売れ残った荷を 1 つだけ持たせる。"""
    for island in world.islands.values():
        if island.regime["economy"] == "planned":
            continue
        found = traders.traders_of(island, game.config, world.turn)
        if found:
            f = found[0]
            goods = traders.goods_of(f)
            goods.clear()
            f.stock.clear()
            stock.add(f.stock, GOOD, 1000, world.turn, game.defs.goods)
            item = traders.entry(f, GOOD)
            item.update(dir=direction, x=x, m=m, age=age, held=[1000, 1000])
            island.economy.prices[GOOD] = 10000
            return island
    raise AssertionError("商社がない")


def sells(island, game, turn):
    return [
        (o.limit, o.clearance)
        for o in traders.home_orders(island, game.defs, game.config, turn)
        if o.good == GOOD and o.side == "sell"
    ]


@pytest.mark.parametrize("direction", [traders.EXPORT, ""])
@pytest.mark.parametrize(("age", "price"), [(12, 5000), (24, 1000)])
def test_idle_leftovers_are_discounted_at_home(game, base, direction, age, price):
    world = copy.deepcopy(base)
    island = leftover(world, game, direction, age)
    assert sells(island, game, world.turn) == [(9000, False), (price, True)]
    # 基準は値下げを始めたときの値段（後で島の値段が下がっても掛け直さない）
    island.economy.prices[GOOD] = 5000
    assert sells(island, game, world.turn)[1] == (min(4500, price), True)


def test_goods_still_traded_are_not_discounted(game, base):
    world = copy.deepcopy(base)
    island = leftover(world, game, traders.EXPORT, 30, x=500)
    assert all(not clearance for _, clearance in sells(island, game, world.turn))


def test_fresh_leftovers_are_offered_as_before(game, base):
    world = copy.deepcopy(base)
    island = leftover(world, game, traders.EXPORT, 8)
    assert sells(island, game, world.turn) == [(None, False)]


def test_very_old_leftovers_are_written_off(game, base):
    world = copy.deepcopy(base)
    island = leftover(world, game, "", 35)
    f = traders.traders_of(island, game.config, world.turn)[0]
    traders.update_targets(island, game.defs, game.config, {}, {}, world.turn)
    assert stock.total(f.stock, GOOD) == 0
    assert any(e.kind == "trader_written_off" for e in island.log)
