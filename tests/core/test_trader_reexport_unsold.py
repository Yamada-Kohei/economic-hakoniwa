"""島に買い手のいない輸入の荷を、商社が全部輸出し直す荷に替える。

trade.reexport_unsold_imports（FX-105、台帳 C4）。持ちすぎの値下げと輸出し直し（FX-64）は持ちすぎの
線を超えた分だけを輸出し直し、線の内の分は島で売るつもりで残す。綿の繊維工場が去って島の買い手が
いなくなると、線の内の分は 36 ターンの廃棄（trade.dispose_write_off）まで残り、荷を持つ間は向きを
変えないので、島の綿花の余りに輸出の買い手がつかず値段が初めの 0.2 倍を割った（記録だけの回し
cotton-crash-1220）。入なら、島の市場に買い手のいないターンが荷を持ったまま trade.clearance_turns
続いた財は、手元の荷を全部輸出し直す荷にする。
"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core import stock
from hakoniwa_core.game import load_game
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.state.model import PRICE_QUOTE, MarketRecord
from hakoniwa_core.trade import traders
from tests.core.test_trade import run

GOOD = "cotton"
HOME = 100  # 島の値段（下がりきった綿花）
HELD = 5_000
ISLAND = 25_000  # 島の売り手（農場）が売りに出した綿花


@pytest.fixture(scope="module")
def game():
    return load_game()


@pytest.fixture(scope="module")
def base(game):
    world = generate_world(1, 6, game.config, game.defs)
    run(game, world, 30)
    return world


@pytest.fixture
def switched_on(game, monkeypatch):
    """向きの替わる荷の売り切り（FX-121）は切にする。入だと、ここで持たせる荷（輸入が引き合わず輸出が
    引き合う）は、買い手のいないターンを数え終わる前に輸出し直す荷になる（その試験は
    test_trader_leftover.py の test_without_buyers_it_goes_to_the_bloc_at_once）。"""
    monkeypatch.setitem(game.config.raw["trade"], "reexport_unsold_imports", True)
    monkeypatch.setitem(game.config.raw["trade"], "clear_leftover_cargo", False)


def unsold(world, game, monkeypatch, *, demand=0, import_bloc=1, export_bloc=1):
    """市場経済の島の商社に、島で売れない輸入の綿花を持たせる。島の売り手（農場）は綿花 ISLAND を
    売りに出して売れ残り（買い手なし）、圏へ輸出すれば引き合う（輸入は引き合わない）。"""
    for island in world.islands.values():
        if island.regime["economy"] == "planned":
            continue
        found = traders.traders_of(island, game.config, world.turn)
        if not found:
            continue
        f = found[0]
        traders.goods_of(f).clear()
        f.stock.clear()
        stock.add(f.stock, GOOD, HELD, world.turn, game.defs.goods)
        item = traders.entry(f, GOOD)
        item.update(dir=traders.IMPORT, m=0, held=[HELD, HELD * HOME * 3], bm=import_bloc)
        island.economy.prices[GOOD] = HOME
        island.markets = [r for r in island.markets if r.good != GOOD]
        island.markets.append(MarketRecord(GOOD, HOME, 0, demand, ISLAND + HELD, PRICE_QUOTE))
        # 商社の売り（手元の荷）は島の売り手に数えない（home_supply）
        island.scratch[traders.FOREIGN_SUPPLY] = {GOOD: (HELD, 0)}
        prospect = traders.Prospect(
            GOOD,
            export_bloc=export_bloc,
            export_currency=island.id,
            export_limit=HOME * 5,
            import_bloc=import_bloc,
            import_currency=island.id,
            import_price=HOME * 3,
            import_limit=HOME,  # 島の値段では輸入が引き合わない
        )
        monkeypatch.setattr(traders, "prospects", lambda *a, p=prospect, **k: {GOOD: p})
        return island, f, item
    raise AssertionError("市場経済の島に商社がない")


def turns(game, world, island, n):
    for i in range(n):
        island.stats.clear()
        traders.update_targets(island, game.defs, game.config, {}, {}, world.turn + i)


def test_switch_is_on_by_default(game):
    assert game.config.get("trade.reexport_unsold_imports") is True


def test_switched_off_the_stock_waits_on_the_island(game, base, monkeypatch):
    """切なら前のまま: 島に買い手がいなくても輸出し直す荷にせず、数えもしない（状態を書かない）。"""
    monkeypatch.setitem(game.config.get("trade"), "reexport_unsold_imports", False)
    world = copy.deepcopy(base)
    island, f, item = unsold(world, game, monkeypatch)
    turns(game, world, island, 5)
    assert item["dir"] == traders.IMPORT
    assert traders.REEXPORT not in item and traders.NO_BUYERS not in item


def test_no_buyers_for_clearance_turns_reexports_the_whole_stock(
    game, base, monkeypatch, switched_on
):
    world = copy.deepcopy(base)
    clearance = game.config.get("trade.clearance_turns")
    island, f, item = unsold(world, game, monkeypatch)
    item[traders.OUTLET] = {"turns": 2, "line": 1_000}  # 持ちすぎの値下げの途中
    turns(game, world, island, clearance - 1)
    assert item[traders.NO_BUYERS] == clearance - 1
    assert traders.REEXPORT not in item
    turns(game, world, island, 1)
    # 持ちすぎの線の内の分も含めて、手元の荷の全部を荷を買った圏で輸出し直す
    assert item[traders.REEXPORT] == HELD
    assert item[traders.REEXPORT_BLOC] == 1
    assert item[traders.REEXPORT_AGE] == 0
    assert traders.OUTLET not in item
    # 向きは荷がある間は輸入のまま（輸出補助は付かない）、仕入れ値も変えない
    assert item["dir"] == traders.IMPORT
    assert item["held"] == [HELD, HELD * HOME * 3]


def test_reexported_stock_is_not_offered_on_the_island(game, base, monkeypatch, switched_on):
    world = copy.deepcopy(base)
    island, f, item = unsold(world, game, monkeypatch)
    turns(game, world, island, game.config.get("trade.clearance_turns"))
    orders = traders.home_orders(island, game.defs, game.config, world.turn)
    assert not [o for o in orders if o.facility is f and o.good == GOOD]


def test_later_arrivals_join_and_the_bloc_clock_keeps_running(game, base, monkeypatch, switched_on):
    """替えた後に着いた荷も輸出し直す荷に足す。圏で売れなかったターン（keep_reexport）は数え直さない。"""
    world = copy.deepcopy(base)
    island, f, item = unsold(world, game, monkeypatch)
    turns(game, world, island, game.config.get("trade.clearance_turns"))
    stock.add(f.stock, GOOD, 1_000, world.turn, game.defs.goods)
    turns(game, world, island, 1)
    assert item[traders.REEXPORT] == HELD + 1_000
    assert item[traders.REEXPORT_AGE] == 1


def test_a_buyer_resets_the_count(game, base, monkeypatch, switched_on):
    world = copy.deepcopy(base)
    clearance = game.config.get("trade.clearance_turns")
    island, f, item = unsold(world, game, monkeypatch)
    turns(game, world, island, clearance - 1)
    island.markets[-1].demand = 10  # 島に買い手が出た（商社から買わなくても）
    turns(game, world, island, 1)
    assert traders.NO_BUYERS not in item
    island.markets[-1].demand = 0
    turns(game, world, island, clearance - 1)
    assert traders.REEXPORT not in item


def test_without_island_sellers_the_stock_waits(game, base, monkeypatch, switched_on):
    """島の売り手が売りに出していない財（買い手の来ない月もある機械や鋼材など）は替えない。荷は前の
    まま FX-20 の値下げと廃棄を待つ（次の買い手の前に圏へ出して積み直す行ったり来たりをしない）。
    市場の記録の無い財も同じ（島の売り手がいない）。"""
    world = copy.deepcopy(base)
    clearance = game.config.get("trade.clearance_turns")
    island, f, item = unsold(world, game, monkeypatch)
    island.markets[-1].supply = HELD  # 売りは商社の荷だけ
    turns(game, world, island, clearance + 1)
    assert traders.REEXPORT not in item and traders.NO_BUYERS not in item
    island.markets = [r for r in island.markets if r.good != GOOD]
    turns(game, world, island, clearance + 1)
    assert traders.REEXPORT not in item and traders.NO_BUYERS not in item


def test_island_sellers_leaving_reset_the_count(game, base, monkeypatch, switched_on):
    world = copy.deepcopy(base)
    clearance = game.config.get("trade.clearance_turns")
    island, f, item = unsold(world, game, monkeypatch)
    turns(game, world, island, clearance - 1)
    island.markets[-1].supply = HELD  # 島の売り手が売りに出さなかった
    turns(game, world, island, 1)
    assert traders.NO_BUYERS not in item
    island.markets[-1].supply = ISLAND + HELD
    turns(game, world, island, clearance - 1)
    assert traders.REEXPORT not in item
    turns(game, world, island, 1)
    assert item[traders.REEXPORT] == HELD


def test_nowhere_to_sell_keeps_the_stock(game, base, monkeypatch, switched_on):
    """輸出し直す圏（荷を買った圏も輸出の見込みの圏も）がなければ替えない。"""
    world = copy.deepcopy(base)
    island, f, item = unsold(world, game, monkeypatch, import_bloc=None, export_bloc=None)
    turns(game, world, island, 4)
    assert traders.REEXPORT not in item


def test_export_cargo_is_left_alone(game, base, monkeypatch, switched_on):
    """輸出の向きの荷（島で買って圏へ送る荷）は、島に買い手がいなくても輸出し直す荷にしない（輸出の
    荷の島の買いたい量はふつう 0）。輸入の向きのときの数え残りも消す。"""
    world = copy.deepcopy(base)
    island, f, item = unsold(world, game, monkeypatch)
    item["dir"] = traders.EXPORT
    item[traders.NO_BUYERS] = 2
    turns(game, world, island, game.config.get("trade.clearance_turns") + 1)
    assert item["dir"] == traders.EXPORT
    assert traders.REEXPORT not in item and traders.NO_BUYERS not in item


def test_unsold_in_the_bloc_too_is_marked_again(game, base, monkeypatch, switched_on):
    """圏でも 2 × clearance_turns 売れずに keep_reexport が島へ戻した荷も、島に買い手がいなければ
    同じターンのうちに替え直す（島に出しても売れないので、圏に出し続ける）。"""
    world = copy.deepcopy(base)
    clearance = game.config.get("trade.clearance_turns")
    island, f, item = unsold(world, game, monkeypatch)
    turns(game, world, island, clearance)
    turns(game, world, island, 2 * clearance - 1)
    assert item[traders.REEXPORT_AGE] == 2 * clearance - 1
    turns(game, world, island, 1)  # keep_reexport が外し、同じターンに替え直す
    assert item[traders.REEXPORT] == HELD
    assert item[traders.REEXPORT_AGE] == 0


def test_planned_islands_keep_their_way(game, base, monkeypatch, switched_on):
    """計画経済の島の商社は前のまま（売れ残りは輸出の計画と F8 で輸出する）。"""
    world = copy.deepcopy(base)
    island, f, item = unsold(world, game, monkeypatch)
    monkeypatch.setattr(traders, "is_planned", lambda island: True)
    turns(game, world, island, 4)
    assert traders.REEXPORT not in item and traders.NO_BUYERS not in item


def test_once_the_stock_is_gone_the_trader_exports_the_island_surplus(
    game, base, monkeypatch, switched_on
):
    """輸出し直した荷が圏で売れて手元が空になれば、いつもの決まりで向きを見直し、島の売り手の余りを
    輸出に買う（向きの鍵は荷がなくなって外れる）。"""
    world = copy.deepcopy(base)
    island, f, item = unsold(world, game, monkeypatch)
    turns(game, world, island, game.config.get("trade.clearance_turns"))
    f.stock.clear()  # 圏で売り切った
    item["held"] = [0, 0]
    turns(game, world, island, 1)
    assert item["dir"] == traders.EXPORT
    assert item["x"] > 0
    assert traders.REEXPORT not in item and traders.NO_BUYERS not in item


def test_a_far_bloc_is_passed_over_for_the_member_bloc(game, base, monkeypatch, switched_on):
    """圏の外から買う道（W-324。trade.far_import）で荷を買う圏が入っていない圏でも、輸出し直す圏には
    入っている圏（輸出の見込みの圏）を選ぶ（#9659。圏の外の島は圏の市場で買うだけで売らない）。"""
    world = copy.deepcopy(base)
    island, f, item = unsold(world, game, monkeypatch, import_bloc=2, export_bloc=1)
    traders.island_state(island)[traders.FAR] = {"2": {}}
    turns(game, world, island, game.config.get("trade.clearance_turns"))
    assert item[traders.REEXPORT] == HELD
    assert item[traders.REEXPORT_BLOC] == 1


