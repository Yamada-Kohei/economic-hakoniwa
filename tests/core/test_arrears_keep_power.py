"""賃金を全部は払えない月の電気代（LB-55、台帳 W-485。labor.arrears_keep_power）。

雇用の段は、払える人数を「賃金 ＋ 1 人分の電気代」で決めて、電気代の分を手元に残す（電気は次の生産の
段で買う）。前は、残した電気代まで、払いきれなかった人の遅れた賃金に使い、電気を買えずにその月の
仕事が丸ごと止まっていた。
"""

from __future__ import annotations

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger, politics
from hakoniwa_core.economy import dismissal, funds, payer_of
from hakoniwa_core.modules.employment import (
    FACILITY_HOLDS,
    GUARANTEED,
    POWER_HOLDS,
    Employment,
)
from hakoniwa_core.state import ACCOUNTING_SELF, OWNER_PRIVATE, OWNER_STATE
from tests.core.test_job_guarantee import _half
from tests.core.test_recession_round1 import context
from tests.core.test_rules import add, home, make_island, run, with_economy
from tests.core.test_rules import game as game  # noqa: F401  （試験の部品を使い回す）


@pytest.fixture(params=[False, True], ids=["off", "on"])
def keeps(request, game, monkeypatch):  # noqa: F811
    monkeypatch.setitem(game.config.raw["labor"], "arrears_keep_power", request.param)
    return request.param


def _works(game, owner=OWNER_PRIVATE):  # noqa: F811
    """人も原料も電気も足りている町の、2 万人が働く建材工場（独立採算。有期の人はいない）。"""
    island = make_island(game)
    island.regime["economy"] = "mixed"
    home(game, island, 6, 6, 90000, level="city")
    add(island, "thermal_power_plant", 5, 6, stock={"coal": 40000})
    stock = {"wood": 800000}
    works = add(
        island,
        "building_materials_plant",
        6,
        5,
        recipe="wood",
        stock=stock,
        owner=owner,
        accounting=ACCOUNTING_SELF,
    )
    with_economy(game, island, groundwork=True)
    run(game, island, ["employment"])
    assert works.workers == fac.workers_of(game.defs, works)
    works.economy.pop(dismissal.FIXED_TERM, None)
    return island, works


def _cash(game, island, f, months):  # noqa: F811
    """施設の手元のお金を、いまの人の賃金の months か月分にする（余りは国庫へ）。"""
    entity = payer_of(game.defs, game.config, f).entity
    left = round(f.workers * f.economy["wage"] * months)
    ledger.pay(island, entity, ledger.GOV, ledger.money(island, entity) - left, "test")


def _power(game, island, f):  # noqa: F811
    """操業目標に要る人（economy["wanted"]）が働く分の電気代。"""
    return Employment._power_per_worker(island, context(game), f) * f.economy["wanted"]


def test_the_switch_starts_off(game):  # noqa: F811
    assert game.config.get("labor.arrears_keep_power") is False


def test_a_factory_that_pays_most_of_its_wages_keeps_running(game, keeps):  # noqa: F811
    """売れ行きが 4 割に落ちて人を抱えた工場が、賃金の 8 割を払える月。電気代は賃金の 5% ほど。"""
    island, works = _works(game)
    works.economy["target"] = 400
    _cash(game, island, works, 0.8)
    run(game, island, ["employment", "production"])
    assert works.economy[dismissal.HELD] > 0  # 目標に要る人より多く抱えている
    assert works.economy["unpaid"] > 0  # どちらでも、払いきれない人は遅配で残る
    if keeps:
        assert (works.operating_rate, works.status) == (400, "target")
    else:
        assert (works.operating_rate, works.status) == (0, "funds:electricity")


def test_a_factory_that_pays_half_of_the_people_it_needs_runs_at_half(game, keeps):  # noqa: F811
    """全員が要る工場が賃金の半分しか払えない月は、払えた人の分だけ電気を買う。"""
    island, works = _works(game)
    _cash(game, island, works, 0.5)
    run(game, island, ["employment", "production"])
    assert works.economy["unpaid"] > 0
    assert works.status == "funds:electricity"
    if keeps:
        assert 450 < works.operating_rate <= 500
    else:
        assert works.operating_rate == 0


def test_nothing_changes_when_the_wages_are_covered(game, keeps):  # noqa: F811
    """賃金を全部払える月は、どちらでも同じ。"""
    island, works = _works(game)
    _cash(game, island, works, 1.5)
    run(game, island, ["employment", "production"])
    assert works.operating_rate == 1000
    assert "unpaid" not in works.economy


