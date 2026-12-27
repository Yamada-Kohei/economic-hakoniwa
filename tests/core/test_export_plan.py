"""計画経済の輸出の計画（タブ 10 PL-62・タブ 9 FX-77）。

国営の商社は輸出で得た外貨だけで輸入するのに、輸出は売れ残りだけだったので、石炭も機械も作れない
島は燃料と設備の資材を買えず、発電所が止まっていた（調べ: 共有フォルダの plan-power-20261112）。
国が要る外貨を見積もり、それを稼ぐ輸出を生産目標に足す。
"""

from __future__ import annotations

import copy
from dataclasses import replace

import pytest

from hakoniwa_core import stock
from hakoniwa_core.economy import entity_of, export_plan
from hakoniwa_core.economy import plan as planning
from hakoniwa_core.modules import trade as trade_stage
from hakoniwa_core.orders import check_order
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.trade import blocs, traders_of
from hakoniwa_core.trade import money as fxmoney
from hakoniwa_core.trade import traders as trade_traders
from hakoniwa_core.turn.relief import Relief
from hakoniwa_core.units import BASIS, QUANTITY_SCALE, money_of
from tests.core.test_finance import context
from tests.core.test_trade import _context, run

BASE_TURNS = 30


@pytest.fixture(scope="module")
def game():
    from hakoniwa_core.game import load_game

    game = load_game()
    # この試験は、30 ターン後の世界に輸出できる余りのある財があることを前提にする。国の穀物の
    # 備蓄の切り替え（W-328）は備蓄の入れ替えの売り買いだけを変え、輸出の計画とは関係ないが、
    # 世界の道すじが変わって余りのある財が見つからなくなるので、前の動きに固定する
    spec = game.config.get("food_reserve")
    spec["renew_at_market"] = False
    spec["refill_not_demand"] = False
    # 共同出資（FM-77）も輸出の計画とは関係ないが、世界の道すじが変わって圏の外から石炭を輸入する
    # 計画経済の島が見つからなくなるので、前の動きに固定する
    game.config.get("firms.pool_equity")["enabled"] = False
    return game


@pytest.fixture(scope="module")
def base(game):
    """標準の計画で BASE_TURNS ターン回した6島（市場・混合・計画経済が2つずつ）。試験ごとに写す。"""
    world = generate_world(1, 6, game.config, game.defs)
    run(game, world, BASE_TURNS)
    return world


def planned_islands(world):
    return [i for i in world.islands.values() if i.regime["economy"] == "planned"]


def room_of(island, game, good):
    """国内の分を除いた余り（export_plan._choose と同じ: 全力の産出、前のターンに目標に届かなかった
    財は作れた量まで）。"""
    config = game.config
    domestic = planning.domestic_goal(island, config, good) or 0
    room = planning.capacities(island, game.defs, config).get(good, 0) - domestic
    made = island.stats.get(f"production.{good}")
    if planning.state_of(island).get("achieved", {}).get(good, 1.0) < 1 and made is not None:
        room = min(room, round(made * QUANTITY_SCALE) - domestic)
    return room


def stale_cargo(island, config, good):
    """商社が圏で売れ残った輸出の荷を持っている（売れずに数えたターンがある）。長く売れ残った荷は
    島の市場に戻して売り、そのターンは買い足さない（traders.home_orders）ので、輸出の計画の買いを
    見る試験には使えない。"""
    return any(
        stock.total(f.stock, good) > 0 and trade_traders.goods_of(f).get(good, {}).get("age", 0) > 0
        for f in traders_of(island, config)
    )


def exportable(world, game, goods=("wood", "grain", "fish", "stone", "iron_ore")):
    """余りがあり、外貨の圏へ輸出でき、行列がなく輸入もしておらず、売れ残った輸出の荷もない
    (計画経済の島, 財)。"""
    config = game.config
    for island in planned_islands(world):
        found = trade_traders.prospects(island, game.defs, config)
        for g in goods:
            p = found.get(g)
            if (
                p is not None
                and p.export_bloc is not None
                and p.export_currency != island.id
                and room_of(island, game, g) > 0
                and not planning.state_of(island).get("queues", {}).get(g)
                and g not in trade_traders.imported(island, config)
                and not stale_cargo(island, config, g)
            ):
                return island, g
    raise AssertionError("輸出できる余りのある財がない")


def no_seen():
    return {"imported": {}, "exported": {}, "returned": {}, "proceeds": {}}


def test_goal_adds_the_export_plan_and_stands_alone_without_demand(game, base):
    """生産目標 ＝ 国内の分 ＋ 輸出の計画の量。需要の履歴のない財も輸出の計画の量だけで目標を立てる
    （国内の需要が 0 で止まっていた鉱山も、輸出の計画で動き出す）。"""
    world = copy.deepcopy(base)
    island = planned_islands(world)[0]
    config = game.config
    state = planning.state_of(island)
    good = next(iter(state["demand"]))
    domestic = planning.domestic_goal(island, config, good)
    export_plan.state_of(island)["plan"] = {good: 5000, "iron_ore": 7000}
    state["demand"].pop("iron_ore", None)
    assert planning.goal_of(island, config, good) == domestic + 5000
    assert planning.goal_of(island, config, "iron_ore") == 7000
    export_plan.state_of(island)["plan"] = {}
    assert planning.goal_of(island, config, "iron_ore") is None


