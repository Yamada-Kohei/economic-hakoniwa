"""家計と民営企業の外貨預金（W-55 / C13 Step 4a）の仕訳・評価額・逃避/還流・整合を確かめる。"""

from __future__ import annotations

import copy
import dataclasses
import json
import random

import pytest

from hakoniwa_core import ledger
from hakoniwa_core.autoplan import plan_turn, queue_orders
from hakoniwa_core.economy import (
    ENGINEERS,
    GENERAL,
    OWNERS,
    arrears,
    banks,
    expectations,
    funds,
    household,
    shares,
)
from hakoniwa_core.economy import companies as co
from hakoniwa_core.economy import households as hh
from hakoniwa_core.game import Game, load_game
from hakoniwa_core.modules import build_registry
from hakoniwa_core.modules.companies import dissolve as dissolve_firms
from hakoniwa_core.modules.firms import open_bank
from hakoniwa_core.modules.trade import Trade, check, gov_payer
from hakoniwa_core.simulate import snapshot_dict, world_digest, world_from_snapshot_dict
from hakoniwa_core.state import OWNER_PRIVATE
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.state.serialize import world_from_dict, world_to_dict
from hakoniwa_core.trade import contracts, policy
from hakoniwa_core.trade import deposits as fxdeposits
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.trade import money as fxmoney
from hakoniwa_core.turn import Engine
from hakoniwa_core.turn.context import StageContext
from hakoniwa_core.units import BASIS, QUANTITY_SCALE
from tests.core.test_phase3_3 import run_checked


def _make_game(
    base_game: Game, *, foreign_deposits: bool = False, expected_inflation: bool = False
) -> Game:
    raw = copy.deepcopy(base_game.config.raw)
    raw["fx"]["foreign_deposits"]["enabled"] = foreign_deposits
    raw["inflation_expectations"]["enabled"] = expected_inflation
    config = dataclasses.replace(base_game.config, raw=raw)
    registry = build_registry(base_game.defs)
    return dataclasses.replace(
        base_game,
        config=config,
        registry=registry,
        engine=Engine(base_game.defs, config, registry),
    )


@pytest.fixture(scope="module")
def game() -> Game:
    return load_game()


@pytest.fixture(scope="module")
def on_game(game: Game) -> Game:
    return _make_game(game, foreign_deposits=True, expected_inflation=True)


@pytest.fixture(scope="module")
def on_no_exp_game(game: Game) -> Game:
    return _make_game(game, foreign_deposits=True, expected_inflation=False)


@pytest.fixture(scope="module")
def base_world(game: Game):
    """6 島（市場・混合・計画経済）を 30 ターン回した基準世界。各試験で deepcopy して使う。"""
    world = generate_world(1, 6, game.config, game.defs)
    run_checked(game, world, 30)
    return world


def _market_pair(world, defs) -> tuple:
    """資本取引が free の 2 島（市場経済）を選ぶ。"""
    free_islands = [
        world.islands[i]
        for i in world.island_ids()
        if world.islands[i].has_economy
        and policy.capital_controls(world.islands[i], defs) == policy.FREE
    ]
    assert len(free_islands) >= 2
    home, safe = free_islands[0], free_islands[1]
    fxrates.ensure(world, home, safe.id)
    fxrates.ensure(world, safe, home.id)
    return home, safe


def _private_firm(island) -> int:
    for key in sorted(island.economy.firms, key=int):
        rec = island.economy.firms[key]
        if rec[co.OWNER] == OWNER_PRIVATE:
            num = int(key)
            built = [
                f for f in co.members(island, num) if f.built and "foreclosed" not in f.economy
            ]
            if built:
                return num
    raise AssertionError("建設済み施設を持つ民営企業が見つかりません")


def _stage_ctx(game: Game, world, stage: str = "trade") -> StageContext:
    return StageContext(
        defs=game.defs,
        config=game.config,
        registry=game.registry,
        formulas=game.engine.formulas,
        turn=world.turn,
        seed=world.seed,
        stage=stage,
        before=world,
    )


def _seed_cb_reserves(world, home, safe, amount: int) -> None:
    """home の中央銀行が safe の通貨を十分に売れるように準備を持たせる。"""
    fxrates.ensure(world, home, safe.id)
    fxmoney.transfer(
        world,
        safe.id,
        (safe.id, ledger.CB),
        (home.id, ledger.CB),
        amount,
        "fx_exchange",
        fxrates.to_own(home, safe.id, amount),
    )


def _set_expected(island, turn: int, value: float) -> None:
    island.economy.ext[expectations.KEY] = {
        "turn": turn,
        "value": value,
        "adaptive": value,
        "monetization": 0.0,
        "observed": value,
        "monetization_ratio": 0.0,
        "mon_history": [],
    }


def _set_realized_cpi(island, annual_rate: float) -> None:
    """inflation(island.economy) が annual_rate になるよう cpi_history を並べる。"""
    base = 100.0
    end = base * (1.0 + annual_rate)
    island.economy.cpi_history = [base] * 12 + [end]


def test_default_off_exact_equivalence(game: Game, base_world) -> None:
    """既定切のとき、既存の状態・統計・指紋を一切変えず新統計キーも書かない。"""
    w1 = copy.deepcopy(base_world)
    w2 = copy.deepcopy(base_world)
    assert not fxdeposits.enabled(game.config)

    run_checked(game, w1, 6)
    run_checked(game, w2, 6)
    assert world_digest(w1) == world_digest(w2)
    for island in w1.islands.values():
        assert fxdeposits.STAT_HOUSEHOLDS not in island.stats
        assert fxdeposits.STAT_FIRMS not in island.stats
        for entity in fxmoney.holdings(island):
            assert not co.is_firm(entity)


def test_fx_only_move_keeps_principal_constant_and_moves_valuation(
    on_game: Game, base_world
) -> None:
    """為替レートだけが動くとき、外貨建て元本・簿価・非居住者預金は一定で評価額だけが動く。"""
    world = copy.deepcopy(base_world)
    home, safe = _market_pair(world, on_game.defs)
    firm_num = _private_firm(home)
    firm_ent = co.entity(firm_num)
    owners_ent = household(OWNERS)
    general_ent = household(GENERAL)

    # レートを 1.0 (BASIS) にそろえ、家計と企業に外貨預金を持たせる
    fxrates.rates(home)[str(safe.id)] = BASIS
    fxrates.rates(safe)[str(home.id)] = BASIS
    _seed_cb_reserves(world, home, safe, 200_000)

    hh_principal = 20_000
    firm_principal = 15_000
    fxmoney.transfer(
        world,
        safe.id,
        (home.id, ledger.CB),
        (home.id, owners_ent),
        hh_principal,
        "fx_exchange",
        hh_principal,
    )
    fxmoney.transfer(
        world,
        safe.id,
        (home.id, ledger.CB),
        (home.id, firm_ent),
        firm_principal,
        "fx_exchange",
        firm_principal,
    )
    # 十分な自国通貨バッファを持たせておく
    ledger.pay(home, ledger.CB, owners_ent, 50_000_000, "grant")
    ledger.pay(home, ledger.CB, general_ent, 50_000_000, "grant")
    ledger.pay(home, ledger.CB, firm_ent, 50_000_000, "capital_injection")

    owners_home_cash = ledger.money(home, owners_ent)
    owners_book = fxmoney.book_value(home, owners_ent, safe.id)
    firm_book = fxmoney.book_value(home, firm_ent, safe.id)
    nr_owners_before = ledger.money(safe, ledger.nonresident(home.id, owners_ent))
    nr_firm_before = ledger.money(safe, ledger.nonresident(home.id, firm_ent))

    home.scratch.pop(hh.SHARES_WORTH, None)
    wealth_at_1 = hh.wealth(home, on_game.config, OWNERS)
    firm_nw_at_1 = co.net_worths(home)[firm_num]

    # 為替レートだけを 1.0 → 1.5 → 2.0 → 0.8 と変化させる
    for mult_basis in (15_000, 20_000, 8_000):
        fxrates.rates(home)[str(safe.id)] = mult_basis
        fxrates.rates(safe)[str(home.id)] = fxrates.inverse(mult_basis)

        # 外貨建て元本・簿価・発行島の非居住者預金は完全に一定
        assert fxmoney.holding(home, owners_ent, safe.id) == hh_principal
        assert fxmoney.holding(home, firm_ent, safe.id) == firm_principal
        assert fxmoney.book_value(home, owners_ent, safe.id) == owners_book
        assert fxmoney.book_value(home, firm_ent, safe.id) == firm_book
        assert ledger.money(safe, ledger.nonresident(home.id, owners_ent)) == nr_owners_before
        assert ledger.money(safe, ledger.nonresident(home.id, firm_ent)) == nr_firm_before
        assert ledger.money(home, owners_ent) == owners_home_cash

        # 自国通貨建て評価額・家計財産・企業純資産・統計はレートに比例して動く
        expected_hh_val = hh_principal * mult_basis // BASIS
        expected_firm_val = firm_principal * mult_basis // BASIS
        assert fxdeposits.value_of(home, owners_ent) == expected_hh_val
        assert fxdeposits.value_of(home, firm_ent) == expected_firm_val

        home.scratch.pop(hh.SHARES_WORTH, None)
        firm_nw_now = co.net_worths(home)[firm_num]
        assert firm_nw_now - firm_nw_at_1 == expected_firm_val - firm_principal
        # owners は自身の外貨評価額 + 自分が株主である企業（firm_num）の外貨評価額分の純資産増を反映
        wealth_now = hh.wealth(home, on_game.config, OWNERS)
        assert wealth_now != wealth_at_1
        assert (wealth_now > wealth_at_1) == (mult_basis > BASIS)

        fxdeposits.write_stats(home, on_game.config)
        assert home.stats[fxdeposits.STAT_HOUSEHOLDS] == expected_hh_val
        assert home.stats[fxdeposits.STAT_FIRMS] == expected_firm_val
        assert check(world) == []

    # 危機継続中にレートが 3 倍になって目標比率を評価額ベースで上回っても、
    # バッファが足りていれば売り戻さず外貨建て元本を一定のまま保つ
    _set_expected(home, world.turn, 0.25)
    _set_expected(safe, world.turn, 0.02)
    home.policy.deposit_rate = 100  # 1%
    fxrates.rates(home)[str(safe.id)] = 30_000  # 3.0 倍
    fxrates.rates(safe)[str(home.id)] = fxrates.inverse(30_000)
    # 現在の余剰を超える外貨元本（すでに目標比率 40% 超）を持たせ、自国通貨はバッファ以上を保つ
    excess = ledger.money(home, owners_ent) - 10_000_000
    if excess > 0:
        ledger.pay(home, owners_ent, ledger.CB, excess, "tax_income")
    extra_fx = 4_000_000
    _seed_cb_reserves(world, home, safe, extra_fx)
    fxmoney.transfer(
        world,
        safe.id,
        (home.id, ledger.CB),
        (home.id, owners_ent),
        extra_fx,
        "fx_exchange",
        extra_fx * 3,
    )
    held_total = hh_principal + extra_fx
    home.scratch.pop(hh.SHARES_WORTH, None)
    buf_after = fxdeposits._household_buffer(home, on_game.defs, on_game.config, OWNERS)
    if ledger.money(home, owners_ent) < buf_after + 50_000:
        ledger.pay(
            home,
            ledger.CB,
            owners_ent,
            buf_after + 50_000 - ledger.money(home, owners_ent),
            "grant",
        )
    width = fxrates.band_width(on_game.config)
    needs = fxdeposits.private_needs(world, on_game.defs, on_game.config, home, world.turn, width)
    assert needs[owners_ent][safe.id] == held_total


def test_flight_buy_repatriation_and_bop_accounting(on_game: Game, base_world) -> None:
    """高予想インフレで家計・企業が外貨を買い、利上げ回復で還流売却し、複式簿記と国際収支が合う。"""
    world = copy.deepcopy(base_world)
    home, safe = _market_pair(world, on_game.defs)
    firm_num = _private_firm(home)
    firm_ent = co.entity(firm_num)
    owners_ent = household(OWNERS)
    general_ent = household(GENERAL)

    # 他島は平時・home のみ高予想インフレ＋低預金金利
    for isl in world.islands.values():
        _set_expected(isl, world.turn, 0.02)
    _set_expected(home, world.turn, 0.30)
    home.policy.deposit_rate = 100  # 1%
    _seed_cb_reserves(world, home, safe, 200_000_000)

    # 家計・企業に十分な余剰資金を付与
    ledger.pay(home, ledger.CB, owners_ent, 20_000_000, "grant")
    ledger.pay(home, ledger.CB, general_ent, 20_000_000, "grant")
    ledger.pay(home, ledger.CB, firm_ent, 20_000_000, "capital_injection")

    owners_buf = fxdeposits._household_buffer(home, on_game.defs, on_game.config, OWNERS)
    firm_buf = fxdeposits._firm_buffer(home, on_game.defs, on_game.config, firm_num, world.turn)
    assert firm_buf is not None

    # 1 ターン分の為替板寄せを実行
    world.turn += 1
    ctx = _stage_ctx(on_game, world)
    for isl in world.islands.values():
        isl.journal.clear()
        isl.scratch.pop("bop", None)
    opening_home = dict(home.accounts)
    opening_safe = dict(safe.accounts)
    Trade().resolve({}, ctx)

    # 家計・企業が safe 通貨を買い、バッファを割り込んでいないこと
    hh_bought = fxmoney.holding(home, owners_ent, safe.id)
    gen_bought = fxmoney.holding(home, general_ent, safe.id)
    firm_bought = fxmoney.holding(home, firm_ent, safe.id)
    assert hh_bought > 0
    assert gen_bought > 0
    assert firm_bought > 0
    assert ledger.money(home, owners_ent) >= owners_buf
    assert ledger.money(home, firm_ent) >= firm_buf

    # 発行島 safe の非居住者預金と一致し、仕訳・世界の整合・国際収支が完全成立
    assert ledger.money(safe, ledger.nonresident(home.id, owners_ent)) == hh_bought
    assert ledger.money(safe, ledger.nonresident(home.id, firm_ent)) == firm_bought
    assert ledger.check(home, opening_home, on_game.defs.journal_kinds()) == []
    assert ledger.check(safe, opening_safe, on_game.defs.journal_kinds()) == []
    assert check(world) == []
    assert home.stats[fxdeposits.STAT_HOUSEHOLDS] > 0
    assert home.stats[fxdeposits.STAT_FIRMS] > 0
    from hakoniwa_core.trade import balance

    assert balance.totals(balance.flows(home))[0] == balance.totals(balance.flows(home))[1]
    assert balance.totals(balance.flows(safe))[0] == balance.totals(balance.flows(safe))[1]

    # レートが 1.5 倍へ動いたあと、home が大幅利上げして実質金利プラス回復 → 還流売却
    # テスト用の過剰な CB 外貨準備を戻し、中銀の受け身買い（reserve_room > 0）が働く状態にする
    cb_left = fxmoney.holding(home, ledger.CB, safe.id)
    if cb_left > 0:
        fxmoney.transfer(
            world,
            safe.id,
            (home.id, ledger.CB),
            (safe.id, ledger.CB),
            cb_left,
            "fx_exchange",
        )
    e_before = fxrates.rate(home, safe.id)
    e_up = e_before * 3 // 2
    fxrates.rates(home)[str(safe.id)] = e_up
    fxrates.rates(safe)[str(home.id)] = fxrates.inverse(e_up)
    home.policy.deposit_rate = 3_500  # 35% > 予想インフレ 30% + 相手 2% → 実質金利回復
    owners_cash_before_sell = ledger.money(home, owners_ent)
    firm_cash_before_sell = ledger.money(home, firm_ent)

    world.turn += 1
    ctx2 = _stage_ctx(on_game, world)
    for isl in world.islands.values():
        isl.journal.clear()
        isl.scratch.pop("bop", None)
    opening_home2 = dict(home.accounts)
    opening_safe2 = dict(safe.accounts)
    Trade().resolve({}, ctx2)

    # 外貨が減少し、自国通貨預金が増えていること（為替差益込みで還流）
    assert fxmoney.holding(home, owners_ent, safe.id) < hh_bought
    assert fxmoney.holding(home, firm_ent, safe.id) < firm_bought
    assert ledger.money(home, owners_ent) > owners_cash_before_sell
    assert ledger.money(home, firm_ent) > firm_cash_before_sell
    assert ledger.check(home, opening_home2, on_game.defs.journal_kinds()) == []
    assert ledger.check(safe, opening_safe2, on_game.defs.journal_kinds()) == []
    assert check(world) == []
    assert balance.totals(balance.flows(home))[0] == balance.totals(balance.flows(home))[1]
    assert balance.totals(balance.flows(safe))[0] == balance.totals(balance.flows(safe))[1]


def test_expected_inflation_reference_and_step3a_off_fallback(
    on_game: Game, on_no_exp_game: Game, base_world
) -> None:
    """Step 3a ON では予想インフレ率を使い、Step 3a OFF では実績インフレ率へフォールバックする。"""
    world = copy.deepcopy(base_world)
    home, safe = _market_pair(world, on_game.defs)

    for isl in world.islands.values():
        _set_realized_cpi(isl, 0.01)
        _set_expected(isl, world.turn, 0.01)
    home.policy.deposit_rate = 100  # 1%
    # 実績 CPI は 1% と低いが、マネタイゼーションによる予想インフレだけ 25% へ上昇
    _set_expected(home, world.turn, 0.25)

    # Step 3a ON: expected_inflation=0.25 を参照して安全通貨を選ぶ
    pick_on, intensity_on = fxdeposits.pick_currency(
        world, on_game.defs, on_game.config, home, world.turn
    )
    assert pick_on is not None
    assert intensity_on > 0.5

    # Step 3a OFF: ext["inflation_expectations"] が残っていても実績 1% へ戻り、逃避しない
    pick_off, intensity_off = fxdeposits.pick_currency(
        world, on_no_exp_game.defs, on_no_exp_game.config, home, world.turn
    )
    assert pick_off is None
    assert intensity_off == 0.0

    # Step 3a OFF でも、実績インフレ率が 25% まで上がれば実績値ベースで逃避が発火する
    _set_realized_cpi(home, 0.25)
    pick_realized, intensity_realized = fxdeposits.pick_currency(
        world, on_no_exp_game.defs, on_no_exp_game.config, home, world.turn
    )
    assert pick_realized is not None
    assert intensity_realized > 0.5


def test_normal_and_japan_style_low_inflation_no_flight(on_game: Game, base_world) -> None:
    """平時および低インフレ・高債務・独立中銀の日本型では外貨逃避が起きない。"""
    world = copy.deepcopy(base_world)
    home, safe = _market_pair(world, on_game.defs)
    for isl in world.islands.values():
        _set_expected(isl, world.turn, 0.02)
    home.policy.cb_independent = True
    home.policy.deposit_rate = 100  # 1% → 実質 -1%、無利子外貨実質 -2% → 差 -1% < margin(2%)

    pick, intensity = fxdeposits.pick_currency(
        world, on_game.defs, on_game.config, home, world.turn
    )
    assert pick is None
    assert intensity == 0.0
    width = fxrates.band_width(on_game.config)
    assert (
        fxdeposits.private_needs(world, on_game.defs, on_game.config, home, world.turn, width) == {}
    )


