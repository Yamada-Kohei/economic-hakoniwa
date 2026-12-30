"""閉じた商社の融通（W-416）と、圏の外の売り買い（W-417）。"""

import pytest

from hakoniwa_core import ledger, stock
from hakoniwa_core.economy import export_plan, facility_entity
from hakoniwa_core.modules import trade
from hakoniwa_core.modules.accounts import set_accounting
from hakoniwa_core.modules.construction import remove
from hakoniwa_core.state import ACCOUNTING_SELF, ACCOUNTING_TREASURY
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.trade import blocs, closed, island_state, traders, traders_of
from hakoniwa_core.trade import money as fxmoney
from tests.core.test_finance import books_ok, context, island_of, open_books
from tests.core.test_finance import game as game  # noqa: F401


@pytest.fixture
def world(game):
    """商社を置いた直後から、全島の仕訳と島をまたぐお金・荷を確かめる。"""
    world = generate_world(1, 3, game.config, game.defs)
    game.engine.run_turn(world)
    for island in world.islands.values():
        open_books(island)
    yield world
    for island in world.islands.values():
        books_ok(game, island)
    assert trade.check(world) == []


def test_far_export_target_does_not_make_currency_payable(game, world):
    """抜けた圏が売り先の欄に残っても、そこで稼ぐ見込みはない。"""
    island = island_of(world, "market")
    other = island_of(world, "mixed")
    f = traders_of(island, game.config)[0]
    stock.add(f.stock, "wood", 1_000, world.turn, game.defs.goods)
    traders.entry(f, "wood").update(dir=traders.EXPORT, bx=9, x=1_000, held=[1_000, 500])
    state = island_state(island)
    state[traders.FAR] = {"9": {"currency": other.id, "prices": {"coal": 500}}}
    assert other.id not in traders.payable_currencies(island, game.config)
    state["blocs"] = state.pop(traders.FAR)
    assert other.id in traders.payable_currencies(island, game.config)


def test_far_order_requires_a_price_for_that_good(game, world):
    """石炭の買い先を選び直さなかった商社。圏外の木材の値だけでは石炭を注文しない。"""
    island = island_of(world, "planned")
    member = island_of(world, "mixed")
    seller = island_of(world, "market")
    blocs.create(world, island, "内", True, world.turn)
    blocs.create(world, seller, "外", True, world.turn)
    home, far = blocs.blocs(world)
    blocs.admit(world, home, member)
    home.update(prices={"coal": 500}, supply={"coal": 5_000})
    far.update(prices={"coal": 500, "wood": 600}, supply={"coal": 5_000, "wood": 5_000})
    f = traders_of(island, game.config)[0]
    entity = facility_entity(f.id)
    item = traders.entry(f, "coal")
    item.update(dir=traders.IMPORT, bm=far["id"], m=5_000, held=[0, 0])
    fxmoney.transfer(world, seller.id, (seller.id, ledger.CB), (island.id, entity), 50_000, "trade")
    r = trade._Round(world, context(game, world, "trade"))
    here = r.islands[island.id]
    island_state(island)["blocs"] = {str(home["id"]): r._view(home, island.id, here)}
    r._far_views(island, here)
    assert traders.view_for(island, far["id"])["prices"] == {"wood": 600}

    def order():
        return r._import_order(island, f, entity, item, "coal", far, 100_000, {})

    assert order() is None
    assert item["why"] == trade.WHY_NO_PRICE and item["bm"] == far["id"]
    assert (island.id, entity, seller.id) not in r._plan_needs(1)
    # 圏内の注文は圏本体の値段だけでもよい。圏内の売りが消えれば同じ買い先で注文できる。
    traders.view_for(island, home["id"])["prices"].clear()
    assert r._import_terms(island, "coal", home)[0] is not None
    home["supply"].clear()
    r._far_views(island, here)
    assert order() is not None
    assert (island.id, entity, seller.id) in r._plan_needs(1)


def test_a_trader_closed_without_foreign_money_leaves_no_loan(game, world):
    """返す外貨を 1 つも残さずに閉じた商社の融通のメモは、閉じたときに消える。"""
    island = island_of(world, "planned")
    f = traders_of(island, game.config)[0]
    entity = facility_entity(f.id)
    state = export_plan.state_of(island)
    state[export_plan.LOAN] = {entity: {"9": 400}, "fac:999": {"9": 1}}
    assert not fxmoney.holdings(island).get(entity)
    remove(island, f, context(game, world, "execute_orders"))
    assert closed.CLOSED not in island_state(island)
    assert state[export_plan.LOAN] == {"fac:999": {"9": 1}}


