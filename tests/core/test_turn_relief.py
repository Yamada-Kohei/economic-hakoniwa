"""つまずいた国や段を外した計算（GT-54・GT-55）: どの段でつまずいても進むこと、外した国がその月は
動かないこと、ほかの国とお金や荷をやり取りする口を閉じること。

どの手をどの順に試すかは test_turn_rerun.py、通った後の始末は test_turn_aftercare.py。
"""

from __future__ import annotations

import copy
from dataclasses import replace

import pytest

from hakoniwa_core import ledger, stock
from hakoniwa_core.autoplan import queue_orders
from hakoniwa_core.diplomacy import treaties
from hakoniwa_core.economy import banks, export_plan
from hakoniwa_core.game import load_game
from hakoniwa_core.military import naval
from hakoniwa_core.modules import diplomacy, operations, trade
from hakoniwa_core.modules.trade import tenders as tender_stage
from hakoniwa_core.registry import IslandStage, WorldStage
from hakoniwa_core.simulate import world_digest
from hakoniwa_core.state import ORDER_DONE, ORDER_FAILED, ORDER_PENDING, widths
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.state.model import ACCOUNTING_TREASURY, OWNER_STATE
from hakoniwa_core.trade import (
    abroad,
    blocs,
    caretaker,
    contracts,
    policy,
    swap,
    tenders,
    traders_of,
    world_state,
)
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.trade import money as fxmoney
from hakoniwa_core.turn import rerun
from hakoniwa_core.turn.relief import (
    CALC_ERROR,
    CALC_REST,
    NONE,
    PARTNER_REST,
    Relief,
    Stumbled,
    fault_of,
)
from hakoniwa_core.units import QUANTITY_SCALE, money_of
from tests.core import test_military_naval as naval_help
from tests.core.test_phase3_3 import _give_fx
from tests.core.test_tenders import run

GOOD = "building_materials"
SICK = 2  # 外す国。契約の買い手と売り手・援助を払う国・融通の借り手と貸し手・外国の国債の持ち手


@pytest.fixture(scope="module")
def game():
    return load_game()


@pytest.fixture(scope="module")
def linked(game):
    """国どうしのつながり（契約・援助の約束・融通・外国の国債・運ぶ途中の荷）のある、4 か国。"""
    world = generate_world(7, 4, game.config, game.defs)
    for island in world.islands.values():
        island.regime["politics"] = "authoritarian"
        island.policy.capital_controls = policy.FREE
    run(game, world, 12)
    for island in world.islands.values():
        stock.add(island.warehouse, GOOD, 500 * QUANTITY_SCALE, world.turn, game.defs.goods)
    for seller, buyer in ((1, 2), (2, 3), (3, 4)):
        deal(world, seller, buyer)
    for holder, issuer in ((2, 3), (4, 2)):
        amount = 500_000 + swap.debt_in(world.islands[holder], issuer)
        _give_fx(world, world.islands[holder], ledger.CB, issuer, amount)
        world.islands[holder].policy.foreign_bonds = {"cb": {str(issuer): 10_000}}
    aid = {"type": "aid", "payer": 2, "amount": 100, "currency": 2, "period": 1, "count": 24}
    month(game, world, {2: [("propose_treaty", {"partner": 1, "clauses": [aid]})]})
    month(game, world, {1: [("sign_treaty", {"treaty": treaties.treaties(world)[0]["id"]})]})
    for _ in range(4):
        month(game, world, {2: [("send_aid", {"partner": 1, "amount": 100, "currency": 2})]})
    for c in contracts.contracts(world):
        assert c["state"] == contracts.ACTIVE and c["delivered"] > 0
    assert swap.owed(world.islands[2]) and swap.lent(world.islands[2])
    assert world.islands[2].stats["foreign_bonds.cb"] > 0
    assert treaties.treaties(world)[0]["clauses"][0]["paid"] > 0
    # 標準の計画の、まだ動いていない命令が、試験の命令より先に並ばないように
    for island in world.islands.values():
        island.orders.clear()
    return world


def deal(world, seller, buyer):
    price = world.islands[buyer].economy.prices[GOOD]
    offer = {"side": "sell", "good": GOOD, "quantity": 2, "price": price, "turns": 24}
    offer["partner"] = buyer
    assert contracts.propose(world, world.islands[seller], offer, world.turn) is None
    c = contracts.contracts(world)[-1]
    assert contracts.accept(world, world.islands[buyer], c, world.turn) is None


def month(game, world, orders):
    """標準の計画で 1 ターン回す。orders（国 → 命令）は、ほかの命令より先に実行する。"""
    run(game, world, 1, lambda island: orders.get(island.id, []))


def left_out(**what) -> Relief:
    return Relief(**{kind: frozenset(items) for kind, items in what.items()})


def after(game, world, relief=NONE, turns=1):
    """relief の所を外して 1 ターン進めた世界（渡した世界は変えない）。帳簿と世界の確かめも、計算の
    中で通る。turns が 2 以上なら、残りはふつうに進める。"""
    world = copy.deepcopy(world)
    for n in range(turns):
        game.engine.run_turn(world, relief if n == 0 else None)
    return world