def test_capital_controls_embargo_and_default_block_flight(on_game: Game, base_world) -> None:
    """資本規制・禁輸・債務不履行閉鎖の通貨は逃避先にならず、規制導入で還流売却される。"""
    world = copy.deepcopy(base_world)
    home, safe = _market_pair(world, on_game.defs)
    for isl in world.islands.values():
        _set_expected(isl, world.turn, 0.02)
    _set_expected(home, world.turn, 0.30)
    home.policy.deposit_rate = 100
    # 候補を safe だけに絞るため、他島は closed にしておく
    for isl in world.islands.values():
        if isl.id not in (home.id, safe.id):
            isl.policy.capital_controls = policy.CLOSED

    # 1. 両国 free なら safe が選ばれる
    pick, _ = fxdeposits.pick_currency(world, on_game.defs, on_game.config, home, world.turn)
    assert pick == safe.id

    # 2. 自国を official / closed にすると選ばれない
    for mode in (policy.OFFICIAL, policy.CLOSED):
        home.policy.capital_controls = mode
        assert fxdeposits.pick_currency(world, on_game.defs, on_game.config, home, world.turn) == (
            None,
            0.0,
        )
    home.policy.capital_controls = policy.FREE

    # 3. 相手国が official / closed だと選ばれない
    for mode in (policy.OFFICIAL, policy.CLOSED):
        safe.policy.capital_controls = mode
        assert fxdeposits.pick_currency(world, on_game.defs, on_game.config, home, world.turn) == (
            None,
            0.0,
        )
    safe.policy.capital_controls = policy.FREE

    # 4. 禁輸中だと選ばれない
    home.policy.embargoes[str(safe.id)] = []
    assert fxdeposits.pick_currency(world, on_game.defs, on_game.config, home, world.turn) == (
        None,
        0.0,
    )
    home.policy.embargoes.pop(str(safe.id), None)

    # 5. 相手国が債務不履行の市場閉鎖中だと選ばれない
    safe.economy.finance["default_turn"] = world.turn
    assert fxdeposits.pick_currency(world, on_game.defs, on_game.config, home, world.turn) == (
        None,
        0.0,
    )
    safe.economy.finance.pop("default_turn", None)

    # 5b. 自国だけがデフォルト閉鎖中: 相手国は健全でも pick_currency=None かつ板に新規買い 0 件
    home.economy.finance["default_turn"] = world.turn
    assert fxdeposits.pick_currency(world, on_game.defs, on_game.config, home, world.turn) == (
        None,
        0.0,
    )
    owners_ent = household(OWNERS)
    firm_ent = co.entity(_private_firm(home))
    _seed_cb_reserves(world, home, safe, 10_000_000)
    ledger.pay(home, ledger.CB, owners_ent, 20_000_000, "grant")
    ledger.pay(home, ledger.CB, firm_ent, 20_000_000, "capital_injection")
    before_hh = fxmoney.holding(home, owners_ent, safe.id)
    before_firm = fxmoney.holding(home, firm_ent, safe.id)
    private_buys: list[tuple[int, str, int]] = []
    orig_clear = fxrates.clear

    def spy_clear(w, isl, currency, book, width):
        if isl.id == home.id:
            for order, ent, _ in book.buys:
                if ent.startswith("hh:") or co.is_firm(ent):
                    private_buys.append((currency, ent, order.quantity))
        return orig_clear(w, isl, currency, book, width)

    fxrates.clear = spy_clear  # type: ignore[assignment]
    try:
        world.turn += 1
        Trade().resolve({}, _stage_ctx(on_game, world))
    finally:
        fxrates.clear = orig_clear  # type: ignore[assignment]
    assert private_buys == []
    assert fxmoney.holding(home, owners_ent, safe.id) == before_hh
    assert fxmoney.holding(home, firm_ent, safe.id) == before_firm
    assert check(world) == []
    home.economy.finance.pop("default_turn", None)

    # 6. 外貨を持った状態で自国が capital_controls=closed へ切り替えると還流売却される
    _seed_cb_reserves(world, home, safe, 50_000)
    fxmoney.transfer(
        world,
        safe.id,
        (home.id, ledger.CB),
        (home.id, owners_ent),
        10_000,
        "fx_exchange",
        fxrates.to_own(home, safe.id, 10_000),
    )
    home.policy.capital_controls = policy.CLOSED
    world.turn += 1
    Trade().resolve({}, _stage_ctx(on_game, world))
    assert fxmoney.holding(home, owners_ent, safe.id) < 10_000
    assert check(world) == []


def test_buffer_shortfall_liquidates_fx_and_troubled_firm_sells(on_game: Game, base_world) -> None:
    """危機中でも自国通貨がバッファ未満なら外貨を取り崩し、未払いのある企業は買わず売却する。"""
    world = copy.deepcopy(base_world)
    home, safe = _market_pair(world, on_game.defs)
    firm_num = _private_firm(home)
    firm_ent = co.entity(firm_num)
    owners_ent = household(OWNERS)

    for isl in world.islands.values():
        _set_expected(isl, world.turn, 0.02)
    _set_expected(home, world.turn, 0.30)
    home.policy.deposit_rate = 100
    fxrates.rates(home)[str(safe.id)] = BASIS
    fxrates.rates(safe)[str(home.id)] = BASIS
    _seed_cb_reserves(world, home, safe, 100_000)

    # 家計に外貨 50,000 を持たせ、自国通貨預金をバッファ未満まで減らす
    fxmoney.transfer(
        world,
        safe.id,
        (home.id, ledger.CB),
        (home.id, owners_ent),
        50_000,
        "fx_exchange",
        50_000,
    )
    cash = ledger.money(home, owners_ent)
    if cash > 100:
        ledger.pay(home, owners_ent, ledger.CB, cash - 100, "tax_income")

    width = fxrates.band_width(on_game.config)
    buf = fxdeposits._household_buffer(home, on_game.defs, on_game.config, OWNERS)
    assert buf > 100
    needs = fxdeposits.private_needs(world, on_game.defs, on_game.config, home, world.turn, width)
    # バッファ不足なので保有 50,000 より小さい目標（= 差額を売却）になる
    assert needs.get(owners_ent, {}).get(safe.id, 0) < 50_000

    # 未払税のある企業は外貨購入対象から外れ、目標 0（売却対象）になる
    ledger.pay(home, ledger.CB, firm_ent, 20_000_000, "capital_injection")
    arrears.add_tax(home, firm_ent, 500)
    needs2 = fxdeposits.private_needs(world, on_game.defs, on_game.config, home, world.turn, width)
    assert firm_ent not in needs2

    # 施設が健全で余剰資金が十分でも、企業主体 firm:* 自身の賃金未払いが残る場合は
    # 目標から外れ、為替板の新規買いが 0 件になる
    world2 = copy.deepcopy(base_world)
    home2, safe2 = _market_pair(world2, on_game.defs)
    firm2 = _private_firm(home2)
    firm2_ent = co.entity(firm2)
    for isl in world2.islands.values():
        _set_expected(isl, world2.turn, 0.02)
    _set_expected(home2, world2.turn, 0.30)
    home2.policy.deposit_rate = 100
    _seed_cb_reserves(world2, home2, safe2, 20_000_000)
    ledger.pay(home2, ledger.CB, firm2_ent, 20_000_000, "capital_injection")
    # 賃金未払いを足す前は購入対象になることを事前確認
    needs_clean = fxdeposits.private_needs(
        world2, on_game.defs, on_game.config, home2, world2.turn, width
    )
    assert needs_clean.get(firm2_ent, {}).get(safe2.id, 0) > 0

    arrears.add_wages(home2, firm2_ent, household(GENERAL), 500)
    needs_wage = fxdeposits.private_needs(
        world2, on_game.defs, on_game.config, home2, world2.turn, width
    )
    assert firm2_ent not in needs_wage

    firm_buys: list[tuple[int, int]] = []
    orig_clear = fxrates.clear

    def spy_clear(w, isl, currency, book, w_band):
        if isl.id == home2.id:
            for order, ent, _ in book.buys:
                if ent == firm2_ent:
                    firm_buys.append((currency, order.quantity))
        return orig_clear(w, isl, currency, book, w_band)

    fxrates.clear = spy_clear  # type: ignore[assignment]
    try:
        world2.turn += 1
        Trade().resolve({}, _stage_ctx(on_game, world2))
    finally:
        fxrates.clear = orig_clear  # type: ignore[assignment]
    assert firm_buys == []
    assert fxmoney.holding(home2, firm2_ent, safe2.id) == 0
    assert check(world2) == []


def test_buffer_shortfall_sells_liquid_pick_when_other_currency_has_no_buyers(
    on_game: Game, base_world
) -> None:
    """2 通貨のうち非選択通貨に買い手がなくても、換金できる選択通貨側から手元不足を埋める。"""
    world = copy.deepcopy(base_world)
    home, safe = _market_pair(world, on_game.defs)
    # 3 つ目の島を非選択通貨の発行国にする
    other = next(
        isl
        for isl in world.islands.values()
        if isl.id not in (home.id, safe.id) and isl.has_economy
    )
    owners_ent = household(OWNERS)

    for isl in world.islands.values():
        _set_expected(isl, world.turn, 0.02)
        if isl.id not in (home.id, safe.id):
            isl.policy.capital_controls = policy.CLOSED
    _set_expected(home, world.turn, 0.30)
    home.policy.deposit_rate = 100  # 1%

    # 両通貨のレートを 1.0 に揃え、safe のみ買い手あり・other は買い手なしの状態を作る
    for cur in (safe, other):
        fxrates.ensure(world, home, cur.id)
        fxrates.ensure(world, cur, home.id)
        fxrates.rates(home)[str(cur.id)] = BASIS
        fxrates.rates(cur)[str(home.id)] = BASIS
    # home の中銀外貨を整理して reserve_room > 0 を確保し、other は介入売りで受け身買いを止める
    for key, (amt, _) in list(fxmoney.holdings(home).get(ledger.CB, {}).items()):
        if amt > 0:
            fxmoney.transfer(
                world, int(key), (home.id, ledger.CB), (int(key), ledger.CB), amt, "fx_exchange"
            )
    # other の買い手（中銀受け身買い・商社・他主体）を完全にゼロにする
    home.policy.embargoes[str(other.id)] = []
    home.policy.fx_intervention[
        str(other.id)
    ] = -1  # 受け身買い停止、売り 1 のみ（持ち高 0 なので板に買い 0）
    for f in home.facilities:
        if f.kind == on_game.config.get("trade.trader_facility"):
            f.ext["halted_until"] = world.turn + 2
    # safe 側は市場の厚みを十分持たせ、受け身買いで選択通貨を換金できるようにする
    buf = fxdeposits._household_buffer(home, on_game.defs, on_game.config, OWNERS)
    assert buf >= 100
    short_need = buf - buf * 4 // 10  # 手元 40%、不足 60%
    home.ext.setdefault("trade", {}).setdefault("turnover", {})[str(safe.id)] = [short_need * 4]

    # 家計に手元資金 = buf の 40%、買い手なし非選択通貨 other = 不足額ちょうど（60%）、
    # 買い手あり選択通貨 safe = buf の 100% を持たせる
    cash_now = ledger.money(home, owners_ent)
    target_cash = buf - short_need
    if cash_now > target_cash:
        ledger.pay(home, owners_ent, ledger.CB, cash_now - target_cash, "tax_income")
    elif cash_now < target_cash:
        ledger.pay(home, ledger.CB, owners_ent, target_cash - cash_now, "grant")

    fxmoney.transfer(
        world,
        other.id,
        (other.id, ledger.CB),
        (home.id, owners_ent),
        short_need,
        "fx_exchange",
        short_need,
    )
    fxmoney.transfer(
        world, safe.id, (safe.id, ledger.CB), (home.id, owners_ent), buf, "fx_exchange", buf
    )

    # 非選択通貨 other の評価額がちょうど不足額を満たしていても、pick (safe) を売りに出すこと
    width = fxrates.band_width(on_game.config)
    needs = fxdeposits.private_needs(world, on_game.defs, on_game.config, home, world.turn, width)
    assert needs.get(owners_ent, {}).get(safe.id, 0) < buf

    # 実際に為替板寄せを回すと、other は未約定のままでも safe の売却で手元不足が大きく埋まる
    # （add_sell は 5 段分割のため、中銀受け身買いのみの板では 1 ターンに不足の約 8 割以上が約定し、
    # 続くターンでも残余不足がさらに縮む）
    world.turn += 1
    for isl in world.islands.values():
        isl.journal.clear()
        isl.scratch.pop("bop", None)
    opening_home = dict(home.accounts)
    Trade().resolve({}, _stage_ctx(on_game, world))

    cash_t1 = ledger.money(home, owners_ent)
    assert fxmoney.holding(home, owners_ent, other.id) == short_need  # 買い手なしなので売れず
    assert fxmoney.holding(home, owners_ent, safe.id) < buf  # 選択通貨が換金された
    assert cash_t1 - target_cash >= short_need * 3 // 4  # 1 ターン目で不足の 75% 以上を換金回収
    assert ledger.check(home, opening_home, on_game.defs.journal_kinds()) == []
    assert check(world) == []

    # 2 ターン目も other は未約定のまま、残りの不足をさらに safe 側から回収する
    world.turn += 1
    for isl in world.islands.values():
        isl.journal.clear()
        isl.scratch.pop("bop", None)
    opening_home2 = dict(home.accounts)
    Trade().resolve({}, _stage_ctx(on_game, world))
    cash_t2 = ledger.money(home, owners_ent)
    assert fxmoney.holding(home, owners_ent, other.id) == short_need
    assert cash_t2 > cash_t1
    assert buf - cash_t2 <= short_need // 10  # 2 ターンで不足の 90% 以上を解消
    assert ledger.check(home, opening_home2, on_game.defs.journal_kinds()) == []
    assert check(world) == []


def _setup_two_currency_buffer_case(on_game: Game, base_world, *, other_buy_ratio: float) -> tuple:
    """手元 40%・非選択通貨 60%・選択通貨 100% の家計と両通貨買い板の検証世界を組み立てる。"""
    world = copy.deepcopy(base_world)
    home, safe = _market_pair(world, on_game.defs)
    # 選択通貨 safe より通貨 ID が大きい非選択通貨を選び、通貨 ID 順に依存しないことも確かめる
    other = max(
        (
            isl
            for isl in world.islands.values()
            if isl.id not in (home.id, safe.id) and isl.has_economy
        ),
        key=lambda isl: isl.id,
    )
    owners_ent = household(OWNERS)

    for isl in world.islands.values():
        _set_expected(isl, world.turn, 0.02)
        if isl.id not in (home.id, safe.id):
            isl.policy.capital_controls = policy.CLOSED
    _set_expected(home, world.turn, 0.30)
    home.policy.deposit_rate = 100

    for cur in (safe, other):
        fxrates.ensure(world, home, cur.id)
        fxrates.ensure(world, cur, home.id)
        fxrates.rates(home)[str(cur.id)] = BASIS
        fxrates.rates(cur)[str(home.id)] = BASIS
    for key, (amt, _) in list(fxmoney.holdings(home).get(ledger.CB, {}).items()):
        if amt > 0:
            fxmoney.transfer(
                world, int(key), (home.id, ledger.CB), (int(key), ledger.CB), amt, "fx_exchange"
            )
    for f in home.facilities:
        if f.kind == on_game.config.get("trade.trader_facility"):
            f.ext["halted_until"] = world.turn + 2

    # 外貨付与後の家計財産に応じた厳密な buf の不動点を求めてから残高を揃える
    buf = fxdeposits._household_buffer(home, on_game.defs, on_game.config, OWNERS)
    for _ in range(16):
        short_need = buf - buf * 4 // 10
        target_cash = buf - short_need
        cur_cash = ledger.money(home, owners_ent)
        if cur_cash > target_cash:
            ledger.pay(home, owners_ent, ledger.CB, cur_cash - target_cash, "tax_income")
        elif cur_cash < target_cash:
            ledger.pay(home, ledger.CB, owners_ent, target_cash - cur_cash, "grant")
        for cur, want_fx in ((other, short_need), (safe, buf)):
            have_fx = fxmoney.holding(home, owners_ent, cur.id)
            if have_fx < want_fx:
                fxmoney.transfer(
                    world,
                    cur.id,
                    (cur.id, ledger.CB),
                    (home.id, owners_ent),
                    want_fx - have_fx,
                    "fx_exchange",
                    want_fx - have_fx,
                )
            elif have_fx > want_fx:
                fxmoney.transfer(
                    world,
                    cur.id,
                    (home.id, owners_ent),
                    (cur.id, ledger.CB),
                    have_fx - want_fx,
                    "fx_exchange",
                )
        new_buf = fxdeposits._household_buffer(home, on_game.defs, on_game.config, OWNERS)
        if new_buf == buf:
            break
        buf = new_buf

    short_need = buf - buf * 4 // 10
    assert buf >= 100
    assert fxdeposits._household_buffer(home, on_game.defs, on_game.config, OWNERS) == buf
    assert ledger.money(home, owners_ent) == buf - short_need
    assert fxmoney.holding(home, owners_ent, other.id) == short_need
    assert fxmoney.holding(home, owners_ent, safe.id) == buf

    buy_other = int(short_need * other_buy_ratio)
    if buy_other > 0:
        home.policy.fx_intervention[str(other.id)] = buy_other
    home.ext.setdefault("trade", {}).setdefault("turnover", {})[str(safe.id)] = [short_need * 4]
    return world, home, safe, other, owners_ent, buf, short_need, buy_other


def test_buffer_shortfall_does_not_oversell_pick_when_other_currency_fills(
    on_game: Game, base_world
) -> None:
    """両通貨に買い手がある月に非選択通貨が売れて不足が埋まれば、選択通貨を過剰に取り崩さない。"""
    # --- ケース 1: 手元 40・必要 100 で非選択通貨が 60 分全額約定 → 選択通貨は一切取り崩さない ---
    world, home, safe, other, owners_ent, buf, short_need, _ = _setup_two_currency_buffer_case(
        on_game, base_world, other_buy_ratio=1.0
    )

    safe_owner_sells: list[int] = []
    orig_clear = fxrates.clear

    def spy_clear(w, isl, currency, book, width):
        if isl.id == home.id and currency == safe.id:
            for order, ent, _ in book.sells:
                if ent == owners_ent:
                    safe_owner_sells.append(order.quantity)
        return orig_clear(w, isl, currency, book, width)

    fxrates.clear = spy_clear  # type: ignore[assignment]
    try:
        world.turn += 1
        for isl in world.islands.values():
            isl.journal.clear()
            isl.scratch.pop("bop", None)
        opening_home = dict(home.accounts)
        Trade().resolve({}, _stage_ctx(on_game, world))
    finally:
        fxrates.clear = orig_clear  # type: ignore[assignment]

    # 非選択通貨は全額売却され、手元資金はバッファを回復、選択通貨の売り注文も約定もゼロ
    assert fxmoney.holding(home, owners_ent, other.id) == 0
    assert safe_owner_sells == []
    assert fxmoney.holding(home, owners_ent, safe.id) == buf
    assert ledger.money(home, owners_ent) >= buf
    assert ledger.check(home, opening_home, on_game.defs.journal_kinds()) == []
    assert check(world) == []

    # --- ケース 2: 非選択通貨が不足額の半分だけ約定 → 選択通貨は残り不足分だけ売る ---
    world2, home2, safe2, other2, owners_ent, buf2, short2, half_fill = (
        _setup_two_currency_buffer_case(on_game, base_world, other_buy_ratio=0.5)
    )
    # 選択通貨にも残り不足分を埋められる十分な買い板を用意し、過剰売却と換金不足の両方を検証
    home2.policy.fx_intervention[str(safe2.id)] = short2

    world2.turn += 1
    for isl in world2.islands.values():
        isl.journal.clear()
        isl.scratch.pop("bop", None)
    opening_home2 = dict(home2.accounts)
    Trade().resolve({}, _stage_ctx(on_game, world2))

    # other2 は半分約定し、safe2 は残り不足分だけを売却（元の 60% 全額は売らず、手元は buf2 以上）
    sold_other2 = short2 - fxmoney.holding(home2, owners_ent, other2.id)
    sold_safe2 = buf2 - fxmoney.holding(home2, owners_ent, safe2.id)
    assert sold_other2 == half_fill
    assert 0 < sold_safe2 <= (short2 - half_fill) * 105 // 100
    assert buf2 <= ledger.money(home2, owners_ent) <= buf2 * 103 // 100
    assert ledger.check(home2, opening_home2, on_game.defs.journal_kinds()) == []
    assert check(world2) == []


def test_firm_dissolution_waits_for_fx_sale_and_orphan_cleanup(on_game: Game, base_world) -> None:
    """外貨を持つ施設ゼロ民営企業は売却を待って清算され、孤児外貨や 0 人層外貨も整合回収される。"""
    world = copy.deepcopy(base_world)
    home, safe = _market_pair(world, on_game.defs)
    firm_num = _private_firm(home)
    firm_ent = co.entity(firm_num)
    _seed_cb_reserves(world, home, safe, 100_000)

    # 企業に外貨を持たせ、所属施設を外して施設ゼロ状態にする
    fxmoney.transfer(
        world,
        safe.id,
        (home.id, ledger.CB),
        (home.id, firm_ent),
        5_000,
        "fx_exchange",
        fxrates.to_own(home, safe.id, 5_000),
    )
    for f in co.members(home, firm_num):
        co.leave(home, f)

    # 1 回目の dissolve: 売却可能な外貨が残っているため解散を待つ
    ctx = _stage_ctx(on_game, world)
    dissolve_firms(home, ctx)
    assert str(firm_num) in home.economy.firms
    assert home.economy.firms[str(firm_num)].get("fx_winddown") == 1

    # 為替市場で施設ゼロ企業の外貨が売却される（private_needs から外れるため全額売り）
    world.turn += 1
    Trade().resolve({}, _stage_ctx(on_game, world))
    assert fxmoney.holding(home, firm_ent, safe.id) < 5_000
    assert check(world) == []

    # 売り切れた（または最大待機回数超過）後は解散でき、残余外貨は株主へ帰属する
    owners_ent = household(OWNERS)
    owners_before_liq = fxmoney.holding(home, owners_ent, safe.id)
    firm_rem = fxmoney.holding(home, firm_ent, safe.id)
    for _ in range(fxdeposits.MAX_WINDDOWN_TURNS + 1):
        dissolve_firms(home, _stage_ctx(on_game, world))
    assert str(firm_num) not in home.economy.firms
    fxdeposits.cleanup_orphans(world, home, on_game.config)
    assert fxmoney.holdings(home).get(firm_ent) is None
    assert fxmoney.holding(home, owners_ent, safe.id) == owners_before_liq + firm_rem
    assert check(world) == []

    # 家計層（owners）が 0 人になった（または計画経済移行で消えた）ときの外貨引き継ぎ
    general_ent = household(GENERAL)
    owners_now = fxmoney.holding(home, owners_ent, safe.id)
    fxmoney.transfer(
        world,
        safe.id,
        (home.id, ledger.CB),
        (home.id, owners_ent),
        3_000,
        "fx_exchange",
        fxrates.to_own(home, safe.id, 3_000),
    )
    gen_before = fxmoney.holding(home, general_ent, safe.id)
    home.economy.households[OWNERS]["persons"] = 0
    fxdeposits.cleanup_orphans(world, home, on_game.config)
    assert fxmoney.holding(home, owners_ent, safe.id) == 0
    assert fxmoney.holding(home, general_ent, safe.id) == gen_before + owners_now + 3_000
    assert check(world) == []


