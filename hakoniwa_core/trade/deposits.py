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
  ターン為替市場での売却を待つ。待っても売れ残った外貨は、企業と株を消す直前に元の債権一覧
  （未払い賃金・未払いの税・担保割れの不足）と株主名簿だけを記録し、次の為替の段の冒頭
  （``cleanup_orphans``）で移管時点の最終受取先を解決・合流したうえで既存の清算順
  （未払い賃金 → 未払いの税 → 担保割れの不足 → 株主名簿の株数割合）により 1 回だけ配分・移管する。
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
# island.ext["trade"]: 清算済み企業 → {wages, tax, deficiency, shareholders, rotate}
LIQUIDATION = "fx_liquidation"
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
            dest = ledger.GOV if (ledger.is_bank(bank) and banks.is_failed(island, bank)) else bank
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
    """消滅する民営企業 number の元債権と株主名簿を、企業と株を消す直前に記録する。

    解散時点では配分を確定せず、元の債権一覧（未払い賃金・未払いの税・担保割れの不足）と
    株主名簿のみを保存し、次の為替の段の冒頭（``cleanup_orphans``）で移管時点の最終受取先を
    解決・合流したうえで ``_allocate_fx_entries`` により 1 回だけ配分・移管する。
    自身の保有外貨も、先に解散した別企業の株主名簿からの参照もなければ何も書き込まない。
    """
    name = co.entity(number)
    raw_held = _read_fx(island).get(name) or {}
    has_own_fx = any(int(amount) > 0 for amount, _ in raw_held.values())

    trade_state = _read_trade_state(island)
    existing_plans = trade_state.get(LIQUIDATION) if trade_state is not None else None
    referenced = False
    if isinstance(existing_plans, dict):
        for src, rec in existing_plans.items():
            if src == name or not isinstance(rec, dict):
                continue
            holders = rec.get("shareholders")
            if isinstance(holders, dict) and int(holders.get(name, 0)) > 0:
                referenced = True
                break

    if not has_own_fx and not referenced:
        return

    raw_wages = claims.get(arrears.WAGES)
    wages_owed = (
        {str(k): int(v) for k, v in raw_wages.items() if int(v) > 0}
        if isinstance(raw_wages, dict)
        else {}
    )
    raw_tax = claims.get(arrears.TAXES, 0)
    tax_owed = int(raw_tax) if isinstance(raw_tax, int) and raw_tax > 0 else 0
    deficiency_owed = (
        {str(k): int(v) for k, v in deficiency.items() if int(v) > 0}
        if isinstance(deficiency, dict)
        else {}
    )
    shareholders = {str(k): int(v) for k, v in shares.holders(island, number).items() if int(v) > 0}

    plans = island_state(island).setdefault(LIQUIDATION, {})
    plans[name] = {
        "wages": wages_owed,
        "tax": tax_owed,
        "deficiency": deficiency_owed,
        "shareholders": shareholders,
        "rotate": int(rotate),
    }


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


def _target_key(island: IslandState, target: tuple[int, str]) -> str:
    return target[1] if target[0] == island.id else abroad.holder_name(target[0], target[1])


def _resolve_dest_key(
    world: WorldState,
    island: IslandState,
    dest: str,
    remaining_pending: set[str],
    target_by_key: dict[str, tuple[int, str]],
    *,
    allow_pending: bool = False,
) -> str:
    """移管時点の最終受取先を解決し、target_by_key へ登録したキーを返す。"""
    if allow_pending and dest in remaining_pending:
        target_by_key[dest] = (island.id, dest)
        return dest
    target = _resolve_target(world, island, dest)
    key = _target_key(island, target)
    target_by_key[key] = target
    return key


