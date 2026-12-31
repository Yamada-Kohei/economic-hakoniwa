"""民営の新しい施設を建てる場所を、見込みの利益率で選ぶ（FM-100。firms.site_by_return。2026-12-30）。

前は、建てられるマスのうち運賃の率が一番低いマスだけを見ていた。農場と牧場は土の肥沃度で収穫が変わるのに、
やせた土のマスが選ばれて「採算が合わない」となり、同じ島に採算の合うマスがあっても、何年も建たなかった。
"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core import nature
from hakoniwa_core.economy import freight
from hakoniwa_core.economy.prices import construction_cost, site_cost, unit_cost
from hakoniwa_core.modules.firms import (
    EntryExit,
    average_prices,
    entry_return,
    grid_hookup,
    hookup_cost,
    needs_site_work,
)
from hakoniwa_core.modules.production import hookup_lengths, hookup_line
from hakoniwa_core.state import ZONE_INDUSTRIAL, ZONE_NONE
from hakoniwa_core.units import round_money
from tests.core.test_finance import context, island_of
from tests.core.test_finance import game as game  # noqa: F401  （試験の部品を使い回す）
from tests.core.test_finance import warmed as warmed  # noqa: F401

KINDS = ("farm", "ranch", "fishing_port", "food_factory", "consumer_goods_factory")


@pytest.fixture
def by_return(game):  # noqa: F811
    """場所を見込みの利益率で選ぶ設定にして、試験の後で元に戻す。"""
    firms = game.config.raw["firms"]
    before = firms["site_by_return"]
    firms["site_by_return"] = True
    yield game
    firms["site_by_return"] = before


def _free(warmed):  # noqa: F811
    """市場経済の島。働き手はみな雇われていないことにする（場所の選び方だけを見る）。"""
    world = copy.deepcopy(warmed)
    island = island_of(world, "market")
    for tile in island.tiles:
        tile.ext.pop("employed", None)
    return world, island


def _spots(game, island, kind, open_land=False):  # noqa: F811
    """施設 kind を新しく建てられるマス（工業団地と、土地で営む施設か open_land なら空き地。人手は
    見ない）。"""
    taken = island.facilities_by_tile()
    land = open_land or kind in game.config.get("firms.open_land")
    return [
        (t.x, t.y)
        for t in island.tiles
        if (t.x, t.y) not in taken
        and (t.zone == ZONE_INDUSTRIAL or (land and t.zone == ZONE_NONE and t.population == 0))
        and fac.placement_problem(game.defs, island, kind, t.x, t.y, "default") is None
    ]


def _returns(game, ctx, island, kind, rates):  # noqa: F811
    """マスごとの (見込みの利益率, 建設費) を、造成と引き込みの費用も足して、1 マスずつ出す。"""
    defs, config = game.defs, game.config
    prices = average_prices(island, config.get("firms.price_turns"))
    wage = island.economy.average_wage
    out = {}
    for pos, rate in rates.items():
        capital = round_money(construction_cost(defs, kind, prices, wage))
        if needs_site_work(island, defs, config, kind, pos):
            capital += round_money(site_cost(defs, config, kind, prices, wage))
        hookup = grid_hookup(island, ctx, kind, "default", pos)
        if isinstance(hookup, tuple):
            continue
        if hookup is not None:
            capital += round_money(hookup_cost(hookup, prices, wage))
        out[pos] = entry_return(island, ctx, kind, "default", prices, rate, capital, pos), capital
    return out


def _sell_at(island, game, kind, price):  # noqa: F811
    """施設 kind の作る財の値段を、直近の平均も今も price にする。"""
    for good in game.defs.facilities[kind]["recipes"]["default"]["outputs"]:
        island.economy.prices[good] = price
        island.economy.price_history[good] = [price] * 12


def _sell_dear(island, game, kind):  # noqa: F811
    """施設 kind の作る財を原価の 5 倍の値段にして、黒字のマスがある場面にする（育った世界の値段には
    頼らない）。"""
    prices = average_prices(island, game.config.get("firms.price_turns"))
    wage = island.economy.average_wage
    recipe = game.defs.facilities[kind]["recipes"]["default"]
    cost = unit_cost(game.defs, game.config, kind, recipe, prices, wage)
    _sell_at(island, game, kind, round(5 * cost))


def test_off_takes_the_cheapest_freight(monkeypatch, game, warmed):  # noqa: F811
    """切なら前のまま: 運賃の率が一番低いマス。土の良しあしは見ない。"""
    monkeypatch.setitem(game.config.raw["firms"], "site_by_return", False)
    world, island = _free(warmed)
    ctx = context(game, world)
    before = EntryExit()._site(island, ctx, "farm", "default")
    assert not isinstance(before, str)
    for tile in island.tiles:
        tile.ext[nature.FERTILITY] = 1300
    island.tile(*before[0]).ext[nature.FERTILITY] = 700
    assert EntryExit()._site(island, ctx, "farm", "default") == before


def test_on_leaves_poor_soil_for_a_better_tile(by_return, warmed):  # noqa: F811
    """入なら、運賃が一番安くても、やせた土のマスより、少し遠くても土の良いマスを選ぶ。"""
    game = by_return
    world, island = _free(warmed)
    ctx = context(game, world)
    game.config.raw["firms"]["site_by_return"] = False
    near, _ = EntryExit()._site(island, ctx, "farm", "default")
    game.config.raw["firms"]["site_by_return"] = True
    for tile in island.tiles:
        tile.ext[nature.FERTILITY] = 1300
    island.tile(*near).ext[nature.FERTILITY] = 700
    pos, rate = EntryExit()._site(island, ctx, "farm", "default")
    assert pos != near
    assert nature.fertility(island.tile(*pos)) == 1300
    rates = freight.candidate_rates(island, game.defs, game.config, "farm", "default", [near, pos])
    assert rate == rates[pos] >= rates[near]


@pytest.mark.parametrize("kind", KINDS)
def test_on_picks_the_highest_return(by_return, warmed, kind):  # noqa: F811
    """選んだマスの見込みは、建てられるマスを 1 つずつ全部見た時の一番良い見込みと同じ。"""
    game = by_return
    world, island = _free(warmed)
    ctx = context(game, world)
    spots = _spots(game, island, kind)
    assert spots
    _sell_dear(island, game, kind)
    rates = freight.candidate_rates(island, game.defs, game.config, kind, "default", spots)
    pos = EntryExit._best_spot(island, ctx, kind, "default", rates, fac.FULL)
    every = {p: r for p, (r, _) in _returns(game, ctx, island, kind, rates).items()}
    assert every[pos] == max(every.values()) > 0
    # 同じ見込みのマスが並んだら、運賃の安い順、上と左のマスから
    same = [p for p, r in every.items() if r == every[pos]]
    assert pos == min(same, key=lambda p: (rates[p], p[1], p[0]))


def test_off_grid_tile_pays_for_the_line(by_return, warmed):  # noqa: F811
    """電力を使う工場は、引き込みの送電線の費用も足して比べる。線の長いマスは、同じ条件なら選ばれない。"""
    game = by_return
    if not game.config.get("firms.grid_hookup"):
        pytest.skip("引き込みの送電線が切")
    world, island = _free(warmed)
    ctx = context(game, world)
    spots = _spots(game, island, "food_factory", open_land=True)
    lengths = hookup_lengths(island, game.defs, game.config)
    assert len({lengths.get(p) for p in spots}) > 2  # 線の長さの違うマスが並んでいる
    _sell_dear(island, game, "food_factory")
    rates = dict.fromkeys(spots, 0)  # 運賃の差をなくす
    pos = EntryExit._best_spot(island, ctx, "food_factory", "default", rates, fac.FULL)
    every = _returns(game, ctx, island, "food_factory", rates)
    assert every[pos][0] == max(r for r, _ in every.values()) > 0


def test_in_the_red_a_long_line_is_not_a_virtue(by_return, warmed):  # noqa: F811
    """どのマスでも赤字のとき、利益率（利益 ÷ 建設費）は、線が長くて建設費の高いマスほど 0 に近い。
    それを良い見込みと取り違えず、要る利益（要る利益率 × 建設費）に足りない額の一番小さいマスを
    選ぶ。売りに出ない財の値段の探り（entry_price）と、組の原料の工場（FM-72）が、この場面で場所を
    選ぶ。"""
    game = by_return
    world, island = _free(warmed)
    ctx = context(game, world)
    kind = "food_factory"
    lengths = hookup_lengths(island, game.defs, game.config)
    spots = [p for p in _spots(game, island, kind, open_land=True) if p in lengths]
    rates = freight.candidate_rates(island, game.defs, game.config, kind, "default", spots)
    _sell_at(island, game, kind, 1)
    every = _returns(game, ctx, island, kind, rates)
    assert max(r for r, _ in every.values()) < 0
    need = EntryExit._threshold(island, ctx)
    lack = {p: (need - r) * capital for p, (r, capital) in every.items()}
    pos = EntryExit._best_spot(island, ctx, kind, "default", rates, fac.FULL)
    assert lack[pos] == pytest.approx(min(lack.values()))
    highest = max(every, key=lambda p: every[p][0])  # 率だけで選ぶと、線のずっと長いマス
    assert lengths[pos] == 0 < lengths[highest]
    assert every[pos][1] < every[highest][1]


def test_a_tile_whose_line_cannot_be_laid_is_left_out(by_return, warmed):  # noqa: F811
    """引き込みの送電線の資材が島にそろわなければ、線の要らないマスから選ぶ（選んで止まり続けない）。"""
    game = by_return
    world, island = _free(warmed)
    ctx = context(game, world)
    lengths = hookup_lengths(island, game.defs, game.config)
    spots = _spots(game, island, "food_factory", open_land=True)
    far = [p for p in spots if lengths.get(p)]
    near = [p for p in spots if lengths.get(p) == 0]
    assert far and near
    # 線の要るマスは運賃なし、要らないマスは運賃が高いことにする
    rates = {**dict.fromkeys(far, 0), **dict.fromkeys(near, 3000)}
    pick = EntryExit._best_spot
    args = (island, ctx, "food_factory", "default", rates, fac.FULL)
    assert pick(*args, set(game.defs.goods)) in far
    assert pick(*args, set()) in near
    # 線の要るマスしかなければ、運賃の一番安いマス（止まったわけは、呼ぶ側の grid_hookup が残す）
    only = (island, ctx, "food_factory", "default", dict.fromkeys(far, 0), fac.FULL)
    assert pick(*only, set()) == min(far, key=lambda p: (p[1], p[0]))


def test_line_lengths_match_the_line_search(game, warmed):  # noqa: F811
    """1 回の広げで出す引く線の長さは、1 マスずつ道を探したときと、どのマスでも同じ。"""
    _, island = _free(warmed)
    lengths = hookup_lengths(island, game.defs, game.config)
    assert any(lengths.values())  # 線の要るマスのある島で試している
    for tile in island.tiles:
        line = hookup_line(island, game.defs, game.config, tile.x, tile.y)
        assert lengths.get((tile.x, tile.y)) == (None if line is None else len(line))


@pytest.fixture
def farm_gate(game, warmed, monkeypatch):  # noqa: F811
    """運賃の一番安いマスだけがやせた土（0.7 倍）で、ほかは良い土（1.3 倍）の島。農場だけに参入の
    合図があり、原料と資材がそろっている。値段と 2 つの切り替え（場所の選び方・下見）を渡すと、
    農場が建たないわけを返す（工事を始める所まで来たら reached）。"""
    world, island = _free(warmed)
    ctx = context(game, world)
    firms = game.config.raw["firms"]
    before = {name: firms[name] for name in ("site_by_return", "entry_at_site")}
    firms["site_by_return"] = False
    near, _ = EntryExit()._site(island, ctx, "farm", "default")
    for tile in island.tiles:
        tile.ext[nature.FERTILITY] = 1300
    island.tile(*near).ext[nature.FERTILITY] = 700
    farm = game.defs.facilities["farm"]["recipes"]["default"]
    for name, func in {
        "_supplied": lambda _i, _c: set(game.defs.goods),
        "_pipeline": lambda _i, _c, yards=False: set(),
        "_inputs_short": lambda *_: None,
        "_inputs_capped": lambda *_: None,
        "_plant_fill": lambda _i, _c, _k, recipe, *_: float(recipe is farm),
        # 小さく建てる見方（FM-85）でも、ほかの施設の合図は出さない
        "_small_fill": lambda _d, _c, _k, _recipe, fill, *_: (fill, fac.FULL),
    }.items():
        monkeypatch.setattr(EntryExit, name, staticmethod(func))
    monkeypatch.setattr(EntryExit, "_build", lambda *_, **__: ("reached", {}))

    def reason(price: int, by_return: bool, at_site: bool = False) -> str:
        firms["site_by_return"], firms["entry_at_site"] = by_return, at_site
        _sell_at(island, game, "farm", price)
        blocks: list = []
        EntryExit()._try_enter(island, ctx, blocks, shops=False)
        return next(why for _, kind, why, _ in blocks if kind == "farm")

    yield reason
    firms.update(before)


def _lowest(reason, *switches: bool) -> int:
    """工事まで進む一番安い値段。"""
    low, high = 1, 10**7
    assert reason(high, *switches) == "reached"
    while high - low > 1:
        mid = (low + high) // 2
        low, high = (low, mid) if reason(mid, *switches) == "reached" else (mid, high)
    return high


def test_the_farm_opens_where_it_pays(farm_gate):
    """運賃の一番安いマスがやせた土でも、採算の合うマスがほかにあれば、入なら建つ。切なら、そのマスでは
    採算が合わないとして止まる（次のターンも同じマスを見るので、いつまでも建たない）。"""
    off, on = _lowest(farm_gate, False), _lowest(farm_gate, True)
    assert on < off
    assert farm_gate((on + off) // 2, False) == "unprofitable_site"
    assert farm_gate((on + off) // 2, True) == "reached"


def test_good_soil_counts_before_the_site_is_chosen(farm_gate):
    """参入の下見もその場所で見れば（FM-93 firms.entry_at_site と一緒に入）、平均の土では採算が
    合わない値段でも、良い土のマスが空いていれば建つ。場所の選び方だけでは、場所を選ぶ前の下見で落ちる。
    下見だけを入にしても、見るのは運賃の一番安い、やせた土のマスなので、建たない。"""
    alone, together = _lowest(farm_gate, True), _lowest(farm_gate, True, True)
    assert together < alone
    price = (together + alone) // 2
    assert farm_gate(price, True) == "unprofitable"
    assert farm_gate(price, False, True) == "unprofitable"
    assert farm_gate(price, True, True) == "reached"