def test_dissolution_unfilled_fx_follows_priority_and_shareholders(
    on_game: Game, base_world
) -> None:
    """3 ターン待っても全量未約定で解散する企業の残余外貨は、既存の弁済・株主分配順で帰属する。"""
    # --- ケース A: 債務ゼロ・複数株主・3 ターン全量未約定（セーブ＆ロード跨ぎ含む） ---
    world = copy.deepcopy(base_world)
    home, safe = _market_pair(world, on_game.defs)
    firm_num = _private_firm(home)
    firm_ent = co.entity(firm_num)
    owners_ent = household(OWNERS)
    general_ent = household(GENERAL)

    # 買い手ゼロの市場状態（禁輸＋介入売り）を作り、3 ターン待っても全量未約定になるようにする
    fxrates.ensure(world, home, safe.id)
    fxrates.ensure(world, safe, home.id)
    fxrates.rates(home)[str(safe.id)] = BASIS
    fxrates.rates(safe)[str(home.id)] = BASIS
    home.policy.embargoes[str(safe.id)] = []
    home.policy.fx_intervention[str(safe.id)] = -1

    for f in co.members(home, firm_num):
        co.leave(home, f)
    rec = home.economy.firms[str(firm_num)]
    rec[shares.SHARES] = {owners_ent: 70, general_ent: 30}
    rec[shares.ISSUED] = 100
    fxmoney.transfer(
        world, safe.id, (safe.id, ledger.CB), (home.id, firm_ent), 10_000, "fx_exchange", 10_000
    )

    gov_before = fxmoney.holding(home, ledger.GOV, safe.id)
    owners_before = fxmoney.holding(home, owners_ent, safe.id)
    gen_before = fxmoney.holding(home, general_ent, safe.id)

    for step in range(1, fxdeposits.MAX_WINDDOWN_TURNS + 1):
        world.turn += 1
        Trade().resolve({}, _stage_ctx(on_game, world))
        assert fxmoney.holding(home, firm_ent, safe.id) == 10_000  # 全量未約定
        dissolve_firms(home, _stage_ctx(on_game, world))
        assert str(firm_num) in home.economy.firms
        assert home.economy.firms[str(firm_num)]["fx_winddown"] == step

    # 4 回目の dissolve で解散し、帰属計画を永続保存。セーブ＆ロードを跨いでも正しく株主へ渡る
    dissolve_firms(home, _stage_ctx(on_game, world))
    assert str(firm_num) not in home.economy.firms
    reloaded, _ = world_from_snapshot_dict(json.loads(json.dumps(snapshot_dict(world))))
    reloaded.turn += 1
    Trade().resolve({}, _stage_ctx(on_game, reloaded))
    r_home = reloaded.islands[home.id]
    assert fxmoney.holding(r_home, firm_ent, safe.id) == 0
    assert fxmoney.holding(r_home, ledger.GOV, safe.id) == gov_before  # 政府へ奪われない
    assert fxmoney.holding(r_home, owners_ent, safe.id) == owners_before + 7_000
    assert fxmoney.holding(r_home, general_ent, safe.id) == gen_before + 3_000
    assert check(reloaded) == []

    # --- ケース B: 債務あり（未払い賃金 → 未払い税 → 担保割れ不足 → 残余株主） ---
    world2 = copy.deepcopy(base_world)
    home2, safe2 = _market_pair(world2, on_game.defs)
    firm2 = _private_firm(home2)
    firm2_ent = co.entity(firm2)
    bank_ent = banks.active_banks(home2)[0]
    owners2 = household(OWNERS)
    eng2 = household(ENGINEERS)
    gen2 = household(GENERAL)

    fxrates.rates(home2)[str(safe2.id)] = BASIS
    fxrates.rates(safe2)[str(home2.id)] = BASIS
    for f in co.members(home2, firm2):
        co.leave(home2, f)
    # 企業の自国通貨残高を 0 にして、全債務が外貨からの弁済対象になるようにする
    firm_cash = ledger.money(home2, firm2_ent)
    if firm_cash > 0:
        ledger.pay(home2, firm2_ent, ledger.CB, firm_cash, "tax_corporate")
    arrears.add_wages(home2, firm2_ent, gen2, 2_000)
    arrears.add_tax(home2, firm2_ent, 1_500)
    co.owe(home2, firm2, {bank_ent: 2_500})
    rec2 = home2.economy.firms[str(firm2)]
    rec2[shares.SHARES] = {owners2: 75, eng2: 25}
    rec2[shares.ISSUED] = 100
    rec2["fx_winddown"] = fxdeposits.MAX_WINDDOWN_TURNS  # 待機満了直前
    fxmoney.transfer(
        world2,
        safe2.id,
        (safe2.id, ledger.CB),
        (home2.id, firm2_ent),
        10_000,
        "fx_exchange",
        10_000,
    )

    gen2_b = fxmoney.holding(home2, gen2, safe2.id)
    gov2_b = fxmoney.holding(home2, ledger.GOV, safe2.id)
    bank2_b = fxmoney.holding(home2, bank_ent, safe2.id)
    bank2_book_b = fxmoney.book_value(home2, bank_ent, safe2.id)
    own2_b = fxmoney.holding(home2, owners2, safe2.id)
    eng2_b = fxmoney.holding(home2, eng2, safe2.id)

    dissolve_firms(home2, _stage_ctx(on_game, world2))
    assert str(firm2) not in home2.economy.firms
    fxdeposits.cleanup_orphans(world2, home2, on_game.config)

    assert fxmoney.holding(home2, firm2_ent, safe2.id) == 0
    assert fxmoney.holding(home2, gen2, safe2.id) == gen2_b + 2_000
    assert fxmoney.holding(home2, ledger.GOV, safe2.id) == gov2_b + 1_500
    assert fxmoney.holding(home2, bank_ent, safe2.id) == bank2_b + 2_500
    assert fxmoney.book_value(home2, bank_ent, safe2.id) == bank2_book_b  # 回収外貨は簿価 0 で受入
    assert fxmoney.holding(home2, owners2, safe2.id) == own2_b + 3_000
    assert fxmoney.holding(home2, eng2, safe2.id) == eng2_b + 1_000
    assert check(world2) == []

    # --- ケース C: 債務超過（賃金 6,000 + 税 5,000 > 外貨 8,000）と同ターン親子同時解散 ---
    world3 = copy.deepcopy(base_world)
    home3, safe3 = _market_pair(world3, on_game.defs)
    fxrates.rates(home3)[str(safe3.id)] = BASIS
    fxrates.rates(safe3)[str(home3.id)] = BASIS
    child = co.new_firm(home3, OWNER_PRIVATE, world3.turn)
    parent = co.new_firm(home3, OWNER_PRIVATE, world3.turn)
    child_ent = co.entity(child)
    parent_ent = co.entity(parent)
    home3.economy.firms[str(child)][shares.SHARES] = {parent_ent: 100}
    home3.economy.firms[str(child)][shares.ISSUED] = 100
    home3.economy.firms[str(child)]["fx_winddown"] = fxdeposits.MAX_WINDDOWN_TURNS
    home3.economy.firms[str(parent)][shares.SHARES] = {household(OWNERS): 100}
    home3.economy.firms[str(parent)][shares.ISSUED] = 100
    arrears.add_wages(home3, parent_ent, household(GENERAL), 6_000)
    arrears.add_tax(home3, parent_ent, 5_000)
    fxmoney.transfer(
        world3, safe3.id, (safe3.id, ledger.CB), (home3.id, child_ent), 8_000, "fx_exchange", 8_000
    )
    gen3_b = fxmoney.holding(home3, household(GENERAL), safe3.id)
    gov3_b = fxmoney.holding(home3, ledger.GOV, safe3.id)
    own3_b = fxmoney.holding(home3, household(OWNERS), safe3.id)

    dissolve_firms(home3, _stage_ctx(on_game, world3))
    assert str(child) not in home3.economy.firms and str(parent) not in home3.economy.firms
    fxdeposits.cleanup_orphans(world3, home3, on_game.config)
    assert fxmoney.holding(home3, child_ent, safe3.id) == 0
    assert fxmoney.holding(home3, parent_ent, safe3.id) == 0
    assert fxmoney.holding(home3, household(GENERAL), safe3.id) == gen3_b + 6_000
    assert fxmoney.holding(home3, ledger.GOV, safe3.id) == gov3_b + 2_000
    assert fxmoney.holding(home3, household(OWNERS), safe3.id) == own3_b  # 債務超過のため株主 0
    assert check(world3) == []


def test_dissolution_multi_currency_carries_unpaid_wage_and_deficiency(
    on_game: Game, base_world
) -> None:
    """複数通貨清算で過払い 0 を守り、受取 0 債権者が次通貨へ繰り越され税・株主に飛ばされない。"""
    owners_ent = household(OWNERS)
    eng_ent = household(ENGINEERS)
    gen_ent = household(GENERAL)

    # --- ケース 1: 賃金 2 人各 1・税 5（cur1: 1単位=2 残高 1、cur2: 1単位=1 残高 10） ---
    # 評価額 1 の cur2 で各受取人に 1 ずつ払い、過払いせず cur1(評価額 2) を株主へ残す
    world = copy.deepcopy(base_world)
    home, safe = _market_pair(world, on_game.defs)
    other = next(
        isl
        for isl in world.islands.values()
        if isl.id not in (home.id, safe.id) and isl.has_economy
    )
    cur1, cur2 = sorted([safe, other], key=lambda isl: isl.id)

    fxrates.ensure(world, home, cur1.id)
    fxrates.ensure(world, cur1, home.id)
    fxrates.ensure(world, home, cur2.id)
    fxrates.ensure(world, cur2, home.id)
    fxrates.rates(home)[str(cur1.id)] = 2 * BASIS  # 1 単位 = 自国通貨 2
    fxrates.rates(cur1)[str(home.id)] = fxrates.inverse(2 * BASIS)
    fxrates.rates(home)[str(cur2.id)] = BASIS  # 1 単位 = 自国通貨 1
    fxrates.rates(cur2)[str(home.id)] = BASIS

    firm_num = co.new_firm(home, OWNER_PRIVATE, world.turn)
    firm_ent = co.entity(firm_num)
    rec = home.economy.firms[str(firm_num)]
    rec[shares.SHARES] = {owners_ent: 100}
    rec[shares.ISSUED] = 100
    rec["fx_winddown"] = fxdeposits.MAX_WINDDOWN_TURNS
    arrears.add_wages(home, firm_ent, gen_ent, 1)
    arrears.add_wages(home, firm_ent, eng_ent, 1)
    arrears.add_tax(home, firm_ent, 5)
    fxmoney.transfer(world, cur1.id, (cur1.id, ledger.CB), (home.id, firm_ent), 1, "fx_exchange", 2)
    fxmoney.transfer(
        world, cur2.id, (cur2.id, ledger.CB), (home.id, firm_ent), 10, "fx_exchange", 10
    )

    gen_c1_b = fxmoney.holding(home, gen_ent, cur1.id)
    eng_c1_b = fxmoney.holding(home, eng_ent, cur1.id)
    own_c1_b = fxmoney.holding(home, owners_ent, cur1.id)
    gen_c2_b = fxmoney.holding(home, gen_ent, cur2.id)
    eng_c2_b = fxmoney.holding(home, eng_ent, cur2.id)
    gov_c2_b = fxmoney.holding(home, ledger.GOV, cur2.id)
    own_c2_b = fxmoney.holding(home, owners_ent, cur2.id)

    dissolve_firms(home, _stage_ctx(on_game, world))
    assert str(firm_num) not in home.economy.firms
    fxdeposits.cleanup_orphans(world, home, on_game.config)

    assert fxmoney.holding(home, gen_ent, cur1.id) == gen_c1_b
    assert fxmoney.holding(home, eng_ent, cur1.id) == eng_c1_b
    assert fxmoney.holding(home, owners_ent, cur1.id) == own_c1_b + 1
    assert fxmoney.holding(home, gen_ent, cur2.id) == gen_c2_b + 1
    assert fxmoney.holding(home, eng_ent, cur2.id) == eng_c2_b + 1
    assert fxmoney.holding(home, ledger.GOV, cur2.id) == gov_c2_b + 5
    assert fxmoney.holding(home, owners_ent, cur2.id) == own_c2_b + 3
    assert fxmoney.holding(home, firm_ent, cur1.id) == 0
    assert fxmoney.holding(home, firm_ent, cur2.id) == 0
    assert check(world) == []

    # --- ケース 2: 担保割れ不足 2 銀行各 1（cur1: 評価額 2 残高 1、cur2: 評価額 1 残高 10） ---
    world2 = copy.deepcopy(base_world)
    home2, safe2 = _market_pair(world2, on_game.defs)
    other2 = next(
        isl
        for isl in world2.islands.values()
        if isl.id not in (home2.id, safe2.id) and isl.has_economy
    )
    cur1_2, cur2_2 = sorted([safe2, other2], key=lambda isl: isl.id)
    active_b = banks.active_banks(home2)
    if len(active_b) < 2:
        free_tile = next(
            (t.x, t.y)
            for t in home2.tiles
            if t.terrain != "sea" and home2.facility_at(t.x, t.y) is None
        )
        open_bank(home2, _stage_ctx(on_game, world2), free_tile, OWNER_PRIVATE)
        active_b = banks.active_banks(home2)
    assert len(active_b) >= 2
    bank_a, bank_b = active_b[0], active_b[1]

    fxrates.ensure(world2, home2, cur1_2.id)
    fxrates.ensure(world2, cur1_2, home2.id)
    fxrates.ensure(world2, home2, cur2_2.id)
    fxrates.ensure(world2, cur2_2, home2.id)
    fxrates.rates(home2)[str(cur1_2.id)] = 2 * BASIS
    fxrates.rates(cur1_2)[str(home2.id)] = fxrates.inverse(2 * BASIS)
    fxrates.rates(home2)[str(cur2_2.id)] = BASIS
    fxrates.rates(cur2_2)[str(home2.id)] = BASIS

    firm2 = co.new_firm(home2, OWNER_PRIVATE, world2.turn)
    firm2_ent = co.entity(firm2)
    rec2 = home2.economy.firms[str(firm2)]
    rec2[shares.SHARES] = {owners_ent: 100}
    rec2[shares.ISSUED] = 100
    rec2["fx_winddown"] = fxdeposits.MAX_WINDDOWN_TURNS
    co.owe(home2, firm2, {bank_a: 1, bank_b: 1})
    fxmoney.transfer(
        world2, cur1_2.id, (cur1_2.id, ledger.CB), (home2.id, firm2_ent), 1, "fx_exchange", 2
    )
    fxmoney.transfer(
        world2, cur2_2.id, (cur2_2.id, ledger.CB), (home2.id, firm2_ent), 10, "fx_exchange", 10
    )

    ba_c1_b = fxmoney.holding(home2, bank_a, cur1_2.id)
    bb_c1_b = fxmoney.holding(home2, bank_b, cur1_2.id)
    own2_c1_b = fxmoney.holding(home2, owners_ent, cur1_2.id)
    ba_c2_b = fxmoney.holding(home2, bank_a, cur2_2.id)
    bb_c2_b = fxmoney.holding(home2, bank_b, cur2_2.id)
    ba_book_c2 = fxmoney.book_value(home2, bank_a, cur2_2.id)
    bb_book_c2 = fxmoney.book_value(home2, bank_b, cur2_2.id)
    own2_c2_b = fxmoney.holding(home2, owners_ent, cur2_2.id)

    dissolve_firms(home2, _stage_ctx(on_game, world2))
    assert str(firm2) not in home2.economy.firms
    fxdeposits.cleanup_orphans(world2, home2, on_game.config)

    assert fxmoney.holding(home2, bank_a, cur1_2.id) == ba_c1_b
    assert fxmoney.holding(home2, bank_b, cur1_2.id) == bb_c1_b
    assert fxmoney.holding(home2, owners_ent, cur1_2.id) == own2_c1_b + 1
    assert fxmoney.holding(home2, bank_a, cur2_2.id) == ba_c2_b + 1
    assert fxmoney.holding(home2, bank_b, cur2_2.id) == bb_c2_b + 1
    assert fxmoney.book_value(home2, bank_a, cur2_2.id) == ba_book_c2  # 回収外貨は簿価 0
    assert fxmoney.book_value(home2, bank_b, cur2_2.id) == bb_book_c2
    assert fxmoney.holding(home2, owners_ent, cur2_2.id) == own2_c2_b + 8
    assert check(world2) == []

    # --- ケース 3: 過払い 0 の複数通貨繰越（賃金 2 人各 2・cur1=2倍 残高 1 + cur2=1倍 残高 3） ---
    # cur2 単独では賃金合計 4 に足りず、cur1(2) で片方完済 → 未達のもう片方が cur2 へ繰り越される
    world3 = copy.deepcopy(base_world)
    home3, safe3 = _market_pair(world3, on_game.defs)
    other3 = next(
        isl
        for isl in world3.islands.values()
        if isl.id not in (home3.id, safe3.id) and isl.has_economy
    )
    cur1_3, cur2_3 = sorted([safe3, other3], key=lambda isl: isl.id)
    fxrates.ensure(world3, home3, cur1_3.id)
    fxrates.ensure(world3, cur1_3, home3.id)
    fxrates.ensure(world3, home3, cur2_3.id)
    fxrates.ensure(world3, cur2_3, home3.id)
    fxrates.rates(home3)[str(cur1_3.id)] = 2 * BASIS
    fxrates.rates(cur1_3)[str(home3.id)] = fxrates.inverse(2 * BASIS)
    fxrates.rates(home3)[str(cur2_3.id)] = BASIS
    fxrates.rates(cur2_3)[str(home3.id)] = BASIS

    firm3 = co.new_firm(home3, OWNER_PRIVATE, world3.turn)
    firm3_ent = co.entity(firm3)
    rec3 = home3.economy.firms[str(firm3)]
    rec3[shares.SHARES] = {owners_ent: 100}
    rec3[shares.ISSUED] = 100
    rec3["fx_winddown"] = fxdeposits.MAX_WINDDOWN_TURNS
    arrears.add_wages(home3, firm3_ent, gen_ent, 2)
    arrears.add_wages(home3, firm3_ent, eng_ent, 2)
    arrears.add_tax(home3, firm3_ent, 1)
    fxmoney.transfer(
        world3, cur1_3.id, (cur1_3.id, ledger.CB), (home3.id, firm3_ent), 1, "fx_exchange", 2
    )
    fxmoney.transfer(
        world3, cur2_3.id, (cur2_3.id, ledger.CB), (home3.id, firm3_ent), 3, "fx_exchange", 3
    )

    gen3_c1_b = fxmoney.holding(home3, gen_ent, cur1_3.id)
    eng3_c1_b = fxmoney.holding(home3, eng_ent, cur1_3.id)
    gen3_c2_b = fxmoney.holding(home3, gen_ent, cur2_3.id)
    eng3_c2_b = fxmoney.holding(home3, eng_ent, cur2_3.id)
    gov3_c2_b = fxmoney.holding(home3, ledger.GOV, cur2_3.id)
    own3_c2_b = fxmoney.holding(home3, owners_ent, cur2_3.id)

    dissolve_firms(home3, _stage_ctx(on_game, world3))
    fxdeposits.cleanup_orphans(world3, home3, on_game.config)

    d3_gen_c1 = fxmoney.holding(home3, gen_ent, cur1_3.id) - gen3_c1_b
    d3_eng_c1 = fxmoney.holding(home3, eng_ent, cur1_3.id) - eng3_c1_b
    d3_gen_c2 = fxmoney.holding(home3, gen_ent, cur2_3.id) - gen3_c2_b
    d3_eng_c2 = fxmoney.holding(home3, eng_ent, cur2_3.id) - eng3_c2_b
    assert sorted([d3_gen_c1, d3_eng_c1]) == [0, 1]
    assert (d3_gen_c1 == 0 and d3_gen_c2 == 2 and d3_eng_c2 == 0) or (
        d3_eng_c1 == 0 and d3_eng_c2 == 2 and d3_gen_c2 == 0
    )
    assert fxmoney.holding(home3, ledger.GOV, cur2_3.id) == gov3_c2_b + 1
    assert fxmoney.holding(home3, owners_ent, cur2_3.id) == own3_c2_b
    assert check(world3) == []

    # --- ケース 4: 無過払い優先（3 人 {100, 1, 1}・税 5・cur1=100倍 残高 2 + cur2=1倍 残高 10） ---
    world4 = copy.deepcopy(base_world)
    home4, safe4 = _market_pair(world4, on_game.defs)
    other4 = next(
        isl
        for isl in world4.islands.values()
        if isl.id not in (home4.id, safe4.id) and isl.has_economy
    )
    cur1_4, cur2_4 = sorted([safe4, other4], key=lambda isl: isl.id)
    fxrates.ensure(world4, home4, cur1_4.id)
    fxrates.ensure(world4, cur1_4, home4.id)
    fxrates.ensure(world4, home4, cur2_4.id)
    fxrates.ensure(world4, cur2_4, home4.id)
    fxrates.rates(home4)[str(cur1_4.id)] = 100 * BASIS
    fxrates.rates(cur1_4)[str(home4.id)] = fxrates.inverse(100 * BASIS)
    fxrates.rates(home4)[str(cur2_4.id)] = BASIS
    fxrates.rates(cur2_4)[str(home4.id)] = BASIS

    firm4 = co.new_firm(home4, OWNER_PRIVATE, world4.turn)
    firm4_ent = co.entity(firm4)
    rec4 = home4.economy.firms[str(firm4)]
    rec4[shares.SHARES] = {owners_ent: 100}
    rec4[shares.ISSUED] = 100
    rec4["fx_winddown"] = fxdeposits.MAX_WINDDOWN_TURNS
    arrears.add_wages(home4, firm4_ent, gen_ent, 100)
    arrears.add_wages(home4, firm4_ent, eng_ent, 1)
    arrears.add_wages(home4, firm4_ent, owners_ent, 1)
    arrears.add_tax(home4, firm4_ent, 5)
    fxmoney.transfer(
        world4, cur1_4.id, (cur1_4.id, ledger.CB), (home4.id, firm4_ent), 2, "fx_exchange", 200
    )
    fxmoney.transfer(
        world4, cur2_4.id, (cur2_4.id, ledger.CB), (home4.id, firm4_ent), 10, "fx_exchange", 10
    )

    gen4_c1_b = fxmoney.holding(home4, gen_ent, cur1_4.id)
    eng4_c1_b = fxmoney.holding(home4, eng_ent, cur1_4.id)
    own4_c1_b = fxmoney.holding(home4, owners_ent, cur1_4.id)
    gen4_c2_b = fxmoney.holding(home4, gen_ent, cur2_4.id)
    eng4_c2_b = fxmoney.holding(home4, eng_ent, cur2_4.id)
    own4_c2_b = fxmoney.holding(home4, owners_ent, cur2_4.id)
    gov4_c2_b = fxmoney.holding(home4, ledger.GOV, cur2_4.id)

    dissolve_firms(home4, _stage_ctx(on_game, world4))
    fxdeposits.cleanup_orphans(world4, home4, on_game.config)

    assert fxmoney.holding(home4, gen_ent, cur1_4.id) == gen4_c1_b + 1
    assert fxmoney.holding(home4, eng_ent, cur1_4.id) == eng4_c1_b
    assert fxmoney.holding(home4, owners_ent, cur1_4.id) == own4_c1_b + 1
    assert fxmoney.holding(home4, gen_ent, cur2_4.id) == gen4_c2_b
    assert fxmoney.holding(home4, eng_ent, cur2_4.id) == eng4_c2_b + 1
    assert fxmoney.holding(home4, ledger.GOV, cur2_4.id) == gov4_c2_b + 5
    assert fxmoney.holding(home4, owners_ent, cur2_4.id) == own4_c2_b + 4
    assert check(world4) == []


