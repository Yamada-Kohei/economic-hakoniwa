"""予想インフレ率（W-55 / C13 Step 3a）の算出と記録。

物価上昇率の実績（直近12ターンの年率と短期勢いの合成、独立中央銀行時は目標インフレ率への
アンカー付き適応更新）に、中央銀行のマネタイゼーション（国債の直接引き受け・買い支え等による
12ターン累積の有効マネー供給対年GDP比）を加えて予想インフレ率（年率）を算出し、永続状態
``economy.ext["inflation_expectations"]`` と統計 ``inflation.expected*`` に記録する。

日本型ガード（低インフレ・高債務の独立中央銀行が跳ねない条件）:
- 既定の切り替え ``inflation_expectations.enabled`` が偽のときは算出・記録を行わず、既存の
  状態と統計を変更しない。
- 国債ストックではなく直近12ターンの新規有効マネタイゼーション・フローを年 GDP で割って見る。
- 独立中央銀行の通常の買いオペは除外し、借り換え買い支え（BK-29）および非独立中央銀行の
  流通市場買いオペは、実績インフレ率が目標以下のあいだ係数 0 とする。
- 有効マネタイゼーション対年 GDP 比が ``monetization_threshold`` 以下のあいだは 0 とする。

Step 3a の段階では算出と記録のみを行い、経済挙動や UI には影響しない。
"""

from __future__ import annotations

import math

from hakoniwa_core.config import GameConfig
from hakoniwa_core.dates import TURNS_PER_YEAR as YEAR
from hakoniwa_core.economy.debt import annual_gdp
from hakoniwa_core.economy.stats import inflation
from hakoniwa_core.state import IslandState

KEY = "inflation_expectations"  # economy.ext: 予想インフレ率と内訳・12T有効マネタイゼーション履歴
STAT_VALUE = "inflation.expected"
STAT_ADAPTIVE = "inflation.expected.adaptive"
STAT_MONETIZATION = "inflation.expected.monetization"
STAT_MONETIZATION_RATIO = "inflation.expected.monetization_ratio"


def enabled(config: GameConfig) -> bool:
    """予想インフレ率の算出・記録が有効か（game.yaml の inflation_expectations.enabled）。"""
    try:
        return bool(config.get("inflation_expectations.enabled"))
    except KeyError:
        return False


def _finite_number(value: object) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
        return float(value)
    return None


def _clip(value: float, low: float, high: float) -> float:
    if math.isnan(value):
        return max(low, min(high, 0.0))
    if not math.isfinite(value):
        return high if value > 0 else low
    return max(low, min(high, value))


def _read_flow(island: IslandState, scratch_key: str, stat_key: str) -> int:
    bond_stats = island.scratch.get("bond_stats", {})
    raw = bond_stats[scratch_key] if scratch_key in bond_stats else island.stats.get(stat_key, 0)
    return max(0, int(raw))


def components(island: IslandState) -> dict[str, float] | None:
    """記録済みの予想インフレ率と内訳を返す（未記録なら None）。"""
    state = island.economy.ext.get(KEY)
    if not isinstance(state, dict) or "value" not in state:
        return None
    val = _finite_number(state.get("value"))
    if val is None:
        return None
    return {
        "value": val,
        "adaptive": float(_finite_number(state.get("adaptive")) or 0.0),
        "monetization": float(_finite_number(state.get("monetization")) or 0.0),
        "observed": float(_finite_number(state.get("observed")) or 0.0),
        "monetization_ratio": float(_finite_number(state.get("monetization_ratio")) or 0.0),
    }


def expected_inflation(island: IslandState, config: GameConfig | None = None) -> float:
    """島が参照する予想インフレ率（年率）。既定切または未記録時は実績インフレ率を返す。"""
    if config is not None and not enabled(config):
        return inflation(island.economy)
    state = island.economy.ext.get(KEY)
    if isinstance(state, dict):
        val = _finite_number(state.get("value"))
        if val is not None:
            return val
    return inflation(island.economy)