def guarded(game, world):
    """つまずいたら計算し直して 1 ターン進める（サーバーと同じ 9 回まで）。"""
    left = iter(range(8, -1, -1))
    return rerun.run(game.engine, lambda: copy.deepcopy(world), lambda: next(left))


def logs(world, island_id, kind):
    return [e for e in world.islands[island_id].log if e.kind == kind]


# --- どの段でつまずいても進む ---------------------------------------------------------------------


def test_an_empty_relief_changes_nothing(game, linked):
    assert world_digest(after(game, linked, None)) == world_digest(after(game, linked, NONE))


def test_a_country_stage_reports_every_country_that_fell(game, linked, monkeypatch):
    """落ちた国があっても、残りの国もその段だけは回し、落ちる国を全部見つけてから止める。"""
    stages = [s for s in game.engine.stages if isinstance(s, IslandStage)]
    assert len(stages) > 20
    for stage in stages:
        ran = []

        def trip(island, ctx, ran=ran):
            ran.append(island.id)
            if island.id in (2, 3):
                raise IndexError("list index out of range")

        with monkeypatch.context() as patch:
            patch.setattr(stage, "run_island", trip)
            with pytest.raises(Stumbled) as e:
                after(game, linked)
        assert ran == [1, 2, 3, 4]
        found = [(f.stage, f.island, f.error, f.suspects) for f in e.value.faults]
        assert found == [(stage.name, i, "IndexError", (i,)) for i in (2, 3)]


@pytest.mark.parametrize("kind", ["resting", "no_trade"])
def test_any_country_can_be_left_out(game, linked, kind):
    """帳簿と世界の確かめが通り、次の月はふつうに進む。"""
    for i in linked.island_ids():
        world = after(game, linked, left_out(**{kind: [i]}), turns=2)
        assert world.turn == linked.turn + 2


def test_any_world_stage_can_be_closed(game, linked):
    stages = [s for s in game.engine.stages if isinstance(s, WorldStage) and not s.checks]
    assert len(stages) == 8
    moving = {s.name for s in stages if s.moves}
    assert moving == {"diplomacy", "operations", "trade", "bonds", "stocks", "migration"}
    for closed in [*({s.name} for s in stages), moving]:
        world = after(game, linked, left_out(closed=closed), turns=2)
        assert world.turn == linked.turn + 2


# --- 外した国 -----------------------------------------------------------------------------------


def test_a_resting_country_stands_still(game, linked):
    world = copy.deepcopy(linked)
    queue_orders(world.islands[SICK], [("rename_island", {"name": "新しい名前"})])
    before = copy.deepcopy(world.islands[SICK])
    after_ = after(game, world, left_out(resting=[SICK])).islands[SICK]
    for name in ("name", "tiles", "facilities", "warehouse", "bonds", "loans", "economy", "policy"):
        assert getattr(after_, name) == getattr(before, name), name
    # 命令は、次の月へそのまま残る
    assert [o.status for o in after_.orders if o.kind == "rename_island"] == [ORDER_PENDING]
    # お金が動くのは、持っている外国の国債の利子と償還だけ
    changed = {
        name
        for name in {*before.accounts, *after_.accounts}
        if before.accounts.get(name) != after_.accounts.get(name)
    }
    assert all(name.startswith("nr:") for name in changed), changed


def test_ships_wait_at_sea_for_a_country_left_out(game, linked):
    for kind in ("resting", "no_trade"):
        due = [
            s
            for s in world_state(linked)["shipments"]
            if s["to"] == SICK and s["arrive"] <= linked.turn + 1
        ]
        assert due
        world = after(game, linked, left_out(**{kind: [SICK]}))
        kept = {s["id"]: s for s in world_state(world)["shipments"]}
        assert all(kept[s["id"]] == s for s in due)  # 積んだまま、次の月を待つ
        new = [s for s in kept.values() if s["loaded"] == world.turn]
        assert new and not any(SICK in (s["from"], s["to"]) for s in new)
        game.engine.run_turn(world)  # 次の月に、いつもどおり下ろす
        assert not {s["id"] for s in due} & {s["id"] for s in world_state(world)["shipments"]}
        assert logs(world, SICK, "cargo_arrived")


def test_contracts_with_a_country_left_out_skip_the_month(game, linked):
    """届けず、払わず、不足にも数えない。ほかの国どうしの契約は続く。"""
    for kind in ("resting", "no_trade"):
        world = after(game, linked, left_out(**{kind: [SICK]}))
        for old, new in zip(contracts.contracts(linked), contracts.contracts(world), strict=True):
            if SICK in (old["seller"], old["buyer"]):
                assert new == old
            else:
                assert new["delivered"] > old["delivered"]


def test_swaps_with_a_country_left_out_skip_the_month(game, linked):
    """借り手か貸し手が外れていれば、貸し借りも利払いも返済もしない。"""

    def debts(world):
        return {
            (b, currency, lender): amount
            for b in world.island_ids()
            for currency, rows in swap.owed(world.islands[b]).items()
            for lender, amount in rows.items()
            if SICK in (b, int(lender))
        }

    assert debts(linked)
    for kind in ("resting", "no_trade"):
        world = after(game, linked, left_out(**{kind: [SICK]}))
        assert debts(world) == debts(linked)
        assert swap.reconcile(world) == []


