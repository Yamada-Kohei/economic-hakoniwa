"""バランス調整の回5（国庫と国債）の試験。"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core import ledger
from hakoniwa_core.economy import Payer, funds
from tests.core.test_finance import books_ok, context, island_of, open_books
from tests.core.test_finance import game as game  # noqa: F401  （試験の部品を使い回す）
from tests.core.test_finance import warmed as warmed  # noqa: F401

# --- 国庫の払う順番 -----------------------------------------------------------------------


def _treasury(island, amount):
    """国庫を amount にする（差は資産を持つ層とやり取りする）。市中銀行の政府の預金は先に国庫に
    戻す（W-186 回4 で、海外の商人の買いで国庫に余りが出て、預けていた島があった）。"""
    funds.recall(island, sum(funds.deposited(island).values()))
    gap = amount - ledger.money(island, ledger.GOV)
    if gap > 0:  # 資産を持つ層で足りなければ、残りは一般の層から（道筋で層の預金は変わる）
        own = min(gap, max(0, ledger.money(island, "hh:owners")))
        ledger.pay(island, "hh:owners", ledger.GOV, own, "capital_injection")
        ledger.pay(island, "hh:general", ledger.GOV, gap - own, "capital_injection")
    elif gap < 0:
        ledger.pay(island, ledger.GOV, "hh:owners", -gap, "equity_return")


def test_payroll_group_is_cut_in_proportion_and_old_arrears_wait(game, warmed):
    """国庫が足りないとき、今月の人件費と運営費の組は見積もりに同じ割合を掛けて取り置き、1つの項目
    （国営の農場など）だけが押し出されない。昔の未払い賃金は今月の分と失業手当の後に回る。"""
    island = copy.deepcopy(island_of(warmed, "market"))
    order = game.config.get("fiscal.payment_order")
    estimates = {
        "bonds": 100,
        "arrears": 5_000,
        "civil_servants": 1_000,
        "state_facilities": 3_000,
        "education": 0,
        "security": 0,
        "unemployment": 500,
        "construction": 800,
    }
    _treasury(island, 100 + 2_000)
    funds.open_treasury(island, estimates, order, {})
    reserved = funds.fiscal_state(island)["reserved"]
    assert reserved["bonds"] == 100
    assert reserved["civil_servants"] == 500
    assert reserved["state_facilities"] == 1_500  # 公務員と同じ半分
    assert reserved["unemployment"] == reserved["arrears"] == reserved["construction"] == 0
    # 足りれば今月の分と失業手当の後に、残りで昔の未払いを返す
    _treasury(island, 100 + 4_000 + 500 + 1_000)
    funds.open_treasury(island, estimates, order, {})
    reserved = funds.fiscal_state(island)["reserved"]
    assert reserved["state_facilities"] == 3_000
    assert reserved["unemployment"] == 500
    assert reserved["arrears"] == 1_000
    assert reserved["construction"] == 0


def test_rescue_keeps_the_whole_payroll_group(game, warmed):
    """銀行の救済に出せる額は、fiscal.rescue_after の入った組の全部の項目を国庫に残す。"""
    from hakoniwa_core.modules import failures

    world = copy.deepcopy(warmed)
    island = island_of(world, "market")
    ctx = context(game, world)
    funds.open_treasury(island, {}, game.config.get("fiscal.payment_order"), {})
    _treasury(island, 10**12)
    used = funds.fiscal_state(island)["used"]
    base = failures.rescue_room(island, ctx)
    used["state_facilities"] = 70_000  # rescue_after（公務員）と同じ組
    with_group = failures.rescue_room(island, ctx)
    used["construction"] = 90_000  # 組の後ろ
    assert failures.rescue_room(island, ctx) == with_group
    assert base - with_group >= 70_000


# --- 国債の利回りと銀行の入札 ---------------------------------------------------------------


def test_yield_counts_only_interest_paid_outside_the_central_bank(game, warmed):
    """返す力の比は、中央銀行以外の持ち手に払う利子だけを数える（中央銀行の持ち分は市場の外）。
    中央銀行が銀行から国債を買い取ると、比と市場の利回りが下がる。"""
    from hakoniwa_core.economy import banks, debt
    from hakoniwa_core.modules.bonds import bond_yield

    world = copy.deepcopy(warmed)
    island = island_of(world, "market")
    ctx = context(game, world)
    island.economy.finance[debt.REVENUE] = [10**7] * 12  # 年の収入 1.2億
    before = debt.burden(island)
    assert before == debt.market_interest(island) * 12 / (12 * 10**7)
    # 銀行の持つ国債を全部、中央銀行に移す（額面のまま）
    for bank in banks.bank_list(island):
        for number, face in debt.holdings_of(island, bank).items():
            item = ledger.bond_item(number)
            ledger.cancel(island, bank, item, ledger.GOV, face, "bond_trade")
            ledger.create(island, ledger.CB, item, ledger.GOV, face, "bond_trade")
    after = debt.burden(island)
    assert after < before
    # 市場の利回りは、比が閾値を超えた分だけ上がる
    island.scratch.pop("bond_burden", None)
    low = bond_yield(island, 12, ctx)
    island.economy.finance[debt.REVENUE] = [10**3] * 12
    island.scratch.pop("bond_burden", None)
    assert debt.burden(island) > game.config.get("bonds.burden_threshold") or after == 0
    assert bond_yield(island, 12, ctx) >= low


def test_bank_bids_all_spare_reserves_at_rising_yields(game, warmed):
    """銀行は手元に残す分を除いた準備預金を全部入札に回し、買うほど高い利回りを求める（偏りの上乗せ）。
    計画経済の国営銀行は上乗せしない。"""
    from hakoniwa_core.economy import banks
    from hakoniwa_core.modules.bonds import Bonds, auction_budget, concentration

    world = copy.deepcopy(warmed)
    island = island_of(world, "market")
    ctx = context(game, world)
    filled, rate = Bonds._auction(island, ctx, 10**15, 500)
    total = sum(filled.values())
    spare = sum(auction_budget(island, ctx, b) for b in banks.active_banks(island))
    assert spare > 0
    assert total <= spare
    assert total >= spare - len(banks.active_banks(island)) * game.config.get(
        "banking.auction_steps"
    )
    # 前のターンに中央銀行から借りて今ターン返した分は、手元に残す（満期のお金で買い直さない）
    bank = banks.active_banks(island)[0]
    before = auction_budget(island, ctx, bank)
    island.scratch.setdefault(banks.OVERNIGHT, {})[bank] = before // 2
    assert auction_budget(island, ctx, bank) == before - before // 2
    island.scratch.pop(banks.OVERNIGHT)
    free, premium = concentration(ctx, island)
    assert premium > 0
    assert rate > 500  # 全部売れるまで買うと、偏りの上乗せが付く
    planned = island_of(world, "planned")
    assert concentration(ctx, planned) == (1.0, 0.0)


# --- 標準の計画 -----------------------------------------------------------------------------


def test_plan_raises_taxes_when_the_state_cannot_pay_wages(game, warmed):
    """国が賃金を払いきれていなければ、見直しのターンに所得税と消費税を上げる。ゆとりがあり比が低ければ
    建国の税率まで戻す。"""
    from hakoniwa_core import autoplan
    from hakoniwa_core.economy import arrears

    island = copy.deepcopy(island_of(warmed, "market"))
    # 建国の税率から見る（暖めた世界で財政再建が税を上げていることがある。2026-12-03 #717 の後）
    island.policy.income_tax = 1000
    island.policy.consumption_tax = 500
    turn = autoplan.BUDGET_TURNS * 10 + autoplan.TAX_TURN
    arrears.add_wages(island, ledger.GOV, "hh:general", 1_000)
    kind, payload = autoplan._tax_order(island, game.config, turn)
    assert kind == "set_taxes"
    assert payload["income_tax"] == 10 + autoplan.TAX_STEP
    assert payload["consumption_tax"] == 5 + autoplan.TAX_STEP
    assert autoplan._tax_order(island, game.config, turn + 1) is None  # 見直しのターンだけ
    # 払い終えて、国庫にゆとりがあり比が低ければ戻す
    ledger.cancel(
        island, "hh:general", arrears.WAGE_ARREARS, ledger.GOV, 1_000, "wage_arrears_paid"
    )
    island.policy.income_tax = 1400
    island.stats["bonds.burden"] = 0.0
    island.stats["treasury"] = 10**15
    island.stats["unemployment"] = 0.0
    island.economy.finance.pop("market_debt_revenue_history", None)  # 借金の重さは増えていない
    kind, payload = autoplan._tax_order(island, game.config, turn)
    assert payload["income_tax"] == 14 - autoplan.TAX_STEP
    assert "consumption_tax" not in payload  # 建国の税率より下げない


def test_plan_turns_state_farms_to_grain_and_opens_the_warehouse_in_a_famine(game, warmed):
    """食べ物が足りない月、標準の計画は国営の農場を穀物に替え、国の倉庫の食べ物を出す。"""
    from hakoniwa_core import autoplan, stock

    island = copy.deepcopy(island_of(warmed, "planned"))
    farm = next(f for f in island.facilities if f.kind == "farm" and f.built)
    farm.recipe = "cotton"
    stock.add(island.warehouse, "fish", 5_000, 49, game.defs.goods)
    island.stats["food.ratio"] = 0.8
    island.stats["food.need"] = 100.0
    orders = autoplan._food_orders(island, game.defs, game.config, 50)
    kinds = [(k, p.get("side"), p.get("good"), p.get("recipe")) for k, p in orders]
    assert ("change_recipe", None, None, "default") in kinds
    assert ("warehouse_trade", "sell", "fish", None) in kinds
    # 輸入の道がない（圏に穀物の売りがない）島は、島の中の売りを買い上げない（W-285）
    assert not any(k == "warehouse_trade" and p["side"] == "buy" for k, p in orders)


def test_famine_grain_buy_is_placed_at_the_import_price(game, warmed, monkeypatch):
    """飢饉の月の穀物の買い入れは、圏の市場から輸入が引き合う値段を指値にする（W-285。前は今の値段の
    1.5 倍で島の中の売りを買い上げ、穀物を増やさずに値段だけをつり上げていた）。"""
    from hakoniwa_core import autoplan
    from hakoniwa_core.trade import traders

    island = copy.deepcopy(island_of(warmed, "planned"))
    island.stats["food.ratio"] = 0.8
    island.stats["food.need"] = 100.0
    floor = island.economy.prices["grain"] * 6 // 5
    seen = traders.Prospect("grain")
    seen.import_floor = floor
    monkeypatch.setattr(traders, "prospects", lambda *a, **k: {"grain": seen})
    orders = autoplan._food_orders(island, game.defs, game.config, 50)
    buy = next(p for k, p in orders if k == "warehouse_trade" and p["side"] == "buy")
    assert buy["good"] == "grain"
    assert buy["limit"] == floor + -(-floor // 1000)  # 丸めの分だけ上
    assert buy["quantity"] == 20.0  # 足りない2割


# --- 政府の預金 ---------------------------------------------------------------------------


def test_treasury_surplus_is_deposited_at_banks_and_drawn_back(game, warmed):
    """国庫の余りは市中銀行に政府の預金として預け（準備預金が増える）、要るときに引き出す。政府の
    預金は国のお金に数え、銀行の預金（準備の最低限・預金者・お金の量）と銀行の純資産は変えない。"""
    from hakoniwa_core.economy import banks
    from hakoniwa_core.modules.bonds import auction_budget

    world = copy.deepcopy(warmed)
    island = island_of(world, "market")
    _treasury(island, 10_000_000)
    bank = banks.active_banks(island)[0]
    reserves = banks.reserves_of(island, bank)
    deposits = banks.deposits_of(island, bank)
    worth = banks.net_worth(island, game.config, bank, world.turn)
    money = ledger.aggregates(island.accounts)
    ctx = context(game, world)
    budget = auction_budget(island, ctx, bank)
    assert funds.deposit_surplus(island, 4_000_000, {bank: 1}) == 6_000_000
    assert auction_budget(island, ctx, bank) == budget  # 預かった分は国債に替えずに持つ
    assert ledger.money(island, ledger.GOV) == 4_000_000
    assert banks.reserves_of(island, bank) == reserves + 6_000_000
    assert funds.government_money(island) == funds.spendable(island) == 10_000_000
    assert banks.deposits_of(island, bank) == deposits
    assert ledger.GOV not in banks.depositors_of(island, bank)
    assert banks.net_worth(island, game.config, bank, world.turn) == worth
    assert ledger.aggregates(island.accounts) == money
    # 国庫で足りない分は、払うときに政府の預金から戻す
    funds.open_treasury(island, {}, game.config.get("fiscal.payment_order"), {})
    funds.pay(island, Payer(ledger.GOV), "hh:general", 5_000_000, "grant")
    assert funds.government_money(island) == 5_000_000
    assert funds.deposited(island)[bank] == 5_000_000
    # 国庫が残す額に足りなければ、預け入れのかわりに引き出す
    assert funds.deposit_surplus(island, 5_000_000, {bank: 1}) == -5_000_000
    assert ledger.money(island, ledger.GOV) == 5_000_000


def test_treasury_keeps_its_promises_when_the_bank_runs_short_of_reserves(game, warmed):
    """国が払うと決めて取り置いたお金は、その後に銀行の準備預金が減っても、預けた分から引き出して
    払う。銀行は、預金者へ払うときと同じく、中央銀行の段で借りて埋める。新しく使える額は増えない。"""
    from hakoniwa_core.economy import banks
    from hakoniwa_core.modules.central_bank import CentralBank

    world = copy.deepcopy(warmed)
    island = island_of(world, "market")
    bank = banks.active_banks(island)[0]
    _treasury(island, 10_000_000)
    assert funds.deposit_surplus(island, 4_000_000, {bank: 1}) == 6_000_000
    funds.open_treasury(island, {}, game.config.get("fiscal.payment_order"), {})
    payer = Payer(ledger.GOV)
    open_books(island)
    funds.commit(island, payer, 7_000_000)
    ledger.pay(island, bank, ledger.CB, banks.reserves_of(island, bank) - 1_000_000, "cb_loan")
    assert funds.spendable(island) == 5_000_000 and funds.available(island, payer) == 0

    funds.pay(island, payer, ledger.CB, 7_000_000, "bond_interest", committed=True)
    assert ledger.money(island, ledger.GOV) == 0 and funds.deposited(island)[bank] == 3_000_000
    assert banks.reserves_of(island, bank) == -2_000_000
    assert funds.available(island, payer) == 0  # 準備を超えて引き出すのは、決めた払いだけ
    assert funds.recall(island, 1_000_000) == 0

    borrowed = banks.cb_borrowed(island, bank)
    CentralBank().run_island(island, context(game, world))
    assert banks.cb_borrowed(island, bank) - borrowed >= 2_000_000
    assert banks.excess_reserves(island, game.config, bank) == 0
    f = banks.facility_of(island, bank)
    assert "liquidity_failure" not in f.economy  # 担保があれば、引き出しで破綻しない
    books_ok(game, island)


def test_recall_returns_nothing_when_the_treasury_is_enough(game, warmed):
    """国庫だけで足りる額（0 以下）なら、政府の預金は引き出さず、0 を返す。"""
    from hakoniwa_core.economy import banks

    island = copy.deepcopy(island_of(warmed, "market"))
    _treasury(island, 10_000_000)
    funds.deposit_surplus(island, 4_000_000, {banks.active_banks(island)[0]: 1})
    for amount in (0, -1_000):
        assert funds.recall(island, amount) == funds.recall(island, amount, owed=True) == 0
    assert ledger.money(island, ledger.GOV) == 4_000_000


def test_state_seller_pays_its_freight_from_the_deposits(game, warmed):
    """計画経済の国が、卸より安く据え置いた財を家計に売り、受け取った代金が売り手の運賃に足りない
    ときは、政府の預金から戻して払う。"""
    from hakoniwa_core import stock
    from hakoniwa_core.economy import WAREHOUSE, banks, facility_entity
    from hakoniwa_core.economy.freight import Routes
    from hakoniwa_core.market import auction
    from hakoniwa_core.modules.market import HOUSEHOLD, STORE, Book, Market, Party
    from hakoniwa_core.units import money_of

    world = copy.deepcopy(warmed)
    island = island_of(world, "planned")
    ctx = context(game, world)
    kind = game.config.get("freight.facility")
    carrier = facility_entity(next(f.id for f in island.facilities if f.kind == kind))
    _treasury(island, 10_000_000)
    funds.deposit_surplus(island, 0, {banks.active_banks(island)[0]: 1})
    stock.add(island.warehouse, "grain", 10_000, ctx.turn, game.defs.goods)
    # 小売は卸の 1 割、売り手の運賃は 2 割
    buyer = Party(HOUSEHOLD, "hh:general", Payer("hh:general"), tax=-9000, layer="general")
    seller = Party(STORE, ledger.GOV, Payer(ledger.GOV, WAREHOUSE), freight=2000)
    order = auction.Order(10_000, 1000)
    book = Book([(order, buyer)], [(order, seller)])
    result = auction.clear([order], [order], 1000)
    amount = money_of(result.price, result.volume)
    buyer.reserved = amount // 10
    funds.commit(island, buyer.payer, buyer.reserved)
    before = ledger.money(island, carrier)
    routes = Routes(island, game.defs)
    Market()._settle(island, ctx, "grain", book, result, (carrier, None), {}, routes)
    assert ledger.money(island, carrier) - before == amount // 5 > 0
    assert ledger.money(island, ledger.GOV) == 0
    assert sum(funds.deposited(island).values()) == 10_000_000 - amount // 10


def test_government_invest_recalls_deposits_when_treasury_is_empty(game, warmed):
    """国庫が 0 でも政府の預金があれば、国の出資（資本注入）は預金を取り崩して払え、国庫は
    マイナスにならず帳簿が通る（島23 の国庫マイナス: 参入の段で国営の商社を開く出資が、
    取り崩しを挟まず国庫から払われていた）。"""
    from hakoniwa_core.economy import banks, facility_entity
    from hakoniwa_core.economy.start import invest

    world = copy.deepcopy(warmed)
    island = island_of(world, "market")
    bank = banks.active_banks(island)[0]
    _treasury(island, 10_000_000)
    assert funds.deposit_surplus(island, 0, {bank: 1}) == 10_000_000
    assert ledger.money(island, ledger.GOV) == 0
    assert funds.deposited(island)[bank] == 10_000_000
    target = facility_entity(island.facilities[0].id)
    before = ledger.money(island, target)
    open_books(island)
    invest(island, ledger.GOV, target, 4_000_000)
    assert ledger.money(island, target) == before + 4_000_000
    assert ledger.money(island, ledger.GOV) == 0  # 預金から戻して払うので、国庫はマイナスにならない
    assert funds.deposited(island)[bank] == 6_000_000
    assert funds.government_money(island) == 6_000_000
    books_ok(game, island)


# --- 中央銀行の独立（回5 のカード「両方」） ---------------------------------------------------


def test_planned_economy_cannot_make_its_central_bank_independent(game, warmed):
    """計画経済の国立銀行は政府の一部なので、独立させる命令は通らない。独立したまま計画経済に
    移った国（前の版の世界も）は、中央銀行の段で政府の一部に戻る。"""
    from hakoniwa_core.modules.central_bank import check_independence, end_for_planned
    from hakoniwa_core.registry import OrderFailed

    world = copy.deepcopy(warmed)
    planned = island_of(world, "planned")
    with pytest.raises(OrderFailed) as failed:
        check_independence(planned, {"independent": True}, game.defs)
    assert failed.value.reason == "reason_cb_independence_planned"
    check_independence(island_of(world, "market"), {"independent": True}, game.defs)
    # 前の版の世界で独立している計画経済の国は、更新の段で戻る（売れ残りの扱いも独立の前に）
    from hakoniwa_core.modules.upgrade import Upgrade

    planned.policy.cb_independent = True
    planned.policy.bond_unsold = "cut"
    planned.economy.finance["unsold_before"] = "underwrite"
    planned.economy.finance.pop("cb_switched", None)
    Upgrade().run_island(planned, context(game, world, "upgrade"))
    assert not planned.policy.cb_independent
    assert planned.policy.bond_unsold == "underwrite"
    kinds = [e.kind for e in planned.log]
    assert "cb_dependent_planned" in kinds and "cb_dependent" not in kinds  # 知らせは1度
    assert "cb_switched" not in planned.economy.finance  # 戻せないターン数を数え始めない
    end_for_planned(planned, context(game, world))  # 2度目は何もしない
    assert kinds == [e.kind for e in planned.log]


def test_independent_central_bank_buys_from_short_banks_and_sells_back(game, warmed):
    """独立した中央銀行は、準備預金の足りない銀行が売りに出した国債を市場の値段で買い（買いオペ）、
    足りない銀行がなければ持っている国債を、持ち高の少ない銀行へ市場の利回りで売り戻す（売りオペ）。
    国が出す国債を直接買うことはしない。"""
    from hakoniwa_core.economy import banks, debt
    from hakoniwa_core.modules.bonds import Bonds

    world = copy.deepcopy(warmed)
    island = island_of(world, "market")
    island.policy.cb_independent = True
    ctx = context(game, world)
    bank = banks.active_banks(island)[0]
    held = sum(debt.holdings_of(island, bank).values())
    assert held > 0
    cb_before = sum(debt.holdings_of(island, ledger.CB).values())
    # 準備預金を最低限より大きく下げる（預金の流出の代わり。持ち高の多くを売らせる）
    short = banks.excess_reserves(island, game.config, bank) + held * 2 // 3
    ledger.pay(island, bank, ledger.GOV, short, "tax_income")
    lacking = banks.excess_reserves(island, game.config, bank)
    assert lacking < 0
    terms = game.config.get("bonds.bucket_terms")
    owned = debt.holdings_of(island, bank)
    cheapest = min(
        debt.bond_price(island, b, ctx.turn, terms) for b in island.bonds if b.id in owned
    )
    yields = list(island.economy.finance["yields"])
    Bonds()._secondary(island, ctx)
    bought = sum(debt.holdings_of(island, ledger.CB).values()) - cb_before
    assert bought > 0
    # 買うだけでは利回りを動かさない（指値なしどうしで値幅の端に飛ばない）
    assert island.economy.finance["yields"] == yields
    assert sum(debt.holdings_of(island, bank).values()) == held - bought
    assert island.log[-1].kind == "cb_open_market_bought"
    # 売った代金で戻った。戻らないのは額面より安く売った分だけ（利回りが利率より高いと額面を割る。
    # 標準の計画の建てる順が変わり、40 ターン目の利回りが上がって値引きが 1% を超えた。W-274）
    recovered = banks.excess_reserves(island, game.config, bank) - lacking
    assert recovered >= bought * cheapest * 0.99
    # 足りない銀行がなければ、持ち高の減った銀行が余りのお金で買う分を売り戻す
    ledger.pay(island, ledger.CB, bank, held, "cb_loan")
    island.scratch.pop("bond_stats", None)
    # 利回りを市場の求める利回りにそろえる（暖めた世界の利回りが求める利回りより取引の値幅を超えて
    # 低いと、どちらの指値にも届かず売り戻しが約定しない。道筋で変わる。2026-12-02 PO-67 の後）
    island.economy.finance["yields"][:] = [ctx.formula("bond_yield")(island, t, ctx) for t in terms]
    Bonds()._secondary(island, ctx)
    sold = island.scratch["bond_stats"]["cb_sold"]
    assert 0 < sold <= bought  # 売り戻すのは買いオペで買った分まで（独立の前の持ち分は売らない）
    assert sum(debt.holdings_of(island, ledger.CB).values()) == cb_before + bought - sold
    assert island.economy.finance.get("cb_open_market", 0) == bought - sold
