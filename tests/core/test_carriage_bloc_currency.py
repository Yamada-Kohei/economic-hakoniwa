"""契約の荷の船（SH-02。trade.contract_carriage）と、貿易圏の決済通貨の契約（FX-112。
trade.contract_bloc_currency）を、両方とも入にした時。

どちらの国の通貨でもない通貨の契約では、買う国も売る国も運賃を外貨で払う。
"""

from __future__ import annotations

import pytest

from hakoniwa_core.modules import trade as trade_stage
from hakoniwa_core.modules.trade import FOREIGN
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.trade import shipping_of
from hakoniwa_core.trade.contracts import BY_BUYER, BY_SELLER, CARRIED
from tests.core.test_contract_bloc_currency import (  # noqa: F401
    BUYER,
    ISSUER,
    OTHER,
    SELLER,
    base,
    game,
    on,
    signed,
    step,
    world,
)

MEMBERS = (SELLER, ISSUER, BUYER, OTHER)


@pytest.fixture
def both(game, on, monkeypatch):  # noqa: F811
    monkeypatch.setitem(game.config.raw["trade"]["contract_carriage"], "enabled", True)


@pytest.mark.parametrize("side", [BY_BUYER, BY_SELLER])
@pytest.mark.parametrize("ships_of", ["arranger", ISSUER, OTHER, None])
def test_the_freight_is_paid_in_the_settlement_currency(  # noqa: F811
    game,  # noqa: F811
    world,  # noqa: F811
    both,
    side,
    ships_of,
):
    """手配する国の船・通貨を発行した国の船・ほかの国の船・外国の船のどれでも、毎ターン全部届き、世界の
    確かめに誤りが出ない。"""
    c = signed(game, world, carriage=side)
    arranger = SELLER if side == BY_SELLER else BUYER
    carrier = arranger if ships_of == "arranger" else ships_of
    for _ in range(4):
        for i in MEMBERS:
            if i != carrier:
                economy = shipping_of(world.islands[i], game.config).economy
                economy["fleet"], economy["busy"] = [], {}
        delivered = c["delivered"]
        step(game, world)
        assert trade_stage.check(world) == []
        assert c["delivered"] == delivered + c["qty"] and c["short"] == 0
        [(by, qty, freight)] = c[CARRIED]["loads"]
        assert (by, qty) == (FOREIGN.id if carrier is None else carrier, c["qty"])
        assert freight > 0
    if carrier is not None:
        assert fxrates.has_rate(world.islands[carrier], ISSUER) or carrier == ISSUER
