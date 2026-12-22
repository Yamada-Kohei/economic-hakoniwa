"""W-287 の補償つきの立ち退き（命令 evict、PO-74。切り替え housing.eviction.enabled）。
2026-12-22 から既定で入。

切り替えが入のとき、民主主義の国は人の住む町を撤去（demolish）で取り壊せず、立ち退き（evict。議会の
過半数）で家計の床・民営の店の設備・引っ越しの運賃を国庫から払ってから取り壊す。
"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger
from hakoniwa_core.economy import (
    GENERAL,
    OWNERS,
    Payer,
    arrears,
    banks,
    debt,
    facility_entity,
    funds,
    household,
)
from hakoniwa_core.economy import freight as freight_rates
from hakoniwa_core.economy import public_housing as pub
from hakoniwa_core.game import load_game
from hakoniwa_core.modules import construction
from hakoniwa_core.modules import politics as politics_mod
from hakoniwa_core.modules.population import eviction, homes_of
from hakoniwa_core.orders import check_order
from hakoniwa_core.registry import OrderFailed
from hakoniwa_core.state import ORDER_PENDING, OrderState
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.units import BASIS, money_of, part, to_basis
from tests.core.test_finance import books_ok, context, open_books


@pytest.fixture(scope="module")
def game():
    return load_game()


@pytest.fixture(scope="module")
def warmed(game):
    world = generate_world(3, 3, game.config, game.defs)
    for _ in range(3):  # 町に店が入るまで
        game.engine.run_turn(world)
    return world


@pytest.fixture
def world(warmed):
    return copy.deepcopy(warmed)


@pytest.fixture
def switched(game, monkeypatch):
    """切り替えを入にする（試験の間だけ）。"""
    monkeypatch.setitem(game.config.get("housing"), "eviction", {"enabled": True})
    return game


def _setup(game, world, economy="market", politics="democracy"):
    """economy の島を politics の体制にし、首都でない人の住む町を 1 つ選ぶ。(島, 町のマス)。"""
    island = next(i for i in world.islands.values() if i.regime["economy"] == economy)
    island.regime["politics"] = politics
    homes = homes_of(island, game.config)
    town = min(
        (p for p in homes if p != island.capital and island.tile(*p).population > 0),
        key=lambda p: (-island.tile(*p).population, p[1], p[0]),
    )
    return island, town


def _payload(pos):
    return {"x": pos[0], "y": pos[1]}


def _fund(island, world, amount=100_000_000):
    """国庫にお金を足す（中央銀行が引き受ける国債。試しの島の国庫では町 1 つの補償に足りない）。"""
    debt.underwrite(island, amount, 12, 200, world.turn)


def test_switch_is_on_by_default(game):
    assert game.config.get("housing.eviction.enabled") is True


def test_switch_off_keeps_demolish_and_refuses_evict(game, world, monkeypatch):
    monkeypatch.setitem(game.config.get("housing"), "eviction", {"enabled": False})
    island, town = _setup(game, world)
    assert check_order(game.defs, game.registry, island, "demolish", _payload(town)).ok
    found = check_order(game.defs, game.registry, island, "evict", _payload(town))
    assert not found.ok and found.reason == "reason_eviction_off"


def test_a_democracy_must_evict_inhabited_towns_but_may_demolish_empty_ones(switched, world):
    game = switched
    island, town = _setup(game, world)
    found = check_order(game.defs, game.registry, island, "demolish", _payload(town))
    assert not found.ok and found.reason == "reason_demolish_needs_eviction"
    assert found.args == {"x": town[0], "y": town[1]}
    # 権威主義・全体主義の国は、今までどおり撤去で取り壊せる
    for name in ("authoritarian", "totalitarian"):
        island.regime["politics"] = name
        assert check_order(game.defs, game.registry, island, "demolish", _payload(town)).ok
    # 民主主義の国でも、人の住まない町と町でない施設は撤去できる
    island.regime["politics"] = "democracy"
    island.tile(*town).population = 0
    assert check_order(game.defs, game.registry, island, "demolish", _payload(town)).ok


def test_eviction_pays_homes_and_moving_then_removes_the_town(switched, world):
    game = switched
    island, town = _setup(game, world)
    for shop in [s for s in island.facilities if s.ext.get(fac.SITE) == list(town)]:
        island.facilities.remove(shop)  # 店の補償は別の試験で見る（ここは家と引っ越しだけ）
    home = homes_of(island, game.config)[town]
    floor = fac.floor_of(game.defs, home)
    pub.set_floor(home, floor // 4)  # 床の 4 分の 1 は国の床（補償しない）
    home.economy[fac.HOUSING_CONDITION] = fac.HOUSING_FULL * 9 // 10  # 1 割傷んでいる
    _fund(island, world)
    p = eviction.plan(game.defs, game.config, island, _payload(town))
    # 家の補償 = 床の資材を今の値段で数えた額 × 家計の床の割合 × 傷みの割合
    prices = island.economy.prices
    worth = sum(
        money_of(prices.get(g, 0), q) for g, q in fac.housing_materials(game.defs, floor).items()
    )
    own = floor - floor // 4
    assert (p.own_floor, p.public_floor) == (own, floor // 4)
    assert sum(p.homes.values()) == worth * own // floor * 9 // 10
    assert set(p.homes) <= set(island.economy.households)
    # 引っ越しの運賃は強制移住と同じ式で、いちばん近いほかの町まで
    others = [q for q in homes_of(island, game.config) if q != town]
    distance = freight_rates.Routes(island, game.defs).reach([town], others)
    rate = min(
        to_basis(game.config.get("freight.max_rate")),
        round(to_basis(game.config.get("freight.per_step")) * distance / freight_rates.STEP),
    )
    residents = island.tile(*town).population
    assert p.residents == residents
    assert p.freight == part(residents * island.economy.average_wage, rate) > 0
    ctx = context(game, world)
    open_books(island)
    before = {n: ledger.money(island, household(n)) for n in island.economy.households}
    paid_before = island.economy.freight.get("paid", 0)
    eviction.evict(island, _payload(town), ctx)
    for name, amount in p.homes.items():
        assert ledger.money(island, household(name)) - before[name] == amount
    surcharge = island.economy.freight.get("surcharge", BASIS) or BASIS
    assert island.economy.freight["paid"] - paid_before == p.freight * surcharge // BASIS
    assert island.facility_at(*town) is None
    assert island.tile(*town).population == residents  # 移るのは消費と人口の段
    assert island.stats["population.evicted"] == residents
    entry = next(e for e in island.log if e.kind == "evicted")
    assert entry.args["total"] == p.total == sum(p.homes.values()) + p.freight
    books_ok(game, island)


def test_private_shops_get_their_equipment_value_before_they_close(switched, world):
    game = switched
    island, _ = _setup(game, world)
    shop = next(
        s
        for s in sorted(island.facilities, key=lambda f: f.id)
        if s.ext.get(fac.SITE) and tuple(s.ext[fac.SITE]) != island.capital
    )
    town = tuple(shop.ext[fac.SITE])
    assert island.tile(*town).population > 0
    shop.owner = "private"
    shop.economy["capital"] = 500_000
    shop.economy["depreciated"] = 100_000
    _fund(island, world)
    p = eviction.plan(game.defs, game.config, island, _payload(town))
    assert p.shops == {shop.id: 400_000}
    # 国のお金で動く店（国庫直轄）は国の物なので払わない
    shop.owner = "state"
    assert eviction.plan(game.defs, game.config, island, _payload(town)).shops == {}
    shop.owner = "private"
    ctx = context(game, world)
    open_books(island)
    eviction.evict(island, _payload(town), ctx)
    assert shop not in island.facilities
    paid = [j for j in island.journal if j.kind == eviction.COMPENSATION and j.amount == 400_000]
    assert paid
    books_ok(game, island)


def _foreclosed_shop(game, world, lent=10_000_000):
    """首都でない人の住む町の中の民営の店を、差し押さえ中にする（請求: 未払い賃金 100,000・未払いの
    税 50,000・貸し手 lent）。店のお金は前の持ち主に返し、働き手と在庫もなくして、分ける額を補償か
    足した額だけにする。(島, 町のマス, 店, 請求, 貸し手の銀行)。"""
    island, _ = _setup(game, world)
    shop = next(
        s
        for s in sorted(island.facilities, key=lambda f: f.id)
        if s.ext.get(fac.SITE)
        and tuple(s.ext[fac.SITE]) != island.capital
        and island.tile(*s.ext[fac.SITE]).population > 0
    )
    town = tuple(shop.ext[fac.SITE])
    entity = facility_entity(shop.id)
    ledger.pay(island, entity, household(OWNERS), ledger.money(island, entity), "equity_return")
    shop.owner = "private"
    shop.workers = 0
    shop.stock.clear()
    shop.economy["capital"] = 500_000
    shop.economy["depreciated"] = 100_000
    bank = banks.active_banks(island)[0]
    claims = {
        arrears.WAGES: {household(GENERAL): 100_000},
        arrears.TAXES: 50_000,
        arrears.LOANS: {bank: lent},
    }
    shop.economy["foreclosed"] = {
        "bank": bank,
        "since": world.turn,
        "price": 0,
        "book": 400_000,
        "claims": claims,
        "owner": household(OWNERS),
        "run": False,
    }
    return island, town, shop, claims, bank


def _returned_to_owner(island, shop):
    """店から持ち主へ返したお金の仕訳（出資の払い戻し）の額。"""
    entity = facility_entity(shop.id)
    return sum(
        j.amount
        for j in island.journal
        if j.kind == "equity_return" and ledger.parse(j.credit)[0] == entity
    )


def test_a_foreclosed_shops_compensation_goes_to_its_creditors_first(switched, world):
    """差し押さえ中の店の補償（設備の帳簿の値打ち）は、差し押さえを終えて未払い賃金 → 未払いの税 →
    貸し手の順に払い、元の持ち主へは余りだけ（ネオンの見直し #9627。担保の物の補償金から債権者へ払う
    物上代位）。前は取り壊しの預金の分け方が差し押さえの請求を見ず、補償が丸ごと元の持ち主へ抜けた。"""
    game = switched
    island, town, shop, claims, bank = _foreclosed_shop(game, world)
    _fund(island, world)
    p = eviction.plan(game.defs, game.config, island, _payload(town))
    assert p.shops[shop.id] == 400_000
    ctx = context(game, world)
    open_books(island)
    eviction.evict(island, _payload(town), ctx)
    assert shop not in island.facilities
    assert claims[arrears.WAGES] == {} and claims[arrears.TAXES] == 0
    assert claims[arrears.LOANS] == {bank: 10_000_000 - (400_000 - 150_000)}
    assert _returned_to_owner(island, shop) == 0
    books_ok(game, island)


@pytest.mark.parametrize("on", [False, True])
def test_demolishing_a_town_settles_its_foreclosed_shop_by_the_claims(game, world, monkeypatch, on):
    """撤去で町と一緒に取り壊す差し押さえ中の店も同じ（切り替えによらない。ネオンの見直し #9627）。
    請求を払いきった余りだけが元の持ち主へ戻る。"""
    monkeypatch.setitem(game.config.get("housing"), "eviction", {"enabled": on})
    island, town, shop, claims, bank = _foreclosed_shop(game, world, lent=1_000_000)
    island.regime["politics"] = "authoritarian"
    entity = facility_entity(shop.id)
    ctx = context(game, world)
    open_books(island)
    ledger.pay(island, household(OWNERS), entity, 1_300_000, "capital_injection")
    construction.demolish(island, _payload(town), ctx)
    assert shop not in island.facilities and island.facility_at(*town) is None
    assert claims[arrears.WAGES] == {} and claims[arrears.TAXES] == 0
    assert claims[arrears.LOANS] == {}
    assert _returned_to_owner(island, shop) == 1_300_000 - 150_000 - 1_000_000
    books_ok(game, island)


def test_removing_a_town_drops_its_public_housing_works(switched, world):
    """立ち退きで町を取り壊すと、そのマスに並んでいた国の住宅の工事（PO-55）も取り下げる。残すと、同じ
    ターンの住宅の段が更地に町を建て直していた（ネオンの見直し #9627）。ほかのマスの工事は残す。"""
    game = switched
    island, town = _setup(game, world)
    _fund(island, world)
    state = politics_mod.politics.state_of(island)
    state.update({"seats": 0.9, "elected": 50.0, "support": 50.0})
    homes = homes_of(island, game.config)
    other = next(p for p in sorted(homes) if p != town)
    floor = fac.floor_of(game.defs, homes[town])
    pub.state(island)["works"] = [
        {"x": town[0], "y": town[1], "floor": floor + 50},
        {"x": other[0], "y": other[1], "floor": fac.floor_of(game.defs, homes[other]) + 50},
    ]
    island.orders.append(
        OrderState(id=999_002, seq=1, kind="evict", payload=_payload(town), status=ORDER_PENDING)
    )
    game.engine.run_turn(world)
    order = next(o for o in island.orders if o.id == 999_002)
    assert order.status == "done", (order.status, order.reason)
    assert island.facility_at(*town) is None  # 住宅の段が町を建て直していない
    assert [(w["x"], w["y"]) for w in pub.works_pending(island)] == [other]
    assert any(
        e.kind == "housing_works_dropped" and (e.args["x"], e.args["y"]) == town for e in island.log
    )


