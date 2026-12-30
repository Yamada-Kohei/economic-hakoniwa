"""破綻の段（フェーズ2-2）: 返済の遅れが続いた施設の倒産と、銀行の破綻・破綻処理。

施設の倒産（計画経済の島では起きない）: 融資の返済が loans.arrears_limit ターン続けて遅れた施設は倒
産する。預金は貸し手に借入の割合で返し、返しきれない分は貸し手の損失（貸し倒れ）、出資は 0 に
なる。施設はいちばん多く貸していた銀行が差し押さえ（economy["foreclosed"]）、管財人として働き手と
操業目標をそのまま引き継いで動かしながら、帳簿の設備の値打ちの firms.foreclosure_price から売り値を
下げて売りに
出す（FM-59。2026-11-10。economy/receivership.py。買うのは資本家階級か、国有化する政府。参入と撤退の
段）。閉鎖の途中で倒産した施設は動かさない。

銀行の破綻: 自己資本がマイナスになった銀行と、資金繰りが破綻した銀行（中央銀行の段）は破綻し、新しい
融資と預金の受け入れを止める。プレイヤーは命令 resolve_bank で処理を選ぶ（行政力を使わない）。次の
ターンまでに選ばれなければ「引き継ぎ」、引き継いでも自己資本比率が規制の値を下回らない銀行がなければ
「救済」にする。

返ってこないおそれの大きい融資は、破綻処理では安く見る（返済が遅れているか借り手が倒産した融資は 0、
借り手が動いていない融資は額面の banking.liquidation_price）。

- 救済: 政府が自己資本を「融資 ×（規制の値 + banking.risk_buffer）」と「預金 ×
  banking.capital_floor」の大きい方まで（準備預金が、最低限と次のターンの職員の賃金に足りなければ、
  その分も）注入し、銀行は国営銀行として残る（融資の少ない銀行が、次の貸し倒れですぐまた破綻しない
  ように）。
- 引き継ぎ: 預金・融資・国債・銀行間の貸し借りを、健全な銀行のうち預金の最も多い銀行（引き継いでも
  自己資本比率が規制の値を下回らない銀行があれば、そのうち預金の最も多い銀行）に移す。危ない融資を
  安く見た分は、預金保険から引き継ぐ銀行に渡る（後で貸し倒れても引き継いだ銀行が倒れないように）。
- 清算: 融資をすべて額面の banking.liquidation_price で健全な銀行に売ったとして損失を数え、引き継ぎ
  と同じく移す（安く買えた分は買った銀行の得になる）。

引き継ぎと清算の損失（資産が負債に足りない分）は、保護されない預金（銀行ごとに上限額を超えた分）と、
破綻した銀行に貸していた銀行の貸し出しが、同じ割合で負う（破綻が連鎖することがある）。それでも足りない
分は政府が払う（預金保険）。政府のお金が足りなければ国債を出し、それでも足りなければ保護される預金も削る。

引き継ぐ健全な銀行がない島（銀行が1つなど）で引き継ぎか清算を選ぶと、政府が銀行を引き取り、出資を
消して、損失を同じ順番（保護されない預金と銀行間の貸し手、預金保護、保護される預金）で負わせて立て直す
（resolve_in_place）。

救済と預金保護に国庫から出すのは、次のターンの優先度の高い支払いを残した額まで（rescue_room）。
救済で債務超過を埋めきれなければ、残りは預金の切り捨てで埋める。国庫から出したターンは、処理の後に
国債の段と同じく、次のターンの支出の分まで国債を出して国庫を戻す（Bonds.top_up）。
"""

from __future__ import annotations

from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger, stock
from hakoniwa_core.dates import TURNS_PER_YEAR as YEAR
from hakoniwa_core.defs import Defs
from hakoniwa_core.economy import (
    SEIZED,
    Payer,
    arrears,
    banks,
    books,
    companies,
    debt,
    facility_entity,
    funds,
    owner_entity,
    receivership,
    services,
    shares,
)
from hakoniwa_core.modules.banking import is_planned
from hakoniwa_core.registry import IslandStage, OrderFailed, OrderHandler, Registry
from hakoniwa_core.state import OWNER_STATE, Facility, IslandState, LogEntry
from hakoniwa_core.trade import closed, traders
from hakoniwa_core.trade import orders as ship_orders
from hakoniwa_core.turn.context import StageContext
from hakoniwa_core.units import part, to_basis

BAILOUT = "bailout"
TRANSFER = "transfer"
LIQUIDATION = "liquidation"
METHODS = (BAILOUT, TRANSFER, LIQUIDATION)