def test_offers_and_aid_to_a_country_left_out_are_refused(game, linked):
    world = copy.deepcopy(linked)
    offer = {"partner": SICK, "side": "sell", "good": GOOD, "quantity": 1, "price": 100, "turns": 3}
    money, goods = {"amount": 100, "currency": 1}, {"good": GOOD, "quantity": 1, "turns": 3}
    for island_id, orders in (
        (1, [("propose_contract", offer), ("send_aid", {"partner": SICK, **money})]),
        (3, [("send_aid", {"partner": SICK, **goods}), ("send_aid", {"partner": 4, **goods})]),
    ):
        world.islands[island_id].orders.clear()
        queue_orders(world.islands[island_id], orders)
    world = after(game, world, left_out(no_trade=[SICK]))
    refused = (ORDER_FAILED, PARTNER_REST)
    assert [(o.status, o.reason) for o in world.islands[1].orders] == [refused, refused]
    assert [(o.status, o.reason) for o in world.islands[3].orders] == [refused, (ORDER_DONE, None)]


def test_tenders_and_penalties_of_a_country_left_out_wait_a_month(game, linked):
    """入札を開いた国が外れた月は落とさず、次の月に落とす。罰金は、払う国か受ける国が外れていれば
    次の月に払う。"""
    world = copy.deepcopy(linked)
    want = {"good": GOOD, "quantity": 1, "turns": 4, "cap": 1000, "deadline": 1}
    month(game, world, {SICK: [("open_tender", want)]})
    t = tenders.tenders(world)[-1]
    owed = {"id": 99, "contract": 1, "amount": 50, "due": 0, "late": False, "turn": 0}
    for n, (payer, payee) in enumerate(((SICK, 1), (1, SICK))):
        tenders.debts(world).append({**owed, "id": 99 + n, "payer": payer, "payee": payee})
    queue_orders(
        world.islands[3], [("bid_tender", {"tender": t["id"], "good": GOOD, "price": 800})]
    )
    for kind in ("resting", "no_trade"):
        waiting = after(game, world, left_out(**{kind: [SICK]}))
        kept = tenders.find(waiting, t["id"])
        assert kept["state"] == tenders.OPEN and list(kept["bids"].values()) == [800]
        assert tenders.debts(waiting) == tenders.debts(world)
        game.engine.run_turn(waiting)
        done = tenders.find(waiting, t["id"])
        assert (done["state"], done["winner"], done["price"]) == (tenders.AWARDED, 3, 800)
        assert tenders.debts(waiting) == []


def test_an_offer_to_an_unattended_country_left_out_is_answered_next_month(game, linked):
    """留守を預かる政府の返事も、その国か相手が外れた月は出さない。"""
    world = copy.deepcopy(linked)
    world.islands[SICK].ext[caretaker.UNATTENDED] = True
    offer = {"side": "buy", "good": GOOD, "quantity": 1, "price": 1, "turns": 3, "partner": SICK}
    assert contracts.propose(world, world.islands[4], offer, world.turn) is None
    number = contracts.contracts(world)[-1]["id"]

    def state(world):
        c = contracts.find(world, number)
        return c and c["state"]

    assert state(after(game, world)) != contracts.PROPOSED  # ふだんは、その月に答える
    for absent in (SICK, 4):
        waiting = after(game, world, left_out(no_trade=[absent]))
        assert state(waiting) == contracts.PROPOSED
        game.engine.run_turn(waiting)
        assert state(waiting) != contracts.PROPOSED


@pytest.mark.parametrize("absent, sunk", [(None, True), (4, True), (2, False), (3, False)])
def test_ships_of_a_country_left_out_are_not_attacked(game, linked, absent, sunk):
    """外した国あての荷と、外した国の船が運ぶ荷は、海で襲われない（ほかの国の分はいつもどおり）。"""
    world = copy.deepcopy(linked)
    naval_help.start_war(game, world)  # 国 1 が国 2 に宣戦
    world.islands[1].policy.sink_neutral_ships = True  # 借りた中立の国の船も沈める
    s = naval_help.shipment(world, loaded=world.turn - 3)  # 国 2 へ帰る途中。船は国 3 から借りた
    s["carrier"] = 3
    where = naval.position(world, s, world.turn + 1)[0]
    naval_help.put_fleet(world, game, 1, "corvette", 12, *where, duty="watch")
    ctx = replace(
        naval_help.ctx_of(game, world), relief=left_out(no_trade=[absent] if absent else [])
    )
    before = copy.deepcopy(s)
    trade._Round(world, ctx)._intercept()
    assert (s not in world_state(world)["shipments"]) is sunk
    if not sunk:
        assert s == before


@pytest.mark.parametrize("reading", ["market_buyers", "market_leftovers"])
def test_the_market_of_a_country_left_out_is_not_read(game, linked, monkeypatch, reading):
    """圏の値段と様子を作るときに見る、加盟国の市場の記録（FX-101・FX-114）は、外した国の分を見ない。
    読むだけでも、そこで落ちるのなら、その国の貿易を休ませるだけで進めるように。"""
    read = getattr(trade, reading)

    def torn(island):
        if island.id == SICK:
            raise KeyError("わざと落とした")
        return read(island)

    monkeypatch.setattr(trade, reading, torn)
    done = guarded(game, linked)
    assert done.relief == left_out(no_trade=[SICK])
    assert done.tries == 2


