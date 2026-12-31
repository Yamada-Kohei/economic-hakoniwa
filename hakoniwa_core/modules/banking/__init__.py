"""銀行の段（フェーズ2-2）: 銀行間と中央銀行への返済、融資の利払いと返済、預金と準備預金の利子、
運転資金の融資、預金の乗り換えと取り付け、預金金利と利ざやの見直し。

1. 前のターンに中央銀行の段で借りた銀行間の借り入れと中央銀行の貸し出しを、利子を付けて返す。
2. 融資ごとに、今の金利（式 loan_rate）で利子を払い、返す時期に入った元金を返す。預金が足りなければ
   運転資金を借りて返し（4. と同じ審査）、借りきれなければ払える分だけ払い（払えなかった利子は残高に
   足す）、遅れの回数を1つ増やす。続けて loans.arrears_limit 回で倒産（破綻の段）。計画経済の島で
   は、国営銀行が足りない分を貸して借り換えさせる。
3. 銀行は預金者に「預金 × 銀行の預金金利 ÷ 12」を払い、中央銀行は準備預金の余りに「政策金利 −
   central_bank.reserve_spread」の利子を払う。
4. 次のターンの支払い（操業目標の分の賃金・投入財・電気代・運賃）に預金が足りない独立採算の施設は、
   足りない分を運転資金として借りる（loans.working_turns ターンで返す）。金利の低い銀行から順に、そ
   の銀行が貸せる分ずつ借りる。審査は ①直近の「利払い前の利益 ＋ 減価償却 − 在庫の増加」（現金の出入
   りで見た営業の利益。売れずに積み上がった在庫は返済に使えないので引く）の平均が、借りた後の毎ター
   ンの返済の loans.coverage 倍以上（運転資金の元金は仕入れた物の売上で返すので、運転資金の元金は数
   えない）、②借入が資産の loans.max_leverage 倍以下。銀行が貸せるのは、③貸した後も銀行の自己資本比
   率が規制の値以上で、④民営施設への残高が銀行の自己資本 × banking.large_exposure 以下（大口融資の規
   制。国営施設は政府が後ろにいるので対象外。返す元金の借り換えは上限を超えても認める）の分。①は、記
   録のない施設では今の値段の変動費の利益（操業目標の分）、動き出して建設資金の据え置き
   （loans.grace_turns）の間の民営工場では全力で動いたときの変動費の利益で見る（立ち上がりの赤字は見
   ない）。①を満たさなくても、運転資金の残高が在庫の値打ちの loans.inventory_ratio 倍以内なら貸す
   （在庫の担保）。借りきれない分は、国営施設なら政府が出資する（フェーズ2-1 と同じ）。民営施設な
   ら、変動費の利益が出ている間だけ、資産を持つ層が出資する（出ていなければ縮み、続けば撤退する）。
   国債の債務不履行で損をした銀行は、banking.default_crunch_turns ターンのあいだ新しく貸さず、返す元
   金の借り換えだけを貸す（計画経済の島を除く。止める期間が終わったらログで知らせる）。
5. 家計の層は、預金の banking.switch_share までを「預金金利 − 危なさ」の高い銀行へ移す。自己資本比率
   が規制を下回った銀行からは banking.run_share が流れ出す（取り付け）。中央銀行から借りているだけ
   では流れ出さない（預金者に見えない）。
6. 銀行ごとに預金金利と利ざやを見直す。預金金利は「政策金利 − banking.deposit_spread」へ近づけ、準備
   預金が足りない銀行と、開業して預金を集めている銀行は政策金利へ近づける。島の預金金利
   （policy.deposit_rate）は銀行の預金金利の平均。
"""

from __future__ import annotations

import math
from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger
from hakoniwa_core.defs import Defs
from hakoniwa_core.economy import (
    OWNERS,
    STATE_FACILITIES,
    Payer,
    arrears,
    banks,
    books,
    companies,
    dismissal,
    facility_entity,
    funds,
    household,
    in_receivership,
    is_bank,
    is_seized,
    is_self_supporting,
    owner_entity,
    receivership,
    shares,
    stocks,
)
from hakoniwa_core.economy import freight as freight_rates
from hakoniwa_core.economy.households import add_income, food_cost, layer_of, owners_spare
from hakoniwa_core.economy.prices import variable_profit
from hakoniwa_core.economy.start import fuel_to_buy, next_payments, ships_to_buy
from hakoniwa_core.registry import IslandStage, OrderFailed, OrderHandler, Registry
from hakoniwa_core.state import OWNER_PRIVATE, OWNER_STATE, Facility, IslandState, Loan, LogEntry
from hakoniwa_core.trade import closed, is_trader, traders
from hakoniwa_core.trade import orders as ship_orders
from hakoniwa_core.turn.context import StageContext
from hakoniwa_core.units import BASIS, part, to_basis

# 銀行の段で払いきれなかった資本家階級の株担保の借入の返済（融資の番号 → 残りの額。W-238）
PLEDGE_LATER = "pledge_later"


def pledge_keep(island: IslandState, ctx: StageContext, borrower: str) -> int:
    """BK-58（loans.pledge_keep_food。W-238 の残り）: 資本家階級が株担保の借入を返すとき（銀行の段・
    配当の後の後払い・追い証）に手元に残す、食べ物の額（層の人数分のいちばん安い食べ物。税と運賃を
    含む。households.food_cost）の loans.pledge_keep_food_turns ターン分。切り替えが切か、借り手が
    資本家階級でなければ 0。

    資本家階級の買い物は次のターンの市場の段で今の預金から払うので、返済が預金を空にすると次の
    ターンに食べ物を買えずに飢え、遅れが loans.arrears_limit 回続いて焦げ付くまで飢えが続いた
    （W-288 の測りの命令なしの島。300 ターンの記録で、お金で食べられなかったターンの前のターンは
    95 回のうち 93 回、配当の後の後払いが銀行の段の後のいちばん大きな出だった）。現実の家計も借金
    より先に食べ、払えない分が遅れになる（差し押さえでも、標準的な世帯の 2 か月分の生計費を勘案した
    66 万円までのお金は取れない。民事執行法 131 条 3 号・施行令 1 条）。1 ターン分だけだと、次の
    市場の段の指値（値幅の上端）・好みの献立・小売りの代金で食べきれない島が残った（90 ターンの
    回し）。"""
    if borrower != household(OWNERS):
        return 0
    settings = ctx.config.get("loans")
    if not settings.get("pledge_keep_food", False):
        return 0
    h = island.economy.households.get(OWNERS)
    if h is None or h["persons"] <= 0:
        return 0
    turns = max(1, int(settings.get("pledge_keep_food_turns", 1)))
    return food_cost(island, ctx.defs, ctx.config, h["persons"]) * turns


