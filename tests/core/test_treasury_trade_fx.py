"""FX-115（W-405）: 国庫直轄の商社の外貨を、政府のほかの外貨と分けて持つ（fx.split_treasury_trade。
既定は入）。

- 切では、国庫直轄の商社の外貨は政府の外貨（契約の払いと外国の国債の分）と 1 つに混ざる。商社の
  輸入のために買ってよい量の上限が、契約の前もっての分と国債の買いにかかり、商社の輸入の分は
  買わない。国債のための外貨は輸入に使われ、賃金が足りないと契約の外貨も売りに出る
- 入なら、国庫の貿易の分（fxmoney.GOV_POCKET）に分けて持つ。貿易の分は独立採算の商社と同じ決まりで
  買い、残し、余りを売る。お金を持つのはどちらも国庫（FM-07）
- このターンの契約の払いは今までどおり先で、政府の分で足りなければ貿易の分から回す
- 分け始めるとき・商社の会計が替わったとき・切に戻したときに、外貨はどこにも残らず、作られもしない
"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core import ledger, stock
from hakoniwa_core.economy import arrears, banks, entity_of, export_plan, facility_entity, funds
from hakoniwa_core.modules import trade as trade_stage
from hakoniwa_core.modules.construction import close_accounts
from hakoniwa_core.state.model import ACCOUNTING_SELF, ACCOUNTING_TREASURY, OWNER_STATE
from hakoniwa_core.trade import closed, contracts, island_state, traders, traders_of
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.trade import money as fxmoney

from .test_trade import run
from .test_trade_finance import (  # noqa: F401  （試験の部品を使い回す）
    _importer,
    _round,
    _want_more,
)
from .test_trade_finance import game as game  # noqa: F401
from .test_trade_finance import traded as traded  # noqa: F401

GOV, CB, POCKET = ledger.GOV, ledger.CB, fxmoney.GOV_POCKET
RICH = 10**12  # 国庫のお金が足りないことのない額


@pytest.fixture(params=[False, True], ids=["off", "on"])
def split(request, game, monkeypatch):  # noqa: F811
    monkeypatch.setitem(game.config.raw["fx"], "split_treasury_trade", request.param)
    return request.param


@pytest.fixture
def split_on(game, monkeypatch):  # noqa: F811
    monkeypatch.setitem(game.config.raw["fx"], "split_treasury_trade", True)


def _direct(f):
    f.owner, f.accounting = OWNER_STATE, ACCOUNTING_TREASURY


def _give(world, island, entity, currency, amount):
    """通貨を発行した島の中央銀行から、主体に外貨を持たせる。"""
    fxmoney.transfer(world, currency, (currency, CB), (island.id, entity), amount, "trade")


def _drop(world, island, currency, *entities):
    """主体の外貨を、発行した島の中央銀行に返して 0 にする。"""
    for entity in entities:
        have = fxmoney.holding(island, entity, currency)
        if have > 0:
            fxmoney.transfer(world, currency, (island.id, entity), (currency, CB), have, "trade")


def _setup(game, traded, foreign=0):  # noqa: F811
    """外貨の圏から輸入している国庫直轄の商社のある島。国庫のお金は十分で、その通貨の持ち高は
    国庫も商社も中央銀行も 0。(世界, 島, 商社, 通貨) を返す。"""
    world = copy.deepcopy(traded)
    island, f, currency = _importer(game, world)
    _want_more(f, 1_000)
    _direct(f)
    ledger.pay(island, CB, GOV, RICH, "trade")
    _drop(world, island, currency, GOV, CB, facility_entity(f.id))
    if foreign:
        _give(world, island, GOV, currency, foreign)
    return world, island, f, currency


def _offer(game, world, f, currency):  # noqa: F811
    """商社 f が輸入している財を、通貨を発行した国の商社が、安く、たっぷり売りに出す（このターンの
    輸入が、試しの世界の動きによらず起きるように）。f は輸出しない（政府の外貨の動きが輸入だけに
    なるように）。"""
    seller = traders_of(world.islands[currency], game.config)[0]
    for good, item in sorted(traders.goods_of(f).items()):
        if item.get("dir") == traders.EXPORT:
            item["dir"] = None
        elif item.get("dir") == traders.IMPORT and item["m"] > 0:
            qty = 10 * item["m"]
            goods = traders.entry(seller, good)
            goods.update(dir=traders.EXPORT, bx=item["bm"], age=0, held=[qty, qty // 100])
            seller.stock[good] = []
            stock.put_batches(seller.stock, good, [[world.turn, qty]])


def _contract(world, island, currency, amount):
    """相手（通貨を発行した国）から、1 ターンに外貨 amount を払って買う契約。"""
    payload = {
        "partner": currency,
        "side": "buy",
        "good": "coal",
        "quantity": 1,
        "price": amount,
        "currency": currency,
        "turns": 5,
    }
    assert contracts.propose(world, island, payload, world.turn) is None
    contract = contracts.contracts(world)[-1]
    assert contracts.accept(world, world.islands[currency], contract, world.turn) is None
    return contract


def _bonds(island, currency, amount):
    """政府が毎ターン、通貨を発行した国の国債を額面 amount だけ買う命令。"""
    island.policy.foreign_bonds[GOV] = {str(currency): amount}


def _exchange(game, world, island, currency, monkeypatch):  # noqa: F811
    """為替の段を回す。(回した段, 板に出た 主体 → [買いの量, 売りの量], 渡した注文のもと) を
    返す。"""
    orders, given = {}, {}
    clear, place = fxrates.clear, trade_stage._Round._fx_orders

    def spy_clear(w, isl, cur, book, width):
        if (isl.id, cur) == (island.id, currency):
            for side, rows in enumerate((book.buys, book.sells)):
                for order, who, _ in rows:
                    orders.setdefault(who, [0, 0])[side] += order.quantity
        return clear(w, isl, cur, book, width)

    def spy_place(isl, book, entity, payer, cur, needs, *rest, **more):
        if (isl.id, cur) == (island.id, currency):
            # needs・due・cap・now・floor
            given[entity] = (needs, rest[4], rest[-2], rest[-1], rest[0])
        return place(isl, book, entity, payer, cur, needs, *rest, **more)

    with monkeypatch.context() as patch:
        patch.setattr(fxrates, "clear", spy_clear)
        patch.setattr(trade_stage._Round, "_fx_orders", staticmethod(spy_place))
        stage = _round(game, world)
        stage._fx()
    return stage, orders, given


def test_the_switch_is_on_by_default_and_leaves_no_trace_when_off(game, traded, monkeypatch):  # noqa: F811
    assert game.config.get("fx.split_treasury_trade") is True
    monkeypatch.setitem(game.config.raw["fx"], "split_treasury_trade", False)
    world, island, f, currency = _setup(game, traded, foreign=1_000)
    assert traders.fx_entity(game.config, f) == GOV
    _round(game, world)._fx()
    assert POCKET not in fxmoney.holdings(island)
    assert fxmoney.SPLIT not in island_state(island)


def test_import_payments_are_bought_like_a_self_supporting_trader(
    game,  # noqa: F811
    traded,  # noqa: F811
    monkeypatch,
    split,
):
    """国庫直轄の商社の輸入の外貨を、お金に困らない独立採算の商社と同じだけ買う（切では買わない）。"""
    world, island, f, currency = _setup(game, traded)
    alone = copy.deepcopy(world)
    twin = next(x for x in alone.islands[island.id].facilities if x.id == f.id)
    twin.accounting = ACCOUNTING_SELF
    ledger.pay(alone.islands[island.id], CB, facility_entity(f.id), RICH, "trade")
    _, wanted, _ = _exchange(game, alone, alone.islands[island.id], currency, monkeypatch)
    bought = wanted[facility_entity(f.id)][0]
    assert bought > 0
    _, orders, given = _exchange(game, world, island, currency, monkeypatch)
    if split:
        assert orders[POCKET] == [bought, 0]
        needs, _, cap, now, _ = given[POCKET]
        assert len(needs) == len(now) and cap == bought
    else:
        assert orders.get(GOV, [0, 0]) == [0, 0]


def test_the_import_cap_binds_only_the_trade_part(game, traded, monkeypatch, split):  # noqa: F811
    """台帳 W-405 の例: 政府の持ち高が商社の輸入の見込みより多いと、買ってよい量の上限が 0 になり、
    契約の次のターンからの分と国債の分まで買い足せない（12-26 の公開の世界。#9937）。分けて持てば、
    足りない分を全部買う。"""
    world, island, f, currency = _setup(game, traded)
    full, _, _ = _round(game, world)._import_needs(island, f, {})
    need = sum(amount for amount, _ in full[currency])
    assert need > 0
    _give(world, island, GOV, currency, need)
    _bonds(island, currency, need + 50_000)
    _contract(world, island, currency, 10_000)
    keep = game.config.get("fx.keep_turns")
    _, orders, given = _exchange(game, world, island, currency, monkeypatch)
    if split:
        assert given[GOV][2] is None  # 政府の要る分に、商社の上限はかからない
        assert orders[GOV] == [10_000 * keep + 50_000, 0]
        assert orders[POCKET][0] > 0  # 輸入の分は別に買う
    else:
        assert given[GOV][2] == 0
        assert orders.get(GOV, [0, 0]) == [0, 0]


def test_the_money_for_bonds_is_not_spent_on_imports(game, traded, split):  # noqa: F811
    """国債のための外貨は、商社の輸入に使わない（商社が払うのは貿易の分から）。"""
    world, island, f, currency = _setup(game, traded, foreign=10**9)
    _bonds(island, currency, 10**9)
    _offer(game, world, f, currency)
    stage = _round(game, world)
    before = {e: fxmoney.holding(island, e, currency) for e in (GOV, POCKET)}
    stage._fx()
    after_fx = fxmoney.holding(island, GOV, currency)
    stage._blocs()
    left = fxmoney.holding(island, GOV, currency)
    assert before == {GOV: 10**9, POCKET: 0}
    if split:
        assert left == after_fx == 10**9
    else:
        assert left < after_fx  # 商社の輸入が、国債のための外貨を先に使う


def test_no_foreign_money_is_sold_for_wages(game, traded, monkeypatch, split):  # noqa: F811
    """国庫のお金が少ないターンに、契約の払いのための外貨を売りに出さない（国庫直轄の商社の賃金は
    予算の項目から払う）。"""
    world, island, f, currency = _setup(game, traded)
    _contract(world, island, currency, 40_000)
    keep = game.config.get("fx.keep_turns")
    _give(world, island, GOV, currency, 40_000 * keep)
    funds.recall(island, RICH)  # 政府の預金があれば、賃金はそこからも払える
    ledger.pay(island, GOV, CB, ledger.money(island, GOV) - 1, "trade")
    assert funds.spendable(island) == 1  # 国の使えるお金は 1 だけ
    _, orders, _ = _exchange(game, world, island, currency, monkeypatch)
    sold = orders.get(GOV, [0, 0])[1]
    assert sold == 0 if split else sold > 0


def test_the_export_floor_binds_only_the_trade_part(game, traded, monkeypatch, split):  # noqa: F811
    """商社の輸出が引き合う一番低いレートは、貿易の分の売りにだけかける。切では、政府の余った外貨の
    売りにもかかる（ネオンの見直し #9937）。"""
    world, island, f, currency = _setup(game, traded, foreign=30_000)
    island_state(island)[fxmoney.SPLIT] = world.turn  # 分け始めるターンは済んでいる
    monkeypatch.setattr(traders, "export_floors", lambda f, found: {currency: 10**9})
    _, _, given = _exchange(game, world, island, currency, monkeypatch)
    if split:
        assert given[GOV][4] is None and given[POCKET][4] == 10**9
    else:
        assert given[GOV][4] == 10**9


