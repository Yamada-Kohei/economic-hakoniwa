"""運賃込みの値段の見比べ（SH-06。trade.contract_carriage。タブ 19）。

売り手が船で運ぶ契約の値段は運賃込みなので、NPC ユーザーの返事の係と留守を預かる政府は、値段から、
こちらが船を手配する時の運賃の目安を引いて、買い手が運ぶ申し込みと同じ線で比べる。
"""

from __future__ import annotations

import math
from dataclasses import replace

import pytest

from hakoniwa_core.diplomacy import war
from hakoniwa_core.military import naval
from hakoniwa_core.npc import replies
from hakoniwa_core.trade import caretaker, cells, contracts, freight, shipping_of, ships, weight
from hakoniwa_core.trade.contracts import BY_BUYER, BY_SELLER
from hakoniwa_core.units import QUANTITY_SCALE
from tests.core.test_caretaker_contracts import AWAY, OTHER, THIRD, _note, _offer, _reply
from tests.core.test_caretaker_contracts import _fresh as _left_alone
from tests.core.test_contract_carriage import carriage_off, carriage_on  # noqa: F401
from tests.core.test_finance import game as game  # noqa: F401
from tests.core.test_finance import warmed as warmed  # noqa: F401
from tests.core.test_military_naval import cell, put_fleet
from tests.core.test_npc_replies import NPC, PLAYER, _ctx, _fresh, _market, _memory
from tests.core.test_trade_charter import _empty


def _per_unit(game, world, seller, buyer, arranger, good="wood"):  # noqa: F811
    ends = (world.islands[i] for i in (seller, buyer, arranger))
    return freight.per_unit(game.defs, game.config, good, *ends)


def _dear_ships(game, world, island_id, good="wood"):  # noqa: F811
    """島の船の運賃を、隣の島へ運ぶと good の値段の 2 割になるまで上げる（値段の線より大きい差が付く
    ように）。"""
    island = world.islands[island_id]
    rate = island.economy.prices[good] * QUANTITY_SCALE // weight(game.defs, good, QUANTITY_SCALE)
    shipping_of(island, game.config).economy["rate"] = rate // 5


# --- 運賃の目安 --------------------------------------------------------------------------------


def test_the_estimate_is_the_arrangers_own_rate_or_a_foreign_ship(game, warmed):  # noqa: F811
    world = _fresh(warmed)
    seller, buyer = world.islands[PLAYER], world.islands[NPC]
    trip = weight(game.defs, "wood", QUANTITY_SCALE) * cells(buyer, seller) / QUANTITY_SCALE
    own = ships.freight_rate(buyer, game.defs, game.config, shipping_of(buyer, game.config))
    assert _per_unit(game, world, PLAYER, NPC, NPC) == round(own * trip)
    _empty(game, world, NPC)
    rate = ships.full_rate(buyer, game.defs, game.config)
    rate *= game.config.get("trade.foreign_carrier.rate")
    assert _per_unit(game, world, PLAYER, NPC, NPC) == round(rate * trip)
    # 輸送船は自分で航海して届くので、運賃がない
    assert _per_unit(game, world, PLAYER, NPC, NPC, "transport_ship") == 0


def test_an_answer_does_not_give_away_a_hidden_fleet(game, warmed, carriage_on):  # noqa: F811
    """返事の値段は、航路を見張る艦隊がいてもいなくても同じ。沈む見込みの分を足すと、まだだれも見つけ
    ていない艦隊（MI-26）のいる航路が、契約を申し込むだけで分かってしまう。"""

    def answer(watched):
        world = _fresh(warmed)
        island = world.islands[NPC]
        _market(island, "wood", demand=10_000, volume=4_000, supply=4_000)
        war.declare(world, 3, NPC, world.turn)
        if watched:
            put_fleet(world, game, 3, "submarine", 3, *cell(world, NPC), duty="watch")
            path = naval.route_cells(world, NPC, PLAYER)
            assert naval.risk(world, game.defs, game.config, world.turn + 1, NPC, path) > 0
        dear = island.economy.prices["wood"] * 2
        terms = replies.Terms(PLAYER, "buy", "wood", 5_000, dear, NPC, 12, carriage=BY_SELLER)
        return replies.judge(_ctx(game, world), island, terms, _memory())

    calm, watched = answer(False), answer(True)
    assert calm.answer == replies.COUNTER and calm.counter.carriage == BY_SELLER
    assert (watched.answer, watched.counter) == (calm.answer, calm.counter)


