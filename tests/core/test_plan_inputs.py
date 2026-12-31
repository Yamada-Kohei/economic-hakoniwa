"""標準の計画で見込む原料と、原料待ちの国営工場（FX-122・GT-59）。"""

import copy

import pytest

from hakoniwa_core import autoplan, npc, stops, trade
from hakoniwa_core import facilities as fac
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.game import load_game
from hakoniwa_core.modules import trade as stage
from hakoniwa_core.modules.market import GROUP_HOUSEHOLD, GROUP_MERCHANT, GROUP_STATE, GROUP_TRADER
from hakoniwa_core.state import OWNER_PRIVATE, Facility, IslandState, WorldState
from hakoniwa_core.state.model import MarketRecord
from hakoniwa_core.trade import orders as ship_orders
from hakoniwa_core.trade import traders
from tests.core.test_trade import _context

OIL = "crude_oil"


@pytest.fixture(scope="module")
def game():
    return load_game()


def _world(n):
    islands = {i: IslandState(i, str(i), i, 0, 1, []) for i in range(1, n + 1)}
    for island in islands.values():
        island.economy.started = 1
        island.regime["economy"] = "market"
        trade.island_state(island)["since"] = 1
    return WorldState(0, 1, islands)


def _plant(kind, number=1, **kwargs):
    return Facility(number, kind, number, 0, built=True, **kwargs)


def _left(good, bought=0):
    return MarketRecord(
        good,
        1,
        0,
        0,
        1,
        buyers={GROUP_HOUSEHOLD: [999999, bought, 0, 0]},
        sellers={GROUP_STATE: [1, 0]},
    )


@pytest.fixture
def bloc(game, monkeypatch):
    monkeypatch.setitem(game.config.raw["trade"], "plan_spare_amount", True)
    world = _world(5)
    world.islands[5].facilities = [_plant("oil_well")]
    world.islands[5].markets = [_left(OIL, 2000)]  # 12 - 2 = 製油所ちょうど 1 軒
    return world


def _bloc(world):
    return dict(
        id=1,
        name="圏",
        currency=1,
        rep=1,
        members=list(reversed(world.island_ids())),
        prices={},
        supply={},
    )


def _seen(game, world, good=OIL, outside=()):
    b = _bloc(world)
    r = stage._Round(world, _context(game, world))
    r.out = set(outside)
    return [m for m in world.island_ids() if good in r._spare(b, m)]


def test_spare_amount_and_rotation(game, bloc):
    seller = bloc.islands[5]
    seller.markets = [_left(OIL, 2001)]
    assert _seen(game, bloc) == []
    seller.markets = [_left(OIL, 2000)]
    assert _seen(game, bloc) == [2]
    bloc.turn += 1
    assert _seen(game, bloc) == [3]
    seller.facilities += [_plant("oil_well", 2), _plant("oil_well", 3)]
    assert _seen(game, bloc) == [1, 3, 4]


def test_site_consumes_spare_but_keeps_visibility(game, bloc):
    buyer = bloc.islands[2]
    assert _seen(game, bloc) == [2]
    buyer.facilities = [Facility(1, "refinery", 0, 0)]
    bloc.turn += 1
    assert _seen(game, bloc) == [2]
    buyer.facilities[0].built = True
    assert _seen(game, bloc) == [2]
    buyer.facilities[0].ext[fac.PAUSED] = {}
    assert _seen(game, bloc) == [3]


def test_households_and_different_sizes(game, bloc):
    seller = bloc.islands[5]
    seller.facilities = [_plant("refinery")]
    # 燃料 6 のうち、最小 0.4、最大 3。商社・海外の商人・施設は二重に引かない。
    m = _left("fuel")
    seller.markets = [m]
    for g in (GROUP_TRADER, GROUP_MERCHANT, GROUP_STATE):
        m.buyers[g] = [99000, 99000]
    for bought, want in ((0, [2, 3]), (1, [2]), (5600, [2]), (5601, [])):
        m.buyers[GROUP_HOUSEHOLD][1] = bought
        assert _seen(game, bloc, "fuel") == want


