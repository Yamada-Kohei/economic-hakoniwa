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
    c = _offer(world, OTHER, "sell", "wood", 2.0)  # 国の予算の線の内の量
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


def _active(world, number, seller, buyer, good, qty, price, **extra):
    """結んでいる契約を 1 つ置く（量は 1000 分の 1 単位、値段は留守の国の通貨）。"""
    turn = world.turn
    c = {
        "id": number,
        "seller": seller,
        "buyer": buyer,
        "proposer": seller,
        "good": good,
        "qty": qty,
        "price": price,
        "currency": AWAY,
        "turns": 12,
        "indefinite": False,
        "state": contracts.ACTIVE,
        "created": turn - 2,
        "start": turn - 1,
        "end": turn + 11,
        "delivered": 0,
        "paid": 0,
        "short": 0,
        "delivery": "market",
        **extra,
    }
    contracts.contracts(world).append(c)
    return c


def test_sells_for_twelve_turns_at_most(game, warmed):  # noqa: F811
    """売れる余りは国の倉庫の在庫を 1 年で割った分なので、売りは 12 ターンまで（見直し役の
    指摘）。"""
    world = _fresh(warmed)
    _market(world.islands[AWAY], "wood", demand=10_000, volume=10_000, supply=30_000)
    long = _offer(world, OTHER, "buy", "wood", 2.0, turns=13)
    _reply(game, world)
    assert long["state"] == contracts.ENDED and "12 ターンより長い売り" in _note(long)
    ok = _offer(world, OTHER, "buy", "wood", 2.0, turns=12)
    _reply(game, world)
    assert ok["state"] == contracts.ACTIVE


def test_deals_only_in_its_own_currency(game, warmed):  # noqa: F811
    world = _fresh(warmed)
    _market(world.islands[AWAY], "wood", demand=10_000, volume=4_000, supply=4_000)
    c = _offer(world, OTHER, "sell", "wood", 2.0)
    c["currency"] = OTHER  # 申し込む国の通貨建て
    _reply(game, world)
    currency = world.islands[AWAY].names.get("currency", world.islands[AWAY].name)
    assert c["state"] == contracts.ENDED and f"{currency}建て" in _note(c)


def test_goods_aid_does_not_block_buying(game, warmed):  # noqa: F811
    """値段 0 の物の援助は「同じ品の契約」に数えない（小さな援助で買いを止められないように）。"""
    world = _fresh(warmed)
    _market(world.islands[AWAY], "wood", demand=10_000, volume=4_000, supply=4_000)
    _active(world, 9_001, THIRD, AWAY, "wood", 1, 0, aid=True)
    c = _offer(world, OTHER, "sell", "wood", 2.0)
    _reply(game, world)
    assert c["state"] == contracts.ACTIVE


def test_goods_aid_does_not_block_selling(game, warmed):  # noqa: F811
    """物の援助を受けていても、売れる余りのある品は売る（返事の係の「売りながら買う約束はしない」に
    物の援助を数えない。小さな援助を送るだけで売りを止められないように。ネオンの見直し #9497）。"""
    world = _fresh(warmed)
    _market(world.islands[AWAY], "wood", demand=10_000, volume=10_000, supply=30_000)
    _active(world, 9_001, THIRD, AWAY, "wood", 1, 0, aid=True)  # 留守の国が木材の援助を受けている
    c = _offer(world, OTHER, "buy", "wood", 2.0)  # 留守の国が売る
    _reply(game, world)
    assert c["state"] == contracts.ACTIVE and c["seller"] == AWAY


# --- 終わる契約の最後のターン（ネオンの見直し #9497） --------------------------------------------
# 受けた契約は次のターンから効くので、このターンで終わる契約とは重ならない。最後のターンに届いた
# 続きの申し込みは受け、1 ターン早い申し込みは重なるので断る。


def test_takes_a_renewal_offered_in_the_last_turn(game, warmed):  # noqa: F811
    world = _fresh(warmed)
    price = world.islands[AWAY].economy.prices["wood"]
    _spending(world, price)  # 払いの枠は 1 か月 3 単位分
    _market(world.islands[AWAY], "wood", demand=10_000, volume=4_000, supply=4_000)
    turn = world.turn + 1  # 返事をするターン
    old = _active(world, 9_001, OTHER, AWAY, "wood", 2_000, price, end=turn + 2)
    early = _offer(world, OTHER, "sell", "wood", 2.0)  # 今の契約は次のターンも効く
    _reply(game, world)
    assert early["state"] == contracts.ENDED and "もう契約で買っている" in _note(early)
    old["end"] = turn + 1  # 今の契約はこのターンで終わる
    renewal = _offer(world, OTHER, "sell", "wood", 2.0)  # 終わる契約の払いと合わせると枠を超える
    _reply(game, world)
    assert renewal["state"] == contracts.ACTIVE and renewal["start"] == turn + 1


