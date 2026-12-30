"""計画経済の国営の商社が、輸出する物を買う自国のお金を切らさない（タブ 9 FX-127、台帳 W-459）。

輸出の代金は外貨で入り、仕入れ・賃金・税は自国のお金で払う。前は、次の月の支払いの見込みを買えた額の
平均で出し、公定価格で買う注文にも払える上限まで取り置いていたので、いちどお金が足りなくなると、外貨を
何か月分も持ったまま、輸出の荷を買えない月が続いた。
"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core import ledger
from hakoniwa_core.economy import arrears, entity_of, export_plan, facility_entity, receivership
from hakoniwa_core.economy import plan as planning
from hakoniwa_core.economy.start import next_payments
from hakoniwa_core.modules import trade as trade_stage
from hakoniwa_core.modules.market import Market
from hakoniwa_core.trade import blocs, traders, traders_of
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.trade import money as fxmoney
from hakoniwa_core.units import QUANTITY_SCALE, money_of
from tests.core.test_export_plan import (  # noqa: F401  （部品を使い回す）
    base,
    game,
    planned_islands,
)
from tests.core.test_trade import _context, run

GOOD = "steel"


def _switch(game, monkeypatch, on: bool) -> None:  # noqa: F811
    monkeypatch.setitem(game.config.raw["trade"], "planned_export_cash", on)


@pytest.fixture
def scene(game, base):  # noqa: F811
    """計画経済の島と、その国営の商社（独立採算）。手元のお金は 0。"""
    world = copy.deepcopy(base)
    island = planned_islands(world)[0]
    [f, *_] = traders_of(island, game.config)
    entity = facility_entity(f.id)
    assert traders.fx_entity(game.config, f) == entity  # 国庫直轄ではない
    ledger.pay(island, entity, ledger.CB, ledger.money(island, entity), "test")
    return world, island, f, entity


def _wants(monkeypatch, f, qty: int) -> None:
    """商社 f が島の市場で GOOD を qty だけ買いたい（払える上限は公定価格よりずっと上）。"""
    order = traders.HomeOrder(f, GOOD, "buy", qty, 10**9)
    monkeypatch.setattr(traders, "home_orders", lambda *_: [order])


def test_the_estimate_counts_what_the_trader_wants_to_buy(game, scene, monkeypatch):  # noqa: F811
    """次の支払いの見込みに、買えた額の平均でなく、買いたい量の代金（公定価格）を入れる。"""
    _, island, f, _ = scene
    want = 700 * QUANTITY_SCALE
    _wants(monkeypatch, f, want)
    _switch(game, monkeypatch, False)
    before = next_payments(island, game.defs, game.config, f)
    _switch(game, monkeypatch, True)
    traders.note_buying(island, game.defs, game.config, 31)
    cost = money_of(island.economy.prices[GOOD], want)
    assert traders.state_of(f)[traders.BUYING] == cost > before
    wages = f.economy.get("wanted", 0) * f.economy.get("wage", 0)
    assert next_payments(island, game.defs, game.config, f) >= cost + wages
    _switch(game, monkeypatch, False)  # 切に戻せば、書き残した額は読まない
    assert next_payments(island, game.defs, game.config, f) == before


@pytest.mark.parametrize("on", [False, True])
def test_orders_at_the_official_price_set_aside_only_that_price(
    game,  # noqa: F811
    scene,
    monkeypatch,
    on,
):
    """公定価格でしか約定しないので、代金ちょうどのお金があれば、入なら全部を注文する。切なら払える
    上限まで取り置くので、注文がお金の足りない分だけ削られる。"""
    world, island, f, entity = scene
    _switch(game, monkeypatch, on)
    qty = 20 * QUANTITY_SCALE
    _wants(monkeypatch, f, qty)
    price = planning.official(island)[GOOD]
    ledger.pay(island, ledger.CB, entity, money_of(price, qty), "test")
    books: dict = {}
    Market()._trade_orders(island, _context(game, world), books, {}, 0)
    [ordered] = [o.quantity for o, p in books[GOOD].buys if p.facility is f]
    assert (ordered == qty) if on else (ordered < qty // 2)


def _surplus(game, world, island, entity):  # noqa: F811
    """蓄えの目標を超えた外貨のある商社にして、通貨と超えた量を返す。"""
    [bloc] = blocs.member_of(world, island.id)
    currency = bloc["currency"]
    if currency == island.id:
        pytest.skip("自国の通貨の圏")
    export_plan.withdraw_deposits(world, island)
    export_plan.state_of(island).pop(export_plan.DEPOSIT, None)
    export_plan.state_of(island).pop(export_plan.LOAN, None)
    held = fxmoney.holding(island, entity, currency)
    if held <= 0:
        pytest.skip("外貨の持ち高がない")
    export_plan.state_of(island)["reserve"] = {str(currency): held // 4}
    return currency, held, held - held // 4


def test_surplus_foreign_money_is_sold_only_for_what_is_short(game, scene):  # noqa: F811
    """足りない自国のお金の分だけ、蓄えの目標を超えた外貨を中央銀行に今のレートで売り、残りは今まで
    どおり預ける。目標の分には手を付けない。"""
    world, island, _, entity = scene
    currency, held, over = _surplus(game, world, island, entity)
    short = fxrates.to_own(island, currency, over // 2)
    cb = fxmoney.holding(island, ledger.CB, currency)
    dealt = island.stats.get(f"fx.dealt.{currency}", 0)
    need = {entity: short}
    export_plan.deposit_surplus(world, island, game.config, None, need)
    got = ledger.money(island, entity)
    assert 0 <= short - got <= short // 1000 + 1  # 端数だけ足りない
    assert need[entity] == short - got and island.stats[export_plan.SOLD_FOR_CASH] == got
    sold = island.stats[f"fx.dealt.{currency}"] - dealt
    assert sold == pytest.approx(over // 2, abs=1)
    assert fxmoney.holding(island, entity, currency) == held - over  # 目標の分は残る
    assert fxmoney.holding(island, ledger.CB, currency) == cb + over
    assert export_plan.deposited(island) == {str(currency): over - sold}  # 請求は預けた分だけ
    assert trade_stage.check(world) == []


def test_a_month_of_imports_is_not_sold(game, scene):  # noqa: F811
    """売った外貨は中央銀行の物になり、商社の輸入には戻らないので、直近に輸入に払った額の平均（1 か
    月分）は、足りない自国のお金が残っていても売らずに預ける。"""
    world, island, f, entity = scene
    currency, held, over = _surplus(game, world, island, entity)
    paid = over // 3
    traders.state_of(f)["abroad"] = {str(currency): [paid, paid]}
    assert export_plan.import_payments(island, game.config, entity, currency) == paid
    export_plan.deposit_surplus(world, island, game.config, None, {entity: 10**12})
    sold = island.stats[f"fx.dealt.{currency}"]
    assert sold == over - paid
    assert ledger.money(island, entity) == island.stats[export_plan.SOLD_FOR_CASH]
    assert fxmoney.holding(island, entity, currency) == held - over
    assert export_plan.deposited(island) == {str(currency): paid}  # 次の月に戻って輸入に使える
    assert trade_stage.check(world) == []


def test_nothing_is_sold_when_the_money_is_enough_or_the_surplus_is_gone(game, scene):  # noqa: F811
    world, island, _, entity = scene
    currency, held, over = _surplus(game, world, island, entity)
    export_plan.deposit_surplus(world, island, game.config, None, {})  # 足りている
    assert ledger.money(island, entity) == 0
    assert export_plan.deposited(island) == {str(currency): over}
    export_plan.withdraw_deposits(world, island)
    export_plan.state_of(island)["reserve"] = {str(currency): held}  # 目標まで届いていない
    export_plan.deposit_surplus(world, island, game.config, None, {entity: 10**12})
    assert ledger.money(island, entity) == 0
    assert fxmoney.holding(island, entity, currency) == held


def test_the_need_covers_arrears_and_this_months_tax(game, scene, monkeypatch):  # noqa: F811
    """要る自国のお金には、未払いの賃金と税、この月の決算で払う法人税も入れる。民営の商社・国庫直轄の
    商社・計画経済でない島では使わない。"""
    world, island, f, entity = scene
    ctx = _context(game, world)
    _switch(game, monkeypatch, True)
    monkeypatch.setattr(receivership, "tax_ahead", lambda *_: 4000)
    monkeypatch.setattr(
        arrears, "total", lambda _, e, kind=arrears.WAGE_ARREARS: 300 if e == entity else 0
    )
    base_need = next_payments(island, game.defs, game.config, f)
    assert export_plan.cash_need(island, ctx, f) == base_need + 300 + 300 + 4000
    assert export_plan.cash_short(island, ctx) == {entity: base_need + 4600}
    ledger.pay(island, ledger.CB, entity, base_need + 4600, "test")
    assert export_plan.cash_short(island, ctx) == {}
    f.accounting = "treasury"
    assert entity_of(game.config, f) != entity and export_plan.cash_short(island, ctx) == {}
    market = next(i for i in world.islands.values() if i.regime["economy"] == "market")
    assert not traders.keeps_export_cash(market, game.config)


@pytest.mark.parametrize("on", [False, True])
def test_the_world_runs_and_the_books_balance(game, base, monkeypatch, on):  # noqa: F811
    """切なら何も書き残さず、入なら書き残して動く。どちらも帳簿は合う。"""
    _switch(game, monkeypatch, on)
    world = copy.deepcopy(base)
    run(game, world, 4)
    marks = [
        traders.BUYING in traders.state_of(f)
        for island in planned_islands(world)
        for f in traders_of(island, game.config)
    ]
    assert marks and all(mark is on for mark in marks)
    if not on:
        assert all(export_plan.SOLD_FOR_CASH not in i.stats for i in world.islands.values())
    assert trade_stage.check(world) == []
