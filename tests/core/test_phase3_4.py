"""フェーズ3-4「政治と体制」: 政情とその段階、議会の採決、報道と集会、憲法改正と経済体制の変更、
暴動と警察、労働の動員、計画経済の公定価格・割当・配給・生産目標、値段の下限。

ターンを回す試験では、記録の段が毎ターン帳簿を確かめる（合わなければその場で止まる）。
"""

from __future__ import annotations

import copy
import dataclasses

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger, politics
from hakoniwa_core.economy import OWNERS, household
from hakoniwa_core.economy import plan as planning
from hakoniwa_core.log import format_log
from hakoniwa_core.market import auction
from hakoniwa_core.modules import accounts as accounts_stage
from hakoniwa_core.modules import market as market_mod
from hakoniwa_core.modules import plan as plan_orders
from hakoniwa_core.modules import politics as politics_stage
from hakoniwa_core.modules.politics import Politics, parliament_gate
from hakoniwa_core.registry import OrderFailed
from hakoniwa_core.state import (
    ACCOUNTING_SELF,
    ACCOUNTING_TREASURY,
    OWNER_PRIVATE,
    OWNER_STATE,
    MarketRecord,
    OrderState,
)
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.units import QUANTITY_SCALE
from tests.core.test_finance import books_ok, context, open_books
from tests.core.test_trade import run

BASE_TURNS = 30


@pytest.fixture(scope="module")
def game():
    from hakoniwa_core.game import load_game

    return load_game()


@pytest.fixture(scope="module")
def base(game):
    """標準の計画で BASE_TURNS ターン回した6島（市場・混合・計画経済が2つずつ）。試験ごとに写す。"""
    world = generate_world(1, 6, game.config, game.defs)
    run(game, world, BASE_TURNS)
    return world


def island_of(world, economy):
    return next(i for i in world.islands.values() if i.regime["economy"] == economy)


def order(kind, payload):
    return OrderState(id=0, seq=0, kind=kind, payload=payload)


def logs_ok(game, island):
    for e in island.log:
        args = dict(e.args)
        if e.kind.startswith("title_"):  # 称号の名前は、画面に出すときにサーバーが足す
            args["title"] = game.defs.name("messages", f"title_name_{args['industry']}")
        text = format_log(game.defs, e.kind, args)
        assert "{" not in text, (e.kind, text)


# --- 政情 -----------------------------------------------------------------------------


def test_levels_follow_the_bounds(game):
    bounds = game.config.get("politics.levels")
    assert politics.level_of(bounds["demo"], game.config) == politics.CALM
    assert politics.level_of(bounds["demo"] - 0.01, game.config) == politics.DEMO
    assert politics.level_of(bounds["riot"], game.config) == politics.DEMO
    assert politics.level_of(bounds["riot"] - 0.01, game.config) == politics.RIOT
    assert politics.level_of(bounds["rebellion"], game.config) == politics.RIOT
    assert politics.level_of(bounds["rebellion"] - 0.01, game.config) == politics.REBELLION
    assert politics.level_of(0, game.config) == politics.REBELLION


def test_every_island_has_politics_and_it_started_at_the_target(game):
    world = generate_world(3, 3, game.config, game.defs)
    run(game, world, 1)
    for island in world.islands.values():
        state = politics.state_of(island)
        assert abs(state["stability"] - state["target"]) < 0.01  # 初めのターンは目標から
        assert state["level"] == politics.level_of(state["stability"], game.config)
        total = min(100.0, max(0.0, sum(state["parts"].values())))
        assert state["target"] == pytest.approx(total, abs=0.05)
        if politics.has_parliament(island, game.defs):
            assert state["election"] == world.turn + game.config.get("politics.election_turns")
            assert state["seats"] == pytest.approx(state["support"] / 100, abs=1e-3)
        assert "politics.stability" in island.stats


def test_islands_without_a_political_regime_get_the_first_choices(game, base):
    """フェーズ3-4 より前の見本の島のように政治の体制が空の島は、移し替えで初めの選択（民主主義・
    君主制）を置き、政情を目標から始め直す。経済体制の軸はそのまま。"""
    world = copy.deepcopy(base)
    island = world.islands[1]
    economy = island.regime.get("economy")
    island.regime = {"economy": economy} if economy else {}
    politics.state_of(island)["stability"] = 20.0
    run(game, world, 1)
    axes = game.defs.regime_axes()
    assert island.regime["politics"] == axes["politics"][0]
    assert island.regime["head_of_state"] == axes["head_of_state"][0]
    assert island.regime.get("economy") == economy
    state = politics.state_of(island)
    assert state["stability"] == pytest.approx(state["target"], abs=0.5)  # 初めのターンは目標から
    assert "regime_filled" in {e.kind for e in island.log}
    logs_ok(game, island)
    run(game, world, 1)
    assert "regime_filled" not in {e.kind for e in island.log}  # 1度だけ


def test_stability_moves_toward_the_target_by_the_regime_speed(game, base):
    world = copy.deepcopy(base)
    island = world.islands[1]
    state = politics.state_of(island)
    state["stability"] = 90.0
    ctx = context(game, world, "politics")
    Politics().run_island(island, ctx)
    found = politics.traits(island, game.defs)
    turns = found.get("stability_turns_down") or game.config.get("politics.stability_turns")
    target = state["target"]
    if target < 90:
        assert state["stability"] == pytest.approx(90 + (target - 90) / turns, abs=0.02)


def test_inflation_shock_brings_demonstrations_and_riots_and_they_pass(game, base, monkeypatch):
    """揺さぶり: 物価上昇率が年 60% の間、政情はデモから暴動まで下がり、暴動では施設が止まり、
    行政力が減る。物価が落ち着けば戻る（元の値段の動きに戻す）。

    中央銀行が国債を大量に引き受けても、今の経済では物価が年 1 割を超えて上がり続けない（報告書
    phase3/3-4-report.md）ので、ここでは物価上昇率を外から決めて政情の段の動きを確かめる。"""
    world = copy.deepcopy(base)  # 物価上昇率はどの島でも同じに変える。見るのは島 1
    island = world.islands[1]
    real = politics_stage.inflation
    shock = {"on": True}
    monkeypatch.setattr(politics_stage, "inflation", lambda e: 0.6 if shock["on"] else real(e))
    levels, halted, kinds = [], 0, set()

    def each(w):
        nonlocal halted
        levels.append(politics.level(island))
        halted += island.stats.get("politics.halted", 0)
        kinds.update(e.kind for e in island.log)
        logs_ok(game, island)

    run(game, world, 36, each)
    assert politics.DEMO in levels
    assert politics.RIOT in levels or politics.REBELLION in levels
    assert halted > 0 and "riot_halted" in kinds | {k.removesuffix("_police") for k in kinds}
    low = politics.state_of(island)["stability"]
    shock["on"] = False
    after = []
    run(game, world, 60, lambda w: after.append(politics.state_of(island)["stability"]))
    assert max(after) > max(low, game.config.get("politics.levels")["riot"]), (
        "物価が落ち着いても政情が戻らない"
    )


def test_riot_halts_urban_facilities_and_police_hold_it_down(game, base):
    world = copy.deepcopy(base)
    island = max(world.islands.values(), key=lambda i: len(i.facilities))
    ctx = context(game, world, "politics")
    # 止まる数の端数は乱数で丸めるので、都市の施設が 1 / halt_share に満たない島では、乱数しだいで
    # 1つも止まらない。候補が全部止まる強さにして確かめる
    raw = copy.deepcopy(game.config.raw)
    raw["politics"]["riot"]["halt_share"] = 1.0
    ctx.config = dataclasses.replace(game.config, raw=raw)
    candidates = politics_stage.urban_facilities(island, ctx)
    assert candidates
    plain = copy.deepcopy(island)
    # 警察のいない島で確かめる（島によっては試験の世界ですでに警察で働く人がいる）
    for f in plain.facilities:
        if game.defs.facilities[f.kind].get("police"):
            f.workers = 0
    assert politics_stage.police_coverage(plain, ctx) == 0.0
    Politics()._riot(plain, ctx, politics.RIOT)
    stopped = [f for f in plain.facilities if f.ext.get("halt_reason") == "riot"]
    assert stopped and all(f.ext["halted_until"] > world.turn for f in stopped)
    assert plain.log[-1].kind == "riot_halted"
    # 警察の人手が足りていれば、止まる施設は (1 − police_effect) に減る
    guarded = copy.deepcopy(island)
    police = next(k for k, d in game.defs.facilities.items() if d.get("police"))
    office = next(f for f in guarded.facilities if f.built and f.x >= 0)
    office.kind = police
    office.workers = 10**9
    assert politics_stage.police_coverage(guarded, ctx) == 1.0
    Politics()._riot(guarded, ctx, politics.RIOT)
    held = [f for f in guarded.facilities if f.ext.get("halt_reason") == "riot"]
    assert len(held) < len(stopped)
    if held:  # 止まる数は乱数で端数を丸めるので、警察が抑えて 0 になることもある（ログは出ない）
        assert guarded.log[-1].kind == "riot_halted_police"
    assert guarded.log[-1].kind != "riot_halted"
    logs_ok(game, guarded)


