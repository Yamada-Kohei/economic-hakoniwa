"""管財人の商社は運ぶ途中の荷が着いてから畳む（FM-83。W-351。2026-12-19）。

切り替え firms.receiver_awaits_cargo（2026-12-22 から既定で入）が入のとき、取り壊しの決まりに
当たった管財人の商社に圏の市場で買って運ぶ途中の荷があれば、着くまで（待ち始めてから
firms.sale_turns まで）取り壊さず、新しい仕入れを止めて手元と着いた荷を売る。荷が 0 になった月に
取り壊し、残りの在庫は国が市場の値段で引き取る（回3 の E25）。待っている商社は、商社の開き直し
（FX-47）の数えでは動いている商社に入れない。公開の世界の島 2 では、取り壊した商社の運ぶ途中の
衣料ほか 24 便が代金なしで国の倉庫に入った。
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from hakoniwa_core import stock, trade
from hakoniwa_core.economy import arrears, in_receivership, is_stopped, receivership
from hakoniwa_core.log import format_log
from hakoniwa_core.modules import failures
from hakoniwa_core.modules.firms import EntryExit, nationalize
from hakoniwa_core.state import OWNER_PRIVATE, OWNER_STATE
from hakoniwa_core.trade import offtake, setup, traders, traders_of
from hakoniwa_core.units import money_of
from tests.core.test_finance import context, run
from tests.core.test_finance import game as game  # noqa: F401  （試験の部品を使い回す）
from tests.core.test_finance import warmed as warmed  # noqa: F401
from tests.core.test_receivership import _setup

GOOD = "clothing"  # 島 2 で国の倉庫に入った財（腐らない）
CARGO = 30_000  # 運ぶ途中の荷 30 トン（1000 分の 1 単位）


@pytest.fixture
def awaits(game, monkeypatch):  # noqa: F811
    """運ぶ途中の荷を待つ決まりを入にする（試験が済めば元に戻る）。"""
    monkeypatch.setitem(game.config.raw["firms"], "receiver_awaits_cargo", True)
    return game.config


@pytest.fixture
def sold(monkeypatch):
    """取り壊すときに国が市場の値段で引き取った在庫（回3 の E25）を、財ごとの量で書き留める。"""
    seen: list[dict[str, int]] = []
    real = arrears.sell_stock_to_state

    def spy(island, entity, held):
        seen.append({good: stock.total(held, good) for good in held})
        return real(island, entity, held)

    monkeypatch.setattr(arrears, "sell_stock_to_state", spy)
    return seen


def _seized_trader(game, world, island):  # noqa: F811
    """島でただ 1 つの民営の商社を倒産させ、管財人のもとで動かす（FM-59。島 2 と同じ形）。"""
    (f,) = traders_of(island, game.config)
    assert f.owner == OWNER_PRIVATE
    failures.bankrupt(island, context(game, world, "failures"), f)
    assert in_receivership(f) and not is_stopped(f)
    assert traders_of(island, game.config) == [f]  # 管財人が動かしている間は動いている商社
    return f


def _at_sea(island, f, qty=CARGO):
    """商社が圏の市場で買い、まだ船の上にある輸入の荷（代金は約定のときに払い済みで、在庫にも数えて
    ある。modules/trade の圏の市場の清算）。"""
    item = traders.entry(f, GOOD)
    item["dir"] = traders.IMPORT
    item["m"] = qty // 2
    item["hold"] = qty
    item["held"] = [qty, money_of(island.economy.prices.get(GOOD, 1), qty)]
    item["transit"] = qty
    return item


def _due(game, f):  # noqa: F811
    """次の参入と撤退の段で、撤退の決まり（動かないターンが続く）に当たるようにする。"""
    f.operating_rate = 0
    f.economy["idle_turns"] = game.config.get("firms.exit_idle_turns") - 1


def _arrive(f, item, turn, qty=CARGO):
    """船が着いて、荷が商社の手元に入った（荷下ろし。modules/trade の _deliver）。"""
    stock.put_batches(f.stock, GOOD, [[turn, qty]])
    item["transit"] = 0


def _kinds(island, kind):
    return sum(e.kind == kind for e in island.log)


def test_switch_is_on_by_default(game):  # noqa: F811
    assert game.config.get("firms.receiver_awaits_cargo") is True


def test_trader_waits_for_its_cargo_and_is_demolished_when_it_arrives(game, warmed, awaits, sold):  # noqa: F811
    """運ぶ途中の荷があるうちは取り壊さず、新しい仕入れを止めて待つ。荷が着いた月に取り壊し、着いた
    荷は国が市場の値段で引き取る（代金は貸し手への払いに回る）。"""
    world, island = _setup(game, warmed)
    f = _seized_trader(game, world, island)
    item = _at_sea(island, f)
    _due(game, f)
    ctx = context(game, world, "entry_exit")
    EntryExit()._foreclosures(island, ctx)
    assert f in island.facilities and sold == []
    assert f.economy["foreclosed"][traders.AWAIT_CARGO] == ctx.turn
    assert traders.awaiting_cargo(f)
    # 新しい仕入れを止める（狙う量と持つ量を 0 に。運ぶ途中の荷は持ったまま）
    assert item["m"] == 0 and item["x"] == 0 and item["hold"] == 0
    assert item["transit"] == CARGO and item["dir"] == traders.IMPORT
    assert traders.import_want(game.config, item) == 0
    assert traders.import_want(game.config, item, True) == 0
    assert _kinds(island, "receivership_awaiting_cargo") == 1
    assert island.stats["firms.receiver_awaiting_cargo"] == 1
    # 着くまでは次のターンも待つ（取り壊しの決まりは見直さず、知らせも重ねない）
    EntryExit()._foreclosures(island, replace(ctx, turn=ctx.turn + 1))
    assert f in island.facilities and sold == []
    assert _kinds(island, "receivership_awaiting_cargo") == 1
    # 着いた月に取り壊し、着いた荷は国が引き取って国の倉庫から市場に出す
    _arrive(f, item, ctx.turn + 1)
    before = stock.total(island.warehouse, GOOD)
    EntryExit()._foreclosures(island, replace(ctx, turn=ctx.turn + 2))
    assert f not in island.facilities
    assert sold == [{GOOD: CARGO}]
    assert stock.total(island.warehouse, GOOD) - before == CARGO
    assert _kinds(island, "foreclosure_demolished") == 1


def test_switch_off_demolishes_with_the_cargo_still_at_sea(
    game,  # noqa: F811
    warmed,  # noqa: F811
    sold,
    monkeypatch,
):
    """切のときは前のまま: 運ぶ途中の荷があっても取り壊し、国が引き取るのは手元の在庫だけ。"""
    monkeypatch.setitem(game.config.get("firms"), "receiver_awaits_cargo", False)
    world, island = _setup(game, warmed)
    f = _seized_trader(game, world, island)
    _at_sea(island, f)
    _due(game, f)
    EntryExit()._foreclosures(island, context(game, world, "entry_exit"))
    assert f not in island.facilities
    assert sold == [{}]  # 運ぶ途中の荷は数えない
    assert traders.AWAIT_CARGO not in f.economy.get("foreclosed", {})
    assert _kinds(island, "receivership_awaiting_cargo") == 0


def test_trader_without_cargo_at_sea_is_demolished_at_once(game, warmed, awaits, sold):  # noqa: F811
    """運ぶ途中の荷がなければ待たない（入でも前と同じ月に取り壊す）。"""
    world, island = _setup(game, warmed)
    f = _seized_trader(game, world, island)
    _due(game, f)
    EntryExit()._foreclosures(island, context(game, world, "entry_exit"))
    assert f not in island.facilities
    assert _kinds(island, "receivership_awaiting_cargo") == 0


def test_the_wait_ends_after_sale_turns(game, warmed, awaits, sold):  # noqa: F811
    """港の混みなどで着かなくても、待ち始めてから firms.sale_turns たてば取り壊す。"""
    world, island = _setup(game, warmed)
    f = _seized_trader(game, world, island)
    _at_sea(island, f)
    _due(game, f)
    ctx = context(game, world, "entry_exit")
    EntryExit()._foreclosures(island, ctx)
    limit = game.config.get("firms.sale_turns")
    EntryExit()._foreclosures(island, replace(ctx, turn=ctx.turn + limit - 1))
    assert f in island.facilities
    EntryExit()._foreclosures(island, replace(ctx, turn=ctx.turn + limit))
    assert f not in island.facilities


def test_an_awaiting_trader_only_sells(game, warmed, awaits):  # noqa: F811
    """待っている商社は、手元と着いた荷を島の市場で売るが、輸出のための買いはしない。狙う量は見直さず
    0 のまま（足りない分を分ける輸入の商社にも数えない）。"""
    world, island = _setup(game, warmed)
    f = _seized_trader(game, world, island)
    item = _at_sea(island, f)
    stock.put_batches(f.stock, GOOD, [[world.turn, 5_000]])  # 先に着いていた荷
    item["held"][0] += 5_000
    export = traders.entry(f, "coal")
    export["dir"] = traders.EXPORT
    export["x"] = 5_000
    export[traders.UNCAPPED_X] = 8_000
    export[traders.PLAN_X] = 3_000  # 輸出の計画の分（PL-62。体制が替わった島のとき）も外す
    _due(game, f)
    ctx = context(game, world, "entry_exit")
    EntryExit()._foreclosures(island, ctx)
    assert traders.awaiting_cargo(f)
    assert export["x"] == 0 and export[traders.UNCAPPED_X] == 0
    assert traders.PLAN_X not in export
    orders = traders.home_orders(island, game.defs, game.config, ctx.turn)
    orders = [o for o in orders if o.facility is f]
    assert any(o.good == GOOD and o.side == "sell" for o in orders)
    assert all(o.side == "sell" for o in orders)
    traders.update_targets(island, game.defs, game.config, {}, {}, ctx.turn)
    assert item["m"] == 0 and export["x"] == 0


def test_a_trader_awaiting_its_cargo_lets_a_new_trader_open(game, warmed, awaits, monkeypatch):  # noqa: F811
    """管財人が動かしている商社は動いている商社に数えるが、荷を待って畳む商社は数えず、島の商社の
    開き直し（FX-47）の待ちが始まる（仕入れない商社のために輸入の戻りを遅らせない）。"""
    world, island = _setup(game, warmed)
    f = _seized_trader(game, world, island)
    # 民間の 2 つ目の商社の参入（扱った重さの合図）でこの試験の道筋が変わらないように
    monkeypatch.setattr(setup, "owners_can_fund", lambda island, defs, config: False)
    turn = world.turn + 1
    assert setup.entry(island, game.defs, game.config, False, turn) is None
    assert "trader_gone" not in trade.island_state(island)
    _at_sea(island, f)
    _due(game, f)
    EntryExit()._foreclosures(island, context(game, world, "entry_exit"))
    assert traders.awaiting_cargo(f)
    assert setup.entry(island, game.defs, game.config, False, turn) is None
    assert trade.island_state(island)["trader_gone"] == turn


def test_a_sale_during_the_wait_ends_it(game, warmed, awaits):  # noqa: F811
    """待っている間も売りに出したままで、売れて差し押さえが終われば、待つ印は記録ごと消える。"""
    world, island = _setup(game, warmed)
    f = _seized_trader(game, world, island)
    _at_sea(island, f)
    _due(game, f)
    EntryExit()._foreclosures(island, context(game, world, "entry_exit"))
    assert traders.awaiting_cargo(f)
    failures.close_foreclosure(island, f)
    assert not traders.awaiting_cargo(f)


def test_the_notice_reads_in_words(game):  # noqa: F811
    text = format_log(
        game.defs, "receivership_awaiting_cargo", {"facility": "trading", "x": 3, "y": 4}
    )
    assert "{" not in text and "(3, 4)" in text and "運ぶ途中の荷" in text


def _sail(game, world, island, f, arrive, qty=CARGO):  # noqa: F811
    """商社 f が圏の市場で買い、外国の船で運んでいる荷（arrive のターンの貿易の段で下ろす）。
    運ぶ途中の荷の突き合わせ（積んだ量 − 下ろした量）にも足す。"""
    state = trade.world_state(world)
    other = next(i for i in world.islands if i != island.id)
    state["shipments"].append(
        {
            "id": trade.next_id(state, "shipment"),
            "kind": "bloc",
            "ref": 0,
            "from": other,
            "to": island.id,
            "facility": f.id,
            "good": GOOD,
            "batches": [[world.turn, qty]],
            "load": trade.weight(game.defs, GOOD, qty),
            "loaded": world.turn,
            "arrive": arrive,
            "ship": False,
            "oneway": 1,
            "foreign": True,
        }
    )
    cargo = state.setdefault("cargo", {"loaded": {}, "unloaded": {}})
    cargo["loaded"][GOOD] = cargo["loaded"].get(GOOD, 0) + qty
    return _at_sea(island, f, qty)


@pytest.mark.parametrize("on", [False, True])
def test_cargo_landing_after_the_trader_closes_goes_to_the_state_only_when_off(
    game,  # noqa: F811
    warmed,  # noqa: F811
    monkeypatch,
    on,
):
    """2 ターン通して回す（帳簿と運ぶ途中の荷の突き合わせは毎ターン確かめる）。清算の期限（FM-78）
    に着いた管財人の商社の荷が、次のターンに着く。切なら商社が先に取り壊されて、荷は代金なしで国の
    倉庫に入る（島 2 の形）。入なら商社が荷を受け取ってから取り壊され、国が市場の値段で引き取る。"""
    monkeypatch.setitem(game.config.raw["firms"]["receiver_limits"], "enabled", True)
    monkeypatch.setitem(game.config.raw["firms"], "receiver_awaits_cargo", on)
    world, island = _setup(game, warmed)
    f = _seized_trader(game, world, island)
    receivership.convert(island, context(game, world, "banking"), f)  # 清算に移す（FM-78）
    f.economy["foreclosed"][receivership.WIND_UP] = world.turn + 1  # 次のターンに取り壊す時
    _sail(game, world, island, f, arrive=world.turn + 2)
    run(game, world, 1)
    assert (f in island.facilities) is on
    assert _kinds(island, "receivership_awaiting_cargo") == int(on)
    run(game, world, 1)
    assert f not in island.facilities
    assert _kinds(island, "cargo_to_warehouse") == int(not on)
    assert _kinds(island, "foreclosure_demolished") == int(on)
    assert not trade.world_state(world)["shipments"] or all(
        s.get("facility") != f.id for s in trade.world_state(world)["shipments"]
    )


@pytest.mark.parametrize("waiting", [False, True])
def test_an_awaiting_trader_ends_its_offtake_contracts_at_once(
    game,  # noqa: F811
    warmed,  # noqa: F811
    awaits,
    monkeypatch,
    waiting,
):
    """荷を待って畳む商社の引き取り契約（W-307）は、解約の予告（trade.contract_cancel_turns）を
    待たずにやめる。新しい仕入れを止めたのに、予告の間に島の作り手から買い続けないように
    （2026-12-20 のネオンの見直し #9508 の 1）。待っていない商社の契約は残る。"""
    monkeypatch.setitem(game.config.raw["trade"]["offtake"], "enabled", True)
    world, island = _setup(game, warmed)
    f = _seized_trader(game, world, island)
    maker = next(
        m for m in island.facilities if m is not f and m.built and "closing" not in m.economy
    )
    offtake.contracts(island).append(
        {
            "id": 1,
            "trader": f.id,
            "maker": maker.id,
            "good": GOOD,
            "qty": 1_000,
            "start": world.turn,
            "recent": [],
            "short": 0,
        }
    )
    if waiting:
        _at_sea(island, f)
        _due(game, f)
        EntryExit()._foreclosures(island, context(game, world, "entry_exit"))
        assert traders.awaiting_cargo(f)
    offtake.propose(island, game.defs, game.config, world.turn + 1)
    assert any(c["trader"] == f.id for c in offtake.contracts(island)) is not waiting


