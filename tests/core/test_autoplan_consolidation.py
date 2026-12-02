"""標準の計画の財政再建（autoplan.fiscal_consolidation。2026-12-02、既定は切）。"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core import autoplan, ledger
from hakoniwa_core.dates import TURNS_PER_YEAR
from hakoniwa_core.economy import arrears, debt
from tests.core.test_finance import game as game  # noqa: F401  （試験の部品を使い回す）
from tests.core.test_finance import island_of
from tests.core.test_finance import warmed as warmed  # noqa: F401

TAX_TURN = autoplan.BUDGET_TURNS * 10 + autoplan.TAX_TURN
BUDGET_TURN = autoplan.BUDGET_TURNS * 10


@pytest.fixture
def switch(game, monkeypatch):  # noqa: F811
    monkeypatch.setitem(game.config.raw["autoplan"], "fiscal_consolidation", True)
    return game


def _heavy(island, burden: float, rising: bool, unemployment: float = 0.03) -> None:
    island.stats["bonds.burden"] = burden
    island.stats["unemployment"] = unemployment
    island.stats["treasury"] = 0
    start, end = (2.0, 3.0) if rising else (3.0, 2.0)
    island.economy.finance[debt.DEBT_REVENUE] = [start] + [2.5] * (TURNS_PER_YEAR - 1) + [end]


def test_off_by_default_keeps_taxes(game, warmed):  # noqa: F811
    """切り替えが切なら、借金が重くても未払いがなければ税を上げない（今までどおり）。"""
    assert game.config.get("autoplan.fiscal_consolidation") is False
    island = copy.deepcopy(island_of(warmed, "market"))
    _heavy(island, 0.4, rising=True)
    assert autoplan._tax_order(island, game.config, TAX_TURN) is None


def test_consolidation_raises_consumption_tax_first_then_income_tax(switch, warmed):  # noqa: F811
    """比が 0.15 以上で借金の対収入比が1年前より重ければ、消費税を 1 ポイント上げる。消費税が
    上限なら所得税。法人税は上げない。"""
    island = copy.deepcopy(island_of(warmed, "market"))
    _heavy(island, 0.2, rising=True)
    kind, payload = autoplan._tax_order(island, switch.config, TAX_TURN)
    assert kind == "set_taxes"
    assert payload == {"consumption_tax": 5 + autoplan.CONSOLIDATION_STEP}
    assert autoplan._tax_order(island, switch.config, TAX_TURN + 1) is None  # 見直しのターンだけ
    island.policy.consumption_tax = autoplan.TAX_MAX["consumption_tax"] * 100
    kind, payload = autoplan._tax_order(island, switch.config, TAX_TURN)
    assert payload == {"income_tax": 10 + autoplan.CONSOLIDATION_STEP}
    island.policy.income_tax = autoplan.TAX_MAX["income_tax"] * 100
    assert autoplan._tax_order(island, switch.config, TAX_TURN) is None  # どちらも上限


def test_no_consolidation_while_debt_gets_lighter_or_burden_is_low(switch, warmed):  # noqa: F811
    """比が 0.15 以上でも対収入比が軽くなっていれば締めない。比が 0.15 未満でも締めない。1年分の
    記録がない間も締めない。"""
    island = copy.deepcopy(island_of(warmed, "market"))
    _heavy(island, 0.2, rising=False)
    assert autoplan._tax_order(island, switch.config, TAX_TURN) is None
    _heavy(island, 0.1, rising=True)
    assert autoplan._tax_order(island, switch.config, TAX_TURN) is None
    _heavy(island, 0.2, rising=True)
    island.economy.finance[debt.DEBT_REVENUE] = [2.0, 3.0]
    assert autoplan._tax_order(island, switch.config, TAX_TURN) is None


def test_heavy_burden_consolidates_even_when_falling(switch, warmed):  # noqa: F811
    """比が 0.3 以上なら、借金の対収入比が軽くなっていても締める。"""
    island = copy.deepcopy(island_of(warmed, "market"))
    _heavy(island, 0.35, rising=False)
    kind, payload = autoplan._tax_order(island, switch.config, TAX_TURN)
    assert payload == {"consumption_tax": 6}


def test_slump_pauses_and_gives_back_the_raised_taxes(switch, warmed):  # noqa: F811
    """失業率が 10% を超える不況では、比が重くても締めず、上げた税を所得税、消費税の順に 1 ポイント
    ずつ建国のときの率まで戻す。"""
    island = copy.deepcopy(island_of(warmed, "market"))
    _heavy(island, 0.8, rising=True, unemployment=0.2)
    assert autoplan._tax_order(island, switch.config, TAX_TURN) is None  # 上げた税がない
    island.policy.consumption_tax = 900
    island.policy.income_tax = 1200
    _, payload = autoplan._tax_order(island, switch.config, TAX_TURN)
    assert payload == {"income_tax": 12 - autoplan.CONSOLIDATION_STEP}
    island.policy.income_tax = 1000
    _, payload = autoplan._tax_order(island, switch.config, TAX_TURN)
    assert payload == {"consumption_tax": 9 - autoplan.CONSOLIDATION_STEP}
    # 切り詰めの線も不況の間はいつもの 0.3 のまま
    assert not autoplan._consolidating(island, switch.config)


def test_unpaid_wages_still_raise_both_taxes(switch, warmed):  # noqa: F811
    """賃金の未払いがあれば、今までどおり所得税と消費税を TAX_STEP ずつ上げる（財政再建より先）。"""
    island = copy.deepcopy(island_of(warmed, "market"))
    _heavy(island, 0.2, rising=True)
    arrears.add_wages(island, ledger.GOV, "hh:general", 1_000)
    kind, payload = autoplan._tax_order(island, switch.config, TAX_TURN)
    step = autoplan.TAX_STEP
    assert payload == {"income_tax": 10 + step, "consumption_tax": 5 + step}


def test_taxes_stay_up_until_the_debt_gets_lighter(switch, warmed):  # noqa: F811
    """比が下がっても、借金の対収入比が1年前より重い間は税を戻さない。軽くなれば戻す。"""
    island = copy.deepcopy(island_of(warmed, "market"))
    island.policy.consumption_tax = 900
    _heavy(island, 0.05, rising=True)
    island.stats["treasury"] = 10**15
    assert autoplan._tax_order(island, switch.config, TAX_TURN) is None
    _heavy(island, 0.05, rising=False)
    island.stats["treasury"] = 10**15
    kind, payload = autoplan._tax_order(island, switch.config, TAX_TURN)
    assert payload == {"consumption_tax": 9 - autoplan.TAX_STEP}


def test_spending_cuts_start_at_the_watch_line(switch, game, warmed):  # noqa: F811
    """財政再建の間は、公共事業費の切り詰めを比 0.15 から始める（切り替えが切なら 0.3 から）。"""
    island = copy.deepcopy(island_of(warmed, "market"))
    island.policy.budget["construction"] = 0  # 今の額との差で命令が消えないように
    _heavy(island, 0.25, rising=True, unemployment=autoplan.NATURAL_UNEMPLOYMENT)
    island.stats["inflation"] = 0.0
    _, on = autoplan._budget_order(island, switch.defs, switch.config, BUDGET_TURN)
    switch.config.raw["autoplan"]["fiscal_consolidation"] = False
    _, off = autoplan._budget_order(island, switch.defs, switch.config, BUDGET_TURN)
    assert on["construction"] < off["construction"]


def test_records_keep_a_year_of_debt_to_revenue(warmed):  # noqa: F811
    """記録の段が、市場の持つ借金の対年収入比を1年と1ターン分残す。"""
    island = island_of(warmed, "market")
    history = island.economy.finance[debt.DEBT_REVENUE]
    assert 0 < len(history) <= TURNS_PER_YEAR + 1
    assert history[-1] == pytest.approx(debt.debt_to_revenue(island), abs=1e-4)
    assert debt.market_debt(island) <= debt.total_debt(island)


def test_bond_ladder_sets_terms_once_and_skips_planned(game, warmed, monkeypatch):  # noqa: F811
    """切り替え autoplan.bond_ladder が入なら、計画経済でない島に国債の期間の割合を一度だけ出す。"""
    island = copy.deepcopy(island_of(warmed, "market"))
    assert autoplan._bond_terms_order(island, game.defs, game.config) is None  # 既定は切
    monkeypatch.setitem(game.config.raw["autoplan"], "bond_ladder", True)
    kind, payload = autoplan._bond_terms_order(island, game.defs, game.config)
    assert kind == "set_bond_policy"
    assert payload == {"terms": autoplan.BOND_LADDER}
    island.policy.bond_terms = {"bond_1y": 5_000, "bond_5y": 5_000}  # 命令で決めた後は出さない
    assert autoplan._bond_terms_order(island, game.defs, game.config) is None
    planned = copy.deepcopy(island_of(warmed, "planned"))
    assert autoplan._bond_terms_order(planned, game.defs, game.config) is None
