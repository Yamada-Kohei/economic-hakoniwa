"""MK-60（W-393）: 売れ残りが、取り分で止まった家計が買えた分だけだった食料を、希望価格の見直し
（MK-54）だけでなく、作る量（操業目標）の見直しでも売り切れとみる切り替え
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
from hakoniwa_core.modules.market import MISSED, SOLD_OUT, sales_seen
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


def test_switch_is_on_by_default(game):  # noqa: F811
    assert market_mod.food_share_sold_out_on(game.config)


def _seen(f) -> tuple[int, int, int]:
    """施設の印のとおりにみた、売りに出した量・売れたとみる量・値段で売れなかった量。"""
    return sales_seen(f, GOOD, f.economy.get(SOLD_OUT, ()))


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
        assert _seen(f) == (3 * Q, 3 * Q if seen else 3 * Q - 3, 0)


def test_a_seller_asking_above_the_price_has_not_sold_out(game, monkeypatch):  # noqa: F811
    """希望価格が約定価格より高くて売れ残った売り手は、同じ板の売り手が売り切れとみられても、売り切れ
    ではない。売れ残りのない売り手には印を付けない（もとから売り切れ）。"""
    _switch(game, monkeypatch, True)
    sellers = [(2, 3 * Q, 3 * Q - 1), (None, 3 * Q, 0), (2, Q, Q)]
    (cheap, dear, done), _ = hand_board(game, sellers, Q, 1)
    assert _seen(cheap) == (3 * Q, 3 * Q, 0)
    assert SOLD_OUT not in dear.economy and _seen(dear) == (3 * Q, 0, 3 * Q)
    assert SOLD_OUT not in done.economy and _seen(done) == (Q, Q, 0)


def _camp(game, left: int, mark: bool, rate: int = 10):
    """買いたい量が売りの 2 倍ある市場に、全力の 1000 分の rate（決めなければ 1%）で作った物を left
    単位だけ残して売った、もうかる材木場。在庫は目安どおり（作る量が在庫では動かない）。mark なら、
    売り切れとみる印を付ける。"""
    world = generate_world(1, 3, game.config, game.defs)
    island, ctx, camp, _, full = _two_camps(game, world)
    island.facilities = [camp]
    made = full * rate // fac.FULL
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


def _raised(game, mark: bool, rate: int) -> tuple[int, dict[str, int]]:
    """在庫を持っていない、全力の 1000 分の rate で動く材木場の、次の操業目標と売れ行きの見込み。"""
    island, ctx, camp = _camp(game, 2, mark, rate)
    camp.stock.clear()
    return market_mod.operating_target(island, camp, ctx), dict(camp.economy["expected"])


def test_a_slowly_refilling_maker_still_takes_the_sell_out_step(game):  # noqa: F811
    """在庫を目安へ戻す分だけで少しずつ増えている作り手も、買いたい量が 2 倍あれば、売り切れとみて
    増やす（少しでも増えていれば印を使わない形では、全力の 7% の漁港が 1 か月に 0.4 点ずつしか
    増えなかった。1 島の世界の種 2）。上げるのは全力の target_step 分まで。"""
    step = round(game.config.get("market")["target_step"] * fac.FULL)
    slow, _ = _raised(game, False, 50)
    raised, _ = _raised(game, True, 50)
    assert 50 < slow < raised <= 50 + step


def test_the_extra_raise_stops_at_one_step(game):  # noqa: F811
    """売り切れとみて決め直した目標が、全力の target_step 分より多く上がるなら、上げるのは
    target_step 分で止める（頭打ちが本当に効く形。ネオンの見直し #10125）。"""
    step = round(game.config.get("market")["target_step"] * fac.FULL)
    island, ctx, camp = _camp(game, 2, True, 100)
    camp.stock.clear()
    as_sold_out, _, _ = market_mod._target_from_sales(island, camp, ctx, camp.economy[SOLD_OUT])
    assert as_sold_out > 100 + step
    plain, _ = _raised(game, False, 100)
    raised, _ = _raised(game, True, 100)
    assert plain < raised == 100 + step


def test_a_maker_already_refilling_its_stock_gets_no_extra_push(game):  # noqa: F811
    """在庫を目安へ戻す分でもう target_step 分以上増やす作り手には、印の上積みを重ねない（日持ちする
    食べ物は、在庫を戻す分がもう増やす合図。重ねる形では、食品工場の利益が 3 割あまり減った。
    ネオンの見直し #10057）。売れ行きの見込みも、そのまま見た方にする。"""
    step = round(game.config.get("market")["target_step"] * fac.FULL)
    plain = _raised(game, False, 500)
    assert plain[0] >= 500 + step
    assert _raised(game, True, 500) == plain


def test_the_mark_does_not_push_new_capacity(game):  # noqa: F811
    """設備を増やす合図（売り逃し）は印を見ない: 全力で動く民営の施設も、売り物が少しでも残った
    ターンは 0（合図にも使うと、魚の不足は減らず、食品工場の利益が減った。w393-push-1227）。"""
    for left, mark, missed in ((0, False, True), (2, True, False), (2, False, False)):
        island, ctx, camp = _camp(game, left, mark, fac.FULL)
        market_mod.record_missed(island, camp, ctx)
        assert (camp.economy[MISSED][-1] > 0) is missed


@pytest.mark.parametrize("enabled", [False, True])
def test_the_mark_lasts_one_turn(game, warmed, monkeypatch, enabled):  # noqa: F811
    """印は売れた量の記録と同じく、次のターンの生産の段で消える（切に戻した後にも残らない）。
    入のときに残るのは、そのターンの売れ方で新しく付いた印だけ。"""
    _switch(game, monkeypatch, enabled)
    world = copy.deepcopy(warmed)
    for island in world.islands.values():
        for f in island.facilities:
            f.economy[SOLD_OUT] = ["前のターンの印"]
    game.engine.run_turn(world)
    marks = [
        f.economy[SOLD_OUT]
        for i in world.islands.values()
        for f in i.facilities
        if SOLD_OUT in f.economy
    ]
    assert not any("前のターンの印" in m for m in marks)
    assert enabled or not marks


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
        run(game, world, 4)  # 5 ターン目には、入の売りが買いたい量の半分を超える
        record = next(m for m in island.markets if m.good == "meat")
        assert record.volume < record.supply < record.demand / 2  # 端数を残したまま足りない
        assert ("meat" in ranch.economy.get(SOLD_OUT, ())) is enabled
        targets[enabled] = ranch.economy["target"]
    # 上積みは 1 ターンに 1 段までなので、差は試しの世界の様子で変わる。1 段の 4 分の 1 はある
    step = round(game.config.get("market")["target_step"] * fac.FULL)
    assert targets[True] >= targets[False] + step // 4
