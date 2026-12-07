"""株価指数・株主の内訳の統計と、取引所の命令（株式市場の段 1 の 1e。設計書 16 SM-04・23）。"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core import ledger
from hakoniwa_core.economy import Payer, facility_entity, funds, shares, stocks
from hakoniwa_core.economy import companies as co
from hakoniwa_core.modules.stocks import Quote, exchange_entry
from hakoniwa_core.orders import check_order
from hakoniwa_core.registry import OrderFailed
from hakoniwa_core.state import OWNER_STATE, ZONE_OFFICE
from tests.core.test_balance_round7 import game as game  # noqa: F401
from tests.core.test_balance_round7 import market_island
from tests.core.test_finance import books_ok, context, open_books
from tests.core.test_stocks_market import (  # noqa: F401
    GENERAL_NAME,
    OWNERS_NAME,
    base,
    fund_owners,
    give,
    island_of,
    listed_firm,
    opened,
    ready_firms,
    run_month,
    switch,
)


@pytest.fixture(autouse=True)
def no_household_orders(monkeypatch):
    """注文は試験が手で作る。"""
    import hakoniwa_core.modules.stocks as module

    monkeypatch.setattr(module, "SOURCES", [])


# --- 指数と内訳（SM-23） -------------------------------------------------------------


def test_the_index_follows_prices_weighted_by_market_value(game, base, switch):  # noqa: F811
    """指数は、前の月もこの月も上場している企業の、前の月の株数のままの時価総額の比で動く。
    初めて値段が付いた月が stocks.index_base。"""
    world, island, ctx, firms, venue = opened(game, base, switch)
    config = game.config
    start = config.get("stocks.index_base")
    assert stocks.update_index(island, config) == 0  # まだ 1 社も上場していない
    assert stocks.STATE not in island.economy.finance or stocks.INDEX not in stocks.state_of(island)
    first, second = firms[0], firms[1]
    a, b = co.record(island, first), co.record(island, second)
    for rec, price in ((a, 1000), (b, 500)):
        rec[shares.LISTED] = ctx.turn - 1
        rec[stocks.PRICE] = price
    assert stocks.update_index(island, config) == start
    caps = shares.issued(a) * 1000, shares.issued(b) * 500
    a[stocks.PRICE], b[stocks.PRICE] = 1100, 450
    after = shares.issued(a) * 1100 + shares.issued(b) * 450
    index = stocks.update_index(island, config)
    assert index == pytest.approx(start * after / sum(caps))
    # 値段が同じなら動かない。新しく上場した企業・増えた株は、その月の指数を動かさない
    third = co.record(island, firms[2])
    third[shares.LISTED] = ctx.turn
    third[stocks.PRICE] = 9000
    shares.issue(a, GENERAL_NAME, shares.issued(a))
    assert stocks.update_index(island, config) == pytest.approx(index)
    # 次の月からは、増えた株と新しい企業も重みに入る
    total = sum(stocks.market_cap(island, n) for n in firms)
    third[stocks.PRICE] = 9900
    grown = total + shares.issued(third) * 900
    assert stocks.update_index(island, config) == pytest.approx(index * grown / total)
    # 株を分けた月は、値打ちが同じなら動かない（前の月の 1 株を今の 10 株と比べる）
    index = stocks.state_of(island)[stocks.INDEX]
    shares.split_shares(a, 10)
    assert a[stocks.PRICE] == 110
    assert stocks.update_index(island, config) == pytest.approx(index)
    total = sum(stocks.market_cap(island, n) for n in firms)
    a[stocks.PRICE] = 121
    grown = total + shares.issued(a) * 11
    assert stocks.update_index(island, config) == pytest.approx(index * grown / total)
    # 上場をやめた企業は外れ、上場企業のない月は前の値のまま
    for rec in (a, b, third):
        stocks.delist(rec)
    last = stocks.state_of(island)[stocks.INDEX]
    assert stocks.update_index(island, config) == last
    assert stocks.update_index(island, config) == last


def test_the_stage_records_the_index_the_holders_and_the_volume(game, base, switch):  # noqa: F811
    """段は、指数・株主の内訳（時価）・銘柄ごとの受け渡した株数と値段の動きを毎月残す。"""
    world, island, ctx, number, venue = listed_firm(game, base, switch)
    rec = co.record(island, number)
    held = shares.held(rec, OWNERS_NAME)
    sell = min(held, 5000)
    run_month(island, ctx, number, [], [])
    stats = island.stats
    assert stats["stocks.index"] == game.config.get("stocks.index_base")
    assert stats["stocks.held.owners"] == stocks.market_cap(island, number)
    assert stats["stocks.held.general"] == 0 and rec[stocks.VOLUME] == 0
    outcome = run_month(
        island, ctx, number, [Quote(GENERAL_NAME, sell, 1100)], [Quote(OWNERS_NAME, sell, 1050)]
    )
    assert outcome.volume == sell and rec[stocks.VOLUME] == sell
    price = rec[stocks.PRICE]
    assert stats["stocks.index"] == pytest.approx(
        game.config.get("stocks.index_base") * price / 1000, abs=0.01
    )
    assert stats["stocks.held.general"] == sell * price
    assert stats["stocks.held.owners"] == (held - sell) * price
    values = stocks.holder_values(island)
    assert sum(values.values()) == stats["stocks.market_cap"]
    assert values == stocks.holder_values(island, number)
    assert rec[stocks.CHART] == [1000, price]
    # 企業・銀行・政府の持ち分
    shares.transfer(island, number, GENERAL_NAME, ledger.GOV, 10, "equity_transfer")
    assert stocks.holder_values(island)[stocks.HOLDER_GOV] == 10 * price
    assert stocks.holder_group("firm:3") == stocks.HOLDER_FIRMS
    assert stocks.holder_group("bank:7") == stocks.HOLDER_BANKS
    assert stocks.holder_group("island:2:hh:owners") == stocks.HOLDER_FOREIGN
    # 値段の動きの記録は stocks.chart_turns か月まで。上場をやめると消える
    for _ in range(game.config.get("stocks.chart_turns") + 3):
        stocks.record_price(game.config, rec)
    assert len(rec[stocks.CHART]) == game.config.get("stocks.chart_turns")
    assert len(rec[stocks.PRICES]) == game.config.get("stocks.takeover_turns")
    stocks.delist(rec)
    assert stocks.CHART not in rec and stocks.VOLUME not in rec


# --- 取引所の命令（SM-04） -----------------------------------------------------------


def order(game, island, kind, payload=None):  # noqa: F811
    game.registry.config = game.config
    return check_order(game.defs, game.registry, island, kind, payload or {})


def test_the_state_opens_an_exchange_by_order(game, base, switch, monkeypatch):  # noqa: F811
    """国が命令で国営の取引所を開く: 運転資金は国庫から。島に 1 つ、計画経済では開けない。"""
    world = copy.deepcopy(base)
    island = market_island(world)
    ctx = context(game, world, "plan")
    monkeypatch.setitem(game.config.get("stocks"), "enabled", False)  # 切の世界では出せない
    assert order(game, island, "open_stock_exchange").reason == "reason_stocks_disabled"
    switch()
    planned = island_of(world, "planned")
    assert order(game, planned, "open_stock_exchange").reason == "reason_exchange_planned"
    capital = stocks.exchange_capital(island, game.defs, game.config)
    # 運転資金は国庫から全額を出す。足りなければ下見でも実行でも断る
    gov = Payer(ledger.GOV)
    spare = funds.available(island, gov) - (capital - 1)
    if spare > 0:
        ledger.pay(island, ledger.GOV, GENERAL_NAME, spare, "subsidy")
    else:
        ledger.pay(island, GENERAL_NAME, ledger.GOV, -spare, "grant")
    assert funds.available(island, gov) == capital - 1
    assert order(game, island, "open_stock_exchange").reason == "reason_exchange_no_funds"
    with pytest.raises(OrderFailed):
        game.registry.orders["open_stock_exchange"].execute(island, {}, ctx)
    assert stocks.exchange(island, game.config) is None
    ledger.pay(island, GENERAL_NAME, ledger.GOV, 1001, "grant")
    assert order(game, island, "open_stock_exchange").ok
    treasury = ledger.money(island, ledger.GOV)
    open_books(island)
    game.registry.orders["open_stock_exchange"].execute(island, {}, ctx)
    venue = stocks.exchange(island, game.config)
    assert venue is not None and venue.built and venue.owner == OWNER_STATE
    assert island.tile(venue.x, venue.y).zone == ZONE_OFFICE
    assert ledger.money(island, facility_entity(venue.id)) == capital
    assert ledger.money(island, ledger.GOV) == treasury - capital
    assert island.log[-1].kind == "exchange_opened_state"
    assert order(game, island, "open_stock_exchange").reason == "reason_exchange_exists"
    books_ok(game, island)
    # 国営の取引所も、職員がいれば動き、上場と売り買いがある
    venue.workers = 2
    assert stocks.exchange_open(island, game.defs, game.config, ctx.turn)


def test_a_mixed_economy_licenses_a_private_exchange(game, base, switch):  # noqa: F811
    """混合経済は許可制: 命令で許すと、条件がそろった月に民間の取引所が開く。取り消せる。
    市場経済では許可は要らない。"""
    switch()
    world = copy.deepcopy(base)
    ctx = context(game, world, "entry_exit")
    market = market_island(world)
    assert order(game, market, "grant_exchange_license").reason == "reason_exchange_license_free"
    planned = island_of(world, "planned")
    assert order(game, planned, "grant_exchange_license").reason == "reason_exchange_planned"
    mixed = island_of(world, "mixed")
    ready_firms(game, mixed, ctx.turn)
    fund_owners(game, mixed, stocks.exchange_capital(mixed, game.defs, game.config))
    assert order(game, mixed, "grant_exchange_license").ok
    # 許していないのに取り消す命令・もう許しているのにまた許す命令は、下見でも実行でも断る
    revoke = {"revoke": True}
    assert order(game, mixed, "grant_exchange_license", revoke).reason == (
        "reason_exchange_license_none"
    )
    execute = game.registry.orders["grant_exchange_license"].execute
    logged = len(mixed.log)
    with pytest.raises(OrderFailed):
        execute(mixed, revoke, ctx)
    execute(mixed, {}, ctx)
    assert stocks.state_of(mixed)[stocks.LICENSE] is True
    assert mixed.log[-1].kind == "exchange_license_granted"
    assert order(game, mixed, "grant_exchange_license").reason == "reason_exchange_license_given"
    with pytest.raises(OrderFailed):
        execute(mixed, {}, ctx)
    assert len(mixed.log) == logged + 1
    assert order(game, mixed, "grant_exchange_license", revoke).ok
    execute(mixed, revoke, ctx)
    assert stocks.LICENSE not in stocks.state_of(mixed)
    assert stocks.entry_block(mixed, game.defs, game.config, ctx.turn) == "license"
    execute(mixed, {}, ctx)
    assert exchange_entry(mixed, ctx) is not None
    assert stocks.LICENSE not in stocks.state_of(mixed)  # 開いたら印は消える
    assert order(game, mixed, "grant_exchange_license").reason == "reason_exchange_exists"
    assert order(game, mixed, "grant_exchange_license", revoke).reason == (
        "reason_exchange_license_none"
    )
