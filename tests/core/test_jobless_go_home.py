"""貯金の尽きた失業者は、飢える前に村へ帰る（PO-75、台帳 W-446）。

飢えの蓄えがたまるまで町に残る決まりだけだと、貯金で食べ物を買えるようにした国（LB-53）では、失業した
人が何年も町に残り、支持が下がって暴動で工場が止まった。population.jobless_go_home が入なら、町の
失業している家計のうち、貯金が 1 か月分の食べ物の代に届かない家の人が、空きのある村へ帰る。"""

from __future__ import annotations

import math
import random
from types import SimpleNamespace

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger
from hakoniwa_core.economy import JOBLESS, household
from hakoniwa_core.economy.households import SUPPORT, food_cost
from hakoniwa_core.log import format_log
from hakoniwa_core.modules import population
from hakoniwa_core.modules.population import (
    FED,
    FLED,
    HUNGER,
    Population,
    broke_share,
    jobless_family,
    tile_jobless,
    village_size,
)
from tests.core.test_rules import game as game  # noqa: F401
from tests.core.test_rules import home, make_island, with_economy

TOWN, NEAR, FAR = (9, 9), (12, 12), (4, 4)


def _switch(monkeypatch, game, on: bool) -> None:  # noqa: F811
    monkeypatch.setitem(game.config.raw["population"], "jobless_go_home", on)


def _place(game, months: float, *, people=4000, persons=2000, income=0.0):  # noqa: F811
    """町に仕事のない人が people 人いる島。失業している家計は persons 人で、貯金は 1 か月に足りない
    食べ物の代（代の income 倍は所得で入る）の months か月分。"""
    island = make_island(game)
    home(game, island, *TOWN, people)
    home(game, island, *NEAR, 1000, "village")
    home(game, island, *FAR, 1000, "village")
    with_economy(game, island)
    island.economy.households[JOBLESS]["persons"] = persons
    cost = food_cost(island, game.defs, game.config, persons)
    island.scratch["income"] = {JOBLESS: round(cost * income)}
    entity, goal = household(JOBLESS), round(cost * (1 - income) * months)
    ledger.pay(island, ledger.GOV, entity, goal, "unemployment_benefit")
    assert ledger.money(island, entity) == goal > 0 or months <= 0
    return island, SimpleNamespace(defs=game.defs, config=game.config)


def _go(island, ctx, free=None):
    free = {NEAR: 1400, FAR: 1400} if free is None else free
    return Population._go_home(island, ctx, random.Random(1), free), free


def test_off_is_the_default(game):  # noqa: F811
    assert game.config.get("population.jobless_go_home") is False
    island, ctx = _place(game, 1)
    assert _go(island, ctx)[0] == 0
    assert island.tile(*TOWN).population == 4000
    assert not any(e.kind == "jobless_went_home" for e in island.log)


@pytest.mark.parametrize("months", [0.5, 1, 12, 60])
def test_share_of_homes_without_a_month_of_food(game, months):  # noqa: F811
    """貯金は家ごとに散らばるので、平均で何か月分もあっても、1 か月分に届かない家がある。"""
    island, ctx = _place(game, months)
    assert broke_share(island, ctx.defs, ctx.config) == pytest.approx(
        1 - math.exp(-1 / months), rel=1e-3
    )


def test_income_that_buys_the_food_keeps_people_in_town(game, monkeypatch):  # noqa: F811
    """失業手当で食べ物の代に届けば、貯金がなくても帰らない。届かなければ、足りない分だけを貯金で出す
    月数で見る。"""
    _switch(monkeypatch, game, True)
    island, ctx = _place(game, 1, income=0.75)
    assert broke_share(island, ctx.defs, ctx.config) == pytest.approx(1 - math.exp(-1), rel=1e-3)
    cost = food_cost(island, ctx.defs, ctx.config, 2000)
    island.scratch["income"][JOBLESS] = cost
    assert broke_share(island, ctx.defs, ctx.config) == 0
    assert _go(island, ctx)[0] == 0
    island.economy.households[JOBLESS]["persons"] = 0
    island.scratch["income"][JOBLESS] = 0
    assert broke_share(island, ctx.defs, ctx.config) == 0


@pytest.mark.parametrize("months", [0, 0.1, 1])
def test_family_support_does_not_hold_people_in_town(game, monkeypatch, months):  # noqa: F811
    """家族の支え合いは貯金の足りない分だけ届くので、所得に数えない。数えると、貯金が 0.1 か月分なら
    ほぼ全部が帰るのに、0 になった月は誰も帰らなくなる。"""
    _switch(monkeypatch, game, True)
    island, ctx = _place(game, months)
    if months <= 0:
        island.accounts[household(JOBLESS)] = 0
    alone = broke_share(island, ctx.defs, ctx.config)
    assert alone == pytest.approx(1 - math.exp(-1 / months) if months else 1, rel=1e-3)
    given = round(food_cost(island, ctx.defs, ctx.config, 2000) * max(0, 1 - months))
    island.scratch["income"][JOBLESS] += given
    island.scratch[SUPPORT] = {JOBLESS: given}
    assert broke_share(island, ctx.defs, ctx.config) == pytest.approx(alone)