def test_destroyed_facility_is_repaired_as_state_works(game, base):
    world = copy.deepcopy(base)
    island = island_of(world, "planned")
    ctx = context(game, world, "politics")
    f = next(
        f
        for f in island.facilities
        if f.built and f.owner == OWNER_STATE and f.x >= 0 and f.kind == "farm"
    )
    open_books(island)
    politics_stage.damage(island, ctx, f)
    assert not f.built and f.ext.get("repair")
    books_ok(game, island)
    # 同じころに始まったほかの国の工事（水力発電所など。世界の動きで変わる）に公共事業費を先に
    # 取られて、直すのが 12 ターンに収まらないことがないように、公共事業費を多めにしておく
    island.policy.budget["construction"] *= 4
    kinds = set()
    run(game, world, 12, lambda w: kinds.update(e.kind for e in island.log))
    assert f.built and "repair" not in f.ext
    assert "facility_repaired" in kinds


# --- 議会 -----------------------------------------------------------------------------


def _democracy(game, world, island):
    island.regime["politics"] = "democracy"
    state = politics.state_of(island)
    state.update({"seats": 0.6, "elected": 50.0, "support": 50.0, "election": world.turn + 48})
    return state


def test_parliament_votes_by_seats_and_support(game, base):
    world = copy.deepcopy(base)
    island = world.islands[1]
    state = _democracy(game, world, island)
    ctx = context(game, world)
    parliament_gate(island, order("set_central_bank_independence", {"independent": True}), ctx)
    assert state["votes"][0]["passed"] and state["votes"][0]["rule"] == "majority"
    assert island.log[-1].kind == "parliament_passed"
    with pytest.raises(OrderFailed) as failed:
        parliament_gate(island, order("change_economy", {"economy": "planned"}), ctx)
    assert failed.value.reason == "reason_parliament_rejected"
    assert not state["votes"][0]["passed"] and state["votes"][0]["yes"] == pytest.approx(0.6)
    # 支持率が選挙のときより 20 上がると、賛成は 20 × swing ポイント増える
    state["support"] = 70.0
    parliament_gate(island, order("change_economy", {"economy": "planned"}), ctx)
    swing = game.config.get("politics.parliament.swing")
    assert state["votes"][0]["yes"] == pytest.approx(0.6 + 0.2 * swing)
    assert state["votes"][0]["passed"] == (0.6 + 0.2 * swing >= 2 / 3 - 1e-4)
    logs_ok(game, island)


def test_majority_needs_more_than_half_and_two_thirds_is_inclusive(game, base):
    world = copy.deepcopy(base)
    island = world.islands[1]
    state = _democracy(game, world, island)
    ctx = context(game, world)
    state["seats"] = 0.5
    with pytest.raises(OrderFailed):
        parliament_gate(island, order("nationalize", {"x": 0, "y": 0}), ctx)
    state["seats"] = game.config.get("politics.parliament.two_thirds")
    parliament_gate(island, order("amend_constitution", {"politics": "authoritarian"}), ctx)
    assert state["votes"][0]["passed"]


def test_only_big_tax_changes_need_a_vote(game, base):
    world = copy.deepcopy(base)
    island = world.islands[1]
    state = _democracy(game, world, island)
    state["seats"] = 0.1
    ctx = context(game, world)
    now = island.policy.income_tax * 100 / 10000
    points = game.config.get("politics.parliament.tax_points")
    parliament_gate(island, order("set_taxes", {"income_tax": now + points}), ctx)
    assert "votes" not in state
    with pytest.raises(OrderFailed):
        parliament_gate(island, order("set_taxes", {"income_tax": now + points + 1}), ctx)


def test_no_vote_without_parliament(game, base):
    world = copy.deepcopy(base)
    island = world.islands[1]
    island.regime["politics"] = "authoritarian"
    state = politics.state_of(island)
    state["seats"] = 0.0
    parliament_gate(island, order("change_economy", {"economy": "planned"}), context(game, world))
    assert "votes" not in state


def test_rejected_order_is_logged_and_changes_nothing(game, base):
    world = copy.deepcopy(base)
    island = island_of(world, "market")
    state = _democracy(game, world, island)
    state["seats"] = 0.2
    before = dict(island.regime)
    first = min((o.seq for o in island.orders), default=0) - 1
    new_id = max((o.id for o in island.orders), default=0) + 1
    island.orders.append(
        OrderState(id=new_id, seq=first, kind="change_economy", payload={"economy": "mixed"})
    )
    game.engine.run_turn(world)
    failed = [e for e in island.log if e.kind == "order_failed"]
    assert any(e.args.get("reason") == "reason_parliament_rejected" for e in failed)
    assert island.regime["economy"] == before["economy"]
    logs_ok(game, island)


# --- 報道と集会・動員・元首 ------------------------------------------------------------


def test_press_control_raises_stability_and_stores_grievance(game, base):
    world = copy.deepcopy(base)
    island = world.islands[1]
    island.regime["politics"] = "democracy"
    with pytest.raises(OrderFailed):
        politics_stage.check_press(island, {"mode": "controlled"}, game.defs)
    island.regime["politics"] = "authoritarian"
    politics_stage.check_press(island, {"mode": "controlled"}, game.defs)
    state = politics.state_of(island)
    before = state["stability"]
    ctx = context(game, world)
    politics_stage.set_press(island, {"mode": "controlled"}, ctx)
    bonus = game.config.get("politics.press.bonus")["controlled"]
    assert state["stability"] == pytest.approx(min(100.0, before + bonus))
    run(game, world, 6)
    assert state.get("grievance", 0) > 0
    held = state["grievance"]
    value = state["stability"]
    politics_stage.set_press(island, {"mode": "free"}, context(game, world))
    assert state["stability"] == pytest.approx(max(0.0, value - held))
    assert "grievance" not in state
    logs_ok(game, island)


def test_mobilization_puts_the_unemployed_to_work_in_state_factories(game, base):
    world = copy.deepcopy(base)
    island = island_of(world, "planned")
    island.regime["politics"] = "democracy"
    with pytest.raises(OrderFailed):
        politics_stage.check_mobilize(island, {"on": True}, game.defs)
    island.regime["politics"] = "totalitarian"
    politics_stage.check_mobilize(island, {"on": True}, game.defs)
    politics_stage.mobilize(island, {"on": True}, context(game, world))
    assert politics.mobilized_share(island) == game.config.get("politics.mobilization.share")
    run(game, world, 3)
    assert island.stats.get("labor.mobilized", 0) >= 0
    drafted = [f for f in island.facilities if f.economy.get("mobilized")]
    if island.stats.get("unemployment", 0) > 0.02:
        assert drafted
    for f in drafted:
        assert f.owner == OWNER_STATE
    assert island.stats["happiness"] <= politics.happiness_cap(island, game.defs)


def test_leader_can_be_renamed_only_in_a_republic(game, base):
    world = copy.deepcopy(base)
    island = world.islands[1]
    island.regime["head_of_state"] = "monarchy"
    with pytest.raises(OrderFailed):
        politics_stage.check_rename_leader(island, {"name": "新しい元首"}, game.defs)
    island.regime["head_of_state"] = "republic"
    politics_stage.check_rename_leader(island, {"name": "新しい元首"}, game.defs)
    politics_stage.rename_leader(island, {"name": " 新しい元首 "}, context(game, world))
    assert island.names["leader"] == "新しい元首"


