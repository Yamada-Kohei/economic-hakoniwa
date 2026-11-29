"""公式順位の基準の自動決定と係数表（C-2。会議 #1260・#6870・#6878）。

hakoniwa_core/economy/official.py の確かめ: 係数表の作り（直接のレートと共通の通貨越し）、
取引量の片側の数え方、基準の採用・切り替え（差が続いたときだけ）・判定できないターンの
扱い・基準が消えたときの選び直し・人口へのフォールバック、過去のターンの表が残ること。
"""

from __future__ import annotations

from hakoniwa_core.config import default_config_path, load_config
from hakoniwa_core.defs import load_defs
from hakoniwa_core.economy import official
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.units import BASIS


def _world(n: int = 3, **anchor_settings):
    config = load_config(default_config_path())
    config.raw["rankings"].update(anchor_settings)
    defs = load_defs(config)
    return generate_world(1, n, config, defs), config


def _trade(island, rates: dict[int, float]) -> None:
    """貿易を始めたことにして、板のレートを置く（rates: 通貨 → 1 単位が自国通貨でいくらか）。"""
    island.ext.setdefault("trade", {})["since"] = 0
    table = fxrates.rates(island)
    for currency, price in rates.items():
        table[str(currency)] = round(price * BASIS)


def _par(world) -> None:
    """全島を貿易開始にして、全通貨のレートを 1.0（同値）にする。"""
    ids = sorted(world.islands)
    for island in world.islands.values():
        _trade(island, {c: 1.0 for c in ids if c != island.id})


def _turn(world, config, turn: int, volumes: dict[tuple[int, int], float], populations=None):
    """1 ターン分の統計（為替の取引量と人口）を置いて、公式の更新を呼ぶ。"""
    for island in world.islands.values():
        island.stats = {}
    for (board, currency), volume in volumes.items():
        world.islands[board].stats[f"fx.volume.{currency}"] = volume
    for island_id, pop in (populations or {}).items():
        world.islands[island_id].stats["population"] = pop
    official.update(world, config, turn)


def _anchor(world) -> int | None:
    return world.ext["rankings"]["anchor"]["current"]


def _table(world, turn: int) -> dict:
    return world.ext["rankings"]["official"][str(turn)]


def test_factor_table_direct_and_cross():
    """係数表は基準の板の直接のレートを優先し、無い通貨は共通の通貨を通して計算する。"""
    world, _ = _world()
    _trade(world.islands[1], {2: 2.0})
    _trade(world.islands[2], {})
    _trade(world.islands[3], {2: 4.0})
    # 通貨3: 1単位 = 1/4 通貨2 = 0.5 通貨1（通貨2を通して）
    assert official.factor_table(world, 1) == {1: 1.0, 2: 2.0, 3: 0.5}


def test_factor_table_anchor_not_trading():
    """基準の国が貿易を始めていなければ、その国だけの表になる。"""
    world, _ = _world()
    _trade(world.islands[2], {1: 1.0})
    assert official.factor_table(world, 1) == {1: 1.0}


def test_turnover_counts_both_sides_and_shares_sum_to_200():
    """取引量は、取引された通貨と板のある国の通貨の両方に、同じ額を数える（片側シェア）。"""
    world, _ = _world()
    factors = {1: 1.0, 2: 2.0, 3: 0.5}
    world.islands[1].stats = {"fx.volume.2": 100.0}
    world.islands[2].stats = {"fx.volume.9": 50.0}  # 係数のない通貨は数えない
    out = official.turn_turnover(world, factors)
    assert out == {2: 200.0, 1: 200.0}
    assert official.shares(out) == {1: 100.0, 2: 100.0}
    assert official.shares({}) == {}


def test_fallback_to_largest_population_without_trades():
    """取引のない世界では、人口の最大の国の通貨が基準になり、そのターンの表が保存される。"""
    world, config = _world()
    _turn(world, config, 1, {}, populations={1: 100.0, 2: 300.0, 3: 200.0})
    assert _anchor(world) == 2
    assert _table(world, 1) == {"anchor": 2, "rates": {"2": 1.0}, "by_population": True}


def test_adopts_share_leader_once_judgeable():
    """取引が判定できる量になれば、シェア最大の通貨がそのまま基準になる（最初の採用）。"""
    world, config = _world(anchor_min_trade_turns=1)
    _par(world)
    _turn(
        world,
        config,
        1,
        {(1, 2): 900.0, (3, 2): 100.0},
        populations={1: 500.0, 2: 100.0, 3: 100.0},
    )
    # 取引量: 通貨2 = 1000、通貨1 = 900、通貨3 = 100 → 候補は通貨2
    assert _anchor(world) == 2
    assert _table(world, 1)["anchor"] == 2
    assert _table(world, 1)["rates"] == {"1": 1.0, "2": 1.0, "3": 1.0}


