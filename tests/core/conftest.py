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
    from tests.core.test_phase3_3 import run_checked

    settings = game.config.get("stocks")
    before = settings["enabled"]
    settings["enabled"] = False
    try:
        return grown(game, 1, 6, 24, run_checked)
    finally:
        settings["enabled"] = before


def _six_islands(turns):
    """標準の計画で turns ターン回した 6 島（市場・混合・計画経済が 2 つずつ）。使う側は試験ごとに
    写す。"""

    @pytest.fixture(scope="module")
    def start(game):
        from tests.core.grown import grown
        from tests.core.test_phase3_3 import run_checked

        return grown(game, 1, 6, turns, run_checked)

    return start


six_islands_24 = _six_islands(24)
six_islands_30 = _six_islands(30)
six_islands_40 = _six_islands(40)
