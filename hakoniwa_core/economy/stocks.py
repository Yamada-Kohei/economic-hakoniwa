"""株式市場の部品（設計書 16 株式市場。段 1 の 1b: 証券取引所・上場・月 1 回の売り買いの土台）。

- 証券取引所（SM-04・05）: 島に 1 つの施設（``stocks.facility``）。動いている月だけ、上場と
  売り買いがある。職員は直近の手数料の収入で賃金を払える人数まで雇う（下限は
  ``stocks.staff_floor``）。
- 上場（SM-06〜08）: 企業の記録に、上場したターン（``shares.LISTED``）と直近の値段（PRICE）を持つ。
  上場の条件は、融資の実績のある企業（タブ 5 FM-55）で、直近の連結の税引き後の利益の合計が黒字、
  純資産が「平均賃金 × 決めた人年」以上。上場をやめても株と株主は残る。
- 値踏み（SM-12）: 1 株あたりの直近の税引き後の利益（年）÷（預金の金利 + 求める上乗せ）。赤字や
  利益の小さい企業は、1 株あたりの純資産の決めた割合が下限。1b では上場の初めの値段の基準に使う
  （家計の注文は 1c）。
- 手数料（SM-10）: 取引所の売上に載せる。段 ``stocks`` は決算（accounts）の後なので、その月の統計
  （GDP）にはその月の帳簿に、取引所と払った企業の損益には次の月の決算に入れる（books.LATE）。

名簿（株主と株数）は economy/shares.py（1a）。段は modules/stocks。
"""

from __future__ import annotations

import math
from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger
from hakoniwa_core.config import GameConfig
from hakoniwa_core.defs import Defs
from hakoniwa_core.economy import (
    OWNERS,
    Payer,
    banks,
    books,
    entity_of,
    funds,
    household,
    is_stopped,
    shares,
)
from hakoniwa_core.economy import companies as co
from hakoniwa_core.i18n import gettext
from hakoniwa_core.state import OWNER_PRIVATE, Facility, IslandState
from hakoniwa_core.units import BASIS, part, to_basis

# 企業の記録（economy.firms）の欄。上場したターンは shares.LISTED
PRICE = "price"  # 直近の 1 株の値段（約定がなければ気配。次の月の基準の値段。SM-09）
EARNINGS = (
    "earnings"  # 直近の月ごとの連結の税引き後の利益（古い順。stocks.listing_profit_turns まで）
)
INSOLVENT = "insolvent_turns"  # 上場企業の債務超過の続いた月数（SM-08）
WANTS = "wants_listing"  # お金が要るので上場したい印（付けたターン。出資を集める順の 1d が付ける）
# economy.finance の欄: {"closed": 取引所が閉じたターン,
#   "license": 混合経済で民間の取引所を許した印}
STATE = "stocks"
CLOSED = "closed"
LICENSE = "license"
# 施設の economy の欄: 決算の後の段で入った売上と仕入れ（次の月の決算に入れる）は books.LATE
FEES = "fees"  # 取引所の直近の月ごとの手数料の収入（古い順、12 か月まで。雇う人数を決める）

TRADE_JOURNAL = "stock_trade"
FEE_JOURNAL = "stock_fee"


def enabled(config: GameConfig) -> bool:
    """株式市場の切り替え（SM-25）。"""
    return bool(config.get("stocks.enabled"))


def is_exchange(config: GameConfig, f: Facility) -> bool:
    return f.kind == config.get("stocks.facility")


def exchange(island: IslandState, config: GameConfig) -> Facility | None:
    """島の証券取引所（建っているもの。島に 1 つ）。"""
    found = [f for f in island.facilities if f.built and is_exchange(config, f)]
    return min(found, key=lambda f: f.id) if found else None


def is_market_regime(defs: Defs, island: IslandState) -> bool:
    """民営の企業のある経済体制か（計画経済の島には取引所も上場もない。SM-22）。"""
    regime = defs.regimes.get(island.regime.get("economy", ""), {})
    return regime.get("private_entry", "none") != "none"


def exchange_open(island: IslandState, defs: Defs, config: GameConfig, turn: int) -> bool:
    """取引所がこの月に動いているか（SM-05）: 建っていて、閉鎖の途中や差し押さえでなく、止められて
    おらず、職員がいる。"""
    if not enabled(config) or not is_market_regime(defs, island):
        return False
    f = exchange(island, config)
    if f is None or is_stopped(f) or fac.is_halted(f, turn):
        return False
    return f.workers > 0


