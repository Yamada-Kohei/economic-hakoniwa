"""公務の施設（学校・大学・病院）を全力で動かす 1 か月の費用。

標準の計画が決める教育費と医療費（autoplan.py の _service_cost）と、国庫の取り置きの下限
（economy/health.py の planned）が、同じ数を使います。
"""

from __future__ import annotations

from hakoniwa_core import facilities as fac
from hakoniwa_core.config import GameConfig
from hakoniwa_core.defs import Defs
from hakoniwa_core.economy import engineer_pay
from hakoniwa_core.state import Facility, IslandState
from hakoniwa_core.units import money_of


def month(island: IslandState, defs: Defs, config: GameConfig, f: Facility) -> int:
    """公務の施設 f（工事中でもよい）を全力で動かす 1 か月の費用: 職員の賃金（技術者は一般より高い
    分も）と、値幅の上端の値段で買う教材や薬の代金。"""
    wage = island.economy.average_wage or config.get("labor.initial_wage")
    band = 1 + config.get("market.band")
    total = fac.workers_of(defs, f) * wage
    engineers = fac.engineers_of(defs, f)
    if engineers:
        pay = engineer_pay.outlook(island, defs, config, f, wage)
        total += engineers * max(0, pay - wage)
    for good, qty in fac.recipe_of(defs, f)["inputs"].items():
        total += money_of(int(island.economy.prices.get(good, 0) * band), qty)
    return total