def test_limits_and_deficits(game, bloc):
    other = bloc.islands[4]
    other.facilities = [_plant("oil_well")]
    assert _seen(game, bloc) == [2]  # 売れ残りの印なし
    other.facilities[0].status = stops.TARGET
    assert _seen(game, bloc) == [2, 3]
    other.policy.export_caps[OIL] = 0
    assert _seen(game, bloc) == [2]
    other.policy.export_caps.clear()
    assert _seen(game, bloc, outside=[4]) == [2]
    other.facilities = [_plant("refinery")]
    other.policy.export_caps[OIL] = 0
    assert _seen(game, bloc) == [4]  # 不足は引く
    assert _seen(game, bloc, outside=[4]) == [2]
    assert _seen(game, bloc, outside=[5]) == []


def test_unavailable_capacity(game, bloc):
    f = bloc.islands[5].facilities[0]
    f.economy["condition"] = 999
    assert _seen(game, bloc) == []
    f.economy.clear()
    f.status = "input:coal"
    assert _seen(game, bloc) == []
    f.status = ""
    f.built = False
    assert _seen(game, bloc) == []


def test_only_eligible_members_rotate(game, bloc):
    bloc.islands[2].policy.embargoes = {"5": [OIL]}
    bloc.islands[3].facilities = [_plant("refinery")]
    bloc.islands[5].facilities.append(_plant("oil_well", 2))
    for t, want in enumerate(([3, 4], [1, 3], [3, 4])):
        bloc.turn = t
        assert _seen(game, bloc) == want


def test_all_24_get_one_turn(game, bloc):
    world = _world(24)
    for i in (1, 2):
        world.islands[i].markets = [_left(OIL, 7000)]
        world.islands[i].facilities = [_plant("oil_well")]
    for t in range(24):
        world.turn = t
        assert _seen(game, world) == [(t + 1) % 24 + 1]


def test_no_change_for_priced_goods_and_old_switch(game, bloc, monkeypatch):
    b = _bloc(bloc)
    b["prices"][OIL] = 100
    b["supply"][OIL] = 1000

    def view():
        r = stage._Round(bloc, _context(game, bloc))
        return r._view(b, 1, r.islands[1])

    priced = view()
    assert OIL in priced["supply"] and "spare" not in priced
    monkeypatch.setitem(game.config.raw["trade"], "plan_spare_amount", False)
    assert view() == priced
    assert _seen(game, bloc) == [1, 2, 3, 4]
    b["prices"].clear()
    monkeypatch.setitem(game.config.raw["trade"], "plan_spare_amount", True)
    monkeypatch.setitem(game.config.raw["trade"], "plan_sees_spare", False)
    assert "spare" not in view()


def test_count_once_only_when_visible(game, bloc, monkeypatch):
    calls = []
    add = stage._Round._add_spare

    def counted(self, island, *args):
        calls.append(island.id)
        add(self, island, *args)

    monkeypatch.setattr(stage._Round, "_add_spare", counted)
    _seen(game, bloc)
    assert calls == bloc.island_ids()
    bloc.islands[5].markets = []
    _seen(game, bloc)
    assert calls == bloc.island_ids()


@pytest.fixture
def yard(game, monkeypatch):
    monkeypatch.setitem(game.config.raw["autoplan"], "recipe_review", True)
    world = _world(1)
    island = world.islands[1]
    island.economy.prices = initial_prices(game.defs, game.config, [])
    island.economy.average_wage = game.config.get("labor.initial_wage")
    island.facilities = [_plant("shipyard", recipe="aluminium", status="input:aluminium")]
    trade.island_state(island)["blocs"] = {"1": {"members": 2, "supply": ["steel", "machinery"]}}
    for name in ("_warehouse_sales", "_food_orders", "_crop_orders", "_plan_rest"):
        monkeypatch.setattr(autoplan, name, lambda *args: [])
    return world


def _orders(game, world, t):
    return autoplan.plan_turn(world.islands[1], game.defs, game.config, t)


CHANGE = ("change_recipe", {"x": 1, "y": 0, "recipe": "default"})


@pytest.mark.parametrize("reason", [stops.INPUT, stops.INPUT_PRICE])
def test_six_months_then_only_one(game, yard, reason):
    island = yard.islands[1]
    island.facilities[0].status = f"{reason}:aluminium"
    island.facilities.insert(0, _plant("shipyard", 2, recipe="aluminium", status="input:aluminium"))
    for t in range(1, 6):
        assert _orders(game, yard, t) == []
    assert _orders(game, yard, 6) == [CHANGE]
    assert island.ext[autoplan.RECIPE_REVIEW_KEY] == {"1": 1, "2": 1}


