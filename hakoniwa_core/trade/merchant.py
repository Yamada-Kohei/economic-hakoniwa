"""海外の商人（フェーズ3-1。W-203 で為替連動）。

島の市場の段に「決まった値段・1ターンの上限つきの売り手」として加わります。港も船も為替も要らず、
島に貿易の仕組みを置いたターン（建国、前のフェーズの島は移し替え）から foreign_merchant.turns
ターンの間だけ来ます。foreign_merchant.taper_from ターンを過ぎると、1ターンに売る量と買う量を
同じ割合で直線に減らし、foreign_merchant.turns ターンで 0 になって去ります（2026-11-01 本人の
カード「0まで減らして去る」。前は 120 ターンで急に去り、最後に値段を上げていた）。

- 値段（既定切 `foreign_merchant.fx_linked: false`）: その島の初めの値段（島で使える作り方の原価 +
  1 割）× foreign_merchant.multiplier × 島の物価（小売りの物価指数。建国のとき 1）。
- 値段（為替連動 `foreign_merchant.fx_linked: true`、W-203 / C13）: 海外の商人は特定国の通貨で
  決済しない島の外の世界（FX-06・FX-27）であるため、外貨建ての基準単価は「基準時点の国際
  バスケット単位」（初めの値段 × 倍率）とし、各通貨ペアの現在レート（自島 ``rates`` 優先＋
  相手島レートの逆数補完 ``merchant_fx_inverse``）をペア初観測時の基準レート ``merchant_fx_base``
  （未記録なら ``BASIS``）で正規化した指数（``rate * BASIS // base_rate``）の幾何平均（実効為替
  指数、基準時点 = ``BASIS``）を一度だけ掛けて自国通貨へ換算します。国内の物価 ``retail.cpi``
  とは二重連動させず、為替の組がない孤立島だけ従来どおり ``retail.cpi`` を使います。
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
FX_BASE = (
    "merchant_fx_base"  # 通貨ペア初観測時の基準レート（各ペアを基準時点で正規化する実効為替指数用）
)


def fx_linked_on(config: GameConfig) -> bool:
    """W-203（C13）: 海外の商人の値段を為替レートと連動させるか。"""
    return bool(config.get("foreign_merchant").get("fx_linked", False))


def _merged_rates(island: IslandState, inv_map: dict[str, int] | None = None) -> dict[int, int]:
    """島の直接 ``rates`` を優先し、逆数補完を足した ``{相手島ID: レート}`` を返す
    （状態は汚さない）。"""
    state = island.ext.get(KEY, {})
    inferred = state.get(FX_INVERSE, {}) if inv_map is None else inv_map
    direct = state.get("rates", {})
    merged: dict[int, int] = {}
    for src, priority in ((inferred, False), (direct, True)):
        if not isinstance(src, dict):
            continue
        for key, val in src.items():
            other_id = int(key)
            rate = int(val)
            if other_id != island.id and rate > 0 and (priority or other_id not in merged):
                merged[other_id] = rate
    return merged


def update_fx(world: WorldState) -> None:
    """全島の為替レートから逆数補完マップと初観測基準レートを更新する。

    決済通貨を発行する島など自島の ``rates`` に組が載らない島でも実効為替を算出できるよう、
    貿易の段の終わりに島の順番によらず更新する（FX-01）。初観測基準レートは未登録のペアのみ
    1 度だけ記録し、既存ペアの基準レートは上書きしない。"""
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
        merged = _merged_rates(island, found or {})
        if not merged:
            continue
        base_map = island_state(island).setdefault(FX_BASE, {})
        for other_id in sorted(merged):
            base_map.setdefault(str(other_id), merged[other_id])


def fx_rate(island: IslandState) -> int | None:
    """商人の値段換算に使う基準時点正規化の実効為替指数（× BASIS）。為替の組がなければ None。

    自島の ``rates`` を優先し、載っていない通貨を ``merchant_fx_inverse`` で補完した上で、
    各ペアの現在レートを初観測時の基準レート ``merchant_fx_base``（未記録なら ``BASIS``）で
    正規化した価格指数 ``rate * BASIS // base_rate`` の幾何平均を返す。状態辞書は書き換えない。"""
    merged = _merged_rates(island)
    if not merged:
        return None
    base_map = island.ext.get(KEY, {}).get(FX_BASE, {})
    vals: list[int] = []
    for other_id in sorted(merged):
        raw_base = base_map.get(str(other_id), BASIS) if isinstance(base_map, dict) else BASIS
        base = int(raw_base) if int(raw_base) > 0 else BASIS
        vals.append(max(1, merged[other_id] * BASIS // base))
    if len(vals) == 1:
        return vals[0]
    return max(1, round(math.exp(sum(math.log(v) for v in vals) / len(vals))))


def uses_fx(island: IslandState, config: GameConfig) -> bool:
    """この島で為替連動の価格計算が有効か（設定が入かつ為替レートが存在する）。"""
    return fx_linked_on(config) and fx_rate(island) is not None


def price_factor(island: IslandState, config: GameConfig) -> float:
    """基準価格に掛ける物価または為替倍率（為替連動時は retail.cpi を使わない）。"""
    if fx_linked_on(config):
        e = fx_rate(island)
        if e is not None:
            return e / BASIS
    return retail.cpi(island)


def foreign_unit_price(base_price: int, mult: float) -> int:
    """外貨建て基準単価（初めの値段 × 倍率）。"""
    return scale_price(base_price, mult)


def local_price(base_price: int, mult: float, island: IslandState, config: GameConfig) -> int:
    """商人の自国通貨建て単価。為替連動時は外貨建て基準単価に為替を一度だけ掛ける。"""
    if fx_linked_on(config):
        e = fx_rate(island)
        if e is not None:
            return max(1, foreign_unit_price(base_price, mult) * e // BASIS)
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
