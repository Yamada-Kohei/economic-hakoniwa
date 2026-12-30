"""FX-131（台帳 W-466）: 計画経済の国営の商社の扱える重さが、頼みたい輸入の全部に足りないとき、
圏と財の名前の順に使い切らず、燃料と主食の分を先に空ける切り替え（trade.plan_weight_share）。
燃料は主食より先に空け、燃料どうし・主食どうしは見込みの重さの割合で分ける。

圏の市場は圏と財の名前の順に回り、国営の商社は 1 つの扱える重さの残りをその順に使っていた。穀物や
加工食品の注文だけで重さが埋まる月は、後の圏から買う石炭が 1 つも頼めず、発電所が止まった。"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core.modules import trade as trade_stage
from hakoniwa_core.trade import blocs, traders, traders_of
from hakoniwa_core.trade import money as fxmoney
from hakoniwa_core.units import QUANTITY_SCALE, money_of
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


def test_on_by_default(game):  # noqa: F811
    assert game.config.get("trade.plan_weight_share") is True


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


def test_coal_from_a_later_bloc_comes_before_staples(game, base, shares):  # noqa: F811
    goods = {"coal": 10 * Q, "grain": 40 * Q}
    seen = {}
    for on in (False, True):
        shares(on)
        world, order, f = _planned(game, base, goods, later=["coal"])
        seen[on] = _asked(game, world, order, f, goods)
    assert seen[False]["coal"] == 0
    assert seen[True] == {"coal": 10 * Q, "grain": 30 * Q}  # 燃料の分を先に空け、残りを主食に


def test_fuels_share_when_they_alone_do_not_fit(game, base, shares):  # noqa: F811
    """燃料だけで重さが足りないターンは、燃料どうしを見込みの重さの割合で分け、主食は頼めない。"""
    goods = {"coal": 30 * Q, "crude_oil": 30 * Q, "grain": 20 * Q}
    shares(True)
    world, order, f = _planned(game, base, goods, later=["coal"])
    seen = _asked(game, world, order, f, goods)
    assert seen == {"coal": 20 * Q, "crude_oil": 20 * Q, "grain": 0}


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


def _with_money(game, world, order, f, buys, rate=1.0):  # noqa: F811
    """商社の決済通貨を、buys（財 → 量）の代金の rate 倍だけにする。値段は、どの財も同じにする。"""
    island = island_of(world, "planned")
    for bloc in order:
        bloc["prices"].update(dict.fromkeys(buys, 1000))
        bloc["history"].update({good: [1000] for good in buys})
    r = trade_stage._Round(world, _context(game, world))
    cost = 0
    for good, qty in buys.items():
        terms, _ = r._import_terms(island, good, order[0])
        cost += money_of(terms.limit + terms.charter, qty)
    currency = order[0]["currency"]
    entity = traders.purse(island, game.config, f, currency)
    fxmoney.holdings(island)[entity][str(currency)] = [int(cost * rate)] * 2


BOTH_ORDERS = pytest.mark.parametrize("later", [(), ("grain",)])


@BOTH_ORDERS
def test_same_currency_is_shared_by_one_ratio(game, base, shares, later):  # noqa: F811
    """見込みは、今持っている決済通貨で買える量まで。同じ通貨で買う主食の代金の和が、その額を超える
    ときは、どれも同じ割合で縮める。どちらの財が先に回って来ても同じ（ネオン #10347）。"""
    shares(True)
    goods = {"grain": 10 * Q, "meat": 20 * Q}
    for rate in (1.0, 0.75):
        world, order, f = _planned(game, base, goods, later=later)
        _with_money(game, world, order, f, goods, rate)
        rows = trade_stage._Round(world, _context(game, world))._plan_weights()
        seen = {
            good: v for (_, good), v in rows[f.id + island_of(world, "planned").id * 10**6].items()
        }
        assert seen == {good: pytest.approx(qty * rate, abs=2) for good, qty in goods.items()}


