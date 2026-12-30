"""FM-93「参入の見込みを建てる場所で見る」（台帳 W-408。切り替え firms.entry_at_site、既定は切）:
民営の新しい施設の見込みの利益率を、建てる場所の生産性・運賃・建設費で出してから、順位と足切りに使う。
切なら足切りは場所によらない見込みで、場所で見れば採算が合う工場も、場所を選ぶ前に落ちる。"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core.economy import freight
from hakoniwa_core.game import load_game
from hakoniwa_core.modules.firms import EntryExit, average_prices, entry_price
from hakoniwa_core.state import ZONE_INDUSTRIAL
from hakoniwa_core.state.generate import generate_world
from tests.core.test_balance_round7 import market_island
from tests.core.test_finance import context
from tests.core.test_phase3_3 import run_checked

FOOD, KIND, RECIPE = "food", "food_factory", "default"


@pytest.fixture(scope="module")
def base():
    game = load_game()
    world = generate_world(1, 6, game.config, game.defs)
    run_checked(game, world, 24)
    return world


@pytest.fixture
def one(base, monkeypatch):
    """食品工場だけに参入の合図があり、原料と資材がそろっていて、運賃が島の平均（1 割）より安い場所
    が 1 つある市場経済の島（試験のため差し替える）。工事を始める所まで来たら "reached" をわけに
    残す。"""
    game = load_game()  # 切り替えを替えるので、試験ごとに読む
    game.config.get("firms")["grid_hookup"] = False  # 送電線の費用は test_grid_hookup.py で見る
    world = copy.deepcopy(base)
    island = market_island(world)
    ctx = context(game, world)
    pos = next((t.x, t.y) for t in island.tiles if t.zone == ZONE_INDUSTRIAL)
    every = set(game.defs.goods)
    settings = {
        "_supplied": lambda _i, _c: set(every),
        "_pipeline": lambda _i, _c, yards=False: set(),
        "_inputs_short": lambda *_: None,
        "_inputs_capped": lambda *_: None,
        "_plant_fill": lambda _i, _c, kind, recipe, *_: float(
            recipe is game.defs.facilities[KIND]["recipes"][RECIPE]
        ),
        # 小さく建てる見方（FM-85）は、育った世界しだいでほかの施設（回収業者など）にも合図を付ける
        "_small_fill": lambda _d, _c, _kind, _recipe, fill, *_: (fill, fac.FULL),
    }
    for name, func in settings.items():
        monkeypatch.setattr(EntryExit, name, staticmethod(func))
    monkeypatch.setattr(freight, "facility_rates", lambda i, *_: {f.id: 1000 for f in i.facilities})
    monkeypatch.setattr(EntryExit, "_site", lambda *_: (pos, 0))
    monkeypatch.setattr(EntryExit, "_build", lambda *_, **__: ("reached", {}))
    return game, island, ctx, pos


def reasons(game, island, ctx, price, on):
    """食品の値段を price にして 1 回参入を見たときの、食品工場が建たないわけ。"""
    game.config.get("firms")["entry_at_site"] = on
    island.economy.prices[FOOD] = price
    island.economy.price_history[FOOD] = [price] * 12
    blocks = []
    assert EntryExit()._try_enter(island, ctx, blocks, shops=False) is False
    return [(reason, args) for _, kind, reason, args in blocks if kind == KIND]


def lowest(game, island, ctx, on):
    """見込みが要る利益率に届いて工事まで進む、一番安い食品の値段。"""
    low, high = 1, 10**7
    assert reasons(game, island, ctx, high, on)[0][0] == "reached"
    while high - low > 1:
        mid = (low + high) // 2
        if reasons(game, island, ctx, mid, on)[0][0] == "reached":
            high = mid
        else:
            low = mid
    return high


def test_switch_is_on_by_default():
    assert load_game().config.get("firms")["entry_at_site"] is True


def test_a_plant_that_pays_at_its_site_is_not_cut_before_the_site_is_chosen(one):
    """場所を見ない見込み（島の平均の運賃）では届かず、場所で見れば届く値段では、切なら「採算が
    合わない」で落ち、入なら工事まで進む。"""
    game, island, ctx, _ = one
    off, on = lowest(game, island, ctx, False), lowest(game, island, ctx, True)
    assert on < off
    between = (on + off) // 2
    assert [r for r, _ in reasons(game, island, ctx, between, False)] == ["unprofitable"]
    assert [r for r, _ in reasons(game, island, ctx, between, True)] == ["reached"]


def test_what_does_not_pay_at_its_site_is_still_refused(one):
    """審査の線は替わらない: 場所で見ても届かなければ、入でも建たない。わけの率は場所で見た物。"""
    game, island, ctx, _ = one
    price = lowest(game, island, ctx, True) - 1
    [(reason, args)] = reasons(game, island, ctx, price, True)
    assert reason == "unprofitable"
    assert args["rate"] <= args["need"]
    prices = average_prices(island, game.config.get("firms.price_turns"))
    assert prices[FOOD] == price
    [(_, cut)] = reasons(game, island, ctx, price, False)
    assert cut["rate"] < args["rate"]


def test_entry_price_and_the_builder_agree_when_switched_on(one):
    """値段の探りの「参入が見合う値段」（entry_price）と、工事まで進む一番安い値段が、入なら同じになる
    （切なら、値段はそこで止まるのに、だれも建てない。W-407）。"""
    game, island, ctx, _ = one
    on = lowest(game, island, ctx, True)
    found = entry_price(island, ctx, FOOD)
    assert found == pytest.approx(on, abs=2)
    assert [r for r, _ in reasons(game, island, ctx, found - 2, False)] == ["unprofitable"]


def test_a_plant_without_a_site_keeps_its_reason(one, monkeypatch):
    """建てる場所のない候補は、入でも切でも同じわけ。"""
    game, island, ctx, _ = one
    price = 10**7
    monkeypatch.setattr(EntryExit, "_site", lambda *_: "no_workers")
    for on in (False, True):
        assert reasons(game, island, ctx, price, on) == [("no_workers", {})]
