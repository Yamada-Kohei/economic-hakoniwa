"""決算の段: 施設と銀行の損益、減価償却、補助金、法人税、配当と国庫への納付、中央銀行の納付。

損益（税の前）= 付加価値（売上 − 仕入れ − 電気代 − 運賃 + 在庫の増減）− 賃金 + 利子（受け取った利子
               − 払った利子）+ 補助金 − 関税（商社。フェーズ3-3）− 減価償却
銀行の損益 = 利子（融資・国債・準備預金・銀行間の受け取り − 預金・銀行間・中央銀行への支払い）
             − 職員の賃金 − 貸し倒れ ＋ 国債の実現損益
商社は、外貨を売ったときの為替の実現損益（受け取った自国通貨 − 外貨の帳簿の値打ち）も損益に入れ
ます。まだ売っていない外貨の評価損益は入れません（フェーズ3-1。hakoniwa_core/trade/money.py）。
在庫の増減は、損益では原価法・低価法で数えます（W-196）: 施設の作る物は「1単位の原価（変動費と設備の
傷み。economy/prices.py の unit_floor）とそのターンの値段の安い方」、仕入れた物はそのターンの値段。
作って売れていない物を売り値で数えてもうけにすると、建国の1ターン目に売れ残りのもうけに法人税と配当を
払った。GDP（economy/books.py）は、国の計算の決まりどおりそのターンの値段で数えます。輸送船は、値段の
上げ止め（FX-110）の働く島では、損益でも GDP でも海運業の払う一番高い値段まで（trade/ships.py）。
商社の荷（圏で買って運ぶ途中の荷を含む）は、trade.cargo_at_cost の gdp が入なら GDP を、profit が入
なら損益を、買った値段の増減で数え、差益は売れたターンに出します（FX-106。trade/traders.py の
cargo_changes）。売れ残りの処分（値下げの段の売りと廃棄）で出た損は、GDP からは引きません。

設備の傷み（回6。hakoniwa_core/economy/equipment.py）: 物を作る施設の設備をこの段で1ターン分傷ませ、
減価償却は「帳簿の設備の値打ち（設備の額 − 償却済み）× 傷んだ資材の値打ち ÷ 傷む前の設備の値打ち」
（今の値段で）にします。設備の額は、工事で払った額と直した代金の合計です。国営の施設の設備の割合が
equipment.notice を切ったら知らせます。設備を持たない施設（海運業の船・運送業のトラック・銀行など）
は、設備の額を firms.depreciation_turns ターンで均等に費用にします。

国債の時価の評価: 持ち手（銀行と中央銀行）ごとに「今の時価 − 前のターンの時価 − このターンに
買った代金 ＋ 売った代金と償還の額」が時価の変化です（国債の段の bond_flows）。そのうち、売った・
償還された・債務不履行で切り下げられた分の「受け取った額 − 取得原価」（実現損益。economy/debt.py の
released）だけを損益に入れ、残り（まだ売っていない評価損益の増減）は損益に入れません。法人税・配当・
中央銀行の納付には、売るまで回りません。銀行の自己資本は国債を時価で数えるので、金利が上がると
国債を多く持つ銀行の自己資本が減り、マイナスになれば破綻します。

補助金（命令 set_subsidy、予算の項目 subsidies から払う。足りなければ比例で減らす）:
- 生産補助: 品目か工業団地のマスを指定し、独立採算の施設の売上の決めた割合を払う。
- 救済補助: 施設を指定し、そのターンの赤字を埋める。
- 設備投資補助は、工事が済んだときに払う（工事の段）。
- 計画経済の島の国営の商社（独立採算）は、trade.planned_loss_cover が入なら、補助金を受けた後もまだ
  残る赤字（運賃・賃金・利子など）を、政府が貿易の項目から埋める（FX-133。traders.cover_loss）。

独立採算の施設と銀行は、利益に法人税（政策の税率。赤字は firms.loss_carry_turns ターン繰り越す）を払
い、税引き後の利益の firms.payout を持ち主に払います（民営は資産を持つ層への配当、国営は国庫への納
付）。手元の資金が次のターンの支払いの見込みの firms.cash_turns ターン分を超えたら、超えた分も払いま
す。払えるのは、手元の資金のうち支払いの見込みの firms.operating_turns ターン分を残した額までです。
trade.trader_keeps_capital が入なら、商社は元手（持ち主が出した仕入れのお金）も残します（FX-124）。
税引き後の利益が出なかったターンは払いません。銀行は、払った後も自己資本が目安（「融資 ×（規制の値 +
banking.risk_buffer）」と「預金 × banking.capital_floor」の大きい方）以上に残る分までしか払いませ
ん。国庫直轄の施設はお金がすべて国庫のものなので、損益を帳簿に残すだけです。国営の独立採算の施設が
firms.loss_notice_turns ターン続けて赤字なら、ログで知らせます（補助金・縮小・閉鎖はプレイヤーが選
ぶ）。

中央銀行の利益（国債と貸し出しの利子 − 準備預金の利子 ＋ 国債の実現損益）は全額を国庫に納めます。
損失は繰り越して、後の利益で埋めてから納めます。

ここで施設ごとの帳簿（FacilityBook）を作り、融資の審査に使う「利払い前の利益 ＋ 減価償却」の記録
（economy["ebitda"]）を残します。会計の形を変える命令 set_accounting もここです。
"""