class Failures(IslandStage):
    name = "failures"

    def run_island(self, island: IslandState, ctx: StageContext) -> None:
        if not island.has_economy:
            return
        if not is_planned(ctx.defs, island):
            for f in sorted(island.facilities, key=lambda f: f.id):
                # 商業・サービス業は小さな店の集まりなので、まとめて倒産させない（バランス調整）
                if "foreclosed" in f.economy or services.is_services(ctx.config, f):
                    continue
                entity = facility_entity(f.id)
                limit = ctx.config.get("loans.arrears_limit")
                # 倒れるのは返済の遅れが限度に届いた施設だけで、貸し手はその施設（借入の担保）だけを
                # 差し押さえる。同じ企業のほかの施設の借入は早めない（FM-65。前は FM-40 の
                # クロスデフォルトで、同じ企業の借入のある施設もみな倒れていた）
                if any(x.arrears >= limit for x in banks.loans_by_borrower(island, entity)):
                    bankrupt(island, ctx, f)
        before = funds.government_money(island)  # 政府の預金からの引き出しは使った額に数えない
        spent = dict(funds.spent(island))  # 救済の前の支出（救済の額は次のターンの見込みでない）
        resolved = self._resolve(island, ctx)
        if funds.government_money(island) < before:
            # 救済と預金保護で国庫から出したら、国債の段と同じく次のターンの支出の分を発行で戻す
            # （戻さないと、次のターンの教育費などが払えず、学校が止まる）
            from hakoniwa_core.modules.bonds import Bonds

            Bonds().top_up(island, ctx, spent)
        if resolved:
            # 救済と預金保護のために出した国債を、国債の段で取った統計（中央銀行の保有と引き受け）に
            # 足す（取り直さないと、そのターンの統計から抜けていた）
            from hakoniwa_core.modules.bonds import Bonds

            Bonds.record_stats(island)
        if not is_planned(ctx.defs, island):
            mergers(island, ctx)
        for bank in banks.active_banks(island):
            f = banks.facility_of(island, bank)
            assert f is not None
            worth = banks.net_worth(island, ctx.config, bank, ctx.turn)
            if worth < 0 or f.economy.get("liquidity_failure") == ctx.turn:
                reason = "capital" if worth < 0 else "liquidity"
                f.economy["failed"] = ctx.turn
                f.economy["failed_reason"] = reason  # 画面もログと同じわけを出す
                island.log.append(
                    LogEntry(f"bank_failed_{reason}", {"x": f.x, "y": f.y, "facility": f.kind})
                )
                stats = island.stats
                stats["banks.failed"] = stats.get("banks.failed", 0) + 1
        island.stats["banks"] = len(banks.bank_list(island))

    @staticmethod
    def _resolve(island: IslandState, ctx: StageContext) -> bool:
        """破綻した銀行を処理する。1つでも処理したかを返す。"""
        orders: dict[str, str] = island.economy.finance.pop("resolve", {})
        resolved = False
        for bank in banks.bank_list(island):
            f = banks.facility_of(island, bank)
            if f is None or f.economy.get("failed") is None:
                continue
            method = orders.get(bank)
            if method is None and f.economy["failed"] >= ctx.turn:
                continue  # このターンに破綻した: 次のターンまでプレイヤーの命令を待つ
            others = [b for b in banks.healthy_banks(island, ctx.config, ctx.turn) if b != bank]
            able = [b for b in others if _can_absorb(island, ctx, b, bank)]
            if method is None:
                method = TRANSFER if able else BAILOUT
            resolved = True
            if method == BAILOUT:
                bailout(island, ctx, bank)
            elif not others:  # 引き継ぐ銀行がない: 政府が引き取り、預金の切り捨てで立て直す
                resolve_in_place(island, ctx, bank)
            else:
                target = (able or others)[0]
                transfer(island, ctx, bank, target, liquidation=method == LIQUIDATION)
        return resolved


def _can_absorb(island: IslandState, ctx: StageContext, target: str, bank: str) -> bool:
    """target が bank の融資を引き継いでも、自己資本比率が規制の値を下回らないか。"""
    worth = banks.net_worth(island, ctx.config, target, ctx.turn)
    loans = banks.loans_of(island, target) + banks.loans_of(island, bank)
    return loans <= 0 or worth >= banks.regulatory(ctx.config) * loans


# --- 施設の倒産 -------------------------------------------------------------------


