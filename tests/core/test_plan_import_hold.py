"""FX-123（台帳 W-445）: 計画経済の島の国営の商社も、輸入の荷を、着くまでの分と在庫の目安の分
（持つ量）に届くまで、毎月、狙う量だけ頼み続ける切り替え（trade.plan_import_hold）。

切のときは、手元と運ぶ途中を合わせて 1 か月分しか持たないので、着くまで 3〜5 か月かかる荷は、毎月
ほしい量の 2〜3 割しか着かなかった（市場経済の島は 2026-11-12 に FX-66 で直した）。"""

from __future__ import annotations

import copy
from collections import deque

import pytest

from hakoniwa_core import lots
from hakoniwa_core.modules import trade as trade_stage
from hakoniwa_core.trade import money as fxmoney
from hakoniwa_core.trade import traders, unit_weight
from hakoniwa_core.units import QUANTITY_SCALE, money_of
from tests.core.test_plan_fx_priority import _importing, island_of
from tests.core.test_plan_fx_priority import base as base  # noqa: F401
from tests.core.test_plan_fx_priority import game as game  # noqa: F401
from tests.core.test_trade import _context

Q = QUANTITY_SCALE


@pytest.fixture
def hold(game, monkeypatch):  # noqa: F811
    """trade.plan_import_hold を替える。"""

    def change(on: bool) -> None:
        monkeypatch.setitem(game.config.get("trade"), "plan_import_hold", on)

    return change


def test_the_state_trader_orders_a_month_every_month_until_it_holds_enough(game, hold):  # noqa: F811
    adjust = game.config.get("market.inventory_adjust")
    item = {"m": 1000, "hold": 6000, "held": [900, 0]}
    hold(False)
    assert traders.import_want(game.config, item, planned=True) == 100  # 1 か月分に足りない分だけ
    assert traders.plan_flow(game.config, item) == 100
    hold(True)
    assert traders.import_want(game.config, item, planned=True) == 1000
    assert traders.plan_flow(game.config, item) == 1000
    assert traders.import_want(game.config, item) > 1000  # 市場経済の島は、足りない分も埋める
    item["held"][0] = 6400  # 持つ量を超えたら、市場経済の島と同じ式で減らす
    less = 1000 - round(400 * adjust)
    assert 0 < less < 1000
    assert traders.import_want(game.config, item, planned=True) == less
    assert traders.import_want(game.config, item) == less
    item["held"][0] = 50_000  # 持ちすぎなら頼まない
    assert traders.import_want(game.config, item, planned=True) == 0
    assert traders.plan_flow(game.config, item) == 0
    assert traders.import_want(game.config, {**item, "m": 0}, planned=True) == 0


def test_an_order_below_one_parcel_is_carried_in_both_settings(game, hold):  # noqa: F811
    """1 口に満たずに出せなかった前の月までの注文（CARRY。MK-53）は、どちらでも足す。"""
    item = {"m": 1000, "hold": 6000, "held": [400, 0], traders.CARRY: 70}
    hold(False)
    assert traders.import_want(game.config, item, planned=True) == 670
    hold(True)
    assert traders.import_want(game.config, item, planned=True) == 1070
    hold(False)
    assert traders.import_want(game.config, {**item, "held": [1000, 0]}, planned=True) == 0


def _arrivals(config, months, lead):
    """毎月 1000 ほしい島へ、着くまで lead か月かかる荷を運ぶ。終わりの 30 か月に着いた量の平均。"""
    m, shelf = 1000, 2
    item = {"m": m, "hold": m * (lead + shelf), "held": [0, 0]}
    sea, stored, arrived = deque([0] * lead), 0, []
    for _ in range(months):
        landed = sea.popleft()
        arrived.append(landed)
        stored = max(0, stored + landed - m)
        item["held"][0] = stored + sum(sea)
        sea.append(traders.import_want(config, item, planned=True))
    return sum(arrived[-30:]) / 30