def test_switch_needs_margin_and_streak_and_keeps_past_tables():
    """切り替えは、差（5ポイント以上）が続いたときだけ。境目で行き来すると継続は 0 に戻る。
    切り替わっても、過去のターンの表はそのターンの基準のまま残る。"""
    world, config = _world(anchor_min_trade_turns=1, anchor_streak_turns=2, anchor_margin_points=5)
    _par(world)
    # ターン1: 通貨1 が首位 → 基準は 1（取引量 1:700, 2:400, 3:300）
    _turn(world, config, 1, {(2, 1): 300.0, (3, 1): 300.0, (1, 2): 100.0})
    assert _anchor(world) == 1
    # ターン2: 通貨2 が大きく上回る（継続 1。まだ切り替わらない）
    _turn(world, config, 2, {(1, 2): 2000.0, (3, 2): 2000.0})
    state = world.ext["rankings"]["anchor"]
    assert _anchor(world) == 1 and state["streak"] == 1 and state["streak_currency"] == 2
    # ターン3: 通貨1 が首位に戻る → 継続は 0 に戻る
    _turn(world, config, 3, {(2, 1): 4000.0, (3, 1): 4000.0})
    state = world.ext["rankings"]["anchor"]
    assert _anchor(world) == 1 and state["streak"] == 0
    # ターン4・5: 通貨2 の上回りが続く → ターン5 で切り替わる
    _turn(world, config, 4, {(1, 2): 6000.0, (3, 2): 6000.0})
    assert _anchor(world) == 1
    _turn(world, config, 5, {(1, 2): 6000.0, (3, 2): 6000.0})
    assert _anchor(world) == 2
    # 過去の表は残した基準のまま、切り替わったターンの表は新しい基準で 1.0 になる
    assert _table(world, 4)["anchor"] == 1 and _table(world, 4)["rates"]["1"] == 1.0
    assert _table(world, 5)["anchor"] == 2 and _table(world, 5)["rates"]["2"] == 1.0
    # 切り替わったことは、新しい基準の国のログに 1 行残る
    kinds = [entry.kind for entry in world.islands[2].log]
    assert "anchor_changed" in kinds


def test_small_margin_does_not_start_streak():
    """候補が上回っても、差が 5 ポイント未満なら継続は数えない。"""
    world, config = _world(anchor_min_trade_turns=1, anchor_streak_turns=2, anchor_margin_points=5)
    _par(world)
    _turn(world, config, 1, {(2, 1): 500.0, (3, 1): 500.0, (1, 2): 10.0})
    assert _anchor(world) == 1
    # 窓の合計で通貨2 が約 4.5 ポイントだけ上回る量（解は本文の計算どおり）
    _turn(world, config, 2, {(1, 2): 600.0, (3, 2): 600.0})
    window = official.shares(
        {
            c: sum(e["values"].get(str(c), 0.0) for e in world.ext["rankings"]["turnover"])
            for c in (1, 2, 3)
        }
    )
    assert 0 < window[2] - window[1] < 5  # 候補は通貨2 で、差は 5 ポイント未満
    state = world.ext["rankings"]["anchor"]
    assert _anchor(world) == 1 and state["streak"] == 0


def test_unjudgeable_turn_resets_streak():
    """判定できないターン（窓の中の取引のあるターンが足りない）が来たら、継続は 0 に戻る。"""
    world, config = _world(
        anchor_window_turns=3,
        anchor_min_trade_turns=2,
        anchor_streak_turns=5,
        anchor_margin_points=5,
    )
    _par(world)
    world.ext["rankings"] = {"anchor": {"current": 1, "streak_currency": None, "streak": 0}}
    favor2 = {(1, 2): 1000.0, (3, 2): 1000.0}
    _turn(world, config, 1, favor2)  # 窓は取引 1 ターン分だけ → 判定できない
    _turn(world, config, 2, favor2)  # 判定できる → 継続 1
    _turn(world, config, 3, favor2)  # 継続 2
    state = world.ext["rankings"]["anchor"]
    assert state["streak"] == 2 and _anchor(world) == 1
    _turn(world, config, 4, {})  # 窓は取引 2 ターン分（2・3）→ まだ判定できる
    _turn(world, config, 5, {})  # 窓は取引 1 ターン分（3）→ 判定できない → 継続 0
    state = world.ext["rankings"]["anchor"]
    assert state["streak"] == 0 and state["streak_currency"] is None
    assert _anchor(world) == 1