def test_dissolution_avoids_overpayment_and_aligns_rounding_across_stages(
    on_game: Game, base_world
) -> None:
    """過払い 0・債権額どおりの支払い優先・端の孤児回収への移管が賃金・税・担保割れで揃う。"""
    owners_ent = household(OWNERS)
    eng_ent = household(ENGINEERS)
    gen_ent = household(GENERAL)

    # ケース A: 債権 1、外貨 A(ID 小・評価額 2) と外貨 B(ID 大・評価額 1) 各 1 単位
    # → 賃金・税・担保割れ不足のすべてで B(1) により債権額どおり完済し、株主へ A(2) が残る
    for stage in ("wage", "tax", "deficiency"):
        world = copy.deepcopy(base_world)
        home, safe = _market_pair(world, on_game.defs)
        other = next(
            isl
            for isl in world.islands.values()
            if isl.id not in (home.id, safe.id) and isl.has_economy
        )
        cur_a, cur_b = sorted([safe, other], key=lambda isl: isl.id)
        assert cur_a.id < cur_b.id
        fxrates.ensure(world, home, cur_a.id)
        fxrates.ensure(world, cur_a, home.id)
        fxrates.ensure(world, home, cur_b.id)
        fxrates.ensure(world, cur_b, home.id)
        fxrates.rates(home)[str(cur_a.id)] = 2 * BASIS
        fxrates.rates(cur_a)[str(home.id)] = fxrates.inverse(2 * BASIS)
        fxrates.rates(home)[str(cur_b.id)] = BASIS
        fxrates.rates(cur_b)[str(home.id)] = BASIS

        firm_num = co.new_firm(home, OWNER_PRIVATE, world.turn)
        firm_ent = co.entity(firm_num)
        rec = home.economy.firms[str(firm_num)]
        rec[shares.SHARES] = {gen_ent: 100}
        rec[shares.ISSUED] = 100
        rec["fx_winddown"] = fxdeposits.MAX_WINDDOWN_TURNS
        if stage == "wage":
            creditor = eng_ent
            arrears.add_wages(home, firm_ent, creditor, 1)
        elif stage == "tax":
            creditor = ledger.GOV
            arrears.add_tax(home, firm_ent, 1)
        else:
            creditor = banks.active_banks(home)[0]
            co.owe(home, firm_num, {creditor: 1})

        fxmoney.transfer(
            world, cur_a.id, (cur_a.id, ledger.CB), (home.id, firm_ent), 1, "fx_exchange", 2
        )
        fxmoney.transfer(
            world, cur_b.id, (cur_b.id, ledger.CB), (home.id, firm_ent), 1, "fx_exchange", 1
        )
        cred_a_b = fxmoney.holding(home, creditor, cur_a.id)
        cred_b_b = fxmoney.holding(home, creditor, cur_b.id)
        sh_a_b = fxmoney.holding(home, gen_ent, cur_a.id)
        sh_b_b = fxmoney.holding(home, gen_ent, cur_b.id)

        dissolve_firms(home, _stage_ctx(on_game, world))
        assert str(firm_num) not in home.economy.firms
        fxdeposits.cleanup_orphans(world, home, on_game.config)

        assert fxmoney.holding(home, creditor, cur_a.id) == cred_a_b
        assert fxmoney.holding(home, creditor, cur_b.id) == cred_b_b + 1
        assert fxmoney.holding(home, gen_ent, cur_a.id) == sh_a_b + 1
        assert fxmoney.holding(home, gen_ent, cur_b.id) == sh_b_b
        assert check(world) == []

    def _collect_issuer_journal(
        world_arg,
        home_id: int,
        jlen_map: dict[int, int],
        valid_sources: set[str],
    ) -> dict[tuple[str, str, int], int]:
        """発行国帳簿の増分仕訳を検証し、(kind, dest_ent, cur_id) -> 合計額 を返す。"""
        prefix = f"nr:{home_id}:"
        seen: dict[tuple[str, str, int], int] = {}
        for cid, start_len in jlen_map.items():
            issuer = world_arg.islands[cid]
            for je in issuer.journal[start_len:]:
                src_holder = ledger.parse(je.credit)[0]
                dest_holder = ledger.parse(je.debit)[0]
                assert src_holder.startswith(prefix)
                assert dest_holder.startswith(prefix)
                assert src_holder[len(prefix) :] in valid_sources
                dest_ent = dest_holder[len(prefix) :]
                key = (je.kind, dest_ent, cid)
                seen[key] = seen.get(key, 0) + je.amount
        return seen

    # ケース B: 端しか残らないケース（債権 1 に対して評価額 2 の外貨 1 単位のみ）
    # 株主（hh:general）と孤児回収先（hh:owners）を別にし、下位へ渡らず回収先へ移ることを確認
    for stage in ("wage", "tax", "deficiency"):
        world = copy.deepcopy(base_world)
        home, safe = _market_pair(world, on_game.defs)
        assert (home.economy.households.get(OWNERS) or {}).get("persons", 0) > 0
        fxrates.ensure(world, home, safe.id)
        fxrates.ensure(world, safe, home.id)
        fxrates.rates(home)[str(safe.id)] = 2 * BASIS
        fxrates.rates(safe)[str(home.id)] = fxrates.inverse(2 * BASIS)

        firm_num = co.new_firm(home, OWNER_PRIVATE, world.turn)
        firm_ent = co.entity(firm_num)
        rec = home.economy.firms[str(firm_num)]
        rec[shares.SHARES] = {gen_ent: 100}  # 株主は hh:general（孤児回収先 hh:owners と別主体）
        rec[shares.ISSUED] = 100
        rec["fx_winddown"] = fxdeposits.MAX_WINDDOWN_TURNS
        if stage == "wage":
            creditor = eng_ent
            arrears.add_wages(home, firm_ent, creditor, 1)
            arrears.add_tax(home, firm_ent, 5)  # 下位順位も存在するが渡らないことを確認
        elif stage == "tax":
            creditor = ledger.GOV
            arrears.add_tax(home, firm_ent, 1)
            co.owe(home, firm_num, {banks.active_banks(home)[0]: 5})
        else:
            creditor = banks.active_banks(home)[0]
            co.owe(home, firm_num, {creditor: 1})

        fxmoney.transfer(
            world, safe.id, (safe.id, ledger.CB), (home.id, firm_ent), 1, "fx_exchange", 2
        )
        cred_b = fxmoney.holding(home, creditor, safe.id)
        gov_b = fxmoney.holding(home, ledger.GOV, safe.id)
        sh_b = fxmoney.holding(home, gen_ent, safe.id)
        own_b = fxmoney.holding(home, owners_ent, safe.id)

        dissolve_firms(home, _stage_ctx(on_game, world))
        assert str(firm_num) not in home.economy.firms
        # 清算直後は元債権一覧と株主名簿だけを記録し、外貨は未移管のまま企業口座に 1 単位残る
        assert fxmoney.holding(home, firm_ent, safe.id) == 1
        plans = (home.ext.get("trade") or {}).get(fxdeposits.LIQUIDATION) or {}
        assert isinstance(plans.get(firm_ent), dict)
        assert plans[firm_ent]["shareholders"] == {gen_ent: 100}

        # cleanup_orphans で過払い 0 配分→端が残り、株主（hh:general）や下位順位ではなく
        # 所定の孤児回収先（hh:owners）へ移る
        jlen_b = {safe.id: len(safe.journal)}
        fxdeposits.cleanup_orphans(world, home, on_game.config)
        assert fxmoney.holding(home, firm_ent, safe.id) == 0
        assert fxmoney.holding(home, creditor, safe.id) == cred_b
        if stage == "wage":
            assert fxmoney.holding(home, ledger.GOV, safe.id) == gov_b
        assert fxmoney.holding(home, gen_ent, safe.id) == sh_b
        assert fxmoney.holding(home, owners_ent, safe.id) == own_b + 1
        assert _collect_issuer_journal(world, home.id, jlen_b, {firm_ent}) == {
            ("equity_return", owners_ent, safe.id): 1,
        }
        assert check(world) == []

    # ケース C: 賃金 3 と 2、外貨 A(評価額 3) と外貨 B(評価額 2) 各 1 単位 → 高レート優先で両方完済
    world_c = copy.deepcopy(base_world)
    home_c, safe_c = _market_pair(world_c, on_game.defs)
    other_c = next(
        isl
        for isl in world_c.islands.values()
        if isl.id not in (home_c.id, safe_c.id) and isl.has_economy
    )
    cur_lo, cur_hi = sorted([safe_c, other_c], key=lambda isl: isl.id)
    fxrates.ensure(world_c, home_c, cur_lo.id)
    fxrates.ensure(world_c, cur_lo, home_c.id)
    fxrates.ensure(world_c, home_c, cur_hi.id)
    fxrates.ensure(world_c, cur_hi, home_c.id)
    fxrates.rates(home_c)[str(cur_lo.id)] = 2 * BASIS
    fxrates.rates(cur_lo)[str(home_c.id)] = fxrates.inverse(2 * BASIS)
    fxrates.rates(home_c)[str(cur_hi.id)] = 3 * BASIS
    fxrates.rates(cur_hi)[str(home_c.id)] = fxrates.inverse(3 * BASIS)

    firm_c = co.new_firm(home_c, OWNER_PRIVATE, world_c.turn)
    firm_c_ent = co.entity(firm_c)
    home_c.economy.firms[str(firm_c)][shares.SHARES] = {owners_ent: 100}
    home_c.economy.firms[str(firm_c)][shares.ISSUED] = 100
    home_c.economy.firms[str(firm_c)]["fx_winddown"] = fxdeposits.MAX_WINDDOWN_TURNS
    arrears.add_wages(home_c, firm_c_ent, gen_ent, 3)
    arrears.add_wages(home_c, firm_c_ent, eng_ent, 2)
    fxmoney.transfer(
        world_c, cur_lo.id, (cur_lo.id, ledger.CB), (home_c.id, firm_c_ent), 1, "fx_exchange", 2
    )
    fxmoney.transfer(
        world_c, cur_hi.id, (cur_hi.id, ledger.CB), (home_c.id, firm_c_ent), 1, "fx_exchange", 3
    )
    gen_hi_b = fxmoney.holding(home_c, gen_ent, cur_hi.id)
    eng_lo_b = fxmoney.holding(home_c, eng_ent, cur_lo.id)
    dissolve_firms(home_c, _stage_ctx(on_game, world_c))
    fxdeposits.cleanup_orphans(world_c, home_c, on_game.config)
    assert fxmoney.holding(home_c, gen_ent, cur_hi.id) == gen_hi_b + 1
    assert fxmoney.holding(home_c, eng_ent, cur_lo.id) == eng_lo_b + 1
    assert check(world_c) == []

    # ケース D: 低レート通貨（rate=0.7）残高 3 で債権 2 完済＋連鎖清算の端は孤児回収先へ移る
    world_d = copy.deepcopy(base_world)
    home_d, safe_d = _market_pair(world_d, on_game.defs)
    other_d = next(
        isl
        for isl in world_d.islands.values()
        if isl.id not in (home_d.id, safe_d.id) and isl.has_economy
    )
    fxrates.ensure(world_d, home_d, safe_d.id)
    fxrates.ensure(world_d, safe_d, home_d.id)
    fxrates.ensure(world_d, home_d, other_d.id)
    fxrates.ensure(world_d, other_d, home_d.id)
    fxrates.rates(home_d)[str(safe_d.id)] = 7_000  # 3 単位 = 評価額 2
    fxrates.rates(safe_d)[str(home_d.id)] = fxrates.inverse(7_000)
    fxrates.rates(home_d)[str(other_d.id)] = 2 * BASIS  # 1 単位 = 評価額 2（残債 1 に対し端）
    fxrates.rates(other_d)[str(home_d.id)] = fxrates.inverse(2 * BASIS)

    child = co.new_firm(home_d, OWNER_PRIVATE, world_d.turn)
    parent = co.new_firm(home_d, OWNER_PRIVATE, world_d.turn)
    child_ent, parent_ent = co.entity(child), co.entity(parent)
    home_d.economy.firms[str(child)][shares.SHARES] = {parent_ent: 100}
    home_d.economy.firms[str(child)][shares.ISSUED] = 100
    home_d.economy.firms[str(child)]["fx_winddown"] = fxdeposits.MAX_WINDDOWN_TURNS
    home_d.economy.firms[str(parent)][shares.SHARES] = {gen_ent: 100}
    home_d.economy.firms[str(parent)][shares.ISSUED] = 100
    arrears.add_wages(home_d, parent_ent, eng_ent, 3)
    fxmoney.transfer(
        world_d, safe_d.id, (safe_d.id, ledger.CB), (home_d.id, child_ent), 3, "fx_exchange", 2
    )
    fxmoney.transfer(
        world_d, other_d.id, (other_d.id, ledger.CB), (home_d.id, child_ent), 1, "fx_exchange", 2
    )
    eng_s_b = fxmoney.holding(home_d, eng_ent, safe_d.id)
    eng_o_b = fxmoney.holding(home_d, eng_ent, other_d.id)
    gen_s_b = fxmoney.holding(home_d, gen_ent, safe_d.id)
    own_s_b = fxmoney.holding(home_d, owners_ent, safe_d.id)

    dissolve_firms(home_d, _stage_ctx(on_game, world_d))
    # 外貨ゼロの親も子の株主名簿から参照されているため元債権・株主名簿が記録される（#8968）
    plans_d = (home_d.ext.get("trade") or {}).get(fxdeposits.LIQUIDATION) or {}
    assert plans_d[child_ent]["shareholders"] == {parent_ent: 100}
    assert plans_d[parent_ent]["wages"] == {eng_ent: 3}
    assert plans_d[parent_ent]["shareholders"] == {gen_ent: 100}

    jlen_d = {safe_d.id: len(safe_d.journal), other_d.id: len(other_d.journal)}
    fxdeposits.cleanup_orphans(world_d, home_d, on_game.config)
    # 高レート other_d(2) を 1 単位（残債 1）、次に safe_d(0.7) を 2 単位（評価額 1）で完済し、
    # 残る safe_d 1 単位が親の株主 hh:general へ渡る
    assert fxmoney.holding(home_d, eng_ent, other_d.id) == eng_o_b + 1
    assert fxmoney.holding(home_d, eng_ent, safe_d.id) == eng_s_b + 2
    assert fxmoney.holding(home_d, gen_ent, safe_d.id) == gen_s_b + 1
    assert fxmoney.holding(home_d, owners_ent, safe_d.id) == own_s_b
    assert _collect_issuer_journal(world_d, home_d.id, jlen_d, {child_ent}) == {
        ("wage_arrears_paid", eng_ent, other_d.id): 1,
        ("wage_arrears_paid", eng_ent, safe_d.id): 2,
        ("equity_return", gen_ent, safe_d.id): 1,
    }
    assert check(world_d) == []

    def _snapshot_totals(isl_arg) -> tuple[dict[str, dict[int, int]], dict[int, int]]:
        per_ent: dict[str, dict[int, int]] = {}
        totals: dict[int, int] = {}
        for ent, cur_map in fxmoney.holdings(isl_arg).items():
            for ck, (amt, _) in cur_map.items():
                if amt:
                    cid = int(ck)
                    per_ent.setdefault(ent, {})[cid] = amt
                    totals[cid] = totals.get(cid, 0) + amt
        return per_ent, totals

    # ケース E: 連鎖清算（レート 0.5）・親保有 1＋子移管 1、親の賃金残債 1 → 合算 2 単位で完済
    world_e = copy.deepcopy(base_world)
    home_e, safe_e = _market_pair(world_e, on_game.defs)
    fxrates.ensure(world_e, home_e, safe_e.id)
    fxrates.ensure(world_e, safe_e, home_e.id)
    fxrates.rates(home_e)[str(safe_e.id)] = 5_000  # 1 単位=0、2 単位=1
    fxrates.rates(safe_e)[str(home_e.id)] = fxrates.inverse(5_000)

    child_e = co.new_firm(home_e, OWNER_PRIVATE, world_e.turn)
    parent_e = co.new_firm(home_e, OWNER_PRIVATE, world_e.turn)
    child_e_ent, parent_e_ent = co.entity(child_e), co.entity(parent_e)
    home_e.economy.firms[str(child_e)][shares.SHARES] = {parent_e_ent: 100}
    home_e.economy.firms[str(child_e)][shares.ISSUED] = 100
    home_e.economy.firms[str(child_e)]["fx_winddown"] = fxdeposits.MAX_WINDDOWN_TURNS
    home_e.economy.firms[str(parent_e)][shares.SHARES] = {gen_ent: 100}
    home_e.economy.firms[str(parent_e)][shares.ISSUED] = 100
    home_e.economy.firms[str(parent_e)]["fx_winddown"] = fxdeposits.MAX_WINDDOWN_TURNS
    arrears.add_wages(home_e, parent_e_ent, eng_ent, 1)
    fxmoney.transfer(
        world_e, safe_e.id, (safe_e.id, ledger.CB), (home_e.id, child_e_ent), 1, "fx_exchange", 1
    )
    fxmoney.transfer(
        world_e, safe_e.id, (safe_e.id, ledger.CB), (home_e.id, parent_e_ent), 1, "fx_exchange", 1
    )
    before_e, before_tot_e = _snapshot_totals(home_e)

    dissolve_firms(home_e, _stage_ctx(on_game, world_e))
    plans_e = (home_e.ext.get("trade") or {}).get(fxdeposits.LIQUIDATION) or {}
    assert plans_e[child_e_ent]["shareholders"] == {parent_e_ent: 100}
    assert plans_e[parent_e_ent]["wages"] == {eng_ent: 1}
    assert plans_e[parent_e_ent]["shareholders"] == {gen_ent: 100}

    jlen_e = {safe_e.id: len(safe_e.journal)}
    fxdeposits.cleanup_orphans(world_e, home_e, on_game.config)
    after_e, after_tot_e = _snapshot_totals(home_e)
    assert after_tot_e == before_tot_e
    assert fxmoney.holding(home_e, child_e_ent, safe_e.id) == 0
    assert fxmoney.holding(home_e, parent_e_ent, safe_e.id) == 0
    assert after_e.get(eng_ent, {}).get(safe_e.id, 0) == (
        before_e.get(eng_ent, {}).get(safe_e.id, 0) + 2
    )
    assert after_e.get(owners_ent, {}).get(safe_e.id, 0) == (
        before_e.get(owners_ent, {}).get(safe_e.id, 0)
    )
    assert after_e.get(gen_ent, {}).get(safe_e.id, 0) == (
        before_e.get(gen_ent, {}).get(safe_e.id, 0)
    )
    assert _collect_issuer_journal(world_e, home_e.id, jlen_e, {child_e_ent, parent_e_ent}) == {
        ("wage_arrears_paid", eng_ent, safe_e.id): 2,
    }
    assert check(world_e) == []

    # ケース F: 連鎖清算（レート 1.5）・親保有 1＋子移管 1、親の賃金残債 2
    # → 1 単位のみ渡し過払い 0、下位順位（税・株主）へは 0、残る 1 単位は孤児回収先 hh:owners へ
    world_f = copy.deepcopy(base_world)
    home_f, safe_f = _market_pair(world_f, on_game.defs)
    fxrates.ensure(world_f, home_f, safe_f.id)
    fxrates.ensure(world_f, safe_f, home_f.id)
    fxrates.rates(home_f)[str(safe_f.id)] = 15_000  # 1 単位=1、2 単位=3（2 単位は過払い）
    fxrates.rates(safe_f)[str(home_f.id)] = fxrates.inverse(15_000)

    child_f = co.new_firm(home_f, OWNER_PRIVATE, world_f.turn)
    parent_f = co.new_firm(home_f, OWNER_PRIVATE, world_f.turn)
    child_f_ent, parent_f_ent = co.entity(child_f), co.entity(parent_f)
    home_f.economy.firms[str(child_f)][shares.SHARES] = {parent_f_ent: 100}
    home_f.economy.firms[str(child_f)][shares.ISSUED] = 100
    home_f.economy.firms[str(child_f)]["fx_winddown"] = fxdeposits.MAX_WINDDOWN_TURNS
    home_f.economy.firms[str(parent_f)][shares.SHARES] = {gen_ent: 100}
    home_f.economy.firms[str(parent_f)][shares.ISSUED] = 100
    home_f.economy.firms[str(parent_f)]["fx_winddown"] = fxdeposits.MAX_WINDDOWN_TURNS
    arrears.add_wages(home_f, parent_f_ent, eng_ent, 2)
    arrears.add_tax(home_f, parent_f_ent, 5)
    fxmoney.transfer(
        world_f, safe_f.id, (safe_f.id, ledger.CB), (home_f.id, child_f_ent), 1, "fx_exchange", 1
    )
    fxmoney.transfer(
        world_f, safe_f.id, (safe_f.id, ledger.CB), (home_f.id, parent_f_ent), 1, "fx_exchange", 1
    )
    before_f, before_tot_f = _snapshot_totals(home_f)

    dissolve_firms(home_f, _stage_ctx(on_game, world_f))
    plans_f = (home_f.ext.get("trade") or {}).get(fxdeposits.LIQUIDATION) or {}
    assert plans_f[child_f_ent]["shareholders"] == {parent_f_ent: 100}
    assert plans_f[parent_f_ent]["wages"] == {eng_ent: 2}
    assert plans_f[parent_f_ent]["tax"] == 5
    assert plans_f[parent_f_ent]["shareholders"] == {gen_ent: 100}

    jlen_f = {safe_f.id: len(safe_f.journal)}
    fxdeposits.cleanup_orphans(world_f, home_f, on_game.config)
    after_f, after_tot_f = _snapshot_totals(home_f)
    assert after_tot_f == before_tot_f
    assert fxmoney.holding(home_f, child_f_ent, safe_f.id) == 0
    assert fxmoney.holding(home_f, parent_f_ent, safe_f.id) == 0
    # 賃金受取人は 1 単位（評価額 1 <= 残債 2、過払い 0）のみ受取
    assert after_f.get(eng_ent, {}).get(safe_f.id, 0) == (
        before_f.get(eng_ent, {}).get(safe_f.id, 0) + 1
    )
    # 下位（税・株主）には 1 も渡らず、未配分の 1 単位は孤児回収先 hh:owners へ移る
    assert after_f.get(ledger.GOV, {}).get(safe_f.id, 0) == (
        before_f.get(ledger.GOV, {}).get(safe_f.id, 0)
    )
    assert after_f.get(gen_ent, {}).get(safe_f.id, 0) == (
        before_f.get(gen_ent, {}).get(safe_f.id, 0)
    )
    assert after_f.get(owners_ent, {}).get(safe_f.id, 0) == (
        before_f.get(owners_ent, {}).get(safe_f.id, 0) + 1
    )
    assert _collect_issuer_journal(world_f, home_f.id, jlen_f, {child_f_ent, parent_f_ent}) == {
        ("wage_arrears_paid", eng_ent, safe_f.id): 1,
        ("equity_return", owners_ent, safe_f.id): 1,
    }
    assert check(world_f) == []

    # ケース G: 複数子（混合株主あり）＋親保有の連鎖清算（レート 0.5）
    # child1 保有 2（parent 50%, owners 50%）+ child2 保有 1（parent 100%）+ parent 保有 1
    # → child1→owners 1 は保全され、親合流 3 単位で賃金 1（2 単位）を完済し残り 1 単位を株主 gen へ
    world_g = copy.deepcopy(base_world)
    home_g, safe_g = _market_pair(world_g, on_game.defs)
    fxrates.ensure(world_g, home_g, safe_g.id)
    fxrates.ensure(world_g, safe_g, home_g.id)
    fxrates.rates(home_g)[str(safe_g.id)] = 5_000
    fxrates.rates(safe_g)[str(home_g.id)] = fxrates.inverse(5_000)

    c1 = co.new_firm(home_g, OWNER_PRIVATE, world_g.turn)
    c2 = co.new_firm(home_g, OWNER_PRIVATE, world_g.turn)
    pg = co.new_firm(home_g, OWNER_PRIVATE, world_g.turn)
    c1_ent, c2_ent, pg_ent = co.entity(c1), co.entity(c2), co.entity(pg)
    home_g.economy.firms[str(c1)][shares.SHARES] = {pg_ent: 50, owners_ent: 50}
    home_g.economy.firms[str(c1)][shares.ISSUED] = 100
    home_g.economy.firms[str(c1)]["fx_winddown"] = fxdeposits.MAX_WINDDOWN_TURNS
    home_g.economy.firms[str(c2)][shares.SHARES] = {pg_ent: 100}
    home_g.economy.firms[str(c2)][shares.ISSUED] = 100
    home_g.economy.firms[str(c2)]["fx_winddown"] = fxdeposits.MAX_WINDDOWN_TURNS
    home_g.economy.firms[str(pg)][shares.SHARES] = {gen_ent: 100}
    home_g.economy.firms[str(pg)][shares.ISSUED] = 100
    home_g.economy.firms[str(pg)]["fx_winddown"] = fxdeposits.MAX_WINDDOWN_TURNS
    arrears.add_wages(home_g, pg_ent, eng_ent, 1)
    for ent_g, qty_g in ((c1_ent, 2), (c2_ent, 1), (pg_ent, 1)):
        fxmoney.transfer(
            world_g,
            safe_g.id,
            (safe_g.id, ledger.CB),
            (home_g.id, ent_g),
            qty_g,
            "fx_exchange",
            qty_g,
        )
    before_g, before_tot_g = _snapshot_totals(home_g)
    dissolve_firms(home_g, _stage_ctx(on_game, world_g))
    fxdeposits.cleanup_orphans(world_g, home_g, on_game.config)
    after_g, after_tot_g = _snapshot_totals(home_g)
    assert after_tot_g == before_tot_g
    for ent_g in (c1_ent, c2_ent, pg_ent):
        assert fxmoney.holding(home_g, ent_g, safe_g.id) == 0
    assert after_g.get(owners_ent, {}).get(safe_g.id, 0) == (
        before_g.get(owners_ent, {}).get(safe_g.id, 0) + 1
    )
    assert after_g.get(eng_ent, {}).get(safe_g.id, 0) == (
        before_g.get(eng_ent, {}).get(safe_g.id, 0) + 2
    )
    assert after_g.get(gen_ent, {}).get(safe_g.id, 0) == (
        before_g.get(gen_ent, {}).get(safe_g.id, 0) + 1
    )
    assert check(world_g) == []

    # ケース H: 破綻済み複数銀行の担保割れ不足が政府へ合算されるケース（#8956）
    # レート 1.5（各 1・計 2、外貨 2）→ 政府 1 単位（評価額 3 の過払い防止）、残り 1 は hh:owners へ
    # レート 0.5（各 1・計 2、外貨 2）→ 合算により政府 2 単位（評価額 1）を弁済、孤児回収 0
    for rate_h, exp_gov_add, exp_own_add in ((15_000, 1, 1), (5_000, 2, 0)):
        world_h = copy.deepcopy(base_world)
        home_h, safe_h = _market_pair(world_h, on_game.defs)
        fxrates.ensure(world_h, home_h, safe_h.id)
        fxrates.ensure(world_h, safe_h, home_h.id)
        fxrates.rates(home_h)[str(safe_h.id)] = rate_h
        fxrates.rates(safe_h)[str(home_h.id)] = fxrates.inverse(rate_h)

        failed_h: list[str] = []
        for _ in range(2):
            free_tile = next(
                (t.x, t.y)
                for t in home_h.tiles
                if t.terrain != "sea" and home_h.facility_at(t.x, t.y) is None
            )
            open_bank(home_h, _stage_ctx(on_game, world_h), free_tile, OWNER_PRIVATE)
            b_new = banks.bank_list(home_h)[-1]
            fac_b = banks.facility_of(home_h, b_new)
            assert fac_b is not None
            fac_b.economy["failed"] = world_h.turn
            assert banks.is_failed(home_h, b_new)
            failed_h.append(b_new)

        firm_h = co.new_firm(home_h, OWNER_PRIVATE, world_h.turn)
        firm_h_ent = co.entity(firm_h)
        home_h.economy.firms[str(firm_h)][shares.SHARES] = {gen_ent: 100}
        home_h.economy.firms[str(firm_h)][shares.ISSUED] = 100
        home_h.economy.firms[str(firm_h)]["fx_winddown"] = fxdeposits.MAX_WINDDOWN_TURNS
        co.owe(home_h, firm_h, {failed_h[0]: 1, failed_h[1]: 1})
        fxmoney.transfer(
            world_h,
            safe_h.id,
            (safe_h.id, ledger.CB),
            (home_h.id, firm_h_ent),
            2,
            "fx_exchange",
            fxrates.to_own(home_h, safe_h.id, 2),
        )
        before_h, before_tot_h = _snapshot_totals(home_h)
        dissolve_firms(home_h, _stage_ctx(on_game, world_h))
        plans_h = (home_h.ext.get("trade") or {}).get(fxdeposits.LIQUIDATION) or {}
        assert plans_h[firm_h_ent]["deficiency"] == {failed_h[0]: 1, failed_h[1]: 1}
        assert plans_h[firm_h_ent]["shareholders"] == {gen_ent: 100}

        jlen_h = {safe_h.id: len(safe_h.journal)}
        fxdeposits.cleanup_orphans(world_h, home_h, on_game.config)
        after_h, after_tot_h = _snapshot_totals(home_h)
        assert after_tot_h == before_tot_h
        assert fxmoney.holding(home_h, firm_h_ent, safe_h.id) == 0
        assert after_h.get(ledger.GOV, {}).get(safe_h.id, 0) == (
            before_h.get(ledger.GOV, {}).get(safe_h.id, 0) + exp_gov_add
        )
        assert after_h.get(gen_ent, {}).get(safe_h.id, 0) == (
            before_h.get(gen_ent, {}).get(safe_h.id, 0)
        )
        assert after_h.get(owners_ent, {}).get(safe_h.id, 0) == (
            before_h.get(owners_ent, {}).get(safe_h.id, 0) + exp_own_add
        )
        exp_j_h = {("foreclosure_recovery", ledger.GOV, safe_h.id): exp_gov_add}
        if exp_own_add > 0:
            exp_j_h[("equity_return", owners_ent, safe_h.id)] = exp_own_add
        assert _collect_issuer_journal(world_h, home_h.id, jlen_h, {firm_h_ent}) == exp_j_h
        assert check(world_h) == []

    # ケース H-2: 解散後に稼働中 2 行が破綻して政府へ合流するケース（#8960）
    # dissolve_firms() → 2 行破綻 → cleanup_orphans() の順で政府 1 単位、孤児回収先 hh:owners へ
    # 残り全量（外貨 2 なら 1、外貨 3 でも未完済のため 2）、別主体株主 hh:general へ 0 単位
    for init_qty_h2, exp_own_h2 in ((2, 1), (3, 2)):
        world_h2 = copy.deepcopy(base_world)
        home_h2, safe_h2 = _market_pair(world_h2, on_game.defs)
        fxrates.ensure(world_h2, home_h2, safe_h2.id)
        fxrates.ensure(world_h2, safe_h2, home_h2.id)
        fxrates.rates(home_h2)[str(safe_h2.id)] = 15_000
        fxrates.rates(safe_h2)[str(home_h2.id)] = fxrates.inverse(15_000)

        active_h2 = banks.active_banks(home_h2)
        while len(active_h2) < 2:
            free_tile = next(
                (t.x, t.y)
                for t in home_h2.tiles
                if t.terrain != "sea" and home_h2.facility_at(t.x, t.y) is None
            )
            open_bank(home_h2, _stage_ctx(on_game, world_h2), free_tile, OWNER_PRIVATE)
            active_h2 = banks.active_banks(home_h2)
        b1_h2, b2_h2 = active_h2[:2]

        firm_h2 = co.new_firm(home_h2, OWNER_PRIVATE, world_h2.turn)
        firm_h2_ent = co.entity(firm_h2)
        home_h2.economy.firms[str(firm_h2)][shares.SHARES] = {gen_ent: 100}
        home_h2.economy.firms[str(firm_h2)][shares.ISSUED] = 100
        home_h2.economy.firms[str(firm_h2)]["fx_winddown"] = fxdeposits.MAX_WINDDOWN_TURNS
        co.owe(home_h2, firm_h2, {b1_h2: 1, b2_h2: 1})
        fxmoney.transfer(
            world_h2,
            safe_h2.id,
            (safe_h2.id, ledger.CB),
            (home_h2.id, firm_h2_ent),
            init_qty_h2,
            "fx_exchange",
            fxrates.to_own(home_h2, safe_h2.id, init_qty_h2),
        )
        before_h2, before_tot_h2 = _snapshot_totals(home_h2)

        # 解散時は配分せず元の債権一覧と株主名簿のみ記録する
        dissolve_firms(home_h2, _stage_ctx(on_game, world_h2))
        plans_h2 = (home_h2.ext.get("trade") or {}).get(fxdeposits.LIQUIDATION) or {}
        assert plans_h2[firm_h2_ent]["deficiency"] == {b1_h2: 1, b2_h2: 1}
        assert plans_h2[firm_h2_ent]["shareholders"] == {gen_ent: 100}

        # 移管前に両行を破綻させてから cleanup_orphans() を実行
        for b_fail in (b1_h2, b2_h2):
            fac_bf = banks.facility_of(home_h2, b_fail)
            assert fac_bf is not None
            fac_bf.economy["failed"] = world_h2.turn
            assert banks.is_failed(home_h2, b_fail)

        jlen_h2 = {safe_h2.id: len(safe_h2.journal)}
        fxdeposits.cleanup_orphans(world_h2, home_h2, on_game.config)
        after_h2, after_tot_h2 = _snapshot_totals(home_h2)
        assert after_tot_h2 == before_tot_h2
        assert fxmoney.holding(home_h2, firm_h2_ent, safe_h2.id) == 0
        assert after_h2.get(ledger.GOV, {}).get(safe_h2.id, 0) == (
            before_h2.get(ledger.GOV, {}).get(safe_h2.id, 0) + 1
        )
        assert after_h2.get(owners_ent, {}).get(safe_h2.id, 0) == (
            before_h2.get(owners_ent, {}).get(safe_h2.id, 0) + exp_own_h2
        )
        assert after_h2.get(gen_ent, {}).get(safe_h2.id, 0) == (
            before_h2.get(gen_ent, {}).get(safe_h2.id, 0)
        )
        assert after_h2.get(b1_h2, {}).get(safe_h2.id, 0) == (
            before_h2.get(b1_h2, {}).get(safe_h2.id, 0)
        )
        assert after_h2.get(b2_h2, {}).get(safe_h2.id, 0) == (
            before_h2.get(b2_h2, {}).get(safe_h2.id, 0)
        )
        assert _collect_issuer_journal(world_h2, home_h2.id, jlen_h2, {firm_h2_ent}) == {
            ("foreclosure_recovery", ledger.GOV, safe_h2.id): 1,
            ("equity_return", owners_ent, safe_h2.id): exp_own_h2,
        }
        assert check(world_h2) == []

    # ケース I: 税と破綻行担保割れ不足がともに政府宛てで複数段を跨ぐケース（#8959）
    # (1) 税 1 + 破綻行 1（計 2）、レート 1.5、外貨 2 → 税に 1 単位、残り 1 単位は hh:owners
    # (2) 税 1 + 破綻行 2（計 3）、レート 1.5、外貨 2 → 税 1 + 担保割れ 1（評価額 3 == 3）
    # (3) 税 1 + 稼働行 1（計 2）、レート 1.5、外貨 2 → 計画後に破綻 → 政府 1 + 孤児回収 1
    for tax_i, def_i, pre_fail_i, exp_gov_i, exp_own_i, exp_kinds_i in (
        (1, 1, True, 1, 1, {"tax_arrears_paid": 1, "equity_return": 1}),
        (1, 2, True, 2, 0, {"tax_arrears_paid": 1, "foreclosure_recovery": 1}),
        (1, 1, False, 1, 1, {"tax_arrears_paid": 1, "equity_return": 1}),
    ):
        world_i = copy.deepcopy(base_world)
        home_i, safe_i = _market_pair(world_i, on_game.defs)
        fxrates.ensure(world_i, home_i, safe_i.id)
        fxrates.ensure(world_i, safe_i, home_i.id)
        fxrates.rates(home_i)[str(safe_i.id)] = 15_000
        fxrates.rates(safe_i)[str(home_i.id)] = fxrates.inverse(15_000)

        free_tile = next(
            (t.x, t.y)
            for t in home_i.tiles
            if t.terrain != "sea" and home_i.facility_at(t.x, t.y) is None
        )
        open_bank(home_i, _stage_ctx(on_game, world_i), free_tile, OWNER_PRIVATE)
        b_i = banks.bank_list(home_i)[-1]
        fac_bi = banks.facility_of(home_i, b_i)
        assert fac_bi is not None
        if pre_fail_i:
            fac_bi.economy["failed"] = world_i.turn

        firm_i = co.new_firm(home_i, OWNER_PRIVATE, world_i.turn)
        firm_i_ent = co.entity(firm_i)
        home_i.economy.firms[str(firm_i)][shares.SHARES] = {gen_ent: 100}
        home_i.economy.firms[str(firm_i)][shares.ISSUED] = 100
        home_i.economy.firms[str(firm_i)]["fx_winddown"] = fxdeposits.MAX_WINDDOWN_TURNS
        arrears.add_tax(home_i, firm_i_ent, tax_i)
        co.owe(home_i, firm_i, {b_i: def_i})
        fxmoney.transfer(
            world_i,
            safe_i.id,
            (safe_i.id, ledger.CB),
            (home_i.id, firm_i_ent),
            2,
            "fx_exchange",
            fxrates.to_own(home_i, safe_i.id, 2),
        )
        before_i, before_tot_i = _snapshot_totals(home_i)
        jlen_before = len(safe_i.journal)
        dissolve_firms(home_i, _stage_ctx(on_game, world_i))
        if not pre_fail_i:
            fac_bi.economy["failed"] = world_i.turn
        fxdeposits.cleanup_orphans(world_i, home_i, on_game.config)
        after_i, after_tot_i = _snapshot_totals(home_i)
        assert after_tot_i == before_tot_i
        assert fxmoney.holding(home_i, firm_i_ent, safe_i.id) == 0
        assert after_i.get(ledger.GOV, {}).get(safe_i.id, 0) == (
            before_i.get(ledger.GOV, {}).get(safe_i.id, 0) + exp_gov_i
        )
        assert after_i.get(owners_ent, {}).get(safe_i.id, 0) == (
            before_i.get(owners_ent, {}).get(safe_i.id, 0) + exp_own_i
        )
        assert after_i.get(gen_ent, {}).get(safe_i.id, 0) == (
            before_i.get(gen_ent, {}).get(safe_i.id, 0)
        )
        # 発行国帳簿の仕訳種別と支払元・受取先も突合（資産振替なので debit=受取先, credit=支払元）
        kinds_seen: dict[str, int] = {}
        for je in safe_i.journal[jlen_before:]:
            kinds_seen[je.kind] = kinds_seen.get(je.kind, 0) + je.amount
            assert ledger.parse(je.credit)[0] == ledger.nonresident(home_i.id, firm_i_ent)
            if je.kind in ("tax_arrears_paid", "foreclosure_recovery"):
                assert ledger.parse(je.debit)[0] == ledger.nonresident(home_i.id, ledger.GOV)
            elif je.kind == "equity_return":
                assert ledger.parse(je.debit)[0] == ledger.nonresident(home_i.id, owners_ent)
        assert kinds_seen == exp_kinds_i
        assert check(world_i) == []

    # ケース J-1（#8965 例 1）:
    # 稼働 2 行に担保割れ各 1・株主 hh:general・通貨 A(1.5)×2 + 通貨 B(1.0)×1
    # 解散後に両行破綻 → 移管時 1 回配分で政府へ A1・B1（foreclosure_recovery）、
    # 株主へ A1（equity_return）、孤児回収 0
    world_j1 = copy.deepcopy(base_world)
    home_j1, safe_j1 = _market_pair(world_j1, on_game.defs)
    other_j1 = next(
        isl
        for isl in world_j1.islands.values()
        if isl.id not in (home_j1.id, safe_j1.id) and isl.has_economy
    )
    cur_a_j1, cur_b_j1 = sorted([safe_j1, other_j1], key=lambda isl: isl.id)
    fxrates.ensure(world_j1, home_j1, cur_a_j1.id)
    fxrates.ensure(world_j1, cur_a_j1, home_j1.id)
    fxrates.ensure(world_j1, home_j1, cur_b_j1.id)
    fxrates.ensure(world_j1, cur_b_j1, home_j1.id)
    fxrates.rates(home_j1)[str(cur_a_j1.id)] = 15_000
    fxrates.rates(cur_a_j1)[str(home_j1.id)] = fxrates.inverse(15_000)
    fxrates.rates(home_j1)[str(cur_b_j1.id)] = BASIS
    fxrates.rates(cur_b_j1)[str(home_j1.id)] = BASIS

    active_j1 = banks.active_banks(home_j1)
    while len(active_j1) < 2:
        free_tile = next(
            (t.x, t.y)
            for t in home_j1.tiles
            if t.terrain != "sea" and home_j1.facility_at(t.x, t.y) is None
        )
        open_bank(home_j1, _stage_ctx(on_game, world_j1), free_tile, OWNER_PRIVATE)
        active_j1 = banks.active_banks(home_j1)
    b1_j1, b2_j1 = active_j1[:2]

    firm_j1 = co.new_firm(home_j1, OWNER_PRIVATE, world_j1.turn)
    firm_j1_ent = co.entity(firm_j1)
    home_j1.economy.firms[str(firm_j1)][shares.SHARES] = {gen_ent: 100}
    home_j1.economy.firms[str(firm_j1)][shares.ISSUED] = 100
    home_j1.economy.firms[str(firm_j1)]["fx_winddown"] = fxdeposits.MAX_WINDDOWN_TURNS
    co.owe(home_j1, firm_j1, {b1_j1: 1, b2_j1: 1})
    fxmoney.transfer(
        world_j1,
        cur_a_j1.id,
        (cur_a_j1.id, ledger.CB),
        (home_j1.id, firm_j1_ent),
        2,
        "fx_exchange",
        3,
    )
    fxmoney.transfer(
        world_j1,
        cur_b_j1.id,
        (cur_b_j1.id, ledger.CB),
        (home_j1.id, firm_j1_ent),
        1,
        "fx_exchange",
        1,
    )
    before_j1, before_tot_j1 = _snapshot_totals(home_j1)
    dissolve_firms(home_j1, _stage_ctx(on_game, world_j1))
    plans_j1 = (home_j1.ext.get("trade") or {}).get(fxdeposits.LIQUIDATION) or {}
    assert plans_j1[firm_j1_ent]["deficiency"] == {b1_j1: 1, b2_j1: 1}
    assert plans_j1[firm_j1_ent]["shareholders"] == {gen_ent: 100}
    for b_fail in (b1_j1, b2_j1):
        fac_bf = banks.facility_of(home_j1, b_fail)
        assert fac_bf is not None
        fac_bf.economy["failed"] = world_j1.turn
    jlen_j1 = {cur_a_j1.id: len(cur_a_j1.journal), cur_b_j1.id: len(cur_b_j1.journal)}
    fxdeposits.cleanup_orphans(world_j1, home_j1, on_game.config)
    after_j1, after_tot_j1 = _snapshot_totals(home_j1)
    assert after_tot_j1 == before_tot_j1
    assert fxmoney.holding(home_j1, firm_j1_ent, cur_a_j1.id) == 0
    assert fxmoney.holding(home_j1, firm_j1_ent, cur_b_j1.id) == 0
    assert after_j1.get(ledger.GOV, {}).get(cur_a_j1.id, 0) == (
        before_j1.get(ledger.GOV, {}).get(cur_a_j1.id, 0) + 1
    )
    assert after_j1.get(ledger.GOV, {}).get(cur_b_j1.id, 0) == (
        before_j1.get(ledger.GOV, {}).get(cur_b_j1.id, 0) + 1
    )
    assert after_j1.get(gen_ent, {}).get(cur_a_j1.id, 0) == (
        before_j1.get(gen_ent, {}).get(cur_a_j1.id, 0) + 1
    )
    assert after_j1.get(gen_ent, {}).get(cur_b_j1.id, 0) == (
        before_j1.get(gen_ent, {}).get(cur_b_j1.id, 0)
    )
    assert after_j1.get(owners_ent, {}).get(cur_a_j1.id, 0) == (
        before_j1.get(owners_ent, {}).get(cur_a_j1.id, 0)
    )
    assert after_j1.get(owners_ent, {}).get(cur_b_j1.id, 0) == (
        before_j1.get(owners_ent, {}).get(cur_b_j1.id, 0)
    )
    assert _collect_issuer_journal(world_j1, home_j1.id, jlen_j1, {firm_j1_ent}) == {
        ("foreclosure_recovery", ledger.GOV, cur_a_j1.id): 1,
        ("foreclosure_recovery", ledger.GOV, cur_b_j1.id): 1,
        ("equity_return", gen_ent, cur_a_j1.id): 1,
    }
    assert check(world_j1) == []

    # ケース J-2（#8965 例 2）: 稼働 2 行に担保割れ各 1・株主 hh:general・レート 0.8 × 5 単位
    # 解散後に両行破綻 → 政府へ 3 単位（評価額 2 で完済、foreclosure_recovery）、
    # 株主へ 2 単位（equity_return）、孤児回収 0
    world_j2 = copy.deepcopy(base_world)
    home_j2, safe_j2 = _market_pair(world_j2, on_game.defs)
    fxrates.ensure(world_j2, home_j2, safe_j2.id)
    fxrates.ensure(world_j2, safe_j2, home_j2.id)
    fxrates.rates(home_j2)[str(safe_j2.id)] = 8_000
    fxrates.rates(safe_j2)[str(home_j2.id)] = fxrates.inverse(8_000)

    active_j2 = banks.active_banks(home_j2)
    while len(active_j2) < 2:
        free_tile = next(
            (t.x, t.y)
            for t in home_j2.tiles
            if t.terrain != "sea" and home_j2.facility_at(t.x, t.y) is None
        )
        open_bank(home_j2, _stage_ctx(on_game, world_j2), free_tile, OWNER_PRIVATE)
        active_j2 = banks.active_banks(home_j2)
    b1_j2, b2_j2 = active_j2[:2]

    firm_j2 = co.new_firm(home_j2, OWNER_PRIVATE, world_j2.turn)
    firm_j2_ent = co.entity(firm_j2)
    home_j2.economy.firms[str(firm_j2)][shares.SHARES] = {gen_ent: 100}
    home_j2.economy.firms[str(firm_j2)][shares.ISSUED] = 100
    home_j2.economy.firms[str(firm_j2)]["fx_winddown"] = fxdeposits.MAX_WINDDOWN_TURNS
    co.owe(home_j2, firm_j2, {b1_j2: 1, b2_j2: 1})
    fxmoney.transfer(
        world_j2,
        safe_j2.id,
        (safe_j2.id, ledger.CB),
        (home_j2.id, firm_j2_ent),
        5,
        "fx_exchange",
        fxrates.to_own(home_j2, safe_j2.id, 5),
    )
    before_j2, before_tot_j2 = _snapshot_totals(home_j2)
    dissolve_firms(home_j2, _stage_ctx(on_game, world_j2))
    for b_fail in (b1_j2, b2_j2):
        fac_bf = banks.facility_of(home_j2, b_fail)
        assert fac_bf is not None
        fac_bf.economy["failed"] = world_j2.turn
    jlen_j2 = {safe_j2.id: len(safe_j2.journal)}
    fxdeposits.cleanup_orphans(world_j2, home_j2, on_game.config)
    after_j2, after_tot_j2 = _snapshot_totals(home_j2)
    assert after_tot_j2 == before_tot_j2
    assert fxmoney.holding(home_j2, firm_j2_ent, safe_j2.id) == 0
    assert after_j2.get(ledger.GOV, {}).get(safe_j2.id, 0) == (
        before_j2.get(ledger.GOV, {}).get(safe_j2.id, 0) + 3
    )
    assert after_j2.get(gen_ent, {}).get(safe_j2.id, 0) == (
        before_j2.get(gen_ent, {}).get(safe_j2.id, 0) + 2
    )
    assert after_j2.get(owners_ent, {}).get(safe_j2.id, 0) == (
        before_j2.get(owners_ent, {}).get(safe_j2.id, 0)
    )
    assert _collect_issuer_journal(world_j2, home_j2.id, jlen_j2, {firm_j2_ent}) == {
        ("foreclosure_recovery", ledger.GOV, safe_j2.id): 3,
        ("equity_return", gen_ent, safe_j2.id): 2,
    }
    assert check(world_j2) == []

    # ケース J-3（#8967 例）: 稼働 2 行に担保割れ 3 と 1・株主 hh:general・レート 2.0 × 2 単位
    # 解散後に両行破綻 → 政府向け債権計 4 を 2 単位で完済（foreclosure_recovery）、
    # 株主 0・孤児回収 0
    world_j3 = copy.deepcopy(base_world)
    home_j3, safe_j3 = _market_pair(world_j3, on_game.defs)
    fxrates.ensure(world_j3, home_j3, safe_j3.id)
    fxrates.ensure(world_j3, safe_j3, home_j3.id)
    fxrates.rates(home_j3)[str(safe_j3.id)] = 2 * BASIS
    fxrates.rates(safe_j3)[str(home_j3.id)] = fxrates.inverse(2 * BASIS)

    active_j3 = banks.active_banks(home_j3)
    while len(active_j3) < 2:
        free_tile = next(
            (t.x, t.y)
            for t in home_j3.tiles
            if t.terrain != "sea" and home_j3.facility_at(t.x, t.y) is None
        )
        open_bank(home_j3, _stage_ctx(on_game, world_j3), free_tile, OWNER_PRIVATE)
        active_j3 = banks.active_banks(home_j3)
    b1_j3, b2_j3 = active_j3[:2]

    firm_j3 = co.new_firm(home_j3, OWNER_PRIVATE, world_j3.turn)
    firm_j3_ent = co.entity(firm_j3)
    home_j3.economy.firms[str(firm_j3)][shares.SHARES] = {gen_ent: 100}
    home_j3.economy.firms[str(firm_j3)][shares.ISSUED] = 100
    home_j3.economy.firms[str(firm_j3)]["fx_winddown"] = fxdeposits.MAX_WINDDOWN_TURNS
    co.owe(home_j3, firm_j3, {b1_j3: 3, b2_j3: 1})
    fxmoney.transfer(
        world_j3,
        safe_j3.id,
        (safe_j3.id, ledger.CB),
        (home_j3.id, firm_j3_ent),
        2,
        "fx_exchange",
        fxrates.to_own(home_j3, safe_j3.id, 2),
    )
    before_j3, before_tot_j3 = _snapshot_totals(home_j3)
    dissolve_firms(home_j3, _stage_ctx(on_game, world_j3))
    plans_j3 = (home_j3.ext.get("trade") or {}).get(fxdeposits.LIQUIDATION) or {}
    assert plans_j3[firm_j3_ent]["deficiency"] == {b1_j3: 3, b2_j3: 1}
    for b_fail in (b1_j3, b2_j3):
        fac_bf = banks.facility_of(home_j3, b_fail)
        assert fac_bf is not None
        fac_bf.economy["failed"] = world_j3.turn
    jlen_j3 = {safe_j3.id: len(safe_j3.journal)}
    fxdeposits.cleanup_orphans(world_j3, home_j3, on_game.config)
    after_j3, after_tot_j3 = _snapshot_totals(home_j3)
    assert after_tot_j3 == before_tot_j3
    assert fxmoney.holding(home_j3, firm_j3_ent, safe_j3.id) == 0
    assert after_j3.get(ledger.GOV, {}).get(safe_j3.id, 0) == (
        before_j3.get(ledger.GOV, {}).get(safe_j3.id, 0) + 2
    )
    assert after_j3.get(gen_ent, {}).get(safe_j3.id, 0) == (
        before_j3.get(gen_ent, {}).get(safe_j3.id, 0)
    )
    assert after_j3.get(owners_ent, {}).get(safe_j3.id, 0) == (
        before_j3.get(owners_ent, {}).get(safe_j3.id, 0)
    )
    assert _collect_issuer_journal(world_j3, home_j3.id, jlen_j3, {firm_j3_ent}) == {
        ("foreclosure_recovery", ledger.GOV, safe_j3.id): 2,
    }
    assert check(world_j3) == []


