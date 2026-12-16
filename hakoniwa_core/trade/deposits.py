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
  評価増で売り戻さず外貨建て元本を保つ。非選択通貨を先に板寄せした後に最新の手元資金で選択通貨の
  要否を決め、非選択通貨の売却で不足が埋まれば選択通貨を取り崩さず、売れ残ってバッファ不足が
  残る分だけ選択通貨からも売り戻す。逃避条件消滅（利上げ・資本規制・債務不履行による市場閉鎖など）
  のときは為替の市場で売り戻す。
- 企業清算時の帰属: 施設ゼロの民営企業が売却可能な外貨を持つあいだは最大 ``MAX_WINDDOWN_TURNS``
  ターン為替市場での売却を待つ。待っても売れ残った外貨は、企業と株を消す直前に既存の清算順
  （未払い賃金 → 未払いの税 → 担保割れの不足 → 株主名簿の株数割合）で帰属計画を確定し、
  次の為替の段の冒頭で移管する。
"""

from __future__ import annotations

from collections.abc import Callable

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
    shares,
)
from hakoniwa_core.economy import companies as co
from hakoniwa_core.economy import households as hh
from hakoniwa_core.economy.start import next_payments
from hakoniwa_core.economy.stats import inflation
from hakoniwa_core.market import auction
from hakoniwa_core.state import OWNER_PRIVATE, IslandState, WorldState
from hakoniwa_core.trade import abroad, island_state, policy
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.trade import money as fxmoney
from hakoniwa_core.units import BASIS, part, to_basis

HOUSEHOLD_LAYERS = (OWNERS, ENGINEERS, GENERAL)
STAT_HOUSEHOLDS = "fx.holdings.households"
STAT_FIRMS = "fx.holdings.firms"
LIQUIDATION = (
    "fx_liquidation"  # island.ext["trade"]: 清算済み企業 → [[通貨, 帰属先, 額, 仕訳種別], ...]
)
MAX_WINDDOWN_TURNS = 3  # 施設ゼロの民営企業が外貨売却を待つ最大ターン数


def enabled(config: GameConfig) -> bool:
    """家計・民営企業の外貨預金が有効か（game.yaml の fx.foreign_deposits.enabled）。"""
    try:
        return bool(config.get("fx.foreign_deposits.enabled"))
    except KeyError:
        return False


def _read_trade_state(island: IslandState) -> dict[str, object] | None:
    """島の貿易状態を副作用なし（setdefault なし）で読む。"""
    state = island.ext.get("trade")
    return state if isinstance(state, dict) else None


def _read_fx(island: IslandState) -> dict[str, dict[str, list[int]]]:
    """島の外貨持ち高テーブルを副作用なし（setdefault なし）で読む。"""
    state = _read_trade_state(island)
    if state is None:
        return {}
    held = state.get("fx")
    return held if isinstance(held, dict) else {}


def value_of(island: IslandState, entity: str) -> int:
    """主体 entity が持つ全外貨の、今の為替レートでの自国通貨評価額合計。"""
    held = _read_fx(island).get(entity)
    if not held:
        return 0
    total = 0
    for key, (amount, _) in held.items():
        if amount > 0:
            total += fxrates.to_own(island, int(key), amount)
    return total


def has_sellable_fx(island: IslandState, entity: str) -> bool:
    """主体 entity が自国通貨で 1 以上に換算される外貨を持っているか。"""
    held = _read_fx(island).get(entity)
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
    if debt.market_closed(island, config, turn):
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
    if (
        rec.get(co.DEFICIENCY)
        or arrears.total(island, name) > 0
        or arrears.total(island, name, arrears.TAX_ARREARS) > 0
        or any(x.arrears > 0 for x in banks.loans_by_borrower(island, name))
    ):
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

    - 自国通貨がバッファ ``buf`` を下回るとき: 買い手の有無が分からない非選択通貨の評価額には
      頼らず、不足額 ``buf - home_cash`` を値幅下端で換算した分だけ ``pick`` を売り戻す
      （生活費・運転資金の確保）。
    - 自国通貨がバッファ以上のとき: 目標評価額に届かなければ ``step_basis`` と余剰資金の範囲で
      値幅の上端換算にて買い増し、既に目標以上なら為替上昇による評価増でも売り戻さず
      ``have`` を保つ。
    """
    home_cash = funds.available(island, Payer(entity))
    fx_total = value_of(island, entity)
    have = fxmoney.holding(island, entity, pick)
    reference = fxrates.rate(island, pick)

    if home_cash < buf:
        short_own = buf - home_cash
        low = max(1, auction.band(reference, width)[0])
        sell_fx = min(have, -(-short_own * BASIS // low))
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


def non_pick_holdings(island: IslandState, pick: int) -> set[int]:
    """家計または民営企業が保有している選択通貨 pick 以外の外貨通貨 ID 集合を返す。"""
    out: set[int] = set()
    for entity, held in _read_fx(island).items():
        if not (entity.startswith("hh:") or co.is_firm(entity)):
            continue
        for key, (amount, _) in held.items():
            if amount > 0:
                cur = int(key)
                if cur != pick:
                    out.add(cur)
    return out


def active_pick(
    world: WorldState,
    defs: Defs,
    config: GameConfig,
    island: IslandState,
    turn: int,
) -> tuple[int | None, float]:
    """外貨預金が動き得る逃避先通貨と強度を返す（無効・銀行不在なら (None, 0.0)）。"""
    if not enabled(config):
        return None, 0.0
    if not banks.active_banks(island):
        return None, 0.0
    pick, intensity = pick_currency(world, defs, config, island, turn)
    if pick is None or intensity <= 0.0:
        return None, 0.0
    return pick, intensity


def needs_for_pick(
    island: IslandState,
    defs: Defs,
    config: GameConfig,
    pick: int,
    intensity: float,
    turn: int,
    width: int,
) -> dict[str, int]:
    """選択通貨 pick について、その時点の最新の手元資金から家計・民営企業の目標外貨額を算出する。"""
    if not enabled(config) or intensity <= 0.0 or not banks.active_banks(island):
        return {}
    settings = config.get("fx.foreign_deposits")
    hh_ratio = to_basis(float(settings["household_share"]) * intensity)
    firm_ratio = to_basis(float(settings["firm_share"]) * intensity)
    step_basis = to_basis(float(settings["step"]))
    out: dict[str, int] = {}

    if hh_ratio > 0:
        for layer in HOUSEHOLD_LAYERS:
            h = island.economy.households.get(layer)
            if h is None or h.get("persons", 0) <= 0:
                continue
            entity = household(layer)
            buf = _household_buffer(island, defs, config, layer)
            want = _entity_want(island, entity, pick, hh_ratio, step_basis, buf, width)
            if want > 0:
                out[entity] = want

    if firm_ratio > 0:
        for key in sorted(island.economy.firms, key=int):
            number = int(key)
            buf = _firm_buffer(island, defs, config, number, turn)
            if buf is None:
                continue
            entity = co.entity(number)
            want = _entity_want(island, entity, pick, firm_ratio, step_basis, buf, width)
            if want > 0:
                out[entity] = want

    return out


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
    pick, intensity = active_pick(world, defs, config, island, turn)
    if pick is None:
        return {}
    return {
        entity: {pick: want}
        for entity, want in needs_for_pick(
            island, defs, config, pick, intensity, turn, width
        ).items()
    }


def _split_capped(
    amount: int,
    weights: dict[str, int],
    caps: dict[str, int],
    rotate: int,
) -> list[tuple[str, int]]:
    """amount を weights の比率で配分しつつ、各受取人の上限 caps[k] を超えた分を残りの受取人へ
    再配分する。"""
    total_cap = sum(v for v in caps.values() if v > 0)
    if amount <= 0 or total_cap <= 0:
        return []
    if amount >= total_cap:
        return [(k, caps[k]) for k in sorted(caps) if caps[k] > 0]
    alloc = {k: 0 for k in weights}
    active = {k: v for k, v in weights.items() if v > 0 and caps.get(k, 0) > 0}
    rem = amount
    while rem > 0 and active:
        overflow = 0
        for holder, qty in shares.split(rem, active, rotate):
            room = caps[holder] - alloc[holder]
            give = min(qty, room)
            alloc[holder] += give
            overflow += qty - give
            if alloc[holder] >= caps[holder]:
                active.pop(holder, None)
        rem = overflow
    return [(k, alloc[k]) for k in sorted(alloc) if alloc[k] > 0]


def _pay_stage(
    island: IslandState,
    rem_by_cur: dict[int, int],
    owed: dict[str, int],
    kind: str,
    dest_fn: Callable[[str], str],
    rotate: int,
    prior_alloc: dict[str, dict[int, int]] | None = None,
) -> list[list[object]]:
    """1 つの優先順位ステージ（未払い賃金・税・担保割れ不足）の債権 owed を、
    過払い 0 の範囲で複数通貨残高 rem_by_cur から配分し、
    [[通貨, 帰属先, 額, 仕訳種別], ...] を返す。

    - ``prior_alloc``（最終受取先 → 通貨 → 既配分累積数量）を引き継ぎ、同一受取先・同一通貨に
      複数ステージが跨る場合（例: 税と破綻行の担保割れ不足がともに政府宛て）でも累積評価額が
      債権合計を超えないよう増分評価額で判定する。
    - Pass 0: 単一通貨で全受取人の債権を過払い 0（増分評価額がちょうど残債と一致）で一括完済
      できるなら、小額通貨を後段に残すため高レート通貨から優先して完済する。
    - Pass 1: 高レート降順で、各受取人の累積評価額増分が債権額を超えない範囲を充当する。
    - どの残存通貨の最小単位でも残債を超えてしまう端は配分せずに残し、呼び出し元が
      未配分として清算後の孤児回収（hh:owners → hh:general → gov）へ委ねる。
    """
    if not any(v > 0 for v in owed.values()):
        return []
    rates = {cur_id: max(1, fxrates.rate(island, cur_id)) for cur_id in rem_by_cur}
    cum_alloc: dict[str, dict[int, int]] = prior_alloc if prior_alloc is not None else {}
    stage_alloc: dict[str, dict[int, int]] = {}

    def _cum_qty(holder: str, cur_id: int) -> int:
        return cum_alloc.get(dest_fn(holder), {}).get(cur_id, 0)

    def _give(holder: str, cur_id: int, add_qty: int) -> None:
        if add_qty <= 0:
            return
        dest = dest_fn(holder)
        cum_per_cur = cum_alloc.setdefault(dest, {})
        prev_cum = cum_per_cur.get(cur_id, 0)
        prev_eval = fxrates.to_own(island, cur_id, prev_cum)
        new_cum = prev_cum + add_qty
        new_eval = fxrates.to_own(island, cur_id, new_cum)
        cum_per_cur[cur_id] = new_cum
        per_cur = stage_alloc.setdefault(holder, {})
        per_cur[cur_id] = per_cur.get(cur_id, 0) + add_qty
        rem_by_cur[cur_id] -= add_qty
        left = max(0, owed.get(holder, 0) - (new_eval - prev_eval))
        if left > 0:
            owed[holder] = left
        else:
            owed.pop(holder, None)

    cur_desc = sorted((c for c, r in rem_by_cur.items() if r > 0), key=lambda c: (-rates[c], c))

    # Pass 0: 単一通貨で全受取人の債権を過払い 0（増分評価額が残債と一致）で一括完済できる通貨
    pos = {k: v for k, v in owed.items() if v > 0}
    for cur_id in cur_desc:
        rate = rates[cur_id]
        need: dict[str, int] = {}
        exact = True
        for holder, v in pos.items():
            prev_qty = _cum_qty(holder, cur_id)
            prev_eval = fxrates.to_own(island, cur_id, prev_qty)
            target_eval = prev_eval + v
            need_total = -(-target_eval * BASIS // rate)
            if fxrates.to_own(island, cur_id, need_total) != target_eval:
                exact = False
                break
            need[holder] = need_total - prev_qty
        if exact and sum(need.values()) <= rem_by_cur[cur_id]:
            for holder in sorted(need):
                _give(holder, cur_id, need[holder])
            break

    # Pass 1: 高レート降順で過払い 0（各受取人の累積評価額増分 <= 債権額）の範囲を充当
    for cur_id in cur_desc:
        rate = rates[cur_id]
        while True:
            rem = rem_by_cur.get(cur_id, 0)
            pos = {k: v for k, v in owed.items() if v > 0}
            if rem <= 0 or not pos:
                break
            if rate >= BASIS:
                caps: dict[str, int] = {}
                for holder, v in pos.items():
                    prev_qty = _cum_qty(holder, cur_id)
                    prev_eval = fxrates.to_own(island, cur_id, prev_qty)
                    max_total = ((prev_eval + v + 1) * BASIS - 1) // rate
                    add_cap = max(0, max_total - prev_qty)
                    if add_cap > 0:
                        caps[holder] = add_cap
                if not caps:
                    break
                weights = {k: pos[k] for k in caps}
                given_any = False
                for holder, qty in _split_capped(rem, weights, caps, rotate):
                    if qty > 0:
                        _give(holder, cur_id, qty)
                        given_any = True
                if not given_any:
                    break
            else:
                eligible: dict[str, int] = {}
                for holder, v in pos.items():
                    prev_qty = _cum_qty(holder, cur_id)
                    prev_eval = fxrates.to_own(island, cur_id, prev_qty)
                    max_delta = min(v, fxrates.to_own(island, cur_id, prev_qty + rem) - prev_eval)
                    if max_delta > 0:
                        eligible[holder] = max_delta
                if not eligible:
                    break
                avail_own = max(fxrates.to_own(island, cur_id, rem), max(eligible.values()))
                given_any = False
                for holder, own_alloc in _split_capped(avail_own, eligible, eligible, rotate):
                    rem_now = rem_by_cur[cur_id]
                    prev_qty = _cum_qty(holder, cur_id)
                    prev_eval = fxrates.to_own(island, cur_id, prev_qty)
                    need_total = -(-(prev_eval + own_alloc) * BASIS // rate)
                    add_qty = need_total - prev_qty
                    if add_qty > rem_now:
                        max_delta = fxrates.to_own(island, cur_id, prev_qty + rem_now) - prev_eval
                        if max_delta <= 0:
                            continue
                        need_total = -(-(prev_eval + max_delta) * BASIS // rate)
                        add_qty = need_total - prev_qty
                    if add_qty > 0:
                        _give(holder, cur_id, add_qty)
                        given_any = True
                if not given_any:
                    break

    out: list[list[object]] = []
    for cur_id in sorted(rem_by_cur):
        for holder in sorted(stage_alloc):
            qty = stage_alloc[holder].get(cur_id, 0)
            if qty > 0:
                out.append([cur_id, dest_fn(holder), qty, kind])
    return out


def _allocate_fx_entries(
    island: IslandState,
    currencies: list[tuple[int, int]],
    wages_owed: dict[str, int],
    tax_owed: list[int],
    deficiency_owed: dict[str, int],
    shareholders: dict[str, int],
    rotate: int,
) -> list[list[object]]:
    """外貨残高 [(通貨, 額)] を全通貨横断で既存の清算順
    （未払い賃金 → 未払いの税 → 担保割れの不足 → 株主）に沿って過払い 0 で配分した
    [[通貨, 帰属先, 額, 仕訳種別], ...] を返す。
    同一受取先・通貨への累積配分量をステージ横断で引き継ぎ、先の順位に未弁済が残る場合は
    下の順位へ渡さず打ち切り、払えない端は未配分として清算後の孤児回収へ残す。"""
    rem_by_cur: dict[int, int] = {}
    for cur_id, amount in currencies:
        if amount > 0:
            rem_by_cur[cur_id] = rem_by_cur.get(cur_id, 0) + amount
    if not rem_by_cur:
        return []

    prior_alloc: dict[str, dict[int, int]] = {}
    out: list[list[object]] = []
    # 1. 未払い賃金
    out.extend(
        _pay_stage(
            island, rem_by_cur, wages_owed, "wage_arrears_paid", lambda k: k, rotate, prior_alloc
        )
    )
    if any(v > 0 for v in wages_owed.values()):
        return out

    # 2. 未払いの税
    if tax_owed[0] > 0:
        tax_map = {ledger.GOV: tax_owed[0]}
        out.extend(
            _pay_stage(
                island, rem_by_cur, tax_map, "tax_arrears_paid", lambda k: k, rotate, prior_alloc
            )
        )
        tax_owed[0] = tax_map.get(ledger.GOV, 0)
    if tax_owed[0] > 0:
        return out

    # 3. 担保割れの不足（貸し手銀行。破綻済み銀行の分は最終受取人である政府へ合算して判定）
    def_by_dest: dict[str, int] = {}
    banks_by_dest: dict[str, list[str]] = {}
    for bank in sorted(deficiency_owed):
        amt = deficiency_owed[bank]
        if amt > 0:
            dest = ledger.GOV if banks.is_failed(island, bank) else bank
            def_by_dest[dest] = def_by_dest.get(dest, 0) + amt
            banks_by_dest.setdefault(dest, []).append(bank)
    orig_def_by_dest = dict(def_by_dest)
    out.extend(
        _pay_stage(
            island,
            rem_by_cur,
            def_by_dest,
            "foreclosure_recovery",
            lambda k: k,
            rotate,
            prior_alloc,
        )
    )
    for dest, orig_amt in orig_def_by_dest.items():
        paid = orig_amt - def_by_dest.get(dest, 0)
        for bank in banks_by_dest[dest]:
            owed = deficiency_owed.get(bank, 0)
            used = min(owed, paid)
            paid -= used
            left = owed - used
            if left > 0:
                deficiency_owed[bank] = left
            else:
                deficiency_owed.pop(bank, None)
    if any(v > 0 for v in def_by_dest.values()):
        return out

    # 4. 全債権完済後の残余を株主の名簿の株数割合で帰属
    table = {k: v for k, v in shareholders.items() if v > 0}
    if not table:
        table = {ledger.GOV: 1}
    for cur_id in sorted(c for c, r in rem_by_cur.items() if r > 0):
        rem = rem_by_cur[cur_id]
        for holder, qty in shares.split(rem, table, rotate):
            if qty > 0:
                out.append([cur_id, holder, qty, "equity_return"])
        rem_by_cur[cur_id] = 0
    return out


def plan_liquidation(
    island: IslandState,
    number: int,
    claims: dict[str, object],
    deficiency: dict[str, int] | None,
    rotate: int,
) -> None:
    """消滅する民営企業 number の残余外貨の帰属を、企業と株を消す直前に確定して記録する。

    既存の弁済・株主分配の順（未払い賃金 → 未払いの税 → 担保割れの不足 → 株主名簿）に従う。
    同じターンに先に清算された別企業の帰属先がこの企業を指している場合も、親の保有分と子からの
    移管分を通貨ごとに合算して弁済・分配を決め、元口座ごとの移管計画へ記録する。保有外貨も
    連鎖対象もなければ何も書き込まない。
    """
    name = co.entity(number)
    raw_held = _read_fx(island).get(name) or {}
    source_by_cur: dict[int, dict[str, int]] = {}
    for key, (amount, _) in sorted(raw_held.items(), key=lambda kv: int(kv[0])):
        amt = int(amount)
        if amt > 0:
            source_by_cur.setdefault(int(key), {})[name] = amt

    trade_state = _read_trade_state(island)
    existing_plans = trade_state.get(LIQUIDATION) if trade_state is not None else None
    incoming_srcs: list[str] = []
    keep_entries: dict[str, list[list[object]]] = {}
    if isinstance(existing_plans, dict):
        for src in sorted(existing_plans):
            if src == name:
                continue
            entries = existing_plans[src]
            if not any(entry[1] == name for entry in entries):
                continue
            incoming_srcs.append(src)
            kept: list[list[object]] = []
            for entry in entries:
                if entry[1] != name:
                    kept.append(entry)
                    continue
                cur_id = int(entry[0])
                qty = int(entry[2])
                if qty > 0:
                    per_src = source_by_cur.setdefault(cur_id, {})
                    per_src[src] = per_src.get(src, 0) + qty
            keep_entries[src] = kept

    if not source_by_cur and not incoming_srcs:
        return

    raw_wages = claims.get(arrears.WAGES)
    wages_owed = (
        {str(k): int(v) for k, v in raw_wages.items() if int(v) > 0}
        if isinstance(raw_wages, dict)
        else {}
    )
    raw_tax = claims.get(arrears.TAXES, 0)
    tax_owed = [int(raw_tax) if isinstance(raw_tax, int) and raw_tax > 0 else 0]
    deficiency_owed = (
        {str(k): int(v) for k, v in deficiency.items() if int(v) > 0}
        if isinstance(deficiency, dict)
        else {}
    )
    shareholders = shares.holders(island, number)

    orig_claims: dict[tuple[str, str], int] = {}
    for h_key, amt in wages_owed.items():
        orig_claims[("wage_arrears_paid", h_key)] = amt
    if tax_owed[0] > 0:
        orig_claims[("tax_arrears_paid", ledger.GOV)] = tax_owed[0]
    for bank in sorted(deficiency_owed):
        amt = deficiency_owed[bank]
        if amt > 0:
            dest_b = ledger.GOV if banks.is_failed(island, bank) else bank
            key_def = ("foreclosure_recovery", dest_b)
            orig_claims[key_def] = orig_claims.get(key_def, 0) + amt

    combined = [
        (cur_id, sum(per_src.values()))
        for cur_id, per_src in sorted(source_by_cur.items())
        if sum(per_src.values()) > 0
    ]
    allocated = (
        _allocate_fx_entries(
            island, combined, wages_owed, tax_owed, deficiency_owed, shareholders, rotate
        )
        if combined
        else []
    )

    assigned: dict[str, list[list[object]]] = {}
    for entry in allocated:
        cur_id = int(entry[0])
        dest = str(entry[1])
        need = int(entry[2])
        kind = str(entry[3])
        per_src = source_by_cur.get(cur_id, {})
        acct_order = ([name] if name in per_src else []) + sorted(s for s in per_src if s != name)
        claim_owed = orig_claims.get((kind, dest))
        for acct in acct_order:
            avail = per_src.get(acct, 0)
            if avail <= 0 or need <= 0:
                continue
            take = min(avail, need)
            per_src[acct] = avail - take
            need -= take
            if claim_owed is not None:
                rec: list[object] = [
                    cur_id,
                    dest,
                    take,
                    kind,
                    name,
                    f"{name}:{kind}:{dest}",
                    claim_owed,
                ]
            else:
                rec = [cur_id, dest, take, kind, name]
            assigned.setdefault(acct, []).append(rec)

    if not assigned and not incoming_srcs:
        return
    plans = island_state(island).setdefault(LIQUIDATION, {})
    if assigned.get(name):
        plans[name] = assigned[name]
    for src in incoming_srcs:
        merged = keep_entries[src] + assigned.get(src, [])
        if merged:
            plans[src] = merged
        else:
            plans.pop(src, None)
    if not plans:
        state_now = _read_trade_state(island)
        if state_now is not None:
            state_now.pop(LIQUIDATION, None)


def _fallback_household(island: IslandState, prefer_owners: bool = False) -> str:
    if prefer_owners and (island.economy.households.get(OWNERS) or {}).get("persons", 0) > 0:
        return household(OWNERS)
    if (island.economy.households.get(GENERAL) or {}).get("persons", 0) > 0:
        return household(GENERAL)
    return ledger.GOV


def _resolve_target(world: WorldState, island: IslandState, dest: str) -> tuple[int, str]:
    parsed = abroad.parse_holder(dest)
    if parsed is not None:
        if parsed[0] in world.islands:
            return parsed
        return (island.id, _fallback_household(island, prefer_owners=True))
    if ledger.is_bank(dest):
        if banks.is_failed(island, dest):
            return (island.id, ledger.GOV)
        return (island.id, dest)
    if dest.startswith("hh:"):
        layer = hh.layer_of(dest)
        rec = island.economy.households.get(layer) if layer is not None else None
        if rec is None or rec.get("persons", 0) <= 0:
            return (island.id, _fallback_household(island, prefer_owners=False))
        return (island.id, dest)
    if co.is_firm(dest):
        if str(co.number_of(dest)) not in island.economy.firms:
            return (island.id, _fallback_household(island, prefer_owners=True))
        return (island.id, dest)
    return (island.id, dest)


_LIQUIDATION_STAGE_ORDER = (
    "wage_arrears_paid",
    "tax_arrears_paid",
    "foreclosure_recovery",
    "equity_return",
)


def _transfer_liquidation_fx(
    world: WorldState,
    island: IslandState,
    src_entity: str,
    cur_id: int,
    target: tuple[int, str],
    move: int,
    kind: str,
) -> None:
    if move <= 0 or target == (island.id, src_entity):
        return
    if kind == "foreclosure_recovery" and target[0] == island.id and ledger.is_bank(target[1]):
        book_val = 0
    else:
        book_val = fxmoney.cost_of(island, src_entity, cur_id, move)
    fxmoney.transfer(
        world,
        cur_id,
        (island.id, src_entity),
        target,
        move,
        kind,
        book_val,
    )


def cleanup_orphans(world: WorldState, island: IslandState, config: GameConfig) -> None:
    """清算済み企業の残余外貨を移管し、孤児外貨や 0 人家計層の外貨を整合回収する（為替の段冒頭）。

    - 清算時に ``plan_liquidation`` が確定した帰属計画（未払い賃金 → 未払いの税 → 担保割れの不足 →
      株主）に従い、残余外貨を移管する（途中 OFF 後も整合を保つ）。
    - 計画作成後に貸し手銀行の破綻や家計層の消滅で複数の弁済先が同一の最終受取先（政府など）へ
      合流した場合も、移管時点で累積評価額が債権合計を超えない範囲に抑え、減額が生じた清算では
      下位の順位や株主分配へ渡さず残余を孤児回収へ委ねる。
    - 計画外または減額後に消滅済み民営企業 ``firm:<番号>`` に残った外貨があれば、資本家階級
      （不在なら一般層や政府）へ ``equity_return`` で引き継ぐ。
    - 外貨預金が有効なとき、存在しないまたは人数 0 の家計層 ``hh:<層>`` に残った外貨は
      ``hh:general``（不在なら ``gov``）へ ``layer_transfer`` で引き継ぐ。
    """
    state = _read_trade_state(island)
    plans = state.get(LIQUIDATION) if state is not None else None
    if isinstance(plans, dict) and plans:
        # (origin_name) ごとに集約してステージ順に処理する（旧 4 要素形式とも互換）
        by_origin: dict[str, list[tuple[str, int, str, int, str, str | None, int | None]]] = {}
        for entity in sorted(list(plans)):
            entries = plans.pop(entity, [])
            for entry in entries:
                if not isinstance(entry, (list, tuple)) or len(entry) < 4:
                    continue
                cur_id = int(entry[0])
                dest = str(entry[1])
                plan_amt = int(entry[2])
                kind = str(entry[3])
                if plan_amt <= 0 or cur_id not in world.islands:
                    continue
                origin = str(entry[4]) if len(entry) >= 5 and entry[4] is not None else entity
                claim_key = str(entry[5]) if len(entry) >= 7 and entry[5] is not None else None
                claim_owed = int(entry[6]) if len(entry) >= 7 and entry[6] is not None else None
                by_origin.setdefault(origin, []).append(
                    (entity, cur_id, dest, plan_amt, kind, claim_key, claim_owed)
                )

        for origin in sorted(by_origin):
            origin_items = by_origin[origin]
            paid_qty: dict[tuple[int, str], dict[int, int]] = {}
            paid_eval: dict[tuple[int, str], int] = {}
            cap_by_target: dict[tuple[int, str], int] = {}
            seen_claims: set[str] = set()
            truncated = False

            extra_kinds = sorted(
                {it[4] for it in origin_items if it[4] not in _LIQUIDATION_STAGE_ORDER}
            )
            for stage_kind in (*_LIQUIDATION_STAGE_ORDER, *extra_kinds):
                if truncated:
                    break
                stage_items = [it for it in origin_items if it[4] == stage_kind]
                if not stage_items:
                    continue
                if stage_kind == "equity_return":
                    for src_ent, cur_id, dest, plan_amt, kind, _, _ in stage_items:
                        move = min(plan_amt, fxmoney.holding(island, src_ent, cur_id))
                        if move <= 0:
                            continue
                        target = _resolve_target(world, island, dest)
                        _transfer_liquidation_fx(world, island, src_ent, cur_id, target, move, kind)
                    continue

                # 弁済ステージ: 最終受取先ごとにユニークな債権額を上限へ加算し、
                # (target, cur_id) で合算判定する
                grouped: dict[tuple[tuple[int, str], int], dict[str, int]] = {}
                for src_ent, cur_id, dest, plan_amt, _, claim_key, claim_owed in stage_items:
                    target = _resolve_target(world, island, dest)
                    if (
                        claim_key is not None
                        and claim_owed is not None
                        and claim_key not in seen_claims
                    ):
                        seen_claims.add(claim_key)
                        cap_by_target[target] = cap_by_target.get(target, 0) + claim_owed
                    if target == (island.id, src_ent):
                        continue
                    per_src = grouped.setdefault((target, cur_id), {})
                    per_src[src_ent] = per_src.get(src_ent, 0) + plan_amt

                ordered_groups = sorted(
                    grouped,
                    key=lambda key: (key[0], -max(1, fxrates.rate(island, key[1])), key[1]),
                )
                for target, cur_id in ordered_groups:
                    per_src = grouped[(target, cur_id)]
                    avail_by_src: list[tuple[str, int]] = []
                    group_avail = 0
                    for src_ent in sorted(per_src):
                        av = min(per_src[src_ent], fxmoney.holding(island, src_ent, cur_id))
                        if av > 0:
                            avail_by_src.append((src_ent, av))
                            group_avail += av
                    if group_avail <= 0:
                        continue

                    prev_qty = paid_qty.setdefault(target, {}).get(cur_id, 0)
                    prev_eval = fxrates.to_own(island, cur_id, prev_qty)
                    if target in cap_by_target:
                        rem_cap = max(0, cap_by_target[target] - paid_eval.get(target, 0))
                        rate = max(1, fxrates.rate(island, cur_id))
                        max_total = ((prev_eval + rem_cap + 1) * BASIS - 1) // rate
                        cap_total = min(prev_qty + group_avail, max_total)
                        if cap_total < prev_qty + group_avail:
                            best_eval = fxrates.to_own(island, cur_id, cap_total)
                            if best_eval <= prev_eval:
                                allow = 0
                            else:
                                min_total = max(prev_qty, -(-best_eval * BASIS // rate))
                                allow = max(0, min(cap_total, min_total) - prev_qty)
                            truncated = True
                        else:
                            allow = group_avail
                    else:
                        allow = group_avail

                    moved = 0
                    need_move = allow
                    for src_ent, av in avail_by_src:
                        if need_move <= 0:
                            break
                        take = min(av, need_move)
                        _transfer_liquidation_fx(
                            world, island, src_ent, cur_id, target, take, stage_kind
                        )
                        moved += take
                        need_move -= take
                    if moved > 0:
                        new_qty = prev_qty + moved
                        paid_qty[target][cur_id] = new_qty
                        paid_eval[target] = paid_eval.get(target, 0) + (
                            fxrates.to_own(island, cur_id, new_qty) - prev_eval
                        )
                    if moved < group_avail:
                        truncated = True

        if not plans and state is not None:
            state.pop(LIQUIDATION, None)

    held_table = _read_fx(island)
    if not held_table:
        return
    is_on = enabled(config)
    hh_dest = _fallback_household(island, prefer_owners=False)
    firm_dest = _fallback_household(island, prefer_owners=True)

    for entity in sorted(list(held_table)):
        dest_ent: str | None = None
        kind = ""
        if co.is_firm(entity):
            if str(co.number_of(entity)) not in island.economy.firms:
                dest_ent, kind = firm_dest, "equity_return"
        elif is_on and entity.startswith("hh:"):
            layer = hh.layer_of(entity)
            if layer is None:
                continue
            rec = island.economy.households.get(layer)
            if rec is None or rec.get("persons", 0) <= 0:
                if entity != hh_dest:
                    dest_ent, kind = hh_dest, "layer_transfer"
        if dest_ent is None:
            continue
        for key, (amount, book_val) in sorted(list(held_table.get(entity, {}).items())):
            if amount <= 0 or int(key) not in world.islands:
                continue
            fxmoney.transfer(
                world,
                int(key),
                (island.id, entity),
                (island.id, dest_ent),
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
    for entity in _read_fx(island):
        if entity.startswith("hh:"):
            hh_total += value_of(island, entity)
        elif co.is_firm(entity):
            firm_total += value_of(island, entity)
    island.stats[STAT_HOUSEHOLDS] = hh_total
    island.stats[STAT_FIRMS] = firm_total
