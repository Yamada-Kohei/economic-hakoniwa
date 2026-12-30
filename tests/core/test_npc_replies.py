"""NPC ユーザーの返事の係（hakoniwa_core/npc/replies.py。2026-12-05）。

届いた申し込みに必ず返事をし（受ける・断る・条件を変えて返す）、わけを添え書きで相手に見せる。
条約にも署名か断りで返す。入札に札を入れ、自分の不足から申し込む。世界の状態は書き換えない。
"""

from __future__ import annotations

import copy
from dataclasses import replace
from types import SimpleNamespace

import pytest

from hakoniwa_core import npc
from hakoniwa_core.autoplan import plan_turn, queue_orders
from hakoniwa_core.diplomacy import treaties
from hakoniwa_core.npc import replies
from hakoniwa_core.npc.calendar import Calendar
from hakoniwa_core.npc.mind import Context
from hakoniwa_core.state import ORDER_PENDING, MarketRecord, OrderState
from hakoniwa_core.state.serialize import world_to_dict
from hakoniwa_core.trade import contracts
from hakoniwa_core.units import QUANTITY_SCALE
from tests.core.test_finance import game as game  # noqa: F401  （試験の部品を使い回す）
from tests.core.test_finance import warmed as warmed  # noqa: F401

NPC = 1  # NPC ユーザーの島（市場経済）
PLAYER = 2  # 遊ぶ人の島（混合経済）


def _fresh(warmed):
    """温めた世界の写し。温めの最後の月から次の月へ繰り越された命令（行政力を待つ道路など。ゲームの
    正しい動き）は外す: 残っていると、試験が並べた申し込みが先に行政力を取られて 1 か月遅れる。"""
    world = copy.deepcopy(warmed)
    for island in world.islands.values():
        island.orders = [o for o in island.orders if o.status != ORDER_PENDING]
    return world


def _market(island, good, demand, volume, supply, price=None):
    """前の月の市場の記録を、試験の形に置き換える（量は 1000 分の 1 単位）。"""
    island.markets = [r for r in island.markets if r.good != good]
    island.markets.append(
        MarketRecord(good, price or island.economy.prices[good], volume, demand, supply)
    )


def _ctx(game, world, turn=None):  # noqa: F811
    turn = world.turn + 1 if turn is None else turn
    memory = {NPC: {"version": npc.MEMORY_VERSION, "persona": npc.STEAM}}
    return Context(world, game.defs, game.config, Calendar(turn), frozenset({NPC}), memory)


def _memory():
    return {
        "grudges": {},
        "countered": {},
        "proposed": {},
        "answered": {},
        "seen": [],
        "shorts": {},
    }


def _step(game, world, extra):  # noqa: F811
    """標準の計画に extra（島 → 命令の並び）を足して 1 ターン回す。"""
    for island in world.islands.values():
        # 足す命令を先に並べる（標準の計画の命令の後ろだと、行政力が足りず繰り越されることがある）
        queue_orders(island, extra.get(island.id, []))
        queue_orders(island, plan_turn(island, game.defs, game.config, world.turn + 1))
    game.engine.run_turn(world)


def _step_until(game, world, extra, done, turns=3):  # noqa: F811
    """extra を並べて回し、done() になるまで最大 turns ターン回す。前の月から残った命令が
    先に行政力を使うと、足した命令は次の月へ繰り越される（ゲームの正しい動き）ので、
    繰り越しの分まで待つ。"""
    _step(game, world, extra)
    for _ in range(turns - 1):
        if done():
            return
        _step(game, world, {})


def _npc_orders(game, world):  # noqa: F811
    plans = npc.plan_world(world, [NPC], game.defs, game.config, persona=npc.STEAM)
    return plans[NPC]


def _terms(world, side, good, qty, price_factor=1.0):
    island = world.islands[NPC]
    price = int(island.economy.prices[good] * price_factor)
    return replies.Terms(PLAYER, side, good, qty, price, NPC, 12)


# --- 判断 ---------------------------------------------------------------------------------------


def test_buys_what_is_short_at_a_fair_price(game, warmed):  # noqa: F811
    world = _fresh(warmed)
    island = world.islands[NPC]
    _market(island, "wood", demand=10_000, volume=4_000, supply=4_000)
    # 量は、国の予算の線（_budget_limit）よりずっと小さくする（ここで見るのは、足りなさと値段）
    v = replies.judge(_ctx(game, world), island, _terms(world, "buy", "wood", 2_000), _memory())
    assert v.answer == replies.ACCEPT and "木材" in v.reason


