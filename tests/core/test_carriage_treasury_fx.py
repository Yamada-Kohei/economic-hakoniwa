"""契約の荷の船（SH-02。trade.contract_carriage）と、国庫直轄の商社の外貨を分けて持つ形（FX-115。
fx.split_treasury_trade）を、両方とも入にした時。

国庫直轄の商社が輸入した荷を自分の国の船で運ぶ運賃は、外貨の持ち手（国庫の貿易の分）からでなく、国庫が
自国通貨で払う。
"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core import ledger
from hakoniwa_core.modules import trade as trade_stage
from hakoniwa_core.modules.construction import close_accounts
from hakoniwa_core.state import ACCOUNTING_TREASURY, OWNER_STATE
from tests.core.test_treasury_trade_fx import (  # noqa: F401
    _bonds,
    _contract,
    _importer,
    game,
    run,
    traded,
)


@pytest.mark.parametrize("split", [False, True], ids=["one", "split"])
def test_the_treasury_pays_its_own_ships_in_its_own_money(
    game,  # noqa: F811
    traded,  # noqa: F811
    monkeypatch,
    split,
):
    monkeypatch.setitem(game.config.raw["trade"]["contract_carriage"], "enabled", True)
    monkeypatch.setitem(game.config.raw["fx"], "split_treasury_trade", split)
    world = copy.deepcopy(traded)
    island, f, currency = _importer(game, world)
    f.owner = OWNER_STATE
    close_accounts(island, f)
    f.accounting = ACCOUNTING_TREASURY
    _contract(world, island, currency, 30_000)
    _bonds(island, currency, 20_000)
    paid = []
    pay = trade_stage._Round._pay_freight

    def seen(self, home, payer, amount, facility, sold=False):
        out = pay(self, home, payer, amount, facility, sold)
        if home is island and facility is f:
            paid.append((payer.entity, amount, out))
        return out

    monkeypatch.setattr(trade_stage._Round, "_pay_freight", seen)
    for _ in range(4):
        run(game, world, 1)
        assert trade_stage.check(world) == []
    # 小さすぎる荷（MK-53 が切のとき）の運賃は、丸めて 0 になることがある
    assert any(amount > 0 for _, amount, _ in paid)
    assert all(entity == ledger.GOV and out == amount for entity, amount, out in paid)
