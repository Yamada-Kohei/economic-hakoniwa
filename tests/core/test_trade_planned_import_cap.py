"""計画経済の商社の輸入価格の上限（W-329）。"""

from __future__ import annotations

import pytest

from hakoniwa_core import autoplan
from hakoniwa_core.economy import entity_of, plan
from hakoniwa_core.game import load_game
from hakoniwa_core.modules import trade as trade_stage
from hakoniwa_core.state import MarketRecord
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.trade import blocs, island_state, setup, traders, traders_of
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.turn.context import StageContext
from hakoniwa_core.units import BASIS, QUANTITY_SCALE

GOOD = "crude_oil"
HOME_PRICE = 100_000  # 決済通貨での加盟国の値段


@pytest.fixture(scope="module")
def game():
    return load_game()


@pytest.fixture
def trade_case(game, monkeypatch):
    world = generate_world(7, 3, game.config, game.defs)
    seller, _, buyer = world.islands.values()
    for island in world.islands.values():
        setup.prepare(island, game.defs, game.config, world.turn)
    buyer.economy.prices[GOOD] = HOME_PRICE
    seller.economy.prices[GOOD] = HOME_PRICE * 2  # 売り手の通貨での値段
    for island in (buyer, seller):  # 圏の値段の平均は、買い手のいた国だけで出す（FX-101）
        price = island.economy.prices[GOOD]
        island.markets = [MarketRecord(GOOD, price, volume=0, demand=QUANTITY_SCALE, supply=0)]
    plan.start(buyer, game.config, world.turn)
    blocs.create(world, buyer, "試験の圏", True, world.turn)
    (bloc,) = blocs.blocs(world)
    assert blocs.join(world, seller, bloc) is None
    fxrates.rates(seller)[str(buyer.id)] = 2 * BASIS
    bloc["supply"][GOOD] = 10 * QUANTITY_SCALE
    bloc["volume"][GOOD] = QUANTITY_SCALE
    monkeypatch.setitem(game.config.raw["trade"], "planned_import_cap", True)
    monkeypatch.setitem(game.config.raw["trade"], "planned_import_margin", 0.5)
    return world, buyer, seller, bloc


def _round_and_view(game, world, island, bloc, price):
    bloc["prices"][GOOD] = price
    ctx = StageContext(
        defs=game.defs,
        config=game.config,
        registry=game.registry,
        formulas=game.engine.formulas,
        turn=world.turn + 1,
        seed=world.seed,
        stage="trade",
        before=world,
    )
    round_ = trade_stage._Round(world, ctx)
    island_state(island)["blocs"] = {
        str(bloc["id"]): round_._view(bloc, island.id, round_.islands[island.id])
    }
    return round_


def _order(round_, buyer, bloc):
    config = round_.config
    (company,) = traders_of(buyer, config)
    item = traders.entry(company, GOOD)
    item.update(dir=traders.IMPORT, bm=bloc["id"], m=QUANTITY_SCALE)
    order = round_._import_order(
        buyer,
        company,
        entity_of(config, company),
        item,
        GOOD,
        bloc,
        traders.capacity(config, company),
        {},
    )
    return order, item


