"""戦争と、荷を運ぶ船の国（SH-07。trade.contract_carriage。タブ 19）。

見張りと封鎖の艦が貿易の船を襲うかは、荷の買い手だけでなく船の国でも決まる。ほかの国に貸す船は、沈められ
うる海へ出さない。戦争の危険の上乗せは、その船を実際に沈める艦だけを数える。
"""

from __future__ import annotations

import copy
from collections import Counter

import pytest

from hakoniwa_core import stock
from hakoniwa_core.diplomacy import war
from hakoniwa_core.log import format_log
from hakoniwa_core.military import naval
from hakoniwa_core.modules.trade import FOREIGN, check
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.trade import blocs, contracts, shipping_of, ships, tenders, world_state
from hakoniwa_core.trade import money as fxmoney
from hakoniwa_core.trade.contracts import BY_SELLER
from tests.core.test_contract_carriage import (  # noqa: F401
    MILLI,
    _deal,
    _idle,
    _load,
    _loads,
    _purse,
    carriage_off,
    carriage_on,
)
from tests.core.test_military_naval import cell, put_fleet, shipment
from tests.core.test_trade import game, run, traded  # noqa: F401
from tests.core.test_trade_charter import _empty, _round

ATTACKER, BUYER, LENDER = 1, 2, 3


@pytest.fixture
def world(game):  # noqa: F811
    """建国したての 4 島。売り手は島 1 と島 4 のどちらか。"""
    return generate_world(7, 4, game.config, game.defs)


def _watch(world, game, owner, island_id, ships_=3):  # noqa: F811
    """owner の国の艦隊が、島 island_id の沖で見張る。"""
    return put_fleet(world, game, owner, "corvette", ships_, *cell(world, island_id), duty="watch")


# --- 艦が船をどうするか -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("enemies", "flag", "strict", "expected"),
    [
        ([BUYER], BUYER, False, naval.SUNK),  # 戦っている国の荷を、その国の船で
        ([BUYER], LENDER, False, naval.TURNED),  # 中立の国の船
        ([BUYER], LENDER, True, naval.SUNK),  # 中立の船も沈める命令の国
        ([BUYER], naval.NO_FLAG, False, naval.TURNED),  # 外国の船
        ([BUYER], naval.NO_FLAG, True, naval.SUNK),
        ([LENDER], LENDER, False, naval.SUNK),  # 買い手は中立でも、船の国と戦っている
        ([LENDER], BUYER, False, None),  # 戦っている国の荷でも船でもない
        ([BUYER], ATTACKER, False, None),  # 艦を出した国の船
        ([], LENDER, True, None),
    ],
)
def test_a_fleet_looks_at_the_flag_of_the_ship(world, enemies, flag, strict, expected):
    for enemy in enemies:
        war.declare(world, ATTACKER, enemy, world.turn)
    world.islands[ATTACKER].policy.sink_neutral_ships = strict
    assert naval.fate(world, ATTACKER, BUYER, flag, world.turn + 1) == expected


def _ends(game, world, by_flag, ids=range(60), **cargo):  # noqa: F811
    """島 1 から島 2 への荷を、番号だけ替えて何度も試した結果と、残った艦隊。"""
    turn = world.turn + 1
    out = []
    for number in ids:
        w = copy.deepcopy(world)
        s = {**shipment(w, loaded=turn - 4), "id": number, **cargo}
        watchers = naval.hunters(w, game.defs, game.config)
        groups = naval.blockades(w, game.defs, game.config, turn)
        end = naval.shipment_outcome(
            w, game.defs, game.config, turn, s, watchers, groups, by_flag=by_flag
        )
        out.append((end, [(f["id"], f["ships"]) for f in w.ext["military"]["units"]]))
    return out


