"""記録の段: このターンの統計を残し、経済の履歴を進め、最後に帳簿を確かめる。

統計の名前は「人口 population」「在庫 stock.<財>」「値段 price.<財>」のように付け、サーバーが
統計の表に保存します。生産量と電力は生産の段が書きます。お金の統計（GDP・物価・財政・家計の層）は
このターンの仕訳と、段が残したお金と物の流れ（hakoniwa_core/economy/books.py）から作ります。

最後に帳簿を確かめ（hakoniwa_core/ledger.py の check）、崩れていればそのターンを失敗にします
（例外を出し、サーバーは何も保存しない）。
"""

from __future__ import annotations

import math
from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger, milestones, stock
from hakoniwa_core.dates import TURNS_PER_YEAR
from hakoniwa_core.defs import Defs
from hakoniwa_core.economy import (
    GENERAL,
    OWNERS,
    banks,
    books,
    debt,
    expectations,
    funds,
    household,
    is_public_service,
    is_transport,
    producer_services,
    shares,
    trucks,
)
from hakoniwa_core.economy import plan as planning
from hakoniwa_core.economy.debt import annual_gdp, total_debt
from hakoniwa_core.economy.households import close_income, set_jobless
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.economy.stats import (
    SPENDING,
    inflation,
    keep_spending,
    paid_level_turns,
    update_cpi,
)
from hakoniwa_core.exploration import base_resources
from hakoniwa_core.military.forces import soldiers as military_soldiers
from hakoniwa_core.modules.labor import engineer_unemployment, has_own_wage
from hakoniwa_core.modules.population import (
    HALF_FARMING,
    HAPPINESS_PARTS,
    SETTLE_PARTS,
    jobless_persons,
    refresh_farming,
    settle_farm_capacity,
    settle_half_farming,
    subsistence_persons,
)
from hakoniwa_core.registry import IslandStage, Registry
from hakoniwa_core.state import IslandState, LogEntry, widths
from hakoniwa_core.trade import balance
from hakoniwa_core.turn.context import StageContext
from hakoniwa_core.units import BASIS, QUANTITY_SCALE, from_milli, to_basis

PART_EPSILON = 1e-9  # 幸福度の内訳で、これより小さい点は書かない（0 と同じ）

SHORTAGE = "shortage"  # economy.ext: 品不足の続いている財 → ターン数（フェーズ3-2）


def _happiness_parts(
    island: IslandState, persons: dict[str, int], weight: int, stats: dict[str, float]
) -> None:
    """幸福度の内訳（W-172）: 層ごとの項目の点を、幸福度と同じ重み（層の人数）で混ぜて
    happiness_part.<項目> に書く。0 の項目は書かない。足した点と幸福度の差は、体制の上限で頭打ちに
    した分（cap）・0 を下回った分（floor）・丸めの端数（rounding。混ぜたときの誤差も入れる）。
    内訳を全部足すと幸福度と同じになる。"""
    found = island.scratch.get("layer_happiness_parts", {})
    keys = (*HAPPINESS_PARTS, *SETTLE_PARTS)
    total = [0.0] * len(keys)
    for name, parts in sorted(found.items()):
        share = persons.get(name, 0)
        if share:
            for i, v in enumerate(parts):
                total[i] += v * share
    values = dict(zip(keys, (v / weight for v in total), strict=True))
    added = 0.0
    for value in values.values():
        added += value
    values["rounding"] += stats["happiness"] - added
    for key, value in values.items():
        if abs(value) > PART_EPSILON:
            stats[f"happiness_part.{key}"] = value


class LedgerCheckFailed(Exception):
    """帳簿の確かめが通らなかった（そのターンは保存しない）。"""


