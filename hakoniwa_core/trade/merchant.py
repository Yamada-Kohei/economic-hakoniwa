"""海外の商人（フェーズ3-1。W-203 で為替連動）。

島の市場の段に「決まった値段・1ターンの上限つきの売り手」として加わります。港も船も為替も要らず、
島に貿易の仕組みを置いたターン（建国、前のフェーズの島は移し替え）から foreign_merchant.turns
ターンの間だけ来ます。foreign_merchant.taper_from ターンを過ぎると、1ターンに売る量と買う量を
同じ割合で直線に減らし、foreign_merchant.turns ターンで 0 になって去ります（2026-11-01 本人の
カード「0まで減らして去る」。前は 120 ターンで急に去り、最後に値段を上げていた）。

- 値段（既定切 `foreign_merchant.fx_linked: false`）: その島の初めの値段（島で使える作り方の原価 +
  1 割）× foreign_merchant.multiplier × 島の物価（小売りの物価指数。建国のとき 1）。
- 値段（為替連動 `foreign_merchant.fx_linked: true`、W-203 / C13）: 海外の商人は特定国の通貨で
  決済しない島の外の世界（FX-06・FX-27）であるため、初めて為替が付いた月（旧セーブ途中 ON も含む）
  にその時点の物価水準（通常商人は ``retail.cpi``、滞在中の緊急食料商人は来訪時 ``cpi``）を
  ``merchant_fx_anchor_cpi`` として一度だけ引き継いで単価の段差をなくし、以後は自島 ``rates`` 優先＋
  相手島レートの逆数補完 ``merchant_fx_inverse`` のうち直前ターン記録 ``merchant_fx_prev`` と相手・
  取得元（直接/逆数）とも共通する通貨ペアの変化率（幾何平均）で ``merchant_fx_index`` を連鎖更新
  した為替倍率を掛けて、``scale_price`` で最後に一度だけ丸めて自国通貨へ換算します。接続後は全ペア
  離脱中も ``retail.cpi`` に戻さず指数を据え置き、一度も為替がない孤立島だけ ``retail.cpi``
  を使います。
- 品目: foreign_merchant.goods。1ターンの上限は、その財を作る標準の施設（定義の作り方のうち一番
  多く作るもの）1つの全力の産出に、減らす割合（taper）を掛けた量です。
- 売りの代金は自国通貨で払い、島の外に出て消えます（仕訳の種類 merchant。お金が消える場面に数え、
  貿易収支では輸入に入れる）。
- 商人は同じ品目を、初めの値段 × foreign_merchant.buy_multiplier の指値で買いもします（W-186 回4。
  島の外への輸出。上限は売りと同じ）。代金は島の外から入るお金で、中央銀行の帳簿から生まれます（仕訳
  の種類 merchant_export。貿易収支では輸出）。島の値段は、商人の買い値と売り値の間に収まりやすく
  なります。
- 戦争で港が封鎖された島には、封鎖の強さ（naval.blockade_share）の割合だけ少なく来ます（前のターンの
  貿易の段が数えた値。BLOCKADE）。
"""

from __future__ import annotations

import math
from typing import Any

from hakoniwa_core.config import GameConfig
from hakoniwa_core.defs import Defs
from hakoniwa_core.economy import retail
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.exploration import base_resources
from hakoniwa_core.state import IslandState, WorldState
from hakoniwa_core.trade import KEY, island_state
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.units import BASIS, scale_price

FX_INVERSE = (
    "merchant_fx_inverse"  # 他島が持つ対自国通貨レートの逆数（決済通貨発行国など rates 外の補完）
)
FX_INDEX = "merchant_fx_index"  # 連鎖実効為替指数（float、初接続時点 = 1.0）
FX_ANCHOR_CPI = "merchant_fx_anchor_cpi"  # 為替初接続時点の retail.cpi（切り替わり月の単価維持用）
FX_PREV = "merchant_fx_prev"  # 直前ターン終了時点の統合レートと取得元 {相手ID: [rate, "d"|"i"]}
SRC_DIRECT = "d"
SRC_INVERSE = "i"
_FOOD_KEY = "food_merchant"  # food_merchant.KEY（循環参照回避用）
FOOD_FX_ANCHOR_CPI = "fx_anchor_cpi"  # 為替連動時に食料商人が来訪・初接続時点で固定する基準物価
FOOD_FX_RATE = "fx_rate"  # 為替連動時に食料商人が来訪・初接続時点で固定する為替指数（× BASIS）


def fx_linked_on(config: GameConfig) -> bool:
    """W-203（C13）: 海外の商人の値段を為替レートと連動させるか。"""
    return bool(config.get("foreign_merchant").get("fx_linked", False))


