"""予想インフレ率（W-55 / C13 Step 3a）の算出・記録・日本型ガード・保存再開を確かめる。"""

from __future__ import annotations

import copy
import dataclasses
import json
import math

import pytest

from hakoniwa_core import measure, simulate
from hakoniwa_core.autoplan import plan_turn, queue_orders
from hakoniwa_core.config import GameConfig
from hakoniwa_core.economy import expectations
from hakoniwa_core.economy.debt import annual_gdp
from hakoniwa_core.economy.stats import inflation
from hakoniwa_core.game import Game, load_game
from hakoniwa_core.modules import build_registry
from hakoniwa_core.modules.bonds import CUT, UNDERWRITE, Bonds
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.state.serialize import world_to_dict
from hakoniwa_core.turn import Engine
from hakoniwa_core.turn.context import StageContext
from tests.core.test_rules import make_island, with_economy


@pytest.fixture(scope="module")
def game() -> Game:
    return load_game()


def _switched(game: Game, on: bool) -> Game:
    """予想インフレ率の記録を入か切にしたゲーム（既定の値に頼らない）。"""
    raw = copy.deepcopy(game.config.raw)
    raw["inflation_expectations"]["enabled"] = on
    config = dataclasses.replace(game.config, raw=raw)
    registry = build_registry(game.defs)
    return dataclasses.replace(
        game,
        config=config,
        registry=registry,
        engine=Engine(game.defs, config, registry),
    )


@pytest.fixture(scope="module")
def on_game(game: Game) -> Game:
    return _switched(game, True)


@pytest.fixture(scope="module")
def off_game(game: Game) -> Game:
    return _switched(game, False)


def _drive(game: Game, world, turns: int, extra=None, skip: tuple[str, ...] = ()) -> None:
    for step in range(turns):
        for island in world.islands.values():
            planned = plan_turn(island, game.defs, game.config, world.turn + 1)
            queue_orders(island, [o for o in planned if o[0] not in skip])
            if extra is not None:
                queue_orders(island, extra(island, step))
        game.engine.run_turn(world)


def _setup_island(
    game: Game,
    *,
    independent: bool = False,
    cpi_history: list[float] | None = None,
    gdp: int = 1_000_000,
):
    island = with_economy(game, make_island(game))
    island.policy.cb_independent = independent
    island.economy.cpi_history = list(cpi_history or [100.0] * 13)
    island.economy.gdp_history = [gdp] * 12
    return island


def test_off_leaves_state_stats_and_digest_unchanged(game: Game, off_game: Game) -> None:
    """既定は入（2026-12-27。記録だけ）。切では状態・統計・API 戻り値が変わらない。設定が無いときも
    切と同じ。"""
    assert expectations.enabled(game.config) is True
    assert expectations.enabled(off_game.config) is False
    missing = GameConfig(
        base_dir=game.config.base_dir,
        packs_dirs=game.config.packs_dirs,
        packs=game.config.packs,
        schemas_dir=game.config.schemas_dir,
        stages=game.config.stages,
        formulas=game.config.formulas,
        raw={},
    )
    assert expectations.enabled(missing) is False

    sc = measure.SCENARIOS["small"]
    world = generate_world(1, sc.islands, off_game.config, off_game.defs)
    config = off_game.config
    for _ in range(24):
        measure.queue_scenario_orders(world, sc, off_game.defs, config)
        off_game.engine.run_turn(world)
        for island in world.islands.values():
            assert expectations.KEY not in island.economy.ext
            for stat_key in (
                expectations.STAT_VALUE,
                expectations.STAT_ADAPTIVE,
                expectations.STAT_MONETIZATION,
                expectations.STAT_MONETIZATION_RATIO,
            ):
                assert stat_key not in island.stats
            assert expectations.components(island, config) is None
            assert expectations.expected_inflation(island, config) == inflation(island.economy)


