"""家計と民営企業の外貨預金（W-55 / C13 Step 4a。通貨逃避と還流）。

既定の切り替え ``fx.foreign_deposits.enabled`` が真のときだけ動く。
外貨は既存の ``fxmoney``（保有島の ``island.ext["trade"]["fx"][entity][currency]`` と、
発行した島の帳簿の非居住者の預金 ``nr:<島>:<主体>/nr_deposit/cb``）で持つ。
これにより、為替レートだけが動くあいだは外貨建て元本・簿価・非居住者の預金が一定のまま、
自国通貨建ての評価額だけがレートに比例して変わり、既存の複式簿記・国際収支・世界の確かめ
（``fxmoney.reconcile``）をそのまま満たす。

対象と仕組み:
- 持ち手: 家計の層（``hh:owners``・``hh:engineers``・``hh:general``。失業層は対象外）と、
  建設済みの施設を持ち未払い・延滞・担保割れ不足のない民営企業（``firm:<番号>``）。
- 資本取引の制限: 自国と通貨の発行国の双方が ``free`` で、禁輸や債務不履行による市場閉鎖が
  ない通貨だけを新規の逃避先にする。自国が ``official`` や ``closed`` のときは新規に買わず、
  持っている外貨を為替の市場で自国通貨へ戻す。
- 予想インフレの参照: ``expectations.expected_inflation(island, config)`` を通じて読む。
  Step 3a（``inflation_expectations.enabled``）が切・未記録のときは実績インフレ率へ戻る。
- 実質収益差: 無利子外貨の実質保値（``-pi_other``）と自国の実質預金金利
  （``deposit_rate - pi_home``）の差から、相手通貨の過去 12 ターンの値下がりのうち
  予想インフレ差を超える分を引いたスプレッドが ``margin`` を超える通貨のうち最大の通貨を選ぶ。
- バッファとホールド: 生活費・運転資金の ``buffer_turns`` ヶ月分（資本家階級は暮らしの分と
  株担保借入の取り置きも確保）を超えた余剰資金から、上限割合（``household_share`` / ``firm_share``）
  まで 1 ターン ``step`` ずつ買い増す。買い増し量は値幅の上端で換算し、自国通貨がバッファを
  割り込まないようにする。既に選択通貨を持っていて自国通貨がバッファ以上のあいだは、為替上昇による
  評価増で売り戻さず外貨建て元本を保ち、バッファ不足や逃避条件消滅（利上げ・資本規制など）のとき
  だけ為替の市場で売り戻す。
"""

from __future__ import annotations

from hakoniwa_core import ledger
from hakoniwa_core.config import GameConfig
from hakoniwa_core.defs import Defs
from hakoniwa_core.economy import (
    ENGINEERS,
    GENERAL,
    OWNERS,
    Payer,
    arrears,
    banks,
    debt,
    expectations,
    facility_entity,
    funds,
    household,
)
from hakoniwa_core.economy import companies as co
from hakoniwa_core.economy import households as hh
from hakoniwa_core.economy.start import next_payments
from hakoniwa_core.economy.stats import inflation
from hakoniwa_core.market import auction
from hakoniwa_core.state import OWNER_PRIVATE, IslandState, WorldState
from hakoniwa_core.trade import abroad, policy
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.trade import money as fxmoney
from hakoniwa_core.units import BASIS, part, to_basis

HOUSEHOLD_LAYERS = (OWNERS, ENGINEERS, GENERAL)
STAT_HOUSEHOLDS = "fx.holdings.households"
STAT_FIRMS = "fx.holdings.firms"
MAX_WINDDOWN_TURNS = 3  # 施設ゼロの民営企業が外貨売却を待つ最大ターン数


def enabled(config: GameConfig) -> bool:
    """家計・民営企業の外貨預金が有効か（game.yaml の fx.foreign_deposits.enabled）。"""
    try:
        return bool(config.get("fx.foreign_deposits.enabled"))
    except KeyError:
        return False


def value_of(island: IslandState, entity: str) -> int:
    """主体 entity が持つ全外貨の、今の為替レートでの自国通貨評価額合計。"""
    held = fxmoney.holdings(island).get(entity)
    if not held:
        return 0
    total = 0
    for key, (amount, _) in held.items():
        if amount > 0:
            total += fxrates.to_own(island, int(key), amount)
    return total


def has_sellable_fx(island: IslandState, entity: str) -> bool:
    """主体 entity が自国通貨で 1 以上に換算される外貨を持っているか。"""
    held = fxmoney.holdings(island).get(entity)
    if not held:
        return False
    return any(
        amount > 0 and fxrates.to_own(island, int(key), amount) > 0
        for key, (amount, _) in held.items()
    )


