"""留守を預かる政府の、契約の申し込みへの返事（hakoniwa_core/trade/caretaker.py。FX-100、
2026-12-19、公開世界の掲示板 t/25 #149）。

休止中の国（印 ``inactive``）と持ち主のいない国（印 ``unattended``）に届いた二国間契約の申し込みに、
貿易の段で全島の契約の命令を済ませた後、そのターンのうちに受けるか断るかを決める。
"""

from __future__ import annotations

import copy
from dataclasses import replace

from hakoniwa_core.autoplan import plan_turn, queue_orders
from hakoniwa_core.state import ORDER_PENDING, MarketRecord
from hakoniwa_core.trade import caretaker, contracts
from tests.core.test_finance import game as game  # noqa: F401  （試験の部品を使い回す）
from tests.core.test_finance import warmed as warmed  # noqa: F401

AWAY = 1  # 留守の国（市場経済）
OTHER = 2  # 申し込む国（混合経済）
THIRD = 3  # もう 1 つの申し込む国（計画経済）
NOTE_HEAD = "（留守を預かる政府）"


def _fresh(warmed, mark="inactive"):
    """温めた世界の写しで、留守の国に印を付ける（mark が None なら付けない）。前の月から繰り越した
    命令は外す（試験が並べた命令が先に行政力を取られないように）。"""
    world = copy.deepcopy(warmed)
    for island in world.islands.values():
        island.orders = [o for o in island.orders if o.status != ORDER_PENDING]
    if mark is not None:
        world.islands[AWAY].ext[mark] = True
    return world


def _market(island, good, demand, volume, supply):
    """そのターンの市場の記録を、試験の形に置き換える（量は 1000 分の 1 単位）。"""
    island.markets = [r for r in island.markets if r.good != good]
    island.markets.append(MarketRecord(good, island.economy.prices[good], volume, demand, supply))


def _offer(world, frm, side, good, qty, factor=1.0, turns=12, indefinite=False):
    """frm の国から留守の国へ申し込む（side は申し込む国の向き。値段は留守の国の通貨の相場の
    factor 倍）。"""
    price = int(world.islands[AWAY].economy.prices[good] * factor)
    payload = {
        "partner": AWAY,
        "side": side,
        "good": good,
        "quantity": qty,
        "price": price,
        "currency": AWAY,
        "turns": None if indefinite else turns,
        "indefinite": indefinite,
    }
    assert contracts.propose(world, world.islands[frm], payload, world.turn + 1) is None
    return contracts.contracts(world)[-1]


def _reply(game, world, config=None):  # noqa: F811
    return caretaker.reply(
        world,
        game.defs,
        config or game.config,
        world.turn + 1,
        game.config.get("trade.contract_cancel_turns"),
    )


def _note(c):
    return c["notes"][-1]["text"]


# --- 受ける・断る --------------------------------------------------------------------------------


def test_buys_what_is_short_and_tells_the_partner_why(game, warmed):  # noqa: F811
    world = _fresh(warmed)
    _market(world.islands[AWAY], "wood", demand=10_000, volume=4_000, supply=4_000)
    c = _offer(world, OTHER, "sell", "wood", 5.0)
    world.islands[OTHER].log.clear()
    assert _reply(game, world) == 1
    assert c["state"] == contracts.ACTIVE and c["start"] == world.turn + 2
    assert c["caretaker"] == AWAY
    assert c["notes"][-1]["by"] == AWAY
    assert _note(c).startswith(NOTE_HEAD) and "木材" in _note(c)
    kinds = [e.kind for e in world.islands[OTHER].log]
    assert "contract_started" in kinds and "contract_note" in kinds


def test_declines_to_buy_what_is_not_short(game, warmed):  # noqa: F811
    world = _fresh(warmed)
    _market(world.islands[AWAY], "wood", demand=100_000, volume=100_000, supply=120_000)
    c = _offer(world, OTHER, "sell", "wood", 5.0)
    world.islands[OTHER].log.clear()
    _reply(game, world)
    assert c["state"] == contracts.ENDED and c["caretaker"] == AWAY
    assert "足りている" in _note(c)
    assert "contract_declined" in [e.kind for e in world.islands[OTHER].log]