def test_a_bloc_keeps_its_prices_while_a_member_is_left_out(game, linked):
    """買い手がどこにもいない財は圏の値段を消すが（FX-101）、外した国に買い手がいたかは分からない。
    ただ 1 つの買い手の国が休んだ月に、値段を消さない。"""
    bloc = blocs.blocs(linked)[0]
    buyers = {m: trade.market_buyers(linked.islands[m]) for m in bloc["members"]}
    alone = [
        (m, good)
        for m, goods in buyers.items()
        for good in goods.intersection(bloc["prices"])
        if sum(good in other for other in buyers.values()) == 1
    ]
    assert alone, "買い手が 1 か国だけの財がなく、試験が効いていない"
    for m, good in alone:
        world = after(game, linked, left_out(resting=[m]))
        assert good in blocs.blocs(world)[0]["prices"]


def test_a_resting_issuer_pays_its_bonds_next_month(game, linked):
    """出した国が休んだ月は、利子も償還も新しい発行もない。次の月に、満期の過ぎた銘柄も返す。"""
    issuer = 3
    world = after(game, linked, left_out(resting=[issuer]))
    old, new = linked.islands[issuer], world.islands[issuer]
    assert new.bonds == old.bonds
    held = "foreign_bonds.cb"
    assert linked.islands[SICK].stats[held] > 0
    due = [b.id for b in old.bonds if b.maturity == world.turn]
    assert due  # この月が満期の銘柄がある
    game.engine.run_turn(world)
    left = {b.id for b in world.islands[issuer].bonds}
    assert not left & set(due)


# --- 為替の板と、よその国の国債 -------------------------------------------------------------------


def context(game, world, relief):
    """外した国 relief のある段の手元（貸し出しの金利の式も使えるように。FX-125）。"""
    return replace(naval_help.ctx_of(game, world), relief=relief, formulas=game.engine.formulas)


def exchange(game, world, relief=NONE):
    """為替の板だけを動かす。"""
    round_ = trade._Round(world, context(game, world, relief))
    round_._fx()
    return round_


def hold(world, island_id, entity, currency, amount):
    """通貨 currency の持ち高を amount にする。"""
    have = fxmoney.holding(world.islands[island_id], entity, currency)
    if have > amount:
        here, issuer = (island_id, entity), (currency, ledger.CB)
        fxmoney.transfer(world, currency, here, issuer, have - amount, "fx_exchange")
    elif have < amount:
        _give_fx(world, world.islands[island_id], entity, currency, amount - have)


@pytest.mark.parametrize("ready", ["in the reserves", "bought ahead"])
def test_money_for_a_contract_with_a_country_left_out_is_left_alone(game, linked, ready):
    """外した国との契約は、この月は動かない。代金の外貨を、中央銀行から受け取らず、板でも買わない。
    前もって買ってある次の月の分は、余りとして売らない。"""
    world = copy.deepcopy(linked)
    [contract] = [c for c in contracts.contracts(world) if c["seller"] == SICK]
    buyer, due = contract["buyer"], money_of(contract["price"], contract["qty"])
    assert contract["currency"] == SICK
    mine = due if ready == "bought ahead" else 0
    hold(world, buyer, ledger.GOV, SICK, mine)
    if not mine:  # 国営の商社の預かりのほかに、中央銀行が自分で持つ分
        _give_fx(world, world.islands[buyer], ledger.CB, SICK, 10 * due)
    usual = exchange(game, copy.deepcopy(world)).contract_fx[(buyer, SICK)]
    assert (usual.need, usual.had, usual.reserve) == (due, mine, due - mine)
    round_ = exchange(game, world, left_out(no_trade=[SICK]))
    assert (buyer, SICK) not in round_.contract_fx
    assert fxmoney.holding(world.islands[buyer], ledger.GOV, SICK) == mine


def test_the_split_of_the_treasury_keeps_what_is_paid_next_month(game, linked, monkeypatch):
    """国庫の外貨から貿易の分を分け始める月（FX-115）に相手の国が外れていても、次の月からの契約の
    払いの分と、買うのが次の月になった国債の分は、政府に残す。"""
    monkeypatch.setitem(game.config.raw["fx"], "split_treasury_trade", True)
    world = copy.deepcopy(linked)
    [contract] = [c for c in contracts.contracts(world) if c["seller"] == SICK]
    island, due = world.islands[contract["buyer"]], money_of(contract["price"], contract["qty"])
    for f in traders_of(island, game.config):
        f.owner, f.accounting = OWNER_STATE, ACCOUNTING_TREASURY
    ahead, bonds = due * (game.config.get("fx.keep_turns") - 1), 3 * due
    island.policy.foreign_bonds = {"gov": {str(SICK): bonds}}
    hold(world, island.id, ledger.GOV, SICK, 9 * due)
    hold(world, island.id, ledger.CB, SICK, export_plan.deposits_held(island, SICK))
    kept = {}
    for name in ("", "no_trade", "resting"):
        relief = left_out(**{name: [SICK]}) if name else NONE
        there = copy.deepcopy(world)
        with monkeypatch.context() as patch:  # 分けた後の、板での売り買いは見ない
            patch.setattr(trade._Round, "_fx_orders", staticmethod(lambda *a, **k: None))
            exchange(game, there, relief)
        kept[name] = fxmoney.holding(there.islands[island.id], ledger.GOV, SICK)
    assert kept == {"": due + ahead + bonds, "no_trade": ahead + bonds, "resting": ahead + bonds}