# --- 憲法改正と経済体制の変更 ------------------------------------------------------------


def test_amendment_starts_a_transition_and_rebuilds_the_capital(game, base):
    world = copy.deepcopy(base)
    island = world.islands[1]
    old = island.regime["politics"]
    new = next(r for r in ("democracy", "authoritarian", "totalitarian") if r != old)
    politics_stage.check_amend(island, {"politics": new}, game.defs)
    ctx = context(game, world)
    politics_stage.amend(island, {"politics": new}, ctx)
    state = politics.state_of(island)
    turns = game.config.get("politics.transition.turns")
    assert island.regime["politics"] == new
    assert state["transition"]["until"] == ctx.turn + turns
    assert state["productivity"] < 1
    assert state["rebuild"] and politics.capital_building(island, game.defs) == state["building"]
    with pytest.raises(OrderFailed) as failed:
        politics_stage.check_amend(island, {"politics": old}, game.defs)
    assert failed.value.reason == "reason_in_transition"
    logs_ok(game, island)
    kinds = set()
    run(game, world, turns + 2, lambda w: kinds.update(e.kind for e in island.log))
    assert "transition" not in state and "productivity" not in state
    assert {"transition_ended", "capital_rebuilt"} <= kinds
    assert not state.get("rebuild"), "首都の建物の建て替えが終わらない"
    assert "building" not in state
    assert (
        politics.capital_building(island, game.defs) == game.defs.regimes[new]["capital_building"]
    )


def test_same_or_unknown_regime_is_refused(game, base):
    island = copy.deepcopy(base).islands[1]
    with pytest.raises(OrderFailed) as same:
        politics_stage.check_change_economy(
            island, {"economy": island.regime["economy"]}, game.defs
        )
    assert same.value.reason == "reason_same_regime"
    with pytest.raises(OrderFailed) as unknown:
        politics_stage.check_amend(island, {"politics": "anarchy"}, game.defs)
    assert unknown.value.reason == "reason_unknown_regime"


def test_change_to_planned_nationalizes_everything(game, base):
    world = copy.deepcopy(base)
    island = island_of(world, "market")
    assert any(f.owner == OWNER_PRIVATE for f in island.facilities)
    open_books(island)
    politics_stage.change_economy(island, {"economy": "planned"}, context(game, world))
    books_ok(game, island)
    assert not any(f.owner == OWNER_PRIVATE for f in island.facilities)  # 民間銀行も
    assert OWNERS not in island.economy.households
    assert planning.official(island)
    assert "nationalized_all" in {e.kind for e in island.log}
    logs_ok(game, island)
    run(game, world, 6)  # 国有化の後も帳簿が崩れずに回る


def test_change_from_planned_keeps_state_facilities_and_lets_firms_in(game, base):
    world = copy.deepcopy(base)
    island = island_of(world, "planned")
    state_owned = {f.id for f in island.facilities if f.owner == OWNER_STATE}
    open_books(island)
    politics_stage.change_economy(island, {"economy": "market"}, context(game, world))
    books_ok(game, island)
    assert {f.id for f in island.facilities if f.owner == OWNER_STATE} == state_owned
    assert planning.KEY not in island.ext
    assert OWNERS in island.economy.households
    assert not ledger.holdings(island, household(OWNERS), ledger.EQUITY)
    seen = {"entry": False, "equity": False}

    def look(_world):
        seen["entry"] |= any(f.ext.get("private_entry") for f in island.facilities)
        held = ledger.holdings(island, household(OWNERS), ledger.EQUITY)
        seen["equity"] |= sum(held.values()) > 0

    run(game, world, 24, each_turn=look)
    # 民間が参入し、資本家階級が出資する（FM-58）。出資した人の人数は、出資が軽い店だけだと財産で
    # 暮らせる人数（LB-42）が 0 のまま次のターンに一般の層へ戻ることがあるので、株の持ち主で見る。
    # 参入した店は数ターンで畳むこともある（main でも 24 ターンのうちに店が入っては畳む）ので、
    # 最後のターンに残っているかでなく、24 ターンのうちに参入と出資があったかを見る
    assert seen["entry"]
    assert seen["equity"]


# --- 計画経済 ---------------------------------------------------------------------------


def test_ration_gives_each_person_the_same_amount():
    persons = {"general": 100, "owners": 10}
    got = planning.ration(550, [(0, 1000, "general"), (1, 1000, "owners")], persons)
    assert got == {0: 500, 1: 50}  # 1人あたり 5 ずつ
    # 欲しい量が少ない層は、その分だけで足りる。残りは他の層に回る
    got = planning.ration(550, [(0, 1000, "general"), (1, 20, "owners")], persons)
    assert got[1] == 20 and got[0] == 530
    # 足りていれば全部
    assert planning.ration(5000, [(0, 1000, "general"), (1, 20, "owners")], persons) == {
        0: 1000,
        1: 20,
    }


def test_allocator_serves_priority_then_state_then_households_then_exports():
    tiers = [planning.EXPORTS, planning.HOUSEHOLDS, planning.STATE, planning.PRIORITY]
    layers = [None, "general", None, None]
    allocate = planning.allocator(tiers, layers, {"general": 10})
    side = [(0, 100, 0), (1, 100, 0), (2, 100, 0), (3, 100, 0)]
    assert {i: q for i, q in allocate(250, side).items() if q} == {3: 100, 2: 100, 1: 50}
    # 板寄せに入れても同じ（公定価格で値幅 0）
    buys = [auction.Order(100, 1000) for _ in range(4)]
    result = auction.clear(
        buys, [auction.Order(250, 0)], 1000, bounds=(1000, 1000), allocate_buys=allocate
    )
    assert result.price == 1000 and result.bought == [0, 50, 100, 100]


def test_planned_market_clears_at_the_official_prices(game, base):
    world = copy.deepcopy(base)
    island = island_of(world, "planned")
    prices = planning.official(island)
    assert prices
    for record in island.markets:
        if record.good in prices and record.volume > 0:
            assert record.price == prices[record.good], record.good
    state = planning.state_of(island)
    assert state["goals"], "生産目標がない"
    assert "plan.queue" in island.stats and "plan.forced_saving" in island.stats


def test_targets_follow_demand_and_capacity(game, base):
    world = copy.deepcopy(base)
    island = island_of(world, "planned")
    config = game.config
    state = planning.state_of(island)
    good = next(g for g in state["goals"] if planning.capacities(island, game.defs, config).get(g))
    history = state["demand"][good]
    markup = config.get("planning.target_markup")
    assert state["goals"][good] == int(sum(history) / len(history) * (1 + markup))
    f = next(
        f
        for f in island.facilities
        if f.built and f.owner == OWNER_STATE and good in fac.outputs_of(game.defs, f)
    )
    island.scratch.pop("plan_capacity", None)
    goal = planning.target(island, f, game.defs, config)
    assert goal is not None and goal >= 0