@pytest.mark.parametrize("treasury", [False, True])
def test_closed_trader_repays_before_fx_sale_or_treasury_transfer(
    game, world, monkeypatch, treasury
):
    """通貨ごとに手元と融通の少ない方を返す。足りない分を国庫に付け替えない。"""
    monkeypatch.setitem(game.config.raw["fx"], "split_treasury_trade", True)
    island = island_of(world, "planned")
    f = traders_of(island, game.config)[0]
    entity = facility_entity(f.id)
    a, b = sorted(set(world.islands) - {island.id})
    for c in (a, b):
        fxmoney.transfer(world, c, (c, ledger.CB), (island.id, entity), 1_000, "trade", 2_000)
    fxmoney.transfer(world, b, (b, ledger.CB), (island.id, ledger.CB), 100, "trade")
    state = export_plan.state_of(island)
    state[export_plan.LOAN] = {entity: {str(a): 400, str(b): 1_500}}
    state[export_plan.DEPOSIT] = {entity: {str(b): 100}}
    ctx = context(game, world, "execute_orders")
    if treasury:
        set_accounting(island, {"x": f.x, "y": f.y, "accounting": ACCOUNTING_TREASURY}, ctx)
    else:
        remove(island, f, ctx)
    assert entity in island_state(island)[closed.CLOSED]
    assert fxmoney.holding(island, entity, a) == fxmoney.holding(island, entity, b) == 1_000
    trade._Round(world, context(game, world, "trade"))._fx()
    for c, paid in ((a, 400), (b, 1_000)):
        entries = [e for e in world.islands[c].journal if e.kind == "fx_plan_loan"]
        assert [e.amount for e in entries] == [paid]
        assert ledger.parse(entries[0].debit)[0] == ledger.nonresident(island.id, ledger.CB)
    assert export_plan.LOAN not in state
    holder = fxmoney.GOV_POCKET if treasury else entity
    assert export_plan.depositors(island) == {holder: {str(b): 100}}
    if treasury:
        assert fxmoney.holdings(island)[holder] == {str(a): [600, 1_200]}
    export_plan.withdraw_deposits(world, island)
    assert fxmoney.holding(island, holder, b) == 100
    assert fxmoney.holding(island, ledger.CB, b) == 1_000
    if not treasury:
        closed.settle(world, island, game.config)
        assert island_state(island)[closed.CLOSED][entity]["turns"] == 1


def _treasury_trader(game, world, monkeypatch, split):
    """計画経済の島の国庫直轄の商社。国庫が 2 つの通貨を 1,000 ずつ持ち、融通は 400 と 1,500。"""
    monkeypatch.setitem(game.config.raw["fx"], "split_treasury_trade", split)
    island = island_of(world, "planned")
    f = traders_of(island, game.config)[0]
    f.accounting = ACCOUNTING_TREASURY
    holder = traders.fx_entity(game.config, f)
    assert holder == (fxmoney.GOV_POCKET if split else ledger.GOV)
    a, b = sorted(set(world.islands) - {island.id})
    for c in (a, b):
        fxmoney.transfer(world, c, (c, ledger.CB), (island.id, holder), 1_000, "trade", 2_000)
    state = export_plan.state_of(island)
    state[export_plan.LOAN] = {holder: {str(a): 400, str(b): 1_500}}
    state[export_plan.DEPOSIT] = {holder: {str(b): 100}}
    if split:
        island_state(island)[fxmoney.SPLIT] = world.turn
    return island, f, holder, a, b


@pytest.mark.parametrize("split", [False, True], ids=["together", "split"])
@pytest.mark.parametrize("how", ["removed", "self_supporting"])
def test_treasury_repays_when_its_last_trader_is_gone(game, world, monkeypatch, split, how):
    """国庫直轄の商社がなくなった島は、政府が余りとして売る前に融通を返す。預けた外貨は残る。"""
    island, f, _, a, b = _treasury_trader(game, world, monkeypatch, split)
    ctx = context(game, world, "execute_orders")
    if how == "removed":
        remove(island, f, ctx)
    else:
        set_accounting(island, {"x": f.x, "y": f.y, "accounting": ACCOUNTING_SELF}, ctx)
    trade._Round(world, context(game, world, "trade"))._fx()
    for c, paid in ((a, 400), (b, 1_000)):
        entries = [e for e in world.islands[c].journal if e.kind == "fx_plan_loan"]
        assert [e.amount for e in entries] == [paid]
        assert ledger.parse(entries[0].debit)[0] == ledger.nonresident(island.id, ledger.CB)
    assert export_plan.LOAN not in export_plan.state_of(island)
    assert export_plan.depositors(island) == {ledger.GOV: {str(b): 100}}
    assert fxmoney.GOV_POCKET not in fxmoney.holdings(island)


@pytest.mark.parametrize("split", [False, True], ids=["together", "split"])
def test_treasury_keeps_its_loan_while_a_trader_is_left(game, world, monkeypatch, split):
    """国庫直轄の商社がまだいる島と、分け方を切り替えただけの島の融通は、そのまま残る。"""
    island, f, holder, a, b = _treasury_trader(game, world, monkeypatch, split)
    trade._Round(world, context(game, world, "trade"))._fx()
    owed = {str(a): 400, str(b): 1_500}
    assert export_plan.state_of(island)[export_plan.LOAN] == {holder: owed}
    game.config.raw["fx"]["split_treasury_trade"] = not split
    trade._Round(world, context(game, world, "trade"))._fx()
    other = traders.fx_entity(game.config, f)
    assert other != holder
    assert export_plan.state_of(island)[export_plan.LOAN] == {other: owed}


def test_loan_in_an_unusable_currency_is_only_forgotten(game, world, monkeypatch):
    """世界にない島の通貨と自国の通貨の融通のメモは、返す外貨を探さずに消す。"""
    island, f, holder, a, _ = _treasury_trader(game, world, monkeypatch, True)
    state = export_plan.state_of(island)
    state[export_plan.LOAN] = {holder: {"999": 5, str(island.id): 7, str(a): 3}}
    before = fxmoney.holding(island, holder, a)
    export_plan.close_loan(world, island, holder)
    assert export_plan.LOAN not in state
    assert fxmoney.holding(island, holder, a) == before - 3