@pytest.mark.parametrize(
    ("enabled", "price", "limit"),
    [
        pytest.param(True, 150_001, None, id="above-cap"),
        pytest.param(True, 145_000, 150_000, id="below-cap"),
        pytest.param(True, 150_000, 150_000, id="at-cap"),
        pytest.param(True, 120_000, 132_000, id="band-binds"),
        pytest.param(False, 150_001, 165_001, id="off"),
    ],
)
def test_planned_order_and_prospect_agree(game, trade_case, monkeypatch, enabled, price, limit):
    world, buyer, _, bloc = trade_case
    monkeypatch.setitem(game.config.raw["trade"], "planned_import_cap", enabled)
    round_ = _round_and_view(game, world, buyer, bloc, price)
    order, item = _order(round_, buyer, bloc)
    prospect = traders.prospects(buyer, game.defs, game.config, only=GOOD)[GOOD]
    available = autoplan._traded(buyer, game.config)
    if limit is None:
        assert order is None
        assert item["why"] == trade_stage.WHY_PRICE
        assert item[traders.IMPORT_TRY] == [round_.turn, 0]
        assert prospect.import_bloc is None
        assert prospect.import_floor == 0
        assert bloc["id"] not in prospect.restock
        assert GOOD not in available
    else:
        assert order is not None
        assert (order.quantity, order.limit) == (QUANTITY_SCALE, limit)
        assert "why" not in item
        assert prospect.import_bloc == bloc["id"]
        assert prospect.import_limit == limit
        assert prospect.import_rate == (limit * BASIS // price if enabled else traders.ANY_RATE)
        assert GOOD in available


def test_reference_is_the_median_of_the_whole_history(game, trade_case):
    world, buyer, _, bloc = trade_case
    # 記録の全部の中央値（中央 2 個の平均）。直近の値上がりにはすぐ付いていかない。
    bloc["history"][GOOD] = [100_000] * 30 + [150_000, 160_000, 170_000] * 10
    assert blocs.planned_import_reference(world, bloc, GOOD) == 125_000
    round_ = _round_and_view(game, world, buyer, bloc, 180_000)
    order, _ = _order(round_, buyer, bloc)
    assert order is not None
    # 125,000 に 5 割（試験の margin）を足した値。上端 198,000 より低い
    assert order.limit == 187_500
    round_ = _round_and_view(game, world, buyer, bloc, 190_000)
    order, item = _order(round_, buyer, bloc)
    assert order is None
    assert item["why"] == trade_stage.WHY_PRICE


def test_no_reference_uses_the_old_limit(game, trade_case):
    world, buyer, seller, bloc = trade_case
    for island in (buyer, seller):
        island.economy.prices.pop(GOOD)
    bloc.pop("history")
    round_ = _round_and_view(game, world, buyer, bloc, 160_000)
    order, _ = _order(round_, buyer, bloc)
    prospect = traders.prospects(buyer, game.defs, game.config, only=GOOD)[GOOD]
    assert order is not None
    assert order.limit == prospect.import_limit == 176_000
    assert prospect.import_rate == traders.ANY_RATE


def test_fixed_price_counts_even_before_the_quote_changes(game, trade_case):
    world, buyer, _, bloc = trade_case
    blocs.set_fixed(world, bloc, GOOD, 150_001)
    round_ = _round_and_view(game, world, buyer, bloc, 145_000)
    order, item = _order(round_, buyer, bloc)
    assert order is None
    assert item["why"] == trade_stage.WHY_PRICE
    assert GOOD not in autoplan._traded(buyer, game.config)


def test_current_order_takes_precedence_over_the_previous_quote(game, trade_case):
    world, buyer, _, bloc = trade_case
    round_ = _round_and_view(game, world, buyer, bloc, 160_000)
    # 前の値段は上限を超えるが、今の固定価格なら注文を出せる。
    blocs.set_fixed(world, bloc, GOOD, 145_000)
    order, item = _order(round_, buyer, bloc)
    assert order is not None and order.limit == 145_000
    assert item[traders.IMPORT_TRY] == [round_.turn, QUANTITY_SCALE]
    buyer.markets = [MarketRecord(GOOD, 100_000, volume=0, demand=QUANTITY_SCALE, supply=0)]

    traders.update_targets(buyer, game.defs, game.config, {}, {}, round_.turn)

    assert "why" not in item


def test_price_reason_is_recorded_without_an_existing_import_order(game, trade_case):
    world, buyer, _, bloc = trade_case
    round_ = _round_and_view(game, world, buyer, bloc, 150_001)
    (company,) = traders_of(buyer, game.config)
    buyer.markets = [MarketRecord(GOOD, 150_001, volume=0, demand=QUANTITY_SCALE, supply=0)]
    assert GOOD not in traders.goods_of(company)
    traders.update_targets(buyer, game.defs, game.config, {}, {}, round_.turn)
    item = traders.goods_of(company)[GOOD]
    assert item["why"] == trade_stage.WHY_PRICE
    assert item["dir"] is None and item["m"] == 0

    buyer.markets = []
    traders.update_targets(buyer, game.defs, game.config, {}, {}, round_.turn + 1)
    assert GOOD not in traders.goods_of(company)


@pytest.mark.parametrize("island_id", [1, 2])
def test_market_and_mixed_islands_keep_the_old_import_terms(
    game, trade_case, monkeypatch, island_id
):
    world, _, _, bloc = trade_case
    island = world.islands[island_id]
    if island.id not in bloc["members"]:
        assert blocs.join(world, island, bloc) is None
    island.economy.prices[GOOD] = 2 * HOME_PRICE
    fxrates.rates(island)[str(bloc["currency"])] = 2 * BASIS
    assert not traders.is_planned(island)
    results = []
    for enabled in (False, True):
        monkeypatch.setitem(game.config.raw["trade"], "planned_import_cap", enabled)
        round_ = _round_and_view(game, world, island, bloc, 160_000)
        terms, why = round_._import_terms(island, GOOD, bloc)
        assert terms is not None
        assert why is None
        results.append((terms, traders.prospects(island, game.defs, game.config, only=GOOD)[GOOD]))
    assert results[0] == results[1]


def test_it_is_on_by_default():
    """12-04 w329-cap-1204 で 6 本とも合格し、既定で入にした。"""
    config = load_game().config
    assert config.raw["trade"]["planned_import_cap"] is True
    assert config.raw["trade"]["planned_import_margin"] == 0.25