def test_does_not_counter_but_says_what_to_change(game, warmed):  # noqa: F811
    world = _fresh(warmed)
    _market(world.islands[AWAY], "wood", demand=10_000, volume=4_000, supply=4_000)
    c = _offer(world, OTHER, "sell", "wood", 5.0, factor=3.0)
    before = len(contracts.contracts(world))
    _reply(game, world)
    assert c["state"] == contracts.ENDED
    assert "値段" in _note(c)
    assert len(contracts.contracts(world)) == before  # 条件を変えて申し込み直さない


def test_sells_spare_goods_at_the_market_price(game, warmed):  # noqa: F811
    world = _fresh(warmed)
    _market(world.islands[AWAY], "wood", demand=10_000, volume=10_000, supply=30_000)
    c = _offer(world, OTHER, "buy", "wood", 5.0)
    _reply(game, world)
    assert c["state"] == contracts.ACTIVE and c["seller"] == AWAY


def test_declines_indefinite_and_long_contracts(game, warmed):  # noqa: F811
    world = _fresh(warmed)
    _market(world.islands[AWAY], "wood", demand=10_000, volume=4_000, supply=4_000)
    _market(world.islands[AWAY], "steel", demand=10_000, volume=4_000, supply=4_000)
    forever = _offer(world, OTHER, "sell", "wood", 5.0, indefinite=True)
    longest = game.config.get("trade.caretaker_max_turns")
    long = _offer(world, THIRD, "sell", "steel", 1.0, turns=longest + 1)
    _reply(game, world)
    assert forever["state"] == contracts.ENDED and "無期限" in _note(forever)
    assert long["state"] == contracts.ENDED and f"{longest} ターン" in _note(long)


def test_takes_only_the_best_price_when_offers_compete(game, warmed):  # noqa: F811
    world = _fresh(warmed)
    _market(world.islands[AWAY], "wood", demand=10_000, volume=4_000, supply=4_000)
    dear = _offer(world, OTHER, "sell", "wood", 2.0, factor=1.05)
    cheap = _offer(world, THIRD, "sell", "wood", 2.0, factor=0.95)
    _reply(game, world)
    assert cheap["state"] == contracts.ACTIVE
    assert dear["state"] == contracts.ENDED and "もう契約で買っている" in _note(dear)


def test_does_not_add_a_second_contract_for_the_same_good(game, warmed):  # noqa: F811
    world = _fresh(warmed)
    _market(world.islands[AWAY], "wood", demand=10_000, volume=4_000, supply=4_000)
    first = _offer(world, OTHER, "sell", "wood", 2.0)
    _reply(game, world)
    assert first["state"] == contracts.ACTIVE
    second = _offer(world, THIRD, "sell", "wood", 2.0)
    _reply(game, world)
    assert second["state"] == contracts.ENDED and "もう契約で買っている" in _note(second)


def test_buy_and_sell_offers_for_one_good_keep_the_side_that_fits(game, warmed):  # noqa: F811
    world = _fresh(warmed)
    _market(world.islands[AWAY], "wood", demand=10_000, volume=4_000, supply=4_000)
    to_buy = _offer(world, OTHER, "sell", "wood", 2.0)  # 留守の国が買う
    to_sell = _offer(world, THIRD, "buy", "wood", 2.0)  # 留守の国が売る
    _reply(game, world)
    assert to_buy["state"] == contracts.ACTIVE
    assert to_sell["state"] == contracts.ENDED and "足りないため、売りません" in _note(to_sell)


def test_does_not_sell_food_while_food_is_short(game, warmed):  # noqa: F811
    world = _fresh(warmed)
    island = world.islands[AWAY]
    for good in ("grain", "fish", "food", "meat"):
        _market(island, good, demand=10_000, volume=10_000, supply=10_000)
    _market(island, "grain", demand=10_000, volume=10_000, supply=40_000)  # 穀物は余っている
    _market(island, "food", demand=20_000, volume=10_000, supply=10_000)  # 食品は足りない
    c = _offer(world, OTHER, "buy", "grain", 1.0)
    _reply(game, world)
    assert c["state"] == contracts.ENDED and "食べ物" in _note(c)


def test_no_port_declines_goods_carried_by_ship(game, warmed, monkeypatch):  # noqa: F811
    world = _fresh(warmed)
    _market(world.islands[AWAY], "wood", demand=10_000, volume=4_000, supply=4_000)
    monkeypatch.setattr(caretaker, "port_of", lambda island, config: None)
    monkeypatch.setattr(caretaker, "lighters", lambda island, config: 0)
    c = _offer(world, OTHER, "sell", "wood", 2.0)
    _reply(game, world)
    assert c["state"] == contracts.ENDED and "港がない" in _note(c)