def test_this_turns_contract_is_paid_from_the_trade_part_first(game, traded, split_on):  # noqa: F811
    """このターンの契約の払いは今までどおり貿易より先: 政府の分で足りなければ、中央銀行の外貨より
    先に貿易の分から回す。"""
    world, island, f, currency = _setup(game, traded)
    _contract(world, island, currency, 40_000)
    island_state(island)[fxmoney.SPLIT] = 1  # もう分けて持っている
    _give(world, island, POCKET, currency, 30_000)
    _give(world, island, CB, currency, 100_000)
    stage = _round(game, world)
    stage._fx()
    record = stage.contract_fx[(island.id, currency)]
    assert (record.need, record.had, record.reserve, record.short()) == (40_000, 30_000, 10_000, 0)
    assert fxmoney.holding(island, GOV, currency) >= 40_000


def test_trades_between_the_two_parts_move_only_the_currency(game, traded, split_on):  # noqa: F811
    """政府の余りを貿易の分が買うと、払うのも受け取るのも国庫なので、外貨だけが移る。"""
    world, island, f, currency = _setup(game, traded, foreign=10_000)
    fxrates.ensure(world, island, currency)
    reference = fxrates.rate(island, currency)
    width = fxrates.band_width(game.config)
    payer = trade_stage.gov_payer()
    money, free = ledger.money(island, GOV), funds.available(island, payer)
    book = fxrates.Book(depth=0)
    fxrates.add_sell(book, GOV, payer, 10_000, reference, width)
    fxrates.add_buy(island, book, POCKET, payer, 10_000, reference, width, single=True)
    assert funds.available(island, payer) < free  # 注文の間は取り置く
    _, volume, _, _ = fxrates.clear(world, island, currency, book, width)
    assert volume == 10_000
    assert fxmoney.holding(island, POCKET, currency) == 10_000
    assert fxmoney.holding(island, GOV, currency) == 0
    assert (ledger.money(island, GOV), funds.available(island, payer)) == (money, free)
    assert not fxmoney.reconcile(world)