@pytest.mark.parametrize("reason", ["missing", "bloc", "local", "illegal", "famine"])
def test_no_alternative(game, yard, monkeypatch, reason):
    island = yard.islands[1]
    view = traders.views(island)["1"]
    if reason == "missing":
        view["supply"].remove("steel")
    elif reason == "bloc":
        view["short"] = ["steel"]
    elif reason == "local":
        island.facilities.append(_plant("shipyard", 2, status="input:steel", owner=OWNER_PRIVATE))
    elif reason == "illegal":
        monkeypatch.setattr(fac, "switch_problem", lambda *args: ("denied", {}))
    else:
        monkeypatch.setattr(autoplan, "_food_orders", lambda *args: [("food", {})])
    for t in range(1, 8):
        assert _orders(game, yard, t) == ([("food", {})] if reason == "famine" else [])


@pytest.mark.parametrize(
    "why",
    [
        "funds",
        "target",
        "private",
        "farm",
        "power",
        "electricity",
        "pending",
        "order",
        "paused",
        "site",
        "off_map",
    ],
)
def test_not_reviewed(game, yard, why):
    island = yard.islands[1]
    f = island.facilities[0]
    if why == "funds":
        f.status = f"{stops.FUNDS}:aluminium"
    elif why == "target":
        f.status = stops.TARGET
    elif why == "private":
        f.owner = OWNER_PRIVATE
    elif why == "farm":
        f.kind, f.recipe = "farm", "default"
    elif why == "power":
        f.kind, f.recipe, f.status = "thermal_power_plant", "default", "input:coal"
    elif why == "electricity":
        f.status = "input_price:electricity"
    elif why == "pending":
        f.ext[fac.RECIPE_NEXT] = "default"
    elif why == "order":
        f.economy[ship_orders.ORDERS] = [{"qty": 10, "built": 9}]
    elif why == "paused":
        f.ext[fac.PAUSED] = {}
    elif why == "site":
        f.built = False
    else:
        f.x = f.y = -1
    for t in range(1, 8):
        assert _orders(game, yard, t) == []
        assert autoplan.RECIPE_REVIEW_KEY not in island.ext


def _switched(f, recipe, turn):
    """市場の段で作り方が替わった後の形（その月からまだ 1 度も動いていない）。"""
    f.recipe = recipe
    f.ext[fac.RECIPE_CHANGED] = turn + 1


def test_one_plant_is_tried_before_the_next(game, yard):
    """同じ物を作る工場は 1 軒ずつ替える。替えた先で前より動いた月が 2 か月たまってから、次の工場を
    替える（1 回目の測りで、消費財工場を 2 軒とも手に入らない化学品の作り方に替え、消費財が 1 年
    以上なくなった国があった。W-425）。端数の原料で少し動いただけの月は数えない。"""
    island = yard.islands[1]
    first = island.facilities[0]
    island.facilities.append(
        _plant("shipyard", 2, recipe="aluminium", status="input:aluminium", operating_rate=300)
    )
    first.operating_rate = 300
    for t in range(1, 6):
        assert not _orders(game, yard, t)
    assert _orders(game, yard, 6) == [CHANGE]
    _switched(first, "default", 6)
    assert not _orders(game, yard, 7)  # 稼働率は、まだ前の作り方の分
    for t, rate in ((8, 350), (9, 349), (10, 0)):  # 前より動いた月は、まだ 1 か月
        first.operating_rate = rate
        assert not _orders(game, yard, t)
    assert island.ext[autoplan.RECIPE_TRIAL_KEY] == {"1": [6, "aluminium", 300, 1]}
    first.operating_rate = 350
    assert _orders(game, yard, 11) == [("change_recipe", {"x": 2, "y": 0, "recipe": "default"})]
    assert list(island.ext[autoplan.RECIPE_TRIAL_KEY]) == ["2"]


def test_reaching_the_running_line_counts_as_better(game, yard):
    """7 割近くで動いていた工場は、7 割（この決まりが替えない線）に届けば、前より動いたと数える。"""
    f = yard.islands[1].facilities[0]
    f.operating_rate = 680
    for t in range(1, 7):
        _orders(game, yard, t)
    _switched(f, "default", 6)
    f.operating_rate = 700
    for t in (7, 8):
        _orders(game, yard, t)
    assert yard.islands[1].ext[autoplan.RECIPE_TRIAL_KEY] == {"1": [6, "aluminium", 680, 1]}
    _orders(game, yard, 9)
    assert autoplan.RECIPE_TRIAL_KEY not in yard.islands[1].ext