def _count_kept(island: IslandState, owed: int, money: int, keep: int, already: int = 0) -> int:
    """BK-58 の統計 loans.pledge_food_kept: 食べ物の額を残したために払わなかった額（払えたのに残した
    分）を足し、足した額を返す。money は今の使えるお金、already は同じ借り手の同じ払いの、前の借入
    までに残したために払わなかった額（残さなければ前の借入にそれだけ多く払い、手元はそれだけ少な
    かった）。借入がいくつあっても、合計は min(返す額, 初めのお金) − min(返す額, 初めのお金 − keep)
    で、手元と keep を超えない（3 版、2026-12-21。前は借入ごとに同じ手元で数え、払えない借入の数だけ
    重ねて数えた。ネオンの見直し #9563 の 1）。"""
    if keep <= 0:
        return 0
    paid = min(owed, max(0, money - keep))
    could = min(owed, max(0, money - already))
    kept = max(0, could - paid)
    if kept > 0:
        stats = island.stats
        stats["loans.pledge_food_kept"] = stats.get("loans.pledge_food_kept", 0) + kept
    return kept


def settle_pledge_later(island: IslandState, ctx: StageContext) -> None:
    """W-238（loans.pledge_after_dividends）: 銀行の段で払いきれなかった資本家階級の株担保の借入の
    返済を、配当の入った後（参入と退出の段の初め。出資に回す前）に払う。ここでも足りなければ遅れの
    回数を 1 つ増やし、続けて loans.arrears_limit 回なら残りを銀行の損として消す。BK-58 が入なら、
    次のターンの食べ物の額は残す（pledge_keep）。"""
    later = island.scratch.pop(PLEDGE_LATER, None)
    if not later:
        return
    by_id = {x.id: x for x in island.loans}
    kept = 0  # BK-58 の統計: 前の借入までに残したために払わなかった額（借り手は資本家階級だけ）
    for loan_id, left in sorted(later.items()):
        loan = by_id.get(loan_id)
        if loan is None:
            continue
        balance = banks.outstanding(island, loan)
        due = min(left, balance)
        money = funds.available(island, Payer(loan.borrower))
        keep = pledge_keep(island, ctx, loan.borrower)
        # 統計はここ（配当の後の最後の払い）で数える。銀行の段の _pay_pledge_now では数えない
        kept += _count_kept(island, due, money, keep, kept)
        paid = min(due, max(0, money - keep))
        banks.repay(island, loan, paid)
        if paid < due:
            loan.arrears += 1
            Banking._write_off_mortgage(island, ctx, loan)
        else:
            loan.arrears = 0
        stats = island.stats
        stats["loans.pledge_paid_late"] = stats.get("loans.pledge_paid_late", 0) + paid


def deposits_of(island: IslandState, bank: str) -> int:
    """銀行が出している預金の合計。"""
    return banks.deposits_of(island, bank)


def is_planned(defs: Defs, island: IslandState) -> bool:
    """倒産を起こさない経済体制か（regimes.yaml の owner が state。計画経済）。"""
    regime = defs.regimes.get(island.regime.get("economy", ""), {})
    return regime.get("owner") == OWNER_STATE


def in_business(f: Facility) -> bool:
    """倒産・差し押さえ・閉鎖の途中でない施設か。"""
    return not any(k in f.economy for k in ("foreclosed", "closing"))