def _merged_rates(
    island: IslandState, inv_map: dict[str, int] | None = None
) -> dict[int, tuple[int, str]]:
    """島の直接 ``rates`` を優先し、逆数補完を足した ``{相手島ID: (レート, 取得元)}`` を返す
    （状態は汚さない）。"""
    state = island.ext.get(KEY, {})
    inferred = state.get(FX_INVERSE, {}) if inv_map is None else inv_map
    direct = state.get("rates", {})
    merged: dict[int, tuple[int, str]] = {}
    for src, src_code, priority in (
        (inferred, SRC_INVERSE, False),
        (direct, SRC_DIRECT, True),
    ):
        if not isinstance(src, dict):
            continue
        for key, val in src.items():
            other_id = int(key)
            rate = int(val)
            if other_id != island.id and rate > 0 and (priority or other_id not in merged):
                merged[other_id] = (rate, src_code)
    return merged


def _chain_ratio(cur: dict[int, tuple[int, str]], prev_raw: Any) -> float:
    """直前ターン時点と相手・取得元（直接/逆数）とも共通する通貨ペアの変化率（幾何平均）を返す。"""
    if not isinstance(prev_raw, dict):
        return 1.0
    common: list[tuple[int, int]] = []
    for k in sorted(cur):
        cur_val, cur_src = cur[k]
        raw_prev = prev_raw.get(str(k))
        if not (isinstance(raw_prev, (list, tuple)) and len(raw_prev) == 2):
            continue
        prev_val = int(raw_prev[0])
        prev_src = raw_prev[1]
        if prev_val > 0 and prev_src == cur_src:
            common.append((cur_val, prev_val))
    if not common or all(c == p for c, p in common):
        return 1.0
    if len(common) == 1:
        return common[0][0] / common[0][1]
    return math.exp(sum(math.log(c / p) for c, p in common) / len(common))


def has_fx_history(island: IslandState) -> bool:
    """この島が一度でも為替レートを観測して連鎖指数を記録済みか。"""
    return FX_INDEX in island.ext.get(KEY, {})


def anchor_cpi(island: IslandState) -> float:
    """為替連動の起点となる基準物価。未記録の初接続ターンは現在の ``retail.cpi`` を返す。"""
    state = island.ext.get(KEY, {})
    if FX_ANCHOR_CPI in state:
        return float(state[FX_ANCHOR_CPI])
    return retail.cpi(island)


def update_fx(world: WorldState) -> None:
    """全島の為替レートから逆数補完マップと連鎖実効為替指数を更新する。

    決済通貨を発行する島など自島の ``rates`` に組が載らない島でも実効為替を算出できるよう、
    貿易の段の終わりに島の順番によらず更新する（FX-01）。初接続時はその時点の ``retail.cpi``
    （滞在中の緊急食料商人は来訪時 ``cpi``）を引き継いで単価の段差をなくし、以後は前ターンと相手・
    取得元が一致する共通ペアの変化率（幾何平均）だけで指数を連鎖更新する。一度接続した後は全ペア
    離脱中も国内 CPI へ戻さず直前指数を据え置く。"""
    inv: dict[int, dict[str, int]] = {}
    for j in world.island_ids():
        other = world.islands[j]
        for key, e in sorted(other.ext.get(KEY, {}).get("rates", {}).items()):
            target = int(key)
            val = int(e)
            if target == j or val <= 0 or target not in world.islands:
                continue
            inv.setdefault(target, {})[str(j)] = fxrates.inverse(val)
    for i in world.island_ids():
        island = world.islands[i]
        found = inv.get(i)
        if found:
            island_state(island)[FX_INVERSE] = found
        elif FX_INVERSE in island.ext.get(KEY, {}):
            island.ext[KEY].pop(FX_INVERSE, None)
        cur = _merged_rates(island, found or {})
        if not cur:
            if FX_INDEX in island.ext.get(KEY, {}):
                island_state(island)[FX_PREV] = {}
            continue
        state = island_state(island)
        if FX_INDEX not in state:
            state[FX_INDEX] = 1.0
            state[FX_ANCHOR_CPI] = retail.cpi(island)
            food_state = state.get(_FOOD_KEY)
            if isinstance(food_state, dict) and food_state.get("active"):
                food_state.setdefault(FOOD_FX_ANCHOR_CPI, float(food_state.get("cpi", 1.0)))
                food_state.setdefault(FOOD_FX_RATE, BASIS)
        else:
            prev_index = float(state[FX_INDEX])
            state[FX_INDEX] = max(1e-9, prev_index * _chain_ratio(cur, state.get(FX_PREV)))
        state[FX_PREV] = {str(k): [rate, src] for k, (rate, src) in sorted(cur.items())}


def fx_rate(island: IslandState) -> int | None:
    """商人の値段換算に使う連鎖実効為替指数（× BASIS）。一度も為替がない孤立島は None。

    自島の ``rates`` を優先し、載っていない通貨を ``merchant_fx_inverse`` で補完した上で、
    直前記録 ``merchant_fx_prev`` と相手・取得元とも共通する通貨ペアの変化率（幾何平均）を
    ``merchant_fx_index`` に掛けて実効為替指数を算出する。初観測（``merchant_fx_index`` 未記録）
    時は基準時点 ``BASIS`` を返し、接続後に全ペアが離脱している間は直前指数を据え置く。
    状態辞書は書き換えない。"""
    state = island.ext.get(KEY, {})
    merged = _merged_rates(island)
    if FX_INDEX not in state:
        return None if not merged else BASIS
    base_index = float(state[FX_INDEX])
    if not merged:
        return max(1, round(base_index * BASIS))
    ratio = _chain_ratio(merged, state.get(FX_PREV))
    return max(1, round(base_index * ratio * BASIS))