def test_a_failed_trial_goes_back_and_rests_a_year(game, yard):
    island = yard.islands[1]
    f = island.facilities[0]
    f.operating_rate = 400
    for t in range(1, 6):
        assert not _orders(game, yard, t)
    assert _orders(game, yard, 6) == [CHANGE]
    _switched(f, "default", 6)
    f.status = "input:steel"
    for t in range(7, 13):
        f.operating_rate = 1000 if t == 10 else 0  # 荷の着いた 1 か月だけでは、済みにしない
        assert not _orders(game, yard, t)
    assert _orders(game, yard, 13) == [("change_recipe", {"x": 1, "y": 0, "recipe": "aluminium"})]
    _switched(f, "aluminium", 13)
    other = _plant("shipyard", 2, recipe="aluminium", status="input:aluminium")
    island.facilities.append(other)
    f.status = "input:aluminium"
    for t in range(14, 25):
        assert not _orders(game, yard, t)  # 同じ物を作る別の工場も、1 年は替えない
    assert _orders(game, yard, 25) == [("change_recipe", {"x": 2, "y": 0, "recipe": "default"})]


@pytest.mark.parametrize("why", ["pending", "backlog"])
def test_a_failed_trial_does_not_go_back_while_a_switch_has_to_wait(game, yard, monkeypatch, why):
    """もう作り方の変更を待っている工場と、受注残のある造船所は、戻す命令も出さない。"""
    f = yard.islands[1].facilities[0]
    f.operating_rate = 400
    for t in range(1, 7):
        _orders(game, yard, t)
    _switched(f, "default", 6)
    f.status, f.operating_rate = "input:steel", 0
    for t in range(7, 13):
        assert not _orders(game, yard, t)
    if why == "pending":
        f.ext[fac.RECIPE_NEXT] = "aluminium"
    else:
        monkeypatch.setattr(autoplan.ship_orders, "priced", lambda *args: True)
        monkeypatch.setattr(autoplan.ship_orders, "backlog", lambda *args: 1)
    assert not _orders(game, yard, 13)
    assert yard.islands[1].ext[autoplan.RECIPE_TRIAL_KEY] == {"1": [13, None, 0, 0]}


@pytest.mark.parametrize("how", ["gone", "sold", "by_player"])
def test_a_trial_ends_when_the_plant_is_no_longer_ours_to_try(game, yard, how):
    island = yard.islands[1]
    f = island.facilities[0]
    for t in range(1, 7):
        _orders(game, yard, t)
    assert autoplan.RECIPE_TRIAL_KEY in island.ext
    if how == "gone":
        island.facilities.clear()
    elif how == "sold":
        f.owner = OWNER_PRIVATE
    # by_player: 命令が通らず、前の作り方のまま
    f.status = ""
    _orders(game, yard, 8)
    assert autoplan.RECIPE_TRIAL_KEY not in island.ext


def test_a_plant_that_mostly_runs_is_not_changed(game, yard):
    f = yard.islands[1].facilities[0]
    f.operating_rate = round(fac.FULL * autoplan.UNDERUSED)
    for t in range(1, 8):
        assert not _orders(game, yard, t)
    f.operating_rate -= 1
    for t in range(8, 13):
        assert not _orders(game, yard, t)
    assert _orders(game, yard, 13) == [CHANGE]


def test_imports_count_only_while_they_can_be_paid_for(game, yard, monkeypatch):
    """外貨が足りずに買えない輸入がある間は、先月、島で売りに出ていた物だけを当てにする。"""
    island = yard.islands[1]
    monkeypatch.setattr(traders, "short_of_fx", lambda *args: True)
    for t in range(1, 8):
        assert not _orders(game, yard, t)
    island.markets = [MarketRecord(g, 1, 0, 0, 1) for g in ("steel", "machinery")]
    assert _orders(game, yard, 8) == [CHANGE]


@pytest.mark.parametrize(
    ("item", "expected"),
    [
        ({"dir": "m", "why": "money"}, True),
        ({"dir": "m", "why": "fx_priority"}, True),
        ({"dir": "m", "why": "sellers"}, False),
        ({"dir": "m"}, False),
        ({"dir": "x", "why": "money"}, False),
    ],
)
def test_short_of_fx(game, yard, monkeypatch, item, expected):
    monkeypatch.setattr(traders, "traders_of", lambda *args: [None])
    monkeypatch.setattr(traders, "goods_of", lambda f: {"steel": item})
    assert traders.short_of_fx(yard.islands[1], game.config) is expected


