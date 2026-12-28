"""届いた条件の変更の申し込みを断る命令（FX-119。2026-12-27、公開世界の掲示板 t/25 #200。
docs/design/09-trade.md）。

- 断ると申し込みはすぐ消え、契約は前の条件のまま続く。断ったことは両方の国のログに出る
- 同じターンに相手が出し直す・取り下げる・契約をやめる・受けるのと重なっても、島の番号の順で結果が
  変わらない
- 断れるのは、相手から届いて返事を待っている申し込みだけ
"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core.game import load_game
from hakoniwa_core.log import format_log
from hakoniwa_core.orders import check_order
from hakoniwa_core.state import ORDER_DONE, ORDER_FAILED
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.trade import contracts
from hakoniwa_core.units import QUANTITY_SCALE
from tests.core.test_diplomacy import logs, step

GOOD = "coal"
PARTIES = [1, 2]
THIRD = 3
GONE = "reason_contract_change_unknown"


@pytest.fixture(scope="module")
def game():
    return load_game()


@pytest.fixture(scope="module")
def base(game):
    """貿易の始まった 3 島。島 1 が島 2 へ売る無期限の契約が続いている。"""
    world = generate_world(7, 3, game.config, game.defs)
    step(game, world)
    seller, buyer = (world.islands[i] for i in PARTIES)
    payload = {"partner": 2, "side": "sell", "good": GOOD, "quantity": 1, "price": 10}
    assert contracts.propose(world, seller, {**payload, "indefinite": True}, world.turn) is None
    [c] = contracts.contracts(world)
    assert contracts.accept(world, buyer, c, world.turn) is None
    return world


@pytest.fixture
def world(base):
    return copy.deepcopy(base)


def contract(world):
    [c] = contracts.contracts(world)
    return c


def propose(game, world, by, **terms):
    """島 by が条件の変更を申し込み、1 ターン進める。届いた申し込みを返す。"""
    step(
        game,
        world,
        {by: [("propose_contract_change", {"contract": contract(world)["id"], **terms})]},
    )
    [ch] = [ch for ch in contracts.changes(world) if ch["proposer"] == by]
    return ch


def refuse(ch, **extra):
    return ("refuse_contract_change", {"change": ch["id"], **extra})


def failed(world):
    """このターンに貿易の段で断られた命令のわけ（島の番号 → わけの並び）。"""
    out = {}
    for i in world.island_ids():
        for e in logs(world, i, "trade_request_failed"):
            out.setdefault(i, []).append(e.args["reason"])
    return out


@pytest.mark.parametrize("by", PARTIES)
def test_refusing_drops_the_proposal_and_keeps_the_terms(game, world, by):
    other = 3 - by
    ch = propose(game, world, by, quantity=5, price=99, turns=3)
    step(game, world, {other: [refuse(ch, note="今の値段で  お願いします")]})
    assert failed(world) == {}
    assert world.islands[other].orders[-1].status == ORDER_DONE
    c = contract(world)
    assert contracts.changes(world) == []
    assert c["state"] == contracts.ACTIVE and c.get("cancelled_by") is None
    assert (c["qty"], c["price"], c["end"], c["indefinite"]) == (QUANTITY_SCALE, 10, None, True)
    # 断ったことは両方の国のログに、だれが断ったかを書いて出す。わけの添え書きは相手に届く
    for i in PARTIES:
        [e] = logs(world, i, "contract_change_declined")
        text = format_log(game.defs, e.kind, e.args)
        assert text.startswith(f"{world.islands[other].name}が、契約（{c['id']}番。")
        assert f"条件の変更の申し込み（{ch['id']}番）を断りました（前の条件のまま続きます）" in text
    assert c["notes"][-1] == {"by": other, "turn": world.turn, "text": "今の値段で お願いします"}
    assert logs(world, by, "contract_note") and not logs(world, other, "contract_note")
    # 断られた国は、すぐに別の条件で申し込み直せる
    again = propose(game, world, by, price=11)
    assert again["id"] > ch["id"]


@pytest.mark.parametrize("by", PARTIES)
@pytest.mark.parametrize("move", ["again", "withdraw", "cancel", "accept"])
def test_overlaps_in_the_same_turn_do_not_depend_on_the_island_order(game, world, by, move):
    """相手が同じターンに同じ契約を動かしても、断るのは前から届いていた申し込みで、どちらの命令も
    通る。断る国の番号が先でも後でも同じ（FX-01）。"""
    other = 3 - by
    ch = propose(game, world, by, quantity=5)
    cid = contract(world)["id"]
    if move == "accept":
        theirs = propose(game, world, other, price=77)
    moves = {
        "again": lambda: ("propose_contract_change", {"contract": cid, "quantity": 7}),
        "withdraw": lambda: ("propose_contract_change", {"contract": cid}),
        "cancel": lambda: ("cancel_contract", {"contract": cid}),
        "accept": lambda: ("accept_contract_change", {"change": theirs["id"]}),
    }
    step(game, world, {by: [moves[move]()], other: [refuse(ch)]})
    assert failed(world) == {}
    assert [e.args["change"] for e in logs(world, by, "contract_change_declined")] == [ch["id"]]
    c = contract(world)
    left = contracts.changes(world)
    if move == "again":  # 出し直した申し込みは、新しい番号で残る
        assert [(x["proposer"], x["qty"]) for x in left] == [(by, 7 * QUANTITY_SCALE)]
    else:
        assert left == []
    assert c["qty"] == QUANTITY_SCALE
    assert c["price"] == (77 if move == "accept" else 10)
    assert c.get("cancelled_by") == (by if move == "cancel" else None)


@pytest.mark.parametrize("by", PARTIES)
def test_only_a_proposal_that_waits_for_our_answer_can_be_refused(game, world, by):
    other = 3 - by
    ch = propose(game, world, by, quantity=5)
    # 自分の申し込みと、よその国の契約の申し込みは断れない。番号のない申し込みも
    unknown = ("refuse_contract_change", {"change": ch["id"] + 1})
    step(game, world, {by: [refuse(ch)], THIRD: [refuse(ch)], other: [unknown]})
    assert failed(world) == {
        by: ["reason_contract_change_own"],
        THIRD: ["reason_contract_party"],
        other: [GONE],
    }
    assert world.islands[by].orders[-1].status == ORDER_FAILED
    assert contracts.changes(world) == [ch]
    [own], [gone] = (logs(world, i, "trade_request_failed") for i in (by, other))
    assert "取り下げるには、変える項目を何も書かずに" in format_log(game.defs, own.kind, own.args)
    assert "変更の申し込みは、もうありません" in format_log(game.defs, gone.kind, gone.args)
    # 受けると断るを一緒に出したら、断る方が通る（契約は前の条件のまま）。もう一度は断れない
    accept = ("accept_contract_change", {"change": ch["id"]})
    step(game, world, {other: [accept, refuse(ch), refuse(ch)]})
    assert failed(world) == {other: [GONE, GONE]}
    assert contracts.changes(world) == [] and contract(world)["qty"] == QUANTITY_SCALE


def test_an_accepted_change_is_no_longer_waiting_for_an_answer(game, world):
    ch = propose(game, world, 1, quantity=5)
    buyer = world.islands[2]
    assert contracts.accept_change(world, buyer, ch, world.turn) is None
    assert contracts.refuse_change(world, buyer, ch) == GONE
    contracts.close(world, world.turn)
    assert contract(world)["qty"] == 5 * QUANTITY_SCALE


@pytest.mark.parametrize("by", PARTIES)
def test_accepting_the_same_proposal_twice_is_logged_once(game, world, by):
    """同じ申し込みを受ける命令を 1 ターンに 2 つ並べても、通るのは 1 つ目だけで、受けたログと
    添え書きは 1 回ずつ（W-428）。"""
    other = 3 - by
    ch = propose(game, world, by, quantity=5)
    accept = ("accept_contract_change", {"change": ch["id"], "note": "よろしくお願いします"})
    step(game, world, {other: [accept, accept]})
    assert failed(world) == {other: [GONE]}
    assert [o.status for o in world.islands[other].orders[-2:]] == [ORDER_DONE, ORDER_FAILED]
    assert [len(logs(world, i, "contract_change_accepted")) for i in PARTIES] == [1, 1]
    assert len(logs(world, by, "contract_note")) == 1 and len(contract(world)["notes"]) == 1
    assert contract(world)["qty"] == 5 * QUANTITY_SCALE and contracts.changes(world) == []


def test_the_order_names_a_proposal_by_its_number(game, world):
    def ok(payload):
        kind, buyer = "refuse_contract_change", world.islands[2]
        return check_order(game.defs, game.registry, buyer, kind, payload).ok

    assert ok({"change": 1}) and ok({"change": 1, "note": "わ" * 120})
    for payload in ({}, {"change": 0}, {"change": "1"}, {"change": 1, "contract": 1}):
        assert not ok(payload)
