"""貯金のある家計は、所得が途切れても食べ物を買う（LB-53、台帳 W-446）。

使う額は「所得 × 割合 + 預金 × 1%」なので、失業手当のない国の失業者は、預金が食べ物の 100 か月分より
少ないと、預金が何年分あっても食べきれず、食べきれなかった次の月だけ預金を崩して食べ直していた。
household.food_from_savings が入なら、足りない分だけをその月のうちに預金から足す。"""

from __future__ import annotations

import copy
import dataclasses

import pytest

from hakoniwa_core import ledger
from hakoniwa_core.economy import ENGINEERS, GENERAL, household, retail
from hakoniwa_core.economy.households import SUPPORT, food_cost
from hakoniwa_core.modules.labor import Payroll
from hakoniwa_core.modules.market import HOUSEHOLD, Market
from hakoniwa_core.modules.population import FED, FOOD_ORDERS, HUNGER
from tests.core.test_finance import context, island_of
from tests.core.test_finance import game as game  # noqa: F401
from tests.core.test_finance import warmed as warmed  # noqa: F401

POOR = "jobless"
PLENTY = 10**9  # 層の取り分で止まらない量
PLANNED = 5  # 失業者の層の 1 人あたりの使う額。食べ物の額よりずっと少ない


def _switch(monkeypatch, game, on: bool) -> None:  # noqa: F811
    monkeypatch.setitem(game.config.raw["household"], "food_from_savings", on)


def _set_deposit(island, amount: int) -> None:
    """失業者の層の預金を amount にする（差は国庫と動かす）。"""
    entity = household(POOR)
    gap = amount - ledger.money(island, entity)
    if gap > 0:
        ledger.pay(island, ledger.GOV, entity, gap, "unemployment_benefit")
    elif gap < 0:
        ledger.pay(island, entity, ledger.GOV, -gap, "unemployment_benefit")


def _market(game, warmed, months: float, *, planned=PLANNED, fed=1000, hunger=0):  # noqa: F811
    """失業者の層の預金を食べ物 months か月分にして、家計の注文の段だけを回す。食べ物の注文の
    記録と、層の注文（財 → 量）を返す。"""
    world = copy.deepcopy(warmed)
    island = island_of(world, "market")
    state = island.economy.households[POOR]
    state[FED], state[HUNGER] = fed, hunger
    ctx = context(game, world, "market")
    month = food_cost(island, ctx.defs, ctx.config, state["persons"])
    assert month > 0
    _set_deposit(island, round(month * months))
    usual = ctx.formulas["consumption"]

    def consumption(island, layer, config, inflation):
        if layer == POOR:
            return state["persons"] * planned
        return usual(island, layer, config, inflation)

    ctx = dataclasses.replace(ctx, formulas={**ctx.formulas, "consumption": consumption})
    island.scratch.clear()
    island.scratch["freight_household"] = 0
    retail.prepare(island, game.config)
    books: dict = {}
    foods = sorted(g for g, d in game.defs.goods.items() if "food" in d)
    Market()._household_orders(island, ctx, books, 0, dict.fromkeys(foods, PLENTY))
    orders: dict[str, int] = {}
    for good, book in books.items():
        for order, party in book.buys:
            if party.kind == HOUSEHOLD and party.layer == POOR:
                orders[good] = orders.get(good, 0) + order.quantity
    return island.scratch[FOOD_ORDERS][POOR], orders, island, foods


def test_off_is_the_default(game):  # noqa: F811
    assert game.config.get("household.food_from_savings") is False


@pytest.mark.parametrize("fed", [1000, 500])
def test_savings_pay_for_food_when_the_income_stops(game, warmed, monkeypatch, fed):  # noqa: F811
    """預金が食べ物の 5 か月分ある失業者は、切だと、飢える前の月も、飢えた次の月（足すのは預金の
    1 割だけ）も、食べ物に使えるお金が 1 か月分に届かない。入なら、どちらの月も全部買える。"""
    _switch(monkeypatch, game, False)
    off, _, _, _ = _market(game, warmed, 5, fed=fed)
    _switch(monkeypatch, game, True)
    on, _, island, _ = _market(game, warmed, 5, fed=fed)
    month = food_cost(island, game.defs, game.config, island.economy.households[POOR]["persons"])
    assert off["budget"] < month * 0.9 < month <= on["cost"]
    assert on["ordered"] >= on["need"] and on["budget"] <= ledger.money(island, household(POOR))


@pytest.mark.parametrize("fed", [1000, 500])
def test_only_food_comes_out_of_savings(game, warmed, monkeypatch, fed):  # noqa: F811
    """足した預金は、飢える前の月も飢えた次の月も、食べ物にしか使わない。飢えていない層は、一番安い
    献立で食べる額まで（肉や加工食品の多い献立には寄せない）。"""
    _switch(monkeypatch, game, True)
    record, orders, island, foods = _market(game, warmed, 50, fed=fed)
    assert orders and set(orders) <= set(foods)
    if fed == 1000:
        assert len(orders) == 1
        month = food_cost(
            island, game.defs, game.config, island.economy.households[POOR]["persons"]
        )
        assert record["cost"] <= month * 1.2  # 前の値段で数えた額と、値幅の上端（+10%）との差だけ


def test_savings_are_never_overdrawn(game, warmed, monkeypatch):  # noqa: F811
    """預金が食べ物の半月分しかなければ、預金の分だけ頼む。"""
    _switch(monkeypatch, game, True)
    record, _, island, _ = _market(game, warmed, 0.5)
    assert 0 < record["cost"] <= ledger.money(island, household(POOR))
    assert record["ordered"] < record["need"] * 0.6


def test_a_household_that_can_pay_is_unchanged(game, warmed, monkeypatch):  # noqa: F811
    """使う額で足りる家計の注文は、入でも切でも同じ。"""
    out = []
    for on in (False, True):
        _switch(monkeypatch, game, on)
        record, orders, _, _ = _market(game, warmed, 200, planned=400)
        out.append((record, orders))
    assert out[0] == out[1]


def test_relatives_only_send_what_savings_cannot_cover(game, warmed, monkeypatch):  # noqa: F811
    """家族の支え合いは、入なら預金でも足りない分だけになる。切は、預金があっても使う額との差を送る。"""
    sent = {}
    for on in (False, True):
        _switch(monkeypatch, game, on)
        for months in (0.25, 3):
            world = copy.deepcopy(warmed)
            island = island_of(world, "market")
            ctx = context(game, world, "market")
            state = island.economy.households[POOR]
            state["income"] = [0, 0, 0]
            month = food_cost(island, ctx.defs, ctx.config, state["persons"])
            _set_deposit(island, round(month * months))
            island.scratch["income"] = {GENERAL: 10**12, ENGINEERS: 0}
            Payroll._support(island, ctx)
            sent[on, months] = island.scratch.get(SUPPORT, {}).get(POOR, 0) / month
    assert sent[False, 3] > 0.9 and sent[True, 3] == 0
    assert sent[True, 0.25] == pytest.approx(0.75, abs=0.02)
    assert sent[False, 0.25] >= sent[True, 0.25]
