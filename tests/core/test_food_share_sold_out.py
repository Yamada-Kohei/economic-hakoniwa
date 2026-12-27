"""MK-60（W-393）: 売れ残りが、取り分で止まった家計が買えた分だけだった食料を、希望価格の見直し
（MK-54）だけでなく、作る量（操業目標）と設備を増やす合図でも売り切れとみる切り替え
（market.food_share_sold_out）。

家計は売りに出た量の取り分（端は切り捨て。LB-20）までしか食料を頼まないので、足りない食料でも売り物が
1〜4 単位（1000 分の 1）残る。前は「売り切れていない」と見て、買いたい量が売りの 2〜12 倍あっても、
全力の 1% の漁港が作る量を増やさなかった（1 島の世界の種 19）。"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core import stock
from hakoniwa_core.modules import market as market_mod
from hakoniwa_core.modules.market import MISSED, SOLD_OUT, SOLD_OUT_LEFT, sales_seen
from hakoniwa_core.state import OWNER_PRIVATE, MarketRecord
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.units import QUANTITY_SCALE
from tests.core.test_finance import game as game  # noqa: F401  （試験の部品を使い回す）
from tests.core.test_finance import island_of, run
from tests.core.test_finance import warmed as warmed  # noqa: F401
from tests.core.test_food_unmet_signal import GOOD, hand_board
from tests.core.test_shortage_response import _two_camps

Q = QUANTITY_SCALE


def _switch(game, monkeypatch, enabled: bool) -> None:
    monkeypatch.setitem(game.config.get("market"), "food_share_sold_out", enabled)


@pytest.mark.parametrize(
    ("enabled", "extra", "spare", "seen"),
    [
        (True, Q, 6, True),  # 売れ残りの合計 6 が、ほかの層の使い残し 6 の内
        (False, Q, 6, False),  # 切: 希望価格だけが売り切れとみる（今までどおり）
        (True, Q, 5, False),  # 取り分では説明できない余り
        (True, 0, 0, False),  # 取り分で止まった家計がいない
    ],
)
def test_a_leftover_the_held_back_households_wanted_is_a_sell_out(
    game,  # noqa: F811
    monkeypatch,
    enabled,
    extra,
    spare,
    seen,
):
    """売れ残りが、取り分で止まった家計が買えた分の内なら、どの売り手も売り切れとみる（希望価格と同じ
    見方）。売れた量の記録は変えない。"""
    _switch(game, monkeypatch, enabled)
    sellers = [(2, 3 * Q, 3 * Q - 3), (2, 3 * Q, 3 * Q - 3)]
    factories, _ = hand_board(game, sellers, extra, spare)
    for f in factories:
        assert f.economy["sales"][GOOD] == [3 * Q, 3 * Q - 3, 0]
        assert (SOLD_OUT in f.economy) is seen
        assert sales_seen(f, GOOD) == (3 * Q, 3 * Q if seen else 3 * Q - 3, 0)


def test_a_seller_asking_above_the_price_has_not_sold_out(game, monkeypatch):  # noqa: F811
    """希望価格が約定価格より高くて売れ残った売り手は、同じ板の売り手が売り切れとみられても、売り切れ
    ではない。売れ残りのない売り手には印を付けない（もとから売り切れ）。"""
    _switch(game, monkeypatch, True)
    sellers = [(2, 3 * Q, 3 * Q - 1), (None, 3 * Q, 0), (2, Q, Q)]
    (cheap, dear, done), _ = hand_board(game, sellers, Q, 1)
    assert sales_seen(cheap, GOOD) == (3 * Q, 3 * Q, 0)
    assert SOLD_OUT not in dear.economy and sales_seen(dear, GOOD) == (3 * Q, 0, 3 * Q)
    assert SOLD_OUT not in done.economy and sales_seen(done, GOOD) == (Q, Q, 0)


def _camp(game, left: int, mark: bool, busy: bool = False):
    """買いたい量が売りの 2 倍ある市場に、全力の 1%（busy なら全力）で作った物を left 単位だけ残して
    売った、もうかる材木場。在庫は目安どおり（作る量が在庫では動かない）。mark なら、売り切れとみる
    印を付ける。"""
    world = generate_world(1, 3, game.config, game.defs)
    island, ctx, camp, _, full = _two_camps(game, world)
    island.facilities = [camp]
    made = full if busy else full // 100
    camp.owner = OWNER_PRIVATE
    camp.operating_rate = fac.ratio(made, full)
    camp.economy.update(
        target=camp.operating_rate, expected={"wood": made}, sales={"wood": [made, made - left, 0]}
    )
    held = round(made * market_mod.inventory_turns(ctx, "wood"))
    stock.add(camp.stock, "wood", held, ctx.turn, game.defs.goods)
    if mark:
        camp.economy[SOLD_OUT] = ["wood"]
    price = island.economy.prices["wood"]
    island.markets = [MarketRecord("wood", price, made - left, 2 * made, made)]
    return island, ctx, camp


@pytest.mark.parametrize("left", [2, 40])
def test_the_target_rises_as_if_everything_was_sold(game, left):  # noqa: F811
    """印があれば、端数が残っても、全部売れたときと同じだけ作る量を増やす。印がなければ、売れた量に
    合わせたまま（買いたい量が 2 倍あっても増やさない）。"""
    island, ctx, camp = _camp(game, 0, False)
    before = camp.economy["target"]
    sold_out = market_mod.operating_target(island, camp, ctx)
    assert sold_out > before
    island, ctx, camp = _camp(game, left, True)
    assert market_mod.operating_target(island, camp, ctx) == sold_out
    island, ctx, camp = _camp(game, left, False)
    assert market_mod.operating_target(island, camp, ctx) <= before


def test_a_busy_maker_records_missed_sales_despite_the_leftover(game):  # noqa: F811
    """全力で動く民営の施設の、設備を増やす合図（売り逃し）も同じ見方で残す。"""
    for left, mark, missed in ((0, False, True), (2, True, True), (2, False, False)):
        island, ctx, camp = _camp(game, left, mark, busy=True)
        market_mod.record_missed(island, camp, ctx)
        assert (camp.economy[MISSED][-1] > 0) is missed


def test_a_maker_who_sold_nothing_still_missed_what_the_held_back_wanted(game):  # noqa: F811
    """売りに出した量が少なくて、どの家計の取り分も 1 単位に届かず、1 つも売れなかったターンも、
    全部が取り分で止まった家計の買えた分なら、売り逃しを残す（割る方は、約定した 0 と売れ残りの
    合計。ネオンの見直し #9981）。"""
    for mark in (True, False):
        island, ctx, camp = _camp(game, 0, mark, busy=True)
        made = camp.economy["sales"]["wood"][0]
        camp.economy["sales"]["wood"] = [made, 0, 0]
        island.markets[0].volume = 0
        if mark:
            island.scratch[SOLD_OUT_LEFT] = {"wood": made}
        market_mod.record_missed(island, camp, ctx)
        assert (camp.economy[MISSED][-1] > 0) is mark


