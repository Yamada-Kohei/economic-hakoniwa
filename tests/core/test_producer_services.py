"""企業向けサービスの事業所（W-341。設計書 17 生産者サービス。切り替え producer_services.enabled、
2026-12-30 に既定を入にした）。

入のとき、オフィス街の事業所が人月を島の同じ定価で売り、設備を持つ施設が、料金より多く直し代の浮く
分だけ設備の保守を頼む。国の施設の分は公共事業費から、民営の分は毎月の経費として払い、足りない月は、
手間の少ない段から先に全部の施設へ回す。
"""

from __future__ import annotations

import copy
from dataclasses import replace

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger, stock
from hakoniwa_core.config import default_config_path, load_config
from hakoniwa_core.dates import TURNS_PER_YEAR, world_calendar
from hakoniwa_core.defs import load_defs
from hakoniwa_core.economy import (
    books,
    companies,
    equipment,
    funds,
    owner_entity,
    payer_of,
    productivity,
)
from hakoniwa_core.economy import freight as freight_rates
from hakoniwa_core.economy import plan as planning
from hakoniwa_core.economy import producer_services as ps
from hakoniwa_core.economy.prices import initial_prices, subsidized_floor
from hakoniwa_core.economy.start import next_payments
from hakoniwa_core.game import Game
from hakoniwa_core.market import auction
from hakoniwa_core.modules import build_registry, firms, labor
from hakoniwa_core.modules import market as market_module
from hakoniwa_core.modules.firms import EntryExit
from hakoniwa_core.modules.market import (
    MISSED,
    SHORTAGE_SHARES,
    UPKEEP,
    Market,
    operating_target,
    shortage_shares,
)
from hakoniwa_core.state import (
    ACCOUNTING_SELF,
    OWNER_PRIVATE,
    OWNER_STATE,
    ZONE_NO_DEVELOPMENT,
    ZONE_NONE,
    ZONE_OFFICE,
    MarketRecord,
    OrderState,
)
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.trade import tradable_goods
from hakoniwa_core.turn import Engine
from hakoniwa_core.units import money_of, round_money
from tests.core.test_finance import context, island_of, run

GOOD, OFFICE = "business_services", "service_office"
WARMUP = 12  # 市場経済と混合経済の島に 1 つ目の事業所が建ち、動き出すまで


def _game(on: bool) -> Game:
    config = load_config(default_config_path())
    config.raw["producer_services"]["enabled"] = on
    defs = load_defs(config)
    registry = build_registry(defs)
    return Game(config, defs, registry, Engine(defs, config, registry), world_calendar(config))


@pytest.fixture(scope="module")
def game():
    return _game(True)


@pytest.fixture(scope="module")
def plain():
    return _game(False)


@pytest.fixture(scope="module")
def warmed(game):
    """標準の計画で WARMUP ターン回した3島（市場・混合・計画経済）。試験ごとに写して使う。"""
    world = generate_world(1, 3, game.config, game.defs)
    run(game, world, WARMUP)
    return world


@pytest.fixture
def world(warmed):
    return copy.deepcopy(warmed)


@pytest.fixture
def no_engineer_reference(game, monkeypatch):
    """技術者の賃金の目安（LB-52・FM-101）を切にする。技術者の賃金が目安よりずっと高い島での、事業所の
    賃金と料金の決まり（PS-06・PS-15）を見る試験に使う。目安が入のときの事業所の賃金と見積もりは
    test_engineer_pay.py で見る。"""
    monkeypatch.setitem(game.config.get("labor"), "engineer_pay_cap", False)
    monkeypatch.setitem(game.config.get("labor"), "engineer_pay_falls", False)
    monkeypatch.setitem(game.config.get("firms"), "entry_engineer_pay", False)


@pytest.fixture(scope="module")
def state_office(game, warmed):
    """計画経済の島で、国がオフィス街に命令で事業所を建てた世界。試験ごとに写して使う。"""
    world = copy.deepcopy(warmed)
    island = island_of(world, "planned")
    pos, _ = EntryExit()._site(island, context(game, world), OFFICE, "default")
    tile = island.tile(*pos)
    tile.zone = ZONE_OFFICE
    island.orders.append(
        OrderState(
            id=900, seq=900, kind="build", payload={"facility": OFFICE, "x": tile.x, "y": tile.y}
        )
    )
    run(game, world, 6)
    return world


def offices(island):
    return [f for f in island.facilities if f.kind == OFFICE and f.built]


def equipped(game, island, owner):
    """持ち主が owner の、設備を持って動いている施設。"""
    return [
        f
        for f in sorted(island.facilities, key=lambda f: f.id)
        if f.owner == owner and equipment.has_equipment(game.defs, game.config, f)
    ]


def nationalize(game, island):
    """設備を持つ施設をみな国の施設にする（同じ公共事業費から払う施設を増やす）。"""
    for f in equipped(game, island, OWNER_PRIVATE):
        if f.kind != OFFICE:
            f.owner = OWNER_STATE


def factory(island):
    """機械を設備に持つ民営の工場。"""
    return next(f for f in island.facilities if f.kind == "consumer_goods_factory" and f.built)


def wear_down(game, f, share):
    """設備の資材をみな定義の share の割合にする。"""
    kit = equipment.kit_of(game.defs, f)
    f.economy[equipment.EQUIPMENT] = {g: round(q * share) for g, q in kit.items() if q > 0}
    f.economy[equipment.CONDITION] = equipment._ratio(game.defs, f, f.economy[equipment.EQUIPMENT])