@pytest.mark.parametrize("escorts", [0, 3])
def test_the_buyers_own_ship_ends_the_same_in_both_rules(game, world, escorts):  # noqa: F811
    """買い手の自分の船では、船の国を見る形も前の形も、同じ乱数から同じ結果になる（護衛が先に沈める艦
    も同じ）。"""
    war.declare(world, ATTACKER, BUYER, world.turn)
    _watch(world, game, ATTACKER, 1)
    put_fleet(world, game, ATTACKER, "corvette", 4, *cell(world, BUYER), duty="blockade")
    if escorts:
        put_fleet(world, game, BUYER, "frigate", escorts, 0, 0, duty="escort")
    before, after = (_ends(game, world, by_flag) for by_flag in (False, True))
    assert before == after
    counts = Counter(end for end, _ in after)
    assert counts[naval.SUNK] and counts[None]
    fleets = {tuple(f) for _, f in after}
    assert (len(fleets) > 1) is (escorts > 0)


def test_a_lent_ship_meets_the_enemies_of_its_own_country(game, world):  # noqa: F811
    """荷の買い手が中立でも、船の国と戦っている国の艦は、その船を沈める。買い手の自分の船なら襲わない。
    前の形では、どちらも襲われなかった。"""
    war.declare(world, ATTACKER, LENDER, world.turn)
    _watch(world, game, ATTACKER, 1)

    def ends(by_flag, **cargo):
        return {end for end, _ in _ends(game, world, by_flag, range(20), **cargo)}

    assert ends(False, carrier=LENDER) == {None}
    assert ends(True, carrier=LENDER) == {None, naval.SUNK}
    assert ends(True) == {None}
    assert ends(True, foreign=True) == {None}


def test_a_neutral_ship_carrying_enemy_cargo_is_turned_back(game, world):  # noqa: F811
    """買い手とだけ戦っている国の艦は、中立の国の船と外国の船を追い返す（沈めない）。自分の国の船は襲わ
    ない。"""
    war.declare(world, ATTACKER, BUYER, world.turn)
    _watch(world, game, ATTACKER, 1)

    def ends(**cargo):
        return {end for end, _ in _ends(game, world, True, range(20), **cargo)}

    assert ends(carrier=LENDER) == ends(foreign=True) == {None, naval.TURNED}
    assert ends(carrier=ATTACKER) == {None}
    world.islands[ATTACKER].policy.sink_neutral_ships = True
    assert ends(carrier=LENDER) == ends(foreign=True) == {None, naval.SUNK}


@pytest.mark.parametrize(("duty", "ships_"), [("watch", 3), ("blockade", 1)])
def test_fleets_that_turn_ships_back_do_not_shield_them(game, world, duty, ships_):  # noqa: F811
    """追い返すだけの国の艦が同じ海にいても、船の国と戦っている国の艦が沈める船は減らない（国の番号の若
    い艦だけを見て決めない）。"""
    turn = world.turn + 1
    port = {"loaded": turn - 5, "arrive": turn + 1, "carrier": LENDER}  # 買い手の港の前

    def ends():
        return [end for end, _ in _ends(game, world, True, **port)]

    for enemy in (BUYER, LENDER):
        war.declare(world, 4, enemy, world.turn)
    put_fleet(world, game, 4, "corvette", ships_, *cell(world, BUYER), duty=duty)
    alone = ends()
    assert set(alone) == {None, naval.SUNK}
    war.declare(world, ATTACKER, BUYER, world.turn)
    put_fleet(world, game, ATTACKER, "corvette", ships_, *cell(world, BUYER), duty=duty)
    both = ends()
    assert set(both) == {None, naval.SUNK, naval.TURNED}
    assert [end == naval.SUNK for end in both] == [end == naval.SUNK for end in alone]


@pytest.mark.parametrize("duty", ["watch", "blockade"])
def test_a_buyer_does_not_sink_its_own_cargo(game, world, duty):  # noqa: F811
    """船出の後に買い手と船の国が戦争になっても、買い手の艦は、自分の荷を運ぶ船を襲わない。船の国の護衛
    も買い手の艦を撃たず、沈む見込みにも数えない。"""
    for enemy in (1, LENDER):
        war.declare(world, BUYER, enemy, world.turn)
    put_fleet(world, game, BUYER, "corvette", 3, *cell(world, 1), duty=duty)
    put_fleet(world, game, LENDER, "frigate", 3, 0, 0, duty="escort")
    fleets = [(f["id"], f["ships"]) for f in world.ext["military"]["units"]]
    assert _ends(game, world, True, range(20), carrier=LENDER) == [(None, fleets)] * 20
    path, turn = naval.route_cells(world, BUYER, 1), world.turn + 1
    assert naval.risk(world, game.defs, game.config, turn, BUYER, path, flag=LENDER) == 0


