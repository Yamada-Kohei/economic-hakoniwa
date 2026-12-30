"""輸入の注文を、いくつもの圏に分ける（FX-108。切り替え trade.second_bloc_import、2026-12-23 から
既定は入）。

一番よい圏には「買えそうな量 ＋ 注文の 1 割」まで出し、残りを次の圏へ出す。買う圏を選び直す FX-107
（trade.fresh_bloc_choice）と一緒のときだけ効き、計画経済の島と圏の外から買う分は分けない。"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core import lots, stock
from hakoniwa_core.autoplan import plan_turn, queue_orders
from hakoniwa_core.modules import trade as trade_stage
from hakoniwa_core.modules.trade import check
from hakoniwa_core.simulate import world_digest
from hakoniwa_core.trade import (
    blocs,
    island_state,
    traders,
    traders_of,
    unit_weight,
    weight,
)
from hakoniwa_core.trade import money as fxmoney
from hakoniwa_core.units import BASIS, QUANTITY_SCALE
from tests.core.test_finance import island_of
from tests.core.test_finance import warmed as warmed  # noqa: F401  （試験の部品を使い回す）
from tests.core.test_fresh_bloc_choice import SECOND_ID, _bloc, _overlap
from tests.core.test_trade import game, traded  # noqa: F401
from tests.core.test_trade_finance import _importer, _round

TURNS = 6


@pytest.fixture
def both(game, monkeypatch):  # noqa: F811
    monkeypatch.setitem(game.config.raw["trade"], "fresh_bloc_choice", True)
    monkeypatch.setitem(game.config.raw["trade"], "second_bloc_import", True)


def test_default_is_on(game):  # noqa: F811
    assert game.config.get("trade.second_bloc_import") is True


def test_it_needs_the_fresh_choice(game, monkeypatch):  # noqa: F811
    """FX-107 が切なら、この切り替えだけ入にしても効かない。"""
    monkeypatch.setitem(game.config.raw["trade"], "second_bloc_import", True)
    monkeypatch.setitem(game.config.raw["trade"], "fresh_bloc_choice", False)
    assert not traders.second_bloc(game.config)
    monkeypatch.setitem(game.config.raw["trade"], "fresh_bloc_choice", True)
    assert traders.second_bloc(game.config)


# --- 注文の分け方 ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("sources", "want", "parts"),
    [
        (None, 1_000, {1: 1_000}),  # 分ける圏がない
        ([[2, 5_000], [1, 9_000]], 1_000, {2: 1_000}),  # 1 つ目の圏で足りる
        ([[2, 300], [1, 9_000]], 1_000, {2: 400, 1: 600}),  # 1 つ目は買えそうな量 ＋ 1 割
        ([[2, 0], [1, 200], [3, 9_000]], 1_000, {2: 100, 1: 300, 3: 600}),  # 3 つ目まで
        ([[2, 300], [1, 100]], 1_000, {2: 800, 1: 200}),  # 収まらない分は 1 つ目へ
        ([[2, 300], [1, 9_000]], 0, {1: 0}),
    ],
)
def test_the_order_fills_the_best_bloc_first(sources, want, parts):
    item = {"bm": 1}
    if sources is not None:
        item[traders.SOURCES] = sources
    assert traders.split_import(item, want) == parts


def test_whole_units_are_not_split():
    """1 つずつ数える財（MK-52）は、圏ごとの量を 1 単位の倍にそろえ、端は 1 つ目の圏に足す（板寄せの
    前に切り捨てる。圏が 1 つのときと同じ）。"""
    item = {"bm": 2, traders.SOURCES: [[2, 3_000], [1, 99_000]]}
    whole = lots.Parcel(1_000, 1_000)
    assert traders.split_import(item, 12_500, whole) == {2: 4_500, 1: 8_000}


def test_a_small_order_of_whole_units_stays_in_one_bloc():
    """様子見の 1 割が 1 単位に届かない小さな注文は分けない。分けると、詰まった 1 つ目の圏に様子見を
    出せないターンに詰まりを忘れて、全部を戻しては次の圏へ移すのを 1 ターンおきに繰り返す。"""
    item, want, lot = {"bm": 1}, 3_000, 1_000
    whole = lots.Parcel(lot, lot)
    fills: dict[int, traders.Fill] = {}
    orders = []
    # 圏 1 は売れ残りがあるのに買えない（決済通貨・船など）。圏 2 はいくらでも買える
    for _ in range(6):
        item[traders.SOURCES] = [
            [b, traders.likely_import(fills.get(b), 9_000, len(fills) == 1)] for b in (1, 2)
        ]
        parts = traders.split_import(item, want, whole)
        orders.append(parts)
        fills = {b: traders.Fill(q, q, q, got=0 if b == 1 else q) for b, q in parts.items()}
    assert orders == [{1: want}] * 6
    item[traders.SOURCES] = [[1, 0], [2, 99_000]]
    assert traders.split_import(item, 10 * lot, whole) == {1: lot, 2: 9 * lot}  # 10 単位から分ける


@pytest.mark.parametrize(
    ("fill", "left", "alone", "likely"),
    [
        (None, 700, False, 700),  # 注文しなかった圏: 売れ残り
        ((1_000, 800, 1_000, 600), 0, True, 600),  # 売り切れ: 買えた量
        ((1_000, 800, 1_000, 600), 5_000, True, 600),  # 流れる分も買えない（通貨・船）: 買えた量
        ((1_000, 800, 1_000, 800), 5_000, True, 5_800),  # 全部を出して買えた: 売れ残りの分も
        ((500, 400, 500, 400), 5_000, False, 500),  # 分けて出した分が買えた: 出した量
        # 扱える重さか割り当てで 500 に縮んだ注文（どの圏で買っても同じ枠）: 詰まりに数えない
        ((1_000, 600, 500, 500), 5_000, True, 5_500),
        ((1_000, 600, 500, 500), 0, True, 1_000),
        ((800, 600, 500, 500), 5_000, False, 800),
        ((1_000, 600, 500, 200), 5_000, True, 200),  # 縮んだ分も買えない: 買えた量
        ((1_000, 600, 0, 0), 0, True, 1_000),  # 枠が残っていない
    ],
)
def test_the_likely_amount(fill, left, alone, likely):
    """fill は (買いたかった量, 1 ターンに流れる分, 扱える重さと割り当てで頼めた量, 買えた量)。
    持つ量を埋める分（買いたかった量 − 流れる分）は外貨を前もって買わない（FX-66）ので、買えなくても
    詰まりに数えない。"""
    fill = traders.Fill(*fill) if fill is not None else None
    assert traders.likely_import(fill, left, alone) == likely


def test_a_cleared_bloc_takes_the_order_back_step_by_step():
    """詰まりが解けた圏には、毎ターン注文の 1 割ずつ戻る。"""
    item, want, got = {"bm": 1}, 1_000, 300
    first = []
    for _ in range(12):
        item[traders.SOURCES] = [[1, got], [2, 9_000]]
        part = traders.split_import(item, want)[1]
        first.append(part)
        got = traders.likely_import(traders.Fill(part, part, part, part), 9_000, part == want)
    assert first == [400, 500, 600, 700, 800, 900] + [1_000] * 6


# --- 分ける圏の候補 -------------------------------------------------------------------------


def _scene(game, warmed, economy="market"):  # noqa: F811
    """圏 1〜4（決済通貨はどれも島の通貨）に入った島と、鋼鉄を輸入している商社。圏 2 が一番安く、
    圏 1 が次。圏 3 は売りがなく、圏 4 は高くて引き合わない。"""
    world = copy.deepcopy(warmed)
    island = island_of(world, economy)
    steel = island.economy.prices["steel"]
    state = island_state(island)
    state.pop("far_blocs", None)
    state["blocs"] = {
        "1": _bloc(island.id, ["steel"], {"steel": steel // 2}),
        "2": _bloc(island.id, ["steel"], {"steel": steel // 4}),
        "3": _bloc(island.id, [], {"steel": steel // 8}),
        "4": _bloc(island.id, ["steel"], {"steel": steel * 2}),
    }
    for f in traders_of(island, game.config):
        traders.goods_of(f).clear()
    f = traders_of(island, game.config)[0]
    traders.entry(f, "steel").update(dir=traders.IMPORT, m=4_000, bm=2)
    return world, island, f


def _sources(game, island):  # noqa: F811
    return traders.prospects(island, game.defs, game.config)["steel"].sources


def test_the_sources_are_the_blocs_that_sell_at_a_profit(game, warmed, both):  # noqa: F811
    """候補は、前のターンに売りがあり、払えて、輸入が引き合う圏。よい順で、1 つ目は今まで選んで
    いた圏。"""
    _, island, _ = _scene(game, warmed)
    p = traders.prospects(island, game.defs, game.config)["steel"]
    assert list(p.sources) == [2, 1]
    assert p.import_bloc == 2 and p.sources[2] == p.import_rate
    assert p.sources[2] > p.sources[1] > BASIS  # 安い圏ほど高いレートまで引き合う


def test_a_bloc_that_cannot_be_paid_is_no_source(game, warmed, both):  # noqa: F811
    """決済通貨の手持ちも稼ぎもない圏には分けない（FX-91 と同じ）。"""
    world, island, _ = _scene(game, warmed)
    other = next(i for i in world.islands if i != island.id)
    island_state(island)["blocs"]["1"]["currency"] = other
    for entity in list(fxmoney.holdings(island)):
        fxmoney.holdings(island)[entity].pop(str(other), None)
    assert other not in traders.payable_currencies(island, game.config)
    assert list(_sources(game, island)) == [2]


@pytest.mark.parametrize("second", [True, False])
def test_an_embargoed_bloc_is_no_source(game, warmed, monkeypatch, both, second):  # noqa: F811
    """どの加盟国とも禁輸の圏では 1 単位も買えないので、売りのない圏と同じに見る: 分ける圏にも、
    1 つ目の圏にも選ばない（1 つ目の圏は、選び直す決まり FX-107 だけが入でも同じ）。"""
    monkeypatch.setitem(game.config.raw["trade"], "second_bloc_import", second)
    _, island, _ = _scene(game, warmed)
    views = island_state(island)["blocs"]
    views["2"]["embargoed"] = ["steel"]
    p = traders.prospects(island, game.defs, game.config)["steel"]
    assert (p.import_bloc, list(p.sources)) == (1, [1] if second else [])
    views["1"]["embargoed"] = ["steel"]  # 売りのある圏がどれも禁輸なら、分けない
    assert _sources(game, island) == {}


def test_planned_islands_and_single_switches_do_not_split(game, warmed, monkeypatch, both):  # noqa: F811
    _, planned, _ = _scene(game, warmed, "planned")
    assert _sources(game, planned) == {}
    _, island, _ = _scene(game, warmed)
    monkeypatch.setitem(game.config.raw["trade"], "fresh_bloc_choice", False)
    assert _sources(game, island) == {}
    monkeypatch.setitem(game.config.raw["trade"], "fresh_bloc_choice", True)
    monkeypatch.setitem(game.config.raw["trade"], "second_bloc_import", False)
    assert _sources(game, island) == {}


def test_the_floor_is_the_average_of_the_blocs_bought_from(game, warmed, both):  # noqa: F811
    """仕入れ直しの値（FX-63）は、圏ごとの値を、注文を分けた量で平均する。"""
    _, island, f = _scene(game, warmed)
    item = traders.entry(f, "steel")
    item["held"] = [1_000, 10**9]  # 帳簿の値は高い
    p = traders.Prospect("steel", import_bloc=2, restock={1: 3_000, 2: 1_000})
    assert traders.sell_floor(f, "steel", item, p) == 1_000
    parts = {2: 1_000, 1: 3_000}  # 狙う量 4,000 の分け方
    assert traders.sell_floor(f, "steel", item, p, parts) == 2_500


def test_the_floor_lasts_while_any_bloc_can_restock(game, warmed, both):  # noqa: F811
    """1 つ目の圏が禁輸でも、2 つ目の圏から仕入れ直せる間は、仕入れ直しの値を消さない。どの圏からも
    仕入れ直せなければ帳簿の値。"""
    _, island, f = _scene(game, warmed)
    item = traders.entry(f, "steel")
    item["held"] = [1_000, 9_000_000]
    parts = {2: 400, 1: 3_600}
    p = traders.Prospect("steel", import_bloc=2, restock={1: 3_000}, no_restock={2})
    assert traders.sell_floor(f, "steel", item, p, parts) == 3_000
    quiet = traders.Prospect("steel", import_bloc=2, no_restock={2})  # 圏 1 で約定がなかった
    assert traders.sell_floor(f, "steel", item, quiet, parts) == 3_000  # 残した値
    shut = traders.Prospect("steel", import_bloc=2, no_restock={1, 2})
    assert traders.sell_floor(f, "steel", item, shut, parts) == traders.unit_cost(f, "steel")
    assert "restock" not in item


def test_the_market_floor_reads_the_split_only_with_the_switch(  # noqa: F811
    game,  # noqa: F811
    warmed,  # noqa: F811
    monkeypatch,
    both,
):
    """島の市場の売りの下限は、分けた量で平均する。切に戻した最初のターンは、分ける圏が財に残って
    いても 1 つ目の圏の値を使う。"""
    seen = []

    def floor(f, good, item, p, parts=None):
        seen.append((good, parts))
        return 1

    _, island, f = _scene(game, warmed)
    item = traders.entry(f, "steel")
    item[traders.SOURCES] = [[2, 600], [1, 9_000]]
    item["held"] = [1_000, 1_000_000]
    f.stock["steel"] = [[1, 1_000]]
    monkeypatch.setattr(traders, "sell_floor", floor)
    traders.home_orders(island, game.defs, game.config, 1)
    monkeypatch.setitem(game.config.raw["trade"], "second_bloc_import", False)
    traders.home_orders(island, game.defs, game.config, 1)
    assert seen == [("steel", {2: 1_000, 1: 3_000}), ("steel", None)]


# --- 貿易の段 -------------------------------------------------------------------------------


def _two_blocs(game, traded):  # noqa: F811
    """どの島も 2 つの圏に入った世界と、輸入している市場経済の島・商社・財。2 つ目の圏の様子は、
    1 つ目の圏の写し。1 つずつ数える財（MK-52）は、1,000 の注文が 1 単位にしかならず分かれないので
    選ばない（分け方は上の 2 つの試験で見る）。"""
    world = copy.deepcopy(traded[0])
    [first] = blocs.blocs(world)
    _overlap(world)
    second = blocs.find(world, SECOND_ID)
    second["currency"] = first["currency"]
    for island in world.islands.values():
        views = traders.views(island)
        views[str(SECOND_ID)] = copy.deepcopy(views[str(first["id"])])
    island, f, _ = _importer(game, world, foreign=first["currency"] != 0)
    good = next(
        good
        for good, item in sorted(traders.goods_of(f).items())
        if item.get("dir") == traders.IMPORT
        and item["m"] > 0
        and lots.shipment(game.config, game.defs.goods, good) == lots.ANY
    )
    return world, island, f, good, first["id"]


def _plan_split(game, traded, sources, quota=None):  # noqa: F811
    world, island, f, good, first = _two_blocs(game, traded)
    for other, item in traders.goods_of(f).items():
        if other != good:
            item["m"] = 0
    item = traders.entry(f, good)
    item.update(m=1_000, bm=first, hold=item["held"][0])  # 注文は 1,000 ちょうど
    item.pop(traders.OUTLET, None)
    item.pop(traders.REEXPORT, None)
    item[traders.SOURCES] = [[first, sources[0]], [SECOND_ID, sources[1]]]
    if quota is not None:
        island.policy.import_quotas[good] = quota
    r = _round(game, world)
    return world, r, island, f, good, first


def test_the_orders_go_to_both_blocs(game, traded, both):  # noqa: F811
    """割り振りは、注文を圏ごとの量に分け、それぞれの圏の市場に自分の分だけを出す。"""
    world, r, island, f, good, first = _plan_split(game, traded, (300, 9_000))
    r._allocate()
    split = r.splits[(island.id, f.id, good)]
    assert {b: qty for b, (qty, _) in split.parts.items()} == {first: 400, SECOND_ID: 600}
    asked = {}
    for bloc in blocs.blocs(world):
        buys, _, bids, _ = r._bloc_orders(bloc, [island.id], good, {}, {})
        asked[bloc["id"]] = sum(
            o.quantity for o, b in zip(buys, bids, strict=True) if b.facility is f
        )
    assert asked[first] <= 400 and asked[SECOND_ID] <= 600
    tried = traders.entry(f, good)[traders.IMPORT_TRY]
    assert tried == [r.turn, sum(asked.values())]  # 出せた量は圏の分の和（W-200）


@pytest.mark.parametrize(
    ("want", "flow", "parts"),
    [
        (1_000, 1_000, ((400, 400), (600, 600))),  # 注文と流れる分が同じ
        (1_000, 500, ((400, 200), (600, 300))),  # 残りは持つ量を埋める分（FX-66）
        (800, 1_000, ((380, 475), (420, 525))),  # 荷を持ちすぎて、注文が流れる分より少ない
    ],
)
def test_the_flow_is_split_like_the_order(game, traded, both, want, flow, parts):  # noqa: F811
    """1 ターンに流れる分（外貨を前もって買う分）は、圏ごとの量に比例して分ける。和は変わらない。"""
    _, r, _, f, good, first = _plan_split(game, traded, (300, 9_000))
    item = traders.entry(f, good)
    item["m"] = flow
    got = r._import_parts(good, item, want, None)
    assert got == [(first, *parts[0]), (SECOND_ID, *parts[1])]


def test_the_import_quota_covers_both_blocs(game, traded, both):  # noqa: F811
    """輸入の割り当ては、圏に分ける前の合計にかかる。"""
    _, r, island, f, good, first = _plan_split(game, traded, (300, 9_000), quota=500)
    r._allocate()
    split = r.splits[(island.id, f.id, good)]
    assert split.capped
    assert {b: qty for b, (qty, _) in split.parts.items()} == {first: 350, SECOND_ID: 150}


def test_the_sources_read_the_last_market(game, traded, both):  # noqa: F811
    """段の終わりに、圏ごとの買い方と売れ残りから、次のターンに分ける圏を書く。"""
    world, r, island, f, good, first = _plan_split(game, traded, (0, 0))
    second = blocs.find(world, SECOND_ID)
    second["supply"][good], second["volume"][good] = 1_000, 300
    blocs.find(world, first)["supply"].pop(good, None)  # 1 つ目の圏は売り切れ
    r.fills[(island.id, f.id, good)] = {first: traders.Fill(900, 900, 900, got=200)}
    p = traders.Prospect(good, import_bloc=first, sources={first: BASIS, SECOND_ID: BASIS})
    r._keep_sources(island, {good: p})
    assert traders.entry(f, good)[traders.SOURCES] == [[first, 200], [SECOND_ID, 700]]
    r._keep_sources(island, {good: traders.Prospect(good, sources={first: BASIS})})
    assert traders.SOURCES not in traders.entry(f, good)  # 引き合う圏が 1 つなら分けない


def _market(r, bloc, island, f, good):
    """圏 bloc の市場を、商社 f の買いが全部約定したことにして閉じる。約定した量を返す。"""
    buys, _, bids, _ = r._bloc_orders(bloc, [island.id], good, {}, {})
    placed = [(o, b) for o, b in zip(buys, bids, strict=True) if b.facility is f]
    r._keep_fills(bloc, good, placed, {id(o): o.quantity for o, _ in placed})
    return sum(o.quantity for o, _ in placed)


@pytest.mark.parametrize("limit", ["weight", "quota", "money"])
def test_a_limit_of_the_island_is_not_a_jammed_bloc(  # noqa: F811
    game,  # noqa: F811
    traded,  # noqa: F811
    both,
    monkeypatch,
    limit,
):
    """扱える重さと、ほかの商社が使った後の輸入の割り当ては、どの圏で買っても同じ枠なので、それで
    縮んだ注文は 1 つ目の圏の詰まりに数えない（数えると、少ない枠を次の圏の高い荷に回す）。
    決済通貨で縮んだ注文は、その圏の詰まり。"""
    world, r, island, f, good, first = _plan_split(game, traded, (9_000, 9_000))
    bloc = blocs.find(world, first)
    unit = unit_weight(game.defs, good)
    if limit == "weight":
        used = sum(
            weight(game.defs, g, stock.total(f.stock, g))
            for g, item in traders.goods_of(f).items()
            if item.get("dir") == traders.EXPORT
        )
        room = used + 500 * unit // QUANTITY_SCALE
        capacity = traders.capacity
        monkeypatch.setattr(traders, "capacity", lambda c, x: room if x is f else capacity(c, x))
    r._allocate()
    if limit == "quota":  # 島のほかの商社が先に使った残り
        r.quota_left[(island.id, good)] = 500
    if limit == "money":
        key = (island.id, f.id, good, first)
        r.alloc[key] = trade_stage._Allocated(500, 0, 500, trade_stage.WHY_MONEY)
    got = _market(r, bloc, island, f, good)
    assert 0 < got <= 500
    bloc["supply"][good] = bloc["volume"][good] = got  # 売り切れ
    second = blocs.find(world, SECOND_ID)
    second["supply"][good], second["volume"][good] = 5_000, 0
    p = traders.Prospect(good, import_bloc=first, sources={first: BASIS, SECOND_ID: BASIS})
    r._keep_sources(island, {good: p})
    item = traders.entry(f, good)
    parts = traders.split_import(item, 1_000)
    if limit == "money":
        assert item[traders.SOURCES] == [[first, got], [SECOND_ID, 5_000]]
        assert parts == {first: got + 100, SECOND_ID: 900 - got}
    else:
        assert parts == {first: 1_000}


def test_the_quota_comes_back_only_for_split_orders(game, traded, both):  # noqa: F811
    """買えなかった分の輸入の割り当てを後の圏のために戻すのは、いくつもの圏に分けた注文だけ。"""
    world, r, island, f, good, first = _plan_split(game, traded, (300, 9_000), quota=500)
    r._allocate()
    bloc = blocs.find(world, first)
    key = (island.id, good)
    for split in (True, False):
        r.quota_left[key] = 500
        if not split:
            r.splits.clear()
        buys, _, bids, _ = r._bloc_orders(bloc, [island.id], good, {}, {})
        placed = [(o, b) for o, b in zip(buys, bids, strict=True) if b.facility is f]
        asked = sum(o.quantity for o, _ in placed)
        assert asked > 0
        r._keep_fills(bloc, good, placed, {})  # 1 つも約定しなかった
        assert r.quota_left[key] == (500 if split else 500 - asked)


def _run(game, world, turns):  # noqa: F811
    """turns ターン回し、いくつもの圏から買った（商社, 財, ターン）の数を返す。"""
    many = 0
    for _ in range(turns):
        for island in world.islands.values():
            queue_orders(island, plan_turn(island, game.defs, game.config, world.turn + 1))
        game.engine.run_turn(world)
        assert check(world) == []
        assert fxmoney.reconcile(world) == []
        for island in world.islands.values():
            for f in traders_of(island, game.config):
                for item in traders.goods_of(f).values():
                    rows = item.get(traders.SOURCES)
                    if rows:
                        assert not traders.is_planned(island)
                        assert item["dir"] == traders.IMPORT and rows[0][0] == item["bm"]
                        many += len(traders.split_import(item, max(1, item["m"]))) > 1
    return many


def test_an_overlapping_world_buys_from_two_blocs(game, traded, both):  # noqa: F811
    """圏の重なる世界で、注文が 2 つの圏に分かれるターンがあり、段の確かめと外貨の帳尻が合う。
    分かれ始めるターンは世界の育ち方で変わる（種 8 つで 3〜21 ターン目）ので、分かれるまで回す
    （TURNS の 10 倍は、分かれなくなった時に止めるための上限）。"""
    world = copy.deepcopy(traded[0])
    _overlap(world)
    assert any(_run(game, world, 1) > 0 for _ in range(10 * TURNS))
    _run(game, world, 1)  # 段の終わりに決めた分け方で注文を出すのは、次のターン


def test_a_world_with_one_bloc_is_unchanged(game, traded, both, monkeypatch):  # noqa: F811
    """どの島も圏が 1 つの世界（測りの標準の世界）では、入れても計算は 1 つも変わらない。"""
    old, new = copy.deepcopy(traded[0]), copy.deepcopy(traded[0])
    assert _run(game, new, TURNS) == 0
    monkeypatch.setitem(game.config.raw["trade"], "fresh_bloc_choice", False)
    monkeypatch.setitem(game.config.raw["trade"], "second_bloc_import", False)
    _run(game, old, TURNS)
    assert world_digest(old) == world_digest(new)


def test_the_first_turn_after_switching_off_does_not_split(game, traded, monkeypatch):  # noqa: F811
    """切に戻した最初のターンは、分ける圏が財に残っていても、注文を分けず、段の終わりに消える。"""
    monkeypatch.setitem(game.config.raw["trade"], "second_bloc_import", False)
    world, r, island, f, good, first = _plan_split(game, traded, (300, 9_000))
    item = traders.entry(f, good)
    assert r._import_parts(good, item, 1_000, None) == [(first, 1_000, 1_000)]
    r._allocate()
    assert not r.splits
    assert {bloc for _, _, g, bloc in r.alloc if g == good} <= {first}
    r._keep_sources(island, traders.prospects(island, game.defs, game.config))
    assert traders.SOURCES not in item