class Banking(IslandStage):
    name = "banking"
    # この施設の運転資金のうち、銀行の体力（自己資本比率・大口融資の規制・新しく貸さない期間）で
    # 断った額（_borrow が足し、_working_capital が商社ごとに見る。FX-62）
    _walled = 0

    def run_island(self, island: IslandState, ctx: StageContext) -> None:
        if not island.has_economy:
            return
        upgrade(island, ctx)
        self._crunch_over(island, ctx)
        self._repay_overnight(island, ctx)
        lent: dict[str, list[int]] = {b: [0, 0] for b in banks.bank_list(island)}
        self._service_loans(island, ctx, lent)
        for bank in banks.bank_list(island):
            number = banks.bank_number(bank)
            self._deposit_interest(island, bank, number)
            self._reserve_interest(island, ctx, bank, number)
        self._working_capital(island, ctx, lent)
        self._switch_deposits(island, ctx)
        self._update_rates(island, ctx, lent)
        banks.drop_settled(island)

    @staticmethod
    def _crunch_over(island: IslandState, ctx: StageContext) -> None:
        """国債の債務不履行の後に新しい融資を止めていた銀行が、止める期間を終えたら知らせる。"""
        for bank in banks.bank_list(island):
            f = banks.facility_of(island, bank)
            until = f.economy.get("crunch_until") if f is not None else None
            if f is None or until is None or ctx.turn < until:
                continue
            del f.economy["crunch_until"]
            if f.economy.get("failed") is None:
                island.log.append(LogEntry("bank_lending_resumed", {"x": f.x, "y": f.y}))

    # --- 1. 銀行間と中央銀行への返済 -------------------------------------------------

    @staticmethod
    def _repay_overnight(island: IslandState, ctx: StageContext) -> None:
        """銀行間と中央銀行から前のターンに借りた分を返す。返した額は銀行ごとに island.scratch の
        banks.OVERNIGHT に残す（国債の段の入札で、返したばかりの分を手元に残すため。回5）。"""
        finance = island.economy.finance
        repaid = island.scratch.setdefault(banks.OVERNIGHT, {})
        rate = finance.get("interbank_rate", island.policy.policy_rate)
        for name, amount in sorted(island.accounts.items()):
            lender, item, borrower = ledger.parse(name)
            if item != ledger.INTERBANK or amount <= 0:
                continue
            interest = ledger.interest(amount, rate)
            ledger.pay(island, borrower, lender, amount, "interbank")
            ledger.cancel(island, lender, ledger.INTERBANK, borrower, amount, "interbank")
            repaid[borrower] = repaid.get(borrower, 0) + amount
            ledger.pay(island, borrower, lender, interest, "interest_interbank")
            books.add(island, banks.bank_number(borrower), books.INTEREST, -interest)
            books.add(island, banks.bank_number(lender), books.INTEREST, interest)
        cb_rate = finance.get("cb_loan_rate", island.policy.policy_rate)
        for name, amount in sorted(island.accounts.items()):
            holder, item, borrower = ledger.parse(name)
            if holder != ledger.CB or item != ledger.CB_LOAN or amount <= 0:
                continue
            interest = ledger.interest(amount, cb_rate)
            ledger.pay(island, borrower, ledger.CB, amount, "cb_loan")
            ledger.cancel(island, ledger.CB, ledger.CB_LOAN, borrower, amount, "cb_loan")
            repaid[borrower] = repaid.get(borrower, 0) + amount
            ledger.pay(island, borrower, ledger.CB, interest, "interest_cb_loan")
            books.add(island, banks.bank_number(borrower), books.INTEREST, -interest)
            books.add_sector(island, books.CENTRAL_BANK, "interest", interest)

    # --- 2. 融資の利払いと返済 ---------------------------------------------------------

    def _service_loans(
        self, island: IslandState, ctx: StageContext, lent: dict[str, list[int]]
    ) -> None:
        planned = is_planned(ctx.defs, island)
        rate_of = ctx.formula("loan_rate")
        due: dict[str, list[tuple[Loan, int, int]]] = {}
        limits = receivership.limits_on(ctx.config)
        receiver_due: dict[str, list[tuple[Loan, int]]] = {}  # 歯止めが入（BK-56）の管財人の利子
        margin_call = self._margin_call(island, ctx)
        for loan in sorted(island.loans, key=lambda x: x.id):
            balance = banks.outstanding(island, loan)
            if balance <= 0:
                continue
            loan.rate = rate_of(island, ctx, loan.lender, loan.borrower)
            interest = ledger.interest(balance, loan.rate)
            if loan.purpose == banks.RECEIVER:
                if limits:
                    # 歯止めが入（BK-56）: 施設ごとにまとめ、余りから貸し手の利子の割合で払う
                    receiver_due.setdefault(loan.borrower, []).append((loan, interest))
                else:
                    self._accrue(island, loan, interest)
                continue
            installment = loan.installment
            if loan.purpose == banks.MORTGAGE:  # 残り ÷ 残りの期間で出し直す
                installment = -(-balance // banks.remaining_turns(loan, ctx.turn))
            principal = min(balance, installment) if ctx.turn >= loan.repay_from else 0
            if loan.purpose == banks.PLEDGE and margin_call > 0:  # 追い証（2026-11-03）
                extra = min(balance - principal, margin_call)
                principal += extra
                margin_call -= extra
            due.setdefault(loan.borrower, []).append((loan, interest, principal))
        for _, owing in sorted(receiver_due.items()):
            # 払えない分は残高に足さず、未収の利子として覚える（差し押さえた施設はほかに借りない）
            receivership.charge_interest(island, ctx, owing)
        for borrower, rows in sorted(due.items()):
            payer = Payer(borrower)
            short = sum(i + p for _, i, p in rows) - funds.available(island, payer)
            f = banks.borrower_facility(island, borrower)
            if short > 0 and f is not None:
                short -= companies.draw(island, f, short, ctx)  # 企業の中のお金から先に回す（回7）
            if short > 0 and f is not None and in_business(f):
                if planned and not fac.is_paused(f):
                    self._refinance(island, ctx, rows[0][0], short)
                    short = 0
                else:
                    # 一時的な資金不足は、審査に通れば運転資金を借りて返す（返す元金の分は大口融資
                    # の規制を超えても借り換えられる）。借りきれなければ遅れになる
                    repaying: dict[str, int] = {}
                    for loan, _, principal in rows:
                        repaying[loan.lender] = repaying.get(loan.lender, 0) + principal
                    rolled = sum(p for x, _, p in rows if x.purpose == banks.WORKING)
                    short = self._borrow(island, ctx, f, short, lent, planned, repaying, rolled)
                    if ctx.config.get("loans.trade_rollover") and is_trader(ctx.config, f):
                        # 借り換えたお金は、運転資金の元金に充てる（建て増しの建設資金を先に
                        # 払うと、その返済に回って、運転資金の残高が増える。BK-59）
                        rows.sort(key=lambda row: row[0].purpose != banks.WORKING)
                if short > 0 and owner_entity(f) == ledger.GOV:
                    # 国営施設は、借りきれない分を政府が出資して埋める（国庫が足りなければ遅れる）
                    self._inject(island, f, Payer(ledger.GOV, STATE_FACILITIES), short)
            later = bool(ctx.config.get("loans").get("pledge_after_dividends", False))
            kept = 0  # BK-58 の統計: この借り手の前の借入までに残したために払わなかった額
            for loan, interest, principal in rows:
                # BK-58: 資本家階級の株担保の借入は、次のターンの食べ物の額を残して払う（入のとき）
                keep = pledge_keep(island, ctx, borrower) if loan.purpose == banks.PLEDGE else 0
                if later and loan.purpose == banks.PLEDGE and borrower == household(OWNERS):
                    self._pay_pledge_now(island, loan, interest, principal, keep)
                    continue
                kept += self._pay_loan(island, loan, interest, principal, keep, kept)
                if loan.purpose in (banks.MORTGAGE, banks.PLEDGE):
                    self._write_off_mortgage(island, ctx, loan)

    def _pay_pledge_now(
        self, island: IslandState, loan: Loan, interest: int, principal: int, keep: int = 0
    ) -> None:
        """W-238（loans.pledge_after_dividends）: 資本家階級の株担保の借入は、銀行の段で払えるだけ
        払い、
        足りない分は遅れにせず、配当の入った後（参入と退出の段の初め、settle_pledge_later）に払う。
        配当は銀行の段より後に入るので、ターンの終わりには足りるのに、銀行の段で預金が足りずに遅れ、
        3 回続いて焦げ付いていた（9 ターン目に半分ほどの島。担保の株は借入の数十倍あった）。
        月の返済を月の収入から払う、現実の返し方に合わせる。keep（BK-58）は手元に残す食べ物の額。"""
        money = max(0, funds.available(island, Payer(loan.borrower)) - keep)
        paid_interest = min(interest, money)
        paid_principal = min(principal, money - paid_interest)
        # 払えなかった利子は残高に足される（_pay_loan）ので、後で返す額は元金として返す
        left = interest - paid_interest + principal - paid_principal
        arrears = loan.arrears
        # 残したために払わなかった額は、配当の後の最後の払い（settle_pledge_later）で数える（ここで
        # 数えると、後で払えた分まで残したことになり、後で払えなければ同じ額を 2 回数えた。ネオンの
        # 見直し #9563 の 1）
        self._pay_loan(island, loan, interest, principal, keep, count=False)
        loan.arrears = arrears
        if left > 0:
            island.scratch.setdefault(PLEDGE_LATER, {})[loan.id] = left
        else:
            loan.arrears = 0

    @staticmethod
    def _accrue(island: IslandState, loan: Loan, interest: int) -> None:
        """管財人の運転資金の利子は払わずに残高に足す（BK-50。分割で返さず、売れたときか取り壊すときに
        元金と合わせて先に返す。遅れにならない）。銀行の収入には数える。"""
        if interest <= 0:
            return
        borrower = loan.borrower
        ledger.create(
            island, loan.lender, ledger.loan_item(loan.id), borrower, interest, "interest_loan"
        )
        books.add(island, int(borrower.split(":")[1]), books.INTEREST, -interest)
        books.add(island, banks.bank_number(loan.lender), books.INTEREST, interest)

    @staticmethod
    def _margin_call(island: IslandState, ctx: StageContext) -> int:
        """株を担保にした借入の追い証（2026-11-03）: 資本家階級の株を担保にした借入の残高が、担保の
        値打ち（companies.owners_collateral）× firms.pledge_ratio を超えた分。このターンの返済に
        足して、すぐ返してもらう（現実の担保割れの追加の返済）。担保の上場株は時価で数えるので、
        株価が下がると追い証が出る（設計書 16 SM-20）。"""
        borrower = household(OWNERS)
        held = sum(
            banks.outstanding(island, x)
            for x in banks.loans_by_borrower(island, borrower)
            if x.purpose == banks.PLEDGE
        )
        if held <= 0:
            return 0
        ratio = ctx.config.get("firms.pledge_ratio")
        cover = int(companies.owners_collateral(island, stocks.enabled(ctx.config)) * ratio)
        return max(0, held - cover)

    @staticmethod
    def _write_off_mortgage(island: IslandState, ctx: StageContext, loan: Loan) -> None:
        """返済が loans.arrears_limit 回続けて遅れた層の住宅ローンと株を担保にした借入は、残りを
        銀行の損として消す（仕事を失った人の焦げ付き。家と人はそのまま。回3）。株を担保にした借入
        は、借り手が上場株を持っていれば、銀行が残りの額の分の株を取り、次の月から取引所で売る
        （売れた代金は貸し倒れの戻り。設計書 16 SM-20）。非上場の株は売る場がないので取らない。"""
        if loan.arrears < ctx.config.get("loans.arrears_limit"):
            return
        left = banks.outstanding(island, loan)
        if loan.purpose == banks.PLEDGE and stocks.enabled(ctx.config):
            seized = stocks.seize(island, loan.borrower, loan.lender, left)
            if seized:
                stats = island.stats
                stats["loans.pledge_seized"] = stats.get("loans.pledge_seized", 0) + seized
        banks.write_off(island, loan, left)
        loan.arrears = 0
        stats = island.stats
        key = f"loans.{loan.purpose}_write_off"
        stats[key] = stats.get(key, 0) + left

    @staticmethod
    def _pay_loan(
        island: IslandState,
        loan: Loan,
        interest: int,
        principal: int,
        keep: int = 0,
        already: int = 0,
        count: bool = True,
    ) -> int:
        """利子と元金を払う。足りなければ払えるだけ払い、遅れの回数を 1 つ増やす。keep（BK-58）は手
        元に残す額（資本家階級の次のターンの食べ物。ほかの借り手は 0）。count なら残したために払わな
        かった額を統計に数え（already は同じ借り手の前の借入までに数えた額。_count_kept）、数えた額
        を返す。"""
        borrower = loan.borrower
        available = funds.available(island, Payer(borrower))
        kept = _count_kept(island, interest + principal, available, keep, already) if count else 0
        money = max(0, available - keep)
        paid_interest = min(interest, money)
        paid_principal = min(principal, money - paid_interest)
        if paid_interest:
            ledger.pay(island, borrower, loan.lender, paid_interest, "interest_loan")
        unpaid = interest - paid_interest
        if unpaid > 0:  # 払えなかった利子は残高に足す（銀行の収入には数える）
            ledger.create(
                island, loan.lender, ledger.loan_item(loan.id), borrower, unpaid, "interest_loan"
            )
        layer = layer_of(borrower)
        if layer is not None:  # 家計の払った利子は層の所得から引く
            add_income(island, layer, -paid_interest)
        else:
            books.add(island, int(borrower.split(":")[1]), books.INTEREST, -interest)
        books.add(island, banks.bank_number(loan.lender), books.INTEREST, interest)
        banks.repay(island, loan, paid_principal)
        if paid_interest + paid_principal < interest + principal:
            loan.arrears += 1
        else:
            loan.arrears = 0
        return kept

    @staticmethod
    def _refinance(island: IslandState, ctx: StageContext, loan: Loan, short: int) -> None:
        """計画経済の島で、返済に足りない分を国営銀行が運転資金として貸す（審査なし）。"""
        rate = ctx.formula("loan_rate")(island, ctx, loan.lender, loan.borrower, short)
        turns = ctx.config.get("loans.working_turns")
        banks.lend(island, loan.lender, loan.borrower, short, banks.WORKING, turns, ctx.turn, rate)

    # --- 3. 預金と準備預金の利子 -------------------------------------------------------

    @staticmethod
    def _deposit_interest(island: IslandState, bank: str, number: int) -> None:
        """預金の利子を預金者に払う。口座を使う施設のない名前の預金には付けない（国庫直轄の施設の
        お金は国の物で、政府の預金に利子が付かないのと同じ。FX-116）。"""
        rate = banks.deposit_rate_of(island, bank)
        paid = 0
        holders = banks.depositors_of(island, bank)
        unused = set(closed.without_account(island, holders))
        for holder, value in holders.items():
            amount = ledger.interest(value, rate)
            if amount <= 0 or holder in unused:
                continue
            ledger.pay(island, bank, holder, amount, "interest_deposit")
            paid += amount
            layer = layer_of(holder)
            if layer is not None:
                add_income(island, layer, amount)
            elif holder.startswith("fac:"):
                books.add(island, int(holder[4:]), books.INTEREST, amount)
        books.add(island, number, books.INTEREST, -paid)

    @staticmethod
    def _reserve_interest(island: IslandState, ctx: StageContext, bank: str, number: int) -> None:
        excess = banks.excess_reserves(island, ctx.config, bank)
        spread = to_basis(ctx.config.get("central_bank.reserve_spread"))
        amount = ledger.interest(excess, island.policy.policy_rate - spread)
        if amount > 0:
            ledger.pay(island, ledger.CB, bank, amount, "interest_reserve")
            books.add(island, number, books.INTEREST, amount)
            books.add_sector(island, books.CENTRAL_BANK, "interest", -amount)

    # --- 4. 運転資金 -------------------------------------------------------------------

    def _working_capital(
        self, island: IslandState, ctx: StageContext, lent: dict[str, list[int]]
    ) -> None:
        """足りない運転資金を貸す。lent に銀行ごとの [貸した額, 断った額（銀行の体力が理由）] を
        足す。"""
        planned = is_planned(ctx.defs, island)
        limits = receivership.limits_on(ctx.config)
        for f in sorted(island.facilities, key=lambda f: f.id):
            if in_receivership(f) or (limits and is_seized(f)):
                # 管財人の施設は、管財人の運転資金だけを借りる（BK-50。変動費の利益が出ている
                # 間だけ）。歯止めが入（BK-56）なら、動かさない差し押さえの施設も余りで返し、枠を
                # 超えた分を消す
                receivership.fund(island, ctx, f)
                continue
            if not is_self_supporting(f) or is_bank(ctx.config, f) or not in_business(f):
                continue
            entity = facility_entity(f.id)
            payments = next_payments(island, ctx.defs, ctx.config, f)
            if fac.is_paused(f):
                # 国の休止（FM-102）: 稼がないので、払い残した手当・賃金・税も国が出資して払わせる
                payments += arrears.total(island, entity)
                payments += arrears.total(island, entity, arrears.TAX_ARREARS)
            elif is_trader(ctx.config, f) and traders.keeps_export_cash(island, ctx.config):
                # 計画経済の国営の商社（FX-127）: もうけは外貨で入り、賃金と税は自国のお金で払う
                # ので、未払いの分とこの月の決算の法人税まで見込んで借りる（足りないと、次に入った
                # お金を先に取られて、輸出の荷を買えない月が続く）
                payments += arrears.total(island, entity)
                payments += arrears.total(island, entity, arrears.TAX_ARREARS)
                gain = traders.cargo_gain(island, ctx.config, f)
                payments += receivership.tax_ahead(island, ctx, f, gain)
            short = payments - ledger.money(island, entity)
            if short <= 0:
                continue
            # 商社の輸入の見込みの分（FX-61・BK-51）は持ち主が出資で埋めない（借りきれなければ
            # 使えるお金の分だけ輸入する）。国営の施設の出資は賃金・仕入れの分だけ
            imports = self._import_short(island, ctx, f)
            # 民営の企業の施設は、借りる前に企業の預金から回す（回7）
            short -= companies.draw(island, f, short)
            if short <= 0:
                continue
            self._walled = 0
            trader_planned = planned and (imports == 0 or traders.is_planned(island))
            # 民営の海運業の船の代金（前注文の払いと市場で買う船）は、運転資金で借りずに持ち主の
            # 出資で賄う（FX-103。運転資金は 6 ターンで返す借りで、審査は元金の返済を見ないため、
            # 運賃の稼ぎで返せない船の代金を借りて遅れ、倒れていた）
            ships = 0
            if ship_orders.owner_funded(ctx.config, f):
                ships = min(short, ships_to_buy(island, ctx.config, f))
            if short > ships:
                short = self._borrow(island, ctx, f, short - ships, lent, trader_planned) + ships
            if imports > 0 and short > 0 and self._walled > 0:
                # 銀行の体力（自己資本比率・大口融資の規制・新しく貸さない期間）で借りきれなかった
                # （FX-62 の取り逃した儲けに数えない）
                traders.state_of(f)["bank_wall"] = ctx.turn
            short = min(short, max(0, payments - imports - ledger.money(island, entity)))
            if short <= 0:
                continue
            owner = owner_entity(f)
            if owner == ledger.GOV:
                payer = Payer(owner, STATE_FACILITIES)
            else:
                # 船を買いたい（造船所に注文した）海運業は、船がなければ稼げないので、変動費の
                # 利益を見ずに出資する（回6・FX-60）
                ordering = (
                    f.economy.get("ships_wanted", 0) > 0 or f.economy.get("ship_order_due", 0) > 0
                )
                fuel_only = not ordering and not self._viable(island, ctx, f)
                if fuel_only:
                    # 燃料がなければ船を出せず、運賃は運航費より高い（FX-74）ので、燃料の代金までは
                    # 出資する（SH-08）。船員の賃金の不足は、今までどおり埋めない
                    short = min(short, fuel_to_buy(island, ctx.defs, ctx.config, f))
                    if short <= 0:
                        continue
                payer = Payer(owner)
                self._top_up(island, ctx, f, owner, short)
                if owner == household(OWNERS) and ship_orders.owner_funded(ctx.config, f):
                    # 船の代金を借りずに出資で賄う海運業（FX-103）には、資産を持つ層は暮らしの
                    # 分を残して出す（FM-58。注文の前に見た持ち主の出せるお金と同じ物差し）
                    short = min(short, owners_spare(island, ctx.defs, ctx.config))
                short = min(short, funds.available(island, payer))
                if fuel_only:
                    # 次のターンの賃金（港につないだ船を守る船員）は、燃料より先に払う。それで全部消
                    # えるなら出さない（燃料の名目で、待機の船員の賃金を払い続けるだけになる）。未払
                    # いの賃金と税は、出資のたびに減って無くなるので、止めるわけにしない。借りの返済
                    # は、燃料の注文より後に払う
                    wages = f.economy.get("wanted", 0) * f.economy.get("wage", 0)
                    if ledger.money(island, entity) + short <= wages:
                        continue
            self._inject(island, f, payer, short)

    @staticmethod
    def _top_up(
        island: IslandState, ctx: StageContext, f: Facility, owner: str, amount: int
    ) -> None:
        """施設 f に出資する民営の企業の預金が amount に足りない分を、資本家階級が企業に増資して出す
        （設計書 16 SM-35。切なら何もしない）。暮らしの分を残した預金から出し、増資の分の新しい株を
        額面で受け取る。

        企業に入っていない民営の施設は資本家階級がじかに出資するが、企業の施設の持ち主は企業なので、
        企業の預金が尽きると、今の値段で採算の合う施設でも賃金と電気代を払えずに止まり、止まった
        ままになる（測り stocks-pop3-1207。島でただ 1 つの炭鉱がこうして閉じた）。

        出すのは次の全部に当たるときだけ（ネオンの見直し、掲示板 #8597）:
        - 非上場で、株主が資本家階級だけの企業（ほかの株主がいる企業に資本家階級だけが新しい株を
          受け取ると、値段が純資産を割っているときや純資産が 0 以下のときに、ほかの株主の持ち分を
          薄める。上場企業は、株主が資本家階級だけの月でも、取引所を通さない増資の相手にしない）。
        - 抱えた人の賃金（LB-43）を引いても、今の値段で変動費の利益が出ている（撤退の決まりと同じ
          物差し。船を買いたい海運業の出資のように、採算を見ない出資には足さない）。
        - 実績の赤字が撤退の月数（firms.exit_loss_turns）続いていない（続いた施設は、手元が次の
          支払いに足りなければ撤退する決まり。そこへ足し続けて撤退を止めない）。"""
        config = ctx.config
        if not stocks.enabled(config) or not companies.is_firm(owner):
            return
        number = companies.number_of(owner)
        rec = companies.record(island, number)
        if rec is None or shares.is_listed(rec):
            return
        if shares.sole_holder(island, number) != household(OWNERS):
            return
        if f.economy.get("loss_streak", 0) >= config.get("firms.exit_loss_turns"):
            return
        freight = freight_rates.facility_rates(island, ctx.defs, config).get(f.id, 0)
        wage = f.economy.get("wage", 0)
        prices = ship_orders.prices_for(ctx.defs, config, f, island.economy.prices)  # FX-117
        profit = variable_profit(ctx.defs, config, f, prices, wage, freight)
        if dismissal.actual_profit(f, profit) <= 0:
            return
        need = amount - funds.available(island, Payer(owner))
        top = min(need, owners_spare(island, ctx.defs, config))
        if top <= 0:
            return
        shares.subscribe(island, number, household(OWNERS), top, config.get("stocks.par"))

    @staticmethod
    def _inject(island: IslandState, f: Facility, payer: Payer, amount: int) -> None:
        """持ち主（政府か資産を持つ層）が施設に出資する（出せる分だけ）。"""
        entity = facility_entity(f.id)
        amount = min(amount, funds.available(island, payer))
        if amount > 0:
            funds.pay(island, payer, entity, amount, "capital_injection")
            ledger.create(island, payer.entity, ledger.EQUITY, entity, amount, "capital_injection")
            books.add(island, f.id, books.CAPITAL, amount)

    @staticmethod
    def _import_short(island: IslandState, ctx: StageContext, f: Facility) -> int:
        """商社の次の支払いの見込みのうち、輸入の見込みで持っている外貨に足りない分（FX-61）。
        商社でなければ 0。"""
        if not is_trader(ctx.config, f) or traders.is_planned(island):
            return 0
        return traders.import_need_own(island, f)

    def _borrow(
        self,
        island: IslandState,
        ctx: StageContext,
        f: Facility,
        amount: int,
        lent: dict[str, list[int]],
        planned: bool,
        repaying: dict[str, int] | None = None,
        rolled: int | None = None,
    ) -> int:
        """金利の低い銀行から順に借りる。1つの銀行から借りられるのは、自己資本比率の規制と、民営施設
        なら大口融資の規制の残りまで（repaying はこのターンに銀行ごとに返す元金、rolled はそのうち
        運転資金の分。返済の段でない借りは None）。借りきれなかった額を返す（審査に通らなければ
        amount）。国が休止にした施設には、審査をしない計画経済の島でも貸さない（稼がない。足りない
        分は国が出資する。FM-102）。"""
        if fac.is_paused(f):
            return amount
        entity = facility_entity(f.id)
        rate_of = ctx.formula("loan_rate")
        offers = []
        for bank in banks.active_banks(island):
            share = banks.labor_ratio(island, ctx.config, ctx.defs, bank)
            if share <= 0:
                continue
            rate = rate_of(island, ctx, bank, entity, amount)
            offers.append((rate, bank))
        offers.sort()
        if not offers:
            return amount
        rest = 0  # 担保の外で断った分（BK-51）
        if not planned and not self._creditworthy(island, ctx, f, amount, offers):
            secured = self._trade_secured(island, ctx, f, amount, rolled)
            if secured <= 0:
                return amount
            rest = amount - secured
            amount = secured
        turns = ctx.config.get("loans.working_turns")
        left = amount
        for rate, bank in offers:
            piece = left
            if not planned:
                due = (repaying or {}).get(bank, 0)
                piece = self._room(island, ctx, f, bank, left, lent, due)
                self._walled += left - piece  # 銀行の体力で断った分（FX-62。_working_capital）
            if piece <= 0:
                continue
            banks.lend(island, bank, entity, piece, banks.WORKING, turns, ctx.turn, rate)
            lent[bank][0] += piece
            left -= piece
            if left <= 0:
                break
        return left + rest

    def _trade_secured(
        self,
        island: IslandState,
        ctx: StageContext,
        f: Facility,
        amount: int,
        rolled: int | None = None,
    ) -> int:
        """商社の輸入の運転資金（貿易金融。BK-51）: 利益で返す力の審査に通らなくても、運転資金の残高
        が担保の値打ち × loans.trade_ratio 以内なら、その分まで貸す（amount まで。借入の割合の審査
        は今どおり）。担保は手元と運ぶ途中の輸入の荷・持っている外貨（traders.trade_collateral）と、
        この借りで買う荷（輸入の見込みのうち持っている外貨で足りない分。信用状で銀行が荷の書類を
        持つのと同じ）。前のターンに借りて外貨に換わらずに残った預金は担保に入れない。商社でなく、
        計画経済の島の商社でもないときは 0。

        返済の段の借り（rolled はこのターンに返す運転資金の元金）は、loans.trade_rollover が入なら
        借り換え（BK-59）だけにする: 返す運転資金の元金までを、返した後の残高で枠を見て借り直す。
        返すための借りで新しい荷は買わないので、これから買う荷は担保に入れない。利子とほかの借入の
        元金の分は貸さず、借り直しても運転資金の残高は返す前より増えない（ネオン #9857）。"""
        entity = facility_entity(f.id)
        imports = 0
        if rolled is not None and ctx.config.get("loans.trade_rollover"):
            if not is_trader(ctx.config, f) or traders.is_planned(island):
                return 0
            amount = min(amount, rolled)
        else:
            rolled = 0
            imports = self._import_short(island, ctx, f)
            if imports <= 0:
                return 0
        held, transit, fx_value = traders.trade_collateral(island, f)
        collateral = held + transit + fx_value + imports
        working = sum(
            banks.outstanding(island, x)
            for x in banks.loans_by_borrower(island, entity)
            if x.purpose == banks.WORKING
        )
        room = part(collateral, to_basis(ctx.config.get("loans.trade_ratio"))) - working + rolled
        # 借入の割合の審査（借入 ≦ 資産 × loans.max_leverage。借りた分は預金として資産にも入る）
        # に通る分まで
        leverage = ctx.config.get("loans.max_leverage")
        debt = banks.debt_of(island, entity) - rolled
        assets = banks.assets_of(island, f, entity) - rolled
        if leverage < 1:
            room = min(room, int((leverage * assets - debt) / (1 - leverage)))
        return max(0, min(amount, room))

    @staticmethod
    def _creditworthy(
        island: IslandState,
        ctx: StageContext,
        f: Facility,
        amount: int,
        offers: list[tuple[int, str]],
    ) -> bool:
        """運転資金の借り手の審査（返済の力と借入の割合。金利はいちばん低い銀行の金利で見る）。"""
        config = ctx.config
        settings = config.get("loans")
        entity = facility_entity(f.id)
        rate = offers[0][0]
        history = banks.ebitda(f)[-config.get("firms.ebitda_turns") :]
        young = ctx.turn - f.economy.get("entered", -(10**9)) <= settings["grace_turns"]
        if history and not young:
            earnings = sum(history) / len(history)
        else:
            # 記録がないか、民営工場が動き出して据え置きの間（立ち上がりの赤字は見ない）:
            # 今の値段の変動費の利益を、できたばかりなら操業目標の分、据え置きの間は全力の分だけ見る
            freight = freight_rates.facility_rates(island, ctx.defs, config).get(f.id, 0)
            wage = f.economy.get("wage", 0)
            prices = ship_orders.prices_for(ctx.defs, config, f, island.economy.prices)  # FX-117
            profit = variable_profit(ctx.defs, config, f, prices, wage, freight)
            earnings = profit if young else fac.scale(profit, f.economy.get("target", fac.FULL))
        service = banks.debt_service(island, entity, ctx.turn) + ledger.interest(amount, rate)
        if service > 0 and earnings < settings["coverage"] * service:
            # 利益で返せなくても、売れ残りの在庫を担保に運転資金だけは貸す（在庫を売って返す）
            working = sum(
                banks.outstanding(island, x)
                for x in banks.loans_by_borrower(island, entity)
                if x.purpose == banks.WORKING
            )
            secured = part(banks.inventory_value(island, f), to_basis(settings["inventory_ratio"]))
            if working + amount > secured:
                return False
        debt_after = banks.debt_of(island, entity) + amount
        assets = banks.assets_of(island, f, entity) + amount
        return debt_after <= settings["max_leverage"] * assets

    @staticmethod
    def _room(
        island: IslandState,
        ctx: StageContext,
        f: Facility,
        bank: str,
        amount: int,
        lent: dict[str, list[int]],
        due: int,
    ) -> int:
        """bank が f に貸せる額（amount まで）。大口融資の規制は民営施設だけにかける（国営施設は政府
        が後ろにいるので対象外）。自己資本比率の規制で断った分は lent に足す（利ざやを上げる）。

        国債の債務不履行で損をした銀行は、新しい融資を止めて、このターンに返す元金 due の借り換え
        だけを貸す（止めて断った分も lent に足す）。"""
        config = ctx.config
        want = amount
        if banks.lending_stopped(island, bank, ctx.turn):
            want = min(want, due)
            lent[bank][1] += amount - want
        if f.owner == OWNER_PRIVATE:
            entity = facility_entity(f.id)
            room = banks.exposure_room(island, config, bank, entity, ctx.turn, due)
            want = min(want, room)
        piece = min(want, banks.capital_room(island, config, bank, ctx.turn))
        lent[bank][1] += want - piece
        return piece

    @staticmethod
    def _viable(island: IslandState, ctx: StageContext, f: Facility) -> bool:
        """今の値段で変動費の利益が出ているか（借りられない民営施設に持ち主が出資するか）。"""
        freight = freight_rates.facility_rates(island, ctx.defs, ctx.config).get(f.id, 0)
        wage = f.economy.get("wage", 0)
        prices = ship_orders.prices_for(ctx.defs, ctx.config, f, island.economy.prices)  # FX-117
        return variable_profit(ctx.defs, ctx.config, f, prices, wage, freight) > 0

    # --- 5. 預金の乗り換えと取り付け ----------------------------------------------------

    def _switch_deposits(self, island: IslandState, ctx: StageContext) -> None:
        active = banks.active_banks(island)
        if len(active) < 2:
            return
        config = ctx.config
        scores = {b: self._score(island, ctx, b) for b in active}
        best = max(active, key=lambda b: (scores[b], banks.deposits_of(island, b), b))
        # 取り付けは体力（自己資本比率）が規制を下回った銀行からだけ。中央銀行からの借り入れは
        # 預金者に見えない（日銀や FRB の貸し先は公表されないか、ずっと後に出る。2026-11-11）
        runs = [
            b
            for b in active
            if b != best
            and banks.capital_ratio(island, config, b, ctx.turn) < banks.regulatory(config)
        ]
        switch = to_basis(config.get("banking.switch_share"))
        run = to_basis(config.get("banking.run_share"))
        for entity in banks.household_entities(island):
            held = ledger.deposits_by_bank(island, entity)
            moved_runs = 0
            for bank in runs:
                amount = part(held.get(bank, 0), run)
                ledger.move_deposit(island, entity, bank, best, amount, "deposit_switch")
                moved_runs += amount
            held = ledger.deposits_by_bank(island, entity)
            room = part(sum(held.values()), switch)
            for bank in sorted(held, key=lambda b: (scores.get(b, -math.inf), b)):
                if room <= 0 or bank == best or scores.get(bank, -math.inf) >= scores[best]:
                    continue
                amount = min(held[bank], room)
                ledger.move_deposit(island, entity, bank, best, amount, "deposit_switch")
                room -= amount
            held = ledger.deposits_by_bank(island, entity)
            if held:  # 取引銀行は預金のいちばん多い銀行
                main = max(held, key=lambda b: (held[b], b))
                island.economy.deposit_bank[entity] = banks.bank_number(main)

    @staticmethod
    def _score(island: IslandState, ctx: StageContext, bank: str) -> float:
        """預金者から見た銀行の値打ち: 預金金利 − 危なさ（年率）。"""
        config = ctx.config
        ratio = banks.capital_ratio(island, config, bank, ctx.turn)
        line = banks.regulatory(config) + config.get("banking.risk_buffer")
        risk = max(0.0, line - ratio) * config.get("banking.risk_weight") if ratio < line else 0.0
        return banks.deposit_rate_of(island, bank) / BASIS - risk

    # --- 6. 預金金利と利ざや -------------------------------------------------------------

    @staticmethod
    def _update_rates(island: IslandState, ctx: StageContext, lent: dict[str, list[int]]) -> None:
        config = ctx.config
        settings = config.get("banking")
        step = to_basis(settings["rate_step"])
        policy = island.policy.policy_rate
        low, high = (to_basis(v) for v in settings["margin_range"])
        weighted = total = 0
        for bank in banks.bank_list(island):
            f = banks.facility_of(island, bank)
            if f is None:
                continue
            deposits = banks.deposits_of(island, bank)
            # 預金金利: 目安（政策金利 − deposit_spread）へ近づけ、手元の流動性が足りなければ
            # 上げる。流動性は準備預金の余りと国債の額面（流通市場ですぐ売れる。回5 から）
            target = max(0, policy - to_basis(settings["deposit_spread"]))
            liquid = banks.excess_reserves(island, config, bank) + banks.bonds_held(island, bank)
            liquidity = liquid / deposits if deposits else 1.0
            if liquidity < settings["liquidity_target"]:
                target = policy
            if deposits < f.economy.get("deposit_goal", 0):
                target = policy  # 開業したばかりの銀行は、目当ての預金が集まるまで高い金利で集める
            else:
                f.economy.pop("deposit_goal", None)
            rate = f.economy.get("deposit_rate", island.policy.deposit_rate)
            rate = min(rate + step, target) if rate < target else max(rate - step, target)
            f.economy["deposit_rate"] = max(0, min(policy, rate))
            # 利ざや: 体力が理由で断った銀行は上げ、貸せる余裕があるのに貸さなかった銀行は下げる
            margin = f.economy.get("margin", to_basis(settings["margin"]))
            given, refused = lent.get(bank, [0, 0])
            if refused > 0:
                margin += step
            elif given == 0:
                margin -= step
            f.economy["margin"] = max(low, min(high, margin))
            weighted += f.economy["deposit_rate"] * deposits
            total += deposits
        if total > 0:
            island.policy.deposit_rate = weighted // total


# --- フェーズ2-1 の島の立て直し ----------------------------------------------------


def upgrade(island: IslandState, ctx: StageContext) -> None:
    """フェーズ2-1 から続く島の金融を、フェーズ2-2 の形にする（1度だけ）。

    すでに債務超過の銀行は、自己資本が預金の banking.capital_ratio になるまで出資して立て直す。
    民間銀行は資産を持つ層が出せるだけ出し、残りと国営銀行の分は政府が出す（足りなければ国債を出す）。
    """
    from hakoniwa_core.modules.failures import _government_pays

    finance = island.economy.finance
    if finance.get("version", 0) >= banks.FINANCE_VERSION:
        return
    finance["version"] = banks.FINANCE_VERSION
    config = ctx.config
    ratio = to_basis(config.get("banking.capital_ratio"))
    for bank in banks.bank_list(island):
        f = banks.facility_of(island, bank)
        worth = banks.net_worth(island, config, bank, ctx.turn)
        if f is None or worth >= 0:
            continue
        need = part(banks.deposits_of(island, bank), ratio) - worth
        paid = 0
        if f.owner != OWNER_STATE and OWNERS in island.economy.households:
            owners = Payer(household(OWNERS))
            paid = min(need, funds.available(island, owners))
            if paid > 0:
                funds.pay(island, owners, bank, paid, "capital_injection")
                ledger.create(
                    island, household(OWNERS), ledger.EQUITY, bank, paid, "capital_injection"
                )
        public = _government_pays(island, ctx, bank, need - paid, "capital_injection")
        if public > 0:
            ledger.create(island, ledger.GOV, ledger.EQUITY, bank, public, "capital_injection")
        island.log.append(
            LogEntry("bank_recapitalized", {"x": f.x, "y": f.y, "amount": paid + public})
        )


# --- 命令 -------------------------------------------------------------------------

ENTRY = ("free", "license", "closed")


def check_bank_policy(island: IslandState, payload: dict[str, Any], defs: Defs) -> None:
    if "entry" not in payload and "deposit_insurance" not in payload:
        raise OrderFailed("reason_invalid_payload")
    if payload.get("entry") is not None and payload["entry"] not in ENTRY:
        raise OrderFailed("reason_invalid_payload")
    regime = defs.regimes.get(island.regime.get("economy", ""), {})
    if payload.get("entry") in ("free", "license") and regime.get("owner") == OWNER_STATE:
        raise OrderFailed("reason_planned_economy")


def set_bank_policy(island: IslandState, payload: dict[str, Any], ctx: StageContext) -> None:
    """民間銀行の参入（自由・許可制・禁止）と、預金保護の上限額（-1 で無制限）を決める。"""
    policy = island.policy
    if "entry" in payload:
        policy.bank_entry = payload["entry"]
    if "deposit_insurance" in payload:
        policy.deposit_insurance = int(payload["deposit_insurance"])
    island.log.append(
        LogEntry(
            "bank_policy_set",
            {
                "entry": f"bank_entry_{entry_policy(island, ctx)}",
                "insurance": policy.deposit_insurance,
            },
        )
    )


def entry_policy(island: IslandState, ctx: StageContext) -> str:
    """民間銀行の参入の政策（決めていなければ経済体制の既定）。"""
    if island.policy.bank_entry:
        return island.policy.bank_entry
    regime = ctx.defs.regimes.get(island.regime.get("economy", ""), {})
    return str(regime.get("bank_entry", "closed"))


def check_bank_license(island: IslandState, payload: dict[str, Any], defs: Defs) -> None:
    regime = defs.regimes.get(island.regime.get("economy", ""), {})
    if regime.get("owner") == OWNER_STATE:
        raise OrderFailed("reason_planned_economy")
    if (island.policy.bank_entry or regime.get("bank_entry", "closed")) == "closed":
        raise OrderFailed("reason_bank_entry_closed")


def grant_bank_license(island: IslandState, payload: dict[str, Any], ctx: StageContext) -> None:
    """民間銀行の免許を出す（参入と撤退の段で、空いたオフィス街があれば民間銀行が開業する）。"""
    island.economy.finance["bank_license"] = True
    island.log.append(LogEntry("bank_license_granted", {}))


def register(registry: Registry) -> None:
    registry.add_stage(Banking())
    registry.add_formula("loan_rate", banks.loan_rate)
    registry.add_order(
        OrderHandler("set_bank_policy", execute=set_bank_policy, check=check_bank_policy)
    )
    registry.add_order(
        OrderHandler("grant_bank_license", execute=grant_bank_license, check=check_bank_license)
    )