from __future__ import annotations

from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger
from hakoniwa_core.dates import TURNS_PER_YEAR as YEAR
from hakoniwa_core.defs import Defs
from hakoniwa_core.economy import (
    OWNERS,
    STATE_FACILITIES,
    SUBSIDIES,
    Payer,
    arrears,
    banks,
    books,
    companies,
    count_subsidy,
    debt,
    entity_of,
    equipment,
    facility_entity,
    funds,
    is_bank,
    is_public_service,
    is_seized,
    is_self_supporting,
    owner_entity,
    power_fuel,
    producer_services,
    recycling,
    stocks,
)
from hakoniwa_core.economy import freight as freight_rates
from hakoniwa_core.economy import plan as planning
from hakoniwa_core.economy.households import add_income
from hakoniwa_core.economy.prices import unit_floor
from hakoniwa_core.economy.start import fund_facility, next_payments
from hakoniwa_core.modules.construction import close_accounts
from hakoniwa_core.registry import IslandStage, OrderFailed, OrderHandler, Registry
from hakoniwa_core.state import (
    ACCOUNTING_SELF,
    ACCOUNTING_TREASURY,
    OWNER_STATE,
    Facility,
    FacilityBook,
    IslandState,
    LogEntry,
)
from hakoniwa_core.trade import is_trader, ships, traders
from hakoniwa_core.turn.context import StageContext
from hakoniwa_core.units import money_of, part, to_basis