def test_demolishing_a_town_drops_its_public_housing_works(game, world):
    """撤去で町を取り壊したときも同じ（切り替えによらない）。国の住宅の置き場のない島では何も作らない。"""
    island, town = _setup(game, world)
    island.regime["politics"] = "authoritarian"
    ctx = context(game, world)
    island.economy.housing.pop(pub.PUBLIC, None)
    assert not pub.drop_works(island, town)
    assert pub.PUBLIC not in island.economy.housing
    pub.state(island)["works"] = [{"x": town[0], "y": town[1], "floor": 999}]
    construction.demolish(island, _payload(town), ctx)
    assert pub.works_pending(island) == []
    assert island.facility_at(*town) is None


def test_planned_economy_pays_only_the_move(switched, world):
    game = switched
    island, town = _setup(game, world, economy="planned")
    home = homes_of(island, game.config)[town]
    assert pub.floor_of(home) == fac.floor_of(game.defs, home)  # 床はみな国の床
    _fund(island, world)
    p = eviction.plan(game.defs, game.config, island, _payload(town))
    assert p.homes == {} and p.own_floor == 0
    assert p.total == p.freight + sum(p.shops.values())


def test_refusals(switched, world, monkeypatch):
    game = switched
    island, town = _setup(game, world)
    homes = homes_of(island, game.config)
    empty = next(
        (t.x, t.y)
        for t in island.tiles
        if (t.x, t.y) not in homes and island.facility_at(t.x, t.y) is None and 0 < t.x and 0 < t.y
    )

    def reason(pos):
        with pytest.raises(OrderFailed) as e:
            eviction.plan(game.defs, game.config, island, _payload(pos))
        return e.value.reason

    _fund(island, world)
    assert reason(empty) == "reason_eviction_not_town"
    assert reason(island.capital) == "reason_capital_building"
    assert reason((island.size, 0)) == "reason_out_of_bounds"
    monkeypatch.setattr(eviction.funds, "available", lambda *a, **k: 0)
    assert reason(town) == "reason_treasury_short"
    monkeypatch.undo()
    monkeypatch.setitem(game.config.get("housing"), "eviction", {"enabled": True})
    island.tile(*town).population = 0
    assert reason(town) == "reason_eviction_empty"
    island.tile(*town).population = 100
    for other in [f for f in island.facilities if fac.is_housing(game.config, f)]:
        if (other.x, other.y) != town:
            island.facilities.remove(other)
    assert reason(town) == "reason_eviction_no_other_town"