def test_declines_to_buy_what_is_not_short(game, warmed):  # noqa: F811
    world = _fresh(warmed)
    island = world.islands[NPC]
    _market(island, "wood", demand=100_000, volume=100_000, supply=120_000)
    v = replies.judge(_ctx(game, world), island, _terms(world, "buy", "wood", 10_000), _memory())
    assert v.answer == replies.DECLINE and "足りている" in v.reason


def test_counters_a_dear_price_and_too_much_quantity(game, warmed):  # noqa: F811
    world = _fresh(warmed)
    island = world.islands[NPC]
    _market(island, "wood", demand=10_000, volume=6_000, supply=6_000)
    terms = _terms(world, "buy", "wood", 20_000, price_factor=1.5)
    v = replies.judge(_ctx(game, world), island, terms, _memory())
    assert v.answer == replies.COUNTER
    assert v.counter.price <= island.economy.prices["wood"] * (1 + replies.BUY_PREMIUM)
    assert v.counter.qty == 4_000  # 足りない分（0.1 単位に切り捨て）
    assert "申し込み直します" in v.reason
    # 1 年のうちに同じ相手・同じ財へ 2 度は返さない（断る）
    memory = _memory()
    memory["countered"][f"{PLAYER}:wood"] = world.turn
    again = replies.judge(_ctx(game, world), island, terms, memory)
    assert again.answer == replies.DECLINE and "考えます" in again.reason


def test_sells_spare_and_keeps_food_in_a_famine(game, warmed):  # noqa: F811
    world = _fresh(warmed)
    island = world.islands[NPC]
    _market(island, "grain", demand=100_000, volume=100_000, supply=300_000)
    terms = _terms(world, "sell", "grain", 20_000)
    assert replies.judge(_ctx(game, world), island, terms, _memory()).answer == replies.ACCEPT
    # 売れる余りより多ければ、余りの量で返す
    big = replace(terms, qty=900_000)
    v = replies.judge(_ctx(game, world), island, big, _memory())
    assert v.answer == replies.COUNTER and v.counter.qty <= replies.spare(island, "grain")
    island.stats["food.ratio"] = 0.8
    v = replies.judge(_ctx(game, world), island, terms, _memory())
    assert v.answer == replies.DECLINE and "食べ物" in v.reason


def test_declines_partners_that_broke_promises(game, warmed):  # noqa: F811
    world = _fresh(warmed)
    island = world.islands[NPC]
    _market(island, "wood", demand=10_000, volume=4_000, supply=4_000)
    memory = _memory()
    memory["grudges"][str(PLAYER)] = [world.turn] * replies.GRUDGE_LIMIT
    v = replies.judge(_ctx(game, world), island, _terms(world, "buy", "wood", 5_000), memory)
    assert v.answer == replies.DECLINE and "約束" in v.reason


def test_never_sells_arms(game, warmed):  # noqa: F811
    world = _fresh(warmed)
    island = world.islands[NPC]
    v = replies.judge(_ctx(game, world), island, _terms(world, "sell", "weapons", 1_000), _memory())
    assert v.answer == replies.DECLINE


# --- 命令の列を通す ------------------------------------------------------------------------------


def _offer(game, world, side, good, qty, price):  # noqa: F811
    """遊ぶ人の島から NPC ユーザーへ契約を申し込み、1 ターン回して申し込みを返す。"""
    proposal = {
        "partner": NPC,
        "side": side,
        "good": good,
        "quantity": qty,
        "price": price,
        "currency": NPC,
        "turns": 12,
    }
    _step(game, world, {PLAYER: [("propose_contract", proposal)]})
    return [c for c in contracts.of_island(world, NPC) if c["state"] == contracts.PROPOSED][-1]