def test_declines_a_partner_that_keeps_breaking_contracts(game, warmed):  # noqa: F811
    world = _fresh(warmed)
    _market(world.islands[AWAY], "wood", demand=10_000, volume=4_000, supply=4_000)
    turn = world.turn
    for n in range(3):  # 相手が期間の途中で解約した契約が 3 つ残っている
        contracts.contracts(world).append(
            {
                "id": 9_000 + n,
                "seller": OTHER,
                "buyer": AWAY,
                "proposer": OTHER,
                "good": "steel",
                "qty": 1_000,
                "price": 1,
                "currency": AWAY,
                "turns": 12,
                "indefinite": False,
                "state": contracts.ENDED,
                "created": turn - 10,
                "start": turn - 9,
                "end": turn - 2,
                "delivered": 0,
                "paid": 0,
                "short": 0,
                "cancelled_by": OTHER,
            }
        )
    c = _offer(world, OTHER, "sell", "wood", 2.0)
    _reply(game, world)
    assert c["state"] == contracts.ENDED and "約束" in _note(c)


# --- どの国に効くか ------------------------------------------------------------------------


def test_the_ownerless_mark_works_like_the_inactive_mark(game, warmed):  # noqa: F811
    world = _fresh(warmed, mark=caretaker.UNATTENDED)
    _market(world.islands[AWAY], "wood", demand=10_000, volume=4_000, supply=4_000)
    c = _offer(world, OTHER, "sell", "wood", 5.0)
    assert _reply(game, world) == 1
    assert c["state"] == contracts.ACTIVE and c["caretaker"] == AWAY


def test_nothing_happens_without_a_mark_or_with_the_switch_off(game, warmed):  # noqa: F811
    world = _fresh(warmed, mark=None)
    _market(world.islands[AWAY], "wood", demand=10_000, volume=4_000, supply=4_000)
    c = _offer(world, OTHER, "sell", "wood", 5.0)
    assert _reply(game, world) == 0 and c["state"] == contracts.PROPOSED
    world.islands[AWAY].ext["inactive"] = True
    raw = copy.deepcopy(game.config.raw)
    raw["trade"]["caretaker_contracts"] = False
    assert _reply(game, world, replace(game.config, raw=raw)) == 0
    assert c["state"] == contracts.PROPOSED and "caretaker" not in c


def test_the_proposing_side_is_never_answered_for(game, warmed):  # noqa: F811
    """留守の国が休止の前に出した申し込みには、留守の政府は返事をしない（相手の返事を待つ）。"""
    world = _fresh(warmed, mark=None)
    payload = {
        "partner": OTHER,
        "side": "sell",
        "good": "wood",
        "quantity": 1.0,
        "price": world.islands[AWAY].economy.prices["wood"],
        "currency": AWAY,
        "turns": 12,
    }
    assert contracts.propose(world, world.islands[AWAY], payload, world.turn + 1) is None
    mine = contracts.contracts(world)[-1]
    world.islands[AWAY].ext["inactive"] = True
    assert _reply(game, world) == 0 and mine["state"] == contracts.PROPOSED


# --- ターンを通す --------------------------------------------------------------------------


def test_answers_within_the_turn_the_offer_arrives(game, warmed):  # noqa: F811
    world = _fresh(warmed)
    proposal = {
        "partner": AWAY,
        "side": "sell",
        "good": "wood",
        "quantity": 1.0,
        "price": world.islands[AWAY].economy.prices["wood"],
        "currency": AWAY,
        "turns": 12,
    }
    for island in world.islands.values():
        if island.id == OTHER:
            queue_orders(island, [("propose_contract", proposal)])
        queue_orders(island, plan_turn(island, game.defs, game.config, world.turn + 1))
    game.engine.run_turn(world)
    offers = [c for c in contracts.of_island(world, AWAY) if c["proposer"] == OTHER]
    assert offers, "申し込みが出ていない"
    c = offers[-1]
    assert c["state"] != contracts.PROPOSED  # 申し込みが届いたターンのうちに答える
    assert c["caretaker"] == AWAY and _note(c).startswith(NOTE_HEAD)
