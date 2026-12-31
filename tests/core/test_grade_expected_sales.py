"""民営の段階工事の採算と融資の審査に使う売れ行き（FM-99）。"""

import pytest

from hakoniwa_core import autoplan, stock
from hakoniwa_core import facilities as fac
from hakoniwa_core.game import load_game
from hakoniwa_core.modules import firms
from hakoniwa_core.modules.firms import EntryExit
from hakoniwa_core.state import Facility, IslandState, WorldState
from hakoniwa_core.trade import offtake, traders
from tests.core.test_finance import context

PRICES = {
    "grain": 500_000,
    "fish": 500_000,
    "fuel": 100_000,
    "machinery": 200_000,
    "steel": 100_000,
}


@pytest.fixture(scope="module")
def game():
    return load_game()


@pytest.fixture
def farm(game):
    f = Facility(1, "farm", 0, 0, built=True, owner="private", accounting="self_supporting")
    f.economy["wage"] = 10_000
    island = IslandState(1, "", 0, 0, 1, [], facilities=[f])
    island.economy.started = 0
    island.policy.corporate_tax = 2_000
    ctx = context(game, WorldState(0, 1, {1: island}))
    ctx.turn = game.config.get("firms.recipe_turns") - f.id
    return island, ctx, f


def estimate(farm, room):
    island, ctx, f = farm
    step = fac.grade_steps(ctx.defs, f.kind)[0]
    upper = fac.regrade(ctx.defs, f.kind, f.recipe, 1)
    return EntryExit()._grade_return(island, ctx, f, upper, step, PRICES, 0, room)


def enable(ctx, monkeypatch):
    monkeypatch.setitem(ctx.config.raw["firms"], "grade_expected_sales", True)


def test_off_ignores_sales_and_full_sales_match_off(farm, monkeypatch):
    _, ctx, f = farm
    assert ctx.config.get("firms.grade_expected_sales") is False
    # 余地がなければ穀物 2 の売上だけを増益から引く。銀行は全力の利益を見る。
    old = ((9_255_000 - 5_000_000 - 1_000_000) * 12 - 47_000) * 0.8 / 6_900_000
    for sold in (0, 10_000, 20_000, 90_000):
        f.economy["expected"] = {"grain": sold}
        assert estimate(farm, {}) == (old, 9_255_000)
    room = {"grain": 5_000}
    full = estimate(farm, room)
    enable(ctx, monkeypatch)
    for sold in (20_000, 90_000):
        f.economy["expected"] = {"grain": sold}
        assert estimate(farm, room) == full


@pytest.mark.parametrize(
    "kind, good, sold, now, later, worn, cost",
    [
        # 全力の利益は穀物 20 → 22、賃金 500 → 171 人分、燃料 0 → 0.35。
        ("farm", "grain", 10_000, 5_000_000 // 2, 9_255_000 * 10 // 22, 47_000, 6_900_000),
        # 魚 24 → 28.8、賃金 600 → 240 人分、燃料 0 → 0.5。
        (
            "fishing_port",
            "fish",
            12_000,
            6_000_000 // 2,
            11_950_000 * 120 // 288,
            72_000,
            10_400_000,
        ),
    ],
)
def test_half_sales_without_room(farm, monkeypatch, kind, good, sold, now, later, worn, cost):
    _, ctx, f = farm
    enable(ctx, monkeypatch)
    f.kind = kind
    f.economy["expected"] = {good: sold}
    for room in (0, -1_000):
        assert estimate(farm, {good: room}) == (((later - now) * 12 - worn) * 0.8 / cost, later)


def test_target_contracts_and_partial_room(farm, monkeypatch):
    island, ctx, f = farm
    enable(ctx, monkeypatch)
    assert estimate(farm, {})[1] == 9_255_000 * 20 // 22
    f.economy.update(target=250, expected={"fish": 1})
    assert estimate(farm, {})[1] == 9_255_000 * 5 // 22
    offtake.contracts(island).append({"maker": f.id, "good": "grain", "qty": 4_000})
    f.economy[offtake.SPOT] = {"grain": 1_000}
    f.economy[traders.CONTRACT_TAKEN] = {"grain": 2_000}
    # 目標の 5 ＋ 商社の純増 3 ＋ 国の 2。増産 2 のうち余地は 1。
    later = 9_255_000 * 11 // 22
    assert estimate(farm, {"grain": 1_000}) == (
        ((later - 2_500_000) * 12 - 47_000) * 0.8 / 6_900_000,
        later,
    )
    f.economy["expected"]["grain"] = -6_000
    assert estimate(farm, {})[1] == 0


def test_largest_sales_share_sets_operation_even_at_a_loss(farm, monkeypatch):
    _, ctx, f = farm
    enable(ctx, monkeypatch)
    outputs = fac.outputs_of

    def two_goods(defs, facility):
        return {**outputs(defs, facility), "straw": 3_000}

    monkeypatch.setattr(fac, "outputs_of", two_goods)
    f.economy.update(wage=100_000, expected={"grain": 1_000, "straw": 2_000})
    # 売上のない副産物も操業の目安にする。赤字でも 2/3 を千分率に丸めない。
    assert estimate(farm, {})[1] == (11_000_000 - 17_100_000 - 35_000) * 2 // 3


def test_idle_farm_waits_for_sales(farm, monkeypatch):
    island, ctx, f = farm
    enable(ctx, monkeypatch)
    entry = EntryExit()
    starts = []
    monkeypatch.setattr(entry, "_threshold", lambda *_: 0.1)
    monkeypatch.setattr(entry, "_supplied", lambda *_: set(PRICES))
    monkeypatch.setattr(firms, "average_prices", lambda *_: PRICES)
    monkeypatch.setattr(firms.freight_rates, "facility_rates", lambda *_: {})

    def record(*args, grade, grade_part, price_earnings):
        assert grade_part is None and price_earnings is None
        starts.append(grade)

    monkeypatch.setattr(entry, "_build", record)
    f.economy["expected"] = {"grain": 0}
    entry._raise_grades(island, ctx)
    assert starts == []
    f.economy["expected"]["grain"] = 20_000
    entry._raise_grades(island, ctx)
    assert starts == [(1, 9_255_000 * 20 // 22)]


def test_only_grade_room_counts_productivity(farm, monkeypatch):
    island, ctx, f = farm
    island.economy.finance["demand"] = {"grain": [30_000, 40_000]}
    f.economy["productivity"] = 1_250
    entry = EntryExit()
    assert entry._market_room(island, ctx) == {"grain": 15_000}
    enable(ctx, monkeypatch)
    assert entry._market_room(island, ctx) == {"grain": 10_000}
    assert entry._capacity(island, ctx) == {"grain": 20_000}


def test_state_plan_still_mechanizes_without_sales(farm, monkeypatch):
    island, ctx, f = farm
    f.owner = "state"
    island.stats.update(labor=1_000, unemployment=0)
    f.economy["expected"] = {"grain": 0}
    for good in ("machinery", "steel", "fuel"):
        stock.add(island.warehouse, good, 10_000, 0, ctx.defs.goods)
    order = autoplan._grade_order(island, ctx.defs, ctx.config)
    assert order == ("build", {"facility": "farm", "x": 0, "y": 0})
    enable(ctx, monkeypatch)
    assert autoplan._grade_order(island, ctx.defs, ctx.config) == order