def update(island: IslandState, config: GameConfig) -> dict[str, float] | None:
    """予想インフレ率を更新して economy.ext と stats に記録する。切なら何もしない。"""
    if not enabled(config):
        return None

    settings = config.get("inflation_expectations")
    pi_star = float(config.get("central_bank.inflation_target"))
    min_rate = float(settings["min_rate"])
    max_rate = float(settings["max_rate"])

    # 1. 観測インフレ勢い（12ターンの年率上昇率と短期勢いの加重平均）
    history = island.economy.cpi_history
    pi_yoy = _clip(inflation(island.economy), min_rate, max_rate)
    if len(history) <= YEAR:
        observed = 0.0
    else:
        short_turns = max(1, int(settings["short_turns"]))
        if len(history) > short_turns and history[-1 - short_turns] > 0 and history[-1] > 0:
            ratio = history[-1] / history[-1 - short_turns]
            if not math.isfinite(ratio):
                pi_short = max_rate
            else:
                max_ratio = (1.0 + max_rate) ** (short_turns / YEAR)
                min_ratio = max(1e-12, 1.0 + min_rate) ** (short_turns / YEAR)
                if ratio >= max_ratio:
                    pi_short = max_rate
                elif ratio <= min_ratio:
                    pi_short = min_rate
                else:
                    pi_short = _clip(ratio ** (YEAR / short_turns) - 1.0, min_rate, max_rate)
        else:
            pi_short = pi_yoy
        short_weight = max(0.0, min(1.0, float(settings["short_weight"])))
        observed = _clip(
            (1.0 - short_weight) * pi_yoy + short_weight * pi_short, min_rate, max_rate
        )

    # 2. 適応的更新成分（独立中銀かつ目標付近なら π* へのアンカーが効く）
    decay = max(1e-9, float(settings["anchor_decay"]))
    if island.policy.cb_independent:
        anchor_base = max(0.0, min(1.0, float(settings["anchor_weight"])))
        anchor_w = anchor_base / (1.0 + abs(observed - pi_star) / decay)
    else:
        anchor_w = 0.0
    target_adapt = (1.0 - anchor_w) * observed + anchor_w * pi_star

    prev = island.economy.ext.get(KEY)
    prev_adaptive = _finite_number(prev.get("adaptive")) if isinstance(prev, dict) else None
    if prev_adaptive is not None:
        alpha = max(0.0, min(1.0, float(settings["adaptive_speed"])))
        adaptive = (1.0 - alpha) * prev_adaptive + alpha * target_adapt
    else:
        # 初回または旧セーブから途中 ON にしたターンは段差を抑えるため直接初期化する
        adaptive = target_adapt
    adaptive = round(_clip(adaptive, min_rate, max_rate), 6)

    # 3. マネタイゼーション成分（直近12ターンの有効マネタイゼーション対年GDP比）
    underwritten = _read_flow(island, "underwritten", "bonds.underwritten")
    cb_bought = _read_flow(island, "cb_bought", "bonds.cb_bought")
    cb_sold = _read_flow(island, "cb_sold", "bonds.cb_sold")
    cb_net_buy = cb_bought - cb_sold

    over = max(0.0, pi_yoy - pi_star)
    over_w = over / (over + decay)
    if island.policy.cb_independent:
        eff_mon = round(underwritten * over_w)
    else:
        qe_part = round(cb_net_buy * over_w) if cb_net_buy > 0 else cb_net_buy
        eff_mon = underwritten + qe_part

    raw_hist = prev.get("mon_history", []) if isinstance(prev, dict) else []
    mon_history = [
        *(int(x) for x in raw_hist if isinstance(x, (int, float)) and not isinstance(x, bool)),
        int(eff_mon),
    ][-YEAR:]

    gdp_year = annual_gdp(island.economy)
    mon_total = max(0, sum(mon_history))
    mon_ratio = round(min(1000.0, mon_total / gdp_year), 6) if gdp_year > 0 else 0.0
    threshold = max(0.0, float(settings["monetization_threshold"]))
    weight = max(0.0, float(settings["monetization_weight"]))
    monetization = round(min(max_rate, weight * max(0.0, mon_ratio - threshold)), 6)

    # 4. 合成と保存（丸めた値を保存・返却し写し再開でも一致させる）
    value = round(_clip(adaptive + monetization, min_rate, max_rate), 6)
    observed_r = round(observed, 6)
    island.economy.ext[KEY] = {
        "value": value,
        "adaptive": adaptive,
        "monetization": monetization,
        "observed": observed_r,
        "monetization_ratio": mon_ratio,
        "mon_history": mon_history,
    }
    island.stats[STAT_VALUE] = value
    island.stats[STAT_ADAPTIVE] = adaptive
    island.stats[STAT_MONETIZATION] = monetization
    island.stats[STAT_MONETIZATION_RATIO] = mon_ratio
    return {
        "value": value,
        "adaptive": adaptive,
        "monetization": monetization,
        "observed": observed_r,
        "monetization_ratio": mon_ratio,
    }
