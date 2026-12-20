"""留守の国の通貨の融通の借りを、ほかの外貨で返す（FX-104。公開世界の掲示板 t/25 #158）。

小さな世界で、島 1 が借り手、島 2 が圏の貸し手、島 3 が留守の発行国（借りの通貨 Z = 3）、島 4 が
払いに使う外貨 W = 4 の発行国。Z の圏は 1・2・3、W の圏は 1・2・3・4。
"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core import ledger
from hakoniwa_core.economy import export_plan
from hakoniwa_core.modules.trade import check
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.state.model import WorldState
from hakoniwa_core.trade import balance, blocs, island_state, swap
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.trade import money as fxmoney
from hakoniwa_core.units import BASIS

B, L, Z, W = 1, 2, 3, 4  # 借り手・圏の貸し手・留守の発行国（借りの通貨）・払いに使う外貨
FROM_ISSUER, FROM_LENDER = 100_000, 60_000


@pytest.fixture(scope="module")
def game():
    from hakoniwa_core.game import load_game

    return load_game()


@pytest.fixture
def on(game, monkeypatch):
    monkeypatch.setitem(game.config.raw["fx"], "swap_repay_other", True)
    return game


def _bloc(world, currency, members):
    blocs.create(world, world.islands[currency], f"圏{currency}", True, world.turn)
    bloc = blocs.blocs(world)[-1]
    bloc["members"] = sorted(members)
    return bloc


def _give(world, holder, currency, amount):
    """試験のため、発行した島の中央銀行から holder の中央銀行に外貨 currency を渡す。"""
    island = world.islands[holder]
    value = fxrates.to_own(island, currency, amount)
    fxmoney.transfer(
        world, currency, (currency, ledger.CB), (holder, ledger.CB), amount, "fx_exchange", value
    )


def _world(game, *, held=10_000_000, flag="unattended", islands=4):
    """借り手が Z を発行国から FROM_ISSUER・圏の貸し手から FROM_LENDER 借り、Z は持たず、W を
    held 持つ世界。レート: 借り手は Z も W も 1 対 1、貸し手 2 は 1 W = 2（自国通貨）・1 Z = 1、
    発行国 3 は 1 W = 0.5 Z。国際収支の流れは消してから返す。"""
    world = generate_world(1, islands, game.config, game.defs)
    _bloc(world, Z, [B, L, Z])
    _bloc(world, W, [B, L, Z, W])
    for island, currency, rate in (
        (B, Z, BASIS),
        (B, W, BASIS),
        (L, Z, BASIS),
        (L, W, 2 * BASIS),
        (Z, W, BASIS // 2),
    ):
        fxrates.rates(world.islands[island])[str(currency)] = rate
    world.islands[Z].policy.policy_rate = 600
    swap._book(world, Z, B, Z, FROM_ISSUER)
    swap._book(world, L, B, Z, FROM_LENDER)
    if held:
        _give(world, B, W, held)
    if flag:
        world.islands[Z].ext[flag] = True
    for island in world.islands.values():
        island.scratch.pop(balance.KEY, None)
    return world


def _dues(game, world):
    """貸し手ごとのこのターンの利子（Z の額。貸し手の番号の順）。"""
    annual = swap.rate(world, game.config, Z)
    return {
        int(k): ledger.interest(v, annual) for k, v in swap.owed(world.islands[B])[str(Z)].items()
    }


def _balanced(world):
    for island in world.islands.values():
        current, financial = balance.totals(balance.flows(island))
        assert current == financial, island.id
    assert check(world) == []


def _w(world, island):
    return fxmoney.holding(world.islands[island], ledger.CB, W)


@pytest.mark.parametrize("flag", ["unattended", "inactive"])
def test_spare_currency_pays_the_debt_of_an_absent_issuers_currency(on, flag):
    """発行国が留守（持ち主なし・休止中）なら、Z の利子と元本を、借り手の余った W で全部払う。
    換えるのは貸し手のレートで、貸し手が損をしない額（切り上げ）。発行国に W で返した元本は、
    作って貸した額に数え続ける。"""
    world = _world(on, flag=flag)
    dues = _dues(on, world)
    swap.service(world, on.config)

    assert swap.debt_in(world.islands[B], Z) == 0
    assert swap.issued(world.islands[Z]) == 0
    assert swap.issued_out(world.islands[Z]) == FROM_ISSUER
    # 貸し手 2 は 1 W = 2 Z（切り上げ）、発行国は 1 W = 0.5 Z
    to_lender = -(-dues[L] // 2) + FROM_LENDER // 2
    to_issuer = 2 * dues[Z] + 2 * FROM_ISSUER
    assert _w(world, L) == to_lender
    assert _w(world, Z) == to_issuer
    assert _w(world, B) == 10_000_000 - to_lender - to_issuer
    owed_rows = island_state(world.islands[B])[swap.REPAID_OTHER_OWED][str(Z)]
    assert owed_rows == {str(L): FROM_LENDER + dues[L], str(Z): FROM_ISSUER + dues[Z]}
    lent_rows = island_state(world.islands[Z])[swap.REPAID_OTHER_LENT][str(Z)]
    assert lent_rows == {str(B): FROM_ISSUER + dues[Z]}
    assert swap.waived(world.islands[Z]) == {}
    _balanced(world)


@pytest.mark.parametrize("switch, flag", [(False, "unattended"), (True, None)])
def test_switch_off_or_issuer_back_keeps_paying_only_in_the_currency(
    game, monkeypatch, switch, flag
):
    """切り替えが切か、発行国が留守でなければ今のまま（払えない利子は借りに足し、W は動かない）。"""
    monkeypatch.setitem(game.config.raw["fx"], "swap_repay_other", switch)
    world = _world(game, flag=flag)
    dues = _dues(game, world)
    swap.service(world, game.config)

    assert swap.debt_in(world.islands[B], Z) == FROM_ISSUER + FROM_LENDER + sum(dues.values())
    assert _w(world, B) == 10_000_000
    assert swap.REPAID_OTHER_OWED not in island_state(world.islands[B])
    assert swap.issued_out(world.islands[Z]) == 0
    _balanced(world)


def test_only_the_spare_over_the_keep_and_the_deposits_is_used(on):
    """手元に置く分（W で払い・受け取った額の平均の fx.swap_keep_turns ターン分）と、国営の商社の
    預かり（FX-83）は使わない。"""
    keep, deposit, spare = 7_000, 5_000, 2_000
    turns = on.config.get("fx.swap_keep_turns")
    world = _world(on, held=keep * turns + deposit + spare)
    island = world.islands[B]
    island_state(island)["turnover"] = {str(W): [keep] * 4}
    export_plan.state_of(island).setdefault(export_plan.DEPOSIT, {})["trader"] = {str(W): deposit}
    swap.service(world, on.config)

    assert _w(world, B) >= keep * turns + deposit
    assert _w(world, B) - (keep * turns + deposit) < 2  # 余りは使い切る（切り上げの端だけ残りうる）
    assert swap.debt_in(island, Z) < FROM_ISSUER + FROM_LENDER
    _balanced(world)


def test_owed_and_absent_currencies_are_not_used(on):
    """処理を始める時点で借りのある通貨と、発行国が留守の通貨では払わない。"""
    world = _world(on, islands=5)
    swap._book(world, W, B, W, 1_000)  # W も借りている
    _bloc(world, 5, [B, L, Z, 5])
    fxrates.rates(world.islands[B])["5"] = BASIS
    fxrates.rates(world.islands[L])["5"] = BASIS
    _give(world, B, 5, 1_000_000)
    world.islands[5].ext["inactive"] = True  # 5 の発行国も留守
    for island in world.islands.values():
        island.scratch.pop(balance.KEY, None)
    swap.service(world, on.config)

    assert fxmoney.holding(world.islands[B], ledger.CB, 5) == 1_000_000
    assert swap.debt_in(world.islands[B], Z) > FROM_ISSUER + FROM_LENDER  # 利子は借りに足した
    assert swap.REPAID_OTHER_OWED not in island_state(world.islands[B])
    _balanced(world)


def test_a_lender_takes_only_its_own_or_its_bloc_currency(on):
    """貸し手が受け取るのは、自国の通貨と、今入っている圏の決済通貨だけ（レートが残っているだけの
    通貨は受け取らない）。受け取らない貸し手の分は残し、ほかの貸し手に回さない。"""
    world = _world(on)
    w_bloc = next(b for b in blocs.blocs(world) if b["currency"] == W)
    w_bloc["members"].remove(L)  # 貸し手 2 は W の圏を抜けた（レートは残る）
    swap.service(world, on.config)

    row = swap.owed(world.islands[B])[str(Z)]
    assert set(row) == {str(L)}  # 発行国の分は返し、貸し手 2 の分は残る
    assert row[str(L)] > FROM_LENDER  # 利子は借りに足した
    assert _w(world, L) == 0
    _balanced(world)


def test_short_currency_is_shared_by_the_size_of_the_debts(on, monkeypatch):
    """W が足りなければ、W を受け取る貸し手のあいだで、借りの同じ割合ずつ返す（発行国を先に
    しない）。"""
    monkeypatch.setitem(on.config.raw["fx"], "swap_spread", 0)
    need = FROM_LENDER // 2 + 2 * FROM_ISSUER  # 全部を返すのに要る W
    world = _world(on, held=need // 2)
    world.islands[Z].policy.policy_rate = 0  # 利子なし
    swap.service(world, on.config)

    row = swap.owed(world.islands[B])[str(Z)]
    assert row == {str(L): FROM_LENDER // 2, str(Z): FROM_ISSUER // 2}
    assert _w(world, B) == 0
    _balanced(world)


def test_interest_is_paid_in_another_currency_before_it_is_waived(game, monkeypatch):
    """枠を超えた借り手の払えない利子は、今は免除される（FX-82）。入なら、余った W で払う。"""
    waived = {}
    for switch in (False, True):
        monkeypatch.setitem(game.config.raw["fx"], "swap_repay_other", switch)
        world = _world(game)
        world.islands[B].economy.gdp_history = [1_000] * 12  # 枠は借りよりずっと小さい
        swap.service(world, game.config)
        waived[switch] = swap.waived(world.islands[Z]).get(str(Z), {}).get(str(B), 0)
        _balanced(world)
    assert waived[False] > 0
    assert waived[True] == 0


def test_issuer_room_does_not_come_back_when_repaid_in_another_currency(on):
    """発行国に W で返した元本は、出回った Z が戻らないので、作って貸せる枠（FX-81）を戻さない。"""
    world = _world(on)
    for island in world.islands.values():
        island.economy.gdp_history = [10_000_000] * 12
    before = swap.issuer_room(world, world.islands[Z], on.config)
    swap.service(world, on.config)
    assert swap.debt_in(world.islands[B], Z) == 0
    assert swap.issuer_room(world, world.islands[Z], on.config) == before


def test_island_order_does_not_change_paying_in_another_currency(on, monkeypatch):
    world = _world(on, held=150_000)
    forward, backward = copy.deepcopy(world), copy.deepcopy(world)
    swap.service(forward, on.config)
    with monkeypatch.context() as patch:
        patch.setattr(WorldState, "island_ids", lambda w: sorted(w.islands, reverse=True))
        swap.service(backward, on.config)
    assert forward == backward
    assert swap.REPAID_OTHER_OWED in island_state(forward.islands[B])