def test_reply_accepts_through_the_order_queue_with_a_note(game, warmed):  # noqa: F811
    world = _fresh(warmed)
    price = world.islands[NPC].economy.prices["wood"]
    c = _offer(game, world, "sell", "wood", 1.0, price)
    # 申し込みを出す 1 ターンの間に相場が動いても、相場どおりの値段の申し込みとして見せる
    world.islands[NPC].economy.prices["wood"] = price
    _market(world.islands[NPC], "wood", demand=10_000, volume=4_000, supply=4_000)
    before = world_to_dict(world)
    plan = _npc_orders(game, world)
    assert world_to_dict(world) == before  # 世界を書き換えない
    kinds = [k for k, _ in plan.orders]
    assert kinds[0] == "accept_contract" and plan.orders[0][1]["note"]
    assert plan.memory["persona"] == npc.STEAM
    cid = c["id"]
    _step_until(
        game,
        world,
        {NPC: plan.orders},
        lambda: contracts.find(world, cid)["state"] != contracts.PROPOSED,
    )
    c = contracts.find(world, cid)
    assert c["state"] == contracts.ACTIVE
    assert c["notes"][-1]["by"] == NPC
    assert any(e.kind == "contract_note" for e in world.islands[PLAYER].log)


def test_reply_declines_with_a_note_and_a_decline_log(game, warmed):  # noqa: F811
    world = _fresh(warmed)
    # NPC ユーザーに自動車を売ってもらう申し込み。売れる余りがない
    c = _offer(game, world, "buy", "automobile", 1.0, 1)
    _market(world.islands[NPC], "automobile", demand=100_000, volume=100_000, supply=0)
    world.islands[NPC].warehouse.pop("automobile", None)
    plan = _npc_orders(game, world)
    assert plan.orders[0][0] == "cancel_contract"
    _step(game, world, {NPC: plan.orders})
    assert contracts.find(world, c["id"])["state"] == contracts.ENDED
    kinds = [e.kind for e in world.islands[PLAYER].log]
    assert "contract_declined" in kinds and "contract_note" in kinds
    # 次の月は、もう返事をした申し込みが無いので何も出さない
    plan = _npc_orders(game, world)
    assert not [k for k, p in plan.orders if p.get("contract") == c["id"]]


def test_changes_of_terms_are_accepted_or_refused_with_a_note(game, warmed):  # noqa: F811
    """届いた条件の変更（FX-70）にも必ず返事をする: 見合えば受け、見合わなければ断る命令（FX-119）で
    断る（申し込みはすぐ消える）。自分の変更の申し込みが同じ契約に残っていても断れる。"""
    world = _fresh(warmed)
    user = world.islands[NPC]
    price = user.economy.prices["wood"]
    payload = {"partner": NPC, "side": "sell", "good": "wood", "quantity": 1, "price": price}
    payload |= {"currency": NPC, "turns": 24}
    player = world.islands[PLAYER]
    assert contracts.propose(world, player, payload, world.turn) is None
    c = contracts.contracts(world)[-1]
    assert contracts.accept(world, user, c, world.turn) is None

    def asked(**terms):
        assert contracts.propose_change(world, player, c, terms, world.turn) is None
        _market(user, "wood", demand=10_000, volume=4_000, supply=4_000, price=price)
        [ch] = [ch for ch in contracts.changes(world) if ch["proposer"] == PLAYER]
        [(kind, answer)] = [o for o in _npc_orders(game, world).orders if "change" in o[1]]
        assert answer["change"] == ch["id"] and answer["note"]
        return ch, kind, answer

    assert contracts.propose_change(world, user, c, {"quantity": 2}, world.turn) is None
    ch, kind, answer = asked(price=price * 3)
    assert kind == "refuse_contract_change"
    _step(game, world, {NPC: [(kind, answer)]})
    assert contracts.find_change(world, ch["id"]) is None and c["price"] == price
    kinds = [e.kind for e in player.log]
    assert "contract_change_declined" in kinds and "contract_note" in kinds
    user.economy.prices["wood"] = price  # 回した 1 ターンの間に動いた相場を戻す
    _, kind, _ = asked(quantity=1.5)
    assert kind == "accept_contract_change"


def test_counter_offer_declines_and_proposes_again(game, warmed):  # noqa: F811
    world = _fresh(warmed)
    price = world.islands[NPC].economy.prices["wood"]
    c = _offer(game, world, "sell", "wood", 1.0, price * 3)
    _market(world.islands[NPC], "wood", demand=10_000, volume=4_000, supply=4_000)
    plan = _npc_orders(game, world)
    assert [k for k, _ in plan.orders[:2]] == ["cancel_contract", "propose_contract"]
    payload = plan.orders[1][1]
    assert (
        payload["partner"] == PLAYER and payload["side"] == "buy" and payload["price"] < price * 3
    )

    def proposed_again():
        return any(x["proposer"] == NPC for x in contracts.of_island(world, NPC))

    _step_until(game, world, {NPC: plan.orders}, proposed_again)
    assert contracts.find(world, c["id"])["state"] == contracts.ENDED
    new = [x for x in contracts.of_island(world, NPC) if x["proposer"] == NPC]
    assert new and new[-1]["state"] == contracts.PROPOSED and new[-1]["notes"]


