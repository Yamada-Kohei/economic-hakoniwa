"""市中銀行が国債を新しく買わない国（命令 set_bank_bond_ban。台帳 W-439・FX-120）。

国は、資本取引を自由にしたまま、国債を出した国を名指しして、自国の市中銀行に新しく買わせないことが
できる。止まるのは市中銀行が新しく買う分だけで、持っている国債・政府と中央銀行の売り買い・相手の国の
銀行の買いは変わらない。
"""

from __future__ import annotations

import copy
import json

import pytest

from hakoniwa_core import ledger
from hakoniwa_core.log import format_log
from hakoniwa_core.registry import OrderFailed
from hakoniwa_core.simulate import world_digest
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.state.serialize import world_from_dict, world_to_dict
from hakoniwa_core.trade import abroad, policy
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.units import to_basis
from tests.core.test_finance import context
from tests.core.test_phase3_3 import _give_fx, _pair, run_checked
from tests.core.test_trade import run

BASE_TURNS = 40
BANK = ledger.bank_entity(0)


@pytest.fixture(scope="module")
def game():
    from hakoniwa_core.game import load_game

    return load_game()


@pytest.fixture(scope="module")
def base(game):
    """標準の計画で BASE_TURNS ターン回した 6 島（市場・混合・計画経済が 2 つずつ）。"""
    world = generate_world(1, 6, game.config, game.defs)
    run(game, world, BASE_TURNS)
    return world


@pytest.fixture
def world(base):
    """どの国も資本取引を自由にした世界の写し。"""
    out = copy.deepcopy(base)
    for island in out.islands.values():
        island.policy.capital_controls = policy.FREE
    return out


@pytest.fixture
def rich_banks(monkeypatch):
    """銀行の資本と準備の余りは世界の道筋で変わる（足りないと外貨を持たない）ので、足りている
    ことにする。"""
    from hakoniwa_core.economy import banks

    monkeypatch.setattr(banks, "capital_ratio", lambda *a, **k: 1.0)
    monkeypatch.setattr(banks, "excess_reserves", lambda *a, **k: 10**12)


def _trio(world):
    """為替のレートのある (島, 相手の通貨の国) と、もう 1 つの国。小さな世界では、島がレートを持つ
    のは貿易圏の決済通貨の 1 つだけなので、もう 1 つの国の通貨にも初めのレートを置く。"""
    holder, issuer = _pair(world)
    third = next(i for i in world.islands.values() if i.id not in (holder.id, issuer.id))
    fxrates.rates(holder)[str(third.id)] = fxrates.initial_rate(holder, third)
    return holder, issuer, third


def _pays(holder, issuer, points):
    """issuer の国債の利回りを、値下がりの率を引いて holder の国債より points（1万分の1）高く
    する。"""
    falling = to_basis(abroad.depreciation(holder, issuer.id))
    gap = abroad.mean_yield(holder) + falling + points - abroad.mean_yield(issuer)
    issuer.economy.finance["yields"] = [y + gap for y in issuer.economy.finance["yields"]]


def _ban(game, world, holder, issuer, **extra):
    """命令を、確かめを通してから行う（貿易の段がログに書くところまで）。"""
    payload = {"issuer": issuer.id, **extra}
    apply, check = policy.ORDERS["set_bank_bond_ban"]
    check(holder, payload, game.defs)
    apply(holder, payload, context(game, world))
    before = len(holder.log)
    policy.write_notes(world, holder)
    return holder.log[before:]


def test_banks_choose_the_next_country_when_the_best_one_is_banned(game, world, rich_banks):
    holder, best, second = _trio(world)
    for other in world.islands.values():  # ほかの国は割に合わない
        if other.id != holder.id:
            _pays(holder, other, 0)
    _pays(holder, best, 900)
    _pays(holder, second, 500)

    def pick():
        return abroad.bank_pick(world, game.defs, game.config, holder, world.turn)

    def currencies():
        needs = abroad.bank_needs(world, game.defs, game.config, holder, world.turn)
        return {c for wanted in needs.values() for c in wanted}

    assert pick() == best.id and currencies() == {best.id}
    _ban(game, world, holder, best)
    assert pick() == second.id and currencies() == {second.id}
    _ban(game, world, holder, second)
    # 割に合う国が残っていないので、外貨を持とうとしない（持っている外貨は貿易の段で売る）
    assert pick() is None and currencies() == set()
    assert holder.policy.bank_bond_bans == sorted([best.id, second.id])
    _ban(game, world, holder, best, lift=True)
    assert pick() == best.id
    assert holder.policy.bank_bond_bans == [second.id]


def test_only_new_purchases_by_the_banks_of_that_country_stop(game, world):
    holder, issuer, third = _trio(world)
    defs = game.defs
    _ban(game, world, holder, issuer)
    assert not abroad.may_buy(world, defs, holder, BANK, issuer)
    assert abroad.may_buy(world, defs, holder, BANK, third)
    # 政府と中央銀行、相手の国の銀行、ほかの国の銀行は、今までどおり買える
    for entity in policy.HOLDERS:
        assert abroad.may_buy(world, defs, holder, entity, issuer)
    assert abroad.may_buy(world, defs, issuer, BANK, holder)
    assert abroad.may_buy(world, defs, third, BANK, issuer)
    # 禁輸ではないので、貿易は止まらない
    assert not policy.blocked(world, holder.id, issuer.id, "")
    assert not policy.blocked(world, holder.id, issuer.id, "coal")