def test_plan_orders_check_and_log(game, base):
    world = copy.deepcopy(base)
    market = island_of(world, "market")
    planned = island_of(world, "planned")
    mixed = island_of(world, "mixed")
    defs = game.defs
    ctx = context(game, world)
    with pytest.raises(OrderFailed) as failed:
        plan_orders.check_official_price(market, {"good": "food", "price": 10}, defs)
    assert failed.value.reason == "reason_not_planned"
    plan_orders.check_official_price(planned, {"good": "food", "price": 10}, defs)
    cost = planning.solve_costs(planned, defs, game.config)["food"]
    plan_orders.set_official_price(planned, {"good": "food", "price": cost * 3}, ctx)
    assert planning.official(planned)["food"] == cost * 3
    planning.review(planned, defs, game.config, ctx.turn)
    assert planning.official(planned)["food"] == cost * 3  # 命令で決めた値段は見直しで変えない
    plan_orders.set_official_price(planned, {"good": "food", "price": 0}, ctx)
    assert planning.official(planned)["food"] == cost * 3  # 上書きをやめても次の確かめまで据え置き
    planning.review(planned, defs, game.config, ctx.turn)
    assert planning.official(planned)["food"] == cost  # 幅を超えて原価より高いので改める
    with pytest.raises(OrderFailed) as unknown:
        plan_orders.check_priority(planned, {"industries": ["magic"]}, defs)
    assert unknown.value.reason == "reason_unknown_industry"
    chosen = defs.industries()[: game.config.get("planning.max_priority") + 1]
    with pytest.raises(OrderFailed):
        plan_orders.set_priority(planned, {"industries": chosen}, ctx)
    plan_orders.set_priority(planned, {"industries": chosen[:2]}, ctx)
    assert planning.priority_industries(planned) == chosen[:2]
    with pytest.raises(OrderFailed) as floor:
        plan_orders.check_price_floor(market, {"good": "grain", "price": 100}, defs)
    assert floor.value.reason == "reason_price_controls_forbidden"
    plan_orders.check_price_floor(mixed, {"good": "grain", "price": 100}, defs)
    plan_orders.set_price_floor(mixed, {"good": "grain", "price": 100}, ctx)
    assert mixed.policy.price_floor == {"grain": 100}
    plan_orders.set_price_floor(mixed, {"good": "grain", "price": 0}, ctx)
    assert mixed.policy.price_floor == {}
    # 上限より高い下限・下限より安い上限は出せない（両方あると下限が勝ち、上限が効かない）
    mixed.policy.price_cap["grain"] = 100
    with pytest.raises(OrderFailed) as above:
        plan_orders.check_price_floor(mixed, {"good": "grain", "price": 101}, defs)
    assert above.value.reason == "reason_floor_above_cap" and above.value.args_["cap"] == 100
    plan_orders.check_price_floor(mixed, {"good": "grain", "price": 100}, defs)  # 同じ値はよい
    plan_orders.check_price_floor(mixed, {"good": "grain", "price": 0}, defs)  # なくすのはよい
    mixed.policy.price_cap.clear()
    mixed.policy.price_floor["grain"] = 100
    with pytest.raises(OrderFailed) as below:
        market_mod.check_price_cap(mixed, {"good": "grain", "price": 99}, defs)
    assert below.value.reason == "reason_cap_below_floor" and below.value.args_["floor"] == 100
    market_mod.check_price_cap(mixed, {"good": "grain", "price": 0}, defs)
    mixed.policy.price_floor.clear()
    # 体制を変えた後に残った下限は効かないので、上限を止めない。0 で消すのは体制によらず通る
    market.policy.price_floor["electricity"] = 100
    market_mod.check_price_cap(market, {"good": "electricity", "price": 50}, defs)
    plan_orders.check_price_floor(market, {"good": "electricity", "price": 0}, defs)
    market.policy.price_floor.clear()
    for island in (planned, mixed):
        logs_ok(game, island)


def test_priority_industries_come_first_but_get_no_build_or_experience_multiplier(game, base):
    """重点産業は割当の先頭になるだけで、工期と経験の伸びの倍率は付かない（2026-11-01、PL-22・PL-30。
    前の仮の倍率は、資材を先に回す割当と二重に得をしていた）。"""
    world = copy.deepcopy(base)
    planned = island_of(world, "planned")
    defs = game.defs
    found = politics.traits(planned, defs)
    assert "priority_build_turns" not in found and "priority_experience" not in found
    factory = next(
        f
        for f in planned.facilities
        if f.owner == OWNER_STATE and fac.recipe_of(defs, f).get("industry")
    )
    industry = fac.recipe_of(defs, factory).get("industry")
    before = planning.build_factor(planned, defs)
    plan_orders.set_priority(planned, {"industries": [industry]}, context(game, world))
    assert planning.is_priority(planned, defs, factory)  # 割当の先頭
    assert planning.build_factor(planned, defs) == before == found.get("works_turns", 1.0)
    assert not hasattr(planning, "experience_factor")
    # 同じ優先度の工事の中では、重点産業の工事が番号の大きくても先に資材と公共事業費を受け取る
    ctx = context(game, world)
    level = fac.priority_of(defs, game.config, dataclasses.replace(factory, priority=None))

    def site(kind, number):
        recipe = fac.default_recipe(defs, kind) or next(iter(defs.facilities[kind]["recipes"]))
        return dataclasses.replace(
            factory, id=number, kind=kind, recipe=recipe, built=False, priority=level
        )

    first = next(
        f
        for k, d in sorted(defs.facilities.items())
        if d.get("construction") and d.get("recipes")
        for f in [site(k, 10**6)]
        if fac.recipe_of(defs, f).get("industry") not in (None, industry)
    )
    later = site(factory.kind, 10**6 + 1)
    planned.facilities += [first, later]
    order = [f.id for f in market_mod.Market._sites(planned, ctx) if f.id >= 10**6]
    assert order == [later.id, first.id]


def test_official_prices_stay_unless_the_gap_passes_the_band(game, base):
    """公定価格（卸の値段）は原則据え置き: 原価との差が幅の中なら確かめで変えず、幅を超えた財だけ
    原価に改める。据え置く財（既定は食料）も卸の値段は改め、小売の値段だけを据え置く（PL-60）。"""
    world = copy.deepcopy(base)
    island = island_of(world, "planned")
    defs, config = game.defs, game.config
    band, held = planning.rules(island, config)
    assert band == config.get("planning.review_band") and "grain" in held and "coal" not in held
    costs = planning.solve_costs(island, defs, config)
    state = planning.state_of(island)
    inside = round(costs["coal"] * (1 + band / 2))  # 幅の中
    state["prices"].update(
        coal=inside,
        steel=round(costs["steel"] * (1 + band * 2)),  # 幅を超えて高い
        wood=round(costs["wood"] * (1 - band * 2)),  # 幅を超えて安い
        grain=round(costs["grain"] * (1 - band * 2)),  # 据え置く財も卸の値段は改める
        fish=round(costs["fish"] * (1 + band * 2)),
    )
    assert planning.is_dual(island)
    grain = planning.retail_price(island, config, "grain")
    revised = planning.review(island, defs, config, world.turn)
    costs = state["costs"]
    prices = planning.official(island)
    assert prices["coal"] == inside
    assert prices["steel"] == costs["steel"] and prices["wood"] == costs["wood"]
    assert prices["grain"] == costs["grain"] and prices["fish"] == costs["fish"]
    assert planning.retail_price(island, config, "grain") == grain  # 小売は据え置く
    assert {"steel", "wood", "fish", "grain"} <= set(revised) and "coal" not in revised
    assert state["review"] == world.turn + config.get("planning.review_turns")
    assert island.log[-1].kind == "official_prices_revised"
    logs_ok(game, island)


def test_official_price_reform_and_rules_orders(game, base):
    world = copy.deepcopy(base)
    planned = island_of(world, "planned")
    market = island_of(world, "market")
    defs, config = game.defs, game.config
    ctx = context(game, world)
    with pytest.raises(OrderFailed) as failed:
        plan_orders.check_goods(market, {"goods": []}, defs)
    assert failed.value.reason == "reason_not_planned"
    with pytest.raises(OrderFailed) as unknown:
        plan_orders.check_goods(planned, {"held": ["magic"]}, defs)
    assert unknown.value.reason == "reason_unknown_good"
    # 決まり: 幅と据え置く財
    plan_orders.set_rules(planned, {"band": 5, "held": ["electricity", "grain"]}, ctx)
    assert planning.rules(planned, config) == (0.05, ["electricity", "grain"])
    plan_orders.set_rules(planned, {"band": 30}, ctx)
    assert planning.rules(planned, config) == (0.3, ["electricity", "grain"])
    # 改定: 名指しした財を今の原価に改め、上書きもやめる。空なら上書きしていない財すべて
    costs = planning.solve_costs(planned, defs, config)
    state = planning.state_of(planned)
    state["prices"]["coal"] = costs["coal"] * 2
    plan_orders.set_official_price(planned, {"good": "steel", "price": costs["steel"] * 2}, ctx)
    plan_orders.review_official_prices(planned, {"goods": ["steel"]}, ctx)
    assert planning.official(planned)["steel"] == state["costs"]["steel"]
    assert (
        "steel" not in state["manual"]
        and planned.economy.prices["steel"] == state["costs"]["steel"]
    )
    assert planning.official(planned)["coal"] == costs["coal"] * 2  # 名指ししていない
    plan_orders.set_official_price(planned, {"good": "food", "price": 7}, ctx)
    plan_orders.review_official_prices(planned, {}, ctx)
    assert planning.official(planned)["coal"] == state["costs"]["coal"]
    assert planning.official(planned)["food"] == 7  # 上書きした財は、名指ししなければそのまま
    assert planned.log[-1].kind == "official_prices_reformed"
    assert defs.orders["review_official_prices"].get("parliament") == "majority"
    logs_ok(game, planned)


