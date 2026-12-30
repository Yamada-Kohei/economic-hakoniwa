"""商社の元手を配当に出さず、尽きたら持ち主が出し直す（FX-124。W-449。2026-12-30）。

切り替え trade.trader_keeps_capital（既定は切）が入のとき、商社は元手（持ち主が出した額のうち、
開業のときに出す額の目安まで）を割り込む配当・納付をしない。お金も荷も尽きて 1 人も雇えなくなった
商社には、trade.entry_turns ターン後に、持ち主が元手を出し直す。切のとき、荷のない商社（貿易圏に
入っていない島など）は、設備の償却が終わって黒字に変わった月に手元のお金を全部配当に出し、その
まま止まっていた。
"""

from __future__ import annotations

import pytest

from hakoniwa_core import ledger, stock
from hakoniwa_core.economy import OWNERS, arrears, banks, facility_entity, household
from hakoniwa_core.economy.start import invest
from hakoniwa_core.log import format_log
from hakoniwa_core.state import OWNER_STATE
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.trade import setup, traders, traders_of
from tests.core.test_finance import game as game  # noqa: F401  （試験の部品を使い回す）


@pytest.fixture
def keeps(game, monkeypatch):  # noqa: F811
    """元手を守る決まりを入にする（試験が済めば元に戻る）。"""
    monkeypatch.setitem(game.config.raw["trade"], "trader_keeps_capital", True)
    return game.config


def _island(game, turns=2):  # noqa: F811
    """貿易圏のない市場経済の島と、島でただ 1 つの商社。"""
    world = generate_world(7, 1, game.config, game.defs)
    for _ in range(turns):
        game.engine.run_turn(world)
    island = world.islands[1]
    (f,) = traders_of(island, game.config)
    return world, island, f


def _money(island, f):
    return ledger.money(island, facility_entity(f.id))


def _written_off(f):
    """設備の償却が終わった商社にする（建ってから firms.depreciation_turns ターン）。"""
    f.economy["depreciated"] = f.economy["capital"]


def _broke(island, f):
    """お金も働く人もない商社にする（手元を全部、持ち主に配当した後の形）。"""
    ledger.pay(island, facility_entity(f.id), household(OWNERS), _money(island, f), "dividend")
    f.workers = 0


def test_an_idle_trader_pays_out_everything_when_the_switch_is_off(game):  # noqa: F811
    """切なら前のまま: 荷のない商社は、償却が終わった月に手元のお金をほとんど全部配当に出す。"""
    assert game.config.get("trade.trader_keeps_capital") is False
    world, island, f = _island(game)
    before = _money(island, f)
    assert before > 0
    _written_off(f)
    game.engine.run_turn(world)
    assert _money(island, f) < before // 100


def test_an_idle_trader_keeps_its_capital(game, keeps):  # noqa: F811
    """入なら、償却が終わっても元手は残り、配当は元手を超えた分（利子など）だけ。"""
    world, island, f = _island(game)
    _written_off(f)
    for _ in range(6):
        game.engine.run_turn(world)
        assert _money(island, f) >= traders.capital_floor(island, keeps, f) > 0
    assert f.workers > 0  # 荷がなくても置く 1 人の賃金を払い続ける


def test_money_above_the_capital_is_still_paid_out(game, keeps):  # noqa: F811
    """元手を超えた余りは、前と同じく黒字の月に配当へ出る。"""
    world, island, f = _island(game)
    _written_off(f)
    entity = facility_entity(f.id)
    extra = _money(island, f)
    ledger.pay(island, household(OWNERS), entity, extra, "firm_support")
    game.engine.run_turn(world)
    floor = traders.capital_floor(island, keeps, f)
    assert floor <= _money(island, f) < floor + extra // 10


