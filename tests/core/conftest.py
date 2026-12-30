"""試験ごとの設定変更より先に、標準設定で育てた世界を用意する。"""

import pytest


@pytest.fixture(scope="module")
def trade_start(game):
    from tests.core.grown import grown
    from tests.core.test_trade import TURNS, _record_trade

    return grown(game, 7, 4, TURNS, _record_trade)


@pytest.fixture(scope="module")
def stocks_start(game):
    from tests.core.grown import grown
    from tests.core.test_balance_round7 import BASE_TURNS
    from tests.core.test_phase3_3 import run_checked

    settings = game.config.get("stocks")
    before = settings["enabled"]
    settings["enabled"] = False
    try:
        return grown(game, 1, 6, BASE_TURNS, run_checked)
    finally:
        settings["enabled"] = before