@pytest.fixture
def placed(monkeypatch):
    """為替の板に出た注文の量を書き留める: (国, 主体, 通貨) → [買い, 売り]。"""
    out = {}
    clear = fxrates.clear

    def record(world, island, currency, book, width):
        for side, orders in enumerate((book.buys, book.sells)):
            for order, entity, _ in orders:
                out.setdefault((island.id, entity, currency), [0, 0])[side] += order.quantity
        return clear(world, island, currency, book, width)

    monkeypatch.setattr(fxrates, "clear", record)
    return out


@pytest.mark.parametrize("mine", [0, 30_000, 80_000])
def test_money_for_the_bonds_of_a_resting_country_waits(game, linked, placed, mine):
    """休んだ国の国債は、この月は買えない。国も銀行も、買うための外貨を新しく買わず、持っている分は
    売らずに次の月まで持つ。国が持つのは買うはずだった額までで、それを超える分はふだんどおり売る。"""
    holder, price = 4, 50_000
    world = copy.deepcopy(linked)
    island = world.islands[holder]
    island.policy.foreign_bonds = {"gov": {str(SICK): price}}
    bank = banks.active_banks(island)[0]
    for entity in (ledger.GOV, bank):
        hold(world, holder, entity, SICK, mine)
    over = max(0, mine - price)
    for relief, bought, sold in (
        (NONE, max(0, price - mine), mine),  # ふだんは、足りない分を買い、銀行は当てのない分を売る
        (left_out(resting=[SICK]), 0, 0),
    ):
        placed.clear()
        exchange(game, copy.deepcopy(world), relief)
        assert placed.get((holder, ledger.GOV, SICK), [0, 0]) == [bought, over]
        assert placed.get((holder, bank, SICK), [0, 0]) == [0, sold]


@pytest.mark.parametrize("why", ["no order", "to sell", "closed", "embargo"])
def test_money_not_for_the_bonds_of_a_resting_country_is_sold(game, linked, placed, why):
    """休んだ国の国債を買う予定のない国は、その国の通貨の余りを、ふだんどおり売る。"""
    holder = 4
    world = copy.deepcopy(linked)
    rules = world.islands[holder].policy
    if why != "no order":
        rules.foreign_bonds = {"gov": {str(SICK): -50_000 if why == "to sell" else 50_000}}
    if why == "closed":
        rules.capital_controls = policy.CLOSED
    if why == "embargo":
        rules.embargoes = {str(SICK): []}
    hold(world, holder, ledger.GOV, SICK, 80_000)
    for relief in (NONE, left_out(resting=[SICK])):
        placed.clear()
        exchange(game, copy.deepcopy(world), relief)
        assert placed[(holder, ledger.GOV, SICK)] == [0, 80_000]


@pytest.mark.parametrize("bonds", [0, 50_000])
def test_contracts_in_the_currency_of_a_resting_country_are_paid_as_usual(
    game, linked, placed, bonds
):
    """休んだ国の通貨で払う、休んでいない国どうしの契約（圏の決済通貨で払う契約。FX-112）は、
    ふだんどおり動く。この月の払いの分も、次の月からの分も買う。"""
    world = copy.deepcopy(linked)
    [contract] = [c for c in contracts.contracts(world) if c["seller"] == 3]
    buyer, due = contract["buyer"], money_of(contract["price"], contract["qty"])
    contract["currency"] = SICK
    island = world.islands[buyer]
    island.policy.foreign_bonds = {"gov": {str(SICK): bonds}}
    hold(world, buyer, ledger.GOV, SICK, 0)
    hold(world, buyer, ledger.CB, SICK, export_plan.deposits_held(island, SICK))
    need = due * game.config.get("fx.keep_turns")
    assert need > due > 0
    for relief, wanted in ((NONE, need + bonds), (left_out(resting=[SICK]), need)):
        placed.clear()
        exchange(game, copy.deepcopy(world), relief)
        assert placed[(buyer, ledger.GOV, SICK)] == [wanted, 0]


def test_banks_do_not_look_at_the_bonds_of_a_resting_country(game, linked, monkeypatch):
    world = copy.deepcopy(linked)
    holder, issuer = world.islands[4], world.islands[SICK]
    issuer.economy.finance["yields"] = [9_000] * len(issuer.economy.finance["yields"])
    args = (world, game.defs, game.config, holder, world.turn + 1)
    assert abroad.bank_pick(*args) == SICK
    assert abroad.bank_pick(*args, {SICK}) != SICK
    monkeypatch.setattr(banks, "capital_ratio", lambda *a, **k: 1.0)
    monkeypatch.setattr(banks, "excess_reserves", lambda *a, **k: 10**12)
    assert {c for row in abroad.bank_needs(*args).values() for c in row} == {SICK}
    assert SICK not in {c for row in abroad.bank_needs(*args, {SICK}).values() for c in row}