def test_the_capital_counts_what_the_owner_paid_in_up_to_the_opening_amount(game):  # noqa: F811
    """元手は、持ち主が出した額と、開業のときの目安（平均賃金の trader_capital 倍）の小さい方。"""
    world, island, f = _island(game)
    entity = facility_entity(f.id)
    paid = -ledger.balance(island, ledger.issued(entity, ledger.EQUITY))
    opening = game.config.get("trade.trader_capital")
    island.economy.average_wage = 2 * paid // opening  # 賃金が上がっても、出した額まで
    assert traders.capital_floor(island, game.config, f) == paid
    island.economy.average_wage = paid // opening // 2
    invest(island, household(OWNERS), entity, 1_000)  # 建て増しで出資が増えても、目安まで
    assert (
        traders.capital_floor(island, game.config, f)
        == island.economy.average_wage * opening
        < paid
    )


def test_owners_put_capital_back_into_a_trader_that_ran_out_of_money(game, keeps):  # noqa: F811
    """お金の尽きた商社には、entry_turns ターン後に持ち主が元手を出し直す。商社は増やさない。"""
    world, island, f = _island(game)
    _broke(island, f)
    assert traders.out_of_money(island, f)
    wait = keeps.get("trade.entry_turns")
    first = world.turn + 1
    for turn in range(first, first + wait):
        assert setup.entry(island, game.defs, keeps, False, turn) is None
        assert _money(island, f) == 0
    assert setup.entry(island, game.defs, keeps, False, first + wait) is None
    assert _money(island, f) == island.economy.average_wage * keeps.get("trade.trader_capital")
    assert [x.id for x in traders_of(island, keeps)] == [f.id]
    entry = next(e for e in island.log if e.kind == "trader_refunded")
    assert f"({f.x}, {f.y})" in format_log(game.defs, entry.kind, entry.args)
    game.engine.run_turn(world)
    game.engine.run_turn(world)
    assert f.workers > 0 and not arrears.total(island, facility_entity(f.id))


def test_a_trader_without_money_stays_stopped_when_the_switch_is_off(game):  # noqa: F811
    world, island, f = _island(game)
    _broke(island, f)
    first = world.turn + 1
    for turn in range(first, first + 3 * game.config.get("trade.entry_turns")):
        assert setup.entry(island, game.defs, game.config, False, turn) is None
    assert _money(island, f) == 0 and not any(e.kind == "trader_refunded" for e in island.log)


def test_a_trader_with_cargo_or_a_loan_is_not_refunded(game, keeps):  # noqa: F811
    """売ってお金に替わる荷があれば待つ。借入があれば、返せずに倒産する道（FX-47）に任せる。"""
    world, island, f = _island(game)
    _broke(island, f)
    f.stock.clear()
    assert traders.out_of_money(island, f)
    stock.add(f.stock, "steel", 10_000, world.turn, game.defs.goods)
    assert not traders.out_of_money(island, f)
    f.stock.clear()
    entity = facility_entity(f.id)
    bank = ledger.bank_of(island, entity)
    banks.lend(island, bank, entity, 1_000, banks.WORKING, 12, world.turn, 500)
    ledger.pay(island, entity, household(OWNERS), _money(island, f), "dividend")
    assert not traders.out_of_money(island, f)


def test_the_state_opens_a_trader_when_the_owners_cannot_refund(game, keeps, monkeypatch):  # noqa: F811
    """持ち主に出し直すお金がなければ、開き直し（FX-47）と同じく 2 倍待って国営の商社が開く。"""
    world, island, f = _island(game)
    _broke(island, f)
    monkeypatch.setattr(setup, "owners_can_fund", lambda island, defs, config: False)
    wait = keeps.get("trade.entry_turns")
    first = world.turn + 1
    for turn in range(first, first + 2 * wait):
        assert setup.entry(island, game.defs, keeps, False, turn) is None
    opened = setup.entry(island, game.defs, keeps, False, first + 2 * wait)
    assert opened is not None and opened.owner == OWNER_STATE and opened.id != f.id
    assert _money(island, f) == 0
