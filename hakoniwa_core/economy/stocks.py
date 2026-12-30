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
from collections.abc import Callable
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
    producer_services,
    shares,
)
from hakoniwa_core.economy import companies as co
from hakoniwa_core.i18n import gettext
from hakoniwa_core.state import OWNER_PRIVATE, Facility, IslandState
from hakoniwa_core.units import BASIS, part, to_basis

# 企業の記録（economy.firms）の欄。上場したターンは shares.LISTED
PRICE = shares.PRICE  # 直近の 1 株の値段（約定がなければ気配。次の月の基準の値段。SM-09）
EARNINGS = (
    "earnings"  # 直近の月ごとの連結の税引き後の利益（古い順。stocks.listing_profit_turns まで）
)
INSOLVENT = "insolvent_turns"  # 上場企業の債務超過の続いた月数（SM-08）
WANTS = "wants_listing"  # お金が要るので上場したい印（付けたターン。出資を集める順の 1d が付ける）
OFFERING = "offering"  # 予告した公募 {"amount": 集める額, "kind": 建てたい施設, "turn": 予告の月}
OFFER_STOP = "offering_stop"  # 公募を取りやめた月（しばらく出し直さない）
PRICES = shares.PRICES  # 取引所が動いた直近 stocks.takeover_turns か月の値段（SM-22）
CHART = shares.CHART  # 取引所が動いた直近 stocks.chart_turns か月の値段（画面の値段の動き。SM-23）
VOLUME = "volume"  # この月に受け渡した株数（画面の銘柄の表。SM-23）
QUOTED = "quoted"  # 取引所が動いて値段が付いた、いちばん新しい月（間が空いた後の広い値幅。SM-09）
RAISE = "owners_raise"  # economy.finance: 資本家階級が出資に足りなかった額 {"amount", "turn"}
# economy.finance の欄: {"closed": 取引所が閉じたターン,
#   "license": 混合経済で民間の取引所を許した印}
STATE = "stocks"
CLOSED = "closed"
LICENSE = "license"
INDEX = "index"  # 島の株価指数（SM-23）
INDEX_REF = "index_ref"  # 指数を数えた月の {企業の番号: [値段, 株数]}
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


def record_price(config: GameConfig, rec: dict[str, Any]) -> None:
    """上場企業のこの月の値段を記録に足す: 国有化の値段の平均に使う直近 stocks.takeover_turns
    か月（SM-22）と、画面の値段の動きに使う直近 stocks.chart_turns か月（SM-23）。"""
    for key, turns in ((PRICES, "stocks.takeover_turns"), (CHART, "stocks.chart_turns")):
        history = rec.setdefault(key, [])
        history.append(rec.get(PRICE, 0))
        del history[: -config.get(turns)]


def band_width(config: GameConfig, rec: dict[str, Any], turn: int) -> int:
    """上場企業のこの月の値幅（1 万分の 1。SM-09）。前の月に値段が付いていれば stocks.band。値段の
    付かない月をはさんだ後（取引所が閉じていた・動かなかった）は、その間に利益や金利が変わっている
    ので、休んだ月の分だけ広げる（stocks.band × 前に値段が付いた月からの月数。開いていれば動けた
    幅を超えない）。上限は上場の月の値幅 stocks.ipo_band。値段の付いた月の記録がない企業（この欄が
    できる前からの上場企業）は、はさんでいないと見る。"""
    width = to_basis(config.get("stocks.band"))
    months = turn - rec[QUOTED] if QUOTED in rec else 1
    if months <= 1:
        return width
    return max(width, min(to_basis(config.get("stocks.ipo_band")), width * months))


