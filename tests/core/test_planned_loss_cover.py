"""計画経済の国営の商社の赤字は、値段の差だけでなく、残りも国庫が持つ（タブ 9 FX-133、台帳 W-472）。

国の貿易の独占では、売り買いの値段は公定、量は計画で決まるので、商社は自分で赤字を減らせない。値段の差
だけを埋めていた時（FX-52）は、運賃・賃金と利子の分を国の銀行から借りて払い、その利子をまた借りるので、
稼ぎとかかりが釣り合っている商社でも、借りが何年もふくらみ続けた。
"""

from __future__ import annotations

import copy
from dataclasses import replace

import pytest

from hakoniwa_core import ledger
from hakoniwa_core.economy import Payer, books, facility_entity, funds
from hakoniwa_core.modules import trade as trade_stage
from hakoniwa_core.modules.accounts import Accounts
from hakoniwa_core.state import OWNER_PRIVATE, OWNER_STATE
from hakoniwa_core.trade import traders, traders_of
from tests.core.test_export_plan import (  # noqa: F401  （部品を使い回す）
    base,
    game,
    planned_islands,
)
from tests.core.test_trade import _context, run

LOSS = 5_000_000


@pytest.fixture
def switch(game, monkeypatch):  # noqa: F811
    def turn(on: bool) -> None:
        monkeypatch.setitem(game.config.raw["trade"], "planned_loss_cover", on)

    return turn


@pytest.fixture
def scene(game, base):  # noqa: F811
    """計画経済の島と、その国営の商社（独立採算）。国庫には十分なお金がある。"""
    world = copy.deepcopy(base)
    island = planned_islands(world)[0]
    [f, *_] = traders_of(island, game.config)
    assert f.owner == OWNER_STATE and not f.economy.get("treasury_run")
    island.journal.clear()
    island.books.clear()
    island.stats.pop(traders.LOSS_COVERS, None)  # 前の月の分。赤字の月だったかは世界の流れで変わる
    island.scratch["opening_accounts"] = dict(island.accounts)
    ledger.pay(island, ledger.CB, ledger.GOV, 100 * LOSS, "test")
    return world, island, f


def _close(game, world, island, f, profit: int):  # noqa: F811
    """この月の損益（補給金の前）が profit になるように利子を足して、決算の段を回す。商社の帳簿と、
    決算の段で商社の口座に入ったお金を返す。"""
    ctx = replace(_context(game, world), stage="accounts")
    trial = copy.deepcopy(island)
    raw = game.config.raw["trade"]
    on, raw["planned_loss_cover"] = raw["planned_loss_cover"], False
    Accounts().run_island(trial, ctx)
    raw["planned_loss_cover"] = on
    [book] = [b for b in trial.books if b.facility == f.id]
    books.add(island, f.id, books.INTEREST, profit - book.items.get(books.PROFIT, 0))
    entity = facility_entity(f.id)
    before = ledger.money(island, entity)
    Accounts().run_island(island, ctx)
    [book] = [b for b in island.books if b.facility == f.id]
    return book, ledger.money(island, entity) - before


@pytest.mark.parametrize("on", [False, True])
def test_the_treasury_covers_the_whole_loss_of_the_month(game, scene, switch, on):  # noqa: F811
    """利子で赤字になった月: 入なら国庫が赤字の全部を埋めて損益は 0、切なら赤字のまま。"""
    world, island, f = scene
    switch(on)
    book, got = _close(game, world, island, f, -LOSS)
    assert got == island.stats.get(traders.LOSS_COVERS, 0) == (LOSS if on else 0)
    assert book.items.get(books.PROFIT, 0) == (0 if on else -LOSS)


def test_the_treasury_pays_only_what_it_can(game, scene, switch):  # noqa: F811
    """国庫の使えるお金が足りない月は、払える分だけ。残りは赤字のまま（次の月に、今までどおり銀行から
    借りる）。"""
    world, island, f = scene
    switch(True)
    payer = Payer(ledger.GOV, traders.GOV_TRADE)
    left = LOSS // 5
    ledger.pay(island, ledger.GOV, ledger.CB, funds.available(island, payer) - left, "test")
    assert funds.available(island, payer) == left
    entity = facility_entity(f.id)
    before = ledger.money(island, entity)
    assert traders.cover_loss(island, game.config, f, -LOSS) == left
    assert ledger.money(island, entity) - before == left
    assert traders.cover_loss(island, game.config, f, -LOSS) == 0


def test_a_month_in_the_black_gets_nothing(game, scene, switch):  # noqa: F811
    """黒字の月は、今までどおり税と納付を払う。"""
    world, island, f = scene
    switch(True)
    book, got = _close(game, world, island, f, LOSS)
    assert got <= 0
    assert traders.LOSS_COVERS not in island.stats
    assert book.items[books.PROFIT] == LOSS


def test_only_the_state_traders_of_planned_economies_are_covered(game, scene, switch):  # noqa: F811
    """市場経済・混合経済の商社、民営の商社、国庫直轄の商社（国庫の中）、商社でない施設には払わない。"""
    _, island, f = scene
    switch(True)

    def covered(island, f) -> int:
        return traders.cover_loss(island, game.config, f, -LOSS)

    other = copy.deepcopy(island)
    other.ext["plan"] = {}
    assert covered(other, other.facility(f.id)) == 0  # 公定価格のない島
    other = copy.deepcopy(island)
    other.facility(f.id).owner = OWNER_PRIVATE
    assert covered(other, other.facility(f.id)) == 0
    other = copy.deepcopy(island)
    other.facility(f.id).accounting = "treasury"
    assert covered(other, other.facility(f.id)) == 0
    [g, *_] = [
        g for g in island.facilities if g.built and g.owner == OWNER_STATE and g.kind != f.kind
    ]
    assert covered(island, g) == 0
    assert covered(island, f) == LOSS


@pytest.mark.parametrize("on", [False, True])
def test_the_world_runs_and_the_books_balance(game, base, switch, on):  # noqa: F811
    """何か月か回す: 入なら、国庫が払えた国営の商社は赤字の月がない。どちらも帳簿は合う。"""
    switch(on)
    world = copy.deepcopy(base)
    losses, paid = 0, 0
    for _ in range(4):
        run(game, world, 1)
        for island in planned_islands(world):
            ids = {f.id for f in traders_of(island, game.config)}
            losses += sum(
                b.items.get(books.PROFIT, 0) < 0 for b in island.books if b.facility in ids
            )
            paid += island.stats.get(traders.LOSS_COVERS, 0)
    assert (paid > 0) is on
    assert (losses == 0) is on
    assert trade_stage.check(world) == []