def bankrupt(island: IslandState, ctx: StageContext, f: Facility, run: bool | None = None) -> None:
    """施設を倒産させ、いちばん多く貸していた銀行が差し押さえる。

    施設の預金は、未払い賃金 → 未払いの税 → 貸し手（借入の割合）の順に払い、返しきれない借入は
    貸し倒れにする（回3。Codex E24）。払いきれなかった請求は差し押さえの記録（claims）に残し、後で
    設備が売れたときや取り壊したときに同じ順で分ける（distribute）。

    施設は止めず、差し押さえた銀行が管財人として、働き手と操業目標をそのまま引き継いで動かしながら
    売りに出す（FM-59。2026-11-10。economy/receivership.py）。閉鎖の途中で倒産した施設（run が偽。
    指定がなければ閉鎖の途中かで決める）は、採算が合わないから閉じた施設なので動かさない。
    """
    if run is None:
        run = "closing" not in f.economy
    entity = facility_entity(f.id)
    arrears.settle(island, Payer(entity))
    loans = sorted(banks.loans_by_borrower(island, entity), key=lambda x: x.id)
    owed = {x.id: banks.outstanding(island, x) for x in loans}
    total = sum(owed.values())
    money = ledger.money(island, entity)
    paid = 0
    for i, loan in enumerate(loans):
        share = money - paid if i == len(loans) - 1 else money * owed[loan.id] // max(1, total)
        share = min(share, owed[loan.id])
        banks.repay(island, loan, share)
        paid += share
    lender_totals: dict[str, int] = {}
    lost: dict[str, int] = {}
    for loan in loans:
        lender_totals[loan.lender] = lender_totals.get(loan.lender, 0) + owed[loan.id]
        left = banks.outstanding(island, loan)
        lost[loan.lender] = lost.get(loan.lender, 0) + left
        banks.write_off(island, loan, left)
    banks.drop_settled(island)
    claims = arrears.write_off(island, entity)
    claims[arrears.LOANS] = {b: v for b, v in sorted(lost.items()) if v > 0}
    refunds = ship_orders.claims_on_bankruptcy(f)  # 造船所の返しきれない前注文の前払い（FX-60）
    if refunds:
        claims[arrears.ORDERS] = refunds
    left = ledger.money(island, entity)
    owner = owner_entity(f)
    ledger.pay(island, entity, owner, left, "equity_return")
    cancel_equity(island, entity)
    lender = max(lender_totals, key=lambda b: (lender_totals[b], b)) if lender_totals else None
    number = companies.private_firm_of(island, f)
    if number is not None:  # 倒産を出した企業は、しばらく融資の実績がないとみる（FM-65）
        rec = companies.record(island, number)
        assert rec is not None
        rec[companies.DEFAULTED] = ctx.turn
    book = banks.book_capital(f)
    f.economy[SEIZED] = {
        "bank": lender,
        "since": ctx.turn,
        "price": receivership.first_price(ctx.config, book),
        "book": book,  # 売り値のもと（差し押さえの間も減価償却で帳簿の値打ちは減るので覚えておく）
        "claims": claims,
        "owner": owner,
        "run": run,
    }
    companies.leave(island, f)
    f.ext.pop(fac.PAUSED, None)  # 国の休止（FM-102）は終わり、管財人が動かしながら売る
    # 撤退の数え（動かない・赤字）は管財人のもとで数え直す。融資の審査と買い手の値踏みに使う稼ぎの
    # 記録も、管財人のもとの稼ぎから取り直す
    for key in ("unpaid", "arrears_months", "closing", receivership.SALE_BOOK, "idle_turns"):
        f.economy.pop(key, None)
    for key in ("loss_streak", "ebitda", traders.MARGINS):
        f.economy.pop(key, None)
    if run:
        receivership.fund(island, ctx, f)  # 次のターンの賃金と仕入れの分を、差し押さえた銀行が貸す
    else:
        f.economy["target"] = 0
        f.workers = 0
    island.log.append(LogEntry("facility_bankrupt", fac.where(f)))
    stats = island.stats
    stats["firms.bankrupt"] = stats.get("firms.bankrupt", 0) + 1


def cancel_equity(island: IslandState, entity: str) -> None:
    """entity への出資をすべて消す（持ち主の損）。"""
    suffix = f"/{ledger.EQUITY}/{entity}"
    for name, value in sorted(island.accounts.items()):
        if name.endswith(suffix) and not ledger.is_issued(name) and value > 0:
            holder = ledger.parse(name)[0]
            ledger.cancel(island, holder, ledger.EQUITY, entity, value, "equity_loss")


