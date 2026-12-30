"""板寄せで次のターンの燃料に足りなかった発電所は、売れ残りを言い値で買う（FM-103。
`power.fuel_pays_ask`）。"""

from __future__ import annotations

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger, stock
from hakoniwa_core.economy import SEIZED, Payer, facility_entity, funds, payer_of, power_fuel
from hakoniwa_core.economy.freight import Routes
from hakoniwa_core.economy.prices import input_limit
from hakoniwa_core.market import auction
from hakoniwa_core.modules.market import (
    CLEARING,
    FACILITY,
    MERCHANT,
    Book,
    Market,
    Party,
    gross_cost,
)
from hakoniwa_core.state import (
    ACCOUNTING_SELF,
    ACCOUNTING_TREASURY,
    OWNER_PRIVATE,
    OWNER_STATE,
)
from hakoniwa_core.units import from_milli, money_of
from tests.core.test_recession_round1 import context
from tests.core.test_rules import add, make_island, with_economy
from tests.core.test_rules import game as game  # noqa: F401

PRICE = 100
CB = Payer(ledger.CB)


def _plant(game, treasury=False, fuel=0.0):
    """石炭の火力 1 つの島。fuel は手元の石炭（全力の 1 ターン分に対する割合）。"""
    island = make_island(game)
    island.regime["economy"] = "market"
    plant = add(
        island,
        "thermal_power_plant",
        6,
        5,
        owner=OWNER_STATE if treasury else OWNER_PRIVATE,
        accounting=ACCOUNTING_TREASURY if treasury else ACCOUNTING_SELF,
    )
    use = fac.recipe_of(game.defs, plant)["inputs"]["coal"]
    if fuel:
        stock.add(plant.stock, "coal", int(use * fuel), 0, game.defs.goods)
    with_economy(game, island)
    island.facilities = [plant]
    plant.workers = 550
    plant.operating_rate = fac.FULL
    plant.economy.update(target=fac.FULL, wanted=550, engineers=50, wage=0)
    island.economy.prices.update(coal=PRICE, electricity=200)
    ledger.create(island, ledger.GOV, ledger.TREASURY, ledger.CB, 10**12, "test")
    ledger.pay(island, ledger.GOV, facility_entity(plant.id), 10**9, "test")
    return island, plant, use


def _late(game, island, asks, official=None, buys=()):
    """asks（値札, 量）が 1 つも売れなかった板寄せの後の、2 巡目。buys は板寄せの買い。"""
    sells = [(auction.Order(qty, ask), Party(MERCHANT, MERCHANT, CB)) for ask, qty in asks]
    book = Book(buys=list(buys), sells=sells)
    results = {"coal": auction.clear([o for o, _ in book.buys], [o for o, _ in sells], PRICE)}
    ctx, market = context(game), Market()
    island.scratch[CLEARING] = ((ledger.GOV, None), Routes(island, game.defs))
    books = {"coal": book}
    market._fuel_reserves_after_clearing(island, ctx, books, results, {}, official or {}, {})
    market._keep_reserves(island, ctx, books, results)
    return results["coal"]


@pytest.fixture
def on(game, monkeypatch):
    monkeypatch.setitem(game.config.get("power"), "fuel_pays_ask", True)


def test_off_leaves_the_dear_coal_unsold(game, monkeypatch):
    monkeypatch.setitem(game.config.get("power"), "fuel_pays_ask", False)
    island, plant, use = _plant(game)
    _late(game, island, [(160, 10 * use)])
    assert stock.total(plant.stock, "coal") == 0


@pytest.mark.parametrize("treasury", [False, True])
def test_short_plant_buys_next_turns_fuel_at_the_ask(game, on, treasury):
    island, plant, use = _plant(game, treasury)
    payer = payer_of(game.defs, game.config, plant)
    assert input_limit(game.defs, game.config, plant, "coal", island.economy.prices, 0, 0) > 160
    before = funds.available(island, payer)
    result = _late(game, island, [(160, 10 * use)])
    assert stock.total(plant.stock, "coal") == use
    assert before - funds.available(island, payer) == gross_cost(160, use, 0, 0)
    assert result.price == PRICE  # 約定の値段の記録は動かさない（払うのは言い値）
    assert island.trades[-1].amount == money_of(160, use)
    assert island.stats["power.fuel_late.coal"] == from_milli(use)


def test_short_reason_is_kept_so_the_next_bid_still_rises(game, on):
    island, plant, use = _plant(game)
    plant.economy["short"] = {"coal": "price"}
    _late(game, island, [(160, 10 * use)])
    assert plant.economy["short"] == {"coal": "price"}


def test_never_pays_more_than_it_can_earn(game, on):
    island, plant, use = _plant(game)
    most = input_limit(game.defs, game.config, plant, "coal", island.economy.prices, 0, 0)
    _late(game, island, [(most + 1, 10 * use)])
    assert stock.total(plant.stock, "coal") == 0