def test_fuel_money_comes_before_staples(game, base, shares):  # noqa: F811
    """同じ通貨の外貨が足りないときの見込みは、燃料の代金を先に確保し、残りで主食を縮める。燃料だけで
    足りなければ、主食の見込みは 0 になる（ネオン #10347）。"""
    shares(True)
    goods = {"coal": 10 * Q, "grain": 20 * Q}
    for rate, coal, grain in ((1.0, 10, 20), (0.5, 10, 5), (0.2, 6, 0)):
        world, order, f = _planned(game, base, goods, later=["coal"])
        _with_money(game, world, order, f, goods, rate)
        rows = trade_stage._Round(world, _context(game, world))._plan_weights()
        seen = {
            good: v for (_, good), v in rows[f.id + island_of(world, "planned").id * 10**6].items()
        }
        want = {"coal": coal * Q, "grain": grain * Q}
        assert seen == {good: pytest.approx(v, abs=2) for good, v in want.items()}


def test_staples_without_money_leave_the_weight_to_others(game, base, shares):  # noqa: F811
    """燃料の代金を取ると外貨が残らない主食の見込みは 0 で、別の通貨で買える主食の重さを取らない。
    見込みの無い財（初めて売りに出た財）のように、頼む量で量らない（ネオン #10349）。"""
    shares(True)
    goods = {"coal": 20 * Q, "grain": 40 * Q, "meat": 40 * Q}
    world, order, f = _planned(game, base, goods, later=["meat"])
    island, [first, second] = island_of(world, "planned"), order
    third = copy.deepcopy(second)
    third["id"] += 1
    blocs.blocs(world).append(third)
    views = island.ext["trade"]["blocs"]
    views[str(third["id"])] = copy.deepcopy(views[str(second["id"])])
    traders.entry(f, "coal")["bm"] = third["id"]
    second["currency"] = next(i for i in world.islands if i not in (island.id, first["currency"]))
    entity = traders.purse(island, game.config, f, second["currency"])
    fxmoney.holdings(island)[entity][str(second["currency"])] = [10**12, 10**12]
    # 初めの圏の通貨は、石炭 12 トン分だけ（穀物と同じ通貨）
    _with_money(game, world, [first, third, second], f, {"coal": 20 * Q}, 0.6)
    order = [first, second, third]
    for bloc in order:
        bloc["prices"].update(dict.fromkeys(goods, 1000))
        bloc["history"].update({good: [1000] for good in goods})
    seen = _asked(game, world, order, f, goods)
    want = {"coal": 12 * Q, "grain": 0, "meat": 28 * Q}
    assert seen == {good: pytest.approx(v, abs=20) for good, v in want.items()}


@BOTH_ORDERS
def test_money_and_weight_short_together(game, base, shares, later):  # noqa: F811
    """重さも外貨も半分しか無いターンも、先に回って来た財が使い切らない（ネオン #10347）。"""
    shares(True)
    goods = {"grain": 40 * Q, "meat": 40 * Q}
    world, order, f = _planned(game, base, goods, later=later)
    _with_money(game, world, order, f, goods, 0.5)
    seen = _asked(game, world, order, f, goods)
    assert seen == {good: pytest.approx(20 * Q, abs=20) for good in goods}


@BOTH_ORDERS
def test_money_is_not_kept_for_what_the_trader_cannot_carry(game, base, shares, later):  # noqa: F811
    """扱える重さ（40 トン）より多く頼む財の見込みは、運べる分まで。運べない分の代金のために、ほかの
    財の見込みを縮めない（ネオン #10347）。"""
    shares(True)
    goods = {"grain": 100 * Q, "meat": 20 * Q}
    world, order, f = _planned(game, base, goods, later=later)
    _with_money(game, world, order, f, {"grain": 40 * Q, "meat": 20 * Q})
    seen = _asked(game, world, order, f, goods)
    assert seen == {
        "grain": pytest.approx(40 * Q * 40 // 60, abs=2),
        "meat": pytest.approx(40 * Q * 20 // 60, abs=2),
    }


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