class Accounts(IslandStage):
    name = "accounts"

    def run_island(self, island: IslandState, ctx: StageContext) -> None:
        if not island.has_economy:
            return
        config = ctx.config
        prices = ships.stock_prices(island, ctx.defs, config)
        # GDP の在庫の増減: 国が値段を決めている財は、その値段と原価の安い方で数える（UI-136）
        changes = books.inventory_changes(
            island, planning.at_cost(island, ctx.defs, config, prices)
        )
        inventory = self._book_inventory(island, ctx)
        # 商社の荷は買った値段で数える。売れ残りの処分の損は、損益だけに出す（FX-106）
        if config.get("trade.cargo_at_cost.gdp"):
            changes.update(traders.cargo_changes(island, config, disposed=False))
        if config.get("trade.cargo_at_cost.profit"):
            inventory.update(traders.cargo_changes(island, config))
        island.scratch["inventory_changes"] = changes
        flows = books.facility_items(island)
        valuation, realized = self._valuation(island, ctx)
        rows: list[tuple[Facility, dict[str, int]]] = []
        late_fees = stocks.take_late(island)
        worn_total = 0
        spared_total = 0  # 保守（企業向けサービス）で防いだ傷みの値打ち
        conditions = []
        # 傷んだ設備の資材（鉄くずと都市鉱山が入のときだけ数える。FM-88）
        discarded: dict[str, int] | None = {} if recycling.enabled(config) else None
        for f in sorted(island.facilities, key=lambda f: f.id):
            if not f.built or fac.is_housing(config, f):
                continue
            items = dict(flows.get(f.id, {}))
            # 前の月の決算の後に入った売上と費用（株の売買の手数料。SM-10）をこの月の損益に足す。
            # 取引所の売上は施設に、払った企業の費用は企業の記録にためてある（economy/stocks.py）
            for late in (f.economy.pop(books.LATE, {}), late_fees.get(f.id, {})):
                for item, amount in sorted(late.items()):
                    items[item] = items.get(item, 0) + amount
            items[books.INVENTORY] = inventory.get(f.id, 0)
            if equipment.has_equipment(ctx.defs, config, f):
                care = producer_services.care(island, config, f)
                spared: dict[str, int] = {}
                worn, before = equipment.wear(ctx.defs, config, f, prices, discarded, care, spared)
                kept = equipment.value(spared, prices)  # 企業向けサービスの保守で防いだ分（PS-08）
                producer_services.note_result(island, f, care, kept)
                spared_total += kept
                worn_total += worn
                conditions.append(equipment.condition(f))
                items[books.DEPRECIATION] = self._wear_off(f, worn, before)
                self._watch_wear(island, ctx, f)
            else:
                items[books.DEPRECIATION] = self._depreciate(f, config)
            if is_bank(config, f):
                bank = ledger.bank_entity(f.id)
                items[books.REALIZED] = realized.get(bank, 0)
                if bank in valuation:
                    items[books.VALUATION] = valuation[bank] - items[books.REALIZED]
            rows.append((f, items))
        island.stats["equipment.wear"] = worn_total
        producer_services.close_turn(island, config, worn_total, spared_total)
        if discarded is not None:
            recycling.discard(island, config, discarded)
            recycling.close_turn(island, config)
        if conditions:
            island.stats["equipment.condition"] = sum(conditions) / len(conditions) / fac.FULL
        self._subsidies(island, ctx, rows)
        settings = config.get("firms")
        for f, items in rows:
            ebitda = books.operating_margin(items)
            profit = (
                ebitda
                + items.get(books.INTEREST, 0)
                + items.get(books.REALIZED, 0)
                + items.get(books.FX_REALIZED, 0)
                - items.get(books.WRITE_OFF, 0)
                - items[books.DEPRECIATION]
            )
            covered = traders.cover_loss(island, config, f, profit)  # 国営の商社の赤字（FX-133）
            if covered:
                items[books.SUBSIDY] = items.get(books.SUBSIDY, 0) + covered
                ebitda += covered
                profit += covered
            items[books.PROFIT] = profit
            bank = is_bank(config, f)
            if is_self_supporting(f) or bank:
                items[books.TAX], items[books.DIVIDEND] = self._settle(island, ctx, f, items)
                # 融資の審査で見る営業の現金収支（売れずに積み上がった在庫は返済に使えない）
                cash = ebitda - items.get(books.INVENTORY, 0)
                keep = settings["ebitda_turns"]
                f.economy["ebitda"] = [*f.economy.get("ebitda", []), cash][-keep:]
            # 商社の建て増しの審査で見る稼ぎ（W-308）
            traders.keep_margin(island, config, f, ebitda)
            if bank:
                f.economy["profits"] = [*f.economy.get("profits", []), profit][-YEAR:]
                banks.watch_costs(config, f)
            elif is_self_supporting(f):
                self._watch_losses(island, ctx, f, profit)
            entity = entity_of(config, f)
            island.books.append(
                FacilityBook(
                    facility=f.id,
                    items={k: v for k, v in sorted(items.items()) if v},
                    deposit=ledger.money(island, entity) if entity != ledger.GOV else 0,
                    debt=banks.debt_of(island, facility_entity(f.id)),
                    inventory=power_fuel.inventory_value(ctx.defs, f, prices),
                )
            )
        cb_realized = realized.get(ledger.CB, 0)
        cb_valuation = valuation[ledger.CB] - cb_realized if ledger.CB in valuation else 0
        self._central_bank(island, cb_realized, cb_valuation)

    @staticmethod
    def _book_inventory(island: IslandState, ctx: StageContext) -> dict[int, int]:
        """施設ごとの損益の在庫の増減（原価法・低価法。作る物は1単位の原価とそのターンの値段の
        安い方、仕入れた物はそのターンの値段）。"""
        prices = ships.stock_prices(island, ctx.defs, ctx.config)
        rates: dict[int, int] | None = None
        out = {}
        for f in island.facilities:
            power_fuel.reconcile_book(ctx.defs, f, prices, ctx.turn)
        for facility, goods in books.stock_flows(island).items():
            f = island.facility(facility)
            outputs = fac.recipe_of(ctx.defs, f)["outputs"] if f is not None and f.built else {}
            value = 0
            fuel_flow = f.economy.get(power_fuel.FLOW, {}) if f is not None else {}
            fuel_value = fuel_flow.get("value", {}) if fuel_flow.get("turn") == ctx.turn else {}
            for good, qty in sorted(goods.items()):
                if good in fuel_value:
                    value += fuel_value[good]
                    continue
                price = prices.get(good, 0)
                if good in outputs and f is not None:
                    if rates is None:
                        rates, _ = freight_rates.compute(island, ctx.defs, ctx.config)
                    wage = f.economy.get("wage") or island.economy.average_wage
                    cost = unit_floor(
                        ctx.defs, ctx.config, f, good, prices, wage, rates.get(f.id, 0)
                    )
                    if cost > 0:
                        price = min(price, cost)
                value += money_of(price, qty)
            out[facility] = value
        return out

    @staticmethod
    def _valuation(island: IslandState, ctx: StageContext) -> tuple[dict[str, int], dict[str, int]]:
        """国債の持ち手ごとの (時価の変化（前のターンの時価からの変化 − 売買と償還の出入り）,
        実現損益（このターンに売った・償還された・切り下げられた分）)。"""
        finance = island.economy.finance
        first = "bond_book" not in finance  # 初めのターンは今の時価を帳簿の値にする（評価損益なし）
        book = finance.setdefault("bond_book", {})
        moved = island.scratch.get("bond_flows", {})
        holders = sorted(set(banks.bank_list(island)) | {ledger.CB} | set(book) | set(moved))
        out = {}
        for holder in holders:
            value = banks.bond_value(island, ctx.config, holder, ctx.turn)
            if not first:
                out[holder] = value - book.get(holder, 0) - moved.get(holder, 0)
            if value:
                book[holder] = value
            else:
                book.pop(holder, None)
        island.scratch[debt.VALUED] = True  # この後の国債の出入りは帳簿の値に直接足す
        return out, finance.pop(debt.REALIZED, {})

    @staticmethod
    def _subsidies(
        island: IslandState, ctx: StageContext, rows: list[tuple[Facility, dict[str, int]]]
    ) -> None:
        """生産補助と救済補助を、補助金の予算から払う（足りなければ比例で減らす）。"""
        live = [s for s in island.policy.subsidies if s.get("until", 0) >= ctx.turn]
        island.policy.subsidies = live
        if not live:
            return
        wanted: dict[int, int] = {}
        for f, items in rows:
            if not is_self_supporting(f) or is_bank(ctx.config, f):
                continue
            outputs = fac.recipe_of(ctx.defs, f)["outputs"]
            for s in live:
                if s["kind"] == "production" and (
                    s.get("good") in outputs or (s.get("x"), s.get("y")) == (f.x, f.y)
                ):
                    amount = part(items.get(books.SALES, 0), s["rate"])
                elif s["kind"] == "bailout" and (s.get("x"), s.get("y")) == (f.x, f.y):
                    before = (
                        books.value_added(items)
                        - items.get(books.WAGES, 0)
                        + items.get(books.INTEREST, 0)
                        - items[books.DEPRECIATION]
                    )
                    amount = max(0, -before)
                else:
                    continue
                if amount > 0:
                    wanted[f.id] = wanted.get(f.id, 0) + amount
        total = sum(wanted.values())
        payer = Payer(ledger.GOV, SUBSIDIES)
        money = funds.available(island, payer)
        # 予算か国庫が足りずに削るとき、どちらで止まったかを画面で知らせる（UI-115）。払う前に見る
        # （払うと市中銀行の準備が動き、国庫の引き出せる額が変わることがある）
        capped = total > money and funds.limit_of(island, payer) == funds.BUDGET_LIMIT
        paid = 0
        for f, items in rows:
            amount = wanted.get(f.id, 0)
            if amount <= 0:
                continue
            if total > money:
                amount = amount * money // total
            funds.pay(island, payer, facility_entity(f.id), amount, "subsidy")
            items[books.SUBSIDY] = items.get(books.SUBSIDY, 0) + amount
            paid += amount
        count_subsidy(island, total, paid, capped)

    @staticmethod
    def _watch_losses(island: IslandState, ctx: StageContext, f: Facility, profit: int) -> None:
        """国営の独立採算の施設が赤字続きなら、プレイヤーに知らせる（続いている間は1度だけ）。国が
        休止にした施設（FM-102）の赤字は、国が決めた事なので知らせない。"""
        if f.owner != OWNER_STATE or profit >= 0 or fac.is_paused(f):
            f.economy.pop("loss_turns", None)
            return
        turns = f.economy.get("loss_turns", 0) + 1
        f.economy["loss_turns"] = turns
        if turns == ctx.config.get("firms.loss_notice_turns"):
            island.log.append(LogEntry("state_facility_losses", fac.where(f)))

    @staticmethod
    def _wear_off(f: Facility, worn: int, before: int) -> int:
        """設備を持つ施設の減価償却: 帳簿の設備の値打ちのうち、傷んだ値打ちの割合（回6）。"""
        capital = f.economy.get("capital", 0)
        done = f.economy.get("depreciated", 0)
        book = max(0, capital - done)
        if book <= 0 or worn <= 0 or before <= 0:
            return 0
        amount = min(book, book * worn // before)
        f.economy["depreciated"] = done + amount
        return amount

    @staticmethod
    def _watch_wear(island: IslandState, ctx: StageContext, f: Facility) -> None:
        """国営の施設の設備の割合が equipment.notice を切ったら知らせる（戻るまで1度だけ。回6）。"""
        if f.owner != OWNER_STATE:
            return
        low = equipment.condition(f) < round(ctx.config.get("equipment.notice") * fac.FULL)
        if low and not f.ext.get(equipment.NOTICED):
            f.ext[equipment.NOTICED] = True
            share = round(equipment.condition(f) * 100 / fac.FULL)
            island.log.append(LogEntry("equipment_worn", {**fac.where(f), "condition": share}))
        elif not low:
            f.ext.pop(equipment.NOTICED, None)

    @staticmethod
    def _depreciate(f: Facility, config: Any) -> int:
        capital = f.economy.get("capital", 0)
        done = f.economy.get("depreciated", 0)
        amount = min(max(0, capital - done), capital // config.get("firms.depreciation_turns"))
        if amount > 0:
            f.economy["depreciated"] = done + amount
        return amount

    def _settle(
        self, island: IslandState, ctx: StageContext, f: Facility, items: dict[str, int]
    ) -> tuple[int, int]:
        """法人税と、配当（国営は国庫への納付）を払い、(税, 配当) を返す。民営の企業の施設は、法人税
        と配当を企業の資金の段でまとめて払う（回7。modules/companies）ので、ここでは払わない。"""
        settings = ctx.config.get("firms")
        payer = Payer(entity_of(ctx.config, f))
        if not is_bank(ctx.config, f) and companies.private_firm_of(island, f) is not None:
            return 0, 0
        profit = items[books.PROFIT]
        taxable = self._carry_losses(f, profit, ctx.turn, settings["loss_carry_turns"])
        owed = part(taxable, island.policy.corporate_tax)
        tax = min(owed, funds.available(island, payer))
        funds.pay(island, payer, ledger.GOV, tax, "tax_corporate")
        # 払えなかった分は未払いの税として残し、お金が入れば払う（回3）
        arrears.add_tax(island, payer.entity, owed - tax)
        dividend = part(max(0, profit - owed), to_basis(settings["payout"]))
        if ledger.is_bank(payer.entity):
            bank = payer.entity
            # 自己資本の目安（規制の値に上乗せした分）を超える分からだけ払う
            room = banks.net_worth(island, ctx.config, bank, ctx.turn)
            room -= banks.capital_target(island, ctx.config, bank)
            if banks.is_failed(island, bank):
                room = 0
            # 手元の現金（準備）を超えては払えない（自己資本は貸出や債券の値打ちも含む）
            dividend = max(0, min(dividend, room, funds.available(island, payer)))
        else:
            cost = next_payments(island, ctx.defs, ctx.config, f)
            keep = settings["operating_turns"] * cost
            cash = funds.available(island, payer)
            # 手元の資金の余りを配当に回すときは、運転資金の借入（短い借入）の残りを残す（売りに
            # 出ていない船を買うために借りた運転資金が、注文をやめたターンに余りとして配当に出て、
            # 次のターンから返済が遅れて倒産し、船団が消えた）
            borrowed = sum(
                banks.outstanding(island, x)
                for x in banks.loans_by_borrower(island, payer.entity)
                if x.purpose == banks.WORKING
            )
            if cash > settings["cash_turns"] * cost + borrowed and profit - tax > 0:
                dividend = max(dividend, cash - settings["cash_turns"] * cost - borrowed)
            if ctx.config.get("trade.trader_keeps_capital") and is_trader(ctx.config, f):
                # 商社の元手は、設備でなく仕入れに使うお金（FX-124）。荷のない月は次の支払いの
                # 見込みがほとんど 0 で、償却が終わって黒字に変わった月に、元手まで配当に出ていた
                keep = max(keep, traders.capital_floor(island, ctx.config, f) + borrowed)
            dividend = min(dividend, max(0, cash - keep))
        if arrears.total(island, payer.entity) or arrears.total(
            island, payer.entity, arrears.TAX_ARREARS
        ):
            dividend = 0  # 賃金や税を払えていない間は配当しない
        if is_seized(f):
            dividend = 0  # 管財人のもとでは配当せず、稼ぎは施設にためる（FM-59）
        owner = owner_entity(f)
        funds.pay(island, payer, owner, dividend, "dividend")
        if owner.startswith("hh:"):
            add_income(island, OWNERS, dividend)
        return tax, dividend

    @staticmethod
    def _carry_losses(f: Facility, profit: int, turn: int, carry: int) -> int:
        """赤字を繰り越し、今のターンの課税される利益を返す（繰り越した赤字は古い順に使う）。"""
        losses = [[t, a] for t, a in f.economy.get("losses", []) if turn - t < carry]
        if profit < 0:
            losses.append([turn, -profit])
            taxable = 0
        else:
            taxable = profit
            for entry in losses:
                use = min(entry[1], taxable)
                entry[1] -= use
                taxable -= use
            losses = [e for e in losses if e[1] > 0]
        if losses:
            f.economy["losses"] = losses
        else:
            f.economy.pop("losses", None)
        return taxable

    @staticmethod
    def _central_bank(island: IslandState, realized: int, valuation: int) -> None:
        """中央銀行の利益（利子 ＋ 国債の実現損益）を、繰り越した損失を埋めてから国庫に納める。
        まだ売っていない国債の評価損益（valuation）は記録だけで、納めない。"""
        books.add_sector(island, books.CENTRAL_BANK, books.REALIZED, realized)
        books.add_sector(island, books.CENTRAL_BANK, books.VALUATION, valuation)
        income = books.sector(island, books.CENTRAL_BANK).get("interest", 0) + realized
        total = income - island.economy.cb_loss
        if total > 0:
            ledger.pay(island, ledger.CB, ledger.GOV, total, "cb_payment")
            island.economy.cb_loss = 0
        else:
            island.economy.cb_loss = -total


# --- 命令 -------------------------------------------------------------------------


def check_accounting(island: IslandState, payload: dict[str, Any], defs: Defs) -> None:
    f = island.facility_at(payload["x"], payload["y"])
    if f is None or defs.facilities[f.kind].get("buildable") is False:
        raise OrderFailed("reason_no_facility")
    if f.owner != OWNER_STATE:
        raise OrderFailed("reason_not_state_owned", facility=f.kind)
    if is_public_service(defs, f):
        raise OrderFailed("reason_public_service", facility=f.kind)
    if defs.facilities[f.kind].get("category") == "finance":
        raise OrderFailed("reason_bank_accounting")
    if defs.facilities[f.kind].get("monument"):
        raise OrderFailed("reason_monument_accounting")
    if payload["accounting"] not in (ACCOUNTING_SELF, ACCOUNTING_TREASURY):
        raise OrderFailed("reason_invalid_payload")
    if f.accounting == payload["accounting"]:
        raise OrderFailed("reason_accounting_unchanged", facility=f.kind)


def set_accounting(island: IslandState, payload: dict[str, Any], ctx: StageContext) -> None:
    """国営施設の会計の形を変える。

    独立採算にするときは政府が運転資金を出資し、国庫直轄に戻すときは預金を国庫に戻して出資を消す。
    """
    f = island.facility_at(payload["x"], payload["y"])
    assert f is not None
    target = payload["accounting"]
    if target == ACCOUNTING_TREASURY:
        close_accounts(island, f)
        f.accounting = target
    else:
        f.accounting = target
        if f.built and island.has_economy:
            fund_facility(island, ctx.defs, ctx.config, f, Payer(ledger.GOV, STATE_FACILITIES))
    island.log.append(
        LogEntry(
            "accounting_changed",
            {**fac.where(f), "accounting": f"accounting_{target}"},
        )
    )


def register(registry: Registry) -> None:
    registry.add_stage(Accounts())
    registry.add_order(
        OrderHandler("set_accounting", execute=set_accounting, check=check_accounting)
    )