def spread_of(island: IslandState, other: IslandState, config: GameConfig) -> float:
    """自国通貨預金に対する相手通貨の無利子外貨預金の実質収益差（年率）。

    ``(-pi_other) - (deposit_rate - pi_home) - max(0, dep_past - max(0, pi_other - pi_home))``
    予想インフレ差と過去 12 ターンの実績下落率の二重計上を避け、予想差を超える過去下落だけを
    追加で割り引く。
    """
    pi_home = expectations.expected_inflation(island, config)
    pi_other = expectations.expected_inflation(other, config)
    dep_rate = island.policy.deposit_rate / BASIS
    dep_past = abroad.depreciation(island, other.id)
    extra_dep = max(0.0, dep_past - max(0.0, pi_other - pi_home))
    return (-pi_other) - (dep_rate - pi_home) - extra_dep


def pick_currency(
    world: WorldState,
    defs: Defs,
    config: GameConfig,
    island: IslandState,
    turn: int,
) -> tuple[int | None, float]:
    """家計・民営企業が外貨預金の逃避先に選ぶ通貨と強度（0.0〜1.0）。

    資本取引が ``free`` でない、または ``margin`` を超える安全な相手通貨がなければ ``(None, 0.0)``。
    """
    if not enabled(config):
        return None, 0.0
    if policy.capital_controls(island, defs) != policy.FREE:
        return None, 0.0
    settings = config.get("fx.foreign_deposits")
    margin = float(settings["margin"])
    full_spread = max(1e-6, float(settings["full_spread"]))
    best: int | None = None
    best_spread = 0.0
    for key in sorted(fxrates.rates(island), key=int):
        other = world.islands.get(int(key))
        if other is None or other.id == island.id or not other.has_economy:
            continue
        if policy.capital_controls(other, defs) != policy.FREE:
            continue
        if policy.blocked(world, island.id, other.id, ""):
            continue
        if debt.market_closed(other, config, turn):
            continue
        spread = spread_of(island, other, config)
        if spread > margin and (best is None or spread > best_spread):
            best, best_spread = other.id, spread
    if best is None:
        return None, 0.0
    intensity = min(1.0, max(0.0, (best_spread - margin) / full_spread))
    return best, intensity


def _household_buffer(island: IslandState, defs: Defs, config: GameConfig, layer: str) -> int:
    h = island.economy.households[layer]
    turns = int(config.get("fx.foreign_deposits.household_buffer_turns"))
    pi = inflation(island.economy)
    monthly = max(
        hh.consumption(island, layer, config, pi),
        hh.food_cost(island, defs, config, h["persons"]),
    )
    buf = monthly * max(1, turns)
    if layer == OWNERS:
        buf = max(buf, hh.living_keep(island, defs, config) + hh.pledged(island, OWNERS))
    return buf


def _firm_buffer(
    island: IslandState, defs: Defs, config: GameConfig, number: int, turn: int
) -> int | None:
    """民営企業が外貨預金を持てるなら自国通貨で残す運転資金バッファを返す。対象外なら None。"""
    rec = co.record(island, number)
    if rec is None or rec[co.OWNER] != OWNER_PRIVATE:
        return None
    name = co.entity(number)
    if rec.get(co.DEFICIENCY) or arrears.total(island, name, arrears.TAX_ARREARS) > 0:
        return None
    built = [f for f in co.members(island, number) if f.built and "foreclosed" not in f.economy]
    if not built:
        return None
    monthly = 0
    for f in built:
        fac_ent = facility_entity(f.id)
        if (
            arrears.total(island, fac_ent) > 0
            or arrears.total(island, fac_ent, arrears.TAX_ARREARS) > 0
            or any(x.arrears > 0 for x in banks.loans_by_borrower(island, fac_ent))
        ):
            return None
        monthly += next_payments(island, defs, config, f) + banks.debt_service(
            island, fac_ent, turn
        )
    turns = int(config.get("fx.foreign_deposits.firm_buffer_turns"))
    return monthly * max(1, turns)


