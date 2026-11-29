"""銀行の国債の持ち方の歯止めと、割れた銀行の立て直しの順（W-315。会議 2026-11-29）。

どれも切り替えで、既定は切。歯止めは総資産の割合と「自己資本の余り ÷ 想定の切り下げ率」の小さい方。
立て直しの順の切り替えが入なら、国が自己資本を入れる救済の代わりに、損を順に負わせる。
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from hakoniwa_core.game import load_game
from hakoniwa_core.modules import bonds, failures


@pytest.fixture()
def game():
    return load_game()


def _limit(monkeypatch, game, share, stress, planned=False):
    game.config.raw["bonds"]["holding_share"] = share
    game.config.raw["bonds"]["holding_stress"] = stress
    monkeypatch.setattr(bonds, "is_planned", lambda defs, island: planned)
    monkeypatch.setattr(bonds, "bond_assets", lambda island, bank: 1000)
    monkeypatch.setattr(bonds.banks, "net_worth", lambda *a: 140)
    monkeypatch.setattr(bonds.banks, "regulatory", lambda config: 0.08)
    monkeypatch.setattr(bonds.banks, "loans_of", lambda island, bank: 500)
    ctx = SimpleNamespace(config=game.config, defs=game.defs, turn=10)
    return bonds.purchase_limit(SimpleNamespace(), ctx, "bank:1")


def test_purchase_limit_is_the_smaller_of_share_and_stress(monkeypatch, game):
    assert _limit(monkeypatch, game, 0.0, 0.0) is None
    assert _limit(monkeypatch, game, 0.25, 0.0) == 250
    # 自己資本の余り 140 − 0.08×500 = 100、想定の切り下げ 30% なら持てるのは 333
    assert _limit(monkeypatch, game, 0.0, 0.30) == 333
    assert _limit(monkeypatch, game, 0.25, 0.30) == 250
    assert _limit(monkeypatch, game, 0.5, 0.30) == 333
    assert _limit(monkeypatch, game, 0.25, 0.30, planned=True) is None


def test_uncapped_yield_switch(game):
    assert bonds.yield_cap(game.config) < bonds.NO_CAP
    game.config.raw["bonds"]["uncapped_yield"] = True
    assert bonds.yield_cap(game.config) == bonds.NO_CAP


def test_bail_in_switch_resolves_without_state_capital(monkeypatch, game):
    game.config.raw["banking"]["bail_in"] = True
    called = []
    monkeypatch.setattr(failures, "resolve_in_place", lambda i, c, b: called.append(b))
    ctx = SimpleNamespace(config=game.config, defs=game.defs, turn=10)
    failures.bailout(SimpleNamespace(), ctx, "bank:1")
    assert called == ["bank:1"]
