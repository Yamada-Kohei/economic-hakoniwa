"""売りの二国間契約の分を、作り手の在庫の余りから先に取り置く（W-303。trade.contract_reserve）。

前は不足の全量を市場に買いに行き、売りの薄い島では約定の値段が値幅の上端に寄って、値段が上がり
続けた（公開世界の肉）。現実の輸出の契約のように、作り手が契約の分を取り置き、国内に売る見込みの
分は市場に残す。
"""

from __future__ import annotations

from hakoniwa_core import autoplan, ledger, stock, trade
from hakoniwa_core import facilities as fac
from hakoniwa_core.economy import Payer, facility_entity, funds
from hakoniwa_core.modules.fiscal import Budget
from hakoniwa_core.state import ACCOUNTING_SELF, ACCOUNTING_TREASURY, Facility
from hakoniwa_core.trade import traders
from tests.core.test_recession_round1 import context
from tests.core.test_rules import game as game  # noqa: F401
from tests.core.test_warehouse_standing import island_for


def _maker(game, island, good="coal"):
    kind, recipe = next(iter(autoplan._producers(game.defs, game.config, island, good)))
    f = Facility(id=900, kind=kind, x=0, y=0, recipe=recipe, built=True)
    f.accounting = ACCOUNTING_SELF  # 代金を受け取る口座を持つ
    island.facilities.append(f)
    assert fac.outputs_of(game.defs, f).get(good)
    return f, good


def _setup(game, monkeypatch, on=True):
    monkeypatch.setitem(game.config.raw["trade"], "contract_reserve", on)
    island = island_for(game)
    f, good = _maker(game, island)
    island.economy.prices[good] = 10000
    stock.add(f.stock, good, 3000, 0, game.defs.goods)
    f.economy["expected"] = {good: 1000}
    state = trade.island_state(island)
    state["since"] = 1
    state["contracts"] = [
        {
            "side": "sell",
            "active": True,
            "good": good,
            "qty": 1500,
            "price": 9000,
            "currency": island.id,
        }
    ]
    Budget().run_island(island, context(game))
    return island, f, good


def test_off_leaves_the_stock_with_the_maker(game, monkeypatch):
    island, f, good = _setup(game, monkeypatch, on=False)
    traders.reserve_for_contracts(island, game.defs, game.config)
    assert stock.total(f.stock, good) == 3000
    assert traders.contract_taken(f, good) == 0


def test_reserve_moves_only_the_spare_above_home_sales(game, monkeypatch):
    island, f, good = _setup(game, monkeypatch)
    payer = Payer(ledger.GOV, traders.CONTRACT_SUPPLY)
    before = funds.available(island, payer)
    traders.reserve_for_contracts(island, game.defs, game.config)
    # 不足 1500 のうち、国内に売る見込み 1000 を残した余り 2000 から 1500 を取り置く
    assert stock.total(island.warehouse, good) == 1500
    assert stock.total(f.stock, good) == 1500
    assert traders.contract_taken(f, good) == 1500
    assert island.stats[traders.CONTRACT_RESERVED] == 1500
    assert funds.available(island, payer) < before  # 代金は契約の項目から払う
    # もう倉庫にあるので、市場で買う不足は残らない
    assert good not in traders.contract_supply_plan(island, game.config)


def test_reserve_pays_only_a_maker_that_has_an_account(game, monkeypatch):
    """取り置きの代金は、独立採算の作り手なら施設の口座に入り、国庫直轄の作り手なら国庫に残る（前は
    国庫直轄でも施設の名前の口座に払い、使う人のいないお金が毎ターンたまった。W-411）。"""
    paid = {}
    for accounting in (ACCOUNTING_SELF, ACCOUNTING_TREASURY):
        island, f, good = _setup(game, monkeypatch)
        f.accounting = accounting
        before = ledger.money(island, ledger.GOV)
        traders.reserve_for_contracts(island, game.defs, game.config)
        assert traders.contract_taken(f, good) == 1500
        paid[accounting] = before - ledger.money(island, ledger.GOV)
        assert ledger.money(island, facility_entity(f.id)) == paid[accounting]
    assert paid[ACCOUNTING_SELF] > 0 and paid[ACCOUNTING_TREASURY] == 0


def test_reserve_keeps_home_sales_when_stock_is_thin(game, monkeypatch):
    island, f, good = _setup(game, monkeypatch)
    stock.take_batches(f.stock, good, 1800)  # 在庫 1200、見込み 1000
    traders.reserve_for_contracts(island, game.defs, game.config)
    assert stock.total(f.stock, good) == 1000
    assert traders.contract_taken(f, good) == 200
    # 足りない分は今までどおり市場で買う
    missing, _ = traders.contract_supply_plan(island, game.config)[good]
    assert missing == 1300


def test_taken_amount_is_cleared_next_turn(game, monkeypatch):
    island, f, good = _setup(game, monkeypatch)
    traders.reserve_for_contracts(island, game.defs, game.config)
    trade.island_state(island)["contracts"] = []
    traders.reserve_for_contracts(island, game.defs, game.config)
    assert traders.contract_taken(f, good) == 0


def test_reserved_amount_is_recorded_per_good(game, monkeypatch):
    """W-346: 作り手から倉庫へ取り置いた契約の量を、品目ごとの統計にも残す（市場の画面で持ち主に
    見せる。記録だけ）。"""
    island, f, good = _setup(game, monkeypatch)
    traders.reserve_for_contracts(island, game.defs, game.config)
    assert island.stats[f"{traders.CONTRACT_RESERVED}.{good}"] == 1.5  # 1500（1000 分の 1 単位）