def test_dissolution_allocation_invariants_randomized(on_game: Game, base_world) -> None:
    """数百通りの通貨・レート・債権構成（単体および連鎖清算）で清算配分の 5 不変条件を一括検証する。

    1. 過払い 0（各債権者の受取評価額合計 <= 債権額）
    2. 順位（先の順位の未弁済が残る間、後の順位へ 1 も渡さない）
    3. 端の行き先（元の債権構成で実機清算し、未配分端が hh:owners へ移り株主へ渡らない）
    4. 総額保存（通貨ごとに配分＋未配分 == 元残高、移管前後実残高一致・入力外通貨 0）
    5. 払い残しなし（残債に対し過払い 0 で 1 以上追加弁済できる外貨を残して終わらない）
    """
    rng = random.Random(20261216)
    world_tmpl = copy.deepcopy(base_world)
    home_tmpl, _ = _market_pair(world_tmpl, on_game.defs)
    peers = [
        isl.id for isl in world_tmpl.islands.values() if isl.id != home_tmpl.id and isl.has_economy
    ]
    assert len(peers) >= 3
    rate_pool = [
        3_000,
        5_000,
        6_000,
        7_000,
        BASIS,
        15_000,
        2 * BASIS,
        3 * BASIS,
        5 * BASIS,
        10 * BASIS,
        100 * BASIS,
    ]
    owners_ent = household(OWNERS)
    eng_ent = household(ENGINEERS)
    gen_ent = household(GENERAL)
    active_b = banks.active_banks(home_tmpl)
    while len(active_b) < 2:
        free_tile = next(
            (t.x, t.y)
            for t in home_tmpl.tiles
            if t.terrain != "sea" and home_tmpl.facility_at(t.x, t.y) is None
        )
        open_bank(home_tmpl, _stage_ctx(on_game, world_tmpl), free_tile, OWNER_PRIVATE)
        active_b = banks.active_banks(home_tmpl)
    failed_b: list[str] = []
    for _ in range(2):
        free_tile = next(
            (t.x, t.y)
            for t in home_tmpl.tiles
            if t.terrain != "sea" and home_tmpl.facility_at(t.x, t.y) is None
        )
        open_bank(home_tmpl, _stage_ctx(on_game, world_tmpl), free_tile, OWNER_PRIVATE)
        b_new = banks.bank_list(home_tmpl)[-1]
        fac_b = banks.facility_of(home_tmpl, b_new)
        assert fac_b is not None
        fac_b.economy["failed"] = world_tmpl.turn
        assert banks.is_failed(home_tmpl, b_new)
        failed_b.append(b_new)
    bank_ids = list(active_b[:2]) + failed_b
    orphan_checked = 0
    pure_orphan_checked = 0
    multi_failed_checked = 0
    multi_failed_orphan_checked = 0
    tax_and_failed_checked = 0

    def _verify_post_transfer_invariants(
        world_arg,
        home_arg,
        chosen_curs: list[int],
        jlen_map: dict[int, int],
        valid_sources: set[str],
        total_by_cur: dict[int, int],
        before_ent: dict[str, dict[int, int]],
        before_tot: dict[int, int],
        orig_wages: dict[str, int],
        orig_tax: int,
        orig_def_raw: dict[str, int],
        shareholder_ent: str,
        orphan_ent: str,
        label: str,
    ) -> tuple[int, dict[int, int], dict[str, int]]:
        """移管後の発行国仕訳と実残高から、破綻後の最終受取先基準で清算 5 不変条件を検証する。

        戻り値: (株主帰属数量合計, 通貨別孤児回収数量, 破綻後合流済み担保割れ債権).
        """
        assert shareholder_ent != orphan_ent
        # 移管後の銀行破綻状態を基準に担保割れ不足の最終受取先を確定
        def_by_dest: dict[str, int] = {}
        for b, owed in orig_def_raw.items():
            db = ledger.GOV if (ledger.is_bank(b) and banks.is_failed(home_arg, b)) else b
            def_by_dest[db] = def_by_dest.get(db, 0) + owed

        prefix = f"nr:{home_arg.id}:"
        wage_alloc: dict[str, dict[int, int]] = {}
        tax_alloc: dict[int, int] = {}
        def_alloc: dict[str, dict[int, int]] = {}
        sh_alloc: dict[int, int] = {}
        orphan_alloc: dict[int, int] = {}
        cum_alloc: dict[str, dict[int, int]] = {}
        journal_by_dest: dict[str, dict[int, int]] = {}
        journal_by_cur: dict[int, int] = {}
        sh_total_qty = 0

        for cid, start_len in jlen_map.items():
            issuer = world_arg.islands[cid]
            for je in issuer.journal[start_len:]:
                src_holder = ledger.parse(je.credit)[0]
                dest_holder = ledger.parse(je.debit)[0]
                assert src_holder.startswith(prefix), f"{label}: unexpected src {src_holder}"
                assert dest_holder.startswith(prefix), f"{label}: unexpected dest {dest_holder}"
                assert src_holder[len(prefix) :] in valid_sources, (
                    f"{label}: src {src_holder} not in {valid_sources}"
                )
                dest_ent = dest_holder[len(prefix) :]
                amt = int(je.amount)
                assert amt > 0
                assert cid in total_by_cur, f"{label}: unexpected currency {cid}"
                journal_by_cur[cid] = journal_by_cur.get(cid, 0) + amt
                journal_by_dest.setdefault(dest_ent, {})[cid] = (
                    journal_by_dest.get(dest_ent, {}).get(cid, 0) + amt
                )
                if je.kind == "wage_arrears_paid":
                    assert dest_ent in orig_wages, f"{label}: unexpected wage dest {dest_ent}"
                    wage_alloc.setdefault(dest_ent, {})[cid] = (
                        wage_alloc.get(dest_ent, {}).get(cid, 0) + amt
                    )
                    cum_alloc.setdefault(dest_ent, {})[cid] = (
                        cum_alloc.get(dest_ent, {}).get(cid, 0) + amt
                    )
                elif je.kind == "tax_arrears_paid":
                    assert dest_ent == ledger.GOV and orig_tax > 0, (
                        f"{label}: unexpected tax dest {dest_ent}"
                    )
                    tax_alloc[cid] = tax_alloc.get(cid, 0) + amt
                    cum_alloc.setdefault(dest_ent, {})[cid] = (
                        cum_alloc.get(dest_ent, {}).get(cid, 0) + amt
                    )
                elif je.kind == "foreclosure_recovery":
                    assert dest_ent in def_by_dest, (
                        f"{label}: unexpected def dest {dest_ent} not in {def_by_dest}"
                    )
                    def_alloc.setdefault(dest_ent, {})[cid] = (
                        def_alloc.get(dest_ent, {}).get(cid, 0) + amt
                    )
                    cum_alloc.setdefault(dest_ent, {})[cid] = (
                        cum_alloc.get(dest_ent, {}).get(cid, 0) + amt
                    )
                elif je.kind == "equity_return":
                    if dest_ent == shareholder_ent:
                        sh_alloc[cid] = sh_alloc.get(cid, 0) + amt
                        sh_total_qty += amt
                    elif dest_ent == orphan_ent:
                        orphan_alloc[cid] = orphan_alloc.get(cid, 0) + amt
                    else:
                        raise AssertionError(f"{label}: unexpected equity_return dest {dest_ent}")
                else:
                    raise AssertionError(f"{label}: unexpected journal kind {je.kind}")

        # (4) 総額保存・移管後実残高と発行国仕訳の完全突合（入力外通貨 0・清算企業 0）
        for cid, orig_amt in total_by_cur.items():
            assert journal_by_cur.get(cid, 0) == orig_amt, (
                f"{label}: currency {cid} journal sum {journal_by_cur.get(cid, 0)} != {orig_amt}"
            )
        after_ent, after_tot = _snapshot_island_fx(home_arg)
        assert after_tot == before_tot, f"{label}: island fx total changed"
        for src in valid_sources:
            assert src not in after_ent, f"{label}: liquidated source {src} still holds fx"
        for ent in (set(before_ent) | set(after_ent)) - valid_sources:
            b_map = before_ent.get(ent, {})
            a_map = after_ent.get(ent, {})
            for cid in set(b_map) | set(a_map):
                actual_add = a_map.get(cid, 0) - b_map.get(cid, 0)
                exp_add = journal_by_dest.get(ent, {}).get(cid, 0)
                if cid not in total_by_cur:
                    assert actual_add == 0 and exp_add == 0
                assert actual_add == exp_add, (
                    f"{label}: balance mismatch ent={ent} cur={cid}: "
                    f"actual={actual_add} != journal={exp_add}"
                )
        assert check(world_arg) == [], f"{label}: world check failed"

        # (1) 過払い 0（ステージ別増分および全ステージ通算累積評価額 <= 破綻後債権合計）
        rem_wages: dict[str, int] = {}
        for h_w, owed in orig_wages.items():
            paid = sum(fxrates.to_own(home_arg, c, q) for c, q in wage_alloc.get(h_w, {}).items())
            assert paid <= owed, f"{label}: wage overpay {h_w}: {paid} > {owed}"
            rem_wages[h_w] = owed - paid

        prior_gov_before_tax = wage_alloc.get(ledger.GOV, {})
        tax_paid = sum(
            fxrates.to_own(home_arg, c, prior_gov_before_tax.get(c, 0) + tax_alloc.get(c, 0))
            - fxrates.to_own(home_arg, c, prior_gov_before_tax.get(c, 0))
            for c in set(prior_gov_before_tax) | set(tax_alloc)
        )
        assert tax_paid <= orig_tax, f"{label}: tax overpay {tax_paid} > {orig_tax}"
        rem_tax = orig_tax - tax_paid

        rem_def: dict[str, int] = {}
        for db, owed in def_by_dest.items():
            prior_map: dict[int, int] = dict(wage_alloc.get(db, {}))
            if db == ledger.GOV:
                for c, q in tax_alloc.items():
                    prior_map[c] = prior_map.get(c, 0) + q
            d_map = def_alloc.get(db, {})
            paid_delta = sum(
                fxrates.to_own(home_arg, c, prior_map.get(c, 0) + d_map.get(c, 0))
                - fxrates.to_own(home_arg, c, prior_map.get(c, 0))
                for c in set(prior_map) | set(d_map)
            )
            assert paid_delta <= owed, f"{label}: def overpay {db}: {paid_delta} > {owed}"
            rem_def[db] = owed - paid_delta

        total_owed: dict[str, int] = {}
        for h_w, owed in orig_wages.items():
            total_owed[h_w] = total_owed.get(h_w, 0) + owed
        if orig_tax > 0:
            total_owed[ledger.GOV] = total_owed.get(ledger.GOV, 0) + orig_tax
        for db, owed in def_by_dest.items():
            total_owed[db] = total_owed.get(db, 0) + owed
        for dest_all, cur_map in cum_alloc.items():
            cum_eval = sum(fxrates.to_own(home_arg, c, q) for c, q in cur_map.items())
            assert cum_eval <= total_owed.get(dest_all, 0), (
                f"{label}: cumulative overpay {dest_all}: "
                f"{cum_eval} > {total_owed.get(dest_all, 0)}"
            )

        # (2) 順位・(3) 端の行き先・(5) 払い残しなし
        orphan_by_cur = {cid: orphan_alloc.get(cid, 0) for cid in total_by_cur}
        if any(v > 0 for v in rem_wages.values()):
            assert not tax_alloc and not def_alloc and sh_total_qty == 0, (
                f"{label}: priority violation after unpaid wages"
            )
            _assert_no_payable_left(home_arg, orphan_by_cur, rem_wages, cum_alloc, label)
        elif rem_tax > 0:
            assert not def_alloc and sh_total_qty == 0, (
                f"{label}: priority violation after unpaid tax"
            )
            _assert_no_payable_left(
                home_arg, orphan_by_cur, {ledger.GOV: rem_tax}, cum_alloc, label
            )
        elif any(v > 0 for v in rem_def.values()):
            assert sh_total_qty == 0, f"{label}: priority violation after unpaid def"
            _assert_no_payable_left(home_arg, orphan_by_cur, rem_def, cum_alloc, label)
        else:
            # 全債権完済なら孤児回収 0（残余はすべて株主へ帰属）
            assert sum(orphan_by_cur.values()) == 0, (
                f"{label}: unexpected orphan recovery after all claims paid: {orphan_by_cur}"
            )
        return sh_total_qty, orphan_by_cur, def_by_dest

    def _snapshot_island_fx(isl_arg) -> tuple[dict[str, dict[int, int]], dict[int, int]]:
        per_ent: dict[str, dict[int, int]] = {}
        totals: dict[int, int] = {}
        for ent, cur_map in fxmoney.holdings(isl_arg).items():
            for ck, (amt, _) in cur_map.items():
                if amt:
                    cid = int(ck)
                    per_ent.setdefault(ent, {})[cid] = amt
                    totals[cid] = totals.get(cid, 0) + amt
        return per_ent, totals

    def _assert_no_payable_left(
        isl_arg,
        rem_map: dict[int, int],
        stage_rem: dict[str, int],
        stage_alloc_map: dict[str, dict[int, int]],
        idx: str,
    ) -> None:
        for holder, left in stage_rem.items():
            if left <= 0:
                continue
            for cid, rem in rem_map.items():
                if rem <= 0:
                    continue
                prev_q = stage_alloc_map.get(holder, {}).get(cid, 0)
                prev_e = fxrates.to_own(isl_arg, cid, prev_q)
                for add_q in range(1, rem + 1):
                    delta = fxrates.to_own(isl_arg, cid, prev_q + add_q) - prev_e
                    if delta > left:
                        break
                    assert delta == 0, (
                        f"case {idx} payable left: holder={holder} left={left} "
                        f"cur={cid} rate={fxrates.rate(isl_arg, cid)} rem={rem} add={add_q}"
                    )

    for case_idx in range(300):
        isl = copy.deepcopy(home_tmpl)
        rotate = world_tmpl.turn + case_idx
        n_cur = rng.randint(1, min(4, len(peers)))
        chosen_curs = sorted(rng.sample(peers, n_cur))
        currencies: list[tuple[int, int]] = []
        orig_by_cur: dict[int, int] = {}
        for cid in chosen_curs:
            rate = rng.choice(rate_pool)
            fxrates.rates(isl)[str(cid)] = rate
            amt = rng.randint(0, 15)
            if amt > 0:
                currencies.append((cid, amt))
                orig_by_cur[cid] = amt

        wage_candidates = [gen_ent, eng_ent, owners_ent]
        n_wages = rng.randint(0, 3)
        orig_wages = {
            h: rng.choice([1, 2, 3, 5, 10, 25, 100]) for h in rng.sample(wage_candidates, n_wages)
        }
        orig_tax = rng.choice([0, 0, 1, 2, 5, 15, 50])
        n_def = rng.randint(0, len(bank_ids))
        orig_def = {b: rng.choice([1, 2, 3, 5, 20]) for b in rng.sample(bank_ids, n_def)}
        sh = {gen_ent: 100}

        wages_mut = dict(orig_wages)
        tax_mut = [orig_tax]
        def_mut = dict(orig_def)
        entries = fxdeposits._allocate_fx_entries(
            isl, currencies, wages_mut, tax_mut, def_mut, sh, rotate
        )

        orig_def_by_dest: dict[str, int] = {}
        for b, owed in orig_def.items():
            dest_b = ledger.GOV if banks.is_failed(isl, b) else b
            orig_def_by_dest[dest_b] = orig_def_by_dest.get(dest_b, 0) + owed

        # (4) 総額保存（通貨ごと＋入力外通貨検出）＆ 仕訳ごとの宛先照合
        used_by_cur: dict[int, int] = {}
        wage_alloc: dict[str, dict[int, int]] = {}
        tax_alloc: dict[int, int] = {}
        def_alloc: dict[str, dict[int, int]] = {}
        cum_alloc: dict[str, dict[int, int]] = {}
        eq_total = 0
        tax_total_qty = 0
        def_total_qty = 0
        for cur_id, dest, qty, kind in entries:
            c = int(cur_id)
            q = int(qty)
            d = str(dest)
            k = str(kind)
            assert q > 0
            assert c in orig_by_cur, f"case {case_idx} unexpected currency {c} not in {orig_by_cur}"
            used_by_cur[c] = used_by_cur.get(c, 0) + q
            if k == "wage_arrears_paid":
                assert d in orig_wages, f"case {case_idx} unexpected wage dest {d}"
                wage_alloc.setdefault(d, {})[c] = wage_alloc.get(d, {}).get(c, 0) + q
                cum_alloc.setdefault(d, {})[c] = cum_alloc.get(d, {}).get(c, 0) + q
            elif k == "tax_arrears_paid":
                assert d == ledger.GOV and orig_tax > 0, f"case {case_idx} unexpected tax dest {d}"
                tax_alloc[c] = tax_alloc.get(c, 0) + q
                cum_alloc.setdefault(d, {})[c] = cum_alloc.get(d, {}).get(c, 0) + q
                tax_total_qty += q
            elif k == "foreclosure_recovery":
                assert d in orig_def_by_dest, f"case {case_idx} unexpected def dest {d}"
                def_alloc.setdefault(d, {})[c] = def_alloc.get(d, {}).get(c, 0) + q
                cum_alloc.setdefault(d, {})[c] = cum_alloc.get(d, {}).get(c, 0) + q
                def_total_qty += q
            elif k == "equity_return":
                assert d in sh, f"case {case_idx} unexpected equity dest {d}"
                eq_total += q
            else:
                raise AssertionError(f"unexpected kind: {k}")

        assert set(used_by_cur) <= set(orig_by_cur)
        rem_by_cur: dict[int, int] = {}
        for cid, orig_amt in orig_by_cur.items():
            used = used_by_cur.get(cid, 0)
            assert 0 <= used <= orig_amt
            rem_by_cur[cid] = orig_amt - used
            assert used + rem_by_cur[cid] == orig_amt

        # (1) 過払い 0（ステージ別増分および全ステージ通算の累積量評価額 <= 債権合計）
        rem_wages: dict[str, int] = {}
        for h, owed in orig_wages.items():
            paid_eval = sum(fxrates.to_own(isl, c, q) for c, q in wage_alloc.get(h, {}).items())
            assert paid_eval <= owed, f"case {case_idx} wage overpay {h}: {paid_eval} > {owed}"
            rem_wages[h] = owed - paid_eval
            assert wages_mut.get(h, 0) == rem_wages[h]

        tax_paid_eval = sum(fxrates.to_own(isl, c, q) for c, q in tax_alloc.items())
        assert tax_paid_eval <= orig_tax, f"case {case_idx} tax overpay"
        rem_tax = orig_tax - tax_paid_eval
        assert tax_mut[0] == rem_tax

        rem_def_by_dest: dict[str, int] = {}
        for dest_b, owed in orig_def_by_dest.items():
            prior_map = tax_alloc if dest_b == ledger.GOV else {}
            def_map = def_alloc.get(dest_b, {})
            paid_delta = sum(
                fxrates.to_own(isl, c, prior_map.get(c, 0) + def_map.get(c, 0))
                - fxrates.to_own(isl, c, prior_map.get(c, 0))
                for c in set(prior_map) | set(def_map)
            )
            assert paid_delta <= owed, (
                f"case {case_idx} def overpay {dest_b}: {paid_delta} > {owed}"
            )
            rem_def_by_dest[dest_b] = owed - paid_delta
        assert sum(def_mut.values()) == sum(rem_def_by_dest.values())

        # 全ステージ通算の累積評価額チェック（同一受取先への複数段跨ぎ過払い 0）
        total_owed_by_dest: dict[str, int] = {}
        for h, owed in orig_wages.items():
            total_owed_by_dest[h] = total_owed_by_dest.get(h, 0) + owed
        if orig_tax > 0:
            total_owed_by_dest[ledger.GOV] = total_owed_by_dest.get(ledger.GOV, 0) + orig_tax
        for dest_b, owed in orig_def_by_dest.items():
            total_owed_by_dest[dest_b] = total_owed_by_dest.get(dest_b, 0) + owed
        for dest_all, cur_map in cum_alloc.items():
            cum_eval = sum(fxrates.to_own(isl, c, q) for c, q in cur_map.items())
            assert cum_eval <= total_owed_by_dest.get(dest_all, 0), (
                f"case {case_idx} cumulative overpay {dest_all}: "
                f"{cum_eval} > {total_owed_by_dest.get(dest_all, 0)}"
            )

        failed_in_case = sum(1 for b in orig_def if banks.is_failed(isl, b))
        if failed_in_case >= 2:
            multi_failed_checked += 1
        if orig_tax > 0 and failed_in_case >= 1:
            tax_and_failed_checked += 1

        # (2) 順位（先の順位が残る間は後の順位へ 1 も渡さない）
        wage_unpaid = any(v > 0 for v in rem_wages.values())
        tax_unpaid = rem_tax > 0
        def_unpaid = any(v > 0 for v in rem_def_by_dest.values())
        if wage_unpaid:
            assert tax_total_qty == 0 and def_total_qty == 0 and eq_total == 0
        elif tax_unpaid:
            assert def_total_qty == 0 and eq_total == 0
        elif def_unpaid:
            assert eq_total == 0
        else:
            # 全債権完済なら未配分は 0（全残余が株主へ配分済み）
            assert all(r == 0 for r in rem_by_cur.values())

        # (5) 払い残しなし（累積量基準で、未弁済残債に過払い 0 で追加できる外貨を残していない）
        if wage_unpaid:
            _assert_no_payable_left(isl, rem_by_cur, rem_wages, cum_alloc, str(case_idx))
        elif tax_unpaid:
            _assert_no_payable_left(
                isl, rem_by_cur, {ledger.GOV: rem_tax}, cum_alloc, str(case_idx)
            )
        elif def_unpaid:
            _assert_no_payable_left(isl, rem_by_cur, rem_def_by_dest, cum_alloc, str(case_idx))

        # (3) 端の行き先＆(4) 実残高の通貨別突合:
        # 元の債権構成（賃金・税・担保割れ不足）を 1 件も外さずそのまま実機再現し、
        # 実際に端が発生・回収されたケースだけを検証・計上する
        want_pure = owners_ent not in orig_wages
        want_multi_failed = (
            failed_in_case >= 2 and not wage_unpaid and not tax_unpaid and def_unpaid
        )
        if any(r > 0 for r in rem_by_cur.values()) and (
            orphan_checked < 25
            or (want_pure and pure_orphan_checked < 15)
            or (want_multi_failed and multi_failed_orphan_checked < 5)
        ):
            w_end = copy.deepcopy(world_tmpl)
            w_end.turn = rotate
            h_end = w_end.islands[home_tmpl.id]
            for cid in chosen_curs:
                r_val = fxrates.rate(isl, cid)
                fxrates.ensure(w_end, h_end, cid)
                fxrates.ensure(w_end, w_end.islands[cid], h_end.id)
                fxrates.rates(h_end)[str(cid)] = r_val
                fxrates.rates(w_end.islands[cid])[str(h_end.id)] = fxrates.inverse(r_val)
            fnum = co.new_firm(h_end, OWNER_PRIVATE, w_end.turn)
            fent = co.entity(fnum)
            frec = h_end.economy.firms[str(fnum)]
            frec[shares.SHARES] = {gen_ent: 100}  # 株主は hh:general（孤児回収先 hh:owners と別）
            frec[shares.ISSUED] = 100
            frec["fx_winddown"] = fxdeposits.MAX_WINDDOWN_TURNS
            for h_w, amt_w in orig_wages.items():
                arrears.add_wages(h_end, fent, h_w, amt_w)
            if orig_tax > 0:
                arrears.add_tax(h_end, fent, orig_tax)
            if orig_def:
                co.owe(h_end, fnum, orig_def)
            for cid, amt in currencies:
                fxmoney.transfer(
                    w_end,
                    cid,
                    (cid, ledger.CB),
                    (h_end.id, fent),
                    amt,
                    "fx_exchange",
                    fxrates.to_own(h_end, cid, amt),
                )
            before_ent, before_tot = _snapshot_island_fx(h_end)
            dissolve_firms(h_end, _stage_ctx(on_game, w_end))
            assert str(fnum) not in h_end.economy.firms

            plans_end = (h_end.ext.get("trade") or {}).get(fxdeposits.LIQUIDATION) or {}
            assert plans_end[fent]["wages"] == orig_wages
            assert plans_end[fent]["tax"] == orig_tax
            assert plans_end[fent]["deficiency"] == orig_def
            assert plans_end[fent]["shareholders"] == {gen_ent: 100}

            jlen_end = {cid: len(w_end.islands[cid].journal) for cid in chosen_curs}
            fxdeposits.cleanup_orphans(w_end, h_end, on_game.config)
            sh_qty_end, orphan_end, _ = _verify_post_transfer_invariants(
                w_end,
                h_end,
                chosen_curs,
                jlen_end,
                {fent},
                orig_by_cur,
                before_ent,
                before_tot,
                orig_wages,
                orig_tax,
                orig_def,
                gen_ent,
                owners_ent,
                f"single-{case_idx}",
            )
            assert sh_qty_end == 0
            assert orphan_end == rem_by_cur
            assert sum(orphan_end.values()) > 0
            orphan_checked += 1
            if want_pure:
                pure_orphan_checked += 1
            if want_multi_failed:
                multi_failed_orphan_checked += 1

    assert orphan_checked >= 25
    assert pure_orphan_checked >= 15
    assert multi_failed_checked >= 20
    assert multi_failed_orphan_checked >= 3
    assert tax_and_failed_checked >= 15

    # 解散（dissolve_firms）と移管（cleanup_orphans）の間に債権者銀行が破綻する
    # 実機 5 不変条件ランダム検証（60 件、#8965 / #8966 / #8967 対応）
    post_fail_merged = 0
    post_fail_completed_to_sh = 0
    post_fail_orphan = 0
    post_fail_rate_pool = [5_000, 7_000, 8_000, BASIS, 15_000, 2 * BASIS, 3 * BASIS]
    for pf_idx in range(60):
        w_pf = copy.deepcopy(world_tmpl)
        w_pf.turn = world_tmpl.turn + 1_000 + pf_idx
        h_pf = w_pf.islands[home_tmpl.id]
        n_cur = rng.randint(1, min(3, len(peers)))
        chosen_curs = sorted(rng.sample(peers, n_cur))
        pf_by_cur: dict[int, int] = {}
        for cid in chosen_curs:
            r_val = rng.choice(post_fail_rate_pool)
            fxrates.ensure(w_pf, h_pf, cid)
            fxrates.ensure(w_pf, w_pf.islands[cid], h_pf.id)
            fxrates.rates(h_pf)[str(cid)] = r_val
            fxrates.rates(w_pf.islands[cid])[str(h_pf.id)] = fxrates.inverse(r_val)
            pf_by_cur[cid] = rng.randint(1, 6)

        f_pf = co.new_firm(h_pf, OWNER_PRIVATE, w_pf.turn)
        f_pf_ent = co.entity(f_pf)
        h_pf.economy.firms[str(f_pf)][shares.SHARES] = {gen_ent: 100}
        h_pf.economy.firms[str(f_pf)][shares.ISSUED] = 100
        h_pf.economy.firms[str(f_pf)]["fx_winddown"] = fxdeposits.MAX_WINDDOWN_TURNS

        pf_wages = {
            h: rng.choice([1, 2, 3]) for h in rng.sample([gen_ent, eng_ent], rng.choice([0, 0, 1]))
        }
        pf_tax = rng.choice([0, 0, 1, 2])
        # 必ず稼働銀行を 1〜2 行含め、既破綻銀行もランダムに混ぜる
        n_act = rng.choice([1, 2, 2])
        chosen_act = rng.sample(list(active_b[:2]), n_act)
        chosen_pre = rng.sample(failed_b, rng.choice([0, 0, 1]))
        pf_def: dict[str, int] = {b: rng.choice([1, 2, 3, 5]) for b in chosen_act + chosen_pre}

        for h_w, amt_w in pf_wages.items():
            arrears.add_wages(h_pf, f_pf_ent, h_w, amt_w)
        if pf_tax > 0:
            arrears.add_tax(h_pf, f_pf_ent, pf_tax)
        co.owe(h_pf, f_pf, pf_def)
        for cid, amt in pf_by_cur.items():
            fxmoney.transfer(
                w_pf,
                cid,
                (cid, ledger.CB),
                (h_pf.id, f_pf_ent),
                amt,
                "fx_exchange",
                fxrates.to_own(h_pf, cid, amt),
            )
        pf_before_ent, pf_before_tot = _snapshot_island_fx(h_pf)

        # 1. 解散時点: 稼働行が元の銀行 ID のまま元債権として保存される（未配分）
        dissolve_firms(h_pf, _stage_ctx(on_game, w_pf))
        assert str(f_pf) not in h_pf.economy.firms
        plans_pf = (h_pf.ext.get("trade") or {}).get(fxdeposits.LIQUIDATION) or {}
        assert plans_pf[f_pf_ent]["deficiency"] == pf_def
        assert plans_pf[f_pf_ent]["shareholders"] == {gen_ent: 100}

        # 2. 解散後〜移管前に稼働中の債権銀行を 1〜2 行破綻させる
        fail_count = len(chosen_act) if (len(chosen_act) == 1 or rng.random() < 0.75) else 1
        to_fail = rng.sample(chosen_act, fail_count)
        for b_f in to_fail:
            fac_bf = banks.facility_of(h_pf, b_f)
            assert fac_bf is not None
            fac_bf.economy["failed"] = w_pf.turn
            assert banks.is_failed(h_pf, b_f)

        # 3. 移管実行 → 破綻後の最終受取先基準で発行国仕訳・実残高・5 不変条件を一括検証
        jlen_pf = {cid: len(w_pf.islands[cid].journal) for cid in chosen_curs}
        fxdeposits.cleanup_orphans(w_pf, h_pf, on_game.config)
        sh_qty_pf, orphan_pf, _ = _verify_post_transfer_invariants(
            w_pf,
            h_pf,
            chosen_curs,
            jlen_pf,
            {f_pf_ent},
            pf_by_cur,
            pf_before_ent,
            pf_before_tot,
            pf_wages,
            pf_tax,
            pf_def,
            gen_ent,
            owners_ent,
            f"post-fail-{pf_idx}",
        )
        gov_sources = (1 if pf_tax > 0 else 0) + len(chosen_pre) + len(to_fail)
        if gov_sources >= 2:
            post_fail_merged += 1
        if sh_qty_pf > 0 and sum(orphan_pf.values()) == 0:
            post_fail_completed_to_sh += 1
        if sum(orphan_pf.values()) > 0:
            post_fail_orphan += 1

    assert post_fail_merged >= 25
    assert post_fail_completed_to_sh >= 5
    assert post_fail_orphan >= 5

    # 連鎖清算（親保有＋子移管・外貨ゼロ親・途中銀行破綻混入）の実機 5 不変条件ランダム検証（40 件）
    chain_orphan_checked = 0
    chain_zero_parent_checked = 0
    chain_post_fail_checked = 0
    chain_rate_pool = [5_000, 7_000, 8_000, BASIS, 15_000, 2 * BASIS, 3 * BASIS]
    for chain_idx in range(40):
        w_ch = copy.deepcopy(world_tmpl)
        w_ch.turn = world_tmpl.turn + 500 + chain_idx
        h_ch = w_ch.islands[home_tmpl.id]
        n_cur = rng.randint(1, min(3, len(peers)))
        chosen_curs = sorted(rng.sample(peers, n_cur))
        zero_parent = chain_idx % 4 == 0  # 1/4 は外貨ゼロの親（#8968 経路）
        parent_by_cur: dict[int, int] = {}
        child_by_cur: dict[int, int] = {}
        total_by_cur: dict[int, int] = {}
        for cid in chosen_curs:
            r_val = rng.choice(chain_rate_pool)
            fxrates.ensure(w_ch, h_ch, cid)
            fxrates.ensure(w_ch, w_ch.islands[cid], h_ch.id)
            fxrates.rates(h_ch)[str(cid)] = r_val
            fxrates.rates(w_ch.islands[cid])[str(h_ch.id)] = fxrates.inverse(r_val)
            p_amt = 0 if zero_parent else rng.randint(0, 4)
            c_amt = rng.randint(1, 4) if zero_parent else rng.randint(0, 4)
            if p_amt == 0 and c_amt == 0:
                p_amt, c_amt = 1, 1
            if p_amt > 0:
                parent_by_cur[cid] = p_amt
            if c_amt > 0:
                child_by_cur[cid] = c_amt
            total_by_cur[cid] = p_amt + c_amt

        child_n = co.new_firm(h_ch, OWNER_PRIVATE, w_ch.turn)
        parent_n = co.new_firm(h_ch, OWNER_PRIVATE, w_ch.turn)
        child_e, parent_e = co.entity(child_n), co.entity(parent_n)
        h_ch.economy.firms[str(child_n)][shares.SHARES] = {parent_e: 100}
        h_ch.economy.firms[str(child_n)][shares.ISSUED] = 100
        h_ch.economy.firms[str(child_n)]["fx_winddown"] = fxdeposits.MAX_WINDDOWN_TURNS
        h_ch.economy.firms[str(parent_n)][shares.SHARES] = {gen_ent: 100}
        h_ch.economy.firms[str(parent_n)][shares.ISSUED] = 100
        h_ch.economy.firms[str(parent_n)]["fx_winddown"] = fxdeposits.MAX_WINDDOWN_TURNS

        ch_wages = {
            h: rng.choice([1, 2, 3, 5, 10])
            for h in rng.sample([gen_ent, eng_ent], rng.randint(0, 2))
        }
        ch_tax = rng.choice([0, 1, 2, 5])
        ch_def = {
            b: rng.choice([1, 2, 5]) for b in rng.sample(bank_ids, rng.randint(0, len(bank_ids)))
        }
        for h_w, amt_w in ch_wages.items():
            arrears.add_wages(h_ch, parent_e, h_w, amt_w)
        if ch_tax > 0:
            arrears.add_tax(h_ch, parent_e, ch_tax)
        if ch_def:
            co.owe(h_ch, parent_n, ch_def)
        for cid, amt in parent_by_cur.items():
            fxmoney.transfer(
                w_ch,
                cid,
                (cid, ledger.CB),
                (h_ch.id, parent_e),
                amt,
                "fx_exchange",
                fxrates.to_own(h_ch, cid, amt),
            )
        for cid, amt in child_by_cur.items():
            fxmoney.transfer(
                w_ch,
                cid,
                (cid, ledger.CB),
                (h_ch.id, child_e),
                amt,
                "fx_exchange",
                fxrates.to_own(h_ch, cid, amt),
            )
        ch_before_ent, ch_before_tot = _snapshot_island_fx(h_ch)
        dissolve_firms(h_ch, _stage_ctx(on_game, w_ch))
        assert str(child_n) not in h_ch.economy.firms
        assert str(parent_n) not in h_ch.economy.firms

        plans_ch = (h_ch.ext.get("trade") or {}).get(fxdeposits.LIQUIDATION) or {}
        if child_by_cur:
            assert plans_ch[child_e]["shareholders"] == {parent_e: 100}
        assert parent_e in plans_ch
        assert plans_ch[parent_e]["wages"] == ch_wages
        assert plans_ch[parent_e]["tax"] == ch_tax
        assert plans_ch[parent_e]["deficiency"] == ch_def
        assert plans_ch[parent_e]["shareholders"] == {gen_ent: 100}

        # 連鎖清算にも解散後〜移管前の債権銀行破綻を混入させる
        ch_act_banks = [b for b in ch_def if not banks.is_failed(h_ch, b)]
        if ch_act_banks and rng.random() < 0.7:
            for b_f in rng.sample(ch_act_banks, rng.randint(1, len(ch_act_banks))):
                fac_bf = banks.facility_of(h_ch, b_f)
                assert fac_bf is not None
                fac_bf.economy["failed"] = w_ch.turn
            chain_post_fail_checked += 1

        jlen_ch = {cid: len(w_ch.islands[cid].journal) for cid in chosen_curs}
        fxdeposits.cleanup_orphans(w_ch, h_ch, on_game.config)
        _, ch_orphan_by_cur, _ = _verify_post_transfer_invariants(
            w_ch,
            h_ch,
            chosen_curs,
            jlen_ch,
            {child_e, parent_e},
            total_by_cur,
            ch_before_ent,
            ch_before_tot,
            ch_wages,
            ch_tax,
            ch_def,
            gen_ent,
            owners_ent,
            f"chain-{chain_idx}",
        )
        if sum(ch_orphan_by_cur.values()) > 0:
            chain_orphan_checked += 1
        if zero_parent:
            chain_zero_parent_checked += 1

    assert chain_orphan_checked >= 5
    assert chain_zero_parent_checked >= 8
    assert chain_post_fail_checked >= 10


