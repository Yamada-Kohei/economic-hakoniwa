"""発電所の燃料の備えの買いを、量を決める側（商社・新しい工場）の見る買いたい量に足し、備えを買う
お金から先の月の燃料の代金を除けない形をやめる（FM-97。power.fuel_reserve_in_demand・
power.fuel_reserve_prepay、台帳 W-254）。

1 か月分以上の燃料を持つ発電所は、使った分の補充も板寄せの後の備えの買い（FM-63）で出す。備えの
買いは市場の記録の買いたい量に数えないので、石炭のない島の商社は「買い手がいない」とみて輸入の
狙う量を下げ、着いた荷を圏へ戻していた。値段・品不足の数え方・画面の数は前のまま。"""

from __future__ import annotations

import copy
from collections.abc import Iterator

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core import stock
from hakoniwa_core.economy import (
    Payer,
    banks,
    facility_entity,
    household,
    payer_of,
    power_fuel,
)
from hakoniwa_core.economy.power_fuel import Reserves
from hakoniwa_core.economy.start import next_payments
from hakoniwa_core.game import Game
from hakoniwa_core.market import auction
from hakoniwa_core.modules.firms import EntryExit
from hakoniwa_core.modules.market import FACILITY, HOUSEHOLD, Book, Market, Party
from hakoniwa_core.state import IslandState, MarketRecord, WorldState
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.trade import traders
from tests.core.test_power_fuel_reserve import _mine_selling, _orders, _plant, _set_cash
from tests.core.test_recession_round1 import context
from tests.core.test_rules import game as game  # noqa: F401
from tests.core.test_trade import run
from tests.core.test_trader_ask import _importer


