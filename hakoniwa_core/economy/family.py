"""子育ての手当（PO-77。2027-01-01、W-510。game.yaml の population.child_allowance）。

国が命令 set_labor_policy の child_allowance で決めた率（子ども 1 人に毎月、平均賃金の何割か）を、
賃金の段で国庫から家計へ払います。子どもの数は住民の education.children（学校と同じ数え方）で、
所得の線も税も付けず、どの層の家計にも人数の割で配ります。年の予算は持たず、失業手当と同じく
要るだけ払います（支払いの順番は fiscal.payment_order）。国庫が足りなければ払えた分だけを配り、
残りは借りに残しません。

生まれる割合は、そのターンに実際に払えた率の分だけ上がります（birth_factor。人口の段が掛ける）。
"""

from __future__ import annotations

from hakoniwa_core import ledger
from hakoniwa_core.config import GameConfig
from hakoniwa_core.economy import CHILD_ALLOWANCE, Payer, funds, household
from hakoniwa_core.economy.households import add_income
from hakoniwa_core.state import IslandState
from hakoniwa_core.units import BASIS, part, round_money, to_basis

SWITCH = "population.child_allowance.enabled"
PAID = (
    "child_allowance_paid"  # island.scratch: このターンに払えた率（平均賃金に対する割合。0〜max）
)


def enabled(config: GameConfig) -> bool:
    return bool(config.get(SWITCH))


def rate_of(island: IslandState, config: GameConfig) -> int:
    """手当の率（1 万分の 1）。切り替えが切なら 0、上限（max）より多くは払わない。"""
    if not enabled(config):
        return 0
    return min(
        island.policy.child_allowance, to_basis(config.get("population.child_allowance.max"))
    )


def children_of(people: int, config: GameConfig) -> int:
    return round_money(people * config.get("education.children"))


def monthly_cost(island: IslandState, config: GameConfig, rate: int) -> int:
    """率 rate（1 万分の 1）で 1 ターンに要るお金。"""
    people = sum(h["persons"] for h in island.economy.households.values())
    return children_of(people, config) * part(island.economy.average_wage, rate)


def pay(island: IslandState, config: GameConfig) -> None:
    """手当を家計へ払い、払えた率を island.scratch に、払った額と足りなかった額を統計に残す。"""
    rate = rate_of(island, config)
    want = monthly_cost(island, config, rate) if rate > 0 else 0
    if want <= 0:
        return
    payer = Payer(ledger.GOV, CHILD_ALLOWANCE)
    total = min(want, funds.available(island, payer))
    persons = {n: h["persons"] for n, h in sorted(island.economy.households.items())}
    left, rest = total, sum(persons.values())
    for layer, count in persons.items():
        amount = left * count // rest if rest else 0
        left -= amount
        rest -= count
        if amount > 0:
            funds.pay(island, payer, household(layer), amount, "child_allowance")
            add_income(island, layer, amount)
    island.scratch[PAID] = rate / BASIS * total / want
    island.stats["child_allowance.paid"] = total
    island.stats["child_allowance.unpaid"] = want - total


def birth_factor(island: IslandState, config: GameConfig) -> float:
    """手当で、生まれる割合が何倍になるか。"""
    paid = island.scratch.get(PAID, 0.0)
    return 1 + config.get("population.child_allowance.births") * paid if paid > 0 else 1.0
