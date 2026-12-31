"""民営の段階工事でそろえる機械と、値下がりを見込む融資（FM-104・BK-60）。"""

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core import stock
from hakoniwa_core.economy import OWNERS, banks, equipment, producer_services
from hakoniwa_core.game import load_game
from hakoniwa_core.modules import construction, firms
from hakoniwa_core.modules.employment import Employment
from hakoniwa_core.modules.firms import EntryExit
from hakoniwa_core.state import Facility, IslandState, Tile, WorldState
from tests.core.test_finance import context
from tests.core.test_grade_expected_sales import PRICES


@pytest.fixture(scope="module")
def game():
    return load_game()


@pytest.fixture
def farm(game, monkeypatch):
    f = Facility(1, "farm", 0, 0, built=True, owner="private", accounting="self_supporting")
    f.economy.update(wage=10_000, expected={"grain": 4_400})
    tiles = [Tile(x, y, "plain") for y in range(2) for x in range(2)]
    island = IslandState(1, "", 0, 0, 2, tiles, facilities=[f])
    island.economy.started = 0
    island.economy.prices.update(PRICES)
    island.policy.corporate_tax = 2_000
    ctx = context(game, WorldState(0, 1, {1: island}))
    ctx.turn = game.config.get("firms.recipe_turns") - f.id
    assert game.config.get("firms.grade_by_use") is False
    assert game.config.get("loans.grade_price_drop") == 0
    monkeypatch.setitem(game.config.raw["firms"], "grade_expected_sales", True)
    monkeypatch.setitem(game.config.raw["firms"], "grade_by_use", True)
    monkeypatch.setitem(game.config.raw["market"], "target_step", 0.1)
    return island, ctx, f


def estimate(farm, prices=PRICES, room=None):
    island, ctx, f = farm
    grade = fac.grade_of(f) + 1
    step = fac.grade_steps(ctx.defs, f.kind)[grade - 1]
    upper = fac.regrade(ctx.defs, f.kind, f.recipe, grade)
    return EntryExit()._grade_estimate(island, ctx, f, upper, step, prices, 0, room or {})


def test_grade_part_and_return(farm):
    _, ctx, _ = farm
    result = estimate(farm)
    # 工事前は 4.4 / 20、工事後は 4.4 / 22 が売れる。傷みも費用も 3 割。
    assert result.part == 300
    assert result.capital == 2_070_000
    assert result.earnings == 1_851_000
    assert result.annual_return == ((1_851_000 - 1_100_000) * 12 - 14_100) * 0.8 / 2_070_000
    assert EntryExit._grade_part(ctx.config, {"a": 100, "b": 200}, {"a": 20, "b": 120}) == 700


@pytest.mark.parametrize("case", ["state", "off", "farm", "ranch"])
def test_no_partial_work_outside_machine_grades(farm, case, monkeypatch):
    _, ctx, f = farm
    if case == "state":
        f.owner = "state"
    elif case == "off":
        monkeypatch.setitem(ctx.config.raw["firms"], "grade_expected_sales", False)
    else:
        f.kind = case
        f.ext[fac.GRADE] = 1
        f.recipe = fac.regrade(ctx.defs, f.kind, f.recipe, 1)
    result = estimate(farm)
    assert result.part is None
    monkeypatch.setitem(ctx.config.raw["firms"], "grade_by_use", False)
    assert result == estimate(farm)


def funding(island, monkeypatch, loan=True):
    """出資する層と貸せる銀行を置き、融資額と返済額は実際の審査で決める。"""
    island.economy.households[OWNERS] = {}
    monkeypatch.setattr(firms, "owners_spare", lambda *_: 10**9)
    monkeypatch.setattr(banks, "active_banks", lambda *_: ["bank"] if loan else [])
    monkeypatch.setattr(banks, "labor_ratio", lambda *_: 1)
    monkeypatch.setattr(banks, "lending_stopped", lambda *_: False)
    monkeypatch.setattr(banks, "margin_of", lambda *_: 0)
    monkeypatch.setattr(banks, "exposure_room", lambda *_: 10**9)
    monkeypatch.setattr(banks, "capital_room", lambda *_: 10**9)