def test_treaty_replies(game, warmed):  # noqa: F811
    world = _fresh(warmed)
    for clause in ("alliance", "non_aggression"):  # 行政力で繰り越されないよう 1 ターンに 1 つ
        proposal = {"partner": NPC, "clauses": [{"type": clause}]}
        _step(game, world, {PLAYER: [("propose_treaty", proposal)]})
    alliance, pact = treaties.of_island(world, NPC)[-2:]
    plan = _npc_orders(game, world)
    answers = {p["treaty"]: k for k, p in plan.orders if "treaty" in p}
    assert answers == {alliance["id"]: "refuse_treaty", pact["id"]: "sign_treaty"}
    _step(game, world, {NPC: plan.orders})
    assert treaties.find(world, alliance["id"])["state"] == treaties.REFUSED
    assert treaties.find(world, alliance["id"])["notes"][-1]["by"] == NPC
    assert any(e.kind == "treaty_note" for e in world.islands[PLAYER].log)


def test_bids_on_tenders_for_spare_goods(game, warmed):  # noqa: F811
    world = _fresh(warmed)
    cap = world.islands[NPC].economy.prices["grain"] * 3
    tender = {"good": "grain", "quantity": 1.0, "turns": 6, "cap": cap, "deadline": 3}
    _step(game, world, {PLAYER: [("open_tender", tender)]})
    _market(world.islands[NPC], "grain", demand=100_000, volume=100_000, supply=500_000)
    plan = _npc_orders(game, world)
    bids = [p for k, p in plan.orders if k == "bid_tender"]
    assert len(bids) == 1 and bids[0]["good"] == "grain" and bids[0]["price"] <= cap


def test_proposes_from_own_shortage_on_quarter_months(game, warmed):  # noqa: F811
    world = _fresh(warmed)
    for island in world.islands.values():
        _market(island, "wood", demand=100_000, volume=100_000, supply=100_000)
    _market(world.islands[NPC], "wood", demand=1_000_000, volume=200_000, supply=200_000)
    _market(world.islands[PLAYER], "wood", demand=100_000, volume=100_000, supply=900_000)
    quarter = next(t for t in range(world.turn + 1, world.turn + 4) if Calendar(t).quarter_start)
    ctx = _ctx(game, world, quarter)
    out = replies.replies_ministry(ctx)[NPC]
    own = [p for p in out if p.kind == "propose_contract"]
    assert len(own) == 1
    payload = own[0].payload
    assert payload["side"] == "buy" and payload["note"]
    assert payload["quantity"] * QUANTITY_SCALE >= replies.MIN_QTY
    # 同じ相手・同じ財は 1 年のあいだ申し込み直さない
    again = replies.replies_ministry(replace(ctx, memory=ctx.memory))[NPC]
    assert not [
        p
        for p in again
        if p.kind == "propose_contract"
        and p.payload["partner"] == payload["partner"]
        and p.payload["good"] == payload["good"]
    ]
    # 3 か月ごとの月でなければ申し込まない
    other = _ctx(game, world, quarter + 1)
    assert not [p for p in replies.replies_ministry(other)[NPC] if p.kind == "propose_contract"]


def test_steam_persona_leaves_the_world_and_is_repeatable(game, warmed):  # noqa: F811
    world = _fresh(warmed)
    before = world_to_dict(world)
    a = npc.plan_world(world, sorted(world.islands), game.defs, game.config, persona=npc.STEAM)
    assert world_to_dict(world) == before
    b = npc.plan_world(world, sorted(world.islands), game.defs, game.config, persona=npc.STEAM)
    assert {i: (p.orders, p.memory) for i, p in a.items()} == {
        i: (p.orders, p.memory) for i, p in b.items()
    }


@pytest.mark.parametrize("kind", ["accept_contract", "cancel_contract", "sign_treaty"])
def test_note_is_in_the_order_schema(game, kind):  # noqa: F811
    payload = game.defs.orders[kind]["payload"]
    assert payload["properties"]["note"]["maxLength"] == contracts.NOTE_MAX