def test_buys_the_cheap_offers_first(game, on):
    island, plant, use = _plant(game)
    payer = payer_of(game.defs, game.config, plant)
    before = funds.available(island, payer)
    half = use // 2
    _late(game, island, [(160, 10 * use), (130, half)])
    assert stock.total(plant.stock, "coal") == use
    paid = gross_cost(130, half, 0, 0) + gross_cost(160, use - half, 0, 0)
    assert before - funds.available(island, payer) == paid


def test_keeps_the_next_wages(game, on):
    island, plant, use = _plant(game)
    payer = payer_of(game.defs, game.config, plant)
    wages = plant.economy["wanted"] * 1000
    plant.economy["wage"] = 1000
    spare = gross_cost(160, use // 4, 0, 0)
    ledger.pay(
        island, payer.entity, ledger.GOV, funds.available(island, payer) - wages - spare, "test"
    )
    island.economy.prices["electricity"] = 10**6  # 賃金を払っても採算は合う
    _late(game, island, [(160, 10 * use)])
    assert 0 < stock.total(plant.stock, "coal") <= use // 4
    assert funds.available(island, payer) >= wages


def test_keeps_the_wages_of_engineers_and_held_staff_too(game, on):
    """残す賃金は、技術者の席の上乗せと、解雇の決まりで抱えている人（LB-43）の分も含む。"""
    island, plant, use = _plant(game)
    payer = payer_of(game.defs, game.config, plant)
    plant.economy.update(wage=1000, engineers_wanted=50, engineer_wage=3000, held=100)
    wages = (plant.economy["wanted"] + 100) * 1000 + 50 * 2000
    spare = gross_cost(160, use // 4, 0, 0)
    ledger.pay(
        island, payer.entity, ledger.GOV, funds.available(island, payer) - wages - spare, "test"
    )
    island.economy.prices["electricity"] = 10**6  # 賃金を払っても採算は合う
    _late(game, island, [(160, 10 * use)])
    assert 0 < stock.total(plant.stock, "coal") <= use // 4
    assert funds.available(island, payer) >= wages


@pytest.mark.parametrize("run", [False, True])
def test_seized_plant_buys_only_while_the_receiver_runs_it(game, on, run):
    """管財人が動かしている発電所（FM-59）は買う。差し押さえで止まっている発電所は買わない。"""
    island, plant, use = _plant(game)
    plant.economy[SEIZED] = {"run": run}
    _late(game, island, [(160, 10 * use)])
    assert stock.total(plant.stock, "coal") == (use if run else 0)


def test_plant_with_enough_fuel_does_not_buy_at_the_ask(game, on):
    island, plant, use = _plant(game, fuel=1.0)
    _late(game, island, [(160, 10 * use)])
    assert stock.total(plant.stock, "coal") == use


def test_closing_plant_does_not_buy(game, on):
    island, plant, use = _plant(game)
    plant.economy["closing"] = {"turns": 1}
    _late(game, island, [(160, 10 * use)])
    assert stock.total(plant.stock, "coal") == 0


def test_paused_plant_does_not_buy(game, on):
    """国が休止にした国営の発電所（FM-102）は、次のターンに動かないので買わない。"""
    island, plant, use = _plant(game, treasury=True)
    plant.ext[fac.PAUSED] = {"turn": 0, "crew": fac.pause_share(game.config)}
    _late(game, island, [(160, 10 * use)])
    assert stock.total(plant.stock, "coal") == 0


def test_official_price_good_is_left_alone(game, on):
    """公定価格の財は、決められた値段でしか売り買いしないので、言い値では買わない。"""
    island, plant, use = _plant(game)
    _late(game, island, [(160, 10 * use)], official={"coal": PRICE})
    assert stock.total(plant.stock, "coal") == 0


@pytest.mark.parametrize("cheap", [0, 1])
def test_reserve_record_is_the_same_as_without_the_rule(game, monkeypatch, cheap):
    """商社が輸入の量を決めるのに見る備えの買い（FM-97）は、言い値で買い足しても増えない（買い負けた
    使う分は、もう市場の記録の買いたい量に入っている）。備えを買えなかったわけも替わらない。"""
    seen = {}
    for switch in (False, True):
        monkeypatch.setitem(game.config.get("power"), "fuel_pays_ask", switch)
        island, plant, use = _plant(game)
        payer = payer_of(game.defs, game.config, plant)
        order = auction.Order(use, PRICE)
        buyer = Party(FACILITY, facility_entity(plant.id), payer, facility=plant)
        asks = [(160, 10 * use)] + [(130, use // 2)] * cheap
        _late(game, island, asks, buys=[(order, buyer)])
        assert stock.total(plant.stock, "coal") == (use if switch else 0)
        record = island.scratch[power_fuel.RESERVES]["coal"]
        seen[switch] = (record, plant.economy.get("fuel_restock_short"))
    assert seen[True] == seen[False]
    assert seen[True][0].ordered > 0
