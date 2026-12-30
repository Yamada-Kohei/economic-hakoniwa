"""FX-131（台帳 W-466）: 計画経済の国営の商社の扱える重さが、頼みたい輸入の全部に足りないとき、
圏と財の名前の順に使い切らず、燃料と主食の分を先に空け、その中は見込みの重さの割合で分ける切り替え
（trade.plan_weight_share）。

圏の市場は圏と財の名前の順に回り、国営の商社は 1 つの扱える重さの残りをその順に使っていた。穀物や
加工食品の注文だけで重さが埋まる月は、後の圏から買う石炭が 1 つも頼めず、発電所が止まった。"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core.modules import trade as trade_stage
from hakoniwa_core.trade import blocs, traders, traders_of
from hakoniwa_core.trade import money as fxmoney
from hakoniwa_core.units import QUANTITY_SCALE
from tests.core.test_plan_fx_priority import _importing, island_of
from tests.core.test_plan_fx_priority import base as base  # noqa: F401
from tests.core.test_plan_fx_priority import game as game  # noqa: F401
from tests.core.test_trade import _context

Q = QUANTITY_SCALE  # 穀物・肉・石炭は 1 単位が 1 トン。商社 1 社の扱える重さは 40 トン


@pytest.fixture
def shares(game, monkeypatch):  # noqa: F811
    """trade.plan_weight_share を替える。"""

    def change(on: bool) -> None:
        monkeypatch.setitem(game.config.get("trade"), "plan_weight_share", on)

    return change


def _planned(game, base, goods, later=()):  # noqa: F811
    """計画経済の島の商社が goods（財 → 量）を輸入しようとしている世界。later の財は、番号が後の
    圏から買う。決済通貨はたくさん持たせる。"""
    world = copy.deepcopy(base)
    island = island_of(world, "planned")
    bloc, f, key = _importing(game, world, island, goods)
    second = copy.deepcopy(bloc)
    second["id"] = max(b["id"] for b in blocs.blocs(world)) + 1
    blocs.blocs(world).append(second)
    views = island.ext["trade"]["blocs"]
    views[str(second["id"])] = copy.deepcopy(views[str(bloc["id"])])
    for good in later:
        traders.entry(f, good)["bm"] = second["id"]
    holding = {str(bloc["currency"]): [10**12, 10**12]}
    fxmoney.holdings(island).setdefault(key[1], {}).update(holding)
    return world, [bloc, second], f


def _asked(game, world, order, f, goods):  # noqa: F811
    """圏と財の名前の順に注文を出し、どれも買えた（重さが戻らない）とみたときの、注文の量。"""
    r = trade_stage._Round(world, _context(game, world))
    r.weight_queue = r._plan_weights()
    budgets, money = {}, {}
    out = {}
    for bloc in order:
        members = [m for m in bloc["members"] if m in r.islands]
        for good in sorted(goods):
            r._take_weights((bloc["id"], good))  # _blocs と同じく、回って来た財の分は空けない
            buys, _, bids, _ = r._bloc_orders(bloc, members, good, budgets, money)
            qty = sum(o.quantity for o, b in zip(buys, bids, strict=True) if b.facility is f)
            out[good] = out.get(good, 0) + qty
    return out


def test_off_by_default(game):  # noqa: F811
    assert game.config.get("trade.plan_weight_share") is False


def test_short_weight_is_shared_by_the_weight_asked(game, base, shares):  # noqa: F811
    goods = {"grain": 40 * Q, "meat": 20 * Q}
    seen = {}
    for on in (False, True):
        shares(on)
        world, order, f = _planned(game, base, goods)
        seen[on] = _asked(game, world, order, f, goods)
    assert seen[False] == {"grain": 40 * Q, "meat": 0}  # 前は、名前の順で先の穀物が使い切った
    # 40 トンを 40 : 20 で分ける
    assert seen[True] == {"grain": 40 * Q * 40 // 60, "meat": 40 * Q - 40 * Q * 40 // 60}


def test_coal_from_a_later_bloc_gets_its_share(game, base, shares):  # noqa: F811
    goods = {"coal": 10 * Q, "grain": 40 * Q}
    seen = {}
    for on in (False, True):
        shares(on)
        world, order, f = _planned(game, base, goods, later=["coal"])
        seen[on] = _asked(game, world, order, f, goods)
    assert seen[False]["coal"] == 0
    assert seen[True] == {"coal": 8 * Q, "grain": 32 * Q}  # 40 トンを 10 : 40 で分ける


def test_fuel_and_staples_come_first(game, base, shares):  # noqa: F811
    """名前の順で先に来るほかの財（原料の綿花と鉄鉱石）は、後から来る燃料と主食の分を空けた残りを、
    今までどおり回って来た順に使う。"""
    goods = {"cotton": 30 * Q, "grain": 20 * Q, "iron_ore": 10 * Q}
    seen = {}
    for on in (False, True):
        shares(on)
        world, order, f = _planned(game, base, goods)
        seen[on] = _asked(game, world, order, f, goods)
    assert seen[False] == {"cotton": 30 * Q, "grain": 10 * Q, "iron_ore": 0}
    assert seen[True] == {"cotton": 20 * Q, "grain": 20 * Q, "iron_ore": 0}


def test_enough_weight_changes_nothing(game, base, shares):  # noqa: F811
    goods = {"coal": 10 * Q, "grain": 15 * Q, "meat": 15 * Q}
    for on in (False, True):
        shares(on)
        world, order, f = _planned(game, base, goods, later=["coal"])
        assert _asked(game, world, order, f, goods) == goods


def test_order_of_the_boards_does_not_matter(game, base, shares):  # noqa: F811
    """圏で売りに出ている分より多く頼む財も、自分の分は売りに出ている分で量る。どちらの財が先に
    回って来ても、分け方は同じ（ネオンの見直し #10341）。"""
    shares(True)
    goods = {"grain": 40 * Q, "meat": 30 * Q}
    for later in ([], ["grain"]):
        world, order, f = _planned(game, base, goods, later=later)
        for bloc in order:
            bloc["supply"]["grain"] = 20 * Q
        seen = _asked(game, world, order, f, goods)
        assert seen == {"grain": 16 * Q, "meat": 24 * Q}  # 40 トンを 20 : 30 で分ける