def test_only_escorts_at_war_with_the_attacker_shoot(game, world):  # noqa: F811
    """中立の買い手の護衛は、船の国と戦っている国の艦を沈めない（結果も変えない）。船の国の護衛は沈める。"""
    war.declare(world, ATTACKER, LENDER, world.turn)
    hunter = _watch(world, game, ATTACKER, 1)

    def ends():
        rows = _ends(game, world, True, carrier=LENDER)
        return [end for end, _ in rows], {dict(fleets).get(hunter["id"], 0) for _, fleets in rows}

    alone, left = ends()
    assert left == {hunter["ships"]}
    put_fleet(world, game, BUYER, "frigate", 3, 0, 0, duty="escort")
    assert ends() == (alone, left)
    put_fleet(world, game, LENDER, "frigate", 3, 0, 0, duty="escort")
    guarded, left = ends()
    assert min(left) < hunter["ships"]
    assert guarded.count(naval.SUNK) < alone.count(naval.SUNK)


def test_a_blockade_of_the_other_port_still_turns_neutral_ships_back(game, world):  # noqa: F811
    """売り手の港を封じる国が、買い手とも船の国とも戦っていなければ、荷を積んだ船は追い返す。封鎖する国
    の船だけは通る。"""
    world = copy.deepcopy(world)
    war.declare(world, 4, 1, world.turn)
    full = naval.cfg_of(game.config)["blockade_full"]
    put_fleet(world, game, 4, "corvette", full, *cell(world, 1), duty="blockade")
    turn = world.turn + 1
    groups = naval.blockades(world, game.defs, game.config, turn)

    def end(**cargo):
        # 荷を積む区画（売り手の港）にいる船
        s = {**shipment(world, loaded=turn - 3), **cargo}
        assert naval.position(world, s, turn)[0] == cell(world, 1)
        return naval.shipment_outcome(
            world, game.defs, game.config, turn, s, [], groups, by_flag=True
        )

    assert end() == end(carrier=LENDER) == end(foreign=True) == naval.TURNED
    assert end(carrier=4) is None
    assert end(carrier=1) == naval.SUNK  # 封鎖されている国の船


@pytest.mark.parametrize("escorts", [0, 3])
def test_escorts_do_not_lift_a_blockade_that_turns_ships_back(game, world, escorts):  # noqa: F811
    """見張りの艦がいない海で、買い手の護衛がいても、追い返すだけの封鎖は中立の国の船を追い返す（護衛に
    撃つ相手がいない時に、封鎖を見ずに終わらない）。"""
    war.declare(world, ATTACKER, BUYER, world.turn)
    full = naval.cfg_of(game.config)["blockade_full"]
    put_fleet(world, game, ATTACKER, "corvette", full, *cell(world, BUYER), duty="blockade")
    if escorts:
        put_fleet(world, game, BUYER, "frigate", escorts, 0, 0, duty="escort")
    turn = world.turn + 1
    port = {"loaded": turn - 5, "arrive": turn + 1}  # 買い手の港の前

    def ends(**cargo):
        return {end for end, _ in _ends(game, world, True, range(5), **port, **cargo)}

    assert ends(carrier=LENDER) == ends(foreign=True) == {naval.TURNED}
    assert ends() == {naval.SUNK}  # 買い手の自分の船