@pytest.mark.parametrize("on", [False, True])
def test_a_trader_nationalized_while_it_waits_in_liquidation_keeps_its_cargo_records(
    game,  # noqa: F811
    warmed,  # noqa: F811
    monkeypatch,
    on,
):
    """清算に移った商社（FM-78。動かさない差し押さえ）が荷を待つ間に国有化されて動き出しても、
    荷の記録（向き・仕入れ値・手元と運ぶ途中の荷）を引き継ぎ、手元の荷を島の市場で売りに出す。
    狙う量は 0 から見直す（2026-12-20 のネオンの見直し #9508 の 2。前は経済の欄を作り直して
    記録が消え、後から着いた荷も向きのないまま売りに出されなかった）。切なら前のまま記録は
    消える。"""
    monkeypatch.setitem(game.config.raw["firms"]["receiver_limits"], "enabled", True)
    monkeypatch.setitem(game.config.raw["firms"], "receiver_awaits_cargo", on)
    world, island = _setup(game, warmed)
    f = _seized_trader(game, world, island)
    receivership.convert(island, context(game, world, "banking"), f)  # 清算に移す（FM-78）
    assert is_stopped(f)
    item = _at_sea(island, f)
    stock.put_batches(f.stock, GOOD, [[world.turn, 5_000]])  # 先に着いていた荷
    item["held"][0] += 5_000
    if on:
        f.economy["foreclosed"][receivership.WIND_UP] = world.turn + 1  # 取り壊す時に着いた
        EntryExit()._foreclosures(island, context(game, world, "entry_exit"))
        assert f in island.facilities and traders.awaiting_cargo(f)
    nationalize(island, {"x": f.x, "y": f.y}, context(game, world, "execute_orders"))
    assert f.owner == OWNER_STATE and not is_stopped(f)
    assert not traders.awaiting_cargo(f)
    if not on:
        assert "trade" not in f.economy  # 前のまま
        return
    item = traders.goods_of(f)[GOOD]
    assert item["dir"] == traders.IMPORT
    assert item["transit"] == CARGO and item["held"][0] == CARGO + 5_000
    assert item["m"] == 0 and item["x"] == 0 and item["hold"] == 0
    orders = traders.home_orders(island, game.defs, game.config, world.turn + 1)
    assert any(o.facility is f and o.good == GOOD and o.side == "sell" for o in orders)