@pytest.mark.parametrize("reserves", [0, 10_000, 1_000_000])
def test_the_first_turn_leaves_the_governments_needs_and_moves_the_rest(
    game,  # noqa: F811
    traded,  # noqa: F811
    split_on,
    reserves,
):
    """分け始めるターンに、政府がこのターンに持っておく分だけを残し、残りを貿易の分に移す: 契約の
    このターンの払いと、次のターンからの分のうち中央銀行の外貨で足りない分と、このターンの国債。
    次のターンからは、政府に入った外貨を移さない。"""
    world, island, f, currency = _setup(game, traded, foreign=500_000)
    if reserves:
        _give(world, island, CB, currency, reserves)
    _contract(world, island, currency, 40_000)
    _bonds(island, currency, 7_000)
    ahead = max(0, 40_000 * (game.config.get("fx.keep_turns") - 1) - reserves)
    kept = 40_000 + ahead + 7_000
    stage = _round(game, world)
    due = {currency: 40_000}
    stage._split_treasury(island, due, due)
    assert fxmoney.holding(island, GOV, currency) == kept
    assert fxmoney.holding(island, POCKET, currency) == 500_000 - kept
    assert island_state(island)[fxmoney.SPLIT] == stage.turn
    _give(world, island, GOV, currency, 1_000)
    stage._split_treasury(island, due, due)
    assert fxmoney.holding(island, GOV, currency) == kept + 1_000
    assert not fxmoney.reconcile(world)


