"""貿易と国の返事の側が見る「島で買えなかった量」（trade.unmet_without_stockpile、W-378）。

市場の記録の需要は国の倉庫の備蓄の買い足しと発電所の燃料の備えの買いを除いた量なのに、約定量は
それを含む。引き算では備えの買いが約定した分だけ小さく出て、計画経済の島の商社は輸入を始めず、
NPC ユーザーと留守を預かる政府は、足りない品を「足りている」と読む。市場経済の商社と値段の側は、
前から本当の量を見ている（market.unmet_without_stockpile）。
"""

from __future__ import annotations

import pytest

from hakoniwa_core.npc import replies
from hakoniwa_core.state import MarketRecord
from hakoniwa_core.trade import caretaker, contracts, traders, traders_of
from hakoniwa_core.units import QUANTITY_SCALE
from tests.core.test_caretaker_contracts import AWAY, OTHER, _note, _offer, _reply
from tests.core.test_caretaker_contracts import _fresh as _away_world
from tests.core.test_finance import game as game  # noqa: F401  （試験の部品を使い回す）
from tests.core.test_finance import warmed as warmed  # noqa: F401
from tests.core.test_npc_replies import NPC, _ctx, _fresh, _memory, _terms
from tests.core.test_trade_planned_import_cap import GOOD, _round_and_view, trade_case

trade_case = trade_case  # 計画経済の島と、石油を売る圏（試験の部品を使い回す）


@pytest.fixture
def on(game, monkeypatch):  # noqa: F811
    monkeypatch.setitem(game.config.raw["trade"], "unmet_without_stockpile", True)
    return game


def _hidden(island, good, demand, missing):
    """買いたい量 demand のうち missing が買えなかったのに、備えの買いが missing だけ約定して、
    引き算では「足りている」に見える月の記録。"""
    island.markets = [r for r in island.markets if r.good != good]
    record = MarketRecord(good, island.economy.prices[good], demand, demand, demand, unmet=missing)
    island.markets.append(record)
    return record


def test_on_by_default_and_old_records_are_subtracted(game, warmed, monkeypatch):  # noqa: F811
    """既定は入。切なら前のままの引き算。入でも、量を残していない記録は引き算。商社自身の輸出の買いの
    残りは、どちらでも除く（PL-62）。"""
    assert game.config.get("trade.unmet_without_stockpile") is True
    island = _fresh(warmed).islands[NPC]
    record = _hidden(island, "coal", 10_000, 4_000)
    monkeypatch.setitem(game.config.raw["trade"], "unmet_without_stockpile", False)
    assert traders.home_unmet(island, game.config, record) == 0
    monkeypatch.setitem(game.config.raw["trade"], "unmet_without_stockpile", True)
    assert traders.home_unmet(island, game.config, record) == 4_000
    island.scratch[traders.TRADER_SHORT] = {"coal": 1_500}
    assert traders.home_unmet(island, game.config, record) == 2_500
    old = MarketRecord("coal", 100, volume=7_000, demand=10_000, supply=7_000)
    assert old.unmet is None
    assert traders.home_unmet(island, game.config, old) == 1_500
    assert traders.home_unmet(island, game.config, None) == 0


@pytest.mark.parametrize("switch", [False, True])
def test_planned_trader_starts_importing_what_reserves_hid(game, trade_case, monkeypatch, switch):  # noqa: F811
    """計画経済の島: 備えの買いが約定して足りて見える月も、入なら買えなかった分の輸入を始める。"""
    monkeypatch.setitem(game.config.raw["trade"], "unmet_without_stockpile", switch)
    world, buyer, _, bloc = trade_case
    round_ = _round_and_view(game, world, buyer, bloc, 100_000)
    [company] = traders_of(buyer, game.config)
    traders.goods_of(company).clear()
    _hidden(buyer, GOOD, 10 * QUANTITY_SCALE, 4 * QUANTITY_SCALE)
    traders.update_targets(buyer, game.defs, game.config, {}, {}, round_.turn)
    item = traders.goods_of(company).get(GOOD, {})
    assert (item.get("dir") == traders.IMPORT) is switch
    assert (item.get("m", 0) > 0) is switch


def test_npc_user_buys_what_reserves_hid(game, warmed, monkeypatch):  # noqa: F811
    """NPC ユーザー: 切では「国内で足りている」と断り、入なら足りない分の申し込みを受ける。"""
    world = _fresh(warmed)
    island = world.islands[NPC]
    _hidden(island, "wood", 10_000, 6_000)
    terms = _terms(world, "buy", "wood", 2_000)  # 国の予算の線の内の量
    monkeypatch.setitem(game.config.raw["trade"], "unmet_without_stockpile", False)
    before = replies.judge(_ctx(game, world), island, terms, _memory())
    assert before.answer == replies.DECLINE and "足りている" in before.reason
    monkeypatch.setitem(game.config.raw["trade"], "unmet_without_stockpile", True)
    assert replies.shortfall(island, "wood", game.config) == (6_000, 10_000)
    after = replies.judge(_ctx(game, world), island, terms, _memory())
    assert after.answer == replies.ACCEPT


def test_caretaker_keeps_food_that_reserves_hid(on, game, warmed, monkeypatch):  # noqa: F811
    """留守を預かる政府: 備蓄の買い足しが約定した月に、家計が食べ物を買えていなければ、食べ物を
    売らない。切なら足りて見えて、余っている穀物を売る。"""
    world = _away_world(warmed)
    island = world.islands[AWAY]
    for good in ("grain", "fish", "food", "meat"):
        _hidden(island, good, 10_000, 0)
    _hidden(island, "food", 20_000, 10_000)
    grain = next(r for r in island.markets if r.good == "grain")
    grain.supply = 40_000  # 穀物は余っている
    assert caretaker._food_short(island, game.defs, game.config)
    refused = _offer(world, OTHER, "buy", "grain", 1.0)
    _reply(game, world)
    assert refused["state"] == contracts.ENDED and "食べ物" in _note(refused)
    monkeypatch.setitem(game.config.raw["trade"], "unmet_without_stockpile", False)
    assert not caretaker._food_short(island, game.defs, game.config)
