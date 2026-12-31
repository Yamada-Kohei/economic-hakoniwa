"""電子機器が足りずにほとんど動けない自動化の施設を、元の作り方に戻す（MI-72、台帳 W-474。
切り替え automation.return_when_short、既定は切）。

切のときは、手元の電子機器がちょうど 0 の施設だけを戻すので、使い切れない端数が残ると、いつまでも
戻らない。民営の作り方の見直しも、全力で動いたときの利益で比べるので、電子機器を買えない工場が
自動化のまま残る（公開の世界で、自動化した工場が何か月も止まったまま戻らなかった）。
"""

from __future__ import annotations

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core import stock
from hakoniwa_core.defs.kinds import AUTOMATED, DIGITAL, ELECTRONICS
from hakoniwa_core.game import load_game
from hakoniwa_core.modules.firms import EntryExit
from hakoniwa_core.modules.market import Market, operating_target
from hakoniwa_core.modules.production import Production
from hakoniwa_core.state import (
    ACCOUNTING_SELF,
    OWNER_PRIVATE,
    OWNER_STATE,
    MarketRecord,
    WorldState,
)
from tests.core.test_finance import context
from tests.core.test_rules import add, home, make_island, with_economy

KIND = "consumer_goods_factory"
PLENTY = 10_000_000


@pytest.fixture(scope="module")
def game():
    return load_game()


@pytest.fixture
def switch(game, monkeypatch):
    def turn(value, share=0.1):
        setting = {"enabled": value, "share": share}
        monkeypatch.setitem(game.config.raw["automation"], "return_when_short", setting)

    return turn


@pytest.fixture(autouse=True)
def plenty_of_power(monkeypatch):
    monkeypatch.setattr(Production, "_power_market", lambda *_args: {})


def plant(game, kind=KIND, recipe=AUTOMATED, owner=OWNER_PRIVATE, since=-100):
    """since のターンに電子機器を使う作り方に替えた、人手とほかの原料のそろった施設がある島。"""
    island = make_island(game)
    home(game, island, 5, 6, 60_000)
    with_economy(game, island)
    f = add(island, kind, 9, 9, owner=owner, recipe=recipe)
    if owner == OWNER_PRIVATE:
        f.accounting = ACCOUNTING_SELF
    fac.switch_recipe(game.defs, f, recipe, since)
    f.workers = fac.workers_of(game.defs, f)
    for good in fac.recipe_of(game.defs, f)["inputs"]:
        f.stock[good] = [[0, PLENTY]]
    f.stock.pop(ELECTRONICS, None)
    return island, f


def ctx_of(game, island, turn):
    return context(game, WorldState(turn=turn - 1, seed=1, islands={island.id: island}), "test")


def produce(game, island, f, turns, share=None, plan=None):
    """turns のターンの生産の段を順に回し、そのターンの作り方を返す。share は、ターン → その前の
    市場で買えた電子機器の、全力で要る量に対する割合（1000 分の 1）。plan は動くつもりの稼働率
    （操業目標も人手もその分だけ）。"""
    need, seen = fac.recipe_of(game.defs, f)["inputs"].get(ELECTRONICS, 0), {}
    for turn in turns:
        if plan is not None:
            f.economy["target"] = f.economy["input_plan"] = plan
            f.workers = fac.scale(fac.workers_of(game.defs, f), plan)
        bought = fac.scale(need, (share or {}).get(turn, 0))
        if bought:
            f.stock.setdefault(ELECTRONICS, []).append([turn, bought])
        Production().run_island(island, ctx_of(game, island, turn))
        seen[turn] = f.recipe
    return seen


def kept(seen, recipe=AUTOMATED):
    return [t for t, name in seen.items() if name == recipe]


def test_switches_are_on_by_default(game):
    """測り w474-topup-1231 で、2 つを組で入にした（MI-72・MI-74）。"""
    assert game.config.get("automation.return_when_short")["enabled"] is True
    assert game.config.get("automation.pays_ask") is True


@pytest.mark.parametrize("owner", [OWNER_PRIVATE, OWNER_STATE])
def test_a_leftover_does_not_hold_the_recipe(game, switch, owner):
    """使い切れない端数が手元に残ると、切なら何十か月たっても戻らず、入なら電子機器の切れた月が
    続いたところで戻る。"""
    for on in (False, True):
        switch(on)
        island, f = plant(game, owner=owner)
        f.stock[ELECTRONICS] = [[0, 1]]
        seen = produce(game, island, f, range(20, 50), share={20: 1000})
        if on:
            assert kept(seen) == [20, 21, 22]
            assert [e.kind for e in island.log].count("recipe_fell_back") == 1
            assert fac.ELECTRONICS_SEEN not in f.economy
        else:
            assert set(seen.values()) == {AUTOMATED}
            assert 0 < stock.total(f.stock, ELECTRONICS) <= 2
            assert fac.ELECTRONICS_SEEN not in f.economy


