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
from hakoniwa_core.state import MarketRecord
from hakoniwa_core.trade import money as fxmoney
from hakoniwa_core.trade import traders, unit_weight
from hakoniwa_core.units import QUANTITY_SCALE, money_of
from tests.core.test_plan_fx_priority import _importing, island_of
from tests.core.test_plan_fx_priority import base as base  # noqa: F401
from tests.core.test_plan_fx_priority import game as game  # noqa: F401
from tests.core.test_trade import _context

Q = QUANTITY_SCALE
NEED = 20 * Q  # 毎月ほしい石炭（商社 1 社の扱える重さの内）


@pytest.fixture
def hold(game, monkeypatch):  # noqa: F811
    """trade.plan_import_hold を替える。

    圏の値段が上がり過ぎた時の歯止め（W-329）は切る。育った世界の値段しだいで、輸入するはずの
    燃料の注文が出なくなるため。"""
    monkeypatch.setitem(game.config.get("trade"), "planned_import_cap", False)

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
    """行列のある財では、融通で借りる額（FX-86）・外貨の取り置き（FX-76）・扱える重さの取り置き
    （FX-77）は、どちらでも注文と同じ量。借りる額だけを 1 か月分に足りない分にすると、肉のために
    借りた外貨を、名前の順で先に来る財の注文が使ってしまう。"""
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


def _record(good, queue):
    return MarketRecord(
        good=good, price=1000, volume=NEED, demand=NEED + queue, supply=NEED, unmet=queue
    )


