"""傷みやすい荷が船の上で使う持ち越せる期間（trade.transit_aging。冷蔵・冷凍の船）。

前は片道 2 ターンの島から肉（持ち越し 3 ターン）を買うと、往復 4 ターンの間に古くなり、着いた次の
市場の段の終わりに残りを全部捨てていた（公開世界の倭国）。
"""

from __future__ import annotations

import copy
from types import SimpleNamespace

import pytest

from hakoniwa_core import stock
from hakoniwa_core.modules.trade import _Round, check
from hakoniwa_core.trade import contracts
from hakoniwa_core.units import QUANTITY_SCALE
from tests.core.test_trade import game as game  # noqa: F401
from tests.core.test_trade import run
from tests.core.test_trade import traded as traded  # noqa: F401

Q = QUANTITY_SCALE


def _stage(game, turn):
    return SimpleNamespace(defs=game.defs, config=game.config, turn=turn)


def _shipment(good, batches, loaded):
    return {"good": good, "batches": batches, "loaded": loaded}


@pytest.mark.parametrize(
    ("aging", "made"),
    [(1, [[10, 500], [11, 300]]), (0, [[14, 800]]), (0.5, [[12, 500], [13, 300]])],
)
def test_voyage_uses_only_the_aging_share_of_shelf_life(game, monkeypatch, aging, made):
    monkeypatch.setitem(game.config.raw["trade"], "transit_aging", aging)
    s = _shipment("meat", [[10, 500], [11, 300]], loaded=10)
    # 積んだのはターン 10、着いたのはターン 14（片道 2 ターンを往復）。作られたターンは着いた
    # ターンより後にはしない
    assert _Round._cold_chain(_stage(game, 14), s) == made


def test_goods_that_keep_are_not_touched(game, monkeypatch):
    monkeypatch.setitem(game.config.raw["trade"], "transit_aging", 0)
    held: dict = {}
    stock.add(held, "coal", 100, 3, game.defs.goods)
    batches = held["coal"]
    s = _shipment("coal", batches, loaded=3)
    assert _Round._cold_chain(_stage(game, 9), s) is batches


@pytest.mark.parametrize("aging", [1, 0])
def test_imported_meat_spoils_less_on_a_cold_ship(game, traded, monkeypatch, aging):
    monkeypatch.setitem(game.config.raw["trade"], "transit_aging", aging)
    world = copy.deepcopy(traded[0])
    seller, buyer = world.islands[4], world.islands[1]
    payload = {
        "partner": buyer.id,
        "side": "sell",
        "good": "meat",
        "quantity": 100,
        "price": seller.economy.prices["meat"],
        "turns": 6,
    }
    assert contracts.propose(world, seller, payload, world.turn) is None
    c = contracts.contracts(world)[-1]
    assert contracts.accept(world, buyer, c, world.turn) is None
    made = world.turn
    stock.add(seller.warehouse, "meat", 100 * Q, made, game.defs.goods)
    run(game, world, 1)
    loaded = c["delivered"]
    assert loaded > 0
    ships = [
        s for s in contracts_shipments(world) if s["kind"] == "contract" and s["ref"] == c["id"]
    ]
    assert ships
    arrive = max(s["arrive"] for s in ships)
    voyage = arrive - min(s["loaded"] for s in ships)
    assert voyage >= 2
    while world.turn < arrive:
        run(game, world, 1)
    youngest = max((made for made, _ in buyer.warehouse.get("meat", [])), default=None)
    assert youngest is not None
    # 船の上では傷まない（航海のターンだけ若い）。1 なら倉庫と同じに傷む
    assert youngest == (made + voyage if aging == 0 else made)
    assert check(world) == []


def contracts_shipments(world):
    from hakoniwa_core.trade import world_state

    return world_state(world)["shipments"]
