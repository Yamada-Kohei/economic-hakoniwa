"""同じ計算を省いた所で、定義や島の状態を替えた後も新しい値を使うこと。"""

from dataclasses import replace
from random import Random

from hakoniwa_core import facilities as fac
from hakoniwa_core import infra, ledger
from hakoniwa_core.defs import Defs
from hakoniwa_core.defs.freeze import freeze
from hakoniwa_core.economy import freight
from hakoniwa_core.modules import employment, firms, market
from hakoniwa_core.modules.infrastructure import Works, forget_upkeep
from hakoniwa_core.trade import merchant
from tests.core.test_infrastructure import _ctx
from tests.core.test_rules import add, freight_island, home, make_island, with_economy
from tests.core.test_rules import game as game  # noqa: F401


def test_makers_follow_the_pack():
    def pack(*kinds):
        recipes = {key: {"outputs": {"ore": 1}} for key in ("a", "b")}
        return freeze({"facilities": {kind: {"recipes": recipes} for kind in kinds}})

    first = Defs(pack("mine", "dig"), {}, ())
    assert first.makers_of("ore") == ("dig", "mine")
    second = replace(first, tables=pack("pit"))
    assert second.makers_of("ore") == ("pit",)
    assert second.makers_of("coal") == ()
    assert first.makers_of("ore") == ("dig", "mine")


def test_entry_supply_lasts_one_record(game, monkeypatch):
    island, far, *_ = freight_island(game)
    ctx = _ctx(game, "market")
    capacity = firms.EntryExit._capacity
    seen = []

    def count(*args, **kwargs):
        result = capacity(*args, **kwargs)
        seen.append(result["wood"])
        return result

    monkeypatch.setattr(firms.EntryExit, "_capacity", staticmethod(count))
    monkeypatch.setattr(firms.EntryExit, "_threshold", staticmethod(lambda *_: 0.1))
    island.scratch[market.WANTED] = {"wood": 10, "steel": 10}
    market.Market._record(island, ctx, {}, {}, {})
    assert len(seen) == 1
    far.ext[fac.SIZE] = 2
    market.Market._record(island, ctx, {}, {}, {})
    assert len(seen) == 2 and seen[1] > seen[0]
    # 差し替えた式は島を変えられるので、財の間でも使い回さない。
    monkeypatch.setitem(ctx.formulas, "entry_return", lambda *a, **kw: firms.entry_return(*a, **kw))
    market.Market._record(island, ctx, {}, {}, {})
    assert len(seen) == 4


def test_capacity_tracks_recipe_size(game):
    island, _, plant, *_ = freight_island(game)
    ctx = _ctx(game, "firms")
    before = {}
    firms.EntryExit._capacity(island, ctx, uses=before)
    plant.ext[fac.SIZE] = 2
    after = {}
    firms.EntryExit._capacity(island, ctx, uses=after)
    assert after == firms.EntryExit._capacity(island, ctx, "inputs")
    assert after["wood"] > before["wood"]


def test_line_work_follows_length_and_supply(game):
    goods = set(game.defs.goods)
    one = firms._line_work(game.defs, 1, goods)
    two = firms._line_work(game.defs, 2, goods)
    assert two["materials"] == {g: 2 * q for g, q in one["materials"].items()}
    goods.clear()
    assert firms._line_work(game.defs, 2, goods)[0] == "materials"


def test_hiring_reorders_after_wage_change(game):
    island = make_island(game)
    home(game, island, 5, 6, 1000)
    home(game, island, 2, 13, 20000, level="metropolis")  # 通勤圏の外で国庫を厚くする
    farms = [add(island, "farm", x, 5) for x in (5, 6)]
    with_economy(game, island)
    stage = employment.Employment()
    stage.run_island(island, _ctx(game))
    for first, second in (farms[::-1], farms):
        before = first.workers
        first.economy["wage"] = 1500
        second.economy["wage"] = 800
        stage.run_island(island, _ctx(game))
        assert first.workers > before
        assert second.economy["poached"] > 0