@pytest.mark.parametrize("on", [False, True])
def test_electronics_that_never_come_return_at_the_same_turn(game, switch, on):
    """替えてから電子機器が 1 つも来ないときに戻るターンは、切と入で同じ。"""
    switch(on)
    grace = game.config.get("automation.grace_turns")
    # 命令で替えたターンの生産の段は、まだ買う番が来ていないので数えない
    island, f = plant(game, since=20)
    assert kept(produce(game, island, f, range(20, 30))) == list(range(20, 20 + grace))
    # 建てたときから自動化の作り方だった施設は、工事の終わったターンから数える
    island, f = plant(game)
    f.ext.pop(fac.RECIPE_CHANGED)
    f.ext[fac.FINISHED] = 20
    assert kept(produce(game, island, f, range(21, 30))) == list(range(21, 20 + grace))


def test_one_late_ship_does_not_return_the_recipe(game, switch):
    """2 か月切れても、次の月に届けば自動化のまま。届いた量がごくわずかなら戻る。"""
    switch(True)
    for arrived, back in ((1000, False), (400, False), (250, True)):
        island, f = plant(game)
        share = {**dict.fromkeys(range(20, 26), 1000), 28: arrived}
        seen = produce(game, island, f, range(20, 29), share)
        assert (seen[28] != AUTOMATED) is back, arrived


def test_only_months_it_means_to_run_are_counted(game, switch):
    """売れ行きに合わせて止まっている月は、電子機器が無くても数えない。少しだけ動くつもりの月は、
    その分があれば足りたと数える。"""
    switch(True)
    island, f = plant(game)
    produce(game, island, f, range(20, 26), dict.fromkeys(range(20, 26), 1000))
    before = list(f.economy[fac.ELECTRONICS_SEEN])
    seen = produce(game, island, f, range(26, 40), plan=0)
    assert set(seen.values()) == {AUTOMATED}
    assert f.economy[fac.ELECTRONICS_SEEN] == before
    seen = produce(game, island, f, range(40, 46), dict.fromkeys(range(40, 46), 60), plan=50)
    assert set(seen.values()) == {AUTOMATED}
    assert set(f.economy[fac.ELECTRONICS_SEEN]) == {fac.FULL}


def test_a_goal_lowered_by_the_shortage_is_not_enough(game, switch):
    """電子機器待ちの月が続くと、操業目標は動けた割合の近くまで下がる。その後に少しだけ買えた月を、
    下がった目標と比べて「足りた」と数えない（ネオンの見直し #10395）。"""
    switch(True)
    island, f = plant(game)
    seen = produce(game, island, f, range(20, 23), {22: 150}, plan=100)
    assert kept(seen) == [20, 21]  # 0・0・15% の平均は 1 割に届かない
    island, f = plant(game)
    produce(game, island, f, range(20, 23), {20: 1000, 22: 150}, plan=100)
    assert f.economy[fac.ELECTRONICS_SEEN] == [fac.FULL, fac.FULL, fac.FULL]  # 待った月が無い


def months(game, island, f, arrives, wanted=1000):
    """arrives の月を順に回し、ターンごとの作り方を返す。操業目標・仕入れの量・雇う人数は本物の
    決まりで決め、電子機器は、市場に出た量（arrives。全力で要る量の 1000 分の 1）までしか買えない。
    wanted は、島の買いたい製品の量（全力の 1000 分の 1）。"""
    good, power = "consumer_goods", game.config.get("power.good")
    need = fac.recipe_of(game.defs, f)["inputs"][ELECTRONICS]
    want = fac.scale(fac.outputs_of(game.defs, f)[good], wanted)
    f.stock[ELECTRONICS] = [[0, 2 * need]]
    seen = {}
    for turn, share in enumerate(arrives, start=20):
        ctx = ctx_of(game, island, turn)
        f.workers = fac.labor_demand(game.defs, f, turn, power)
        Production().run_island(island, ctx)
        seen[turn] = f.recipe
        if f.recipe != AUTOMATED:
            break
        made = stock.total(f.stock, good)
        sold = min(made, want)
        stock.take(f.stock, good, sold)
        f.economy["sales"] = {good: [made, sold, 0]}
        price = island.economy.prices[good]
        island.markets = [MarketRecord(good, price, sold, want, made)]
        f.economy["target"] = operating_target(island, f, ctx)
        f.economy["input_plan"] = Market._input_plan(ctx, f)
        order = dict(Market._input_needs(ctx, f, power)).get(ELECTRONICS, 0)
        got = min(order, fac.scale(need, share))
        if got:
            stock.add(f.stock, ELECTRONICS, got, turn, game.defs.goods)
    return seen