def distribute(
    island: IslandState, payer: str, amount: int, seized: dict[str, Any], kind: str
) -> None:
    """差し押さえた施設のお金や売却の代金 amount を、payer から決まった順（未払い賃金 → 未払いの
    税 → 貸し手の割合）で払い、余りを元の持ち主に返す（回3。Codex E24）。差し押さえの記録に請求が
    ない（回3 より前に倒産した）施設は、前と同じく差し押さえた銀行に払う。"""
    if amount <= 0:
        return

    def to_lender(bank: str, value: int) -> None:
        if banks.is_failed(island, bank):
            ledger.pay(island, payer, ledger.GOV, value, kind)
            return
        ledger.pay(island, payer, bank, value, kind)
        books.add(island, banks.bank_number(bank), books.WRITE_OFF, -value)

    claims = seized.get("claims")
    bank = seized.get("bank")
    if claims is None:
        if bank:
            to_lender(bank, amount)
        else:
            ledger.pay(island, payer, ledger.GOV, amount, kind)
        return
    left = arrears.pay_claims(island, payer, amount, claims, to_lender)
    if left > 0:
        ledger.pay(island, payer, seized.get("owner") or ledger.GOV, left, "equity_return")


def close_foreclosure(
    island: IslandState, f: Facility, pool: int | None = None, kind: str = "foreclosure_recovery"
) -> dict[str, Any]:
    """差し押さえを終え、施設のお金のうち pool（指定がなければ全部。売れたときは、施設の預金と
    買い手が払い込んだ売り値の和）を分ける。管財人の運転資金（BK-50）を先に返し、返しきれなければ
    貸し手の損にして、残りを決まった順（未払い賃金 → 未払いの税 → 貸し手）で分ける（distribute）。
    差し押さえの後にたまった未払い賃金と税も、同じ請求に足して分ける。取り壊す施設（pool の指定が
    ない）に外貨が残っていれば、売れたときに渡す先として、残った請求と持ち主を書き残す
    （trade/closed.py。FX-116）。差し押さえの記録を返す。"""
    entity = facility_entity(f.id)
    seized = f.economy.get(SEIZED) or {}
    sold = pool is not None
    if pool is None:
        pool = ledger.money(island, entity)
    if isinstance(seized, dict) and seized:
        receivership.claims_since(island, f, seized)
        # 歯止め（BK-56）で先に償却した元金と未収の利子があれば、それも前からの請求より先に返す
        # （なければ前のまま receivership.repay）。決算の後の段なので、戻りは次の月の損益に入れる
        pool -= receivership.settle(island, f, pool, late=True)
        receivership.write_off(island, f)
    f.economy.pop(SEIZED, None)
    distribute(island, entity, min(pool, ledger.money(island, entity)), seized, kind)
    # 売っても取り壊しても返しきれなかった借入は、元の持ち主の企業への担保のない債権にする
    # （FM-65。工場ごとの担保の融資の担保割れの不足は会社への債権になる）
    owner = seized.get("owner") if isinstance(seized, dict) else None
    loans = (seized.get("claims") or {}).get(arrears.LOANS, {}) if isinstance(seized, dict) else {}
    if owner and companies.is_firm(owner) and loans:
        companies.owe(island, companies.number_of(owner), loans)
        loans = {}  # 会社への債権に替わった分は、会社が返す
    if not sold:
        claims = seized.get("claims") if isinstance(seized, dict) else None
        closed.leave(island, f, owner or ledger.GOV, {**(claims or {}), arrears.LOANS: loans})
    return seized


# --- 銀行の破綻処理 ---------------------------------------------------------------


def rescue_room(island: IslandState, ctx: StageContext) -> int:
    """国庫から銀行の救済と預金保護に出せる額。

    救済は支出の項目の外なので、次のターンの優先度の高い支払い（fiscal.payment_order で
    fiscal.rescue_after の入った組までの項目の、このターンに使った額と、次のターンの国債の利払い）を
    国庫に残す。残さないと、国債の不履行の後のように、救済が毎ターン国庫を空にして公務員を雇えず、
    利払いもできずに不履行が続く。
    """
    from hakoniwa_core.economy import BONDS
    from hakoniwa_core.economy.debt import due

    fiscal = ctx.config.get("fiscal")
    order = funds.groups(fiscal["payment_order"])
    last = fiscal.get("rescue_after")
    ends = [i for i, group in enumerate(order) if last in group]
    items = [item for group in order[: ends[0] + 1] for item in group] if ends else []
    spent = funds.spent(island)
    keep = sum(spent.get(item, 0) for item in items if item != BONDS)
    if BONDS in items:
        keep += due(island, ctx.turn + 1, redemptions=False)
    margin = to_basis(fiscal["reserve_margin"])
    keep += part(keep, margin)
    return max(0, funds.available(island, Payer(ledger.GOV)) - keep)