def test_the_finances_of_a_resting_country_are_not_read(game, linked):
    """休んだ国の利回り・国債・禁輸の記録が壊れていても、よその国の為替と国債の売り買いは落ちない
    （その国を休ませるだけで進める）。持っている国債の時価と、その国の統計は、前の月のまま。"""
    issuer, holder = 3, SICK
    world = copy.deepcopy(linked)
    for i in (holder, 4):
        world.islands[i].policy.foreign_bonds = {e: {str(issuer): 100} for e in ("gov", "cb")}
        for entity in ("gov", "cb", *banks.active_banks(world.islands[i])):
            hold(world, i, entity, issuer, 1_000)
    sick = world.islands[issuer]
    sick.economy.finance = {"yields": "こわれた", "default_turn": "こわれた"}
    sick.policy.embargoes = {str(i): 1 for i in world.islands}  # 財の一覧があるはずの所に数
    for bond in sick.bonds:
        bond.term = "こわれた"
    table = copy.deepcopy(abroad.table(world.islands[holder]))
    assert table["cb"][str(issuer)][2] > 0
    stats = dict(sick.stats)
    ctx = context(game, world, left_out(resting=[issuer]))
    trade._Round(world, ctx)._fx()
    assert issuer not in abroad.orders(world, ctx)
    abroad.revalue(world, game.config, ctx.turn, ctx.relief.resting)
    assert abroad.table(world.islands[holder]) == table and sick.stats == stats
    for read in (
        lambda: trade._Round(world, replace(ctx, relief=NONE))._fx(),
        lambda: abroad.orders(world, replace(ctx, relief=NONE)),
        lambda: abroad.revalue(world, game.config, ctx.turn),
    ):
        with pytest.raises(TypeError):  # ふだんは読む所なので、休ませないと落ちる
            read()


def test_a_country_left_out_neither_lends_nor_borrows(game, linked):
    """外した国の渡し方（板を始めた時の枠 limits・out・両方）によらず、貸し借りをしない。"""
    world, config = copy.deepcopy(linked), game.config
    [bloc] = blocs.blocs(world)
    currency = bloc["currency"]
    borrower, one, two = (m for m in bloc["members"] if m != currency)
    for i in world.island_ids():
        world.islands[i].economy.gdp_history = [10**9] * 12  # 融通の枠に当たらない
    for lender in (one, two):
        hold(world, lender, ledger.CB, currency, 10**8)
        swap.owed(world.islands[lender]).pop(str(currency), None)  # 借りている国は貸せない
    ask = (world, config, borrower, currency)

    def limits(*out):
        return {"limits": swap.LendingLimits(world, config, set(out))}

    spare = dict(swap.lenders(*ask))
    assert set(spare) == {one, two}
    for how in ({"out": {two}}, limits(two), {**limits(), "out": {two}}):
        assert dict(swap.lenders(*ask, **how)) == {one: spare[one]}
    assert swap.lenders(*ask, **limits(one), out={two}) == []
    # 通貨を出した国が外れていれば、新しく作っても貸さない
    assert swap.available(*ask) > spare[one] + spare[two]
    assert swap.available(*ask, out={currency}) == spare[one] + spare[two]
    assert swap.available(*ask, **limits(one), out={currency}) == spare[two]
    assert swap.available(*ask, **limits(one), out={two, currency}) == 0
    for how in ({"out": {borrower}}, limits(borrower)):
        assert swap.available(*ask, **how) == swap.draw(*ask, 1000, **how) == 0


@pytest.mark.parametrize("averaged", [True, False])
def test_the_prices_of_a_country_left_out_are_not_averaged(game, linked, monkeypatch, averaged):
    """圏の値段の平均に、外した国の値段を入れない（買い手のいた国だけで平均する FX-101 を切った
    時も）。"""
    monkeypatch.setitem(game.config.raw["trade"], "bloc_average_buyers", averaged)
    [bloc] = blocs.blocs(linked)
    ctx = naval_help.ctx_of(game, linked)
    usual = trade._Round(linked, ctx)._bidders(bloc, GOOD)
    assert (usual is None) is not averaged
    absent = replace(ctx, relief=left_out(no_trade=[SICK]))
    left = trade._Round(linked, absent)._bidders(bloc, GOOD)
    assert set(left) == set(usual if averaged else bloc["members"]) - {SICK}


# --- 失敗にする命令 -----------------------------------------------------------------------------

STOP = ("stop_unit", {"unit": 1})
TREATY = ("propose_treaty", {"partner": 3, "clauses": [{"type": "swap"}]})
SIGN = ("sign_treaty", {"treaty": 1})
OFFER = (
    "propose_contract",
    {"partner": 3, "side": "sell", "good": GOOD, "quantity": 1, "price": 100, "turns": 3},
)
CANCEL = ("cancel_tender", {"tender": 1})
ACCEPT_CHANGE = ("accept_contract_change", {"change": 1})
REFUSE_CHANGE = ("refuse_contract_change", {"change": 1})


