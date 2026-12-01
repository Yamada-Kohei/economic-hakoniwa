"""企業の中で、次の支払い（賃金・投入財・電気代）の不足も兄弟の施設の手元の余りから回す
（W-320。firms.pool_operating）。

消費財の工場と店を持つ企業で、店が仕入れられずに赤字になると、手元が 1 ターン分しかなく電気代を
払えずに止まり、同じ企業の工場が手元を持ったまま、チェーンごと差し押さえになっていた。工場の手元が
自分の取り置き（次の支払いの firms.operating_turns ターン分）以下だと企業に上がらず、兄弟の手元から
回すのは返済と未払いの分だけだったため。"""

from __future__ import annotations

import copy

import pytest

import hakoniwa_core.modules.companies as companies
from hakoniwa_core import ledger
from hakoniwa_core.economy import banks, facility_entity
from hakoniwa_core.economy.start import next_payments
from hakoniwa_core.modules.companies import FirmsFunds
from tests.core.test_balance_round7b import base as base  # noqa: F401
from tests.core.test_balance_round7b import game as game  # noqa: F401
from tests.core.test_balance_round7b import two_plants
from tests.core.test_finance import books_ok, context, open_books


def _shop_cash(game, base, monkeypatch, on: bool, margin: int) -> int:
    monkeypatch.setitem(game.config.get("firms"), "pool_operating", on)
    monkeypatch.setattr(companies, "variable_profit", lambda *args: margin)
    world = copy.deepcopy(base)
    island, a, b = two_plants(game, world)
    ctx = context(game, world)
    open_books(island)
    ea, eb = facility_entity(a.id), facility_entity(b.id)
    # 工場 a の手元: 兄弟に回せる床（次の支払いの pool_floor_turns ターン分）は超えるが、自分の
    # 取り置き（operating_turns ターン分）には届かない（企業に上がらない）
    pay = next_payments(island, game.defs, game.config, a)
    service = banks.debt_service(island, ea, ctx.turn)
    floor = pay * game.config.get("firms.pool_floor_turns") + service
    keep = pay * game.config.get("firms.operating_turns") + service
    assert keep > floor  # 試験の準備
    have = ledger.money(island, ea)
    target = (floor + keep) // 2
    if have < target:
        ledger.pay(island, ledger.GOV, ea, target - have, "subsidy")
    else:
        ledger.pay(island, ea, ledger.GOV, have - target, "subsidy")
    ledger.pay(island, eb, ledger.GOV, ledger.money(island, eb), "subsidy")  # 店の手元は 0
    FirmsFunds().run_island(island, ctx)
    books_ok(game, island)
    return ledger.money(island, eb)


def test_sibling_cash_covers_the_next_payments(game, base, monkeypatch):  # noqa: F811
    off = _shop_cash(game, base, monkeypatch, False, 1000)
    on = _shop_cash(game, base, monkeypatch, True, 1000)
    assert on > off  # 入では、店の次の支払いの分も工場の手元の余りから回る


def test_no_pooling_for_a_facility_without_variable_profit(game, base, monkeypatch):  # noqa: F811
    off = _shop_cash(game, base, monkeypatch, False, -1000)
    on = _shop_cash(game, base, monkeypatch, True, -1000)
    assert on == off  # 採算の合わない施設に兄弟の手元を注がない