@pytest.mark.parametrize("planned", [False, True])
def test_the_government_sells_nothing_on_the_first_turn(
    game,  # noqa: F811
    traded,  # noqa: F811
    monkeypatch,
    split_on,
    planned,
):
    """分け始めるターンに、政府が余りを為替で売らない（ネオンの見直し #9975）。中央銀行が契約の次の
    ターンからの分の外貨を持っている島で、その分まで政府に残すと、同じターンに余りとして売って
    しまう。計画経済の貿易の分は為替で買わないので、商社の稼ぎが戻らない。"""
    world, island, f, currency = _setup(game, traded, foreign=500_000)
    _give(world, island, CB, currency, 1_000_000)
    _contract(world, island, currency, 40_000)
    if planned:
        monkeypatch.setattr(traders, "is_planned", lambda isl: isl.id == island.id)
        monkeypatch.setitem(game.config.raw["planning"]["export"], "debt_service", False)
    _, orders, _ = _exchange(game, world, island, currency, monkeypatch)
    assert orders.get(GOV, [0, 0]) == [0, 0]
    if planned:
        assert fxmoney.holding(island, POCKET, currency) == 460_000
    assert not fxmoney.reconcile(world)


@pytest.mark.parametrize("how", ["switch", "trader"])
def test_everything_goes_back_to_the_government_when_it_ends(
    game,  # noqa: F811
    traded,  # noqa: F811
    monkeypatch,
    how,
):
    """切に戻したとき・国庫直轄の商社がなくなったときは、貿易の分を全部政府に戻し、印を消す。"""
    monkeypatch.setitem(game.config.raw["fx"], "split_treasury_trade", True)
    world, island, f, currency = _setup(game, traded, foreign=500_000)
    stage = _round(game, world)
    stage._split_treasury(island, {}, {})
    assert fxmoney.holding(island, POCKET, currency) == 500_000
    if how == "switch":
        monkeypatch.setitem(game.config.raw["fx"], "split_treasury_trade", False)
    else:
        for g in traders_of(island, game.config):
            g.accounting = ACCOUNTING_SELF
    stage._split_treasury(island, {}, {})
    assert fxmoney.holding(island, GOV, currency) == 500_000
    assert POCKET not in fxmoney.holdings(island)
    assert fxmoney.SPLIT not in island_state(island)
    assert not fxmoney.reconcile(world)
    # 印だけがなくなって貿易の分が残っていても、残さず政府に戻す（ネオンの見直し #9975）
    _give(world, island, POCKET, currency, 3_000)
    stage._split_treasury(island, {}, {})
    assert POCKET not in fxmoney.holdings(island)
    assert fxmoney.holding(island, GOV, currency) == 503_000