# --- NPC ユーザーの返事 --------------------------------------------------------------------------


@pytest.mark.parametrize("side", ["buy", "sell"])
def test_the_same_deal_is_judged_the_same_whoever_carries(game, warmed, carriage_on, side):  # noqa: F811
    """線ちょうどの値段は受け、線を 1 でも外れたら返す。売り手が運ぶ申し込みでは、線が運賃の目安の
    分だけ動く。"""
    world = _fresh(warmed)
    island, ctx = world.islands[NPC], _ctx(game, world)
    island.economy.prices["wood"] = 10_000  # 高いと、値段の線より先に国の予算の線に当たる
    if side == "buy":
        _market(island, "wood", demand=10_000, volume=4_000, supply=4_000)
        carry = _per_unit(game, world, PLAYER, NPC, NPC)
        line, worse = math.floor(island.economy.prices["wood"] * (1 + replies.BUY_PREMIUM)), 1
    else:
        _market(island, "wood", demand=100_000, volume=100_000, supply=300_000)
        carry = _per_unit(game, world, NPC, PLAYER, NPC)
        line, worse = math.ceil(island.economy.prices["wood"] * (1 - replies.SELL_DISCOUNT)), -1
    assert carry > 0
    plain = replies.Terms(PLAYER, side, "wood", 5_000, line, NPC, 12)
    carried = replace(plain, price=line + carry, carriage=BY_SELLER)
    for terms in (plain, carried):
        assert replies.judge(ctx, island, terms, _memory()).answer == replies.ACCEPT
        off = replace(terms, price=terms.price + worse)
        back = replies.judge(ctx, island, off, _memory())
        assert back.answer == replies.COUNTER and back.counter.carriage == terms.carriage
        by_seller = terms is carried
        assert back.counter.price == island.economy.prices["wood"] + (carry if by_seller else 0)
        assert ("運賃込みで" in back.reason) is ("相場と運賃" in back.reason) is by_seller
        assert replies._propose(back.counter, "").payload.get("carriage") == (
            BY_SELLER if by_seller else None
        )


def test_a_change_of_carrier_alone_is_judged_again(game, warmed, carriage_on):  # noqa: F811
    """値段を変えずに「売り手が運ぶ」を「買い手が運ぶ」に替える変更は、買い手には運賃の分の値上げにな
    る。"""
    world = _fresh(warmed)
    island = world.islands[NPC]
    _dear_ships(game, world, NPC)
    _market(island, "wood", demand=10_000, volume=4_000, supply=4_000)
    price = island.economy.prices["wood"] + _per_unit(game, world, PLAYER, NPC, NPC)
    offer = {
        "partner": NPC,
        "side": "sell",
        "good": "wood",
        "quantity": 1.0,
        "price": price,
        "currency": NPC,
        "turns": 60,
        "carriage": BY_SELLER,
    }
    player = world.islands[PLAYER]
    assert contracts.propose(world, player, offer, world.turn) is None
    c = contracts.contracts(world)[-1]
    assert contracts.accept(world, island, c, world.turn) is None

    def answer(**fields):
        assert contracts.propose_change(world, player, c, fields, world.turn) is None
        [reply] = replies._change_replies(_ctx(game, world), island, _memory())
        return reply.kind

    ref = island.economy.prices["wood"] * (1 + replies.BUY_PREMIUM)
    assert price > ref  # 運賃の分が、受ける幅より大きい
    assert answer(carriage=BY_BUYER) == "refuse_contract_change"
    assert answer(carriage=BY_BUYER, price=island.economy.prices["wood"]) == (
        "accept_contract_change"
    )
    assert answer(quantity=1.1) == "accept_contract_change"


