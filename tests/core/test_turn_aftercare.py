"""つまずいたターンの後始末（GT-54・GT-57）: 守りで払えなかった約束の期日を延ばすこと、休みを遊ぶ
人に知らせること、守りが動いた記録、ひと月休んだ国の記録の補い。
"""

from __future__ import annotations

import copy
import re
from pathlib import Path

import pytest

import hakoniwa_core
from hakoniwa_core.autoplan import queue_orders
from hakoniwa_core.diplomacy import treaties
from hakoniwa_core.game import load_game
from hakoniwa_core.log import format_log
from hakoniwa_core.state import FacilityBook, IslandState, MarketRecord
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.trade import contracts
from hakoniwa_core.turn import aftercare
from hakoniwa_core.turn.relief import Fault, Relief
from hakoniwa_core.turn.rerun import Outcome
from tests.core.test_diplomacy import logs, peace_with_reparations, propose, sign, step

PAYER, PAYEE, OTHER = 2, 1, 3
PAY = {PAYER: [("send_aid", {"partner": PAYEE, "amount": 1000, "currency": PAYER})]}
# 払いが守りで止まる、外し方の全部
STOPS = {
    "payer rests": {"resting": [PAYER]},
    "payer's orders fail": {"orders": [PAYER]},
    "payer's trade rests": {"no_trade": [PAYER]},
    "payee rests": {"resting": [PAYEE]},
    "payee's trade rests": {"no_trade": [PAYEE]},
    "trade orders fail": {"handed": ["trade"]},
    "trade closed": {"closed": ["trade"]},
}


@pytest.fixture(scope="module")
def game():
    return load_game()


@pytest.fixture(scope="module")
def base(game):
    world = generate_world(7, 3, game.config, game.defs)
    for island in world.islands.values():
        island.regime["politics"] = "authoritarian"
    return world


@pytest.fixture
def world(base):
    return copy.deepcopy(base)


def relieved(game, world, queue=None, stage="market", island=OTHER, **what):
    """命令を並べ、what を外して 1 ターン進め、後始末をする。守りが動いた記録を返す。"""
    for island_id, items in (queue or {}).items():
        queue_orders(world.islands[island_id], items)
    relief = Relief(**{kind: frozenset(items) for kind, items in what.items()})
    report = game.engine.run_turn(world, relief)
    fault = Fault(stage, island, "IndexError", "a.py:1", "list index out of range", (island,))
    return aftercare.settle(game.engine, Outcome(world, report, relief, [fault], 2))


# --- 約束の期日 ---------------------------------------------------------------------------------


@pytest.mark.parametrize("stop", STOPS.values(), ids=STOPS)
def test_reparations_stopped_by_the_guard_are_due_a_month_later(game, world, stop):
    t = peace_with_reparations(game, world, due=2)
    rep = t["clauses"][0]["reparations"]
    due = rep["due"]
    while world.turn < due - 1:
        step(game, world)
    relieved(game, world, PAY, **stop)
    assert world.turn == due and rep["paid"] == 0 and rep["due"] == due + 1
    for i in (PAYER, PAYEE):
        [entry] = logs(world, i, "reparations_postponed")
        assert entry.args["until"] == due + 1
        assert format_log(game.defs, entry.kind, entry.args)
    for island in world.islands.values():  # 休んだ国の命令は待っているので、二重に払わない
        island.orders.clear()
    step(game, world, PAY)
    step(game, world)
    assert rep["state"] == "paid" and t["state"] == treaties.ENDED and t["violations"] == []


@pytest.mark.parametrize("queue", [None, PAY], ids=["unpaid", "paid"])
def test_a_due_date_does_not_move_for_another_countrys_trouble(game, world, queue):
    t = peace_with_reparations(game, world, due=2)
    rep = t["clauses"][0]["reparations"]
    due = rep["due"]
    while world.turn < due - 1:
        step(game, world)
    relieved(game, world, queue, resting=[OTHER])
    assert rep["due"] == due and not logs(world, PAYER, "reparations_postponed")
    step(game, world)
    assert rep["state"] == ("paid" if queue else "defaulted")
    assert len(t["violations"]) == (0 if queue else 1)


def aid_treaty(game, world, **clause):
    clause = {"type": "aid", "payer": PAYER, "amount": 1000, "currency": PAYER, **clause}
    t = propose(game, world, PAYER, PAYEE, [clause])
    sign(game, world, t["id"], PAYEE)
    t = treaties.find(world, t["id"])
    assert t["state"] == treaties.IN_FORCE
    return t, t["clauses"][0]


