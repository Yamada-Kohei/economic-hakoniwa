"""層の食料の取り分の余りを次の層へ回す（W-279 の 2 回目、LB-49。household.food_share_pass）。

市場では家計の層ごとに、売りに出ている食料の取り分（人数の割合）に上限がある。暮らしの楽な層は好みで
安い魚を少ししか頼まず取り分を残すのに、食費の限りで栄養あたりの値段の安い順に買う貧しい層は自分の
取り分までしか頼めず、高い穀物に移って食べきれないまま、安い魚が売れ残っていた。入にすると、1 人
あたりの実質の使う額の高い層から順に献立を組み、頼まなかった取り分を次の層の取り分に足す。"""

from __future__ import annotations

import copy
import dataclasses

from hakoniwa_core.economy import retail
from hakoniwa_core.modules.market import HOUSEHOLD, Market
from hakoniwa_core.modules.population import FOOD_ORDERS
from tests.core.test_finance import context, island_of
from tests.core.test_finance import game as game  # noqa: F401
from tests.core.test_finance import warmed as warmed  # noqa: F401

PLENTY = 10**9  # 魚のほかの食料は、どの層も取り分で頭打ちにならない量
# 失業者の層の 1 人あたりの使う額。食費の限りで、一番安い献立の魚を取り分より多く欲しい（試験は国の
# 大きさの倍 1 の数。tests/conftest.py。層の人数は回した世界しだいなので、1 人あたりで書く）
POOR = 38


def _fish_orders(game, world, fish: int) -> tuple[dict[str, int], dict, float]:
    """魚だけが fish（計算の単位）売りに出ているときの、層ごとの魚の買いの量、失業者の層の食料の
    注文の記録、失業者の層の人数の割合。失業者の層の使う額は 1 人あたり POOR にする。"""
    island = island_of(world, "market")
    households = island.economy.households
    poor = households["jobless"]["persons"] * POOR
    ctx = context(game, world, "market")
    usual = ctx.formulas["consumption"]

    def consumption(island, layer, config, inflation):
        return poor if layer == "jobless" else usual(island, layer, config, inflation)

    ctx = dataclasses.replace(ctx, formulas={**ctx.formulas, "consumption": consumption})
    island.scratch.clear()
    island.scratch["freight_household"] = 0
    retail.prepare(island, game.config)
    books: dict = {}
    offered = {"fish": fish, "grain": PLENTY, "food": PLENTY, "meat": PLENTY}
    Market()._household_orders(island, ctx, books, 0, offered)
    out: dict[str, int] = {}
    for order, party in books["fish"].buys if "fish" in books else ():
        if party.kind == HOUSEHOLD:
            out[party.layer] = out.get(party.layer, 0) + order.quantity
    share = households["jobless"]["persons"] / sum(h["persons"] for h in households.values())
    return out, island.scratch[FOOD_ORDERS]["jobless"], share


def test_on_is_the_default(game):  # noqa: F811
    assert game.config.get("household")["food_share_pass"] is True


def test_the_poorest_layer_buys_the_cheap_fish_others_left(game, warmed, monkeypatch):  # noqa: F811
    # 魚は質を足した栄養あたりの値段が一番安い。ほかの層は好みの献立で魚を少ししか頼まず取り分を
    # 残し、失業者の層は食費の限りで一番安い献立の魚を取り分より多く欲しい
    fish = 20_000
    monkeypatch.setitem(game.config.get("household"), "food_share_pass", False)
    off, fed_off, share = _fish_orders(game, copy.deepcopy(warmed), fish)
    monkeypatch.setitem(game.config.get("household"), "food_share_pass", True)
    on, fed_on, _ = _fish_orders(game, copy.deepcopy(warmed), fish)
    assert off["jobless"] <= int(fish * share)  # 切は人数の割合の取り分で頭打ち
    assert fed_off["ordered"] < fed_off["need"]  # 高い穀物に移って、食費の限りで食べきれない
    assert on["jobless"] > off["jobless"]  # 入はほかの層の残した取り分も買う
    assert fed_on["ordered"] > fed_off["ordered"]  # 同じ食費で安い魚を買い、多く食べられる
    for layer, qty in off.items():  # 先に組む層の注文は変わらない
        if layer != "jobless":
            assert on[layer] == qty
    assert sum(on.values()) <= fish  # 売りに出ている量を超えて頼まない


def test_nothing_moves_when_every_layer_uses_its_share(game, warmed, monkeypatch):  # noqa: F811
    # 魚がほんの少ししか売りに出ていないと、どの層も取り分まで頼み、回す余りがない（品不足のときに
    # 取り分の減る層はない）
    fish = 2_000
    monkeypatch.setitem(game.config.get("household"), "food_share_pass", False)
    off, _, _ = _fish_orders(game, copy.deepcopy(warmed), fish)
    monkeypatch.setitem(game.config.get("household"), "food_share_pass", True)
    on, _, _ = _fish_orders(game, copy.deepcopy(warmed), fish)
    assert on == off
