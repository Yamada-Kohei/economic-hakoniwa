"""層の食料の取り分の余りを次の層へ回す（W-279。household.food_share_pool）。

市場では家計の層ごとに、売りに出ている食料の取り分（人数の割合）に上限がある。一番貧しい層が食費の
限りで取り分を買いきれないと、その分は安くても売れ残っていた（ほかの層は自分の取り分までしか
頼まない）。入にすると、1 人あたりの使う額の低い層から順に献立を組み、頼まなかった取り分を次の層に
足す。"""

from __future__ import annotations

import copy

from hakoniwa_core import ledger
from hakoniwa_core.economy import household, retail
from hakoniwa_core.modules.market import HOUSEHOLD, Market
from tests.core.test_finance import context, island_of
from tests.core.test_finance import game as game  # noqa: F401
from tests.core.test_finance import warmed as warmed  # noqa: F401


def _fish_orders(game, world) -> tuple[dict[str, int], str]:
    """魚だけが少し売りに出ているときの、層ごとの魚の買いの量と、お金をなくした層。"""
    island = island_of(world, "market")
    layers = sorted(island.economy.households)
    # 1 人あたりのお金のいちばん少ない層のお金をなくす（食費の限りで取り分を買いきれない）
    poorest = min(
        layers,
        key=lambda n: (
            ledger.money(island, household(n)) / max(1, island.economy.households[n]["persons"]),
            n,
        ),
    )
    money = ledger.money(island, household(poorest))
    if money > 0:
        ledger.pay(island, household(poorest), ledger.GOV, money, "subsidy")
    ctx = context(game, world, "market")
    island.scratch.clear()
    island.scratch["freight_household"] = 0
    retail.prepare(island, game.config)
    books: dict = {}
    Market()._household_orders(
        island, ctx, books, 0, {"fish": 3_000, "grain": 10**8, "food": 10**8}
    )
    out: dict[str, int] = {}
    for order, party in books["fish"].buys if "fish" in books else ():
        if party.kind == HOUSEHOLD:
            out[party.layer] = out.get(party.layer, 0) + order.quantity
    return out, poorest


def test_unclaimed_share_goes_to_the_next_layer(game, warmed, monkeypatch):  # noqa: F811
    off, poorest = _fish_orders(game, copy.deepcopy(warmed))
    monkeypatch.setitem(game.config.get("household"), "food_share_pool", True)
    on, same = _fish_orders(game, copy.deepcopy(warmed))
    assert same == poorest
    assert len(off) >= 1
    # 入では、ほかの層が貧しい層の頼まなかった取り分も頼めるので、合計は減らず、どこかの層が増える
    assert sum(on.values()) >= sum(off.values())
    assert any(on.get(n, 0) > off.get(n, 0) for n in on if n != poorest)


def test_off_keeps_the_old_order(game, warmed):  # noqa: F811
    assert game.config.get("household").get("food_share_pool", False) is False
    first, _ = _fish_orders(game, copy.deepcopy(warmed))
    second, _ = _fish_orders(game, copy.deepcopy(warmed))
    assert first == second