def test_takes_a_sale_renewal_offered_in_the_last_turn(game, warmed):  # noqa: F811
    world = _fresh(warmed)
    _market(world.islands[AWAY], "wood", demand=10_000, volume=10_000, supply=30_000)
    turn = world.turn + 1
    price = world.islands[AWAY].economy.prices["wood"]
    old = _active(world, 9_001, AWAY, OTHER, "wood", 2_000, price, end=turn + 2)
    early = _offer(world, OTHER, "buy", "wood", 2.0)  # 今の売りは次のターンも効く
    _reply(game, world)
    assert early["state"] == contracts.ENDED and "もう契約で売っている" in _note(early)
    old["end"] = turn + 1
    c = _offer(world, OTHER, "buy", "wood", 2.0)
    _reply(game, world)
    assert c["state"] == contracts.ACTIVE and c["seller"] == AWAY


def _accepted_change(world, contract, turns):
    """留守の国が休止の前に出した、契約を turns ターン延ばす条件の変更を、相手がこのターンに受けた
    形（変更はターンの終わりの close で効く。FX-70）。"""
    change = {
        "id": 1,
        "contract": contract["id"],
        "proposer": AWAY,
        "qty": None,
        "price": None,
        "turns": turns,
        "indefinite": False,
        "created": world.turn,
        "accepted": world.turn + 1,
    }
    contracts.changes(world).append(change)
    return change


def test_a_last_turn_contract_extended_this_turn_still_counts(game, warmed):  # noqa: F811
    """最後のターンの契約でも、このターンに受けた条件の変更で延びるなら、次のターンに効く契約に
    数える（同じ品の 2 つ目も、払いの枠も。見直し役の指摘）。"""
    world = _fresh(warmed)
    price = world.islands[AWAY].economy.prices["wood"]
    _spending(world, price)  # 払いの枠は 1 か月 3 単位分
    _market(world.islands[AWAY], "wood", demand=10_000, volume=4_000, supply=4_000)
    turn = world.turn + 1
    wood = _active(world, 9_001, OTHER, AWAY, "wood", 2_000, price, end=turn + 1)
    _accepted_change(world, wood, 12)
    c = _offer(world, THIRD, "sell", "wood", 2.0)
    _reply(game, world)
    assert c["state"] == contracts.ENDED and "もう契約で買っている" in _note(c)
    contracts.changes(world).clear()
    wood["good"] = "steel"  # 別の品の最後のターンの買い（2 単位分）を延ばすと、払いの枠に数える
    _accepted_change(world, wood, 12)
    more = _offer(world, THIRD, "sell", "wood", 2.0)
    _reply(game, world)
    assert more["state"] == contracts.ENDED and "予算" in _note(more)


def test_takes_only_the_best_price_when_sale_offers_compete(game, warmed):  # noqa: F811
    world = _fresh(warmed)
    _market(world.islands[AWAY], "wood", demand=10_000, volume=10_000, supply=30_000)
    cheap = _offer(world, OTHER, "buy", "wood", 1.0, factor=1.0)
    dear = _offer(world, THIRD, "buy", "wood", 1.0, factor=1.2)
    _reply(game, world)
    assert dear["state"] == contracts.ACTIVE
    assert cheap["state"] == contracts.ENDED and "もう契約で売っている" in _note(cheap)


def test_a_contract_ending_this_turn_does_not_use_up_the_budget(game, warmed):  # noqa: F811
    world = _fresh(warmed)
    price = world.islands[AWAY].economy.prices["wood"]
    _spending(world, price)  # 払いの枠は 1 か月 3 単位分
    _market(world.islands[AWAY], "wood", demand=10_000, volume=4_000, supply=4_000)
    turn = world.turn + 1
    steel = _active(world, 9_002, THIRD, AWAY, "steel", 2_000, price, end=turn + 2)  # 2 単位分
    first = _offer(world, OTHER, "sell", "wood", 2.0)
    _reply(game, world)
    assert first["state"] == contracts.ENDED and "予算" in _note(first)
    steel["end"] = turn + 1
    second = _offer(world, OTHER, "sell", "wood", 2.0)
    _reply(game, world)
    assert second["state"] == contracts.ACTIVE


def test_a_sale_ending_this_turn_does_not_block_buying(game, warmed):  # noqa: F811
    """返事の係の「売りながら買う約束はしない」も、このターンで終わる売りは数えない。"""
    world = _fresh(warmed)
    _market(world.islands[AWAY], "wood", demand=10_000, volume=4_000, supply=4_000)
    turn = world.turn + 1
    sale = _active(world, 9_003, AWAY, THIRD, "wood", 1_000, 1, end=turn + 2)
    early = _offer(world, OTHER, "sell", "wood", 2.0)
    _reply(game, world)
    assert early["state"] == contracts.ENDED and "輸出している" in _note(early)
    sale["end"] = turn + 1
    c = _offer(world, OTHER, "sell", "wood", 2.0)
    _reply(game, world)
    assert c["state"] == contracts.ACTIVE


