"""工事の価格による待機と、着工時の資材見積り。"""

from types import SimpleNamespace

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger, stock
from hakoniwa_core.economy import Payer
from hakoniwa_core.economy.prices import material_limit, site_material_cost
from hakoniwa_core.game import load_game
from hakoniwa_core.market.auction import Order
from hakoniwa_core.modules.construction import build, start_expansion
from hakoniwa_core.modules.market import MERCHANT, SITE, Book, Market, Party
from hakoniwa_core.state.serialize import island_from_dict, island_to_dict
from hakoniwa_core.units import to_basis
from tests.core.test_rules import add, make_island, with_economy


@pytest.fixture(scope="module")
def game():
    return load_game()


def test_merchant_price_wait_counts_down_and_clears(game):
    island = with_economy(game, make_island(game))
    island.regime["economy"] = "mixed"
    f = add(island, "farm", 6, 6, built=False)
    ctx = SimpleNamespace(defs=game.defs, config=game.config)
    width = to_basis(game.config.get("market.band"))
    limit = material_limit(island, game.config, "wood", width)
    ask = limit * 2
    payer = Payer(ledger.GOV)
    book = Book(
        buys=[(Order(5000, limit, 1), Party(SITE, "site", payer, facility=f))],
        sells=[(Order(5000, ask, 1), Party(MERCHANT, "merchant", payer))],
    )
    turns = game.config.get("household.reprice_turns")
    for elapsed in range(1, turns + 1):
        Market._adapt_materials(island, ctx, {"wood": book})
        assert f.ext["material_price_wait"] == {"wood": turns - elapsed}
        assert f.ext["waiting"] == ["wood"]
    assert material_limit(island, game.config, "wood", width) == ask
    stock.add(f.stock, "wood", 5000, 0, game.defs.goods)
    Market._adapt_materials(island, ctx, {"wood": book})
    assert "material_price_wait" not in f.ext


def test_start_estimate_survives_price_and_progress_changes(game):
    island = with_economy(game, make_island(game))
    ctx = SimpleNamespace(defs=game.defs, config=game.config, turn=1)
    build(island, {"facility": "food_factory", "x": 6, "y": 6}, ctx)
    f = island.facilities[-1]
    estimate = f.ext["material_estimate"]
    assert estimate == site_material_cost(island, game.defs, game.config, f)
    f.progress = fac.FULL
    island.economy.ext["site_usual"] = {"building_materials": {"ref": estimate * 2}}
    assert site_material_cost(island, game.defs, game.config, f, remaining=True) > estimate
    assert f.ext["material_estimate"] == estimate
    saved = island_from_dict(island_to_dict(island))
    assert saved.facility(f.id).ext["material_estimate"] == estimate
    expansion = start_expansion(island, ctx, f)
    assert expansion.ext["material_estimate"] == site_material_cost(
        island, game.defs, game.config, expansion
    )


def _stalled_market(game, island, f, private, *, private_bought: int):
    """役所の工事（積算の値段）と民営の工事（上げた指値）が建材を買い、安い輸入がほかに売り切れた市場。"""
    width = to_basis(game.config.get("market.band"))
    limit = material_limit(island, game.config, "building_materials", width)
    price = limit * 101 // 100  # 相場は役所の指値のわずかに上
    cheap = limit * 95 // 100  # 商社の安い輸入（約定価格で売り切れる）
    gov = Party(SITE, "site", Payer(ledger.GOV), facility=f, estimate=True)
    raised = Party(SITE, "private", Payer(ledger.GOV), facility=private)
    book = Book(
        buys=[(Order(5000, limit, 1), gov), (Order(500, price, 1), raised)],
        sells=[(Order(500, cheap, 1), Party(MERCHANT, "trader", Payer(ledger.GOV)))],
    )
    result = SimpleNamespace(
        price=price, volume=private_bought, sold=[private_bought], bought=[0, private_bought]
    )
    return book, result, limit, price


def test_reprice_ignores_raised_private_bids_and_sold_out_cheap_asks(game):
    """役所の工事が積算の値段で何も買えないターンが続いたら、民営の工事が上げた指値で買えて
    いても、安い売りがほかに売り切れていても、約定価格で積算し直す（公開の世界の島 2 の建材
    T217〜T224）。"""
    island = with_economy(game, make_island(game))
    island.regime["economy"] = "mixed"
    f = add(island, "farm", 6, 6, built=False)
    private = add(island, "farm", 7, 7, built=False)
    ctx = SimpleNamespace(defs=game.defs, config=game.config)
    width = to_basis(game.config.get("market.band"))
    turns = game.config.get("household.reprice_turns")
    book, result, limit, price = _stalled_market(game, island, f, private, private_bought=500)
    for _ in range(turns):
        # 民営の工事が上げた指値で買えた分は、積算の値段で買えた量（SITE_BOUGHT）に入らない
        island.scratch.clear()
        Market._give_to_buyer(
            island, "building_materials", book.buys[1][1], [(0, 500)], 0, 0, 0, {}, ctx
        )
        assert "site_bought" not in island.scratch
        Market._adapt_materials(
            island, ctx, {"building_materials": book}, {"building_materials": result}
        )
    assert material_limit(island, game.config, "building_materials", width) == price > limit


def test_reprice_old_rule_without_switch(game, monkeypatch):
    """切り替えが切なら前のとおり（民営の買えた分で数え直し、安い指値で積算し直さない）。"""
    monkeypatch.setitem(game.config.raw["market"], "material_reprice_by_estimate", False)
    config = game.config
    island = with_economy(game, make_island(game))
    island.regime["economy"] = "mixed"
    f = add(island, "farm", 6, 6, built=False)
    private = add(island, "farm", 7, 7, built=False)
    ctx = SimpleNamespace(defs=game.defs, config=config)
    width = to_basis(config.get("market.band"))
    book, result, limit, _ = _stalled_market(game, island, f, private, private_bought=500)
    for _ in range(config.get("household.reprice_turns")):
        island.scratch.clear()
        Market._give_to_buyer(
            island, "building_materials", book.buys[1][1], [(0, 500)], 0, 0, 0, {}, ctx
        )
        Market._adapt_materials(
            island, ctx, {"building_materials": book}, {"building_materials": result}
        )
    assert material_limit(island, config, "building_materials", width) == limit
