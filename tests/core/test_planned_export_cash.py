"""計画経済の国営の商社が、輸出する物を買う自国のお金を切らさない（タブ 9 FX-127、台帳 W-459）。

輸出の代金は外貨で入り、仕入れ・賃金・税は自国のお金で払う。前は、次の月の支払いの見込みを買えた額の
平均で出し、公定価格で買う注文にも払える上限まで取り置いていたので、いちどお金が足りなくなると、外貨を
何か月分も持ったまま、輸出の荷を買えない月が続いた。足りない分は国の銀行から借り、外貨は売らない。
"""

from __future__ import annotations

import copy
from dataclasses import replace

import pytest

from hakoniwa_core import ledger
from hakoniwa_core.economy import (
    arrears,
    banks,
    books,
    export_plan,
    facility_entity,
    freight,
    receivership,
)
from hakoniwa_core.economy import plan as planning
from hakoniwa_core.economy.start import next_payments
from hakoniwa_core.modules import trade as trade_stage
from hakoniwa_core.modules.accounts import Accounts
from hakoniwa_core.modules.banking import Banking
from hakoniwa_core.modules.market import Market
from hakoniwa_core.trade import blocs, traders, traders_of
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.trade import money as fxmoney
from hakoniwa_core.units import BASIS, QUANTITY_SCALE, money_of, part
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