@pytest.mark.parametrize("on", [False, True])
def test_loans_are_only_for_goods_with_a_queue(game, base, hold, monkeypatch, on):  # noqa: F811
    """行列のない財の続きの注文のためには借りない。借りるのは、足りない外貨のうち、このターンに行列の
    ある財の注文の額まで（切なら前のまま、足りない分の全部）。"""
    hold(on)
    world = copy.deepcopy(base)
    island = island_of(world, "planned")
    _, _, key = _importing(game, world, island, {"coal": NEED, "fuel": NEED})
    island.markets = [m for m in island.markets if m.good not in ("coal", "fuel")]
    island.markets += [_record("coal", queue=NEED), _record("fuel", queue=0)]
    r = trade_stage._Round(world, _context(game, world))
    whole = r._plan_needs(1)[key][1]
    coal = r._plan_needs(1, queued=True)[key][1]
    assert 0 < coal < whole
    asked = []

    def borrow(world, island, config, entity, currency, need, out):
        if (island.id, entity, currency) == key:  # ほかの計画経済の島の借りは数えない
            asked.append(need)
        return 0, None

    monkeypatch.setattr(trade_stage.export_plan, "borrow_for_imports", borrow)
    for have in (0, whole - coal // 2, whole):
        fxmoney.holdings(island).setdefault(key[1], {})[str(key[2])] = [have, have]
        asked.clear()
        r._plan_borrow()
        want = min(coal, whole - have) if on else whole - have
        assert asked == ([want] if want else [])


@pytest.mark.parametrize("on", [False, True])
def test_interest_and_old_loans_come_before_goods_without_a_queue(  # noqa: PLR0913
    game,  # noqa: F811
    base,  # noqa: F811
    hold,
    monkeypatch,
    on,
):
    """利子と 1 年を超えた元本に回す前に残す外貨は、行列のある財の注文の分だけ（切なら、注文の
    全部）。"""
    hold(on)
    world = copy.deepcopy(base)
    island = island_of(world, "planned")
    _, _, key = _importing(game, world, island, {"coal": NEED, "fuel": NEED})
    island.markets = [m for m in island.markets if m.good not in ("coal", "fuel")]
    island.markets += [_record("coal", queue=NEED), _record("fuel", queue=0)]
    lender = next(i for i in sorted(world.islands) if i not in (island.id, key[2]))
    r = trade_stage._Round(world, _context(game, world))
    whole = r._plan_needs(1)[key][1]
    kept = r._plan_needs(1, queued=True)[key][1] if on else whole
    owed = {
        i.id: ({str(key[2]): {str(lender): whole}} if i is island else {})
        for i in world.islands.values()
    }
    monkeypatch.setattr(trade_stage.swap, "owed", lambda i: owed[i.id])
    monkeypatch.setattr(trade_stage.swap, "overdue", lambda *_: whole)
    for e in trade_stage.export_plan._entities(island, game.config):
        fxmoney.holdings(island).get(e, {}).pop(str(key[2]), None)
    fxmoney.holdings(island).get(trade_stage.ledger.CB, {}).pop(str(key[2]), None)
    fxmoney.holdings(island).setdefault(key[1], {})[str(key[2])] = [whole, whole]
    r._plan_debt_service()
    assert fxmoney.holding(island, key[1], key[2]) == kept


@pytest.mark.parametrize("on", [False, True])
def test_what_was_paid_back_is_not_borrowed_again_in_the_same_turn(  # noqa: PLR0913
    game,  # noqa: F811
    base,  # noqa: F811
    hold,
    monkeypatch,
    on,
):
    """利子と 1 年を超えた元本に外貨を回したターンは、行列のない財の続きの注文の分まで足りないと
    数えて借り戻さない（借り戻すと、古い元本が新しい借りに替わり、延滞が消えて見える）。返す物が
    ないターンは、足りない分を、行列のある財の注文の額まで借りる。"""
    hold(on)
    world = copy.deepcopy(base)
    island = island_of(world, "planned")
    _, _, key = _importing(game, world, island, {"coal": NEED, "fuel": NEED})
    island.markets = [m for m in island.markets if m.good not in ("coal", "fuel")]
    island.markets += [_record("coal", queue=NEED), _record("fuel", queue=0)]
    lender = next(i for i in sorted(world.islands) if i not in (island.id, key[2]))
    r = trade_stage._Round(world, _context(game, world))
    whole = r._plan_needs(1)[key][1]
    coal = r._plan_needs(1, queued=True)[key][1]
    assert 0 < coal < whole
    have = (whole + coal) // 2  # 行列のある財の分は払えて、続きの注文の分には足りない
    late = (whole - coal) // 4  # 利子と 1 年を超えた元本（余りの半分ほど）
    owed = {
        i.id: ({str(key[2]): {str(lender): late}} if i is island else {})
        for i in world.islands.values()
    }
    asked = []

    def borrow(world, island, config, entity, currency, need, out):
        if (island.id, entity, currency) == key:  # ほかの計画経済の島の借りは数えない
            asked.append(need)
        return 0, None

    monkeypatch.setattr(trade_stage.export_plan, "borrow_for_imports", borrow)
    monkeypatch.setattr(trade_stage.swap, "owed", lambda i: owed[i.id])
    for e in trade_stage.export_plan._entities(island, game.config):
        fxmoney.holdings(island).get(e, {}).pop(str(key[2]), None)
    fxmoney.holdings(island).get(trade_stage.ledger.CB, {}).pop(str(key[2]), None)
    for overdue in (0, late):
        monkeypatch.setattr(trade_stage.swap, "rate", lambda *_: 0)
        monkeypatch.setattr(trade_stage.swap, "overdue", lambda *_, v=overdue: v)
        fxmoney.holdings(island).setdefault(key[1], {})[str(key[2])] = [have, have]
        fxmoney.holdings(island).get(trade_stage.ledger.CB, {}).pop(str(key[2]), None)
        asked.clear()
        r._plan_debt_service()
        r._plan_borrow()
        left = fxmoney.holding(island, key[1], key[2])
        if not on:  # 切なら、注文の全部を残すので、返済に回す外貨はない
            assert left == have
            assert asked == [whole - have]
        elif overdue:
            assert left == have - late >= coal
            assert asked == []
        else:
            assert left == have
            assert asked == [min(coal, whole - have)]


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


@pytest.fixture
def importer(game, base):  # noqa: F811
    """石炭を輸入する計画経済の島。review(売れた量, 島の売り手の売れ残り, 行列) が、月の終わりの
    見直し（update_targets）をする。"""
    world = copy.deepcopy(base)
    island = island_of(world, "planned")
    bloc, f, _ = _importing(game, world, island, {"coal": NEED})
    item = traders.goods_of(f)["coal"]
    for view in traders.views(island).values():  # 圏には、いつも買える値段の売りがある
        view["prices"]["coal"] = 1000
        view["supply"] = sorted({*view.get("supply", ()), "coal"})
        view.get("planned_import_references", {}).pop("coal", None)
    found = traders.prospects(island, game.defs, game.config, only="coal")["coal"]
    assert found.import_bloc is not None

    def review(sold, home_left=0, queue=0):
        island.markets = [m for m in island.markets if m.good != "coal"]
        island.markets.append(
            MarketRecord(
                good="coal",
                price=island.economy.prices.get("coal", 1000),
                volume=sold,
                demand=sold + queue,
                supply=sold + home_left,
                unmet=queue,
            )
        )
        island.scratch.setdefault(traders.FOREIGN_SUPPLY, {})["coal"] = (sold, sold)
        traders.state_of(f)["turn"] = {"sold": {"coal": sold}}
        traders.update_targets(island, game.defs, game.config, {}, {}, world.turn)
        return item

    return item, review


def _at_sea(item, amount, m=NEED):
    """狙う量 m、海の上の荷 amount（着くまで 4 か月の実績）。"""
    item.update({"dir": traders.IMPORT, "m": m, "hold": 6 * m, "held": [amount, 0]})
    item.update({"transit": amount, "leads": [5, 5, 5]})


@pytest.mark.parametrize(
    ("on", "sold", "home_left", "kept"),
    [
        pytest.param(True, NEED, 0, True, id="keeps"),
        pytest.param(False, NEED, 0, False, id="off"),
        pytest.param(True, NEED, Q, False, id="home-makers-have-leftovers"),
        pytest.param(True, 0, 0, False, id="nothing-sold"),
    ],
)
def test_the_holding_stays_when_the_cargo_cleared_the_queue(  # noqa: PLR0913
    game,  # noqa: F811
    hold,
    importer,
    on,
    sold,
    home_left,
    kept,
):
    """着いた荷で行列が消えた月も、入なら、輸入の荷が売れていて島の売り手に売れ残りがなければ、
    狙う量と持つ量を保って頼み続ける（ネオン #10262。持つ量が 0 に戻ると、海の上の荷が着き終わるまで
    注文が止まり、行列ができてから頼み直していた）。"""
    item, review = importer
    hold(on)
    _at_sea(item, 4 * NEED)
    review(sold, home_left)
    if kept:
        assert item["m"] == NEED
        assert item["hold"] > 6 * item["m"]  # 着くまで 5 か月 ＋ 在庫の目安
        assert traders.import_want(game.config, item, planned=True) == item["m"]
    else:
        assert item["m"] < NEED
        assert item["hold"] == 0
        assert traders.import_want(game.config, item, planned=True) == 0


def test_orders_do_not_swing_when_the_targets_are_reviewed_each_month(game, hold, importer):  # noqa: F811
    """毎月の見直しを通して 10 年回す: 入なら、荷が届き始めた後は、毎月ほしい量が届き、注文も途切れ
    ない。"""
    item, review = importer
    hold(True)
    lead = 4
    _at_sea(item, 0, m=NEED // 10)
    sea, stored, got, orders = deque([0] * lead), 0, [], []
    for _ in range(120):
        stored += sea.popleft()
        sold = min(stored, NEED)
        stored -= sold
        item["held"], item["transit"] = [stored + sum(sea), 0], sum(sea)
        review(sold, queue=NEED - sold)
        order = traders.import_want(game.config, item, planned=True)
        sea.append(order)
        item["held"], item["transit"] = [stored + sum(sea), 0], sum(sea)
        got.append(sold)
        orders.append(order)
    assert sum(got[-60:]) >= 0.98 * 60 * NEED
    assert min(orders[-60:]) > 0