def _liquidation_order(pending: dict[str, dict[str, object]]) -> list[str]:
    """連鎖清算で子会社を親会社より先に処理する決定論的順序を返す。"""
    edges: dict[str, set[str]] = {name: set() for name in pending}
    indeg: dict[str, int] = {name: 0 for name in pending}
    for name, rec in pending.items():
        holders = rec.get("shareholders")
        if not isinstance(holders, dict):
            continue
        for holder, qty in holders.items():
            if int(qty) > 0 and holder in pending and holder != name and holder not in edges[name]:
                edges[name].add(holder)
                indeg[holder] += 1

    def _sort_key(ent: str) -> tuple[int, str]:
        return (co.number_of(ent) if co.is_firm(ent) else -1, ent)

    order: list[str] = []
    remaining = set(pending)
    while remaining:
        ready = sorted((n for n in remaining if indeg[n] == 0), key=_sort_key)
        node = ready[0] if ready else min(remaining, key=_sort_key)
        order.append(node)
        remaining.remove(node)
        for nxt in edges[node]:
            if nxt in remaining:
                indeg[nxt] -= 1
    return order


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

    - 解散時に ``plan_liquidation`` が保存した元債権一覧と株主名簿をもとに、移管時点の
      最終受取先（破綻済み銀行は政府、0 人家計層は代替層、消滅済み企業は資本家階級など）を
      先に解決・合流させたうえで ``_allocate_fx_entries`` により 1 回だけ配分・移管する
      （途中 OFF 後も整合を保つ）。
    - 同じターンに清算される親子企業がある場合は、子会社の株主帰属分を親会社の原資に合流させ、
      親会社側で合算のうえ最終受取先へ移管する。
    - 過払い防止で配分できない端や計画外の消滅済み民営企業 ``firm:<番号>`` に残った外貨は、
      資本家階級（不在なら一般層や政府）へ ``equity_return`` で引き継ぐ。
    - 外貨預金が有効なとき、存在しないまたは人数 0 の家計層 ``hh:<層>`` に残った外貨は
      ``hh:general``（不在なら ``gov``）へ ``layer_transfer`` で引き継ぐ。
    """
    state = _read_trade_state(island)
    plans = state.pop(LIQUIDATION, None) if state is not None else None
    if isinstance(plans, dict) and plans:
        pending: dict[str, dict[str, object]] = {
            str(name): rec for name, rec in plans.items() if isinstance(rec, dict)
        }
        pool: dict[str, dict[int, dict[str, int]]] = {}
        raw_fx = _read_fx(island)
        for name in pending:
            held = raw_fx.get(name) or {}
            for key, (amount, _) in sorted(held.items(), key=lambda kv: int(kv[0])):
                cur_id = int(key)
                amt = int(amount)
                if amt > 0 and cur_id in world.islands:
                    pool.setdefault(name, {}).setdefault(cur_id, {})[name] = amt

        remaining_pending = set(pending)
        for name in _liquidation_order(pending):
            remaining_pending.discard(name)
            source_by_cur = pool.get(name, {})
            combined = [
                (cur_id, sum(per_src.values()))
                for cur_id, per_src in sorted(source_by_cur.items())
                if sum(per_src.values()) > 0
            ]
            if not combined:
                continue

            rec = pending[name]
            target_by_key: dict[str, tuple[int, str]] = {}

            raw_wages = rec.get("wages")
            wages_owed: dict[str, int] = {}
            if isinstance(raw_wages, dict):
                for holder, amt in sorted(raw_wages.items()):
                    val = int(amt)
                    if val > 0:
                        dest_key = _resolve_dest_key(
                            world, island, str(holder), remaining_pending, target_by_key
                        )
                        wages_owed[dest_key] = wages_owed.get(dest_key, 0) + val

            raw_tax = rec.get("tax", 0)
            tax_val = int(raw_tax) if isinstance(raw_tax, int) and raw_tax > 0 else 0
            tax_owed = [tax_val]
            if tax_val > 0:
                target_by_key[ledger.GOV] = (island.id, ledger.GOV)

            raw_def = rec.get("deficiency")
            deficiency_owed: dict[str, int] = {}
            if isinstance(raw_def, dict):
                for bank, amt in sorted(raw_def.items()):
                    val = int(amt)
                    if val > 0:
                        dest_key = _resolve_dest_key(
                            world, island, str(bank), remaining_pending, target_by_key
                        )
                        deficiency_owed[dest_key] = deficiency_owed.get(dest_key, 0) + val

            raw_sh = rec.get("shareholders")
            shareholders: dict[str, int] = {}
            if isinstance(raw_sh, dict):
                for holder, qty in sorted(raw_sh.items()):
                    val = int(qty)
                    if val > 0:
                        dest_key = _resolve_dest_key(
                            world,
                            island,
                            str(holder),
                            remaining_pending,
                            target_by_key,
                            allow_pending=True,
                        )
                        shareholders[dest_key] = shareholders.get(dest_key, 0) + val

            raw_rot = rec.get("rotate", 0)
            rotate = int(raw_rot) if isinstance(raw_rot, int) else 0
            allocated = _allocate_fx_entries(
                island,
                combined,
                wages_owed,
                tax_owed,
                deficiency_owed,
                shareholders,
                rotate,
            )

            for entry in allocated:
                cur_id = int(entry[0])
                dest_key = str(entry[1])
                need = int(entry[2])
                kind = str(entry[3])
                per_src = source_by_cur.get(cur_id, {})
                acct_order = ([name] if name in per_src else []) + sorted(
                    s for s in per_src if s != name
                )
                for acct in acct_order:
                    avail = per_src.get(acct, 0)
                    if avail <= 0 or need <= 0:
                        continue
                    take = min(avail, need)
                    per_src[acct] = avail - take
                    need -= take
                    if dest_key in remaining_pending:
                        dst_per_src = pool.setdefault(dest_key, {}).setdefault(cur_id, {})
                        dst_per_src[acct] = dst_per_src.get(acct, 0) + take
                    else:
                        target = target_by_key.get(dest_key, (island.id, dest_key))
                        _transfer_liquidation_fx(world, island, acct, cur_id, target, take, kind)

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