def test_cooldown_and_cleanup(game, yard):
    island = yard.islands[1]
    f = island.facilities[0]
    f.ext[fac.RECIPE_CHANGED] = 1
    for t in range(1, 13):
        assert not _orders(game, yard, t)
        assert autoplan.RECIPE_REVIEW_KEY not in island.ext
    _orders(game, yard, 13)
    assert island.ext[autoplan.RECIPE_REVIEW_KEY] == {"1": 13}
    f.status = ""
    _orders(game, yard, 14)
    assert autoplan.RECIPE_REVIEW_KEY not in island.ext
    f.status = "input:aluminium"
    _orders(game, yard, 15)
    island.facilities.clear()
    _orders(game, yard, 16)
    assert autoplan.RECIPE_REVIEW_KEY not in island.ext


def test_switches_default_off():
    config = load_game().config
    assert config.get("trade.plan_spare_amount") is False
    assert config.get("autoplan.recipe_review") is False


def test_off_keeps_order_and_ext(game, yard, monkeypatch):
    monkeypatch.setitem(game.config.raw["autoplan"], "recipe_review", False)
    for key in ("_warehouse_sales", "_crop_orders", "_plan_rest"):
        monkeypatch.setattr(autoplan, key, lambda *args, k=key: [(k, {})])
    before = copy.deepcopy(yard.islands[1].ext)
    for t in range(1, 8):
        assert _orders(game, yard, t) == [
            ("_warehouse_sales", {}),
            ("_crop_orders", {}),
            ("_plan_rest", {}),
        ]
    assert yard.islands[1].ext == before


def test_npc_carries_its_own_memories_only(game, yard, monkeypatch):
    island = yard.islands[1]

    def policies(island, defs, config, turn):
        assert autoplan.PRICE_REVIEW_KEY not in island.ext
        island.ext[autoplan.PRICE_REVIEW_KEY] = turn
        if turn == 1:
            island.ext[autoplan.POWER_CAP_KEY] = [1, 200, 100]
        else:
            assert island.ext[autoplan.POWER_CAP_KEY] == [1, 200, 100]
        return []

    monkeypatch.setattr(autoplan, "_plan_rest", policies)
    monkeypatch.setattr(autoplan, "plan_trade", lambda *args: {})
    monkeypatch.setattr(autoplan, "plan_war", lambda *args: {})
    for t in range(1, 8):
        yard.turn = t - 1
        if t == 7:
            island.facilities.clear()
        before = copy.deepcopy(island.ext)
        plan = npc.plan_world(yard, [1], game.defs, game.config)[1]
        assert island.ext == before
        assert plan.orders == ([CHANGE] if t == 6 else [])
        assert autoplan.PRICE_REVIEW_KEY not in plan.memory
        assert plan.memory[autoplan.POWER_CAP_KEY] == [1, 200, 100]
        if t < 7:
            assert plan.memory[autoplan.RECIPE_REVIEW_KEY] == {"1": 1}
        else:
            assert autoplan.RECIPE_REVIEW_KEY not in plan.memory
        assert plan.memory.get(autoplan.RECIPE_TRIAL_KEY) == (
            {"1": [6, "aluminium", 0, 0]} if t == 6 else None
        )
        island.ext[npc.MEMORY_KEY] = plan.memory


def test_local_steel_has_to_cover_existing_demand_and_what_the_change_adds(game, yard):
    island = yard.islands[1]
    view = traders.views(island)["1"]
    view["supply"] = ["machinery", "electricity", "iron_ore", "coal"]
    mill = _plant("steel_mill", 2)
    island.facilities.append(mill)
    for t in range(1, 6):
        assert not _orders(game, yard, t)
    # 鋼鉄の全力 5 に、今の 1.05 と、替えると増える 0.45 が収まる。ほかの造船所が 2 軒
    # （1.5 ずつ）なら4.5 で足り、3 軒なら 6 で足りない
    assert _orders(game, yard, 6) == [CHANGE]
    island.ext.pop(autoplan.RECIPE_TRIAL_KEY)  # 命令は出しただけで、替えていない
    island.facilities += [_plant("shipyard", 3), _plant("shipyard", 4)]
    assert _orders(game, yard, 7) == [CHANGE]
    island.ext.pop(autoplan.RECIPE_TRIAL_KEY)
    island.facilities.append(_plant("shipyard", 5))
    assert not _orders(game, yard, 7)
    island.facilities = island.facilities[:2]
    mill.status = "input:iron_ore"
    assert not _orders(game, yard, 8)