def test_plan_and_unsold_exports_are_separate_orders_and_first_imports_keep_weight(game, base):
    """商社は計画の分と売れ残りの分を別の注文で出し、計画の分に印を付ける。扱える重さは 1 段の財の
    輸入の見込みを先に取り置く（FX-77）。"""
    world = copy.deepcopy(base)
    island = planned_islands(world)[0]
    found = trade_traders.prospects(island, game.defs, game.config)
    good = next(g for g, p in found.items() if p.export_bloc is not None and g == "wood")
    [f, *_] = traders_of(island, game.config)
    trade_traders.goods_of(f).clear()
    item = trade_traders.entry(f, good)
    item.update({"dir": trade_traders.EXPORT, "x": 3000, trade_traders.PLAN_X: 4000})
    orders = [
        o
        for o in trade_traders.home_orders(island, game.defs, game.config, world.turn)
        if o.facility is f and o.good == good
    ]
    assert sorted((o.qty, o.plan) for o in orders) == [(3000, False), (4000, True)]
    # 石炭を扱える重さいっぱいに輸入するつもりなら、輸出の荷を買う重さは残らない
    coal = trade_traders.entry(f, "coal")
    cap = game.config.get("trade.trader_capacity") * QUANTITY_SCALE
    coal.update({"dir": trade_traders.IMPORT, "m": cap * QUANTITY_SCALE})
    orders = [
        o
        for o in trade_traders.home_orders(island, game.defs, game.config, world.turn)
        if o.facility is f and o.good == good
    ]
    assert orders == []
    # 外貨の圏の石炭は、商社の持つ外貨で買える量の重さだけ取り置く（外貨がなければ取り置かない。
    # 買えない石炭のために、外貨を稼ぐ輸出の荷を締め出さない）
    view = next(
        (
            (int(b), v)
            for b, v in trade_traders.views(island).items()
            if v["currency"] != island.id and v["prices"].get("coal", 0) > 0
        ),
        None,
    )
    if view is not None:
        coal["bm"] = view[0]
        fxmoney.holdings(island).get(entity_of(game.config, f), {}).pop(
            str(view[1]["currency"]), None
        )
        assert trade_traders.first_import_weight(island, game.defs, game.config, f) == 0
        orders = [
            o
            for o in trade_traders.home_orders(island, game.defs, game.config, world.turn)
            if o.facility is f and o.good == good
        ]
        assert (4000, True) in [(o.qty, o.plan) for o in orders]


def test_export_plan_buys_are_not_counted_as_domestic_demand(game, base):
    """輸出の計画の分の買いは、約定しなかった分も含めて注文の量で生産目標の需要の履歴から除く（除か
    ないと輸出の買いが次のターンの需要に入り、目標が毎ターン膨らむ）。"""
    from hakoniwa_core.modules.market import UNFUNDED

    world = copy.deepcopy(base)
    island, good = exportable(world, game)
    qty = min(20 * QUANTITY_SCALE, room_of(island, game, good))
    export_plan.state_of(island)["named"] = {good: qty}
    # 計画を今決めて（作れる量はターンごとに揺れるので、余りのある今の世界で）、次のターンに買う
    export_plan.update(world, island, game.defs, game.config, world.turn, no_seen(), {}, {}, {})
    assert export_plan.plans(island).get(good) == qty
    run(game, world, 1)
    ordered = island.scratch.get(planning.EXPORT_ORDERED, {}).get(good, 0)
    assert ordered > 0, "輸出の計画の分の注文が出ていない"
    record = next(m for m in island.markets if m.good == good)
    history = planning.state_of(island)["demand"][good]
    unfunded = island.scratch.get(UNFUNDED, {}).get(good, 0)
    assert history[-1] == max(0, record.demand - ordered) + unfunded


def test_earn_is_need_plus_reserve_gap_minus_unsold(game, base):
    """要る外貨は 1 段の財の輸入できた量と行列を圏の値段で数え、稼ぐ額 ＝ 要る外貨 ＋（蓄えの目標 −
    持つ外貨）÷ draw_turns − 売れ残りの稼ぎの平均（本人の B）。"""
    world = copy.deepcopy(base)
    config = game.config
    island, view = next(
        (i, v)
        for i in planned_islands(world)
        for v in trade_traders.views(i).values()
        if v["currency"] != i.id
    )
    # 前のターンに、外貨の圏に石炭の売りがあったことにする（30 ターン後の世界に売りがあるかは
    # 道すじで変わる）
    view["prices"]["coal"] = 500
    view["supply"] = sorted({*view["supply"], "coal"})
    view.get(blocs.PLANNED_IMPORT_REFERENCES, {}).pop("coal", None)
    p = trade_traders.prospects(island, game.defs, config)["coal"]
    assert p.import_bloc is not None and p.import_currency == view["currency"]
    c = str(p.import_currency)
    state = export_plan.state_of(island)
    # 量は直近のターンの平均なので、ほかの財の履歴が 1 ターン進む分の動きを除く（履歴を空にする）
    state.setdefault("wants", {}).clear()
    export_plan.update(world, island, game.defs, config, world.turn, no_seen(), {}, {}, {})
    before = state["need"].get(c, 0)
    seen = no_seen()
    seen["imported"]["coal"] = 10 * QUANTITY_SCALE
    state["unsold"] = {c: [300, 600]}
    export_plan.update(world, island, game.defs, config, world.turn, seen, {}, {}, {})
    need = state["need"][c]
    assert need - before == money_of(p.import_price, 10 * QUANTITY_SCALE)
    assert need == state["needs"][c]["fuel"] + state["needs"][c]["equipment"]
    reserve = round(need * config.get("planning.export.reserve_turns"))
    assert state["reserve"][c] == reserve
    unsold = (300 + 600 + 0) // 3  # このターンの 0 も履歴に入る
    draw = config.get("planning.export.draw_turns")
    expected = need + (reserve - state["held"][c]) // draw - unsold
    assert state["earn"][c] == max(0, expected)