def test_escorts_of_the_ships_country_protect_it(game, world):  # noqa: F811
    """護衛は、買い手の国と船の国の物が守る。襲う国と戦っていない国の護衛は撃てないので、見込みを下げ
    ない。"""
    war.declare(world, ATTACKER, LENDER, world.turn)
    _watch(world, game, ATTACKER, 1, 1)
    path, turn = naval.route_cells(world, BUYER, 1), world.turn + 1

    def risk(flag=LENDER):
        return naval.risk(world, game.defs, game.config, turn, BUYER, path, flag=flag)

    bare = risk()
    assert bare > 0 and risk(BUYER) == 0
    put_fleet(world, game, BUYER, "frigate", 1, 0, 0, duty="escort")
    assert risk() == bare  # 買い手は中立
    put_fleet(world, game, LENDER, "frigate", 1, 0, 0, duty="escort")
    guarded = risk()
    assert 0 < guarded < bare
    war.declare(world, ATTACKER, BUYER, world.turn)
    assert risk() < guarded  # 買い手も戦争に入ると、買い手の護衛も戦う


# --- 船を貸す・運賃 -------------------------------------------------------------------------------


@pytest.fixture
def at_war(game, traded):  # noqa: F811
    """貿易圏の 4 島のうち、島 4 が島 3 と戦い、島 1 と島 2 の間の海を見張っている世界。"""
    world = copy.deepcopy(traded[0])
    war.declare(world, 4, LENDER, world.turn)
    _watch(world, game, 4, BUYER, 6)
    return world


def test_ships_are_not_lent_into_waters_where_they_would_be_sunk(  # noqa: F811
    game,  # noqa: F811
    at_war,
    carriage_on,  # noqa: F811
    monkeypatch,
):
    """契約の荷も圏の荷も、船の国と戦っている艦の見張る航路へは、ほかの国の船を借りて出さない。見張る国
    の船と、見張りのない航路の船は借りられる。"""
    world = at_war
    [bloc] = blocs.blocs(world)
    seller, buyer = world.islands[1], world.islands[BUYER]
    for i in (1, BUYER):
        _empty(game, world, i)
    r = _round(game, world)
    lenders = r.carriage._lenders(seller, buyer, buyer, "coal")
    assert [o.id for o in lenders] == [1, 4]
    carriers = [o.id for o, _ in r._carriage(bloc, buyer, seller, "coal", 10**9)]
    assert carriers == [4, FOREIGN.id]
    assert r._exposed(world.islands[LENDER], buyer, seller)
    _empty(game, world, 4)
    c = _deal(game, world, 1, BUYER, 30)
    _purse(world, BUYER, 1, 10**6)
    _load(game, world)
    assert _loads(c) == [(FOREIGN.id, 30 * MILLI)]  # 空いている船は島 3 の物だけ
    monkeypatch.setitem(game.config.raw["trade"]["foreign_carrier"], "enabled", False)
    assert _round(game, world)._reach(buyer, bloc, "coal") == 0


@pytest.mark.parametrize("duty", ["watch", "blockade"])
def test_neutral_ships_are_lent_if_they_would_only_be_turned_back(  # noqa: F811
    game,  # noqa: F811
    traded,  # noqa: F811
    carriage_on,  # noqa: F811
    duty,
):
    """買い手と戦っている国の艦が航路を見張るか封鎖している時、中立の国は、追い返されるだけなら船を貸し、
    中立の船も沈める命令の国なら貸さない。"""
    world = copy.deepcopy(traded[0])
    war.declare(world, 4, BUYER, world.turn)
    put_fleet(world, game, 4, "corvette", 6, *cell(world, BUYER), duty=duty)
    seller, buyer = world.islands[1], world.islands[BUYER]

    def lenders():
        carriage = _round(game, world).carriage
        return [o.id for o in carriage._lenders(seller, buyer, buyer, "coal")]

    assert lenders() == [1, LENDER]
    world.islands[4].policy.sink_neutral_ships = True
    assert lenders() == []


def test_lent_ships_go_as_before_when_the_switch_is_off(  # noqa: F811
    game,  # noqa: F811
    at_war,
    carriage_off,  # noqa: F811
    monkeypatch,
):
    monkeypatch.setitem(game.config.raw["trade"]["foreign_carrier"], "enabled", False)
    world = at_war
    [bloc] = blocs.blocs(world)
    seller, buyer = world.islands[1], world.islands[BUYER]
    for i in (1, BUYER, 4):
        _empty(game, world, i)
    r = _round(game, world)
    assert [o.id for o, _ in r._carriage(bloc, buyer, seller, "coal", 1_000)] == [LENDER]
    assert r._reach(buyer, bloc, "coal") > 0


