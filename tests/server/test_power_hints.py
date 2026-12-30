"""電気料金が割高・資金不足で電力を買えない施設への手の案内（電力は輸入できない）。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from hakoniwa_core.state import Facility
from server.web import display


@pytest.mark.django_db
@pytest.mark.parametrize("status", ["input_price:electricity", "funds:electricity"])
def test_hints_for_power_do_not_suggest_imports(status):
    hint = display.status_hint(SimpleNamespace(built=True, status=status, ext={}))
    assert hint and "輸入" not in hint
    # 電力でない原料は今までどおり
    other = display.status_hint(SimpleNamespace(built=True, status="input_price:coal", ext={}))
    assert "輸入" in other


@pytest.mark.parametrize("on", [False, True])
def test_fuel_makers_say_they_run_on_their_own_power(monkeypatch, on):
    """炭鉱と製油所は、電気が足りない間、自分の燃料で半分まで動くと出す（FM-106。切なら出さない）。"""
    monkeypatch.setitem(display.get_game().config.raw["power"]["own_fuel"], "enabled", on)

    def hint(kind: str, recipe: str, status: str) -> str:
        return display.own_power_hint(
            Facility(id=1, kind=kind, x=0, y=0, recipe=recipe, built=True, status=status)
        )

    for status in ("power", "no_grid", "funds:electricity", "input_price:electricity"):
        assert ("全力の50%まで動きます" in hint("mine", "coal", status)) == on
        assert ("全力の50%まで動きます" in hint("refinery", "default", status)) == on
        assert hint("mine", "iron_ore", status) == ""
    assert hint("mine", "coal", "target") == hint("mine", "coal", "funds:coal") == ""
