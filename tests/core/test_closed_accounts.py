"""口座を閉じた施設に残る外貨の売り代金の渡し先（FX-116。W-411、2026-12-27）。

閉じた商社の外貨は、次のターンの為替で施設の名前のまま売れる。前はその代金が、もう使う人のいない
施設の口座に入ったままだった。今は、口座を閉じるときに払いきれなかった請求と持ち主を書き残し、貿易の
段の終わりに、未払い賃金 → 未払いの税 → 貸し手の順に払って、余りを持ち主（いなければ国庫）に渡す。
計画経済の国のサービス業の初めの出資も、同じ「使えない口座」に入っていた（今は出資しない）。前の版で
残っていたお金は動かさず、利子も付けない。
"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core import ledger
from hakoniwa_core.economy import (
    GENERAL,
    OWNERS,
    arrears,
    banks,
    companies,
    export_plan,
    facility_entity,
    household,
    is_private_site,
    owner_entity,
    services,
)
from hakoniwa_core.modules import failures, politics
from hakoniwa_core.modules.accounts import set_accounting
from hakoniwa_core.modules.companies import FirmsFunds
from hakoniwa_core.modules.construction import close_accounts, remove, sell_leftover_stock
from hakoniwa_core.modules.firms import EntryExit
from hakoniwa_core.state import (
    ACCOUNTING_SELF,
    ACCOUNTING_TREASURY,
    OWNER_PRIVATE,
    OWNER_STATE,
)
from hakoniwa_core.trade import KEY, closed, traders_of
from hakoniwa_core.trade import money as fxmoney
from tests.core.test_finance import context
from tests.core.test_finance import game as game  # noqa: F401  （試験の部品を使い回す）
from tests.core.test_finance import warmed as warmed  # noqa: F401
from tests.core.test_receivership import _setup, _working

FX = 1_000  # 試験で持たせる外貨の量
OLD = 50_000_000  # 前の版で、使えない口座に残っていたお金
WAGES, TAX, LOAN = 300_000, 200_000, 5_000_000


def _trader(game, island, owner=OWNER_PRIVATE):  # noqa: F811
    (f,) = traders_of(island, game.config)
    assert f.owner == owner
    return f


def _give_fx(world, island, entity, amount=FX):
    """ほかの島の中央銀行から、主体に外貨を持たせる（非居住者の預金）。通貨の番号を返す。"""
    currency = next(i for i in world.islands if i != island.id)
    fxmoney.transfer(world, currency, (currency, ledger.CB), (island.id, entity), amount, "trade")
    return currency


def _sell_fx(world, island, entity, currency, amount, proceeds):
    """為替で amount が売れて、代金 proceeds が施設の名前の口座に入った形。"""
    back = (currency, ledger.CB)
    fxmoney.transfer(world, currency, (island.id, entity), back, amount, "trade")
    ledger.pay(island, ledger.CB, entity, proceeds, "trade")


def _empty(island, f):
    """施設の預金を 0 にする（閉じるときに払える物がない形にそろえる）。"""
    entity = facility_entity(f.id)
    ledger.pay(island, entity, ledger.GOV, ledger.money(island, entity), "test_take")


def _seize(game, world, island, f):  # noqa: F811
    """商社を倒産させ、分けきれなかった請求を決まった額（賃金・税・銀行の借入）にそろえる。"""
    failures.bankrupt(island, context(game, world, "failures"), f)
    (bank, *_) = banks.active_banks(island)
    f.economy["foreclosed"]["claims"] = {
        arrears.WAGES: {household(GENERAL): WAGES},
        arrears.TAXES: TAX,
        arrears.LOANS: {bank: LOAN},
    }
    return bank


def _demolish(game, world, island, f):  # noqa: F811
    """管財人の商社を、払える物のないまま取り壊す（動かないターンが続いた。参入と撤退の段）。"""
    f.stock.clear()
    f.workers = 0
    entity = facility_entity(f.id)
    for loan in banks.loans_by_borrower(island, entity):  # 管財人の運転資金
        banks.write_off(island, loan, banks.outstanding(island, loan))
    banks.drop_settled(island)
    _empty(island, f)
    f.operating_rate = 0
    f.economy["idle_turns"] = game.config.get("firms.exit_idle_turns") - 1
    EntryExit()._foreclosures(island, context(game, world, "entry_exit"))
    assert f not in island.facilities


def _record(island):
    return island.ext[KEY].get(closed.CLOSED, {})


def _unusable(island):
    """口座を持たない施設（なくなった施設と国庫直轄の施設）の名前に残っているお金。"""
    own = {
        facility_entity(f.id)
        for f in island.facilities
        if f.accounting == ACCOUNTING_SELF or is_private_site(f)
    }
    holders = {name.split("/", 1)[0] for name in island.accounts if name.startswith("fac:")}
    money = {entity: ledger.money(island, entity) for entity in holders - own}
    return {entity: amount for entity, amount in money.items() if amount}


# --- 閉じた施設の外貨の売り代金 ---------------------------------------------------------


def test_claims_come_first_and_the_owner_gets_the_rest(game, warmed):  # noqa: F811
    """売れるたびに、未払い賃金 → 未払いの税 → 貸し手の順に払い、余りだけを持ち主に渡す。"""
    world, island = _setup(game, warmed)
    f = _trader(game, island)
    entity = facility_entity(f.id)
    bank = _seize(game, world, island, f)
    currency = _give_fx(world, island, entity)
    _demolish(game, world, island, f)
    record = _record(island)[entity]
    assert record["owner"] == household(OWNERS)
    assert record["claims"][arrears.WAGES] == {household(GENERAL): WAGES}
    assert record["claims"][arrears.TAXES] == TAX
    assert record["claims"][arrears.LOANS] == {bank: LOAN}
    who = (household(GENERAL), ledger.GOV, household(OWNERS))
    before = [ledger.money(island, name) for name in who]
    # 半分売れた: 賃金と税の全部を払い、貸し手に残りを渡す。持ち主にはまだ渡らない
    first = WAGES + TAX + LOAN // 5
    _sell_fx(world, island, entity, currency, FX // 2, first)
    closed.settle(world, island, game.config)
    got = [ledger.money(island, name) - money for name, money in zip(who, before, strict=True)]
    assert got[0] + got[1] == WAGES + TAX and got[2] == 0
    assert got[0] == WAGES - WAGES // 10  # 遅れて受け取る賃金にも所得税（1 割）がかかる
    claims = _record(island)[entity]["claims"]
    assert claims[arrears.WAGES] == {} and claims[arrears.TAXES] == 0
    assert claims[arrears.LOANS] == {bank: LOAN - LOAN // 5}
    assert island.stats[closed.PAID] == first
    # 残りも売れた: 貸し手の残りを払い、余りは持ち主へ。書き残しは消える
    _sell_fx(world, island, entity, currency, FX - FX // 2, LOAN)
    closed.settle(world, island, game.config)
    assert ledger.money(island, household(OWNERS)) - before[2] == LOAN // 5
    assert closed.CLOSED not in island.ext[KEY] and _unusable(island) == {}
    assert fxmoney.reconcile(world) == []


def test_record_waits_until_the_money_is_sold(game, warmed):  # noqa: F811
    """売れないターンは何もせず、書き残しを持ったまま待つ。"""
    world, island = _setup(game, warmed)
    f = _trader(game, island)
    _seize(game, world, island, f)
    _give_fx(world, island, facility_entity(f.id))
    _demolish(game, world, island, f)
    (record,) = copy.deepcopy(_record(island)).values()
    closed.settle(world, island, game.config)
    (after,) = _record(island).values()
    assert after == {**record, "turns": 1}
    assert closed.PAID not in island.stats


def test_nothing_is_written_down_without_foreign_money(game, warmed):  # noqa: F811
    """外貨のない施設（ほとんどの閉鎖）は前と同じで、島の記録に何も足さない。"""
    world, island = _setup(game, warmed)
    f = _trader(game, island)
    _seize(game, world, island, f)
    _demolish(game, world, island, f)
    assert closed.CLOSED not in island.ext[KEY]
    closed.settle(world, island, game.config)
    assert closed.CLOSED not in island.ext[KEY] and closed.PAID not in island.stats


def _company_trader(game, world, island):  # noqa: F811
    """企業に入っている民営の商社。(施設, 企業の番号)。"""
    f = _trader(game, island)
    number = companies.new_firm(island, OWNER_PRIVATE, world.turn)
    companies.join(island, f, number, game.config.get("stocks.par"))
    return f, number


def test_company_waits_for_its_money_before_it_is_wound_up(game, warmed):  # noqa: F811
    """持ち主が企業なら、貸し手の残りは会社への債権に替わっている（FM-65）ので、代金は会社に渡す。
    施設がなくなっても、受け取るまで会社を清算しない。"""
    world, island = _setup(game, warmed)
    f, number = _company_trader(game, world, island)
    entity, firm = facility_entity(f.id), companies.entity(number)
    bank = _seize(game, world, island, f)
    assert f.economy["foreclosed"]["owner"] == firm
    currency = _give_fx(world, island, entity)
    _demolish(game, world, island, f)
    assert _record(island)[entity]["owner"] == firm
    assert _record(island)[entity]["claims"][arrears.LOANS] == {}
    assert companies.record(island, number)[companies.DEFICIENCY] == {bank: LOAN}
    ctx = context(game, world, "firms_funds")
    closed.settle(world, island, game.config)
    FirmsFunds().run_island(island, ctx)
    assert companies.record(island, number) is not None
    _sell_fx(world, island, entity, currency, FX, WAGES + TAX + LOAN // 2)
    closed.settle(world, island, game.config)
    assert ledger.money(island, firm) == LOAN // 2
    # 受け取ったので、会社は貸し手に返せるだけ返して消える
    FirmsFunds().run_island(island, ctx)
    assert companies.record(island, number) is None and ledger.money(island, firm) == 0


def test_company_does_not_wait_forever(game, warmed):  # noqa: F811
    """板に firms.sale_turns 回出ても売れなければ、国庫が外貨のまま引き取り、会社を清算する。"""
    world, island = _setup(game, warmed)
    f, number = _company_trader(game, world, island)
    entity = facility_entity(f.id)
    _seize(game, world, island, f)
    f.economy["foreclosed"]["claims"] = {arrears.WAGES: {}, arrears.TAXES: 0, arrears.LOANS: {}}
    currency = _give_fx(world, island, entity)
    _demolish(game, world, island, f)
    ctx = context(game, world, "firms_funds")
    turns = game.config.get("firms.sale_turns")
    for _ in range(turns - 1):
        closed.settle(world, island, game.config)
    FirmsFunds().run_island(island, ctx)
    assert companies.record(island, number) is not None
    before = fxmoney.holding(island, ledger.GOV, currency)
    closed.settle(world, island, game.config)
    assert fxmoney.holding(island, ledger.GOV, currency) - before == FX
    assert not fxmoney.holdings(island).get(entity) and closed.CLOSED not in island.ext[KEY]
    FirmsFunds().run_island(island, ctx)
    assert companies.record(island, number) is None
    assert fxmoney.reconcile(world) == []


def test_company_gone_with_the_economy_leaves_it_to_the_treasury(game, warmed):  # noqa: F811
    """計画経済に移ると株主の層がなくなるので、会社は待たずに消え、後で売れた代金は国庫に入る。"""
    world, island = _setup(game, warmed)
    f, number = _company_trader(game, world, island)
    entity = facility_entity(f.id)
    _seize(game, world, island, f)
    f.economy["foreclosed"]["claims"] = {arrears.WAGES: {}, arrears.TAXES: 0, arrears.LOANS: {}}
    currency = _give_fx(world, island, entity)
    _demolish(game, world, island, f)
    politics.change_economy(island, {"economy": "planned"}, context(game, world, "execute_orders"))
    assert companies.record(island, number) is None
    assert OWNERS not in island.economy.households
    before = ledger.money(island, ledger.GOV)
    _sell_fx(world, island, entity, currency, FX, 700_000)
    closed.settle(world, island, game.config)
    assert ledger.money(island, ledger.GOV) - before == 700_000
    assert closed.CLOSED not in island.ext[KEY] and _unusable(island) == {}


def test_state_trader_switched_to_treasury_accounting(game, warmed):  # noqa: F811
    """国庫直轄に替えた国営の商社: 返しきれなかった貸し手に先に払い、余りは国庫に入る。未払い賃金は
    政府が引き継ぐ（前から）ので、代金からもう一度は払わない。"""
    world, island = _setup(game, warmed, "planned")
    f = _trader(game, island, OWNER_STATE)
    entity = facility_entity(f.id)
    (bank, *_) = banks.active_banks(island)
    banks.lend(island, bank, entity, LOAN, banks.CONSTRUCTION, 12, world.turn, 500)
    arrears.add_wages(island, entity, household(GENERAL), WAGES)
    _empty(island, f)
    currency = _give_fx(world, island, entity)
    taken_over = arrears.total(island, ledger.GOV)
    place = {"x": f.x, "y": f.y, "accounting": ACCOUNTING_TREASURY}
    set_accounting(island, place, context(game, world, "execute_orders"))
    record = _record(island)[entity]
    assert record["owner"] == ledger.GOV and arrears.WAGES not in record["claims"]
    assert arrears.total(island, ledger.GOV) - taken_over == WAGES
    lost = record["claims"][arrears.LOANS][bank]
    assert lost >= LOAN
    before = ledger.money(island, ledger.GOV)
    _sell_fx(world, island, entity, currency, FX, lost + 40_000)
    closed.settle(world, island, game.config)
    assert ledger.money(island, ledger.GOV) - before == 40_000
    assert closed.CLOSED not in island.ext[KEY] and _unusable(island) == {}


def test_foreign_money_left_with_the_central_bank_counts(game, warmed):  # noqa: F811
    """計画経済の国営の商社が中央銀行に預けた外貨（FX-83）も、戻ってきて売れるまで待つ。"""
    world, island = _setup(game, warmed, "planned")
    f = _trader(game, island, OWNER_STATE)
    entity = facility_entity(f.id)
    currency = _give_fx(world, island, ledger.CB)
    deposits = export_plan.state_of(island).setdefault(export_plan.DEPOSIT, {})
    deposits[entity] = {str(currency): FX}
    remove(island, f, context(game, world, "execute_orders"))
    assert _record(island)[entity]["owner"] == ledger.GOV
    closed.settle(world, island, game.config)
    assert entity in _record(island)
    export_plan.withdraw_deposits(world, island)  # 中央銀行から施設の名前に戻る
    assert fxmoney.holding(island, entity, currency) == FX
    closed.settle(world, island, game.config)
    assert entity in _record(island)
    _sell_fx(world, island, entity, currency, FX, 700_000)
    closed.settle(world, island, game.config)
    assert closed.CLOSED not in island.ext[KEY] and _unusable(island) == {}


def test_foreign_money_the_central_bank_cannot_return_in_time_goes_to_the_treasury(game, warmed):  # noqa: F811
    """中央銀行が融通で貸し出していて、期限までに戻せない預かりは、名義を国庫に替えて書き残しを消す。
    後で中央銀行に戻った分は国庫に入る。"""
    world, island = _setup(game, warmed, "planned")
    f = _trader(game, island, OWNER_STATE)
    entity = facility_entity(f.id)
    currency = next(i for i in world.islands if i != island.id)
    lent = fxmoney.holding(island, ledger.CB, currency)
    if lent:  # 中央銀行の手元には、その通貨がない（全部を貸し出している）
        back = (currency, ledger.CB)
        fxmoney.transfer(world, currency, (island.id, ledger.CB), back, lent, "trade")
    deposits = export_plan.state_of(island).setdefault(export_plan.DEPOSIT, {})
    deposits[entity] = {str(currency): FX}
    deposits[ledger.GOV] = {str(currency): 1}  # 国庫直轄の商社が前から預けている分には足す
    remove(island, f, context(game, world, "execute_orders"))
    for _ in range(game.config.get("firms.sale_turns") - 1):
        export_plan.withdraw_deposits(world, island)
        closed.settle(world, island, game.config)
    assert entity in _record(island) and export_plan.has_deposit(island, entity)
    closed.settle(world, island, game.config)
    assert closed.CLOSED not in island.ext[KEY]
    assert export_plan.depositors(island) == {ledger.GOV: {str(currency): FX + 1}}
    _give_fx(world, island, ledger.CB, FX + 1)
    before = fxmoney.holding(island, ledger.GOV, currency)
    export_plan.withdraw_deposits(world, island)
    assert fxmoney.holding(island, ledger.GOV, currency) - before == FX + 1
    assert export_plan.depositors(island) == {} and fxmoney.reconcile(world) == []


def test_trader_sold_as_a_going_concern_keeps_its_foreign_money(game, warmed):  # noqa: F811
    """居抜きで売れた商社は動き続けるので、書き残さない（外貨は前から、施設と一緒に渡る）。"""
    world, island = _setup(game, warmed)
    f = _trader(game, island)
    entity = facility_entity(f.id)
    _seize(game, world, island, f)
    currency = _give_fx(world, island, entity)
    failures.close_foreclosure(island, f, ledger.money(island, entity), "foreclosure_sale")
    assert closed.CLOSED not in island.ext[KEY]
    _empty(island, f)
    _sell_fx(world, island, entity, currency, FX, 700_000)
    closed.settle(world, island, game.config)
    assert ledger.money(island, entity) == 700_000


# --- 前の版で残っていたお金と、口座を使う施設 -----------------------------------------------


@pytest.mark.parametrize("economy", ("market", "planned"))
def test_money_already_left_behind_stays_and_does_not_grow(game, warmed, economy):  # noqa: F811
    """前の版で使えない口座に残っていたお金は、国庫にも持ち主にも渡さず、利子も付けない（本人の選び「戻さず、
    漏れだけ止める」）。なくなった施設の名前でも、国庫直轄の施設の名前でも同じ。"""
    world, island = _setup(game, warmed, economy)
    names = [facility_entity(max(f.id for f in island.facilities) + 1000)]
    names += [facility_entity(f.id) for f in island.facilities if not closed.has_account(f)][:2]
    assert len(names) == 3
    for name in names:
        ledger.pay(island, ledger.CB, name, OLD, "trade")
    (bank,) = ledger.deposits_by_bank(island, names[0])
    assert ledger.interest(OLD, banks.deposit_rate_of(island, bank)) > 0
    for _ in range(3):
        game.engine.run_turn(world)
        assert _unusable(island) == dict.fromkeys(names, OLD)
        paid = {ledger.parse(e.debit)[0] for e in island.journal if e.kind == "interest_deposit"}
        assert household(GENERAL) in paid and not paid & set(names)
        assert closed.PAID not in island.stats


def test_foreign_money_without_a_record_goes_to_the_treasury_unsold(game, warmed):  # noqa: F811
    """前の版で閉じた施設の外貨には、渡す先の書き残しがない。為替で売ると代金が使えない口座に入るので、売る
    前に国庫が外貨のまま引き取る。同じ名前に残っていた預金は動かさない。中央銀行に預けた分も同じ。"""
    world, island = _setup(game, warmed, "planned")
    gone = facility_entity(max(f.id for f in island.facilities) + 1000)
    ledger.pay(island, ledger.CB, gone, OLD, "trade")
    currency = _give_fx(world, island, gone)
    deposits = export_plan.state_of(island).setdefault(export_plan.DEPOSIT, {})
    deposits[gone] = {str(currency): FX}
    before = fxmoney.holding(island, ledger.GOV, currency)
    closed.take_unrecorded(world, island)
    assert fxmoney.holding(island, ledger.GOV, currency) - before == FX
    assert not fxmoney.holdings(island).get(gone)
    assert export_plan.depositors(island) == {ledger.GOV: {str(currency): FX}}
    assert _unusable(island) == {gone: OLD} and fxmoney.reconcile(world) == []


def test_foreign_money_without_a_record_is_never_sold_in_a_turn(game, warmed):  # noqa: F811
    """ターンを回しても、書き残しのない外貨の代金は、使えない口座に入らない。"""
    world, island = _setup(game, warmed)
    gone = facility_entity(max(f.id for f in island.facilities) + 1000)
    ledger.pay(island, ledger.CB, gone, OLD, "trade")
    _give_fx(world, island, gone)
    game.engine.run_turn(world)
    assert not fxmoney.holdings(island).get(gone) and _unusable(island) == {gone: OLD}
    assert fxmoney.reconcile(world) == []


def test_facilities_with_their_own_account_are_left_alone(game, warmed):  # noqa: F811
    """動いている独立採算の施設・壊れて直している施設・民営の工事は、口座を使う施設に数える（利子が付き、
    外貨も引き取らない）。"""
    world, island = _setup(game, warmed)
    f = _working(game, world, island)
    f.built = False  # 戦場や暴動で壊れて、直している
    kept = {
        name: money
        for g in island.facilities
        if (money := ledger.money(island, name := facility_entity(g.id))) > 0
    }
    sites = [g for g in island.facilities if g.ext.get("private_entry") and not g.built]
    assert facility_entity(f.id) in kept
    assert any(facility_entity(g.id) in kept for g in sites)
    assert closed.without_account(island, kept) == []
    currency = _give_fx(world, island, facility_entity(f.id))
    closed.take_unrecorded(world, island)
    closed.settle(world, island, game.config)
    assert fxmoney.holding(island, facility_entity(f.id), currency) == FX
    assert {name: ledger.money(island, name) for name in kept} == kept
    assert closed.PAID not in island.stats


@pytest.mark.parametrize("way", ("demolish", "treasury", "planned"))
def test_a_damaged_facility_pays_out_what_it_holds(game, warmed, way):  # noqa: F811
    """暴動や戦場で壊れて直している間の施設も、取り壊し・国庫直轄への切り替え・計画経済への移り変わりで
    口座を閉じるとき、借入を返し、余りを持ち主に渡す（前は何もせず、預金が使えない口座に残った）。"""
    world, island = _setup(game, warmed)
    f = _working(game, world, island)
    entity = facility_entity(f.id)
    ctx = context(game, world, "execute_orders")
    if way == "treasury":
        companies.leave(island, f)
        f.owner = OWNER_STATE
    politics.damage(island, ctx, f)
    assert not f.built and closed.has_account(f)
    (bank, *_) = banks.active_banks(island)
    banks.lend(island, bank, entity, LOAN, banks.CONSTRUCTION, 12, world.turn, 500)
    ledger.pay(island, ledger.CB, entity, OLD, "trade")
    held, owed = ledger.money(island, entity), banks.debt_of(island, entity)
    owner = owner_entity(f)
    before = ledger.money(island, owner)
    if way == "demolish":
        value = arrears.stock_value(f.stock, island.economy.prices)
        assert value > 0  # 在庫も、請求と持ち主に渡す分に入る
        remove(island, f, ctx)
        assert ledger.money(island, owner) - before == held + value - owed
    elif way == "treasury":
        place = {"x": f.x, "y": f.y, "accounting": ACCOUNTING_TREASURY}
        set_accounting(island, place, ctx)
        assert ledger.money(island, owner) - before == held - owed
    else:
        politics.change_economy(island, {"economy": "planned"}, ctx)
        assert f not in island.facilities
    assert banks.loans_by_borrower(island, entity) == [] and _unusable(island) == {}


def test_materials_at_a_state_site_are_not_bought_from_itself(game, warmed):  # noqa: F811
    """国が建てている途中の現場の資材は国の物なので、取りやめても国庫から代金を払わない。"""
    world, island = _setup(game, warmed, "planned")
    f = next(f for f in island.facilities if f.kind == "farm" and f.built)
    f.built = False  # 建てている途中（直している印はない）
    f.accounting = ACCOUNTING_SELF
    _empty(island, f)
    f.stock.setdefault("steel", []).append([world.turn, 1_000_000])
    before = ledger.money(island, ledger.GOV)
    sell_leftover_stock(island, f)
    assert ledger.money(island, ledger.GOV) == before and _unusable(island) == {}


def test_facility_that_has_an_account_again_keeps_what_was_left(game, warmed):  # noqa: F811
    """国庫直轄に替えた後、売れる前に独立採算へ戻した商社は、売り代金を自分の口座で使う。"""
    world, island = _setup(game, warmed, "planned")
    f = _trader(game, island, OWNER_STATE)
    entity = facility_entity(f.id)
    _give_fx(world, island, entity)
    close_accounts(island, f)
    assert entity in _record(island) and f.accounting == ACCOUNTING_SELF
    ledger.pay(island, ledger.CB, entity, 10_000, "trade")
    closed.settle(world, island, game.config)
    assert ledger.money(island, entity) == 10_000 and closed.CLOSED not in island.ext[KEY]


def test_planned_country_puts_no_capital_into_an_unusable_account(game, warmed):  # noqa: F811
    """計画経済の国のサービス業は国庫直轄（賃金は国庫から払う）なので、初めの賃金の分を出資しない。
    前は、どの計画経済の国でも、その分のお金が使えない口座に入ったままになった。"""
    _, island = _setup(game, warmed, "planned")
    (f,) = [f for f in island.facilities if f.kind == "services"]
    entity = facility_entity(f.id)
    assert f.accounting == ACCOUNTING_TREASURY and f.workers > 0
    assert _unusable(island) == {}
    before = ledger.money(island, ledger.GOV)
    services._fund_first_payroll(island, f, 100)
    assert ledger.money(island, ledger.GOV) == before and ledger.money(island, entity) == 0
    f.accounting = ACCOUNTING_SELF  # 独立採算なら前と同じく出資する
    services._fund_first_payroll(island, f, 1)
    assert ledger.money(island, entity) == f.economy[services.SEATS] > 0


# --- ターンを回す -----------------------------------------------------------------------


@pytest.mark.parametrize("economy", ("market", "planned"))
def test_turns_leave_no_money_behind(game, warmed, economy):  # noqa: F811
    """倒産した民営の商社の取り壊しでも、計画経済の国営の商社の取り壊しでも、外貨が売れるたびに代金が
    片づき、売りきれたら書き残しも消える（ターンの中の、島の帳簿と島をまたぐお金の確かめも通る）。"""
    world, island = _setup(game, warmed, economy)
    f = _trader(game, island, OWNER_PRIVATE if economy == "market" else OWNER_STATE)
    entity = facility_entity(f.id)
    if economy == "market":
        _seize(game, world, island, f)
        currency = _give_fx(world, island, entity)
        _demolish(game, world, island, f)
    else:
        currency = _give_fx(world, island, entity)
        remove(island, f, context(game, world, "execute_orders"))
    assert fxmoney.holding(island, entity, currency) == FX and entity in _record(island)
    paid = []
    while closed.CLOSED in island.ext[KEY] and len(paid) < game.config.get("firms.sale_turns"):
        game.engine.run_turn(world)
        paid.append(island.stats.get(closed.PAID, 0))
        assert all(_unusable(i) == {} for i in world.islands.values())
    assert paid[0] > FX // 2 and not fxmoney.holdings(island).get(entity)  # 端数は国庫へ
    assert closed.CLOSED not in island.ext[KEY] and fxmoney.reconcile(world) == []


@pytest.mark.parametrize("split", (False, True), ids=("off", "on"))
def test_a_treasury_run_trader_gathers_no_money(game, warmed, monkeypatch, split):  # noqa: F811
    """国庫直轄の商社の名前に前の版で残っていたお金は、国庫直轄の商社の外貨を分けて持つ形（FX-115、
    fx.split_treasury_trade）が入でも切でも、国庫に移さず、商いを続けても増えない。同じ名前に残っていた
    外貨は、国庫が外貨のまま引き取る。"""
    monkeypatch.setitem(game.config.raw["fx"], "split_treasury_trade", split)
    world, island = _setup(game, warmed, "planned")
    f = _trader(game, island, OWNER_STATE)
    _empty(island, f)
    f.accounting = ACCOUNTING_TREASURY  # 前の版から国庫直轄で、渡す先の書き残しはない
    entity = facility_entity(f.id)
    ledger.pay(island, ledger.CB, entity, OLD, "trade")
    _give_fx(world, island, entity)
    for _ in range(4):
        game.engine.run_turn(world)
        assert _unusable(island) == {entity: OLD}
        assert not fxmoney.holdings(island).get(entity)
    assert (fxmoney.SPLIT in island.ext[KEY]) is split
    assert closed.CLOSED not in island.ext[KEY] and fxmoney.reconcile(world) == []


@pytest.mark.parametrize("owed", (0, LOAN))
@pytest.mark.parametrize("split", (False, True), ids=("off", "on"))
def test_a_trader_moved_to_the_treasury_leaves_nothing(game, warmed, monkeypatch, split, owed):  # noqa: F811
    """会計を国庫直轄に替えた商社の外貨も、FX-115 が入でも切でも、使えない口座に何も残さない。払い
    きれなかった借入があれば、売れた代金を先に貸し手へ払う。なければ、入のときは売らずに国庫の貿易の
    分に入る。"""
    monkeypatch.setitem(game.config.raw["fx"], "split_treasury_trade", split)
    world, island = _setup(game, warmed, "planned")
    f = _trader(game, island, OWNER_STATE)
    entity = facility_entity(f.id)
    _give_fx(world, island, entity)
    place = {"x": f.x, "y": f.y, "accounting": ACCOUNTING_TREASURY}
    set_accounting(island, place, context(game, world, "execute_orders"))
    (bank, *_) = banks.active_banks(island)
    _record(island)[entity]["claims"] = {arrears.LOANS: {bank: owed}} if owed else {}
    paid = []
    while closed.CLOSED in island.ext[KEY] and len(paid) < game.config.get("firms.sale_turns"):
        game.engine.run_turn(world)
        paid.append(island.stats.get(closed.PAID, 0))
        assert all(_unusable(i) == {} for i in world.islands.values())
    assert closed.CLOSED not in island.ext[KEY] and not fxmoney.holdings(island).get(entity)
    assert (sum(paid) > FX // 2) is bool(owed or not split) and fxmoney.reconcile(world) == []