@pytest.mark.parametrize("stop", STOPS.values(), ids=STOPS)
def test_promised_aid_stopped_by_the_guard_is_due_a_month_later(game, world, stop):
    """止まった回だけでなく、後の回の期日もひと月ずつ延びる。"""
    t, aid = aid_treaty(game, world, period=1, count=2)
    start = aid["start"]
    while world.turn < start:
        step(game, world)
    relieved(game, world, PAY, **stop)  # 1 回目の期日
    assert world.turn == start + 1 and aid["start"] == start + 1 and aid["paid"] == 0
    for i in (PAYER, PAYEE):
        [entry] = logs(world, i, "treaty_aid_postponed")
        assert entry.args["until"] == world.turn + 1 and format_log(
            game.defs, entry.kind, entry.args
        )
    for island in world.islands.values():
        island.orders.clear()
    step(game, world, PAY)
    step(game, world, PAY)
    step(game, world)
    assert aid["done"] and aid["paid"] == 2000 and t["violations"] == []


def test_promised_aid_moves_only_when_the_month_is_due(game, world):
    """期日でない月と、もう届いている回では延ばさない。"""
    t, aid = aid_treaty(game, world, period=2, count=3)
    start = aid["start"]
    while world.turn < start:
        step(game, world)
    relieved(game, world, resting=[PAYER])  # 期日の前の月
    assert aid["start"] == start and not logs(world, PAYER, "treaty_aid_postponed")
    step(game, world, PAY)  # 1 回目の期日に払った
    step(game, world, {PAYER: PAY[PAYER]})  # 2 回目の分を先に払った
    relieved(game, world, resting=[PAYER])  # 2 回目の期日
    assert aid["start"] == start and aid["paid"] == 2000
    step(game, world)
    assert t["violations"] == []


def test_promised_aid_after_a_month_without_the_diplomacy_stage(game, world):
    """外交の段を閉じた月は、済んだ回の数が増えない。続けてつまずいても、その月の回を延ばす。"""
    t, aid = aid_treaty(game, world, period=1, count=3)
    start = aid["start"]
    while world.turn < start:
        step(game, world)
    step(game, world, PAY)  # 1 回目
    assert aid["done_count"] == 0  # 数えるのは、次の月の外交の段
    relieved(game, world, PAY, closed=["diplomacy", "trade"])  # 2 回目の期日
    assert aid["start"] == start + 1
    for island in world.islands.values():
        island.orders.clear()
    step(game, world, PAY)
    step(game, world, PAY)
    step(game, world)
    assert aid["done"] and t["violations"] == []


# --- 遊ぶ人への知らせ ---------------------------------------------------------------------------


def told(world, island_id):
    return {e.kind: e.args for e in world.islands[island_id].log if e.kind.startswith("relief_")}


def deal(world, seller, buyer):
    offer = {"side": "sell", "good": "coal", "quantity": 1, "price": 9, "turns": 9}
    offer["partner"] = buyer
    assert contracts.propose(world, world.islands[seller], offer, world.turn) is None
    c = contracts.contracts(world)[-1]
    assert contracts.accept(world, world.islands[buyer], c, world.turn) is None


def test_only_contracts_that_skipped_the_month_are_told(game, world):
    """契約の相手への知らせは、この月に動くはずだった契約だけ。最後の月の契約は、貿易の段の終わりで
    「終わり」になった後でも知らせる。この月に受けた契約と、返事待ちの申し込みは知らせない。"""
    step(game, world)
    deal(world, 1, 2)
    contracts.contracts(world)[-1]["end"] = world.turn + 2  # 次の月が最後
    offer = {"side": "sell", "good": "coal", "quantity": 1, "price": 9, "turns": 9, "partner": 2}
    assert contracts.propose(world, world.islands[3], offer, world.turn) is None
    waiting = contracts.contracts(world)[-1]
    accept = {2: [("accept_contract", {"contract": waiting["id"]})]}
    quiet = copy.deepcopy(world)
    relieved(game, world, accept, no_trade=[1, 3])
    last, fresh = contracts.contracts(world)
    assert (last["state"], last["end"]) == (contracts.ENDED, world.turn + 1)
    assert (fresh["state"], fresh["start"]) == (contracts.ACTIVE, world.turn + 1)
    told_of = [e.args["country"] for e in logs(world, 2, "relief_partner_rested")]
    assert told_of == [world.islands[1].name]
    relieved(game, quiet, no_trade=[3])
    assert contracts.contracts(quiet)[-1]["state"] == contracts.PROPOSED
    assert logs(quiet, 2, "relief_partner_rested") == []


def test_everyone_concerned_is_told_what_was_closed(game, world):
    step(game, world)
    deal(world, 1, 2)
    name = world.islands[2].name
    quiet = copy.deepcopy(world)
    relieved(game, world, resting=[2])
    assert told(world, 2) == {"relief_rested": {}}
    assert told(world, 1) == {"relief_partner_rested": {"country": name}}
    assert told(world, 3) == {}
    relieved(game, world, no_trade=[2])
    assert told(world, 2) == {"relief_trade_rested": {}}
    assert told(world, 1) == {"relief_partner_rested": {"country": name}}
    relieved(game, world, closed=["stocks", "trade"], no_trade=[2])  # 貿易は全部の国が休み
    for i in (1, 2, 3):
        assert told(world, i) == {"relief_stage_closed": {"stages": ["trade", "stocks"]}}
    text = format_log(game.defs, "relief_stage_closed", told(world, 1)["relief_stage_closed"])
    assert "全部の国で、貿易・株の売り買いが休み" in text
    for kind, args in (("relief_rested", {}), ("relief_trade_rested", {})):
        assert "ひと月" in format_log(game.defs, kind, args)
    assert name in format_log(game.defs, "relief_partner_rested", {"country": name})
    relieved(game, quiet, orders=[3])  # 命令を失敗にしただけなら、わけは命令のほうに書いてある
    assert [told(quiet, i) for i in (1, 2, 3)] == [{}, {}, {}]