def test_enabled_does_not_alter_economic_outcomes(off_game: Game, on_game: Game) -> None:
    """Step 3a を ON にしても全島の保存状態・統計が OFF と完全一致し、4 統計と恒等式が揃う。"""
    sc = measure.SCENARIOS["small"]
    w_off = generate_world(1, sc.islands, off_game.config, off_game.defs)
    w_on = generate_world(1, sc.islands, on_game.config, on_game.defs)
    for _ in range(24):
        measure.queue_scenario_orders(w_off, sc, off_game.defs, off_game.config)
        off_game.engine.run_turn(w_off)
        measure.queue_scenario_orders(w_on, sc, on_game.defs, on_game.config)
        on_game.engine.run_turn(w_on)

    s_cfg = on_game.config.get("inflation_expectations")
    min_rate = float(s_cfg["min_rate"])
    max_rate = float(s_cfg["max_rate"])

    stat_keys = {
        expectations.STAT_VALUE,
        expectations.STAT_ADAPTIVE,
        expectations.STAT_MONETIZATION,
        expectations.STAT_MONETIZATION_RATIO,
    }

    off_dict = world_to_dict(w_off)
    on_dict_stripped = world_to_dict(w_on)
    for isl_d in on_dict_stripped["islands"]:
        isl_d["economy"]["ext"].pop(expectations.KEY, None)
    assert on_dict_stripped == off_dict

    for iid in w_off.island_ids():
        off_i = w_off.islands[iid]
        on_i = w_on.islands[iid]
        on_stats_stripped = {k: v for k, v in on_i.stats.items() if k not in stat_keys}
        assert on_stats_stripped == off_i.stats

        assert expectations.KEY in on_i.economy.ext
        assert on_i.economy.ext[expectations.KEY]["turn"] == 24
        comp = expectations.components(on_i, on_game.config)
        assert comp is not None
        assert on_i.stats[expectations.STAT_VALUE] == comp["value"]
        assert on_i.stats[expectations.STAT_ADAPTIVE] == comp["adaptive"]
        assert on_i.stats[expectations.STAT_MONETIZATION] == comp["monetization"]
        assert on_i.stats[expectations.STAT_MONETIZATION_RATIO] == comp["monetization_ratio"]
        assert expectations.expected_inflation(on_i, on_game.config) == comp["value"]
        expected_sum = round(
            max(min_rate, min(max_rate, comp["adaptive"] + comp["monetization"])), 6
        )
        assert comp["value"] == expected_sum


def test_adaptive_momentum_anchor_and_deanchoring(game: Game, on_game: Game) -> None:
    """初期履歴不足・短期加速・独立中銀の目標アンカーと高インフレ時の剥落を確かめる。"""
    cfg = on_game.config

    # 1. 12 ターン以下は観測インフレ 0.0
    short = _setup_island(game, independent=False, cpi_history=[100.0 + i * 5 for i in range(12)])
    res_short = expectations.update(short, cfg, turn=1)
    assert res_short is not None
    assert res_short["observed"] == 0.0
    assert res_short["adaptive"] == 0.0

    # 2. 直近 3 ターンの急加速で observed > inflation(economy) となる
    accel_cpi = [100.0] * 10 + [110.0, 121.0, 133.1]
    accel = _setup_island(game, independent=False, cpi_history=accel_cpi)
    res_accel = expectations.update(accel, cfg, turn=1)
    assert res_accel is not None
    assert res_accel["observed"] > inflation(accel.economy)

    # 3. 独立中銀の目標付近・低インフレ（-2%）では目標 0.02 に向けてアンカーされ、
    #    高インフレ（+50%）ではアンカーが剥落して実績へ追随する
    defl = _setup_island(game, independent=True, cpi_history=[100.0] * 12 + [98.0])
    res_defl = expectations.update(defl, cfg, turn=1)
    assert res_defl is not None
    assert res_defl["adaptive"] > res_defl["observed"]

    high_cpi = [100.0 * (1.5 ** (i / 12)) for i in range(13)]
    high_ind = _setup_island(game, independent=True, cpi_history=high_cpi)
    res_high_ind = expectations.update(high_ind, cfg, turn=1)
    assert res_high_ind is not None
    assert abs(res_high_ind["adaptive"] - res_high_ind["observed"]) < 0.02

    # 4. 非独立中銀ではアンカー重み 0 で目標から外れてもそのまま追随する
    non_ind = _setup_island(game, independent=False, cpi_history=[100.0] * 12 + [98.0])
    res_non_ind = expectations.update(non_ind, cfg, turn=1)
    assert res_non_ind is not None
    assert res_non_ind["adaptive"] == res_non_ind["observed"]


