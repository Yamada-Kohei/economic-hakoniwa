"""財政: ターンの初めの国庫の取り置き（予算の段 budget）と、税率・予算の命令。

予算の段は、支出の項目ごとに「前のターンの支出 × (1 + fiscal.reserve_margin)」を見積もり
（国債は今のターンの利払いと償還）、fiscal.payment_order の順に国庫を取り置きます
（hakoniwa_core/economy/funds.py）。年の予算を決める項目（fiscal.budget_items）は、予算の
12分の1までしか使えません。
"""

from __future__ import annotations

from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger
from hakoniwa_core.dates import TURNS_PER_YEAR as YEAR
from hakoniwa_core.defs import Defs
from hakoniwa_core.economy import BONDS, CONSTRUCTION, SUBSIDIES, WAREHOUSE, arrears, funds
from hakoniwa_core.economy import plan as planning
from hakoniwa_core.economy.debt import due
from hakoniwa_core.economy.households import jobless_layer
from hakoniwa_core.economy.public_housing import HOUSING
from hakoniwa_core.modules import military
from hakoniwa_core.modules.population import tile_jobless
from hakoniwa_core.registry import IslandStage, OrderFailed, OrderHandler, Registry
from hakoniwa_core.state import IslandState, LogEntry
from hakoniwa_core.trade import tenders, traders
from hakoniwa_core.turn.context import StageContext
from hakoniwa_core.units import BASIS, money_of, part, to_basis

TAXES = ("income_tax", "corporate_tax", "consumption_tax")
BUDGET_FINANCED = "budget_financed"
DISCRETIONARY = {CONSTRUCTION, HOUSING, SUBSIDIES, WAREHOUSE, military.BUDGET_PROCUREMENT}


class Budget(IslandStage):
    name = "budget"

    def run_island(self, island: IslandState, ctx: StageContext) -> None:
        if not island.has_economy or island.scratch.get(BUDGET_FINANCED):
            return
        estimates, caps = treasury_plan(island, ctx)
        # 国債は利払いの分だけ取り置く。満期の償還は国債の段で、足りない分を借り換えて払う
        # （償還の額面を先に取り置くと、ほかの支出の取り置きが国庫に残らない）
        estimates[BONDS] = due(island, ctx.turn, redemptions=False)
        funds.open_treasury(island, estimates, ctx.config.get("fiscal.payment_order"), caps)


def treasury_plan(island: IslandState, ctx: StageContext) -> tuple[dict[str, int], dict[str, int]]:
    """国債を除いた当月の支出の見込みと、年の予算の月割り。"""
    fiscal = ctx.config.get("fiscal")
    margin = to_basis(fiscal["reserve_margin"])
    estimates = {
        item: amount + part(amount, margin)
        for item, amount in island.economy.spending.items()
        if item != BONDS
    }
    # 前のターンまでの未払い賃金は、今月の人件費と失業手当の後に残ったお金で払う（回5）。
    estimates[arrears.ARREARS] = arrears.total(island, ledger.GOV)
    # 売りの二国間契約で国の倉庫に足りない分の買い（FX-24）と、入札の契約の罰金（FX-72）。
    estimates[traders.CONTRACT_SUPPLY] = tenders.budget_due(island) + sum(
        money_of(limit, qty)
        for qty, limit in traders.contract_supply_plan(island, ctx.config).values()
    )
    # 計画経済の価格の補助（PL-60）は、払いきれずに持ち越した国の未払いも取り置く。
    owed = planning.owed_total(island)
    if owed:
        item = planning.PRICE_SUBSIDY
        estimates[item] = estimates.get(item, 0) + owed
    caps = {item: island.policy.budget.get(item, 0) // YEAR for item in fiscal["budget_items"]}
    for item, amount in military.planned(island, ctx.config).items():  # 兵の賃金と食べ物（MI-13）
        estimates[item] = max(estimates.get(item, 0), min(amount, caps.get(item, 0)))
    return estimates, caps


def forecast_unemployment(island: IslandState, ctx: StageContext) -> int:
    """今の手当率と雇用前の人数で、失業手当の見込みの下限を出す。"""
    benefit = part(island.economy.average_wage, island.policy.unemployment_benefit)
    if benefit <= 0 or jobless_layer(island) not in island.economy.households:
        return 0
    share = fac.labor_share(ctx.defs, island)
    return benefit * sum(
        tile_jobless(ctx.defs, island, tile, share) for tile in island.tiles if tile.population > 0
    )


def open_financed_treasury(
    island: IslandState,
    order: list[str | list[str]],
    planned: dict[str, int],
    caps: dict[str, int],
) -> None:
    """調達後の国庫を必須の支出に先に配り、不足時は裁量分の月割りを取り置きまでに絞る。"""
    groups = funds.groups(order)
    essential = [[item for item in group if item not in DISCRETIONARY] for group in groups]
    discretionary = [[item for item in group if item in DISCRETIONARY] for group in groups]
    priority = [group for group in essential + discretionary if group]
    cash = max(0, funds.spendable(island))
    if sum(planned.values()) > cash:
        room = cash - sum(amount for item, amount in planned.items() if item not in DISCRETIONARY)
        allocated = funds.allocate(planned, discretionary, {}, max(0, room))
        limits = {item: allocated.get(item, 0) for item in DISCRETIONARY}
        reduced = sum(planned.get(item, 0) - limit for item, limit in limits.items())
        if reduced:
            island.stats["bonds.cb_financing_cut"] = reduced
        if room < 0:
            island.stats["bonds.cb_financing_short"] = -room
        caps = {**caps, **limits}
    # 予算を開く前に済ませた償還・利払いも、当月の支出に数える。
    bonds_paid = funds.spent(island).get(BONDS, 0)
    funds.open_treasury(island, planned, priority, caps)
    funds.fiscal_state(island)["used"][BONDS] = bonds_paid
    island.scratch[BUDGET_FINANCED] = True


# --- 命令 -------------------------------------------------------------------------


def check_taxes(island: IslandState, payload: dict[str, Any], defs: Defs) -> None:
    if not any(key in payload for key in TAXES):
        raise OrderFailed("reason_invalid_payload")


def set_taxes(island: IslandState, payload: dict[str, Any], ctx: StageContext) -> None:
    """税率（%）を決める。書いた税だけ変わり、次の段から効く。"""
    policy = island.policy
    for key in TAXES:
        if key in payload:
            setattr(policy, key, to_basis(payload[key] / 100))
    island.log.append(
        LogEntry("taxes_set", {key: getattr(policy, key) * 100 / BASIS for key in TAXES})
    )


def check_budget(island: IslandState, payload: dict[str, Any], defs: Defs) -> None:
    if not payload:
        raise OrderFailed("reason_invalid_payload")


def set_budget(island: IslandState, payload: dict[str, Any], ctx: StageContext) -> None:
    """年の予算を決める（毎ターンその12分の1まで使う）。

    決められるのは fiscal.budget_items の項目。
    """
    items = ctx.config.get("fiscal.budget_items")
    for item in sorted(payload):
        if item in items:
            island.policy.budget[item] = int(payload[item])
            island.log.append(
                LogEntry("budget_set", {"item": f"budget_{item}", "amount": int(payload[item])})
            )


def register(registry: Registry) -> None:
    registry.add_stage(Budget())
    registry.add_order(OrderHandler("set_taxes", execute=set_taxes, check=check_taxes))
    registry.add_order(OrderHandler("set_budget", execute=set_budget, check=check_budget))
