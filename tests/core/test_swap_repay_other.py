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


def test_the_default_is_on(game):
    """既定は入（2026-12-22。長い試し fx104-absent-long-1221 が合格）。"""
    assert game.config.get("fx.swap_repay_other") is True


def test_a_turn_repays_and_the_screen_and_statistics_show_it(on):
    """1 ターン回すと、余った W で返した分が、画面向けの貸し借り（view）と統計に出る。発行国が留守で
    なければ、ほかの外貨でも返す印は付かない。"""
    world = _world(on)
    for island, field in ((world.islands[B], "owed"), (world.islands[L], "lent")):
        rows = swap.view(world, island, on.config)[field]
        assert rows and all(r["repay_other"] for r in rows)
    on.engine.run_turn(world)

    borrower = world.islands[B]
    assert swap.debt_in(borrower, Z) == 0
    view = swap.view(world, borrower, on.config)
    assert view["repaid_other_owed"] >= FROM_ISSUER + FROM_LENDER
    assert borrower.stats["fx.swap.repaid_other_owed"] == view["repaid_other_owed"]
    assert borrower.stats["fx.swap.repaid_other_lent"] == 0
    for lender, amount in ((L, FROM_LENDER), (Z, FROM_ISSUER)):
        stats = world.islands[lender].stats
        assert stats["fx.swap.repaid_other_lent"] >= amount
        assert stats["fx.swap.repaid_other_owed"] == 0
    assert check(world) == []

    here = _world(on, flag=None)  # 持ち主がいる
    rows = swap.view(here, here.islands[B], on.config)["owed"]
    assert rows and not any(r["repay_other"] for r in rows)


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
    """発行国に W で返した元本は、出回った Z が戻らないので、留守のあいだは作って貸せる枠
    （FX-81）を戻さない。"""
    world = _world(on)
    for island in world.islands.values():
        island.economy.gdp_history = [10_000_000] * 12
    before = swap.issuer_room(world, world.islands[Z], on.config)
    swap.service(world, on.config)
    assert swap.debt_in(world.islands[B], Z) == 0
    assert swap.issuer_room(world, world.islands[Z], on.config) == before


def test_issuer_room_comes_back_when_the_owner_returns(on):
    """発行国の持ち主が戻れば（留守の印が消えれば）、W で返された元本の数えを外して枠を戻す
    （ネオンの見直し #9587）。数えるのは元本だけで、利子は数えない。"""
    world = _world(on)
    for island in world.islands.values():
        island.economy.gdp_history = [10_000_000] * 12
    issuer = world.islands[Z]
    before = swap.issuer_room(world, issuer, on.config)
    swap.service(world, on.config)
    assert island_state(issuer)[swap.ISSUED_OUT] == FROM_ISSUER  # 利子の分は入らない

    issuer.ext.pop("unattended")
    assert swap.issued_out(issuer) == 0
    assert swap.issuer_room(world, issuer, on.config) == before + FROM_ISSUER
    swap.service(world, on.config)
    assert swap.ISSUED_OUT not in island_state(issuer)
    issuer.ext["unattended"] = True  # また留守になっても、前の数えは戻らない
    assert swap.issued_out(issuer) == 0


def _issuer_alone(world, valued):
    """発行国を Z の圏だけに残し、W の値打ちの出し方を valued にする（どれでも 1 W = 0.5 Z）。"""
    w_bloc = next(b for b in blocs.blocs(world) if b["currency"] == W)
    w_bloc["members"].remove(Z)
    issuer = world.islands[Z]
    if valued != "own rate":
        del fxrates.rates(issuer)[str(W)]
    if valued == "cross rate":  # 1 B = 1 Z、1 B = 2 W なので、1 W = 0.5 Z
        fxrates.rates(issuer)[str(B)] = BASIS
        fxrates.rates(world.islands[W])[str(B)] = 2 * BASIS
    if valued == "other side":  # W の島にこの組のレート 1 Z = 2 W がある（共通の通貨なら 0.25）
        fxrates.rates(world.islands[W])[str(Z)] = 2 * BASIS
        fxrates.rates(issuer)[str(B)] = BASIS
        fxrates.rates(world.islands[W])[str(B)] = 4 * BASIS
    return issuer


@pytest.mark.parametrize("valued", ["own rate", "cross rate", "other side", "none"])
def test_an_absent_issuer_outside_every_other_bloc_takes_any_currency_it_can_value(on, valued):
    """留守の発行国は自分では圏に入れないので、ほかの圏に入っていなくても、借り手の余ったどの外貨
    でも、値打ちを出せれば受け取る（ネオンの見直し #9587）。値打ちは、組のレート、相手の島にある
    この組のレートの逆数（同じ組のレートは 1 つ。共通の通貨より先）、共通の通貨を通した値の順
    （#9608）。値打ちを出せない外貨は受け取らない。"""
    world = _world(on)
    issuer = _issuer_alone(world, valued)
    dues = _dues(on, world)
    swap.service(world, on.config)

    row = swap.owed(world.islands[B]).get(str(Z), {})
    if valued == "none":
        assert row[str(Z)] == FROM_ISSUER + dues[Z]  # 利子は借りに足した
        assert _w(world, Z) == 0
    else:
        assert str(Z) not in row
        assert _w(world, Z) == 2 * dues[Z] + 2 * FROM_ISSUER
        assert swap.issued_out(issuer) == FROM_ISSUER
        # 発行国の帳簿の値打ちと国際収支は、同じ見方（1 W = 0.5 Z）。換えたレートが組のレートになる
        assert fxmoney.holdings(issuer)[ledger.CB][str(W)][1] == dues[Z] + FROM_ISSUER
        assert fxrates.rate(issuer, W) == BASIS // 2
    assert str(L) not in row  # 圏の貸し手 2 は W の圏にいるので、W で返す
    _balanced(world)


