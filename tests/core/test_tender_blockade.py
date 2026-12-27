"""封鎖で止まった入札の契約の罰金（FX-72）。"""

import copy

from hakoniwa_core.diplomacy import war
from hakoniwa_core.military import naval
from hakoniwa_core.modules.trade import _Round
from hakoniwa_core.trade import tenders
from tests.core.test_military_naval import cell, ctx_of, put_fleet
from tests.core.test_tenders import _awarded
from tests.core.test_tenders import base as base
from tests.core.test_tenders import game as game
from tests.core.test_trade_charter import _contracts


def test_a_real_third_party_blockade_takes_precedence_over_a_bilateral_blockade(game, base):
    world = copy.deepcopy(base)
    buyer, seller, third = (world.islands[i] for i in (1, 2, 3))
    contract = _awarded(game, world, buyer, seller)
    # 当事者間の戦争を始めた買い手の港を、売り手と第三国が同時に封鎖する。
    war.declare(world, buyer.id, seller.id, world.turn - 5)
    war.declare(world, third.id, buyer.id, world.turn - 5)
    ships = naval.cfg_of(game.config)["blockade_full"]
    put_fleet(
        world, game, seller.id, "corvette", ships, *cell(world, buyer.id), duty=naval.BLOCKADE
    )
    fleet = put_fleet(
        world, game, third.id, "corvette", ships, *cell(world, buyer.id), duty=naval.BLOCKADE
    )
    ctx = ctx_of(game, world)
    _contracts(_Round(world, ctx))
    assert contract["short"] == contract["qty"]
    assert not tenders.claims(world)

    # 第三国が封鎖をやめると、契約当事者どうしの戦争を始めた買い手のわけになる。
    fleet.pop("duty")
    _contracts(_Round(world, ctx))
    (claim,) = tenders.claims(world)
    assert claim["payer"] == buyer.id
    assert claim["why"] == "blockade"
    assert claim["qty"] == contract["qty"]