def upkeep_orders(game, world, island, hours=None):
    """市場の段と同じ順に、施設の売りの注文の後に保守の注文を出し、（売り, 買い）を返す。hours を
    渡すと、売りに出る人月（1000 分の 1）をその量にする。"""
    ctx = context(game, world)
    if hours is not None:
        for f in offices(island):
            f.stock[GOOD] = [[ctx.turn, hours // len(offices(island))]]
    market, table = Market(), {}
    rates = freight_rates.facility_rates(island, game.defs, game.config)
    market._facility_orders(island, ctx, table, rates)
    sells = table[GOOD].sells if GOOD in table else []
    offered = {GOOD: sum(order.quantity for order, _ in sells)}
    market._upkeep_orders(island, ctx, table, offered, {})
    return sells, [b for b in (table[GOOD].buys if GOOD in table else []) if b[1].kind == UPKEEP]


def first_steps(game, island):
    """直近の月に保守を頼んだ施設の、1 段目の手間（1000 分の 1 人月）。"""
    steps = game.config.get("producer_services.upkeep.steps")
    notes = {f.id: f.economy.get(ps.UPKEEP) for f in island.facilities}
    return {k: n["need"] * steps[0] / sum(steps) for k, n in notes.items() if n and n["asked"]}


def scarce_turn(game, world, island, monkeypatch, hours):
    """売りに出る人月（1000 分の 1）を hours にして、板寄せも支払いも本物の 1 ターンを回し、施設
    ごとの保守の記録を返す。"""
    usual = Market._facility_orders

    def orders(self, isl, ctx, *rest):
        if isl is island:
            (office,) = offices(isl)
            office.stock[GOOD] = [[ctx.turn, hours]]
        return usual(self, isl, ctx, *rest)

    monkeypatch.setattr(Market, "_facility_orders", orders)
    run(game, world, 1)
    notes = {f.id: f.economy.get(ps.UPKEEP) for f in island.facilities}
    return {k: n for k, n in notes.items() if n and n["asked"]}


# --- 切り替えと定義（PS-01〜PS-03） ----------------------------------------------------


def test_it_is_on_by_default():
    config = load_config(default_config_path())
    assert config.get("producer_services.enabled") is True
    defs = load_defs(config)
    assert GOOD in defs.goods and OFFICE in defs.facilities


def test_the_definitions_when_off(plain):
    config, defs = plain.config, plain.defs
    assert config.get("producer_services.enabled") is False
    assert GOOD not in defs.goods and OFFICE not in defs.facilities
    assert not ps.enabled(config) and ps.good_of(config) is None
    assert not ps.is_office(config, OFFICE)


def test_nothing_is_written_when_off(plain):
    world = generate_world(1, 3, plain.config, plain.defs)
    run(plain, world, 2)
    for island in world.islands.values():
        assert not [k for k in island.stats if k.startswith(("upkeep.", "producer_services."))]
        assert not [f for f in island.facilities if {ps.UPKEEP, ps.LEVELS} & set(f.economy)]


def test_the_good_cannot_be_kept_carried_or_traded(game, world):
    """ためておけず、家計は買わず、島の外へ出ず、荷として運ばない（運賃もかからない）。"""
    good = game.defs.goods[GOOD]
    assert good["shelf_life"] == 0 and good["on_site"] and not good.get("consumer")
    assert GOOD not in tradable_goods(game.defs)
    island = island_of(world, "market")
    (office,) = offices(island)
    power = game.config.get("power.good")
    assert freight_rates.facility_goods(game.defs, power, office) == []
    assert freight_rates.facility_rates(island, game.defs, game.config)[office.id] == 0


def test_the_office_hires_engineers_and_sells_their_months(game, world):
    """オフィス街に建ち、原料を買わず、技術者と一般の働き手を雇い、集まった人の分だけ人月を出す。"""
    office = game.defs.facilities[OFFICE]
    assert office["zone"] == ZONE_OFFICE and not office["recipes"]["default"]["inputs"]
    island = island_of(world, "market")
    (f,) = offices(island)
    assert 0 < fac.engineers_of(game.defs, f) < fac.workers_of(game.defs, f)
    record = next(m for m in island.markets if m.good == GOOD)
    full = fac.outputs_of(game.defs, f)[GOOD]
    assert record.supply == pytest.approx(fac.scale(full, f.operating_rate), rel=0.01) and full > 0


# --- 建つ・建て増す・閉じる（PS-04・PS-05・PS-14） ------------------------------------------


def test_private_offices_open_only_where_companies_may(world):
    for economy in ("market", "mixed"):
        (office,) = offices(island_of(world, economy))
        assert office.owner == OWNER_PRIVATE
        assert island_of(world, economy).tile(office.x, office.y).zone == ZONE_OFFICE
    assert offices(island_of(world, "planned")) == []


def test_a_new_office_takes_a_free_office_tile_then_open_land(game, world, monkeypatch):
    """空いたオフィス街、なければ首都に近い、用途の決まっていない人の住んでいない空き地。どちらも
    なければ no_office、通勤圏に雇える人がいなければ no_office_workers。"""
    island = island_of(world, "planned")
    ctx = context(game, world)
    taken = island.facilities_by_tile()

    def near(tile):
        return abs(tile.x - island.capital[0]) + abs(tile.y - island.capital[1])

    def site():
        return EntryExit()._site(island, ctx, OFFICE, "default")

    def hands(count):
        monkeypatch.setattr(EntryExit, "_idle_near", staticmethod(lambda *a, **k: count))

    hands(10**9)
    for tile in island.tiles:  # 空いたオフィス街がなければ、空き地に建つ
        if tile.zone == ZONE_OFFICE and (tile.x, tile.y) not in taken:
            tile.zone = ZONE_NONE
    pos, freight = site()
    first = island.tile(*pos)
    assert freight == 0 and first.zone == ZONE_NONE and first.population == 0
    land = [
        t
        for t in island.tiles
        if t.terrain == "plain" and t.zone == ZONE_NONE and (t.x, t.y) not in taken
    ]
    far = max((t for t in land if not t.population), key=near)
    assert near(far) > near(first)
    far.zone = ZONE_OFFICE  # 遠くても、空いたオフィス街が先
    assert site() == ((far.x, far.y), 0)
    hands(0)
    assert site() == "no_office_workers"
    for tile in island.tiles:
        if (tile.x, tile.y) not in taken:
            tile.zone = ZONE_NO_DEVELOPMENT
    assert site() == "no_office"


def _crowded(game, world):
    """1 つの事業所が全力で動いても、注文がその 3 倍ある月が続いた島。持ち主のお金は十分にある。"""
    island = island_of(world, "market")
    (office,) = offices(island)
    full = fac.outputs_of(game.defs, office)[GOOD]
    office.economy[MISSED] = [fac.FULL] * game.config.get("firms.invest_turns")
    office.economy.pop("entered", None)
    wear_down(game, office, 1.0)
    demand = island.economy.finance["demand"]
    demand[GOOD] = [full * 3] * len(demand[GOOD])
    ledger.pay(island, ledger.GOV, owner_entity(office), 10**8, "subsidy")
    return island, office, full


def test_the_company_expands_where_it_stands(game, world):
    """今ある会社が、今のマスで建て増す（オフィス街のマスを増やさない）。工事の間は、同じ合図で新しい
    会社は建たない。"""
    island, office, _ = _crowded(game, world)
    ctx = context(game, world)
    EntryExit()._invest(island, ctx)  # ほかの施設の回では見ない
    assert fac.pending_expansions(island, office) == 0
    EntryExit()._invest(island, ctx, offices=True)
    assert fac.pending_expansions(island, office) == 1
    site = next(f for f in island.facilities if f.kind == OFFICE and not f.built)
    assert not fac.on_map(site)  # 新しいマスは使わない
    EntryExit()._enter(island, ctx)
    assert len([f for f in island.facilities if f.kind == OFFICE]) == 2


def test_free_seats_next_door_keep_new_companies_out(game, world, monkeypatch):
    """今ある事業所が仕事不足で空けている席の分は、足りない量から引く（ほかの品と同じ決まり。タブ 5
    FM-91）。空いた席で足りる間は、新しい会社は建たない。"""
    island, office, full = _crowded(game, world)
    office.economy.pop(MISSED)  # 建て増しは見ない
    monkeypatch.setattr(firms, "private_allowed", lambda defs, island, kind: kind == OFFICE)
    finance = island.economy.finance
    months = game.config.get("firms.price_turns")
    finance["shortages"][GOOD] = [full] * months
    finance.setdefault("spare", {})[GOOD] = [{"": full}] * months
    ctx = context(game, world)
    assert EntryExit()._enter(island, ctx) is False
    finance["spare"][GOOD] = [{}] * months
    assert EntryExit()._enter(island, ctx) is True
    assert len([f for f in island.facilities if f.kind == OFFICE]) == 2


def test_an_island_with_little_work_gets_a_small_office(game, world, monkeypatch):
    """事業所のない島の注文が全力の事業所の半分に届かなければ、注文に合う大きさで建つ（タブ 5
    FM-85）。"""
    island, office, _ = _crowded(game, world)
    full = game.defs.facilities[OFFICE]["recipes"]["default"]["outputs"][GOOD]
    island.facilities.remove(office)
    monkeypatch.setattr(firms, "private_allowed", lambda defs, island, kind: kind == OFFICE)
    island.economy.prices[GOOD] = 10**6  # 見込みは、建つ事業所の定価まで
    finance = island.economy.finance
    months = game.config.get("firms.price_turns")
    for key in ("shortages", "demand"):
        finance[key][GOOD] = [full // 4] * months
    finance["supply"][GOOD] = [0] * months
    assert EntryExit()._enter(island, context(game, world)) is True
    (small,) = [f for f in island.facilities if f.kind == OFFICE]
    assert fac.part_of(small) == 250


# --- 定価（PS-06） -------------------------------------------------------------------


def test_the_price_is_the_cost_plus_the_markup(game, world):
    """売りの指値は 1 人月の費用 ×（1 ＋ 上乗せ）。売り買いの値段もその定価になる。"""
    island = island_of(world, "market")
    (office,) = offices(island)
    record = next(m for m in island.markets if m.good == GOOD)
    ctx = context(game, world)
    cost = subsidized_floor(
        island,
        game.defs,
        game.config,
        office,
        GOOD,
        island.economy.prices,
        office.economy["wage"],
        0,
        ctx.turn,
    )
    markup = game.config.get("producer_services.markup")
    assert ps.list_price(game.config, cost) == round_money(cost * (1 + markup))
    sells, _ = upkeep_orders(game, world, island, hours=5000)
    assert [order.limit for order, _ in sells] == [ps.list_price(game.config, cost)]
    assert record.price == pytest.approx(ps.list_price(game.config, cost), rel=0.02)


def test_every_office_charges_the_going_rate_and_shares_a_slump(game, world):
    """料金は島の事業所の費用の平均から決め、賃金の高い事業所も同じ値段で売る。仕事が足りない月は、
    高い事業所だけが注文を失わず、出した人月の割合で分け合う。"""
    island = island_of(world, "market")
    (office,) = offices(island)
    twin = copy.deepcopy(office)
    twin.id = max(f.id for f in island.facilities) + 1
    twin.economy["wage"] = round(office.economy["wage"] * 1.05)  # 賃金の高い、もう 1 つの事業所
    island.facilities.append(twin)
    defs, config, turn = game.defs, game.config, world.turn
    costs = [
        subsidized_floor(
            island, defs, config, f, GOOD, island.economy.prices, f.economy["wage"], 0, turn
        )
        for f in (office, twin)
    ]
    assert costs[1] > costs[0]
    ctx = context(game, world)
    for f, hours in ((office, 30_000), (twin, 10_000)):
        f.stock[GOOD] = [[ctx.turn, hours]]
    going = ps.going_rate(island, defs, config, turn)
    assert going == ps.list_price(config, (costs[0] * 3 + costs[1]) / 4)  # 出す量で重み付け
    market, table = Market(), {}
    market._facility_orders(island, ctx, table, {})
    sells = table[GOOD].sells
    assert [order.limit for order, _ in sells] == [going, going]
    assert office.economy["ask"][GOOD] == twin.economy["ask"][GOOD] == going
    result = auction.clear(
        [auction.Order(20_000, going)], [order for order, _ in sells], going, 1000
    )
    assert result.sold == [15_000, 5_000]


def test_a_dear_office_sells_at_the_going_rate_too(game, world):
    """自分の費用が島の料金より高い事業所も、同じ値段で売る。人件費は払い終えていて人月はためて
    おけないので、売り値を費用で止めない。"""
    island = island_of(world, "market")
    (office,) = offices(island)
    twin = copy.deepcopy(office)
    twin.id = max(f.id for f in island.facilities) + 1
    twin.economy["wage"] = office.economy["wage"] * 3
    island.facilities.append(twin)
    ctx = context(game, world)
    for f, hours in ((office, 39_000), (twin, 1_000)):
        f.stock[GOOD] = [[ctx.turn, hours]]
    going = ps.going_rate(island, game.defs, game.config, world.turn)
    own = market_module.unit_floor(
        game.defs,
        game.config,
        twin,
        GOOD,
        island.economy.prices,
        twin.economy["wage"],
        0,
    )
    assert own > going
    market, table = Market(), {}
    market._facility_orders(island, ctx, table, {})
    assert [order.limit for order, _ in table[GOOD].sells] == [going, going]


def test_nobody_pays_more_than_the_list_price(game, world):
    island = island_of(world, "market")
    sells, buys = upkeep_orders(game, world, island, hours=20_000)
    top = max(order.limit for order, _ in sells)
    assert buys and all(order.limit <= top for order, _ in buys)


def test_a_price_cap_thins_the_markup_and_then_shrinks_the_office(game, world):
    """混合経済の値段の上限が定価より低ければ、上限の値段で売る。人件費より低ければ、雇っている人の
    分を売りながら、操業を毎月下げる（ほかの財の値段の上限と同じ）。"""
    island = island_of(world, "mixed")
    (office,) = offices(island)
    posted = island.economy.prices[GOOD]
    cap = round_money(posted * 0.95)
    island.policy.price_cap[GOOD] = cap
    sells, buys = upkeep_orders(game, copy.deepcopy(world), island, hours=5000)
    assert [order.limit for order, _ in sells] == [cap]
    assert buys and max(order.limit for order, _ in buys) == cap
    island.policy.price_cap[GOOD] = posted // 2
    before, months = office.economy["target"], 3
    run(game, world, months)
    record = next(m for m in island.markets if m.good == GOOD)
    assert record.price == posted // 2 and record.volume > 0
    step = round(game.config.get("market.max_target_change") * fac.FULL)
    assert office.economy["target"] == before - months * step


def test_an_island_without_an_office_quotes_what_a_new_one_would_charge(game):
    """売り手のいない島の値段は、上がり続けず、今の平均の賃金で新しい事業所が付ける定価。"""
    world = generate_world(1, 3, game.config, game.defs)
    run(game, world, 4)
    island = island_of(world, "market")
    assert not offices(island)
    want = ps.standing_quote(island, game.defs, game.config, world.turn)
    assert island.economy.prices[GOOD] == pytest.approx(want, rel=0.02)
    island.economy.average_wage = 0  # まだだれも雇われていない島は、初めの賃金で見る
    first = ps.standing_quote(island, game.defs, game.config, world.turn)
    island.economy.average_wage = game.config.get("labor.initial_wage")
    assert first == ps.standing_quote(island, game.defs, game.config, world.turn) > 1


def test_entry_is_judged_at_a_price_it_can_really_get(game, world):
    """参入の見込みは、島の今の料金と、建つ事業所の定価の安いほう。ほかの施設の見込みは変えない。"""
    island = island_of(world, "market")
    defs, config = game.defs, game.config
    average = firms.average_prices(island, config.get("firms.price_turns"))

    def expected(kind):
        probe = productivity.probe(island, defs, config, kind, "default", island.capital)
        return ps.entry_prices(island, defs, config, probe, average, world.turn)

    probe = productivity.probe(island, defs, config, OFFICE, "default", island.capital)
    quote = ps.quote(island, defs, config, probe, world.turn)
    for price in (quote * 5, quote // 2):
        island.economy.prices[GOOD] = price
        assert expected(OFFICE) == {**average, GOOD: min(price, quote)}
    assert expected("steel_mill") is average


def _next_pay(game, world, island, f, level, short=False, going=5, growth=1.1):
    """施設 f の次の賃金（一般・技術者。どちらも島の平均の賃金の何倍か）。技術者の相場は平均の
    going 倍（0 ならなし）で、今の賃金は、一般を平均の level 倍、技術者を平均の 5 × level 倍。
    施設の生産性がこの 1 年で growth 倍になり、その分を賃金に乗せる月とする。"""
    average = island.economy.average_wage
    island.scratch[ps.ENGINEER_WAGE_ELSEWHERE] = average * going
    f.economy["wage"], f.economy["engineer_wage"] = (
        round(average * level),
        round(average * 5 * level),
    )
    f.economy["engineers"] = fac.engineers_of(game.defs, f)
    f.economy["wanted"] = f.workers * (2 if short else 1)
    f.economy["engineers_wanted"] = f.economy["engineers"] * (2 if short else 1)
    f.economy[labor.PRODUCTIVITY_YEAR] = fac.productivity_of(f) / growth
    ctx = replace(context(game, world), turn=f.id + TURNS_PER_YEAR * 100)
    pay = [game.engine.formulas[k](island, f, ctx) for k in ("wage_update", "engineer_wage_update")]
    return [x / average for x in pay]


def test_office_pay_follows_what_other_employers_pay(
    game, world, state_office, no_engineer_reference
):
    """PS-15: 事業所の賃金は、一般の働き手も技術者も島の相場に合わせる。低ければ、ほかの施設と同じ
    1 か月の上げ幅の上限までの速さで相場へ上げ、高ければ上げずに待つ（下限だけだと、生産性の伸びで
    上がった分が残って、相場から上へ離れ続ける）。人手の足りない月は、一般の賃金だけを相場より上へ
    上げる（技術者は、上げてもほかの施設から移らない）。ほかの施設と、計画経済の島は今までどおり。"""
    island = island_of(world, "market")
    (office,) = offices(island)
    island.economy.prices[GOOD] *= 10  # 今の料金で払える額（LB-06）では止まらない
    assert _next_pay(game, world, island, office, 0.98, growth=1) == [1, 5]
    assert _next_pay(game, world, island, office, 1) == [1, 5]
    top = 1 + game.config.get("labor.max_raise")
    general, skilled = _next_pay(game, world, island, office, 0.8, growth=1)
    assert general == pytest.approx(0.8 * top, rel=0.002)
    assert skilled == pytest.approx(4 * top, rel=0.002)
    general, skilled = _next_pay(game, world, island, office, 1.5)
    assert 1 <= general <= 1.5 and 5 <= skilled <= 7.5
    general, skilled = _next_pay(game, world, island, office, 1.5, short=True)
    assert general > 1.5 * 1.1 and skilled == 7.5
    # ほかに技術者を雇う施設がなければ、相場がないので、ふつうの決まりで動く
    assert _next_pay(game, world, island, office, 1, going=0)[1] == pytest.approx(5.5, rel=0.02)
    plant = factory(island)
    assert _next_pay(game, world, island, plant, 0.98, growth=1)[0] < 0.99
    assert _next_pay(game, world, island, plant, 1.5)[1] > 7.5
    planned = island_of(state_office, "planned")
    (office,) = offices(planned)
    general, skilled = _next_pay(game, state_office, planned, office, 0.8)
    assert general == pytest.approx(0.88, rel=0.01) and skilled == pytest.approx(4.4, rel=0.01)


def test_a_low_price_holds_back_only_the_general_pay(game, world, no_engineer_reference):
    """今の料金で払える額より上げない決まり（LB-06）は、事業所でも一般の賃金だけに効く。"""
    island = island_of(world, "market")
    (office,) = offices(island)
    island.economy.prices[GOOD] = 1
    general, skilled = _next_pay(game, world, island, office, 0.98)
    assert general == pytest.approx(0.98, rel=0.001) and skilled == 5


def test_the_going_rate_for_engineers_leaves_out_the_offices(game, world):
    """技術者の相場は、事業所のほかの施設が払う賃金の平均（事業所どうしが互いを物差しにして、高いほうへ
    寄り続けないように）。ほかに雇う施設がなければ相場はなく、新しい事業所は今の事業所の平均で雇う。"""
    island = island_of(world, "market")
    (office,) = offices(island)
    office.economy["engineer_wage"] *= 3
    paid = {f.id: f.economy.get("engineer_wage", 0) for f in island.facilities}
    run(game, world, 1)
    seats = {f.id: f.economy.get("engineers", 0) for f in island.facilities if f.id in paid}
    del seats[office.id]
    others = sum(paid[i] * n for i, n in seats.items()) // sum(seats.values())
    assert office.economy["engineers"] > 0
    assert ps.elsewhere_pay(island) == ps.going_pay(island) == others < paid[office.id]
    del island.scratch[ps.ENGINEER_WAGE_ELSEWHERE]
    assert ps.elsewhere_pay(island) == 0
    assert ps.going_pay(island) == island.scratch["engineer_wage"] > others


def test_the_fee_does_not_drift_away_from_a_new_offices_price(game, world):
    """料金は事業所の一般の働き手の賃金からも決まる。賃金が平均から離れて下がると、料金が新しい
    事業所の定価を下回り、足りない月が続いても次の会社の採算が合わない。下がっていた賃金は、数か月で
    相場に戻る。"""
    island = island_of(world, "market")
    (office,) = offices(island)
    for pay in ("wage", "engineer_wage"):
        office.economy[pay] = round(office.economy[pay] * 0.85)
    run(game, world, 6)
    want = ps.standing_quote(island, game.defs, game.config, world.turn)
    assert island.economy.prices[GOOD] == pytest.approx(want, rel=0.05)
    assert office.economy["engineer_wage"] == pytest.approx(ps.elsewhere_pay(island), rel=0.01)


def test_the_fee_leaves_out_pay_above_the_going_rate(game, world, no_engineer_reference):
    """PS-06: 料金に載せる技術者の賃金は、島の相場まで。賃金は下がらないので、相場の下がった島の
    事業所は高いまま払い続けるが、その分は料金に載らず、もうけから出る。相場より安く雇えている間は、
    払っている賃金で数えるので、相場が跳ねた月も、料金は払う賃金と同じ速さでしか上がらない。"""

    def month(office_level, others_level):
        """事業所とほかの施設の技術者の賃金を、それぞれこの倍にした次の月の、料金と事業所の赤字の月数。"""
        w = copy.deepcopy(world)
        island = island_of(w, "market")
        for f in island.facilities:
            level = office_level if f.kind == OFFICE else others_level
            if "engineer_wage" in f.economy:
                f.economy["engineer_wage"] = round(f.economy["engineer_wage"] * level)
        run(game, w, 1)
        return island.economy.prices[GOOD], offices(island)[0].economy["loss_streak"]

    usual, _ = month(1, 1)
    assert month(3, 1) == (usual, 1)
    assert month(0.8, 1)[0] < usual * 0.95
    assert usual < month(1, 3)[0] <= usual * 1.03


def test_the_fee_never_counts_engineers_below_the_general_pay(game, world):
    """技術者は一般の席にも就けるので、事業所は技術者に一般の賃金より安くは払わない（LB-07）。技術者が
    余って、相場が事業所の一般の賃金より安い島でも、料金には一般の賃金までを載せる。"""
    island = island_of(world, "market")
    (office,) = offices(island)
    office.stock[GOOD] = [[world.turn, 1000]]
    average = island.economy.average_wage
    office.economy["wage"], office.economy["engineer_wage"] = average * 2, average * 4

    def fee(going):
        island.scratch[ps.ENGINEER_WAGE_ELSEWHERE] = average * going
        return ps.going_rate(island, game.defs, game.config, world.turn)

    assert fee(1) == fee(2) < fee(3) < fee(4) == fee(5)


def test_an_office_that_overpays_does_not_last(game, world):
    """相場よりずっと高く払う事業所は、料金に載せられない分が赤字になり、賃金を払いきれずに働き手が
    減っていく。島の仕事は、相場で雇う新しい事業所へ移る。"""
    island = island_of(world, "market")
    (old,) = offices(island)
    old.economy["engineer_wage"] *= 3
    run(game, world, 12)
    going = ps.elsewhere_pay(island)
    for office in offices(island):
        assert office.economy["engineer_wage"] == pytest.approx(going, rel=0.05)
    assert sum(f.workers for f in offices(island) if f is not old) > old.workers


def test_an_office_without_engineers_offers_the_going_rate(game, world):
    """技術者のいない事業所は、席が空いた物も、建ったばかりの物と同じく今の相場で募集する（前の高い
    賃金をもらう人はもういない）。技術者のいない島では一般の賃金の決まった倍で、空いた席が続いても
    上げない。"""
    island = island_of(world, "market")
    (office,) = offices(island)
    office.economy["engineer_wage"] *= 3
    office.economy["engineers"] = 0  # 島の技術者は、ほかの施設の席も埋まらない数しかいない
    island.economy.workers[fac.ENGINEER] //= 10
    run(game, world, 1)
    assert office.economy["engineers_wanted"] > 0 == office.economy.get("engineers", 0)
    assert office.economy["engineer_wage"] == ps.elsewhere_pay(island) > office.economy["wage"]
    for _ in range(3):
        island.economy.workers[fac.ENGINEER] = 0
        run(game, world, 1)
    ratio = game.config.get("labor.engineer_wage_ratio")
    assert ps.going_pay(island) == 0
    assert office.economy["engineer_wage"] == office.economy["wage"] * ratio
    want = ps.standing_quote(island, game.defs, game.config, world.turn)
    assert island.economy.prices[GOOD] == pytest.approx(want, rel=0.05)


def test_a_new_office_is_judged_at_what_engineers_earn_now(game, world, no_engineer_reference):
    """新しい事業所の定価と採算の見込みは、技術者を島の今の平均の賃金で雇うとして数える（一般の賃金の
    決まった倍だと、技術者の足りない島で安く見積もって建ち、建ってから仕事がない）。"""
    island = island_of(world, "market")
    defs, config, ctx = game.defs, game.config, context(game, world)
    probe = productivity.probe(island, defs, config, OFFICE, "default", island.capital)
    average = firms.average_prices(island, config.get("firms.price_turns"))
    usual = island.economy.average_wage * config.get("labor.engineer_wage_ratio")

    def quote(pay):
        island.scratch[ps.ENGINEER_WAGE_ELSEWHERE] = pay
        return ps.quote(island, defs, config, probe, world.turn)

    def expected_return(pay):
        island.scratch[ps.ENGINEER_WAGE_ELSEWHERE] = pay
        return firms.entry_return(island, ctx, OFFICE, "default", average, 0, 10**6, island.capital)

    fee = quote(usual)
    assert quote(0) == fee  # 席に就いた技術者のいない島は、決まった倍で見る
    hours = fac.outputs_of(defs, probe)[GOOD] / 1000
    extra = usual * 2 * fac.engineers_of(defs, probe) / hours
    markup = 1 + config.get("producer_services.markup")
    assert quote(usual * 3) - fee == pytest.approx(extra * markup, rel=0.01)
    island.economy.prices[GOOD] = fee  # 島の今の料金は、技術者の安いころのまま
    assert expected_return(usual) > 0 > expected_return(usual * 3)
    plant = productivity.probe(island, defs, config, "steel_mill", "default", island.capital)
    assert ps.at_going_pay(island, config, plant) is plant  # ほかの施設の見込みは変えない


@pytest.mark.parametrize("level", [5, 1.2])
def test_a_new_office_opens_at_what_engineers_earn_now(game, world, level, no_engineer_reference):
    """建った事業所は、見積もりと同じ島の今の平均の賃金で、初めの月から技術者を募集する（一般の賃金の
    決まった倍で始めると、技術者の高い島では初めの月に雇えず、安い島では見積もりより高い）。"""
    island = island_of(world, "market")
    old, others = offices(island), list(island.facilities)
    pos, _ = EntryExit()._site(island, context(game, world), OFFICE, "default")
    island.tile(*pos).zone = ZONE_OFFICE
    where = {"facility": OFFICE, "x": pos[0], "y": pos[1]}
    island.orders.append(OrderState(id=900, seq=900, kind="build", payload=where))
    for _ in range(3):
        for f in others:  # 止まっている施設も（途中で動き出しても、同じ賃金で雇う）
            f.economy["engineer_wage"] = round(island.economy.average_wage * level)
        run(game, world, 1)
    (new,) = (f for f in offices(island) if f not in old)
    assert new.workers == 0  # この月に建ったばかり
    assert new.economy["engineer_wage"] == ps.going_pay(island)
    assert ps.going_pay(island) == pytest.approx(island.economy.average_wage * level, rel=0.05)
    run(game, world, 1)
    assert new.economy["engineers"] > 0


def test_the_list_price_is_not_a_sign_of_shortage(game, world, monkeypatch):
    """定価は費用に上乗せした値段で、事業所が増えても下がらない。生産性の低い島で、費用の見込みより
    ずっと高くても、買えなかった人月がなければ新しい会社は建たない。"""
    island, office, full = _crowded(game, world)
    office.economy.pop(MISSED)  # 建て増しは見ない
    monkeypatch.setattr(firms, "private_allowed", lambda defs, island, kind: kind == OFFICE)
    finance, months = island.economy.finance, game.config.get("firms.price_turns")
    island.economy.price_history[GOOD] = [island.economy.prices[GOOD] * 3] * months
    finance.setdefault("spare", {})[GOOD] = [{}] * months
    ctx = context(game, world)
    finance["shortages"][GOOD] = [0] * months
    assert EntryExit()._enter(island, ctx) is False
    finance["shortages"][GOOD] = [full] * months
    assert EntryExit()._enter(island, ctx) is True


# --- 浮く直し代と保守の手間（PS-07・PS-08） -------------------------------------------------


def test_steps_cost_more_and_save_the_same(game, world):
    """後の段ほど手間がかかり、減る傷みはどの段も同じ。途中まで買えば、買えた分だけ効く。"""
    rules = game.config.get("producer_services.upkeep")
    island = island_of(world, "market")
    f = factory(island)
    base = initial_prices(game.defs, game.config)
    steps = ps.upkeep_steps(game.defs, game.config, f, base, island.economy.prices)
    first = steps[0][0]
    assert [qty / first for qty, _ in steps] == pytest.approx(rules["steps"], rel=0.02)
    limits = [limit for _, limit in steps]
    assert limits == sorted(limits, reverse=True) and limits[0] == pytest.approx(
        limits[1] * 2, rel=0.01
    )
    each = rules["saving"] / len(rules["steps"])
    need = 6000
    effect = [ps.upkeep_effect(game.config, got, need) for got in (0, 500, 1000, 3000, 6000, 9000)]
    assert effect == pytest.approx([0, each / 2, each, each * 2, each * 3, each * 3])


def test_hours_follow_the_equipment_not_the_prices(game, world):
    """要る手間は設備の大きさで決まり、値段が動いても変わらない（払える値段だけが動く）。"""
    island = island_of(world, "market")
    f = factory(island)
    base = initial_prices(game.defs, game.config)
    prices = dict(island.economy.prices)
    double = {g: p * 2 for g, p in prices.items()}
    one = ps.upkeep_steps(game.defs, game.config, f, base, prices)
    two = ps.upkeep_steps(game.defs, game.config, f, base, double)
    assert [q for q, _ in one] == [q for q, _ in two]
    assert [p for _, p in two] == pytest.approx([p * 2 for _, p in one], rel=0.01)


def test_wear_avoided_above_the_goal_is_worth_less(game, world):
    """直したい割合より多く残っている資材は、そこまで傷む間に防いだ分も縮み、浮くのも先になる。
    1 か月ずつ傷ませて確かめる。"""
    config, defs = game.config, game.defs
    f = factory(island_of(world, "market"))
    f.economy[ps.LEVELS] = [500, 800, 600]  # 直近 1 年で一番高かった月で見る
    wear_down(game, f, 0.8)
    assert ps.repair_share(defs, config, f, "machinery") == 1
    wear_down(game, f, 1.0)
    monthly = equipment.wear_rate(config, "machinery") / TURNS_PER_YEAR
    left, months = 1.0, 0
    while left > 0.8:  # 防いだ分も、残りと同じ率で傷む
        left *= 1 - monthly
        months += 1
    rate = config.get("market.initial_prices.capital_rate")
    want = left / (1 + rate) ** (months / TURNS_PER_YEAR)
    assert ps.repair_share(defs, config, f, "machinery") == pytest.approx(want, rel=0.01)
    assert want < 0.8


def test_farm_machines_are_always_repaired_to_new(game, world):
    """農場の機械は操業目標によらず毎月新品まで直すので、防いだ傷みがそのまま浮く。"""
    island = island_of(world, "market")
    farm = next(f for f in island.facilities if f.kind == "farm" and f.built)
    farm.ext[fac.GRADE] = len(fac.grade_steps(game.defs, "farm"))
    goods = equipment.machine_goods(game.defs, farm)
    assert goods
    farm.economy[ps.LEVELS] = [100]
    wear_down(game, farm, 1.0)
    for good in goods:
        assert ps.repair_share(game.defs, game.config, farm, good) == 1


def test_upkeep_slows_the_wear_of_the_month(game, world):
    """買った手間の分だけ、その月の傷みが減る。買わない月は元の速さ。"""
    island = island_of(world, "market")
    f = factory(island)
    wear_down(game, f, 1000)  # 端数の丸めが見えないだけの量にする
    prices = island.economy.prices
    saving = game.config.get("producer_services.upkeep.saving")
    a, b = copy.deepcopy(f), copy.deepcopy(f)
    usual, _ = equipment.wear(game.defs, game.config, a, prices)
    spared: dict[str, int] = {}
    slowed, _ = equipment.wear(game.defs, game.config, b, prices, care=saving, spared=spared)
    assert slowed == pytest.approx(usual * (1 - saving), rel=0.001)
    assert slowed + equipment.value(spared, prices) == pytest.approx(usual, abs=len(spared))


# --- だれが頼み、足りない月にどう分けるか（PS-09） ---------------------------------------------


def test_who_asks_for_upkeep(game, world):
    """閉鎖の途中・差し押さえ中・災害や戦争で止まっている施設と、変動費の赤字の民営の施設と、事業所は
    頼まない。"""
    island = island_of(world, "market")
    ctx = context(game, world)

    def asking():
        return {f.id for _, f, _, _ in Market._upkeep_requests(island, ctx, 1)}

    before = asking()
    assert before and not before & {f.id for f in offices(island)}
    closing, seized, halted, losing = [f for f in island.facilities if f.id in before][:4]
    closing.economy["closing"] = world.turn
    seized.economy["foreclosed"] = world.turn
    halted.ext["halted_until"] = ctx.turn
    assert losing.owner == OWNER_PRIVATE
    losing.economy["wage"] = 10**9  # 変動費の赤字。設備に稼ぐ力がない
    assert asking() == before - {closing.id, seized.id, halted.id, losing.id}


def test_a_paused_state_facility_still_asks_for_upkeep(game, world):
    """国が休止にした施設（FM-102）は、設備の傷みも直しも続くので、保守も頼む。災害や戦争でも
    止まっている間は、ほかの施設と同じに頼まない。"""
    island = island_of(world, "market")
    ctx = context(game, world)
    f = factory(island)
    f.owner = OWNER_STATE
    f.ext[fac.PAUSED] = {"turn": world.turn, "crew": fac.pause_share(game.config)}
    assert fac.is_paused(f)

    def asks():
        return any(g is f for _, g, _, _ in Market._upkeep_requests(island, ctx, 1))

    assert asks()
    f.ext["halted_until"] = ctx.turn
    assert not asks()


def test_steps_that_save_less_than_the_fee_are_not_ordered(game, world):
    """料金が払える値段を超える段は頼まない（手間の多い段から）。どの段も超えれば、要る手間はあっても
    頼みは 0。"""
    island = island_of(world, "market")
    f, ctx = factory(island), context(game, world)

    def asked(price):
        found = [
            (q, limit) for _, g, q, limit in Market._upkeep_requests(island, ctx, price) if g is f
        ]
        note = island.scratch[ps.BOUGHT][f.id]
        assert note["need"] == sum(qty for qty, _ in steps or found)
        assert note["asked"] == sum(qty for qty, _ in found)
        return found

    steps = []
    steps = asked(1)
    limits = [limit for _, limit in steps]
    assert len(steps) == 3
    assert asked(limits[1]) == steps[:2]
    assert asked(limits[1] + 1) == steps[:1]
    assert asked(limits[0] + 1) == []


def test_a_factory_near_break_even_drops_the_dear_steps_first(game, world, monkeypatch):
    """直して使い続ける採算に少し届かない民営の工場も、保守をみなやめるのではなく、稼ぎで賄える割合
    まで設備の値打ちを割り引いて頼む。国の施設は採算を見ない。"""
    island = island_of(world, "market")
    f = factory(island)
    assert f.owner == OWNER_PRIVATE
    ctx, price = context(game, world), island.economy.prices[GOOD]
    prices = firms.average_prices(island, game.config.get("firms.price_turns"))
    cost = equipment.yearly_cost(game.defs, game.config, f, prices)

    def limits(share):
        """1 年の変動費の利益が、直して持ち続ける費用の share 倍のときの、頼む段の払える値段。"""
        profit = round(cost * share / TURNS_PER_YEAR)
        monkeypatch.setattr(market_module, "variable_profit", lambda *a, **k: profit)
        found = Market._upkeep_requests(island, ctx, price)
        return [limit for _, g, _, limit in found if g is f]

    full = limits(1.5)
    assert len(full) == 3 and limits(1.0) == pytest.approx(full, abs=1)
    assert limits(0.98) == pytest.approx([x * 0.98 for x in full], rel=0.001)  # 急に 0 にならない
    assert 0 < len(limits(0.5)) < 3  # 手間の多い段からやめる
    assert limits(0) == limits(-1) == []
    f.owner = OWNER_STATE
    assert limits(-1) == full


def test_short_hours_go_to_everyones_first_step(game, world):
    """人月が足りない月は、施設の番号によらず、手間の少ない段から先に全部の施設へ回す。"""
    island = island_of(world, "market")
    nationalize(game, island)
    price = island.economy.prices[GOOD]
    first = ps.rank(game.config, 0, 0)  # 一番手間の少ない段の順は、これから
    requests = Market._upkeep_requests(island, context(game, world), price)
    wanted = {f.id: qty for order, f, qty, _ in requests if order >= first}
    assert len(wanted) > 5 and sum(wanted.values()) * 2 < sum(qty for _, _, qty, _ in requests)
    _, buys = upkeep_orders(game, world, island, hours=sum(wanted.values()))
    assert {p.facility.id: order.quantity for order, p in buys} == wanted
    assert all(order.priority >= first for order, _ in buys)


def test_a_scarce_month_is_matched_in_that_order(game, world, monkeypatch):
    """人月が 1 段目の合計の半分しかない月を、板寄せと支払いまで通す。優先順位の高い施設の 1 段目が
    先、残りはほかの施設の 1 段目へ同じ割合（国の施設も民営も）で、2 段目はだれにも回らない。"""
    island = island_of(world, "market")
    for f in island.facilities:
        f.priority = 5
    chosen = next(f for f in island.facilities if f.kind == "textile_mill" and f.built)
    chosen.priority = 9
    hours = round(sum(first_steps(game, island).values()) / 2)
    got = {k: n["hours"] for k, n in scarce_turn(game, world, island, monkeypatch, hours).items()}
    first = first_steps(game, island)
    assert sum(got.values()) == hours
    assert got.pop(chosen.id) == pytest.approx(first.pop(chosen.id), abs=1)
    share = sum(got.values()) / sum(first.values())
    assert 0 < share < 0.6 and {f.owner for f in island.facilities if f.id in got} == {
        OWNER_PRIVATE,
        OWNER_STATE,
    }
    assert got == {k: pytest.approx(q * share, rel=0.01, abs=1.5) for k, q in first.items()}


def test_the_plan_serves_its_priority_industries_first(game, state_office, monkeypatch):
    """計画経済では、重点産業の施設の頼みをみな先に。残りはほかの施設の 1 段目へ、優先順位の高い施設
    から同じ割合で回す。"""
    world = copy.deepcopy(state_office)
    island = island_of(world, "planned")
    for f in island.facilities:
        f.priority = 5
    chosen = next(f for f in island.facilities if f.kind == "food_factory" and f.built)
    chosen.priority = 9
    island.ext[planning.KEY]["priority"] = ["consumer_goods"]
    favored = {f.id for f in island.facilities if planning.is_priority(island, game.defs, f)}
    asked = {f.id: f.economy[ps.UPKEEP]["asked"] for f in island.facilities if f.id in favored}
    rest = sum(qty for k, qty in first_steps(game, island).items() if k not in favored)
    hours = round(sum(asked.values()) + rest / 2)
    notes = scarce_turn(game, world, island, monkeypatch, hours)
    got = {k: n["hours"] for k, n in notes.items()}
    assert favored and all(got.pop(k) == notes[k]["asked"] > 0 for k in favored)
    first = {k: qty for k, qty in first_steps(game, island).items() if k in got}
    assert got.pop(chosen.id) == pytest.approx(first.pop(chosen.id), abs=1)
    share = sum(got.values()) / sum(first.values())
    assert 0 < share < 0.6 and len(got) > 5
    assert got == {k: pytest.approx(q * share, rel=0.01, abs=1.5) for k, q in first.items()}


def test_work_nobody_can_pay_for_is_not_a_shortage(game, world, monkeypatch):
    """買えなかった量（品切れ、参入と人の増やし方の合図）に数えるのは、お金はあるのに人月が足りなかった
    分だけ。公共事業費の届かない国の施設の手間は、売り手のいる月もいない月も数えない。"""
    island = island_of(world, "market")
    nationalize(game, island)

    def month(money, hours):
        """公共事業費 money、売りに出る人月 hours の月の（注文, 買えなかった量, お金の不足）。"""
        trial = copy.deepcopy(island)
        monkeypatch.setattr(funds, "available", lambda island, payer: money)
        _, buys = upkeep_orders(game, world, trial, hours=hours)
        missed = trial.scratch.get("wanted" if hours == 0 else "unplaced", {}).get(GOOD, 0)
        unpaid = sum(note["unpaid"] for note in trial.scratch[ps.BOUGHT].values())
        return sum(order.quantity for order, _ in buys), missed, unpaid

    whole, none_missed, none_unpaid = month(10**9, 10**7)
    assert whole > 0 and none_missed == none_unpaid == 0
    few = whole // 4
    assert month(10**9, few) == (few, pytest.approx(whole - few, rel=0.2), 0)
    assert month(0, few) == (0, 0, whole)
    assert month(10**9, 0) == (0, whole, 0)
    assert month(0, 0) == (0, 0, 0)


def test_one_company_purse_is_spent_once(game, world):
    """施設の手元にお金がなければ企業の預金から払う。同じ企業の施設が何か所あっても、企業の預金の額
    まで（事業所のない島の買いたい量も、同じ数え方）。"""
    island, ctx = island_of(world, "market"), context(game, world)
    firms_of = {}
    for f in equipped(game, island, OWNER_PRIVATE):
        number = companies.private_firm_of(island, f)
        if number is not None and f.kind == "consumer_goods_factory":
            firms_of.setdefault(number, []).append(f)
    number, (one, *_) = next(iter(firms_of.items()))
    other = next(f for f in equipped(game, island, OWNER_PRIVATE) if f.kind == "textile_mill")
    other.economy["firm"] = number
    requests = [r for r in Market._upkeep_requests(island, ctx, 1) if r[1] in (one, other)]
    needs = {id(f): 0 for f in (one, other)}
    for _, f, qty, limit in requests:
        needs[id(f)] += money_of(limit, qty)
    for f in (one, other):
        name = payer_of(game.defs, game.config, f).entity
        ledger.pay(island, name, ledger.GOV, ledger.money(island, name), "test")
    purse = companies.entity(number)
    ledger.pay(island, purse, ledger.GOV, ledger.money(island, purse), "test")
    assert Market._upkeep_affordable(island, ctx, requests) == [0] * len(requests)
    money = sum(needs.values()) // 2
    ledger.pay(island, ledger.GOV, purse, money, "test")
    able = Market._upkeep_affordable(island, ctx, requests)
    cost = sum(money_of(limit, qty) for qty, (_, _, _, limit) in zip(able, requests, strict=True))
    assert cost == pytest.approx(money, rel=0.001) and cost <= money
    assert ledger.money(island, purse) == money  # 数えるだけで、お金は動かさない


def test_a_short_public_works_budget_is_shared_the_same_way(game, world, monkeypatch):
    """国の公共事業費が足りない月も、施設の番号の順に使い切らず、同じ順に割合で分ける。"""
    island = island_of(world, "market")
    nationalize(game, island)
    for f in island.facilities:
        f.priority = 5
    _, plenty = upkeep_orders(game, world, copy.deepcopy(island), hours=10**7)
    top = max(order.priority for order, _ in plenty)
    group = {
        p.facility.id: (order.quantity, p.reserved) for order, p in plenty if order.priority == top
    }
    assert len(group) > 5
    money = sum(cost for _, cost in group.values()) // 2  # 一番先の組の半分だけ
    monkeypatch.setattr(funds, "available", lambda island, payer: money)
    _, buys = upkeep_orders(game, world, island, hours=10**7)
    # 同じ順の施設が、みな半分ずつ（量の刻みは 1000 分の 1 人月。刻み 2 までの小さな施設は、半分の
    # 端数が 1 に届かない事がある）
    big = {i for i, (whole, _) in group.items() if whole > 2}
    assert len(big) > 5
    assert big <= {p.facility.id for _, p in buys} <= set(group)
    assert sum(p.reserved for _, p in buys) <= money
    unpaid = island.scratch[ps.BOUGHT]
    for order, p in buys:
        whole = group[p.facility.id][0]
        assert order.quantity == pytest.approx(whole / 2, rel=0.05, abs=2)
        if whole > 1:  # 1 人月は分けられない（林業場のように、設備のごく小さい施設）
            # 買えなかったわけ: 残りはお金が足りなかった分（後の段の分も足されている）
            assert unpaid[p.facility.id]["unpaid"] >= whole - order.quantity > 0


def test_the_order_of_sharing(game):
    """計画経済の重点産業 → 手間の少ない段 → 施設の優先順位。"""
    steps = range(len(game.config.get("producer_services.upkeep.steps")))
    order = [
        ps.rank(game.config, step, priority, favored)
        for favored in (True, False)
        for step in steps
        for priority in (9, 5, 0)
    ]
    assert order == sorted(order, reverse=True) and len(set(order)) == len(order)


def test_the_fee_is_a_running_cost_of_a_private_owner(game, world):
    """民営の料金は毎月の経費: 手元が次の支払いの分しかない月も、原料と同じく買う。次の支払いの
    見込み（運転資金の借り入れと配当の物差し）には、買った分とお金が足りず頼めなかった分の料金を足す。"""
    island = island_of(world, "market")
    f = factory(island)
    entity = payer_of(game.defs, game.config, f).entity
    f.economy.pop(ps.UPKEEP, None)
    usual = next_payments(island, game.defs, game.config, f)
    f.economy[ps.UPKEEP] = {"need": 9000, "asked": 8000, "unpaid": 2000, "hours": 3000, "paid": 0}
    fee = money_of(island.economy.prices[GOOD], 5000)
    assert next_payments(island, game.defs, game.config, f) == usual + fee
    for gone in ("closing", "foreclosed"):  # 閉鎖に入ったターンも、倒産したターンも、もう頼まない
        f.economy[gone] = world.turn
        assert ps.next_fee(island, game.config, f) == 0
        del f.economy[gone]
    f.owner = OWNER_STATE  # 国の施設の分は、国が公共事業費から払う
    assert ps.next_fee(island, game.config, f) == 0
    f.owner = OWNER_PRIVATE
    money = ledger.money(island, entity)
    ledger.pay(island, entity, ledger.GOV, money - usual, "test")
    _, buys = upkeep_orders(game, world, island, hours=10**7)
    assert sum(order.quantity for order, p in buys if p.facility is f) > 0
    assert island.scratch[ps.BOUGHT][f.id]["unpaid"] == 0


# --- お金の流れと記録（PS-10・PS-11） -----------------------------------------------------


def test_fees_are_purchases_and_the_state_covers_its_own(game, world):
    """料金は買った施設の仕入れ。国が独立採算の国営の施設の分を払ったときは、同じ額が補助になる。"""
    island = island_of(world, "market")
    run(game, world, 1)
    bought = {f.id: f for f in island.facilities if f.economy.get(ps.UPKEEP, {}).get("hours")}
    assert bought
    paid = sum(f.economy[ps.UPKEEP]["paid"] for f in bought.values())
    assert island.stats["upkeep.paid"] == paid > 0
    hours = sum(f.economy[ps.UPKEEP]["hours"] for f in bought.values())
    assert island.stats["upkeep.hours"] == pytest.approx(hours / 1000)
    spared = sum(f.economy[ps.UPKEEP]["spared"] for f in bought.values())
    assert island.stats["upkeep.spared"] == spared > 0
    items = {b.facility: b.items for b in island.books}
    state = [f for f in bought.values() if f.owner == OWNER_STATE]
    assert state
    for f in state:
        assert f.accounting == ACCOUNTING_SELF
        fee = f.economy[ps.UPKEEP]["paid"]
        assert items[f.id][books.PURCHASES] >= fee and items[f.id][books.SUBSIDY] >= fee
    private = [f for f in bought.values() if f.owner == OWNER_PRIVATE]
    assert private
    for f in private:  # 民営の分は自分のお金で払い、国の補助は付かない
        assert items[f.id][books.PURCHASES] >= f.economy[ps.UPKEEP]["paid"] > 0
        assert not items[f.id].get(books.SUBSIDY)
    assert island.stats["gdp.gap"] == 0


def test_each_facility_keeps_what_it_needed_asked_and_got(game, world):
    island = island_of(world, "market")
    noted = 0
    for owner in (OWNER_STATE, OWNER_PRIVATE):
        for f in equipped(game, island, owner):
            note = f.economy.get(ps.UPKEEP)
            if note is None:
                continue
            noted += 1
            assert note["need"] >= note["asked"] >= note["hours"] + note["unpaid"]
            assert min(note.values()) >= 0
            effect = ps.upkeep_effect(game.config, note["hours"], note["need"])
            assert note["share"] == round(effect * fac.FULL)
            assert len(f.economy[ps.LEVELS]) <= TURNS_PER_YEAR
    assert noted > 5
    stats = island.stats
    avoided = stats["upkeep.spared"] / (stats["equipment.wear"] + stats["upkeep.spared"])
    assert stats["upkeep.share"] == pytest.approx(avoided, abs=1e-4) and avoided > 0


def test_unsold_months_are_not_spoiled_goods(game, world, monkeypatch):
    """売れ残った人月は、傷んだ品でなく、使われなかった分として記録する。"""
    island = island_of(world, "market")
    monkeypatch.setattr(Market, "_upkeep_requests", lambda *a, **k: [])  # だれも頼まない
    before = {f.id: f.economy["ask"][GOOD] * f.economy["productivity"] for f in offices(island)}
    island.economy.prices[GOOD] = round(island.economy.prices[GOOD] * 0.95)  # 定価が上がった月
    run(game, world, 1)
    stats = island.stats
    assert stats["producer_services.unused"] > 0
    assert not [e for e in island.log if e.args.get("good") == GOOD]
    # 買わなかった月も、統計は 0 で残る（グラフが途切れない）
    assert [stats[f"upkeep.{k}"] for k in ("hours", "paid", "spared", "share")] == [0, 0, 0, 0]
    # 売れ残っても定価は下げない（動くのは、賃金と働き手の生産性が動いた分だけ）
    for f in offices(island):
        cost = f.economy["ask"][GOOD] * f.economy["productivity"]
        assert cost == pytest.approx(before[f.id], rel=0.03)
        offered, sold, too_dear = f.economy["sales"][GOOD]
        assert offered > 0 == sold == too_dear  # 頼む人がいないだけで、値段のせいではない
        assert stock.total(f.stock, GOOD) == 0  # 翌月へは残らない


def test_going_without_is_not_a_shortage(game, world):
    """買えなくても施設は今までどおり動くので、事業所のない島の品不足には数えない。"""
    island = island_of(world, "planned")
    record = next(m for m in island.markets if m.good == GOOD)
    assert record.demand > 0 and record.supply == 0
    assert GOOD not in island.economy.ext.get("shortage", {})
    assert not [e for e in island.log if e.args.get("good") == GOOD]


# --- 仕事が戻ったとき（PS-14） -----------------------------------------------------------


def _shrunk(game, world):
    """仕事が減って半分に縮んだ事業所が、売り切れて注文を断った月。"""
    island = island_of(world, "market")
    (office,) = offices(island)
    full = fac.outputs_of(game.defs, office)[GOOD]
    office.economy.update(
        target=500, expected={GOOD: full // 2}, sales={GOOD: [full // 2, full // 2, 0]}
    )
    price = island.economy.prices[GOOD]
    island.markets = [MarketRecord(GOOD, price, full // 2, full, full // 2)]
    return island, office, full


def test_refused_orders_bring_the_office_back(game, world, monkeypatch):
    """断った注文は、増やせる人手の割合で分けて次の月の見込みに足す。"""
    island, office, full = _shrunk(game, world)
    island.scratch.clear()
    ctx = context(game, world)
    assert shortage_shares(island, ctx) == {(office.id, GOOD): full - fac.scale(full, 500)}
    asked = operating_target(island, copy.deepcopy(office), ctx)
    monkeypatch.setitem(island.scratch, SHORTAGE_SHARES, {})  # 断った注文を知らない事業所
    unaware = operating_target(island, copy.deepcopy(office), ctx)
    assert unaware == 500 < asked


def test_an_office_with_unsold_months_does_not_grow(game, world):
    island, office, full = _shrunk(game, world)
    office.economy["sales"] = {GOOD: [full // 2, full // 4, 0]}
    island.markets = [
        MarketRecord(GOOD, island.economy.prices[GOOD], full // 4, full // 4, full // 2)
    ]
    assert operating_target(island, office, context(game, world)) < 500


# --- 計画経済と、途中で入にした世界 ------------------------------------------------------


def test_a_state_office_sells_at_the_official_price(state_office):
    """計画経済の島では、国がオフィス街に命令で建て、公定価格で売る。"""
    island = island_of(state_office, "planned")
    (office,) = offices(island)
    assert office.owner == OWNER_STATE
    record = next(m for m in island.markets if m.good == GOOD)
    assert record.price == planning.official(island)[GOOD] and record.volume > 0
    assert island.stats["upkeep.paid"] > 0
    # 指値を付けずに出すので、施設の売れ行きは late_sales に残る（画面の文が読む）
    offered, sold = office.economy["late_sales"][GOOD]
    assert GOOD not in office.economy.get("sales", {})
    assert offered >= sold == record.volume


def test_switching_on_in_a_running_world(plain, game):
    """切で動いていた世界を入にしても動き、新しい財に値段が付き、計画経済では次の見直しで公定価格に
    なる。"""
    world = generate_world(1, 3, plain.config, plain.defs)
    run(plain, world, 3)
    assert all(GOOD not in i.economy.prices for i in world.islands.values())
    run(game, world, game.config.get("planning.review_turns"))
    for island in world.islands.values():
        assert island.economy.prices[GOOD] > 1
        assert island.stats["gdp.gap"] == 0
    assert planning.official(island_of(world, "planned"))[GOOD] > 1
    assert stock.total(next(iter(world.islands.values())).facilities[0].stock, GOOD) == 0