class Records(IslandStage):
    name = "records"
    checks = True

    def run_island(self, island: IslandState, ctx: StageContext) -> None:
        # 人口と住宅地の段で変わったマスの、自給の農業ができる村かの印を書き直す（W-272。切なら
        # 何もしない）。失業者の層の数え直し（W-294）より先に
        refresh_farming(ctx.defs, ctx.config, island)
        # 半農半町の畑を、勤めが続いた分だけ手放す（PO-71。切なら何もしない）
        settle_half_farming(ctx.defs, ctx.config, island)
        # 村の自給の農家が作れる量（PO-63。切なら何もしない）。市場の段が次のターンに使う
        settle_farm_capacity(ctx.defs, ctx.config, island)
        if island.has_economy:
            # 失業している家計の層を、失業率と同じ時点・同じ数え方で数え直す（W-294）。層は賃金の
            # 段で雇用の段の結果から決めるが、その後の人口の段で、飢えた町の人が村へ逃げ、村の人が
            # 町へ戻る（移民・災害も）。数え直さないと、層の人数が1つ前の状態のまま記録され、
            # 失業率がほぼ 0 のターンに層が数万人になった（LAN の世界 8003）。移る人は預金と
            # このターンの所得を持って移る（move_people）
            set_jobless(island, jobless_persons(ctx.defs, island))
        self._people(island, ctx)
        if island.has_economy:
            self._economy(island, ctx)
            self._check(island, ctx)
        # 節目（建国記念日・人口・GDP。案27）: 統計がそろったので、迎えた節目をログに残す
        milestones.celebrate(island, ctx.turn)

    def rest_island(self, island: IslandState, ctx: StageContext) -> None:
        """計算し直しでひと月休ませた国（GT-54）も、帳簿の確かめだけは行う（世界の段で動く。GT-55）。"""
        if island.has_economy:
            self._check(island, ctx)

    # --- 人と物 -------------------------------------------------------------------

    @staticmethod
    def _people(island: IslandState, ctx: StageContext) -> None:
        defs, stats = ctx.defs, island.stats
        population = labor = employed = farming = half = 0
        share = fac.labor_share(defs, island)
        for tile in island.tiles:
            if tile.population <= 0:
                continue
            population += tile.population
            force = fac.labor_force(defs, island, tile)
            labor += force
            # 雇用の段の後に飢えなどで亡くなった人は、雇われた人から数えない（回4。数えると、飢饉の
            # ターンに働く人が働き手を超え、自給の農業の人数がマイナスになった）
            working = min(force, tile.ext.get("employed", 0))
            employed += working
            own = min(force - working, int(subsistence_persons(defs, island, tile) * share))
            farming += own
            if tile.ext.get(HALF_FARMING):
                half += own  # 村から町に育ったマスで畑を続ける働き手（半農半町。PO-71）
        # 兵と、捕らえられている捕虜も住民に数える（マスの住民の外。MI-53・MI-49）
        stats["population"] = (
            population
            + military_soldiers(island)
            + island.ext.get("military", {}).get("captive", 0)
            + sum(n for _, n in island.ext.get("military", {}).get("wounded", []))
        )
        stats["labor"] = labor
        stats["employed"] = employed
        stats["subsistence"] = farming
        if half:
            stats["subsistence.half"] = half
        stats["unemployment"] = (labor - employed - farming) / labor if labor else 0.0
        layers = island.scratch.get("layer_happiness", {})
        persons = {n: h["persons"] for n, h in island.economy.households.items()}
        weight = sum(persons.get(n, 0) for n in layers)
        if weight:
            stats["happiness"] = sum(v * persons.get(n, 0) for n, v in layers.items()) / weight
            _happiness_parts(island, persons, weight, stats)
        else:
            mood = sum(t.ext.get("happiness", 0) * t.population for t in island.tiles)
            stats["happiness"] = mood / population if population else 0.0
        food = island.scratch.get("food")
        if food is not None:
            stats["food.ratio"] = food["ratio"] / fac.FULL
            stats["food.need"] = from_milli(food["need"])
            stats["food.supplied"] = from_milli(food["supplied"])
        grades: dict[str, list[int]] = {}
        for f in island.facilities:
            if f.built and fac.on_map(f) and fac.grade_steps(defs, f.kind):
                grades.setdefault(f.kind, []).append(fac.grade_of(f))
        # 施設の種類ごとの段階の平均（0 手作業・1 機械化・2 近代化）。農場は farm.grade（W-190）、
        # 段階のある牧場・漁港・林業場は ranch.grade など（W-208。切り替えが入のときだけ）
        for kind, found in sorted(grades.items()):
            stats[f"{kind}.grade"] = sum(found) / len(found)
        demand = stats.get("power.demand", 0)
        if demand:  # 電力の不足率（買いたかった量のうち届かなかった割合）
            stats["power.shortage"] = max(0.0, 1 - stats.get("power.used", 0) / demand)
        stats.update(_holdings(island))
        # 次のターンの初めに使える行政力（官庁の人手はこのターンに雇えた人数で決まる）
        stats["admin_power"] = ctx.formula("admin_power")(island, ctx)

    # --- お金 ---------------------------------------------------------------------

    def _economy(self, island: IslandState, ctx: StageContext) -> None:
        defs, config, stats = ctx.defs, ctx.config, island.stats
        economy = island.economy
        prices = economy.prices
        bought = island.scratch.get("household_bought", {})
        traded = {r.good: r.price for r in island.markets if r.volume > 0}
        if planning.is_dual(island):  # 計画経済の島の物価は家計が払う小売の値段で数える（PL-60）
            retail_prices = planning.retail_prices(island, config)
            traded = {g: retail_prices.get(g) or p for g, p in traded.items()}
        cpi = update_cpi(economy, defs, config, prices, bought, traded)
        if paid_level_turns(config) > 0:  # 初めの値段に掛ける物価の高さの元（FX-118）
            first = initial_prices(defs, config, base_resources(island))
            keep_spending(economy, defs, config, first, bought)
        else:
            economy.ext.pop(SPENDING, None)
        stats["cpi"] = cpi
        stats["inflation"] = inflation(economy)
        for good, price in sorted(prices.items()):
            stats[f"price.{good}"] = price
        for record in island.markets:
            stats[f"volume.{record.good}"] = from_milli(record.volume)
        _shortages(island, config)
        # GDP（生産の側と支出の側。同じ流れから作るので一致する）
        inventory = island.scratch.get("inventory_changes")
        if inventory is None:
            inventory = books.inventory_changes(island, prices)
        production, spending = books.gdp(island, inventory, defs=defs)
        stats["gdp"] = production
        stats["gdp.spending"] = spending
        stats["housing.investment"] = books.sector(island, books.HOUSEHOLDS).get("housing", 0)
        floor = economy.average_wage or config.get("labor.initial_wage")  # 1人の1ターンの賃金
        stats["gdp.gap"] = books.gdp_gap(production, spending, floor)
        keep = config.get("records.history_turns")
        economy.gdp_history = [*economy.gdp_history, production][-keep:]
        # 賃金
        wages = [
            f.economy["wage"] for f in island.facilities if has_own_wage(defs, f) and f.workers
        ]
        stats["wage.average"] = economy.average_wage
        if wages:
            stats["wage.min"] = min(wages)
            stats["wage.max"] = max(wages)
        stats["wage.real"] = economy.average_wage * 100 / cpi if cpi else 0.0
        stats.update(_engineers(island, defs, config))
        # お金の量と財政
        money = ledger.aggregates(island.accounts)
        stats["money.deposits"] = money["deposits"]
        stats["money.central_bank"] = money["cb_money"]
        stats["money.nonresident"] = money["nonresident"]  # 海外が持つ自国通貨（フェーズ3-1）
        trade = books.sector(island, books.TRADE)  # 貿易収支（商社・契約・海外の商人）
        stats["trade.exports"] = trade.get("exports", 0)
        stats["trade.imports"] = trade.get("imports", 0)
        stats["trade.balance"] = trade.get("exports", 0) - trade.get("imports", 0)
        # 品目ごとの輸出と輸入の額（W-72。export.<財>・import.<財>。0 は書かない。他国の船を借りた
        # 運賃は export.freight・import.freight）。合計は trade.exports・trade.imports に合う
        for item, amount in books.sector(island, books.TRADE_GOODS).items():
            side, _, good = item.partition(".")
            stats[f"{side.removesuffix('s')}.{good}"] = amount
        # 相手ごとの輸出と輸入の額（#5455。partner.<相手>.exports・partner.<相手>.imports と
        # 品目ごとの partner.<相手>.exports.<財>・partner.<相手>.imports.<財>。0 は書かない。
        # 合計は trade.exports・trade.imports に合う）
        for item, amount in books.sector(island, books.TRADE_PARTNERS).items():
            stats[f"partner.{item}"] = amount
        # 相手ごとの経路の内訳（#5605。partner_route.<相手>.exports.<経路>・
        # partner_route.<相手>.imports.<経路>。相手ごとの合計は partner.* の額に合う）
        for item, amount in books.sector(island, books.TRADE_PARTNER_ROUTES).items():
            stats[f"partner_route.{item}"] = amount
        balance.write_stats(island)  # 経常収支と金融収支（フェーズ3-3）
        stats.update(_finances(island))
        stats.update(_banking(island, ctx))
        economy.finance["unemployment"] = stats["unemployment"]
        year = annual_gdp(economy)
        stats["debt_ratio"] = stats["debt"] / year if year else 0.0
        expectations.update(island, config, ctx.turn)
        fiscal = self._fiscal(island)
        for kind, amount in sorted(fiscal.items()):
            stats[f"fiscal.{kind}"] = amount
        # 国債の利回りの返す力の分母（国債と中央銀行からのお金を除く国の収入。回5）
        revenue = sum(
            v for k, v in fiscal.items() if k.startswith("in.") and debt.revenue_kind(k[3:])
        )
        history = economy.finance.get(debt.REVENUE, [])
        economy.finance[debt.REVENUE] = [*history, revenue][-TURNS_PER_YEAR:]
        stats["bonds.burden"] = debt.burden(island)
        # 市場の持つ借金の対年収入比の推移（標準の計画の財政再建が1年前と比べる）
        ratios = economy.finance.get(debt.DEBT_REVENUE, [])
        ratio = round(debt.debt_to_revenue(island), 4)
        economy.finance[debt.DEBT_REVENUE] = [*ratios, ratio][-(TURNS_PER_YEAR + 1) :]
        # 予算の項目ごとにこのターンに使った額（公共事業費・教育費など）
        for item, amount in sorted(funds.spent(island).items()):
            stats[f"spent.{item}"] = amount
        # 家計の層
        income = island.scratch.get("income", {})
        per_capita = {}
        for name, h in sorted(economy.households.items()):
            persons = h["persons"]
            stats[f"layer.{name}.persons"] = persons
            stats[f"layer.{name}.income"] = income.get(name, 0)
            stats[f"layer.{name}.deposits"] = ledger.money(island, household(name))
            mood = island.scratch.get("layer_happiness", {}).get(name)
            if mood is not None:
                stats[f"layer.{name}.happiness"] = mood
            if persons:
                per_capita[name] = income.get(name, 0) / persons
        if per_capita.get(GENERAL) and OWNERS in per_capita:
            stats["inequality"] = per_capita[OWNERS] / per_capita[GENERAL]
        # 施設の利益。売上のない公務員の施設（役所・学校など）は入れない（その賃金は政府の支出。
        # W-197）
        stats["profit"] = sum(
            b.items.get(books.PROFIT, 0)
            for b in island.books
            if not _public(ctx.defs, island, b.facility)
        )
        stats["freight.surcharge"] = economy.freight.get("surcharge", BASIS) / BASIS
        for f in island.facilities:  # 運送業のトラック（フェーズ3-2）
            if is_transport(config, f) and trucks.owned(f):
                stats["freight.trucks"] = trucks.owned(f) / QUANTITY_SCALE
                stats["freight.trucks_working"] = f.economy.get(trucks.WORKING, 0) / QUANTITY_SCALE
                stats["freight.drivers_replaced"] = f.economy.get("drivers_replaced", 0)
        # 次のターンのための履歴
        close_income(island, config.get("household.income_turns"))
        economy.spending = funds.spent(island)
        paid = economy.freight.pop("paid", 0)
        surcharge = economy.freight.get("surcharge", BASIS) or BASIS
        economy.freight["revenue"] = paid * BASIS // surcharge

    @staticmethod
    def _fiscal(island: IslandState) -> dict[str, int]:
        """国庫の出入り（仕訳の種類ごと）。in.<種類> が収入、out.<種類> が支出。市中銀行の政府の
        預金との出し入れ（funds.TREASURY_MOVES）は、国のお金の置き場所が変わるだけなので数えない。"""
        out: dict[str, int] = {}
        for e in island.journal:
            if e.kind in funds.TREASURY_MOVES:
                continue
            if e.debit == ledger.TREASURY_ACCOUNT:
                key = f"in.{e.kind}"
            elif e.credit == ledger.TREASURY_ACCOUNT:
                key = f"out.{e.kind}"
            else:
                continue
            out[key] = out.get(key, 0) + e.amount
        return out

    # --- 帳簿の確かめ ----------------------------------------------------------------

    @staticmethod
    def _check(island: IslandState, ctx: StageContext) -> None:
        opening = island.scratch.get("opening_accounts")
        if opening is None:
            return
        problems = ledger.check(island, opening, ctx.defs.journal_kinds())
        problems += shares.problems(island)  # 株主の名簿（出した株 = 名簿の株数の和。SM-01）
        problems += widths.problems(island)  # DB の整数の列に入らない数（GT-55）
        if problems:
            shown = " / ".join(problems[:5])
            more = f"（ほかに {len(problems) - 5} 件）" if len(problems) > 5 else ""
            raise LedgerCheckFailed(f"島 {island.id} の帳簿が合いません: {shown}{more}")