def test_new_pack_has_its_own_tables_and_output_limits():
    def tables(n):
        return freeze(
            {
                "goods": {"ore": {"unit": "ton", "display_scale": n}},
                "terrain": {"hill": {"level": n}},
                "infrastructure": {"road": {"labor": n}},
                "facilities": {
                    "mine": {
                        "recipes": {
                            "a": {"outputs": {"ore": n}},
                            "b": {"outputs": {"ore": 2}},
                        }
                    }
                },
            }
        )

    first = Defs(tables(5), {}, ())
    assert merchant.cap_of(first, "ore") == first.weight_scale() == 5
    assert first.terrain["hill"]["level"] == first.infrastructure["road"]["labor"] == 5
    second = replace(first, tables=tables(1))
    assert merchant.cap_of(second, "ore") == 2
    assert merchant.cap_of(second, "unknown") == 0
    assert second.terrain["hill"]["level"] == second.infrastructure["road"]["labor"] == 1
    assert second.weight_scale() == 1
    assert merchant.cap_of(first, "ore") == 5


def test_account_name_tracks_bank_and_survives_eviction(game, monkeypatch):
    monkeypatch.setattr(ledger, "_PARSED_MAX", 2)
    monkeypatch.setattr(ledger, "_INSTRUMENTS", {})
    monkeypatch.setattr(ledger, "_PARSED", {})
    island = make_island(game)
    holder = "hh:general"
    for number in (1, 2, 3, 1):
        island.economy.deposit_bank[holder] = number
        bank = ledger.bank_entity(number)
        name = ledger.deposit(island, holder)
        assert ledger.instrument(name) == (ledger.DEPOSIT, bank)
        assert ledger.instrument(ledger.issued(bank, ledger.DEPOSIT)) == ledger.instrument(name)
        assert len(ledger._INSTRUMENTS) <= 2


def test_upkeep_recalculates_after_repair(game):
    island = make_island(game)
    for x in (4, 5):
        infra.set_level(island.tile(x, 5), "road", 550, 600)
    works = Works(island, _ctx(game))
    a, b = works.upkeep()
    assert a.materials == b.materials and a.materials is not b.materials
    assert a.labor == b.labor
    infra.set_level(island.tile(a.x, a.y), "road", 590, 600)
    forget_upkeep(island)
    repaired, other = works.upkeep()
    assert repaired.amount == 10
    assert repaired.labor * 5 == other.labor == b.labor


def test_later_household_rate_uses_current_population(game):
    island, *_ = freight_island(game)
    _, rate = freight.compute(island, game.defs, game.config)
    assert "wood" not in rate.goods
    island.tile(5, 6).population = 0
    island.tile(9, 9).population = 6000
    _, fresh = freight.compute(island, game.defs, game.config)
    assert freight.on(rate, "wood") == freight.on(fresh, "wood") > 0


def test_freight_paths_match_relaxation():
    """違う重さの出発点・行き止まり・海を混ぜ、全辺を繰り返し緩和した結果と比べる。"""
    rng = Random(23)
    size = 6
    for _ in range(40):
        weights = bytes(rng.choice((0, 0, 1, 3, 5, 10)) for _ in range(size**2))
        starts = rng.choices(range(size**2), k=rng.randrange(5))
        expected = [0 if i in starts else -1 for i in range(size**2)]
        changed = True
        while changed:
            changed = False
            for i, d in enumerate(expected):
                if d < 0:
                    continue
                y, x = divmod(i, size)
                for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
                    if 0 <= nx < size and 0 <= ny < size:
                        j = ny * size + nx
                        cost = d + weights[i] + weights[j]
                        if weights[j] and (expected[j] < 0 or cost < expected[j]):
                            expected[j] = cost
                            changed = True
        assert list(freight._search(size, weights, starts)) == expected