@pytest.mark.parametrize("sold, part", [(4_400, 300), (20_000, 1000)])
def test_start_scales_funding_materials_and_labor(farm, monkeypatch, sold, part):
    island, ctx, f = farm
    f.economy["expected"]["grain"] = sold
    entry = EntryExit()
    funding(island, monkeypatch)
    monkeypatch.setattr(entry, "_threshold", lambda *_: 0)
    monkeypatch.setattr(entry, "_supplied", lambda *_: set(PRICES))
    monkeypatch.setattr(entry, "_market_room", lambda *_: {"grain": 2_000 if sold == 20_000 else 0})
    monkeypatch.setattr(firms, "average_prices", lambda *_: PRICES)
    monkeypatch.setattr(firms.freight_rates, "facility_rates", lambda *_: {})
    paid = []
    monkeypatch.setattr(firms, "invest", lambda *args: paid.append(args[3]))
    monkeypatch.setattr(banks, "lend", lambda *args: paid.append(args[3]))
    entry._raise_grades(island, ctx)
    site = island.facilities[1]
    assert site.ext[fac.PART] == part
    assert fac.total_progress(ctx.defs, site) == 3000
    assert fac.materials_of(ctx.defs, site) == {"machinery": 2 * part, "steel": 5 * part}
    assert fac.construction_labor(ctx.defs, site) == part // 5
    assert paid == [2_277 * part, 5_313 * part]


def complete(farm, part=300, own=False):
    island, ctx, f = farm
    grade = fac.grade_of(f) + 1
    site = Facility(2, f.kind, -1, -1, owner=f.owner)
    site.ext.update({fac.GRADE_TO: grade, fac.EXPANDS: f.id, fac.SITE: [0, 0]})
    if part is not None:
        site.ext[fac.PART] = part
    if own:
        site.ext[fac.OWN_MATERIALS] = {"materials": {"steel": 400}, "labor": 1}
        assert fac.materials_of(ctx.defs, site)["steel"] == 1_100
    island.facilities.append(site)
    construction._merge_expansion(island, site, ctx)
    assert fac.grade_of(f) == grade
    assert fac.PART not in f.ext


@pytest.mark.parametrize("case", ["new", "worn", "own", "lumber"])
def test_completed_equipment_is_previous_plus_materials(farm, case):
    _, ctx, f = farm
    if case == "worn":
        f.economy[equipment.EQUIPMENT] = {"wood": 2_500}
    if case == "lumber":
        f.kind = "lumber_camp"
        f.ext[fac.GRADE] = 1
        f.recipe = fac.regrade(ctx.defs, f.kind, f.recipe, 1)
        f.economy[equipment.EQUIPMENT] = {"machinery": 400, "steel": 800}
    before = equipment.holdings(ctx.defs, f)
    added = (
        {"machinery": 900, "steel": 900} if case == "lumber" else {"machinery": 600, "steel": 1_500}
    )
    complete(farm, own=case == "own")
    for good, qty in added.items():
        before[good] = before.get(good, 0) + qty
    assert equipment.holdings(ctx.defs, f) == before
    assert fac.machine_ratio(f) == (325 if case == "lumber" else 300)
    assert f.ext[fac.MACHINES_BY_USE]


@pytest.mark.parametrize(
    "part, enabled, marked", [(1000, True, True), (300, False, False), (None, True, False)]
)
def test_completion_uses_site_part_and_current_switch(farm, monkeypatch, part, enabled, marked):
    _, ctx, f = farm
    monkeypatch.setitem(ctx.config.raw["firms"], "grade_by_use", enabled)
    complete(farm, part)
    assert fac.machine_ratio(f) == (part or 1000)
    assert (fac.MACHINES_BY_USE in f.ext) == marked


@pytest.mark.parametrize(
    "target, fuel, share", [(300, 1000, 1000), (600, 1000, 666), (0, 1000, 1000), (600, 500, 333)]
)
def test_machines_work_first_then_fuel_limits_them(farm, target, fuel, share):
    _, ctx, f = farm
    complete(farm, 400)
    f.economy.update(target=target, fuel_share=fuel)
    recipe = fac.recipe_of(ctx.defs, f)
    assert recipe["inputs"]["fuel"] == 350 * share // 1000
    del f.ext[fac.MACHINES_BY_USE]
    assert fac.recipe_of(ctx.defs, f)["inputs"]["fuel"] == 140 * fuel // 1000


def test_repair_and_maintenance_follow_target(farm):
    _, ctx, f = farm
    complete(farm, 400)
    f.economy["target"] = 200
    args = ctx.defs, ctx.config, f
    assert not equipment.needs_repair(*args)
    assert not equipment.wants(*args)
    assert producer_services.repair_share(*args, "machinery") < 1
    f.economy["target"] = 600
    assert equipment.needs_repair(*args)
    assert equipment.wants(*args) == {"machinery": 600, "steel": 1500}
    assert equipment.wants(*args, {"machinery": 900, "steel": 300}) == {
        "machinery": 600,
        "steel": 300,
    }
    del f.ext[fac.MACHINES_BY_USE]
    f.economy["target"] = 200
    assert equipment.needs_repair(*args)
    assert equipment.wants(*args) == {"machinery": 1200, "steel": 3000}
    assert producer_services.repair_share(*args, "machinery") == 1.0