def opening_stats(island: IslandState, defs: Defs) -> dict[str, float]:
    """建国したときの統計。最初の更新の前から、島の画面に人口・国の倉庫・国庫を出すためのもの。

    就業者・幸福度・値段などは最初の更新で決まるので入れない。
    """
    share = fac.labor_share(defs, island)
    stats: dict[str, float] = {
        "population": sum(t.population for t in island.tiles if t.population > 0),
        "labor": sum(
            fac.labor_force(defs, island, t, share) for t in island.tiles if t.population > 0
        ),
    }
    stats.update(_holdings(island))
    if island.has_economy:
        stats.update(_finances(island))
    return stats


def _holdings(island: IslandState) -> dict[str, float]:
    """国の倉庫の在庫と、施設の数。"""
    stats: dict[str, float] = {
        f"stock.{good}": from_milli(qty) for good, qty in stock.totals(island.warehouse).items()
    }
    stats["facilities"] = sum(1 for f in island.facilities if f.built)
    stats["construction"] = sum(1 for f in island.facilities if not f.built)
    return stats


def _finances(island: IslandState) -> dict[str, float]:
    """国庫・国債の残高・政策金利。"""
    treasury = funds.government_money(island)
    outstanding = total_debt(island)
    central_bank = sum(debt.holdings_of(island, ledger.CB).values())
    return {
        "treasury": treasury,  # 市中銀行に預けた政府の預金も数える（回5）
        "treasury.deposited": sum(funds.deposited(island).values()),
        "debt": outstanding,
        "bonds.central_bank": central_bank,
        "net_public_debt": outstanding - central_bank - treasury,
        "policy_rate": island.policy.policy_rate * 100 / BASIS,
    }