def test_bids_add_the_freight_when_the_seller_carries(game, warmed, carriage_on):  # noqa: F811
    from hakoniwa_core.trade import tenders

    world = _fresh(warmed)
    island = world.islands[NPC]
    _market(island, "wood", demand=100_000, volume=100_000, supply=500_000)
    rate = replies.rate_in_own(world, island, PLAYER)
    cap = 3 * replies.foreign_price(island.economy.prices["wood"], rate)
    asked = {"good": "wood", "quantity": 1.0, "turns": 6, "cap": cap, "deadline": 3}

    def bid(**more):
        world.ext["trade"]["tenders"] = []
        tenders.open_tender(world, world.islands[PLAYER], {**asked, **more}, world.turn)
        out = replies._tender_bids(_ctx(game, world), island, _memory())
        return out[0].payload["price"] if out else None

    floor = tenders.floor_price(game.config, cap)
    least = math.ceil(island.economy.prices["wood"] * (1 - replies.SELL_DISCOUNT))
    carry = _per_unit(game, world, NPC, PLAYER, NPC)
    assert carry > 0
    assert bid() == max(floor, replies.foreign_price(least, rate))
    assert bid(carriage=BY_SELLER) == max(floor, replies.foreign_price(least + carry, rate))
    tight = replies.foreign_price(least, rate)  # 運賃を足すと上限を超える
    assert bid(cap=tight) == tight and bid(cap=tight, carriage=BY_SELLER) is None


# --- 留守を預かる政府 ----------------------------------------------------------------------------


def _carried(world, frm, side, factor, extra):
    """売り手が運ぶ申し込み。値段は、留守の国の相場の factor 倍に運賃 extra を足した額。"""
    c = _offer(world, frm, side, "wood", 2.0, factor=factor)
    c["price"] += extra
    c["carriage"] = BY_SELLER
    return c


def test_the_caretaker_compares_prices_without_the_freight(game, warmed, carriage_on):  # noqa: F811
    """運賃込みの値段は高く見えても、運賃を引くと一番安い申し込みを受ける。"""
    world = _left_alone(warmed)
    _dear_ships(game, world, AWAY)
    _market(world.islands[AWAY], "wood", demand=10_000, volume=4_000, supply=4_000)
    carry = _per_unit(game, world, THIRD, AWAY, AWAY)
    plain = _offer(world, OTHER, "sell", "wood", 2.0, factor=1.05)
    carried = _carried(world, THIRD, "sell", 0.95, carry)
    assert carry > 0 and carried["price"] > plain["price"]
    _reply(game, world)
    assert (carried["state"], plain["state"]) == (contracts.ACTIVE, contracts.ENDED)


def test_the_caretaker_sells_for_the_price_after_the_freight(game, warmed, carriage_on):  # noqa: F811
    """留守の国が売り、船も出す申し込みは、運賃を引いた残りが相場に見合う時だけ受ける。"""
    for extra, state in ((True, contracts.ACTIVE), (False, contracts.ENDED)):
        world = _left_alone(warmed)
        _dear_ships(game, world, AWAY)
        _market(world.islands[AWAY], "wood", demand=100_000, volume=100_000, supply=300_000)
        carry = _per_unit(game, world, AWAY, OTHER, AWAY)
        c = _carried(world, OTHER, "buy", 1.0, carry if extra else 0)
        _reply(game, world)
        assert c["state"] == state
        assert ("運賃に合わせて" in _note(c)) is not extra


def test_nothing_changes_while_the_switch_is_off(game, warmed, carriage_off):  # noqa: F811
    """切の世界に残った「売り手が運ぶ」の印は、買い手が運ぶ契約として見る（運賃を引かない）。"""
    world = _left_alone(warmed)
    _market(world.islands[AWAY], "wood", demand=10_000, volume=4_000, supply=4_000)
    c = _carried(world, OTHER, "sell", 1.0, 0)
    island = world.islands[AWAY]
    terms = replies.terms_of(c, AWAY, game.config)
    assert terms.carriage == BY_BUYER
    assert replies.freight_in(world, game.defs, game.config, island, terms) == 0
    rank = caretaker._rank(world, game.defs, game.config, island, c, caretaker.BUY)
    assert rank == c["price"]