def test_does_not_buy_what_it_sells(game, warmed):  # noqa: F811
    """同じ財を売る約束をしている間は、その財を買わない（逆も同じ）。"""
    world = _fresh(warmed)
    island = world.islands[NPC]
    _market(island, "wood", demand=10_000, volume=4_000, supply=4_000)
    world.ext.setdefault("trade", {}).setdefault("contracts", []).append(
        {
            "id": 999,
            "seller": NPC,
            "buyer": 3,
            "proposer": NPC,
            "good": "wood",
            "qty": 1000,
            "price": 1,
            "currency": NPC,
            "turns": 12,
            "state": "active",
            "start": 1,
            "end": 99,
        }
    )
    v = replies.judge(_ctx(game, world), island, _terms(world, "buy", "wood", 5_000), _memory())
    assert v.answer == replies.DECLINE and "輸出" in v.reason


def test_goods_aid_is_not_trading_and_last_turn_contracts_still_count(game, warmed):  # noqa: F811
    """物の援助（値段 0 の片道の契約。相手の承諾なしに効く）は「売りながら買う」に数えない（援助を
    送るだけで売りを止められないように。ネオンの見直し #9497）。このターンで終わる契約は、NPC
    ユーザーの返事では今までどおり数え、留守を預かる政府の返事（caretaker）だけが数えない。"""
    world = _fresh(warmed)
    island = world.islands[NPC]
    _market(island, "wood", demand=10_000, volume=10_000, supply=30_000)  # 余っている
    gift = {
        "id": 998,
        "seller": 3,
        "buyer": NPC,
        "proposer": 3,
        "good": "wood",
        "qty": 1,
        "price": 0,
        "currency": 3,
        "turns": 12,
        "state": "active",
        "start": 1,
        "end": 99,
        "aid": True,
    }
    world.ext.setdefault("trade", {}).setdefault("contracts", []).append(gift)
    terms = _terms(world, "sell", "wood", 2_000)
    assert replies.judge(_ctx(game, world), island, terms, _memory()).answer == replies.ACCEPT
    del gift["aid"]  # 援助でない買いの契約なら、今までどおり売らない
    v = replies.judge(_ctx(game, world), island, terms, _memory())
    assert v.answer == replies.DECLINE and "輸入" in v.reason
    gift["end"] = world.turn + 2  # 返事のターン（world.turn + 1）で終わる
    v = replies.judge(_ctx(game, world), island, terms, _memory())
    assert v.answer == replies.DECLINE and "輸入" in v.reason
    v = replies.judge(_ctx(game, world), island, terms, _memory(), counter=False, caretaker=True)
    assert v.answer == replies.ACCEPT


# --- 見る情報・締切・二重に入れない（Codex の会議の意見。2026-12-05） ------------------------


def _busy_world(game, warmed):  # noqa: F811
    """遊ぶ人から NPC ユーザー 2 つへ申し込みと入札があり、NPC ユーザーにも足りない財がある世界と、
    3 か月ごとの月（自分からの申し込みも出る）。"""
    world = _fresh(warmed)
    other_npc = 3
    price = world.islands[NPC].economy.prices["wood"]
    for npc_id in (NPC, other_npc):
        proposal = {
            "partner": npc_id,
            "side": "sell",
            "good": "wood",
            "quantity": 1.0,
            "price": price,
            "currency": npc_id,
            "turns": 12,
        }
        _step(game, world, {PLAYER: [("propose_contract", proposal)]})
    cap = world.islands[NPC].economy.prices["grain"] * 3
    tender = {"good": "grain", "quantity": 1.0, "turns": 6, "cap": cap, "deadline": 3}
    _step(game, world, {PLAYER: [("open_tender", tender)]})
    for island in world.islands.values():
        _market(island, "grain", demand=100_000, volume=100_000, supply=500_000)
        _market(island, "wood", demand=100_000, volume=100_000, supply=900_000)
    # 今の相場を申し込みの値段にそろえる（待つ間に木材が値下がりする世界でも、受けられる）
    world.islands[NPC].economy.prices["wood"] = price
    for npc_id in (NPC, other_npc):
        _market(world.islands[npc_id], "wood", demand=1_000_000, volume=200_000, supply=200_000)
    quarter = next(t for t in range(world.turn + 1, world.turn + 4) if Calendar(t).quarter_start)
    return world, quarter, frozenset({NPC, other_npc})