def test_anchor_gone_reselects_immediately_to_population():
    """今の基準の国が消えたら、続くのを待たずに選び直す（判定できなければ人口の最大の国）。"""
    world, config = _world()
    _par(world)
    world.ext["rankings"] = {"anchor": {"current": 2, "streak_currency": 3, "streak": 4}}
    del world.islands[2]
    _turn(world, config, 9, {}, populations={1: 100.0, 3: 900.0})
    assert _anchor(world) == 3
    assert _table(world, 9)["anchor"] == 3
    state = world.ext["rankings"]["anchor"]
    assert state["streak"] == 0 and state["streak_currency"] is None


def test_anchor_gone_reselects_share_leader_without_waiting():
    """基準が消えたターンに判定できる取引があれば、シェア最大の通貨へすぐ切り替わる。"""
    world, config = _world(n=4, anchor_min_trade_turns=1)
    _par(world)
    world.ext["rankings"] = {"anchor": {"current": 2, "streak_currency": None, "streak": 0}}
    del world.islands[2]
    # 通貨3 が首位になる取引（通貨3: 2000、通貨1: 1010、通貨4: 1010）
    _turn(world, config, 9, {(1, 3): 1000.0, (4, 3): 1000.0, (1, 4): 10.0})
    assert _anchor(world) == 3
    assert _table(world, 9)["anchor"] == 3


def test_tie_breaks_to_smaller_currency_number():
    """シェアが同率なら、通貨の番号の小さい方を候補にする（再現のため）。"""
    world, config = _world(anchor_min_trade_turns=1)
    _par(world)
    # 通貨2 と通貨3 が同量で首位になる取引（通貨1 は絡まない）: 2 と 3 に同じ額が積み上がる
    _turn(world, config, 1, {(2, 3): 500.0, (3, 2): 500.0}, populations={1: 900.0})
    window = official.shares(
        {
            c: sum(e["values"].get(str(c), 0.0) for e in world.ext["rankings"]["turnover"])
            for c in (1, 2, 3)
        }
    )
    assert window[2] == window[3] > window[1]
    assert _anchor(world) == 2


def test_old_tables_are_dropped_after_keep_turns():
    """公式の表は直近 OFFICIAL_KEEP ターン分だけ残す（世界の拡張欄に積もり続けない）。"""
    world, config = _world()
    for turn in range(1, official.OFFICIAL_KEEP + 6):
        _turn(world, config, turn, {}, populations={1: 100.0, 2: 300.0, 3: 200.0})
    kept = sorted(int(k) for k in world.ext["rankings"]["official"])
    last = official.OFFICIAL_KEEP + 5
    assert kept == list(range(last - official.OFFICIAL_KEEP + 1, last + 1))


def test_population_fallback_switches_to_share_leader_once_judgeable():
    """人口で仮に決めた基準は、判定できるようになったら続くのを待たずにシェア最大の通貨へ替える。"""
    world, config = _world(anchor_min_trade_turns=2, anchor_streak_turns=10)
    _par(world)
    _turn(world, config, 1, {}, populations={1: 900.0, 2: 100.0, 3: 100.0})
    assert _anchor(world) == 1 and _table(world, 1)["by_population"] is True
    _turn(world, config, 2, {(3, 2): 1000.0})  # 取引のあるターンは 1 つ → まだ判定できない
    assert _anchor(world) == 1
    _turn(world, config, 3, {(3, 2): 1000.0})
    assert _anchor(world) == 2
    assert "by_population" not in _table(world, 3)


def test_seed_from_past_statistics():
    """過去の取引の統計から、いちばん流通している通貨を初めの基準にする。足りなければ None。"""
    factors = {1: 1.0, 2: 2.0, 3: 0.5}
    # 島 1 と島 3 の板で通貨 2 が取引される（板の国の通貨にも同じ額が数えられる）
    rows = [(board, turn, 2, 100.0) for turn in range(1, 8) for board in (1, 3)]
    seeded = official.seed(rows, factors, window=5, min_trade_turns=3)
    assert seeded["anchor"]["current"] == 2 and seeded["anchor"]["source"] == "share"
    assert [e["turn"] for e in seeded["turnover"]] == [3, 4, 5, 6, 7]
    assert seeded["turnover"][-1]["values"]["2"] == 200.0  # 基準の通貨 2 の単位に直した額
    assert official.seed(rows[:4], factors, window=5, min_trade_turns=3) is None