def test_a_trader_turned_treasury_run_brings_its_foreign_money(game, traded, split):  # noqa: F811
    """独立採算から国庫直轄に替えた商社の外貨は、国庫の貿易の分に入る（切では、商社の名前のまま
    売りに出て、代金を closed.settle が渡す。FX-116）。"""
    world = copy.deepcopy(traded)
    island, f, currency = _importer(game, world)
    entity = facility_entity(f.id)
    f.owner = OWNER_STATE
    _give(world, island, entity, currency, 300_000)
    held = fxmoney.holding(island, entity, currency)
    # 借入を全部返せるようにする（いくら借りているかは、試しの世界の動きで変わる）
    owed = sum(banks.outstanding(island, x) for x in banks.loans_by_borrower(island, entity))
    ledger.pay(island, ledger.CB, entity, owed + 1_000_000, "trade")
    close_accounts(island, f)
    f.accounting = ACCOUNTING_TREASURY
    assert entity_of(game.config, f) == GOV
    assert ledger.money(island, entity) == 0
    stage = _round(game, world)
    stage._split_treasury(island, {}, {})
    if split:
        assert fxmoney.holding(island, POCKET, currency) >= held
        assert fxmoney.holding(island, entity, currency) == 0
    else:
        assert fxmoney.holding(island, entity, currency) == held
    assert not fxmoney.reconcile(world)


@pytest.mark.parametrize("owed", [0, 5_000])
def test_unpaid_lenders_come_before_the_trade_part(game, traded, monkeypatch, split_on, owed):  # noqa: F811
    """国庫直轄に替わった商社に、払いきれなかった請求が残っている間は、外貨を貿易の分に入れずに売り、
    代金を先に請求へ払う（FX-116）。請求がなければ、そのまま貿易の分に入れる。施設の名前に残っていた
    自国通貨には、どちらでも触らない。"""
    world, island, f, currency = _setup(game, traded)
    entity = facility_entity(f.id)
    _give(world, island, entity, currency, 10_000)
    ledger.pay(island, ledger.CB, entity, 700_000, "trade")  # 前の版で残っていた自国通貨
    (bank, *_) = banks.active_banks(island)
    record = {"owner": GOV, "claims": {arrears.LOANS: {bank: owed}}, "turns": 0}
    island_state(island)[closed.CLOSED] = {entity: record}
    _, orders, _ = _exchange(game, world, island, currency, monkeypatch)
    if owed:
        assert orders[entity][1] == 10_000  # 施設の名前のまま、全部を売りに出す
    else:
        assert entity not in orders and fxmoney.holding(island, entity, currency) == 0
    assert ledger.money(island, entity) >= 700_000


def test_treasury_run_traders_share_one_part(game, traded, monkeypatch, split_on):  # noqa: F811
    """国庫直轄の商社が 2 つある島では、2 つの見込みを足した 1 つの注文にする。このターンに払う分の
    並びは見込みと同じ長さで、国庫のお金は 2 度数えない。"""
    world, island, f, currency = _setup(game, traded)
    _, one, _ = _exchange(game, copy.deepcopy(world), island, currency, monkeypatch)
    second = copy.deepcopy(f)
    second.id = max(x.id for x in island.facilities) + 1
    island.facilities.append(second)
    _, both, given = _exchange(game, world, island, currency, monkeypatch)
    needs, _, cap, now, _ = given[POCKET]
    assert len(needs) == len(now) and len(needs) >= 2
    assert both[POCKET][0] == cap > one[POCKET][0] > 0