@pytest.mark.parametrize(
    "order,target,name",
    [
        (("set_taxes", {"income_tax": 10}), None, None),
        (TREATY, diplomacy, "_handle"),
        (STOP, operations, "_handle"),
        (OFFER, contracts, "propose"),
        (CANCEL, tender_stage.TenderRound, "_request"),
        # ほかの契約の命令より先に全島の分を見る 2 つ（FX-70・FX-119）
        (ACCEPT_CHANGE, contracts, "find_change"),
        (REFUSE_CHANGE, contracts, "find_change"),
    ],
    ids=["execute_orders", "diplomacy", "operations", "trade", "tender", "accept", "refuse"],
)
def test_only_the_order_that_stumbled_fails(game, linked, monkeypatch, order, target, name):
    """命令を 1 つずつ扱う所は、どの命令を扱っているかの印を置く。落ちたら、その命令だけを失敗にして
    進む（同じ国のほかの命令と、ほかの国の命令はそのまま動く）。"""
    world = copy.deepcopy(linked)
    for island in world.islands.values():
        island.orders.clear()
    kind, payload = order
    plain = [("rename_island", {"name": name}) for name in ("甲", "乙")]
    queue_orders(world.islands[1], plain[:1])
    queue_orders(world.islands[SICK], [plain[0], order, plain[1]])
    bad = world.islands[SICK].orders[1]

    def trip(*args, **kwargs):
        raise IndexError("list index out of range")

    if target is None:
        handler = replace(game.registry.orders[kind], execute=trip)
        monkeypatch.setitem(game.registry.orders, kind, handler)
    else:
        monkeypatch.setattr(target, name, trip)
    out = guarded(game, world)
    assert out.relief == left_out(order=[(SICK, bad.id)]) and out.tries == 2
    ran = {
        (i, o.kind): (o.status, o.reason)
        for i in (1, SICK)
        for o in out.world.islands[i].orders
        if o.executed_turn == out.world.turn
    }
    assert ran[SICK, kind] == (ORDER_FAILED, CALC_ERROR)
    assert {v for k, v in ran.items() if k[1] != kind} == {(ORDER_DONE, None)}


class Torn(dict):
    """どこを読んでも落ちる、命令の中身。"""

    def __getitem__(self, key):
        raise KeyError(key)

    get = __getitem__


@pytest.mark.parametrize(
    "stage,order",
    [
        (diplomacy, TREATY),
        (diplomacy, SIGN),
        (operations, STOP),
        (trade, OFFER),
        (trade, CANCEL),
        (trade, REFUSE_CHANGE),
    ],
    ids=["diplomacy", "signing", "operations", "trade", "tender", "refuse"],
)
def test_the_order_in_hand_is_marked_before_it_is_read(game, linked, monkeypatch, stage, order):
    """中身を読んだだけで落ちる命令でも、その命令だけを失敗にする。印が後だと、前に扱った国の命令の
    せいになる。"""
    world = copy.deepcopy(linked)
    for i in (1, SICK):
        world.islands[i].orders.clear()
        queue_orders(world.islands[i], [order])
    bad = world.islands[SICK].orders[0]
    take = stage.take_deferred

    def torn(island, key):
        return [(Torn(r) if island.id == SICK else r, n) for r, n in take(island, key)]

    monkeypatch.setattr(stage, "take_deferred", torn)
    out = guarded(game, world)
    assert out.relief == left_out(order=[(SICK, bad.id)]) and out.tries == 2


def fell(game, world):
    """1 ターン計算して、つまずきの記録（初めの 1 つ）を返す。"""
    with pytest.raises(Stumbled) as e:
        after(game, world, NONE)
    return e.value.faults[0]


@pytest.mark.parametrize("between", ["cost", "handed over", "notes"])
def test_a_fall_between_orders_is_not_blamed_on_the_order_before(
    game, linked, monkeypatch, between
):
    """命令 1 つが済むたびに印を消す。次の命令や次の国の用意で落ちたときに、前の命令のせいにすると、
    関わりのない命令を失敗にして、計算を 1 回むだにする。"""
    world = copy.deepcopy(linked)
    for island in world.islands.values():
        island.orders.clear()
    if between == "cost":  # 国の命令を実行する段: 2 つめの命令の、行政力を見る所
        queue_orders(world.islands[SICK], [("rename_island", {"name": "甲"}), STOP])
        world.islands[SICK].orders[1].kind = ["読めない種類"]
    elif between == "handed over":  # 軍の段: 次の国の命令を取り出す所
        queue_orders(world.islands[1], [STOP])
        take = operations.take_deferred

        def torn(island, key):
            return Torn()[key] if island.id == SICK else take(island, key)

        monkeypatch.setattr(operations, "take_deferred", torn)
    else:  # 貿易の段: 次の国の、相手ごとのきまりを書く所
        queue_orders(world.islands[1], [OFFER])
        write = policy.write_notes

        def torn_notes(world, island):
            return Torn()["notes"] if island.id == SICK else write(world, island)

        monkeypatch.setattr(policy, "write_notes", torn_notes)
    fault = fell(game, world)
    assert fault.order is None and fault.suspects[0] == SICK


