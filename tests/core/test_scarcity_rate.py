"""混み具合の運賃（FX-89。船の市場の設計 A）。"""

from __future__ import annotations

import pytest

from hakoniwa_core.trade import ships
from tests.core.test_trade import game  # noqa: F401


@pytest.fixture
def on(game, monkeypatch):  # noqa: F811
    monkeypatch.setitem(game.config.raw["trade"]["scarcity_rate"], "enabled", True)
    monkeypatch.setitem(game.config.raw["trade"]["foreign_carrier"], "enabled", False)
    return game


class _Island:
    """運賃の式だけを確かめる島（値段と賃金だけ）。"""

    def __init__(self, config):
        self.economy = type("E", (), {})()
        self.economy.average_wage = config.get("labor.initial_wage")
        self.economy.prices = {config.get("trade.ship_good"): 2_000_000_000}


def _rates(config, use):
    island = _Island(config)
    run, wear = 1_000_000.0, 600_000.0
    return ships._rate(config, run, wear, use), ships._market_rate(island, config, run, wear, use)


def test_default_is_off(game):  # noqa: F811
    assert game.config.get("trade.scarcity_rate.enabled") is False


def test_rate_rises_only_above_the_start_and_without_a_step(on):  # noqa: F811
    config = on.config
    for use in (0.0, 0.5, 0.8):
        base, got = _rates(config, use)
        assert got == base
    just = _rates(config, 0.8001)
    assert 0 <= just[1] - just[0] <= max(2, just[0] // 1000)
    half, full = _rates(config, 0.9)[1], _rates(config, 1.0)[1]
    assert _rates(config, 0.9)[0] < half < full
    assert _rates(config, 1.7)[1] == full
    run, wear = 1_000_000.0, 600_000.0
    markup = config.get("trade.cost_markup")
    want = (
        (run + wear * config.get("trade.scarcity_rate.top"))
        / ships._full_use(config)
        * (1 + markup)
    )
    assert abs(full - want) <= 1


def test_the_foreign_carrier_is_the_ceiling(on, monkeypatch):  # noqa: F811
    config = on.config
    monkeypatch.setitem(config.raw["trade"]["foreign_carrier"], "enabled", True)
    island = _Island(config)
    ceiling = round(ships.full_rate(island, config) * config.get("trade.foreign_carrier.rate"))
    got = ships._market_rate(
        island,
        config,
        ships._ship_run_cost(island, config),
        ships._ship_wear(island, config) * 50,
        1.0,
    )
    base = ships._rate(
        config, ships._ship_run_cost(island, config), ships._ship_wear(island, config) * 50, 1.0
    )
    assert got == max(base, ceiling)