def test_a_stopped_trader_keeps_the_trade_part(game, traded, monkeypatch, split_on):  # noqa: F811
    """暴動や災害で止まっている商社しかない間は、貿易の分を持ったまま、売りも買いもしない（W-159）。
    国債の買いは続ける。動いている国庫直轄の商社がほかにあれば、貿易の分の注文も続ける。"""
    world, island, f, currency = _setup(game, traded)
    _give(world, island, POCKET, currency, 30_000)
    _bonds(island, currency, 70_000)
    f.ext["halted_until"] = world.turn + 10
    another = copy.deepcopy(world)
    _, orders, _ = _exchange(game, world, island, currency, monkeypatch)
    assert POCKET not in orders and orders[GOV][0] == 70_000
    assert fxmoney.holding(island, POCKET, currency) == 30_000

    island = another.islands[island.id]
    second = copy.deepcopy(f)
    second.id = max(x.id for x in island.facilities) + 1
    second.ext.pop("halted_until")
    island.facilities.append(second)
    _, orders, _ = _exchange(game, another, island, currency, monkeypatch)
    assert orders[POCKET][0] > 0


def test_a_planned_island_keeps_its_trade_part(game, traded, monkeypatch, split_on):  # noqa: F811
    """計画経済の島の貿易の分は、今までどおり為替で売りも買いもしない。中央銀行に預けた外貨の請求
    （FX-83）も、貿易の分の名前に付け替わる。"""
    world, island, f, currency = _setup(game, traded, foreign=200_000)
    monkeypatch.setattr(traders, "is_planned", lambda isl: isl.id == island.id)
    # 融通の利払いと古い元本の返済に貿易の分を回す決まり（FX-86）は、ここでは切る
    monkeypatch.setitem(game.config.raw["planning"]["export"], "debt_service", False)
    assert export_plan._entities(island, game.config) == [POCKET]
    state = export_plan.state_of(island)
    state[export_plan.DEPOSIT] = {GOV: {str(currency): 5_000}}
    stage, orders, _ = _exchange(game, world, island, currency, monkeypatch)
    assert POCKET not in orders
    assert fxmoney.holding(island, POCKET, currency) == 200_000
    assert state[export_plan.DEPOSIT] == {POCKET: {str(currency): 5_000}}
    assert not fxmoney.reconcile(world)


def test_the_government_of_a_planned_island_still_trades(
    game,  # noqa: F811
    traded,  # noqa: F811
    monkeypatch,
    split,
):
    """計画経済の商社は、為替で外貨を売らず、買わない。切では、国庫直轄の商社のこの決まりが政府にも
    かかり、このターンの契約の払いのほかは買えず、余りも売れない（#9937）。分けて持てば、契約の次の
    ターンからの分と国債の分も買い、余りを売る。"""
    world, island, f, currency = _setup(game, traded)
    monkeypatch.setattr(traders, "is_planned", lambda isl: isl.id == island.id)
    monkeypatch.setitem(game.config.raw["planning"]["export"], "debt_service", False)
    island_state(island)[fxmoney.SPLIT] = world.turn  # 分け始めるターンは済んでいる
    rich = copy.deepcopy(world)
    _bonds(island, currency, 70_000)
    _contract(world, island, currency, 10_000)
    keep = game.config.get("fx.keep_turns")
    _, orders, _ = _exchange(game, world, island, currency, monkeypatch)
    assert orders[GOV] == ([10_000 * keep + 70_000, 0] if split else [10_000, 0])
    assert POCKET not in orders

    island = rich.islands[island.id]
    _give(rich, island, GOV, currency, 30_000)
    _, orders, _ = _exchange(game, rich, island, currency, monkeypatch)
    assert orders.get(GOV, [0, 0]) == ([0, 30_000] if split else [0, 0])


@pytest.mark.parametrize("due_bid", [False, True])
def test_the_world_keeps_its_books_with_the_split(
    game,  # noqa: F811
    traded,  # noqa: F811
    monkeypatch,
    split_on,
    due_bid,
):
    """12-26 に更新が止まった形（国庫直轄の商社の輸入・次のターンからの契約の払い・外国の国債が同じ
    通貨にある）でターンが進み、お金と外貨の突き合わせが合う。途中で切に戻しても合う。"""
    monkeypatch.setitem(game.config.raw["fx"], "import_due_bid", due_bid)
    world = copy.deepcopy(traded)
    island, f, currency = _importer(game, world)
    f.owner = OWNER_STATE
    close_accounts(island, f)
    f.accounting = ACCOUNTING_TREASURY
    _contract(world, island, currency, 30_000)
    _bonds(island, currency, 20_000)
    run(game, world, 3)
    assert fxmoney.SPLIT in island_state(island)
    assert trade_stage.check(world) == []
    monkeypatch.setitem(game.config.raw["fx"], "split_treasury_trade", False)
    run(game, world, 1)
    assert POCKET not in fxmoney.holdings(island)
    assert trade_stage.check(world) == []