def _replies_of(game, world, turn, ids):  # noqa: F811
    memory = {i: {"version": npc.MEMORY_VERSION, "persona": npc.STEAM} for i in ids}
    ctx = Context(world, game.defs, game.config, Calendar(turn), ids, memory)
    out = replies.replies_ministry(ctx)
    return {i: [(p.kind, p.payload, p.reason) for p in out.get(i, [])] for i in ids}


def test_secrets_of_other_countries_do_not_change_replies(game, warmed):  # noqa: F811
    """返事の係が他国について読むのは、他国の人にも見える物（前の月の市場の記録・国の倉庫の在庫の
    統計・値段・為替のレート・条約の違反・禁輸・戦争）と、自国が当事者の申し込みだけ。他国の持ち主
    だけが見られる物（勘定・外貨の持ち高・伏せた命令・施設の帳簿・仕訳）と世界の乱数の種を替えても、
    返事は同じ（UI-03・UI-04）。"""
    world, quarter, ids = _busy_world(game, warmed)
    before = _replies_of(game, world, quarter, ids)
    assert any(k == "accept_contract" for k, _, _ in before[NPC])
    assert any(k == "bid_tender" for k, _, _ in before[NPC])
    secret = copy.deepcopy(world)
    secret.seed += 12345
    for j, other in secret.islands.items():
        if j in ids:
            continue
        other.accounts = type(other.accounts)({k: v * 7 + 1 for k, v in other.accounts.items()})
        fx_held = other.ext.setdefault("trade", {}).setdefault("fx", {})
        fx_held["gov"] = {str(c): [10**12, 0] for c in secret.islands}
        other.orders.append(
            OrderState(id=99_999, seq=99_999, kind="declare_war", payload={"target": NPC})
        )
        other.books, other.journal, other.scratch = [], [], {"secret": True}
    assert _replies_of(game, secret, quarter, ids) == before


def test_all_npc_users_decide_on_the_same_cutoff(game, warmed):  # noqa: F811
    """NPC ユーザーはみな同じ締切の世界（前の月の終わり）を見て決め、ほかの NPC ユーザーの同じ月の
    返事を見ない: 2 つまとめて決めても、1 つずつ決めても同じ。"""
    world, quarter, ids = _busy_world(game, warmed)
    together = _replies_of(game, world, quarter, ids)
    for i in ids:
        assert _replies_of(game, world, quarter, frozenset({i}))[i] == together[i]


def test_planning_again_or_after_reload_adds_no_second_reply(game, warmed):  # noqa: F811
    """覚えを保存してから同じ月をもう一度決めても（保存して再開・やり直し）、返事・札・自分からの
    申し込みを二重に出さない。保存した世界を読み直しても同じ。"""
    from hakoniwa_core.state.serialize import world_from_dict

    world, quarter, ids = _busy_world(game, warmed)
    first = npc.plan_world(world, sorted(ids), game.defs, game.config, quarter, npc.STEAM)
    kinds = [k for k, _ in first[NPC].orders]
    assert {"accept_contract", "bid_tender"} <= set(kinds)
    for i, plan in first.items():
        world.islands[i].ext[npc.MEMORY_KEY] = plan.memory
    reloaded = world_from_dict(world_to_dict(world))
    for w in (world, reloaded):
        again = npc.plan_world(w, sorted(ids), game.defs, game.config, quarter, npc.STEAM)
        for i in ids:
            mine = [o for o in again[i].orders if o[0] in replies.REPLY_KINDS]
            assert mine == [], (i, mine)


def test_answers_go_before_own_proposals_and_wait_for_admin(game, warmed):  # noqa: F811
    """行政力（1 ターンに 1〜5）の足りない月に遅れるのは自分から始める申し込みのほう: 行政力を
    使わない断る・札が先、次に受ける、最後に申し込み直しと自分からの申し込み。前の月の答えが列に
    残っている間は、自分からは申し込まない。"""
    world, quarter, ids = _busy_world(game, warmed)
    out = _replies_of(game, world, quarter, ids)[NPC]
    kinds = [k for k, _, _ in out]
    assert [r for _, _, r in out if "お願いしたい" in r]  # 自分の不足からの申し込み
    cost = {k: game.defs.orders[k]["admin_cost"] for k in kinds}
    ranks = [(cost[k] > 0, k not in replies.ANSWERS) for k in kinds]
    assert ranks == sorted(ranks)
    world.islands[NPC].orders.append(
        OrderState(id=99_999, seq=1, kind="accept_contract", payload={"contract": 1})
    )
    own = [r for k, _, r in _replies_of(game, world, quarter, ids)[NPC] if "お願いしたい" in r]
    assert own == []