def test_held_goods_below_cost_are_subsidized(game, base):
    """据え置く財の小売が卸の値段より安いと、家計への売りにだけ価格の補助が付く（PL-60）: 売り手は
    卸の値段を受け取り（独立採算の施設には国庫から補助を払う）、家計は小売の値段で払い、施設どうしの
    売りは卸の値段のまま。帳簿は崩れない。"""
    world = copy.deepcopy(base)
    island = island_of(world, "planned")
    defs, config = game.defs, game.config
    state = planning.state_of(island)
    whole = planning.official(island)["grain"]
    low = max(1, whole // 2)
    state[planning.RETAIL]["grain"] = low
    assert planning.rate_of(island, config, "grain") < 0
    farms = [
        f
        for f in island.facilities
        if f.built and "grain" in fac.outputs_of(defs, f) and f.owner == OWNER_STATE
    ]
    assert farms
    # 国営の穀物の農場をみな独立採算にして、国庫から現金で払うのを確かめる（1 つだけだと、家計が
    # その農場から買うかは道筋しだいで、家計に売らなかったターンは補助が付かない。W-284 で施設の
    # 工事が業者に回ると、家計はほかの農場から買った）
    open_books(island)
    for farm in farms:
        where = {"x": farm.x, "y": farm.y, "accounting": ACCOUNTING_SELF}
        accounts_stage.set_accounting(island, where, context(game, world))
    books_ok(game, island)
    seen = []
    run(game, world, 3, lambda w: seen.append(dict(island.stats)))
    assert planning.retail_price(island, config, "grain") == low  # 小売は据え置いたまま
    assert any(r.get("plan.subsidy", 0) > 0 for r in seen)
    assert all(r.get("plan.subsidy_unpaid", 0) == 0 for r in seen)
    assert any(r.get("fiscal.out.subsidy", 0) > 0 for r in seen)  # 独立採算の施設へ現金で
    logs_ok(game, island)


def test_turnover_tax_and_price_subsidy_net_out(game, base):
    """取引税（小売 − 卸 がプラス）は約定のときに国庫へ、価格の補助（マイナス）は市場の段の終わりに
    取引税と差し引いて払う。計画経済の島は消費税をかけず、ほかの財の小売は卸 ×（1 ＋ 消費税の
    率）。"""
    world = copy.deepcopy(base)
    island = island_of(world, "planned")
    config = game.config
    tax = island.policy.consumption_tax
    whole = planning.official(island)["coal"]
    assert planning.retail_price(island, config, "coal") == whole + whole * tax // 10000
    assert abs(planning.rate_of(island, config, "coal") - tax) <= 1
    seen = []
    run(game, world, 2, lambda w: seen.append(dict(island.stats)))
    assert all(r.get("plan.turnover_tax", 0) > 0 for r in seen)
    market = island_of(world, "market")
    assert planning.rate_of(market, config, "grain") == market.policy.consumption_tax
    assert "plan.turnover_tax" not in market.stats


def test_unpaid_price_subsidy_is_carried_and_paid_first(game, base):
    """国庫で払いきれない価格の補助は売り手への国の未払いにして持ち越し（表の 2-1）、次のターンの
    予算の見積もりと国債の発行の見込みに入れて先に払う。国債が売れず引き受けもない間だけ、売った
    施設の赤字にする。"""
    world = copy.deepcopy(base)
    island = island_of(world, "planned")
    config = game.config
    farm = next(
        f
        for f in island.facilities
        if f.built and f.owner == OWNER_STATE and f.accounting == ACCOUNTING_SELF
    )
    key = f"fac:{farm.id}|{farm.id}"
    island.scratch[planning.GAP] = {"tax": 0, "owed": {key: 10**15}}
    planning.pay_price_subsidies(island, config, world.turn)
    owed = planning.owed_total(island)
    assert 0 < owed <= 10**15
    assert island.log[-1].kind in ("plan_subsidy_short", "plan_subsidy_over")
    assert any(e.kind == "plan_subsidy_short" for e in island.log)
    from hakoniwa_core.modules.bonds import Bonds

    ctx = context(game, world)
    need = Bonds.treasury_need(island, ctx, {})
    assert need >= owed
    # 締め出しの間は持ち越さず、売った施設の赤字にする
    island.economy.finance["default_turn"] = world.turn
    island.policy.bond_unsold = ""
    island.scratch[planning.GAP] = {"tax": 0, "owed": {key: 10**15}}
    planning.pay_price_subsidies(island, config, world.turn)
    assert planning.owed_total(island) == 0
    assert any(e.kind == "plan_subsidy_lost" for e in island.log)
    logs_ok(game, island)


def test_carried_price_subsidy_is_dropped_when_the_seller_moves_to_the_treasury(game, base):
    """持ち越した価格の補助は、売った施設が国庫直轄に替わっていれば払わずに消す（国が国に払う分。前は、
    閉じた施設の口座に払っていた。FX-116、W-411）。"""
    world = copy.deepcopy(base)
    island = island_of(world, "planned")
    farm = next(
        f
        for f in island.facilities
        if f.built and f.owner == OWNER_STATE and f.accounting == ACCOUNTING_SELF
    )
    entity = f"fac:{farm.id}"
    island.ext[planning.KEY][planning.OWED] = {f"{entity}|{farm.id}": 1_000}
    farm.accounting = ACCOUNTING_TREASURY
    before = ledger.money(island, entity), ledger.money(island, ledger.GOV)
    planning.pay_price_subsidies(island, game.config, world.turn)
    assert (ledger.money(island, entity), ledger.money(island, ledger.GOV)) == before
    assert planning.owed_total(island) == 0


def test_retail_price_order(game, base):
    """小売の値段の上書き（set_retail_price）: 卸の値段 × planning.retail.floor より安くはできず、
    0 で上書きをやめる。据え置く財の小売を上げるときだけ議会の採決が要る。"""
    world = copy.deepcopy(base)
    island = island_of(world, "planned")
    config = game.config
    ctx = context(game, world)
    whole = planning.official(island)["steel"]
    floor = planning.retail_floor(island, config, "steel")
    with pytest.raises(OrderFailed) as low:
        plan_orders.set_retail_price(island, {"good": "steel", "price": floor - 1}, ctx)
    assert low.value.reason == "reason_retail_below_floor"
    plan_orders.set_retail_price(island, {"good": "steel", "price": whole}, ctx)
    assert planning.retail_price(island, config, "steel") == whole
    assert planning.rate_of(island, config, "steel") == 0
    plan_orders.set_retail_price(island, {"good": "steel", "price": 0}, ctx)
    assert planning.retail_price(island, config, "steel") == planning.taxed(island, whole)
    grain = planning.retail_price(island, config, "grain")
    assert plan_orders.raises_held_retail(island, {"good": "grain", "price": grain + 1}, config)
    assert not plan_orders.raises_held_retail(island, {"good": "grain", "price": grain}, config)
    assert not plan_orders.raises_held_retail(island, {"good": "steel", "price": whole * 2}, config)
    # 卸だけが上がり続けても、小売は卸の 1 割より下げない（家計の注文の率と食い違わせない）
    state = planning.state_of(island)
    state[planning.RETAIL]["grain"] = 1
    whole_grain = planning.official(island)["grain"]
    assert planning.retail_price(island, config, "grain") >= whole_grain // 10
    assert planning.rate_of(island, config, "grain") >= planning.SAFE_RATE
    state[planning.RETAIL]["grain"] = grain
    # 改定で据え置く財を名指しすると、小売も卸 ×（1 ＋ 標準の率）に改める
    plan_orders.review_official_prices(island, {"goods": ["grain"]}, ctx)
    cost = planning.official(island)["grain"]
    assert planning.retail_price(island, config, "grain") == planning.taxed(island, cost)
    logs_ok(game, island)


def test_old_planned_islands_move_to_dual_prices(game, base):
    """前の版の計画経済の島（二重の値段の前）は、家計の払う額が変わらない値段で始める: 小売 ＝ 公定
    価格 ×（1 ＋ 消費税の率）、据え置く財の卸 ＝ 原価（前の補助を足した額）。"""
    world = copy.deepcopy(base)
    island = island_of(world, "planned")
    config = game.config
    state = planning.state_of(island)
    for key in (planning.DUAL, planning.RETAIL, planning.RETAIL_MANUAL, "started"):
        state.pop(key, None)
    cost = state["costs"]["grain"]
    state["prices"]["grain"] = max(1, cost // 2)
    old = state["prices"]["grain"]
    state["review"] = world.turn + 100  # 確かめのターンにしない
    planning.prepare(island, game.defs, config, world.turn)
    assert planning.is_dual(island)
    assert planning.official(island)["grain"] >= cost
    assert planning.retail_price(island, config, "grain") == planning.taxed(island, old)


def test_price_floor_keeps_the_market_price_up(game, base):
    world = copy.deepcopy(base)
    island = island_of(world, "mixed")
    good = "grain"
    price = next(r.price for r in island.markets if r.good == good)
    island.policy.price_floor[good] = price * 3
    run(game, world, 2)
    now = next(r.price for r in island.markets if r.good == good)
    assert now >= price * 3


@pytest.fixture
def price_cap_case(game):
    world = generate_world(1, 3, game.config, game.defs)
    island = island_of(world, "mixed")
    f = next(f for f in island.facilities if f.kind == "lumber_camp")
    f.economy["wage"] = game.config.get("labor.initial_wage")
    return world, island, f


@pytest.mark.parametrize("accounting", [ACCOUNTING_SELF, ACCOUNTING_TREASURY])
def test_price_cap_sells_facility_stock_below_cost(game, price_cap_case, accounting):
    """費用を割る上限でも、施設が持つ木材は上限で約定する。"""
    from hakoniwa_core import stock
    from hakoniwa_core.economy.prices import unit_floor

    world, island, f = price_cap_case
    island.facilities = [f]
    f.accounting = accounting
    ctx = context(game, world)
    floor = unit_floor(
        game.defs, game.config, f, "wood", island.economy.prices, f.economy["wage"], 0
    )
    cap = max(1, floor // 2)
    island.policy.price_cap["wood"] = cap
    island.economy.prices["wood"] = cap
    stock.add(f.stock, "wood", 10 * QUANTITY_SCALE, ctx.turn, game.defs.goods)
    books = {}
    market_mod.Market()._facility_orders(island, ctx, books, {})
    book = books["wood"]
    buy = auction.Order(20 * QUANTITY_SCALE, cap)
    book.buys.append((buy, market_mod.Party("test", "gov", market_mod.Payer("gov"), 0, 0)))
    bounds, _ = market_mod.Market._limits(island, ctx, "wood", book, {}, {})
    result = auction.clear([buy], [o for o, _ in book.sells], cap, bounds=bounds)
    assert result.volume > 0 and result.price == cap
    assert all(o.limit <= cap for o, _ in book.sells if o.limit is not None)
    # 作り方に使わない残品も、費用の下限を上限より優先しない。
    farm = dataclasses.replace(
        f, kind="farm", recipe="cotton", stock={}, economy={"wage": f.economy["wage"]}
    )
    island.facilities = [farm]
    island.policy.price_cap["grain"] = island.economy.prices["grain"] = 1
    stock.add(farm.stock, "grain", QUANTITY_SCALE, ctx.turn, game.defs.goods)
    books = {}
    market_mod.Market()._facility_orders(island, ctx, books, {})
    assert all(o.limit <= 1 for o, _ in books["grain"].sells if o.limit is not None)


@pytest.mark.parametrize(
    "owner,accounting",
    [
        (OWNER_PRIVATE, ACCOUNTING_SELF),
        (OWNER_STATE, ACCOUNTING_SELF),
        (OWNER_STATE, ACCOUNTING_TREASURY),
    ],
)
def test_price_cap_lowers_only_self_financing_targets(game, price_cap_case, owner, accounting):
    """売り切れて需要があっても独立採算は減産し、国庫直轄は作り続ける。"""
    world, island, f = price_cap_case
    f.owner, f.accounting = owner, accounting
    f.economy["target"] = fac.FULL
    full = fac.outputs_of(game.defs, f)["wood"]
    island.policy.price_cap["wood"] = island.economy.prices["wood"] = 1
    island.markets = [MarketRecord("wood", 1, full, full * 2, full)]
    f.economy["sales"] = {"wood": [full, full, 0]}
    targets = []
    for _ in range(6):
        before = f.economy["target"]
        after = market_mod.operating_target(island, f, context(game, world))
        assert abs(after - before) <= round(
            game.config.get("market.max_target_change") * fac.FULL + 0.5
        )
        f.economy["target"] = after
        targets.append(after)
    if accounting == ACCOUNTING_SELF:
        assert targets[0] < fac.FULL and targets[-1] == 0
    else:
        assert targets[-1] > 0


def test_price_cap_removal_restarts_production(game, price_cap_case):
    world, island, f = price_cap_case
    f.economy.update(target=0, expected={"wood": 0}, sales={})
    f.stock.clear()
    island.policy.price_cap["wood"] = island.economy.prices["wood"] = 1
    island.markets = [MarketRecord("wood", 1, 0, 100 * QUANTITY_SCALE, 0)]
    ctx = context(game, world)
    assert market_mod.operating_target(island, f, ctx) == 0
    island.policy.price_cap.clear()
    assert market_mod.operating_target(island, f, ctx) > 0


def test_cost_floor_is_recorded_for_screens_only(game, price_cap_case):
    """操業目標の見直しは、産出物ごとの1単位の費用の下限（生産補助の後）を cost_floor に残す
    （画面の生産調整中のわけ W-250 に見せるだけ）。残した値は次の見直しの計算に使わない。"""
    from hakoniwa_core.economy import freight
    from hakoniwa_core.economy.prices import subsidized_floor

    world, island, f = price_cap_case
    ctx = context(game, world)
    island.policy.subsidies = [
        {"kind": "production", "good": "wood", "rate": 2500, "until": ctx.turn},
    ]
    full = fac.outputs_of(game.defs, f)["wood"]
    island.markets = [MarketRecord("wood", 100, full // 2, full // 2, full)]
    f.economy.update(target=fac.FULL, sales={"wood": [full, full // 2, 0]})
    before = copy.deepcopy(f.economy)
    first = market_mod.operating_target(island, f, ctx)
    rate = freight.facility_rates(island, game.defs, game.config).get(f.id, 0)
    prices, wage = island.economy.prices, f.economy["wage"]
    floor = subsidized_floor(
        island, game.defs, game.config, f, "wood", prices, wage, rate, ctx.turn
    )
    assert f.economy[market_mod.COST_FLOOR] == {"wood": floor}
    for recorded in ({"wood": 1}, {"wood": floor * 100}):
        f.economy = copy.deepcopy(before)
        f.economy[market_mod.COST_FLOOR] = recorded
        assert market_mod.operating_target(island, f, ctx) == first


def test_production_subsidy_lowers_seller_floor(game, price_cap_case):
    """品目とマスの補助率を合計し、期限切れ・救済・設備投資は数えない。"""
    from hakoniwa_core import stock
    from hakoniwa_core.economy.prices import subsidized_floor, unit_floor
    from hakoniwa_core.units import round_money

    world, island, f = price_cap_case
    ctx = context(game, world)
    prices = island.economy.prices
    wage = f.economy["wage"]
    floor = unit_floor(game.defs, game.config, f, "wood", prices, wage, 0)
    assert (
        subsidized_floor(island, game.defs, game.config, f, "wood", prices, wage, 0, ctx.turn)
        == floor
    )
    island.policy.subsidies = [
        {"kind": "production", "good": "wood", "rate": 2500, "until": ctx.turn},
        {"kind": "production", "x": f.x, "y": f.y, "rate": 2500, "until": ctx.turn + 1},
        {"kind": "production", "good": "wood", "rate": 9000, "until": ctx.turn - 1},
        {"kind": "production", "good": "steel", "rate": 9000, "until": ctx.turn},
        {"kind": "bailout", "x": f.x, "y": f.y, "rate": 9000, "until": ctx.turn},
        {"kind": "capital", "good": "wood", "rate": 9000, "until": ctx.turn},
    ]
    expected = round_money(floor / 1.5)
    assert (
        subsidized_floor(island, game.defs, game.config, f, "wood", prices, wage, 0, ctx.turn)
        == expected
    )
    island.facilities = [f]
    f.economy["ask"] = {"wood": 1}
    stock.add(f.stock, "wood", QUANTITY_SCALE, ctx.turn, game.defs.goods)
    books = {}
    market_mod.Market()._facility_orders(island, ctx, books, {})
    order, party = books["wood"].sells[0]
    assert order.limit == expected
    assert market_mod._lowest_ask(ctx, island, order, party, "wood") == expected
    # 補助で費用を回収できる上限なら、独立採算も需要に応じて再開する。
    island.policy.price_cap["wood"] = prices["wood"] = expected + 1
    f.stock.clear()
    f.economy.update(target=0, expected={"wood": 0}, sales={})
    island.markets = [MarketRecord("wood", expected + 1, 0, 10 * QUANTITY_SCALE, 0)]
    assert market_mod.operating_target(island, f, ctx) > 0


def test_production_subsidy_raises_power_fuel_bid(game):
    from hakoniwa_core.economy.prices import input_limit, production_subsidy_rate, variable_profit
    from hakoniwa_core.units import money_of, part

    world = generate_world(1, 3, game.config, game.defs)
    island = island_of(world, "mixed")
    f = next(f for f in island.facilities if f.kind == "thermal_power_plant")
    f.owner, f.accounting = OWNER_PRIVATE, ACCOUNTING_SELF
    # 売上の補助分が燃料の指値に現れるよう、賃金だけで売上を使い切らない条件にする。
    f.economy["wage"] = game.config.get("labor.initial_wage") // 100
    prices = island.economy.prices
    prices["electricity"] = 1000
    ctx = context(game, world)
    wage = f.economy["wage"]
    plain = input_limit(game.defs, game.config, f, "coal", prices, wage, 0)
    island.policy.subsidies = [
        {"kind": "production", "good": "electricity", "rate": 10000, "until": ctx.turn}
    ]
    subsidy = production_subsidy_rate(island, game.defs, game.config, f, ctx.turn)
    limit = input_limit(game.defs, game.config, f, "coal", prices, wage, 0, subsidy=subsidy)
    assert limit > plain
    revenue = money_of(prices["electricity"], fac.outputs_of(game.defs, f)["electricity"])
    assert variable_profit(game.defs, game.config, f, prices, wage, 0, subsidy) == variable_profit(
        game.defs, game.config, f, prices, wage, 0
    ) + part(revenue, subsidy)
    island.facilities = [f]
    f.stock.clear()
    books = {}
    market_mod.Market()._facility_orders(island, ctx, books, {})
    assert market_mod.Market._bid(ctx, f, "coal", prices, 0, subsidy=subsidy)[1] == limit
    # 品切れが続けば、通常の市場入口でも補助込みの買い上がり余地を使う。
    f.economy["short"] = {"coal": "price"}
    f.economy[market_mod.BIDS] = {"turn": ctx.turn - 1, "limits": {"coal": limit}}
    books = {}
    market_mod.Market()._facility_orders(island, ctx, books, {})
    assert max(o.limit for o, _ in books["coal"].buys) > plain


def test_half_price_plan_queues_and_saves_but_keeps_producing(game, base):
    """揺さぶり: 計画経済の島で消費財の公定価格を原価の半分にすると、行列と強制貯蓄は増えるが、
    生産は止まらない。"""
    world = copy.deepcopy(base)
    island = island_of(world, "planned")
    control = copy.deepcopy(world)
    goods = [g for g in ("food", "clothing", "consumer_goods") if g in planning.official(island)]
    half = {g: max(1, planning.official(island)[g] // 2) for g in goods}

    def extra(i):
        if i.id == island.id and world.turn == BASE_TURNS:
            return [("set_official_price", {"good": g, "price": p}) for g, p in half.items()]
        return []

    shocked, normal = [], []

    def keep(rows, i):
        # 公定価格を半分にした財の行列と強制貯蓄（plan.queue・plan.forced_saving は全部の財の合計
        # なので、行列の多い建材・サービス・小売りの揺れに埋もれることがある。2026-12-05）
        queues = planning.state_of(i).get("queues", {})
        unmet = i.scratch.get(planning.UNMET, {})
        prices = planning.official(i)
        rows.append(
            {
                **i.stats,
                "queue.halved": sum(queues.get(g, 0) for g in goods),
                "forced.halved": sum(prices.get(g, 0) * unmet.get(g, 0) for g in goods),
            }
        )

    run(game, world, 36, lambda w: keep(shocked, island), extra)
    run(game, control, 36, lambda w: keep(normal, control.islands[island.id]))
    assert all(planning.official(island)[g] == p for g, p in half.items())

    def mean(rows, key):
        return sum(r.get(key, 0) for r in rows[-24:]) / 24

    assert mean(shocked, "queue.halved") > mean(normal, "queue.halved")
    assert mean(shocked, "forced.halved") > mean(normal, "forced.halved")
    for g in goods:
        assert mean(shocked, f"production.{g}") > 0
    assert all(r.get("gdp", 0) > 0 for r in shocked)
    assert not {e.kind for e in island.log} & {"facility_bankrupt", "facility_closing"}


def test_planned_trade_is_a_state_monopoly(game, base):
    world = copy.deepcopy(base)
    run(game, world, 12)
    island = island_of(world, "planned")
    assert ledger.money(island, ledger.GOV) is not None
    # 計画経済の島の商社は国営で、島の市場には公定価格でしか売らない
    from hakoniwa_core.trade import is_trader

    traders = [f for f in island.facilities if is_trader(game.config, f)]
    assert traders and all(f.owner == OWNER_STATE for f in traders)


def test_planned_traders_export_unsold_goods_whatever_the_price(game, base):
    from hakoniwa_core.trade import traders as trade_traders
    from hakoniwa_core.trade import traders_of

    world = copy.deepcopy(base)
    island = island_of(world, "planned")
    found = trade_traders.prospects(island, game.defs, game.config)
    prices = island.economy.prices
    # 公定価格が圏で売れる値段より高く、値段で見ると輸出しない物
    good = next(
        g
        for g, p in sorted(found.items())
        if p.export_bloc is not None and not trade_traders.exportable(p, prices.get(g, 0))
    )
    sellers = traders_of(island, game.config)
    assert sellers
    for f in sellers:
        trade_traders.goods_of(f).pop(good, None)
    island.markets = [m for m in island.markets if m.good != good]
    island.markets.append(
        MarketRecord(good=good, price=prices[good], volume=0, demand=0, supply=5000)
    )
    # 売りはどれも島の売り手のもの（海外の商人と商社の売りはない）とする
    island.scratch.get(trade_traders.FOREIGN_SUPPLY, {}).pop(good, None)
    trade_traders.update_targets(island, game.defs, game.config, {}, {})
    # 国内で売れ残った物は、値段によらず輸出の向きにする（ボーキサイトの島の製錬所が動くように）
    items = [trade_traders.goods_of(f).get(good) for f in sellers]
    assert any(item and item.get("dir") == trade_traders.EXPORT for item in items), good


def test_planned_traders_export_only_what_the_bloc_takes(game, base):
    """計画経済の島の商社が輸出を狙う量は、圏で売れる量（売れた量と圏の買えなかった量の分け前）まで
    で、島の売れ残りを輸出する商社で分けた分を超えない（タブ 9 FX-54。売れ残りをぜんぶ狙うと、圏に
    買い手のない物に扱える重さと預金を使い切っていた）。"""
    from hakoniwa_core.trade import traders as trade_traders
    from hakoniwa_core.trade import traders_of

    world = copy.deepcopy(base)
    island = island_of(world, "planned")
    found = trade_traders.prospects(island, game.defs, game.config)
    prices = island.economy.prices
    good, p = next(
        (g, p)
        for g, p in sorted(found.items())
        if p.export_bloc is not None and not trade_traders.exportable(p, prices.get(g, 0))
    )
    sellers = traders_of(island, game.config)
    unsold = 500 * QUANTITY_SCALE

    def targets(unmet: int) -> int:
        for f in sellers:
            trade_traders.goods_of(f).pop(good, None)
        island.markets = [m for m in island.markets if m.good != good]
        island.markets.append(
            MarketRecord(good=good, price=prices[good], volume=0, demand=0, supply=unsold)
        )
        island.scratch.get(trade_traders.FOREIGN_SUPPLY, {}).pop(good, None)
        key = (p.export_bloc, good)
        trade_traders.update_targets(island, game.defs, game.config, {key: unmet}, {key: 1})
        items = [trade_traders.goods_of(f).get(good) or {} for f in sellers]
        assert any(item.get("dir") == trade_traders.EXPORT for item in items)
        return sum(item.get("x", 0) for item in items if item.get("dir") == trade_traders.EXPORT)

    assert targets(0) < unsold // 10  # 圏で買い手がいなければ、試しの量だけ
    assert targets(30 * QUANTITY_SCALE) <= 30 * QUANTITY_SCALE * len(
        sellers
    )  # 圏の買えなかった量まで
    assert targets(10 * unsold) <= unsold  # 売れ残りより多くは狙わない


def test_planned_traders_sell_at_the_bloc_price(game, base):
    """計画経済の島の商社の売りの指値は、圏の公定の値段か、なければ圏の今の値段（タブ 9 FX-58。
    指値なしで売ると、買いが値幅の上端にそろう圏で値段だけを毎ターン値幅ずつ下げ、圏の石炭の値段が
    作る費用の 1/15 まで崩れた）。"""
    from hakoniwa_core import stock
    from hakoniwa_core.modules import trade as trade_stage
    from hakoniwa_core.trade import blocs, traders_of
    from hakoniwa_core.trade import traders as trade_traders
    from tests.core.test_trade import _context

    world = copy.deepcopy(base)
    island = island_of(world, "planned")
    [bloc] = blocs.member_of(world, island.id)
    good = "coal"
    # 圏の今の値段を決めておく（圏に買い手がいなくなると圏の値段は消える。30 ターン後の世界に石炭の
    # 買い手がいるかに頼らない）
    bloc["prices"][good] = 500
    [f, *_] = traders_of(island, game.config)
    item = trade_traders.entry(f, good)
    item.update({"dir": trade_traders.EXPORT, "bx": bloc["id"], "x": 10 * QUANTITY_SCALE})
    stock.add(f.stock, good, 10 * QUANTITY_SCALE, world.turn, game.defs.goods)
    r = trade_stage._Round(world, _context(game, world))
    members = [m for m in bloc["members"] if m in r.islands]
    _, sells, _, asks = r._bloc_orders(bloc, members, good, {}, {})
    [order] = [o for o, a in zip(sells, asks, strict=True) if a.facility is f]
    assert order.limit == blocs.reference(world, bloc, good) == 500
    bloc.setdefault("fixed", {})[good] = 1234
    _, sells, _, asks = r._bloc_orders(bloc, members, good, {}, {})
    [order] = [o for o, a in zip(sells, asks, strict=True) if a.facility is f]
    assert order.limit == 1234


def test_power_plant_selling_all_output_keeps_worker_shortage(game, monkeypatch):
    """人手が足りない発電所が全量売れたら、産出量の切り捨てで稼働率と理由を変えない。"""
    from hakoniwa_core import stock
    from hakoniwa_core.modules import production

    world = generate_world(1, 1, game.config, game.defs)
    island = world.islands[1]
    plant = next(f for f in island.facilities if f.kind == "thermal_power_plant")
    plant.owner, plant.accounting = OWNER_PRIVATE, ACCOUNTING_SELF
    plant.workers = fac.workers_of(game.defs, plant) // 3 + 1
    plant.economy["target"] = fac.FULL
    stock.add(plant.stock, "coal", 100 * QUANTITY_SCALE, world.turn, game.defs.goods)
    island.policy.price_cap["electricity"] = 1  # 家計の買いが供給を超え、全量売れる

    def fractional_output(island, defs, config, f):
        f.economy["productivity"] = 1001

    monkeypatch.setattr(production.productivity, "update", fractional_output)
    expected = fac.labor_ratio(game.defs, plant)
    out = fac.scale(fac.recipe_of(game.defs, plant)["outputs"]["electricity"], 1001)
    assert fac.ratio(fac.scale(out, expected), out) < expected  # 元の逆算で1下がる条件
    production.Production().run_island(island, context(game, world, "production"))
    offered, sold, _ = plant.economy["sales"]["electricity"]
    assert offered == sold > 0
    assert island.stats["power.demand"] > island.stats["power.capacity"]
    assert plant.operating_rate == expected
    assert plant.status == "workers"


def test_price_search_without_sellers_stops_at_the_cap(game, price_cap_case):
    """買いたい人がいて売りに出る物がない月の値段の探り（_record）は、上限より上へ上げず、持ち越し
    の値段も上限に収める。上限が売り手の候補の値段より低ければ、始まりの1度だけ知らせる（不具合
    報告 #16: 魚の値段が上限 800 を見ずに 1 割ずつ上がり、1,065 になった）。"""
    world, island, f = price_cap_case
    island.facilities = [f]
    ctx = context(game, world)
    good = "wood"

    def search(price: int) -> int:
        island.markets = []
        island.economy.prices[good] = price
        island.scratch["wanted"] = {good: 100 * QUANTITY_SCALE}
        market_mod.Market._record(island, ctx, {}, {}, {})
        return island.economy.prices[good]

    rates = {}
    lowest = min(market_mod.Market._supply_floors(island, ctx, good, island.economy.prices, rates))
    low, cap = lowest // 2, lowest * 2 // 3
    # 上限がなければ、作り始める値段まで1ターンに値幅ずつ上がる（今までどおり）
    assert search(low) > low
    # 上限より上の持ち越しは上限に、上限の下からは上限まで
    island.policy.price_cap[good] = cap
    assert search(lowest * 3) == cap
    assert island.markets[-1].price == cap
    assert low < search(cap - 1) <= cap
    notices = [e for e in island.log if e.kind == "price_cap_no_sellers"]
    assert len(notices) == 1 and notices[0].args["cap"] == cap
    assert notices[0].args["lowest"] > cap
    text = format_log(game.defs, notices[0].kind, notices[0].args)
    assert "採算が合う売り手の候補がありません" in text
    # 上限をなくせば、また探りが上へ動き、知らせの印も消える
    island.policy.price_cap.clear()
    assert search(cap) > cap
    assert market_mod.NO_SELLERS not in island.economy.ext


def test_cap_and_floor_reasons_show_prices_per_shown_unit(game):
    """上限・下限の断りの文の値段は、命令の画面と同じ見せる単位で出す（公開世界 #34/16: 化学品の上限
    1 トン 10,000 の命令が「上限 250000 は下限 300000 より」と計算の単位のまま出た）。"""
    defs = game.defs
    scale = defs.display_scale("chemicals")
    assert scale > 1
    text = format_log(
        defs,
        "reason_cap_below_floor",
        {"good": "chemicals", "price": 10_000 * scale, "floor": 12_000 * scale},
    )
    assert "10,000" in text and "12,000" in text and str(10_000 * scale) not in text
    text = format_log(
        defs,
        "reason_floor_above_cap",
        {"good": "chemicals", "price": 12_000 * scale, "cap": 10_000 * scale},
    )
    assert "12,000" in text and "10,000" in text