def test_makers_share_no_more_than_the_market_missed(game):  # noqa: F811
    """売り逃した量は、全部売れた作り手にも、取り分で止まった家計が買えた分を残した作り手にも、
    売りに出した量の割合で同じに分け、合計は市場で買えなかった量を超えない（残りを分母に足さないと、
    約定した 1.5 で 2 を割り、買えなかった量の 1.33 倍を分けてしまう）。"""
    world = generate_world(1, 3, game.config, game.defs)
    island, ctx, done, left, full = _two_camps(game, world)
    half = full // 2
    for camp, sold in ((done, full), (left, full - half)):
        camp.owner = OWNER_PRIVATE
        camp.operating_rate = fac.FULL
        camp.economy["sales"] = {"wood": [full, sold, 0]}
    left.economy[SOLD_OUT] = ["wood"]
    island.scratch[SOLD_OUT_LEFT] = {"wood": half}
    price, traded = island.economy.prices["wood"], 2 * full - half
    island.markets = [MarketRecord("wood", price, traded, traded + full, 2 * full)]
    for camp in (done, left):
        market_mod.record_missed(island, camp, ctx)
    assert [camp.economy[MISSED][-1] for camp in (done, left)] == [fac.FULL // 2, fac.FULL // 2]


def test_the_mark_lasts_one_turn(game, warmed):  # noqa: F811
    """印は売れた量の記録と同じく、次のターンの生産の段で消える（切に戻した後にも残らない）。"""
    world = copy.deepcopy(warmed)
    for island in world.islands.values():
        for f in island.facilities:
            f.economy[SOLD_OUT] = ["grain"]
    game.engine.run_turn(world)
    assert not any(SOLD_OUT in f.economy for i in world.islands.values() for f in i.facilities)


def test_a_squeezed_ranch_recovers_while_meat_is_short(game, warmed, monkeypatch):  # noqa: F811
    """ターンを通した形: 1% まで絞られた牧場は、買いたい量が売りの 2 倍以上ある間、売れ残りの端数が
    あっても作る量を増やし、切のときより早く戻る。"""
    targets = {}
    for enabled in (False, True):
        _switch(game, monkeypatch, enabled)
        world = copy.deepcopy(warmed)
        island = island_of(world, "market")
        (ranch,) = [f for f in island.facilities if f.kind == "ranch"]
        ranch.economy["target"] = 10
        ranch.economy["expected"]["meat"] = fac.scale(fac.outputs_of(game.defs, ranch)["meat"], 10)
        ranch.stock.clear()
        run(game, world, 5)
        record = next(m for m in island.markets if m.good == "meat")
        assert record.volume < record.supply < record.demand / 2  # 端数を残したまま足りない
        assert ("meat" in ranch.economy.get(SOLD_OUT, ())) is enabled
        # 売れたとみた売れ残りは、売り逃しを分けるときの分母にも足す
        left = record.supply - record.volume if enabled else 0
        assert island.scratch.get(SOLD_OUT_LEFT, {}).get("meat", 0) == left
        targets[enabled] = ranch.economy["target"]
    assert targets[True] > targets[False] * 1.2