def test_banks_send_no_order_for_a_banned_country_but_keep_what_they_hold(game, world):
    """国債の段の注文: 購入を止めた国の国債へは、その国の外貨を持っていても注文を出さない。持って
    いる国債は売らず、満期まで持つ。政府の注文は変わらない。"""
    holder, issuer, _ = _trio(world)
    from hakoniwa_core.economy import banks

    bank = banks.active_banks(holder)[0]
    _give_fx(world, holder, bank, issuer.id, 100_000)
    _give_fx(world, holder, ledger.GOV, issuer.id, 100_000)
    holder.policy.foreign_bonds = {"gov": {str(issuer.id): 5_000}}
    ctx = context(game, world)

    def bidders():
        bids = abroad.orders(world, ctx).get(issuer.id, [])
        return {b.entity: b for b in bids if b.holder == holder.id}

    before = bidders()
    assert before[bank].budget >= 100_000 and before["gov"].budget == 5_000
    held = json.dumps(abroad.table(holder), sort_keys=True)
    _ban(game, world, holder, issuer)
    after = bidders()
    assert not any(ledger.is_bank(entity) for entity in after)
    assert after["gov"].budget == 5_000 and after["gov"].sell == 0
    assert json.dumps(abroad.table(holder), sort_keys=True) == held


def test_the_order_is_refused_when_it_changes_nothing(game, world):
    holder, issuer, _ = _trio(world)

    def reason(payload):
        with pytest.raises(OrderFailed) as e:
            policy.check_bank_bond_ban(holder, payload, game.defs)
        return e.value.reason

    assert reason({"issuer": holder.id}) == "reason_contract_partner"
    assert reason({"issuer": issuer.id, "lift": True}) == "reason_already_done"
    _ban(game, world, holder, issuer)
    assert reason({"issuer": issuer.id}) == "reason_already_done"
    assert reason({"issuer": issuer.id, "lift": False}) == "reason_already_done"
    policy.check_bank_bond_ban(holder, {"issuer": issuer.id, "lift": True}, game.defs)


def test_the_log_names_the_country(game, world):
    holder, issuer, _ = _trio(world)
    [entry] = _ban(game, world, holder, issuer)
    assert entry.kind == "bank_bond_ban_set"
    text = format_log(game.defs, entry.kind, entry.args)
    assert f"{issuer.name}の国債を新しく買わない" in text
    [entry] = _ban(game, world, holder, issuer, lift=True)
    assert entry.kind == "bank_bond_ban_lifted"
    assert f"{issuer.name}の国債をまた買える" in format_log(game.defs, entry.kind, entry.args)


def test_the_list_is_saved_and_old_saves_load(world):
    holder, issuer, _ = _trio(world)
    holder.policy.bank_bond_bans = [issuer.id]
    data = json.loads(json.dumps(world_to_dict(world), ensure_ascii=False))
    assert world_from_dict(data).islands[holder.id].policy.bank_bond_bans == [issuer.id]
    for row in data["islands"]:
        row["policy"].pop("bank_bond_bans")
    assert all(i.policy.bank_bond_bans == [] for i in world_from_dict(data).islands.values())


def test_banks_buy_no_more_bonds_of_banned_countries_while_the_world_runs(game, world, monkeypatch):
    """世界を回す: 購入を止めた国の国債を、市中銀行が持つ額は増えない（何もしない世界では増える）。
    お金と国債の突き合わせは、どちらの世界でも毎ターン合う（run_checked）。"""
    # 利回りの差は世界の道筋で変わるので、差がなくても外国の国債を買うことにする
    monkeypatch.setitem(game.config.raw["banking"], "foreign_margin", -1.0)

    def grown(w, bans):
        """6 ターンの間に、市中銀行の持つ額が前のターンより増えた（島, 国債を出した国）の組。"""
        held = {}
        for island in w.islands.values():
            island.policy.bank_bond_bans = sorted(set(w.islands) - {island.id}) if bans else []
            held[island.id] = _bank_faces(island)
        out = set()

        def each(now):
            for island in now.islands.values():
                faces = _bank_faces(island)
                old = held[island.id]
                out.update((island.id, key) for key, f in faces.items() if f > old.get(key, 0))
                held[island.id] = faces

        run_checked(game, w, 6, each)
        return out

    assert grown(copy.deepcopy(world), bans=False)
    assert grown(world, bans=True) == set()


def _bank_faces(island):
    """市中銀行が持つ外国の国債の額面（国債を出した国ごと）。"""
    out = {}
    for entity, rows in abroad.table(island).items():
        if ledger.is_bank(entity):
            for key, (face, _cost, _value) in rows.items():
                out[key] = out.get(key, 0) + face
    return out


def test_an_empty_list_changes_nothing(game, base):
    """一覧が空なら（初めはどの国も空）、項目を足す前の保存データから続けた世界と同じに進む。"""
    old = world_to_dict(base)
    for row in old["islands"]:
        assert row["policy"].pop("bank_bond_bans") == []
    before, after = world_from_dict(old), copy.deepcopy(base)
    # 標準の計画が次の命令を作るのに読む、前のターンの統計・市場・約定は、保存データに入らない
    for i, was in copy.deepcopy(base).islands.items():
        island = before.islands[i]
        island.stats, island.markets, island.trades = was.stats, was.markets, was.trades
    run(game, before, 2)
    run(game, after, 2)
    assert world_digest(before) == world_digest(after)