def test_only_the_jobless_of_the_town_go_to_the_nearest_village(game, monkeypatch):  # noqa: F811
    _switch(monkeypatch, game, True)
    island, ctx = _place(game, 12)
    town = island.tile(*TOWN)
    town.ext["employed"] = fac.labor_force(game.defs, island, town) // 2  # 半分は勤めている
    idle = tile_jobless(game.defs, island, town) * jobless_family(game.defs, island)
    moved, free = _go(island, ctx)
    assert moved == pytest.approx(idle * (1 - math.exp(-1 / 12)), abs=1)
    assert town.population == 4000 - moved
    near = island.tile(*NEAR)
    assert near.population == 1000 + moved and near.ext[FLED] == moved  # 仕事ができれば戻る人
    assert free == {NEAR: 1400 - moved, FAR: 1400}
    assert island.stats["population.went_home"] == moved
    assert "population.fled_to_villages" not in island.stats
    entry = island.log[-1]
    assert entry.kind == "jobless_went_home" and entry.args == {"count": moved}
    assert f"{moved:,}" in format_log(game.defs, entry.kind, entry.args)


def test_villages_stay_villages(game, monkeypatch):  # noqa: F811
    """村に空きがなければ町に残る（人の減った町の住宅地も、村の大きさまでしか入らない）。"""
    _switch(monkeypatch, game, True)
    island, ctx = _place(game, 0, people=9000)
    island.accounts[household(JOBLESS)] = 0
    assert broke_share(island, ctx.defs, ctx.config) == 1
    room = village_size(game.defs) - 1000
    moved, _ = _go(island, ctx, {NEAR: 5000, FAR: 300})
    assert moved == room + 300
    assert island.tile(*TOWN).population == 9000 - moved
    assert _go(island, ctx, {NEAR: 5000, FAR: 0})[0] == 0


def test_hunger_first_then_the_rest(game, monkeypatch):  # noqa: F811
    """飢えて逃れる月は、食べられなかった割合の人が先に村へ移り、残った人の中で貯金の尽きた家が帰る。
    数とログは別に出す。"""
    _switch(monkeypatch, game, True)
    island, ctx = _place(game, 10, people=8000)
    jobless = island.economy.households[JOBLESS]
    jobless[FED] = 800
    jobless[HUNGER] = game.config.get("population.hunger")["flee"]
    free = {NEAR: 1400, FAR: 1400}
    fled = Population._flee_famine(island, ctx, random.Random(1), free)
    left = tile_jobless(game.defs, island, island.tile(*TOWN)) * jobless_family(game.defs, island)
    went, _ = _go(island, ctx, free)
    assert went == pytest.approx(left * (1 - math.exp(-1 / 10)), abs=1)
    assert island.stats["population.fled_to_villages"] == fled > 0
    assert island.stats["population.went_home"] == went > 0
    assert [e.kind for e in island.log[-2:]] == ["famine_flight_jobless", "jobless_went_home"]


def test_newcomers_to_a_town_with_jobs_stay(game, monkeypatch):  # noqa: F811
    """仕事の空いた町へこのターンに移った人は、雇われるのが次の月なので、村へ送り返さない。"""
    _switch(monkeypatch, game, True)
    island, ctx = _place(game, 0)
    island.accounts[household(JOBLESS)] = 0
    town, village = island.tile(*TOWN), island.tile(*NEAR)
    town.ext["employed"] = fac.labor_force(game.defs, island, town)  # 町の人はみな勤めている
    village.ext[FLED] = 600
    ctx.turn = 2
    monkeypatch.setattr(population, "vacancies_of", lambda *a: [(TOWN, 3, 5000, 1)])
    homes = {(f.x, f.y): f for f in island.facilities if f.kind == "housing"}
    people = sum(t.population for t in island.tiles)
    Population()._migrate(island, ctx, random.Random(1), homes)
    back = island.stats["population.returned_to_towns"]
    assert back == pytest.approx(600 * game.config.get("population.hunger")["return_share"], abs=1)
    assert town.population > 4000 + back  # 遠い村からも、仕事を探しに移ってくる
    assert tile_jobless(game.defs, island, town) > 0  # 来たばかりの人は、まだ雇われていない
    assert "population.went_home" not in island.stats
    assert village.ext[FLED] == 600 - back
    assert sum(t.population for t in island.tiles) == people