def test_goods_that_cannot_come_are_not_waited_for(game, base, shares):  # noqa: F811
    """前のターンに売りに出ていない財・封鎖された財には重さを空けない。前のターンの約定が 0 でも、
    重さやお金が足りずに頼めなかった財でも、売りに出ていて今のお金で買えるなら空ける。"""
    shares(True)
    goods = {"grain": 40 * Q, "meat": 20 * Q}
    for change, expected in (
        (lambda bloc, item, turn: bloc["supply"].update(meat=0), 0),
        (lambda bloc, item, turn: item.update(why=trade_stage.WHY_BLOCKADE), 0),
        (lambda bloc, item, turn: bloc["volume"].update(meat=0), 20),
        (lambda bloc, item, turn: item.update(why=trade_stage.WHY_CAPACITY, mt=[turn, 0]), 20),
        (lambda bloc, item, turn: item.update(why=trade_stage.WHY_MONEY, mt=[turn, 0]), 20),
    ):
        world, [bloc, _], f = _planned(game, base, goods)
        ctx = _context(game, world)
        change(bloc, traders.entry(f, "meat"), ctx.turn - 1)
        slot = f.id + island_of(world, "planned").id * 10**6
        row = trade_stage._Round(world, ctx)._plan_weights()[slot]
        assert row.get((bloc["id"], "meat"), 0) == expected * Q, expected


def test_only_what_the_currency_can_buy(game, base, shares):  # noqa: F811
    """見込みは、今持っている決済通貨で買える量まで。板寄せの来る順に、同じお金を使う。"""
    shares(True)
    goods = {"grain": 10 * Q, "meat": 20 * Q}
    world, [bloc, _], f = _planned(game, base, goods)
    island = island_of(world, "planned")
    r = trade_stage._Round(world, _context(game, world))
    cost = {}
    for good, qty in (("grain", 10 * Q), ("meat", 5 * Q)):
        terms, _ = r._import_terms(island, good, bloc)
        cost[good] = -(-(terms.limit + terms.charter) * qty // Q)
    entity = traders.purse(island, game.config, f, bloc["currency"])
    for have, meat in ((sum(cost.values()), 5), (cost["grain"], 0)):
        fxmoney.holdings(island)[entity][str(bloc["currency"])] = [have, have]
        row = r._plan_weights()[f.id + island.id * 10**6]
        assert row[bloc["id"], "grain"] == 10 * Q
        assert row.get((bloc["id"], "meat"), 0) == pytest.approx(meat * Q, abs=2)


def test_weights_are_planned_after_borrowing(game, base, monkeypatch):  # noqa: F811
    """融通で借りた外貨（FX-86）も、その月の見込みに入る。"""
    calls = []
    stage = trade_stage._Round
    monkeypatch.setattr(stage, "_plan_borrow", lambda self: calls.append("borrow"))
    monkeypatch.setattr(stage, "_plan_weights", lambda self: calls.append("weights") or {})
    world, _, _ = _planned(game, base, {"grain": 10 * Q})
    stage(world, _context(game, world))._blocs()
    assert calls == ["borrow", "weights"]


def test_only_state_traders_of_planned_economies(game, base, shares):  # noqa: F811
    """市場経済・混合経済の商社の重さは、圏の市場の前に儲けの順に割り振る（FX-67）ので、変えない。"""
    shares(True)
    world, _, f = _planned(game, base, {"grain": 40 * Q})
    r = trade_stage._Round(world, _context(game, world))
    planned = {
        t.id + i * 10**6
        for i, island in world.islands.items()
        if traders.is_planned(island)
        for t in traders_of(island, game.config)
    }
    assert set(r._plan_weights()) <= planned


def test_other_goods_are_not_waited_for(game, base, shares):  # noqa: F811
    """重さを空けるのは燃料と主食の輸入の分だけ。後から来る原料や消費財の輸入と、輸出の荷のためには
    空けない（どれも今までどおり、回って来た順に残りを使う）。"""
    shares(True)
    goods = {"cotton": 30 * Q, "grain": 20 * Q, "iron_ore": 10 * Q}
    world, [bloc, _], f = _planned(game, base, goods)
    f.stock["wood"] = [[world.turn, 20 * Q]]
    traders.entry(f, "wood").update({"dir": traders.EXPORT, "bx": bloc["id"], "x": 20 * Q})
    slot = f.id + island_of(world, "planned").id * 10**6
    row = trade_stage._Round(world, _context(game, world))._plan_weights()[slot]
    assert row == {(bloc["id"], "grain"): 20 * Q}