def _government_pays(
    island: IslandState, ctx: StageContext, target: str, amount: int, kind: str
) -> int:
    """政府が target に amount を払う（国庫に出せる額が足りなければ国債を出す）。払えた額を返す。"""
    from hakoniwa_core.modules.bonds import Bonds

    if amount <= 0:
        return 0
    short = amount - rescue_room(island, ctx)
    if short > 0:
        Bonds().raise_funds(island, ctx, short, "bonds_issued")
    paid = min(amount, rescue_room(island, ctx))
    funds.pay(island, Payer(ledger.GOV), target, paid, kind)
    return paid


def _cut_deposit(island: IslandState, bank: str, entity: str, amount: int) -> None:
    ledger.post(
        island,
        ledger.issued(bank, ledger.DEPOSIT),
        ledger.account(entity, ledger.DEPOSIT, bank),
        amount,
        "deposit_cut",
    )


def _cut_uninsured(island: IslandState, bank: str, loss: int) -> int:
    """損失 loss を、保護されない預金（預金者ごとに上限額を超えた分）と、bank に貸していた銀行の
    貸し出しが同じ割合で負う（破綻が連鎖することがある）。削った額を返す。"""
    if loss <= 0:
        return 0
    depositors = banks.depositors_of(island, bank)
    uninsured = {e: v - banks.layer_deposit_insured(island, e, v) for e, v in depositors.items()}
    lenders = {
        ledger.parse(name)[0]: value
        for name, value in sorted(island.accounts.items())
        if ledger.parse(name)[1:] == (ledger.INTERBANK, bank) and value > 0
    }
    exposed = sum(uninsured.values()) + sum(lenders.values())
    if exposed <= 0:
        return 0
    ratio = min(1.0, loss / exposed)
    total = 0
    for entity, amount in sorted(uninsured.items()):
        cut = int(amount * ratio)
        if cut > 0:
            _cut_deposit(island, bank, entity, cut)
            total += cut
    for lender, amount in sorted(lenders.items()):
        cut = int(amount * ratio)
        if cut > 0:
            ledger.cancel(island, lender, ledger.INTERBANK, bank, cut, "interbank_loss")
            books.add(island, banks.bank_number(lender), books.WRITE_OFF, cut)
            total += cut
    return total