def test_fx_order_unchanged_for_existing_actors_when_private_zero(
    game: Game, on_game: Game, base_world
) -> None:
    """選択通貨が決まっても家計・企業の保有と注文がゼロなら板寄せ順と既存約定が OFF と一致する。"""
    world_base = copy.deepcopy(base_world)
    home, safe = _market_pair(world_base, on_game.defs)
    other = next(
        isl
        for isl in world_base.islands.values()
        if isl.id not in (home.id, safe.id) and isl.has_economy
    )
    # 選択通貨 cur_pick の ID が非選択通貨 cur_other より小さい構成を作る
    cur_pick, cur_other = sorted([safe, other], key=lambda isl: isl.id)
    assert cur_pick.id < cur_other.id

    # cur_pick が逃避先に選ばれるよう予想インフレと金利を設定（cur_other はインフレ高で非選択）
    _set_expected(home, world_base.turn, 0.30)
    _set_expected(cur_pick, world_base.turn, 0.01)
    _set_expected(cur_other, world_base.turn, 0.28)
    home.policy.deposit_rate = 100
    for isl in (home, cur_pick, cur_other):
        isl.policy.capital_controls = policy.FREE
        isl.policy.embargoes.clear()
        isl.policy.fx_intervention.clear()
        isl.policy.fx_peg.clear()
    for peer in (cur_pick, cur_other):
        fxrates.ensure(world_base, home, peer.id)
        fxrates.ensure(world_base, peer, home.id)
        fxrates.rates(home)[str(peer.id)] = BASIS
        fxrates.rates(peer)[str(home.id)] = BASIS
        _seed_cb_reserves(world_base, home, peer, 200_000)

    # 家計・民営企業の外貨保有を 0 にし、手元資金もバッファ以下に絞って外貨注文を 0 件にする
    for ent in list(fxmoney.holdings(home)):
        if ent.startswith("hh:") or co.is_firm(ent):
            for k, (amt, bk) in list(fxmoney.holdings(home)[ent].items()):
                if amt > 0:
                    fxmoney.transfer(
                        world_base,
                        int(k),
                        (home.id, ent),
                        (int(k), ledger.CB),
                        amt,
                        "fx_exchange",
                        bk,
                    )
    for layer in fxdeposits.HOUSEHOLD_LAYERS:
        ent = household(layer)
        cash = ledger.money(home, ent)
        if cash > 1:
            ledger.pay(home, ent, ledger.CB, cash - 1, "tax_income")
    for fnum in list(home.economy.firms):
        ent = co.entity(int(fnum))
        cash = ledger.money(home, ent)
        if cash > 1:
            ledger.pay(home, ent, ledger.CB, cash - 1, "tax_corporate")

    # 選択通貨が cur_pick に決まり、かつ家計・企業の外貨保有も注文もゼロであることを事前確認
    pick, intensity = fxdeposits.active_pick(
        world_base, on_game.defs, on_game.config, home, world_base.turn + 1
    )
    assert pick == cur_pick.id and intensity > 0.0
    width = fxrates.band_width(on_game.config)
    assert (
        fxdeposits.needs_for_pick(
            home, on_game.defs, on_game.config, pick, intensity, world_base.turn + 1, width
        )
        == {}
    )

    # 政府に 2 通貨（cur_pick と cur_other）の契約支払いを各 5,000 付け、
    # 政府の利用可能資金を 6,000（両方同時には買えない額）に絞る
    good = next(iter(on_game.defs.goods))
    for cid, seller in ((9001, cur_pick), (9002, cur_other)):
        contracts.contracts(world_base).append(
            {
                "id": cid,
                "seller": seller.id,
                "buyer": home.id,
                "proposer": home.id,
                "good": good,
                "qty": 5_000 * QUANTITY_SCALE,
                "price": 1,
                "currency": seller.id,
                "turns": 5,
                "indefinite": False,
                "state": contracts.ACTIVE,
                "created": world_base.turn,
                "start": world_base.turn,
                "end": world_base.turn + 6,
                "delivered": 0,
                "paid": 0,
                "short": 0,
                "delivery": contracts.MARKET,
            }
        )
    # 政府・中銀の外貨は 0 にして政府に必ず板で買わせ、商業銀行に各通貨 20,000 の売り板を持たせる
    # （銀行は家計・民営企業ではないため、家計・民営企業の保有も注文も 0 のまま売り板が立つ）
    bank_seller = banks.active_banks(home)[0]
    for peer in (cur_pick, cur_other):
        for ent in (ledger.GOV, ledger.CB):
            amt = fxmoney.holding(home, ent, peer.id)
            if amt > 0:
                bk = fxmoney.book_value(home, ent, peer.id)
                fxmoney.transfer(
                    world_base,
                    peer.id,
                    (home.id, ent),
                    (peer.id, ledger.CB),
                    amt,
                    "fx_exchange",
                    bk,
                )
        fxmoney.transfer(
            world_base,
            peer.id,
            (peer.id, ledger.CB),
            (home.id, bank_seller),
            20_000,
            "fx_exchange",
            20_000,
        )
    # 政府の利用可能資金をちょうど 6,000 に調整
    gp = gov_payer()
    avail = funds.available(home, gp)
    if avail > 6_000:
        ledger.pay(home, ledger.GOV, ledger.CB, avail - 6_000, "tax_corporate")
    elif avail < 6_000:
        ledger.pay(home, ledger.CB, ledger.GOV, 6_000 - avail, "grant")
    assert funds.available(home, gp) == 6_000

    # 同一初期状態から 4a OFF と 4a ON で Trade を 1 ターン実行し、板寄せ順と既存約定を比較
    w_off = copy.deepcopy(world_base)
    w_on = copy.deepcopy(world_base)

    def _run_with_spy(g: Game, w) -> tuple[list[int], dict[int, int]]:
        order: list[int] = []
        gov_bought: dict[int, int] = {}
        orig = fxrates.clear

        def spy(world_arg, isl_arg, currency, book, w_arg):
            if isl_arg.id == home.id:
                order.append(currency)
                before_g = fxmoney.holding(isl_arg, ledger.GOV, currency)
                res = orig(world_arg, isl_arg, currency, book, w_arg)
                gov_bought[currency] = fxmoney.holding(isl_arg, ledger.GOV, currency) - before_g
                return res
            return orig(world_arg, isl_arg, currency, book, w_arg)

        fxrates.clear = spy  # type: ignore[assignment]
        try:
            w.turn += 1
            Trade().resolve({}, _stage_ctx(g, w))
        finally:
            fxrates.clear = orig  # type: ignore[assignment]
        return order, gov_bought

    order_off, bought_off = _run_with_spy(game, w_off)
    order_on, bought_on = _run_with_spy(on_game, w_on)

    assert cur_pick.id in order_off and cur_other.id in order_off
    assert order_off.index(cur_pick.id) < order_off.index(cur_other.id)
    assert order_on == order_off

    h_off = w_off.islands[home.id]
    h_on = w_on.islands[home.id]
    # 政府が 2 通貨のうち先に板寄せされる cur_pick を優先購入した結果が 4a 切/入で完全一致する
    assert bought_off[cur_pick.id] > bought_off[cur_other.id]
    assert bought_off[cur_pick.id] >= 4_500
    assert bought_on == bought_off
    assert fxmoney.holding(h_on, ledger.GOV, cur_pick.id) == fxmoney.holding(
        h_off, ledger.GOV, cur_pick.id
    )
    assert fxmoney.holding(h_on, ledger.GOV, cur_other.id) == fxmoney.holding(
        h_off, ledger.GOV, cur_other.id
    )
    assert ledger.money(h_on, ledger.GOV) == ledger.money(h_off, ledger.GOV)
    assert fxrates.rates(h_on) == fxrates.rates(h_off)
    assert check(w_off) == []
    assert check(w_on) == []

    # 追加確認: 家計が選択通貨のみ新規購入し非選択通貨を持たない月も、板寄せ順は昇順のまま変わらない
    w_buy = copy.deepcopy(world_base)
    h_buy = w_buy.islands[home.id]
    ledger.pay(h_buy, ledger.CB, household(OWNERS), 50_000_000, "grant")
    order_buy, _ = _run_with_spy(on_game, w_buy)
    assert order_buy.index(cur_pick.id) < order_buy.index(cur_other.id)
    assert fxmoney.holding(h_buy, household(OWNERS), cur_pick.id) > 0
    assert check(w_buy) == []