# --- 守りが動いた記録 ---------------------------------------------------------------------------


def test_the_record_says_what_was_left_out_and_for_how_long(game, world):
    record = relieved(game, world, resting=[OTHER])
    assert record == {
        "turn": 1,
        "tries": 2,
        "faults": [{"stage": "market", "island": OTHER, "error": "IndexError", "where": "a.py:1"}],
        "order": [],
        "orders": [],
        "no_trade": [],
        "resting": [OTHER],
        "handed": [],
        "closed": [],
        "months": 1,
    }
    assert world.ext["relief_log"] == [record]
    assert relieved(game, world, resting=[OTHER])["months"] == 2
    assert relieved(game, world, island=1, resting=[1])["months"] == 1  # 別の国
    assert relieved(game, world, island=1, resting=[1])["months"] == 2
    step(game, world)  # つまずかなかった月をはさんだ
    assert relieved(game, world, island=1, resting=[1])["months"] == 1
    assert [r["turn"] for r in world.ext["relief_log"]] == [1, 2, 3, 4, 6]


def test_only_the_last_records_are_kept(game, world, monkeypatch):
    monkeypatch.setattr(aftercare, "KEEP", 3)
    for n in range(5):
        assert relieved(game, world, resting=[OTHER])["months"] == min(n + 1, 3)
    assert [r["turn"] for r in world.ext["relief_log"]] == [3, 4, 5]


# --- 前の月の記録で補う -------------------------------------------------------------------------


def test_last_months_records_fill_a_rested_month():
    """この月に世界の段が書いた統計は、この月の値を使う。戦いや移民の数は、写すと 2 度数える。"""
    island = IslandState(1, "島", 0, 0, 1, [])
    island.stats = {"titles": 2.0, "fx.reserves": 5}
    market = MarketRecord("food", 10, 1, 1, 1)
    book = FacilityBook(3, {}, 1, 0, 0)
    last = {"gdp": 7.0, "fx.reserves": 4, "titles": 1.0}
    last |= {"military.killed": 9, "military.soldiers": 8}
    aftercare.carry(island, last, [market], [book])
    assert island.stats == {"gdp": 7.0, "fx.reserves": 5, "titles": 2.0, "military.soldiers": 8}
    assert island.markets == [market] and island.books == [book]


CORE = Path(hakoniwa_core.__file__).parent


def written(*paths: str, pattern: str = r'stats\[f?"([a-z_.]+)') -> set[str]:
    """計算のファイルが書く統計の名前（{ } の入る所の前まで）。"""
    files = [f for path in paths for f in CORE.glob(path)]
    assert len(files) >= len(paths)
    text = "\n".join(f.read_text(encoding="utf-8") for f in files)
    return set(re.findall(pattern, text))


def test_what_happened_in_world_stages_is_not_carried():
    """世界の段は、休んだ国でも動く。その段が書く統計は、前の月から写さない（貿易と国債の段からは
    外すので、その 2 つの段が書く物は写す）。新しく足したら aftercare.NOT_CARRIED にも足す。"""
    stages = [f"modules/{m}/*.py" for m in ("operations", "migration", "stocks", "experience")]
    names = written("military/*.py", *stages) | {"trade.ships_sunk", "trade.cargo_sunk"}
    assert {"military.killed", "civil_war.dead", "migration.left", "stocks.index"} <= names
    assert not [n for n in names if aftercare.carried(n)]
    # 国ごとの段が書く物は写す（休んだ月に、兵の数などのグラフに穴を空けない）
    own = written("modules/military/*.py")
    events = {"military.starved", "military.deserted"}
    assert events < own and {n for n in own if not aftercare.carried(n)} == events


def test_what_happened_last_month_is_not_carried():
    """その月に起きた事の数は、国ごとの段が書く物でも写さない（写すと、休んだ月にも、同じ数の会社が
    倒産し、人が餓死したように見える）。1 件ずつ数え上げる統計を足したら、NOT_CARRIED にも足す。"""
    one_by_one = r'stats\["([a-z_.]+)"\] = \(?\s*[\w.]*stats\.get\("\1", 0\) \+ 1\b'
    counted = written("**/*.py", pattern=one_by_one)
    assert {"firms.bankrupt", "banks.failed", "fx.peg_broken"} <= counted
    more = {"aid.sent", "population.starved", "layer.jobless.starved", "population.relocated"}
    assert not [n for n in counted | more if aftercare.carried(n)]
    levels = {"gdp", "fx.reserves", "firms.count", "firms.private", "population.births"}
    assert all(aftercare.carried(n) for n in levels)