def _cut_all(island: IslandState, bank: str, amount: int) -> int:
    """政府も払えない損失 amount を、残りの預金（保護される分も）から額の割合で削る。"""
    if amount <= 0:
        return 0
    remaining = banks.depositors_of(island, bank)
    total = sum(remaining.values())
    done = 0
    for entity, value in sorted(remaining.items()):
        cut = min(value, -(-amount * value // max(1, total)))
        cut = min(cut, amount - done)
        if cut > 0:
            _cut_deposit(island, bank, entity, cut)
            done += cut
    return done


def _bail_in(island: IslandState, bank: str, hole: int) -> int:
    """国庫で埋めきれない債務超過 hole を、預金の切り捨てで埋める（保護されない預金と銀行間の
    貸し手から、足りなければ保護される預金も）。削った額を返す。"""
    cut = _cut_uninsured(island, bank, hole)
    return cut + _cut_all(island, bank, hole - cut)


def bailout(island: IslandState, ctx: StageContext, bank: str) -> None:
    """救済: 政府が自己資本を目安（banks.capital_target）まで注入し、国営銀行として残す
    （返ってこないおそれの大きい融資は安く見る。banks.impaired_discount）。

    国庫に出せる額（rescue_room）と国債で集めた額で債務超過を埋めきれなければ、残りは預金の
    切り捨てで埋める（債務超過のまま残して、次のターンにまた破綻しないように）。
    """
    f = banks.facility_of(island, bank)
    assert f is not None
    config = ctx.config
    worth = banks.net_worth(island, config, bank, ctx.turn)
    worth -= banks.impaired_discount(island, config, bank)
    want = banks.capital_target(island, config, bank) - worth
    want = max(0, want) + _liquidity_need(island, ctx, f)
    cancel_equity(island, bank)
    paid = _government_pays(island, ctx, bank, want, "bank_bailout")
    if paid > 0:
        ledger.create(island, ledger.GOV, ledger.EQUITY, bank, paid, "bank_bailout")
    cut = _bail_in(island, bank, -(worth + paid))
    f.owner = OWNER_STATE
    for key in ("failed", "failed_reason", "liquidity_failure"):
        f.economy.pop(key, None)
    island.log.append(LogEntry("bank_bailed_out", {"x": f.x, "y": f.y, "amount": paid}))
    if cut > 0:
        island.log.append(LogEntry("bank_bailed_in", {"x": f.x, "y": f.y, "cut": cut}))


def _liquidity_need(island: IslandState, ctx: StageContext, f: Facility) -> int:
    """立て直した銀行の準備預金に入れる額: 最低限に足りない分と、次のターンの職員の賃金の分。
    預金のない銀行を救済しても、次のターンに賃金を払うと準備預金が足りなくなり、資金繰りでまた
    破綻していた（試し遊び4回目）。"""
    bank = ledger.bank_entity(f.id)
    wage = f.economy.get("wage") or island.economy.average_wage
    payroll = banks.staff_wanted(island, ctx.config, ctx.defs, f) * wage
    return max(0, payroll - banks.excess_reserves(island, ctx.config, bank))


def _insured(paid: int, deposits: int) -> int:
    """政府が損失の穴埋めに出した paid のうち、預金を守った分（預金保護）。

    銀行の資産は、先に預金のほかの借り入れ（中央銀行からなど）に充てると見て、政府のお金は
    残った預金 deposits（保護されない分を削った後）までを預金保護に数える。穴が預金より大きく、
    政府がほかの借り入れまで肩代わりした分は、bank_debts_covered の文で別に出す（預金 0 の銀行を
    清算すると、画面の預金と合わない「預金保護」が出ていた）。"""
    return min(paid, deposits)


def _log_debts_covered(island: IslandState, f: Facility, amount: int) -> None:
    if amount > 0:
        island.log.append(LogEntry("bank_debts_covered", {"x": f.x, "y": f.y, "amount": amount}))


def resolve_in_place(island: IslandState, ctx: StageContext, bank: str) -> None:
    """引き継ぐ銀行のない島の引き継ぎ・清算: 政府が銀行を引き取り、出資を消して、損失を保護され
    ない預金と銀行間の貸し手、預金保護（国庫）、保護される預金の順に負わせて立て直す。準備預金が
    最低限と次のターンの職員の賃金に足りなければ、その分も政府が出資する。救済と違い、自己資本の
    目安までは入れない。"""
    f = banks.facility_of(island, bank)
    assert f is not None
    config = ctx.config
    worth = banks.net_worth(island, config, bank, ctx.turn)
    worth -= banks.impaired_discount(island, config, bank)
    loss = max(0, -worth)
    cancel_equity(island, bank)
    cut = _cut_uninsured(island, bank, loss)
    cover = loss - cut
    paid = _government_pays(island, ctx, bank, cover, "deposit_insurance")
    deposits = banks.deposits_of(island, bank)
    cut += _cut_all(island, bank, cover - paid)
    injected = _government_pays(island, ctx, bank, _liquidity_need(island, ctx, f), "bank_bailout")
    if injected > 0:
        ledger.create(island, ledger.GOV, ledger.EQUITY, bank, injected, "bank_bailout")
    f.owner = OWNER_STATE
    for key in ("failed", "failed_reason", "liquidity_failure"):
        f.economy.pop(key, None)
    insured = _insured(paid, deposits)
    island.log.append(
        LogEntry(
            "bank_resolved_in_place",
            {"x": f.x, "y": f.y, "cut": cut, "insurance": insured + injected},
        )
    )
    _log_debts_covered(island, f, paid - insured)


def transfer(
    island: IslandState, ctx: StageContext, bank: str, target: str, liquidation: bool
) -> None:
    """引き継ぎ・清算: 損失を保護されない預金と銀行間の貸し手が負い、残りを政府が払って、
    すべてを target に移す。"""
    config = ctx.config
    f = banks.facility_of(island, bank)
    assert f is not None
    worth = banks.net_worth(island, config, bank, ctx.turn)
    if liquidation:
        discount = 1 - config.get("banking.liquidation_price")
        worth -= int(banks.loans_of(island, bank) * discount)
    else:
        worth -= banks.impaired_discount(island, config, bank)
    loss = max(0, -worth)
    cut_total = _cut_uninsured(island, bank, loss)
    cover = max(0, loss - cut_total)
    paid = _government_pays(island, ctx, bank, cover, "deposit_insurance")
    deposits = banks.deposits_of(island, bank)
    cut_total += _cut_all(island, bank, cover - paid)  # 政府も払えない分は、残りの預金から削る
    cancel_equity(island, bank)
    _absorb(island, ctx, f, bank, target)
    kind = "bank_liquidated" if liquidation else "bank_transferred"
    t = banks.facility_of(island, target)
    insured = _insured(paid, deposits)
    island.log.append(
        LogEntry(
            kind,
            {
                "x": f.x,
                "y": f.y,
                "to_x": t.x if t else -1,
                "to_y": t.y if t else -1,
                "cut": cut_total,
                "insurance": insured,
            },
        )
    )
    _log_debts_covered(island, f, paid - insured)


def _absorb(island: IslandState, ctx: StageContext, f: Facility, bank: str, target: str) -> None:
    """bank（施設 f）のすべてを target に移し、bank の施設をなくす（引き継ぎ・清算・合併）。"""
    _move_everything(island, bank, target)
    fac.vacate(island, f)
    island.economy.banks.remove(f.id)
    for entity, number in list(island.economy.deposit_bank.items()):
        if number == f.id:
            island.economy.deposit_bank[entity] = banks.bank_number(target)
    stock.move_to_warehouse(f.stock, island.warehouse, ctx.turn, ctx.defs.goods)
    book = island.economy.finance.get("bond_book", {})
    if bank in book:
        book[target] = book.get(target, 0) + book.pop(bank)
    debt.move_costs(island, bank, target)


# --- 銀行の合併（回7 後半） -----------------------------------------------------------

MERGED = "bank_merged"  # economy.finance: 最後に銀行が合併したターン


def _year_profit(f: Facility) -> int | None:
    """銀行の直近 1 年の利益（記録が 1 年に満たなければ None）。"""
    profits = f.economy.get("profits") or []
    return sum(profits) if len(profits) >= YEAR else None


def mergers(island: IslandState, ctx: StageContext) -> None:
    """弱った銀行を、健全な銀行が破綻の前に引き取る（救済合併。回7 後半）。

    中央銀行を独立させた島で、金利 0 に近い間に小さな銀行が利ざやの赤字を重ね、そこへ取り付けが
    来て破綻していた（測り。シリコンバレー銀行の型）。現実には、弱った銀行は破綻の前にほかの銀行に
    引き取られることが多い（日本の地方銀行の再編、米国の当局の仲介する合併）。

    弱った銀行: 直近 1 年の利益がマイナスで、自己資本比率が「規制 + banking.risk_buffer」を下回り、
    危ない融資を安く見た後の自己資本（株主に払う値段）がまだプラス。引き取る銀行: 同じ持ち主の
    区分（民営どうし・国営どうし）で、直近 1 年の利益がプラスで、引き取った後も自己資本比率が
    「規制 + banking.risk_buffer」以上で、株主に払った後の準備預金が合わせた預金の最低限に足りる
    銀行（預金の多い順）。引き取る銀行は値段を株主に払い、預金・融資・国債などすべてを引き継ぐ。
    1 ターンに 1 つまで。引き取る銀行がなければ今のまま（破綻すれば破綻処理の道）。"""
    config = ctx.config
    line = banks.regulatory(config) + config.get("banking.risk_buffer")
    for bank in banks.active_banks(island):
        f = banks.facility_of(island, bank)
        assert f is not None
        profit = _year_profit(f)
        if profit is None or profit >= 0:
            continue
        if banks.capital_ratio(island, config, bank, ctx.turn) >= line:
            continue
        price = banks.net_worth(island, config, bank, ctx.turn)
        price -= banks.impaired_discount(island, config, bank)
        if price <= 0:
            continue  # 引き取れば損をする: 破綻処理の道
        for target in banks.healthy_banks(island, config, ctx.turn):
            t = banks.facility_of(island, target)
            if target == bank or t is None or t.owner != f.owner:
                continue
            gain = _year_profit(t)
            if gain is None or gain <= 0:
                continue
            loans = banks.loans_of(island, target) + banks.loans_of(island, bank)
            if banks.net_worth(island, config, target, ctx.turn) < line * loans:
                continue
            reserves = banks.reserves_of(island, target) + banks.reserves_of(island, bank) - price
            need = banks.required_reserves(island, config, target)
            need += banks.required_reserves(island, config, bank)
            if reserves < need:
                continue
            merge(island, ctx, bank, target, price)
            return


def merge(island: IslandState, ctx: StageContext, bank: str, target: str, price: int) -> None:
    """target が bank を引き取る: 株主に price を払い（持ち分の割合で。株を売ったお金なので所得に
    数えない）、出資を消して、すべてを移す。"""
    f = banks.facility_of(island, bank)
    t = banks.facility_of(island, target)
    assert f is not None and t is not None
    suffix = f"/{ledger.EQUITY}/{bank}"
    holders = {
        ledger.parse(name)[0]: value
        for name, value in sorted(island.accounts.items())
        if name.endswith(suffix) and not ledger.is_issued(name) and value > 0
    }
    total = sum(holders.values())
    paid = 0
    for i, (holder, value) in enumerate(sorted(holders.items())):
        amount = price - paid if i == len(holders) - 1 else price * value // max(1, total)
        funds.pay(island, Payer(target), holder, amount, "bank_merger")
        paid += amount
    cancel_equity(island, bank)
    _absorb(island, ctx, f, bank, target)
    island.economy.finance[MERGED] = ctx.turn
    island.log.append(
        LogEntry(
            "bank_merged",
            {"x": f.x, "y": f.y, "to_x": t.x, "to_y": t.y, "price": paid},
        )
    )
    island.stats["banks.merged"] = island.stats.get("banks.merged", 0) + 1


def _move_everything(island: IslandState, bank: str, target: str) -> None:
    """bank の持ち物と、bank が出している持ち物（出資を除く）を target に移す。"""
    for entity, amount in banks.depositors_of(island, bank).items():
        ledger.move_deposit(island, entity, bank, target, amount, "bank_transfer")
    for name in sorted(island.accounts):
        value = island.accounts.get(name, 0)
        if value == 0:
            continue
        holder, item, issuer = ledger.parse(name)
        if item == ledger.ISSUED or item == ledger.RESERVE:
            continue
        if holder == bank:  # 銀行が持つ物（融資・国債・銀行間の貸し出し）
            if value > 0:
                ledger.post(
                    island, ledger.account(target, item, issuer), name, value, "bank_transfer"
                )
        elif (
            issuer == bank and item != ledger.EQUITY
        ):  # 銀行が出している物（銀行間・中央銀行の借り入れ）
            ledger.cancel(island, holder, item, bank, value, "bank_transfer")
            if holder != target:
                ledger.create(island, holder, item, target, value, "bank_transfer")
    for loan in island.loans:
        if loan.lender == bank:
            loan.lender = target
    shares.hand_over(island, bank, target)  # 担保で取った株の名簿も引き継ぐ（SM-20）
    for f in island.facilities:  # 差し押さえた施設の管財人も引き継ぐ（BK-50）
        seized = f.economy.get(SEIZED)
        if isinstance(seized, dict) and seized.get("bank") == bank:
            seized["bank"] = target
        for key in (receivership.WRITTEN, receivership.UNPAID):
            # 先に償却した元金と未収の利子の請求も引き継ぐ（BK-56）
            memo = seized.get(key) if isinstance(seized, dict) else None
            if memo and bank in memo:
                memo[target] = memo.get(target, 0) + memo.pop(bank)
    reserves = banks.reserves_of(island, bank)
    if reserves > 0:
        ledger.post(island, ledger.reserve(target), ledger.reserve(bank), reserves, "bank_transfer")
    elif reserves < 0:
        ledger.post(
            island, ledger.reserve(bank), ledger.reserve(target), -reserves, "bank_transfer"
        )
    # 銀行どうしの貸し借りが同じ銀行の中に入ったら消す
    own = ledger.balance(island, ledger.account(target, ledger.INTERBANK, target))
    if own > 0:
        ledger.cancel(island, target, ledger.INTERBANK, target, own, "bank_transfer")


# --- 命令 -------------------------------------------------------------------------


def check_resolve_bank(island: IslandState, payload: dict[str, Any], defs: Defs) -> None:
    f = island.facility_at(payload["x"], payload["y"])
    if f is None or defs.facilities[f.kind].get("category") != "finance":
        raise OrderFailed("reason_not_bank")
    if f.economy.get("failed") is None:
        raise OrderFailed("reason_bank_not_failed")
    if payload["method"] not in METHODS:
        raise OrderFailed("reason_invalid_payload")


def resolve_bank(island: IslandState, payload: dict[str, Any], ctx: StageContext) -> None:
    """破綻した銀行の処理（救済・引き継ぎ・清算）を選ぶ（このターンの破綻の段で行う）。"""
    f = island.facility_at(payload["x"], payload["y"])
    assert f is not None
    table = island.economy.finance.setdefault("resolve", {})
    table[ledger.bank_entity(f.id)] = payload["method"]
    island.log.append(
        LogEntry(
            "bank_resolution_chosen",
            {"x": f.x, "y": f.y, "method": f"resolution_{payload['method']}"},
        )
    )


def register(registry: Registry) -> None:
    registry.add_stage(Failures())
    registry.add_order(OrderHandler("resolve_bank", execute=resolve_bank, check=check_resolve_bank))
