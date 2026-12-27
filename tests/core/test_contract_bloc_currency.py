"""契約の通貨に貿易圏の決済通貨も選べる（FX-112。trade.contract_bloc_currency。2026-12-22、公開世界の
掲示板 t/25 #176。docs/design/09-trade.md）。

- 選べるのは、どちらかの国の通貨のほかに、売る国と買う国の両方が入っている貿易圏の決済通貨だけ
- 見るのは申し込むときと受けるとき（条約の契約の条項は提案と署名のとき）で、その段の初めの圏の様子で
  見る（島の番号の順によらない）
- 結んだ後は、圏を抜けても決済通貨が替わっても、契約の通貨は変わらない。払い方は今の外貨建てと同じ
- 通貨を発行した国の島が世界から消えたら、その月から届けず、契約を終える
- 切なら今のまま（どちらかの国の通貨だけ）
"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core import ledger, stock
from hakoniwa_core.diplomacy import clauses as cl
from hakoniwa_core.diplomacy import treaties
from hakoniwa_core.game import load_game
from hakoniwa_core.log import format_log
from hakoniwa_core.modules import trade as trade_stage
from hakoniwa_core.modules.trade.carriage import ContractCarriage
from hakoniwa_core.npc import replies
from hakoniwa_core.npc.calendar import Calendar
from hakoniwa_core.npc.mind import Context
from hakoniwa_core.orders import check_order
from hakoniwa_core.state import MarketRecord
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.trade import balance, blocs, contracts, island_state, world_state
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.trade import money as fxmoney
from hakoniwa_core.trade.caretaker import UNATTENDED
from hakoniwa_core.turn.context import StageContext
from hakoniwa_core.units import BASIS, QUANTITY_SCALE, money_of
from tests.core.test_diplomacy import logs, step
from tests.core.test_trade import run
from tests.core.test_trade_charter import _contracts

GOOD = "building_materials"
# OTHER は、もう 1 つの圏の決済通貨の国
SELLER, ISSUER, BUYER, OTHER = 1, 2, 3, 4
OLD = "reason_contract_currency"  # どちらかの国の通貨だけのときの、断るわけ
NEW = "reason_contract_currency_bloc"  # 圏の決済通貨も選べるときの、断るわけ


@pytest.fixture(scope="module")
def game():
    return load_game()


@pytest.fixture(scope="module")
def base(game):
    """標準の計画で 14 ターン回した 4 島。貿易圏は 1 つで、4 島とも入り、代表は ISSUER、決済通貨は
    ISSUER の通貨。"""
    world = generate_world(7, 4, game.config, game.defs)
    run(game, world, 12)
    [bloc] = blocs.blocs(world)
    if bloc["rep"] != ISSUER:  # どの島が圏を作るかは、世界の数で変わる
        assert blocs.transfer(world, bloc, ISSUER) is None
    assert blocs.settings(world, bloc, None, ISSUER) is None
    run(game, world, 2)
    for island in world.islands.values():
        island.regime["politics"] = "authoritarian"  # 条約の署名に議会の採決が要らない体制
        island.orders = [o for o in island.orders if o.status != "pending"]
    assert blocs.blocs(world) == [bloc]
    assert bloc["members"] == [SELLER, ISSUER, BUYER, OTHER]
    assert bloc["currency"] == bloc["rep"] == ISSUER
    seller = world.islands[SELLER]
    stock.add(seller.warehouse, GOOD, 500 * QUANTITY_SCALE, world.turn, game.defs.goods)
    return world


@pytest.fixture
def world(base):
    return copy.deepcopy(base)


@pytest.fixture
def on(game, monkeypatch):
    monkeypatch.setitem(game.config.raw["trade"], "contract_bloc_currency", True)


@pytest.fixture
def off(game, monkeypatch):
    monkeypatch.setitem(game.config.raw["trade"], "contract_bloc_currency", False)


def turn(game, world, orders=None):
    """命令（島の番号 → [(種類, 中身)]）を並べて 1 ターン進め、貿易と外交の処理で断られたわけを、
    島の番号ごとに返す。"""
    step(game, world, orders)
    failed = {}
    for island in world.islands.values():
        for e in island.log:
            if e.kind in ("trade_request_failed", "diplomacy_request_failed"):
                failed.setdefault(island.id, []).append(e.args["reason"])
    return failed


def offer(world, currency=ISSUER, by=SELLER, **extra):
    """SELLER が BUYER に currency の通貨で売る契約の申し込みの命令（by が BUYER なら、買う側からの
    申し込み）。値段は SELLER の国内の相場。"""
    seller = world.islands[SELLER]
    price = seller.economy.prices[GOOD]
    if fxrates.has_rate(seller, currency):
        price = max(1, fxrates.to_foreign(seller, currency, price))
    payload = {
        "partner": BUYER if by == SELLER else SELLER,
        "side": "sell" if by == SELLER else "buy",
        "good": GOOD,
        "quantity": 2,
        "price": price,
        "currency": currency,
        "turns": 12,
        **extra,
    }
    return ("propose_contract", payload)


def proposed(game, world, **extra):
    """申し込みの済んだ、返事待ちの契約。"""
    assert turn(game, world, {SELLER: [offer(world, **extra)]}) == {}
    c = contracts.contracts(world)[-1]
    assert c["state"] == contracts.PROPOSED
    return c


def accept(c):
    return ("accept_contract", {"contract": c["id"]})


def signed(game, world, **extra):
    """申し込んで受けた契約（次のターンから届く）。"""
    c = proposed(game, world, **extra)
    assert turn(game, world, {BUYER: [accept(c)]}) == {}
    assert c["state"] == contracts.ACTIVE and c["start"] == world.turn + 1
    return c


def delivers(game, world, c, turns=3):
    """turns ターンの間、毎ターン全部届いて代金が払われ、世界の確かめに誤りがないか。"""
    for _ in range(turns):
        delivered, paid = c["delivered"], c["paid"]
        step(game, world)
        assert c["delivered"] == delivered + c["qty"] and c["short"] == 0
        assert c["paid"] == paid + money_of(c["price"], c["qty"])
        assert trade_stage.check(world) == []


def main_bloc(world):
    return blocs.blocs(world)[0]


def second_bloc(world, *members, rep=OTHER):
    """OTHER の通貨を決済通貨にする、もう 1 つの圏。"""
    blocs.create(world, world.islands[OTHER], "もう 1 つの圏", True, world.turn)
    bloc = blocs.blocs(world)[-1]
    for i in members:
        assert blocs.join(world, world.islands[i], bloc) is None
    if rep != OTHER:
        assert blocs.transfer(world, bloc, rep) is None
    return bloc


def clause(world, currency=ISSUER, **extra):
    """offer と同じ中身の、条約の契約の条項。"""
    _, payload = offer(world, currency)
    keep = {k: payload[k] for k in ("good", "quantity", "price", "currency")}
    return {"type": "contract", "seller": SELLER, "turns": 4, **keep, **extra}


def treaty(*clauses, to=BUYER):
    return ("propose_treaty", {"partner": to, "clauses": list(clauses)})


def sign(t):
    return ("sign_treaty", {"treaty": t["id"]})


# --- 選べる通貨 -------------------------------------------------------------------------------


def test_only_the_two_currencies_when_off(game, world, off):
    assert contracts.settled_blocs(world, game.config) is None
    failed = turn(game, world, {SELLER: [offer(world), treaty(clause(world))]})
    assert failed == {SELLER: [OLD, OLD]}
    assert contracts.contracts(world) == [] and treaties.treaties(world) == []


def test_the_settlement_currency_of_a_bloc_both_belong_to(game, world, on, monkeypatch):
    """同じ圏の 2 国は、圏の決済通貨で結べる。荷は届き、代金は決済通貨で払われる。通貨を発行した国の
    国庫と国際収支は、契約の払いでは動かない。"""
    c = signed(game, world)
    assert c["currency"] == ISSUER
    issuer = world.islands[ISSUER]
    moved = []
    real = ContractCarriage._deliver

    def books():
        return ledger.money(issuer, ledger.GOV), dict(balance.flows(issuer))

    def watched(self, job, loads):
        before = books()
        real(self, job, loads)
        moved.append(books() != before)

    monkeypatch.setattr(ContractCarriage, "_deliver", watched)
    delivers(game, world, c, turns=4)
    assert len(moved) >= 4 and not any(moved)


def test_other_currencies_cannot_be_chosen(game, world, on):
    """片方だけが入っている圏・どちらも入っていない圏の決済通貨と、圏の決済通貨でない通貨は選べない。
    どちらかの国の通貨は、今までどおり選べる。"""
    assert turn(game, world, {SELLER: [offer(world, OTHER)]}) == {SELLER: [NEW]}
    assert turn(game, world, {SELLER: [offer(world, 99)]}) == {SELLER: [NEW]}
    bloc = second_bloc(world)  # OTHER だけの圏
    assert turn(game, world, {SELLER: [offer(world, OTHER)]}) == {SELLER: [NEW]}
    assert blocs.join(world, world.islands[SELLER], bloc) is None  # 売る国だけが入っている圏
    assert turn(game, world, {SELLER: [offer(world, OTHER)]}) == {SELLER: [NEW]}
    [failed] = logs(world, SELLER, "trade_request_failed")
    text = format_log(game.defs, failed.kind, failed.args)
    assert "両国が入っている貿易圏の決済通貨" in text
    assert contracts.contracts(world) == []
    for currency in (SELLER, BUYER):
        assert turn(game, world, {SELLER: [offer(world, currency)]}) == {}


def test_every_bloc_both_belong_to_counts(game, world, on):
    second_bloc(world, SELLER, BUYER)
    settled = contracts.settled_blocs(world, game.config)
    assert contracts.shared_currencies(settled, SELLER, BUYER) == [ISSUER, OTHER]
    assert contracts.shared_currencies(settled, SELLER, ISSUER) == []  # 相手の通貨は、いつも選べる
    delivers(game, world, signed(game, world, currency=OTHER))


# --- 見る時（段の初めの圏の様子） -------------------------------------------------------------


@pytest.mark.parametrize("by", [SELLER, BUYER])
def test_a_bloc_joined_in_the_same_turn_does_not_count(game, world, on, by):
    """申し込む国が相手の先でも後でも、同じターンの命令で入った圏の通貨は選べず、次のターンから選べる。"""
    other = BUYER if by == SELLER else SELLER
    bloc = second_bloc(world, by)
    orders = {by: [offer(world, OTHER, by)], other: [("join_bloc", {"bloc": bloc["id"]})]}
    assert turn(game, world, orders) == {by: [NEW]}
    assert other in bloc["members"]
    assert turn(game, world, {by: [offer(world, OTHER, by)]}) == {}


@pytest.mark.parametrize("by", [SELLER, BUYER])
def test_a_currency_changed_in_the_same_turn_does_not_count(game, world, on, by):
    """代表の国（番号は 2 国の間）が同じターンに決済通貨を替えても、どちらの国の申し込みも、替わる
    前の通貨だけが通る。"""
    bloc = main_bloc(world)
    change = ("bloc_settings", {"bloc": bloc["id"], "currency": OTHER})
    orders = {by: [offer(world, ISSUER, by), offer(world, OTHER, by)], ISSUER: [change]}
    assert turn(game, world, orders) == {by: [NEW]}
    assert bloc["currency"] == OTHER
    [c] = contracts.contracts(world)
    assert c["currency"] == ISSUER
    # 次のターンは替わった後の様子で見るので、前の通貨の申し込みは受けられない
    answer = SELLER if by == BUYER else BUYER
    assert turn(game, world, {answer: [accept(c)]}) == {answer: [NEW]}
    assert c["state"] == contracts.PROPOSED


def test_leaving_the_bloc_before_the_reply(game, world, on):
    """抜ける命令と同じターンに受けた契約は、まだ結べる。抜けた後は受けられず、12 ターンで
    流れる。"""
    first, late = proposed(game, world), proposed(game, world)
    leave = ("leave_bloc", {"bloc": main_bloc(world)["id"]})
    assert turn(game, world, {BUYER: [leave, accept(first)]}) == {}
    assert first["state"] == contracts.ACTIVE
    assert BUYER not in main_bloc(world)["members"]
    assert turn(game, world, {BUYER: [accept(late)]}) == {BUYER: [NEW]}
    assert late["state"] == contracts.PROPOSED
    while world.turn < late["created"] + contracts.KEEP_ENDED:
        assert late["state"] == contracts.PROPOSED
        step(game, world)
    assert late["state"] == contracts.ENDED


def test_turning_the_switch_off_keeps_signed_contracts(game, world, monkeypatch):
    """入から切に戻すと、結んだ契約はそのまま届き、返事待ちの契約と条約は受けられなくなる。NPC
    ユーザーは、貿易圏のせいにしないわけを添えて断る。"""
    raw = game.config.raw["trade"]
    monkeypatch.setitem(raw, "contract_bloc_currency", True)
    running, waiting = signed(game, world), proposed(game, world)
    assert turn(game, world, {SELLER: [treaty(clause(world))]}) == {}
    [t] = treaties.treaties(world)
    monkeypatch.setitem(raw, "contract_bloc_currency", False)
    answer = [kind for kind, p in npc_replies(game, world) if "今の決まりでは" in p["note"]]
    assert answer == ["cancel_contract", "refuse_treaty"]
    assert turn(game, world, {BUYER: [accept(waiting), sign(t)]}) == {BUYER: [OLD, OLD]}
    assert waiting["state"] == contracts.PROPOSED and t["state"] == treaties.PROPOSED
    assert running["currency"] == ISSUER
    delivers(game, world, running)


# --- 結んだ後 ---------------------------------------------------------------------------------


@pytest.mark.parametrize("change", ["leave", "currency", "dissolve"])
def test_a_signed_contract_keeps_its_currency(game, world, on, change):
    """買う国が圏を抜けても、決済通貨が替わっても、圏がなくなっても、契約はその通貨のまま届く。"""
    c = signed(game, world)
    bloc = main_bloc(world)
    leave = ("leave_bloc", {"bloc": bloc["id"]})
    orders = {
        "leave": {BUYER: [leave]},
        "currency": {ISSUER: [("bloc_settings", {"bloc": bloc["id"], "currency": OTHER})]},
        "dissolve": {i: [leave] for i in world.islands},
    }[change]
    assert turn(game, world, orders) == {}
    if change == "leave":
        assert BUYER not in main_bloc(world)["members"]
    elif change == "currency":
        assert main_bloc(world)["currency"] == OTHER
    else:
        assert blocs.blocs(world) == []
    settled = contracts.settled_blocs(world, game.config)
    assert ISSUER not in contracts.shared_currencies(settled, SELLER, BUYER)
    delivers(game, world, c)
    assert c["currency"] == ISSUER


def test_changing_the_terms_keeps_the_currency(game, world, on):
    c = signed(game, world)
    turn(game, world, {BUYER: [("leave_bloc", {"bloc": main_bloc(world)["id"]})]})
    change = {"contract": c["id"], "turns": 30}
    assert turn(game, world, {SELLER: [("propose_contract_change", change)]}) == {}
    [ch] = contracts.changes(world)
    assert turn(game, world, {BUYER: [("accept_contract_change", {"change": ch["id"]})]}) == {}
    assert c["turns"] == 30 and c["currency"] == ISSUER
    seller = world.islands[SELLER]
    payload = {**change, "currency": SELLER}  # 通貨は変更の申し込みに書けない
    check = check_order(game.defs, game.registry, seller, "propose_contract_change", payload)
    assert not check.ok


def test_short_of_the_settlement_currency(game, world, on, monkeypatch):
    """決済通貨が足りないターンは、払える分だけ届き、わけ（fx）と用意できた額を契約に残す。"""
    c = signed(game, world)
    for name in ("swap_quota", "swap_issuer_share"):  # 融通では借りられない世界にする
        monkeypatch.setitem(game.config.raw["fx"], name, 0)
    buyer = world.islands[BUYER]
    c["price"] *= 20
    due = money_of(c["price"], c["qty"])
    ledger.pay(buyer, ledger.CB, ledger.GOV, fxrates.to_own(buyer, ISSUER, 2 * due), "trade")
    held = fxmoney.holding(buyer, ledger.CB, ISSUER)
    issuer_cb, buyer_cb = (ISSUER, ledger.CB), (BUYER, ledger.CB)
    fxmoney.transfer(world, ISSUER, issuer_cb, buyer_cb, max(1, due // 4 - held), "trade")
    r = trade_stage._Round(world, _context(game, world))
    r._fx()
    _contracts(r)
    assert 0 < c["delivered"] < c["qty"] and c["short"] == c["qty"] - c["delivered"]
    assert c["short_why"] == "fx"
    assert c["fx"]["need"] == due and c["fx"]["reserve"] > 0 and c["fx"]["short"] > 0
    assert logs(world, BUYER, "contract_short") and logs(world, SELLER, "contract_short")
    assert trade_stage.check(world) == []


# --- 通貨を発行した国の島が世界から消えたとき -------------------------------------------------


def _context(game, world):
    return StageContext(
        defs=game.defs,
        config=game.config,
        registry=game.registry,
        formulas=game.engine.formulas,
        turn=world.turn + 1,
        seed=world.seed,
        stage="trade",
        before=world,
    )


def test_the_contract_ends_when_the_issuer_leaves_the_world(game, on):
    """発行した国の島が消えたターンも、為替と契約の処理は止まらない（買う国の中央銀行がその通貨を
    持っていても）。契約は届けずに終わり、返事待ちの申し込みは受けられない。"""
    world = generate_world(1, 3, game.config, game.defs)
    buyer, seller, issuer = world.islands.values()
    for island in world.islands.values():
        island_state(island)["since"] = 0
        fxrates.rates(island).update({str(issuer.id): BASIS} if island is not issuer else {})
    blocs.create(world, issuer, "試験の圏", True, 0)
    [bloc] = blocs.blocs(world)
    for island in (buyer, seller):
        assert blocs.join(world, island, bloc) is None
    settled = contracts.settled_blocs(world, game.config)
    payload = {
        "partner": seller.id,
        "side": "buy",
        "good": GOOD,
        "quantity": 1,
        "price": 1000,
        "currency": issuer.id,
        "indefinite": True,
    }
    for _ in range(2):
        assert contracts.propose(world, buyer, payload, 0, settled) is None
    running, waiting = contracts.contracts(world)
    assert contracts.accept(world, seller, running, 0, settled=settled) is None
    issuer_cb, buyer_cb = (issuer.id, ledger.CB), (buyer.id, ledger.CB)
    fxmoney.transfer(world, issuer.id, issuer_cb, buyer_cb, 5000, "trade")
    ledger.pay(buyer, ledger.CB, ledger.GOV, 5000, "trade")
    assert contracts.active(world, 1) == [running]

    del world.islands[issuer.id]
    assert contracts.active(world, 1) == []
    settled = contracts.settled_blocs(world, game.config)
    assert settled == []  # 圏の記録が残っていても、発行した国の島がない通貨は選べない
    assert contracts.accept(world, seller, waiting, 0, settled=settled) == NEW
    world_state(world)["blocs"] = []
    r = trade_stage._Round(world, _context(game, world))
    r._fx()
    _contracts(r)
    assert running["delivered"] == 0 and r.contract_fx == {}
    contracts.close(world, 1)
    assert running["state"] == contracts.ENDED and running["end"] == 2
    for island in (buyer, seller):
        [ended] = [e for e in island.log if e.kind == "contract_ended"]
        assert "契約" in format_log(game.defs, ended.kind, ended.args)


def test_a_treaty_is_fulfilled_when_the_issuer_leaves_the_world(game, world, on):
    """条約の契約の条項も終わり、どの国の違反にもしない。"""
    second_bloc(world, SELLER, BUYER)
    turn(game, world, {SELLER: [treaty(clause(world, OTHER))]})
    [t] = treaties.treaties(world)
    assert turn(game, world, {BUYER: [sign(t)]}) == {}
    [c] = contracts.contracts(world)
    assert t["state"] == treaties.IN_FORCE and c["currency"] == OTHER
    del world.islands[OTHER]
    contracts.close(world, world.turn + 1)
    assert c["state"] == contracts.ENDED
    treaties.upkeep(world, game.config, world.turn + 2)
    assert t["state"] == treaties.ENDED and t["end_reason"] == "fulfilled"
    assert t["violations"] == []


def test_what_was_under_way_when_the_issuer_leaves_the_world(game, world, on):
    """海の上の荷はそのまま届く。返事待ちの条約は署名できない。同じターンに受けた条件の変更は、
    「変えた」と「終わった」が続けて出ないよう、効かせずに契約を終える。終わる契約は、次のターンにも
    効く契約（留守を預かる政府が重なりと払いを数える）に入らない。"""
    second_bloc(world, SELLER, BUYER)
    c = signed(game, world, currency=OTHER)
    change = {"contract": c["id"], "turns": 30}
    orders = [treaty(clause(world, OTHER)), ("propose_contract_change", change)]
    assert turn(game, world, {SELLER: orders}) == {}
    [t] = treaties.treaties(world)
    [ch] = contracts.changes(world)
    [cargo] = [s for s in world_state(world)["shipments"] if s["kind"] == "contract"]
    assert cargo["ref"] == c["id"]
    buyer = world.islands[BUYER]
    assert contracts.accept_change(world, buyer, ch, world.turn + 1) is None
    assert contracts.next_turn_terms(world, c, world.turn + 1)["turns"] == 30

    del world.islands[OTHER]
    assert contracts.next_turn_terms(world, c, world.turn + 1) is None
    settled = contracts.settled_blocs(world, game.config)
    assert treaties.sign(world, game.config, buyer, t, world.turn + 1, settled) == NEW
    contracts.close(world, world.turn + 1)
    assert c["state"] == contracts.ENDED and c["turns"] == 12
    assert contracts.changes(world) == []
    for island in (world.islands[SELLER], buyer):
        kinds = [e.kind for e in island.log if e.kind in ("contract_changed", "contract_ended")]
        assert kinds == ["contract_ended"]
    world.turn = cargo["arrive"] - 1
    before = stock.total(buyer.warehouse, GOOD)
    trade_stage._Round(world, _context(game, world))._unload()
    assert stock.total(buyer.warehouse, GOOD) == before + c["qty"]
    assert cargo not in world_state(world)["shipments"]


# --- 条約の契約の条項 -------------------------------------------------------------------------


def test_a_treaty_contract_in_the_settlement_currency(game, world, on):
    assert turn(game, world, {SELLER: [treaty(clause(world))]}) == {}
    [t] = treaties.treaties(world)
    assert turn(game, world, {BUYER: [sign(t)]}) == {}
    [c] = contracts.contracts(world)
    assert c["treaty"] == t["id"] and c["currency"] == ISSUER and c["state"] == contracts.ACTIVE
    delivers(game, world, c)


def test_a_treaty_contract_outside_a_shared_bloc_is_refused(game, world, on):
    """片方だけが入っている圏の通貨は選べない（同じ条約で、相手をその圏に入れる約束をしていても）。"""
    bloc = second_bloc(world, SELLER, rep=SELLER)
    join = {"type": "bloc", "bloc": bloc["id"]}
    for clauses in ([clause(world, OTHER)], [join, clause(world, OTHER)]):
        assert turn(game, world, {SELLER: [treaty(*clauses)]}) == {SELLER: [NEW]}
    assert treaties.treaties(world) == []


@pytest.mark.parametrize("currency", [True, 2.0, "2", None])
def test_a_treaty_currency_must_be_a_country_number(game, world, on, currency):
    """条項の通貨は整数だけ（True は島 1 と、2.0 は島 2 と取り違える）。"""
    raw = {**clause(world), "currency": currency}
    assert cl.clean(raw, SELLER, ISSUER, game.config) == (None, OLD)


def test_a_treaty_is_not_signed_after_leaving_the_bloc(game, world, on):
    assert turn(game, world, {SELLER: [treaty(clause(world))]}) == {}
    [t] = treaties.treaties(world)
    turn(game, world, {BUYER: [("leave_bloc", {"bloc": main_bloc(world)["id"]})]})
    assert turn(game, world, {BUYER: [sign(t)]}) == {BUYER: [NEW]}
    assert t["state"] == treaties.PROPOSED and contracts.contracts(world) == []


def test_a_bloc_joined_by_a_treaty_counts_from_that_turns_trade_stage(game, world, on):
    """条約で圏に入ったターンは、同じ外交の段の条約の提案にはまだ使えず（署名が先に片づいても）、後に
    来る貿易の段の契約の命令には使える。"""
    bloc = second_bloc(world, SELLER, rep=SELLER)
    assert turn(game, world, {SELLER: [treaty({"type": "bloc", "bloc": bloc["id"]})]}) == {}
    [t] = treaties.treaties(world)
    orders = {SELLER: [treaty(clause(world, OTHER)), offer(world, OTHER)], BUYER: [sign(t)]}
    assert turn(game, world, orders) == {SELLER: [NEW]}
    assert BUYER in bloc["members"]
    assert [x["id"] for x in treaties.treaties(world)] == [t["id"]]  # 条約の提案は断られた
    [c] = contracts.contracts(world)  # 契約の申し込みは通った
    assert c["currency"] == OTHER and c["state"] == contracts.PROPOSED


# --- 変えない物 -------------------------------------------------------------------------------


def test_aid_and_reparations_keep_the_two_currencies(game, world, on):
    aid = {"partner": BUYER, "amount": 100, "currency": ISSUER}
    assert turn(game, world, {SELLER: [("send_aid", aid)]}) == {SELLER: [OLD]}
    clauses = (
        {"type": "aid", "payer": SELLER, "amount": 100, "currency": ISSUER},
        {
            "type": "peace",
            "reparations": {"payer": SELLER, "amount": 100, "due_turns": 5, "currency": ISSUER},
        },
    )
    for raw in clauses:
        assert cl.clean(raw, SELLER, BUYER, game.config) == (None, OLD)


def test_the_caretaker_government_still_takes_only_its_own_currency(game, world, on):
    world.islands[BUYER].ext[UNATTENDED] = True
    assert turn(game, world, {SELLER: [offer(world)]}) == {}
    [c] = contracts.contracts(world)
    assert c["state"] == contracts.ENDED and c["caretaker"] == BUYER
    assert "建ての契約だけを結びます" in c["notes"][-1]["text"]


def npc_replies(game, world):
    """BUYER を NPC ユーザーとして、届いた申し込みに返す命令。"""
    memory = {name: {} for name in ("grudges", "countered", "proposed", "answered", "shorts")}
    memory["seen"] = []
    ctx = Context(
        world,
        game.defs,
        game.config,
        Calendar(world.turn + 1),
        frozenset({BUYER}),
        {BUYER: {replies.MEMORY: memory}},
    )
    return [(p.kind, p.payload) for p in replies.replies_ministry(ctx)[BUYER]]


def test_npc_users_answer_and_the_answer_goes_through(game, world, on):
    """NPC ユーザーは、外貨建てを見る今の決まりで答える（手持ちの決済通貨が 3 か月分なければ、自国の
    通貨で返す）。もう選べない通貨の申し込みは、わけを添えて断る。どちらの返事も命令が通る。"""
    buyer = world.islands[BUYER]
    first = proposed(game, world)
    price = buyer.economy.prices[GOOD]
    buyer.markets = [r for r in buyer.markets if r.good != GOOD]
    buyer.markets.append(MarketRecord(GOOD, price, 6_000, 20_000, 6_000))
    for entity in (ledger.GOV, ledger.CB):
        held = fxmoney.holding(buyer, entity, ISSUER)
        if held:
            fxmoney.transfer(world, ISSUER, (BUYER, entity), (ISSUER, ledger.CB), held, "trade")
    answer = npc_replies(game, world)
    assert [kind for kind, _ in answer][:2] == ["cancel_contract", "propose_contract"]
    assert answer[1][1]["currency"] == BUYER
    assert turn(game, world, {BUYER: answer}) == {}
    assert first["state"] == contracts.ENDED

    late = proposed(game, world)
    assert turn(game, world, {SELLER: [treaty(clause(world))]}) == {}
    [t] = treaties.treaties(world)
    turn(game, world, {BUYER: [("leave_bloc", {"bloc": main_bloc(world)["id"]})]})
    answer = [(kind, p) for kind, p in npc_replies(game, world) if "もう選べない" in p["note"]]
    assert [(kind, p.get("contract"), p.get("treaty")) for kind, p in answer] == [
        ("cancel_contract", late["id"], None),
        ("refuse_treaty", None, t["id"]),
    ]
    assert turn(game, world, {BUYER: answer}) == {}
    assert late["state"] == contracts.ENDED and "もう選べない" in late["notes"][-1]["text"]
    assert t["state"] == treaties.REFUSED


@pytest.mark.parametrize("side", ["buy", "sell"])
def test_npc_users_take_a_good_offer_in_the_settlement_currency(game, world, on, side):
    """値段の見合う申し込みなら、NPC ユーザーは決済通貨のまま受ける（買い手なら払いの 3 か月分の決済
    通貨を持っているとき、売り手なら余りがあるとき）。次のターンから届く。"""
    npc = world.islands[BUYER]  # side は NPC ユーザーから見た向き
    c = proposed(game, world, side="buy" if side == "sell" else "sell", quantity=1)
    ref = npc.economy.prices[GOOD]
    c["price"] = fxrates.to_foreign(npc, ISSUER, ref)
    npc.markets = [r for r in npc.markets if r.good != GOOD]
    if side == "buy":
        npc.markets.append(MarketRecord(GOOD, ref, 6_000, 20_000, 6_000))
        due = 3 * money_of(c["price"], c["qty"])
        fxmoney.transfer(world, ISSUER, (ISSUER, ledger.CB), (BUYER, ledger.CB), due, "trade")
        ledger.pay(npc, ledger.CB, ledger.GOV, fxrates.to_own(npc, ISSUER, due), "trade")
    else:
        npc.markets.append(MarketRecord(GOOD, ref, 20_000, 20_000, 60_000))
        stock.add(npc.warehouse, GOOD, 50 * QUANTITY_SCALE, world.turn, game.defs.goods)
    kind, payload = npc_replies(game, world)[0]
    assert (kind, payload["contract"]) == ("accept_contract", c["id"])
    assert turn(game, world, {BUYER: [(kind, payload)]}) == {}
    assert c["state"] == contracts.ACTIVE and c["currency"] == ISSUER
    delivers(game, world, c)