def tick_width(reference: int, width: int) -> int:
    """値幅 width（1 万分の 1）を、基準の値段 reference から少なくとも 1 刻みは上下に動ける幅に
    広げる（SM-09）。値段は整数なので、値段が 1〜4 の株は ±20% の値幅だと切り捨てで上に動けず、
    下がるだけになる（値段 1 は動かない）。値幅が 1 刻みに満たない株だけ広がる。"""
    return max(width, -(-BASIS // max(1, reference)))


def average_cap(island: IslandState, number: int) -> int | None:
    """上場企業の、直近の月々の値段の平均で数えた時価総額（国有化の値段。SM-22）。1 か月の値段で
    なく平均にするのは、国が値段を一時的に動かして安く買うのを避けるため。上場していない企業・
    値段の記録のない企業は None。"""
    rec = co.record(island, number)
    if rec is None or not shares.is_listed(rec) or not rec.get(PRICES):
        return None
    history = rec[PRICES]
    return sum(history) * shares.issued(rec) // len(history)


def total_cap(island: IslandState) -> int:
    return sum(market_cap(island, number) for number in listed(island))


def update_index(island: IslandState, config: GameConfig) -> float:
    """島の株価指数を 1 か月進めて返す（SM-23）。

    時価総額で重みを付けた指数: 前の月もこの月も上場している企業について、前の月の株数のまま
    値段だけを替えた時価総額の比を、前の月の指数に掛ける。上場したばかりの企業・上場をやめた企業・
    公募で増えた株は、その月の指数を動かさない（現実の時価総額の指数が、銘柄の入れ替えと増資で
    基準の時価総額を直すのと同じ）。株を分けた月は、前の月の 1 株が今の何株かを分割の倍率の積
    （shares.split_factor）で数え直すので、値打ちが同じなら指数は動かない。
    初めて上場企業に値段が付いた月が stocks.index_base。上場企業の
    ない月は前の値のまま。まだ 1 社も上場していない島は 0。
    """
    state = island.economy.finance.get(STATE, {})
    now: dict[str, list[int]] = {}
    for number in listed(island):
        rec = co.record(island, number)
        assert rec is not None
        if rec.get(PRICE, 0) > 0:
            now[str(number)] = [rec[PRICE], shares.issued(rec), shares.split_factor(rec)]
    if INDEX not in state:
        if not now:
            return 0.0
        state = state_of(island)
        state[INDEX] = float(config.get("stocks.index_base"))
    else:
        before = after = 0
        for key, ref in state.get(INDEX_REF, {}).items():
            if key in now:
                price, count = ref[0], ref[1]
                split = now[key][2] // (ref[2] if len(ref) > 2 else now[key][2])
                before += price * count
                after += now[key][0] * count * split
        if before > 0:
            state[INDEX] = state[INDEX] * after / before
    state[INDEX_REF] = now
    return float(state[INDEX])


# 株主の内訳の分け方（SM-23）: 家計の層ごと・企業・銀行（担保で取った株）・政府・そのほか（外国。
# 国をまたぐ売り買いは段 3）
HOLDER_FIRMS = "firms"
HOLDER_BANKS = "banks"
HOLDER_GOV = "gov"
HOLDER_FOREIGN = "foreign"
HOLDER_GROUPS = (
    OWNERS,
    "engineers",
    "general",
    "jobless",
    HOLDER_FIRMS,
    HOLDER_BANKS,
    HOLDER_GOV,
    HOLDER_FOREIGN,
)


def holder_group(holder: str) -> str:
    """名簿の株主を、内訳の分け方に当てる。"""
    if holder.startswith("hh:"):
        layer = holder[3:]
        return layer if layer in HOLDER_GROUPS else "general"
    if co.is_firm(holder):
        return HOLDER_FIRMS
    if holder.startswith(BANK):
        return HOLDER_BANKS
    if holder == ledger.GOV:
        return HOLDER_GOV
    return HOLDER_FOREIGN


def holder_values(island: IslandState, number: int | None = None) -> dict[str, int]:
    """上場株の持ち高を、株主の内訳ごとに時価で数える（number を渡せばその 1 社だけ。SM-23）。"""
    out = dict.fromkeys(HOLDER_GROUPS, 0)
    for n in listed(island) if number is None else [number]:
        rec = co.record(island, n)
        if rec is None:
            continue
        price = rec.get(PRICE, 0)
        for holder, count in rec.get(shares.SHARES, {}).items():
            out[holder_group(holder)] += price * count
    return out


def record_fees(f: Facility, amount: int) -> None:
    """取引所のこの月の手数料の収入を記録に足す（直近 12 か月）。"""
    f.economy[FEES] = [*f.economy.get(FEES, []), amount][-12:]


def staff_cost(island: IslandState, config: GameConfig, defs: Defs, f: Facility) -> int:
    """取引所が職員を 1 人雇うときに取り置く 1 か月の額（一般の賃金に、技術者の賃金の高い分を定義の
    人数でならして足した額。切り上げ。雇用の段の取り置きと同じ数え方）。"""
    need = fac.workers_of(defs, f)
    if need <= 0:
        return 0
    wage = f.economy.get("wage") or wage_of(island, config)
    extra = max(0, fac.engineer_wage_of(config, f, wage) - wage)
    return wage + -(-extra * fac.engineers_of(defs, f) // need)


def staff_wanted(island: IslandState, config: GameConfig, defs: Defs, f: Facility) -> int:
    """取引所が雇いたい職員の数: 直近の手数料の収入（月の平均）で賃金を払える人数（切り捨て。切り
    上げると、収入がならされた月でも賃金が収入をわずかに超え続ける）。定義の人数まで、下限は定義の
    人数の stocks.staff_floor（少なくとも 1 人。売買の手数料・上場の料金・上場を続ける料金で働き手を
    雇う。SM-04。銀行が預金と融資の大きさに合わせて雇うのと同じ考え）。"""
    need = fac.workers_of(defs, f)
    if need <= 0 or is_stopped(f) or not is_market_regime(defs, island):
        return 0  # 計画経済の島では取引所は閉じる（建物は国の物として残る。SM-22）
    full = fac.labor_cost(defs, config, f.kind, f.economy.get("wage") or wage_of(island, config), f)
    fees = f.economy.get(FEES) or []
    income = sum(fees) / len(fees) if fees else 0.0
    paid = int(need * min(1.0, income / max(1, full)))
    least = max(1, math.ceil(need * config.get("stocks.staff_floor")))
    return min(need, max(least, paid))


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
    if worth < shares.issued(rec) * config.get("stocks.listing_share_worth"):
        # 1 株の純資産が小さすぎる（値段の刻みが粗すぎて、値幅も公募の割引も決まった割合で
        # 動かせない。現実の取引所の「値段の下限」の上場の基準にあたる。株をまとめる道は後の段）
        return False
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
    """民営の企業のこの月の連結の税引き後の利益を記録に足す。企業の資金の段（firms_funds）が、
    連結の利益を数えた後に呼ぶ。同じ月の段 ``stocks`` の上場の審査と初めの値段は、この月の利益まで
    見る。切り替えが切なら何もしない。"""
    if not enabled(config):
        return
    keep = max(12, config.get("stocks.listing_profit_turns"))
    for rec in island.economy.firms.values():
        if rec[co.OWNER] != OWNER_PRIVATE or "profit" not in rec:
            continue
        earned = rec["profit"] - rec.get("tax", 0)
        rec[EARNINGS] = [*rec.get(EARNINGS, []), earned][-keep:]


def delist_reason(island: IslandState, config: GameConfig, number: int, worth: int) -> str | None:
    """上場企業 number がこの月に上場をやめるわけ（SM-08。やめないなら None）: 建った施設が
    なくなった、債務超過（worth は 0 で止めない純資産）がこの月で stocks.delist_turns 続いた。
    企業の記録は書き換えない（板を作る前に見て、やめる企業の売り買いをしない）。"""
    rec = co.record(island, number)
    if rec is None:
        return None
    if not any(f.built for f in co.members(island, number)):
        return "delist_no_facility"
    streak = rec.get(INSOLVENT, 0) + 1 if worth < 0 else 0
    if streak >= config.get("stocks.delist_turns"):
        return "delist_insolvent"
    return None


def delist(rec: dict[str, Any]) -> None:
    """上場をやめる（SM-08）。株と株主は残り、非上場の扱いに戻る。"""
    for key in (shares.LISTED, PRICE, INSOLVENT, WANTS, PRICES, CHART, VOLUME, QUOTED):
        rec.pop(key, None)  # 予告中の公募（OFFERING）は、段 stocks が取りやめとして片付ける


# --- 公募増資（SM-15・16） ---------------------------------------------------------------


def earnings_yield(island: IslandState, config: GameConfig, number: int, worth: int) -> float:
    """今の株の利益利回り（1 株の年の利益 ÷ 値段。SM-15）。上場企業は直近の値段、まだ上場していない
    企業は初めの値段の基準（層の平均の上乗せでの値踏み）で数える。赤字なら 0。"""
    rec = co.record(island, number)
    if rec is None:
        return 0.0
    count = max(1, shares.issued(rec))
    if shares.is_listed(rec) and rec.get(PRICE, 0) > 0:
        price = rec[PRICE]
    else:
        price = fair_value(island, config, number, base_premium(config), worth)
    return max(0.0, annual_earnings(rec)) / count / max(1, price)


def can_offer(island: IslandState, config: GameConfig, number: int, turn: int) -> bool:
    """公募を予告できる企業か: 予告中の公募がなく、取りやめてから stocks.offering_retry_turns
    たっている。"""
    rec = co.record(island, number)
    if rec is None or rec[co.OWNER] != OWNER_PRIVATE or OFFERING in rec:
        return False
    stopped = rec.get(OFFER_STOP)
    return stopped is None or turn - stopped >= config.get("stocks.offering_retry_turns")


def offering_plan(
    island: IslandState,
    defs: Defs,
    config: GameConfig,
    turn: int,
    kind: str,
    need_of: Callable[[int], int],
    return_of: Callable[[int], float],
    exclude: int | None = None,
) -> tuple[int, int] | None:
    """新しい施設 kind の出資を、公募増資で集められる企業（番号, 集める額）。なければ None。何も
    書き換えない。

    取引所が動いている島の、上場企業か、上場の条件を満たす企業（上場と一緒に新しい株を出す。
    SM-06・07）。順は、同じ種類の施設を持つ企業 → 売り先 → 原料 → ほか（companies.relation）、
    その中は番号の順。集める額は「その企業が出す出資 need_of(番号) − 企業の手元」に、企業が払う
    手数料（売買の手数料と、まだ上場していない企業は上場の料金、上場企業は払い込みの月の上場を
    続ける料金の見積もり）を足した額（手取りで出資に届く。raise_for）で、時価総額の
    stocks.offering_cap まで。まだ上場していない企業は、上場の料金を今の
    預金で払えるときだけ（払えない企業は次の月に上場できない）。その出資の見込みの利益率
    return_of(番号) が、今の株の利益利回りを stocks.offering_margin だけ上回るときだけ（上回らない
    公募は今の株主の 1 株の利益を薄める）。"""
    if not enabled(config) or not exchange_open(island, defs, config, turn):
        return None
    worths = co.net_worths(island)
    rows = []
    for key, rec in island.economy.firms.items():
        number = int(key)
        if number == exclude or not can_offer(island, config, number, turn):
            continue
        worth = worths.get(number, 0)
        if not shares.is_listed(rec) and not meets_listing(island, config, number, turn, worth):
            continue
        kinds = {f.kind for f in co.members(island, number)}
        if not kinds:
            continue
        rows.append((0 if kind in kinds else co.relation(defs, kinds, kind), number, worth))
    margin = config.get("stocks.offering_margin")
    for _, number, worth in sorted(rows):
        short = need_of(number) - co.spare(island, number)
        if short <= 0:
            continue
        rec = co.record(island, number)
        assert rec is not None
        if shares.is_listed(rec):
            cap = market_cap(island, number)
            # 払い込みの月に払う上場を続ける料金の分（値段が値幅いっぱい上がったときの時価総額に、
            # 集める額を足した大きさで見積もる。料金を払った後の手元で数える）
            ahead = part(cap, BASIS + to_basis(config.get("stocks.band"))) + short
            short += upkeep_fee(config, ahead)
        else:
            value = fair_value(island, config, number, base_premium(config), worth)
            cap = value * shares.issued(rec)
            fee = listing_fee(config, cap)
            if not can_pay(island, co.entity(number), fee):
                continue
            short += fee  # 上場の料金を払った後の手元で数える
        amount = raise_for(config, short)
        if amount > cap * config.get("stocks.offering_cap"):
            continue
        if return_of(number) < earnings_yield(island, config, number, worth) + margin:
            continue
        return number, amount
    return None


def raise_for(config: GameConfig, net: int) -> int:
    """手取りで net が残るように集める額: 企業が払う売買の手数料（stocks.fee）の分を足す（切り
    上げ。手数料は切り捨てなので、この額かそれ以上が集まれば手取りは net 以上）。"""
    fee = to_basis(config.get("stocks.fee"))
    return -(-net * BASIS // max(1, BASIS - fee))


def announce_offering(island: IslandState, number: int, amount: int, kind: str, turn: int) -> None:
    """公募を予告する（SM-15）。次の月の段 stocks が新しい株を売り出す。まだ上場していない企業は、
    お金が要る印も付ける（次の月に上場して、一緒に新しい株を出す。SM-06）。"""
    rec = co.record(island, number)
    assert rec is not None
    rec[OFFERING] = {"amount": amount, "kind": kind, "turn": turn}
    if not shares.is_listed(rec):
        rec[WANTS] = turn


def note_owners_raise(island: IslandState, config: GameConfig, amount: int, turn: int) -> None:
    """資本家階級が新しい会社の出資に足りなかった額を覚える（SM-16）。上場株を持っていれば、次の
    月の段 stocks で、その額の分の株を売りに出す（売るのは 1 か月かかるので、出せる額には足さず、
    売れた代金が次の月の預金になる）。同じ月に何度も足りなければ、いちばん小さい額（いちばん
    小さい事業に届く分）だけ売る。"""
    if amount <= 0 or not enabled(config) or not listed_holdings(island, household(OWNERS)):
        return
    finance = island.economy.finance
    noted = finance.get(RAISE)
    if noted is not None and noted["turn"] == turn:
        amount = min(amount, noted["amount"])
    finance[RAISE] = {"amount": amount, "turn": turn}


def owners_raise(island: IslandState, turn: int) -> int:
    """前の月までに覚えた「出資に足りなかった額」（なければ 0）。"""
    noted = island.economy.finance.get(RAISE)
    return noted["amount"] if noted is not None and noted["turn"] < turn else 0


def offering_floor(config: GameConfig, offered: int) -> int:
    """公募が成り立つ株数の下限: 売り出した株数 offered の stocks.offering_min（切り上げ）。これに
    届かない公募は取りやめる（わずかしか売れない公募は、新しい株を出す手間に見合わない）。"""
    return -(-offered * to_basis(config.get("stocks.offering_min")) // BASIS)


def offer_price(config: GameConfig, reference: int) -> int:
    """公募の値段: 基準の値段（直近の値段）から stocks.offering_discount だけ割り引く。"""
    return max(1, int(reference * (1 - config.get("stocks.offering_discount"))))


# --- 家計の層の注文（SM-11〜14） --------------------------------------------------------


def premium_of(config: GameConfig, layer: str) -> float:
    """層が株に求める上乗せ（年。SM-12）。設定に書いていない層（失業の層）はいちばん大きい上乗せ。"""
    table = config.get("stocks.premium")
    return table[layer] if layer in table else max(table.values())


def spending_plan(island: IslandState, defs: Defs, config: GameConfig, layer: str) -> int:
    """層の次の月の支出の見込み。資本家階級は出資の前に残す暮らしの分（FM-58。食べ物の額と、株を
    担保にした借入の返済を含む）、ほかの層は使う額の式（consumption）。"""
    from hakoniwa_core.economy import households
    from hakoniwa_core.economy.stats import inflation

    if layer == OWNERS:
        return households.living_keep(island, defs, config)
    if island.economy.households[layer]["persons"] <= 0:
        return 0
    return households.consumption(island, layer, config, inflation(island.economy))


def investable(island: IslandState, defs: Defs, config: GameConfig, layer: str) -> int:
    """層が株に回せるお金（SM-11）: 使える預金から、手元に残す分（ほかの層は支出の見込みの
    stocks.buffer_turns 月分、資本家階級は暮らしの分）を引いた残り。失業の層は買わない。"""
    h = island.economy.households.get(layer)
    if h is None or h["persons"] <= 0 or h.get("jobless"):
        return 0
    plan = spending_plan(island, defs, config, layer)
    keep = plan if layer == OWNERS else plan * config.get("stocks.buffer_turns")
    return max(0, funds.available(island, Payer(household(layer))) - keep)


def shortfall(island: IslandState, defs: Defs, config: GameConfig, layer: str) -> int:
    """層の次の月の支出の見込みに足りない預金（暮らしのために株を売る額。SM-14）。足りて
    いれば 0。"""
    if layer not in island.economy.households:
        return 0
    plan = spending_plan(island, defs, config, layer)
    return max(0, plan - funds.available(island, Payer(household(layer))))


def cheapness(price: int, value: int, cheap_from: float) -> float:
    """割安の度合い（SM-13）: 値段が値踏みの cheap_from より安ければ 1、値踏み以上なら 0、その間は
    なだらかに下がる。"""
    if price >= value:  # 先に見る（cheap_from を 1 以上にしても、値踏み以上の値段では買わない）
        return 0.0
    floor = value * cheap_from
    if price <= floor:
        return 1.0
    return (value - price) / (value - floor)


def keep_share(price: int, value: int, cheap_from: float) -> float:
    """持ち続ける割合: 値段が値踏み以下なら 1（自分の値踏みより安くは売らない）、値踏み ÷ cheap_from
    以上なら 0、その間はなだらかに下がる（割安の度合いと同じ形を、値踏みより高い側に置いた
    もの）。"""
    ceiling = value / cheap_from if cheap_from > 0 else value
    if price <= value:
        return 1.0
    if price >= ceiling:
        return 0.0
    return (ceiling - price) / (ceiling - value)


def price_steps(reference: int, low: int, high: int, steps: int) -> list[int]:
    """段の注文を出す値段（安い順、重なりは除く）: 基準の値段 reference と、その上下それぞれ steps
    個の値段。基準の値段の近くほど細かく（端までの幅の (k ÷ steps)² の所）、値幅の端は必ず入る。

    近くを細かくするのは、わずかな売り買いで値段が段 1 つ分も動かないようにするため（層は大勢の
    まとまりで、持ちたい量は値段につれてなだらかに変わる。段はそれを粗く写したもの）。"""
    middle = min(max(reference, low), high)
    found = {middle, low, high}
    count = max(1, steps)
    for k in range(1, count + 1):
        found.add(middle - (middle - low) * k * k // (count * count))
        found.add(middle + (high - middle) * k * k // (count * count))
    return sorted(found)


def offer_steps(reference: int, discount: float, steps: int) -> list[int]:
    """上場の売り出しの指値の段（安い順）: 基準の値段 reference から discount だけ下までの間を
    steps 個に分けた値段（下の端は入れず、いちばん上は基準の値段）。"""
    floor = reference * (1 - discount)
    found = {max(1, int(floor + (reference - floor) * (k + 1) / steps)) for k in range(steps)}
    return sorted(found)


def buy_steps(
    budget: int,
    value: int,
    held: int,
    prices: list[int],
    cheap_from: float,
    limit: int | None = None,
) -> list[tuple[int, int]]:
    """段の買い注文（指値, 株数）: 値段 P で持ちたい株数は「(budget + held × P) × 割安の度合い ÷ P」
    （この銘柄に回せるお金と、いま持っている株の額を合わせたうち、割安の度合いの分を株で持つ）。
    今の持ち株 held を超える分（層の純増）を、高い値段から順に、値段の段ごとの注文にする（値段が
    下がるほど買いが増える）。払うお金は budget まで。層の中の入れ替わり（SM-36）で手放された株の
    引き受けは、この注文には入れない（板の後で、同じ層の中で引き受ける）。
    limit は持てる株数の上限（出ている株の数）。ほかの人が持つ株より多くは注文しない（全部の株を
    持つ層は買いを出さず、売る人のいない買いの指値で気配が上がることがない）。"""
    orders = []
    level = held
    for price in sorted(prices, reverse=True):
        each = max(1, price)
        want = int((budget + held * each) * cheapness(price, value, cheap_from)) // each
        want = min(want, held + budget // each)
        if limit is not None:
            want = min(want, limit)
        want = max(held, want)
        if want > level:
            orders.append((price, want - level))
            level = want
    return orders


def sell_steps(
    value: int, held: int, prices: list[int], cheap_from: float
) -> list[tuple[int, int]]:
    """段の売り注文（指値, 株数）: 値段 P で持ち続けたい株数は「held × 持ち続ける割合」。安い
    値段から順に、手放す分を値段の段ごとの注文にする（値段が上がるほど売りが増える）。"""
    orders = []
    level = held
    for price in sorted(prices):
        want = int(held * keep_share(price, value, cheap_from))
        if want < level:
            orders.append((price, level - want))
            level = want
    return orders


def listed_holdings(island: IslandState, holder: str) -> dict[int, int]:
    """holder が持つ上場株（企業の番号 → 株数）。"""
    found = {}
    for number in listed(island):
        rec = co.record(island, number)
        count = shares.held(rec, holder) if rec is not None else 0
        if count > 0:
            found[number] = count
    return found


def listed_value(island: IslandState, holder: str) -> int:
    """holder が持つ上場株の時価（直近の値段 × 株数。SM-19）。"""
    total = 0
    for number, count in listed_holdings(island, holder).items():
        rec = co.record(island, number)
        assert rec is not None
        total += rec.get(PRICE, 0) * count
    return total


def move_holdings(island: IslandState, source: str, target: str, moved: int, persons: int) -> None:
    """層を移る人の上場株を、元の層の 1 人あたりの株数で一緒に移す（SM-14。預金と同じ）。非上場の
    株は移さない（売ってお金にできず、同族の会社は残った資本家階級が持ち続ける）。"""
    if moved <= 0 or persons <= 0:
        return
    for number, count in listed_holdings(island, source).items():
        take = count * moved // persons
        if take > 0:
            shares.transfer(island, number, source, target, take, "equity_transfer")


# --- 手数料 ---------------------------------------------------------------------------


TRADERS = ("hh:", "firm:")  # 取引所で売り買いできる主体（政府も。外国の持ち手は後の段）
BANK = "bank:"  # 担保で取った株を売るだけの主体（買わない。SM-20）


def can_trade(number: int, holder: str) -> bool:
    """holder が企業 number の株を取引所で売り買いできるか: 家計の層・民営の企業・政府で、その企業
    自身でない（自己株式は段 2）。外国の持ち手（段 3）は、手数料の帳簿の付け方と一緒に足す。
    受け渡しの前に確かめ、できない約定は動かさない。"""
    if holder == co.entity(number):
        return False
    return holder == ledger.GOV or holder.startswith(TRADERS)


def can_sell(number: int, holder: str) -> bool:
    """holder が企業 number の株を取引所で売れるか: 売り買いできる主体と、担保で取った株を売る
    銀行（SM-20）。"""
    return can_trade(number, holder) or holder.startswith(BANK)


def seize(island: IslandState, borrower: str, bank: str, amount: int) -> int:
    """株を担保にした借入が焦げ付いたとき、銀行 bank が借り手 borrower の上場株を、今の値段で数えて
    amount に届く分だけ取る（SM-20）。銘柄には今の値段で数えた持ち高の割合で分ける（切り上げ。
    持ち株まで）。取った株の今の値段での額を返す。株は名簿と出資の勘定ごと銀行に移る。"""
    held = listed_holdings(island, borrower)
    prices = {}
    for number in held:
        rec = co.record(island, number)
        assert rec is not None
        prices[number] = max(1, rec.get(PRICE, 1))
    total = sum(held[n] * prices[n] for n in held)
    if amount <= 0 or total <= 0:
        return 0
    taken = 0
    for number in sorted(held):
        if total <= amount:
            count = held[number]
        else:
            count = min(held[number], -(-amount * held[number] // total))  # 切り上げ
        if count > 0:
            shares.transfer(island, number, borrower, bank, count, "equity_transfer")
            taken += count * prices[number]
    return taken


def _late(holder: dict[str, Any], item: str, amount: int) -> None:
    late = holder.setdefault(books.LATE, {})
    late[item] = late.get(item, 0) + amount


def lead_facility(island: IslandState, number: int) -> Facility | None:
    """企業の損益を付ける施設: 建っていて、閉鎖の途中でも差し押さえ中でもない施設のうち、番号の
    いちばん若いもの。なければ None。"""
    from hakoniwa_core.economy import is_on_sale

    found = [f for f in co.members(island, number) if f.built and not is_on_sale(f)]
    return min(found, key=lambda f: f.id) if found else None


def take_late(island: IslandState) -> dict[int, dict[str, int]]:
    """決算の段が呼ぶ: 企業の記録にためた「決算の後に払った手数料」を取り出し、その企業の今の
    施設（lead_facility）ごとの項目にして返す。企業に付けておくので、払った月の後で施設が売られても
    ほかの企業の損益には入らない。施設のない企業の分は消える（付ける損益がない）。"""
    out: dict[int, dict[str, int]] = {}
    for key in sorted(island.economy.firms, key=int):
        late = island.economy.firms[key].pop(books.LATE, None)
        if not late:
            continue
        lead = lead_facility(island, int(key))
        if lead is None:
            continue
        items = out.setdefault(lead.id, {})
        for item, amount in sorted(late.items()):
            items[item] = items.get(item, 0) + amount
    return out


def charge(
    island: IslandState, config: GameConfig, venue: Facility, payer: str, amount: int
) -> int:
    """payer が取引所 venue に手数料 amount を払う（払えた額を返す）。

    - 損益: 段 ``stocks`` は決算の後なので、取引所の売上は施設の、払った企業の費用は企業の記録の
      books.LATE にため、次の月の決算で損益に入れる。
    - その月の統計（GDP）: 家計と政府が払った分は、取引所の売上（生産の側）と、家計の消費・政府の
      買い物（支出の側）に載せる。企業が払った分は企業どうしの中間の取引で、取引所の付加価値が増えた
      分だけ払った企業の付加価値が減るので、どちらの側にも載せない（島の GDP は同じ。部門ごとの
      付加価値には分けない）。
    - 取引所を持つ企業が自分の株を上場したとき、その企業が自分の取引所に払う料金は取らない（企業の
      中でお金が回るだけで、外からの収入ではない。手数料の収入の記録に入れると、職員の数と撤退の
      判定が、ありもしない収入で決まる）。
    """
    bank = payer.startswith(BANK)
    if not (payer.startswith("hh:") or payer == ledger.GOV or co.is_firm(payer) or bank):
        raise ValueError(gettext("株の手数料を払えない主体: {payer}").format(payer=payer))
    if co.is_firm(payer) and co.firm_of(venue) == co.number_of(payer):
        return 0  # 取引所を持つ企業が自分の取引所に払う分は、企業の中のお金の動きなので取らない
    paid = min(amount, funds.available(island, Payer(payer)))
    if paid <= 0:
        return 0
    funds.pay(island, Payer(payer), entity_of(config, venue), paid, FEE_JOURNAL)
    if payer.startswith("hh:"):
        books.add_sector(island, books.HOUSEHOLDS, "goods", paid)
        books.add(island, venue.id, books.SALES, paid)
    elif payer == ledger.GOV:
        books.add_sector(island, books.GOVERNMENT, "goods", paid)
        books.add(island, venue.id, books.SALES, paid)
    elif bank:  # 銀行（担保で取った株の売り）: 企業と同じく中間の取引。銀行の施設の費用に付ける
        f = banks.facility_of(island, payer)
        if f is not None:
            _late(f.economy, books.PURCHASES, paid)
    else:
        rec = co.record(island, co.number_of(payer))
        if rec is not None:
            _late(rec, books.PURCHASES, paid)
    _late(venue.economy, books.SALES, paid)
    return paid


def book_recovery(island: IslandState, bank: str, amount: int) -> None:
    """銀行が担保で取った株を売った代金を、貸し倒れの戻りとして次の月の損益に入れる（SM-20。
    焦げ付いた借入は、株を取ったときに全額を損として消してある）。"""
    f = banks.facility_of(island, bank)
    if f is not None and amount > 0:
        _late(f.economy, books.WRITE_OFF, -amount)


def listing_fee(config: GameConfig, cap: int) -> int:
    """上場の料金（上場のときの時価総額 cap に対する割合。企業が取引所に払う。SM-04）。"""
    return part(cap, to_basis(config.get("stocks.listing_fee")))


def upkeep_fee(config: GameConfig, cap: int) -> int:
    """上場を続ける料金の 1 か月分（時価総額 cap に対する年の割合 stocks.annual_fee の 12 分の 1。
    上場企業が取引所に毎月払う。SM-04）。"""
    return part(cap, to_basis(config.get("stocks.annual_fee"))) // 12


def can_pay(island: IslandState, payer: str, amount: int) -> bool:
    """payer が amount を今の預金で払えるか（企業は未払いの税の分を残す）。"""
    have = funds.available(island, Payer(payer))
    if co.is_firm(payer):
        have = min(have, co.spare(island, co.number_of(payer)))
    return have >= amount


def trade_fee(config: GameConfig, amount: int) -> int:
    """売買の代金 amount に掛かる片側の手数料（SM-10）。"""
    return part(amount, to_basis(config.get("stocks.fee")))


# --- 取引所の開業と撤退 ---------------------------------------------------------------


def state_of(island: IslandState) -> dict[str, Any]:
    return island.economy.finance.setdefault(STATE, {})


def exchange_capital(island: IslandState, defs: Defs, config: GameConfig) -> int:
    """取引所を開く持ち主が出資する運転資金（定義の人数の賃金の
    stocks.exchange_capital_turns 月分）。技術者の賃金は、FM-101 が入なら島の目安で数える。"""
    kind = config.get("stocks.facility")
    pay = producer_services.entry_pay(island, defs, config, kind)
    wages = fac.labor_cost(defs, config, kind, wage_of(island, config), engineer_wage=pay)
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


def entry_block(
    island: IslandState, defs: Defs, config: GameConfig, turn: int, ready: int | None = None
) -> str | None:
    """民間の取引所が開かないわけ（開けるなら None。SM-04）。ready は、上場の条件を満たす企業の数を
    もう数えてあるとき（画面。数え直さない）。"""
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
    if ready is None:
        ready = len(candidates(island, config, turn))
    if ready < config.get("stocks.exchange_min_firms"):
        return "few_firms"
    if exchange_spot(island, defs, config) is None:
        return "no_office"
    from hakoniwa_core.economy.households import owners_spare

    if owners_spare(island, defs, config) < exchange_capital(island, defs, config):
        return "owners_short"
    return None


def state_block(island: IslandState, defs: Defs, config: GameConfig) -> str | None:
    """国が命令で取引所を開けないわけ（開けるなら None。SM-04 の「国が命令で建てる」）。"""
    kind = config.get("stocks.facility")
    if not enabled(config) or kind not in defs.facilities:
        return "reason_stocks_disabled"
    if not island.has_economy:
        return "reason_no_economy"
    if not is_market_regime(defs, island):
        return "reason_exchange_planned"
    if any(is_exchange(config, f) for f in island.facilities):
        return "reason_exchange_exists"
    if exchange_spot(island, defs, config) is None:
        return "reason_exchange_no_spot"
    # 運転資金は国庫から全額を出資する。足りなければ開けない（国債などでお金を作ってから出す）
    if funds.available(island, Payer(ledger.GOV)) < exchange_capital(island, defs, config):
        return "reason_exchange_no_funds"
    return None


def license_block(
    island: IslandState, defs: Defs, config: GameConfig, revoke: bool = False
) -> str | None:
    """民間の取引所を許す命令（revoke なら取り消す命令）を出せないわけ（出せるなら None。混合経済の
    許可制。SM-04）。取り消しは、許した印が残っていればいつでも出せる。"""
    kind = config.get("stocks.facility")
    if not enabled(config) or kind not in defs.facilities:
        return "reason_stocks_disabled"
    if not island.has_economy:
        return "reason_no_economy"
    licensed = bool(island.economy.finance.get(STATE, {}).get(LICENSE))
    if revoke:
        return None if licensed else "reason_exchange_license_none"
    if not is_market_regime(defs, island):
        return "reason_exchange_planned"
    regime = defs.regimes.get(island.regime.get("economy", ""), {})
    if regime.get("private_entry") == "any":
        return "reason_exchange_license_free"  # 市場経済は許可が要らない
    if any(is_exchange(config, f) for f in island.facilities):
        return "reason_exchange_exists"
    if licensed:
        return "reason_exchange_license_given"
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
    key = "exchange_opened" if owner == OWNER_PRIVATE else "exchange_opened_state"
    island.log.append(LogEntry(key, {"x": pos[0], "y": pos[1]}))
    return f


def exit_signal(
    island: IslandState, config: GameConfig, defs: Defs, f: Facility, turn: int
) -> bool:
    """取引所の撤退の決まり: 手数料の売上で賃金を払えない月（職員が 1 人もいない月も数える）が
    stocks.exchange_exit_turns 続いたか、次の月の賃金を手元で払えない（職員がいないときは、1 人を
    雇うお金がない）。"""
    from hakoniwa_core.economy import facility_entity

    # 売上はこの月の手数料の記録で見る（企業が払った分はその月の帳簿に載せないため。charge）
    fees = f.economy.get(FEES) or [0]
    wages = books.facility_items(island).get(f.id, {}).get(books.WAGES, 0)
    sales = fees[-1]
    # 職員が 1 人もいない月（災害などで止まっている月は除く）は、賃金が 0 でも「払えている」とは
    # 数えない。取引所は動かず、手数料も入らない
    idle = f.workers <= 0 and not fac.is_halted(f, turn)
    losing = f.economy.get("loss_streak", 0) + 1 if sales < wages or idle else 0
    f.economy["loss_streak"] = losing
    if losing >= config.get("stocks.exchange_exit_turns"):
        return True
    money = ledger.money(island, facility_entity(f.id))
    if idle:  # 1 人も雇えないお金しかない（雇うときは、技術者の賃金の高い分もならして取り置く）
        return money < staff_cost(island, config, defs, f)
    return losing > 0 and money < wages