def wage_of(island: IslandState, config: GameConfig) -> int:
    return island.economy.average_wage or config.get("labor.initial_wage")


def listed(island: IslandState) -> list[int]:
    """上場している民営の企業の番号（番号の順）。"""
    return sorted(
        int(key)
        for key, rec in island.economy.firms.items()
        if rec[co.OWNER] == OWNER_PRIVATE and shares.is_listed(rec)
    )


def market_cap(island: IslandState, number: int) -> int:
    """上場企業の時価総額（直近の値段 × 出した株）。"""
    rec = co.record(island, number)
    if rec is None:
        return 0
    return rec.get(PRICE, 0) * shares.issued(rec)


def total_cap(island: IslandState) -> int:
    return sum(market_cap(island, number) for number in listed(island))


def record_fees(f: Facility, amount: int) -> None:
    """取引所のこの月の手数料の収入を記録に足す（直近 12 か月）。"""
    f.economy[FEES] = [*f.economy.get(FEES, []), amount][-12:]


def staff_wanted(island: IslandState, config: GameConfig, defs: Defs, f: Facility) -> int:
    """取引所が雇いたい職員の数: 直近の手数料の収入（月の平均）で賃金を払える人数。定義の人数まで、
    下限は定義の人数の stocks.staff_floor（売買の手数料と上場の料金で働き手を雇う。SM-04。銀行が
    預金と融資の大きさに合わせて雇うのと同じ考え）。"""
    need = fac.workers_of(defs, f)
    if need <= 0 or is_stopped(f):
        return 0
    full = fac.labor_cost(defs, config, f.kind, f.economy.get("wage") or wage_of(island, config), f)
    fees = f.economy.get(FEES) or []
    income = sum(fees) / len(fees) if fees else 0.0
    share = max(config.get("stocks.staff_floor"), min(1.0, income / max(1, full)))
    return max(1, min(need, math.ceil(need * share)))


# --- 値踏みと上場の条件 ---------------------------------------------------------------


def deposit_rate(island: IslandState) -> float:
    """預金の年の金利（銀行の預金の大きさで重みを付けた平均。銀行がなければ政策の預金金利）。"""
    total = weighted = 0
    for bank in banks.bank_list(island):
        amount = max(0, banks.deposits_of(island, bank))
        total += amount
        weighted += amount * banks.deposit_rate_of(island, bank)
    if total <= 0:
        return island.policy.deposit_rate / BASIS
    return weighted / total / BASIS


def annual_earnings(rec: dict[str, Any]) -> float:
    """直近の連結の税引き後の利益を年に直した額（記録が 12 か月に満たなければ、ある月数分から）。"""
    earned = rec.get(EARNINGS) or []
    return sum(earned) * 12 / len(earned) if earned else 0.0


def base_premium(config: GameConfig) -> float:
    """上場の初めの値段の基準に使う上乗せ（層ごとの上乗せの平均）。"""
    table = config.get("stocks.premium")
    return sum(table.values()) / len(table)


def fair_value(
    island: IslandState, config: GameConfig, number: int, premium: float, worth: int
) -> int:
    """1 株の値踏み（SM-12）: 1 株あたりの年の税引き後の利益 ÷（預金の金利 + premium）。下限は
    1 株あたりの純資産 worth の stocks.asset_floor。少なくとも 1。"""
    rec = co.record(island, number)
    if rec is None:
        return 1
    count = max(1, shares.issued(rec))
    rate = deposit_rate(island) + premium
    earned = annual_earnings(rec)
    by_profit = earned / rate / count if rate > 0 and earned > 0 else 0.0
    floor = config.get("stocks.asset_floor") * max(0, worth) / count
    return max(1, int(max(by_profit, floor)))


def meets_listing(
    island: IslandState, config: GameConfig, number: int, turn: int, worth: int
) -> bool:
    """上場の条件（取引所の審査。SM-06）を満たす、まだ上場していない民営の企業か。"""
    rec = co.record(island, number)
    if rec is None or rec[co.OWNER] != OWNER_PRIVATE or shares.is_listed(rec):
        return False
    if shares.issued(rec) <= 0 or not co.established(island, config, number, turn):
        return False
    if worth < shares.issued(rec):
        return False  # 1 株の純資産が 1 に満たない（値段を付けられない。株をまとめる道は後の段）
    if not any(f.built for f in co.members(island, number)):
        return False
    months = config.get("stocks.listing_profit_turns")
    earned = rec.get(EARNINGS) or []
    if len(earned) < months or sum(earned[-months:]) <= 0:
        return False
    return worth >= wage_of(island, config) * 12 * config.get("stocks.listing_wage_years")