@pytest.fixture
def switched_on(game: Game, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setitem(game.config.raw["power"], "fuel_reserve_in_demand", True)
    yield


def _sold_first(game: Game, island: IslandState, left: int, use: int) -> tuple[Book, dict]:
    """ふだんの板寄せで、ほかの買い手が use を買い、left が売れ残った後の板。"""
    _, book, results = _mine_selling(game, island, ask=100, quantity=left + use, sold=use)
    buyer = household("general")
    book.buys.append((auction.Order(use, 110), Party(HOUSEHOLD, buyer, Payer(buyer))))
    return book, results


def _cleared(game: Game, left: int) -> tuple[IslandState, int, MarketRecord]:
    """1 か月分を持つ発電所が、売れ残り left から備えを買った後の島・使う量・石炭の記録。"""
    island, _, use = _plant(game)
    book, results = _sold_first(game, island, left, use)
    books: dict[str, Book] = {"coal": book}
    Market()._fuel_reserves_after_clearing(island, context(game), books, results, {}, {}, {})
    Market._record(island, context(game), books, results, {})
    return island, use, next(m for m in island.markets if m.good == "coal")


def test_switched_off_the_reserve_buys_stay_out_of_the_demand(
    game: Game, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert game.config.get("power.fuel_reserve_in_demand") is True  # 既定は入（2026-12-30 から）
    assert game.config.get("power.fuel_reserve_prepay") is True
    monkeypatch.setitem(game.config.raw["power"], "fuel_reserve_in_demand", False)
    island, _, record = _cleared(game, 0)
    assert power_fuel.RESERVES not in island.scratch
    assert power_fuel.wanted(island, record) == record.demand
    assert power_fuel.burned(island, record) == record.demand
    assert power_fuel.reserve_short(island, "coal") == 0


@pytest.mark.usefixtures("switched_on")
def test_the_reserve_buys_are_kept_beside_the_market_record(game: Game) -> None:
    """注文した量と買えなかった量を控える。市場の記録の買いたい量・買えなかった量は替えない。"""
    island, use, record = _cleared(game, 0)
    step = round(use * game.config.get("power.fuel_restock"))
    assert island.scratch[power_fuel.RESERVES] == {"coal": Reserves(use + step, use + step, use)}
    left = record.demand, record.unmet
    assert power_fuel.wanted(island, record) == record.demand + use + step
    assert power_fuel.burned(island, record) == record.demand + use  # 備えを増やす分は入れない
    island, _, record = _cleared(game, use)  # 売れ残りが 1 か月分だけ
    assert island.scratch[power_fuel.RESERVES] == {"coal": Reserves(use + step, step, use)}
    assert power_fuel.reserve_short(island, "coal") == step
    assert (record.demand, record.unmet) == left


@pytest.mark.usefixtures("switched_on")
def test_fuel_missed_in_the_first_round_is_not_counted_twice(game: Game) -> None:
    """使う分の注文を買えなかった発電所は、2 巡目に同じ量をもう一度頼む。使う分は市場の記録に
    もう入っているので、足すのは備えを増やす分だけ。"""
    island, plant, use = _plant(game)
    plant.stock.clear()
    step = round(use * game.config.get("power.fuel_restock"))
    book, results = _sold_first(game, island, 0, use)
    name = facility_entity(plant.id)
    results["coal"].bought.append(0)
    book.buys.append((auction.Order(use, 90), Party(FACILITY, name, Payer(name), facility=plant)))
    books = {"coal": book}
    Market()._fuel_reserves_after_clearing(island, context(game), books, results, {}, {}, {})
    assert [o.quantity for o, party in book.buys if party.fuel_reserve] == [use + step]
    Market._record(island, context(game), books, results, {})
    assert island.scratch[power_fuel.RESERVES] == {"coal": Reserves(step, step, 0)}


@pytest.mark.usefixtures("switched_on")
def test_fuel_from_the_state_warehouse_leaves_the_reserve_order_whole(game: Game) -> None:
    """国庫直轄の発電所が、買えなかった使う分を国の倉庫から受け取った月（MK-38）は、2 巡目の注文は
    備えを増やす分だけなので、そこから買えなかった分を引かない。"""
    island, plant, use = _plant(game, treasury=True)
    plant.stock.clear()
    step = round(use * game.config.get("power.fuel_restock"))
    book, results = _sold_first(game, island, 0, use)
    payer = payer_of(game.defs, game.config, plant)
    results["coal"].bought.append(0)
    party = Party(FACILITY, facility_entity(plant.id), payer, facility=plant)
    book.buys.append((auction.Order(use, 90), party))
    power_fuel.acquire(game.defs, plant, "coal", use, 100, 1)  # 国の倉庫から
    stock.add(plant.stock, "coal", use, 1, game.defs.goods)
    books = {"coal": book}
    Market()._fuel_reserves_after_clearing(island, context(game), books, results, {}, {}, {})
    assert [o.quantity for o, buyer in book.buys if buyer.fuel_reserve] == [step]
    Market._record(island, context(game), books, results, {})
    assert island.scratch[power_fuel.RESERVES] == {"coal": Reserves(step, step, 0)}


@pytest.mark.usefixtures("switched_on")
def test_planned_islands_are_left_as_they_were(game: Game, monkeypatch: pytest.MonkeyPatch) -> None:
    """計画経済の島の備えも数える切り替え（FM-105）が切なら、計画経済の島は前のまま。"""
    monkeypatch.setitem(game.config.raw["power"], "fuel_reserve_in_plan", False)
    island, _, use = _plant(game)
    island.regime["economy"] = "planned"
    book, results = _sold_first(game, island, use * 2, use)
    books = {"coal": book}
    Market()._fuel_reserves_after_clearing(
        island, context(game), books, results, {}, {"coal": 100}, {}
    )
    assert any(party.fuel_reserve for _, party in book.buys)
    Market._record(island, context(game), books, results, {})
    assert power_fuel.RESERVES not in island.scratch


@pytest.mark.parametrize("on", [False, True])
def test_new_mines_see_what_the_plants_burn(
    game: Game, monkeypatch: pytest.MonkeyPatch, on: bool
) -> None:
    """新しい工場の見込みが読む、直近の買いたい量と足りなかった量に、使う分の補充が入る。備えを
    増やす分は一度きりなので入れない。売れた量には、備えに売れた分が市場の記録にもう入っている
    ので、売りに出た量を超えない。"""
    monkeypatch.setitem(game.config.raw["power"], "fuel_reserve_in_demand", on)
    use = _plant(game)[2]
    order = round(use * (1 + game.config.get("power.fuel_restock")))
    extra = use if on else 0
    for left, bought in ((0, 0), (use, use), (use * 5, order)):  # 売れ残りと、備えに買えた量
        island, _, record = _cleared(game, left)
        EntryExit._record_shortages(island, context(game))
        last = {
            key: island.economy.finance[key]["coal"][-1] for key in ("demand", "shortages", "sold")
        }
        assert last == {
            "demand": record.demand + extra,
            "shortages": max(0, record.demand + extra - record.supply),
            "sold": use + bought,
        }
        assert last["sold"] <= record.supply == use + left


# --- 商社 -------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def traded(game: Game) -> WorldState:
    world = generate_world(7, 4, game.config, game.defs)
    run(game, world, 30)
    return world


def _targets(game: Game, traded: WorldState, reserves: tuple[int, int] | None) -> tuple[dict, int]:
    """買いたい人のいない輸入の財を、1 ターン見直した後の財の状態と、見直す前の狙う量。"""
    world = copy.deepcopy(traded)
    island, f, good, item = _importer(game, world)
    # 買い手のいない財の場面なので、値下げ・輸出し直し・直近に売れた量（FX-111）の記録も消す
    reexport = (traders.REEXPORT, traders.REEXPORT_BLOC)
    for key in (traders.OUTLET, *reexport, traders.STEADY, traders.SALES):
        item.pop(key, None)
    before = item["m"]
    assert before > 0
    f.stock.pop(good, None)
    stock.add(f.stock, good, before, world.turn, game.defs.goods)
    price = island.economy.prices[good]
    item.update(held=[before, price * before // 1000], transit=0)
    # 島の市場に出た売りはあるが、ふだんの買い手はいない
    island.markets = [m for m in island.markets if m.good != good]
    island.markets.append(MarketRecord(good, price, 0, 0, before * 2))
    island.scratch[traders.TRUE_SHORT] = {}
    if reserves is not None:
        ordered, short = reserves
        seen = Reserves(before * ordered, before * short, before)
        island.scratch[power_fuel.RESERVES] = {good: seen}
        traders.state_of(f)["turn"] = {"sold": {good: before * (ordered - short)}}
    traders.update_targets(island, game.defs, game.config, {}, {}, world.turn + 1)
    return traders.goods_of(f)[good], before


def test_importers_cut_back_when_nobody_seems_to_want_the_good(
    game: Game, traded: WorldState
) -> None:
    """備えの買いを足さないと、商社は狙う量を下げ、持つ量を 0 にする（前の動き）。"""
    item, before = _targets(game, traded, None)
    assert item["m"] < before
    assert item["hold"] == 0


def test_importers_keep_the_flow_for_the_reserve_buys(game: Game, traded: WorldState) -> None:
    """備えの買いだけが買い手の財も、買われた量に合わせて仕入れを続ける。"""
    item, before = _targets(game, traded, (2, 0))
    assert item["m"] >= before
    assert item["hold"] >= before


def test_unfilled_reserve_buys_are_a_true_shortage(game: Game) -> None:
    """今の値段で買えなかった備えの買いは、商社が見る本当の品不足（FX-65）に足す。"""
    island, _, _ = _plant(game)
    record = MarketRecord("coal", 100, 500, 800, 500)
    assert traders.true_shortage(island, record) == 300
    island.scratch[power_fuel.RESERVES] = {"coal": Reserves(1000, 400, 1000)}
    assert traders.true_shortage(island, record) == 700
    island.scratch[traders.TRUE_SHORT] = {"coal": 50}  # 市場の段の記録があれば、そちらに足す
    assert traders.true_shortage(island, record) == 450
    assert traders.true_shortage(island, None) == 0


def test_the_orders_and_the_price_of_the_auction_are_untouched(game: Game) -> None:
    """足すのは見る側だけ: 板寄せの注文と約定の値段は、入と切で同じ。"""
    seen = []
    for on in (False, True):
        game.config.raw["power"]["fuel_reserve_in_demand"] = on
        try:
            island, _, record = _cleared(game, 5000)
        finally:
            game.config.raw["power"]["fuel_reserve_in_demand"] = False
        seen.append((record.price, record.volume, record.demand, record.supply, record.unmet))
        assert isinstance(record.price, int) and island.economy.prices["coal"] == record.price
    assert seen[0] == seen[1]
    assert auction.clear([], [], 100).volume == 0


# --- 備えを買うお金 ---------------------------------------------------------------------------

CHEAP, DEAR = 10_000, 100_000  # 燃料の代金が、ほかの支払いより少ない値段と、多い値段


def _reserve_money(
    game: Game, monkeypatch: pytest.MonkeyPatch, on: bool, price: int, left: int, now: int = 0
) -> int:
    """残すお金（次の 1 か月の支払いの全部か、燃料のほかの支払いの firms.operating_turns ターン分の
    多いほう。借りの返済も足す）に left を足したお金を持つ発電所が、燃料の備えに使えるお金。now は
    このターンの約定で替わった石炭の値段。"""
    island, plant, _ = _plant(game)
    plant.economy["wanted"] = 50
    island.economy.prices["coal"] = price
    monkeypatch.setitem(game.config.raw["power"], "fuel_reserve_prepay", on)
    entity = facility_entity(plant.id)
    bank = banks.active_banks(island)[0]
    banks.lend(island, bank, entity, 1000, banks.CONSTRUCTION, 10, 0, 0)
    ctx = context(game)
    turns = game.config.get("firms.operating_turns")
    pay = next_payments(island, game.defs, game.config, plant)
    fuel = sum(
        fac.recipe_of(game.defs, plant)["inputs"][good] * island.economy.prices.get(good, 0) // 1000
        for good in power_fuel.fuel_goods(game.defs, plant)
    )
    assert pay - fuel > 50 * plant.economy["wage"] > 0
    assert (fuel > pay // 2) == (price == DEAR)
    keep = max(pay, (pay - fuel) * turns)
    _set_cash(island, entity, keep + banks.debt_service(island, entity, ctx.turn) + left)
    return Market._fuel_money(island, ctx, plant, 0, {"coal": now} if now else None)


@pytest.mark.parametrize("price", [CHEAP, DEAR])
def test_the_fuel_of_the_second_month_can_be_paid_ahead(
    game: Game, monkeypatch: pytest.MonkeyPatch, price: int
) -> None:
    """切のときは、次の支払いの 2 か月分（燃料の代金も入る）を残すので、手元の薄い月は備えを
    買えない。入なら、2 か月目の燃料の代金を備えの買いに使える。次の 1 か月の支払いの全部は残す
    （銀行の段は、手元がこれより少ない施設に運転資金を貸す）。"""
    assert _reserve_money(game, monkeypatch, False, price, 500) == 0
    assert _reserve_money(game, monkeypatch, True, price, 500) == pytest.approx(500, abs=4)
    assert _reserve_money(game, monkeypatch, True, price, 0) <= 4


def test_the_fuel_kept_for_next_month_is_valued_at_the_price_of_this_turn(
    game: Game, monkeypatch: pytest.MonkeyPatch
) -> None:
    """燃料の値段が上がった月は、上がった値段で次の 1 か月の燃料の代金を残す（銀行が運転資金を
    貸すかを見るのは、値段が替わった後）。切のときは前のまま、前のターンの値段の 2 か月分を残す。"""
    use = _plant(game)[2]
    rise = DEAR // 10 * use // 1000
    spare = _reserve_money(game, monkeypatch, True, DEAR, rise + 500, DEAR * 11 // 10)
    assert spare == pytest.approx(500, abs=4)
    assert _reserve_money(game, monkeypatch, True, DEAR, rise + 500, DEAR) == pytest.approx(
        rise + 500, abs=4
    )
    far = _reserve_money(game, monkeypatch, False, DEAR, 10**8, DEAR)
    assert far == _reserve_money(game, monkeypatch, False, DEAR, 10**8, DEAR * 2) > 0


def test_paying_ahead_leaves_the_wages_when_the_plant_expects_to_idle(
    game: Game, monkeypatch: pytest.MonkeyPatch
) -> None:
    """稼働率の目標が低く、次の支払いの見込みが雇っている人の賃金だけのときも、賃金の分は残す。"""
    monkeypatch.setitem(game.config.raw["power"], "fuel_reserve_prepay", True)
    island, plant, _ = _plant(game)
    plant.economy.update(target=1, held=20)
    ctx = context(game)
    staff = plant.economy["wanted"] + plant.economy["held"]
    keep = staff * plant.economy["wage"] * game.config.get("firms.operating_turns")
    _set_cash(island, facility_entity(plant.id), keep + 100)
    assert Market._fuel_money(island, ctx, plant) == 100


def test_the_state_budget_rule_is_unchanged(game: Game, monkeypatch: pytest.MonkeyPatch) -> None:
    """国庫直轄の発電所は、入でも月割りの予算の残りだけを使う。"""
    seen = []
    for on in (False, True):
        monkeypatch.setitem(game.config.raw["power"], "fuel_reserve_prepay", on)
        island, _, _ = _plant(game, treasury=True)
        buys = _orders(game, island, treasury=True)["coal"].buys
        seen.append([order.quantity for order, _ in buys])
    assert seen[0] == seen[1] != []