def test_an_absent_issuer_keeps_the_rate_it_was_first_paid_at(on):
    """組のレートのない W を初めて受け取った留守の発行国は、換えたレートをその組の初めのレートと
    して置く。次のターンの為替の段（fx.ensure）が賃金の比のレートを置かず、2 ターン目も同じレートで
    換える（ネオンの見直し #9608）。"""
    world = _world(on, held=100_000)
    issuer = _issuer_alone(world, "cross rate")
    swap.service(world, on.config)
    assert fxrates.rate(issuer, W) == BASIS // 2
    assert 0 < swap.owed(world.islands[B])[str(Z)][str(Z)] < FROM_ISSUER  # 一部だけ返した
    assert fxrates.initial_rate(issuer, world.islands[W]) != BASIS // 2  # 賃金の比は違う

    fxrates.ensure(world, issuer, W)  # 次のターンの為替の段（持っている通貨の組を置く）
    _give(world, B, W, 1_000_000)
    for island in world.islands.values():
        island.scratch.pop(balance.KEY, None)
    swap.service(world, on.config)
    assert str(Z) not in swap.owed(world.islands[B]).get(str(Z), {})
    repaid = island_state(issuer)[swap.REPAID_OTHER_LENT][str(Z)][str(B)]
    assert 0 <= _w(world, Z) - 2 * repaid <= 4  # 2 ターンとも 1 W = 0.5 Z（端数の切り上げだけ）
    _balanced(world)


@pytest.mark.parametrize("first", ["W1", "W2"])
def test_first_rates_are_placed_after_every_payment_of_the_turn(on, first):
    """留守の発行国の初めのレートは、そのターンの払いを終えてから置くので、別の外貨で返す借り手が
    重なっても、島の順で結果が変わらない（ネオンの確かめ #9625）。発行国は共通の通貨 C だけを
    知り、W1 は C を、W2 は W1 だけを知る世界: W2 の値打ちは、W1 のレートが置かれた次のターンから
    出せる。first は、番号の先の借り手（島 1）が返す外貨。"""
    b1, b2, z, w1, w2, c = 1, 2, 3, 4, 5, 6
    world = generate_world(1, 6, on.config, on.defs)
    _bloc(world, z, [b1, b2, z])
    payer = {"W1": b1, "W2": b2} if first == "W1" else {"W1": b2, "W2": b1}
    for island, currency, rate in (
        (z, c, BASIS),  # 1 C = 1 Z
        (w1, c, 2 * BASIS),  # 1 C = 2 W1 なので、1 W1 = 0.5 Z
        (w2, w1, 2 * BASIS),  # 1 W1 = 2 W2 なので、1 W2 = 0.25 Z
        (payer["W1"], z, BASIS),
        (payer["W1"], w1, BASIS),
        (payer["W2"], z, BASIS),
        (payer["W2"], w2, BASIS),
    ):
        fxrates.rates(world.islands[island])[str(currency)] = rate
    world.islands[z].policy.policy_rate = 600
    for borrower in (b1, b2):
        swap._book(world, z, borrower, z, FROM_ISSUER)
    _give(world, payer["W1"], w1, 1_000_000)
    _give(world, payer["W2"], w2, 1_000_000)
    world.islands[z].ext["unattended"] = True
    for island in world.islands.values():
        island.scratch.pop(balance.KEY, None)
    issuer = world.islands[z]

    swap.service(world, on.config)
    assert str(z) not in swap.owed(world.islands[payer["W1"]])
    assert swap.owed(world.islands[payer["W2"]])[str(z)][str(z)] > FROM_ISSUER  # 利子を足した
    assert fxrates.rate(issuer, w1) == BASIS // 2
    assert not fxrates.has_rate(issuer, w2)
    _balanced(world)

    swap.service(world, on.config)  # 次のターン: W1 のレートを通して W2 の値打ちを出せる
    assert str(z) not in swap.owed(world.islands[payer["W2"]])
    assert fxrates.rate(issuer, w2) == BASIS // 4
    _balanced(world)


def _deposits_world(on, claims):
    """貸し手 2 が計画経済で、中央銀行の Z（持ち高 20,000 と貸し 60,000）に国営の商社の預かりの
    請求 claims がある世界。"""
    world = _world(on)
    _give(world, L, Z, 20_000)
    for island in world.islands.values():
        island.scratch.pop(balance.KEY, None)
    export_plan.state_of(world.islands[L])[export_plan.DEPOSIT] = copy.deepcopy(claims)
    return world