def test_only_a_far_bloc_keeps_the_stock(game, base, monkeypatch, switched_on):
    """入っている圏に輸出し直す先がなければ（荷を買う圏が圏の外だけ）、替えない。"""
    world = copy.deepcopy(base)
    island, f, item = unsold(world, game, monkeypatch, import_bloc=2, export_bloc=None)
    traders.island_state(island)[traders.FAR] = {"2": {}}
    turns(game, world, island, game.config.get("trade.clearance_turns") + 1)
    assert traders.REEXPORT not in item and traders.REEXPORT_BLOC not in item


def test_the_best_export_bloc_comes_before_the_import_bloc(game, base, monkeypatch, switched_on):
    """2 つの圏に入った島は、荷を買う圏（売り手のいる安い圏）より輸出の見込みの一番よい圏で輸出し
    直す（#9659。売れずに戻った荷を、買い手のつかない安い圏へ出し直し続けない）。"""
    world = copy.deepcopy(base)
    island, f, item = unsold(world, game, monkeypatch, import_bloc=1, export_bloc=2)
    traders.island_state(island).setdefault("blocs", {})["2"] = {}  # 2 つ目の圏にも入っている
    turns(game, world, island, game.config.get("trade.clearance_turns"))
    assert item[traders.REEXPORT_BLOC] == 2


