"""政策支出のための国債の発行枠。税収と発行実績を同じターンの窓で数える。"""

from hakoniwa_core import ledger
from hakoniwa_core.config import GameConfig
from hakoniwa_core.state import IslandState
from hakoniwa_core.turn.context import StageContext
from hakoniwa_core.units import part, to_basis

HISTORY = "deficit_rule_history"
ISSUED = "deficit_rule_issued"
CUT = "deficit_rule_cut"
TAX_KINDS = {"tax_income", "tax_consumption", "tax_corporate", "tax_arrears_paid", "tariff"}


def enabled(config: GameConfig) -> bool:
    return config.get("bonds").get("deficit_rule", {}).get("enabled", False)


def _previous(island: IslandState, ctx: StageContext) -> list[list[int]]:
    first = ctx.turn - ctx.config.get("bonds.deficit_rule.window_turns") + 1
    return [row for row in island.economy.finance.get(HISTORY, []) if first <= row[0] < ctx.turn]


def _taxes(island: IslandState) -> int:
    return sum(
        entry.amount
        for entry in island.journal
        if entry.debit == ledger.TREASURY_ACCOUNT and entry.kind in TAX_KINDS
    )


def remaining(island: IslandState, ctx: StageContext) -> int:
    """入札時点までに実際に入った税で計算する。入札より後の税は履歴に加え、次回から使う。"""
    previous = _previous(island, ctx)
    taxes = _taxes(island) + sum(row[1] for row in previous)
    issued = island.scratch.get(ISSUED, 0) + sum(row[2] for row in previous)
    return max(0, part(taxes, to_basis(ctx.config.get("bonds.deficit_rule.max_ratio"))) - issued)


def count_issue(island: IslandState, amount: int) -> None:
    island.scratch[ISSUED] = island.scratch.get(ISSUED, 0) + amount


def record(island: IslandState, ctx: StageContext) -> None:
    """ターンの最後に、この月の確定額を保存する。古い世界は入にした月から記録を始める。"""
    island.economy.finance[HISTORY] = [
        *_previous(island, ctx),
        [ctx.turn, _taxes(island), island.scratch.get(ISSUED, 0)],
    ]
    cut = sum(island.scratch.get(CUT, {}).values())
    if cut:
        island.stats["bonds.deficit_cut"] = cut