def test_japan_style_guards_prevent_monetization_spike(game: Game, on_game: Game) -> None:
    """独立中銀の買いオペ・低インフレ下の BK-29 買い支え・非独立 QE・閾値以下では 0。"""
    cfg = on_game.config
    gdp = 1_000_000
    year_gdp = gdp * 12

    # 独立中銀 + 低インフレ(0%, +2%) + 大量買いオペ + BK-29 買い支え(年 GDP の 20%)
    for end_cpi in (100.0, 102.0):
        isl = _setup_island(game, independent=True, cpi_history=[100.0] * 12 + [end_cpi], gdp=gdp)
        for turn in range(1, 13):
            isl.scratch["bond_stats"] = {
                "underwritten": int(year_gdp * 0.20 / 12),
                "cb_bought": int(year_gdp * 0.50 / 12),
                "cb_sold": 0,
            }
            res = expectations.update(isl, cfg, turn=turn)
            assert res is not None
        assert res["monetization_ratio"] == 0.0
        assert res["monetization"] == 0.0

    # 非独立中銀 + 低インフレ(+1%) + 日銀型 QE (cb_bought = 年 GDP の 30%, underwritten = 0)
    boj = _setup_island(game, independent=False, cpi_history=[100.0] * 12 + [101.0], gdp=gdp)
    for turn in range(1, 13):
        boj.scratch["bond_stats"] = {
            "underwritten": 0,
            "cb_bought": int(year_gdp * 0.30 / 12),
            "cb_sold": 0,
        }
        res_boj = expectations.update(boj, cfg, turn=turn)
        assert res_boj is not None
    assert res_boj["monetization_ratio"] == 0.0
    assert res_boj["monetization"] == 0.0

    # 非独立中銀 + 平時の小規模引き受け (12T 合計 = 年 GDP の 4% <= 5% 閾値)
    small_uw = _setup_island(game, independent=False, cpi_history=[100.0] * 13, gdp=gdp)
    for turn in range(1, 13):
        small_uw.scratch["bond_stats"] = {
            "underwritten": int(year_gdp * 0.04 / 12),
            "cb_bought": 0,
            "cb_sold": 0,
        }
        res_small = expectations.update(small_uw, cfg, turn=turn)
        assert res_small is not None
    assert res_small["monetization_ratio"] <= 0.05
    assert res_small["monetization"] == 0.0


