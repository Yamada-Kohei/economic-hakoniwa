"""財政: ターンの初めの国庫の取り置き（予算の段 budget）と、税率・予算の命令。

予算の段は、支出の項目ごとに「前のターンの支出 × (1 + fiscal.reserve_margin)」を見積もり
（国債は今のターンの利払いと償還。子育ての手当は今の率で要る額。兵の賃金と食べ物・病院の費用は、
今要る額より下げない）、fiscal.payment_order の順に国庫を取り置きます
（hakoniwa_core/economy/funds.py）。年の予算を決める項目（fiscal.budget_items）は、予算の
12分の1までしか使えません。
"""

from __future__ import annotations

from typing import Any

from hakoniwa_core import ledger
from hakoniwa_core.config import GameConfig
from hakoniwa_core.dates import TURNS_PER_YEAR as YEAR
from hakoniwa_core.defs import Defs
from hakoniwa_core.economy import BONDS, CHILD_ALLOWANCE, HEALTH, arrears, family, funds, health
from hakoniwa_core.economy import plan as planning
from hakoniwa_core.economy.debt import due
from hakoniwa_core.modules import military
from hakoniwa_core.registry import IslandStage, OrderFailed, OrderHandler, Registry
from hakoniwa_core.state import IslandState, LogEntry
from hakoniwa_core.trade import tenders, traders
from hakoniwa_core.turn.context import StageContext
from hakoniwa_core.units import BASIS, money_of, part, to_basis

TAXES = ("income_tax", "corporate_tax", "consumption_tax")


class Budget(IslandStage):
    name = "budget"

    def run_island(self, island: IslandState, ctx: StageContext) -> None:
        if not island.has_economy:
            return
        fiscal = ctx.config.get("fiscal")
        margin = to_basis(fiscal["reserve_margin"])
        estimates = {
            item: amount + part(amount, margin) for item, amount in island.economy.spending.items()
        }
        # 国債は利払いの分だけ取り置く。満期の償還は国債の段で、足りない分を借り換えて払う
        # （償還の額面を先に取り置くと、ほかの支出の取り置きが国庫に残らない）
        estimates[BONDS] = due(island, ctx.turn, redemptions=False)
        # 前のターンまでの未払い賃金は、今月の人件費と失業手当の後に残ったお金で払う（回5。雇用の
        # 段の初めに払う。今月の分を止めてまで先に返さない）
        estimates[arrears.ARREARS] = arrears.total(island, ledger.GOV)
        # 売りの二国間契約で国の倉庫に足りない分の買い（FX-24）。外国との約束なので国債の利払いの次
        supply = traders.contract_supply_plan(island, ctx.config, ctx.defs.goods, ctx.turn)
        estimates[traders.CONTRACT_SUPPLY] = sum(
            money_of(limit, qty) for qty, limit in supply.values()
        )
        # 入札の契約の罰金の払い（FX-72）も、同じ契約の項目に取り置く
        estimates[traders.CONTRACT_SUPPLY] += tenders.budget_due(island)
        # 計画経済の価格の補助（PL-60）: 前のターンの差し引き後の不足に余裕を足した額（上の
        # 見積もり）に、払いきれずに持ち越した国の未払いを足す（次のターンに先に払う）
        owed = planning.owed_total(island)
        if owed:
            item = planning.PRICE_SUBSIDY
            estimates[item] = estimates.get(item, 0) + owed
        # 子育ての手当（PO-77）は、前のターンの額でなく、今の率で要る額を見積もる。前のターンの額は
        # 始めた月に 0 で、国庫の苦しい国では後ろの公共事業が先に全部を取り置き、ずっと払われない
        need = family.monthly_cost(island, ctx.config, family.rate_of(island, ctx.config))
        if need or CHILD_ALLOWANCE in estimates:
            estimates[CHILD_ALLOWANCE] = need + part(need, margin)
        caps = {
            item: island.policy.budget.get(item, 0) // YEAR
            for item in funds.budget_items(ctx.config)
        }
        floors = {
            **military.planned(island, ctx.config),  # 兵の賃金と食べ物（MI-13）
            **health.planned(island, ctx.defs, ctx.config),  # 病院の賃金と薬（PO-76）
        }
        for item, amount in floors.items():
            estimates[item] = max(estimates.get(item, 0), min(amount, caps.get(item, 0)))
        funds.open_treasury(island, estimates, fiscal["payment_order"], caps)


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


def check_budget_settings(
    island: IslandState, payload: dict[str, Any], defs: Defs, config: GameConfig
) -> None:
    """医療費（PO-76）は、病院の切り替えが入の世界だけ。"""
    if HEALTH in payload and not health.enabled(config):
        raise OrderFailed("reason_health_off")


def set_budget(island: IslandState, payload: dict[str, Any], ctx: StageContext) -> None:
    """年の予算を決める（毎ターンその12分の1まで使う）。

    決められるのは fiscal.budget_items の項目。
    """
    items = funds.budget_items(ctx.config)
    for item in sorted(payload):
        if item in items:
            island.policy.budget[item] = int(payload[item])
            island.log.append(
                LogEntry("budget_set", {"item": f"budget_{item}", "amount": int(payload[item])})
            )


def register(registry: Registry) -> None:
    registry.add_stage(Budget())
    registry.add_order(OrderHandler("set_taxes", execute=set_taxes, check=check_taxes))
    registry.add_order(
        OrderHandler(
            "set_budget",
            execute=set_budget,
            check=check_budget,
            check_settings=check_budget_settings,
        )
    )