def uses_fx(island: IslandState, config: GameConfig) -> bool:
    """この島で為替連動の価格計算が有効か（設定が入かつ為替ありまたは接続履歴あり）。"""
    return fx_linked_on(config) and fx_rate(island) is not None


def price_factor(island: IslandState, config: GameConfig, anchor: float | None = None) -> float:
    """基準価格に掛ける物価または為替連動倍率（為替接続後は ``retail.cpi`` を参照しない）。"""
    if fx_linked_on(config):
        e = fx_rate(island)
        if e is not None:
            base_cpi = anchor_cpi(island) if anchor is None else anchor
            return base_cpi * (e / BASIS)
    return retail.cpi(island)


def local_price(
    base_price: int,
    mult: float,
    island: IslandState,
    config: GameConfig,
    anchor: float | None = None,
    rate: int | None = None,
) -> int:
    """商人の自国通貨建て単価。為替連動時は基準物価×連鎖為替を ``scale_price`` で一括丸めする。"""
    if fx_linked_on(config):
        e = fx_rate(island) if rate is None else rate
        if e is not None:
            base_cpi = anchor_cpi(island) if anchor is None else anchor
            return scale_price(base_price, mult * base_cpi * (e / BASIS))
    return scale_price(base_price, mult * retail.cpi(island))


def active(island: IslandState, config: GameConfig, turn: int) -> bool:
    settings = config.get("foreign_merchant")
    since = island_state(island).get("merchant_from")
    if not settings.get("enabled") or since is None:
        return False
    return since <= turn < since + settings["turns"]


def turns_left(island: IslandState, config: GameConfig, turn: int) -> int:
    since = island_state(island).get("merchant_from")
    if since is None or not active(island, config, turn):
        return 0
    return since + config.get("foreign_merchant.turns") - turn


def multiplier(island: IslandState, config: GameConfig, turn: int) -> float:
    """初めの値段に掛ける倍率（foreign_merchant.multiplier × 物価または為替）。"""
    return config.get("foreign_merchant.multiplier") * price_factor(island, config)


def taper(island: IslandState, config: GameConfig, turn: int) -> float:
    """商人が持ってくる・持ち帰る量の割合（1 から、taper_from ターンを過ぎると直線に減り、来なくなる
    ターンで 0）。来ていなければ 0。"""
    if not active(island, config, turn):
        return 0.0
    since = island_state(island)["merchant_from"]
    start, end = config.get("foreign_merchant.taper_from"), config.get("foreign_merchant.turns")
    age = turn - since
    if age <= start or end <= start:
        return 1.0
    return max(0.0, (end - age) / (end - start))


BLOCKADE = "merchant_blockade"  # 島の貿易の状態: 封鎖で商人が来なくなる割合（1万分の1）


def reach(island: IslandState, qty: int) -> int:
    """封鎖で減らした、商人が持ってくる・持ち帰る量。"""
    share = island_state(island).get(BLOCKADE, 0)
    return qty * max(0, BASIS - share) // BASIS


def cap_of(defs: Defs, good: str) -> int:
    """1ターンに売る上限: その財を作る施設の作り方のうち、一番多く作るものの全力の産出。"""
    best = 0
    for fdef in defs.facilities.values():
        for recipe in fdef["recipes"].values():
            best = max(best, recipe["outputs"].get(good, 0))
    return best


def offers(
    island: IslandState, defs: Defs, config: GameConfig, turn: int
) -> list[tuple[str, int, int]]:
    """このターンに商人が売りに出すもの（財, 量, 値段）。来ていなければ空。"""
    if not active(island, config, turn):
        return []
    base = initial_prices(defs, config, base_resources(island))
    mult = config.get("foreign_merchant.multiplier")
    share = taper(island, config, turn)
    out = []
    for good in sorted(config.get("foreign_merchant.goods")):
        if good not in defs.goods:
            continue
        qty = int(reach(island, cap_of(defs, good)) * share)
        if qty > 0:
            out.append((good, qty, local_price(base.get(good, 1), mult, island, config)))
    return out


def bids(
    island: IslandState, defs: Defs, config: GameConfig, turn: int
) -> list[tuple[str, int, int]]:
    """このターンに商人が買う注文（財, 量, 指値）。来ていなければ空。"""
    if not active(island, config, turn):
        return []
    buy_mult = config.get("foreign_merchant").get("buy_multiplier", 0)
    if buy_mult <= 0:
        return []
    share = taper(island, config, turn)
    base = initial_prices(defs, config, base_resources(island))
    out = []
    for good in sorted(config.get("foreign_merchant.goods")):
        if good not in defs.goods:
            continue
        qty = int(reach(island, cap_of(defs, good)) * share)
        if qty > 0:
            out.append((good, qty, local_price(base.get(good, 1), buy_mult, island, config)))
    return out