def test_mid_run_toggle_off_and_save_reload_exact_match(
    game: Game, on_game: Game, base_world
) -> None:
    """ON→OFF 途中切替の安全還流と、途中セーブ＆ロード再開の完全一致を確かめる。"""
    w_cont = copy.deepcopy(base_world)
    home, safe = _market_pair(w_cont, on_game.defs)
    _set_expected(home, w_cont.turn, 0.25)
    _set_expected(safe, w_cont.turn, 0.01)
    home.policy.deposit_rate = 100
    _seed_cb_reserves(w_cont, home, safe, 10_000_000)
    ledger.pay(home, ledger.CB, household(OWNERS), 10_000_000, "grant")

    def drive(g: Game, w, turns: int) -> None:
        for _ in range(turns):
            for isl in w.islands.values():
                planned = plan_turn(isl, g.defs, g.config, w.turn + 1)
                queue_orders(isl, planned)
            g.engine.run_turn(w)

    # 1. ON で 3 ターン回した時点で写し保存し、そのまま続行 vs 復元続行が完全一致
    # (a) 統計・市場を含むスナップショット復元（標準の計画 plan_turn 付き）
    drive(on_game, w_cont, 3)
    snap_json = json.dumps(snapshot_dict(w_cont))
    w_reload, _ = world_from_snapshot_dict(json.loads(snap_json))
    # (b) world_to_dict 単体復元（エンジン単体連続実行）
    w_plain = copy.deepcopy(w_cont)
    raw_json = json.dumps(world_to_dict(w_plain))
    w_plain_reload = world_from_dict(json.loads(raw_json))

    drive(on_game, w_cont, 4)
    drive(on_game, w_reload, 4)
    assert world_digest(w_cont) == world_digest(w_reload)
    assert check(w_cont) == []

    for _ in range(4):
        on_game.engine.run_turn(w_plain)
        on_game.engine.run_turn(w_plain_reload)
    assert world_digest(w_plain) == world_digest(w_plain_reload)
    assert check(w_plain) == []

    # 2. 外貨を持った状態から途中 OFF へ切り替えても、安全に還流し帳簿・世界整合が崩れない
    w_off = world_from_dict(json.loads(raw_json))
    home_off = w_off.islands[home.id]
    safe_off = w_off.islands[safe.id]
    fxmoney.transfer(
        w_off,
        safe_off.id,
        (home_off.id, ledger.CB),
        (home_off.id, household(OWNERS)),
        2_000,
        "fx_exchange",
        fxrates.to_own(home_off, safe_off.id, 2_000),
    )
    before_off = fxmoney.holding(home_off, household(OWNERS), safe_off.id)
    assert before_off > 0
    drive(game, w_off, 3)
    assert fxmoney.holding(home_off, household(OWNERS), safe_off.id) < before_off
    assert check(w_off) == []