def test_a_bigger_yard_needs_room_for_its_whole_size(game, yard):
    """建て増した造船所は、規模の分の鋼鉄が島で余っていなければ替えない（ネオン #10359）。4 倍の
    造船所は、今の 4.2 に 1.8 が増えて 6 要る（1 軒分の 1.5 を足す見方なら 5.7 で足りてしまう）。"""
    island = yard.islands[1]
    traders.views(island)["1"]["supply"] = ["machinery", "electricity", "iron_ore", "coal"]
    island.facilities[0].ext[fac.SIZE] = 4
    small = _plant("steel_mill", 3)
    small.ext[fac.PART] = 160
    island.facilities += [_plant("steel_mill", 2), small]
    supply, demand = autoplan._flows(island, game.defs, game.config)
    assert (supply["steel"], demand["steel"]) == (5800, 4200)
    for t in range(1, 8):
        assert not _orders(game, yard, t)
    small.ext[fac.PART] = 200
    assert _orders(game, yard, 8) == [CHANGE]


def test_inputs_it_already_uses_are_not_counted_twice(game, yard):
    """今も使っている原料は、増える分だけを見る。島の作る量と使う量が釣り合っていても替えられる。"""
    island = yard.islands[1]
    traders.views(island)["1"]["supply"] = ["steel"]
    recipes = game.defs.facilities["shipyard"]["recipes"]
    both = recipes["aluminium"]["inputs"]["machinery"]
    assert recipes["default"]["inputs"]["machinery"] <= both
    plant = _plant("machinery_plant", 2)
    plant.ext[fac.PART] = 125
    island.facilities.append(plant)
    supply, demand = autoplan._flows(island, game.defs, game.config)
    assert supply["machinery"] > 0 and demand["machinery"] >= both
    for t in range(1, 6):
        assert not _orders(game, yard, t)
    assert _orders(game, yard, 6) == [CHANGE]
    island.ext.pop(autoplan.RECIPE_TRIAL_KEY)
    plant.status = "input:steel"  # 機械を作る所が止まれば、替えても動けない
    assert not _orders(game, yard, 7)


@pytest.mark.parametrize(("wood_cost", "expected"), [(1, "wood"), (2, "default"), (3, "default")])
def test_unit_cost_then_recipe_name(game, yard, monkeypatch, wood_cost, expected):
    island = yard.islands[1]
    island.facilities = [
        _plant("consumer_goods_factory", recipe="chemicals", status="input:chemicals")
    ]
    traders.views(island)["1"]["supply"] = ["wood", "steel", "electronics"]

    def cost(defs, config, kind, recipe, prices, wage):
        assert "electronics" not in recipe["inputs"]
        return 2 if "steel" in recipe["inputs"] else wood_cost

    monkeypatch.setattr(autoplan, "unit_cost", cost)
    for t in range(1, 6):
        assert not _orders(game, yard, t)
    assert _orders(game, yard, 6) == [("change_recipe", {"x": 1, "y": 0, "recipe": expected})]


def test_npc_reviews_its_own_cap_again_with_recipe_review_off(game, yard, monkeypatch):
    island = yard.islands[1]
    power = game.config.get("power.good")
    floor = int(island.economy.prices[power] * autoplan.POWER_CAP)
    island.policy.price_cap[power] = floor
    monkeypatch.setitem(game.config.raw["autoplan"], "recipe_review", False)
    monkeypatch.setattr(autoplan, "_thermal_cost", lambda *args: floor * 10)
    monkeypatch.setattr(autoplan, "_short_at_cap", lambda *args: True)
    monkeypatch.setattr(autoplan, "plan_trade", lambda *args: {})
    monkeypatch.setattr(autoplan, "plan_war", lambda *args: {})

    def policies(*args):
        order = autoplan._price_cap_order(*args)
        return [order] if order else []

    monkeypatch.setattr(autoplan, "_plan_rest", policies)
    for turn in range(1, 14):
        yard.turn = turn - 1
        before = copy.deepcopy(island.ext)
        plan = npc.plan_world(yard, [1], game.defs, game.config)[1]
        assert island.ext == before
        assert autoplan.RECIPE_REVIEW_KEY not in plan.memory
        if turn in (1, 13):
            new = plan.orders[0][1]["price"]
            assert new > island.policy.price_cap[power]
            island.policy.price_cap[power] = new
        else:
            assert not plan.orders
        island.ext[npc.MEMORY_KEY] = plan.memory
