"""村→町の一段を空いた求人に合わせる門（PO-69、housing.urbanize_jobs。既定は切）。

村が町に育つと、村で自給の農業をしていた働き手がみな町の仕事を探す。入なら、村の仕事のない働き手の
ratio の割合に、通勤圏の空いた求人（施設の足りない人数 − 近くの町でもう仕事を探している働き手）が
あるときだけ村→町の一段に進む。空き求人で育つ所（Housing._growable）と住み替え（Housing._relocate）の
両方に効き、町→市などほかの段は見ない。
"""

from __future__ import annotations

import copy
from types import SimpleNamespace

from hakoniwa_core import facilities as fac
from hakoniwa_core import stock
from hakoniwa_core.modules import population as popmod
from hakoniwa_core.modules.population import Housing, UrbanGate, _absorbs, _idle
from tests.core.test_phase3_3 import game as game  # noqa: F401  （試験の部品を使い回す）
from tests.core.test_upgrade_without_subsistence import POS, _at_cap

FAR = (0, 0)


def _gate(island, homes, seats, ratio=0.5, site=POS):
    return UrbanGate([(site, 3, seats, 1)], homes, 3, ratio)


def test_a_village_grows_into_a_town_only_with_open_seats_for_its_farmers(game):  # noqa: F811
    village = game.defs.settlement_levels()[0]
    island, homes, status = _at_cap(game, village, 0.8)
    idle = _idle(game.defs, island, island.tile(*POS))
    assert idle > 0
    share = fac.labor_share(game.defs, island)

    def grow(gate):
        return Housing._growable(
            island, game.defs, homes, [POS], status, 0.8, set(), True, share, gate
        )

    assert grow(None) == POS  # 切なら今のとおり育つ
    assert grow(_gate(island, homes, 0)) is None  # 空いた求人がない
    assert grow(_gate(island, homes, idle // 2 + 1)) == POS  # 半分に席がある
    assert grow(_gate(island, homes, idle, site=FAR)) is None  # 通勤圏の外の求人は数えない


def test_a_village_of_employed_people_is_not_held_back(game):  # noqa: F811
    village = game.defs.settlement_levels()[0]
    island, homes, _ = _at_cap(game, village, 1.0)
    assert _absorbs(game.defs, island, POS, _gate(island, homes, 0))


def test_other_steps_ignore_the_gate(game, monkeypatch):  # noqa: F811
    monkeypatch.setattr(popmod.infra, "water", lambda *args: 10**9)
    town = game.defs.settlement_levels()[1]
    island, homes, status = _at_cap(game, town, 0.0)
    got = Housing._growable(
        island, game.defs, homes, [POS], status, 0.8, set(), True, None, _gate(island, homes, 0)
    )
    assert got == POS


def test_moving_keeps_the_floor_due_until_seats_open(game):  # noqa: F811
    village = game.defs.settlement_levels()[0]
    h = copy.deepcopy(game.config.get("housing"))
    ctx = SimpleNamespace(defs=game.defs, config=game.config, turn=1)

    def relocate(gate):
        island, homes, status = _at_cap(game, village, 0.8)
        held = island.economy.housing.setdefault("stock", {})
        floor = fac.floor_of(game.defs, homes[POS])
        for good, qty in fac.floor_materials(game.defs, floor, floor + 500).items():
            stock.add(held, good, qty, 0, game.defs.goods)
        island.economy.housing["move"] = {}
        g = gate(island, homes) if gate else None
        Housing._relocate(island, ctx, h, homes, status, set(), False, True, g)
        return fac.floor_of(game.defs, homes[POS]) - floor, homes[POS].ext.get(fac.FLOOR_DUE, 0)

    grown, _ = relocate(None)
    assert grown > 0
    grown, due = relocate(lambda island, homes: _gate(island, homes, 0))
    assert grown == 0 and due > 0  # 床は足さず、ためた分は残す


def test_the_world_runs_with_the_gate(game, monkeypatch):  # noqa: F811
    from hakoniwa_core.state.generate import generate_world
    from tests.core.test_finance import run

    spec = {"enabled": True, "ratio": 0.5}
    monkeypatch.setitem(game.config.get("housing"), "urbanize_jobs", spec)
    world = generate_world(1, 3, game.config, game.defs)
    run(game, world, 5)