def candidates(island: IslandState, config: GameConfig, turn: int) -> list[int]:
    """上場の条件を満たす企業（純資産の大きい順、同じなら番号の順）。"""
    worths = co.net_worths(island)
    found = [n for n in sorted(worths) if meets_listing(island, config, n, turn, worths[n])]
    return sorted(found, key=lambda n: (-worths[n], n))


def record_earnings(island: IslandState, config: GameConfig) -> None:
    """民営の企業のこの月の連結の税引き後の利益を記録に足す（企業の資金の段の後に呼ぶ）。"""
    keep = max(12, config.get("stocks.listing_profit_turns"))
    for rec in island.economy.firms.values():
        if rec[co.OWNER] != OWNER_PRIVATE or "profit" not in rec:
            continue
        earned = rec["profit"] - rec.get("tax", 0)
        rec[EARNINGS] = [*rec.get(EARNINGS, []), earned][-keep:]


def delist(rec: dict[str, Any]) -> None:
    """上場をやめる（SM-08）。株と株主は残り、非上場の扱いに戻る。"""
    for key in (shares.LISTED, PRICE, INSOLVENT, WANTS):
        rec.pop(key, None)


# --- 手数料 ---------------------------------------------------------------------------


def _late(f: Facility, item: str, amount: int) -> None:
    late = f.economy.setdefault(books.LATE, {})
    late[item] = late.get(item, 0) + amount


def charge(
    island: IslandState, config: GameConfig, venue: Facility, payer: str, amount: int
) -> int:
    """payer が取引所 venue に手数料 amount を払う（払えた額を返す）。

    取引所の売上と、払った側の使い道を帳簿に載せる（GDP の生産の側と支出の側が合うように）: 家計は
    消費、政府は政府の買い物、企業は施設の仕入れ（企業のいちばん番号の若い建った施設に付ける）。"""
    paid = min(amount, funds.available(island, Payer(payer)))
    if paid <= 0:
        return 0
    if payer.startswith("hh:"):
        books.add_sector(island, books.HOUSEHOLDS, "goods", paid)
    elif payer == ledger.GOV:
        books.add_sector(island, books.GOVERNMENT, "goods", paid)
    elif co.is_firm(payer):
        built = [f for f in co.members(island, co.number_of(payer)) if f.built]
        if built:
            lead = min(built, key=lambda f: f.id)
            books.add(island, lead.id, books.PURCHASES, paid)
            _late(lead, books.PURCHASES, paid)
    else:
        raise ValueError(gettext("株の手数料を払えない主体: {payer}").format(payer=payer))
    funds.pay(island, Payer(payer), entity_of(config, venue), paid, FEE_JOURNAL)
    books.add(island, venue.id, books.SALES, paid)
    _late(venue, books.SALES, paid)
    return paid


def trade_fee(config: GameConfig, amount: int) -> int:
    """売買の代金 amount に掛かる片側の手数料（SM-10）。"""
    return part(amount, to_basis(config.get("stocks.fee")))


# --- 取引所の開業と撤退 ---------------------------------------------------------------


def state_of(island: IslandState) -> dict[str, Any]:
    return island.economy.finance.setdefault(STATE, {})


def exchange_capital(island: IslandState, defs: Defs, config: GameConfig) -> int:
    """取引所を開く持ち主が出資する運転資金（定義の人数の賃金の
    stocks.exchange_capital_turns 月分）。"""
    kind = config.get("stocks.facility")
    wages = fac.labor_cost(defs, config, kind, wage_of(island, config))
    return wages * config.get("stocks.exchange_capital_turns")


