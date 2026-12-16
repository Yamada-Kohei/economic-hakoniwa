"""家計と民営企業の外貨預金（W-55 / C13 Step 4a）の仕訳・評価額・逃避/還流・整合を確かめる。"""

from __future__ import annotations

import copy
import dataclasses
import json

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
    household,
    shares,
)
from hakoniwa_core.economy import companies as co
from hakoniwa_core.economy import households as hh
from hakoniwa_core.game import Game, load_game
from hakoniwa_core.modules import build_registry
from hakoniwa_core.modules.companies import dissolve as dissolve_firms
from hakoniwa_core.modules.firms import open_bank
from hakoniwa_core.modules.trade import Trade, check
from hakoniwa_core.simulate import snapshot_dict, world_digest, world_from_snapshot_dict
from hakoniwa_core.state import OWNER_PRIVATE
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.state.serialize import world_from_dict, world_to_dict
from hakoniwa_core.trade import deposits as fxdeposits
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.trade import money as fxmoney
from hakoniwa_core.trade import policy
from hakoniwa_core.turn import Engine
from hakoniwa_core.turn.context import StageContext
from hakoniwa_core.units import BASIS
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

    world2.turn += 1
    for isl in world2.islands.values():
        isl.journal.clear()
        isl.scratch.pop("bop", None)
    opening_home2 = dict(home2.accounts)
    Trade().resolve({}, _stage_ctx(on_game, world2))

    # other2 は半分約定し、safe2 は残り不足分だけを売却（元の 60% 全額は売らない）
    sold_other2 = short2 - fxmoney.holding(home2, owners_ent, other2.id)
    sold_safe2 = buf2 - fxmoney.holding(home2, owners_ent, safe2.id)
    assert sold_other2 == half_fill
    assert 0 < sold_safe2 <= (short2 - half_fill) * 105 // 100
    assert ledger.money(home2, owners_ent) <= buf2 * 103 // 100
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
    """複数通貨清算で最初の通貨の受取 0 債権者が次通貨へ繰り越され税・株主に飛ばされない。"""
    # --- ケース 1: 未払い賃金 2 人各 1、通貨 1（1 単位=2）残高 1、通貨 2（1:1）残高 10 ---
    world = copy.deepcopy(base_world)
    home, safe = _market_pair(world, on_game.defs)
    other = next(
        isl
        for isl in world.islands.values()
        if isl.id not in (home.id, safe.id) and isl.has_economy
    )
    cur1, cur2 = sorted([safe, other], key=lambda isl: isl.id)
    owners_ent = household(OWNERS)
    eng_ent = household(ENGINEERS)
    gen_ent = household(GENERAL)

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
    gen_c2_b = fxmoney.holding(home, gen_ent, cur2.id)
    eng_c2_b = fxmoney.holding(home, eng_ent, cur2.id)
    gov_c2_b = fxmoney.holding(home, ledger.GOV, cur2.id)
    own_c2_b = fxmoney.holding(home, owners_ent, cur2.id)

    dissolve_firms(home, _stage_ctx(on_game, world))
    assert str(firm_num) not in home.economy.firms
    fxdeposits.cleanup_orphans(world, home, on_game.config)

    d_gen_c1 = fxmoney.holding(home, gen_ent, cur1.id) - gen_c1_b
    d_eng_c1 = fxmoney.holding(home, eng_ent, cur1.id) - eng_c1_b
    d_gen_c2 = fxmoney.holding(home, gen_ent, cur2.id) - gen_c2_b
    d_eng_c2 = fxmoney.holding(home, eng_ent, cur2.id) - eng_c2_b
    # 通貨 1（1 単位）は片方だけ受け取り、もう片方は通貨 2 から 1 単位を必ず受け取る
    assert sorted([d_gen_c1, d_eng_c1]) == [0, 1]
    assert (d_gen_c1 == 0 and d_gen_c2 == 1 and d_eng_c2 == 0) or (
        d_eng_c1 == 0 and d_eng_c2 == 1 and d_gen_c2 == 0
    )
    # 税 5・残余 4 が正しく配分される（未弁済賃金を飛ばして株主へ 5 にならない）
    assert fxmoney.holding(home, ledger.GOV, cur2.id) == gov_c2_b + 5
    assert fxmoney.holding(home, owners_ent, cur2.id) == own_c2_b + 4
    assert fxmoney.holding(home, firm_ent, cur1.id) == 0
    assert fxmoney.holding(home, firm_ent, cur2.id) == 0
    assert check(world) == []

    # --- ケース 2: 担保割れ不足 2 銀行に各 1、同じ 2 通貨構成で未回収銀行が次通貨へ繰り越される ---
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
    ba_c2_b = fxmoney.holding(home2, bank_a, cur2_2.id)
    bb_c2_b = fxmoney.holding(home2, bank_b, cur2_2.id)
    ba_book_c2 = fxmoney.book_value(home2, bank_a, cur2_2.id)
    bb_book_c2 = fxmoney.book_value(home2, bank_b, cur2_2.id)
    own2_c2_b = fxmoney.holding(home2, owners_ent, cur2_2.id)

    dissolve_firms(home2, _stage_ctx(on_game, world2))
    assert str(firm2) not in home2.economy.firms
    fxdeposits.cleanup_orphans(world2, home2, on_game.config)

    d_ba_c1 = fxmoney.holding(home2, bank_a, cur1_2.id) - ba_c1_b
    d_bb_c1 = fxmoney.holding(home2, bank_b, cur1_2.id) - bb_c1_b
    d_ba_c2 = fxmoney.holding(home2, bank_a, cur2_2.id) - ba_c2_b
    d_bb_c2 = fxmoney.holding(home2, bank_b, cur2_2.id) - bb_c2_b
    assert sorted([d_ba_c1, d_bb_c1]) == [0, 1]
    assert (d_ba_c1 == 0 and d_ba_c2 == 1 and d_bb_c2 == 0) or (
        d_bb_c1 == 0 and d_bb_c2 == 1 and d_ba_c2 == 0
    )
    assert fxmoney.book_value(home2, bank_a, cur2_2.id) == ba_book_c2  # 回収外貨は簿価 0
    assert fxmoney.book_value(home2, bank_b, cur2_2.id) == bb_book_c2
    assert fxmoney.holding(home2, owners_ent, cur2_2.id) == own2_c2_b + 9
    assert check(world2) == []

    # --- ケース 3: 上限キャップ再配分（3 人 {100, 1, 1}・レート 100 倍通貨残高 2 + 次通貨 10） ---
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
    fxrates.rates(home3)[str(cur1_3.id)] = 100 * BASIS  # 1 単位 = 自国通貨 100
    fxrates.rates(cur1_3)[str(home3.id)] = fxrates.inverse(100 * BASIS)
    fxrates.rates(home3)[str(cur2_3.id)] = BASIS
    fxrates.rates(cur2_3)[str(home3.id)] = BASIS

    firm3 = co.new_firm(home3, OWNER_PRIVATE, world3.turn)
    firm3_ent = co.entity(firm3)
    rec3 = home3.economy.firms[str(firm3)]
    rec3[shares.SHARES] = {owners_ent: 100}
    rec3[shares.ISSUED] = 100
    rec3["fx_winddown"] = fxdeposits.MAX_WINDDOWN_TURNS
    arrears.add_wages(home3, firm3_ent, gen_ent, 100)
    arrears.add_wages(home3, firm3_ent, eng_ent, 1)
    arrears.add_wages(home3, firm3_ent, owners_ent, 1)
    arrears.add_tax(home3, firm3_ent, 5)
    fxmoney.transfer(
        world3, cur1_3.id, (cur1_3.id, ledger.CB), (home3.id, firm3_ent), 2, "fx_exchange", 200
    )
    fxmoney.transfer(
        world3, cur2_3.id, (cur2_3.id, ledger.CB), (home3.id, firm3_ent), 10, "fx_exchange", 10
    )

    gen3_c1_b = fxmoney.holding(home3, gen_ent, cur1_3.id)
    eng3_c1_b = fxmoney.holding(home3, eng_ent, cur1_3.id)
    own3_c1_b = fxmoney.holding(home3, owners_ent, cur1_3.id)
    gen3_c2_b = fxmoney.holding(home3, gen_ent, cur2_3.id)
    eng3_c2_b = fxmoney.holding(home3, eng_ent, cur2_3.id)
    own3_c2_b = fxmoney.holding(home3, owners_ent, cur2_3.id)
    gov3_c2_b = fxmoney.holding(home3, ledger.GOV, cur2_3.id)

    dissolve_firms(home3, _stage_ctx(on_game, world3))
    fxdeposits.cleanup_orphans(world3, home3, on_game.config)

    # cur1（2 単位）は gen に上限 1 単位、残り 1 単位が eng か owners の片方へ再配分される
    d3_gen_c1 = fxmoney.holding(home3, gen_ent, cur1_3.id) - gen3_c1_b
    d3_eng_c1 = fxmoney.holding(home3, eng_ent, cur1_3.id) - eng3_c1_b
    d3_own_c1 = fxmoney.holding(home3, owners_ent, cur1_3.id) - own3_c1_b
    assert d3_gen_c1 == 1
    assert sorted([d3_eng_c1, d3_own_c1]) == [0, 1]
    # 未達 1 人が cur2 から賃金 1 を先に受け取り、税 5、残余 4 が株主（owners）へ渡る
    d3_gen_c2 = fxmoney.holding(home3, gen_ent, cur2_3.id) - gen3_c2_b
    d3_eng_c2 = fxmoney.holding(home3, eng_ent, cur2_3.id) - eng3_c2_b
    d3_own_c2 = fxmoney.holding(home3, owners_ent, cur2_3.id) - own3_c2_b
    assert d3_gen_c2 == 0
    assert (d3_eng_c1 == 0 and d3_eng_c2 == 1 and d3_own_c2 == 4) or (
        d3_own_c1 == 0 and d3_eng_c2 == 0 and d3_own_c2 == 5
    )
    assert fxmoney.holding(home3, ledger.GOV, cur2_3.id) == gov3_c2_b + 5
    assert check(world3) == []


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