def _wants(monkeypatch, f, qty: int, good: str = GOOD) -> None:
    """商社 f が島の市場で good を qty だけ買いたい（払える上限は公定価格よりずっと上）。"""
    order = traders.HomeOrder(f, good, "buy", qty, 10**9)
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
def test_imports_paid_with_foreign_money_need_no_home_money(game, scene, monkeypatch, on):  # noqa: F811
    """外貨で払う輸入は、持っている外貨だけを使うので、入なら自国のお金の見込みに入れない（切なら、直近の
    平均を入れる）。自国の通貨で払う圏の輸入は、どちらでも入れる。"""
    world, island, f, _ = scene
    _switch(game, monkeypatch, on)
    foreign = next(i for i in world.islands if i != island.id)
    monkeypatch.setattr(fxrates, "rate", lambda *_: BASIS)
    turns = game.config.get("trade.entry_turns")

    def estimate(currency: int) -> int:
        traders.state_of(f)["abroad"] = {str(currency): [9_000_000] * turns}
        return next_payments(island, game.defs, game.config, f)

    traders.state_of(f)["abroad"] = {}
    alone = next_payments(island, game.defs, game.config, f)
    assert estimate(island.id) == alone + 9_000_000
    assert estimate(foreign) == alone + (0 if on else 9_000_000)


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
    ordered = _ordered(game, world, island, f, {})
    assert (ordered == qty) if on else (ordered < qty // 2)


@pytest.mark.parametrize("rate", [0, 1_500])
def test_the_estimate_is_the_money_the_market_sets_aside(game, scene, monkeypatch, rate):  # noqa: F811
    """見込みは、島の中の運賃も入れて市場の段が取り置く額と同じ: 見込んだ額ちょうどのお金で、
    買いたい量の全部を注文でき、1 つ少なければ足りない。"""
    world, island, f, entity = scene
    _switch(game, monkeypatch, True)
    qty = 20 * QUANTITY_SCALE
    _wants(monkeypatch, f, qty)
    rates = {f.id: rate}
    monkeypatch.setattr(freight, "rates_of", lambda *_: rates)
    traders.note_buying(island, game.defs, game.config, 31)
    cost = money_of(planning.official(island)[GOOD], qty)
    noted = traders.state_of(f)[traders.BUYING]
    assert noted == cost + part(cost, rate)
    ledger.pay(island, ledger.CB, entity, noted, "test")
    assert _ordered(game, world, island, f, rates) == qty
    ledger.pay(island, entity, ledger.CB, ledger.money(island, entity) - noted + 1, "test")
    assert 0 < _ordered(game, world, island, f, rates) < qty


def test_the_estimate_uses_the_freight_after_the_goods_are_renewed(game, scene, monkeypatch):  # noqa: F811
    """見込みの運賃は、このターンの市場の段で数えて残してある率でなく、運ぶ財を書き直した後の率で
    見る（次のターンの市場の段が、初めに数える率と同じ）。前は、輸出の計画でこのターンに加わった財を、
    残してある表に無いので、荷を売る側の率で数えていた（ネオン #10381）。"""
    world, island, f, _ = scene
    _switch(game, monkeypatch, True)
    good, qty = "grain", 700 * QUANTITY_SCALE
    _wants(monkeypatch, f, qty, good)
    f.economy["freight_goods"] = []  # 前のターンには運ぶ物が無かった
    freight.forget(island)
    kept = freight.facility_rates(island, game.defs, game.config)[f.id]
    traders.goods_of(f)[good] = {"dir": traders.EXPORT, "x": 0, traders.PLAN_X: qty, "m": 0}
    trade_stage._Round(world, _context(game, world))._site(island)
    traders.note_buying(island, game.defs, game.config, 31)
    cost = money_of(island.economy.prices[good], qty)
    noted = traders.state_of(f)[traders.BUYING]
    freight.forget(island)  # 次のターン
    fresh = freight.facility_rates(island, game.defs, game.config)[f.id]
    assert 0 < freight.on(fresh, good) < freight.on(kept, good)
    assert noted == cost + freight.fee(cost, fresh, good)


def _ordered(game, world, island, f, rates) -> int:  # noqa: F811
    """市場の段で、商社 f が GOOD を注文した量（ほかの注文のお金はまだ取り置いていない）。"""
    island.scratch.pop("committed", None)
    board: dict = {}
    Market()._trade_orders(island, _context(game, world), board, rates, 0)
    return sum(o.quantity for o, p in board[GOOD].buys if p.facility is f)


def _borrowed(game, world, island, f) -> int:  # noqa: F811
    """銀行の運転資金の段で、商社 f が借りた額。"""
    asked: list[int] = []

    class Bank(Banking):
        def _borrow(self, island, ctx, facility, amount, *rest, **kw):
            left = super()._borrow(island, ctx, facility, amount, *rest, **kw)
            if facility is f:
                asked.append(amount - left)
            return left

    lent = {bank: [0, 0] for bank in banks.active_banks(island)}
    Bank()._working_capital(island, _context(game, world), lent)
    return sum(asked)


@pytest.mark.parametrize("on", [False, True])
def test_the_shortage_is_borrowed_from_the_banks(game, scene, monkeypatch, on):  # noqa: F811
    """入なら、買いたい量の代金に、未払いの賃金と税・この月の決算で払う法人税まで足した額に、手元の
    お金で足りない分を、国の銀行から借りる。切なら、買えた額の平均で見込んだ分だけ。"""
    world, island, f, entity = scene
    _switch(game, monkeypatch, on)
    _wants(monkeypatch, f, 700 * QUANTITY_SCALE)
    traders.note_buying(island, game.defs, game.config, world.turn + 1)
    monkeypatch.setattr(receivership, "tax_ahead", lambda _, __, g, *___: 4000 if g is f else 0)
    monkeypatch.setattr(
        arrears, "total", lambda _, e, kind=arrears.WAGE_ARREARS: 300 if e == entity else 0
    )
    need = next_payments(island, game.defs, game.config, f)
    ledger.pay(island, ledger.CB, entity, 1000, "test")
    extra = 300 + 300 + 4000 if on else 0
    assert _borrowed(game, world, island, f) == need + extra - 1000 > 0
    assert ledger.money(island, entity) == need + extra


@pytest.mark.parametrize("gain", [-3_000_000, 0, 3_000_000])
def test_the_tax_estimate_is_the_tax_of_the_month(game, scene, gain):  # noqa: F811
    """荷を買い足した月も売り減らした月も、銀行の段で見込む法人税は、その月の決算で払う税と同じ（荷の
    増減も決算と同じに数える。減価償却だけは入れないので、その分だけ多めに見る）。"""
    world, island, f, entity = scene
    island.journal.clear()
    island.books.clear()
    island.scratch["opening_accounts"] = dict(island.accounts)
    island.scratch[traders.CARGO_OPENING] = {f.id: traders.cargo_book(f) - gain}
    f.economy.pop("losses", None)
    items = books.facility_items(island).get(f.id, {})
    profit = books.operating_margin(items) + gain
    profit += items.get(books.INTEREST, 0) + items.get(books.FX_REALIZED, 0)
    # 荷の増減まで数えたもうけが 1,000,000 になる売上
    books.add(island, f.id, books.SALES, 1_000_000 - profit)
    island.policy.corporate_tax = 2_000
    ctx = _context(game, world)
    assert traders.cargo_gain(island, game.config, f) == gain
    estimate = receivership.tax_ahead(island, ctx, f, gain)
    assert estimate == 200_000
    ledger.pay(island, ledger.CB, entity, 10 * estimate, "test")
    Accounts().run_island(island, replace(ctx, stage="accounts"))
    [book] = [b for b in island.books if b.facility == f.id]
    assert book.items.get(books.INVENTORY, 0) == gain
    worn = part(book.items.get(books.DEPRECIATION, 0), 2_000)
    assert 0 < book.items[books.TAX] <= estimate <= book.items[books.TAX] + worn + 1


def test_no_foreign_money_is_sold(game, scene, monkeypatch):  # noqa: F811
    """自国のお金が足りなくても、外貨は中央銀行に売らずに今までどおり預ける。売った外貨は中央銀行の
    物になり、商社の輸入に戻らないので、貿易が細る（測り w459-cash-1231・w459-flow-1231）。"""
    world, island, _, entity = scene
    [bloc] = blocs.member_of(world, island.id)
    currency = bloc["currency"]
    if currency == island.id:
        pytest.skip("自国の通貨の圏")
    _switch(game, monkeypatch, True)
    export_plan.withdraw_deposits(world, island)
    for key in (export_plan.DEPOSIT, export_plan.LOAN):
        export_plan.state_of(island).pop(key, None)
    held = fxmoney.holding(island, entity, currency)
    if held <= 0:
        pytest.skip("外貨の持ち高がない")
    export_plan.state_of(island)["reserve"] = {str(currency): held // 4}
    assert ledger.money(island, entity) == 0
    export_plan.deposit_surplus(world, island, game.config)
    assert ledger.money(island, entity) == 0
    # 蓄えの目標を超えた分の全部が、商社の請求で残る（次の月に戻って輸入に使える）
    assert export_plan.deposited(island) == {str(currency): held - held // 4}
    assert trade_stage.check(world) == []


def test_the_estimate_sees_the_foreign_money_of_the_next_market(game, base, monkeypatch):  # noqa: F811
    """見込みを数える時に商社の手元に見える外貨は、次のターンの市場の段と同じ（蓄えの目標を超えた分を
    中央銀行に預けた後に数える。燃料と主食の輸入に取り置く重さは、買える量までなので）。"""
    _switch(game, monkeypatch, True)
    # 預ける月が必ずあるように、蓄えの目標を輸入 3 か月分から 1 か月分に下げる
    monkeypatch.setitem(game.config.raw["planning"]["export"], "reserve_turns", 1)
    world = copy.deepcopy(base)
    seen: dict[tuple[int, int], list[dict]] = {}
    deposits = 0
    real = traders.home_orders

    def spy(island, defs, config, turn):
        nonlocal deposits
        if traders.is_planned(island):
            held = {
                (f.id, currency): fxmoney.holding(island, facility_entity(f.id), currency)
                for f in traders_of(island, config)
                for currency in {b["currency"] for b in blocs.member_of(world, island.id)}
            }
            seen.setdefault((island.id, turn), []).append(held)
            deposits += sum(export_plan.deposited(island).values())
        return real(island, defs, config, turn)

    monkeypatch.setattr(traders, "home_orders", spy)
    run(game, world, 3)
    pairs = [held for held in seen.values() if len(held) == 2]
    assert pairs and all(first == second for first, second in pairs)
    assert deposits > 0  # 預けた月がある（預ける前に数えると、上が合わない）


def test_only_the_state_traders_of_planned_economies_use_it(game, base, monkeypatch):  # noqa: F811
    """市場経済・混合経済の商社は変えない（足りない自国のお金は、為替の市場で外貨を売って作る）。"""
    _switch(game, monkeypatch, True)
    islands = [i for i in base.islands.values() if i.has_economy]
    kinds = {traders.is_planned(i): traders.keeps_export_cash(i, game.config) for i in islands}
    assert kinds == {True: True, False: False}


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
    assert trade_stage.check(world) == []