def test_the_mark_of_an_order_stays_only_when_it_stumbles(game, linked):
    ctx = naval_help.ctx_of(game, linked)
    requests = [({"kind": "a"}, 11), ({"kind": "b"}, None), ({"kind": "c"}, 13)]
    marks = []
    for req, order_id in ctx.each_request(3, requests):
        assert ctx.handling == (3, order_id)
        marks.append(req["kind"])
    assert marks == ["a", "b", "c"] and ctx.handling is None
    with pytest.raises(KeyError):
        for req, _ in ctx.each_request(3, requests):
            req["no such key"]
    assert ctx.handling == (3, 11)  # つまずきの記録が、この印を読む


def test_who_was_in_hand_is_read_only_inside_the_stage(linked):
    """扱っていた国は、段を呼ぶ所（engine.py）より内側の関数だけから拾う。ファイルの場所の書き方が
    違う機械（Windows）でも同じ。命令の番号が分からなくても、扱っていた国は先頭に置く。"""
    places = {"__name__": "hakoniwa_core.turn.engine"}
    code = "def run_stage(stage, far):\n    stage()\n"
    exec(compile(code, r"C:\hakoniwa\hakoniwa_core\turn\engine.py", "exec"), places)

    def stage(island=linked.islands[2]):
        raise IndexError("list index out of range")

    try:
        places["run_stage"](stage, linked.islands[4])
    except IndexError as e:
        near = fault_of(e, "trade")
        marked = fault_of(e, "trade", handling=(3, None))
    assert near.suspects == (2,) and near.order is None
    assert marked.suspects == (3, 2) and marked.order is None
    assert near.where.startswith("tests/core/test_turn_relief.py:")


@pytest.mark.parametrize("kind", ["closed", "handed"])
@pytest.mark.parametrize(
    "stage,order,log",
    [
        ("diplomacy", TREATY, "diplomacy_request_failed"),
        ("operations", STOP, "unit_order_failed"),
        ("trade", OFFER, "trade_request_failed"),
        ("trade", CANCEL, "tender_request_failed"),
    ],
)
def test_orders_handed_to_a_closed_stage_fail(game, linked, kind, stage, order, log):
    """待ちに戻すと、つまずきの元の命令が、次の月にも同じ段を落とす。"""
    world = copy.deepcopy(linked)
    queue_orders(world.islands[1], [order])
    world = after(game, world, left_out(**{kind: [stage]}))
    [o] = [o for o in world.islands[1].orders if o.kind == order[0]]
    assert (o.status, o.reason) == (ORDER_FAILED, CALC_REST)
    [entry] = [e for e in logs(world, 1, log) if e.args["reason"] == CALC_REST]
    assert entry.args["order"] == order[0]
    assert not [e for e in logs(world, 1, "order_done") if e.args["order"] == order[0]]


def test_stumbling_while_refusing_orders_is_a_fault_of_the_stage(game, linked, monkeypatch):
    """命令を断る所でつまずいても、素の例外にせず、その段のつまずきとして数える（次の手へ進む）。"""

    def trip(kind):
        raise KeyError(kind)

    monkeypatch.setattr(game.registry.stages["diplomacy"], "refused_log", trip)
    world = copy.deepcopy(linked)
    queue_orders(world.islands[1], [TREATY])
    with pytest.raises(Stumbled) as e:
        after(game, world, left_out(closed=["diplomacy"]))
    assert [(f.stage, f.island, f.error) for f in e.value.faults] == [
        ("diplomacy", None, "KeyError")
    ]


def test_every_stage_that_is_handed_orders_names_its_queue(game):
    """命令を受け取る世界の段は、置き場（requests）を名乗る。名乗らないと、段を閉じても命令が残る。"""
    named = {s.requests for s in game.engine.stages if isinstance(s, WorldStage) and s.requests}
    assert named == {"diplomacy_requests", "military_requests", "trade_requests"}


# --- 保存できない数 -----------------------------------------------------------------------------


def test_numbers_too_big_to_save_are_found_with_their_place(game, linked):
    """DB の整数の列に入らない数を、帳簿の確かめで、どの国の何の数かと一緒に見つける（GT-55）。"""
    island = after(game, linked).islands[SICK]
    assert widths.problems(island) == []
    big = 2**63
    cash = next(iter(island.accounts))
    good = next(iter(island.warehouse))
    for write, text in (
        (lambda i: i.accounts.update({cash: -big}), f"勘定 {cash} の残高"),
        (lambda i: i.warehouse[good].append([1, big]), f"国の倉庫の在庫 {good}"),
        (lambda i: i.facilities[0].stock.update({good: [[1, big]]}), f"の在庫 {good}"),
        (lambda i: setattr(i.facilities[0], "workers", 2**31), "の workers"),
        (lambda i: setattr(i.facilities[0], "priority", 2**15), "の priority"),
        (lambda i: setattr(i.tiles[3], "population", 2**31), "の population"),
        (lambda i: setattr(i.journal[0], "amount", big), "の amount"),
        (lambda i: setattr(i.markets[0], "price", big), "の price"),
        (lambda i: setattr(i.markets[0], "price", float("nan")), "の price"),
        (lambda i: setattr(i.books[0], "debt", float("inf")), "の debt"),
    ):
        broken = copy.deepcopy(island)
        write(broken)
        [found] = widths.problems(broken)
        assert found.startswith("保存できない大きさの数: ") and text in found