def test_declines_when_admin_is_used_up(game, warmed):  # noqa: F811
    """受ける命令が行政力を使うときは、2 か月分の行政力を答えで使い切っていたら、受けられる申し込み
    も「事務の手が回らない」と断る（列で何か月も待たせない）。2026-12-19 から受ける命令の行政力は
    0（FX-99）なので、答えが列に残っていても行政力では断らない。"""
    world, quarter, ids = _busy_world(game, warmed)
    out = _replies_of(game, world, quarter, ids)[NPC]
    assert any(k == "accept_contract" for k, _, _ in out)
    world.islands[NPC].stats["admin_power"] = 1
    for n in range(replies.ANSWER_MONTHS):  # 行政力 1 の 2 か月分の答えが列に残っている
        world.islands[NPC].orders.append(
            OrderState(id=99_990 + n, seq=1 + n, kind="accept_contract", payload={"contract": 1})
        )
    # 今の定義（受けるは行政力 0）
    out = _replies_of(game, world, quarter, ids)[NPC]
    assert any(k == "accept_contract" for k, _, _ in out)
    assert not any("事務" in r for _, _, r in out)
    # 受けるのに行政力 1 が要る定義（2026-12-18 まで）なら、使い切った分は断る
    orders = dict(game.defs.orders)
    orders["accept_contract"] = {**orders["accept_contract"], "admin_cost": 1}
    tables = {**game.defs.tables, "orders": orders}
    older = SimpleNamespace(defs=replace(game.defs, tables=tables), config=game.config)
    out = _replies_of(older, world, quarter, ids)[NPC]
    assert not any(k == "accept_contract" for k, _, _ in out)
    assert any(k == "cancel_contract" and "事務" in r for k, _, r in out)


def test_zero_cost_accepts_go_first_when_signing_used_up_the_room(game, warmed):  # noqa: F811
    """行政力を使う答え（条約の署名）で 2 か月分の行政力を使い切っていても、行政力 0 の受ける命令
    （FX-99）は事務の手を理由に断らずに受け、列では行政力を使う署名より先に並ぶ（コデックスの
    見直し #9152 の足しの試験）。受けるのに行政力 1 が要る前の定義なら、同じ世界で事務で断る。"""
    world, quarter, ids = _busy_world(game, warmed)
    pact = {"partner": NPC, "clauses": [{"type": "non_aggression"}]}
    assert treaties.propose(world, game.config, world.islands[PLAYER], pact, world.turn) is None
    island = world.islands[NPC]
    island.stats["admin_power"] = 1
    for n in range(replies.ANSWER_MONTHS):  # 行政力 1 の 2 か月分の署名が列に残っている
        island.orders.append(
            OrderState(id=99_980 + n, seq=1 + n, kind="sign_treaty", payload={"treaty": 1})
        )
    ctx = _ctx(game, world, quarter)
    assert replies._admin_room(ctx, island) == 0
    out = _replies_of(game, world, quarter, ids)[NPC]
    kinds = [k for k, _, _ in out]
    assert {"accept_contract", "sign_treaty", "bid_tender"} <= set(kinds)
    assert not any("事務" in r for _, _, r in out)
    assert kinds.index("accept_contract") < kinds.index("sign_treaty")
    # 署名の後に決まる札（行政力 0）も署名より先に並ぶ（行政力の順で並べ替えている）
    assert kinds.index("bid_tender") < kinds.index("sign_treaty")
    ranks = [(game.defs.orders[k]["admin_cost"] > 0, k not in replies.ANSWERS) for k in kinds]
    assert ranks == sorted(ranks)
    orders = dict(game.defs.orders)
    orders["accept_contract"] = {**orders["accept_contract"], "admin_cost": 1}
    tables = {**game.defs.tables, "orders": orders}
    older = SimpleNamespace(defs=replace(game.defs, tables=tables), config=game.config)
    out = _replies_of(older, world, quarter, ids)[NPC]
    assert not any(k == "accept_contract" for k, _, _ in out)
    assert any(k == "cancel_contract" and "事務" in r for k, _, r in out)