def test_reserve_below_target_keeps_fx_from_materials_and_consumer_goods(game, base, monkeypatch):
    """蓄えが目標より少ない間は、planning.export.reserve_rank（既定 3: 原料と部品・消費財）から下の
    段の輸入に蓄えを使わない。1・2 段と、国営施設の設備に使う財は使える。"""
    world = copy.deepcopy(base)
    island = planned_islands(world)[0]
    [bloc] = blocs.member_of(world, island.id)
    [f, *_] = traders_of(island, game.config)
    entity = entity_of(game.config, f)
    currency = bloc["currency"]
    if currency == island.id:
        pytest.skip("自国の通貨の圏")
    holding = fxmoney.holding(island, entity, currency)
    if holding <= 0:
        fxmoney.holdings(island).setdefault(entity, {})[str(currency)] = [1_000_000, 1_000_000]
        holding = 1_000_000
    others = [e for e in export_plan._entities(island, game.config) if e != entity]
    for e in others:
        fxmoney.holdings(island).get(e, {}).pop(str(currency), None)
    export_plan.state_of(island)["reserve"] = {str(currency): holding * 2}
    r = trade_stage._Round(world, _context(game, world))
    key = (island.id, entity, currency)
    r.fx_queue = {}
    assert r._fx_ahead(key, "automobile") == holding  # 目標に届かない: 消費財には使わない
    assert r._fx_ahead(key, "iron_ore") == holding
    assert r._fx_ahead(key, "coal") == 0
    assert r._fx_ahead(key, "machinery") == 0
    # 国営施設の設備に使う財（木材など）は 3 段でも蓄えを使える（本人の表の 3-1）
    export_plan.state_of(island)["essential"] = ["iron_ore"]
    assert r._fx_ahead(key, "iron_ore") == 0
    export_plan.state_of(island)["essential"] = []
    # 消費財だけを止める設定では、原料にも使える
    monkeypatch.setitem(game.config.raw["planning"]["export"], "reserve_rank", 4)
    assert r._fx_ahead(key, "iron_ore") == 0
    assert r._fx_ahead(key, "automobile") == holding
    export_plan.state_of(island)["reserve"] = {str(currency): holding // 4}
    assert r._fx_ahead(key, "automobile") == holding // 4  # 目標を超える分は使える
    # 市場経済の島は蓄えを残さない
    market = next(i for i in world.islands.values() if i.regime["economy"] == "market")
    assert export_plan.reserve_of(market, game.config, entity, currency) == 0


def test_named_goods_skip_the_sellable_cap_and_none_drops_a_good(game, base):
    """命令で名指しした量は圏で売れる見込みで縮めず（余りまで）、輸出しないと名指しした財は候補から
    外す（本人の表の 2-2）。"""
    world = copy.deepcopy(base)
    config = game.config
    island, good = exportable(world, game)
    state = export_plan.state_of(island)
    state["named"] = {good: 1 * QUANTITY_SCALE}
    state["plan"] = {}
    export_plan.update(world, island, game.defs, config, world.turn, no_seen(), {}, {}, {})
    assert state["plan"].get(good) == 1 * QUANTITY_SCALE  # 売れた量も圏の不足も 0 だが名指しの量
    assert any(
        item.get(trade_traders.PLAN_X) == 1 * QUANTITY_SCALE
        for f in traders_of(island, config)
        for g, item in trade_traders.goods_of(f).items()
        if g == good
    )
    state["named"] = {good: 0}
    export_plan.update(world, island, game.defs, config, world.turn, no_seen(), {}, {}, {})
    assert good not in state["plan"]


def test_positive_export_cap_limits_the_export_plan_and_its_goal(game, base):
    """W-348（FS-31）: 正の輸出の上限は、輸出の計画の量（名指しの量も、前のターンから近づける量も）
    と、それを足した生産目標・商社の受け持ちも上限までにする。選ぶ段でも上限までと見るので、超えた
    分の稼ぎをほかの財に回せる（ネオンの見直し #9575 の 1）。"""
    world = copy.deepcopy(base)
    config = game.config
    island, good = exportable(world, game)
    room = room_of(island, game, good)
    cap = max(1, room // 4)
    island.policy.export_caps = {good: cap}
    state = export_plan.state_of(island)
    found = trade_traders.prospects(island, game.defs, config)
    working = traders_of(island, config, world.turn)
    currency = str(found[good].export_currency)
    # 選ぶ段: 名指しの量も、名指ししない財の稼ぐ額・売れる見込みまでの量も、上限まで
    state["named"] = {good: room}
    goals, _ = export_plan._choose(
        world, island, game.defs, config, found, no_seen(), {currency: 10**15}, working, {}, {}, {}
    )
    assert 0 < goals[good] <= cap
    # 名指ししない財（ほかの財は名指しの 0 で候補から外し、扱える重さを取り合わせない。圏の値段の
    # 履歴と国内の行列は消して、値下がりや、行列のある財の原料であることでは外さない）
    state["named"] = {g: 0 for g in found if g != good}
    blocs.find(world, found[good].export_bloc).get("history", {}).pop(good, None)
    planning.state_of(island)["queues"] = {}
    key = (found[good].export_bloc, good)
    goals, _ = export_plan._choose(
        world,
        island,
        game.defs,
        config,
        found,
        no_seen(),
        {currency: 10**15},
        working,
        {key: 10 * room},
        {},
        {},
    )
    assert 0 < goals.get(good, 0) <= cap
    # 計画の量・生産目標・商社の受け持ち
    state["named"] = {good: room}
    state["plan"] = {}
    export_plan.update(world, island, game.defs, config, world.turn, no_seen(), {}, {}, {})
    assert 0 < state["plan"][good] <= cap
    domestic = planning.domestic_goal(island, config, good) or 0
    assert planning.goal_of(island, config, good) <= domestic + cap
    assigned = sum(
        trade_traders.goods_of(f).get(good, {}).get(trade_traders.PLAN_X, 0)
        for f in traders_of(island, config)
    )
    assert 0 < assigned <= cap
    # 前のターンの量から近づける財も、近づけた後で上限まで（1 ターンでは上限まで下りきらない）
    state["named"] = {}
    state["plan"] = {good: room}
    export_plan.update(world, island, game.defs, config, world.turn, no_seen(), {}, {}, {})
    assert state["plan"].get(good, 0) <= cap


def test_export_cap_room_goes_to_the_plan_of_every_trader_before_the_rest(game, base):
    """W-348: 輸出の上限のある財は、全部の商社の輸出の計画の分（PL-62）を先に上限の残りから取り、
    売れ残りの分は後に配る。前の商社の売れ残りの分が、後の商社の計画の分より先に上限を使わない
    （ネオンの見直し #9575 の 2）。"""
    world = copy.deepcopy(base)
    config = game.config
    island, good = exportable(world, game)
    [first, *_] = traders_of(island, config)
    second = copy.deepcopy(first)
    second.id = island.next_facility_id()
    island.facilities.append(second)
    for f in (first, second):
        trade_traders.goods_of(f).clear()
        stock.take(f.stock, good, stock.total(f.stock, good))
    qty = min(3000, trade_traders.capacity_units(game.defs, config, good, first) // 4)
    assert qty > 0
    trade_traders.entry(first, good).update({"dir": trade_traders.EXPORT, "x": qty})
    trade_traders.entry(second, good).update(
        {"dir": trade_traders.EXPORT, "x": 0, trade_traders.PLAN_X: qty}
    )
    assert [f.id for f in traders_of(island, config, world.turn)][-2:] == [first.id, second.id]

    def buys():
        return sorted(
            (o.facility.id, o.qty, o.plan)
            for o in trade_traders.home_orders(island, game.defs, config, world.turn)
            if o.good == good and o.side == "buy"
        )

    assert buys() == [(first.id, qty, False), (second.id, qty, True)]
    island.policy.export_caps = {good: qty}
    assert buys() == [(second.id, qty, True)]
    island.policy.export_caps = {good: qty + qty // 2}
    assert buys() == [(first.id, qty // 2, False), (second.id, qty, True)]


def test_set_export_plan_order(game, base):
    """命令 set_export_plan: 計画経済だけ。島の外へ運べる財だけ、重なりなし。表をまるごと置き換え、
    空の表で名指しをやめる。"""
    world = copy.deepcopy(base)
    planned = planned_islands(world)[0]
    market = next(i for i in world.islands.values() if i.regime["economy"] == "market")
    registry = game.registry
    ok = {"plans": [{"good": "wood", "quantity": 12}, {"good": "grain", "quantity": 0}]}
    assert check_order(game.defs, registry, planned, "set_export_plan", ok).ok
    result = check_order(game.defs, registry, market, "set_export_plan", ok)
    assert result.reason == "reason_not_planned"
    twice = {"plans": [{"good": "wood", "quantity": 1}, {"good": "wood", "quantity": 2}]}
    result = check_order(game.defs, registry, planned, "set_export_plan", twice)
    assert result.reason == "reason_duplicate_export_plan"
    ctx = context(game, world)
    registry.orders["set_export_plan"].execute(planned, ok, ctx)
    assert export_plan.named(planned) == {"grain": 0, "wood": 12 * QUANTITY_SCALE}
    registry.orders["set_export_plan"].execute(planned, {"plans": []}, ctx)
    assert export_plan.named(planned) == {}


def test_planned_islands_get_an_export_plan_in_a_short_run(game, base):
    """標準の計画の島でも、輸出の計画は命令なしに自動で動く。計画の財は生産目標に入り、商社が
    受け持つ。"""
    world = copy.deepcopy(base)
    run(game, world, 10)
    states = [export_plan.state_of(i) for i in planned_islands(world)]
    assert any(s.get("need") for s in states), "要る外貨を見積もっていない"
    for island in planned_islands(world):
        plan = export_plan.plans(island)
        goals = planning.state_of(island).get("goals", {})
        for good, qty in plan.items():
            # 生産目標に入るのは、計画の量から商社がもう持っている輸出の荷を引いた「これから作る量」
            # （plan.export_planned）。荷が計画の量に届いていれば、その財は目標に入らない
            assert goals.get(good, 0) >= planning.export_planned(island, good)
            assert (
                sum(
                    trade_traders.goods_of(f).get(good, {}).get(trade_traders.PLAN_X, 0)
                    for f in traders_of(island, game.config)
                )
                == qty
            )


def test_leaving_the_plan_drops_the_export_plan(game, base):
    """計画経済をやめると、輸出の計画は生産目標と一緒に消え、商社の受け持ちも外れる。"""
    world = copy.deepcopy(base)
    island = planned_islands(world)[0]
    export_plan.state_of(island)["plan"] = {"wood": 1000}
    planning.stop(island)
    export_plan.update(world, island, game.defs, game.config, world.turn, no_seen(), {}, {}, {})
    assert export_plan.plans(island) == {}
    for f in traders_of(island, game.config):
        for item in trade_traders.goods_of(f).values():
            assert trade_traders.PLAN_X not in item


def test_a_trader_awaiting_its_cargo_gets_no_export_plan(game, base):
    """管財人が運ぶ途中の荷を待って畳む商社（タブ 5 FM-83）には、輸出の計画の分を渡さない（体制が
    替わって計画経済になった島に、倒産した商社が残っていたとき。2026-12-20 のネオンの見直し
    #9508）。"""
    world = copy.deepcopy(base)
    island, good = exportable(world, game)
    config = game.config
    state = export_plan.state_of(island)
    # 命令で名指しした量（売れる見込みによらず計画に入る）
    state["named"] = {good: 1 * QUANTITY_SCALE}
    export_plan.update(world, island, game.defs, config, world.turn, no_seen(), {}, {}, {})

    def planned(f):
        return trade_traders.goods_of(f).get(good, {}).get(trade_traders.PLAN_X, 0) > 0

    f = next(f for f in traders_of(island, config) if planned(f))
    f.economy["foreclosed"] = {"run": True, trade_traders.AWAIT_CARGO: world.turn}
    assert trade_traders.awaiting_cargo(f) and f in traders_of(island, config)
    export_plan.update(world, island, game.defs, config, world.turn, no_seen(), {}, {}, {})
    assert not planned(f)


def test_surplus_over_the_reserve_is_deposited_at_the_central_bank_and_comes_back(
    game, base, monkeypatch
):
    """FX-83: 蓄えの目標を超えた外貨は自国の中央銀行に預け（為替の段の間は融通の貸し手の余りに
    入る）、為替の段の後に、中央銀行の持ち高の範囲で戻す。貸し出された分は請求のまま残る。"""
    from hakoniwa_core import ledger
    from hakoniwa_core.trade import swap

    world = copy.deepcopy(base)
    island = planned_islands(world)[0]
    [bloc] = blocs.member_of(world, island.id)
    currency = bloc["currency"]
    if currency == island.id:
        pytest.skip("自国の通貨の圏")
    entities = export_plan._entities(island, game.config)
    # 既定で入れているので、元の世界にも預けた分がある: 戻してから請求を消し、この試験の分だけを見る
    export_plan.withdraw_deposits(world, island)
    export_plan.state_of(island).pop(export_plan.DEPOSIT, None)

    def held():
        return sum(fxmoney.holding(island, e, currency) for e in entities)

    def cb():
        return fxmoney.holding(island, ledger.CB, currency)

    total, cb_before = held(), cb()
    if total <= 0:
        pytest.skip("外貨の持ち高がない")
    target = total // 4
    export_plan.state_of(island)["reserve"] = {str(currency): target}
    assert game.config.get("planning.export.deposit_surplus") is True  # 既定で入れる
    monkeypatch.setitem(game.config.raw["planning"]["export"], "deposit_surplus", False)
    export_plan.deposit_surplus(world, island, game.config)  # 切っていれば何もしない
    assert held() == total and cb() == cb_before
    monkeypatch.setitem(game.config.raw["planning"]["export"], "deposit_surplus", True)
    export_plan.deposit_surplus(world, island, game.config)
    kept = held()
    assert target - len(entities) <= kept <= target  # 目標の分（主体の比で分けた端数）だけ残す
    deposit = total - kept
    assert cb() == cb_before + deposit
    assert export_plan.deposited(island) == {str(currency): deposit}
    assert not fxmoney.reconcile(world)
    # 為替の段の後に戻す: 全部残っていれば全部戻る
    export_plan.withdraw_deposits(world, island)
    assert held() == total and cb() == cb_before
    assert export_plan.deposited(island) == {}
    # 中央銀行が融通で貸した分は、戻せずに請求のまま残る
    export_plan.deposit_surplus(world, island, game.config)
    borrower = next(
        i for i in world.islands.values() if i.has_economy and i.id not in (island.id, currency)
    )
    lent = cb_before + deposit // 2
    swap._lend(world, island.id, borrower.id, currency, lent)
    export_plan.withdraw_deposits(world, island)
    assert held() == kept + deposit - deposit // 2
    assert export_plan.deposited(island) == {str(currency): deposit // 2}
    assert cb() == 0
    assert not fxmoney.reconcile(world)


DUE = 40_000  # 下の試験の契約の、1 ターンの代金（決済通貨）


def _deposit_and_contract(game, claim, held, lent=0):
    """国営の商社が中央銀行に外貨を預けている計画経済の島が、その通貨を発行した国から契約で買う
    3 島の世界。claim は預けた分の請求、held は中央銀行の手元、lent は融通で貸し出している分。
    (世界, 買う島, 通貨) を返す。"""
    from hakoniwa_core import ledger
    from hakoniwa_core.trade import contracts, island_state, swap
    from hakoniwa_core.trade import fx as fxrates

    world = generate_world(1, 3, game.config, game.defs)
    buyer, borrower, issuer = world.islands.values()
    currency = issuer.id
    for island in world.islands.values():
        island_state(island)["since"] = 0
        island.economy.gdp_history = [10**9] * 12  # 融通の枠に当たらない
    blocs.create(world, issuer, "試験の圏", True, 0)
    (bloc,) = blocs.blocs(world)
    for island in (buyer, borrower):
        fxrates.rates(island)[str(currency)] = BASIS
        assert blocs.join(world, island, bloc) is None
    fxmoney.transfer(
        world, currency, (currency, ledger.CB), (buyer.id, ledger.CB), held + lent, "trade"
    )
    if lent:
        swap._lend(world, buyer.id, borrower.id, currency, lent)
    planning.state_of(buyer)["prices"] = {"grain": 1}  # 公定価格がある＝計画経済
    export_plan.state_of(buyer)[export_plan.DEPOSIT] = {"fac:1": {str(currency): claim}}
    ledger.pay(buyer, ledger.CB, ledger.GOV, 100 * DUE, "trade")
    payload = {
        "partner": currency,
        "side": "buy",
        "good": "coal",
        "quantity": 1,
        "price": DUE,
        "currency": currency,
        "turns": 6,
    }
    assert contracts.propose(world, buyer, payload, 0) is None
    (contract,) = contracts.contracts(world)
    assert contracts.accept(world, issuer, contract, 0) is None
    return world, buyer, currency


@pytest.mark.parametrize(("claim", "held", "lent"), [(50_000, 60_000, 0), (80_000, 50_000, 30_000)])
def test_government_contract_does_not_spend_the_traders_deposit(game, claim, held, lent):
    """FX-83: 国の契約の払いは、国営の商社が中央銀行に預けた外貨を使わない。中央銀行が自分で持つ分
    だけを先に渡し、足りない分は融通で借りて売る。預かりの一部が貸し出し中（請求が手元より多い）
    でも、借りた分は売れる。為替の段の後に、手元にあった預かりは全部戻る。"""
    from hakoniwa_core import ledger
    from hakoniwa_core.trade import swap

    world, buyer, currency = _deposit_and_contract(game, claim, held, lent)
    mine = min(claim, held)  # 手元にある預かり
    assert export_plan.deposits_held(buyer, currency) == mine
    assert export_plan.own_reserves(buyer, currency) == held - mine
    r = trade_stage._Round(world, _context(game, world))
    r._fx()
    assert r.contract_fx[(buyer.id, currency)].reserve == held - mine
    assert fxmoney.holding(buyer, ledger.GOV, currency) >= DUE  # このターンの代金はそろう
    assert swap.debt_in(buyer, currency) >= DUE - (held - mine)  # 足りない分は借りた
    export_plan.withdraw_deposits(world, buyer)
    got = fxmoney.holding(buyer, "fac:1", currency)
    assert got >= mine  # 貸していた分は、相手が返した分だけ先に戻ることがある
    assert export_plan.deposited(buyer).get(str(currency), 0) == claim - got
    assert trade_stage.check(world) == []


def test_peg_and_intervention_do_not_sell_the_traders_deposit(game):
    """FX-83: 介入と固定相場の売りも、国営の商社の預かりは売らない。固定相場は、中央銀行が自分で
    持つ分が尽きたところで外れる（預かりを準備に数えない）。"""
    from hakoniwa_core.trade import fx as fxrates

    world, buyer, currency = _deposit_and_contract(game, 50_000, 60_000)
    key = str(currency)
    buyer.policy.fx_intervention[key] = -(10**6)
    book = fxrates.Book(depth=1000, deposits=export_plan.deposits_held(buyer, currency))
    assert fxrates.intervention_orders(buyer, currency, book, BASIS, 200) is None
    assert [o.quantity for o, _, _ in book.sells] == [10_000]
    del buyer.policy.fx_intervention[key]

    buyer.policy.fx_peg[key] = BASIS
    trade_stage._Round(world, _context(game, world))._fx()
    assert key not in buyer.policy.fx_peg
    assert any(e.kind == "fx_peg_broken" for e in buyer.log)
    export_plan.withdraw_deposits(world, buyer)
    assert fxmoney.holding(buyer, "fac:1", currency) == 50_000
    assert trade_stage.check(world) == []


def test_central_bank_does_not_buy_foreign_bonds_with_the_traders_deposit(game):
    """FX-83: 中央銀行の外国の国債の買い（命令 set_foreign_bonds）も、国営の商社の預かりは使わない。
    国債の段は、貿易の段の終わりに外貨を預けた後に来るので、使うと預かりが国債に替わり、次のターンに
    商社へ戻せない。政府は、これまでどおり持っている外貨で買う。"""
    from hakoniwa_core import ledger
    from hakoniwa_core.modules.bonds import Bonds
    from hakoniwa_core.trade import abroad

    world, buyer, currency = _deposit_and_contract(game, 50_000, 60_000)
    issuer = world.islands[currency]
    fxmoney.transfer(
        world, currency, (currency, ledger.CB), (buyer.id, ledger.GOV), 30_000, "trade"
    )
    buyer.policy.foreign_bonds = {e: {str(currency): 40_000} for e in (ledger.CB, ledger.GOV)}
    ctx = context(game, world)
    bids = abroad.orders(world, ctx)[currency]
    assert {b.entity: b.budget for b in bids} == {ledger.CB: 10_000, ledger.GOV: 30_000}
    stage = Bonds()
    stage.world, stage.bids = world, {b.name: b for b in bids}
    assert stage.issue(issuer, ctx, 200_000, "bond_1y", "bonds_issued") > 0
    assert abroad.held(buyer, ledger.CB, currency)[0] > 0  # 自分の分では買えている
    export_plan.withdraw_deposits(world, buyer)
    assert fxmoney.holding(buyer, "fac:1", currency) == 50_000
    assert export_plan.deposited(buyer) == {}
    # 中央銀行の持ち高が全部預かりなら、何も買わない
    export_plan.state_of(buyer)[export_plan.DEPOSIT] = {"fac:1": {str(currency): 10**6}}
    fxmoney.transfer(world, currency, (currency, ledger.CB), (buyer.id, ledger.CB), 20_000, "trade")
    bids = abroad.orders(world, ctx)[currency]
    assert {b.entity: b.budget for b in bids}[ledger.CB] == 0
    assert abroad.reconcile(world) == [] and trade_stage.check(world) == []


def test_swap_debts_are_not_paid_with_the_deposit_after_leaving_the_planned_economy(game):
    """FX-83: 計画経済でなくなった直後のターンは、預かりがまだ中央銀行にある。融通の利子と元本も、
    その預かりでは払わず、中央銀行が自分で持つ分だけで払う。"""
    from hakoniwa_core import ledger
    from hakoniwa_core.trade import swap

    world, buyer, currency = _deposit_and_contract(game, 50_000, 60_000)
    issuer_cb = (currency, ledger.CB)
    swap._lend(world, currency, buyer.id, currency, 40_000)
    fxmoney.transfer(world, currency, (buyer.id, ledger.CB), issuer_cb, 45_000, "trade")  # 使った
    del planning.state_of(buyer)["prices"]  # 公定価格がない＝計画経済でない
    assert export_plan.own_reserves(buyer, currency) == 5_000
    trade_stage._Round(world, _context(game, world))._plan_debt_service()
    swap.service(world, game.config)
    assert 35_000 <= swap.debt_in(buyer, currency) < 40_000  # 自分の 5,000 で利子と元本を払った
    export_plan.withdraw_deposits(world, buyer)
    assert fxmoney.holding(buyer, "fac:1", currency) == 50_000
    assert export_plan.deposited(buyer) == {}
    assert trade_stage.check(world) == []


def test_money_for_the_swap_debts_is_not_taken_for_the_deposit(game, base, monkeypatch):
    """FX-83・FX-86: 計画経済の借り手の預かりの一部が貸し出し中で、請求が残っていても、国営の商社が
    利子と元本の支払いに回した外貨は、その請求の分とみなさずに全部を支払いに使う。"""
    from hakoniwa_core import ledger
    from hakoniwa_core.dates import TURNS_PER_YEAR
    from hakoniwa_core.trade import swap

    assert game.config.get("planning.export.debt_service") is True
    world = copy.deepcopy(base)
    island = planned_islands(world)[0]
    [bloc] = blocs.member_of(world, island.id)
    currency = bloc["currency"]
    if currency == island.id:
        pytest.skip("自国の通貨の圏")
    swap._lend(world, currency, island.id, currency, 40_000)
    world.turn += TURNS_PER_YEAR  # 全部が 1 年を超えた元本になる
    debt = swap.debt_in(island, currency)
    # 預かりは全部貸し出し中で、手元の外貨は商社の物だけ（持ち高は手で置く）
    entity = export_plan._entities(island, game.config)[0]
    export_plan.state_of(island)[export_plan.DEPOSIT] = {entity: {str(currency): debt // 2}}
    for held in fxmoney.holdings(island).values():
        held.pop(str(currency), None)
    fxmoney.holdings(island).setdefault(entity, {})[str(currency)] = [2 * debt, 2 * debt]
    r = trade_stage._Round(world, _context(game, world))
    monkeypatch.setattr(r, "_plan_needs", lambda top: {})
    r._plan_debt_service()
    assert fxmoney.holding(island, ledger.CB, currency) >= debt
    swap.service(world, game.config)
    assert swap.debt_in(island, currency) == 0
    assert export_plan.deposited(island) == {str(currency): debt // 2}


def test_the_plan_of_a_country_left_out_is_not_read(base):
    """圏の買えなかった量を分ける比に、計算し直しで貿易から外した国（GT-54）の計画を入れない。その国の
    計画の記録が壊れていても、読まないので落ちない。"""
    world = copy.deepcopy(base)
    one, two = planned_islands(world)
    for island, qty in ((one, 300), (two, 700)):
        export_plan.state_of(island).update(plan={"cotton": qty}, bloc={"cotton": 1})
    assert export_plan.shares(world) == {(1, "cotton"): 1000}
    assert export_plan.shares(world, {two.id}) == {(1, "cotton"): 300}
    export_plan.state_of(two)["plan"] = "こわれた"
    assert export_plan.shares(world, {two.id}) == {(1, "cotton"): 300}
    with pytest.raises(AttributeError):
        export_plan.shares(world)


def test_the_debt_to_a_lender_left_out_is_not_funded(game, base, monkeypatch):
    """計算し直しで貿易から外した国（GT-54）に借りている分は、この月は払わない（swap.service）ので、
    国営の商社の外貨を中央銀行に回さない。ほかの貸し手の利子と、1 年を超えた元本の分は回す。"""
    from hakoniwa_core import ledger
    from hakoniwa_core.dates import TURNS_PER_YEAR
    from hakoniwa_core.trade import swap

    world = copy.deepcopy(base)
    island = planned_islands(world)[0]
    [bloc] = blocs.member_of(world, island.id)
    currency = bloc["currency"]
    if currency == island.id:
        pytest.skip("自国の通貨の圏")
    absent = next(m for m in bloc["members"] if m not in (island.id, currency))
    for lender, amount in ((currency, 40_000), (absent, 70_000)):
        swap._book(world, lender, island.id, currency, amount)
    world.turn += TURNS_PER_YEAR  # 全部が 1 年を超えた元本になる
    entity = export_plan._entities(island, game.config)[0]

    def funded(relief):
        """商社の外貨から、中央銀行に回した量（持ち高は手で置く）。"""
        here = copy.deepcopy(world)
        mine = here.islands[island.id]
        export_plan.state_of(mine).pop(export_plan.DEPOSIT, None)
        for held in fxmoney.holdings(mine).values():
            held.pop(str(currency), None)
        fxmoney.holdings(mine).setdefault(entity, {})[str(currency)] = [10**9, 10**9]
        r = trade_stage._Round(here, replace(_context(game, here), relief=relief))
        monkeypatch.setattr(r, "_plan_needs", lambda top: {})
        r._plan_debt_service()
        return fxmoney.holding(mine, ledger.CB, currency)

    annual = swap.rate(world, game.config, currency)
    rows = {int(k): v for k, v in swap.owed(island)[str(currency)].items()}
    assert {currency, absent} <= rows.keys()
    cost = {lender: v + ledger.interest(v, annual) for lender, v in rows.items()}
    assert funded(Relief()) == sum(cost.values())
    assert funded(Relief(no_trade=frozenset([absent]))) == sum(cost.values()) - cost[absent]


def test_short_planned_island_borrows_by_swap_and_pays_the_central_bank_back_first(game, base):
    """FX-86: 外貨の足りない計画の島は、中央銀行が融通で借りて国営の商社に渡す（国の中のメモに
    残す）。商社は蓄えの目標を超えた外貨を、預ける前にまず中央銀行に戻し、中央銀行は融通を返せる。
    既定は順 1（燃料と主食）まで（borrow_rank 1）。"""
    from hakoniwa_core import ledger
    from hakoniwa_core.trade import swap

    assert game.config.get("planning.export.borrow_rank") == 1
    world = copy.deepcopy(base)
    island = planned_islands(world)[0]
    [bloc] = blocs.member_of(world, island.id)
    currency = bloc["currency"]
    if currency == island.id:
        pytest.skip("自国の通貨の圏")
    export_plan.withdraw_deposits(world, island)
    export_plan.state_of(island).pop(export_plan.DEPOSIT, None)
    entity = export_plan._entities(island, game.config)[0]
    room = swap.available(world, game.config, island.id, currency)
    if room <= 2:
        pytest.skip("借りられる余地がない")
    before = fxmoney.holding(island, entity, currency)
    ask = room // 2
    got, why = export_plan.borrow_for_imports(world, island, game.config, entity, currency, ask)
    assert got == ask and why is None
    assert fxmoney.holding(island, entity, currency) == before + got
    assert swap.debt_in(island, currency) >= got
    assert export_plan.loaned(island) == {str(currency): got}
    assert not fxmoney.reconcile(world)
    # 枠を超えて頼むと、借りられた分だけ渡し、止まった枠の種類を返す
    more, why = export_plan.borrow_for_imports(
        world, island, game.config, entity, currency, room * 10
    )
    assert more <= room - got + 1 and why in ("quota", "supply")
    # 目標を超えた分は、預ける前に中央銀行に戻す（メモが減り、請求は残らない）
    export_plan.state_of(island)["reserve"] = {str(currency): 0}
    owe = got + more
    cb_before = fxmoney.holding(island, ledger.CB, currency)
    export_plan.deposit_surplus(world, island, game.config)
    held = fxmoney.holding(island, entity, currency)
    back = min(owe, before + owe)
    assert fxmoney.holding(island, ledger.CB, currency) == cb_before + before + owe - held
    assert export_plan.loaned(island).get(str(currency), 0) == owe - back
    assert export_plan.deposited(island).get(str(currency), 0) == before + owe - back - held
    assert not fxmoney.reconcile(world)


def test_old_swap_principal_stops_new_borrowing_and_debt_service_pays_from_the_trader(
    game, base, monkeypatch
):
    """FX-86 の案 1・2（掲示板 #3308）: 返済は古い元本から消えるとみなし、1 年を超えた元本
    （swap.overdue）が残っている計画の島は、borrow_age_limit なら新しく借りない。debt_service なら
    利払いと返済の前に、国営の商社の外貨から燃料と主食の注文の額を残した分で、利子と 1 年を超えた
    元本を中央銀行に回す。borrow_age_limit は既定は切り、debt_service は既定は入（会議 #4102）。"""
    from hakoniwa_core import ledger
    from hakoniwa_core.dates import TURNS_PER_YEAR
    from hakoniwa_core.trade import swap

    exp = game.config.raw["planning"]["export"]
    assert exp["borrow_age_limit"] is False and exp["debt_service"] is True
    monkeypatch.setitem(exp, "debt_service", False)  # 案 1 を案 2 なしで見る
    world = copy.deepcopy(base)
    island = planned_islands(world)[0]
    [bloc] = blocs.member_of(world, island.id)
    currency = bloc["currency"]
    if currency == island.id:
        pytest.skip("自国の通貨の圏")
    export_plan.withdraw_deposits(world, island)
    export_plan.state_of(island).pop(export_plan.DEPOSIT, None)
    entity = export_plan._entities(island, game.config)[0]
    room = swap.available(world, game.config, island.id, currency)
    if room <= 4:
        pytest.skip("借りられる余地がない")
    old = swap.overdue(world, island, currency)
    got, _ = export_plan.borrow_for_imports(world, island, game.config, entity, currency, room // 2)
    assert got > 0
    assert swap.overdue(world, island, currency) == old  # 借りたばかりの元本は 1 年を超えない
    world.turn += TURNS_PER_YEAR
    debt = swap.debt_in(island, currency)
    assert swap.overdue(world, island, currency) == debt  # 1 年たてば全部が古い元本

    # 案 1: 古い元本があれば、足りなくても新しく借りない
    monkeypatch.setitem(exp, "borrow_age_limit", True)
    r = trade_stage._Round(world, _context(game, world))
    key = (island.id, entity, currency)
    short = fxmoney.holding(island, entity, currency) + 1000
    monkeypatch.setattr(r, "_plan_needs", lambda top: {key: {1: short}})
    r._plan_borrow()
    assert swap.debt_in(island, currency) == debt
    assert island.stats[f"{export_plan.BORROW}.stop.age"] == 1
    assert r.plan_loan[key] == 0

    # 案 2: 商社は燃料と主食の分を残して、利子と古い元本を中央銀行に回す（持ち高は手で置くので、
    # ここから先は帳簿との突き合わせを見ない）
    monkeypatch.setitem(exp, "debt_service", True)
    for e in export_plan._entities(island, game.config):
        fxmoney.holdings(island).get(e, {}).pop(str(currency), None)
    fxmoney.holdings(island).get(ledger.CB, {}).pop(str(currency), None)
    minimum = 1000
    held = minimum + debt
    fxmoney.holdings(island).setdefault(entity, {})[str(currency)] = [held, held]
    monkeypatch.setattr(r, "_plan_needs", lambda top: {key: {1: minimum}})
    r._plan_debt_service()
    annual = swap.rate(world, game.config, currency)
    owed = swap.owed(island).get(str(currency), {})
    due = sum(ledger.interest(v, annual) for v in owed.values())
    paid = min(debt, due + debt)
    assert fxmoney.holding(island, entity, currency) == minimum + debt - paid
    assert fxmoney.holding(island, ledger.CB, currency) == paid
    assert island.stats[f"{export_plan.BORROW}.service"] > 0
    # 残した燃料と主食の分は、名前の順で先に来る設備（順 2）に使わない（まだ来ていない燃料と主食の
    # 見込みまで）
    assert r.plan_kept[key] == minimum
    r.fx_queue = {key: {"coal": minimum // 2}}
    assert r._fx_ahead(key, "machinery") == minimum // 2
    r.fx_queue = {key: {"coal": minimum * 5}}
    assert r._fx_ahead(key, "machinery") == minimum
    assert r._fx_ahead(key, "coal") == 0
    # 案 2 のときは、支払いのないターンでも、借りた商社は、まだ来ていない燃料と主食の見込みを
    # 全部取り置く（借りる額は持ち高を足して見込みに届く分なので、持ち高を設備に使うと
    # 借りても足りない）
    kept_now, r.plan_kept = r.plan_kept, {}
    r.plan_loan = {key: 10}
    assert r._fx_ahead(key, "machinery") == minimum * 5
    r.plan_loan = {key: 0}
    assert r._fx_ahead(key, "machinery") == 0  # 借りていなければ取り置かない（既定の名前の順）
    # 案 2 を切れば、借りたターンも借りた分だけ（前の形）
    monkeypatch.setitem(exp, "debt_service", False)
    r.plan_loan = {key: 10}
    assert r._fx_ahead(key, "machinery") == 10
    monkeypatch.setitem(exp, "debt_service", True)
    r.plan_kept = kept_now
    # 中央銀行は手元に置く分を残さずに返す
    swap.service(world, game.config)
    assert swap.debt_in(island, currency) < debt