@pytest.mark.parametrize("switch", ["grade_expected_sales", "grade_by_use"])
def test_switch_off_before_fuel_refresh(farm, monkeypatch, switch):
    island, ctx, f = farm
    complete(farm, 400)
    f.economy["target"] = 300
    stock.add(f.stock, fac.FUEL, 21, 0, ctx.defs.goods)
    fac.refresh_fuel(ctx.defs, f)
    assert f.economy[fac.FUEL_SHARE] == 200
    monkeypatch.setitem(ctx.config.raw["firms"], switch, False)
    Employment().run_island(island, ctx)
    assert fac.MACHINES_BY_USE not in f.ext
    assert f.economy[fac.FUEL_SHARE] == 500
    assert fac.machine_ratio(f) == 400


def test_restart_and_nationalization_keep_machines(farm):
    island, ctx, f = farm
    complete(farm, 400)
    f.economy["foreclosed"] = {"price": 0}
    firms.restart(island, ctx, f, "private", 0)
    assert f.ext[fac.MACHINES_BY_USE] and fac.machine_ratio(f) == 400
    firms.nationalize(island, {"x": 0, "y": 0}, ctx)
    assert f.owner == "state"
    assert f.ext[fac.MACHINES_BY_USE] and fac.machine_ratio(f) == 400


@pytest.mark.parametrize(
    "expected, by_use, drop, loan, old, refused",
    [
        (True, True, 0.3, True, 0, True),
        (True, False, 0.3, True, 0, True),
        (True, True, 0, True, 0, False),
        (True, True, 0.3, False, 0, False),
        (True, True, 0.3, False, 1, True),
        (False, True, 0.3, True, 0, False),
    ],
)
def test_grade_price_drop_and_service(
    farm, monkeypatch, expected, by_use, drop, loan, old, refused
):
    island, ctx, f = farm
    funding(island, monkeypatch, loan)
    monkeypatch.setattr(banks, "debt_service", lambda *_: old)
    monkeypatch.setitem(ctx.config.raw["firms"], "grade_expected_sales", expected)
    monkeypatch.setitem(ctx.config.raw["firms"], "grade_by_use", by_use)
    monkeypatch.setitem(ctx.config.raw["loans"], "grade_price_drop", drop)
    prices = PRICES | {"grain": 100_000}
    result = estimate(farm, prices)
    if expected and drop:
        assert result.earnings == 91_000 and result.price_earnings == -41_000
    else:
        assert result.price_earnings is None
    monkeypatch.setattr(firms, "invest", lambda *_: None)
    monkeypatch.setattr(banks, "lend", lambda *_: None)
    failure = EntryExit()._build(
        island,
        ctx,
        f.kind,
        f.recipe,
        (0, 0),
        result.capital,
        prices,
        0,
        grade=(1, result.earnings),
        grade_part=result.part,
        price_earnings=result.price_earnings,
    )
    if refused:
        assert failure is not None and failure[0] == "loan_short_when_cheap"
        assert island.stats["firms.grade_price_refused"] == 1
    else:
        assert failure is None
        assert "firms.grade_price_refused" not in island.stats
        assert island.facilities[-1].ext.get(fac.PART) == result.part


def test_coverage_still_required_and_exact_service_accepted(farm, monkeypatch):
    island, ctx, f = farm
    funding(island, monkeypatch, False)
    monkeypatch.setattr(banks, "debt_service", lambda *_: 100)
    monkeypatch.setitem(ctx.config.raw["loans"], "coverage", 1.2)
    finance = EntryExit()._finance
    assert finance(island, ctx, 10, 120, f.kind, f, price_earnings=100) == []
    assert (
        finance(island, ctx, 10, 119, f.kind, f, price_earnings=100)[0] == "loan_short_of_coverage"
    )
    # いつもの審査に落ちる工事は、値下がりの審査にも落ちるとしても、いつものわけで断り、数えない
    assert (
        finance(island, ctx, 10, 119, f.kind, f, price_earnings=99)[0] == "loan_short_of_coverage"
    )
    assert "firms.grade_price_refused" not in island.stats


@pytest.mark.parametrize("pos", [(0, 0), (1, 0)])
def test_entry_and_expansion_do_not_check_price_drop(farm, monkeypatch, pos):
    island, ctx, f = farm
    entry = EntryExit()
    checks = []

    def inspect(*args, price_earnings=None, **kwargs):
        checks.append((args[2], args[3], args[5], price_earnings))
        return ("no_owners", {})

    monkeypatch.setattr(entry, "_finance", inspect)
    for drop in (0, 0.3):
        monkeypatch.setitem(ctx.config.raw["loans"], "grade_price_drop", drop)
        entry._build(island, ctx, f.kind, f.recipe, pos, 100_000, PRICES, 0)
    assert checks[0] == checks[1]
    assert checks[0][2] is (f if pos == (0, 0) else None)
    assert checks[0][3] is None