@pytest.mark.parametrize("on", [True, False])
def test_a_bloc_the_island_is_not_in_is_replaced(game, base, monkeypatch, on):
    """輸出し直している圏が入っていない圏（島が圏を抜けたなど）なら、入っている圏に替え、圏で売れ
    なかったターン数を数え直す。切でも、持ちすぎの分の輸出し直し（FX-64）で同じにする（W-388）。"""
    monkeypatch.setitem(game.config.raw["trade"], "reexport_unsold_imports", on)
    world = copy.deepcopy(base)
    island, f, item = unsold(world, game, monkeypatch)
    clearance = game.config.get("trade.clearance_turns")
    item.update({traders.REEXPORT: HELD, traders.REEXPORT_BLOC: 2, traders.REEXPORT_AGE: 3})
    item[traders.NO_BUYERS] = clearance  # 島に買い手のいないターンは数え終わっている
    turns(game, world, island, 1)
    assert item[traders.REEXPORT] == HELD
    assert item[traders.REEXPORT_BLOC] == 1
    assert item[traders.REEXPORT_AGE] == 0
    # 入っている圏で輸出し直している間は、その圏のまま（圏で売れなかったターンも数え続ける）
    turns(game, world, island, 1)
    assert item[traders.REEXPORT_BLOC] == 1
    assert item[traders.REEXPORT_AGE] == 1