def test_the_surcharge_counts_only_fleets_that_would_sink_the_ship(  # noqa: F811
    game,  # noqa: F811
    traded,  # noqa: F811
    carriage_on,  # noqa: F811
    monkeypatch,
):
    """買い手と戦う国の艦は、中立の船と外国の船を追い返すだけなので、その運賃は上がらない。買い手の自分
    の船は、沈む見込みの分だけ上がる。切の世界では、だれの船でも上がる（今までどおり）。"""
    world = copy.deepcopy(traded[0])
    war.declare(world, 4, BUYER, world.turn)
    _watch(world, game, 4, BUYER, 6)
    seller, buyer = world.islands[1], world.islands[BUYER]
    r = _round(game, world)
    own, lent, foreign = (
        r._war_risk(1_000, buyer, seller, flag) for flag in (BUYER, LENDER, naval.NO_FLAG)
    )
    assert own > 1_000 and lent == foreign == 1_000
    assert r._war_risk(1_000, buyer, seller) == own  # 船の国を書かなければ、買い手の船
    world.islands[4].policy.sink_neutral_ships = True
    r = _round(game, world)
    assert r._war_risk(1_000, buyer, seller, naval.NO_FLAG) == own
    world.islands[4].policy.sink_neutral_ships = False
    monkeypatch.setitem(game.config.raw["trade"]["contract_carriage"], "enabled", False)
    r = _round(game, world)
    assert {r._war_risk(1_000, buyer, seller, f) for f in (BUYER, LENDER, naval.NO_FLAG)} == {own}


# --- 沈んだ時の知らせと、不足のわけ --------------------------------------------------------------


@pytest.mark.parametrize(
    ("hired", "buyers_log", "owner", "owners_log", "country"),
    [
        ({"carrier": 3}, "chartered", 3, "lent_ship_sunk", "島2"),  # 買い手が借りた船
        ({"carrier": 1, "arranger": 1}, "arranged", 1, "sent_ship_sunk", "島2"),  # 売り手の船
        ({"carrier": 3, "arranger": 1}, "arranged", 3, "lent_ship_sunk", "島1"),  # 売り手が借りた
    ],
)
def test_who_is_told_about_a_sunk_ship(  # noqa: F811
    game,  # noqa: F811
    traded,  # noqa: F811
    hired,
    buyers_log,
    owner,
    owners_log,
    country,
):
    world = copy.deepcopy(traded[0])
    r = _round(game, world)
    s = {"id": 998, "to": BUYER, "good": "coal", "batches": [[0, 1_000]], "load": 1_000, **hired}
    fleet = shipping_of(world.islands[owner], game.config)
    buyer, lost = world.islands[BUYER].log, world.islands[owner].log
    for sink, what in ((r._sink_ship, "ship_sunk_out"), (r._sink_cargo, "ship_sunk_cargo")):
        ships.occupy(fleet, 998, 500)
        afloat = ships.fleet(fleet)
        sink(world.islands[BUYER], s)
        assert ships.fleet(fleet) < afloat
        assert buyer[-1].kind == f"{buyers_log}_{what}"
        assert world.islands[owner].name in format_log(game.defs, buyer[-1].kind, buyer[-1].args)
        assert (lost[-1].kind, lost[-1].args["country"]) == (owners_log, country)
        for log in (buyer, lost):
            assert "{" not in format_log(game.defs, log[-1].kind, log[-1].args)