def test_its_own_pending_offer_blocks_a_second_contract(game, warmed):  # noqa: F811
    """休止の前に自分が出した同じ品・同じ向きの申し込みが残っていれば、もう 1 つは受けない。"""
    world = _fresh(warmed, mark=None)
    _market(world.islands[AWAY], "wood", demand=10_000, volume=4_000, supply=4_000)
    payload = {
        "partner": THIRD,
        "side": "buy",
        "good": "wood",
        "quantity": 2.0,
        "price": world.islands[AWAY].economy.prices["wood"],
        "currency": AWAY,
        "turns": 12,
    }
    assert contracts.propose(world, world.islands[AWAY], payload, world.turn + 1) is None
    world.islands[AWAY].ext["inactive"] = True
    c = _offer(world, OTHER, "sell", "wood", 2.0)
    _reply(game, world)
    assert c["state"] == contracts.ENDED and "返事を待っている" in _note(c)


def _spending(world, price):
    """留守の国の前のターンの政府の支出を、木材 15 単位分（2 割で 3 単位分）にする。"""
    world.islands[AWAY].economy.spending = {"civil_servants": price * 15}


def test_payments_add_up_against_the_budget(game, warmed):  # noqa: F811
    """返事の係の予算の線（政府の支出の 2 割）は契約ごとなので、留守の間は結んでいる買いの払いと
    合わせて見る（見直し役の指摘）。"""
    world = _fresh(warmed)
    price = world.islands[AWAY].economy.prices["wood"]
    _spending(world, price)
    _market(world.islands[AWAY], "wood", demand=10_000, volume=4_000, supply=4_000)
    c = _offer(world, OTHER, "sell", "wood", 2.0)  # 1 か月 2 単位分で、2 割（3 単位分）の内
    _reply(game, world)
    assert c["state"] == contracts.ACTIVE
    _market(world.islands[AWAY], "steel", demand=10_000, volume=4_000, supply=4_000)
    steel = world.islands[AWAY].economy.prices["steel"]
    more = _offer(world, THIRD, "sell", "steel", round(2 * price / steel, 3))
    _reply(game, world)
    assert more["state"] == contracts.ENDED and "予算" in _note(more)


def test_a_heavy_debt_burden_halves_the_budget(game, warmed, monkeypatch):  # noqa: F811
    from hakoniwa_core.economy import debt

    world = _fresh(warmed)
    price = world.islands[AWAY].economy.prices["wood"]
    _spending(world, price)
    _market(world.islands[AWAY], "wood", demand=10_000, volume=4_000, supply=4_000)
    monkeypatch.setattr(debt, "burden", lambda island: 1.0)  # 返す力の比が財政再建の線を超える
    c = _offer(world, OTHER, "sell", "wood", 2.0)  # 2 単位分は 1 割（1.5 単位分）を超える
    _reply(game, world)
    assert c["state"] == contracts.ENDED and "予算" in _note(c)


def test_counts_a_partners_past_shortfalls(game, warmed):  # noqa: F811
    """相手のせいの不足は、後のターンに届いていても、覚えの期間（24 ターン）の中なら数える。"""
    world = _fresh(warmed)
    _market(world.islands[AWAY], "wood", demand=10_000, volume=4_000, supply=4_000)
    for n in range(3):
        _active(
            world,
            9_100 + n,
            OTHER,
            AWAY,
            "steel",
            1_000,
            1,
            short=0,
            short_why="goods",
            short_turn=world.turn - 5,
        )
    c = _offer(world, OTHER, "sell", "wood", 2.0)
    _reply(game, world)
    assert c["state"] == contracts.ENDED and "約束" in _note(c)


def test_a_vanished_proposer_is_left_alone(game, warmed):  # noqa: F811
    """申し込んだ島が消えた申し込みには触らない（相手のログを書けない。見直し役の指摘）。"""
    world = _fresh(warmed)
    _market(world.islands[AWAY], "wood", demand=10_000, volume=4_000, supply=4_000)
    c = _offer(world, OTHER, "sell", "wood", 2.0)
    del world.islands[OTHER]
    assert _reply(game, world) == 0 and c["state"] == contracts.PROPOSED


# --- どの国に効くか ------------------------------------------------------------------------


def test_the_ownerless_mark_works_like_the_inactive_mark(game, warmed):  # noqa: F811
    world = _fresh(warmed, mark=caretaker.UNATTENDED)
    _market(world.islands[AWAY], "wood", demand=10_000, volume=4_000, supply=4_000)
    c = _offer(world, OTHER, "sell", "wood", 2.0)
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