def _engineers(island: IslandState, defs: Defs, config) -> dict[str, float]:
    """技術者の数・働いている数（一般の仕事に就いた分を含む）・技術者の席に就いた数・失業率・
    技術者の賃金の平均（席に就いた人数で重み付け）。フェーズ2-3。働き手のいない施設（閉鎖の途中・
    差し押さえ・占領）は、止まる前の技術者の数が残っているだけなので数えない。"""
    if fac.ENGINEER not in defs.workers:
        return {}
    pool = island.economy.workers.get(fac.ENGINEER, 0)
    seated = paid = 0
    for f in island.facilities:
        hired = f.economy.get("engineers", 0)
        if hired and f.workers > 0 and (has_own_wage(defs, f) or is_public_service(defs, f)):
            seated += hired
            paid += hired * fac.engineer_wage_of(config, f, f.economy["wage"])
    stats: dict[str, float] = {
        "engineers": pool,
        "engineers.employed": island.scratch.get("engineers_employed", seated),
        "engineers.seated": seated,
        "engineers.unemployment": engineer_unemployment(island),
    }
    if seated:
        stats["engineers.wage"] = paid / seated
    return stats


def _banking(island: IslandState, ctx: StageContext) -> dict[str, float]:
    """銀行ごとの預金・融資・自己資本比率と、融資の残高・遅れ・預金金利（フェーズ2-2）。"""
    config, turn = ctx.config, ctx.turn
    stats: dict[str, float] = {"deposit_rate": island.policy.deposit_rate * 100 / BASIS}
    for bank in banks.bank_list(island):
        number = banks.bank_number(bank)
        stats[f"bank.{number}.deposits"] = banks.deposits_of(island, bank)
        stats[f"bank.{number}.loans"] = banks.loans_of(island, bank)
        stats[f"bank.{number}.net_worth"] = banks.net_worth(island, config, bank, turn)
        ratio = banks.capital_ratio(island, config, bank, turn)
        if math.isfinite(ratio):
            stats[f"bank.{number}.capital_ratio"] = ratio
    by_purpose: dict[str, int] = {}
    late = 0
    for loan in island.loans:
        left = banks.outstanding(island, loan)
        by_purpose[loan.purpose] = by_purpose.get(loan.purpose, 0) + left
        late += left if loan.arrears else 0
    stats["loans"] = sum(by_purpose.values())
    for purpose, amount in sorted(by_purpose.items()):
        stats[f"loans.{purpose}"] = amount
    stats["loans.arrears"] = late
    written = sum(b.items.get(books.WRITE_OFF, 0) for b in island.books)
    stats["loans.write_off"] = written
    return stats