def exchange_spot(island: IslandState, defs: Defs, config: GameConfig) -> tuple[int, int] | None:
    """取引所を置くマス: 首都の近くの空いたオフィス街。なければ、首都の近くの用途の決まっていない
    空いた平地（開くときにオフィス街にする。商社の開業と同じ）。どちらもなければ None。"""
    from hakoniwa_core.geo import within
    from hakoniwa_core.state import ZONE_NONE, ZONE_OFFICE

    kind = config.get("stocks.facility")
    center = island.capital or (island.size // 2, island.size // 2)
    occupied = island.facilities_by_tile()
    spots = within(island, center, island.size)
    for pos in spots:
        if island.tile(*pos).zone == ZONE_OFFICE and pos not in occupied:
            if fac.placement_problem(defs, island, kind, *pos) is None:
                return pos
    terrains = defs.facilities[kind]["terrain"]
    for pos in spots:
        tile = island.tile(*pos)
        if tile.terrain in terrains and tile.zone == ZONE_NONE and pos not in occupied:
            return pos
    return None


def entry_block(island: IslandState, defs: Defs, config: GameConfig, turn: int) -> str | None:
    """民間の取引所が開かないわけ（開けるなら None。SM-04）。"""
    kind = config.get("stocks.facility")
    if not enabled(config) or kind not in defs.facilities:
        return "disabled"
    if not island.has_economy or not is_market_regime(defs, island):
        return "regime"
    if any(is_exchange(config, f) for f in island.facilities):
        return "exists"
    state = island.economy.finance.get(STATE, {})
    regime = defs.regimes.get(island.regime.get("economy", ""), {})
    if regime.get("private_entry") != "any" and not state.get(LICENSE):
        return "license"  # 混合経済は許可制（SM-04。許す命令は画面と一緒に足す。1e）
    closed = state.get(CLOSED)
    if closed is not None and turn - closed < config.get("stocks.exchange_retry_turns"):
        return "closed_recently"
    if OWNERS not in island.economy.households:
        return "no_owners"
    if len(candidates(island, config, turn)) < config.get("stocks.exchange_min_firms"):
        return "few_firms"
    if exchange_spot(island, defs, config) is None:
        return "no_office"
    from hakoniwa_core.economy.households import owners_spare

    if owners_spare(island, defs, config) < exchange_capital(island, defs, config):
        return "owners_short"
    return None


def open_exchange(
    island: IslandState, defs: Defs, config: GameConfig, pos: tuple[int, int], owner: str
) -> Facility:
    """取引所を pos に開く。独立採算なら持ち主が運転資金を出資する（民営は資本家階級。暮らしの分を
    残した預金から。FM-58）。"""
    from hakoniwa_core import stops
    from hakoniwa_core.economy import (
        default_accounting,
        facility_entity,
        is_self_supporting,
        owner_entity,
    )
    from hakoniwa_core.economy.households import owners_spare
    from hakoniwa_core.economy.start import init_facility, invest
    from hakoniwa_core.naming import assign_serial
    from hakoniwa_core.state import ZONE_OFFICE, LogEntry

    kind = config.get("stocks.facility")
    island.tile(*pos).zone = ZONE_OFFICE  # 空いた平地に開くときは、そのマスをオフィス街にする
    f = Facility(
        id=island.next_facility_id(),
        kind=kind,
        x=pos[0],
        y=pos[1],
        owner=owner,
        accounting=default_accounting(defs, island, kind, owner),
        built=True,
        status=stops.STARTING,
    )
    assign_serial(island, f)
    island.facilities.append(f)
    init_facility(island, defs, config, f, dict(island.economy.prices), wage_of(island, config))
    if is_self_supporting(f):
        source = owner_entity(f)
        have = funds.available(island, Payer(source))
        if source == household(OWNERS):
            have = owners_spare(island, defs, config)
        amount = min(exchange_capital(island, defs, config), have)
        if amount > 0:
            invest(island, source, facility_entity(f.id), amount)
    island.economy.finance.get(STATE, {}).pop(LICENSE, None)
    island.log.append(LogEntry("exchange_opened", {"x": pos[0], "y": pos[1]}))
    return f


def exit_signal(island: IslandState, config: GameConfig, f: Facility) -> bool:
    """取引所の撤退の決まり: 手数料の売上で賃金を払えない月が stocks.exchange_exit_turns 続いたか、
    次の月の賃金を手元で払えない。"""
    from hakoniwa_core.economy import facility_entity

    items = books.facility_items(island).get(f.id, {})
    sales, wages = items.get(books.SALES, 0), items.get(books.WAGES, 0)
    losing = f.economy.get("loss_streak", 0) + 1 if sales < wages else 0
    f.economy["loss_streak"] = losing
    if losing >= config.get("stocks.exchange_exit_turns"):
        return True
    return losing > 0 and ledger.money(island, facility_entity(f.id)) < wages