def test_a_democracy_needs_a_parliament_majority(switched, world):
    game = switched
    assert game.defs.orders["evict"]["parliament"] == "majority"
    island, town = _setup(game, world)
    ctx = context(game, world)
    order = OrderState(id=1, seq=1, kind="evict", payload=_payload(town))
    state = politics_mod.politics.state_of(island)
    state.update({"seats": 0.4, "elected": 50.0, "support": 50.0})
    with pytest.raises(OrderFailed) as e:
        politics_mod.parliament_gate(island, order, ctx)
    assert e.value.reason == "reason_parliament_rejected"
    state["seats"] = 0.6
    politics_mod.parliament_gate(island, order, ctx)


def test_the_order_runs_in_a_turn_and_the_people_move_to_other_towns(switched, world):
    game = switched
    island, town = _setup(game, world)
    _fund(island, world)
    state = politics_mod.politics.state_of(island)
    state.update({"seats": 0.9, "elected": 50.0, "support": 50.0})
    people = sum(t.population for t in island.tiles)
    residents = island.tile(*town).population
    island.orders.append(
        OrderState(id=999_001, seq=1, kind="evict", payload=_payload(town), status=ORDER_PENDING)
    )
    game.engine.run_turn(world)
    order = next(o for o in island.orders if o.id == 999_001)
    assert order.status == "done", (order.status, order.reason)
    assert island.facility_at(*town) is None
    assert island.tile(*town).population == 0
    # 立ち退いた人は島のほかのマスに移った（亡くなる・生まれる・国をまたぐ移民の分の増減だけ）
    assert abs(sum(t.population for t in island.tiles) - people) < residents // 10
    assert any(e.kind == "evicted" for e in island.log)
    assert funds.available(island, Payer(ledger.GOV)) >= 0