def test_a_planned_lenders_deposit_claims_move_to_the_currency_it_is_repaid_in(on):
    """貸し手の中央銀行が貸していた Z に国営の商社の預かり（FX-83）が入っていれば、元本を W で
    返したとき、商社の Z の請求のうち、中央銀行の Z の資産（持ち高と貸し）に預かりが占める割合の
    分を、受け取った W の請求に振り替え、為替の段の後の払い戻しで商社に戻る（ネオンの見直し
    #9587）。"""
    world = _deposits_world(on, {"a": {str(Z): 30_000}, "b": {str(Z): 10_000}})
    lender = world.islands[L]
    swap.service(world, on.config)

    assert swap.debt_in(world.islands[B], Z) == 0
    # 預かり 40,000 ÷ 資産 80,000 = 半分。返した元本 60,000 Z の半分の請求を、受け取った 30,000 W の
    # 半分に振り替える（主体ごとの請求の割合で）
    claims = export_plan.state_of(lender)[export_plan.DEPOSIT]
    assert claims == {
        "a": {str(Z): 7_500, str(W): 11_250},
        "b": {str(Z): 2_500, str(W): 3_750},
    }
    _balanced(world)
    export_plan.withdraw_deposits(world, lender)
    assert export_plan.DEPOSIT not in export_plan.state_of(lender)
    assert fxmoney.holding(lender, "a", W) == 11_250
    assert fxmoney.holding(lender, "b", Z) == 2_500
    assert check(world) == []


def test_shifting_deposit_claims_splits_them_and_leaves_the_own_currency(game):
    """請求の振り替え: 預かりが資産の半分なら返った元本の半分の請求を、受け取った外貨の同じ割合へ
    主体ごとに振り替え、全部なら全部を振り替える。自国の通貨で返ったときは振り替えない。"""
    world = generate_world(1, 2, game.config, game.defs)
    one = world.islands[1]
    export_plan.state_of(one)[export_plan.DEPOSIT] = {"a": {"7": 300}, "b": {"7": 100, "8": 50}}
    assert export_plan.shift_deposits(one, 7, 8, 200, 100, 800) == 100  # 預かり 400 ÷ 資産 800
    rows = export_plan.state_of(one)[export_plan.DEPOSIT]
    assert rows == {"a": {"7": 225, "8": 37}, "b": {"7": 75, "8": 62}}
    assert export_plan.shift_deposits(one, 7, 1, 200, 100, 800) == 0  # 自国の通貨
    assert export_plan.shift_deposits(one, 7, 9, 1_000, 500, 300) == 300  # 預かりが資産の全部
    rows = export_plan.state_of(one)[export_plan.DEPOSIT]
    assert rows == {"a": {"8": 37, "9": 112}, "b": {"8": 62, "9": 37}}
    assert export_plan.shift_deposits(one, 7, 9, 1_000, 500, 300) == 0


@pytest.mark.parametrize("claims", [False, True])
def test_a_lender_with_deposit_claims_takes_no_principal_in_its_own_currency(on, claims):
    """国営の商社の預かりの Z の請求がある貸し手には、元本を自国の通貨では返さない（商社の預かりは
    外貨だけで、自国の通貨では戻せない）。利子は自国の通貨でも受け取る。請求がなければ自国の通貨
    でも元本を受け取る。"""
    world = _deposits_world(on, {"a": {str(Z): 30_000}}) if claims else _world(on)
    island = world.islands[B]
    fxmoney.transfer(  # W を使い切らせ、貸し手 2 の通貨を持たせる
        world, W, (B, ledger.CB), (W, ledger.CB), _w(world, B), "fx_exchange"
    )
    fxrates.rates(island)[str(L)] = BASIS
    _give(world, B, L, 1_000_000)
    for each in world.islands.values():
        each.scratch.pop(balance.KEY, None)
    dues = _dues(on, world)
    swap.service(world, on.config)

    paid = island_state(island)[swap.REPAID_OTHER_OWED][str(Z)][str(L)]
    if claims:
        assert swap.owed(island)[str(Z)][str(L)] == FROM_LENDER
        assert paid == dues[L]
        assert export_plan.state_of(world.islands[L])[export_plan.DEPOSIT] == {
            "a": {str(Z): 30_000}
        }
    else:
        assert str(L) not in swap.owed(island).get(str(Z), {})
        assert paid == FROM_LENDER + dues[L]
    _balanced(world)


def test_island_order_does_not_change_paying_in_another_currency(on, monkeypatch):
    world = _world(on, held=150_000)
    forward, backward = copy.deepcopy(world), copy.deepcopy(world)
    swap.service(forward, on.config)
    with monkeypatch.context() as patch:
        patch.setattr(WorldState, "island_ids", lambda w: sorted(w.islands, reverse=True))
        swap.service(backward, on.config)
    assert forward == backward
    assert swap.REPAID_OTHER_OWED in island_state(forward.islands[B])