def _public(defs: Defs, island: IslandState, number: int) -> bool:
    f = island.facility(number)
    return f is not None and is_public_service(defs, f)


def register(registry: Registry) -> None:
    registry.add_stage(Records())


def shortfall(record: Any) -> int:
    """市場の記録の、売りに出た量で足りなかった分（買いたい量 − 売りに出た量。品不足の量）。

    売りが売れ残ったのに買えなかった分は数えない。それは売り手の値段が買い手の指値より高くて
    約定しなかった分で、物はある（公開世界の島2 で、穀物が 40,346t 出回り、買いたい量 25,638t より
    多いのに「品不足が3ターン続く（84%）」と出ていた）。会社の参入の見方（modules/firms の
    shortages）と同じ数え方。"""
    return max(0, record.demand - record.supply)


def is_short(record: Any, share: int) -> bool:
    """品不足か: 品不足の量が買いたい量の share（1万分の1）以上。"""
    return record.demand > 0 and shortfall(record) * BASIS >= record.demand * share


def _shortages(island: IslandState, config) -> None:
    """市場で買いたい量の records.shortage.share 以上が、売りに出た量で足りなかった財（is_short）を
    数え、records.shortage.turns ターン続いたらターンログで知らせる（続いている間は1度だけ。産業の
    鎖の画面。フェーズ3-2）。企業向けサービスは、買えなくても施設は今までどおり動くので数えない
    （設計書 17 PS-11）。"""
    settings = config.get("records.shortage")
    share = to_basis(settings["share"])
    before = island.economy.ext.get(SHORTAGE, {})
    optional = producer_services.good_of(config)
    now = {}
    for record in sorted(island.markets, key=lambda r: r.good):
        if record.good == optional or not is_short(record, share):
            continue
        turns = before.get(record.good, 0) + 1
        now[record.good] = turns
        if turns == settings["turns"]:
            # 国の倉庫の備蓄と燃料の備えの買いは、買いたい量にも買えた量にも数えない（W-365）
            unmet = record.unmet
            if unmet is None:
                unmet = max(0, record.demand - record.volume)
            got = (record.demand - unmet) * 100 // record.demand
            args = {"good": record.good, "turns": turns, "share": got}
            island.log.append(LogEntry("shortage_continued", args))
    if now:
        island.economy.ext[SHORTAGE] = now
    else:
        island.economy.ext.pop(SHORTAGE, None)