@pytest.mark.parametrize("lead", [3, 5])
def test_arrivals_reach_the_target_only_with_the_holding(game, hold, lead):  # noqa: F811
    """狙う量が同じでも、切なら毎月着くのは、ならすと狙う量の「1 ÷ 着くまでの月数」だけ。入なら
    狙う量に届く。"""
    hold(False)
    assert _arrivals(game.config, 90, lead) == pytest.approx(1000 / lead, rel=0.01)
    hold(True)
    assert _arrivals(game.config, 90, lead) == pytest.approx(1000, rel=0.01)


def test_loans_and_what_is_set_aside_follow_the_order(game, base, hold):  # noqa: F811
    """融通で借りる額（FX-86）・外貨の取り置き（FX-76）・扱える重さの取り置き（FX-77）は、どちらでも
    注文の量と同じ量で見る。借りる額だけが 1 か月分に足りない分のままだと、足りない財のために借りた
    外貨を、名前の順で先に来る財の注文が使ってしまう。"""
    world = copy.deepcopy(base)
    island = island_of(world, "planned")
    want = 20 * Q
    bloc, f, key = _importing(game, world, island, {"coal": want})
    item = traders.goods_of(f)["coal"]
    item["hold"] = 6 * want
    r = trade_stage._Round(world, _context(game, world))
    members = [m for m in bloc["members"] if m in r.islands]
    terms, _ = r._import_terms(island, "coal", bloc)
    limit, unit = terms.limit + terms.charter, unit_weight(game.defs, "coal")
    assert unit > 0
    money = 10 * money_of(limit, want)  # 重さの取り置きは、持っている外貨で買える分まで
    fxmoney.holdings(island).setdefault(key[1], {})[str(key[2])] = [money, money]

    def seen():
        loan = r._plan_needs(1).get(key, {}).get(1, 0)
        aside = r._plan_fx_queue(bloc, members).get(key, {}).get("coal", 0)
        return loan, aside, traders.first_import_weight(island, game.defs, game.config, f)

    whole = (money_of(limit, want), money_of(terms.limit, want), want * unit // Q)
    half = tuple(v // 2 for v in whole)
    for on in (False, True):  # 荷が 1 つもなければ、どちらでも同じ
        hold(on)
        assert seen() == whole
    item["held"][0] = want // 2  # 半月分が海の上
    hold(False)
    assert seen() == half
    hold(True)
    assert seen() == whole
    item["held"][0] = 20 * want  # 持ちすぎなら、どちらも頼まない
    assert seen() == (0, 0, 0)
    hold(False)
    assert seen() == (0, 0, 0)


@pytest.mark.parametrize("on", [False, True])
def test_the_order_keeps_going_out_while_earlier_cargo_is_at_sea(game, base, hold, on):  # noqa: F811
    """1 か月分が海の上にあるとき、切なら注文が出ない。入なら、持っている外貨で次の月の分を頼み、
    買えた財に「外貨が足りない」のわけを残さない。"""
    world = copy.deepcopy(base)
    island = island_of(world, "planned")
    want = 20 * Q
    bloc, f, key = _importing(game, world, island, {"coal": want})
    item = traders.goods_of(f)["coal"]
    item.update({"hold": 6 * want, "held": [want, 0]})
    hold(on)
    r = trade_stage._Round(world, _context(game, world))
    members = [m for m in bloc["members"] if m in r.islands]
    terms, _ = r._import_terms(island, "coal", bloc)
    money = 2 * money_of(terms.limit + terms.charter, want)  # 持つ量を埋めるには足りない
    fxmoney.holdings(island).setdefault(key[1], {})[str(key[2])] = [money, money]
    r._allocate()
    assert not any(k[:2] == (island.id, f.id) for k in r.alloc)  # 財の間で割り振らない（前のまま）
    buys, _, bids, _ = r._bloc_orders(bloc, members, "coal", {}, {key: money})
    got = sum(o.quantity for o, b in zip(buys, bids, strict=True) if b.facility is f)
    least = lots.parcel(game.config, game.defs.goods, "coal").least
    assert (want - least <= got <= want) if on else got == 0
    assert "why" not in item