def _entity_want(
    island: IslandState,
    entity: str,
    pick: int,
    target_ratio: int,
    step_basis: int,
    buf: int,
    width: int,
) -> int:
    """主体 entity が選択通貨 pick で持ちたい外貨額（外貨建て整数）。

    - 自国通貨がバッファ ``buf`` を下回るとき: 非選択通貨の売却見込みを差し引いても足りない分だけ
      ``pick`` を売り戻す（生活費・運転資金の確保）。
    - 自国通貨がバッファ以上のとき: 目標評価額に届かなければ ``step_basis`` と余剰資金の範囲で
      値幅の上端換算にて買い増し、既に目標以上なら為替上昇による評価増でも売り戻さず
      ``have`` を保つ。
    """
    home_cash = funds.available(island, Payer(entity))
    fx_total = value_of(island, entity)
    have = fxmoney.holding(island, entity, pick)
    pick_own = fxrates.to_own(island, pick, have)
    other_fx_own = max(0, fx_total - pick_own)
    reference = fxrates.rate(island, pick)

    if home_cash < buf:
        short_own = max(0, buf - home_cash - other_fx_own)
        if short_own <= 0:
            return have
        sell_fx = min(have, -(-short_own * BASIS // max(1, reference)))
        return max(0, have - sell_fx)

    pool = max(0, home_cash + fx_total - buf)
    target_own = part(pool, target_ratio)
    if fx_total >= target_own:
        return have
    spare = home_cash - buf
    add_own = min(target_own - fx_total, part(pool, step_basis), spare)
    if add_own <= 0:
        return have
    top = auction.band(reference, width)[1]
    add_qty = add_own * BASIS // max(1, top)
    return have + add_qty


def private_needs(
    world: WorldState,
    defs: Defs,
    config: GameConfig,
    island: IslandState,
    turn: int,
    width: int,
) -> dict[str, dict[int, int]]:
    """家計と民営企業がこのターンに持ちたい外貨（主体 → 通貨 → 外貨額）。

    既定が切、または逃避先通貨がなければ空を返す（既に持っている外貨は為替の市場で還流売却される）。
    """
    if not enabled(config):
        return {}
    if not banks.active_banks(island):
        return {}
    pick, intensity = pick_currency(world, defs, config, island, turn)
    if pick is None or intensity <= 0.0:
        return {}
    settings = config.get("fx.foreign_deposits")
    hh_ratio = to_basis(float(settings["household_share"]) * intensity)
    firm_ratio = to_basis(float(settings["firm_share"]) * intensity)
    step_basis = to_basis(float(settings["step"]))
    out: dict[str, dict[int, int]] = {}

    if hh_ratio > 0:
        for layer in HOUSEHOLD_LAYERS:
            h = island.economy.households.get(layer)
            if h is None or h.get("persons", 0) <= 0:
                continue
            entity = household(layer)
            buf = _household_buffer(island, defs, config, layer)
            want = _entity_want(island, entity, pick, hh_ratio, step_basis, buf, width)
            if want > 0:
                out[entity] = {pick: want}

    if firm_ratio > 0:
        for key in sorted(island.economy.firms, key=int):
            number = int(key)
            buf = _firm_buffer(island, defs, config, number, turn)
            if buf is None:
                continue
            entity = co.entity(number)
            want = _entity_want(island, entity, pick, firm_ratio, step_basis, buf, width)
            if want > 0:
                out[entity] = {pick: want}

    return out


def cleanup_orphans(world: WorldState, island: IslandState, config: GameConfig) -> None:
    """消滅した企業や人数 0・消滅した家計層に残った外貨を引き継ぐ（為替の段の冒頭）。

    - 消滅済み民営企業 ``firm:<番号>`` の残余外貨は ``gov`` へ引き継ぐ（途中 OFF 後も整合を保つ）。
    - 外貨預金が有効なとき、存在しないまたは人数 0 の家計層 ``hh:<層>`` に残った外貨は
      ``hh:general``（不在なら ``gov``）へ ``layer_transfer`` で引き継ぐ。
    """
    held_table = fxmoney.holdings(island)
    if not held_table:
        return
    is_on = enabled(config)
    general_ok = (island.economy.households.get(GENERAL) or {}).get("persons", 0) > 0
    hh_dest = household(GENERAL) if general_ok else ledger.GOV

    for entity in sorted(list(held_table)):
        dest: str | None = None
        kind = ""
        if co.is_firm(entity):
            if str(co.number_of(entity)) not in island.economy.firms:
                dest, kind = ledger.GOV, "equity_return"
        elif is_on and entity.startswith("hh:"):
            layer = hh.layer_of(entity)
            if layer is None:
                continue
            rec = island.economy.households.get(layer)
            if rec is None or rec.get("persons", 0) <= 0:
                if entity != hh_dest:
                    dest, kind = hh_dest, "layer_transfer"
        if dest is None:
            continue
        for key, (amount, book_val) in sorted(list(held_table.get(entity, {}).items())):
            if amount <= 0 or int(key) not in world.islands:
                continue
            fxmoney.transfer(
                world,
                int(key),
                (island.id, entity),
                (island.id, dest),
                amount,
                kind,
                book_val,
            )


def write_stats(island: IslandState, config: GameConfig) -> None:
    """外貨預金が有効なとき、家計・民営企業の外貨保有評価額（自国通貨）を統計に記録する。"""
    if not enabled(config):
        return
    hh_total = 0
    firm_total = 0
    for entity in fxmoney.holdings(island):
        if entity.startswith("hh:"):
            hh_total += value_of(island, entity)
        elif co.is_firm(entity):
            firm_total += value_of(island, entity)
    island.stats[STAT_HOUSEHOLDS] = hh_total
    island.stats[STAT_FIRMS] = firm_total
