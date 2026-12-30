"""FX-126（台帳 W-457）: 計画経済の国営の商社が、圏に売りに出して売れなかった輸出の荷の
「扱える重さ」を、同じターンのほかの財に使えるように戻す切り替え（trade.unsold_frees_capacity）。

圏の市場は財の名前の順に回り、商社は 1 つの扱える重さの残りをその順に使う。約定しなかった
買いの重さは戻る（FX-53）のに、売れなかった売りの重さは戻らなかった。だから、売れ残りの石炭や
穀物を持つ商社は、名前の順で後に来る肉や鋼鉄の輸入を、扱える重さが足りないとして頼めなかった。"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core import stock
from hakoniwa_core.market.auction import Order
from hakoniwa_core.modules import trade as trade_stage
from hakoniwa_core.trade import money as fxmoney
from hakoniwa_core.trade import traders, traders_of, unit_weight
from hakoniwa_core.units import QUANTITY_SCALE
from tests.core.test_plan_fx_priority import _importing, island_of
from tests.core.test_plan_fx_priority import base as base  # noqa: F401
from tests.core.test_plan_fx_priority import game as game  # noqa: F401
from tests.core.test_trade import _context

Q = QUANTITY_SCALE
MEAT = 20 * Q  # 輸入したい肉（商社 1 社の扱える重さの半分）


@pytest.fixture
def frees(game, monkeypatch):  # noqa: F811
    """trade.unsold_frees_capacity を替える。"""

    def change(on: bool) -> None:
        monkeypatch.setitem(game.config.get("trade"), "unsold_frees_capacity", on)

    return change


def _loaded(game, base, bought=0):  # noqa: F811
    """計画経済の島の商社が、扱える重さいっぱいの綿花を圏に売りに出し、肉を輸入しようとしている世界。
    綿花は、別の島の商社が bought だけ買う（0 なら 1 つも売れない）。肉を売る島は無い。"""
    world = copy.deepcopy(base)
    island = island_of(world, "planned")
    bloc, f, key = _importing(game, world, island, {"meat": MEAT})
    for other in world.islands.values():
        for t in traders_of(other, game.config):
            if t is not f:
                traders.goods_of(t).clear()
    full = traders.capacity_units(game.defs, game.config, "cotton", f)
    f.stock["cotton"] = [[world.turn, full]]
    item = traders.entry(f, "cotton")
    item.update({"dir": traders.EXPORT, "bx": bloc["id"], "x": full, "held": [full, 0]})
    bloc["prices"].setdefault("cotton", 1000)
    _give(island, key[1], bloc)
    if bought:
        other = next(
            world.islands[m]
            for m in bloc["members"]
            if m not in (island.id, bloc["currency"]) and traders_of(world.islands[m], game.config)
        )
        [t, *_] = traders_of(other, game.config)
        traders.entry(t, "cotton").update({"dir": traders.IMPORT, "bm": bloc["id"], "m": bought})
        _give(other, traders.purse(other, game.config, t, bloc["currency"]), bloc)
    return world, f


def _give(island, entity, bloc):
    """決済通貨が足りなくて止まらないように、たくさん持たせる。"""
    fxmoney.holdings(island).setdefault(entity, {})[str(bloc["currency"])] = [10**12, 10**12]


def _meat(game, world, f):
    """圏の市場を 1 回開いた後の、肉の注文の量と、頼みきれなかったわけ。"""
    r = trade_stage._Round(world, _context(game, world))
    r._blocs()
    item = traders.goods_of(f)["meat"]
    return item[traders.IMPORT_TRY][1], item.get("why")


def test_off_by_default(game):  # noqa: F811
    assert game.config.get("trade.unsold_frees_capacity") is False


def test_unsold_cotton_no_longer_blocks_meat(game, base, frees):  # noqa: F811
    seen = {}
    for on in (False, True):
        frees(on)
        world, f = _loaded(game, base)
        full = stock.total(f.stock, "cotton")
        seen[on] = _meat(game, world, f)
        assert stock.total(f.stock, "cotton") == full > 0  # 1 つも売れていない
    # 切なら重さが残らず、1 つも頼めない。入なら全部頼めて、止まるのは売り手がいない分だけ
    assert seen == {False: (0, trade_stage.WHY_CAPACITY), True: (MEAT, trade_stage.WHY_SELLERS)}


def test_sold_cotton_still_uses_the_capacity(game, base, frees):  # noqa: F811
    """売れて船に積んだ荷の重さは、使ったまま。戻るのは売れ残りの分だけ。"""
    frees(True)
    full = traders.capacity(game.config)
    world, f = _loaded(game, base, bought=full - MEAT // 2)
    before = stock.total(f.stock, "cotton")
    asked, why = _meat(game, world, f)
    sold = before - stock.total(f.stock, "cotton")
    assert sold > full // 2
    assert unit_weight(game.defs, "cotton") == unit_weight(game.defs, "meat") == Q
    assert asked == min(MEAT, full - sold) < MEAT
    assert why == trade_stage.WHY_CAPACITY


def test_unpriced_cotton_gives_its_weight_back_too(game, base, frees, monkeypatch):  # noqa: F811
    """圏に値段のつかない財（板寄せをしない）の売りも、重さを使わない。"""
    known = trade_stage.blocs.reference

    def reference(world, bloc, good, bidders):
        return None if good == "cotton" else known(world, bloc, good, bidders)

    monkeypatch.setattr(trade_stage.blocs, "reference", reference)
    for on, asked in ((False, 0), (True, MEAT)):
        frees(on)
        world, f = _loaded(game, base)
        assert _meat(game, world, f)[0] == asked


def test_only_state_traders_of_planned_economies(game, base):  # noqa: F811
    """市場経済・混合経済の商社の重さは、圏の市場の前に財の間で割り振る（FX-67）ので、変えない。"""
    world = copy.deepcopy(base)
    r = trade_stage._Round(world, _context(game, world))
    for economy in ("planned", "market", "mixed"):
        island = island_of(world, economy)
        [f, *_] = traders_of(island, game.config)
        offered = r._offered(
            "cotton", [Order(Q, 100)], [trade_stage._Bid(island.id, f, "x", "cotton")]
        )
        assert len(offered) == (economy == "planned"), economy
