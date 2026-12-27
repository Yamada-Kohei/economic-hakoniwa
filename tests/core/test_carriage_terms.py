"""契約の荷の船を手配する側の選び（SH-02・SH-03。trade.contract_carriage。タブ 19）。

契約の申し込み・条件の変更・入札・条約の条項で、買い手（既定）と売り手のどちらが船を出すかを選ぶ。売り手が
船を出す契約の値段は運賃込みで、運賃と船の足りないのは売り手のわけになる。選べるのは、切り替えが入の世界
だけ。
"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core import ledger, stock
from hakoniwa_core.diplomacy import clauses as cl
from hakoniwa_core.diplomacy import treaties
from hakoniwa_core.log import format_log
from hakoniwa_core.modules.trade import CARRIAGE_ORDERS, contract_view
from hakoniwa_core.orders import check_order
from hakoniwa_core.trade import contracts, tenders, world_state
from hakoniwa_core.trade import money as fxmoney
from hakoniwa_core.trade.contracts import BY_BUYER, BY_SELLER, CARRIED, FREIGHT_LOG
from hakoniwa_core.units import QUANTITY_SCALE
from tests.core.test_contract_carriage import (  # noqa: F401
    _deal,
    _load,
    _loads,
    _purse,
    carriage_on,
)
from tests.core.test_diplomacy import propose, sign, step
from tests.core.test_diplomacy_economic import base as treaty_world  # noqa: F401
from tests.core.test_diplomacy_economic import contract_clause, refused_why, stock_up, violations
from tests.core.test_trade import game, run, traded  # noqa: F401
from tests.core.test_trade_charter import _empty, _round

MILLI = QUANTITY_SCALE


def _switch(game, monkeypatch, on):  # noqa: F811
    monkeypatch.setitem(game.config.raw["trade"]["contract_carriage"], "enabled", on)


def _shipments(world, c):
    """契約 c の、海の上の荷。"""
    ours = [s for s in world_state(world)["shipments"] if s["kind"] == "contract"]
    return [s for s in ours if s["ref"] == c["id"]]


# --- 命令 ------------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", CARRIAGE_ORDERS)
def test_the_seller_can_carry_only_where_the_switch_is_on(game, traded, monkeypatch, kind):  # noqa: F811
    payload = {
        "propose_contract": {
            "partner": 2,
            "side": "sell",
            "good": "coal",
            "quantity": 5,
            "price": 100,
            "turns": 6,
        },
        "propose_contract_change": {"contract": 1},
        "open_tender": {"good": "coal", "quantity": 5, "turns": 6, "cap": 100, "deadline": 2},
    }[kind]

    def refused(side):
        order = {**payload, "carriage": side}
        return check_order(game.defs, game.registry, traded[0].islands[1], kind, order).reason

    _switch(game, monkeypatch, False)
    assert refused(BY_BUYER) is None
    assert refused(BY_SELLER) == "reason_carriage_off"
    _switch(game, monkeypatch, True)
    assert refused(BY_BUYER) is None and refused(BY_SELLER) is None
    assert refused("both") == "reason_invalid_payload"


def test_an_offer_with_the_sellers_ships_runs_to_delivery(game, traded, carriage_on):  # noqa: F811
    """命令で申し込み、受けて、荷が届くまで。買い手が運ぶ申し込みは、省いた時と同じ記録になる。"""
    world = copy.deepcopy(traded[0])
    seller, buyer = world.islands[1], world.islands[2]
    asked = {
        "partner": 2,
        "side": "sell",
        "good": "coal",
        "quantity": 5,
        "price": 9_000,
        "currency": 2,
        "turns": 6,
    }
    offers = {1: {"carriage": BY_SELLER}, 3: {"carriage": BY_BUYER}, 4: {}}
    orders = {i: [("propose_contract", {**asked, **side})] for i, side in offers.items()}
    run(game, world, 1, extra=lambda i: orders.get(i.id, []))
    c, plain, default = contracts.contracts(world)[-3:]
    assert c["carriage"] == BY_SELLER
    whose = dict.fromkeys(("id", "seller", "proposer"))
    assert {**plain, **whose} == {**default, **whose} and "carriage" not in plain
    offered = [e for e in buyer.log if e.kind.startswith("contract_offer")][-3:]
    got = [(e.kind, format_log(game.defs, e.kind, e.args)) for e in offered]
    assert [kind for kind, _ in got] == ["contract_offer_carried", *["contract_offer"] * 2]
    assert ["運賃込み" in text for _, text in got] == [True, False, False]
    [sent] = [e for e in seller.log if e.kind == "contract_proposed_carried"]
    says = f"（{c['id']}番・期間 6 ターン。船は島1が出します）"  # 期間も書く（W-395）
    assert says in got[0][1] and says in format_log(game.defs, sent.kind, sent.args)
    stock.add(seller.warehouse, "coal", 20 * MILLI, world.turn, game.defs.goods)
    accept = [("accept_contract", {"contract": c["id"]})]
    run(game, world, 1, extra=lambda i: accept if i.id == 2 else [])
    run(game, world, 1)
    assert c["delivered"] == 5 * MILLI and c[CARRIED]["turn"] == world.turn
    shipped = _shipments(world, c)
    assert shipped and all(s["arranger"] == 1 for s in shipped)
    others = [s for s in world_state(world)["shipments"] if s not in shipped]
    assert others and not any("arranger" in s for s in others)


def test_changing_who_carries_needs_both_and_restarts_the_forecast(game, traded, carriage_on):  # noqa: F811
    """運ぶ側も条件の変更で替えられる。運賃の記録は、前に運んでいた国の自分の船を除いた物なので、
    替わったら捨てる。運ぶ側を書かない変更は、今の側のまま。"""
    world = copy.deepcopy(traded[0])
    c = _deal(game, world, 1, 2, 60)
    seller, buyer = world.islands[1], world.islands[2]
    turn = world.turn + 1

    def change(**fields):
        c[FREIGHT_LOG] = [[100, MILLI]]
        assert contracts.propose_change(world, buyer, c, fields, turn) is None
        [asked] = contracts.changes_of(world, c["id"])
        assert contracts.change_args(world, c, asked).get("carriage") == fields.get("carriage")
        before = contracts.carriage_of(c, game.config)
        assert contracts.accept_change(world, seller, asked, turn) is None
        assert contracts.carriage_of(c, game.config) == before  # 効くのは次のターンから
        assert contracts.next_turn_terms(world, c, turn).get("carriage", before) == (
            fields.get("carriage") or before
        )
        contracts.close(world, turn)
        return contracts.carriage_of(c, game.config), FREIGHT_LOG in c

    assert change(price=1_200) == (BY_BUYER, True)
    assert change(carriage=BY_SELLER) == (BY_SELLER, False)
    assert change(price=1_300) == (BY_SELLER, True)
    assert change(carriage=BY_SELLER, price=1_400) == (BY_SELLER, True)
    assert change(carriage=BY_BUYER) == (BY_BUYER, False)
    assert "carriage" not in c and c["price"] == 1_400


def test_contracts_made_while_on_go_back_to_the_buyer_when_switched_off(game, traded, monkeypatch):  # noqa: F811
    """入の間に結んだ「売り手が運ぶ」契約と物の援助は、切に戻すと、今までどおり買い手の船で運ぶ。"""
    world = copy.deepcopy(traded[0])
    _switch(game, monkeypatch, True)
    c = _deal(game, world, 1, 2, 5, price=9_000, carriage=BY_SELLER)
    contracts.aid(
        world,
        world.islands[1],
        {"partner": 2, "good": "coal", "quantity": 5, "turns": 9},
        world.turn,
    )
    gift = contracts.contracts(world)[-1]
    assert {contracts.carriage_of(x, game.config) for x in (c, gift)} == {BY_SELLER}
    _switch(game, monkeypatch, False)
    assert {contracts.carriage_of(x, game.config) for x in (c, gift)} == {BY_BUYER}
    _purse(world, 2, 1, 10**6)
    _empty(game, world, 1)
    _round(game, world)._contracts()
    assert c["delivered"] == gift["delivered"] == 5 * MILLI
    shipped = _shipments(world, c) + _shipments(world, gift)
    assert len(shipped) == 2
    assert not any(key in s for s in shipped for key in ("arranger", "carrier"))


# --- 条約の条項 ------------------------------------------------------------------------------


def test_a_treaty_clause_can_name_the_seller_as_the_carrier(game, treaty_world, monkeypatch):  # noqa: F811
    world = copy.deepcopy(treaty_world)
    clause = contract_clause(turns=40, carriage=BY_SELLER)
    _switch(game, monkeypatch, False)
    assert refused_why(game, world, 1, 2, [clause]) == "reason_carriage_off"
    _switch(game, monkeypatch, True)
    t = propose(game, world, 1, 2, [clause, contract_clause(turns=40, carriage=BY_BUYER)])
    assert [x.get("carriage") for x in t["clauses"]] == [BY_SELLER, None]
    sign(game, world, t["id"], 2)
    made = [contracts.find(world, x["contract"]) for x in treaties.find(world, t["id"])["clauses"]]
    assert [c.get("carriage") for c in made] == [BY_SELLER, None]


@pytest.mark.parametrize(
    ("carriage", "why", "short_by", "breaker"),
    [
        (BY_SELLER, "freight", 1, 1),
        (BY_BUYER, "freight", 2, 2),
        (BY_SELLER, "money", 2, 2),
        (BY_SELLER, "goods", None, 1),
        (BY_SELLER, "fx", 1, None),  # 為替の市場の厚みは、約束した国のせいにしない
        (BY_SELLER, "ships", 1, None),
        (BY_BUYER, "dock", 2, None),
    ],
)
def test_who_breaks_a_treaty_contract(  # noqa: F811
    game,  # noqa: F811
    treaty_world,  # noqa: F811
    carriage_on,  # noqa: F811
    carriage,
    why,
    short_by,
    breaker,
):
    world = copy.deepcopy(treaty_world)
    stock_up(game, world, 1)
    t = propose(game, world, 1, 2, [contract_clause(turns=40, carriage=carriage)])
    sign(game, world, t["id"], 2)
    t = treaties.find(world, t["id"])
    c = contracts.find(world, t["clauses"][0]["contract"])
    c["short"] = c["qty"]
    contracts.note_short(c, why, world.turn, short_by)
    step(game, world)
    found = violations(treaties.find(world, t["id"]))
    expected = [(breaker, cl.CONTRACT, f"contract_short_{why}")] if breaker is not None else []
    assert found == expected


# --- 入札 ------------------------------------------------------------------------------------


def test_a_tender_can_ask_the_sellers_to_carry(game, traded, carriage_on):  # noqa: F811
    world = copy.deepcopy(traded[0])
    buyer, seller = world.islands[2], world.islands[1]
    asked = {"good": "coal", "quantity": 5, "turns": 6, "cap": 9_000, "deadline": 1}
    turn = world.turn
    plain = tenders.open_tender(world, buyer, {**asked, "carriage": BY_BUYER}, turn)
    carried = tenders.open_tender(world, buyer, {**asked, "carriage": BY_SELLER}, turn)
    assert "carriage" not in plain and carried["carriage"] == BY_SELLER
    kinds = [e.kind for e in buyer.log if e.kind.startswith("tender_opened")]
    assert kinds == ["tender_opened", "tender_opened_carried"]
    text = format_log(game.defs, "tender_opened_carried", buyer.log[-1].args)
    assert "運賃込み" in text and "{" not in text
    for t in (plain, carried):
        assert tenders.bid(world, seller, t, 8_000) is None
    made = [tenders.award(world, t, seller.id, turn + 1) for t in (plain, carried)]
    assert [contracts.carriage_of(c, game.config) for c in made] == [BY_BUYER, BY_SELLER]
    assert "carriage" not in made[0]


def test_ships_and_freight_are_split_to_the_side_that_carries():
    """不足の分け方の順: だれのわけでもない物 → 売り手 → 買い手。船と運賃は、船を手配する側に入
    る。"""
    limits = {"goods": 90, "ships": 60, "freight": 70, "money": 40, "dock": 100}
    assert tenders.split_short(100, limits) == {"goods": 10, "money": 50}
    assert tenders.split_short(100, limits, by_seller=True) == {"ships": 40, "money": 20}
    assert tenders.split_short(100, {"dock": 0, "ships": 0}, by_seller=True) == {"ships": 100}
    # 荷がない時は、払えない運賃より先に、荷をわけにする
    assert tenders.split_short(100, {"freight": 0, "goods": 0}, by_seller=True) == {"goods": 100}


@pytest.mark.parametrize("carriage", [BY_BUYER, BY_SELLER])
@pytest.mark.parametrize("why", ["ships", "freight"])
def test_the_side_that_carries_owes_the_tender_penalty(  # noqa: F811
    game,  # noqa: F811
    traded,  # noqa: F811
    carriage_on,  # noqa: F811
    monkeypatch,
    carriage,
    why,
):
    """入札の契約で、船がない・運賃を払えないターンの罰金は、船を手配する側が払う。"""
    world = copy.deepcopy(traded[0])
    payer = 1 if carriage == BY_SELLER else 2
    more = {"carriage": BY_SELLER} if carriage == BY_SELLER else {}
    price = 100 if carriage == BY_SELLER else 1_000
    c = _deal(game, world, 1, 2, 60, currency=payer, price=price, tender=1, **more)
    for i in world.islands:
        _empty(game, world, i)
    if carriage == BY_SELLER:
        _purse(world, 2, 1, 10**6)
    if why == "ships":
        monkeypatch.setitem(game.config.raw["trade"]["foreign_carrier"], "enabled", False)
    else:  # 買い手が運ぶなら代金の分だけ、売り手が運ぶなら 0（安い代金では運賃に足りない）
        _purse(world, payer, payer, 0 if carriage == BY_SELLER else price * 60)
    _load(game, world)
    assert c["short_why"] == why and c["short"] > 0
    assert contracts.fault_of(c) == payer
    [claim] = tenders.claims(world)
    assert (claim["payer"], claim["why"]) == (payer, why)
    assert claim["amount"] == tenders.penalty_of(game.config, c, c["short"])
    told = world.islands[payer].log[-1]
    text = format_log(game.defs, told.kind, told.args)
    assert ("売る国" if carriage == BY_SELLER else "買う国") in text


def test_no_one_pays_when_the_seller_cannot_buy_the_currency_for_freight(  # noqa: F811
    game,  # noqa: F811
    traded,  # noqa: F811
    carriage_on,  # noqa: F811
):
    """入札の契約で、運賃の外貨を買えなかったターンは、売り手が運ぶ契約でも罰金がない（買い手が運ぶ時
    の外貨と同じ。国庫のお金が足りない時とは分ける）。"""
    world = copy.deepcopy(traded[0])
    c = _deal(game, world, 1, 2, 60, currency=2, price=100, tender=1, carriage=BY_SELLER)
    for i in world.islands:
        _empty(game, world, i)
    _purse(world, 1, 2, 0)
    _load(game, world)
    assert (c["short_why"], c["short"], contracts.fault_of(c)) == ("fx", 60 * MILLI, 1)
    assert tenders.claims(world) == []
    _purse(world, 1, 1, 0)
    _load(game, world)
    assert [claim["why"] for claim in tenders.claims(world)] == ["freight"]


# --- 不足のわけ --------------------------------------------------------------------------------


def test_a_shortage_keeps_its_culprit_after_the_side_changes(game, traded, carriage_on):  # noqa: F811
    """わけのある国は、不足が出た時の運ぶ側で決まる（条件の変更で運ぶ側が替わっても変わらない）。"""
    c = {"seller": 1, "buyer": 2, "qty": MILLI, "short": MILLI}
    usual = {"goods": 1, "port": 1, "money": 2, "fx": 2, "freight": 2, "ships": 2, "dock": 2}
    for why, by in {**usual, "blockade": None, "embargo": None}.items():
        contracts.note_short(c, why, 5)
        assert contracts.fault_of(c) == by and "short_by" not in c, why
    for why in ("fx", "freight", "ships"):  # 売り手が運ぶ契約
        contracts.note_short(c, why, 6, 1)
        assert contracts.fault_of(c) == 1 and c["short_by"] == 1, why
    c["carriage"] = BY_BUYER
    assert contracts.fault_of(c) == 1
    contracts.note_short(c, "money", 7, 2)
    assert contracts.fault_of(c) == 2 and "short_by" not in c


def test_only_the_country_that_lacked_the_currency_sees_how_much(game, traded, carriage_on):  # noqa: F811
    """売り手が運ぶ契約の運賃の外貨が足りない時の内訳（手持ち・買えた分）は、売り手の契約の一覧とログに
    だけ出す。"""
    world = copy.deepcopy(traded[0])
    deals = [
        _deal(game, world, 1, 2, 60, currency=2, price=100, carriage=BY_SELLER),
        _deal(game, world, 2, 1, 60, currency=2, price=1_000),
    ]
    for i in world.islands:
        _empty(game, world, i)
    _purse(world, 1, 2, 0)
    r = _round(game, world)
    r.contract_fx[(1, 2)] = r._from_reserve(world.islands[1], 2, 10**6)  # 為替の段で用意できた分
    _purse(world, 1, 2, 0)
    r._contracts()
    r.carriage.finish()
    for c in deals:
        assert c["short_why"] == "fx" and contracts.fault_of(c) == 1
        assert contract_view(c, 1, world.turn)["fx"]["need"] > 0
        assert contract_view(c, 2, world.turn)["fx"] is None
    ours, theirs = (
        [e for e in world.islands[i].log if e.kind == "contract_short"][-2:] for i in (1, 2)
    )
    texts = [format_log(game.defs, e.kind, e.args) for e in ours]
    assert "売る国が、輸送船の運賃に払う" in texts[0] and "買う国が" in texts[1]
    assert all("reason_args" in e.args for e in ours)
    assert not any("reason_args" in e.args for e in theirs)
    texts = [format_log(game.defs, e.kind, e.args) for e in theirs]
    assert "売る国が、輸送船の運賃に払う" in texts[0] and "買う国が" in texts[1]


def test_no_dock_is_the_buyers_reason_whoever_carries(game, traded, carriage_on, monkeypatch):  # noqa: F811
    """はしけが切の世界で、買い手に動いている港がなければ、だれの船でも荷を下ろせない。船の不足には数え
    ず、入札の罰金は買い手が払う。"""
    monkeypatch.setitem(game.config.raw["trade"]["lighter"], "enabled", False)
    world = copy.deepcopy(traded[0])
    deals = [
        _deal(game, world, 1, 2, 10, tender=1),
        _deal(game, world, 1, 2, 10, tender=2, carriage=BY_SELLER),
    ]
    stock.add(world.islands[1].warehouse, "coal", 60 * MILLI, world.turn, game.defs.goods)
    _purse(world, 2, 1, 10**6)
    r = _round(game, world)
    r._ports[2] = None  # 動いている港がない
    r._contracts()
    r.carriage.finish()
    for c in deals:
        assert (c["short_why"], c["short"]) == ("dock", 10 * MILLI)
        assert _loads(c) == [] and contracts.fault_of(c) == 2
    assert [(x["payer"], x["why"]) for x in tenders.claims(world)] == [(2, "dock")] * 2
    assert not r.islands[2].ship_short and not r.islands[1].ship_short


def test_barges_land_what_they_can_and_the_rest_is_the_buyers_reason(game, traded, carriage_on):  # noqa: F811
    """港のない買い手には、だれの船の荷も、はしけで揚げきれる分だけを届ける。残りは売り手の港でなく、
    買い手に港がないわけ。揚げる枠は、番号の後ろの契約と二重に使わない。"""
    world = copy.deepcopy(traded[0])
    buyer = world.islands[2]
    kind = game.config.get("trade.port_facility")
    buyer.facilities = [f for f in buyer.facilities if f.kind != kind]
    capacity = game.config.get("trade.lighter.capacity")
    deals = [
        _deal(game, world, 1, 2, capacity - 4, tender=1),
        _deal(game, world, 1, 2, capacity, tender=2, carriage=BY_SELLER),
    ]
    stock.add(world.islands[1].warehouse, "coal", 60 * MILLI, world.turn, game.defs.goods)
    _purse(world, 2, 1, 10**6)
    r = _round(game, world)
    r.islands[2].afloat = 0
    r._contracts()
    assert r.islands[2].landing == capacity * MILLI  # 船を待つ分と、売り手の船が運んだ分
    r.carriage.finish()
    assert r.islands[2].landing == capacity * MILLI
    first, second = deals
    assert (first["delivered"], first["short"]) == ((capacity - 4) * MILLI, 0)
    assert (second["delivered"], second["short_why"]) == (4 * MILLI, "dock")
    assert contracts.fault_of(second) == 2
    assert [(x["payer"], x["why"]) for x in tenders.claims(world)] == [(2, "dock")]


def test_every_reason_has_words(game, traded, carriage_on):  # noqa: F811
    """不足のわけは、ログ・入札の罰金・条約の違反のどれでも、文のある名前になる。"""
    world = copy.deepcopy(traded[0])
    c = _deal(game, world, 1, 2, 10, tender=1, currency=2)
    names = game.defs.locales["ja"]["messages"]
    fx = {"need": 10, "had": 1, "reserve": 2, "market": 3, "short": 4}
    whys = (*tenders.SHORT_BY_NOBODY, *tenders.SHORT_BY_SELLER, *tenders.SHORT_BY_BUYER)
    for why in (*whys, *tenders.SHORT_BY_ARRANGER):
        for by in (1, 2):
            for found in (None, fx) if why == "fx" else (None,):
                args = contracts.short_args(world, c, MILLI, why, found, by)
                assert args["reason"] in names, args["reason"]
                text = format_log(game.defs, "contract_short", args)
                assert "{" not in text and args["reason"] not in text
    log = world.islands[1].log
    for by_seller in (False, True):
        for why in (*tenders.SHORT_BY_SELLER, *tenders.SHORT_BY_BUYER, *tenders.SHORT_BY_ARRANGER):
            tenders.record_short(world, game.config, c, {why: MILLI}, 5, by_seller=by_seller)
            assert log[-1].args["reason"] in names
    for why in tenders.TREATY_FAULTS:
        assert f"why_contract_short_{why}" in names


def test_a_seller_without_the_buyers_currency_is_told_apart_from_a_poor_one(  # noqa: F811
    game,  # noqa: F811
    traded,  # noqa: F811
    carriage_on,  # noqa: F811
):
    """売り手が運ぶ契約で運賃が足りない時、国庫にお金があれば fx（外貨を買えなかった）、なければ
    freight。どちらも売り手のわけで、買い手の代金とは分ける。"""
    world = copy.deepcopy(traded[0])
    c = _deal(game, world, 1, 2, 60, currency=2, price=100, carriage=BY_SELLER)
    for i in world.islands:
        _empty(game, world, i)
    _purse(world, 1, 2, 0)
    _load(game, world)
    assert (c["short_why"], contracts.fault_of(c)) == ("fx", 1)
    _purse(world, 1, 1, 0)
    _load(game, world)
    assert (c["short_why"], contracts.fault_of(c)) == ("freight", 1)
    # 買い手の代金が足りなければ、買い手のわけ
    c["price"] = 40_000
    _purse(world, 2, 2, 60 * 40_000 // 2)
    assert fxmoney.holding(world.islands[1], ledger.GOV, 2) == 0
    _load(game, world)
    assert (c["short_why"], contracts.fault_of(c)) == ("money", 2)