def test_a_running_trader_sells_while_it_waits_and_closes_when_its_cargo_lands(
    game,  # noqa: F811
    warmed,  # noqa: F811
    awaits,
    sold,
    monkeypatch,
):
    """管財人が動かしている商社（FM-59。島 2 と同じ道）を 2 ターン通して回す（帳簿と運ぶ途中の荷の
    突き合わせは毎ターン確かめる）。前のターンの終わりに待ち始めた商社は、待つ間は手元の荷を島の市場で
    売り、圏の市場の新しい買いも輸出のための島の買いもしない。荷が着いた月に取り壊し、手元に残った荷と
    着いた荷は国が市場の値段で引き取る（2026-12-20 のネオンの見直し #9508 の 3）。"""
    # 居抜きの売りで買い手が付くと待つ道を通らないので、この試験では買い手を付けない
    monkeypatch.setattr(EntryExit, "_sell_on_sale", lambda self, island, ctx, slots: 0)
    world, island = _setup(game, warmed)
    f = _seized_trader(game, world, island)
    item = _sail(game, world, island, f, arrive=world.turn + 2)
    stock.put_batches(f.stock, GOOD, [[world.turn, 5_000]])  # 先に着いていた荷
    item["held"][0] += 5_000
    _due(game, f)
    EntryExit()._foreclosures(island, replace(context(game, world, "entry_exit"), turn=world.turn))
    assert traders.awaiting_cargo(f) and f in island.facilities
    seen = []
    real = traders.home_orders

    def spy(island_, defs, config, turn):
        out = real(island_, defs, config, turn)
        if island_ is island:
            seen.append([o for o in out if o.facility is f])
        return out

    monkeypatch.setattr(traders, "home_orders", spy)
    state = trade.world_state(world)

    def boats():
        return {s["id"] for s in state["shipments"] if s.get("facility") == f.id}

    before = boats()
    run(game, world, 1)
    # 待つ間: 手元の荷を売りに出し、買いの注文は出さない。新しい便も積まない
    assert f in island.facilities and traders.awaiting_cargo(f)
    mine = [o for turn_orders in seen for o in turn_orders]
    assert any(o.good == GOOD and o.side == "sell" for o in mine)
    assert all(o.side == "sell" for o in mine)
    assert boats() == before
    assert all(i.get("m", 0) == 0 and i.get("x", 0) == 0 for i in traders.goods_of(f).values())
    assert item["transit"] == CARGO
    # 荷が着いた月に取り壊し、国が市場の値段で引き取る（代金なしで国の倉庫に入る荷はない）
    run(game, world, 1)
    assert f not in island.facilities
    assert _kinds(island, "foreclosure_demolished") == 1
    assert _kinds(island, "cargo_to_warehouse") == 0
    assert sold and sold[-1].get(GOOD, 0) >= CARGO