def test_a_trickle_returns_even_after_the_goal_has_fallen(game, switch):
    """とぎれとぎれに少しだけ届く工場は、操業目標が下がった後の少しの荷で数え直しにならず、戻る。
    売れ行きに合わせて少しだけ動く工場は、買いたい分を買えていれば、足りたと数えて残る。"""
    switch(True)
    island, f = plant(game)
    assert max(months(game, island, f, [0, 0, 200, 300, 0, 0, 200, 0, 0, 200])) == 27
    assert f.recipe != AUTOMATED
    island, f = plant(game)
    seen = months(game, island, f, [1000] * 24, wanted=300)
    assert set(seen.values()) == {AUTOMATED}
    assert f.operating_rate < 350 and set(f.economy[fac.ELECTRONICS_SEEN]) == {fac.FULL}


def test_a_school_returns_as_soon_as_it_runs_out(game, switch):
    """学校は何ターン分も手元に持つので、切れたターンに基本の作り方に戻し、授業を止めない。"""
    switch(True)
    island, school = plant(game, "school", DIGITAL, OWNER_STATE)
    school.stock[ELECTRONICS] = [[0, 1]]
    seen = produce(game, island, school, range(20, 30), dict.fromkeys(range(20, 26), 1000))
    assert kept(seen, DIGITAL) == list(range(20, 26))
    # 替えたばかりなら、届くのを grace_turns ターン待つ
    island, school = plant(game, "school", DIGITAL, OWNER_STATE, since=20)
    seen = produce(game, island, school, range(20, 30))
    assert kept(seen, DIGITAL) == list(range(20, 20 + game.config.get("automation.grace_turns")))


@pytest.mark.parametrize(
    ("kind", "recipe", "before"),
    [
        ("shipyard", "aluminium_automated", "aluminium"),
        ("refinery", "petrochemical_automated", "petrochemical"),
        ("building_materials_plant", AUTOMATED, "stone"),
    ],
)
def test_it_returns_to_the_recipe_it_automated(game, switch, kind, recipe, before):
    switch(True)
    island, f = plant(game, kind, recipe)
    f.stock[ELECTRONICS] = [[0, 1]]
    produce(game, island, f, range(20, 30))
    assert f.recipe == before


def test_a_pause_is_not_counted_and_a_new_recipe_starts_afresh(game, switch):
    switch(True)
    island, f = plant(game, owner=OWNER_STATE)
    produce(game, island, f, range(20, 22))
    assert f.economy[fac.ELECTRONICS_SEEN] == [0, 0]
    f.ext[fac.PAUSED] = {"turn": 21, "crew": 100}
    produce(game, island, f, range(22, 30))
    assert f.recipe == AUTOMATED and f.economy[fac.ELECTRONICS_SEEN] == [0, 0]
    f.ext.pop(fac.PAUSED)
    fac.switch_recipe(game.defs, f, "default", 30)
    produce(game, island, f, range(30, 31))
    assert fac.ELECTRONICS_SEEN not in f.economy


# --- 民営の作り方の見直し -------------------------------------------------------------------


def review(game, island, f):
    """見直しの番の来たターンに、民営の施設が替える作り方（替えなければ今の作り方）。"""
    finance = island.economy.finance
    goods = set(game.defs.goods)
    finance["supply"] = {g: [10**7] * 6 for g in goods}
    finance["demand"] = {**{g: [1000] * 6 for g in goods}, "consumer_goods": [10**8] * 6}
    finance["sold"] = {g: [1000] * 6 for g in goods}
    turn = -f.id % game.config.get("firms.recipe_turns")
    chosen = dict(
        (g.id, name)
        for g, name in EntryExit._recipe_choices(island, ctx_of(game, island, turn), OWNER_PRIVATE)
    )
    return chosen.get(f.id, f.recipe)


@pytest.fixture
def on_sale(game, monkeypatch):
    monkeypatch.setattr(EntryExit, "_supplied", staticmethod(lambda *_: set(game.defs.goods)))


def test_the_review_counts_what_it_could_buy(game, switch, on_sale):
    """始めの値段では自動化した方が得でも、電子機器を少ししか買えない工場は、見直しで人手の多い
    作り方に戻る。足りている工場と、切り替えが切の工場は戻らない。"""
    for on, seen, back in (
        (True, [1000] * 6, False),
        (True, [1000, 1000, 1000, 1000, 1000, 900], False),
        (True, [0, 0, 300, 0, 0, 400], True),
        (False, [0, 0, 300, 0, 0, 400], False),
        (True, None, False),
    ):
        switch(on)
        island, f = plant(game)
        if seen is not None:
            f.economy[fac.ELECTRONICS_SEEN] = seen
        assert (review(game, island, f) != AUTOMATED) is back, (on, seen)


def test_the_review_keeps_automation_when_hands_do_not_pay(game, switch, on_sale):
    """人手の多い作り方が赤字なら、電子機器を少ししか買えなくても自動化のまま残る（買えた月だけ
    動くほうがよい）。"""
    switch(True)
    island, f = plant(game)
    f.economy[fac.ELECTRONICS_SEEN] = [0, 0, 300, 0, 0, 400]
    f.economy["wage"] *= 4
    assert review(game, island, f) == AUTOMATED
