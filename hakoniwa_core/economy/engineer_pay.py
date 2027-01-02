"""技術者の空き席と賃金の目安（LB-52・FM-101）。"""

from collections.abc import Iterator

from hakoniwa_core import facilities as fac
from hakoniwa_core.config import GameConfig
from hakoniwa_core.defs import Defs
from hakoniwa_core.economy import is_public_service, is_stopped, plan
from hakoniwa_core.state import Facility, IslandState
from hakoniwa_core.units import scale_price

REFERENCE = "engineer_pay_reference"


def vacancies(island: IslandState) -> Iterator[tuple[Facility, int, int]]:
    """施設、技術者の席、空いた席。止まった施設と占領された施設は前の人数が残る。"""
    for f in island.facilities:
        seats = f.economy.get("engineers_wanted", 0)
        if seats and not is_stopped(f) and not f.ext.get("occupied"):
            yield f, seats, max(0, seats - f.economy.get("engineers", 0))


def reference(island: IslandState, config: GameConfig) -> int:
    """島の平均賃金 × 初めの倍率 ×（1 ＋ 空き率）。実際の技術者の賃金にはよらない。"""
    if REFERENCE in island.scratch:
        return island.scratch[REFERENCE]
    total = empty = 0
    for _, seats, missing in vacancies(island):
        total += seats
        empty += missing
    ratio = config.get("labor.engineer_wage_ratio")
    return scale_price(island.economy.average_wage, ratio * (1 + (empty / total if total else 0)))


def refresh(island: IslandState, config: GameConfig) -> None:
    """賃金の見直し中と平均賃金の更新後にそれぞれ一度だけ数え、同じ段の見積もりで使い回す。"""
    island.scratch.pop(REFERENCE, None)
    island.scratch[REFERENCE] = reference(island, config)


def public_pay(island: IslandState, defs: Defs, config: GameConfig, wage: int) -> int:
    """公務の施設（病院。PO-76）の技術者の賃金: 賃金を自分で決める施設が、技術者の席の人に今付けて
    いる賃金の平均（公務の一般の職員が、島の平均賃金なのと同じ）。技術者を雇う施設がほかになければ、
    一般の賃金 wage の決まった倍（labor.engineer_wage_ratio）。一般の賃金より下げない。"""
    paid = seated = 0
    for f in island.facilities:
        hired = f.economy.get("engineers", 0)
        if (
            hired
            and "engineer_wage" in f.economy
            and not is_public_service(defs, f)
            and not is_stopped(f)
            and not f.ext.get("occupied")
        ):
            seated += hired
            paid += hired * f.economy["engineer_wage"]
    return max(wage, paid // seated if seated else fac.engineer_wage_of(config, None, wage))


def outlook(island: IslandState, defs: Defs, config: GameConfig, f: Facility, wage: int) -> int:
    """施設 f の技術者の賃金の見込み: 今付けている賃金。まだ雇っていない公務の施設（工事中の
    病院）は、開いた月に付く賃金（public_pay）。"""
    if "engineer_wage" not in f.economy and is_public_service(defs, f):
        return public_pay(island, defs, config, wage)
    return fac.engineer_wage_of(config, f, wage)


def entry_enabled(island: IslandState, defs: Defs, config: GameConfig, kind: str) -> bool:
    return bool(
        config.get("firms.entry_engineer_pay")
        and fac.engineers_needed(defs, kind)
        and not plan.is_planned(island, defs)
    )


def copy_pay(
    island: IslandState, defs: Defs, config: GameConfig, f: Facility, probe: Facility
) -> None:
    """作り方を替えても働き手は同じ。施設の賃金がまだなければ目安で見積もる。"""
    if entry_enabled(island, defs, config, f.kind):
        probe.economy["engineer_wage"] = f.economy.get("engineer_wage") or reference(island, config)