def test_the_buyer_hears_that_the_sellers_ship_was_turned_back(  # noqa: F811
    game,  # noqa: F811
    traded,  # noqa: F811
    carriage_on,  # noqa: F811
    monkeypatch,
):
    """売り手の船（中立の国の船）が封鎖で追い返されると、買い手には「荷を運ぶ相手の国の船」と知らせる。"""
    monkeypatch.setattr(naval, "blockade_share", lambda config, ships_: 1.0)
    world = copy.deepcopy(traded[0])
    c = _deal(game, world, 1, BUYER, 5, price=9_000, carriage=BY_SELLER)
    _purse(world, BUYER, 1, 10**6)
    _load(game, world)
    world.turn += 1
    war.declare(world, 4, BUYER, world.turn - 1)
    put_fleet(world, game, 4, "corvette", 6, *cell(world, BUYER), duty="blockade")
    ours = [
        s for s in world_state(world)["shipments"] if (s["kind"], s["ref"]) == ("contract", c["id"])
    ]
    world_state(world)["shipments"] = ours
    [s] = ours
    # 荷を積んで戻り、買い手の港の前まで来たところ（封鎖の艦と同じ区画）
    s["loaded"], s["arrive"] = world.turn + 1 - 2 * s["oneway"], world.turn + 1
    assert naval.position(world, s, world.turn + 1) == (cell(world, BUYER), True)
    _round(game, world)._intercept()
    assert s["arrive"] == world.turn + 2 and s["delay"] == 1
    entry = world.islands[BUYER].log[-1]
    assert entry.kind == "arranged_turned_back"
    text = format_log(game.defs, entry.kind, entry.args)
    assert text.startswith("荷を運ぶ島1の船が") and "{" not in text


def test_a_third_partys_blockade_carries_no_penalty(game, traded, carriage_on):  # noqa: F811
    """当事者どうしの戦争の封鎖に、第三国の封鎖が重なったターンは罰金なし。どちらも、不足を記録するの
    は圏の荷を積んだ後（finish）の 1 度だけ。"""
    world = copy.deepcopy(traded[0])
    c = _deal(game, world, 1, BUYER, 10, tender=1)
    war.declare(world, BUYER, 1, world.turn - 5)
    war.declare(world, LENDER, BUYER, world.turn - 5)
    full = naval.cfg_of(game.config)["blockade_full"]
    put_fleet(world, game, 1, "corvette", full, *cell(world, BUYER), duty="blockade")
    third = put_fleet(world, game, LENDER, "corvette", full, *cell(world, BUYER), duty="blockade")
    _load(game, world, lambda r: tenders.claims(world) == [] or pytest.fail("早く記録した"))
    assert (c["short_why"], c["short"]) == ("blockade", 10 * MILLI)
    assert contracts.fault_of(c) is None
    assert tenders.claims(world) == []
    third.pop("duty")
    _load(game, world)
    [claim] = tenders.claims(world)
    assert (claim["payer"], claim["why"], claim["qty"]) == (BUYER, "blockade", 10 * MILLI)


def test_books_agree_when_ships_of_several_countries_are_sunk(game, traded, carriage_on):  # noqa: F811
    """戦争の海で、借りた船・売り手の船・自分の船の荷が沈み、追い返されても、帳簿と外貨が毎ターン合う。"""
    world = copy.deepcopy(traded[0])
    deals = [
        _deal(game, world, 1, BUYER, 20, price=9_000),
        _deal(game, world, LENDER, BUYER, 20, currency=3, price=9_000, carriage=BY_SELLER),
        _deal(game, world, 1, LENDER, 20, price=9_000),
    ]
    war.declare(world, 4, LENDER, world.turn)
    for island_id in (1, BUYER, LENDER):
        _watch(world, game, 4, island_id, 8)
    for i in (BUYER, LENDER):
        _idle(game, world, i, 5_000)

    def feed(island):
        for c in deals:
            if c["seller"] == island.id:
                stock.add(island.warehouse, "coal", c["qty"], world.turn, game.defs.goods)
        return []

    sunk = Counter()

    def each(w):
        assert check(w) == []
        assert fxmoney.reconcile(w) == []
        for i in w.islands.values():
            assert i.stats["gdp"] == i.stats["gdp.spending"], (w.turn, i.id)
            assert i.stats["bop.current"] == i.stats["bop.financial"], (w.turn, i.id)
            sunk[i.id] += i.stats.get("trade.ships_sunk", 0)

    run(game, world, 6, each, extra=feed)
    assert all(c["delivered"] > 0 for c in deals)
    assert sunk[LENDER] > 0 and sunk[1] == 0  # 沈むのは、戦っている国の船だけ