def test_money_from_unfilled_seats_still_pays_the_late_wages(game, keeps):  # noqa: F811
    """先に取り置いた施設が雇いきれなかった席のお金が戻れば、遅配になった人の賃金に使う（電気代を
    残しても足りる）。国庫から払う同じ優先度の製鉄所 2 つで、片方は通える人がいない。"""
    ctx = context(game)
    island = make_island(game)
    island.regime["economy"] = "mixed"
    home(game, island, 5, 6, 30000)
    with_economy(game, island)
    stock = {"iron_ore": 400000, "coal": 200000}
    near = add(island, "steel_mill", 6, 6, owner=OWNER_STATE, stock=stock)
    far = add(island, "steel_mill", 12, 12, owner=OWNER_STATE, stock=stock)
    full = fac.workers_of(game.defs, near)
    near.workers, near.economy["staff"] = full, {"5,6": full}
    payer = payer_of(game.defs, game.config, near)
    assert payer.entity == ledger.GOV and payer == payer_of(game.defs, game.config, far)
    wages = full * island.economy.average_wage
    funds.commit(island, payer, funds.available(island, payer) - wages * 3 // 2)
    Employment().run_island(island, ctx)
    assert far.workers == 0
    assert near.ext["short_wages"]  # 初めの取り置きでは、全員の賃金に足りなかった
    assert near.workers > full * 0.95  # 自然に辞める人の分だけ減る
    assert "unpaid" not in near.economy
    assert funds.available(island, payer) >= _power(game, island, near)


def test_the_next_group_does_not_take_the_power_money(game, keeps):  # noqa: F811
    """国庫の同じ項目から払う施設で、優先度の低い組の賃金に、先の組の電気代を使わない。"""
    ctx = context(game)
    island = make_island(game)
    island.regime["economy"] = "mixed"
    home(game, island, 5, 6, 30000)
    with_economy(game, island)
    plant = {"recipe": "wood", "stock": {"wood": 800000}, "owner": OWNER_STATE}
    first = add(island, "building_materials_plant", 6, 6, **plant)
    second = add(island, "building_materials_plant", 6, 5, **plant)
    first.priority = 9
    payer = payer_of(game.defs, game.config, first)
    assert payer.entity == ledger.GOV and payer == payer_of(game.defs, game.config, second)
    wages = fac.workers_of(game.defs, first) * island.economy.average_wage
    funds.commit(island, payer, funds.available(island, payer) - wages * 3 // 2)
    Employment().run_island(island, ctx)
    assert first.workers > second.workers > 0
    left = funds.available(island, payer)
    power = _power(game, island, first) + _power(game, island, second)
    assert left >= power if keeps else left < power
    assert not island.scratch.get(POWER_HOLDS)  # 雇用の段の間だけの取り置き


def test_the_materials_hold_leaves_the_power_money_once(game, keeps):  # noqa: F811
    """国庫の施設の原料の代金（LB-45）は、賃金と電気代を除いた残りから取り置く。電気代をもう
    取り置いてあるとき（入）に、残りから電気代を 2 度引かない。"""
    ctx = context(game)

    def plant():
        island = make_island(game)
        island.regime["economy"] = "mixed"
        home(game, island, 5, 6, 30000)
        with_economy(game, island)
        stock = {"wood": 9000}  # 今月の分の 4 分の 3 だけあり、次の月の分を買い足す
        works = add(
            island, "building_materials_plant", 6, 6, recipe="wood", stock=stock, owner=OWNER_STATE
        )
        return island, works, payer_of(game.defs, game.config, works)

    island, works, payer = plant()  # お金の足りる国庫で、原料の代金の見込みを見ておく
    assert payer.entity == ledger.GOV
    Employment().run_island(island, ctx)
    materials = island.scratch[FACILITY_HOLDS][works.id][1]
    wages, power = works.workers * works.economy["wage"], _power(game, island, works)
    assert materials > 2 * power > 0
    island, works, payer = plant()  # 賃金と電気代と、原料の代金の半分だけがある国庫
    spare = funds.available(island, payer) - (wages + power + materials // 2)
    funds.commit(island, payer, spare)
    Employment().run_island(island, ctx)
    assert "unpaid" not in works.economy
    assert island.scratch[FACILITY_HOLDS][works.id][1] == materials // 2
    assert funds.available(island, payer) == power


def test_guaranteed_jobs_leave_the_power_money(game, keeps):  # noqa: F811
    """計画経済の雇用の保障（LB-46）で配る人の賃金にも、残した電気代は使わない。"""
    ctx = context(game)
    island, mill = _half(game)
    Employment().run_island(island, ctx)
    need, wage = mill.economy["wanted"], mill.economy["wage"]
    island, mill = _half(game)
    payer = payer_of(game.defs, game.config, mill)
    funds.commit(island, payer, funds.available(island, payer) - need * wage * 12 // 10)
    Employment().run_island(island, ctx)
    assert mill.economy["wanted"] == need
    assert mill.economy[GUARANTEED] > 0  # 残りのお金で配れる分は配る
    left, power = funds.available(island, payer), _power(game, island, mill)
    assert power > 0
    assert left >= power if keeps else left < wage


def test_drafted_workers_leave_the_power_money(game, keeps):  # noqa: F811
    """動員した人の賃金にも、残した電気代は使わない。"""
    island, works = _works(game, owner=OWNER_STATE)
    island.regime["politics"] = "totalitarian"
    island.ext.setdefault(politics.KEY, {})["mobilized"] = 0.05
    works.economy["target"] = 400
    works.workers, works.economy["staff"] = 0, {}
    need = fac.workers_of(game.defs, works) * 4 // 10
    entity = payer_of(game.defs, game.config, works).entity
    money = need * works.economy["wage"] * 12 // 10
    ledger.pay(island, entity, ledger.GOV, ledger.money(island, entity) - money, "test")
    run(game, island, ["employment", "production"])
    assert works.economy["mobilized"] > 0
    if keeps:
        assert works.operating_rate >= 400
    else:
        assert (works.operating_rate, works.status) == (0, "funds:electricity")