def test_sold_out_in_the_bloc_the_old_bloc_is_forgotten(game, base, monkeypatch, switched_on):
    """圏で輸出し直す荷を売り切ると、圏の段は REEXPORT だけを外す（_settle_bloc）。入なら、残った
    輸出し直す圏と圏で売れなかったターン数も消し、後から着いた荷は同じターンのうちに替え直す。"""
    world = copy.deepcopy(base)
    island, f, item = unsold(world, game, monkeypatch)
    turns(game, world, island, game.config.get("trade.clearance_turns"))
    item[traders.REEXPORT_AGE] = 2
    stock.take(f.stock, GOOD, HELD)  # 圏で売り切った（_settle_bloc と同じく REEXPORT だけを外す）
    item.pop(traders.REEXPORT)
    item["held"] = [0, 0]
    turns(game, world, island, 1)
    assert traders.REEXPORT_BLOC not in item and traders.REEXPORT_AGE not in item
    # 売り切った後に荷が着いても、島に買い手がいなければすぐ輸出し直す（圏で売れなかったターンは
    # 0 から）
    world2 = copy.deepcopy(base)
    island, f, item = unsold(world2, game, monkeypatch)
    turns(game, world2, island, game.config.get("trade.clearance_turns"))
    item[traders.REEXPORT_AGE] = 2
    item.pop(traders.REEXPORT)
    stock.take(f.stock, GOOD, HELD - 1_000)  # 圏で HELD − 1,000 を売り、1,000 が後から着いた
    turns(game, world2, island, 1)
    assert item[traders.REEXPORT] == 1_000
    assert item[traders.REEXPORT_BLOC] == 1
    assert item[traders.REEXPORT_AGE] == 0