def test_fiscal_monetization_triggers_and_decays(game: Game, on_game: Game) -> None:
    """財政ファイナンスの発火・高インフレ QE 算入・売りオペ相殺・BK-29・減衰を確かめる。"""
    cfg = on_game.config
    gdp = 1_000_000
    year_gdp = gdp * 12

    # 1. 非独立中銀で直接引き受け毎ターン月 GDP の 50% (CPI=0% のままでも 2T 目で閾値超え)
    isl = _setup_island(game, independent=False, cpi_history=[100.0] * 13, gdp=gdp)
    for turn in range(1, 13):
        isl.scratch["bond_stats"] = {"underwritten": gdp // 2, "cb_bought": 0, "cb_sold": 0}
        res = expectations.update(isl, cfg, turn=turn)
        assert res is not None
        if turn >= 2:
            assert res["monetization"] > 0.0
    assert res["monetization_ratio"] == pytest.approx(0.5, abs=1e-6)
    assert res["monetization"] == pytest.approx(0.225, abs=1e-6)

    # 2. 独立中銀へ切り替えて引き受けを止めると 12 ターン後に 0.0 へ減衰する
    isl.policy.cb_independent = True
    for turn in range(13, 25):
        isl.scratch["bond_stats"] = {"underwritten": 0, "cb_bought": 0, "cb_sold": 0}
        res = expectations.update(isl, cfg, turn=turn)
        assert res is not None
    assert res["monetization_ratio"] == 0.0
    assert res["monetization"] == 0.0

    # 3. 非独立中銀 + 高インフレ (+12%) での流通市場純買い入れは over_w = 2/3 で算入
    qe_high = _setup_island(game, independent=False, cpi_history=[100.0] * 12 + [112.0], gdp=gdp)
    for turn in range(1, 13):
        qe_high.scratch["bond_stats"] = {
            "underwritten": 0,
            "cb_bought": int(year_gdp * 0.30 / 12),
            "cb_sold": 0,
        }
        res_qe = expectations.update(qe_high, cfg, turn=turn)
        assert res_qe is not None
    assert res_qe["monetization_ratio"] == pytest.approx(0.20, abs=1e-4)
    assert res_qe["monetization"] == pytest.approx(0.075, abs=1e-4)

    # 4. 売りオペで引き受けを相殺・純和が負でも monetization == 0.0
    qt = _setup_island(game, independent=False, cpi_history=[100.0] * 13, gdp=gdp)
    for turn in range(1, 13):
        qt.scratch["bond_stats"] = {
            "underwritten": int(year_gdp * 0.10 / 12),
            "cb_bought": 0,
            "cb_sold": int(year_gdp * 0.20 / 12),
        }
        res_qt = expectations.update(qt, cfg, turn=turn)
        assert res_qt is not None
    assert res_qt["monetization_ratio"] == 0.0
    assert res_qt["monetization"] == 0.0

    # 5. 独立中銀でも高インフレ (+12%) + 大規模 BK-29 買い支え継続時は反応する
    bk29 = _setup_island(game, independent=True, cpi_history=[100.0] * 12 + [112.0], gdp=gdp)
    for turn in range(1, 13):
        bk29.scratch["bond_stats"] = {
            "underwritten": int(year_gdp * 0.30 / 12),
            "cb_bought": 0,
            "cb_sold": 0,
        }
        res_bk = expectations.update(bk29, cfg, turn=turn)
        assert res_bk is not None
    assert res_bk["monetization_ratio"] == pytest.approx(0.20, abs=1e-4)
    assert res_bk["monetization"] > 0.05


def test_edge_cases_old_save_and_snapshot_resume_digest(game: Game, on_game: Game) -> None:
    """極端値・旧セーブ途中 ON・bond_stats/stats フォールバック・保存再開完全一致を確かめる。"""
    cfg = on_game.config
    s_cfg = cfg.get("inflation_expectations")
    min_rate, max_rate = float(s_cfg["min_rate"]), float(s_cfg["max_rate"])

    # 1. annual_gdp == 0 および CPI 3 ターンで 1000 倍でも有限値かつクランプ内
    extreme = _setup_island(
        game,
        independent=False,
        cpi_history=[100.0] * 10 + [1000.0, 10000.0, 100000.0],
        gdp=0,
    )
    extreme.economy.gdp_history = []
    extreme.scratch["bond_stats"] = {"underwritten": 1_000_000}
    res_ext = expectations.update(extreme, cfg, turn=1)
    assert res_ext is not None
    for val in res_ext.values():
        assert math.isfinite(val)
    assert min_rate <= res_ext["value"] <= max_rate
    assert res_ext["monetization_ratio"] == 0.0

    # 2. 旧セーブ途中 ON（+40% インフレ履歴あり・ext 未記録）で初回 adaptive が 0 に落ちない
    legacy = _setup_island(
        game,
        independent=False,
        cpi_history=[100.0 * (1.4 ** (i / 12)) for i in range(13)],
        gdp=1_000_000,
    )
    assert expectations.KEY not in legacy.economy.ext
    res_leg = expectations.update(legacy, cfg, turn=1)
    assert res_leg is not None
    assert res_leg["adaptive"] == pytest.approx(0.40, abs=0.02)

    # 3. bond_stats 不在時は island.stats へフォールバックし、bond_stats があればそちらを優先する
    fb = _setup_island(game, independent=False, cpi_history=[100.0] * 13, gdp=1_000_000)
    fb.stats["bonds.underwritten"] = 1_200_000  # 年 GDP の 10%
    res_fb1 = expectations.update(fb, cfg, turn=1)
    assert res_fb1 is not None
    assert res_fb1["monetization_ratio"] == pytest.approx(0.10, abs=1e-6)
    fb.scratch["bond_stats"] = {"underwritten": 2_400_000}
    res_fb2 = expectations.update(fb, cfg, turn=2)
    assert res_fb2 is not None
    assert res_fb2["monetization_ratio"] == pytest.approx(0.30, abs=1e-6)

    # 4. ON のまま 24T 通し実行と 12T JSON 保存・再開 12T の digest・予想値・内訳・履歴が完全一致
    sc = measure.SCENARIOS["small"]
    w_full = generate_world(1, sc.islands, on_game.config, on_game.defs)
    for _ in range(24):
        measure.queue_scenario_orders(w_full, sc, on_game.defs, on_game.config)
        on_game.engine.run_turn(w_full)

    w_split = generate_world(1, sc.islands, on_game.config, on_game.defs)
    for _ in range(12):
        measure.queue_scenario_orders(w_split, sc, on_game.defs, on_game.config)
        on_game.engine.run_turn(w_split)
    payload = json.dumps(simulate.snapshot_dict(w_split), ensure_ascii=False)
    w_resumed, _ = simulate.world_from_snapshot_dict(json.loads(payload))
    for _ in range(12):
        measure.queue_scenario_orders(w_resumed, sc, on_game.defs, on_game.config)
        on_game.engine.run_turn(w_resumed)

    assert simulate.world_digest(w_full) == simulate.world_digest(w_resumed)
    for iid in w_full.island_ids():
        full_i = w_full.islands[iid]
        res_i = w_resumed.islands[iid]
        assert full_i.economy.ext[expectations.KEY] == res_i.economy.ext[expectations.KEY]
        assert expectations.components(full_i, on_game.config) == expectations.components(
            res_i, on_game.config
        )
        for stat_key in (
            expectations.STAT_VALUE,
            expectations.STAT_ADAPTIVE,
            expectations.STAT_MONETIZATION,
            expectations.STAT_MONETIZATION_RATIO,
        ):
            assert full_i.stats[stat_key] == res_i.stats[stat_key]


def test_on_off_on_toggle_clears_stale_window_and_reinitializes_adaptive(
    game: Game, on_game: Game, off_game: Game
) -> None:
    """#8912: config 必須化、OFF 中の実績返却、ON→OFF→ON 時の窓剪定と適応再初期化。"""
    gdp = 1_000_000
    isl = _setup_island(
        game,
        independent=False,
        cpi_history=[100.0 * (1.3 ** (i / 12)) for i in range(13)],
        gdp=gdp,
    )

    # config 省略は禁止（TypeError）
    with pytest.raises(TypeError):
        expectations.expected_inflation(isl)  # type: ignore[call-arg]

    # T1..12: ON で高インフレ(+30%) + 毎ターン月 GDP の 20% 引き受け
    for turn in range(1, 13):
        isl.scratch["bond_stats"] = {"underwritten": gdp // 5, "cb_bought": 0, "cb_sold": 0}
        res = expectations.update(isl, on_game.config, turn=turn)
        assert res is not None
    assert res["adaptive"] == pytest.approx(0.30, abs=0.02)
    assert res["monetization"] > 0.05
    assert expectations.expected_inflation(isl, on_game.config) == res["value"]

    # T13..25 (13 ターン OFF): 物価は安定 (0%) へ移る。OFF 中は保存済み予想値を返さず実績へ戻る
    isl.economy.cpi_history = [130.0] * 13
    isl.scratch["bond_stats"] = {"underwritten": 0, "cb_bought": 0, "cb_sold": 0}
    for turn in range(13, 26):
        assert expectations.update(isl, off_game.config, turn=turn) is None
        assert expectations.components(isl, off_game.config) is None
        assert expectations.expected_inflation(isl, off_game.config) == pytest.approx(0.0, abs=1e-9)

    # T26: 再開時は 12T 暦窓外の引き受けが落ち、adaptive も停止前 0.30 を引き継がず 0.0 へ初期化
    res_resume = expectations.update(isl, on_game.config, turn=26)
    assert res_resume is not None
    assert res_resume["monetization_ratio"] == 0.0
    assert res_resume["monetization"] == 0.0
    assert res_resume["adaptive"] == 0.0
    assert res_resume["value"] == 0.0
    assert isl.economy.ext[expectations.KEY]["mon_history"] == [[26, 0]]

    # 短い空白（5T OFF）では窓内ターンだけ残り窓外が落ち、adaptive も再開時観測から再初期化する
    short_gap = _setup_island(
        game,
        independent=False,
        cpi_history=[100.0 * (1.3 ** (i / 12)) for i in range(13)],
        gdp=gdp,
    )
    for turn in range(1, 13):
        short_gap.scratch["bond_stats"] = {"underwritten": gdp // 5, "cb_bought": 0, "cb_sold": 0}
        expectations.update(short_gap, on_game.config, turn=turn)
    short_gap.economy.cpi_history = [130.0] * 13
    short_gap.scratch["bond_stats"] = {"underwritten": 0, "cb_bought": 0, "cb_sold": 0}
    # T13..17 OFF → T18 ON: 窓 [7, 18] なので T7..12 の 6 ターン分 (= 1.2M / 12M = 0.10) のみ残る
    res_short_gap = expectations.update(short_gap, on_game.config, turn=18)
    assert res_short_gap is not None
    assert res_short_gap["monetization_ratio"] == pytest.approx(0.10, abs=1e-6)
    assert res_short_gap["adaptive"] == 0.0
    assert [t for t, _ in short_gap.economy.ext[expectations.KEY]["mon_history"]] == [
        7,
        8,
        9,
        10,
        11,
        12,
        18,
    ]


def test_non_independent_bk29_backstop_and_independent_net_sales(game: Game, on_game: Game) -> None:
    """#8912 BK-29 分離（実 Bonds 経路含む）と #8914 独立中銀の純売り控除を確かめる。"""
    cfg = on_game.config

    # 1. 非独立中銀 + 低インフレ(+1%) で、Bonds._make_up と借り換え買い支え(bond_unsold=cut) は
    #    backstop として分離記録され、monetization == 0.0 を保つ（直接引受とは区別）
    world = generate_world(1, 3, cfg, on_game.defs)
    market_isl = next(i for i in world.islands.values() if i.regime["economy"] == "market")
    market_isl.policy.cb_independent = False
    market_isl.policy.bond_unsold = CUT
    market_isl.economy.cpi_history = [100.0] * 12 + [101.0]
    market_isl.economy.gdp_history = [1_000_000] * 12
    market_isl.economy.finance["default_turn"] = (
        1  # 入札を閉じ、借り換えの売れ残り＝BK-29 を発火させる
    )

    bonds_stage = Bonds()
    bonds_stage.world = world
    bonds_stage.bids = {}
    ctx = StageContext(
        defs=on_game.defs,
        config=cfg,
        registry=on_game.registry,
        formulas=on_game.engine.formulas,
        turn=1,
        seed=world.seed,
        stage="bonds",
        before=None,
    )
    bonds_stage._make_up(market_isl, ctx, 2_000_000)
    bonds_stage.issue(market_isl, ctx, 3_000_000, "bond_1y", "bonds_refinanced")
    assert market_isl.scratch["bond_stats"]["underwritten"] == 5_000_000
    assert market_isl.scratch["bond_stats"]["backstop"] == 5_000_000
    res_bk_nonind = expectations.update(market_isl, cfg, turn=1)
    assert res_bk_nonind is not None
    assert res_bk_nonind["monetization_ratio"] == 0.0
    assert res_bk_nonind["monetization"] == 0.0

    # 比較: 同じ非独立 + 低インフレ(+1%) でも policy=underwrite の直接引受なら算入される
    market_isl.scratch.pop("bond_stats", None)
    market_isl.policy.bond_unsold = UNDERWRITE
    bonds_stage.issue(market_isl, ctx, 3_000_000, "bond_1y", "bonds_issued")
    assert market_isl.scratch["bond_stats"]["underwritten"] == 3_000_000
    assert market_isl.scratch["bond_stats"].get("backstop", 0) == 0
    res_uw_nonind = expectations.update(market_isl, cfg, turn=2)
    assert res_uw_nonind is not None
    assert res_uw_nonind["monetization_ratio"] == pytest.approx(0.25, abs=1e-6)
    assert res_uw_nonind["monetization"] > 0.0

    # 2. #8914・#8924 回帰: 独立中銀・年 GDP=1,000・高インフレ(+12%, over_w=2/3) で
    #    T20 に有効フロー +100 (+2.5pt) → T21 に純売り 60 を古い正フローへ充当 (比 0.04, 成分 0)
    #    → T32 に T20 分が控除ごと 12T 窓から落ち、新規 +100 が相殺されず比 0.10・成分 +2.5pt
    ind = _setup_island(game, independent=True, cpi_history=[100.0] * 12 + [112.0], gdp=83)
    ind.economy.gdp_history = [83] * 8 + [84] * 4  # 合計 1,000
    assert annual_gdp(ind.economy) == 1_000
    ind.scratch["bond_stats"] = {"underwritten": 150, "cb_bought": 0, "cb_sold": 0}
    res_t20 = expectations.update(ind, cfg, turn=20)
    assert res_t20 is not None
    assert res_t20["monetization_ratio"] == pytest.approx(0.10, abs=1e-6)
    assert res_t20["monetization"] == pytest.approx(0.025, abs=1e-6)

    ind.scratch["bond_stats"] = {"underwritten": 0, "cb_bought": 0, "cb_sold": 60}
    res_t21 = expectations.update(ind, cfg, turn=21)
    assert res_t21 is not None
    assert res_t21["monetization_ratio"] == pytest.approx(0.04, abs=1e-6)
    assert res_t21["monetization"] == 0.0
    assert ind.economy.ext[expectations.KEY]["mon_history"] == [[20, 40], [21, 0]]

    for turn in range(22, 32):
        ind.scratch["bond_stats"] = {"underwritten": 0, "cb_bought": 0, "cb_sold": 0}
        res_mid = expectations.update(ind, cfg, turn=turn)
        assert res_mid is not None
        assert res_mid["monetization_ratio"] == pytest.approx(0.04, abs=1e-6)
        assert res_mid["monetization"] == 0.0

    ind.scratch["bond_stats"] = {"underwritten": 150, "cb_bought": 0, "cb_sold": 0}
    res_t32 = expectations.update(ind, cfg, turn=32)
    assert res_t32 is not None
    assert res_t32["monetization_ratio"] == pytest.approx(0.10, abs=1e-6)
    assert res_t32["monetization"] == pytest.approx(0.025, abs=1e-6)
    assert ind.economy.ext[expectations.KEY]["mon_history"][0] == [21, 0]
    assert ind.economy.ext[expectations.KEY]["mon_history"][-1] == [32, 100]

    # 2b. 複数ターンにまたがる FIFO 充当（T1:+60, T2:+60, T3:純売り80 → T1:0, T2:40）
    fifo = _setup_island(game, independent=True, cpi_history=[100.0] * 12 + [112.0], gdp=83)
    fifo.economy.gdp_history = [83] * 8 + [84] * 4
    for t in (1, 2):
        fifo.scratch["bond_stats"] = {"underwritten": 90, "cb_bought": 0, "cb_sold": 0}
        expectations.update(fifo, cfg, turn=t)
    fifo.scratch["bond_stats"] = {"underwritten": 0, "cb_bought": 0, "cb_sold": 80}
    res_fifo3 = expectations.update(fifo, cfg, turn=3)
    assert res_fifo3 is not None
    assert res_fifo3["monetization_ratio"] == pytest.approx(0.04, abs=1e-6)
    assert fifo.economy.ext[expectations.KEY]["mon_history"] == [[1, 0], [2, 40], [3, 0]]
    fifo.scratch["bond_stats"] = {"underwritten": 0, "cb_bought": 0, "cb_sold": 0}
    res_fifo13 = expectations.update(fifo, cfg, turn=13)
    assert res_fifo13 is not None
    assert res_fifo13["monetization_ratio"] == pytest.approx(0.04, abs=1e-6)
    res_fifo14 = expectations.update(fifo, cfg, turn=14)
    assert res_fifo14 is not None
    assert res_fifo14["monetization_ratio"] == 0.0

    # 3. 独立中銀で通常買いオペ(除外→0)の売り戻し(cb_sold=100)だけを行っても、
    #    窓内正残高が 0 のため負の貯金を作らず、後続の有効買い支えを隠さない
    omo_sell = _setup_island(game, independent=True, cpi_history=[100.0] * 12 + [112.0], gdp=83)
    omo_sell.economy.gdp_history = [83] * 8 + [84] * 4
    omo_sell.scratch["bond_stats"] = {"underwritten": 0, "cb_bought": 100, "cb_sold": 0}
    expectations.update(omo_sell, cfg, turn=1)
    omo_sell.scratch["bond_stats"] = {"underwritten": 0, "cb_bought": 0, "cb_sold": 100}
    res_sell = expectations.update(omo_sell, cfg, turn=2)
    assert res_sell is not None
    assert omo_sell.economy.ext[expectations.KEY]["mon_history"] == [[1, 0], [2, 0]]
    omo_sell.scratch["bond_stats"] = {"underwritten": 150, "cb_bought": 0, "cb_sold": 0}
    res_after = expectations.update(omo_sell, cfg, turn=3)
    assert res_after is not None
    assert res_after["monetization"] == pytest.approx(0.025, abs=1e-6)


def test_simulation_japan_vs_fiscal_monetization_divergence(on_game: Game) -> None:
    """実エンジン小規模シミュレーションで日本型・通常・計画・財政ファイナンス型の乖離を確かめる。"""
    base = generate_world(1, 3, on_game.config, on_game.defs)
    _drive(on_game, base, 24)

    def run_single(economy_type: str, extra_fn, skip: tuple[str, ...] = ()):
        w = copy.deepcopy(base)
        w.islands = {
            iid: isl for iid, isl in w.islands.items() if isl.regime["economy"] == economy_type
        }
        _drive(on_game, w, 36, extra=extra_fn, skip=skip)
        isl = next(iter(w.islands.values()))
        comp = expectations.components(isl, on_game.config)
        assert comp is not None
        assert annual_gdp(isl.economy) > 0
        return isl, comp

    _, c_normal = run_single("market", lambda _isl, _k: [])
    _, c_japan = run_single(
        "market",
        lambda _isl, k: (
            [("set_central_bank_independence", {"independent": True})] if k == 0 else []
        ),
    )
    _, c_planned = run_single("planned", lambda _isl, _k: [])
    _, c_monetize = run_single(
        "market",
        lambda isl, k: (
            (
                [
                    ("set_taxes", {"income_tax": 0, "consumption_tax": 0}),
                    ("set_labor_policy", {"unemployment_benefit": 100}),
                ]
                if k == 0
                else []
            )
            + [
                (
                    "set_bond_policy",
                    {"underwrite": int(isl.stats.get("gdp", 0)), "underwrite_term": "bond_1y"},
                )
            ]
        ),
        skip=("set_taxes", "set_labor_policy", "set_budget"),
    )

    assert c_japan["monetization"] == 0.0
    assert c_normal["monetization"] == 0.0
    assert c_planned["monetization"] == 0.0
    assert c_monetize["monetization"] > 0.25
    assert c_monetize["value"] > 0.30
    assert c_monetize["value"] > c_japan["value"] + 0.25
