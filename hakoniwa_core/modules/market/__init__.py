"""市場の段: 財ごとに1回の板寄せで売り買いを決め、代金・運賃・消費税を払う（電力は生産の段）。

注文を出す者:
- 施設（独立採算と国庫直轄）: 産出物の在庫を希望価格で売る（持ち越せる期間が今のターンで切れる物は
  指値なし。market.food_ask_by_demand が入なら、足りない食料は、欲しい量と売りの量で決めた指値）。
  次のターンの操業目標に要る投入財のうち手元にない分を、希望価格で買う（変動費の利益が 0 になる
  値段まで。品切れが続いても、払えない値段まで買い上がらない）。
- 国の倉庫: 命令 warehouse_trade で決めた量を、指値で売る・買う。船で国の倉庫に届いた腐る物（契約で
  買った食品など。trade.to_market）は、売り切れるか傷んで捨てられるまで、毎ターン指値なしで売る
  （market.landed_ask_by_demand が入なら、欲しい量と売りの量で決めた指値で売る。landed_ask）。
  契約で「市場に出す」と決めた腐らない物は、売り切れるまで毎ターン島の値段（基準の値段）を指値に売る。
- 工事中の施設（国の工事）: 次の1ターン分の資材のうち、国の倉庫にもない分を、いま売りに
  出ている量まで買う（指値は値幅の上端）。
- インフラの公共事業（フェーズ2-3。modules/infrastructure）: 次のターンの維持と工事に要る資材の
  うち、国の倉庫にもない分を同じように買う（運賃の率は家計と同じ）。維持の分は施設の工事より先に、
  新しい工事の分は後に注文する。
- 家計の層: 食料、消費財、サービス、町の資材（economy/households.py と、この段の
  _household_orders）。食料は、いま売りに出ている量を見て財ごとに割り振る。
- 商業・サービス業（バランス調整。economy/services.py）: 段の初めに、雇った人が出せるサービスを
  在庫に置き、希望価格を指値に売る（計画経済は公定価格）。売れ残りは段の終わりに消える（傷んだ物の
  知らせは出さない）。段の終わりに、売上から次のターンに雇う人数を決める。
- 貿易（フェーズ3-1。_trade_orders）: 商社が輸出する物を買い、輸入した物を売る
  （hakoniwa_core/trade/traders.py。島の中の運賃は港のマスから）。海運業が船の燃料と、船が足りない
  ときに輸送船を買う。二国間契約で売る国の政府が、国の倉庫に足りない分を優先して買う。海外の商人が
  決まった値段で売る（hakoniwa_core/trade/merchant.py。代金は島の外に出て消え、輸入に数える）。
  商人は同じ品目を安い指値で買いもする（W-186 回4。代金は島の外から入り、輸出に数える）。

持ち越せる期間が今のターンで切れる物（指値なしの売り）は、その場で食べる家計に先に回します。
在庫に置く買い手（施設・工事・倉庫）が買うと、使う前に捨てられるためです。家計の買った量を
超えて売れた分は、同じ値段で売れ残っていたほかの売りに回します（_late_to_eaters）。それもなく
工場が買った分は、買えなかった量に数えて止まった理由に出します（_record_shortages）。
商社が島に戻した輸出の荷は、指値なしでも傷む分だけをこの扱いにします（trade.returned_cargo_keeps
が入のとき。W-381）。

注文は出すときに「量 × 指値」のお金（運賃と消費税を含む）を取り置き、取り置けない分は出せません。
買い注文の指値は運賃と消費税の分だけ、売り注文の指値は運賃の分だけ割って板寄せに出すので、
運賃と税を払っても指値より不利にはなりません。財ごとの板寄せは互いに独立で、順番で結果は
変わりません。

市場の後に、持ち越せる期間を過ぎた在庫を捨て、希望価格（式 price_update）と操業目標
（式 operating_target）を見直します。

計画経済の島（フェーズ3-4。hakoniwa_core/economy/plan.py）では、段の初めに公定価格を基準の値段にし、
財ごとの板寄せを公定価格で値幅 0 にします。施設は費用に届かなくても公定価格で売り、投入財はいつも
買いに出ます。買いが余れば、重点産業の施設 → ほかの国営施設と国の工事 → 家計（1人あたり同じ量まで
の配給）→ 輸出（商社と二国間契約）の順に配ります（_limits）。段の終わりに需要と行列と強制貯蓄を
残し（_plan_record）、国営施設の操業目標を生産目標から決めます。混合経済で値段の上限（price_cap）
か下限（price_floor）を決めた財は、値幅をそこで止めます。
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger, lots, politics, stock, stops, trade
from hakoniwa_core.allocation import by_priority, proportional
from hakoniwa_core.config import GameConfig
from hakoniwa_core.dates import TURNS_PER_YEAR as YEAR
from hakoniwa_core.defs import Defs
from hakoniwa_core.defs.kinds import AUTOMATES, ELECTRONICS
from hakoniwa_core.economy import (
    CONSTRUCTION,
    GENERAL,
    OWNERS,
    WAREHOUSE,
    Payer,
    arrears,
    banks,
    books,
    companies,
    entity_of,
    equipment,
    facility_entity,
    funds,
    household,
    in_receivership,
    is_public_service,
    is_seized,
    is_self_supporting,
    is_shut,
    is_stopped,
    is_transport,
    needs,
    owner_entity,
    payer_of,
    power_fuel,
    producer_services,
    productivity,
    reserve,
    retail,
    services,
    standing,
    trucks,
)
from hakoniwa_core.economy import freight as freight_rates
from hakoniwa_core.economy import plan as planning
from hakoniwa_core.economy import public_housing as pub
from hakoniwa_core.economy.freight import on as freight_on
from hakoniwa_core.economy.households import SUPPORT, add_income, consumption
from hakoniwa_core.economy.prices import (
    SITE_USUAL,
    adapt_materials,
    adapt_usual,
    ask_follows_stock,
    charge_limit,
    initial_prices,
    input_limit,
    material_limit,
    production_subsidy_rate,
    subsidized_floor,
    unit_floor,
    usual_price,
    variable_profit,
    works_price_cap,
)
from hakoniwa_core.economy.start import fuel_to_buy, next_payments
from hakoniwa_core.economy.stats import inflation, price_level
from hakoniwa_core.market import auction
from hakoniwa_core.market.auction import Order
from hakoniwa_core.military import forces
from hakoniwa_core.modules import construction, infrastructure
from hakoniwa_core.modules.infrastructure import contracts, machines
from hakoniwa_core.modules.population import (
    FED,
    FOOD_ORDERS,
    HUNGER,
    food_short_reason,
    jobless_family,
    layer_food_needs,
    still_hungry,
    subsistence_good,
    subsistence_offer,
)
from hakoniwa_core.registry import IslandStage, OrderFailed, OrderHandler, Registry
from hakoniwa_core.state import (
    OWNER_PRIVATE,
    Facility,
    IslandState,
    LogEntry,
    MarketRecord,
    TradeRecord,
)
from hakoniwa_core.state.model import PRICE_CARRY, PRICE_QUOTE, PRICE_TRADE
from hakoniwa_core.trade import balance, food_merchant, merchant, offtake, ships, tenders, traders
from hakoniwa_core.trade import orders as ship_orders
from hakoniwa_core.turn.context import StageContext
from hakoniwa_core.units import (
    BASIS,
    QUANTITY_SCALE,
    from_milli,
    money_of,
    part,
    qty_for,
    round_money,
    scale_price,
    to_basis,
    to_milli,
)

ANCHOR = (
    "anchor"  # 家計の層の状態: 飢える前の食料の値段（回3。W-285 から使わない。古い記録を消すだけ）
)

# 注文を出す者の種類
FACILITY = "facility"
RELEASED = "warehouse_released"  # economy.ext: 備蓄の放出の決まりで前のターンに売りに出した財
SITE = "site"
WORKS = "works"  # インフラの公共事業
PUBLIC_HOUSING = "public_housing"  # 国の住宅の資材（住宅費。economy/public_housing.py）
HOUSEHOLD = "household"
STORE = "warehouse"
# 命令で出した国の倉庫の注文（財, 売り買い, 命令の量, 出した注文）。板寄せの後に結果をログに出す
WAREHOUSE_PLACED = "warehouse_placed"
# このターンの軍の買いの指値と払い手（WAREHOUSE_PLACED の番号 → 指値, 上げてよい上限, 払い手）。
# 売りに出ている量に合わせて、お金を取り置き直すのに使う（_fit_army_orders。MI-75）
ARMY_BUYS = "army_buys"
# 軍の買いを、売りに出ている量で止めた財（値上げの上限に、軍の指値を入れる。MI-75）
ARMY_LEFT_OUT = "army_left_out"
MARKET_SELLS = "contract_market_sells"  # scratch: 市場に出す契約の品の売り注文（財 → 注文）
WAREHOUSE_BUDGET = "warehouse"  # 年の予算の項目（国の倉庫の買い入れ費）
UNFUNDED = "unfunded"  # 国の工事が公共事業費で買えず、注文しなかった資材の量（財 → 量）
# 施設の economy: 投入財の買いの指値を出したターンと指値（{"turn", "limits": 財 → 指値}）。
# 買い負けたら次のターンに少しずつ上げる
BIDS = "bids"
# 民営の工事の ext（W-292）: 前のターンに買い負けた資材とわけ {財: "price" か "supply"}
# （_record_shortages）
SITE_SHORT = "site_short"
# 民営の工事の ext（W-292）: 前のターンに出した資材の指値 {"turn": ターン, "limits": {財: 指値}}
SITE_BIDS = "site_bids"
# 施設の economy: 売れ残りの値引き（MK-41）。財 → {"turns": ふだんの在庫の倍を超えて続いたターン,
# "steps": 値幅ずつ下げた回数, "start": 下げ始めの値段（運賃を払った後）, "offered"/"sold": 前の
# ターンに値引きで出した量と売れた量}
CLEARANCE = "clearance"
# economy.ext: 値段の上限が低く、上限以下で採算の合う売り手の候補がない財 → 一番安い候補の値段
# （上限で止める前。知らせを始まりの1度だけにする。不具合報告 #16）
NO_SELLERS = "cap_no_sellers"
REBUILD = "rebuild"  # 首都の建物の建て替えの資材（フェーズ3-4。modules/politics）
REPAIR = "repair"  # 傷んだ設備を直す資材（回6。economy/equipment.py）
UPKEEP = "upkeep"  # 施設の設備の保守（企業向けサービス。設計書 17）
MERCHANT = "merchant"  # 海外の商人（フェーズ3-1）
# 自給の農家の余りの売り（PO-63。一般の層の家計が売り手。このターンに作った物を渡す）
SUBSISTENCE = "subsistence"
# 工事の資材の買い手（指値は material_limit。積算のし直しを数える。2026-11-01）
MATERIAL_BUYERS = frozenset({SITE, WORKS, PUBLIC_HOUSING, REBUILD, REPAIR})
SITE_BOUGHT = "site_bought"  # island.scratch: このターンに工事の資材の買い手が約定した量（財 → 量）
# island.scratch: 国庫が払う工事が指値を積算の値段より上げて買えた財の約定価格（MK-65。財 → 値段）
WORKS_PAID = "works_paid"
TRADER_PRIORITY = 0  # 商社の輸出の買い注文の優先順位（値幅の端で止まったときは島の買い手が先）
FUEL_RESERVE_PRIORITY = -2  # 燃料の買い足しは、倉庫の定期買い入れを含む使う分の注文の後（FM-63）
CONTRACT_PRIORITY = 9  # 契約で売る分を政府が買う注文の優先順位
GOV_TRADE = traders.GOV_TRADE  # 政府が貿易に払う項目（どの項目にも取り置いていない国庫から）
MERCHANT_GAP = Payer(ledger.GOV, GOV_TRADE)  # 計画経済の島で、海外の商人の値段と公定価格の差を払う
# island.scratch: このターンに住宅ローンで借りた額と、床を足す資材の注文（回3）。層 → (借りた額,
# 床を足す資材の注文)
MORTGAGE_DRAWN = "mortgage_drawn"
CLEARING = "market_clearing"  # island.scratch: 板寄せの払いに使う（運送業, 道のり）
# island.scratch: 買い足しの後も売れ残っている電子機器の（言い値, 量）、安い順（MI-74。切なら無い）
ELECTRONICS_LEFT = "electronics_left"
IMPORTED = "imported"  # 国の倉庫に届いた腐る物の売り（Party.layer）
# economy.ext: 国の穀物の備蓄を輸入で積む形（W-239。FS-25）の買い足しの指値。商社はこの指値を島の
# 値段として輸入を決める（trade/traders.py の prospects）
RESERVE_IMPORT = "reserve_import"
# economy.ext: 前のターンの国の穀物の備蓄の様子（{"short": 買い足しが埋まらなかったか,
# "home_unsold": 島の売り手の穀物の売れ残り}）。輸入で積む形に入るかを決める
RESERVE_SEEN = "reserve_seen"
RESERVE_REFILL = "food_reserve_refill"  # island.scratch: このターンの穀物の備蓄の買い足しの注文
# island.scratch: 物がないときの海外の食料商人の売り（注文, 削ったか, 商人の値段）
FOOD_MERCHANT = "food_merchant"
# economy.ext: LB-50 の 3 版（power.owners_keep_food が入のときだけ書く）。前のターンの市場の段の
# 資本家階級の食料の取り分（家計に残る売りの量 × 層の人数の割合。財 → 量）。次のターンの生産の段が、
# 電気代の前に手元に残す食べ物の額（owners_food_keep）を数えるのに使う
OWNERS_FOOD_CAPS = "owners_food_caps"
# island.scratch: 家計の買い注文の、財 → [取り置いた額, 一番低い指値, 一番高い指値]（W-346。家計の
# 画面の記録だけ。_note_household_orders）
HOUSEHOLD_ORDERS = "household_orders"
# island.scratch: 家計が財ごとに払った額（代金・運賃・消費税。直売・屋台の小売りも。W-346 の
# 記録だけ）
HOUSEHOLD_SPENT = "household_spent"
# 統計（W-346。家計の画面。記録だけで計算には使わない）: 使う額の予定（電気・小売りの代金・品物と
# サービスの合計）、品物とサービスの予算、電気に払った額、住宅の資材に払った額（使う額の予定の外）、
# 財ごとの取り置いた額と使った額、買えなかった分があった財の指値の範囲（一番低い・一番高い）。
# 財ごとの額と指値は暮らしの買い物だけで、住宅の資材は入れない
HOUSEHOLDS_PLANNED = "households.planned"
HOUSEHOLDS_BUDGET = "households.budget"
HOUSEHOLDS_POWER = "households.power"
HOUSEHOLDS_HOUSING = "households.housing"
HOUSEHOLDS_RESERVED = "households.reserved."
HOUSEHOLDS_SPENT = "households.spent."
HOUSEHOLDS_LIMIT_LOW = "households.limit_low."
HOUSEHOLDS_LIMIT_HIGH = "households.limit_high."


@dataclass
class _StateBidBudget:
    """予算を割り振られた施設が、原料の指値の引き上げに使える残り。"""

    remaining: int


@dataclass
class Party:
    """注文を出した者。"""

    kind: str
    name: str  # 約定の記録に残す名前（fac:12、hh:general、gov）
    payer: Payer  # 買うときに払う側、売るときに代金を受け取る側
    freight: int = 0  # 運賃の率（1万分の1）
    tax: int = 0  # 消費税の率（家計が税のかかる財を買うとき）
    facility: Facility | None = None
    layer: str | None = None
    reserved: int = 0  # 取り置いたお金（買い注文）
    public: bool = False  # 公務の施設（学校と大学）の買い注文（政府の消費に数える）
    site: tuple[int, int] | None = None  # 物の出入りのマス（商社と海運業は港。運ぶ道のりに使う）
    # 港がいくつもある島の物の出入りのマス（動いている港の全部。取引の相手に一番近い港から数える。
    # W-317）。空なら site だけ
    sites: tuple[tuple[int, int], ...] = ()
    gap: int = 0  # 海外の商人の売り: 計画経済の島で、政府が1単位ごとに払う公定価格との差
    # 取り置きを分け合う注文（家計の食料の段。最初の段がまとめて取り置き、払いはそこから引く）
    pool: Party | None = None
    clearance: bool = False  # 施設の売れ残りの値引きの売り（MK-41。売れ行きの見込みに数えない）
    fuel_reserve: bool = False  # 火力発電所の燃料の買い足し（需要・品不足・買い上がりから除く）
    fuel_use: int = 0  # 買い足しを出した発電所が、次のターンに使う見込みの燃料の量（FM-97）
    at_ask: bool = False  # 燃料の切れる発電所の、売り手の言い値での買い足し（FM-103）
    # 国の穀物の備蓄の買い足し（W-328。food_reserve.refill_not_demand。需要・品不足・買い上がりの
    # 判断から除く。家計と施設が買いたい量ではなく、国の倉庫の積み増し）
    stockpile: bool = False
    # 計画経済の商社の輸出の計画の分の買い（PL-62。配る順は国営施設と同じ、生産目標の需要から除く）
    export_plan: bool = False
    state_bid_limit: int = 0  # 国庫直轄の原料の指値を売りに合わせる上限（板の値段。0 は対象外）
    state_bid_budget: _StateBidBudget | None = None  # 割り振りがある施設は原料の注文間で共有する
    expiring: bool = False  # 指値を付けても、今夜捨てられる組として引き渡す売り（W-297）
    keeps: bool = False  # 指値なしでも、次のターンへ持ち越せる売り（商社が島に戻した荷。W-381）
    # 工事の資材の買いで、指値が積算の値段（economy/prices.py の material_limit）のままの注文。
    # 民営の工事が買い負けて上げた指値（W-292）や、値幅の上端まで払う直しの注文は偽（積算の
    # 見直しの「工事が買えた」に数えない。material_reprice_by_estimate）
    estimate: bool = False
    # 軍の待たない買い（MI-73）の指値を、足りる値段まで上げてよい上限。0 は上げない
    reach: int = 0

    @property
    def by_estimate(self) -> bool:
        """積算の値段で待つ買い手か（工事・インフラ・設備の直しの資材と、軍の待つ買い MI-73）。"""
        return self.kind in MATERIAL_BUYERS or (self.kind == STORE and self.estimate)


def army_party(buyer: Payer, reach: int | None) -> Party:
    """国の倉庫へ買う注文の買い手。reach は軍の買い（MI-73）の、上げてよい上限（0 は積算の値段で
    待つ。None は軍の買いでないか、MI-73 が切）。"""
    party = Party(STORE, ledger.GOV, buyer)
    if reach is not None:
        party.reach, party.estimate = reach, not reach
    return party


def stock_keys(party: Party) -> tuple[Any, ...]:
    """売りが在庫を分け合う組。値引きの売り（MK-41）と 2 巡目が、売れ残りより多く売らないように
    数える。国の倉庫の売りはみな 1 つの倉庫から出るが、契約で届いて市場に出した荷の値引き（MK-66）
    は、その荷の売れ残りからだけ出す（備蓄や決まった売りの分を安く売らない）。"""
    if party.kind == STORE and party.layer == IMPORTED:
        return party.name, (party.name, IMPORTED)
    return (party.name,)


def outlet_only(party: Party) -> bool:
    """アウトレット（_outlet）の中だけで売る売り: 契約で届いて市場に出した国の荷の値引き（MK-66）。

    板寄せの後の買い足し（発電所の燃料 FM-63・FM-103、船の燃料 SH-08）と、輸出の契約で売る分の
    政府の買い（W-309）は、売れ残りを安い順に買う。そこに値引きの指値のまま並べると、国の荷が
    作り手のふだんの荷より先に売れる。同じ荷は、国のふだんの売り（在庫を分け合う。stock_keys）が
    島の今の値段で並べている。"""
    return party.clearance and party.kind == STORE


@dataclass
class Book:
    """財ごとの注文。"""

    buys: list[tuple[Order, Party]] = field(default_factory=list)
    sells: list[tuple[Order, Party]] = field(default_factory=list)


def unsold_stock(book: Book, sold: list[int]) -> dict[Any, int]:
    """在庫を分け合う組（stock_keys）ごとの、板寄せの後の売れ残り。値引きの売り（MK-41）は、ふだんの
    売りに出した在庫の出し直しなので、出した量は数えず、売れた量だけ引く。"""
    left: dict[Any, int] = {}
    for i, (order, party) in enumerate(book.sells):
        offered = 0 if party.clearance else order.quantity
        for key in stock_keys(party):
            left[key] = left.get(key, 0) + offered - sold[i]
    return left


def draw_unsold(left: dict[Any, int], party: Party, want: int) -> int:
    """売れ残り left（unsold_stock）から、party の売り want を取れるだけ取って、取った量を返す。"""
    keys = stock_keys(party)
    qty = max(0, min(want, *(left.get(key, 0) for key in keys)))
    for key in keys:
        left[key] = left.get(key, 0) - qty
    return qty


# 市場の記録に残す、注文を出した者の別（W-72・W-258。画面の品目のページで、誰が買えなかったかを
# 見せる。計算には使わない）。施設は国営と民営に分け、商社と海外の商人は輸出入として分ける
GROUP_STATE = "state"  # 国営の施設（その工事・修理の資材を含む）
GROUP_PRIVATE = "private"  # 民営の施設（同上）
GROUP_TRADER = "trader"  # 商社（輸出の買いと輸入の売り）
GROUP_MERCHANT = "merchant"  # 海外の商人
GROUP_HOUSEHOLD = "household"  # 家計
GROUP_WAREHOUSE = "warehouse"  # 国の倉庫（備蓄・決まった売り買いなど。輸出の契約の分は下の別）
# 国の倉庫のうち、輸出の二国間契約で売る分を政府が買う注文（W-346。前は国の倉庫に入れていた）
GROUP_CONTRACT = "contract"
GROUP_GOVERNMENT = "government"  # 政府の工事（公共事業・国の住宅・首都の建て替え）
BUYER_GROUPS = (
    GROUP_STATE,
    GROUP_PRIVATE,
    GROUP_TRADER,
    GROUP_MERCHANT,
    GROUP_HOUSEHOLD,
    GROUP_WAREHOUSE,
    GROUP_CONTRACT,
    GROUP_GOVERNMENT,
)


def party_group(config: GameConfig, party: Party) -> str:
    """注文を出した者の別（BUYER_GROUPS のどれか）。"""
    if party.kind in (HOUSEHOLD, SUBSISTENCE):
        return GROUP_HOUSEHOLD
    if party.kind == STORE:
        if party.payer.item == traders.CONTRACT_SUPPLY:
            return GROUP_CONTRACT
        return GROUP_WAREHOUSE
    if party.kind == MERCHANT:
        return GROUP_MERCHANT
    f = party.facility
    if f is None:  # 公共事業・国の住宅・首都の建て替え
        return GROUP_GOVERNMENT
    return facility_group(config, f)


def buys_for_abroad(config: GameConfig, party: Party) -> bool:
    """島の外へ売るために買う買い手か（海外の商人と、商社の輸出の買い。商社の建物の工事と修理は
    除く）。"""
    f = party.facility
    trader = party.kind == FACILITY and f is not None and trade.is_trader(config, f)
    return trader or party.kind == MERCHANT


def facility_group(config: GameConfig, f: Facility) -> str:
    """施設 f の出す注文の別（商社・民営の施設・国営の施設）。"""
    if trade.is_trader(config, f):
        return GROUP_TRADER
    return GROUP_PRIVATE if f.owner == OWNER_PRIVATE else GROUP_STATE


def _by_group(
    config: GameConfig,
    orders: Sequence[tuple[Order, Party]],
    filled: Sequence[int],
    result: auction.Result | None = None,
) -> dict[str, list[int]]:
    """注文の量と約定した量を、注文を出した者の別ごとに足す（[注文した量, 約定した量]）。買い手の
    4 つ目（注文に出さなかった量）は、市場の記録を作る時に足す（_with_left_out）。

    売れ残りの値引きの売り（MK-41）は、1回目に出して売れ残った分の出し直しなので、注文の量に
    2度数えず、約定した量だけ足す（市場の記録の supply と同じ数え方）。

    買いの注文（result を渡したとき）は、3つ目に「品物が足りずに買えなかった量」を足す（W-346）:
    買えなかった量のうち、指値が市場の値段（ふだんの板寄せの約定の値段）に届いていた注文の分と、
    売りが1つも出ていなかったときの全部。残り（買えなかった量 − 3つ目）は「指値が届かなかった
    量」で、売りがあったのに折り合わなかったとき（約定なし）の全部もこちら。記録だけで計算には
    使わない。"""
    out: dict[str, list[int]] = {}
    size = 2 if result is None else 3
    for k, (order, party) in enumerate(orders):
        row = out.setdefault(party_group(config, party), [0] * size)
        got = filled[k] if k < len(filled) else 0
        if not party.clearance:
            row[0] += order.quantity
        row[1] += got
        if result is not None and order.quantity > got and _short_of_goods(order, result):
            row[2] += order.quantity - got
    return out


def _short_of_goods(order: Order, result: auction.Result) -> bool:
    """買い注文の買えなかった分が「品物が足りなかった」か（偽なら「指値が届かなかった」。W-346）。

    売りが1つもなければ品物が足りない。売りがあって1つも約定しなければ、どの買いの指値も売りの
    指値に届かなかった（気配の値段は売りと買いの指値の真ん中なので、指値と比べない）。約定が
    あれば、指値が市場の値段以上なら、その値段で買う気があったのに物が足りなかった（_outlet の
    short と同じ見分け方）。"""
    if result.supply <= 0:
        return True
    if result.volume <= 0:
        return False
    return auction.buy_limit(order, result.high) >= result.price


# 買いたかったのに注文に出さなかった量（island.scratch: 財 → 量。値段の見直しなどの計算が読む）。
# 買い手の別ごとの内訳は、名前の後ろに _by を付けた所（財 → 別 → 量）に残す。内訳は市場の記録に
# 残して画面で見せるだけで、計算には使わない（UI-119 の⑤）
WANTED = "wanted"  # 売りに出ていなくて注文しなかった量
UNPLACED = "unplaced"  # 売りに出ている量（の取り分）で止まって注文しなかった量


def _leave_out(island: IslandState, key: str, good: str, qty: int, group: str) -> None:
    """買い手の別 group の、注文に出さなかった量 qty を、財ごとの合計 key（WANTED か UNPLACED）と
    その内訳に足す。"""
    total = island.scratch.setdefault(key, {})
    total[good] = total.get(good, 0) + qty
    if qty > 0:
        rows = island.scratch.setdefault(f"{key}_by", {}).setdefault(good, {})
        rows[group] = rows.get(group, 0) + qty


def _with_left_out(
    island: IslandState, good: str, groups: dict[str, list[int]], *keys: str
) -> dict[str, list[int]]:
    """市場の記録の買い手の別 groups（_by_group）の 4 つ目に、注文に出さなかった量を足す（注文が
    1 つもなかった別も足す）。keys は、その記録の買いたかった量（demand）に入れた合計の名前。"""
    left: dict[str, int] = {}
    for key in keys:
        for group, qty in island.scratch.get(f"{key}_by", {}).get(good, {}).items():
            left[group] = left.get(group, 0) + qty
    for group in left:
        groups.setdefault(group, [0, 0, 0])
    return {group: [*row, left.get(group, 0)] for group, row in groups.items()}


def per_good(taxes: int | Mapping[str, int]) -> Any:
    """財ごとの消費税の率（1つの率なら、どの財にもその率）。"""
    if isinstance(taxes, Mapping):
        return taxes
    rate = int(taxes)
    return defaultdict(lambda: rate)


def gross_cost(net: int, qty: int, freight: int, tax: int) -> int:
    """値段 net で qty 買ったときに払う額の合計（代金 + 運賃 + 消費税）。"""
    amount = money_of(net, qty)
    return amount + part(amount, freight) + part(amount, tax)


def net_limit(gross: int, freight: int, tax: int) -> int:
    """運賃と税を含めて gross まで払えるときの、板寄せに出す指値: 「指値 ＋ 運賃 ＋ 税」（どれも
    切り捨て）が gross を超えない一番高い値段。

    割り算で戻すだけだと、運賃と税の切り捨ての端数の分だけ1つ低くなり、「前の値段の値幅の上端
    ＋ 運賃」で決めた買いの指値が上端より1低くなって、上端に張り付いた売りと最初のターンにほぼ
    必ずすれ違った（2026-11-01 の価格の決まり方の見直し）。"""
    net = gross * BASIS // (BASIS + freight + tax)
    while net + 1 + part(net + 1, freight) + part(net + 1, tax) <= gross:
        net += 1
    return net


def seller_limit(ask: int, freight: int, high: int) -> int:
    """運賃を払った後に ask が手元に残る指値（切り上げ）。ただし前の値段の値幅の上端 high まで
    （希望価格は1ターンに値幅ずつ動く）。
    """
    return min(high, -(-ask * BASIS // max(1, BASIS - freight)))


def _lowest_ask(ctx, island: IslandState, order: Order, party: Party, good: str) -> int:
    """売りの注文の売り手が受け入れる一番安い値段: 施設が作った物なら、作る費用（unit_floor）
    に運賃を足した額（指値より高くはしない）。費用のわからない売り手（国の倉庫・商社など）は指値。"""
    f = party.facility
    assert order.limit is not None
    if f is None:
        return order.limit
    wage = f.economy.get("wage", 0)
    rate = party.freight
    if freight_rates.by_weight(ctx.config):
        # 注文の率は売る物だけの率。費用に入れる原料の運賃は、原料ごとの率を持つ施設の率で数える
        rate = freight_rates.facility_rates(island, ctx.defs, ctx.config).get(f.id, 0)
    floor = subsidized_floor(
        island, ctx.defs, ctx.config, f, good, island.economy.prices, wage, rate, ctx.turn
    )
    if floor <= 0:
        return order.limit
    return min(order.limit, -(-floor * BASIS // max(1, BASIS - party.freight)))


def floored_limit(ask: int, floor: int, freight: int, high: int) -> int:
    """seller_limit で値幅の上端まで抑えるが、費用 floor（運賃を払った後に残る額）より安くはしない。

    作り方を替えて残った物に、作る費用を下限にする。ふだんの売りは値幅の上端まで下げて売る
    （seller_limit）。作った物まで設備の傷みを含む費用より安く出さないと、買い手の付け値が費用に
    届かない財（嗜好品・石材・自動車）の取引が1年止まる島が、標準の計画の 300 ターンで main より
    増えた（2026-10-20）。
    """
    if floor <= 0:
        return seller_limit(ask, freight, high)
    return max(seller_limit(ask, freight, high), -(-floor * BASIS // max(1, BASIS - freight)))


def layer_share(offered: int, planned: int, all_planned: int) -> int:
    """売りに出ている量 offered のうち、使う額 planned の層が買いに出せる量（使う額の割合で分け、
    切り上げる）。切り捨てると、売り手に 1 単位の 1000 分の 1 ほどの端数（商社の輸入の残りなど）が
    残ったとき、どの層も 0 しか注文できず、売りと買いたい量があるのに1年以上約定しない市場ができた
    （嗜好品。2026-10-20 の測り）。層ごとの切り上げで合計が売りに出ている量を少し超えても、
    板寄せが分ける。"""
    if offered <= 0 or planned <= 0:
        return 0
    return -(-offered * planned // max(1, all_planned))


def consumer_tiers(
    budget: int,
    price: int,
    tiers: list[float],
    freight: int,
    tax: int,
    current: int = 0,
    low_tiers: list[float] | None = None,
) -> list[tuple[int, int]]:
    """消費財の注文（量, 指値）の段。

    指値はいつもの値段 price の tiers 倍で、運賃と税は量を決めるときに足す。今の値段 current が
    いつもの値段の一番下の段より安いときは、今の値段の low_tiers 倍の段も足す（値下がりした分だけ
    多く買う。フェーズ2-2 の需要の見直し）。

    指値の高い段から順に「その値段で budget を使い切る量」になるまで足していくので、値段が
    p の段まで約定すると budget ÷ p だけ買う（使う額は値段によらずほぼ budget。
    高いほど少なく買い、安いほど多く買う）。
    """
    limits = {scale_price(price, tier) for tier in tiers}
    if current > 0 and low_tiers and current < min(limits):
        limits |= {scale_price(current, tier) for tier in low_tiers}
    out = []
    bought = 0
    for limit in sorted(limits, reverse=True):
        if limit <= 0:
            continue
        total = qty_for(budget, limit + part(limit, freight) + part(limit, tax))
        if total > bought:
            out.append((total - bought, limit))
            bought = total
    return out


def elastic_orders(
    want: int,
    full: int,
    centre: int,
    elasticity: float,
    multiples: list[float],
    band: tuple[int, int],
    budget: int,
    freight: int,
    tax: int,
    extra: tuple[int, ...] = (),
) -> list[tuple[int, int]]:
    """値段が高いほど少なく買う曲線の注文（量, 指値）の段（高い指値から。LB-44、回3 の家計の予算の
    買い方と同じ形）。

    真ん中の値段 centre の multiples 倍の段ごとに、その値段で買う量（累積）を
    「want ×（倍率）^(−elasticity)」にし、目安まで全部埋める量 full と、その値段で budget（運賃と
    税を含む）で買える量までにする。指値は前の値段の値幅の上端 high まで（1ターンに値幅より高くは
    上がらない。上端より高い段は上端にまとめる）。指値 p の注文は p 以下の値段で約定するので、値段が
    p の段のとき買う量は p 以上の段の量の和（累積の量）になる。前の値段の値幅の下端 low より安い段は
    出さない（そのターンには約定しないのに、市場の記録で買えなかった量に数えられ、売り手が品不足と
    見て作りすぎる。計画経済では生産目標に入る）。band は前の値段の値幅（low, high）。

    extra は倍率の段のほかに置く値段の段（家計の電気は前の電気料金の値幅の中に等しい間隔で置く。
    LB-47）。上端より高い段は上端に、下端より安い段は出さないのは倍率の段と同じ。
    """
    low, high = band
    prices = [scale_price(centre, m) for m in multiples] + list(extra)
    levels = sorted({max(1, min(high, p)) for p in prices})
    levels = [p for p in levels if p >= low]
    out: list[tuple[int, int]] = []
    placed = 0
    for limit in reversed(levels):
        amount = min(full, round_money(want * (limit / max(1, centre)) ** -elasticity))
        amount = min(amount, qty_for(budget, limit + part(limit, freight) + part(limit, tax)))
        if amount > placed:
            out.append((amount - placed, limit))
            placed = amount
    return out


def curve_cost(orders: list[tuple[int, int]], freight: int, tax: int) -> int:
    """elastic_orders の段の注文で、どの値段で約定しても払う額の上限（運賃と税を含む）: 指値 p の段
    まで約定すると、p 以上の段の量の和を p 以下で払う。"""
    most = 0
    total = 0
    for qty, limit in orders:  # 高い指値から
        total += qty
        most = max(most, gross_cost(limit, total, freight, tax))
    return most


def curves_cost(
    curves: Mapping[str, list[tuple[int, int]]], freight: int, taxes: Mapping[str, int]
) -> int:
    """財ごとの段の注文（財 → 段）の、払う額の上限（curve_cost）の合計。"""
    return sum(curve_cost(t, freight_on(freight, g), taxes[g]) for g, t in curves.items())


def food_split(
    need: int,
    values: dict[str, float],
    nutritions: dict[str, int],
    caps: dict[str, int],
    prefs: Mapping[str, float],
    elasticity: float,
) -> dict[str, int]:
    """好みの献立 D（LB-20）: 食料の要る量 need（栄養）を、好みと値段の重みで財ごとの注文の量に
    分ける。

    values は質を足した栄養あたりの値段、nutritions は1単位の栄養（1000 分の 1）、caps は
    いま売りに出ている量（書いていない財は 0）、prefs は好みの重み a（food_prefs。空なら
    どの財も同じ）。財の重みを a ×（値段 ÷ 売りに出ている財の一番安い値段）^(−elasticity) に
    して分ける（現実の家計は好みと多様性で分けて食べ、少し安いだけの財に寄り切らない）。売りの量は
    上限としてだけ使い、上限で止まった分は残りの財で同じ重みで分け直す。好みの財がみな止まれば、
    残りは好みにない財も安い順に詰め、それでも足りない分は一番安い財に足す。
    """
    if need <= 0 or not values:
        return {}

    def nutrition_of(good: str, qty: int) -> int:
        return qty * nutritions[good] // QUANTITY_SCALE

    order = sorted(values, key=lambda g: (values[g], g))
    room = {g: nutrition_of(g, caps.get(g, 0)) for g in order}
    open_goods = [g for g in order if room[g] > 0]
    got = dict.fromkeys(order, 0)
    if open_goods:
        cheapest = values[open_goods[0]]
        weights = {
            g: (prefs.get(g, 0.0) if prefs else 1.0) * (values[g] / cheapest) ** -elasticity
            for g in open_goods
        }
        active = [g for g in open_goods if weights[g] > 0]
        left = need
        while left > 0 and active:
            total = sum(weights[g] for g in active)
            for g in active:
                got[g] += min(room[g] - got[g], int(left * weights[g] / total))
            rest = need - sum(got.values())
            if rest == left:  # 切り捨ての端数だけが残った
                break
            left = rest
            active = [g for g in active if got[g] < room[g]]
        for g in sorted(open_goods, key=lambda g: (-weights[g], values[g], g)):  # 端数と止まった分
            got[g] += max(0, min(room[g] - got[g], need - sum(got.values())))
    left = need - sum(got.values())
    if left > 0:  # 足りない分は一番安い財に足して、買えるだけ買う
        got[(open_goods or order)[0]] += left
    return {g: -(-n * QUANTITY_SCALE // nutritions[g]) for g, n in got.items() if n > 0}


def food_cheapest(
    need: int,
    values: dict[str, float],
    costs: dict[str, float],
    nutritions: dict[str, int],
    caps: dict[str, int],
) -> dict[str, int]:
    """一番安く満たす献立 L（LB-20）: 食料の要る量 need を、栄養あたりの値段 costs（質を足さない）の
    安い順に、いま売りに出ている量 caps（書いていない財は 0）まで詰めた注文の量。

    詰めきれない分は、売りに出ている財のうち質を足した栄養あたりの値段（values）の一番安い財に足す
    （好みの献立 D と同じ。売りに出ていない財の値段は前のままで、ほかの食料が値上がりすると一番安く
    見え、ない物を注文して食べられなくなる。回3）。
    """
    if need <= 0 or not values:
        return {}
    got = dict.fromkeys(values, 0)
    left = need
    for g in sorted(values, key=lambda g: (costs[g], g)):
        take = max(0, min(caps.get(g, 0) * nutritions[g] // QUANTITY_SCALE, left))
        got[g] += take
        left -= take
    if left > 0:
        order = sorted(values, key=lambda g: (values[g], g))
        open_goods = [g for g in order if caps.get(g, 0) > 0] or order
        got[open_goods[0]] += left
    return {g: -(-n * QUANTITY_SCALE // nutritions[g]) for g, n in got.items() if n > 0}


def upgrade_food(
    cheap: dict[str, int], best: dict[str, int], unit: dict[str, int], cap: int
) -> dict[str, int]:
    """一番安く満たす献立 cheap（L）から、予算 cap に収まる分だけ好みの献立 best（D）へ寄せる。

    unit は1単位の見込みの値段（運賃と税を含む）。cap が cheap の費用以下なら cheap のまま、
    best の費用以上（または best のほうが安い）なら best、その間は費用の割合で両方を混ぜる
    （食費の上限を使い切ることは求めない。D で足りれば残りは手元に残る）。
    """

    def cost(basket: dict[str, int]) -> int:
        return sum(money_of(unit[g], q) for g, q in basket.items())

    low, high = cost(cheap), cost(best)
    if high <= low:  # 好みの献立のほうが安い
        return best
    if cap <= low:
        return cheap
    mix = min(1.0, (cap - low) / (high - low))
    goods = sorted(set(cheap) | set(best))
    out = {
        g: round_money(cheap.get(g, 0) + mix * (best.get(g, 0) - cheap.get(g, 0))) for g in goods
    }
    return {g: q for g, q in out.items() if q > 0}


def upgrade_cap(cheap: dict[str, int], best: dict[str, int], menu: FoodMenu, budget: int) -> int:
    """MK-55: upgrade_food の予算 cap（見込みの値段 menu.unit で数えた額）のうち、寄せた献立を
    指値（値幅の上端、運賃と税を含む）で全部買っても budget に収まる所。cheap を指値で買えなければ
    cheap の費用（寄せない）、best を指値で買えれば best の費用（どこまでも寄せてよい）。その間は、
    どちらの値段で数えても費用が寄せる割合に比例するとみて、同じ割合の所。"""

    def at_unit(basket: dict[str, int]) -> int:
        return sum(money_of(menu.unit[g], q) for g, q in basket.items())

    def at_limit(basket: dict[str, int]) -> int:
        return sum(
            gross_cost(menu.limits[g], q, freight_on(menu.rate, g), menu.tax[g])
            for g, q in basket.items()
        )

    low_u, high_u = at_unit(cheap), at_unit(best)
    low_l, high_l = at_limit(cheap), at_limit(best)
    if high_u <= low_u or high_l <= low_l or budget >= high_l:
        return high_u
    if budget <= low_l:
        return low_u
    return low_u + (high_u - low_u) * (budget - low_l) // (high_l - low_l)


def food_prefs(defs: Defs, config: GameConfig, income: float) -> dict[str, float]:
    """家計の層の好みの重み a（LB-20。食料の財ごと、合計 1）。

    島の初めの値段のときに、たっぷり食べられる家計の栄養の割合が目標（household.food_target）に
    なる重み: a = 目標 ×（質を足した栄養あたりの初めの値段 ÷ その一番安い値段）^ e
    （e は household.food_elasticity）。目標は、層の実質の使う額の倍率 income
    （needs.real_income）が 1（household.base_income）のとき base、
    household.food_target_rich_income 倍のとき rich で、その間は倍率の log の割合で取る（所得の
    高い家計ほど主食の穀物が減り、肉・魚・加工食品が増える。現実の食べ方）。目標に書いていない
    財の重みは 0（好みの財が売り切れたときだけ食べる）。
    """
    settings = config.get("household")
    target = settings["food_target"]
    rich_income = settings["food_target_rich_income"]
    elasticity = settings["food_elasticity"]
    t = 0.0
    if income > 1 and rich_income > 1:
        t = min(1.0, math.log(income) / math.log(rich_income))
    start = initial_prices(defs, config)
    foods = sorted(g for g, d in defs.goods.items() if "food" in d)
    base = {
        g: start.get(g, 1)
        / (defs.goods[g]["food"]["nutrition"] * (1 + defs.goods[g]["food"].get("quality", 0)))
        for g in foods
    }
    lowest = min(base.values(), default=1.0)
    weights = {
        g: ((1 - t) * target["base"].get(g, 0.0) + t * target["rich"].get(g, 0.0))
        * (base[g] / lowest) ** elasticity
        for g in foods
    }
    total = sum(weights.values())
    return {g: w / total for g, w in weights.items()} if total > 0 else {}


@dataclass
class FoodMenu:
    """食料の注文を組むのに使う、財ごとの数（島で1ターンに1つ。好みの重み prefs だけは家計の層
    ごと）。"""

    values: dict[str, float]  # 質を足した栄養あたりの値段
    nutritions: dict[str, int]  # 1単位の栄養（1000 分の 1）
    qualities: dict[str, float]
    unit: dict[str, int]  # 1単位の見込みの値段（運賃と税を含む）
    limits: dict[str, int]  # 指値（値幅の上端）
    rate: int  # 運賃の率（財の率は freight_on で取る）
    tax: dict[str, int]  # 財ごとの消費税の率（計画経済の島は小売 ÷ 卸 − 1。PL-60）
    elasticity: float  # 好みの献立の値段への反応 e（household.food_elasticity）
    prefs: dict[str, float] = field(default_factory=dict)  # 好みの重み a（food_prefs）

    def __post_init__(self) -> None:
        self.tax = per_good(self.tax)

    def costs(self) -> dict[str, float]:
        """栄養あたりの値段（質を足さない）。"""
        return {g: v * (1 + self.qualities.get(g, 0)) for g, v in self.values.items()}


def food_orders(
    need: int,
    caps: dict[str, int],
    menu: FoodMenu,
    food_budget: int,
    budget: int,
    within_budget: bool = False,
) -> dict[str, tuple[int, int]]:
    """食料の要る量 need（栄養）を、いま売りに出ている量 caps で財ごとに割り振った注文
    （量, 指値）。

    一番安く満たす献立 L（food_cheapest）から、必需品の上限 food_budget に収まる分だけ好みの
    献立 D（food_split）へ寄せ（upgrade_food）、使う額 budget を超える分は、どの財も同じ割合で
    減らす。within_budget（MK-55、household.food_within_budget）のときは、寄せるのを、寄せた献立を
    指値で全部買っても budget に収まる所までにする（お金の足りない家計は、量を減らす前に安い食料へ
    替える）。
    """
    cheap = food_cheapest(need, menu.values, menu.costs(), menu.nutritions, caps)
    best = food_split(need, menu.values, menu.nutritions, caps, menu.prefs, menu.elasticity)
    if within_budget:
        food_budget = min(food_budget, upgrade_cap(cheap, best, menu, budget))
    amounts = fill_rounding(upgrade_food(cheap, best, menu.unit, food_budget), need, menu)
    plan = {g: (q, menu.limits[g]) for g, q in sorted(amounts.items())}
    cost = sum(
        gross_cost(lim, q, freight_on(menu.rate, g), menu.tax[g]) for g, (q, lim) in plan.items()
    )
    if cost > budget and cost > 0:
        plan = {g: (q * budget // cost, lim) for g, (q, lim) in plan.items()}
    return plan


def fill_rounding(amounts: dict[str, int], need: int, menu: FoodMenu) -> dict[str, int]:
    """量の丸めと栄養の切り捨てで要る量 need（栄養）に届かなければ、量の一番多い財に足す（人数の
    少ない層は量が 1000 分の 1 の単位で数個しかなく、財が増えると丸めで毎ターン少し飢えた）。"""
    got = sum(q * menu.nutritions[g] // QUANTITY_SCALE for g, q in amounts.items())
    if amounts and got < need:
        good = max(amounts, key=lambda g: (amounts[g], g))
        amounts[good] += -(-(need - got) * QUANTITY_SCALE // menu.nutritions[good])
    return amounts


def food_floor(
    need: int, caps: dict[str, int], offered: dict[str, int], menu: FoodMenu, hungry: bool
) -> int:
    """食料の要る量 need（栄養）を、一番安く満たす献立で、全部を指値（menu.limits）で買う額（運賃と
    税を含む。LB-53）。飢えている家計（hungry）は、ほかの層の分にも手を伸ばす献立で数える（食料が
    1 つも売りに出ていなければ、飢えていない家計と同じ数え方。買いたい量の記録に使う）。"""
    basket = hungry_cheapest(need, caps, offered, menu) if hungry else {}
    if not basket:
        cheap = food_cheapest(need, menu.values, menu.costs(), menu.nutritions, caps)
        basket = fill_rounding(cheap, need, menu)
    return sum(
        gross_cost(menu.limits[g], q, freight_on(menu.rate, g), menu.tax[g])
        for g, q in basket.items()
    )


def food_unmet(
    need: int,
    caps: dict[str, int],
    plan: dict[str, tuple[int, int]],
    goods: Sequence[str],
    menu: FoodMenu,
    food_budget: int,
    budget: int,
    within_budget: bool = False,
) -> dict[str, int]:
    """売りに出た量の取り分 caps で止まって注文しなかった好みの食料の量（MK-54・W-355、MK-56・
    W-359）。

    財 goods ごとに、その財だけ要る量 need いっぱい売りに出ていたとしたとき（ほかは今の取り分の
    まま）に food_orders が出す注文の量から、今の注文 plan の量を引く（売りに出ていない食料の
    買いたい量と同じ式。好みと予算で寄せる量なので、取り分が止めなければ 0）。within_budget は
    今の注文 plan を組んだときと同じ（MK-55。寄せた献立が予算に収まる所までしか寄せない）。
    """
    more: dict[str, int] = {}
    if need <= 0:
        return more
    for good in goods:
        enough = -(-need * QUANTITY_SCALE // menu.nutritions[good])
        if caps.get(good, 0) >= enough:  # 取り分で止まることはない
            continue
        maybe = food_orders(need, {**caps, good: enough}, menu, food_budget, budget, within_budget)
        extra = maybe.get(good, (0, 0))[0] - plan.get(good, (0, 0))[0]
        if extra > 0:
            more[good] = extra
    return more


def hungry_food_orders(
    need: int,
    shares: dict[str, int],
    offered: dict[str, int],
    menu: FoodMenu,
    budget: int,
    steps: list[float],
    ratios: tuple[float, ...] = (),
    within_budget: bool = False,
) -> list[tuple[str, int, int]]:
    """飢えている家計の食料の注文（財, 量, 指値）の並び（回3。W-285 で作り直した）。急ぐ段から
    並べる。

    まず要る量 need を、ふだんと同じく人数の割合の分（shares）で好みの献立（food_split）
    にし、足りない分は、売りに出ている量（offered）の残りの多い財から足す（ほかの層の分にも手を
    伸ばす。足す先を主な食料に絞り、売りに出た量の少ない財の値段だけが跳ね上がらないように）。
    その献立 b を要る量の累積の割合 steps の段に分け（段 j の量は (F_j − F_{j−1}) × b）、段 j の
    指値を、今の値段の値幅の上端（menu.limits。このターンに市場が動ける一番上）×
    min(1, B ÷ (F_j × W)) にする。B は食費の限り budget（預金を崩す分を含む）、W は献立の全部を
    上端で買う額。上端で全部は買えない層（B < W）は、B ÷ W の所にも段を置く（上端で約定すれば食費の
    限りいっぱいまで買える。W-280）。

    要る量の全部を上端で買える層は全部の段を上端で出し（今の値段の近くまで買い上がる）、足りない層は
    払える値段まで段の指値が下がる（値段が上がるほど、お金の少ない層から締め出される。Sen の見方）。
    どの財がどの1つの値段で約定しても、約定する段の額の合計は B を超えない（段 j の指値 p_j で段 j
    までが約定すると F_j × b × p_j ≦ B。財をまたいでも、財ごとの額が B ÷ W × その財の上端の額を
    超えないので合計で B 以下）。前は指値の基準を「飢える前の値段」にしていたが、飢えていない
    ターンにしか書き換わらず、長い飢饉では今の値段よりずっと低いまま残り、お金のある層まで要る量の
    半分しか買えなかった（none 種 1 T277 島 5）。

    within_budget（MK-55 の 2 版、household.food_within_budget）のときは、献立を指値で全部買うと
    食費の限りを超える層は、段に分ける前に、層の取り分から先に詰めた一番安く満たす献立へ寄せる
    （cheaper_hungry_basket。お金の足りない家計は、量を減らす前に安い食料へ替える）。
    """
    if need <= 0 or budget <= 0:
        return []
    basket = hungry_basket(need, shares, offered, menu)
    if within_budget:
        basket = cheaper_hungry_basket(need, basket, shares, offered, menu, budget)
    whole = sum(
        gross_cost(menu.limits[g], q, freight_on(menu.rate, g), menu.tax[g])
        for g, q in basket.items()
    )
    if not basket or whole <= 0:
        return []
    orders: list[tuple[str, int, int]] = []
    placed = dict.fromkeys(basket, 0)  # 財ごとに、前の段までに注文した量
    # 上端で全部は買えない層は、上端で買える所（B ÷ W）にも段を置く（上端で約定したとき食費の限り
    # いっぱいまで買える。W-280。段の切れ目だけだと、その間の分のお金が残って飢えた）
    reach = budget / whole
    marks = sorted(set(steps) | ({reach} if 0 < reach < 1 else set()))
    if 0 < reach < 1 and ratios:
        # 上端より安く約定しても食費の限りいっぱいまで買えるように、上端の ratios 倍の値段で
        # 食費いっぱいになる所にも段を置く（W-282。household.hungry.reach_ratios、既定は無し。
        # 段の切れ目の間で約定すると、払いが減った分のお金が残ったまま飢えた。MK-15 の残る穴）
        marks = sorted(set(marks) | {reach / r for r in ratios if 0 < r < 1 and reach / r < 1})
    for upto in marks:
        if upto <= 0:
            continue
        scale = min(1.0, budget / (upto * whole))
        # 段の量は累積の量の差にする（段ごとに切り捨てると、人数の少ない層は小さい段が 0 になり、
        # 要る量の半分ほどしか注文しないまま飢え続けた。試し遊び1回目の報告の 2）
        for good, qty in basket.items():
            amount = round_money(qty * upto) - placed[good]
            if amount <= 0:
                continue
            placed[good] += amount
            orders.append((good, amount, max(1, int(menu.limits[good] * scale))))
    # 量の丸めで、どれかの財の段の払いの上限（curve_cost）の合計が食費の限りを超えたら、超えなく
    # なるまで、その財の一番安い段から 1 単位ずつ削る
    while orders and _hungry_cost(orders, menu) > budget:
        k = max(range(len(orders)), key=lambda i: (orders[i][1] > 0, -orders[i][2], i))
        good, amount, limit = orders[k]
        orders[k] = (good, amount - 1, limit)
        orders = [o for o in orders if o[1] > 0]
    return orders


def hungry_basket(
    need: int, shares: dict[str, int], offered: dict[str, int], menu: FoodMenu
) -> dict[str, int]:
    """飢えている家計の献立（財 → 量）。要る量 need を人数の割合の分（shares）で好みの献立
    （food_split）にし、足りない分は、売りに出ている量（offered）の残りの多い財から足す。値段の
    指値（menu.limits）には寄らない。"""

    def nutrition(basket: dict[str, int]) -> int:
        return sum(q * menu.nutritions[g] // QUANTITY_SCALE for g, q in basket.items())

    if need <= 0:
        return {}
    split = food_split(need, menu.values, menu.nutritions, shares, menu.prefs, menu.elasticity)
    basket = {g: min(q, shares.get(g, 0)) for g, q in split.items()}
    short = need - nutrition(basket)
    room = {g: max(0, offered.get(g, 0) - basket.get(g, 0)) for g in menu.values}
    for good in sorted(room, key=lambda g: (-room[g] * menu.nutritions[g], g)):
        if short <= 0 or room[good] <= 0:
            break
        qty = min(room[good], -(-short * QUANTITY_SCALE // menu.nutritions[good]))
        basket[good] = basket.get(good, 0) + qty
        short -= qty * menu.nutritions[good] // QUANTITY_SCALE
    basket = {g: q for g, q in sorted(basket.items()) if q > 0}
    return basket if nutrition(basket) > 0 else {}


def hungry_cheapest(
    need: int, shares: dict[str, int], offered: dict[str, int], menu: FoodMenu
) -> dict[str, int]:
    """MK-55 の 3 版（2026-12-21）: 飢えている家計の一番安く満たす献立（財 → 量）。要る量 need を、
    層の取り分 shares（家計に残る売りの量の、人数の割合の分）の内で、栄養あたりの値段（質を足さな
    い。menu.costs）の安い順に詰め、足りない分は、売りに出ている量 offered のうち取り分の外の残りか
    ら、同じく安い順に足す（hungry_basket と同じく、ほかの層の分にも手を伸ばす）。それでも足りなけれ
    ば、足りないまま（売りに出ている量より多くは頼まない）。

    2 版は売りに出ている量 offered だけで詰めたので、軍・備蓄・指値の高い施設（家計より先に約定する
    買い）が安い食料を全部取る場面では、買えない安い食料に食費を寄せ、ほかの買える食料を逃しえた
    （ネオンの見直し #9563 の 3）。"""
    costs = menu.costs()
    order = sorted(menu.values, key=lambda g: (costs[g], g))
    got = dict.fromkeys(order, 0)  # 財 → 栄養
    left = need
    rooms = (
        {g: shares.get(g, 0) for g in order},
        {g: max(0, offered.get(g, 0) - shares.get(g, 0)) for g in order},
    )
    for room in rooms:
        for good in order:
            if left <= 0:
                break
            take = max(0, min(room[good] * menu.nutritions[good] // QUANTITY_SCALE, left))
            got[good] += take
            left -= take
    return {g: -(-n * QUANTITY_SCALE // menu.nutritions[g]) for g, n in got.items() if n > 0}


def cheaper_hungry_basket(
    need: int,
    basket: dict[str, int],
    shares: dict[str, int],
    offered: dict[str, int],
    menu: FoodMenu,
    budget: int,
) -> dict[str, int]:
    """MK-55 の 2 版（2026-12-20、W-238 の残りの 2 回目）・3 版（2026-12-21）: 飢えている家計の献立
    basket（好みの献立。hungry_basket）を指値（menu.limits。飢えた家計の上限）で全部買うと食費の限り
    budget を超えるとき、一番安く満たす献立（hungry_cheapest。層の取り分 shares から先に詰め、足りな
    い分だけ売りに出ている量 offered の残りを見る）から、寄せた献立を指値で全部買っても budget に収
    まる所までだけ好みの献立へ寄せた献立。全部買えるなら basket のまま。一番安い献立も買えなければ一
    番安い献立（段の指値で減らすのは hungry_food_orders）。好みの献立のほうが指値で数えて安ければ
    basket のまま。

    寄せる割合は、二つの献立を指値で買う額の間の、budget の所（指値で数えた額で直に補間する。3 版
    ）。2 版は見込みの値段 menu.unit で数えた上限（upgrade_cap）で upgrade_food に渡したので、飢えた
    家計の上限（hungry_ceiling）が財ごとに大きく跳ねて、指値では一番安い献立のほうが安いのに見込みの
    値段では高い、という珍しい場面で寄せずに好みの献立のまま残った（ネオンの見直し #9563 の 3）。

    前は、飢えた資本家階級が手元の 1 ターン分の食べ物の額（一番安い食料の額）を、肉や加工食品の多い
    好みの献立のまま値幅の上端で買い、要る量の 3 割台しか食べられずに亡くなった（記録だけの回し
    w238-owners-why-1220 の入・種 2 の島 26、T210〜213）。現実の家計も、お金が足りなければ量を減らす
    前に安い主食へ替える。"""

    def nutrition(items: dict[str, int]) -> int:
        return sum(q * menu.nutritions[g] // QUANTITY_SCALE for g, q in items.items())

    def at_limit(items: dict[str, int]) -> int:
        return sum(
            gross_cost(menu.limits[g], q, freight_on(menu.rate, g), menu.tax[g])
            for g, q in items.items()
        )

    high = at_limit(basket)
    if not basket or high <= budget:
        return basket
    cheap = hungry_cheapest(need, shares, offered, menu)
    low = at_limit(cheap)
    if not cheap or high <= low:  # 好みの献立のほうが指値で安い（寄せても安くならない）
        return basket
    if budget <= low:
        mixed = dict(cheap)
    else:
        mix = (budget - low) / (high - low)
        goods = sorted(set(cheap) | set(basket))
        mixed = {
            g: round_money(cheap.get(g, 0) + mix * (basket.get(g, 0) - cheap.get(g, 0)))
            for g in goods
        }
    # 混ぜたときの量の丸めで栄養が欠ければ、量の一番多い財に足す（food_orders と同じ）。足すのは
    # 二つの献立の少ないほうの栄養まで（売りが足りず要る量に届かない献立もある。売りに出ている量
    # より多くは頼まない）
    target = min(need, nutrition(cheap), nutrition(basket))
    got = nutrition(mixed)
    if mixed and got < target:
        good = max(mixed, key=lambda g: (mixed[g], g))
        mixed[good] += -(-(target - got) * QUANTITY_SCALE // menu.nutritions[good])
    return {g: q for g, q in sorted(mixed.items()) if q > 0} or basket


def hungry_ceiling(top: int, asks: list[tuple[int, int]], want: int) -> tuple[int, int | None]:
    """飢えた家計の指値の上限と、上限に使った値札（なければ None）。asks は値引きでない売りの
    （付け値, 量）、want は島の飢えた家計がその財を買う量の合計。売りを安い順に並べ、量の合計が
    want に届く所の付け値（全部の売りで届かなければ一番高い付け値）と、値幅の上端 top の高いほう。
    量の少ない極端な値札が1つあるだけでは上限は上がらない（掲示板、2026-11-16）。"""
    if want <= 0 or not asks:
        return top, None
    total = 0
    tag = None
    for limit, qty in sorted(asks):
        total += qty
        tag = limit
        if total >= want:
            break
    return max(top, tag), tag


def _hungry_cost(orders: list[tuple[str, int, int]], menu: FoodMenu) -> int:
    """飢えた家計の段の注文の、財ごとにどの値段で約定しても払う額の上限（curve_cost）の合計。"""
    by_good: dict[str, list[tuple[int, int]]] = {}
    for good, qty, limit in orders:
        by_good.setdefault(good, []).append((qty, limit))
    curves = {g: sorted(t, key=lambda o: -o[1]) for g, t in by_good.items()}
    return curves_cost(curves, menu.rate, menu.tax)


def _compared_price(price: int, tax: int, freight: int) -> float:
    """家計が食料の献立を選ぶ時に比べる 1 単位の値段: 値段 ×（1 + 税 + 運賃）。税も運賃も卸の値段に
    掛けて足す（実際の払い gross_cost と同じ。税に運賃を掛けると、価格の補助が付いた主食では運賃が
    軽く、取引税の高い食料では重く見える）。"""
    return price * (BASIS + tax + freight) / BASIS


def owners_food_keep(island: IslandState, ctx: StageContext) -> int:
    """LB-50 の 3 版（2026-12-21、power.owners_keep_food）: 資本家階級の 1 ターンの食べ物を、市場の
    段と同じ見方で買う額。層の要る量（layer_food_needs）を、前のターンの市場の段の層の取り分（
    economy.ext の OWNERS_FOOD_CAPS）の内で一番安く満たす献立（food_cheapest。取り分で足りない分は、
    市場の段と同じく、取り分のあった財のうち質を足した栄養あたりの値段の一番安い財に足す）にし、今の
    値段の値幅の上端（市場の段の家計の指値）で、家計の運賃と税を含めて買う額。取り分の記録がなければ
    （入にした初めのターン）、値段のある食料を量の縛りなしで一番安く満たす献立。生産の段（電気代）は
    市場の段より前にあるので、このターンの売りの量はまだ分からず、前のターンの取り分を見込みにする（
    現実の家計も、先月の店の品ぞろえと値段から今月の食費を見積もる）。

    2 版は households.food_cost（一番安い食料を前のターンの値段で、量の縛りなし。BK-58 と同じ）だっ
    たので、(1) 市場の段は値幅の上端（前の値段の 1.1 倍）で取り置くのに 1.0 倍しか残さず、(2) 一番安
    い食料が売りに出た量では足りずに高い食料で買う分を見ず、残した額で食べきれなかった（2 回目の測り
    の入で残った 23 件。記録だけの回し w238-owners-why2-1220・ネオンの見直し #9563。independent 種 2
    の島 5 の T12 は、売りに出た魚が足りず穀物で買い、献立の額が残した額の 2.1 倍だった）。"""
    defs, config = ctx.defs, ctx.config
    need = layer_food_needs(island, ctx).get(OWNERS, 0)
    prices = island.economy.prices
    foods = sorted(g for g, d in defs.goods.items() if "food" in d and prices.get(g, 0) > 0)
    if need <= 0 or not foods:
        return 0
    taxes = planning.rates(island, config, defs.goods)
    dual = planning.is_dual(island)
    width = to_basis(config.get("market.band"))
    rates = {g: freight_rates.last_household(island, g) for g in foods}
    nutritions = {g: to_milli(defs.goods[g]["food"]["nutrition"]) for g in foods}
    qualities = {g: defs.goods[g]["food"].get("quality", 0) for g in foods}
    by_weight = freight_rates.by_weight(config)
    values = {  # 質を足した栄養あたりの値段（市場の段の FoodMenu と同じ）
        g: _compared_price(
            prices[g], taxes[g] if dual or by_weight else 0, rates[g] if by_weight else 0
        )
        / (defs.goods[g]["food"]["nutrition"] * (1 + qualities[g]))
        for g in foods
    }
    costs = {g: v * (1 + qualities[g]) for g, v in values.items()}
    recorded = island.economy.ext.get(OWNERS_FOOD_CAPS)
    if recorded is None:
        caps = {g: need * QUANTITY_SCALE for g in foods}  # 縛りなし（要る量を十分に超える量）
    else:
        caps = {g: int(recorded.get(g, 0)) for g in foods}
    cheap = food_cheapest(need, values, costs, nutritions, caps)
    return sum(
        gross_cost(auction.band(prices[g], width)[1], q, rates[g], taxes[g])
        for g, q in sorted(cheap.items())
    )


def retail_keep(island: IslandState, ctx: StageContext, layer: str, planned: int, tax: int) -> int:
    """家計の層の使う額 planned のうち、品物に付く小売りの代金に取り分ける額。前のターンまでに
    小売りに払った額の割合（層の状態 retail_share）で、なければ値段から見込む。状態は変えない
    （電気代を先に払う生産の段も、同じ残りから必需品の予算を出す。LB-47）。"""
    config = ctx.config
    good = retail.good_of(config)
    if good not in ctx.defs.goods:
        return 0
    share = island.economy.households[layer].get(retail.SHARE)
    if share is not None:
        return part(planned, share)
    settings = config.get("household")
    price = usual_price(island, good, settings["usual_price_turns"], settings["reprice_turns"])
    rate = retail.margin(island, config, price or island.economy.prices.get(good, 0), tax)
    return planned - planned * BASIS // (BASIS + rate) if rate > 0 else 0


# --- 名前付きの式 -----------------------------------------------------------------


def _kind(result: auction.Result) -> str:
    """板寄せの結果の値段の種類（W-227）: 売買があれば約定、売りと買いの注文が両方あって折り合わな
    ければ気配（海外の商人の買いも数える）、注文が片側だけなら持ち越し。"""
    if result.volume > 0:
        return PRICE_TRADE
    if result.supply > 0 and result.demand > 0:
        return PRICE_QUOTE
    return PRICE_CARRY


def price_update(price: int, offered: int, sold: int, shortage: float, ctx) -> int:
    """売り手の希望価格の見直し: P × (1 + k (D − S) / max(S, D))、1ターンに値幅まで。

    S は売りに出した量、D は売れた量。全部売れたら、市場全体の買えなかった量の割合 shortage を
    D に足す（値を上げる）。
    """
    if offered <= 0:
        return price
    k = ctx.config.get("market.price_speed")
    width = ctx.config.get("market.band")
    s, d = float(offered), float(sold)
    if sold >= offered:
        d = s * (1 + shortage)
    change = k * (d - s) / max(s, d)
    return scale_price(price, 1 + max(-width, min(width, change)))


def free_price(island: IslandState, ctx: StageContext, good: str) -> bool:
    """財 good の値段を市場だけで決めているか（公定価格の財と、国が上限や下限を決めた財は違う）。
    MK-69 で作り手が来る値段まで探るのは、この財だけ。"""
    if planning.is_planned(island, ctx.defs) and good in planning.official(island):
        return False
    return not any(Market._controls(island, ctx, good))


# 施設の economy: 1 か月に減った売れ残り（ふだん持っておく在庫まで）を、売れ行きの見込みと同じ割合で
# ならした量（財 → 1000 分の 1。増えていれば負。MK-71）
DRAWDOWN = "drawdown"


def stock_drawdown(f: Facility, good: str, held: float, left: float, keep: int, ctx) -> int:
    """施設 f の財 good の売れ残りが 1 か月に減った量（増えていれば負。MK-71）を、前の月までの分と
    ならして返し、施設に覚える。

    先月の売れ残り held と今月の売れ残り left は、どちらも、ふだん持っておく在庫 keep までだけを
    数える（超えた分の値下げは price_update）。ならす割合は売れ行きの見込みと同じ
    market.sales_smoothing: 1 か月だけの売れ方のむらでは値札をあまり動かさず、続く増え減りには
    2〜3 か月で追いつく。端数は 0 の側へ丸める（切り捨てると、増えた後に落ち着いた財が -1 で
    止まり、値札が下がり続ける）。"""
    fell = min(held, keep) - min(left, keep)
    was = f.economy.get(DRAWDOWN, {}).get(good, 0)
    mean = int(was + (fell - was) * ctx.config.get("market.sales_smoothing"))
    f.economy.setdefault(DRAWDOWN, {})[good] = mean
    return mean


def stock_change_ask(price: int, fell: float, usual: float, ctx) -> int:
    """在庫の増え減りで見直した希望価格（MK-71）: P × (1 + k × 減った量 fell / usual)、値幅まで。

    usual は 1 か月に売れる見込みの量。1 か月分減れば k だけ上がり、1 か月分増えれば k だけ下がる
    ので、在庫が元の量に戻れば値札も元に戻る。"""
    width = ctx.config.get("market.band")
    change = ctx.config.get("market.price_speed") * fell / usual
    return scale_price(price, 1 + max(-width, min(width, change)))


def near_ask_width(config: GameConfig) -> int:
    """売りが余ったとき、同じ値札とみて分け合う値札の差（BASIS 分の割合。MK-68・W-469、
    market.share_near_asks）。切と古い設定では 0。"""
    settings = config.get("market").get("share_near_asks") or {}
    return to_basis(settings["width"]) if settings.get("enabled", False) else 0


def landed_ask_by_demand_on(config: GameConfig) -> bool:
    """船で国の倉庫に届いた傷みやすい食料の売りの指値を、欲しい量と売りの量で決める切り替え（MK-56・
    W-359、market.landed_ask_by_demand）。古い設定では切。"""
    return bool(config.get("market").get("landed_ask_by_demand", False))


def food_ask_by_demand_on(config: GameConfig) -> bool:
    """商社が輸入した食料と、施設が値段を問わずに出す食料の売りの指値も、欲しい量と売りの量で決める
    切り替え（MK-59・W-362、market.food_ask_by_demand）。古い設定では切。"""
    return bool(config.get("market").get("food_ask_by_demand", False))


# island.scratch: 指値を欲しい量で決める食料（priced_by_demand）のうち、飢えていない家計が、売りに
# 出た量の取り分で止まって注文しなかった量（財 → 量。MK-56・MK-59）
FOOD_HELD_BACK = "food_held_back"


def landed_sells(book: Book | None) -> list[int]:
    """板の売りのうち、船で国の倉庫に届いた傷みやすい物（trade.to_market）の指値なしの売りの番号。"""
    return [
        k
        for k, (order, party) in enumerate(book.sells if book is not None else ())
        if party.kind == STORE
        and party.layer == IMPORTED
        and order.limit is None
        and order.quantity > 0
    ]


def food_sells(config: GameConfig, book: Book | None) -> list[int]:
    """食料の板の売りのうち、商社の売りと、ほかの施設が値段を問わずに出す売り（作り手が今夜捨てる
    分）の番号（MK-59）。商社の売りは、ふだんの売りと、値段を問わない売り（期限の近い荷）。島に
    戻した輸出の荷は、trade.returned_cargo_keeps が入なら、今夜傷む分だけが値段を問わない売り。
    値引きの売り（アウトレット）は除く。"""
    return [
        k
        for k, (order, party) in enumerate(book.sells if book is not None else ())
        if party.facility is not None
        and not party.clearance
        and order.quantity > 0
        and (order.limit is None or trade.is_trader(config, party.facility))
    ]


def priced_by_demand(config: GameConfig, book: Book | None, food: bool) -> list[int]:
    """板の売りのうち、指値を欲しい量と売りの量で決める物の番号: 船で国の倉庫に届いた傷みやすい物
    （MK-56）と、食料（food）なら商社と施設の売り（MK-59）。切り替えが切の分は入れない。"""
    found = landed_sells(book) if landed_ask_by_demand_on(config) else []
    if food and food_ask_by_demand_on(config):
        found += food_sells(config, book)
    return found


def landed_ask(
    bids: Sequence[tuple[int, int]],
    sells: Sequence[tuple[int, int]],
    held_back: int,
    reference: int,
    low: int,
    update: Callable[[int, int, int, float], int],
) -> int:
    """船で国の倉庫に届いた傷みやすい食料の、このターンの売りの指値（MK-56・W-359）。商社が輸入した
    食料などの売りにも同じ値段を使う（MK-59。Market._landed_asks）。

    bids と sells は板の買いと売りの（指値, 量）。値段を問わない売りは指値 0 で sells に入れる。

    欲しい量（今の値段 reference 以上の買いと、家計が取り分で止まって注文しなかった量 held_back の
    和）が、今の値段以下で売りに出ている量以上なら、売り切れた売り手の希望価格と同じ式 update
    （price_update）で足りない割合だけ上げ、届かなければ余る割合だけ下げる（値段を問わない売りの
    指値 low まで）。その値段から下へ見て、次の 2 つを満たす一番高い値段にする。

    1. 上げた値段で余らせない（足りないとき）: その値段以下の売りの量（今の値段より高い値札で売る
       漁港や牧場も加わる）が、欲しい量を超えない。超えるまで上げると、値札を追い越された売り手が
       先に売れて、荷が売れ残って傷む。
    2. 買い手を締め出さない: 指値の高い買いから、その値段以下の売りの量まで数えて、その中の指値より
       高くしない。足りないときは今の値段以上の買いだけを見る（足りない物の値段を、食費の足りない
       飢えた層の安い段や、安い指値の工場に合わせて下げない）。
    """

    def ordered(price: int) -> int:
        return sum(qty for limit, qty in bids if limit >= price)

    def on_sale(price: int) -> int:
        return sum(qty for limit, qty in sells if limit <= price)

    wanted, offer = ordered(reference) + held_back, on_sale(reference)
    if offer <= 0:  # 今の値段より高い値札の売りだけ（買いが 1 つもないターンもある）
        return reference
    short = wanted >= offer
    if short:
        top, bottom = update(reference, offer, offer, (wanted - offer) / wanted), reference
    else:
        top, bottom = max(low, reference * wanted // offer), low
    buyers = ordered(bottom)

    def fits(price: int) -> bool:
        have = on_sale(price)
        return ordered(price) >= min(have, buyers) and not (short and have > wanted)

    # 条件が変わるのは、買いの指値と、ほかの売り手の値札（そこからその売りが加わる）だけ
    marks = {top, bottom, *(limit for limit, _ in bids), *(limit - 1 for limit, _ in sells)}
    return next(p for p in sorted(marks, reverse=True) if bottom <= p <= top and fits(p))


def offered_beyond_stock(offered: int, sold: int, keep: int) -> int | None:
    """希望価格の見直しに使う「売りに出した量」（W-186 回2）。売れ残りのうち、ふだん持っておく在庫
    keep（売れ行きの見込み × 在庫の目安）までは余りに数えない（会社は安全在庫を持ち、目安を超えた
    ときに値引きする）。売れ残りが keep 以内なら None（希望価格を動かさない。値上げもしない）。
    全部売れたら offered のまま（今までどおり品不足の分を値上げに足す）。"""
    unsold = offered - sold
    if unsold <= 0:
        return offered
    if unsold <= keep:
        return None
    return offered - keep


def late_weight(price: int, floor: int, band: float) -> float:
    """持ち越せずに指値なしで出して売れた分を、操業目標の見込みに数える割合。

    値段が1単位あたりの変動費 floor 以上なら全部（1）、floor の (1 − band) 倍以下なら数えず（0）、
    その間は値段に比例させる。
    """
    if floor <= 0 or price >= floor:
        return 1.0
    return max(0.0, 1 - (floor - price) / (floor * band))


def inventory_turns(ctx, good: str) -> float:
    """産出物 good の在庫の目安（売れ行きの見込みの何ターン分か）。

    持ち越せる期間の短い物は、その半分（(期間 − 1) ÷ 2 ターン）までにする（売れ残りを捨てない）。
    持ち越せない物（期間 0。サービス・小売・電力）は 0（在庫を持たない。式のままだと −0.5 ターン分に
    なり、1単位の売れ残りで値下げし、作る量も見込みより少なくなっていた。2026-11-01）。
    """
    return stock.target_turns(ctx.config.get("market.inventory_turns"), ctx.defs.goods, good)


# 施設の economy: 操業目標を見直したときの、産出物ごとの1単位の費用の下限（生産補助の後。
# 財 → 値段）。画面で「生産調整中」のわけ（W-250）を出すためだけに残す記録で、計算には使わない
COST_FLOOR = "cost_floor"

# 操業目標の見直しの前にまとめて計算した、断った注文の配分（企業向けサービス。設計書 17 PS-14。
# (施設の番号, 財) → 足す量）。island.scratch に置く鍵。目標を1つずつ書き換えながら配ると、余地が
# 途中で変わって合計が買えなかった量を超え得るので、全戸分を先に固める。
SHORTAGE_SHARES = "shortage_shares"


def shortage_bids_on(ctx: StageContext) -> bool:
    """要望Bの買い手の側（supply で買えなかった原料も買い上がる）の切り替え market.shortage_bids。
    古い設定では切。"""
    try:
        return bool(ctx.config.get("market").get("shortage_bids", False))
    except KeyError:
        return False


def reprice_by_estimate_on(config: GameConfig) -> bool:
    """工事の資材の積算の見直しを、積算の値段で買った注文と、買えた見込みのある売りの指値だけで
    見る切り替え（market.material_reprice_by_estimate）。古い設定では切。"""
    return bool(config.get("market").get("material_reprice_by_estimate", False))


def food_unmet_signal_on(config: GameConfig) -> bool:
    """市場経済の島の飢えていない家計が、売りに出た量で止まって注文しなかった好みの食料を、買えなかった
    量に数える切り替え（MK-54・W-355、market.food_unmet_signal）。古い設定では切。"""
    return bool(config.get("market").get("food_unmet_signal", False))


def food_queue_on(config: GameConfig) -> bool:
    """計画経済の島でも、取り分で止まった食料（MK-54 と同じ量）を、行列・需要・買えなかった量に
    数える切り替え（PL-65・W-444、planning.food_queue）。MK-54 が入のときだけ効く。古い設定では
    切。"""
    return food_unmet_signal_on(config) and bool(config.get("planning").get("food_queue", False))


# island.scratch: 家計が売りに出た量で止まって注文しなかった食料（MK-54）の、注文していれば付けた
# 指値（財 → 指値）。売り手の値上げの上限（買えなかった買い手の一番高い指値）に足す
FOOD_UNPLACED_LIMIT = "food_unplaced_limit"
# island.scratch: 同じ財の、家計に残る売りの量のうちどの層も頼まなかった量（財 → 量。MK-54）。
# 売れ残りがこの内なら、売り手みなが売り切れたとみる（held_back_buys_leftover）
FOOD_UNPLACED_SPARE = "food_unplaced_spare"


def held_back_buys_leftover(would: int | None, price: int, leftover: int, spare: int) -> bool:
    """売り手みなの売れ残り leftover（希望価格が約定価格以下で売れ残った量の合計）を、取り分で
    止まった家計が買ったとみて、売り切れとして希望価格を見直すか（MK-54・W-355、ネオンの見直し
    #9567）。

    取り分で止まった家計（注文していれば付けた指値 would）がいて、約定価格 price がその指値以下で、
    売れ残りが、家計に残る売りの量のうちどの層も頼まなかった量 spare（層ごとの取り分の切り捨ての
    端数と、その財を欲しがらなかった層の取り分）に収まるときだけ。止まった家計は spare より多く
    欲しかったので、取り分がなければ売れ残りは全部売れていた。spare より多く売れ残ったら、取り分
    では説明できない余りなので、どの売り手も売れたとみない（前は買えなかった量までを施設の番号の
    若い順に売れたとみたので、同じ指値の売り手の間で値上げが偏りえた）。約定価格が指値より高ければ、
    止まった家計はその値段では買わないので、売れたとみない。
    """
    return would is not None and would >= price and 0 < leftover <= spare


# 施設の economy: 売れ残りが、取り分で止まった家計が買えた分だけ（held_back_buys_leftover）だった
# ので、操業目標の見直しでも売り切れとみる財の並び（MK-60）。売れた量の記録（sales）と同じく、次の
# ターンの生産の段で消す
SOLD_OUT = "sold_out"


def works_keep_needed_on(config: GameConfig) -> bool:
    """国の工事の備えのうち、軍の施設と現場だけの資材（電子機器・燃料）は、国の工事が使う分だけを
    残す切り替え（MK-64・W-420、market.works_keep_needed）。古い設定では切。"""
    return bool(config.get("market").get("works_keep_needed", False))


def _special_works(spec: Mapping[str, Any]) -> bool:
    """軍の施設・軍需の工場・建設の命令では建てない現場（森の伐採・埋め立て）か。どれも、ふだんの
    工事ではない（MK-64）。"""
    return (
        spec.get("category") == "military"
        or spec.get("industry") == "arms"
        or spec.get("buildable") is False
    )


def food_share_sold_out_on(config: GameConfig) -> bool:
    """希望価格の見直しと同じく、操業目標の見直しでも、取り分で止まった家計が買えた分だけの売れ残りを
    売り切れとみる切り替え（MK-60・W-393、market.food_share_sold_out）。古い設定では切。"""
    return bool(config.get("market").get("food_share_sold_out", False))


def sales_seen(f: Facility, good: str, marks: Sequence[str]) -> tuple[int, int, int]:
    """施設 f の財 good の、このターンの（売りに出した量, 売れたとみる量, 希望価格が約定価格より
    高くて売れなかった量）。marks に載る財は、希望価格のせいでない売れ残りも売れたとみる（MK-60。
    売れた量の記録 sales は変えない）。"""
    offered, sold, priced_out = f.economy.get("sales", {}).get(good, [0, 0, 0])
    if good in marks:
        sold = max(sold, offered - priced_out)
    return offered, sold, priced_out


# island.scratch: 市場の記録を残したときの、財ごとの (記録の需要, 記録の約定量, 本当の買えなかった量
# ＝需要 − 国の倉庫の買い足しと燃料の備えの買いを除いた約定量)。market.unmet_without_stockpile
UNMET = "unmet_demand"


def unmet_without_stockpile_on(config: GameConfig) -> bool:
    """売れ行きの見込みに使う「市場に買えなかった人」の量を、国の倉庫の買い足し・燃料の備えの
    買いを除いた約定量で数え、0 未満にしない切り替え（market.unmet_without_stockpile）。古い設定
    では切。"""
    return bool(config.get("market").get("unmet_without_stockpile", False))


def unmet_demand(island: IslandState, config: GameConfig, record: MarketRecord | None) -> int:
    """市場の記録 record の財の、市場に買えなかった人の量（売れ行きの見込みと投資の合図用）。

    記録の需要（demand）は国の倉庫の買い足しと燃料の備えの買いを除いた量なのに、約定量（volume）は
    それを含むので、そのまま引くと買い足しの多いターンにマイナスになる（公開の世界の島 2 の穀物
    T221〜T224 で −5,000〜−16,000 トン）。切り替えが入なら、市場の段で残した本当の量
    （需要 − 買い足しを除いた約定量）を使い、0 未満にしない。"""
    if record is None:
        return 0
    raw = record.demand - record.volume
    if not unmet_without_stockpile_on(config):
        return raw
    # 残した量は、同じ需要と約定量の記録のものだけ使う（記録を差し替えた後に古い量を読まない）
    demand, volume, true = island.scratch.get(UNMET, {}).get(record.good, (None, None, raw))
    if (demand, volume) != (record.demand, record.volume):
        true = raw
    return max(0, true)


def unsold_ask_falls_on(config: GameConfig) -> bool:
    """値札が高くて 1 つも売れなかった売り手が、売れ残りがふだん持つ在庫の内でも値札を下げる切り替え
    （MK-63・W-410、market.unsold_ask_falls）。古い設定では切。"""
    return bool(config.get("market").get("unsold_ask_falls", False))


def shortage_shares(island: IslandState, ctx: StageContext) -> dict[tuple[int, str], int]:
    """企業向けサービス（設計書 17 PS-14）の断った注文を、増やせる事業所に「増やせる余地」の割合で
    配った量。

    在庫を持てないので、ほかの財のように在庫を目安に戻す分で早く増やせず、断った注文を事業所が直に
    知っているため。配り先は、独立採算で、値段が1単位あたりの変動費の下限を超えていて（売り値は
    費用に決まった割合を上乗せした定価）、まだ増やせる施設だけ。余地は「全力の産出量 − 見直す前の
    操業目標に当たる産出量」で、作れた量（生産実績）では引かない（目標100%・生産0の事業所は余地0）。
    配る量の島の合計は買えなかった量を超えない（proportional の性質と、余地の合計が買えなかった量
    以下のときは余地までしか配らないことによる）。計画経済の国営施設は planning.target 側で決まる
    ので、ここでは配らない。
    """
    good = producer_services.good_of(ctx.config)
    record = {m.good: m for m in island.markets}.get(good) if good is not None else None
    if good is None or record is None:
        return {}
    unmet = unmet_demand(island, ctx.config, record)
    if unmet <= 0 or (planning.is_planned(island, ctx.defs) and planning.official(island)):
        return {}
    prices = island.economy.prices
    rates = freight_rates.facility_rates(island, ctx.defs, ctx.config)
    requests: list[tuple[int, int]] = []
    for f in sorted(island.facilities, key=lambda f: f.id):
        if not f.built or not is_self_supporting(f) or is_stopped(f):
            continue
        full = fac.outputs_of(ctx.defs, f).get(good, 0)
        headroom = full - fac.scale(full, f.economy.get("target", fac.FULL))
        if not full or headroom <= 0:
            continue
        rate = rates.get(f.id, 0)
        wage = f.economy.get("wage", 0)
        floor = subsidized_floor(
            island, ctx.defs, ctx.config, f, good, prices, wage, rate, ctx.turn
        )
        if 0 < floor < prices.get(good, 0):
            requests.append((f.id, headroom))
    if not requests:
        return {}
    shares = proportional(unmet, requests)
    return {(fid, good): amount for fid, amount in shares.items() if amount > 0}


def operating_target(island: IslandState, f: Facility, ctx: StageContext) -> int:
    """操業目標（1000 分の 1）の見直し: 見込みの売れ行きと、在庫を目安に戻す分だけ作る。

    産出物ごとに、売れ行きの見込み E を前のターンに売れた量へ market.sales_smoothing の割合だけ
    近づけ（売り切れて市場に買えなかった人が残っていれば、全力の target_step 分まで多めに見る）、
    「E ＋（E × market.inventory_turns − 在庫）× market.inventory_adjust」を作る量にする（持ち越せる
    期間が短い物は、在庫の目安を「(期間 − 1) ÷ 2」ターン分までにする）。
    売る物がなかった施設は、市場に買えなかった人がいればその量（全力まで）を、そうでなくても
    変動費の利益が出る値段なら（国庫直轄はいつも）全力の target_step 分を、売れる見込みにして
    作り始める（災害で漁港が止まったときなどに、止めていた農場がすぐ動き出すように）。
    売り切れて、値段が1単位あたりの変動費の (1 + market.expand_margin) 倍を超えていれば、
    見込みに全力の target_step 分を足して増産する（儲かる物は多く作られ、値段が費用に近づく）。
    market.food_share_sold_out が入なら、売れ残りが取り分で止まった家計が買えた分だけだった食料（印
    SOLD_OUT）を作る施設は、売り切れとみて決め直した目標まで、全力の target_step 分を上限に上げる
    （取り分の切り捨てで 1〜4 単位だけ残っても売り切れと見ず、買いたい量が売りの何倍あっても、
    在庫を目安に戻す分しか増やさなかったので、全力の 1% まで絞った漁港が止まったままだった。
    MK-60・W-393）。在庫を目安へ戻す分でもう target_step 分以上増やす施設には、何も重ねない
    （重ねる形では、食品工場の利益が 3 割あまり減った。設計書 03 の見直しの記録）。
    希望価格が約定価格より高くて売れなかった分は、市場に買えなかった人がいれば売れたと見る（値上げ
    して売れなかったターンに減産すると、品不足なのに作る量が上下して、値段が上がり続けたため）。
    前のターンの売れ残りを持ち越せずに指値なしで出して売れた分も、値段が1単位あたりの変動費を
    下回っていなければ、売れた量に数える（数えないと、売れ残りが翌ターンに捨て値で売れて新しく作った
    分が売れないように見え、魚の余った島でどの漁港も同時に減産し、売れ残りが尽きたところで食料が
    足りなくなった。変動費を大きく下回っても数えると、買い手の少ない魚を作り続けて投げ売りし、値段が
    初めの 1% まで下がった）。変動費を下回ったら、数える割合を、値幅（market.band）の分だけ
    下回るまでに比例して減らす（late_weight。少し下回っただけで全く数えなくなると、同じように漁港が
    同時に減産して飢饉になった）。
    投入財が手に入らずに（品不足・割高・資金不足）か、電力が足りずに止まった施設は、動けた割合に
    target_step を足した分までにする（動けないのに仕入れを増やし続けない）。1ターンに変えるのは
    全力の market.max_target_change まで（人の出入りと仕入れを急に変えない）。
    発電所は在庫を持たないので、生産の段で、送電網の買いたい量に合わせて決める（power_target）。
    企業向けサービスの事業所は、売り切れた月に、断った注文のうち自分に配られた分（shortage_shares）を
    見込みに足す（設計書 17 PS-14）。
    """
    goal, expected, floors = _target_from_sales(island, f, ctx, ())
    marks = f.economy.get(SOLD_OUT, ())
    if marks:
        step = round_money(ctx.config.get("market")["target_step"] * fac.FULL + 0.5)
        more, seen, _ = _target_from_sales(island, f, ctx, marks)
        more = min(more, f.economy.get("target", fac.FULL) + step)
        if more > goal:
            goal, expected = more, seen
    f.economy["expected"] = expected
    f.economy[COST_FLOOR] = floors
    return goal


def _target_from_sales(
    island: IslandState, f: Facility, ctx: StageContext, marks: Sequence[str]
) -> tuple[int, dict[str, int], dict[str, int]]:
    """operating_target の中身: 印 marks に載る財の売れ残りを売れたとみたときの（操業目標, 財ごとの
    売れ行きの見込み, 財ごとの 1 単位の変動費）。施設は変えない。"""
    settings = ctx.config.get("market")
    step = round_money(settings["target_step"] * fac.FULL + 0.5)
    target = f.economy.get("target", fac.FULL)
    power = ctx.config.get("power.good")
    outputs = {g: q for g, q in fac.outputs_of(ctx.defs, f).items() if g != power and q}
    records = {m.good: m for m in island.markets}
    expected = dict(f.economy.get("expected", {}))
    prices = island.economy.prices
    rate = freight_rates.facility_rates(island, ctx.defs, ctx.config).get(f.id, 0)
    wage = f.economy.get("wage", 0)
    profitable = True
    if is_self_supporting(f):
        subsidy = production_subsidy_rate(island, ctx.defs, ctx.config, f, ctx.turn)
        profitable = variable_profit(ctx.defs, ctx.config, f, prices, wage, rate, subsidy) > 0
    plan = 0
    floors: dict[str, int] = {}  # 画面の生産調整中のわけに見せるだけ（COST_FLOOR）
    # W-332（market.keep_estimate_when_short）: 人手が足りずに作れなかったか、原料が売れ残って
    # いたのに手に入らなかった（操業目標が下がって注文が少なかった）施設。原料そのものが足りない
    # 月は数えない
    constrained = False
    if settings.get("keep_estimate_when_short", False):
        if f.status == stops.WORKERS:
            constrained = True
        elif stops.caps_target(ctx.config, f.status) and ":" in f.status:
            short = records.get(stops.short_good(f.status))
            constrained = short is not None and short.supply > short.volume
    for good, full in sorted(outputs.items()):
        offered, sold, priced_out = sales_seen(f, good, marks)
        unmet = unmet_demand(island, ctx.config, records.get(good))
        before = expected.get(good, fac.scale(full, target))
        if unmet_without_stockpile_on(ctx.config):
            # 前の版で買い足しの分を引いてマイナスになった見込みを、売れた量 0 と同じに戻す
            before = max(0, before)
        held = stock.total(f.stock, good) - ship_orders.reserved(ctx.config, f, good)
        floor = subsidized_floor(
            island, ctx.defs, ctx.config, f, good, prices, wage, rate, ctx.turn
        )
        floors[good] = floor
        cap = island.policy.price_cap.get(good)
        if (
            is_self_supporting(f)
            and politics.trait(island, ctx.defs, "price_controls", False)
            and not (planning.is_planned(island, ctx.defs) and good in planning.official(island))
            and cap
            and prices.get(good, 0) >= cap
            and cap < floor
        ):
            # 在庫を売れた量は、費用を回収できない新しい生産の見込みに数えない。
            expected[good] = 0
            continue
        # 売れ残りを変動費より安く投げ売りした分は、下回った幅に応じて少なく数える
        weight = late_weight(prices.get(good, 0), floor, settings["band"])
        late_offered, late_sold = f.economy.get("late_sales", {}).get(good, [0, 0])
        offered += round_money(late_offered * weight)
        sold += round_money(late_sold * weight)
        if priced_out and unmet > 0 and prices.get(good, 0) >= floor:
            # 希望価格が高すぎて売れなかった分は、市場に買えなかった人がいれば売れたと見る
            # （次のターンに希望価格を下げて売れる。値上げで売れなかったターンに減産しない）
            sold += min(priced_out, unmet)
        if good == producer_services.good_of(ctx.config) and offered > 0 and unmet > 0:
            # 断った注文を直に知る財（企業向けサービス。設計書 17 PS-14）は、売り切れたときに、
            # 断った注文を増やせる余地の割合で配った分だけを足す（足す量の島の合計は、買えなかった
            # 量を超えない）。配分は全戸の目標を更新する前にまとめて計算したもの（scratch）を使い、
            # 無ければその場で島全体から計算する。
            precomputed = island.scratch.get(SHORTAGE_SHARES)
            share = (
                precomputed.get((f.id, good), 0)
                if precomputed is not None
                else shortage_shares(island, ctx).get((f.id, good), 0)
            )
            if sold >= offered:  # 売り切れた
                sold += share
                if prices.get(good, 0) > floor * (1 + settings["expand_margin"]):
                    sold = max(sold, before + fac.scale(full, step))
            # 売れ残った施設には足さない（今までどおり見込みは売れた量で決まる）
            estimate = before + round_money((sold - before) * settings["sales_smoothing"])
            expected[good] = estimate
            gap = round_money(estimate * inventory_turns(ctx, good)) - held
            amount = estimate + round_money(gap * settings["inventory_adjust"])
            amount += offtake.committed_extra(island, f, good)
            amount += traders.contract_taken(f, good)  # 国が契約の分に取り置いた量（W-303）
            plan = max(plan, fac.ratio(max(0, amount), full))
            continue
        if offered == 0 and unmet > 0:  # 売る物がなく、市場に買えなかった人がいれば作り始める
            sold = max(fac.scale(full, step), min(unmet, full))
        elif offered == 0 and profitable:  # 売る物がなくても、利益の出る値段なら少し作ってみる
            sold = fac.scale(full, step)
        elif sold >= offered > 0:  # 売り切れた
            sold += min(unmet, fac.scale(full, step))
            if prices.get(good, 0) > floor * (1 + settings["expand_margin"]):
                sold = max(sold, before + fac.scale(full, step))
        if constrained and (sold * 100 >= offered * 99 or offered * 100 < fac.scale(full, step)):
            # W-332（market.keep_estimate_when_short）: 人手・原料・電力が足りずに作れなかった
            # 施設は、作れた分を売り切った（か、売る物がほとんどなかった）なら、売れ行きの見込みを
            # 下げない。作れた量を売れ行きと見ると、見込みと操業目標が月ごとに半分になり、雇いたい
            # 人数も原料の注文も減って、足りなさが直っても戻らなかった
            sold = max(sold, before)
        estimate = before + round_money((sold - before) * settings["sales_smoothing"])
        expected[good] = estimate
        gap = round_money(estimate * inventory_turns(ctx, good)) - held
        amount = estimate + round_money(gap * settings["inventory_adjust"])
        # 商社と結んだ引き取り契約の量（W-307。重み 1。前のターンに商社が市場で買った分は引く）
        amount += offtake.committed_extra(island, f, good)
        amount += traders.contract_taken(f, good)  # 国が契約の分に取り置いた量（W-303）
        plan = max(plan, fac.ratio(max(0, amount), full))
    if stops.caps_target(ctx.config, f.status):  # 仕入れか電力が足りない（表は stops）
        plan = min(plan, f.operating_rate + step)
    limit = round_money(settings["max_target_change"] * fac.FULL + 0.5)
    return max(target - limit, min(target + limit, plan)), expected, floors


def clearance_sale(
    ctx: StageContext,
    f: Facility,
    good: str,
    held: int,
    floor: int,
    low: int,
    freight: int,
    eligible: bool,
) -> tuple[int, int] | None:
    """売れ残りの値引き（MK-41）: 値引きで売りに出す（量, 指値）。出さなければ None。

    作り終えた在庫 held が、ふだん持っておく在庫（売れ行きの見込み × inventory_turns）の
    market.clearance_ratio 倍を超えたまま market.clearance_turns ターン続いたら、超えた分だけを
    出す。この線は始めたときのまま見て、market.clearance_line_rises が入なら、売れ行きが戻った分
    だけ上げる（MK-58）。
    指値（運賃を払った後に残る額）は、1単位の変動費 floor（今の値段の値幅の下端 low のほうが高ければ
    そこ。一度に大きく下げない）から始め、値引きの分が売れ残るターンごとに market.band ずつ下げ、
    変動費の market.clearance_floor 倍で止める。在庫が倍を下回るか、値引きしない売り手（eligible が
    偽: 国庫直轄・公定価格・値段の上限と下限の財）は、数え直す。

    持ち越せる期間のある物（食べ物など）は見切り売り（W-285）: 売れ行きの見込みのとおり古い順に
    売れても、持ち越せる期間を過ぎて捨てることになる量（stock.doomed）を、待たずにそのターンから
    出す（量は毎ターン数え直す）。捨てれば何も戻らないので、指値は変動費でなく値幅の下端から始め、
    売れ残るターンごとに market.band ずつ下げ、下限は 1（原価を下回っても捨てるよりよい）。
    値段の上限の財も出す（値引きは上限の内側。下限と公定価格の財は eligible が偽）。"""
    state = f.economy.get(CLEARANCE, {})
    settings = ctx.config.get("market")
    expected = f.economy.get("expected", {}).get(good)
    life = ctx.defs.goods[good].get("shelf_life")
    line = None
    # clearance_ratio が 0 なら値引きしない（2026-11-10 から止めている。はじめの形は値引きの売りを
    # 1つの値段の板寄せに入れ、ふだんの値段で売れていた分まで安値に置き換えて倒産の連鎖が増えた。
    # 2026-11-11 からはアウトレット形: Market._outlet）
    on = bool(settings["clearance_ratio"])
    perishable = life is not None and life > 0
    if on and eligible and perishable and expected is not None:
        line = held - stock.doomed(f.stock, good, ctx.turn, ctx.defs.goods, expected)
    elif on and eligible and life is None and expected is not None and floor > 0:
        # 値引きを始めた後は、始めたときの線のまま見る（値引きの売りに先を越されて、ふだんの指値の
        # 分が売れず、売れ行きの見込みが縮んで線が下がり、在庫が全部値引きに回らないように）。
        # clearance_line_rises が入なら、売れ行きが戻った分だけ線を上げる（MK-58。始めたときの
        # 線よりは下げない）
        line = state.get(good, {}).get("line")
        if line is None or settings["clearance_line_rises"]:
            normal = round(expected * inventory_turns(ctx, good))
            line = max(line or 0, round(normal * settings["clearance_ratio"]))
    if line is None or held <= line:
        if good in state:
            del state[good]
            if not state:
                f.economy.pop(CLEARANCE, None)
        return None
    entry = f.economy.setdefault(CLEARANCE, {}).setdefault(good, {"turns": 0, "steps": 0})
    entry["turns"] += 1
    if not perishable and entry["turns"] < settings["clearance_turns"]:
        return None
    if "start" not in entry:
        low_net = low * (BASIS - freight) // BASIS
        entry["start"] = low_net if perishable else max(floor, low_net)
        if not perishable:  # 見切り売りの量は毎ターン数え直す
            entry["line"] = line
    elif entry.get("sold", 0) < entry.get("offered", 0):  # 前のターンの値引きの分が売れ残った
        entry["steps"] += 1
    entry["offered"] = entry["sold"] = 0
    price = entry["start"] * (1 - settings["band"]) ** entry["steps"]
    least = 1 if perishable else round_money(floor * settings["clearance_floor"])
    net = max(least, round_money(price))
    return held - line, -(-max(1, net) * BASIS // max(1, BASIS - freight))


def contract_clearance_on(island: IslandState, ctx: StageContext) -> bool:
    """契約で届いて市場に出した荷の持ちすぎの分を、値引きして売る島か（MK-66）。計画経済の島は公定
    価格で売るので値引きしない。値引きそのもの（clearance_ratio）を止めているときも出さない。"""
    return (
        trade.contract_clearance_on(ctx.config)
        and bool(ctx.config.get("market.clearance_ratio"))
        and not planning.is_planned(island, ctx.defs)
    )


def contract_clearance(
    island: IslandState, ctx: StageContext, good: str, offered: int
) -> tuple[int, int] | None:
    """契約で届いて市場に出した傷まない荷の、持ちすぎの分の値引き（MK-66・W-443）: 値引きで売りに
    出す（量, 指値）。出さなければ None。offered は、ふだんの売り（島の今の値段）に出した量。

    決まりは作り手の売れ残り（clearance_sale。MK-41）と商社の輸入の荷（FX-64）に同じ: 売れ残りが
    持ちすぎの線を超えたまま market.clearance_turns ターン続いたら（_contract_sales が数える）、線を
    超えた分だけを、作り手と商社の値引きの後に、それでも買えなかった島の中の買い手にだけ売る
    （Market._outlet。島の値段は動かさない）。指値は 1 単位の仕入れ値（trade.send_to_market の控え。
    今の値段の値幅の下端の方が高ければ下端）から始め、売れ残るターンごとに market.band ずつ下げ、
    仕入れ値の market.clearance_floor 倍で止める。島の今の値段より高くは出さない。"""
    entry = trade.market_book(island).get(good, {})
    settings = ctx.config.get("market")
    if not contract_clearance_on(island, ctx) or "line" not in entry:
        return None
    if entry["turns"] < settings["clearance_turns"] or offered <= entry["line"]:
        return None
    price = island.economy.prices.get(good, 1)
    if "start" not in entry:
        low, _ = auction.band(price, to_basis(settings["band"]))
        entry["start"], entry["steps"] = max(entry["cost"], low), 0
    return offered - entry["line"], min(price, max(contract_asks(entry, settings)))


def contract_asks(entry: Mapping[str, int], settings: Mapping[str, Any]) -> tuple[int, int]:
    """契約の荷の控え entry の、値引きの指値（値下げの段の分だけ下げた値）と、止まりの値。"""
    cut = round_money(entry["start"] * (1 - settings["band"]) ** entry["steps"])
    return cut, max(1, round_money(entry["cost"] * settings["clearance_floor"]))


MISSED = "missed"  # 施設の economy: 直近の売り逃した量（全力の産出に対する 1000 分の 1。古い順）


def record_missed(island: IslandState, f: Facility, ctx: StageContext) -> None:
    """全力の近くで動いて売り切れた民営の施設が、このターンに売り逃した量を残す（W-186 回3。
    設備投資の合図。modules/firms の建て増し）。

    売り逃した量は、市場で買えなかった量（買いたい量 − 約定した量）を、その施設が売れた量の割合で
    分けた分。売り切れていない施設（希望価格が高くて売れ残った・作る量を絞っている）や、設備の割合の
    firms.invest_use 倍より低く動いた施設は 0（売れ行きでなく値段か操業が足りないので、設備を
    増やしても売れない）。作りたい量（操業目標）は在庫を目安に戻す分と、売り切れたときの上積みを
    含むので使わない。産出物が2つ以上なら、売り逃した割合の一番大きいもの。
    """
    if f.owner != OWNER_PRIVATE or not is_self_supporting(f):
        return
    config = ctx.config
    power = config.get("power.good")
    records = {m.good: m for m in island.markets}
    capacity = min(fac.FULL, equipment.condition(f))
    busy = f.operating_rate >= capacity * config.get("firms.invest_use")
    missed = 0
    for good, full in sorted(fac.outputs_of(ctx.defs, f).items()):
        if good == power or not full or not busy:
            continue
        offered, sold, _ = f.economy.get("sales", {}).get(good, [0, 0, 0])
        record = records.get(good)
        if record is None or offered <= 0 or sold < offered or record.volume <= 0:
            continue
        unmet = max(0, unmet_demand(island, config, record))
        missed = max(missed, fac.ratio(unmet * sold // record.volume, full))
    for good, refused in f.economy.get(offtake.REFUSED, {}).items():
        # 引き取り契約を引き受けられなかった量（W-307。余る分がないので売り逃しと同じ。重み 1）
        full = fac.outputs_of(ctx.defs, f).get(good, 0)
        if full and refused > 0:
            missed = max(missed, fac.ratio(refused, full))
    history = [*f.economy.get(MISSED, []), missed][-config.get("firms.invest_turns") :]
    f.economy[MISSED] = history


# --- 工事の資材の代金の取り置き ------------------------------------------------------

SITE_HOLDS = "site_holds"  # island.scratch: 雇用の段で取り置いた資材の代金の (支払い手, 額)
# island.scratch: 雇用の段で国庫の項目から取り置いた施設の材料の代金（LB-45）。施設の番号 →
# (支払い手, 額, 項目の予算を比例で分けたか)。市場の段でその施設の買い注文の直前に戻す
FACILITY_HOLDS = "facility_holds"


def input_cost(
    island: IslandState, ctx: StageContext, f: Facility, rate: int, on_hand: bool = True
) -> int:
    """施設 f が市場の段で次のターンの材料に払う額の見込み（LB-45）。市場の段の買い方と同じ量
    （次のターンに使う分から手元の在庫を引いた量。学校と大学の積み増しは除く）と、ふだんの指値と
    運賃 rate で。雇用の段で、国庫の同じ項目から払う施設が予算を分けるときの要る額に足す。
    on_hand が偽なら手元の在庫を引かず、次のターンに使う分の全部の額（使った分を毎月買い足す
    額）。"""
    defs, config = ctx.defs, ctx.config
    power = config.get("power.good")
    needs = Market._input_needs(ctx, f, power, stockpile=False, on_hand=on_hand)
    if not needs:
        return 0
    official = planning.official(island) if planning.is_planned(island, defs) else {}
    subsidy = production_subsidy_rate(island, defs, config, f, ctx.turn)
    prices = island.economy.prices
    total = 0
    for good, qty in needs:
        usual, _ = Market._bid(ctx, f, good, prices, rate, good in official, subsidy)
        freight = freight_on(rate, good)
        limit = net_limit(usual, freight, 0)
        if limit > 0:
            total += gross_cost(limit, qty, freight, 0)
    return total


class SiteFunds:
    """工事が市場で資材に払う額の見込み。雇用の段で、優先度の高い工事から順に作業員の賃金と
    一緒に取り置く（優先度の低い工事が賃金で公共事業費を使い切り、優先度の高い工事が資材を
    買えなくならないように）。取り置いた分は、市場の段で工事の注文を出す前に戻す（_site_orders）。

    市場の段では、工事は国の倉庫の資材を先に使い、足りない分を値幅の上端の指値で買う。雇用の段
    ではまだ売りの注文がないので、手元の資材と雇う人手で進んだ後に要る次の1ターン分を、国の倉庫の
    在庫と前のターンに売りに出ていた量（どちらも見積もった工事の順に割り当てる）までで見積もる。
    """

    def __init__(self, island: IslandState, ctx: StageContext) -> None:
        self.island, self.ctx = island, ctx
        self.warehouse = stock.totals(island.warehouse)
        self.supply: dict[str, int] = {}  # 前のターンに施設が売りに出した量（生産の段で消す前）
        for f in island.facilities:
            for good, entry in f.economy.get("sales", {}).items():
                self.supply[good] = self.supply.get(good, 0) + entry[0]
            for good, cut in f.economy.get(CLEARANCE, {}).items():  # 値引きで出した量（MK-41）
                self.supply[good] = self.supply.get(good, 0) + cut.get("offered", 0)
        self.rates: dict[int, int] | None = None

    def cost(self, f: Facility, workers: int) -> int:
        """工事 f が workers 人で進んだ後、市場で資材に払う額の見込み（運賃を含む）。"""
        defs, config = self.ctx.defs, self.ctx.config
        total = fac.total_progress(defs, f)
        labor = fac.construction_labor(defs, f)
        rate = min(fac.ratio(workers, labor), fac.material_ratio(defs, f))
        after = min(f.progress + rate, total)
        width = to_basis(config.get("market.band"))
        amount = 0
        for good, need in sorted(fac.step_materials(defs, f, after).items()):
            qty = fac.materials_of(defs, f)[good]
            used = qty * after // total - qty * f.progress // total
            want = need - (stock.total(f.stock, good) - used)
            free = max(0, min(want, self.warehouse.get(good, 0)))
            if free:
                self.warehouse[good] -= free
            buy = min(want - free, self.supply.get(good, 0))
            if buy <= 0:
                continue
            self.supply[good] -= buy
            if self.rates is None:
                sites = [s for s in self.island.facilities if not s.built]
                self.rates = freight_rates.rates_of(self.island, defs, config, sites)
            limit = material_limit(self.island, config, good, width)
            amount += gross_cost(limit, buy, freight_on(self.rates.get(f.id, 0), good), 0)
        return amount

    def repairs(self, *, state_only: bool = False) -> int:
        """国営の施設の傷んだ設備を直す資材に、市場で払う額の見込み（回6。国の倉庫の分と、前の
        ターンに売りに出ていた量を超える分は除く。運賃は見込まない）。"""
        island, defs, config = self.island, self.ctx.defs, self.ctx.config
        width = to_basis(config.get("market.band"))
        amount = 0
        for f, _, _ in Market._repairs(island, self.ctx, state_only=state_only):
            if f.owner == OWNER_PRIVATE:
                continue
            for good, want in equipment.wants(defs, config, f).items():
                free = max(0, min(want, self.warehouse.get(good, 0)))
                if free:
                    self.warehouse[good] -= free
                buy = min(want - free, self.supply.get(good, 0))
                if buy <= 0:
                    continue
                self.supply[good] -= buy
                amount += gross_cost(material_limit(island, config, good, width), buy, 0, 0)
        return amount


# --- 段 -------------------------------------------------------------------------


class Market(IslandStage):
    name = "market"

    def run_island(self, island: IslandState, ctx: StageContext) -> None:
        if not island.has_economy:
            return
        defs, config = ctx.defs, ctx.config
        traders.open_cargo_book(island, config)  # 荷が動く前の、商社の荷の仕入れ値（FX-106）
        # 計画経済の公定価格（フェーズ3-4）: 見直しのターンなら解き直し、基準の値段にする
        standing.expire(island, ctx.turn)
        official = planning.prepare(island, defs, config, ctx.turn)
        retail.prepare(island, config)
        island.scratch[retail.UNRETAILED] = (services.good_of(config), retail.good_of(config))
        rates = freight_rates.facility_rates(island, defs, config)
        hh_rate = island.scratch["freight_household"]
        freight_rates.keep_household(island, hh_rate)  # 次のターンの公共事業の資材の見積もりに使う
        self._switch_recipes(island, ctx)
        for f in island.facilities:
            f.economy.pop("fuel_restock_short", None)
        # 船の前注文（FX-60）: 取り消し・作った船の取り置き・代金の支払い・引き渡し（造船所が売りに
        # 出す前に、注文の分を取り置く）
        ship_orders.run(island, defs, config, ctx.turn)
        # 商社と作り手の引き取り契約（W-307）: 申し込みと引き受け、作り手が売りに出す前の納品
        offtake.propose(island, defs, config, ctx.turn)
        offtake.deliver(island, defs, config, ctx.turn)
        # 売りの二国間契約の分を、作り手の在庫の余りから先に取り置く（W-303）
        traders.release_contract_hold(island)  # 前のターンの取り分けが残っていれば戻す（念のため）
        traders.reserve_for_contracts(island, defs, config, ctx.turn)
        # 契約の分を倉庫から取り分け、国内の売りと払い出しに回さない（trade.contract_hold）
        traders.hold_for_contracts(island, defs, config, ctx.turn)
        self._supply_sites_from_warehouse(island, ctx)
        books_by_good: dict[str, Book] = {}
        if trade.started(island):  # 物がないときの海外の食料商人が来るか（FX-73。W-239）
            hungry = self._anyone_hungry(island, ctx)
            food_merchant.decide(island, hungry, ctx.turn, config.get("foreign_merchant.enabled"))
        self._warehouse_orders(island, ctx, books_by_good)
        self._facility_orders(island, ctx, books_by_good, rates)
        self._services_orders(island, ctx, books_by_good, official)
        self._trade_orders(island, ctx, books_by_good, rates, hh_rate)
        self._subsistence_orders(island, ctx, books_by_good)
        if forces.hold_on_sale_on(config):
            self._fit_army_orders(island, books_by_good)
        offered = {  # 買い手は、いま売りに出ている量を見て注文する（ない物にお金を取り置かない）
            # 値引きの売り（MK-41）は、ふだんの売りに出した在庫の出し直しなので数えない
            good: sum(order.quantity for order, party in book.sells if not party.clearance)
            for good, book in books_by_good.items()
        }
        self._site_orders(island, ctx, books_by_good, rates, offered, hh_rate)
        self._transport_orders(island, ctx, books_by_good, hh_rate, offered)
        self._machine_orders(island, ctx, books_by_good, hh_rate, offered)
        self._household_orders(island, ctx, books_by_good, hh_rate, offered)
        if not config.get("power.fuel_restock_after_clearing"):
            self._fuel_orders(island, ctx, books_by_good, rates)  # 前の形（ふだんの板寄せの中）
        self._contract_orders(island, ctx, books_by_good)
        transport = self._transport_entity(island, ctx)
        routes = freight_rates.Routes(island, defs)
        island.scratch[CLEARING] = (transport, routes)
        bought: dict[str, int] = island.scratch.setdefault("household_bought", {})
        results: dict[str, auction.Result] = {}
        stale: dict[str, dict[int, int]] = {}  # 財 → 買い注文の番号 → 今夜捨てられる分を買った量
        persons = {n: h["persons"] for n, h in island.economy.households.items()}
        shop_good = retail.good_of(config)
        for good in sorted(books_by_good):
            if good == shop_good:  # 小売りは品物の市場の後に（回7）
                continue
            self._clear(island, ctx, good, books_by_good, official, persons, results, stale)
        self._retail(island, ctx, books_by_good, official, persons, results, stale)
        self._record_shortages(books_by_good, results, stale)
        self._record_households(island, books_by_good, results)
        self._warehouse_results(island, ctx, books_by_good, results)
        # 国内で買い足した契約の分も、施設への払い出しと今夜の傷みの前に取り分ける
        traders.hold_for_contracts(island, defs, config, ctx.turn)
        self._refresh_waiting(island, ctx)
        for f, good, qty, cost in island.scratch.pop(REPAIR, []):  # 直す資材を設備に入れる（回6）
            equipment.install(defs, f, good, qty, cost)
        self._trade_settled(island, ctx, rates)
        offtake.settle(island, defs, config, results, transport)  # 引き取り契約の精算（W-307）
        drawn = island.scratch.get(MORTGAGE_DRAWN)
        if drawn:  # 住宅ローンで買った額は、取り置きを戻す前に数える（回3）
            island.scratch[MORTGAGE_DRAWN] = {
                layer: (loan, sum(a - p.reserved for p, a in growing))
                for layer, (loan, growing) in drawn.items()
            }
        for _, book in sorted(books_by_good.items()):
            for _, party in book.buys:
                funds.release(island, party.payer, party.reserved)
                party.reserved = 0
            for _, party in book.sells:
                funds.release(island, MERCHANT_GAP, party.reserved)
                party.reserved = 0
        self._settle_mortgage(island, ctx)
        self._supply_facilities_from_warehouse(island, ctx)
        self._fuel_reserves_after_clearing(
            island, ctx, books_by_good, results, rates, official, persons
        )
        for book in books_by_good.values():
            for _, party in book.sells:  # 2巡目も終わってから、海外の商人の公定価格との差を戻す
                funds.release(island, MERCHANT_GAP, party.reserved)
                party.reserved = 0
        needs.close_cars(island, config)
        needs.close_clothes(island, config, ctx.defs)
        foreign = self._foreign_supply(config, books_by_good, results)
        island.scratch[traders.FOREIGN_SUPPLY] = foreign
        island.scratch[traders.TRADER_SHORT] = self._trader_short(config, books_by_good, results)
        sold = self._imports_sold(books_by_good, results)
        self._spoil(island, ctx)
        self._imports_left(island, sold)
        self._contract_sales(island, ctx, books_by_good, results)
        self._record(island, ctx, books_by_good, results, bought)
        self._trader_sales(island, ctx, books_by_good, results)
        self._remember_food(island, ctx, books_by_good, results)
        self._adapt_usual(island, ctx, books_by_good)
        self._adapt_materials(island, ctx, books_by_good, results)
        self._update_prices(island, ctx, books_by_good, results)
        contracts.review_prices(island, defs, config)  # 土木業者の単価（IN-33）
        power = config.get("power.good")
        # 企業向けサービスの断った注文の配分は、全戸の操業目標を更新する前にまとめて計算して固める
        island.scratch[SHORTAGE_SHARES] = shortage_shares(island, ctx)
        if official:
            self._plan_record(island, ctx, books_by_good, official, bought)
        else:  # 公定価格がまだない計画経済の島も、電気の差と持ち越した未払いを払う（PL-60）
            planning.pay_price_subsidies(island, config, ctx.turn)
        for f in island.facilities:
            outputs = fac.recipe_of(defs, f)["outputs"]
            if f.built and not outputs and f.economy.get("target", fac.FULL) < fac.FULL:
                if not is_shut(f):
                    # 物を作らない施設は売れ行きを見ないので、操業目標はいつも全力（前の版で
                    # 建て増した学校の目標が半分のまま残っていたのを戻す）。雇う人は予算の許す分まで
                    f.economy["target"] = fac.FULL
            if f.built and "target" in f.economy and any(g != power for g in outputs):
                if not is_shut(f):  # 休止の間は、休止の前の目標のまま置く（FM-102）
                    # 計画経済の国営施設は、採算ではなく生産目標に合わせて動く（フェーズ3-4）
                    goal = planning.target(island, f, defs, config) if official else None
                    if goal is None:
                        goal = ctx.formula("operating_target")(island, f, ctx)
                        record_missed(island, f, ctx)
                    # 造船所は前注文の残りを先に作る（FX-60）
                    before = f.economy.get("target", fac.FULL)
                    goal = ship_orders.production_goal(defs, config, f, goal, before)
                    f.economy["target"] = goal
        services.plan(
            island,
            config,
            planning.is_planned(island, defs),
            self._services_unmet(island, config, books_by_good, results),
        )
        from hakoniwa_core.economy.power_fuel_notice import after_market

        after_market(island, ctx)

    def _clear(
        self,
        island: IslandState,
        ctx: StageContext,
        good: str,
        books_by_good: dict[str, Book],
        official: dict[str, int],
        persons: dict[str, int],
        results: dict[str, auction.Result],
        stale: dict[str, dict[int, int]],
    ) -> None:
        """財 good の板寄せをして、約定を払い物を移す。

        二国間契約で売る分の政府の買い（FX-24）は、ほかの注文の板寄せの後で、売れ残りから買う
        （_contract_round。W-309）。公定価格の財は割り当ての順位（PL-62）で分けるので分けない。
        """
        book = books_by_good[good]
        lot = lots.lot_of(ctx.config, ctx.defs.goods, good)
        if lot > 1:  # 1 つずつ数える財は 1 単位の倍で買う（MK-52）
            self._whole_buys(island, good, book, lot)
        self._note_household_orders(island, good, book)
        held = (
            []
            if official.get(good)
            else [
                k
                for k, (o, p) in enumerate(book.buys)
                if p.kind == STORE and o.priority == CONTRACT_PRIORITY
            ]
        )
        args = (island, ctx, good, books_by_good, official, persons, results, stale)
        if not held:
            self._clear_book(*args)
            return
        keep = [k for k in range(len(book.buys)) if k not in held]
        domestic = Book([book.buys[k] for k in keep], book.sells)
        books_by_good[good] = domestic
        self._clear_book(*args)
        for k, buy in zip(keep, domestic.buys, strict=True):
            book.buys[k] = buy
        books_by_good[good] = book
        self._contract_round(island, ctx, good, book, keep, held, results, stale)

    @staticmethod
    def _record_households(
        island: IslandState, books_by_good: dict[str, Book], results: dict[str, auction.Result]
    ) -> None:
        """家計の画面の統計を残す（W-346。記録だけで計算には使わない）: 電気に払った額（生産の段の
        電気の板寄せ）、財ごとの取り置いた額と使った額、家計の暮らしの買い注文に買えなかった分が
        あった財の指値の範囲。住宅の資材に払った額は約定のところで足してある。"""
        stats = island.stats
        power = sum(island.scratch.get("household_power", {}).values())
        if power:
            stats[HOUSEHOLDS_POWER] = power
        orders = island.scratch.get(HOUSEHOLD_ORDERS, {})
        spent = island.scratch.get(HOUSEHOLD_SPENT, {})
        for good in sorted(set(orders) | set(spent)):
            reserved, low, high = orders.get(good, (0, None, None))
            if reserved:
                stats[HOUSEHOLDS_RESERVED + good] = reserved
            if spent.get(good):
                stats[HOUSEHOLDS_SPENT + good] = spent[good]
            book, result = books_by_good.get(good), results.get(good)
            if low is None or book is None or result is None:
                continue
            short = any(
                order.quantity > (result.bought[k] if k < len(result.bought) else 0)
                for k, (order, party) in enumerate(book.buys)
                if party.kind == HOUSEHOLD and party.layer != "housing"
            )
            if short:
                stats[HOUSEHOLDS_LIMIT_LOW + good] = low
                stats[HOUSEHOLDS_LIMIT_HIGH + good] = high

    @staticmethod
    def _note_household_orders(island: IslandState, good: str, book: Book) -> None:
        """家計の買い注文の取り置いた額と指値の範囲を、財ごとに残す（W-346。家計の画面の記録だけで、
        計算には使わない）。取り置きを分け合う段（Party.pool）は、まとめて取り置いた頭の分を
        1 回だけ数える（頭の注文の量が 1 つずつ数える財の切り捨てで 0 になっても、ほかの段が残れば
        数える。ネオンの見直し #9571 の 2）。住宅の資材（使う額の予定の外で、財産の一部と住宅
        ローンで買う）は入れない。"""
        plan = island.scratch.setdefault(HOUSEHOLD_ORDERS, {})
        seen: set[int] = set()  # 取り置きを数えた頭
        for order, party in book.buys:
            if party.kind != HOUSEHOLD or party.layer == "housing" or order.quantity <= 0:
                continue
            row = plan.setdefault(good, [0, None, None])
            head = party.pool or party
            if id(head) not in seen:
                seen.add(id(head))
                row[0] += head.reserved
            if order.limit is not None:
                row[1] = order.limit if row[1] is None else min(row[1], order.limit)
                row[2] = order.limit if row[2] is None else max(row[2], order.limit)

    @staticmethod
    def _whole_buys(island: IslandState, good: str, book: Book, lot: int) -> None:
        """1 つずつ数える財（MK-52）の買い注文の量を lot（1 単位）の倍にする。1 単位に満たない端
        は買い手ごとに次のターンへ持ち越し、たまって 1 単位になったターンに 1 単位買う（毎ターン
        0.1 隻ずつ買う国の倉庫の決まった買いは、10 ターンに 1 隻）。持ち越しを足して今の量より
        多く買うときは、足りない取り置きを今の注文の 1 単位あたりの取り置きで足す。払えなければ
        切り捨てる。
        このターンに注文を出さなかった買い手の持ち越しは消す。"""
        table = lots.carry_table(island, good)
        fresh: dict[str, int] = {}
        for k, (order, party) in enumerate(book.buys):
            key = f"{party.kind}:{party.name}"
            carried = fresh.get(key, table.get(key, 0))
            whole, rest = lots.whole_order(carried, order.quantity, lot)
            if whole > order.quantity and not Market._fund_lot(island, order, party, whole):
                whole = lots.floor(order.quantity, lot)
                rest = min(lot - 1, max(0, carried) + max(0, order.quantity) - whole)
            fresh[key] = rest
            if whole != order.quantity:
                book.buys[k] = (replace(order, quantity=whole), party)
        table.clear()
        table.update({key: v for key, v in fresh.items() if v > 0})
        if not table:
            island.economy.ext.get(lots.CARRY, {}).pop(good, None)

    @staticmethod
    def _fund_lot(island: IslandState, order: Order, party: Party, whole: int) -> bool:
        """量を whole に増やす買い注文の、足りない取り置きを足す。足せたら真。

        取り置きを量の割合で増やすだけだと、代金・運賃・税の切り捨ての端数のぶん、1 単位の代金に
        届かないことがある（量が 0.1 台のように小さいほど大きくずれる）。足りないまま約定すると
        取り置きより多く払い、同じ払い手のほかの注文の取り置きまで食って、市場の段の終わりに取り
        置きを戻せなくなった（mk52-whole-1208 の FundsError）。そこで指値のある注文は、増やす量を
        指値で買う額に切り捨ての端数（代金・運賃・税で 5 まで）を足して取り置く。値段の曲線の段
        （Party.pool）の頭も、ほかの段の取り置きはそのままで、増やす量を頭の（一番高い）指値で
        買う額が足りればよい。指値のない注文は、割合の額に端数の余裕を足す。"""
        if party.pool is not None or order.quantity <= 0:
            return False
        more = whole - order.quantity
        if order.limit is not None:
            extra = gross_cost(order.limit, more, party.freight, party.tax) + 5
        else:
            extra = -(-(party.reserved + 8) * more // order.quantity) + 8
        if extra <= 0:
            return True
        if funds.available(island, party.payer) < extra:
            return False
        funds.commit(island, party.payer, extra)
        party.reserved += extra
        return True

    def _contract_round(
        self,
        island: IslandState,
        ctx: StageContext,
        good: str,
        book: Book,
        keep: list[int],
        held: list[int],
        results: dict[str, auction.Result],
        stale: dict[str, dict[int, int]],
    ) -> None:
        """二国間契約で売る分の政府の買い（book.buys の held 番目）を、国内などの注文（keep 番目）の
        板寄せで売れ残った売りから買う（W-309。前は一緒に板寄せし、上端の指値と高い順位で、国内の
        火力発電の石炭まで先に取った）。指値と国庫の取り置きは同じ。島の値段は前の回のまま（契約の
        買いは値段を押し上げない）。結果は1つにまとめる（買いと売りの並びは book のまま。買いの量に
        契約の分も足すので、買えなかった量は品薄の記録に入る）。"""
        first = results[good]
        reference = island.economy.prices.get(good, 1)
        low, _ = auction.band(reference, to_basis(ctx.config.get("market.band")))
        # 値引きの売りは、ふだんの売りと在庫を分け合う。両方の残りをそのまま足すと、無い荷まで買う
        remaining = unsold_stock(book, first.sold)
        cheapest = sorted(enumerate(book.sells), key=lambda row: auction.sell_limit(row[1][0]))
        rest = {
            j: 0 if outlet_only(p) else draw_unsold(remaining, p, o.quantity - first.sold[j])
            for j, (o, p) in cheapest
        }
        left = [
            (j, replace(o, quantity=rest[j]), p)
            for j, (o, p) in enumerate(book.sells)
            if rest[j] > 0
        ]
        second = Book([book.buys[k] for k in held], [(o, p) for _, o, p in left])
        top = max(auction.buy_limit(o, first.high) for o, _ in second.buys)
        asks = [replace(o, limit=min(low, top)) if o.limit is None else o for o, _ in second.sells]
        # 支払う値段は市場の値段（売れ残りの指値がそれより上なら指値）までで、上端まで払わない
        ceiling = max([first.price, *(o.limit for o in asks if o.limit <= top)])
        late = auction.clear(
            [o for o, _ in second.buys],
            asks,
            reference,
            bounds=(1, max(1, min(top, ceiling))),
            lot=lots.lot_of(ctx.config, ctx.defs.goods, good),
        )
        here = {keep[j]: qty for j, qty in stale.get(good, {}).items()}
        if late.volume > 0:
            transport, routes = island.scratch[CLEARING]
            bought: dict[str, int] = island.scratch.setdefault("household_bought", {})
            spoiled = self._settle(island, ctx, good, second, late, transport, bought, routes)
            for j, qty in spoiled.items():
                here[held[j]] = here.get(held[j], 0) + qty
        stale[good] = here
        filled = [0] * len(book.buys)
        for j, k in enumerate(keep):
            filled[k] = first.bought[j]
        for j, k in enumerate(held):
            filled[k] = late.bought[j]
        sold = list(first.sold)
        for n, (j, _, _) in enumerate(left):
            sold[j] += late.sold[n]
        results[good] = auction.Result(
            price=first.price,
            volume=first.volume + late.volume,
            demand=first.demand + sum(book.buys[k][0].quantity for k in held),
            supply=first.supply,
            low=first.low,
            high=max(first.high, top),
            bought=filled,
            sold=sold,
        )

    def _clear_book(
        self,
        island: IslandState,
        ctx: StageContext,
        good: str,
        books_by_good: dict[str, Book],
        official: dict[str, int],
        persons: dict[str, int],
        results: dict[str, auction.Result],
        stale: dict[str, dict[int, int]],
    ) -> None:
        """注文の板（books_by_good[good]）1つ分の板寄せと支払い。

        売れ残りの値引き（MK-41）の売りがあれば、それを除いてふだんの板寄せ（1回目）をし、その後に
        1回目で買えなかった買い注文の残りと値引きの売りだけで2回目の板寄せ（アウトレット）をする
        （_outlet）。値引きの売りがなければ1回だけ。"""
        book = books_by_good[good]
        reference = island.economy.prices.get(good, 1)
        outlet = [k for k, (_, p) in enumerate(book.sells) if p.clearance]
        shop = [k for k, (_, p) in enumerate(book.sells) if not p.clearance]
        first = Book(book.buys, [book.sells[k] for k in shop]) if outlet else book
        bounds, allocate = self._limits(island, ctx, good, first, official, persons)
        # 値段を問わない売り（腐る物・倉庫から出す物）の付け値は、前の値段の market.band 引き。
        # 値幅をなくしても、売りが買いより多いだけで値段が 1 まで落ちないように（2026-10-20）
        low, _ = auction.band(reference, to_basis(ctx.config.get("market.band")))
        default = min(low, bounds[1])
        sells = [o if o.limit is not None else replace(o, limit=default) for o, _ in first.sells]
        for k, order in self._landed_asks(island, ctx, good, first, default, bounds[1]).items():
            sells[k] = order
        # 公定価格の財（値幅なし）は、だれの値札も同じなので効かせない（売る順も変えない）
        near = near_ask_width(ctx.config) if bounds[0] < bounds[1] else 0
        if near:
            # 値段を問わない売り（今夜傷む物・倉庫から出す物）は、同じ組の中でも先に売れる（MK-68）
            for k, (placed, _) in enumerate(first.sells):
                if placed.limit is None:
                    sells[k] = replace(sells[k], priority=sells[k].priority + 1)
        if sells and ctx.config.get("market").get("state_bid_match", False):
            ask = min((auction.sell_limit(o) for o in sells if o.quantity > 0), default=None)
            if ask is not None and bounds[0] <= ask <= bounds[1]:
                self._match_state_bids(island, good, first, ask)
        cap = min(works_price_cap(island, ctx.config, good), bounds[1])
        raised = self._slide_works_bids(island, good, first, sells, cap) if cap > 0 else []
        self._raise_army_bids(island, first, sells, bounds[1])
        if ctx.defs.goods[good].get("food"):
            # 前のターンの値段で約定できた量（W-285 の 1-C の見張り）: 前の値段以上の指値の買いと、
            # 前の値段以下の指値の売りの小さいほう
            buys = sum(
                o.quantity for o, _ in first.buys if auction.buy_limit(o, reference) >= reference
            )
            asks = sum(o.quantity for o in sells if auction.sell_limit(o) <= reference)
            island.stats[f"market.{good}.at_prev"] = from_milli(min(buys, asks))
        result = auction.clear(
            [o for o, _ in first.buys],
            sells,
            reference,
            bounds=bounds,
            allocate_buys=allocate,
            lot=lots.lot_of(ctx.config, ctx.defs.goods, good),
            near=near,
        )
        if any(result.bought[i] > 0 for i in raised):
            island.scratch.setdefault(WORKS_PAID, {})[good] = result.price
        if result.volume <= 0:
            # 約定しなかったときの気配は、前の値段から market.band までしか動かさない（売り手の
            # 指値は前の値段の値幅の上端までなので、気配が一度に下がると次のターンに費用より安く
            # 売りに出すことになる。見直し役が挙げた場面）
            lo, hi = auction.band(reference, to_basis(ctx.config.get("market.band")))
            result.price = max(bounds[0], min(bounds[1], max(lo, min(hi, result.price))))
        self._late_to_eaters(first, result)
        transport, routes = island.scratch[CLEARING]
        bought: dict[str, int] = island.scratch.setdefault("household_bought", {})
        stale[good] = self._settle(island, ctx, good, first, result, transport, bought, routes)
        if outlet:
            result = self._outlet(island, ctx, good, book, result, shop, outlet, allocate, stale)
        results[good] = result

    @staticmethod
    def _landed_asks(
        island: IslandState, ctx: StageContext, good: str, book: Book, low: int, high: int
    ) -> dict[int, Order]:
        """欲しい量と売りの量で決めた指値（landed_ask）を付けた、板寄せに渡す売り（売りの番号 →
        注文）。船で国の倉庫に届いた傷みやすい食料（MK-56）と、切り替え market.food_ask_by_demand が
        入なら、商社が輸入した食料と、作り手が今夜捨てる食料（MK-59）。

        契約の魚や肉は、値段を問わずに売りに出すと、欲しい量が売りの何十倍あっても毎ターン値幅の下端
        で約定した。飢えていない家計は、売りに出た量 × 人数の割合を切り捨てた取り分までしか頼まない
        （LB-20）ので、買いの合計が売りにほんの少し届かず、板寄せが余りと見て安い方を選ぶ（公開の
        世界の島 2 の魚 T310〜T330: 393 → 65.4）。計画経済の島と切のときは空。国の備蓄の買い足しは、
        市場の記録の需要と同じく欲しい量に数えない。

        商社の魚や肉も同じ形で、何倍足りなくても、商社の下限（FX-63）や期限の近い荷の値幅の下端まで
        毎ターン下がり、足りないまま輸入が引き合わなくなった（W-362）。商社のふだんの売りは、自分の
        下限とこの値段の高い方。値段を問わない売り（商社の期限の近い荷、作り手が今夜捨てる分）は、
        足りないターンだけこの値段で、余るターンは今までどおり値幅の下端（値段を付けると、余りの
        少ないターンに、それより安いふだんの荷が先に売れて、今夜捨てる荷が残る）。

        足りないターンも、家計の注文は取り分の切り捨ての分だけ売りに届かず、少し売れ残る。売れ残る
        のが今夜捨てる荷にならないように、同じ値段の荷の中では先に売る（優先順位を 1 つ上げる）。
        作り手が今夜捨てる分は、同じ作り手のふだんの売りの指値より高くしない（高いと、ふだんの荷が
        先に売れる。値幅の下端よりは下げない）。

        注文そのものは書き換えない（今夜捨てる物の渡し方 W-297 と売れ残りの数え方は同じ）。"""
        food = bool(ctx.defs.goods[good].get("food"))
        priced = priced_by_demand(ctx.config, book, food)
        if not priced or planning.is_planned(island, ctx.defs):
            return {}
        reference = island.economy.prices.get(good, 1)
        update = ctx.formula("price_update")
        ask = landed_ask(
            [(auction.buy_limit(o, high), o.quantity) for o, p in book.buys if not p.stockpile],
            [(auction.sell_limit(o), o.quantity) for o, _ in book.sells],
            island.scratch.get(FOOD_HELD_BACK, {}).get(good, 0),
            reference,
            low,
            lambda *amounts: update(*amounts, ctx),
        )
        short = ask >= reference  # 値段の上限（混合経済）で止める前の値段で見る
        ask = min(ask, high)
        placed: dict[int, Order] = {}
        for k in priced:
            order, party = book.sells[k]
            if order.limit is not None:
                placed[k] = replace(order, limit=max(order.limit, ask))
            elif party.facility is None:
                placed[k] = replace(order, limit=ask)
        if not short:
            return placed
        own: dict[int, int] = {}  # 施設 → ふだんの売りの指値（商社の荷は上で決めた指値）
        for k, (order, party) in enumerate(book.sells):
            limit = placed.get(k, order).limit
            if party.facility is None or party.clearance or limit is None or order.quantity <= 0:
                continue
            own[party.facility.id] = min(limit, own.get(party.facility.id, limit))
        for k in priced:
            order, party = book.sells[k]
            if order.limit is None and party.facility is not None:
                limit = max(low, min(ask, own.get(party.facility.id, ask)))
                first = 0 if party.keeps else 1
                placed[k] = replace(order, limit=limit, priority=order.priority + first)
        return placed

    @staticmethod
    def _match_state_bids(island: IslandState, good: str, book: Book, ask: int) -> None:
        """売りと同じ板の値段に指値を合わせ、量を保ったまま代金と運賃の差額を取り置く。"""
        for i, (order, party) in enumerate(book.buys):
            if order.limit is None or not order.limit < ask <= party.state_bid_limit:
                continue
            spare = funds.available(island, party.payer)
            budget = party.state_bid_budget
            if budget is not None:
                spare = min(spare, budget.remaining)
            maximum = party.reserved + spare
            limit = ask
            if gross_cost(ask, order.quantity, party.freight, party.tax) > maximum:
                # 量はそのままで、端数も含めて取り置ける一番高い指値を探す。
                low, high = order.limit, ask
                while low + 1 < high:
                    mid = (low + high) // 2
                    if gross_cost(mid, order.quantity, party.freight, party.tax) <= maximum:
                        low = mid
                    else:
                        high = mid
                limit = low
            if limit <= order.limit:
                continue
            extra = gross_cost(limit, order.quantity, party.freight, party.tax) - party.reserved
            funds.commit(island, party.payer, extra)
            party.reserved += extra
            if budget is not None:
                budget.remaining -= extra
            book.buys[i] = (replace(order, limit=limit), party)
            assert party.facility is not None
            party.facility.economy[BIDS]["limits"][good] = limit

    @classmethod
    def _slide_works_bids(
        cls, island: IslandState, good: str, book: Book, sells: list[Order], cap: int
    ) -> list[int]:
        """国庫が払う工事の資材の買い（積算の値段のままの注文だけ。どれも同じ指値）を、上限 cap
        （積算し直した値段の market.works_price_slide 増し。MK-65）までの売りに届く指値へ上げる。
        上げた買いの番号を返す。

        その値段までの売りで、その値段以上の買い（ほかの買い手の分も）がみな足りる、一番低い売りの
        指値まで上げる。積算の値段で足りるなら上げない（要らないのに上げると、同じ値段で並ぶほかの
        買い手を押しのけ、ぎりぎりの予算では量も減る）。上限までの売りを合わせても足りなければ、その
        中の一番高い指値まで上げる。お金が足りなければ、上げた値段で買える量に減らす（値段は約定価格で
        払うので、上げた分をいつも払うわけではない）。"""
        works = {
            i: order.limit
            for i, (order, party) in enumerate(book.buys)
            if party.estimate and party.payer.entity == ledger.GOV and order.limit is not None
        }
        if not works:
            return []
        want = sum(book.buys[i][0].quantity for i in works)

        def enough(price: int) -> bool:
            rivals = sum(
                o.quantity
                for i, (o, _) in enumerate(book.buys)
                if i not in works and auction.buy_limit(o, price) >= price
            )
            offered = sum(o.quantity for o in sells if auction.sell_limit(o) <= price)
            return offered >= want + rivals

        estimate = min(works.values())
        asks = sorted({auction.sell_limit(o) for o in sells if o.quantity > 0})
        reach = [ask for ask in asks if estimate < ask <= cap]
        if not reach or enough(estimate):
            return []
        limit = next((ask for ask in reach if enough(ask)), reach[-1])
        raised = []
        for i, plain in works.items():
            if plain >= limit:
                continue
            order, party = book.buys[i]
            maximum = party.reserved + funds.available(island, party.payer)
            money = maximum * BASIS // (BASIS + party.freight + party.tax)
            qty = min(order.quantity, qty_for(money, limit))
            if qty <= 0:
                continue
            if qty < order.quantity:
                cls._unfunded(island, {good: (order.quantity, limit)}, {good: (qty, limit)})
                if party.kind == SITE and party.facility is not None:
                    party.facility.ext["short_funds"] = funds.limit_of(island, party.payer)
            reserved = gross_cost(limit, qty, party.freight, party.tax)
            funds.commit(island, party.payer, reserved - party.reserved)
            funds.release(island, party.payer, party.reserved - reserved)
            party.reserved = reserved
            book.buys[i] = (replace(order, limit=limit, quantity=qty), party)
            raised.append(i)
        return raised

    @staticmethod
    def _raise_army_bids(island: IslandState, book: Book, sells: list[Order], high: int) -> None:
        """軍の待たない買い（Party.reach のある注文。兵と捕虜の食べ物、部隊が使う燃料、買い手が国
        だけの軍事品。MI-73）の指値を、上限 reach までで足りる一番低い値段へ上げる。積算の値段と
        上限は、同じ財のどの注文も同じ。

        買える量は、その値段以下の売りから、高い指値のほかの買い手の分を除いた残りまで。同じ指値の
        買い手とは、板寄せの割当ルール（優先順位の高い順、同じ順位の中は量に比例）で分ける。値幅の
        上端（値段の上限を決めた財では、その上限）では、もっと高く指した買い手も同じ指値とみる。
        だから上げる先は、売りの指値か、ほかの買い手の指値の 1 つ上か、上限になる。上限まで上げて
        も足りなければ、買える量が一番多い中で一番低い値段にする（買い手が国だけの弾薬は、売り手の
        値札まで。それより上げても出てくる量は増えず、値段だけが上がる）。

        お金が足りなければ、その値段で買える量に減らす。上げる時は、同じ財の軍の注文（待つ備蓄の
        買いも）の取り置きをまとめて外し、注文の並びの順（部隊にいま要る物が先）に取り直す。備蓄
        の注文がお金を持ったまま、いま要る分が減る事はない。"""
        army = [
            i
            for i, (order, party) in enumerate(book.buys)
            if party.kind == STORE and (party.reach or party.estimate) and order.quantity > 0
        ]
        keen = [i for i in army if book.buys[i][1].reach]
        if not keen:
            return
        plain, rank = min((book.buys[i][0].limit or 0, book.buys[i][0].priority) for i in keen)
        top = min(high, max(book.buys[i][1].reach for i in keen))
        rivals = [
            ((min(auction.buy_limit(order, high), high), order.priority), order.quantity)
            for i, (order, _) in enumerate(book.buys)
            if i not in keen and order.quantity > 0
        ]
        offers = [(auction.sell_limit(o), o.quantity) for o in sells if o.quantity > 0]
        wanted: dict[Payer, int] = {}
        purse: dict[Payer, int] = {}
        for i in army:
            order, party = book.buys[i]
            held = purse.get(party.payer, funds.available(island, party.payer))
            purse[party.payer] = held + party.reserved
            if party.reach:
                wanted[party.payer] = wanted.get(party.payer, 0) + order.quantity

        def filled(price: int) -> int:
            offered = sum(qty for ask, qty in offers if ask <= price)
            want = sum(min(qty, qty_for(purse[payer], price)) for payer, qty in wanted.items())
            left = max(0, offered - sum(qty for bid, qty in rivals if bid > (price, rank)))
            beside = sum(qty for bid, qty in rivals if bid == (price, rank))
            return want if want + beside <= left else left * want // (want + beside)

        marks = {ask for ask, _ in offers} | {bid + 1 for (bid, _), _ in rivals} | {top}
        prices = [plain, *(p for p in marks if plain < p <= top)]
        limit = max(prices, key=lambda price: (filled(price), -price))
        if limit <= plain:
            return
        for i in army:
            party = book.buys[i][1]
            funds.release(island, party.payer, party.reserved)
            party.reserved = 0
        for i in army:
            order, party = book.buys[i]
            bid = limit if party.reach else order.limit or 0
            qty = min(order.quantity, qty_for(funds.available(island, party.payer), bid))
            party.reserved = gross_cost(bid, qty, party.freight, party.tax)
            funds.commit(island, party.payer, party.reserved)
            book.buys[i] = (replace(order, limit=bid, quantity=qty), party)

    def _outlet(
        self,
        island: IslandState,
        ctx: StageContext,
        good: str,
        book: Book,
        first: auction.Result,
        shop: list[int],
        outlet: list[int],
        allocate: auction.Allocate | None,
        stale: dict[str, dict[int, int]],
    ) -> auction.Result:
        """売れ残りの値引き（MK-41）の2回目の板寄せ（アウトレット）。1回目（first、値引きの売りを
        除いたふだんの板寄せ。払い済み）で買えなかった買い注文の残り（指値・優先順位・取り置きは
        そのまま）と、値引きの売り（book.sells の outlet 番目）だけで板寄せし、その回の値段で払う。
        値段の範囲は 1 から1回目の値段まで（1回目に売りがなければ前の値段まで）。アウトレットは
        ふだんの値段より高く売らない。

        契約で届いて市場に出した国の荷の値引き（MK-66）は、島の作り手と商社の値引きの後に、それでも
        買えなかった買い注文の残りだけで、もう 1 回板寄せする。一緒に売ると、安く仕入れた国の荷が
        先に売れて、売れ残りを抱えた作り手の値引きの客を奪う。島の外へ売る買い手（商社の輸出の買いと
        海外の商人）には売らない。島の人のために国が買った荷を、国の損で外へ安く流すことになる。

        返すのは全部の回をまとめた1つの結果（もとの注文の並び）: 約定量は全部の回の
        合計、売りの量と買いの量はもとのまま（2回目に出し直した分を2度数えない）、値段は1回目の
        値段。品切れの記録・希望価格の見直し・国の倉庫の結果などは、今どおりこれを読む。

        島の値段と市場の記録の値段（scratch[CLEARANCE]。_record）は1回目の値段。ただし1回目の値段が
        前の値段より高く、2回目の後に1回目の値段以上の指値で買えなかった買い手が残らない（1回目の
        品薄を値引きの分がみな満たした）ときは、前の値段のまま。値引きで満たされた買い手を満たされ
        なかったことにすると、値引きのあいだ島の値段が毎ターン値幅ずつ上がった（1つの値段の板寄せで
        値引きを除いた値段を残した形の full の比べ。2026-11-10）。1回目に売りがなければ前の値段。"""
        reference = island.economy.prices.get(good, 1)
        top = first.price if first.supply > 0 else reference
        # 値引きの売りは、同じ売り手がふだんの指値で1回目に出して売れ残った量までに減らす（在庫は
        # みな1回目に出しているので、1回目は値引きのないときと同じ。売れ残った超えた分だけを安く
        # 出し直す）。減らした量は book に書き戻す（値引きの値下げの段の数え: _update_prices）
        unsold: dict[Any, int] = {}
        for j, k in enumerate(shop):
            order, party = book.sells[k]
            if order.limit is not None and not party.expiring:
                for key in stock_keys(party):
                    unsold[key] = unsold.get(key, 0) + order.quantity - first.sold[j]
        for k in outlet:
            order, party = book.sells[k]
            qty = draw_unsold(unsold, party, order.quantity)
            book.sells[k] = (replace(order, quantity=qty), party)
        cuts = [k for k in outlet if book.sells[k][0].quantity > 0]
        contract = [k for k in cuts if book.sells[k][1].kind == STORE]
        own = [k for k in cuts if book.sells[k][1].kind != STORE]
        filled = list(first.bought)
        sold = [0] * len(book.sells)
        for j, k in enumerate(shop):
            sold[k] = first.sold[j]
        volume = paid = 0
        for offers, at_home in ((own, False), (contract, True)):  # 後の回は島の中の買い手だけ
            if not offers:
                continue
            left = self._outlet_left(book, filled, top)
            rest = [k for k in range(len(book.buys)) if left[k] > 0]
            if at_home:
                rest = [k for k in rest if not buys_for_abroad(ctx.config, book.buys[k][1])]
            second = Book(
                [(replace(book.buys[k][0], quantity=left[k]), book.buys[k][1]) for k in rest],
                [book.sells[k] for k in offers],
            )
            late = auction.clear(
                [o for o, _ in second.buys],
                [o for o, _ in second.sells],
                reference,
                bounds=(1, top),
                allocate_buys=allocate,
                lot=lots.lot_of(ctx.config, ctx.defs.goods, good),
            )
            if late.volume <= 0:
                continue
            transport, routes = island.scratch[CLEARING]
            bought: dict[str, int] = island.scratch.setdefault("household_bought", {})
            spoiled = self._settle(island, ctx, good, second, late, transport, bought, routes)
            here = stale[good]
            for j, qty in spoiled.items():
                here[rest[j]] = here.get(rest[j], 0) + qty
            for j, k in enumerate(rest):
                filled[k] += late.bought[j]
            for j, k in enumerate(offers):
                sold[k] = late.sold[j]
            volume += late.volume
            paid += money_of(late.price, late.volume)
        if volume > 0:
            # 測りのために、値引きで売れた量と代金を残す（画面にはまだ出さない）
            island.stats[f"clearance.sold.{good}"] = from_milli(volume)
            island.stats[f"clearance.paid.{good}"] = paid
        result = auction.Result(
            price=first.price,
            volume=first.volume + volume,
            demand=first.demand,
            supply=first.supply,  # 値引きの売りは1回目に出した在庫の出し直し
            low=first.low,
            high=first.high,
            bought=filled,
            sold=sold,
        )

        def short(got: list[int]) -> bool:  # 1回目の値段以上の指値で買えなかった買い手がいるか
            return any(
                got[k] < o.quantity and auction.buy_limit(o, first.high) >= first.price
                for k, (o, _) in enumerate(book.buys)
                if not (book.buys[k][1].fuel_reserve or book.buys[k][1].stockpile)
            )

        kept = first.price
        if first.supply <= 0:
            kept = reference
        elif first.price > reference and short(first.bought) and not short(filled):
            # 1回目の品薄を値引きの分がみな満たした。品薄のないまま1回目の値段が上がったとき
            # （売り手の指値が上がった・約定せず気配が上がった）は、値引きのないときと同じく上げる
            kept = reference
        island.scratch.setdefault(CLEARANCE, {})[good] = kept
        return result

    @staticmethod
    def _outlet_left(book: Book, got: list[int], top: int) -> list[int]:
        """2回目（アウトレット）に出し直す買い注文ごとの量: 前の回までに got だけ買えた後の残り。

        取り置きを分け合う段の注文（家計の値段の曲線の段。Party.pool）は、取り置きが「どれか1つの
        値段で約定したとき」の上限（curve_cost）なので、1回目に高い段を1回目の値段で払った後、
        2回目に低い段を2回目の値段で払うと足りなくなることがある。そのときは、残った取り置きで
        2回目にどの値段で約定しても払えるまで、その組の段を同じ割合で減らす（家計は1回目に使った
        分だけ、アウトレットで買える量が減る。_household_curve の、お金が足りないときと同じ）。"""
        left = [o.quantity - got[k] for k, (o, _) in enumerate(book.buys)]
        leaders = {id(p.pool) for _, p in book.buys if p.pool is not None}
        groups: dict[int, tuple[Party, list[int]]] = {}
        for k, (_, party) in enumerate(book.buys):
            head = party.pool or party
            if left[k] > 0 and id(head) in leaders:
                groups.setdefault(id(head), (head, []))[1].append(k)
        for head, members in groups.values():
            members.sort(key=lambda k: -auction.buy_limit(book.buys[k][0], top))

            def cost(members: list[int] = members, head: Party = head) -> int:
                orders = [(left[k], auction.buy_limit(book.buys[k][0], top)) for k in members]
                return curve_cost(orders, head.freight, head.tax)

            need, money = cost(), max(0, head.reserved)
            while need > money:
                for k in members:
                    left[k] = left[k] * money // need if need > 0 else 0
                need = cost()
                if need > money and money > 0:  # 切り捨ての端数で届かないときは 1 ずつ減らす
                    money -= 1
        return left

    @staticmethod
    def _layer_hungry(island: IslandState, config: GameConfig, layer: str) -> bool:
        """家計の層が飢えているか（回3。前のターンに食べきれなかったか、回復にまだかかる蓄えが
        ある）。"""
        state = island.economy.households[layer]
        threshold = config.get("household")["hungry"]["threshold"]
        if state.get(FED, fac.FULL) < to_milli(threshold):
            return True
        return still_hungry(state.get(HUNGER, 0), config.get("population.hunger"))

    # --- 小売り（回7。economy/retail.py） ------------------------------------------------------

    @staticmethod
    def _retail_keep(
        island: IslandState, ctx: StageContext, layer: str, planned: int, tax: int
    ) -> int:
        """家計の層の使う額 planned のうち、品物に付く小売りの代金に取り分ける額（retail_keep）。
        使う額の見込みを、小売りの段（_retail）のために残す。"""
        if retail.good_of(ctx.config) in ctx.defs.goods:
            island.scratch.setdefault(retail.PLANNED, {})[layer] = planned
        return retail_keep(island, ctx, layer, planned, tax)

    def _retail(
        self,
        island: IslandState,
        ctx: StageContext,
        books_by_good: dict[str, Book],
        official: dict[str, int],
        persons: dict[str, int],
        results: dict[str, auction.Result],
        stale: dict[str, dict[int, int]],
    ) -> None:
        """品物の市場の後に、家計の買った量を初めの値段で評価し、見合う小売りを店から買う。
        店に届くお客の割合（retail.reach）で、店ごとに売れる量に上限を付ける。店で買いきれなかった
        分は、商業・サービス業（小さな店と屋台）から小売りの値段の 1 + retail.direct_premium 倍で
        買う（直売・屋台）。"""
        defs, config = ctx.defs, ctx.config
        good = retail.good_of(config)
        if good not in defs.goods:
            return
        tax = planning.rate_of(island, config, good)
        width = to_basis(config.get("market.band"))
        price = island.economy.prices.get(good, 1)
        _, high = auction.band(price, width)
        # 店には、直売・屋台より高くは払わない
        high = min(high, self._direct_unit(island, config))
        priority = config.get("market.household_priority")
        spent = island.scratch.pop(retail.SPENT, {})
        reserves = island.scratch.pop(retail.RESERVE, {})
        wanted: dict[str, int] = {}
        for layer in sorted(island.economy.households):
            funds.release(island, Payer(household(layer)), reserves.get(layer, 0))
            qty = retail.units_for(island, config, spent.get(layer, 0))
            if qty > 0:
                wanted[layer] = qty
        total = sum(wanted.values())
        island.economy.finance[retail.DEMAND] = total
        island.scratch[retail.NEED] = wanted
        book = books_by_good.get(good)
        if book is not None and book.sells:
            capped = []
            for order, party in book.sells:
                f = party.facility
                if f is not None and not services.is_services(config, f):
                    cap = int(total * retail.reach(island, defs, config, f))
                    order = Order(min(order.quantity, cap), order.limit, order.priority)
                capped.append((order, party))
            book.sells[:] = [(o, p) for o, p in capped if o.quantity > 0]
            # 店の付け値（MK-42）: 家計は店の付け値の最高より高くは店に払わない（足りない分は
            # 屋台へ）
            asks = [o.limit for o, _ in book.sells if o.limit is not None]
            if asks and good not in official:
                high = min(high, max(asks))
            # 混合経済の値段の下限（PL-32）は付け値より先に効く: 家計も下限までは店に払う
            if politics.trait(island, defs, "price_controls", False):
                high = max(high, island.policy.price_floor.get(good, 0))
        if (book is None or not book.sells) and total > 0:
            # 売りに出ていなければ、買いたい量を記録する（店が開く合図。_record）
            _leave_out(island, WANTED, good, total, GROUP_HOUSEHOLD)
        if book is not None and book.sells:
            for layer, qty in sorted(wanted.items()):
                self._household_buy(island, books_by_good, good, qty, high, 0, tax, layer, priority)
            if book.buys:
                self._clear(island, ctx, good, books_by_good, official, persons, results, stale)
            for _, party in book.buys:  # 買えなかった分の取り置きは、直売・屋台に回す
                funds.release(island, party.payer, party.reserved)
                party.reserved = 0
        got = island.scratch.get("household_goods", {})
        island.stats["retail.need"] = total / QUANTITY_SCALE
        sold = results[good].volume if good in results else 0
        island.stats["retail.sold"] = sold / QUANTITY_SCALE
        self._direct(island, ctx, wanted, got)
        # 小売りに払った額の、使う額に対する割合を、次のターンの取り分けに使う（半分ずつ近づける）
        paid = island.scratch.pop(retail.PAID, {})
        for layer, planned in island.scratch.pop(retail.PLANNED, {}).items():
            state = island.economy.households.get(layer)
            if state is None or planned <= 0:
                continue
            target = min(BASIS // 2, paid.get(layer, 0) * BASIS // planned)
            before = state.get(retail.SHARE, target)
            state[retail.SHARE] = before + (target - before) // 2

    @staticmethod
    def _direct_unit(island: IslandState, config: GameConfig) -> int:
        """直売・屋台の小売り1単位の値段: 小さな店と屋台の1人の1ターンの働き（サービスと同じ）の
        値段の 1 + retail.direct_premium 倍。"""
        price = island.economy.prices.get(services.good_of(config), 1)
        premium = to_basis(retail.settings(config)["direct_premium"])
        return max(1, price + part(price, premium))

    @staticmethod
    def _direct(
        island: IslandState,
        ctx: StageContext,
        wanted: dict[str, int],
        got: dict[str, dict[str, int]],
    ) -> None:
        """店で買いきれなかった小売りを、商業・サービス業から割高に買う（直売・屋台）。商業・サービス業に
        働く人がいなければ売らない（建国の1ターン目は、まだ誰も雇っていないのに売れて、売上がまるごと
        もうけになり法人税と配当を払った。W-196）。"""
        config = ctx.config
        good = retail.good_of(config)
        shop = services.facility_of(island, config)
        if shop is None or not shop.built or "foreclosed" in shop.economy or shop.workers <= 0:
            return
        unit = Market._direct_unit(island, config)
        tax = planning.rate_of(island, config, good)
        seller = entity_of(config, shop)
        qty_total = paid_total = 0
        for layer, qty in sorted(wanted.items()):
            short = qty - got.get(layer, {}).get(good, 0)
            if short <= 0:
                continue
            payer = Payer(household(layer))
            have = funds.available(island, payer)
            amount = money_of(unit, short)
            if gross_cost(unit, short, 0, tax) > have:
                short = qty_for(have * BASIS // (BASIS + tax), unit)
                amount = money_of(unit, short)
            if short <= 0 or amount <= 0:
                continue
            gap = part(amount, tax)
            levy, subsidy = planning.split_gap(gap)  # 計画経済の島は取引税か価格の補助（PL-60）
            paid = island.scratch.setdefault(retail.PAID, {})
            paid[layer] = paid.get(layer, 0) + amount + gap
            spent = island.scratch.setdefault(HOUSEHOLD_SPENT, {})  # 記録だけ（W-346）
            spent[good] = spent.get(good, 0) + amount + gap
            funds.pay(island, payer, seller, amount - subsidy, "sale")
            funds.pay(island, payer, ledger.GOV, levy, "tax_consumption")
            planning.note_gap(island, levy, subsidy, seller, shop.id)
            books.add(island, shop.id, books.SALES, amount)
            books.add_sector(island, books.HOUSEHOLDS, "goods", amount)
            books.add_sector(island, books.HOUSEHOLDS, "tax", gap)
            qty_total += short
            paid_total += amount
        island.scratch[retail.DIRECT] = (qty_total, paid_total)
        stats = island.stats
        stats["retail.direct"] = qty_total / QUANTITY_SCALE
        stats["retail.direct_sales"] = paid_total
        # 直売・屋台が売った小売りも作った量（実質の生産と、関門の「作った島」に数える）
        if qty_total > 0:
            key = f"production.{good}"
            stats[key] = stats.get(key, 0) + qty_total / QUANTITY_SCALE

    # --- 公定価格と値段の規制（フェーズ3-4） ------------------------------------------------

    @staticmethod
    def _plan_tier(
        island: IslandState,
        ctx: StageContext,
        order: Order,
        party: Party,
        traders_: set[str],
    ) -> tuple[int, str | None]:
        """計画経済の公定価格の財で、買い注文の割当の順位と、家計の注文なら層の名前。"""
        tier, layer = planning.STATE, None
        f = party.facility
        if party.fuel_reserve:
            tier = min(FUEL_RESERVE_PRIORITY, ctx.config.get("warehouse.standing_priority"))
        elif party.kind == HOUSEHOLD and party.layer != "housing":
            tier, layer = planning.HOUSEHOLDS, party.layer
        elif party.kind == STORE and order.priority == CONTRACT_PRIORITY:
            # 二国間契約で売る分: 外国との約束なので、食料も国営施設と同じ順位
            # （PL-62、本人の表の 1-2）
            tier = planning.STATE
        elif party.kind == STORE and order.priority == ctx.config.get(
            "warehouse.standing_priority"
        ):
            tier = order.priority  # 決まった買いは配給・国営施設・輸出の後
        elif f is not None and f.id in traders_:
            # 商社の輸出: 輸出の計画の分（PL-62）は食料も国営施設と同じ順位、売れ残りの
            # 分は一番後
            tier = planning.STATE if party.export_plan else planning.EXPORTS
        elif party.kind == MERCHANT:
            tier = planning.EXPORTS  # 海外の商人の買い（W-186 回4）
        elif party.kind == UPKEEP:
            # 企業向けサービスは、注文に付けた順（producer_services.rank）のまま
            tier = order.priority
        elif f is not None and planning.is_priority(island, ctx.defs, f):
            tier = planning.PRIORITY
        return tier, layer

    @staticmethod
    def _limits(
        island: IslandState,
        ctx: StageContext,
        good: str,
        book: Book,
        official: dict[str, int],
        persons: dict[str, int],
    ) -> tuple[tuple[int, int], auction.Allocate | None]:
        """板寄せの値幅と、買いの割当ルール。計画経済の財は公定価格で値幅 0 にし、割当の順位と
        配給で分ける。

        ほかの財に値幅はない（2026-10-20 セビーリャさんの決定「幅をなくす」）。値段は出された注文の
        指値だけで決まるので、範囲は 1 から、出た指値と前の値段のいちばん高いところまでにする（指値
        なしの売りは値段を問わない）。混合経済で上限（price_cap）か下限（price_floor）を決めた財は、
        範囲をそこで止める。"""
        price = official.get(good)
        if price:
            tiers: list[int] = []
            layers: list[str | None] = []
            traders_ = {f.id for f in trade.traders_of(island, ctx.config)}
            for order, party in book.buys:
                tier, layer = Market._plan_tier(island, ctx, order, party, traders_)
                tiers.append(tier)
                layers.append(layer)
            return (price, price), planning.allocator(tiers, layers, persons)
        policy = island.policy
        cap, floor = policy.price_cap.get(good), policy.price_floor.get(good)
        controlled = politics.trait(island, ctx.defs, "price_controls", False)
        limits = [o.limit for o, _ in book.buys if o.limit]
        limits += [o.limit for o, _ in book.sells if o.limit]
        limits += [p.reach for _, p in book.buys if p.reach]  # 軍の買いを上げてよい上限（MI-73）
        low, high = 1, max([island.economy.prices.get(good, 1), *limits])
        if not ((cap or floor) and controlled):
            return (low, high), None
        if cap:
            high = max(1, min(high, cap))
            low = min(low, high)
        if floor:
            low = max(low, floor)
            high = max(high, low)
        return (low, high), None

    @staticmethod
    def _plan_record(
        island: IslandState,
        ctx: StageContext,
        books_by_good: dict[str, Book],
        official: dict[str, int],
        bought: dict[str, int],
    ) -> None:
        """公定価格を基準の値段に戻し、需要（買えなかった分も含む）・生産目標・行列・強制貯蓄を残す。"""
        planning.apply_prices(island)
        power = ctx.config.get("power.good")
        records = {m.good: m for m in island.markets}
        demand = {
            g: m.demand for g, m in records.items() if g in official and g != power and m.demand
        }
        # 輸出の計画の分の商社の買い（PL-62）は、約定しなかった分も含めて注文の量で除く（除かないと
        # 輸出の買いが次のターンの需要に入り、生産目標が毎ターン膨らむ）
        for good, qty in island.scratch.get(planning.EXPORT_ORDERED, {}).items():
            if good in demand:
                demand[good] = max(0, demand[good] - qty)
        # 国の工事の資材は、公共事業費で買えなかった分も建設計画の需要に数える
        for good, qty in island.scratch.get(UNFUNDED, {}).items():
            if good in official and good != power:
                demand[good] = demand.get(good, 0) + qty
        unplaced = island.scratch.get(UNPLACED, {})
        desire = island.scratch.get(planning.DESIRE, {})
        household_: dict[str, tuple[int, int]] = {}
        for good in sorted(set(books_by_good) | set(desire)):
            if good not in official or good == power:
                continue
            book = books_by_good.get(good)
            ordered = 0
            if (
                book is not None
            ):  # 公定価格より安い指値の段（いつもの値段より安ければ多く買う分）は数えない
                ordered = sum(
                    o.quantity
                    for o, p in book.buys
                    if p.kind == HOUSEHOLD
                    and p.layer != "housing"
                    and auction.buy_limit(o, official[good]) >= official[good]
                )
            want = max(ordered + unplaced.get(good, 0), desire.get(good, 0))
            if want > 0:
                household_[good] = (want, bought.get(good, 0))
                # 家計が買いたかったのに売りに出ていなかった分も、需要に数える
                demand[good] = max(demand.get(good, 0), want)
        planning.record(island, ctx.config, demand, household_)
        # 取引税と価格の補助を差し引き、補助を売り手に払う（電力と直売・屋台の分も。PL-60）
        planning.pay_price_subsidies(island, ctx.config, ctx.turn)

    # --- 注文 ---------------------------------------------------------------------

    @staticmethod
    def _add(books_by_good: dict[str, Book], good: str, side: str, order: Order, party: Party):
        book = books_by_good.setdefault(good, Book())
        (book.buys if side == "buy" else book.sells).append((order, party))

    @staticmethod
    def _sites(island: IslandState, ctx: StageContext) -> list[Facility]:
        """工事中の施設。資材とお金は優先度の高い工事から回す。同じ優先度の中は、計画経済の重点産業の
        工事を先に（国の倉庫の資材・注文の量・公共事業費のどれも、この順に回すので、足りないときに
        後ろの工事は注文も出せない）、あとは番号の順。"""
        sites = [f for f in island.facilities if not f.built]
        planned = planning.is_planned(island, ctx.defs)
        sites.sort(
            key=lambda f: (
                -fac.priority_of(ctx.defs, ctx.config, f),
                not (planned and planning.is_priority(island, ctx.defs, f)),
                f.id,
            )
        )
        return sites

    @staticmethod
    def _repairs(
        island: IslandState, ctx: StageContext, *, state_only: bool = False
    ) -> list[tuple[Facility, int | None, dict[str, int]]]:
        """傷んだ設備を直す施設（回6）と、民営なら全力の変動費の利益と比べに使った値段。国営は採算を
        比べず、民営は直す採算が合うときだけ（economy/equipment.py の worthwhile）。差し押さえ中・
        閉鎖中は直さない。番号の順。"""
        from hakoniwa_core.modules.firms import average_prices  # firms は market を読むので、ここで

        defs, config = ctx.defs, ctx.config
        prices: dict[str, int] = {}
        rates = {} if state_only else freight_rates.facility_rates(island, defs, config)
        found: list[tuple[Facility, int | None, dict[str, int]]] = []
        for f in sorted(island.facilities, key=lambda f: f.id):
            if state_only and f.owner == OWNER_PRIVATE:
                continue
            # 管財人のもとの施設は設備を直さない（FM-59。直すのは買い手）
            if not equipment.has_equipment(defs, config, f) or is_stopped(f) or is_seized(f):
                continue
            if not equipment.needs_repair(defs, config, f):
                continue
            profit = None
            if f.owner == OWNER_PRIVATE:
                if not prices:  # 直近の値段の平均で比べる（一時の安値で直すのをやめない）
                    prices = average_prices(island, config.get("firms.price_turns"))
                wage = f.economy.get("wage", 0)
                seen = ship_orders.prices_for(defs, config, f, prices)  # FX-117
                after = equipment.as_repaired(config, f)  # 直した後の姿で見る（FM-108）
                profit = variable_profit(defs, config, after, seen, wage, rates.get(f.id, 0))
                if not equipment.worthwhile(defs, config, f, profit, prices):
                    continue
            found.append((f, profit, prices))
        return found

    @staticmethod
    def _repair_limit(
        island: IslandState,
        ctx: StageContext,
        f: Facility,
        goods: list[str],
        profit: int | None,
        prices: dict[str, int],
        width: int,
        books_by_good: dict[str, Book],
    ) -> dict[str, int]:
        """直す資材の指値（回6）。ふだんは工事の資材と同じ（material_limit。高ければ待つ）。島の
        売り手がいなく海外の商人しか売っていない資材は、待っても安くならない（去る前に値上げし、
        去れば買えなくなる）ので、値幅の上端まで払う（「いつもの値段」の指値のまま1年以上直せず、
        売り手も買い手もいるのに取引が止まった）。施設が自分で作っている資材（木材所の木材）も、
        値上がりは自分の売り上げの伸びでもあるので待たずに値幅の上端まで払う（島でただ 1 つの
        木材所が、傷んだ設備を木材の値上がりで直せず、作る量が減ったまま木材が 5 倍に上がり続けた。
        2026-12-03 住宅の手入れ PO-67 と財政再建が両方入の時の関門の種 2）。民営は、その値段でも直す
        採算が合うときだけ。"""
        config = ctx.config
        limits = {g: material_limit(island, config, g, width) for g in goods}
        made = fac.outputs_of(ctx.defs, f)
        dear_ok = [
            g
            for g in goods
            if made.get(g, 0) > 0
            or (
                g in books_by_good
                and books_by_good[g].sells
                and all(party.kind == MERCHANT for _, party in books_by_good[g].sells)
            )
        ]
        if not dear_ok:
            return limits
        high = {g: auction.band(island.economy.prices.get(g, 1), width)[1] for g in dear_ok}
        if profit is not None:
            dear = dict(prices) | high
            if not equipment.worthwhile(ctx.defs, config, f, profit, dear):
                return limits
        return limits | high

    def _repair_orders(
        self,
        island: IslandState,
        ctx: StageContext,
        books_by_good: dict[str, Book],
        rates: dict[int, int],
        offered: dict[str, int],
        claimed: dict[tuple[Payer, str], int],
    ) -> None:
        """傷んだ設備を直す資材の注文（回6。指値は _repair_limit）。国営の施設は公共事業費
        から（インフラの維持の後、新しい工事の前に取り置く）、民営は施設の預金から。"""
        defs, config = ctx.defs, ctx.config
        width = to_basis(config.get("market.band"))
        for f, profit, prices in self._repairs(island, ctx):
            state = f.owner != OWNER_PRIVATE
            group = facility_group(config, f)
            payer = Payer(ledger.GOV, CONSTRUCTION) if state else payer_of(defs, config, f)
            rate = rates.get(f.id, 0)
            full = equipment.wants(defs, config, f)
            for good, want in full.items():
                if offered.get(good, 0) <= 0:
                    _leave_out(island, WANTED, good, want, group)
            # 一番足りない資材で届く割合までにする（ほかの資材だけ買っても直らない）
            room = {g: max(0, offered.get(g, 0) - claimed.get((payer, g), 0)) for g in full}
            plan = {}
            limits = self._repair_limit(
                island, ctx, f, sorted(full), profit, prices, width, books_by_good
            )
            for good, want in equipment.wants(defs, config, f, room).items():
                want = self._room(island, offered, claimed, payer, good, want, group)
                if want > 0:
                    plan[good] = (want, limits[good])
            if not state:
                # 民営は、次のターンの支払いの見込みを残したお金で直す（直して返済が遅れない）。
                # 企業の施設は、足りない分を企業の預金から回す（回7）
                cost = self._plan_cost(plan, rate, 0)
                need = cost + next_payments(island, defs, config, f)
                companies.draw(island, f, need - funds.available(island, payer))
                spare = funds.available(island, payer) - next_payments(island, defs, config, f)
                plan = self._afford_within(plan, max(0, spare), rate)
            if state:
                priority = config.get("equipment.state_priority")
            else:
                priority = fac.priority_of(defs, config, f)
            for good, (qty, limit) in sorted(self._afford(island, payer, plan, rate, 0).items()):
                freight = freight_on(rate, good)
                party = Party(REPAIR, facility_entity(f.id), payer, freight, 0, f)
                party.estimate = limit == material_limit(island, config, good, width)
                party.reserved = gross_cost(limit, qty, freight, 0)
                funds.commit(island, payer, party.reserved)
                self._add(books_by_good, good, "buy", Order(qty, limit, priority), party)
                claimed[(payer, good)] = claimed.get((payer, good), 0) + qty

    @staticmethod
    def _upkeep_requests(
        island: IslandState, ctx: StageContext, price: int
    ) -> list[tuple[int, Facility, int, int]]:
        """設備の保守（設計書 17 PS-07〜PS-09）を頼みたい（順, 施設, 手間, 払える値段）を、順の
        大きいものから。料金 price で引き合う段だけ。直して使い続ける採算の合わない民営の施設は、
        稼ぎで賄える割合まで設備の値打ちを割り引く（国営は採算を比べない。直しと同じ _repairs）。
        暴動・災害・占領で止まっている施設には出向けないので頼まない。国が休止にした施設（FM-102）
        は、設備の傷みも直しも続くので、動いている施設と同じに頼む。施設ごとの全部の手間を
        scratch に残す。"""
        # firms は market を読むので、ここで読み込む
        from hakoniwa_core.modules.firms import average_prices

        defs, config = ctx.defs, ctx.config
        prices = average_prices(island, config.get("firms.price_turns"))
        base = initial_prices(defs, config)
        rates = freight_rates.facility_rates(island, defs, config)
        planned = planning.is_planned(island, defs)
        table = island.scratch.setdefault(producer_services.BOUGHT, {})
        found = []
        for f in sorted(island.facilities, key=lambda f: f.id):
            if (
                not producer_services.has_upkeep(defs, config, f)
                or is_stopped(f)
                or is_seized(f)
                or fac.is_struck(f, ctx.turn)
            ):
                continue
            producer_services.note_level(config, f)
            earned = 1.0
            if f.owner == OWNER_PRIVATE:
                wage = f.economy.get("wage", 0)
                seen = ship_orders.prices_for(defs, config, f, prices)  # FX-117
                after = equipment.as_repaired(config, f)  # 直した後の姿で見る（FM-108）
                profit = variable_profit(defs, config, after, seen, wage, rates.get(f.id, 0))
                earned = equipment.earned_share(defs, config, f, profit, prices)
            steps = producer_services.upkeep_steps(defs, config, f, base, prices, earned)
            table[f.id] = {
                "need": sum(qty for qty, _ in steps),
                "asked": sum(qty for qty, limit in steps if limit >= price),
                "unpaid": 0,
                "hours": 0,
                "paid": 0,
            }
            favored = planned and planning.is_priority(island, defs, f)
            priority = fac.priority_of(defs, config, f)
            for step, (qty, limit) in enumerate(steps):
                if qty > 0 and limit >= price:
                    order = producer_services.rank(config, step, priority, favored)
                    found.append((order, f, qty, limit))
        found.sort(key=lambda r: (-r[0], r[1].id))
        return found

    @staticmethod
    def _upkeep_affordable(
        island: IslandState, ctx: StageContext, requests: list[tuple[int, Facility, int, int]]
    ) -> list[int]:
        """設備の保守の頼み（_upkeep_requests の形）ごとの、お金の届く手間（並びは同じ）。お金は
        動かさない。国の施設の分は公共事業費を、順の大きい組から、同じ順の中は割合で分ける。民営は
        順に、施設の預金、足りなければ企業の預金から（毎月の経費なので、原料と同じく次の支払いの
        分は残さない。次の支払いの見込みに料金も入れてある）。"""
        costs = [gross_cost(limit, qty, 0, 0) for _, _, qty, limit in requests]
        state = [
            (k, costs[k], order)
            for k, (order, f, _, _) in enumerate(requests)
            if f.owner != OWNER_PRIVATE
        ]
        money = by_priority(funds.available(island, infrastructure.PAYER), state)
        left: dict[str, int] = {}  # 施設と企業の預金のうち、まだ使っていない分
        for k, (_, f, _, _) in enumerate(requests):
            if f.owner != OWNER_PRIVATE:
                continue
            payer = payer_of(ctx.defs, ctx.config, f)
            purses = [payer.entity]
            left.setdefault(payer.entity, funds.available(island, payer))
            number = companies.private_firm_of(island, f)
            if number is not None:
                purses.append(companies.entity(number))
                left.setdefault(purses[-1], companies.spare(island, number))
            money[k] = 0
            for name in purses:
                part_of_cost = min(left[name], costs[k] - money[k])
                left[name] -= part_of_cost
                money[k] += part_of_cost
        return [
            qty if money[k] >= costs[k] else min(qty, qty_for(money[k], limit))
            for k, (_, _, qty, limit) in enumerate(requests)
        ]

    def _upkeep_orders(
        self,
        island: IslandState,
        ctx: StageContext,
        books_by_good: dict[str, Book],
        offered: dict[str, int],
        claimed: dict[tuple[Payer, str], int],
    ) -> None:
        """設備の保守（設計書 17）の注文。出ている定価より高くは払わない。お金も人月も、足りなければ
        順（producer_services.rank）の大きい注文から回す。国の施設の分は公共事業費から（インフラの
        維持の後、設備の直しの前）、民営は施設と企業の預金から払う。

        先にお金の届く手間まで絞り、それから売りに出ている人月を分ける。買いたかった量（品切れ、
        参入と事業所の人の増やし方の合図）に数えるのは、お金の届く分だけ: 払い手のいない仕事を見て、
        売れ残っているのに事業所が増えないように。"""
        defs, config = ctx.defs, ctx.config
        good = producer_services.good_of(config)
        if good is None:
            return
        official = (
            planning.official(island).get(good) if planning.is_planned(island, defs) else None
        )
        low = high = official or island.economy.prices.get(good, 1)
        if offered.get(good, 0) > 0 and not official:  # 出ている定価の、一番安い物と一番高い物
            asks = [order.limit or 0 for order, _ in books_by_good[good].sells]
            low, high = min(asks), max(asks)
        requests = [
            (order, f, qty, min(limit, high))
            for order, f, qty, limit in self._upkeep_requests(island, ctx, max(1, low))
        ]
        able = self._upkeep_affordable(island, ctx, requests)
        if offered.get(good, 0) <= 0:
            for (_, f, _, _), qty in zip(requests, able, strict=True):
                if qty > 0:
                    _leave_out(island, WANTED, good, qty, facility_group(config, f))
            return
        shares = self._room_by_priority(  # 国の施設の分は、同じ払い手なのでまとめて分ける
            island,
            offered,
            claimed,
            infrastructure.PAYER,
            good,
            [(k, able[k], r[0]) for k, r in enumerate(requests) if r[1].owner != OWNER_PRIVATE],
            GROUP_STATE,
        )
        for k, (order, f, want, limit) in enumerate(requests):
            producer_services.note_unpaid(island, f, want - able[k])
            if k in shares:
                payer, qty = infrastructure.PAYER, shares[k]
            else:
                payer = payer_of(defs, config, f)
                group = facility_group(config, f)
                qty = self._room(island, offered, claimed, payer, good, able[k], group)
            if qty <= 0:
                continue
            party = Party(UPKEEP, facility_entity(f.id), payer, 0, 0, f)
            party.reserved = gross_cost(limit, qty, 0, 0)
            companies.draw(island, f, party.reserved - funds.available(island, payer))
            funds.commit(island, payer, party.reserved)
            self._add(books_by_good, good, "buy", Order(qty, limit, order), party)
            claimed[(payer, good)] = claimed.get((payer, good), 0) + qty

    @staticmethod
    def _plan_cost(plan: dict[str, tuple[int, int]], freight: int, tax: int) -> int:
        """plan（財 →（量, 指値））の注文が指値で約定したときに払う額の合計（運賃と税を含む）。"""
        return sum(
            gross_cost(limit, qty, freight_on(freight, good), tax)
            for good, (qty, limit) in plan.items()
        )

    @classmethod
    def _afford_within(
        cls, plan: dict[str, tuple[int, int]], money: int, freight: int
    ) -> dict[str, tuple[int, int]]:
        """plan の注文を、どの財も同じ割合で減らして money に収める。"""
        cost = cls._plan_cost(plan, freight, 0)
        if cost <= money:
            return plan
        out = {}
        for good, (qty, limit) in plan.items():
            scaled = qty * money // cost if cost > 0 else 0
            if scaled > 0:
                out[good] = (scaled, limit)
        return out

    @staticmethod
    def _refresh_waiting(island: IslandState, ctx: StageContext) -> None:
        """倉庫や市場から資材が届いた工事は、次の1段分がそろえば「資材待ち」を消す（工事の段は市場の
        段より前なので、消さないと届いた後も1ターン資材待ちと出る）。"""
        for f in island.facilities:
            waiting = f.ext.get("waiting")
            if f.built or not waiting:
                continue
            need = fac.step_materials(ctx.defs, f)
            left = [g for g in waiting if stock.total(f.stock, g) < need.get(g, 0)]
            if left:
                f.ext["waiting"] = left
            else:
                f.ext.pop("waiting", None)

    def _supply_sites_from_warehouse(self, island: IslandState, ctx: StageContext) -> None:
        """国の工事は、国の倉庫にある資材を先に使う（次の1ターン分まで）。民営の工事は市場で買う
        （国の倉庫の物は、政府が売りに出したときだけ買える）。インフラの維持は施設の工事より先に、
        新しいインフラの工事は後に使う。"""
        infrastructure.supply_from_warehouse(island, ctx, upkeep=True)
        prices = island.economy.prices
        for f, _, _ in self._repairs(island, ctx):  # 国営の施設の設備を直す資材（回6）
            if f.owner == OWNER_PRIVATE:
                continue
            for good, want in equipment.wants(ctx.defs, ctx.config, f).items():
                batches = stock.take_batches(
                    island.warehouse, good, standing.available(island, good, want)
                )
                taken = sum(q for _, q in batches)
                cost = money_of(prices.get(good, 0), taken)
                equipment.install(ctx.defs, f, good, taken, cost)
                if taken:  # 倉庫の物は買ったときに支出（GDP）に数えてある
                    stats = island.stats
                    stats["equipment.repair"] = stats.get("equipment.repair", 0) + cost
        for f in self._sites(island, ctx):
            if f.owner == OWNER_PRIVATE:
                continue
            for good, qty in sorted(fac.step_materials(ctx.defs, f).items()):
                want = qty - stock.total(f.stock, good)
                if want <= 0:
                    continue
                batches = stock.take_batches(
                    island.warehouse, good, standing.available(island, good, want)
                )
                stock.put_batches(f.stock, good, batches)
                taken = sum(q for _, q in batches)
                if taken:
                    value = money_of(island.economy.prices.get(good, 0), taken)
                    f.economy["capital"] = f.economy.get("capital", 0) + value
        infrastructure.supply_from_warehouse(island, ctx, upkeep=False)
        if ctx.config.get("housing.public_from_warehouse"):
            self._supply_public_housing_from_warehouse(island)

    @staticmethod
    def _supply_public_housing_from_warehouse(island: IslandState) -> None:
        """国の住宅の資材（PO-70）: 次に要る分（want と repair）のうち国の住宅の在庫に足りない分を、
        国の倉庫から先に移す（国の工事と同じ。備蓄の目安は残す）。倉庫の物は買ったときに支出に数えて
        あるので、住宅費は払わない。"""
        held = pub.state(island)
        for good in sorted(set(held["want"]) | set(held["repair"])):
            asked = held["want"].get(good, 0) + held["repair"].get(good, 0)
            want = asked - stock.total(held["stock"], good)
            if want <= 0:
                continue
            batches = stock.take_batches(
                island.warehouse, good, standing.available(island, good, want)
            )
            stock.put_batches(held["stock"], good, batches)

    def _supply_facilities_from_warehouse(self, island: IslandState, ctx: StageContext) -> None:
        """国営の施設は、市場で買いきれなかった原料を国の倉庫から使う（次のターンに要る分まで）。
        政府が自分の企業に倉庫の物を渡すので、施設は今の値段で政府に払い、帳簿は倉庫が売ったのと
        同じに数える（運賃はかからない）。民営の施設は市場で買う（国の倉庫の物は、政府が売りに出した
        ときだけ買える）。

        使わない物: 工事とインフラと設備の直しの資材（国の工事の備え。_construction_goods）、軍の
        備蓄、国の穀物の備蓄、今夜捨てられる組、値段のない物。market.works_keep_needed が入なら、
        軍の施設と現場だけの資材（電子機器・燃料）は、国の工事が使う分（_works_keep）だけを残す
        （MK-64）。

        石炭の出ない国でも、建国のときに倉庫にあった石炭で火力発電所が動くように（自動の国は
        autoplan が倉庫の物を売りに出すが、人の国は売りに出さないと発電所が止まった。2026-10-31）。
        """
        from hakoniwa_core import autoplan

        defs, config = ctx.defs, ctx.config
        power = config.get("power.good")
        prices = island.economy.prices
        building = self._construction_goods(defs, config)
        keep: dict[str, int] | None = None
        state = [
            f
            for f in island.facilities
            if f.owner != OWNER_PRIVATE
            and f.built
            and fac.located(f)
            and not fac.is_housing(config, f)
            and fac.recipe_of(defs, f)["inputs"]
        ]
        state.sort(key=lambda f: (-fac.priority_of(defs, config, f), f.id))
        for f in state:
            have = island.warehouse
            if not have:
                return
            wanted = [
                (g, q)
                for g, q in self._input_needs(ctx, f, power)
                if have.get(g) and g not in building and prices.get(g, 0) > 0
            ]
            if not wanted:
                continue
            if keep is None:
                keep = dict(autoplan._military_keep(island, config))
                grain = config.get("food_reserve")["good"]  # 国の穀物の備蓄は飢饉の備え
                keep[grain] = keep.get(grain, 0) + reserve.target(island, defs, config)
                for good in standing.settings(island):
                    if good != grain:
                        keep[good] = keep.get(good, 0) + standing.protected(island, good)
                for good, qty in self._works_keep(island, defs, config).items():
                    keep[good] = keep.get(good, 0) + qty
            payer = payer_of(defs, config, f)
            party = Party(FACILITY, facility_entity(f.id), payer, 0, 0, f)
            party.public = is_public_service(defs, f)
            for good, want in wanted:
                spare = (
                    stock.total(have, good)
                    - stock.expiring(have, good, ctx.turn, defs.goods)
                    - keep.get(good, 0)
                )
                price = prices[good]
                qty = min(want, spare, qty_for(funds.available(island, payer), price))
                if qty <= 0:
                    continue
                life = defs.goods[good].get("shelf_life")
                last = None if life is None else ctx.turn - life  # 今夜捨てられる組は残す
                batches = stock.take_batches(have, good, qty, last)
                taken = sum(q for _, q in batches)
                amount = money_of(price, taken)
                funds.pay(island, payer, ledger.GOV, amount, "sale")
                power_fuel.acquire(defs, f, good, taken, price, ctx.turn)
                self._give_to_buyer(island, good, party, batches, amount, 0, 0, {}, ctx)
                books.add_sector(island, books.WAREHOUSE, "sales", amount)
                worth = planning.at_cost(island, defs, config, {good: price})[good]
                if worth < price:  # GDP では国の決めた値段と原価の安い方で数える（UI-136）
                    store = Party(STORE, ledger.GOV, payer)
                    over = amount - money_of(worth, taken)
                    self._note_over_cost(island, ctx, party, store, over)
                if taken >= want:
                    f.economy.get("short", {}).pop(good, None)
                stats = island.stats
                stats["warehouse.to_state"] = stats.get("warehouse.to_state", 0) + amount
                # 品目ごとの量（記録だけ。市場の画面で持ち主に見せる。W-225）
                key = f"warehouse.to_state.{good}"
                stats[key] = stats.get(key, 0) + from_milli(taken)

    @staticmethod
    def _construction_goods(defs: Defs, config: GameConfig) -> set[str]:
        """施設の工事・インフラの工事（代わりの資材も）・設備の直しに使う財。国の倉庫のこれらは国の
        工事の備えなので、国営の施設の原料には回さない。

        market.works_keep_needed が入なら、軍の施設・軍需の工場・現場（森の伐採と埋め立て）だけが
        使う財（電子機器・燃料）は入れない。ふだんの工事に使わないので丸ごとは残さず、国の工事が
        使う分だけを残す（_works_keep。MK-64）。"""
        by_need = works_keep_needed_on(config)
        goods: set[str] = set()
        for spec in defs.facilities.values():
            if by_need and _special_works(spec):
                continue
            goods |= set(spec.get("construction", {}).get("materials", {}))
        for spec in defs.infrastructure.values():
            goods |= set(spec.get("materials", {})) | set(spec.get("fallback", {}))
        return goods

    @staticmethod
    def _works_keep(island: IslandState, defs: Defs, config: GameConfig) -> dict[str, int]:
        """国の工事がこれから使う分として、国の倉庫に残す量（MK-64）: 工事中の国の施設の残りの資材の
        うち手元にない分と、命令の列で待っている工事の資材。このターンに要る分は、もう倉庫から先に
        取っている（_supply_sites_from_warehouse）。切なら空。"""
        if not works_keep_needed_on(config):
            return {}
        from hakoniwa_core import autoplan

        keep = dict(autoplan._reserved_materials(island, defs))
        for good, qty in construction.queued_materials(island, defs, config).items():
            keep[good] = keep.get(good, 0) + qty
        return keep

    @staticmethod
    def _switch_recipes(island: IslandState, ctx: StageContext) -> None:
        """命令か民営の見直しで決めた作り方の変更（facilities.RECIPE_NEXT）を、注文の前に行う
        （新しい原料をこの市場で買い、前の作り方の物を売る。次のターンは稼働率が半分。フェーズ3-2）。"""
        defs = ctx.defs
        for f in sorted(island.facilities, key=lambda f: f.id):
            recipe = f.ext.pop(fac.RECIPE_NEXT, None)
            if recipe is None or recipe == f.recipe or not f.built:
                continue
            if fac.switch_problem(defs, island, f, recipe) is not None:
                continue
            fac.switch_recipe(defs, f, recipe, ctx.turn + 1)
            productivity.update(island, defs, ctx.config, f)
            # 民営の施設は自分の見直しで替える（命令で替えられるのは国営だけ）。命令していない
            # 切り替えだと分かるように、民営と書く
            kind = "recipe_changed_private" if f.owner == OWNER_PRIVATE else "recipe_changed"
            island.log.append(
                LogEntry(
                    kind,
                    {**fac.where(f), "recipe": f"{f.kind}_{recipe}"},
                )
            )

    def _facility_orders(
        self,
        island: IslandState,
        ctx: StageContext,
        books_by_good: dict[str, Book],
        rates: dict[int, int],
    ) -> None:
        defs, config = ctx.defs, ctx.config
        power = config.get("power.good")
        prices = island.economy.prices
        width = to_basis(config.get("market.band"))
        planned = planning.is_planned(island, defs)
        official = planning.official(island) if planned else {}
        controlled = politics.trait(island, defs, "price_controls", False)
        caps = island.policy.price_cap if controlled else {}
        floors = island.policy.price_floor if controlled else {}
        holds = island.scratch.pop(FACILITY_HOLDS, {})
        match_state = config.get("market").get("state_bid_match", False)
        shelf = retail.good_of(config)
        onsite = producer_services.good_of(config)
        going = (
            None if onsite is None else producer_services.going_rate(island, defs, config, ctx.turn)
        )
        stall = self._direct_unit(island, config)
        # 島が輸入している原料（W-331。market.import_input_stock が入のときだけ多めに持つ）
        imported_inputs = (
            frozenset(traders.imported(island, config))
            if (config.get("market").get("import_input_stock") or {}).get("enabled")
            else frozenset()
        )
        for f in sorted(island.facilities, key=lambda f: f.id):
            # 雇用の段で取り置いた材料の代金を、この施設の買い注文の直前に戻す（LB-45）。項目の
            # 予算を比例で分けたターンは、買い注文と指値の引き上げに使えるのを分けられた額までにする
            cap = None
            if f.id in holds:
                hold_payer, amount, rationed = holds.pop(f.id)
                funds.release(island, hold_payer, amount)
                if rationed:
                    cap = amount
            if not f.built or fac.is_housing(config, f) or not fac.located(f):
                continue
            if f.ext.get("occupied"):  # 占領されたマスの在庫は元の国の市場に出せない（W-112）
                continue
            recipe = fac.recipe_of(defs, f)
            # 作り方のない施設は飛ばす。ただし畑をみな蒔き直している途中の農場は、前の作物の在庫を
            # 売る（回3）。商社の輸出と輸入の荷は商社が自分で売り買いするので、ここでは売らない
            if not recipe["outputs"] and not recipe["inputs"] and fac.FIELDS not in f.economy:
                continue
            rate = rates.get(f.id, 0)
            payer = payer_of(defs, config, f)
            name = facility_entity(f.id)
            owner = Payer(entity_of(config, f), payer.item)
            subsidy = production_subsidy_rate(island, defs, config, f, ctx.turn)
            for good in sorted(recipe["outputs"]):
                if good == power:
                    continue
                # 造船所が前注文のために取り置いた船は売らない（FX-60）
                total = stock.total(f.stock, good) - ship_orders.reserved(config, f, good)
                if total <= 0:
                    continue
                ask = f.economy.get("ask", {}).get(good, prices.get(good, 0))
                floor = subsidized_floor(
                    island, defs, config, f, good, prices, f.economy.get("wage", 0), rate, ctx.turn
                )
                ask = max(ask, floor)
                freight = freight_on(rate, good)
                seller = Party(FACILITY, name, owner, freight, 0, f)
                if good in official:  # 計画経済: 費用に届かなくても公定価格で売る（フェーズ3-4）
                    ask = 0
                if good == shelf and good not in official:
                    # 店の付け値（MK-42）: 持ち越せない小売りも値段なしで出さず、変動費に上乗せして
                    # 売りに出す（国営の店も。上限は運賃込みで屋台の値段 × retail.posted_cap、
                    # 変動費は下回らない）。混合経済の値段の上限と下限はその後に効かせる
                    posted = retail.posted_price(island, config, f, floor, stall, freight)
                    f.economy.setdefault("ask", {})[good] = posted
                    _, high = auction.band(prices.get(good, 1), width, caps.get(good))
                    limit = seller_limit(posted, freight, high)
                    if floors.get(good):
                        limit = max(limit, floors[good])
                    self._add(books_by_good, good, "sell", Order(total, limit), seller)
                    continue
                if good == onsite and going is not None and good not in official:
                    # 企業向けサービスの定価（設計書 17 PS-06）: 島の事業所の平均の費用に諸経費と
                    # 利益を上乗せした値段。混合経済の値段の上限と下限はその後に効かせる。自分の
                    # 変動費が料金より高い事業所も同じ値段で売る（売り値の下限を付けない）: 人件費は
                    # 払い終えていて人月はためておけないので、高く出して売れ残るより収入になる
                    f.economy.setdefault("ask", {})[good] = going
                    _, high = auction.band(prices.get(good, 1), width, caps.get(good))
                    limit = seller_limit(going, rate, high)
                    if floors.get(good):
                        limit = max(limit, floors[good])
                    self._add(books_by_good, good, "sell", Order(total, limit), seller)
                    continue
                expiring = stock.expiring(f.stock, good, ctx.turn, defs.goods)
                if expiring:  # 捨てるよりよいので、値下げの下限（変動費）は付けない（W-285）
                    self._add(books_by_good, good, "sell", Order(expiring), seller)
                if total - expiring > 0:
                    low, high = auction.band(
                        prices.get(good, 1), width, caps.get(good) if good not in official else None
                    )
                    limit = seller_limit(ask, freight, high)
                    held = total - expiring
                    # 見切り売り（持ち越せる期間のある物。W-285）は値段の上限の財も出す（値引きは
                    # 上限の内側）。下限と公定価格の財は出さない
                    perishable = bool(defs.goods[good].get("shelf_life"))
                    eligible = (
                        is_self_supporting(f)
                        and good not in official
                        and (perishable or not caps.get(good))
                        and not island.policy.price_floor.get(good)
                    )
                    sale = clearance_sale(ctx, f, good, held, floor, low, freight, eligible)
                    if sale is not None:
                        qty, cut = sale
                        party = replace(seller, clearance=True)
                        # 持ちすぎの値引き（MK-41）は、変動費の clearance_floor 倍まで下げてよい
                        # （作ってしまった物の費用は埋没した費用）
                        order = Order(qty, min(limit, cut))
                        self._add(books_by_good, good, "sell", order, party)
                    # 在庫はみな、ふだんの指値でふだんの板寄せ（1回目）に出す。値引きの売りは、
                    # 1回目で売れ残った分のうち超えた分だけを2回目に出し直すもの（_outlet）
                    if held > 0:
                        self._add(books_by_good, good, "sell", Order(held, limit), seller)
            # 作り方を替えて使わなくなった物（フェーズ3-2）は、値幅の下端を指値に売る。ただし同じ
            # 施設のほかの作り方で作れる物は、作る費用より安くは売らない（_leftover_floor）
            used = set(recipe["outputs"]) | set(recipe["inputs"])
            used.update(power_fuel.fuel_goods(defs, f, all_recipes=True))
            for good, total in sorted(stock.totals(f.stock).items()):
                total -= ship_orders.reserved(config, f, good)
                if good in used or good == power or total <= 0:
                    continue
                freight = freight_on(rate, good)
                seller = Party(FACILITY, name, owner, freight, 0, f)
                expiring = stock.expiring(f.stock, good, ctx.turn, defs.goods)
                if expiring:
                    self._add(books_by_good, good, "sell", Order(expiring), seller)
                if total - expiring <= 0:
                    continue
                low, high = auction.band(prices.get(good, 1), width)
                floor = self._leftover_floor(defs, config, f, good, prices, rate, subsidy)
                if good in official:  # 計画経済: 公定価格で売る（3 の作った物と同じ）
                    order = Order(total - expiring, 0)
                else:
                    limit = floored_limit(low, floor, freight, high)
                    if caps.get(good):
                        limit = min(limit, caps[good])
                    order = Order(total - expiring, limit)
                self._add(books_by_good, good, "sell", order, seller)
            needs = self._input_needs(ctx, f, power, imported=imported_inputs)
            # 要望B の買い手の側（shortage_bids）: supply で買えなかった原料も、price のときと同じく
            # 買い上がりの対象にする
            outbid_reasons = ("price", "supply") if shortage_bids_on(ctx) else ("price",)
            outbid = {g for g, why in f.economy.pop("short", {}).items() if why in outbid_reasons}
            placed = f.economy.pop(BIDS, {})
            # 前のターンに出した指値だけを見る（壊れて直していた間などの古い指値で上げない）
            last = placed.get("limits", {}) if placed.get("turn") == ctx.turn - 1 else {}
            if recipe["inputs"]:  # 次のターンにどれだけ動くつもりで原料を買ったか（生産の段で使う）
                f.economy["input_plan"] = self._input_plan(ctx, f)
            if not needs:
                continue
            # 前注文のある造船所は、頼まれた値段で採算を見る（FX-117）
            seen = ship_orders.prices_for(defs, config, f, prices)
            bids = {g: self._bid(ctx, f, g, seen, rate, g in official, subsidy) for g, _ in needs}
            plan = {g: (q, net_limit(bids[g][0], freight_on(rate, g), 0)) for g, q in needs}
            charge = next((g for g in plan if fac.is_charge(defs, f.kind, g)), None)
            if charge is not None and self._over_budget(island, payer, plan, rate, cap):
                # お金が足りなければ、混ぜる物（製鉄所の鉄くず。FM-88）を先にあきらめ、鉄鉱石と
                # 石炭を買う
                del plan[charge], bids[charge]
                needs = [(g, q) for g, q in needs if g != charge]
            plan = self._afford(island, payer, plan, rate, 0, cap)
            short = {g: "funds" for g, q in needs if plan.get(g, (0, 0))[0] < q}
            if short:  # 取り置けるお金が足りず、要る分を注文できなかった
                f.economy["short"] = short
            else:
                most = {
                    g: self._step_up(
                        net_limit(b[0], freight_on(rate, g), 0),
                        net_limit(b[1], freight_on(rate, g), 0),
                        last.get(g) if g in outbid else None,
                        width,
                    )
                    for g, b in bids.items()
                }
                plan = self._raise_bids(island, payer, plan, most, rate, cap)
            f.economy[BIDS] = {
                "turn": ctx.turn,
                "limits": {g: lim for g, (_, lim) in sorted(plan.items())},
            }
            priority = fac.priority_of(defs, config, f)
            public = is_public_service(defs, f)
            match_bid = (
                match_state
                and payer.entity == ledger.GOV
                and not public
                and not is_self_supporting(f)
            )
            budget = None
            if match_bid and cap is not None:
                # 板寄せで財を一つずつ扱っても、雇用の段で施設に分けた枠を超えない。
                budget = _StateBidBudget(cap - self._plan_cost(plan, rate, 0))
            for good, (qty, limit) in sorted(plan.items()):
                if limit <= 0:  # どの値段でも採算が合わない原料は注文しない（指値 0 の買いが気配を
                    # 押し下げ、売りのある財の値段が毎ターン値幅ずつ下がり続けた。2026-10-31）
                    f.economy.setdefault("short", {})[good] = "price"
                    continue
                party = Party(FACILITY, name, payer, freight_on(rate, good), 0, f)
                party.public = public
                if match_bid and good not in official:
                    # 上げるのは、今の値段の値幅の上端と、いつもの値段（household.usual_price_turns
                    # の平均）の値幅の上端の低いほうまで（11-30 の場面の比べ: 採算の上限まで上げる
                    # と、薄い市場で国庫直轄が原料の値段を大きくつり上げた。今の値段の上端だけでも、
                    # 毎ターン上端に張り付くと値段が積み上がった。いつもの値段に錨を下ろす）
                    _, high = auction.band(prices.get(good, 0), width)
                    # 錨の窓は長め（market.state_bid_anchor_turns、既定 36）。12 ターンの平均では、
                    # 国庫直轄が上端で買い続けた値段が平均に染み込み、錨ごと動いた（12-01 の
                    # 3 回目、small-2 で 36.8 倍）
                    turns = config.get("market").get("state_bid_anchor_turns", 36)
                    usual = usual_price(island, good, turns)
                    if usual:
                        high = min(high, auction.band(usual, width)[1])
                    party.state_bid_limit = high
                    party.state_bid_budget = budget
                party.reserved = gross_cost(limit, qty, party.freight, 0)
                funds.commit(island, payer, party.reserved)
                self._add(books_by_good, good, "buy", Order(qty, limit, priority), party)
        for hold_payer, amount, _ in holds.values():  # 施設がなくなっていた分
            funds.release(island, hold_payer, amount)

    @staticmethod
    def _fuel_money(
        island: IslandState,
        ctx: StageContext,
        f: Facility,
        rate: int = 0,
        now: Mapping[str, int] | None = None,
    ) -> int:
        """燃料の備えに使える余り。通常の運転資金と返済の見込みを先に残す（FM-63）。

        power.fuel_reserve_prepay が入なら、運転資金のうち 2 か月目からの燃料の代金（rate は運賃の
        率）は残さない（FM-97。備えを買うのは、先の月に払う燃料の代金を先に払うのと同じ）。次の
        1 か月の支払いの全部と、firms.operating_turns ターン分の燃料のほかの支払い（賃金）は残す。
        燃料の値段は、now（買い足しの指値。前のターンの値段と約定価格の高いほう）で見積もる: 銀行が
        運転資金を貸すかを見るのは値段が替わった後なので、前の値段のままでは、値上がりの月に備えを
        買った分だけ借りる事になる。"""
        payer = payer_of(ctx.defs, ctx.config, f)
        available = funds.available(island, payer)
        if not is_self_supporting(f):
            # 使う分の注文と倉庫の受け取りを済ませた後の、月割り予算の残りだけを使う。
            return available
        turns = ctx.config.get("firms.operating_turns")
        payments = next_payments(island, ctx.defs, ctx.config, f)
        keep = payments * turns
        if ctx.config.get("power").get("fuel_reserve_prepay", False):
            staff = f.economy.get("wanted", 0) + f.economy.get("held", 0)
            inputs = fac.recipe_of(ctx.defs, f)["inputs"]
            target = f.economy.get("target", fac.FULL)
            before = island.economy.prices
            fuel = rise = 0  # 次の 1 か月の燃料の代金と、そのうち値上がりの分
            for good in sorted(power_fuel.fuel_goods(ctx.defs, f)):
                need, freight = fac.scale(inputs[good], target), freight_on(rate, good)
                old = gross_cost(before.get(good, 0), need, freight, 0)
                cost = gross_cost((now or before).get(good, before.get(good, 0)), need, freight, 0)
                fuel += cost
                rise += cost - old
            others = max(staff * f.economy.get("wage", 0), payments + rise - fuel)
            keep = min((payments + rise) * turns, max(payments + rise, others * turns))
        keep += banks.debt_service(island, payer.entity, ctx.turn)
        return max(0, available - keep)

    def _fuel_orders(
        self,
        island: IslandState,
        ctx: StageContext,
        books_by_good: dict[str, Book],
        rates: dict[int, int],
        treasury: bool = False,
        now: dict[str, int] | None = None,
    ) -> None:
        """使う分とは別に、今の燃料だけを安い指値・最後の順位で買い足す（FM-63）。

        now を渡すと板寄せの後の2巡目の注文（`power.fuel_restock_after_clearing`）: 指値は
        now（前のターンの値段とこのターンの約定価格の高いほう。なければ前の値段）で、このターンに手に入れた量を使う分の注文に
        数える。"""
        defs, config = ctx.defs, ctx.config
        prices = island.economy.prices
        after = now is not None
        official = planning.official(island) if planning.is_planned(island, defs) else {}
        priority = min(FUEL_RESERVE_PRIORITY, config.get("warehouse.standing_priority"))
        settings = config.get("power")
        for f in sorted(island.facilities, key=lambda f: f.id):
            if (
                not power_fuel.is_thermal(defs, f)
                or not f.built
                or not fac.located(f)
                or f.ext.get("occupied")
                or is_self_supporting(f) == treasury
                or is_stopped(f)
                or is_seized(f)
                or in_receivership(f)
                or fac.is_halted(f, ctx.turn)
                or fac.is_halted(f, ctx.turn + 1)
            ):
                continue
            expected = self._input_plan(ctx, f, ahead=True)
            if expected <= 0:
                continue
            inputs = fac.recipe_of(defs, f)["inputs"]
            rate = rates.get(f.id, 0)
            payer = payer_of(defs, config, f)
            money = self._fuel_money(island, ctx, f, rate, now)
            for good in sorted(power_fuel.fuel_goods(defs, f)):
                use = fac.scale(inputs[good], expected)
                goal = round_money(use * settings["fuel_stock_turns"])
                # 注文の合計は min(目標 − 手元, 使う分 + 使う分 × fuel_restock)。そのうち使う分の
                # 注文（手元で足りない分）はふだんの順位で出ているので、残りを買い足しにする。手元が
                # 使う分以上なら、使った分の補充も買い足しの側で出る（目標まで毎ターン2割ずつ増え、
                # 目標に着いたら使った分だけを買う）。国庫直轄の2巡目は、1巡目と MK-38 で手に
                # 入れた分がもう手元にあるので、このターンに手に入れた量を使う分の注文に数える。
                if treasury or after:
                    ordered = power_fuel.acquired(f, good, ctx.turn)
                else:
                    book = books_by_good.get(good, Book())
                    ordered = sum(
                        order.quantity
                        for order, party in book.buys
                        if party.facility is f and not party.fuel_reserve and party.kind == FACILITY
                    )
                have = stock.total(f.stock, good)
                restock = use + round_money(use * settings["fuel_restock"])
                if after:
                    # 手元にはこのターンに手に入れた分がもう入っているので、目標との差から
                    # 引き直さない
                    want = min(goal - have, restock - ordered)
                else:
                    want = min(goal - have, restock) - ordered
                if want <= 0:
                    continue
                if after:
                    limit = official.get(good, now.get(good, prices.get(good, 0)))
                else:
                    limit = official.get(good, prices.get(good, 0))
                freight = freight_on(rate, good)
                qty, cost = self._within_money(money, want, limit, freight, 0)
                if qty < want:
                    f.economy.setdefault("fuel_restock_short", {})[good] = "funds"
                if qty <= 0 or limit <= 0:
                    continue
                name = facility_entity(f.id)
                party = Party(FACILITY, name, payer, freight, 0, f, fuel_reserve=True)
                party.fuel_use = use
                party.reserved = cost
                funds.commit(island, payer, cost)
                money -= cost
                self._add(books_by_good, good, "buy", Order(qty, limit, priority), party)

    def _fuel_reserves_after_clearing(
        self,
        island: IslandState,
        ctx: StageContext,
        books_by_good: dict[str, Book],
        results: dict[str, auction.Result],
        rates: dict[int, int],
        official: dict[str, int],
        persons: dict[str, int],
    ) -> None:
        """板寄せの後の2巡目の買い足し。国庫直轄は MK-38 の後に、売れ残った燃料と予算の残りで行う。

        `power.fuel_restock_after_clearing` が入なら独立採算の発電所もここで買い、指値はどちらも
        前のターンの値段とこのターンの約定価格の高いほうにする（売れ残りから買うので、ふだんの
        買い手の払う値段を押し上げない）。
        前のターンの値段を指値にすると、売り手の指値が前のターンよりわずかでも上がったターンに、
        同じ売り手が売れ残りを抱えていても 1t も買えなかった（公開世界 島 2 T224・T225: 鉱山が
        11,644t 売りに出して製鉄所は 2,710 で買えたが、黒字の発電所の買い足し 2,371t は 0）。"""
        later: dict[str, Book] = {}
        if ctx.config.get("power.fuel_restock_after_clearing"):
            # 前のターンの値段とこのターンの約定価格の高いほうまで（値下がりのターンは前の値段まで
            # 売れ残りを買える。1巡目に入れていたときは、前の値段までの売りを足すのに約定価格ごと
            # 上げていた）
            prices = island.economy.prices
            now = {good: max(r.price, prices.get(good, 0)) for good, r in results.items()}
            self._fuel_orders(island, ctx, later, rates, now=now)
            self._fuel_orders(island, ctx, later, rates, treasury=True, now=now)
        else:
            self._fuel_orders(island, ctx, later, rates, treasury=True)
        trades_before = len(island.trades)
        for good, second in sorted(later.items()):
            self._second_round(island, ctx, good, second, books_by_good, results, official, persons)
        if ctx.config.get("power").get("fuel_pays_ask", False):
            self._plant_fuel_after_clearing(
                island, ctx, books_by_good, results, rates, official, persons
            )
        if ships.contract_carriage_on(ctx.config):  # 船の燃料は発電所の後（SH-08）
            self._ship_fuel_after_clearing(island, ctx, books_by_good, results, official, persons)
        if ctx.config.get("automation").get("pays_ask", False):
            self._electronics_after_clearing(
                island, ctx, books_by_good, results, rates, official, persons
            )
        if len(island.trades) > trades_before:
            # 2巡目に商社が売った分も仕入れ値の記録から引く（1巡目の分は _trade_settled が済ませた）
            self._trade_settled(island, ctx, rates, trades_before)

    def _second_round(
        self,
        island: IslandState,
        ctx: StageContext,
        good: str,
        second: Book,
        books_by_good: dict[str, Book],
        results: dict[str, auction.Result],
        official: dict[str, int],
        persons: dict[str, int],
        at: int | None = None,
    ) -> None:
        """2 巡目の板寄せ: 買い注文 second と、ふだんの板寄せの売れ残り。結果を results に足す。
        at を渡すと、その値段までの売りだけを、その値段で買う（SH-08。言い値で買う）。"""
        book = books_by_good.setdefault(good, Book())
        first = results.get(good)
        sold = first.sold if first is not None else [0] * len(book.sells)
        # アウトレットの売りは通常の売りと在庫を共有するので、売り手ごとの残量で止める。
        remaining = unsold_stock(book, sold)
        for _, party in book.sells:
            if party.kind not in (MERCHANT, SUBSISTENCE):
                # MK-38 が1巡目の後に倉庫から取り出した分も、2巡目では売れない。
                held = party.facility.stock if party.facility is not None else island.warehouse
                remaining[party.name] = min(remaining[party.name], stock.total(held, good))
        low, _ = auction.band(
            island.economy.prices.get(good, 1), to_basis(ctx.config.get("market.band"))
        )
        sellers: list[int] = []
        by_price = sorted(enumerate(book.sells), key=lambda row: auction.sell_limit(row[1][0]))
        for i, (order, party) in by_price:
            if outlet_only(party):
                continue
            if at is not None and (low if order.limit is None else order.limit) > at:
                continue
            want = order.quantity - sold[i]
            if party.kind == MERCHANT and party.gap > 0:
                # MK-38 の前には通常注文の取り置きを戻す。2巡目の公定価格との差は
                # 改めて残りから。
                want = min(want, qty_for(funds.available(island, MERCHANT_GAP), party.gap))
            qty = draw_unsold(remaining, party, want)
            if qty <= 0:
                continue
            if party.kind == MERCHANT and party.gap > 0:
                gap = money_of(party.gap, qty)
                funds.commit(island, MERCHANT_GAP, gap)
                party.reserved += gap
            sellers.append(i)
            second.sells.append((replace(order, quantity=qty), party))
        bounds, allocate = self._limits(island, ctx, good, second, official, persons)
        if at is not None:
            bounds = (at, at)
        offers = [
            o if o.limit is not None else replace(o, limit=min(low, bounds[1]))
            for o, _ in second.sells
        ]
        result = auction.clear(
            [o for o, _ in second.buys],
            offers,
            island.economy.prices.get(good, 1),
            bounds=bounds,
            allocate_buys=allocate,
        )
        transport, routes = island.scratch[CLEARING]
        bought = island.scratch.setdefault("household_bought", {})
        stale = self._settle(island, ctx, good, second, result, transport, bought, routes)
        self._record_shortages({good: second}, {good: result}, {good: stale})
        for _, party in second.buys:
            funds.release(island, party.payer, party.reserved)
            party.reserved = 0
        if first is None:
            first = auction.Result(
                result.price, 0, 0, 0, result.low, result.high, [], [0] * len(book.sells)
            )
            results[good] = first
        # 約定の値段は通常の板寄せのものを残し、実際の払いは各巡の値段で帳簿に付ける。
        first.volume += result.volume
        first.demand += result.demand
        first.bought.extend(result.bought)
        for i, k in enumerate(sellers):
            first.sold[k] += result.sold[i]
        book.buys.extend(second.buys)

    def _plant_fuel_after_clearing(
        self,
        island: IslandState,
        ctx: StageContext,
        books_by_good: dict[str, Book],
        results: dict[str, auction.Result],
        rates: dict[int, int],
        official: dict[str, int],
        persons: dict[str, int],
    ) -> None:
        """燃料の切れる発電所の買い足し（FM-103。power.fuel_pays_ask が入のとき）。板寄せで次の
        ターンに使う分に足りなかった発電所は、売れ残りの燃料を、安い売りから売り手の言い値で買う。

        ふだんの注文の指値は、買い負けても 1 ターンに market.band ずつしか上がらない（_step_up）。
        島の値段より何割も高い売り（海外の商人など）しか無いと、採算が合うのに何か月も買えず、
        燃料が切れて止まる。船の燃料（SH-08）と同じく、約定の値段の記録も需要の数えも動かさない。
        ふだんの注文で買い負けた印は残すので、次のターンの指値は今までどおり上がる。
        払うのは採算の上限（変動費の利益が 0 になる値段）までで、お金は次のターンの賃金と返済の分を
        残した余りから出す。管財人が動かしている発電所（FM-59）も、ふだんの注文と同じく次のターンに
        使う分は買う（備えの積み増しだけをしない。FM-63）。"""
        defs, config = ctx.defs, ctx.config
        late: dict[str, int] = {}
        plants = [
            f
            for f in island.facilities
            if power_fuel.is_thermal(defs, f)
            and f.built
            and fac.located(f)
            and not f.ext.get("occupied")
            and not is_stopped(f)
        ]
        for f in sorted(plants, key=lambda f: (-fac.priority_of(defs, config, f), f.id)):
            expected = self._input_plan(ctx, f, ahead=True)
            if expected <= 0:  # 次のターンに動けない（災害・休止など）
                continue
            inputs = fac.recipe_of(defs, f)["inputs"]
            for good in sorted(power_fuel.fuel_goods(defs, f)):
                use = fac.scale(inputs[good], expected)
                late[good] = late.get(good, 0) + self._buy_at_ask(
                    island, ctx, f, good, use, books_by_good, results, rates, official, persons
                )
        for good, qty in late.items():
            if qty > 0:
                island.stats[f"power.fuel_late.{good}"] = from_milli(qty)

    def _electronics_after_clearing(
        self,
        island: IslandState,
        ctx: StageContext,
        books_by_good: dict[str, Book],
        results: dict[str, auction.Result],
        rates: dict[int, int],
        official: dict[str, int],
        persons: dict[str, int],
    ) -> None:
        """自動化した工場の電子機器の買い足し（MI-74。automation.pays_ask が入のとき）。発電所の燃料
        （FM-103）と同じ形で、板寄せで次のターンに使う分に足りなかった、電子機器で人手を減らす
        作り方の工場が、足りない分だけを、売れ残りから売り手の言い値で、採算の上限まで買う。

        島の値段が売り手の言い値より何割も安いまま止まっている島では、替えたばかりの工場の指値が
        1 ターンに market.band ずつ上がって言い値に届く前に、MI-72 が元の作り方に戻し、次の見直しで
        また自動化して止まるのをくり返す。学校と大学（digital）は、払えるのが今の値段の market.band
        増しまでのままなので入れない（何ターン分も手元に持ち、切れたら戻る）。

        まだ売れ残っている分の言い値は、民営の作り方の見直し（firms の _recipe_profits）が、自動化の
        採算を実際に買える値段で見るのに使う。"""
        defs, config = ctx.defs, ctx.config
        bought = 0
        for f in sorted(island.facilities, key=lambda f: (-fac.priority_of(defs, config, f), f.id)):
            if not f.built or not fac.located(f) or f.ext.get("occupied") or is_stopped(f):
                continue
            recipe = fac.recipe_of(defs, f)
            if AUTOMATES not in recipe:
                continue
            use = fac.scale(recipe["inputs"].get(ELECTRONICS, 0), self._input_plan(ctx, f))
            bought += self._buy_at_ask(
                island, ctx, f, ELECTRONICS, use, books_by_good, results, rates, official, persons
            )
        if bought > 0:
            island.stats["automation.late"] = from_milli(bought)
        book = books_by_good.get(ELECTRONICS)
        if book is not None and ELECTRONICS not in official:
            asks, _ = self._unsold_asks(
                island, ctx, ELECTRONICS, book, results.get(ELECTRONICS), official, persons
            )
            island.scratch[ELECTRONICS_LEFT] = sorted(asks.items())

    def _unsold_asks(
        self,
        island: IslandState,
        ctx: StageContext,
        good: str,
        book: Book,
        result: auction.Result | None,
        official: dict[str, int],
        persons: dict[str, int],
    ) -> tuple[dict[int, int], int]:
        """売れ残った財 good の、売り手の言い値 → 量と、値幅の上限。施設に売らない売り手は除く。"""
        (floor, top), _ = self._limits(island, ctx, good, book, official, persons)
        width = to_basis(ctx.config.get("market.band"))
        low, _ = auction.band(island.economy.prices.get(good, 1), width)
        asks: dict[int, int] = {}
        for i, (order, seller) in enumerate(book.sells):
            left = order.quantity - (result.sold[i] if result is not None else 0)
            if left > 0 and not outlet_only(seller):
                ask = max(floor, low if order.limit is None else order.limit)
                asks[ask] = asks.get(ask, 0) + left
        return asks, top

    def _buy_at_ask(
        self,
        island: IslandState,
        ctx: StageContext,
        f: Facility,
        good: str,
        use: int,
        books_by_good: dict[str, Book],
        results: dict[str, auction.Result],
        rates: dict[int, int],
        official: dict[str, int],
        persons: dict[str, int],
    ) -> int:
        """施設 f の手元の原料 good が次のターンに使う分 use に足りないとき、足りない分だけを、
        売れ残りから、安い売りの順に、売り手の言い値で買う（FM-103・MI-74）。買えた量を返す。払うのは
        採算の上限まで。公定価格の財は買わない。"""
        defs, config = ctx.defs, ctx.config
        prices = island.economy.prices
        book, result = books_by_good.get(good), results.get(good)
        if good in official or book is None or stock.total(f.stock, good) >= use:
            return 0
        payer = payer_of(defs, config, f)
        rate = rates.get(f.id, 0)
        freight = freight_on(rate, good)
        subsidy = production_subsidy_rate(island, defs, config, f, ctx.turn)
        seen = ship_orders.prices_for(defs, config, f, prices)  # 前注文のある造船所（FX-117）
        _, limit = self._bid(ctx, f, good, seen, rate, False, subsidy)
        most = net_limit(limit, freight, 0)
        asks, top = self._unsold_asks(island, ctx, good, book, result, official, persons)
        why = dict(f.economy.get("fuel_restock_short") or {})
        bought = 0
        for ask in sorted(a for a in asks if a <= min(top, most)):
            want = use - stock.total(f.stock, good)
            if want <= 0:
                break
            money = funds.available(island, payer)
            if is_self_supporting(f):  # 次のターンの賃金と返済の分を残す
                money -= self._next_wages(config, f)
                money -= banks.debt_service(island, payer.entity, ctx.turn)
            qty, cost = self._within_money(max(0, money), want, ask, freight, 0)
            if qty <= 0:
                break
            party = Party(FACILITY, facility_entity(f.id), payer, freight, 0, f, fuel_reserve=True)
            party.at_ask = True
            party.fuel_use = use
            party.reserved = cost
            funds.commit(island, payer, cost)
            second = Book([(Order(qty, ask, FUEL_RESERVE_PRIORITY), party)])
            before = stock.total(f.stock, good)
            self._second_round(
                island, ctx, good, second, books_by_good, results, official, persons, at=ask
            )
            bought += stock.total(f.stock, good) - before
        # 備えを買えなかったわけ（発電所の知らせが読む）は、備えの買い足しの分のまま。言い値
        # ごとに注文を出すので、1 つ目の言い値では足りないことがある
        if why:
            f.economy["fuel_restock_short"] = why
        else:
            f.economy.pop("fuel_restock_short", None)
        return bought

    @staticmethod
    def _next_wages(config: GameConfig, f: Facility) -> int:
        """次のターンの賃金の見込み。今雇いたい人数の分に、技術者の席の上乗せと、解雇の決まりで
        抱えている人（LB-43）の分を足す。"""
        wage = f.economy.get("wage", 0)
        staff = f.economy.get("wanted", 0) + f.economy.get("held", 0)
        extra = max(0, fac.engineer_wage_of(config, f, wage) - wage)
        return staff * wage + f.economy.get("engineers_wanted", 0) * extra

    def _ship_fuel_after_clearing(
        self,
        island: IslandState,
        ctx: StageContext,
        books_by_good: dict[str, Book],
        results: dict[str, auction.Result],
        official: dict[str, int],
        persons: dict[str, int],
    ) -> None:
        """海運業の燃料の買い足し（SH-08。trade.contract_carriage が入のとき）。板寄せで足りなかった
        分を、どちらの燃料でもよいので、1 隻 1 ターンの費用が安い売れ残りから、言い値で買う。

        ふだんの注文は、前のターンの値段で安いほうの燃料だけを、その値幅の上端までで買う。品切れの
        間止まっていた値段と、戻ってきた売り手の言い値が何倍も離れていると、ふだんの注文は毎ターン
        空振りし、燃料が尽きて船が止まる（公開世界の倭国 T324〜T327）。買うのは、走らせる費用が
        外国の船の運賃を超えない言い値まで（ships.most_for_fuel）。お金は、次のターンの賃金と返済の
        分を残した余りから（発電所の買い足し FM-63 と同じ。買いたい船の代金は残さない。燃料が
        先）。燃料の代金として用意した分（次の支払いに数えた額 fuel_to_buy のうち、ふだんの注文で
        使わなかった分）は、返済の分を残さずに使う（SH-25）。残すと、借りの重い海運業は代金を用意して
        も 1 トンも買えず、船が出ないので返す元手も入らない。"""
        defs, config = ctx.defs, ctx.config
        f = trade.shipping_of(island, config)
        if f is None or not f.built or is_stopped(f) or ships.fuel_short(config, f) <= 0:
            return
        rate = island.scratch["freight_household"]
        width = to_basis(config.get("market.band"))
        most = ships.most_for_fuel(island, defs, config)
        asks: set[tuple[float, int, int, str]] = set()  # (費用, 燃料の順, 言い値, 燃料)
        for n, (good, per_ship) in enumerate(config.get("trade.ship_fuel").items()):
            book, result = books_by_good.get(good), results.get(good)
            if per_ship <= 0 or book is None:
                continue
            (floor, top), _ = self._limits(island, ctx, good, book, official, persons)
            low, _ = auction.band(island.economy.prices.get(good, 1), width)
            for i, (order, seller) in enumerate(book.sells):
                if order.quantity <= (result.sold[i] if result is not None else 0):
                    continue
                if outlet_only(seller):
                    continue
                ask = max(floor, low if order.limit is None else order.limit)
                cost = per_ship * (ask + part(ask, freight_on(rate, good)))
                if ask <= top and cost <= most:
                    asks.add((cost, n, ask, good))
        payer = payer_of(defs, config, f)
        site, sites = trade.site_of(island, config), trade.sites_of(island, config)
        ready = fuel_to_buy(island, defs, config, f)  # 燃料の代金として用意した分の残り
        late: dict[str, int] = {}
        for _, _, ask, good in sorted(asks):
            short = ships.fuel_short(config, f)
            if short <= 0:
                break
            have = money = funds.available(island, payer)
            if is_self_supporting(f):  # 次のターンの賃金と返済の分を残す
                money -= f.economy.get("wanted", 0) * f.economy.get("wage", 0)
                debt = banks.debt_service(island, payer.entity, ctx.turn)
                money = max(money - debt, min(money, ready))  # 用意した分は返済より先（SH-25）
            if money <= 0:
                break
            want = ships.fuel_for(config, good, short)
            freight = freight_on(rate, good)
            qty, cost = self._within_money(money, want, ask, freight, 0)
            if qty <= 0:  # 並べた順は 1 隻 1 ターンの費用なので、後ろに 1 単位の安い燃料がありうる
                continue
            party = Party(
                FACILITY,
                facility_entity(f.id),
                payer,
                freight,
                0,
                f,
                site=site,
                sites=sites,
                fuel_reserve=True,
            )
            party.reserved = cost
            funds.commit(island, payer, cost)
            second = Book([(Order(qty, ask, FUEL_RESERVE_PRIORITY), party)])
            before = stock.total(f.stock, good)
            self._second_round(
                island, ctx, good, second, books_by_good, results, official, persons, at=ask
            )
            ready -= have - funds.available(island, payer)
            late[good] = late.get(good, 0) + stock.total(f.stock, good) - before
        for good, qty in late.items():
            if qty > 0:
                island.stats[f"trade.ship_fuel_late.{good}"] = from_milli(qty)
        # 買い足しのわけは発電所の知らせ（power_fuel_notice）だけが読む。言い値ごとに注文を出すの
        # で、次の言い値で足りた時も「売りが足りない」と残る。船のわけは、ふだんの注文の分だけにする
        f.economy.pop("fuel_restock_short", None)
        if ships.fuel_short(config, f) <= 0:  # 足りた: ふだんの注文で買えなかったわけを消す
            for good in config.get("trade.ship_fuel"):
                f.economy.get("short", {}).pop(good, None)

    @staticmethod
    def _bid(
        ctx: StageContext,
        f: Facility,
        good: str,
        prices: dict[str, int],
        rate: int,
        fixed: bool = False,
        subsidy: int = 0,
    ) -> tuple[int, int]:
        """投入財の買いの指値（運賃込み）の（ふだん, いちばん高く）。

        独立採算はふだん今の値段の market.band 増しまで、国庫直轄は今の値段まで。
        買い上がるのはいずれも変動費の利益が0になる値段まで。国庫直轄は採算を割っていても
        今の値段では買うが、その買いだけで次のターンの値段を押し上げない。
        公定価格の財（fixed。フェーズ3-4）と学校・大学は、どちらも今の値段の market.band 増し
        （約定は公定価格か、予算で買う）。

        売りが余っていれば約定価格は売り手の指値で決まるので、高く出しても高く買うことには
        ならない。品切れで買い負けたときは、1ターンに market.band ずつ、いちばん高くまで買い
        上がる（_step_up。市場に値幅はない。2026-10-20 の決定）。
        """
        price = prices.get(good, 0)
        _, high = auction.band(price, to_basis(ctx.config.get("market.band")))
        freight = freight_on(rate, good)
        usual = high + part(high, freight)
        if fixed or is_public_service(ctx.defs, f):  # 学校と大学は今の値段の band 増しまで買う
            return usual, usual
        wage = f.economy.get("wage", 0)
        if fac.is_charge(ctx.defs, f.kind, good):
            # 混ぜる物（製鉄所の鉄くず。FM-88）は、国庫直轄も、混ぜないときより安くつく値段まで
            limit = charge_limit(ctx.defs, ctx.config, f, good, prices, wage, rate, subsidy)
            return min(usual, limit), limit
        limit = input_limit(ctx.defs, ctx.config, f, good, prices, wage, rate, subsidy=subsidy)
        if not is_self_supporting(f):
            return price + part(price, freight), limit
        return min(usual, limit), limit

    @staticmethod
    def _leftover_floor(
        defs: Defs,
        config: GameConfig,
        f: Facility,
        good: str,
        prices: dict[str, int],
        rate: int,
        subsidy: int = 0,
    ) -> int:
        """作り方を替えて使わなくなった物の売り値の下限: 同じ施設のほかの作り方でその物を作る費用
        （unit_floor。作り方が複数あれば安いほう）。農場は今の段階の作り方でしか作れない。作れない物
        （使わなくなった原料など）は 0。

        作れる物は、余って値段が費用を下回っても、費用を割ってまで売らずに持っておく（腐る分は
        別に売る）。綿から穀物に替えた国の農場が残りの綿を毎ターン1割安く売り続け、綿の値段が
        初めの 0.04 倍まで下がった（1つの島の 300 ターンの試験。綿のままの民営の農場は費用より
        安くは売らず、在庫を持っていた）。"""
        wage = f.economy.get("wage", 0)
        floors = [
            unit_floor(defs, config, replace(f, recipe=name), good, prices, wage, rate)
            for name, recipe in sorted(defs.facilities[f.kind]["recipes"].items())
            if recipe["outputs"].get(good, 0) > 0 and recipe.get("grade", 0) == fac.grade_of(f)
        ]
        # 補助は今の施設の売上に付く率で見る。残品の作り方を使った仮の施設では対象を判定しない。
        return round_money(min(floors) * BASIS / (BASIS + subsidy)) if floors else 0

    @staticmethod
    def _step_up(usual: int, most: int, last: int | None, width: int) -> int:
        """買い負けた財の次の指値: 前のターンの指値 last の market.band 増しまで（ふだんの指値より
        低くはせず、追加の買い上がりは利益が0になる値段 most まで）。買い負けていなければ
        （last が None）ふだんの指値のまま。

        品切れのたびに利益が0になる値段まで一度に買い上がると、石炭の値段が1ターンで3倍半に跳ね、
        売り手が1割ずつ下げて戻ってはまた跳ねた（1つの島の 300 ターンの試験）。買い手も売り手と
        同じく、買えなかったのを見てから少しずつ上げる（相手の払える値段は分からないので）。"""
        if last is None:
            return usual
        # 国庫直轄は採算の上限 most が今の値段 usual を下回っていても、今の値段では買う。
        return max(usual, min(most, last + max(1, part(last, width))))

    @classmethod
    def _raise_bids(
        cls,
        island: IslandState,
        payer: Payer,
        plan: dict[str, tuple[int, int]],
        most: dict[str, int],
        freight: int,
        cap: int | None = None,
    ) -> dict[str, tuple[int, int]]:
        """ふだんの指値で取り置いた後に残るお金で、指値を上げたい指値 most（_step_up）の方へ上げる
        （どの財も同じ割合。量は減らさない）。品切れが続くときに、採算の合う値段まで買い上がれる
        ように。cap は使えるお金の上限（LB-45 で分けられた額）。"""
        cost = cls._plan_cost(plan, freight, 0)
        money = funds.available(island, payer)
        if cap is not None:
            money = min(money, cap)
        spare = money - cost
        extra = sum(
            gross_cost(most[g], q, freight_on(freight, g), 0)
            - gross_cost(lim, q, freight_on(freight, g), 0)
            for g, (q, lim) in plan.items()
            if most.get(g, 0) > lim
        )
        if spare <= 0 or extra <= 0:
            return plan
        share = min(1.0, spare / extra)
        raised = {
            g: (q, lim + int((most[g] - lim) * share) if most.get(g, 0) > lim else lim)
            for g, (q, lim) in plan.items()
        }
        # 運賃の切り捨ての誤差で取り置けるお金を超えるなら上げない（取り置きは足りないと止まる）
        if cls._plan_cost(raised, freight, 0) > cost + spare:
            return plan
        return raised

    @staticmethod
    def _input_plan(ctx: StageContext, f: Facility, ahead: bool = False) -> int:
        """次のターンに動くつもりの稼働率（1000 分の 1）。原料はこの分を買う（_input_needs）。
        ahead が真なら、操業目標の上がる分（market.max_target_change）も先に見る（燃料。燃料は
        原料の在庫の目安 MK-47 でなく、備え FM-63 と先の分で持つ）。"""
        settings = ctx.config.get("market")
        target = f.economy.get("target", fac.FULL)
        if fac.is_halted(f, ctx.turn + 1):
            return 0
        worn = fac.equipment_cap(f)  # 設備が傷んで作れない分の原料は買わない（回6）
        if f.status == stops.STARTING:
            return min(target, worn)
        if f.workers < f.economy.get("wanted", 0):
            headroom = round_money(settings["target_step"] * fac.FULL + 0.5)
            return min(target, worn, fac.labor_ratio(ctx.defs, f) + headroom)
        change = round_money(settings["max_target_change"] * fac.FULL + 0.5) if ahead else 0
        return min(fac.FULL, worn, target + change)

    @staticmethod
    def _input_needs(
        ctx: StageContext,
        f: Facility,
        power: str,
        stockpile: bool = True,
        on_hand: bool = True,
        imported: frozenset[str] = frozenset(),
    ) -> list[tuple[str, int]]:
        """次のターンに要る投入財のうち手元にない分（MK-47。W-285 の 3a）。

        次のターンに使う量 u（操業目標の分。雇いたいだけ雇えなかった施設は、今の人手より少し多い分
        market.target_step まで）の足りない分に、原料の在庫の目安 S* = u × 在庫のターン数
        （製品と同じ market.inventory_turns。持ち越せる期間の短い物は短く）との差の
        market.input_adjust の割合（MK-73）を足す。手元の在庫は先に u に充て、残りだけを目安と比べる
        （二重に引かない）。製品が売れ残れば操業目標が下がり、u と S* が下がるので、売れ残りのある
        工場は原料を買わない。前は操業目標の上がる分（market.max_target_change）を毎ターン先に
        買っていて、売れ残りがあっても原料を買い増した。
        学校と大学は market.public_stock_turns ターン分。stockpile が偽なら、積み増し（目安との
        差と学校の数ターン分）を除いた次のターンの分だけ（LB-45 の要る額の見込み）。
        島が輸入している原料（imported）は、market.import_input_stock が入なら、目安を turns
        ターン分にし、差を adjust の割合で埋める（W-331。船の遅れで輸入が数ターン途切れても
        止まらないように）。
        """
        settings = ctx.config.get("market")
        held_import = settings.get("import_input_stock") or {}
        if not held_import.get("enabled"):
            imported = frozenset()
        expected = Market._input_plan(ctx, f)
        public = is_public_service(ctx.defs, f)
        if stockpile and public:
            # 学校と大学は教材を数ターン分持っておく（消費財が1、2ターン買えないだけで休校に
            # ならないように）
            expected *= settings["public_stock_turns"]
        buffer = stockpile and not public
        # 燃料は備えの決まり（FM-63。_fuel_orders）で別に持つので、目安を足さず、今までどおり
        # 操業目標の上がる分まで先に買う（目安を足すと備えと二重になる）
        fuels = power_fuel.fuel_goods(ctx.defs, f)
        ahead = Market._input_plan(ctx, f, ahead=True) if fuels else expected
        needs = []
        # 燃料は手元の割合で減らさず、全部の機械の畑の分を買う（FM-51）
        for good, qty in sorted(fac.recipe_of(ctx.defs, f, fuelled=False)["inputs"].items()):
            if good == power:
                continue
            # このターンの終わりに捨てられる分は、次のターンに使えないので手元に数えない
            have = stock.total(f.stock, good) - stock.expiring(
                f.stock, good, ctx.turn, ctx.defs.goods
            )
            use = fac.scale(qty, ahead if good in fuels else expected)
            if not on_hand:
                want = use
            else:
                want = max(0, use - have)
                if buffer and good not in fuels:
                    rest = max(0, have - use)
                    turns = settings["inventory_turns"]
                    adjust = settings.get("input_adjust", settings["inventory_adjust"])
                    if good in imported:  # 輸入している原料は多めに持つ（W-331）
                        turns, adjust = held_import["turns"], held_import["adjust"]
                    goal = round_money(use * stock.target_turns(turns, ctx.defs.goods, good))
                    want += max(0, round_money((goal - rest) * adjust))
            if want > 0:
                needs.append((good, want))
        return needs

    @classmethod
    def _over_budget(
        cls,
        island: IslandState,
        payer: Payer,
        plan: dict[str, tuple[int, int]],
        freight: int,
        cap: int | None = None,
    ) -> bool:
        """買い注文 plan の代金が、取り置けるお金（cap があればそれまで）を超えるか。"""
        money = funds.available(island, payer)
        if cap is not None:
            money = min(money, cap)
        return cls._plan_cost(plan, freight, 0) > money

    @classmethod
    def _afford(
        cls,
        island: IslandState,
        payer: Payer,
        plan: dict[str, tuple[int, int]],
        freight: int,
        tax: int,
        cap: int | None = None,
    ) -> dict[str, tuple[int, int]]:
        """取り置けるお金（cap があればそれまで）に収まるように、どの財の量も同じ割合で減らす。"""
        cost = cls._plan_cost(plan, freight, tax)
        money = funds.available(island, payer)
        if cap is not None:
            money = min(money, cap)
        if cost <= money:
            return {g: v for g, v in plan.items() if v[0] > 0}
        out = {}
        left = money
        for good, (qty, limit) in plan.items():
            scaled = qty * money // cost if cost > 0 else 0
            # 切り捨ての誤差で取り置けるお金を超えないように、残りのお金で買える量までにする
            rate = freight_on(freight, good)
            scaled = min(scaled, qty_for(left * BASIS // (BASIS + rate + tax), limit))
            if scaled > 0:
                out[good] = (scaled, limit)
                left -= gross_cost(limit, scaled, rate, tax)
        return out

    def _rebuild_orders(
        self,
        island: IslandState,
        ctx: StageContext,
        books_by_good: dict[str, Book],
        offered: dict[str, int],
        claimed: dict[tuple[Payer, str], int],
    ) -> None:
        """体制を変えた後の首都の建物の建て替え（フェーズ3-4。modules/politics）の資材の注文。
        公共事業費で、ほかの工事より先に買う（指値は工事の資材と同じ）。買えた物は国の倉庫でなく
        建て替えの資材（politics.rebuild_stock）に入れる（国の工事に先に使われないように）。"""
        need = politics.state_of(island).get("rebuild") or {}
        if not need:
            return
        width = to_basis(ctx.config.get("market.band"))
        payer = Payer(ledger.GOV, CONSTRUCTION)
        bought = politics.rebuild_stock(island)
        plan = {}
        for good, qty in sorted(need.items()):
            want = qty - stock.total(bought, good)
            want = self._room(island, offered, claimed, payer, good, want, GROUP_GOVERNMENT)
            if want > 0:
                plan[good] = (want, material_limit(island, ctx.config, good, width))
        for good, (qty, limit) in sorted(self._afford(island, payer, plan, 0, 0).items()):
            party = Party(REBUILD, ledger.GOV, payer, estimate=True)
            party.reserved = gross_cost(limit, qty, 0, 0)
            funds.commit(island, payer, party.reserved)
            self._add(books_by_good, good, "buy", Order(qty, limit), party)
            claimed[(payer, good)] = claimed.get((payer, good), 0) + qty

    def _public_housing_orders(
        self,
        island: IslandState,
        ctx: StageContext,
        books_by_good: dict[str, Book],
        offered: dict[str, int],
        claimed: dict[tuple[Payer, str], int],
    ) -> None:
        """国の住宅の資材の注文（W-190・W-202）。国の床の手入れ（repair）と、町が育つ・命令の工事・
        新しい村の資材（want）を、住宅費（housing）で、国の在庫に足りない分だけ買う。買えた物は国の
        住宅の在庫（economy.housing["public"]["stock"]）に入る。"""
        held = pub.state(island)
        goods = set(held["want"]) | set(held["repair"])
        if not goods:
            return
        width = to_basis(ctx.config.get("market.band"))
        payer = pub.PAYER
        plan = {}
        for good in sorted(goods):
            asked = held["want"].get(good, 0) + held["repair"].get(good, 0)
            need = asked - stock.total(held["stock"], good)
            if need <= 0:
                continue
            if offered.get(good, 0) <= 0:
                _leave_out(island, WANTED, good, need, GROUP_GOVERNMENT)
            need = self._room(island, offered, claimed, payer, good, need, GROUP_GOVERNMENT)
            if need > 0:
                plan[good] = (need, material_limit(island, ctx.config, good, width))
        afforded = self._afford(island, payer, plan, 0, 0)
        self._unfunded(island, plan, afforded)
        priority = ctx.config.get("infrastructure.build_priority")
        for good, (qty, limit) in sorted(afforded.items()):
            party = Party(PUBLIC_HOUSING, ledger.GOV, payer, estimate=True)
            party.reserved = gross_cost(limit, qty, 0, 0)
            funds.commit(island, payer, party.reserved)
            self._add(books_by_good, good, "buy", Order(qty, limit, priority), party)
            claimed[(payer, good)] = claimed.get((payer, good), 0) + qty

    def _site_orders(
        self,
        island: IslandState,
        ctx: StageContext,
        books_by_good: dict[str, Book],
        rates: dict[int, int],
        offered: dict[str, int],
        hh_rate: int,
    ) -> None:
        """工事の資材の注文（指値は値幅の上端）。公共事業費は優先度の高い工事から取り置く。
        雇用の段で取り置いておいた資材の代金（SiteFunds とインフラの見込み）は、ここで戻してから
        注文する。インフラの維持の資材は施設の工事より先に、新しいインフラの工事の資材は後に注文する。

        お金が足りずに要る分を注文できなかった工事は、ext["short_funds"] に残す（施設の状態に、
        資材を待っているわけとして出す）。

        同じ払い手（公共事業費など）の注文は、合わせて売りに出ている量までにする（工事ごとに売りに
        出ている量まで注文すると、買えない分にまでお金を取り置き、後の工事が「お金が足りない」に
        なる）。そのために注文しなかった分は scratch の UNPLACED に残して、値段の見直しでは買えな
        かった量に数える。
        """
        defs, config = ctx.defs, ctx.config
        for payer, amount in island.scratch.pop(SITE_HOLDS, []):
            funds.release(island, payer, amount)
        for amount in infrastructure.holds(island):
            funds.release(island, infrastructure.PAYER, amount)
        width = to_basis(config.get("market.band"))
        claimed: dict[tuple[Payer, str], int] = {}  # 払い手ごとの注文した量
        self._rebuild_orders(island, ctx, books_by_good, offered, claimed)
        self._public_housing_orders(island, ctx, books_by_good, offered, claimed)
        self._works_orders(island, ctx, books_by_good, offered, hh_rate, claimed, upkeep=True)
        self._upkeep_orders(island, ctx, books_by_good, offered, claimed)
        self._repair_orders(island, ctx, books_by_good, rates, offered, claimed)
        for f in self._sites(island, ctx):
            f.ext.pop("short_funds", None)
            rate = rates.get(f.id, 0)
            payer = payer_of(defs, config, f)
            group = facility_group(config, f)
            outbid = {g for g, why in f.ext.pop(SITE_SHORT, {}).items() if why == "price"}
            placed = f.ext.pop(SITE_BIDS, {})
            last = placed.get("limits", {}) if placed.get("turn") == ctx.turn - 1 else {}
            plan = {}
            for good, qty in sorted(fac.step_materials(ctx.defs, f).items()):
                want = qty - stock.total(f.stock, good)
                if want > 0 and offered.get(good, 0) <= 0:
                    _leave_out(island, WANTED, good, want, group)
                want = self._room(island, offered, claimed, payer, good, want, group)
                if want > 0:
                    plan[good] = (want, material_limit(island, config, good, width))
            if f.owner == OWNER_PRIVATE and fac.GRADE_TO not in f.ext:
                if outbid & set(plan):
                    plan = self._site_raise(island, ctx, f, plan, last, outbid, rate, width)
                f.ext[SITE_BIDS] = {
                    "turn": ctx.turn,
                    "limits": {g: lim for g, (_, lim) in sorted(plan.items())},
                }
            priority = fac.priority_of(defs, config, f)
            afforded = self._afford(island, payer, plan, rate, 0)
            if payer.entity == ledger.GOV:
                self._unfunded(island, plan, afforded)
            if any(afforded.get(g, (0, 0))[0] < q for g, (q, _) in plan.items()):
                # 国の工事は、年の予算と国庫のどちらで止まったかを残す（ログに出す）
                f.ext["short_funds"] = (
                    funds.limit_of(island, payer) if payer.entity == ledger.GOV else True
                )
            for good, (qty, limit) in sorted(afforded.items()):
                freight = freight_on(rate, good)
                party = Party(SITE, facility_entity(f.id), payer, freight, 0, f)
                party.estimate = limit == material_limit(island, config, good, width)
                party.reserved = gross_cost(limit, qty, freight, 0)
                funds.commit(island, payer, party.reserved)
                self._add(books_by_good, good, "buy", Order(qty, limit, priority), party)
                claimed[(payer, good)] = claimed.get((payer, good), 0) + qty
        self._works_orders(island, ctx, books_by_good, offered, hh_rate, claimed, upkeep=False)

    @classmethod
    def _site_raise(
        cls,
        island: IslandState,
        ctx: StageContext,
        f: Facility,
        plan: dict[str, tuple[int, int]],
        last: dict[str, int],
        outbid: set[str],
        freight: int,
        width: int,
    ) -> dict[str, tuple[int, int]]:
        """民営の工事が前のターンに値段のわけで買い負けた資材の指値を、工場の原料と同じく前の指値の
        market.band 増しへ上げる（W-292。_step_up）。上げるのは、残りの工事の費用（残りの人手の
        賃金と、残りの資材をこのターンの指値で買う額）が、この事業に払える額（firms.site_value）に
        収まる分まで。払える額は全部の資材で共通に持ち、上げる資材で同じ割合に分ける（資材ごとに
        別々に上限を出すと、同じターンに全部約定して払える額を超える）。使ったお金（買ってある資材
        と済んだ工程）は数えない（続けるかやめるかの判断）。"""
        from hakoniwa_core.modules.firms import site_value  # firms は market を読むので、ここで

        value = site_value(island, ctx, f, freight)
        if value is None:
            return plan
        defs = ctx.defs
        total = fac.total_progress(defs, f)
        left = max(0, total - f.progress)
        labor = fac.construction_labor(defs, f) * left / fac.FULL * island.economy.average_wage
        remaining = {}
        for good, qty in fac.materials_of(defs, f).items():
            used = qty * f.progress // total
            remaining[good] = max(0, qty - used - stock.total(f.stock, good))
        base = {
            g: plan[g][1] if g in plan else material_limit(island, ctx.config, g, width)
            for g in remaining
        }
        room = value - labor - sum(money_of(base[g], q) for g, q in remaining.items())
        up = {
            g: cls._step_up(lim, 10**15, last.get(g), width) - lim
            for g, (_, lim) in plan.items()
            if g in outbid
        }
        extra = sum(money_of(d, remaining.get(g, 0)) for g, d in up.items() if d > 0)
        if room <= 0 or extra <= 0:
            return plan
        share = min(1.0, room / extra)
        return {
            g: (qty, lim + int(up.get(g, 0) * share) if up.get(g, 0) > 0 else lim)
            for g, (qty, lim) in plan.items()
        }

    @staticmethod
    def _unfunded(
        island: IslandState,
        plan: dict[str, tuple[int, int]],
        afforded: dict[str, tuple[int, int]],
    ) -> None:
        """国の工事が公共事業費で買えずに削った資材の量を残す。計画経済では、国の建設計画の資材と
        して生産目標の需要に数える（_plan_record。試し遊び1回目の報告の 1: 倉庫の建材が尽きた後、
        買えなかった分が需要に出ず、建材工場が減産して工事が何ターンも止まった）。"""
        unfunded = island.scratch.setdefault(UNFUNDED, {})
        for good, (qty, _) in plan.items():
            cut = qty - afforded.get(good, (0, 0))[0]
            if cut > 0:
                unfunded[good] = unfunded.get(good, 0) + cut

    @staticmethod
    def _room(
        island: IslandState,
        offered: dict[str, int],
        claimed: dict[tuple[Payer, str], int],
        payer: Payer,
        good: str,
        want: int,
        group: str,
    ) -> int:
        """payer が good をあといくら注文するか: 売りに出ている量から、同じ払い手がもう注文した量を
        引いた分まで。売りに出ている量までなら注文していたのに、同じ払い手の注文で売りに出ている量
        に届いたために注文しなかった分は scratch の UNPLACED に足す（値段の見直しの合図を、払い手
        ごとに分けなかったときと同じにする。売りに出ていない分は呼ぶ側が WANTED に足す）。group は
        その内訳に残す買い手の別。"""
        on_sale = offered.get(good, 0)
        room = max(0, on_sale - claimed.get((payer, good), 0))
        extra = min(want, on_sale) - min(want, room)
        if extra > 0:
            _leave_out(island, UNPLACED, good, extra, group)
        return min(want, room)

    @staticmethod
    def _room_by_priority(
        island: IslandState,
        offered: dict[str, int],
        claimed: dict[tuple[Payer, str], int],
        payer: Payer,
        good: str,
        wants: list[tuple[int, int, int]],
        group: str,
    ) -> dict[int, int]:
        """payer の注文 wants（(相手, 欲しい量, 順)）に、good をあといくら注文するかを、順の大きい
        組から、同じ組の中は割合で分ける。合計と、注文しなかった分の残し方は _room と同じ。"""
        on_sale = offered.get(good, 0)
        capped = [(k, min(want, on_sale), order) for k, want, order in wants]
        got = by_priority(max(0, on_sale - claimed.get((payer, good), 0)), capped)
        extra = sum(want for _, want, _ in capped) - sum(got.values())
        if extra > 0:
            _leave_out(island, UNPLACED, good, extra, group)
        return got

    def _works_orders(
        self,
        island: IslandState,
        ctx: StageContext,
        books_by_good: dict[str, Book],
        offered: dict[str, int],
        rate: int,
        claimed: dict[tuple[Payer, str], int],
        upkeep: bool,
    ) -> None:
        """インフラの維持（upkeep）か新しい工事の、次のターンの資材の注文（指値は値幅の上端、
        運賃の率は家計と同じ）。公共事業費の注文は、施設の工事と合わせて売りに出ている量まで。"""
        want = infrastructure.wants(island, ctx, upkeep)
        if not want:
            return
        width = to_basis(ctx.config.get("market.band"))
        payer = infrastructure.PAYER
        plan = {}
        for good, qty in sorted(want.items()):
            if offered.get(good, 0) <= 0:
                _leave_out(island, WANTED, good, qty, GROUP_GOVERNMENT)
            qty = self._room(island, offered, claimed, payer, good, qty, GROUP_GOVERNMENT)
            if qty > 0:
                plan[good] = (qty, material_limit(island, ctx.config, good, width))
        priority = infrastructure.priority(island, ctx.config, upkeep)  # 命令で変えられる（PL-59）
        afforded = self._afford(island, payer, plan, rate, 0)
        self._unfunded(island, plan, afforded)
        for good, (qty, limit) in sorted(afforded.items()):
            freight = freight_on(rate, good)
            party = Party(WORKS, ledger.GOV, payer, freight, 0, estimate=True)
            party.reserved = gross_cost(limit, qty, freight, 0)
            funds.commit(island, payer, party.reserved)
            self._add(books_by_good, good, "buy", Order(qty, limit, priority), party)
            claimed[(payer, good)] = claimed.get((payer, good), 0) + qty

    def _household_orders(
        self,
        island: IslandState,
        ctx: StageContext,
        books_by_good: dict[str, Book],
        rate: int,
        offered: dict[str, int],
    ) -> None:
        """家計の層ごとに、使う額の中で食料・衣料・自動車と燃料・ぜいたく品・町の資材を注文する
        （フェーズ3-2 の必需品・ぜいたく品・耐久消費財。economy/needs.py）。"""
        defs, config = ctx.defs, ctx.config
        settings = config.get("household")
        width = to_basis(config.get("market.band"))
        # 財ごとの消費税の率（計画経済の島は小売 ÷ 卸 − 1。家計の比べ・予算・指値は小売で行い、
        # 板寄せの指値だけ卸に直す。PL-60）
        taxes = planning.rates(island, config, defs.goods)
        dual = planning.is_dual(island)
        prices = island.economy.prices
        priority = config.get("market.household_priority")
        pi = inflation(island.economy)
        power_paid = island.scratch.get("household_power", {})
        needs_by_layer = layer_food_needs(island, ctx)
        persons = {n: h["persons"] for n, h in island.economy.households.items()}
        total_persons = sum(persons.values()) or 1
        foods = sorted(g for g, d in defs.goods.items() if "food" in d)
        nutritions = {g: to_milli(defs.goods[g]["food"]["nutrition"]) for g in foods}
        qualities = {g: defs.goods[g]["food"].get("quality", 0) for g in foods}
        # 質を足した栄養あたりの値段。計画経済の島は小売の値段で、運賃が財で違う（重さで数える）
        # 間は、どの島も税と運賃を足した家に届く値段で比べる（どちらの率も財で同じ間は、足しても
        # 比べは変わらない）
        by_weight = freight_rates.by_weight(config)
        values = {
            g: _compared_price(
                prices.get(g, 1),
                taxes[g] if dual or by_weight else 0,
                freight_on(rate, g) if by_weight else 0,
            )
            / (defs.goods[g]["food"]["nutrition"] * (1 + qualities[g]))
            for g in foods
        }
        clothing = needs.clothing_goods(defs, config)
        luxuries = needs.goods_of(defs, needs.LUXURY)
        plans = island.scratch.setdefault(needs.PLAN, {})
        # 計画経済（フェーズ3-4）: 売りに出ていない物を、売りに出ていれば買った量（行列と生産
        # 目標に使う）。売りに出ている物は、出した注文と、取り分で止まった分（食料は PL-65）で
        # 数える（_plan_record）
        desire: dict[str, int] | None = None
        if planning.is_planned(island, defs):
            desire = island.scratch.setdefault(planning.DESIRE, {})
        menu = FoodMenu(
            values=values,
            nutritions=nutritions,
            qualities=qualities,
            unit={
                g: prices.get(g, 1) * (BASIS + freight_on(rate, g) + taxes[g]) // BASIS
                for g in foods
            },
            limits={g: auction.band(prices.get(g, 1), width)[1] for g in foods},
            rate=rate,
            tax={g: taxes[g] for g in foods},
            elasticity=settings["food_elasticity"],
        )
        planned_of = {
            layer: ctx.formula("consumption")(island, layer, config, pi)
            for layer in sorted(island.economy.households)
        }
        all_planned = sum(planned_of.values()) or 1

        # 家計の前に並んだ買い注文（国の倉庫・施設の原料・商社）が取る分を除いた、家計に残る食料の
        # 売りの量（LB-20）。家計は残りを見て好みの献立を組み、残りのない物の分はほかの食料に移す
        # （主食が売り切れたら、店にある物を買う。見ずに頼むと、国の倉庫の備蓄の買い足しや工場に
        # 先を越された分だけ飢え、ほかの食料は売れ残った）
        # 引くのは、売りが足りないときに家計より先に約定する買いだけ。公定価格の財は割当の順位
        # （国営施設・国の倉庫の備蓄は配給より先）、ほかの財は指値で比べる。家計はふだん値段の
        # 1 割上まで出すので、それより高い指値か指値なしの買い、同じ指値で家計より優先順位の高い
        # 買い。低い指値（国の倉庫の備蓄の買い足しは平年の値段まで）は、売りが足りないと何も
        # 買えないので引かない
        official = planning.official(island) if planning.is_planned(island, defs) else {}
        traders_ = {f.id for f in trade.traders_of(island, config)} if official else set()

        def ahead(order: Order, party: Party, good: str) -> bool:
            if good in official:
                tier, _ = self._plan_tier(island, ctx, order, party, traders_)
                return tier > planning.HOUSEHOLDS
            if order.limit is None:
                return True
            top = menu.limits[good]
            return order.limit > top or (order.limit == top and order.priority > priority)

        left_for_households = {
            g: max(
                0,
                offered.get(g, 0)
                - sum(
                    o.quantity
                    for o, party in (books_by_good[g].buys if g in books_by_good else ())
                    if ahead(o, party, g)
                ),
            )
            for g in foods
        }
        hungry_settings = settings["hungry"]
        steps = hungry_settings["steps"]  # 食料の注文を分ける段（累積の割合。最後は 1）
        # MK-55: 好みの献立へ寄せるのを、使える額で全部買える所まで（飢えていない層は food_orders、
        # 2 版から飢えている層も hungry_food_orders）
        within = settings.get("food_within_budget", False)
        # LB-50 の 3 版: 資本家階級の食料の取り分を、次のターンの生産の段が電気代の前に残す額の見込
        # みに使うので残す（power.owners_keep_food が入のときだけ）
        keep_caps = bool(config.get("power.owners_keep_food"))
        # 飢えた家計の指値の上限（W-285）: 値幅の上端か、値引きでない売りを安い順に並べて、島の
        # 飢えた家計の献立の量の合計に届く所の値札の高いほう。値札を見て、要る分が買える所の値段
        # まで出す（物が足りず、島の外の商人のように値幅の上端より高く売る者しか残っていなくても、
        # お金のある家計は買える。払えない層は食費の限りで指値が下がる）。献立は指値に寄らないので
        # 先に数える（好みの重みは小売りの取り分けの前の使う額の所得で見る）
        hungry_want: dict[str, int] = {}
        for layer in sorted(island.economy.households):
            if not self._layer_hungry(island, config, layer):
                continue
            share = persons[layer] / total_persons
            income = needs.real_income(island, config, planned_of[layer], persons[layer])
            basket = hungry_basket(
                needs_by_layer.get(layer, 0),
                {g: int(left_for_households[g] * share) for g in foods},
                offered,
                replace(menu, prefs=food_prefs(defs, config, income)),
            )
            for g, q in basket.items():
                hungry_want[g] = hungry_want.get(g, 0) + q
        ceilings = {
            g: hungry_ceiling(
                menu.limits[g],
                [
                    (o.limit, o.quantity)
                    for o, party in (books_by_good[g].sells if g in books_by_good else ())
                    if o.limit is not None and not party.clearance
                ],
                hungry_want.get(g, 0),
            )
            for g in foods
        }
        for g, (_, tag) in ceilings.items():
            if tag is not None:  # 上限に使った値札（1-C の見張り）
                island.stats[f"market.{g}.hungry_tag"] = tag
        hungry_menu = replace(menu, limits={g: c for g, (c, _) in ceilings.items()})
        # 層の取り分の余りを次の層へ回す（W-279 の 2 回目、LB-49。household.food_share_pass、
        # 既定は切）: 1 人あたりの実質の使う額の高い層から順に献立を組み、食料の取り分のうち
        # 頼まなかった量を次の層の取り分に足す。暮らしの楽な層が好みで残した安い食べ物を、
        # 食費の限りで栄養あたりの値段の安い順に買う貧しい層が後で買える（現実の店でも、残った
        # 安い物はほかの人が買う）。どの層も自分の人数の割合の取り分は今までどおり持つので、
        # 品不足のときに減る層はない。切は今までどおり層の名前の順で、取り分は人数の割合だけ
        share_pass = settings.get("food_share_pass", False)
        from_savings = settings["food_from_savings"]
        layers = sorted(island.economy.households)
        if share_pass:
            layers.sort(
                key=lambda name: (
                    -needs.real_income(island, config, planned_of[name], persons[name]),
                    name,
                )
            )
        passed: dict[str, int] = {}  # 前の層が頼まなかった食料の取り分（W-279）
        # MK-54（W-355）・MK-56（W-359）: 市場経済の島で、飢えていない層が売りに出た量の取り分で
        # 止まって注文しなかった好みの食料（財 → 量）と、層が注文した食料の合計（飢えた層の段も
        # 含む）。数える財は、MK-54 が入なら売りに出ている食料の全部、入でなければ指値を欲しい量で
        # 決める売り（船で国の倉庫に届いた物 MK-56、商社と施設の売り MK-59）のある食料
        food_signal = food_unmet_signal_on(config) if desire is None else food_queue_on(config)
        priced: list[str] = []
        if desire is None:
            priced = [g for g in foods if priced_by_demand(config, books_by_good.get(g), True)]
        counted = [g for g in foods if offered.get(g, 0) > 0] if food_signal else priced
        food_more: dict[str, int] = {}
        food_ordered: dict[str, int] = {}
        for layer in layers:
            payer = Payer(household(layer))
            # 品物に付く小売りの代金（回7）を先に取り分け、残りで品物とサービスを買う
            keep = self._retail_keep(
                island, ctx, layer, planned_of[layer], taxes.get(retail.good_of(config), 0)
            )
            planned = planned_of[layer] - keep
            paid = power_paid.get(layer, 0)
            available = funds.available(island, payer)
            budget = max(0, min(planned - paid, available))
            reserve = min(keep, max(0, available - budget))
            if reserve > 0:
                funds.commit(island, payer, reserve)
                island.scratch.setdefault(retail.RESERVE, {})[layer] = reserve
                available -= reserve
            # 飢えて預金を崩す前の使う額（サービスとぜいたく品はこの中で使う）
            usual_budget = budget
            # 家計の支え合いで受け取った額（回7。賃金の段）は食べ物だけに使う（サービスと
            # ぜいたく品の使う額には足さない）
            received = island.scratch.get(SUPPORT, {}).get(layer, 0)
            if received > 0:
                budget = min(available, budget + received)
            # 飢えている家計（回3。前のターンに食べきれなかったか、回復にまだかかる蓄えがある）:
            # 預金を崩してでも食料を先に買い、ほかの層の分にも手を伸ばして値幅の上端を超えて
            # 買い上がる（お金のない家計から買えなくなる）
            state = island.economy.households[layer]
            hungry = self._layer_hungry(island, config, layer)
            if hungry:
                extra = part(
                    ledger.money(island, household(layer)), to_basis(hungry_settings["savings"])
                )
                budget = max(0, min(available, budget + extra))
            share = persons[layer] / total_persons
            need = needs_by_layer.get(layer, 0)
            caps = {g: int(left_for_households[g] * share) + passed.get(g, 0) for g in foods}
            if from_savings:  # 使う額で食べきれない月は、足りない分だけ預金を足す（LB-53）
                floor = food_floor(need, caps, offered, hungry_menu if hungry else menu, hungry)
                budget = max(budget, min(available, floor))
                # 小売りの割合（retail.SHARE）は、仕送りと預金で足した分も使う額に入れて数える。
                # 入れないと、足した食べ物の小売りの代金で割合が上限まで上がり、所得が戻った後も、
                # 品物・サービス・電気の予算がしばらく小さくなる（ネオン #10256）
                whole = island.scratch.get(retail.PLANNED, {})
                if layer in whole:
                    whole[layer] += budget - usual_budget
            island.scratch.setdefault("household_budget", {})[layer] = budget
            # 家計の画面の記録だけ（W-346）: 使う額の予定と、品物とサービスの予算
            stats = island.stats
            stats[HOUSEHOLDS_PLANNED] = stats.get(HOUSEHOLDS_PLANNED, 0) + planned_of[layer]
            stats[HOUSEHOLDS_BUDGET] = stats.get(HOUSEHOLDS_BUDGET, 0) + budget
            income = needs.real_income(island, config, planned, persons[layer])
            cap = needs.necessity_budget(config, planned, income)
            # 1. 衣料（必需品。持ち物、LB-44）: 傷んだ分と目安との差の一部を、真ん中の値段
            #    （needs.centre_price）から高いほど少なく買う曲線の段で、必需品の上限の衣料の分まで
            #    注文する（指値は値幅の上端まで）。食料の後に注文するが、食料の質を上げる予算からは
            #    先に引いておく
            wear: dict[str, list[tuple[int, int]]] = {}
            wear_budget = round_money(cap * settings["clothing"]["share"])
            for good in clothing:
                qty, full = needs.clothes_wanted(config, state, good)
                if qty <= 0:
                    continue
                if offered.get(good, 0) <= 0:
                    # 買いたい量は、衣料の分の予算で真ん中の値段で払える量まで（W-176 の車と同じ）
                    centre = needs.centre_price(island, config, good)
                    gross = BASIS + freight_on(rate, good) + taxes[good]
                    qty = min(qty, qty_for(wear_budget * BASIS // gross, centre))
                    _leave_out(island, WANTED, good, qty, GROUP_HOUSEHOLD)
                    if desire is not None:
                        desire[good] = desire.get(good, 0) + qty
                    continue
                spent = curves_cost(wear, rate, taxes)
                wear[good] = elastic_orders(
                    qty,
                    full,
                    needs.centre_price(island, config, good),
                    needs.elasticity_of(config, good),
                    settings["price_curve"],
                    auction.band(prices.get(good, 1), width),
                    max(0, wear_budget - spent),
                    freight_on(rate, good),
                    taxes[good],
                )
            wear_cost = curves_cost(wear, rate, taxes)
            # 2. 食料: 売りに出ている量を上限に、一番安く満たす献立から、必需品の上限に収まる分だけ
            #    好みの献立へ寄せる（好みは層の所得で変わる。LB-20）。値幅の上端を指値にする
            if keep_caps and layer == OWNERS:
                island.economy.ext[OWNERS_FOOD_CAPS] = {g: q for g, q in caps.items() if q > 0}
            food_budget = max(0, cap - paid - wear_cost) + received
            prefs = food_prefs(defs, config, income)
            layer_menu = replace(menu, prefs=prefs)
            if hungry:
                layer_menu = replace(hungry_menu, prefs=prefs)
                # 食費の限り（預金を崩す分を含む）で、今の値段の値幅の上端まで買い上がる。払えない
                # 段は払える値段まで下げる（W-285。前の「飢える前の値段」は使わない）。budget は
                # 取り置き済みのお金を除いた使えるお金までなので、払った分と取り置きは引いてある
                tiers = hungry_food_orders(
                    need,
                    caps,
                    offered,
                    layer_menu,
                    budget,
                    hungry_settings["steps"],
                    tuple(hungry_settings.get("reach_ratios", ())),
                    within,
                )
                state.pop(ANCHOR, None)
                food_budget = budget
                plan = {}
            else:
                tiers = []
                plan = food_orders(need, caps, layer_menu, food_budget, budget, within)
                if counted:
                    more = food_unmet(
                        need, caps, plan, counted, layer_menu, food_budget, budget, within
                    )
                    for good, qty in more.items():
                        food_more[good] = food_more.get(good, 0) + qty
            if food_signal:
                for good, qty in [(g, q) for g, (q, _) in plan.items()] + [
                    (g, q) for g, q, _ in tiers
                ]:
                    food_ordered[good] = food_ordered.get(good, 0) + qty
            wish = need
            if hungry and desire is None and layer == GENERAL:
                # 食べ物が買えずに畑に戻った働き手とその家族（modules/employment の back_to_fields）
                # も、食べ物が売りに出ていれば買って仕事に戻る（2026-11-02。みなが畑に戻ると市場で
                # 買いたい人がいなくなり、漁港も農場も建たないまま飢えが続いた）
                back = island.stats.get("labor.back_to_fields", 0) * jobless_family(defs, island)
                wish += to_milli(back * config.get("population.food_per_person"))
            # 売りに出ていない食料も、あれば買いたい量を記録する（作る施設があれば、採算の合う
            # 値段まで値段が上がって作り始める。_record）。買いたい量は、その財だけ要る量いっぱい
            # 売りに出ていたとしたとき（ほかは今の売りの量のまま）に同じ式で出す注文の量にする
            # （売りに出たときの注文と同じ式なので、ずれない。LB-20。前はどの財もたっぷりある
            # 献立で数え、売りに出たときの注文と数百倍ずれた）。計画経済の島は、同じ量を行列と生産
            # 目標に数える
            if wish > 0:
                for good in foods:
                    if offered.get(good, 0) > 0:
                        continue
                    enough = -(-wish * QUANTITY_SCALE // nutritions[good])
                    maybe = food_orders(
                        wish, {**caps, good: enough}, layer_menu, food_budget, budget, within
                    )
                    qty = maybe.get(good, (0, 0))[0]
                    if qty <= 0:
                        continue
                    _leave_out(island, WANTED, good, qty, GROUP_HOUSEHOLD)
                    if desire is not None:
                        desire[good] = desire.get(good, 0) + qty
            food_cost = sum(
                gross_cost(lim, q, freight_on(rate, g), taxes[g]) for g, (q, lim) in plan.items()
            )
            if tiers:  # 飢えた家計は食費を先に取る（食料に使い切らなかった分は預金に残る）
                food_cost = min(budget, _hungry_cost(tiers, layer_menu))
                # 財ごとに段を1つの取り置き（curve_cost）で出す（Party.pool。どの値段で約定しても
                # 払いはその中に収まる。段ごとに取り置くと食費の限りを超える）
                by_good: dict[str, list[tuple[int, int]]] = {}
                for good, qty, limit in tiers:
                    by_good.setdefault(good, []).append((qty, limit))
                for good, curve in sorted(by_good.items()):
                    self._household_curve(
                        island,
                        books_by_good,
                        good,
                        sorted(curve, key=lambda o: -o[1]),
                        freight_on(rate, good),
                        taxes[good],
                        layer,
                        priority,
                    )
            left = budget - food_cost
            if wear_cost > left and wear_cost > 0:
                wear = {
                    g: [(q * max(0, left) // wear_cost, lim) for q, lim in t]
                    for g, t in wear.items()
                }
                wear_cost = curves_cost(wear, rate, taxes)
            for good, (qty, limit) in sorted(plan.items()):
                freight, tax = freight_on(rate, good), taxes[good]
                self._household_food(
                    island, books_by_good, good, qty, limit, freight, tax, layer, priority, steps
                )
            for good, curve in sorted(wear.items()):
                freight, tax = freight_on(rate, good), taxes[good]
                self._household_curve(
                    island, books_by_good, good, curve, freight, tax, layer, priority
                )
            # 3. 必需品の残りのうち、所得に応じた割合をサービスに使う（バランス調整）。食料が
            #    足りないとき（売りに出ている量で足りないか、前のターンに食べきれなかったとき）は、
            #    食料に使うつもりだった額のうち足りない割合の分を、ほかに使わず手元に残す（飢えて
            #    いる人は外食や娯楽より食べ物を探す）。飢えている層も、サービスとぜいたく品は
            #    預金を崩す前の使う額から、買いたい食料をふだんの指値（値幅の上端）で買った額を
            #    引いた残りで買う（買い上がる段の指値で取り置いた額を引くと、層の中の少しの人が
            #    飢えただけで、層の全員がそのターンにサービスもぜいたく品も買わなくなった）
            basket: dict[str, int] = {}
            for good, qty, _ in tiers:
                basket[good] = basket.get(good, 0) + qty
            basket = basket if tiers else {g: q for g, (q, _) in plan.items()}
            if share_pass:  # 頼まなかった取り分（前の層から回ってきた分を含む）を次の層へ
                passed = {g: max(0, caps[g] - basket.get(g, 0)) for g in foods}
            fed = sum(q * nutritions[g] // QUANTITY_SCALE for g, q in basket.items())
            # 飢えの知らせ（人口の段が「お金がないのか、物がないのか」を見分けるのに使う）:
            # 要る栄養、注文した栄養、売りに出ていた栄養（この層の取り分）、食費、使えるお金
            island.scratch.setdefault(FOOD_ORDERS, {})[layer] = {
                "need": need,
                "ordered": fed,
                "offered": sum(caps[g] * nutritions[g] // QUANTITY_SCALE for g in foods),
                "cost": food_cost,
                "budget": budget,
            }
            short = fac.FULL - min(fac.ratio(fed, need), state.get(FED, fac.FULL))
            food_usual = sum(
                gross_cost(menu.limits[g], q, freight_on(rate, g), taxes[g])
                for g, q in basket.items()
            )
            usual_food_budget = max(0, cap - paid - wear_cost)
            hold = max(0, usual_food_budget - food_usual) * short // fac.FULL
            # 支え合いで受け取った額で買った分は、ふだんの使う額から引かない
            rest = max(0, usual_budget - max(0, food_usual - received) - wear_cost - hold)
            rest = min(rest, funds.available(island, payer))  # 食料の取り置きの残りまで
            rest -= self._service_buys(
                island,
                ctx,
                books_by_good,
                layer,
                rest,
                income,
                taxes,
                offered,
            )
            # 4. 残りの決めた割合を、自動車の燃料、自動車、ぜいたく品の順に使う
            spend = round_money(rest * settings["consumer_goods_share"])
            spend -= self._car_orders(
                island,
                ctx,
                books_by_good,
                layer,
                persons[layer],
                income,
                spend,
                rate,
                taxes,
                offered,
                plans,
                (planned, all_planned),
            )
            # 5. ぜいたく品: 売りに出ている物の間で重みで割り振り（needs.split）、いつもの値段の
            #    倍率の段に分けて注文する（それより高ければ買わずに預金に残す。品切れで値段が跳ね
            #    上がり続けない）。売りに出ていない物は、目安の量を買いたい量として記録する
            open_goods = [g for g in luxuries if offered.get(g, 0) > 0]
            for good in luxuries:
                if good not in open_goods:
                    qty = to_milli(persons[layer] * needs.target_of(config, good))
                    if qty > 0:
                        _leave_out(island, WANTED, good, qty, GROUP_HOUSEHOLD)
                        if desire is not None:
                            desire[good] = desire.get(good, 0) + qty
            # 売りに出ている量で買える額（使う額の割合の分）を超える分は、ほかの物に回す
            tiers = settings["consumer_goods_tiers"]
            low = settings["consumer_goods_low_tiers"]
            usual = {
                g: usual_price(island, g, settings["usual_price_turns"], settings["reprice_turns"])
                for g in open_goods
            }
            caps = {
                g: gross_cost(
                    scale_price(usual[g], max(tiers)),
                    layer_share(offered[g], planned, all_planned),
                    freight_on(rate, g),
                    taxes[g],
                )
                for g in open_goods
            }
            weights = needs.weights_of(config, open_goods)
            portions = needs.split(max(0, spend), weights, caps)
            # 上限に届いてほかの物に回した分は、買えなかった量として記録する（ほかのぜいたく品に
            # 回すと品切れの合図が消え、値段も上がらず、消費財の工場が増えなかった）
            total = sum(weights.values())
            for good in open_goods:
                ideal = max(0, spend) * weights[good] / total if total > 0 else 0
                extra = int(ideal) - portions[good]
                if extra > 0:
                    top = scale_price(usual[good], max(tiers))
                    gross = BASIS + freight_on(rate, good) + taxes[good]
                    qty = qty_for(extra * BASIS // gross, top)
                    _leave_out(island, UNPLACED, good, qty, GROUP_HOUSEHOLD)
            for good in open_goods:
                price = usual[good]
                now = prices.get(good, 0)
                portion = portions[good]
                freight, tax = freight_on(rate, good), taxes[good]
                for qty, limit in consumer_tiers(portion, price, tiers, freight, tax, now, low):
                    self._household_buy(
                        island, books_by_good, good, qty, limit, freight, tax, layer, priority
                    )
        held_back = {g: food_more[g] for g in priced if g in food_more}
        if held_back:
            island.scratch[FOOD_HELD_BACK] = held_back
        if food_signal:
            self._food_unplaced(
                island,
                menu,
                food_more,
                food_ordered,
                left_for_households,
                priced=desire is None,
            )
        self._housing_orders(island, ctx, books_by_good, rate, offered)

    @staticmethod
    def _food_unplaced(
        island: IslandState,
        menu: FoodMenu,
        more: dict[str, int],
        ordered: dict[str, int],
        left: dict[str, int],
        priced: bool = True,
    ) -> None:
        """飢えていない層が取り分で止まって注文しなかった好みの食料 more のうち、家計に残る売りの量
        left のほかの層の使い残しで埋まらない分を、買えなかった量（scratch の UNPLACED）に足す
        （MK-54・W-355）。

        家計は売りに出た量の取り分までしか食料を注文せず、残りをほかの食料（多くは安い主食の穀物）に
        回すので、加工食品や肉が足りなくても買えなかった量が 0 のまま、売り手は値上げしなかった。
        値段が上がらないと、食品工場の払える原料の値段（産出物の値段で決まる）も上がらず、穀物が
        足りないときに工場だけが買えずに止まった（公開の世界の島 2、T308〜T319）。消費財の上限で
        ほかの物に回した分と同じく、買えなかった量として値段の見直し・売れ行きの見込み・品不足の
        合図に数える。注文していれば付けた指値（値幅の上端）は、売り手の値上げの上限に足し、ほかの層
        の使い残しの量は、売れ残りを売れたとみるかの見極め（held_back_buys_leftover）に残す。
        計画経済の島（priced が偽。PL-65）は、公定価格が売り切れで動かないので、この 2 つを残さず、
        行列・需要・買えなかった量にだけ数える。"""
        limits = island.scratch.setdefault(FOOD_UNPLACED_LIMIT, {})
        spares = island.scratch.setdefault(FOOD_UNPLACED_SPARE, {})
        for good, qty in sorted(more.items()):
            spare = max(0, left.get(good, 0) - ordered.get(good, 0))
            extra = qty - spare
            if extra <= 0:
                continue
            _leave_out(island, UNPLACED, good, extra, GROUP_HOUSEHOLD)
            if priced:
                limits[good] = max(limits.get(good, 0), menu.limits[good])
                spares[good] = spare
            island.stats[f"market.{good}.food_unmet"] = extra

    def _service_buys(
        self,
        island: IslandState,
        ctx: StageContext,
        books_by_good: dict[str, Book],
        layer: str,
        rest: int,
        income: float,
        taxes: int | Mapping[str, int],
        offered: dict[str, int],
    ) -> int:
        """家計の層 layer が、必需品の残り rest のうち所得に応じた割合（economy/services.py の
        budget_share）でサービスを注文し、注文に取り置いた額を返す。ぜいたく品と同じく、いつもの値段の
        倍率の段に分けて注文し、売りに出ている量を全部買える額を超える分は買えなかった量として記録する
        （運賃はかからない）。ぜいたく品と違って層ごとの取り分に分けない（ほかに回す物がないので、
        所得の高い層の分が取り分を超えて「買えなかった量」になり、売れ残りがあるのに品切れの合図が
        出て、人を雇いすぎた）。売りに出ていなければ、買いたい量だけ記録する。"""
        config = ctx.config
        good = services.good_of(config)
        settings = config.get("household")
        amount = round_money(rest * services.budget_share(config, income))
        if amount <= 0 or good not in ctx.defs.goods:
            return 0
        tax = per_good(taxes)[good]
        usual = usual_price(island, good, settings["usual_price_turns"], settings["reprice_turns"])
        tiers = settings["consumer_goods_tiers"]
        top = scale_price(usual, max(tiers))
        if offered.get(good, 0) <= 0:
            qty = qty_for(amount * BASIS // (BASIS + tax), usual)
            _leave_out(island, WANTED, good, qty, GROUP_HOUSEHOLD)
            if planning.is_planned(island, ctx.defs):
                desire = island.scratch.setdefault(planning.DESIRE, {})
                desire[good] = desire.get(good, 0) + qty
            return 0
        cap = gross_cost(top, offered[good], 0, tax)
        portion = min(amount, cap)
        if amount > portion:
            qty = qty_for((amount - portion) * BASIS // (BASIS + tax), top)
            _leave_out(island, UNPLACED, good, qty, GROUP_HOUSEHOLD)
        now = island.economy.prices.get(good, 0)
        priority = config.get("market.household_priority")
        payer = Payer(household(layer))
        before = funds.available(island, payer)
        low = settings["consumer_goods_low_tiers"]
        for qty, limit in consumer_tiers(portion, usual, tiers, 0, tax, now, low):
            self._household_buy(island, books_by_good, good, qty, limit, 0, tax, layer, priority)
        return max(0, before - funds.available(island, payer))

    def _services_orders(
        self,
        island: IslandState,
        ctx: StageContext,
        books_by_good: dict[str, Book],
        official: dict[str, int],
    ) -> None:
        """商業・サービス業が、雇った人が出せるサービスを在庫に置き、希望価格（ほかの施設と同じく、
        売れ残れば下げ、売り切れて買えなかった人がいれば上げる。_update_prices）を指値に売る（計画経済の
        島は公定価格。運賃はかからない）。売れ残った分はそのターンのうちに消えるので、変動費の下限は
        付けない（雇った人の賃金はもう払ってある。人数は売上に合わせて services.plan で減らす）。"""
        defs, config = ctx.defs, ctx.config
        if not services.produce(island, config, defs, ctx.turn):
            return
        f = services.facility_of(island, config)
        assert f is not None
        good = services.good_of(config)
        payer = payer_of(defs, config, f)
        seller = Party(
            FACILITY, facility_entity(f.id), Payer(entity_of(config, f), payer.item), 0, 0, f
        )
        price = island.economy.prices.get(good, 1)
        low, high = auction.band(price, to_basis(config.get("market.band")))
        ask = max(low, min(high, f.economy.get("ask", {}).get(good, price)))
        limit = 0 if good in official else ask
        self._add(books_by_good, good, "sell", Order(stock.total(f.stock, good), limit), seller)

    @staticmethod
    def _services_unmet(
        island: IslandState,
        config: GameConfig,
        books_by_good: dict[str, Book],
        results: dict[str, auction.Result],
    ) -> int:
        """約定した値段でも買いたかったのに買えなかったサービスの量（その値段以上の指値の注文の
        買えなかった分と、売りに出ている量を超えて注文しなかった分。売りに出ていなければ買いたい量）。
        約定した値段より安い段の注文は数えない（その値段では買う気のなかった分で、数えると人を雇い
        すぎて値段が賃金まで下がった）。"""
        good = services.good_of(config)
        result = results.get(good)
        if result is None:  # 売りに出ていなかった（買いたい量だけ記録した）
            return island.scratch.get(WANTED, {}).get(good, 0)
        book = books_by_good[good]
        unfilled = sum(
            order.quantity - result.bought[i]
            for i, (order, _) in enumerate(book.buys)
            if auction.buy_limit(order, result.high) >= result.price
        )
        return unfilled + island.scratch.get(UNPLACED, {}).get(good, 0)

    def _car_orders(
        self,
        island: IslandState,
        ctx: StageContext,
        books_by_good: dict[str, Book],
        layer: str,
        persons: int,
        income: float,
        spend: int,
        rate: int,
        taxes: int | Mapping[str, int],
        offered: dict[str, int],
        plans: dict[str, Any],
        portion: tuple[int, int],
    ) -> int:
        """層の自動車の燃料と自動車の注文（economy/needs.py）。取り置いた額（注文した額）を返す。

        燃料は持っている車の分を、いつもの値段の一番上の段（household.consumer_goods_tiers）と値幅の
        上端の安い方まで（値幅の上端で買い続けると、品薄の島で燃料の値段が際限なく上がった）、
        自動車は買いたい台数を、ぜいたく品の予算の household.cars.share までで、いつもの値段の
        倍率の段で買う。売りに出ていなければ、買いたい量だけ記録する。売りに出ている台数のうち、
        この層の分（使う額の割合 portion で分ける）を超える分は注文せず、買えなかった量として記録
        する（売りに出ていない車にお金を取り置くと、その分がぜいたく品に回らずに預金に残った）。"""
        config = ctx.config
        settings = config.get("household")
        prices = island.economy.prices
        width = to_basis(config.get("market.band"))
        priority = config.get("market.household_priority")
        car = settings["cars"]["good"]
        taxes = per_good(taxes)
        owned = needs.cars_owned(island, layer)
        desired = needs.desired_cars(config, layer, persons, income)
        fuel = needs.car_fuel(config, owned)
        plans[layer] = {"desired": desired, "fuel": fuel}
        used = 0
        for good, qty in sorted(fuel.items()):
            if qty <= 0:
                continue
            if offered.get(good, 0) <= 0:
                _leave_out(island, WANTED, good, qty, GROUP_HOUSEHOLD)
                continue
            usual = usual_price(
                island, good, settings["usual_price_turns"], settings["reprice_turns"]
            )
            limit = min(
                auction.band(prices.get(good, 1), width)[1],
                scale_price(usual, max(settings["consumer_goods_tiers"])),
            )
            freight, tax = freight_on(rate, good), taxes[good]
            cost = gross_cost(limit, qty, freight, tax)
            if cost > spend - used:
                qty = qty * max(0, spend - used) // cost if cost > 0 else 0
                cost = gross_cost(limit, qty, freight, tax)
            if qty > 0:
                self._household_buy(
                    island, books_by_good, good, qty, limit, freight, tax, layer, priority
                )
                used += cost
        want = needs.cars_wanted(config, owned, desired)
        # 欲しい量に数えるのは払える台数まで（ぜいたく品の予算の cars.share で、いつもの値段の一番
        # 上の段で買える台数。2026-11-01 の価格の決まり方の直し 第2弾、W-176。前は払えない台数も
        # 買えなかった量に数え、売り手が品不足と見て値上げし、買える人がいないまま取引が止まった）
        price = usual_price(island, car, settings["usual_price_turns"], settings["reprice_turns"])
        room = min(round_money((spend - used) * settings["cars"]["share"]), spend - used)
        top = scale_price(price, max(settings["consumer_goods_tiers"]))
        freight, tax = freight_on(rate, car), taxes.get(car, island.policy.consumption_tax)
        one = gross_cost(top, QUANTITY_SCALE, freight, tax)
        if one > 0:
            want = min(want, max(0, room) * QUANTITY_SCALE // one)
        if want <= 0:
            return used
        if offered.get(car, 0) <= 0:
            _leave_out(island, WANTED, car, want, GROUP_HOUSEHOLD)
            return used
        part_of, whole = portion
        # 切り上げる（切り捨てると、売りに出た車が層の数より少ないときにどの層も注文せず、最後の
        # 1台の端数が売れないまま「売りも買いもあるのに取引が成り立たない」が続いた。W-186 回2）
        mine = -(-offered[car] * part_of // max(1, whole))
        extra = min(want, offered[car]) - min(want, mine)
        if extra > 0:
            _leave_out(island, UNPLACED, car, extra, GROUP_HOUSEHOLD)
        want = min(want, mine)
        if want <= 0:
            return used
        room = min(room, gross_cost(top, want, freight, tax))
        bought = 0
        for qty, limit in consumer_tiers(
            room,
            price,
            settings["consumer_goods_tiers"],
            freight,
            tax,
            prices.get(car, 0),
            settings["consumer_goods_low_tiers"],
        ):
            qty = min(qty, want - bought)
            if qty <= 0:
                break
            self._household_buy(
                island, books_by_good, car, qty, limit, freight, tax, layer, priority
            )
            bought += qty
            used += gross_cost(limit, qty, freight, tax)
        return used

    def _household_buy(
        self,
        island: IslandState,
        books_by_good: dict[str, Book],
        good: str,
        qty: int,
        limit: int,
        rate: int,
        tax: int,
        layer: str,
        priority: int,
    ) -> None:
        payer = Payer(household(layer))
        qty, cost = self._within_money(funds.available(island, payer), qty, limit, rate, tax)
        if qty <= 0:
            return
        party = Party(HOUSEHOLD, household(layer), payer, rate, tax, layer=layer)
        party.reserved = cost
        funds.commit(island, payer, cost)
        self._add(books_by_good, good, "buy", Order(qty, limit, priority), party)

    def _household_curve(
        self,
        island: IslandState,
        books_by_good: dict[str, Book],
        good: str,
        orders: list[tuple[int, int]],
        rate: int,
        tax: int,
        layer: str,
        priority: int,
    ) -> None:
        """値段の曲線の段の注文（elastic_orders）を出す。どの値段で約定しても払う額は curve_cost を
        超えないので、取り置きはその額の1つにして最初の段が持ち、どの段の払いもそこから引く
        （Party.pool。_household_food と同じ）。取り置けるお金が足りなければ、どの段も同じ割合で
        減らす。"""
        payer = Payer(household(layer))
        cost = curve_cost(orders, rate, tax)
        money = funds.available(island, payer)
        if cost > money:
            orders = [(q * money // cost, lim) for q, lim in orders] if cost > 0 else []
            cost = curve_cost(orders, rate, tax)
        pool = None
        for qty, limit in orders:
            if qty <= 0:
                continue
            party = Party(HOUSEHOLD, household(layer), payer, rate, tax, layer=layer)
            if pool is None:
                pool = party
                party.reserved = cost
                funds.commit(island, payer, cost)
            else:
                party.pool = pool
            self._add(books_by_good, good, "buy", Order(qty, limit, priority), party)

    def _household_food(
        self,
        island: IslandState,
        books_by_good: dict[str, Book],
        good: str,
        qty: int,
        limit: int,
        rate: int,
        tax: int,
        layer: str,
        priority: int,
        steps: list[float],
    ) -> None:
        """飢えていない家計の食料の買い。要る量を累積の割合 steps の段に分け、段 F までの量の指値を
        limit ÷ F にする（値段が上がれば、同じ食費で買える分まで減らして買う）。値幅をなくした
        （2026-10-20 セビーリャさんの決定）ので、品不足の食料は、家計がこの指値で買える量と売りの
        量が釣り合う値段まで上がる。

        どの値段で約定しても、払う額は qty × limit を超えない（段 F までの量 × limit ÷ F）。そこで
        取り置きは今までどおり qty × limit の1つにして最初の段が持ち、どの段の払いもそこから引く
        （Party.pool）。段ごとに取り置くと、所得の少ない家計は食費が足りず量を減らしていた。"""
        payer = Payer(household(layer))
        qty, cost = self._within_money(funds.available(island, payer), qty, limit, rate, tax)
        if qty <= 0:
            return
        pool = None
        placed = 0
        for upto in steps:
            amount = round_money(qty * upto) - placed
            if amount <= 0:
                continue
            placed += amount
            party = Party(HOUSEHOLD, household(layer), payer, rate, tax, layer=layer)
            if pool is None:
                pool = party
                party.reserved = cost
                funds.commit(island, payer, cost)
            else:
                party.pool = pool
            order = Order(amount, max(limit, int(limit / upto)), priority)
            self._add(books_by_good, good, "buy", order, party)

    @staticmethod
    def _within_money(money: int, qty: int, limit: int, rate: int, tax: int) -> tuple[int, int]:
        """qty を limit で買う注文を、取り置けるお金 money に収めた（量, 取り置く額）。"""
        if qty <= 0:
            return 0, 0
        cost = gross_cost(limit, qty, rate, tax)
        if cost > money:
            qty = qty * money // cost
            cost = gross_cost(limit, qty, rate, tax)
            if cost > money:
                # 切り捨ての誤差で取り置けるお金を超えたら、お金で買える量までにする（回4。
                # 失業者の層の買い物が、わずかに足りずにターンごと止まった）
                qty = min(qty, qty_for(money * BASIS // (BASIS + rate + tax), limit))
                cost = gross_cost(limit, qty, rate, tax)
        return qty, cost

    def _housing_orders(
        self,
        island: IslandState,
        ctx: StageContext,
        books_by_good: dict[str, Book],
        rate: int,
        offered: dict[str, int],
    ) -> None:
        """町の床を足す資材を家計の層が買う。傷んだ家の手入れの資材（economy.housing["repair"]）は
        預金から先に、人手の足りない所の町が育つ資材（都市の発展の段が決めた want。一般の層）と、
        望む広さに足りない層の住み替えの資材（move。層ごと）は、代金の housing.ltv を住宅ローンで
        借りて買う（回3・W-201）。預金から出すのは、手入れと頭金を合わせて層の預金の
        household.housing_share まで。売りに出ている量までしか注文しない（ない物の手入れにお金を
        取り置いて、育つ分が買えなくならない）。買い手の間では、資材の在庫に足りない分を一般の層の
        手入れ、一般の層の育つ分、層の住み替えの順に割り当てる。"""
        housing = island.economy.housing
        want = housing.get("want", {})
        repair = housing.get("repair", {})
        move = housing.get("move", {})
        if not want and not repair and not move:
            return
        config = ctx.config
        width = to_basis(config.get("market.band"))
        held = housing.setdefault("stock", {})
        goods = set(want) | set(repair) | {g for wanted in move.values() for g in wanted}
        left: dict[str, int] = {}  # まだ買い手に割り当てていない、足りない量
        for good in sorted(goods):
            asked = want.get(good, 0) + repair.get(good, 0)
            asked += sum(wanted.get(good, 0) for wanted in move.values())
            left[good] = min(max(0, asked - stock.total(held, good)), offered.get(good, 0))
        highs = {g: auction.band(island.economy.prices.get(g, 1), width)[1] for g in goods}
        layers = sorted(set(move) | {GENERAL}, key=lambda n: (n != GENERAL, n))
        drawn: dict[str, tuple[int, list[tuple[Party, int]]]] = {}
        for layer in layers:
            if layer not in island.economy.households:
                continue
            fix: dict[str, tuple[int, int]] = {}
            grow: dict[str, tuple[int, int]] = {}
            for good in sorted(goods):
                mend = min(left[good], repair.get(good, 0)) if layer == GENERAL else 0
                left[good] -= mend
                own = move.get(layer, {}).get(good, 0)
                if layer == GENERAL:
                    own += want.get(good, 0)
                more = min(left[good], own)
                left[good] -= more
                if mend > 0:
                    fix[good] = (mend, highs[good])
                if more > 0:
                    grow[good] = (more, highs[good])
            if fix or grow:
                bought = self._layer_housing_orders(
                    island, ctx, books_by_good, rate, layer, fix, grow
                )
                if bought:
                    drawn[layer] = bought
        if drawn:
            island.scratch[MORTGAGE_DRAWN] = drawn

    def _layer_housing_orders(
        self,
        island: IslandState,
        ctx: StageContext,
        books_by_good: dict[str, Book],
        rate: int,
        layer: str,
        fix: dict[str, tuple[int, int]],
        grow: dict[str, tuple[int, int]],
    ) -> tuple[int, list[tuple[Party, int]]] | None:
        """層 layer の手入れ（fix）と床を足す（grow）資材の注文を出す。{財: (量, 指値)}。借りた住宅
        ローンの額と床を足す注文を返す（借りなければ None）。"""
        config = ctx.config
        payer = Payer(household(layer))
        share = to_basis(config.get("household.housing_share"))
        cash = part(ledger.money(island, payer.entity), share)
        cash = min(cash, funds.available(island, payer))
        fix_cost = self._plan_cost(fix, rate, 0)
        if fix_cost > cash and fix_cost > 0:
            fix = {g: (q * cash // fix_cost, lim) for g, (q, lim) in fix.items()}
        cash -= min(cash, fix_cost)
        grow_cost = self._plan_cost(grow, rate, 0)
        ltv = config.get("housing.ltv")
        loan = 0
        if grow_cost > 0:
            limit = min(ltv * grow_cost, cash * ltv / (1 - ltv))
            loan = self._draw_mortgage(island, ctx, layer, int(limit))
        budget = cash + loan
        if grow_cost > budget:
            grow = {g: (q * budget // grow_cost, lim) for g, (q, lim) in grow.items()}
        priority = config.get("market.household_priority")
        growing = []
        for plan, is_growth in ((fix, False), (grow, True)):
            for good, (qty, limit) in sorted(plan.items()):
                # 予算で割り戻した量でも、代金と運賃の丸めで使えるお金を少し超えることがある
                room = funds.available(island, payer)
                freight = freight_on(rate, good)
                cost = gross_cost(limit, qty, freight, 0)
                if cost > room:
                    qty = qty * max(0, room) // cost
                    while qty > 0 and gross_cost(limit, qty, freight, 0) > room:
                        qty -= 1
                if qty <= 0:
                    continue
                party = Party(HOUSEHOLD, household(layer), payer, freight, 0, layer="housing")
                party.reserved = gross_cost(limit, qty, freight, 0)
                funds.commit(island, payer, party.reserved)
                self._add(books_by_good, good, "buy", Order(qty, limit, priority), party)
                if is_growth:
                    growing.append((party, party.reserved))
        return (loan, growing) if loan else None

    @staticmethod
    def _draw_mortgage(island: IslandState, ctx: StageContext, layer: str, amount: int) -> int:
        """層 layer が amount まで住宅ローンを借りる（金利の低い銀行から、自己資本比率の規制の残り
        まで）。毎ターンの返済（利子 ＋ 元金）は、層の直近の所得の平均の housing.dti まで。借りた額
        を返す。"""
        config = ctx.config
        borrower = household(layer)
        incomes = island.economy.households.get(layer, {}).get("income") or []
        if amount <= 0 or not incomes:
            return 0
        income = sum(incomes) / len(incomes)
        room = config.get("housing.dti") * income - banks.debt_service(island, borrower, ctx.turn)
        term = config.get("housing.mortgage_turns")
        rate_of = ctx.formula("loan_rate")
        offers = sorted(
            (rate_of(island, ctx, bank, borrower), bank)
            for bank in banks.active_banks(island)
            if banks.labor_ratio(island, config, ctx.defs, bank) > 0
            and not banks.lending_stopped(island, bank, ctx.turn)
        )
        drawn = 0
        for rate, bank in offers:
            per_unit = rate / BASIS / YEAR + 1 / term  # 1 借りたときの毎ターンの返済
            piece = min(
                amount - drawn,
                int(room / per_unit),
                banks.capital_room(island, config, bank, ctx.turn),
            )
            if piece <= 0:
                continue
            banks.lend(island, bank, borrower, piece, banks.MORTGAGE, term, ctx.turn, rate)
            drawn += piece
            room -= piece * per_unit
            if drawn >= amount:
                break
        return drawn

    @staticmethod
    def _settle_mortgage(island: IslandState, ctx: StageContext) -> None:
        """約定の後、床を足す資材に払った額の housing.ltv を超えて借りた分を、すぐ返す（借りたお金が
        預金に残って消費に回らないように。回3）。層ごとに。"""
        drawn_by_layer = island.scratch.pop(MORTGAGE_DRAWN, {})
        stats = island.stats
        for layer, (drawn, spent) in sorted(drawn_by_layer.items()):
            if drawn <= 0:
                continue
            keep = min(drawn, int(spent * ctx.config.get("housing.ltv")))
            extra = drawn - keep
            borrower = household(layer)
            loans = sorted(banks.loans_by_borrower(island, borrower), key=lambda x: -x.id)
            for loan in loans:
                if extra <= 0:
                    break
                if loan.purpose != banks.MORTGAGE:
                    continue
                back = min(extra, banks.outstanding(island, loan), ledger.money(island, borrower))
                banks.repay(island, loan, back)
                loan.principal -= min(loan.principal, back)
                extra -= back
            stats["loans.mortgage_new"] = stats.get("loans.mortgage_new", 0) + drawn - max(0, extra)

    def _subsistence_orders(
        self, island: IslandState, ctx: StageContext, books_by_good: dict[str, Book]
    ) -> None:
        """自給の農家の余りの売り（PO-63。population.subsistence_sales）。

        村の自給の農家は、食べる分と食べ物以外の最低限を買うお金の分だけ穀物を作り
        （modules/population の subsistence_offer）、一般の層の家計として、前の値段の値幅の下端で
        売りに出す（値段を受け入れる売り手。会議 #3309・#3324）。売れ残った分は作らなかったことに
        する（持ち越さない）。代金は一般の層の所得。運賃は払わない（自分で近くの市場へ運ぶ）。"""
        qty = subsistence_offer(ctx.defs, ctx.config, island)
        if qty <= 0:
            return
        good = subsistence_good(ctx.defs)
        reference = island.economy.prices.get(good, 1)
        low, _ = auction.band(reference, to_basis(ctx.config.get("market.band")))
        party = Party(SUBSISTENCE, household(GENERAL), Payer(household(GENERAL)), layer=GENERAL)
        self._add(books_by_good, good, "sell", Order(qty, low), party)
        island.stats["subsistence.offered"] = from_milli(qty)

    def _warehouse_orders(
        self, island: IslandState, ctx: StageContext, books_by_good: dict[str, Book]
    ) -> None:
        """命令 warehouse_trade で並べた国の倉庫の売り買い（このターンだけ）と、船で届いた腐る物と
        契約で「市場に出す」と決めた物の売り（売り切れるまで毎ターン）。売りは合わせて倉庫にある量
        まで。国が自分で決めた、島の値段より安い売りは、市場に出す荷からも出す（FS-32）。"""
        orders = island.economy.ext.pop("warehouse_orders", [])
        offered: dict[str, int] = {}
        # 命令の注文（財, 売り買い, 命令の量, 出した注文, 量を削ったわけ, 軍の買い入れか, 軍の買い
        # 手）。結果をログに出す（軍の買い入れは軍の状態にも書く）。軍の注文は、板寄せの直前に指値と
        # 量を直して作り直す事があるので（_raise_army_bids）、結果を買い手で探す
        placed: list[tuple[str, str, int, Order | None, str, bool, Party | None]] = []
        army: dict[int, tuple[int, int | None, Payer]] = {}

        def sell(
            good: str, qty: int, limit: int | None, layer: str | None = None, priority: int = 0
        ) -> Order | None:
            qty = min(qty, stock.total(island.warehouse, good) - offered.get(good, 0))
            if qty <= 0:
                return None
            offered[good] = offered.get(good, 0) + qty
            party = Party(STORE, ledger.GOV, Payer(ledger.GOV, WAREHOUSE), layer=layer)
            order = Order(qty, limit, priority)
            self._add(books_by_good, good, "sell", order, party)
            return order

        def sell_own(
            good: str, qty: int, room: int, limit: int | None, priority: int = 0
        ) -> Order | None:
            """国が自分で値段を決めた売り（命令の売り・決まった売り FS-28・備蓄の放出 FS-29）を、
            qty まで並べる。room は、ほかの売りに出した後の、倉庫から出せる残り。足りない分は、
            指値が島の今の値段より安い（または無い）ときだけ、市場に出す傷まない荷から出し、その
            分だけ島の値段での売りを減らす（同じ荷を 2 回出さない。FS-32）。島の値段以上なら、先に
            売れるのは市場に出す荷のほうなので、残りだけを出す。"""
            room = max(0, room)
            landed = island.scratch.get(MARKET_SELLS, {}).get(good)
            durable = ctx.defs.goods[good].get("shelf_life") is None
            if landed is not None and durable and (not limit or limit < (landed.limit or 0)):
                room += self._shrink_landed(island, books_by_good, offered, good, qty - room)
            return sell(good, min(qty, room), limit or None, priority=priority)

        for good, qty in sorted(trade.to_market(island).items()):
            # 傷みやすい物は指値なしで出し（MK-56 が入なら、板寄せの直前に _landed_asks が欲しい量を
            # 見て指値を付ける）、契約で「市場に出す」と決めた物と閉じた施設から引き取った物は島の
            # 値段で売りに出す（値崩れさせずに、売れるだけ毎ターン出す）
            perishable = ctx.defs.goods[good].get("shelf_life")
            order = sell(
                good, qty, None if perishable else island.economy.prices.get(good), IMPORTED
            )
            if order is not None:
                # 決まった買いとの差し引き（_standing_orders）が縮められるよう、注文を覚えておく
                island.scratch.setdefault(MARKET_SELLS, {})[good] = order
        for item in orders:
            good, qty, limit = item["good"], item["quantity"], item["limit"]
            if item["side"] == "sell":
                room = stock.total(island.warehouse, good) - offered.get(good, 0)
                order = sell_own(good, qty, room, limit)
                placed.append((good, "sell", qty, order, "stock", False, None))
                continue
            buyer = Payer(ledger.GOV, item.get("budget", WAREHOUSE))
            plan = self._afford(island, buyer, {good: (qty, limit)}, 0, 0)
            # 削ったわけ: 年の予算の月割りで止まったか、国庫のお金そのものが足りないか
            capped = funds.available(island, buyer) < funds.available(island, buyer, capped=False)
            order = party = None
            for g, (q, lim) in plan.items():
                party = army_party(buyer, item.get("reach"))
                party.reserved = gross_cost(lim, q, 0, 0)
                funds.commit(island, buyer, party.reserved)
                order = Order(q, lim)
                self._add(books_by_good, g, "buy", order, party)
            military = bool(item.get("military"))
            if military:
                army[len(placed)] = (limit, item.get("reach"), buyer)
            if capped:  # 軍の買い入れは、どの国防費の項目の月割りかも書く（賃金と食べ物 / 装備）
                cut = f"budget_{buyer.item}" if military else "budget"
            else:
                cut = "treasury"
            placed.append((good, "buy", qty, order, cut, military, party if military else None))
        manual = {item["good"] for item in orders if not item.get("military")}
        grain = ctx.config.get("food_reserve.good")
        grain_standing = standing.settings(island).get(grain, {}).get("kind") == "reserve"
        if grain_standing:
            island.economy.ext.pop(traders.RESERVE_IMPORT, None)  # 輸入で積む形は既定の備蓄だけ
            if grain in manual:
                # 設定の注文を休めても、FS-25 の飢餓時放出と古い組の入れ替えは残す。
                self._reserve_orders(
                    island, ctx, books_by_good, sell, offered, maintenance_only=True
                )
            self._standing_orders(
                island, ctx, books_by_good, sell, sell_own, offered, manual, grain_only=True
            )
        else:
            # 遊ぶ人が穀物の決まった売りを置いていれば、備蓄の買い足しは出さない（food_reserve.
            # yield_to_standing_sell。買い足しの注文があると決まった売りが「反対の注文」で休み、
            # 指値の届かない買い足しのために遊ぶ人の売りが毎ターン止まっていた。公開世界の
            # クロード連邦 T219〜T228: 毎ターン 5,000t の売りが休み、食品工場が穀物を買えず
            # 稼働 22%）。傷む前の入れ替えと飢えたときの放出は残す
            item = standing.settings(island).get(grain, {})
            yields = (
                bool(ctx.config.get("food_reserve").get("yield_to_standing_sell", False))
                and item.get("kind") == "sell"
                and grain not in manual
            )
            self._reserve_orders(island, ctx, books_by_good, sell, offered, refill=not yields)
        self._standing_orders(
            island, ctx, books_by_good, sell, sell_own, offered, manual, grain_only=False
        )
        self._contract_cuts(island, ctx, books_by_good)
        ordered = {item["good"] for item in orders} | set(standing.settings(island))
        self._release_orders(island, ctx, sell, offered, ordered)
        island.scratch[WAREHOUSE_PLACED] = placed
        island.scratch[ARMY_BUYS] = army

    @staticmethod
    def _army_cost(
        offers: list[tuple[int, int]], beside: int, want: int, money: int, limit: int, top: int
    ) -> int:
        """安い順の売り offers（値札, 量）から、ほかの払い手の分 beside を除いて、want までを、お金
        money で一番多く買うのに要る額。指値は limit から top まで（板寄せの直前に
        _raise_army_bids が、足りる一番低い値段へ上げる）。top より高い売りは数えない。"""
        best, on_sale = (0, limit), -beside
        for ask, qty in offers:
            if ask > top:
                break
            on_sale += qty
            price = min(top, max(limit, ask))
            filled = min(want, on_sale, qty_for(money, price))
            if filled > best[0]:
                best = (filled, price)
        return gross_cost(best[1], best[0], 0, 0)

    def _fit_army_orders(self, island: IslandState, books_by_good: dict[str, Book]) -> None:
        """軍の買いの注文を、合わせて売りに出ている量までにして、空いたお金で、並びの順に、まだ売りに
        出ている物を注文する（MI-75。military.hold_on_sale が入のとき。売りが出そろった後に呼ぶ）。

        軍の注文は、部隊にいま要る物から順に、量 × 指値のお金を取り置く。作り手のいない装備を待つ国
        では、その注文が装備の予算を全部押さえたまま 1 つも買えずに月が終わり、売れ残っている弾薬や
        燃料の備蓄も買えなかった。公共事業の資材（_site_orders）と同じに、売りに出ている量を見る。
        取り置くのは、その量を売り手の値札で買える額（待たない買いの、上げてよい上限まで）。値札が
        積算の値段より高い月に、後ろの備蓄が先にお金を使って、いま要る分を買えなくなる事はない。

        売りに出ている量で減らした分は、買いたかった量（WANTED・UNPLACED）に残す。売りが出れば、お金は
        並びの前の物から使うので、作り手の見込みと値段の見直しは、注文していた時と同じに数える。お金が
        足りずに減らした分は、払えない分なので残さない。国の倉庫から出した売りは数えない（軍の注文は、
        倉庫にある分をもう引いてある）。"""
        placed = island.scratch[WAREHOUSE_PLACED]
        army = island.scratch.pop(ARMY_BUYS, {})
        for k, (_, _, buyer) in army.items():
            party = placed[k][-1]
            if party is not None:
                funds.release(island, buyer, party.reserved)
                party.reserved = 0
        taken: dict[str, int] = {}
        group: dict[tuple[str, Payer], tuple[int, int]] = {}  # 同じ財・同じ払い手の量と取り置き
        for k, (limit, reach, buyer) in army.items():
            good, side, wanted, order, cut, military, party = placed[k]
            asked = order.quantity if order is not None else 0
            sells = books_by_good[good].sells if good in books_by_good else []
            top = max(limit, reach or 0)
            offers = sorted(
                (auction.sell_limit(o), o.quantity)
                for o, p in sells
                if p.kind != STORE and not p.clearance and o.quantity > 0
            )
            if reach:  # 上限より高い売りは数えない（どれも高ければ、積算の値段の注文だけ出す）
                offers = [row for row in offers if row[0] <= top] or offers
            on_sale = sum(qty for _, qty in offers)
            room = max(0, on_sale - taken.get(good, 0))
            money = funds.available(island, buyer)
            qty = min(wanted, room, qty_for(money, limit))
            if not asked and any(p.kind == STORE and p.layer != IMPORTED for _, p in sells):
                qty = 0  # 国が自分で売っている財に、反対の注文を新しく足さない
            if room <= qty < wanted:
                cut = "few_sellers" if on_sale > 0 else "no_sellers"
            before, held = group.get((good, buyer), (0, 0))
            beside = taken.get(good, 0) - before
            cost = self._army_cost(offers, beside, before + qty, money + held, limit, top) - held
            hold = min(money, max(cost, gross_cost(limit, qty, 0, 0))) if qty > 0 else 0
            taken[good] = taken.get(good, 0) + qty
            group[good, buyer] = (before + qty, held + hold)
            if party is None:
                party = army_party(buyer, reach)
            funds.commit(island, buyer, hold)
            party.reserved = hold
            order = Order(qty, limit) if qty > 0 else None
            if asked:
                rows = books_by_good[good].buys
                at = next(i for i, row in enumerate(rows) if row[1] is party)
                rows[at : at + 1] = [(order, party)] if order is not None else []
                if not rows and not sells:
                    del books_by_good[good]
            elif order is not None:
                self._add(books_by_good, good, "buy", order, party)
            left = min(asked, qty_for(money, limit)) - qty
            if left > 0:
                key = UNPLACED if any(o.quantity > 0 for o, _ in sells) else WANTED
                _leave_out(island, key, good, left, GROUP_WAREHOUSE)
                island.scratch.setdefault(ARMY_LEFT_OUT, set()).add(good)
            placed[k] = (good, side, wanted, order, cut, military, party)

    def _contract_cuts(
        self, island: IslandState, ctx: StageContext, books_by_good: dict[str, Book]
    ) -> None:
        """契約で届いて市場に出した荷の、持ちすぎの分の値引きの売りを並べる（MK-66）。決まった買いとの
        差し引き（_standing_orders）の後に呼ぶ: 差し引いて残った売りのうち、線を超えた分だけを出す
        （先に並べると、差し引きで線の内に収まった荷まで値引きで売る）。"""
        for good in sorted(trade.market_book(island)):
            sells = books_by_good[good].sells if good in books_by_good else []
            left = sum(
                o.quantity
                for o, p in sells
                if p.kind == STORE and p.layer == IMPORTED and not p.clearance
            )
            cut = contract_clearance(island, ctx, good, left)
            if cut is not None:
                payer = Payer(ledger.GOV, WAREHOUSE)
                party = Party(STORE, ledger.GOV, payer, layer=IMPORTED, clearance=True)
                self._add(books_by_good, good, "sell", Order(*cut), party)

    @staticmethod
    def _shrink_landed(
        island: IslandState,
        books_by_good: dict[str, Book],
        offered: dict[str, int],
        good: str,
        qty: int,
    ) -> int:
        """市場に出す荷の売り（MARKET_SELLS）を qty だけ縮め、縮めた量を返す。注文は凍結データクラス
        なので、板の上で差し替える。"""
        landed = island.scratch[MARKET_SELLS][good]
        taken = max(0, min(landed.quantity, qty))
        if taken <= 0:
            return 0
        left = replace(landed, quantity=landed.quantity - taken)
        sells = books_by_good[good].sells
        at = next(i for i, (order, _) in enumerate(sells) if order is landed)
        sells[at : at + 1] = [(left, sells[at][1])] if left.quantity > 0 else []
        island.scratch[MARKET_SELLS][good] = left
        offered[good] -= taken
        return taken

    def _standing_orders(
        self,
        island: IslandState,
        ctx: StageContext,
        books_by_good: dict[str, Book],
        sell: Any,
        sell_own: Any,
        offered: dict[str, int],
        manual: set[str],
        grain_only: bool,
    ) -> None:
        """穀物の備蓄を先に取り置き、ほかの決まった買いをまとめて比例で減らす。"""
        priority = ctx.config.get("warehouse.standing_priority")
        grain = ctx.config.get("food_reserve.good")
        official = planning.official(island)
        buyer = Payer(ledger.GOV, WAREHOUSE)
        plans: dict[str, tuple[int, int]] = {}
        placed = island.scratch.setdefault(standing.PLACED, [])

        def remember(good: str, side: str, want: int, order: Order | None, reason: str) -> None:
            placed.append((good, side, want, order, reason))

        for good, item in sorted(standing.settings(island).items()):
            is_grain = good == grain and item["kind"] == "reserve"
            if is_grain != grain_only:
                continue
            item["last"] = {"turn": ctx.turn, "offered": 0, "filled": 0, "spent": 0, "reason": None}
            if island.policy.budget.get(WAREHOUSE, 0) // YEAR > 0:
                item["no_budget"] = False
            if good in manual:
                item["last"]["paused"] = "manual"
                if item["kind"] == "reserve":
                    standing.note_release(island, good, item, False)
                continue
            book = books_by_good.get(good, Book())
            buying = any(p.kind == STORE and o.quantity > 0 for o, p in book.buys)
            selling = offered.get(good, 0) > 0
            kind = item["kind"]
            releasing = kind == "reserve" and standing.release(island, ctx, good, item)
            hungry = is_grain and self._anyone_hungry(island, ctx)
            releasing = releasing or hungry
            side = "sell" if kind == "sell" or releasing else "buy"
            # 市場に出す契約の品がある買いは、止めずに差し引く（会議 #4403 の締め）。
            # 差し引ける売り注文がない売り（命令の売りなど）とは、今までどおり両方は出さない
            nettable = island.scratch.get(MARKET_SELLS, {}).get(good)
            if (side == "buy" and selling and nettable is None) or (side == "sell" and buying):
                item["last"]["paused"] = "opposite"
                if kind == "reserve":
                    standing.note_release(island, good, item, False)
                continue
            limit = official.get(good) or item["limit"]
            if kind == "reserve":
                standing.note_release(island, good, item, releasing)
                old = standing.rotating(island, ctx, good)
                if old:
                    spare, cut = standing.sellable(island, ctx, good)
                    order = sell(
                        good,
                        min(old, spare),
                        official.get(good) or island.economy.prices.get(good),
                        priority=priority,
                    )
                    remember(good, "sell", old, order, cut)
                if releasing:
                    spare, cut = standing.sellable(island, ctx, good)
                    if spare <= 0:
                        item["last"]["reason"] = cut
                    ask = official.get(good) or item["release"]
                    if hungry:
                        ask = official.get(good) or usual_price(
                            island, good, ctx.config.get("household.usual_price_turns")
                        )
                    room = spare - offered.get(good, 0)
                    order = sell_own(good, spare, room, ask, priority)
                    remember(
                        good, "sell", max(0, stock.total(island.warehouse, good) - old), order, cut
                    )
                    continue
                held = stock.total(island.warehouse, good)
                short = max(0, item["quantity"] - held)
                refill = ctx.config.get("food_reserve.refill") if is_grain else 1
                renew = min(old, offered.get(good, 0))
                want = max(0, min(int(short * refill) + renew, item["quantity"] - held + renew))
                if is_grain and food_merchant.active(island):
                    want = 0  # 海外の食料商人が来ている間は買い足さない（FX-73。W-239）
            elif kind == "sell":
                spare, cut = standing.sellable(island, ctx, good)
                order = sell_own(
                    good,
                    min(item["quantity"], spare),
                    spare - offered.get(good, 0),
                    limit,
                    priority,
                )
                remember(good, "sell", item["quantity"], order, cut)
                continue
            else:
                want = item["quantity"]
            if want > 0 and nettable is not None and nettable.quantity > 0:
                # 先に差し引く: 契約で受け取った量を決まった買いに充て、残りだけを市場に出す。
                # 残売 = max(届いた量 − 買量, 0)、残買 = max(買量 − 届いた量, 0) で、どちらか
                # 一方だけが残る（二重に買わない。会議 #4406 の式）
                received = nettable.quantity
                applied = self._shrink_landed(island, books_by_good, offered, good, want)
                left = received - applied
                want -= applied
                # 充てた分は「市場に出す残り」から外す。外さないと、次のターンも同じ量を
                # 「契約で受け取った」ものとして決まった買いから差し引き続ける（掲示板 #31/32）
                waiting = trade.to_market(island)
                if applied > 0 and good in waiting:
                    if waiting[good] > applied:
                        waiting[good] -= applied
                    else:
                        del waiting[good]
                        if not waiting:
                            island.ext.get(trade.KEY, {}).pop(trade.TO_MARKET, None)
                item["last"]["offset"] = {
                    "received": received,
                    "applied": applied,
                    "offered": left,
                }
                island.log.append(
                    LogEntry(
                        "contract_market_offset",
                        {
                            "good": good,
                            "received": from_milli(received),
                            "applied": from_milli(applied),
                            "offered": from_milli(left),
                        },
                    )
                )
            if want > 0:
                plans[good] = (want, limit)

        capped = funds.available(island, buyer) < funds.available(island, buyer, capped=False)
        affordable = self._afford(island, buyer, plans, 0, 0)
        for good, (want, _) in plans.items():
            q, limit = affordable.get(good, (0, plans[good][1]))
            item = standing.settings(island)[good]
            zero = island.policy.budget.get(WAREHOUSE, 0) // YEAR <= 0
            if zero and not item.get("no_budget"):
                island.log.append(LogEntry("standing_no_budget", {"good": good}))
            item["no_budget"] = zero
            order = None
            if q > 0:
                party = Party(STORE, ledger.GOV, buyer)
                party.reserved = gross_cost(limit, q, 0, 0)
                funds.commit(island, buyer, party.reserved)
                order = Order(q, limit, priority)
                self._add(books_by_good, good, "buy", order, party)
            remember(good, "buy", want, order, "budget" if capped or zero else "treasury")

    def _release_orders(
        self,
        island: IslandState,
        ctx: StageContext,
        sell: Any,
        offered: dict[str, int],
        ordered: set[str],
    ) -> None:
        """備蓄の放出の決まり（2026-10-31）: 島のどの施設も作っていない物を、前のターンに市場で
        買えなかった施設があれば、国の倉庫の余りを、施設がいま要る量までいつもの値段で売りに出す
        （現実の国の石油の備蓄の放出と同じ。民営の発電所も、建国のときに倉庫にあった石炭を買える）。
        命令 set_warehouse_release で止められる。工事・インフラ・設備の直しの資材、軍の備蓄、国の
        穀物の備蓄（economy/reserve.py が別に放出する）、このターンに命令で売り買いする物は
        出さない。market.works_keep_needed が入なら、軍の施設と現場だけの資材（電子機器・燃料）は、
        国の工事が使う分（_works_keep）を残して出す（MK-64）。残す分は、倉庫がこのターンにもう売りに
        出した量 offered（契約で「市場に出す」と決めた荷など）を引いた残りで見る。"""
        from hakoniwa_core import autoplan

        if not island.policy.warehouse_release or not island.warehouse:
            return
        defs, config = ctx.defs, ctx.config
        made = {g for f in island.facilities if f.built for g in fac.recipe_of(defs, f)["outputs"]}
        building = self._construction_goods(defs, config)
        skip = building | made | ordered | set(standing.settings(island))
        skip.add(config.get("food_reserve")["good"])
        # 前のターンに原料を買えなかった施設（_record_shortages の short）が、いま要る量。放出を
        # 始めた物は、買えた施設にも続けて出す（出すのをやめると、次のターンにまた買えなくなる）
        power = config.get("power.good")
        released = island.economy.ext.get(RELEASED, [])
        unmet: dict[str, int] = {}
        for f in island.facilities:
            short = f.economy.get("short", {})
            if not f.built or not (short or released):
                continue
            for good, qty in self._input_needs(ctx, f, power):
                wanted = good in short or good in released
                if wanted and good in island.warehouse and good not in skip:
                    unmet[good] = unmet.get(good, 0) + qty
        now = []
        if unmet:
            keep = dict(autoplan._military_keep(island, config))
            for good, qty in self._works_keep(island, defs, config).items():
                keep[good] = keep.get(good, 0) + qty
            turns = config.get("household.usual_price_turns")
            for good, qty in sorted(unmet.items()):
                left = stock.total(island.warehouse, good) - offered.get(good, 0)
                spare = left - keep.get(good, 0)
                usual = usual_price(island, good, turns) or island.economy.prices.get(good, 0)
                if spare <= 0 or usual <= 0:
                    continue
                if sell(good, min(qty, spare), usual) is not None:
                    now.append(good)
                    if good not in released:  # 放出を始めた物だけログに出す
                        island.log.append(LogEntry("warehouse_released", {"good": good}))
        if now:
            island.economy.ext[RELEASED] = now
        else:
            island.economy.ext.pop(RELEASED, None)

    def _reserve_orders(
        self,
        island: IslandState,
        ctx: StageContext,
        books_by_good: dict[str, Book],
        sell: Any,
        offered: dict[str, int],
        maintenance_only: bool = False,
        refill: bool = True,
    ) -> None:
        """国の穀物の備蓄（economy/reserve.py）の入れ替え・放出・買い足し。命令の売りの後に出す
        （命令で売ると決めた分は、もう売りに出ている）。offered: 倉庫がこのターンに売りに出した量。
        refill が偽なら買い足しは出さない（遊ぶ人の決まった売りがあるとき）。
        """
        spec = ctx.config.get("food_reserve")
        good = spec["good"]
        if spec["turns"] <= 0 or maintenance_only:
            island.economy.ext.pop(traders.RESERVE_IMPORT, None)
        if spec["turns"] <= 0:
            return
        selling = offered.get(good, 0)  # 契約の輸入や命令で、もう売りに出している量
        usual = usual_price(island, good, ctx.config.get("household.usual_price_turns"))
        price = island.economy.prices.get(good, 0)
        old = reserve.rotating(island, ctx.defs, ctx.config, ctx.turn)
        if old > 0:  # 傷む前に、今の値段で売る
            sell(good, old, price or None)
        hungry = self._anyone_hungry(island, ctx)
        # 買い足しの指値: ふだんはいつもの値段。穀物を作らない島では輸入が引き合う値段まで（W-239）
        limit = usual if maintenance_only else self._reserve_limit(island, ctx, good, usual)
        # 輸入で積む形の間は、放出の線を買い足しの指値から数える（輸入の値段で買うと島の値段がその
        # 値段になり、いつもの値段の線ではすぐ放出して買い直すことを繰り返すため）
        high = scale_price(limit, 1 + spec["release"])
        release = usual > 0 and (hungry or (not maintenance_only and price >= high))
        if release:
            sell(good, stock.total(island.warehouse, good), usual if hungry else high)
        if maintenance_only:
            return
        # 目安に足りない分の refill の割合と、入れ替えで売りに出した分（新しい組と入れ替える）
        short = reserve.target(island, ctx.defs, ctx.config) - stock.total(island.warehouse, good)
        renew = min(old, stock.total(island.warehouse, good))
        want = min(int(max(0, short) * spec["refill"]) + renew, short + renew)  # 目安まで
        # 放出するターンと、輸入や命令で倉庫が穀物を売りに出しているターンは買わない（自分の売りを
        # 買わない。入れ替えの売りは少しずつなので、同じ板で一部を買い戻すことはある）。海外の
        # 食料商人が来ている間も買わない（商人の穀物を備蓄に買わない。FX-73）
        if (
            not refill
            or selling > 0
            or release
            or want <= 0
            or usual <= 0
            or food_merchant.active(island)
        ):
            return
        # 前のターンに家計が穀物を買いきれなかった間は、備蓄を積み増さない（food_reserve.
        # pause_when_short、既定は切。11-30 の公開世界のクロード連邦 T202: 家計が穀物 9,728 を
        # 買えないのに、国の倉庫が備蓄の買い足しで 48,941 まで積んでいた。現実の備蓄も、品不足の
        # 間は買い入れを止める）
        if spec.get("pause_when_short", False) and island.economy.ext.get(RESERVE_SEEN, {}).get(
            "households_unmet", 0
        ):
            return
        buyer = Payer(ledger.GOV, WAREHOUSE)
        # W-328: 入れ替えで売った分の買い直しは、前のターンの値段まで出す（renew_at_market）。
        # いつもの値段（直近 12 ターンの平均）を指値にすると、売り手が費用で値段を張り付けている
        # 財（売り余りで値段が売り手の変動費に止まる）では、値段が平均より 1 目盛り上がっただけで
        # 買い直しが 1 つも約定せず、入れ替えで売るだけ備蓄が減り続けた（公開世界のクロード連邦
        # T212〜219 で 59,987 → 28,154）。値段を上げて買う指値ではない（前の値段までで、
        # 値段を押し上げない）。買い足し（目安に足りない分）は今までどおりいつもの値段まで
        parts = [(want, limit)]
        renew_limit = max(limit, price)
        if spec.get("renew_at_market", False) and renew > 0 and renew_limit > limit:
            now = min(renew, want)
            parts = [(now, renew_limit), (want - now, limit)]
        for qty, lim in parts:
            if qty <= 0:
                continue
            plan = self._afford(island, buyer, {good: (qty, lim)}, 0, 0)
            for g, (q, lim) in plan.items():
                party = Party(
                    STORE, ledger.GOV, buyer, stockpile=bool(spec.get("refill_not_demand", False))
                )
                party.reserved = gross_cost(lim, q, 0, 0)
                funds.commit(island, buyer, party.reserved)
                order = Order(q, lim)
                self._add(books_by_good, g, "buy", order, party)
                island.scratch.setdefault("food_reserve_buys", []).append((g, order))
                island.scratch[RESERVE_REFILL] = order

    @staticmethod
    def _reserve_limit(island: IslandState, ctx: StageContext, good: str, usual: int) -> int:
        """国の穀物の備蓄の買い足しの指値（FS-25。W-239）。

        ふだんはいつもの値段。前のターンの買い足しが埋まらず（輸入で積む形の間は続けて）、島の施設
        （商社を除く）が穀物を売りに出さず（穀物を作らない島）、島の売り手（施設と国の倉庫。商社と
        海外の商人は除く）に穀物の売れ残りがなく、圏の市場に前のターンに穀物の売りがあった（輸入が
        引き合う値段がある）ときは、いつもの値段と輸入が引き合う値段の
        高いほう（輸入で積む形）。この形の間は指値を economy.ext に書き、商社はそれを島の値段として
        輸入を決める（traders.home_price）。穀物を作らない島（漁港だけの島など）は、いつもの値段の
        指値では島に売り手がなく、入れ替えのたびに減って建国の備蓄が2年ほどでなくなっていた。
        公定価格のある財（計画経済）は今のまま（公定価格で買い、商社は行列を見て輸入する）。"""
        ext = island.economy.ext
        seen = ext.get(RESERVE_SEEN, {})
        was = ext.pop(traders.RESERVE_IMPORT, None) is not None
        if usual <= 0 or not (was or seen.get("short")) or seen.get("home_unsold", 1) > 0:
            return usual
        if seen.get("made", 1) > 0:  # 島の施設が穀物を売りに出している島は、島の売り手から買う
            return usual
        if good in planning.official(island):
            return usual
        if not traders.traders_of(island, ctx.config, ctx.turn):
            return usual
        p = traders.prospects(island, ctx.defs, ctx.config, only=good).get(good)
        floor = p.import_floor if p is not None else 0
        if floor <= 0:
            return usual
        # 輸入が引き合う値段ちょうどだと、商社の買いの指値は通貨の換算の切り捨てで圏の値段に届かない
        # ことがある（圏の通貨が島の通貨と違うとき）。千分の1だけ上に置く（丸めの分）
        limit = max(usual, floor + -(-floor // 1000))
        ext[traders.RESERVE_IMPORT] = limit
        return limit

    @staticmethod
    def _anyone_hungry(island: IslandState, ctx: StageContext) -> bool:
        """前のターンに食べきれなかった家計の層があるか（飢えた家計の買い上がりと同じ見方）。"""
        threshold = to_milli(ctx.config.get("household.hungry.threshold"))
        return any(
            state.get(FED, fac.FULL) < threshold
            or still_hungry(state.get(HUNGER, 0), ctx.config.get("population.hunger"))
            for state in island.economy.households.values()
        )

    @staticmethod
    def _warehouse_results(
        island: IslandState,
        ctx: StageContext,
        books_by_good: dict[str, Book],
        results: dict[str, auction.Result],
    ) -> None:
        """命令で出した国の倉庫の売り買いの結果（約定した量と、足りなかったわけ）をログに出す。軍の
        買い入れ（兵の食べ物・弾薬・装備。W-184）は、軍の状態の purchases に書き、足りないわけが
        新しく出たターンだけ、財ごとに 1 行ログに出す（持ち主だけが読む）。"""
        for good, side, want, order, cut in island.scratch.pop(standing.PLACED, []):
            item = standing.settings(island)[good]
            last = item["last"]
            book, result = books_by_good.get(good), results.get(good)
            filled = 0
            if order is not None and book is not None and result is not None:
                rows = book.buys if side == "buy" else book.sells
                done = result.bought if side == "buy" else result.sold
                filled = next((done[i] for i, (o, _) in enumerate(rows) if o is order), 0)
            qty = order.quantity if order is not None else 0
            last["offered"] += qty
            last["filled"] += filled
            if side == "buy" and result is not None:
                # 約定の組ごとに丸めて払うので、合計量×値段で計算し直さず取り置きの減りを読む。
                party = next((p for o, p in book.buys if o is order), None) if book else None
                if order is not None and party is not None:
                    last["spent"] += gross_cost(order.limit, order.quantity, 0, 0) - party.reserved
                if (
                    order is not None
                    and good == ctx.config.get("food_reserve.good")
                    and item["kind"] == "reserve"
                ):
                    island.scratch.setdefault("food_reserve_buys", []).append((good, order))
            if qty < want:
                last["reason"] = cut
        for good, item in standing.settings(island).items():
            result = results.get(good)
            signal = Market._consumption_result(books_by_good.get(good), result) if result else None
            missed = max(0, signal.unfilled_demand) if signal else 0
            missed += island.scratch.get(UNPLACED, {}).get(good, 0)
            desire = island.scratch.get(planning.DESIRE, {}).get(good, 0)
            bought = island.scratch.get("household_bought", {}).get(good, 0)
            item["unmet"] = max(missed, desire - bought)
        for good, order in island.scratch.pop("food_reserve_buys", []):
            result = results.get(good)
            if result is not None:
                party = next(p for o, p in books_by_good[good].buys if o is order)
                paid = gross_cost(order.limit, order.quantity, 0, 0) - party.reserved
                key = "warehouse.food_refill"
                island.stats[key] = island.stats.get(key, 0) + paid
        short: dict[str, dict[str, Any]] = {}  # 軍の買いの財 → 足りなかった注文を足した知らせ
        for entry in island.scratch.pop(WAREHOUSE_PLACED, []):
            good, side, wanted, order, cut, military, army = entry
            book, result = books_by_good.get(good), results.get(good)
            filled = 0
            if order is not None and book is not None and result is not None:
                rows = book.buys if side == "buy" else book.sells
                done = result.bought if side == "buy" else result.sold
                for i, (o, p) in enumerate(rows):
                    if (o is order if army is None else p is army) and i < len(done):
                        order, filled = o, done[i]
                        break
            args: dict[str, Any] = {
                "good": good,
                "amount": wanted / QUANTITY_SCALE,
                "filled": filled / QUANTITY_SCALE,
            }
            if filled >= wanted:
                if military:
                    forces.record_purchase(island, ctx.turn, good, wanted, filled, None)
                else:
                    island.log.append(LogEntry(f"warehouse_{side}_result", args))
                continue
            placed_qty = order.quantity if order is not None else 0
            if placed_qty < wanted and cut not in ("no_sellers", "few_sellers"):
                why = cut  # 注文の前に削った（予算・国庫・倉庫の残り）
            elif result is None or (result.supply if side == "buy" else result.demand) <= 0:
                why = "no_sellers" if side == "buy" else "no_buyers"
            elif (
                order is not None
                and order.limit
                and (order.limit < result.price if side == "buy" else order.limit > result.price)
            ):
                why = "wait" if army is not None and army.estimate else "limit"
            else:
                why = "few_sellers" if side == "buy" else "few_buyers"
            args["reason"] = f"{'military' if military else 'warehouse'}_why_{why}"
            if military:
                forces.record_purchase(island, ctx.turn, good, wanted, filled, why)
                if why == forces.WAIT:  # 値段が下がるのを待つ備蓄は、足りない知らせに足さない
                    continue
                told = short.setdefault(good, args)
                if told is not args:
                    told["amount"] += args["amount"]
                    told["filled"] += args["filled"]
                continue
            island.log.append(LogEntry(f"warehouse_{side}_short", args))
        for good in forces.new_shortages(island):
            island.log.append(LogEntry("military_buy_short", short[good]))

    # --- 貿易（フェーズ3-1） -----------------------------------------------------------

    def _food_merchant_order(
        self,
        island: IslandState,
        ctx: StageContext,
        books_by_good: dict[str, Book],
        site: tuple[int, int] | None,
        official: dict[str, int],
    ) -> None:
        """物がないときの海外の食料商人の売り（FX-73。W-239。trade/food_merchant.py）。量は、国の倉庫
        がこのターンに売りに出した穀物（備蓄の放出と入れ替え）の分を引く。計画経済の島では、今の
        海外の商人と同じく公定価格との差を政府が払い、払えない分は量を削って知らせる。"""
        grain = food_merchant.good_of(ctx.config)
        book = books_by_good.get(grain)
        released = sum(o.quantity for o, p in book.sells if p.kind == STORE) if book else 0
        found = food_merchant.offer(island, ctx.defs, ctx.config, released)
        if found is None:
            return
        good, qty, price = found
        party = Party(
            MERCHANT,
            MERCHANT,
            Payer(ledger.CB),
            site=site,
            sites=trade.sites_of(island, ctx.config),
        )
        ask, cut = price, False
        fixed = official.get(good)
        if fixed and price > fixed:
            party.gap = price - fixed
            room = qty_for(funds.available(island, MERCHANT_GAP), party.gap)
            if room < qty:
                cut, qty = True, room
            if qty > 0:
                party.reserved = money_of(party.gap, qty)
                funds.commit(island, MERCHANT_GAP, party.reserved)
            ask = fixed
        order = Order(qty, ask) if qty > 0 else None
        if order is not None:
            self._add(books_by_good, good, "sell", order, party)
            if food_merchant.state_of(island).get("since") == ctx.turn:  # 来始めたターンに知らせる
                args = {"good": good, "amount": qty / QUANTITY_SCALE, "price": price}
                island.log.append(LogEntry("food_merchant_came", args))
        if cut:
            island.log.append(
                LogEntry("food_merchant_cut", {"good": good, "amount": qty / QUANTITY_SCALE})
            )
        island.scratch[FOOD_MERCHANT] = (order, cut, price)

    def _remember_food(
        self,
        island: IslandState,
        ctx: StageContext,
        books_by_good: dict[str, Book],
        results: dict[str, auction.Result],
    ) -> None:
        """市場の段の終わりに、次のターンの国の穀物の備蓄（FS-25 の輸入で積む形）と海外の食料商人
        （FX-73）の見方を書く（W-239）。"""
        defs, config = ctx.defs, ctx.config
        grain = config.get("food_reserve.good")

        def filled(good: str, order: Order) -> int:
            book, result = books_by_good.get(good), results.get(good)
            if book is None or result is None:
                return 0
            for i, (o, _) in enumerate(book.buys):
                if o is order:
                    return result.bought[i]
            for i, (o, _) in enumerate(book.sells):
                if o is order:
                    return result.sold[i]
            return 0

        refill = island.scratch.pop(RESERVE_REFILL, None)
        short = refill is not None and filled(grain, refill) < refill.quantity
        record = next((m for m in island.markets if m.good == grain), None)
        book = books_by_good.get(grain)
        made = 0  # 島の施設（商社を除く）が売りに出した穀物
        for o, p in book.sells if book else ():
            if p.kind == FACILITY and p.facility is not None:
                made += 0 if trade.is_trader(config, p.facility) else o.quantity
        # 家計が買えなかった穀物（品不足の間は備蓄を積み増さない。food_reserve.pause_when_short）
        seen = {
            "short": short,
            "home_unsold": traders.home_supply(island, record)[1],
            "made": made,
        }
        result = results.get(grain)
        if config.get("food_reserve").get("pause_when_short", False) and book and result:
            seen["households_unmet"] = sum(
                max(0, o.quantity - result.bought[i])
                for i, (o, p) in enumerate(book.buys)
                if p.kind == HOUSEHOLD
            )
        island.economy.ext[RESERVE_SEEN] = seen
        if not trade.started(island):
            return
        order, cut, price = island.scratch.pop(FOOD_MERCHANT, (None, False, 0))
        sold = filled(grain, order) if order is not None else 0
        # 商人のほかの売り手（島の施設・国の倉庫・商社・契約の荷）の食料の売れ残り（栄養）
        unsold = 0
        for good, result in results.items():
            if "food" not in defs.goods.get(good, {}):
                continue
            left = max(0, result.supply - result.volume)
            if good == grain and order is not None:
                left = max(0, left - (order.quantity - sold))
            unsold += left * food_merchant.nutrition(defs, good) // QUANTITY_SCALE
        # お金のある買いが食料を買えなかった栄養（食費を使い切った層は除く。お金のない飢えでは
        # 商人は来ない）
        orders = island.scratch.get(FOOD_ORDERS, {})
        eaten_by = island.scratch.get("household_goods", {})
        unmet = need = 0
        for layer, summary in sorted(orders.items()):
            need += summary["need"]
            if food_short_reason(summary) == "money":
                continue
            eaten = sum(
                q * food_merchant.nutrition(defs, g) // QUANTITY_SCALE
                for g, q in eaten_by.get(layer, {}).items()
                if "food" in defs.goods.get(g, {})
            )
            unmet += max(0, summary["need"] - eaten)
        food_merchant.remember(
            island,
            unmet,
            unsold > need * food_merchant.UNSOLD_SLACK,
            sold,
            price_level(island.economy, config),
            (order.quantity, price) if order is not None else None,
            cut,
        )

    def _trade_orders(
        self,
        island: IslandState,
        ctx: StageContext,
        books_by_good: dict[str, Book],
        rates: dict[int, int],
        hh_rate: int,
    ) -> None:
        """商社・海運業・契約で売る政府・海外の商人の注文。"""
        defs, config = ctx.defs, ctx.config
        if not trade.started(island):
            return
        width = to_basis(config.get("market.band"))
        prices = island.economy.prices
        site = trade.site_of(island, config)
        sites = trade.sites_of(island, config)
        event = merchant.event(island, config, ctx.turn)
        if event is not None:
            island.log.append(event)
        # 海外の商人（決まった値段の売り）。計画経済の島では、商人の値段が公定価格より高ければ、
        # 差を政府（貿易の項目）が払って公定価格で売る（国の貿易の独占。払える量まで）
        official = planning.official(island) if planning.is_planned(island, defs) else {}
        for good, qty, price in merchant.offers(island, defs, config, ctx.turn):
            party = Party(MERCHANT, MERCHANT, Payer(ledger.CB), site=site, sites=sites)
            fixed = official.get(good)
            if fixed and price > fixed:
                party.gap = price - fixed
                qty = min(qty, qty_for(funds.available(island, MERCHANT_GAP), party.gap))
                if qty <= 0:
                    continue
                party.reserved = money_of(party.gap, qty)
                funds.commit(island, MERCHANT_GAP, party.reserved)
                price = fixed
            self._add(books_by_good, good, "sell", Order(qty, price), party)
        self._food_merchant_order(island, ctx, books_by_good, site, official)
        # 海外の商人の買い（島の外への輸出。W-186 回4）: 指値の買い注文で、順位は商社の輸出と同じ
        # 一番下（値幅の端で止まったときと計画経済の配給では、島の買い手が先）。計画経済の島では、
        # 商人は自分の指値で払い、公定価格との差は政府（貿易の項目）が受け取る（売りの差を政府が
        # 払うのと対。国の貿易の独占）
        for good, qty, limit in merchant.bids(island, defs, config, ctx.turn):
            party = Party(MERCHANT, MERCHANT, Payer(ledger.CB), site=site, sites=sites)
            fixed = official.get(good)
            if fixed and limit > fixed:
                party.gap = limit - fixed
            party.reserved = money_of(limit, qty)
            funds.commit(island, party.payer, party.reserved)
            self._add(books_by_good, good, "buy", Order(qty, limit, TRADER_PRIORITY), party)
        # 商社
        exact = traders.keeps_export_cash(island, config)
        for order in traders.home_orders(island, defs, config, ctx.turn):
            f = order.facility
            rate = freight_on(rates.get(f.id, 0), order.good)
            payer = Payer(entity_of(config, f))
            party = Party(
                FACILITY, facility_entity(f.id), payer, rate, 0, f, site=site, sites=sites
            )
            _, high = auction.band(prices.get(order.good, 1), width)
            if order.side == "sell":
                limit = None if order.limit is None else seller_limit(order.limit, rate, high)
                if order.clearance:  # 持ちすぎの分の値下げ（FX-64）: アウトレットに出す
                    party = replace(party, clearance=True)
                elif order.keeps:  # 島に戻した輸出の荷のうち、今夜は傷まない分（W-381）
                    party = replace(party, keeps=True)
                self._add(books_by_good, order.good, "sell", Order(order.qty, limit), party)
                continue
            # 輸出の買いは、ふだんの買い手と同じく前の値段の market.band 増しまで（引き合う値段まで
            # 一度に買い上がると、値幅をなくした後は島の家計より高く買い、食料が1ターンで島の外へ
            # 出た。値幅のあった間と同じく、値段が1ターンに値幅ずつ上がる間は島の買い手が先）。公定
            # 価格の財は公定価格で約定し、家計を先にする層の順で分けるので、上限は付けない（付けると
            # 計画経済の島の銀行が中央銀行から借り続ける世界が増えた。quick の測り。2026-10-20）
            usual = high + part(high, rate)
            limit = order.limit or 0
            if order.good not in official:
                limit = min(limit, usual)
            net = net_limit(limit, rate, 0)
            if exact and order.good in official:
                # 公定価格でしか約定しないので、公定価格と運賃の分だけ取り置く（FX-127）。払える上限
                # まで取り置くと、注文がお金の足りない分だけ削られ、買った後にお金が余る
                net = min(net, official[order.good])
            plan = self._afford(island, payer, {order.good: (order.qty, net)}, rate, 0)
            for good, (qty, limit) in plan.items():
                party.reserved = gross_cost(limit, qty, rate, 0)
                funds.commit(island, payer, party.reserved)
                if order.plan:  # 輸出の計画の分（PL-62）: 生産目標の需要から除くために量を残す
                    party.export_plan = True
                    ordered = island.scratch.setdefault(planning.EXPORT_ORDERED, {})
                    ordered[good] = ordered.get(good, 0) + qty
                self._add(books_by_good, good, "buy", Order(qty, limit, TRADER_PRIORITY), party)
        # 海運業の燃料と輸送船
        shipping = trade.shipping_of(island, config)
        if shipping is not None and shipping.built and not is_stopped(shipping):
            payer = payer_of(defs, config, shipping)
            fuel = {}
            for good, qty in sorted(ships.fuel_wanted(island, config, shipping).items()):
                fuel[good] = (qty, auction.band(prices.get(good, 1), width)[1])
            vessels = {}
            # 島に造船所があれば、船は造船所に前もって注文する（FX-60。差し押さえた海運業は注文
            # しない）。なければ市場で買う
            placed = -1
            if not is_seized(shipping):
                placed = ship_orders.place(island, defs, config, shipping, ctx.turn)
            want = ships.ships_wanted(config, shipping, ctx.turn) if placed < 0 else 0
            # 買いたい船の代金を次の支払いに数え、足りなければ運転資金か持ち主の出資で賄う（回6）
            shipping.economy["ships_wanted"] = want
            if want > 0:
                good = config.get("trade.ship_good")
                vessels[good] = (want, self._ship_limit(island, ctx, good, width))
            # 船の値段の上げ止め（FX-110）が働く島では、買いに出す値段を次の支払いの見込みにも使う
            shipping.economy.pop(ships.BID, None)
            if vessels and ships.charter_caps_price(island, defs, config):
                shipping.economy[ships.BID] = vessels[good][1]
            name = facility_entity(shipping.id)
            # 燃料を先に取り置き、残りのお金で船を買う（船の買い替えで燃料が削られ、船が出せずに
            # 「船が足りない」になって、また船を買う回り方にならないように。回6）
            for plan in (fuel, vessels):
                for good, (qty, limit) in sorted(
                    self._afford(island, payer, plan, hh_rate, 0).items()
                ):
                    freight = freight_on(hh_rate, good)
                    party = Party(
                        FACILITY, name, payer, freight, 0, shipping, site=site, sites=sites
                    )
                    party.reserved = gross_cost(limit, qty, freight, 0)
                    funds.commit(island, payer, party.reserved)
                    self._add(books_by_good, good, "buy", Order(qty, limit), party)

    def _contract_orders(
        self,
        island: IslandState,
        ctx: StageContext,
        books_by_good: dict[str, Book],
    ) -> None:
        """二国間契約で売る分のうち、国の倉庫に足りない分を政府が買う（FX-24）。

        代金は予算の段で国債の利払いの次に取り置いた項目から（FS-09）。減らしたターンはログに出す
        （報告 #9）。指値は島の値段の値幅の上端（契約は約束なので、国内の値段が契約の値段より
        高くても損を出して買う。2026-11-12 に戻した）。
        """
        if not trade.started(island):
            return
        config = ctx.config
        site = trade.site_of(island, config)
        sites = trade.sites_of(island, config)
        payer = Payer(ledger.GOV, traders.CONTRACT_SUPPLY)
        plan = traders.contract_supply_plan(island, config, ctx.defs.goods, ctx.turn)
        # 貿易の段で先に払う罰金は、同じ契約の項目に取り置いたままにする（FX-72）。
        due = tenders.budget_due(island)
        cap = max(0, funds.available(island, payer) - due) if due else None
        affordable = self._afford(island, payer, plan, 0, 0, cap=cap)
        for good, (want, _) in sorted(plan.items()):
            placed_qty = affordable.get(good, (0, 0))[0]
            if placed_qty < want:
                island.log.append(
                    LogEntry(
                        "contract_supply_short",
                        {
                            "good": good,
                            "amount": from_milli(want),
                            "placed": from_milli(placed_qty),
                        },
                    )
                )
        for good, (qty, limit) in sorted(affordable.items()):
            party = Party(STORE, ledger.GOV, payer, site=site, sites=sites)
            party.reserved = gross_cost(limit, qty, 0, 0)
            funds.commit(island, payer, party.reserved)
            self._add(books_by_good, good, "buy", Order(qty, limit, CONTRACT_PRIORITY), party)

    @staticmethod
    def _ship_limit(island: IslandState, ctx: StageContext, good: str, width: int) -> int:
        """海運業が市場で船を買う指値: ふだんは値幅の上端。market.ship_bid_needs_seller が入
        なら、前の月に島の市場に船の売りが無く、入っている圏にも売りが無い（輸入が引き合う値段
        import_floor が無い）ときは今の値段のまま（W-330 の 3 回目、2026-12-05）。
        trade.foreign_carrier.caps_ship_price が入なら、どちらも、外国の船を借りるのと同じ費用に
        なる値段まで（FX-110。ships.most_to_pay）。

        誰も売っていない船を値幅の上端で買いに出ると、片側だけの気配（W-290）がそれを次の値段に
        し、売り 0・約定 0 のまま値段が毎月 1 割ずつ上がり続けた。Steam の 40 年の通しで輸送船が
        1.95 億から 1,697 億になり、国営の海運業への出資が膨らんだ。圏に売りがあれば、今どおり
        輸入の値段まで上げて商社の輸入を呼ぶ。"""
        price = island.economy.prices.get(good, 1)
        high = auction.band(price, width)[1]
        top = ships.most_to_pay(island, ctx.defs, ctx.config)
        if top is not None:
            price, high = min(price, top), min(high, top)
        if not ctx.config.get("market").get("ship_bid_needs_seller", False):
            return high
        record = next((r for r in island.markets if r.good == good), None)
        if record is not None and (record.supply or 0) > 0:
            return high
        p = traders.prospects(island, ctx.defs, ctx.config, only=good).get(good)
        if p is not None and p.import_floor > 0:
            return high
        return price

    def _transport_orders(
        self,
        island: IslandState,
        ctx: StageContext,
        books_by_good: dict[str, Book],
        rate: int,
        offered: dict[str, int],
    ) -> None:
        """運送業のトラックにする自動車と、トラックの燃料の注文（フェーズ3-2。economy/trucks.py）。
        値幅の上端を指値にし、売りに出ていなければ買いたい量だけ記録する。燃料の指値は、トラックが
        運転手より安く使える値段まで（trucks.fuel_limit）。"""
        defs, config = ctx.defs, ctx.config
        f = next((f for f in island.facilities if is_transport(config, f)), None)
        if f is None or not f.built or is_stopped(f):
            return
        width = to_basis(config.get("market.band"))
        prices = island.economy.prices
        plan = {}
        for good, qty in sorted(trucks.orders(island, config, f).items()):
            if offered.get(good, 0) <= 0:
                _leave_out(island, WANTED, good, qty, facility_group(config, f))
                continue
            limit = auction.band(prices.get(good, 1), width)[1]
            if good != config.get("freight.trucks.good"):
                limit = min(limit, trucks.fuel_limit(island, config, f, good))
            if limit > 0:
                plan[good] = (qty, limit)
        payer = payer_of(defs, config, f)
        name = facility_entity(f.id)
        car = config.get("freight.trucks.good")
        if car in plan:
            turns = config.get("freight.trucks.fuel_turns")
            fuel = trucks.fuel_cash(island, config, f, trucks.owned(f) + plan[car][0], turns)
            # 賃金はトラックで替えない運転手の分（運賃の収入に合わせた payroll は
            # トラックの分も含む）
            wages = f.economy.get("wanted", 0) * f.economy.get("wage", 0)
            plan = self._equipment_room(island, ctx, f, payer, plan, car, rate, turns, wages, fuel)
        for good, (qty, limit) in sorted(self._afford(island, payer, plan, rate, 0).items()):
            freight = freight_on(rate, good)
            party = Party(FACILITY, name, payer, freight, 0, f)
            party.reserved = gross_cost(limit, qty, freight, 0)
            funds.commit(island, payer, party.reserved)
            self._add(books_by_good, good, "buy", Order(qty, limit), party)

    @classmethod
    def _equipment_room(
        cls,
        island: IslandState,
        ctx: StageContext,
        f: Facility,
        payer: Payer,
        plan: dict[str, tuple[int, int]],
        good: str,
        rate: int,
        turns: int,
        wages: int,
        fuel: int,
    ) -> dict[str, tuple[int, int]]:
        """重機・トラック good の注文を、買った後も手元に turns ターン分の支払い（1 ターンの賃金
        wages・このターンの借りの返済 banks.payments_due）と、買った後の台数を turns ターン
        動かす燃料のうち手元の燃料で足りない分 fuel と、未払いの賃金と税と、同じ plan のほかの財
        （燃料）の代金が残る量までにする（C1）。足りなければ傷んだ分の買い直しも延ばす（減った
        分は人で受ける）。

        独立採算の施設（施設が自分で払う）だけに掛ける。国庫直轄の業者は公共事業費から直に
        払い、倒れないので今どおり。民営の企業の施設は、企業の預金も合わせて見て、買える分の
        代金だけを企業から回す（設備の直しの _repair_orders と同じ。残す分は企業に置いたまま
        にし、銀行の段でほかの施設が使えるようにする。ほかの施設の手元には手を付けない）。"""
        entity = facility_entity(f.id)
        if good not in plan or payer.entity != entity:
            return plan
        due = banks.payments_due(island, entity, ctx.turn)
        owed = arrears.total(island, entity) + arrears.total(island, entity, arrears.TAX_ARREARS)
        keep = turns * (wages + due) + fuel + owed
        qty, limit = plan[good]
        others = cls._plan_cost({g: v for g, v in plan.items() if g != good}, rate, 0)
        freight = freight_on(rate, good)
        number = companies.private_firm_of(island, f)
        firm = companies.spare(island, number) if number is not None else 0
        have = funds.available(island, payer)
        room = have + firm - keep - others
        can = min(qty, qty_for(max(0, room) * BASIS // (BASIS + freight), limit))
        out = {g: v for g, v in plan.items() if g != good}
        if can <= 0:
            return out
        companies.draw(island, f, others + gross_cost(limit, can, freight, 0) - have)
        out[good] = (can, limit)
        return out

    def _machine_orders(
        self,
        island: IslandState,
        ctx: StageContext,
        books_by_good: dict[str, Book],
        rate: int,
        offered: dict[str, int],
    ) -> None:
        """土木業者の重機にする機械と、重機の燃料の注文（W-270 の IN-34。machines.py）。運送業の
        トラックと同じく、値幅の上端を指値にし、燃料の指値は重機が人より安く使える値段まで。"""
        defs, config = ctx.defs, ctx.config
        width = to_basis(config.get("market.band"))
        prices = island.economy.prices
        machine = config.get("contractor.machines.good")
        turns = config.get("contractor.capital_turns")
        for f in contracts.contractors(island, config):
            if not f.built or is_stopped(f):
                continue
            plan = {}
            for good, qty in sorted(machines.orders(island, config, f).items()):
                if offered.get(good, 0) <= 0:
                    _leave_out(island, WANTED, good, qty, facility_group(config, f))
                    continue
                limit = auction.band(prices.get(good, 1), width)[1]
                if good != machine:
                    limit = min(limit, machines.fuel_limit(island, config, f, good))
                if limit > 0:
                    plan[good] = (qty, limit)
            payer = payer_of(defs, config, f)
            name = facility_entity(f.id)
            if machine in plan:
                after = machines.owned(f) + plan[machine][0]
                fuel = machines.fuel_cash(island, config, f, after, turns)
                wages = next_payments(island, defs, config, f)
                plan = self._equipment_room(
                    island, ctx, f, payer, plan, machine, rate, turns, wages, fuel
                )
            for good, (qty, limit) in sorted(self._afford(island, payer, plan, rate, 0).items()):
                freight = freight_on(rate, good)
                party = Party(FACILITY, name, payer, freight, 0, f)
                party.reserved = gross_cost(limit, qty, freight, 0)
                funds.commit(island, payer, party.reserved)
                self._add(books_by_good, good, "buy", Order(qty, limit), party)

    @staticmethod
    def _trade_settled(
        island: IslandState, ctx: StageContext, rates: dict[int, int], start: int = 0
    ) -> None:
        """商社が島の市場で買った・売った量を、仕入れ値の記録に足す（運賃を含めて）。計画経済の島の
        国営の商社が仕入れ値より安く売った差は国庫が埋める（traders.cover_price_gap）。start から
        後の約定の記録だけを見る（燃料の買い足しの2巡目の分を後から足す）。"""
        found = {facility_entity(f.id): f for f in trade.traders_of(island, ctx.config)}
        if not found:
            return
        for record in island.trades[start:]:
            f = found.get(record.buyer)
            if f is not None:
                fee = freight_rates.fee(record.amount, rates.get(f.id, 0), record.good)
                cost = record.amount + fee
                traders.bought_home(f, record.good, record.quantity, cost)
            f = found.get(record.seller)
            if f is not None:
                cost = traders.sold_home(f, record.good, record.quantity)
                fee = freight_rates.fee(record.amount, rates.get(f.id, 0), record.good)
                received = record.amount - fee
                seller = entity_of(ctx.config, f)  # 国庫直轄の商社の売上は国庫に入る（FX-116）
                traders.cover_price_gap(island, f, seller, cost, received)
                traders.note_disposal(island, ctx.config, f, record.good, cost, received)

    @classmethod
    def _record_shortages(
        cls,
        books_by_good: dict[str, Book],
        results: dict[str, auction.Result],
        stale: dict[str, dict[int, int]],
    ) -> None:
        """施設が投入財を注文した分だけ買えなかったわけを economy["short"] に残す（次のターンの
        生産の段で、止まった理由として出す）。買えたうち今夜捨てられる分（stale）は、使えないので
        買えなかった量に数える。

        指値が約定価格（売り買いがなければ気配）より安かったか、次のターンまで持つ物が指値より
        高い希望価格で売れ残っていたのは price（高くて採算が合わない）、そうでなければ supply
        （売りに出ている量が足りない）。"""
        for good, book in sorted(books_by_good.items()):
            result = results.get(good)
            if (
                result is None
            ):  # 板寄せをしなかった財（売りが全部なくなった小売りに買い注文だけが残った）
                continue
            # 指値なしの売りは値段を問わないので、売れ残っていても「高い」の目安にならない
            # （残っているなら買えなかった買い手の指値は約定価格より安く、上の式で price になる）
            dear = [
                o.limit
                for i, (o, p) in enumerate(book.sells)
                if o.limit is not None and not cls._late(o, p) and o.quantity > result.sold[i]
            ]
            cheapest = min(dear) if dear else None
            for i, (order, party) in enumerate(book.buys):
                f = party.facility
                usable = result.bought[i] - stale.get(good, {}).get(i, 0)
                if party.kind not in (FACILITY, SITE) or f is None or usable >= order.quantity:
                    continue
                limit = auction.buy_limit(order, result.high)
                expensive = (result.supply > 0 and limit < result.price) or (
                    cheapest is not None and limit < cheapest
                )
                reason = "price" if expensive else "supply"
                if party.kind == SITE:  # 工事の資材（W-292。民営の工事が次のターンに指値を上げる）
                    if not f.built:
                        f.ext.setdefault(SITE_SHORT, {})[good] = reason
                    continue
                if party.fuel_reserve:
                    f.economy.setdefault("fuel_restock_short", {}).setdefault(good, reason)
                else:
                    f.economy.setdefault("short", {})[good] = reason

    # --- 約定 ---------------------------------------------------------------------

    @staticmethod
    def _stores(party: Party) -> bool:
        """買った物を在庫に置く買い手か（施設・工事・倉庫・住宅の資材）。家計はその場で食べ、海外の
        商人はその場で島の外へ持ち出す。"""
        if party.kind in (MERCHANT, UPKEEP):
            return False
        return party.kind != HOUSEHOLD or party.layer == "housing"

    @staticmethod
    def _late(order: Order, party: Party) -> bool:
        """持ち越せない売り（このターンの終わりに捨てられる分）か。"""
        if party.keeps:
            return False
        return party.expiring or (party.facility is not None and order.limit is None)

    @classmethod
    def _late_to_eaters(cls, book: Book, result: auction.Result) -> None:
        """このターンの終わりに捨てられる分の売りが、その場で食べる家計の買った量より多く売れたら、
        多い分を、約定価格で売れ残っていたほかの売りに回す（約定の量と値段は変わらない）。

        板寄せでは指値なしの売りが先に約定するので、家計の買う量より多く売りに出ていると、
        残りを工場が買い、使う前に捨てられていた（同じ値段で次のターンまで持つ物が売れ残って
        いても）。ほかの売りもなければそのまま工場が買い、捨てられた分は買えなかった量に数える
        （_record_shortages）。
        """
        late = [i for i, (o, p) in enumerate(book.sells) if cls._late(o, p) and result.sold[i]]
        if not late:
            return
        eaten = sum(result.bought[i] for i, (_, p) in enumerate(book.buys) if not cls._stores(p))
        excess = sum(result.sold[i] for i in late) - eaten
        spare = [
            (i, o.quantity - result.sold[i])
            for i, (o, p) in enumerate(book.sells)
            if not cls._late(o, p)
            and auction.sell_limit(o) <= result.price
            and o.quantity > result.sold[i]
        ]
        if excess <= 0 or not spare:
            return
        moved = proportional(min(excess, sum(q for _, q in spare)), spare)
        for i, qty in moved.items():
            result.sold[i] += qty
        total = sum(result.sold[i] for i in late)
        left = proportional(total - sum(moved.values()), [(i, result.sold[i]) for i in late])
        for i in late:
            result.sold[i] = left[i]

    @staticmethod
    def _transport_entity(island: IslandState, ctx: StageContext) -> tuple[str, int | None]:
        for f in island.facilities:
            if is_transport(ctx.config, f):
                return entity_of(ctx.config, f), f.id
        return ledger.GOV, None

    def _settle(
        self,
        island: IslandState,
        ctx: StageContext,
        good: str,
        book: Book,
        result: auction.Result,
        transport: tuple[str, int | None],
        bought: dict[str, int],
        routes: freight_rates.Routes,
    ) -> dict[int, int]:
        """約定を買い手と売り手の組ごとに払い、物を移す。在庫に置く買い手が今夜捨てられる分を
        買った量を、買い注文の番号ごとに返す（ほかに売りがなく、それしか買えなかったとき）。"""
        price = result.price
        # 国と国営の施設どうしの売り買いは、GDP では国の決めた値段と原価の安い方で数える（UI-136）
        worth = planning.at_cost(island, ctx.defs, ctx.config, {good: price})[good]
        carrier, carrier_id = transport
        life = ctx.defs.goods[good].get("shelf_life")
        expiry = None if life is None else ctx.turn - life  # この組まで、このターンの終わりに捨てる
        stale: dict[int, int] = {}
        for b, s, qty in self._pairs(island, book, result, routes):
            _, buyer = book.buys[b]
            sell, seller = book.sells[s]
            amount = money_of(price, qty)
            buyer_freight = part(amount, buyer.freight)
            seller_freight = part(amount, seller.freight)
            tax = part(amount, buyer.tax)
            # 計画経済の島の家計の買い物は、小売 − 卸 の差が取引税（国庫へ）か価格の補助（売り手に
            # 足りない分。市場の段の終わりにまとめて払う）になる（PL-60）
            levy, short = planning.split_gap(tax)
            paid = amount + buyer_freight + tax
            kind = "merchant" if seller.kind == MERCHANT else "sale"
            if buyer.kind == MERCHANT:
                kind = "merchant_export"
            entity = seller.payer.entity
            funds.pay(island, buyer.payer, entity, amount - short, kind, committed=True)
            funds.pay(island, buyer.payer, carrier, buyer_freight, "freight", committed=True)
            funds.pay(island, buyer.payer, ledger.GOV, levy, "tax_consumption", committed=True)
            if buyer.kind == HOUSEHOLD:
                number = seller.facility.id if seller.facility is not None else None
                planning.note_gap(island, levy, short, entity, number)
                # 記録だけ（W-346）: 暮らしの買い物は財ごとに、住宅の資材はまとめて
                if buyer.layer == "housing":
                    stats = island.stats
                    stats[HOUSEHOLDS_HOUSING] = stats.get(HOUSEHOLDS_HOUSING, 0) + paid
                else:
                    spent = island.scratch.setdefault(HOUSEHOLD_SPENT, {})
                    spent[good] = spent.get(good, 0) + paid
            (buyer.pool or buyer).reserved -= paid
            # 売り手の運賃は、いま受け取った代金から払う。国が、卸より安く据え置いた財を家計に売った
            # ときは、代金が運賃に足りないことがある（足りない分は政府の預金から戻す）
            if entity == ledger.GOV:
                funds.recall(island, seller_freight - ledger.money(island, ledger.GOV), owed=True)
            ledger.pay(island, entity, carrier, seller_freight, "freight")
            if carrier_id is not None:
                books.add(island, carrier_id, books.SALES, buyer_freight + seller_freight)
            island.economy.freight["paid"] = (
                island.economy.freight.get("paid", 0) + buyer_freight + seller_freight
            )
            # 施設の売りは、注文ごとの組を渡す: 指値なしの売りは今夜捨てられる組（古い順）、
            # 指値のある売りはそれ以外の組。国の倉庫の売りは、在庫に置く買い手（施設・工事・倉庫）
            # には今夜捨てられる組を最後に回して渡す（家計はその場で食べるので古い順のまま）
            if seller.facility is not None:
                last = None if self._late(sell, seller) else expiry
            else:
                last = expiry if self._stores(buyer) else None
            batches = self._take_from_seller(island, good, seller, qty, last, ctx)
            if expiry is not None and self._stores(buyer):
                spoiling = sum(q for made, q in batches if made <= expiry)
                if spoiling:
                    stale[b] = stale.get(b, 0) + spoiling
            if buyer.kind == FACILITY and buyer.facility is not None:
                power_fuel.acquire(ctx.defs, buyer.facility, good, qty, price, ctx.turn)
            self._give_to_buyer(
                island, good, buyer, batches, amount, buyer_freight, tax, bought, ctx
            )
            if worth < price:
                self._note_over_cost(island, ctx, buyer, seller, amount - money_of(worth, qty))
            if seller.facility is not None:
                books.add(island, seller.facility.id, books.SALES, amount)
                books.add(island, seller.facility.id, books.FREIGHT, seller_freight)
            elif seller.kind == MERCHANT:  # 海外の商人の代金は島の外に出る（輸入）
                # 計画経済の島で公定価格との差を政府が払った分は、商人に払った額と国際収支に
                # 入れる（GDP の輸入は、島の買い手が払った額のまま。生産の側と合わせる）
                gap = money_of(seller.gap, qty)
                funds.pay(island, MERCHANT_GAP, seller.payer.entity, gap, kind, committed=True)
                seller.reserved -= gap
                books.add_trade(island, "imports", good, amount)
                books.add_partner_trade(
                    island,
                    books.PARTNER_MERCHANT,
                    "imports",
                    good,
                    amount,
                    route=books.ROUTE_MERCHANT,
                )
                paid_out = amount + gap
                island.stats["trade.merchant"] = island.stats.get("trade.merchant", 0) + paid_out
                if gap:
                    total = island.stats.get("trade.merchant_gap", 0) + gap
                    island.stats["trade.merchant_gap"] = total
                balance.merchant(island, paid_out)  # 国際収支（フェーズ3-3）
            elif seller.kind == SUBSISTENCE:
                # 自給の農家が作って売った分は家計の生産（GDP の生産の側）と、一般の層の所得
                books.add_sector(island, books.SUBSISTENCE, "sales", amount)
                add_income(island, GENERAL, amount)
                stats = island.stats
                stats["subsistence.sold"] = stats.get("subsistence.sold", 0) + qty
            else:
                books.add_sector(island, books.WAREHOUSE, "sales", amount)
            if buyer.kind == MERCHANT:  # 海外の商人の代金は島の外から入る（輸出。W-186 回4）
                # 計画経済の島で商人の指値と公定価格の差は、政府（貿易の項目）が受け取る。GDP の
                # 輸出は売り手の受け取った額のまま（輸入の側と合わせる）
                gap = money_of(buyer.gap, qty)
                funds.pay(island, buyer.payer, ledger.GOV, gap, kind, committed=True)
                buyer.reserved -= gap
                books.add_trade(island, "exports", good, amount)
                books.add_partner_trade(
                    island,
                    books.PARTNER_MERCHANT,
                    "exports",
                    good,
                    amount,
                    route=books.ROUTE_MERCHANT,
                )
                received = amount + gap
                stats = island.stats
                stats["trade.merchant_sold"] = stats.get("trade.merchant_sold", 0) + received
                if gap:
                    stats["trade.merchant_premium"] = stats.get("trade.merchant_premium", 0) + gap
                balance.merchant_export(island, received)  # 国際収支
            island.trades.append(TradeRecord(good, buyer.name, seller.name, qty, amount))
        return stale

    @staticmethod
    def _pairs(
        island: IslandState, book: Book, result: auction.Result, routes: freight_rates.Routes
    ) -> list[tuple[int, int, int]]:
        """約定を、道のりの近い買い手と売り手の組から順に割り当てる（運賃の率は注文のときに
        決めた見込みのままなので、払う額は変わらない。どこからどこへ運んだかの記録が変わる）。
        国の倉庫は首都にあり、家計には一番近い住んでいるマスへ運ぶ。海外の商人の買いは、施設の
        売りが尽きてから国の倉庫と備蓄の売りに回す。

        持ち越せずに指値なしで出した売り（このターンの終わりに捨てられる分）は、その場で食べる
        家計に先に回し、在庫に置く買い手（施設・工事・倉庫）には、ほかの売りが尽きてから回す。
        在庫に置く買い手が買うと、使う前に捨てられるため。"""
        far = 10**6
        tier = 10**7  # 道のりより大きい。組の順を先に分ける

        def where(party: Party) -> list[tuple[int, int]] | str | None:
            """荷の出発・行き先のマス（港がいくつもあれば全部。一番近い港から数える。W-317）。"""
            if party.sites:
                return list(party.sites)
            if party.site is not None:
                return [party.site]
            if party.facility is not None and fac.located(party.facility):
                return [fac.position(party.facility)]
            if party.kind == HOUSEHOLD:
                return "homes"
            return [island.capital] if island.capital is not None else None

        buyers = [where(p) for _, p in book.buys]
        sellers = [where(p) for _, p in book.sells]

        stores = [Market._stores(p) for _, p in book.buys]
        late = [Market._late(o, p) for o, p in book.sells]
        exporters = [p.kind == MERCHANT for _, p in book.buys]
        makers = [p.facility is not None for _, p in book.sells]

        def distance(b: int, s: int) -> int:
            origin, goal = sellers[s], buyers[b]
            if exporters[b] and not makers[s]:
                # 海外の商人は作り手（施設の売り）から買い、国の倉庫と備蓄の売りはほかの買い手に回す
                # （W-186 回4。輸出業者は作り手から仕入れる）
                return 3 * tier + far
            if stores[b]:
                rank = 2 if late[s] else 0
            else:
                rank = 0 if late[s] else 1
            if not isinstance(origin, list) or goal is None:
                return rank * tier + far
            d = routes.to_homes(origin) if goal == "homes" else routes.reach(origin, goal)
            return rank * tier + (far if d is None else d)

        return auction.match_nearest(result.bought, result.sold, distance)

    @staticmethod
    def _take_from_seller(
        island: IslandState,
        good: str,
        seller: Party,
        qty: int,
        last_until: int | None = None,
        ctx: StageContext | None = None,
    ) -> list:
        if seller.kind in (MERCHANT, SUBSISTENCE):  # 海外の商人・自給の農家は、このターンの物を渡す
            assert ctx is not None
            brought: dict[str, list[list[int]]] = {}
            stock.add(brought, good, qty, ctx.turn, ctx.defs.goods)
            return brought.get(good, [])
        if seller.facility is not None:
            batches = stock.take_batches(seller.facility.stock, good, qty, last_until)
            books.stock_moved(island, seller.facility.id, good, -qty)
            return batches
        return stock.take_batches(island.warehouse, good, qty, last_until)

    @staticmethod
    def _note_over_cost(
        island: IslandState, ctx: StageContext, buyer: Party, seller: Party, amount: int
    ) -> None:
        """UI-136: 国と国営の施設どうしの売り買いで、国が決めた値段が原価を超えた分 amount を、GDP
        から引くために残す。家計・民営の会社・海外の商人・自給の農家が払った分や受け取った分と、国営の
        商社が輸出のために買った荷（買った値段で数える。FX-106）は、払った額のまま。"""
        if buyer.kind in (HOUSEHOLD, MERCHANT) or seller.kind in (MERCHANT, SUBSISTENCE):
            return
        for party in (buyer, seller):
            if party.facility is not None and party.facility.owner == OWNER_PRIVATE:
                return
        if buyer.facility is not None and trade.is_trader(ctx.config, buyer.facility):
            return
        if buyer.kind == UPKEEP or (buyer.kind == FACILITY and not buyer.public):
            assert buyer.facility is not None  # 分け方は _give_to_buyer と同じ
            goes: int | str = buyer.facility.id
        elif buyer.kind == FACILITY:
            goes = "government"
        elif buyer.kind == STORE:
            goes = "warehouse"
        else:
            goes = "construction"
        books.note_over_cost(
            island, seller.facility.id if seller.facility is not None else None, goes, amount
        )

    @staticmethod
    def _unretailed(island: IslandState) -> tuple[str, ...]:
        """小売りを通さない物（サービスと、最後に小売りそのもの）。"""
        return tuple(island.scratch.get(retail.UNRETAILED, ()))

    @staticmethod
    def _give_to_buyer(
        island: IslandState,
        good: str,
        buyer: Party,
        batches: list,
        amount: int,
        freight: int,
        tax: int,
        bought: dict[str, int],
        ctx: StageContext,
    ) -> None:
        qty = sum(q for _, q in batches)
        if (
            buyer.by_estimate
            and qty > 0
            and (buyer.estimate or not reprice_by_estimate_on(ctx.config))
        ):
            done = island.scratch.setdefault(SITE_BOUGHT, {})
            done[good] = done.get(good, 0) + qty
        if buyer.kind == FACILITY and buyer.public:
            # 公務の施設（学校と大学）の教材は政府の消費（GDP の支出の側）。施設の在庫に数えない
            assert buyer.facility is not None
            stock.put_batches(buyer.facility.stock, good, batches)
            books.add_sector(island, books.GOVERNMENT, "goods", amount)
            books.add_sector(island, books.GOVERNMENT, "freight", freight)
        elif buyer.kind == FACILITY:
            assert buyer.facility is not None
            stock.put_batches(buyer.facility.stock, good, batches)
            books.stock_moved(island, buyer.facility.id, good, qty)
            books.add(island, buyer.facility.id, books.PURCHASES, amount)
            books.add(island, buyer.facility.id, books.FREIGHT, freight)
        elif buyer.kind == SITE:
            assert buyer.facility is not None
            stock.put_batches(buyer.facility.stock, good, batches)
            books.add_sector(island, CONSTRUCTION, "materials", amount)
            books.add_sector(island, CONSTRUCTION, "freight", freight)
            f = buyer.facility
            f.economy["capital"] = f.economy.get("capital", 0) + amount + freight
        elif buyer.kind == REPAIR:
            # 傷んだ設備を直す資材（回6）: そのまま設備に入れ、設備の額に足す（GDP では工事）
            assert buyer.facility is not None
            bought_repairs = island.scratch.setdefault(REPAIR, [])
            bought_repairs.append((buyer.facility, good, qty, amount + freight))
            books.add_sector(island, CONSTRUCTION, "materials", amount)
            books.add_sector(island, CONSTRUCTION, "freight", freight)
            stats = island.stats
            stats["equipment.repair"] = stats.get("equipment.repair", 0) + amount + freight
        elif buyer.kind == UPKEEP:
            # 設備の保守（設計書 17）: その場で使う。国の施設の分は政府が払うので、同じ額を補助に
            # 付ける（施設の損益は変わらず、付加価値からは仕入れとして引く）
            assert buyer.facility is not None
            producer_services.record(island, buyer.facility, qty, amount)
            books.add(island, buyer.facility.id, books.PURCHASES, amount)
            if buyer.payer.entity == ledger.GOV and is_self_supporting(buyer.facility):
                books.add(island, buyer.facility.id, books.SUBSIDY, amount)
            stats = island.stats
            stats["upkeep.paid"] = stats.get("upkeep.paid", 0) + amount
            stats["upkeep.hours"] = round(stats.get("upkeep.hours", 0) + from_milli(qty), 3)
        elif buyer.kind == WORKS:
            infrastructure.received(island, good, batches)
            books.add_sector(island, CONSTRUCTION, "materials", amount)
            books.add_sector(island, CONSTRUCTION, "freight", freight)
        elif buyer.kind == PUBLIC_HOUSING:
            stock.put_batches(pub.state(island)["stock"], good, batches)
            books.add_sector(island, CONSTRUCTION, "materials", amount)
            books.add_sector(island, CONSTRUCTION, "freight", freight)
        elif buyer.kind == REBUILD:
            stock.put_batches(politics.rebuild_stock(island), good, batches)
            books.add_sector(island, CONSTRUCTION, "materials", amount)
            books.add_sector(island, CONSTRUCTION, "freight", freight)
        elif buyer.kind == MERCHANT:
            pass  # 海外の商人は島の外へ持ち出す（輸出の額は約定のところで数える）
        elif buyer.kind == HOUSEHOLD and buyer.layer == "housing":
            stock.put_batches(island.economy.housing.setdefault("stock", {}), good, batches)
            books.add_sector(island, books.HOUSEHOLDS, "housing", amount)
            books.add_sector(island, books.HOUSEHOLDS, "freight", freight)
        elif buyer.kind == HOUSEHOLD:
            eaten = island.scratch.setdefault("household_goods", {})
            layer_goods = eaten.setdefault(buyer.layer, {})
            layer_goods[good] = layer_goods.get(good, 0) + qty
            bought[good] = bought.get(good, 0) + qty
            free = Market._unretailed(island)
            if good not in free:  # 小売りを通す品物の量を、島の初めの値段で数える（FM-38）
                spent = island.scratch.setdefault(retail.SPENT, {})
                prices = retail.base_prices(island, ctx.defs, ctx.config)
                price = prices.get(good, ctx.config.get("market.initial_prices.default"))
                spent[buyer.layer] = spent.get(buyer.layer, 0) + money_of(price, qty)
            elif free and good == free[-1]:  # 小売りに払った額
                paid = island.scratch.setdefault(retail.PAID, {})
                paid[buyer.layer] = paid.get(buyer.layer, 0) + amount + tax
            books.add_sector(island, books.HOUSEHOLDS, "goods", amount)
            books.add_sector(island, books.HOUSEHOLDS, "freight", freight)
            books.add_sector(island, books.HOUSEHOLDS, "tax", tax)
        else:
            stock.put_batches(island.warehouse, good, batches)
            books.add_sector(island, books.WAREHOUSE, "purchases", amount)

    # --- 市場の後 -------------------------------------------------------------------

    @staticmethod
    def _consumption_result(book: Book | None, result: auction.Result) -> auction.Result:
        """需要と品不足の判断から買い足しを除く。約定・払い・売り手の販売量は実数のまま。"""
        if book is None:
            return result
        ordered = sum(o.quantity for o, p in book.buys if p.fuel_reserve or p.stockpile)
        filled = sum(
            result.bought[i] for i, (_, p) in enumerate(book.buys) if p.fuel_reserve or p.stockpile
        )
        return replace(result, demand=result.demand - ordered, volume=result.volume - filled)

    @staticmethod
    def _keep_reserves(
        island: IslandState,
        ctx: StageContext,
        books_by_good: dict[str, Book],
        results: dict[str, auction.Result],
    ) -> None:
        """発電所の燃料の備えの買いを、財ごとにこのターンの控えに書く（FM-97。power_fuel の
        Reserves。wanted・burned・reserve_short が読む）。

        2 巡目の備えの買いは、同じ発電所が 1 巡目に使う分として注文して、市場でも国の倉庫からも
        手に入らなかった量も含むので、その分は引く（もう市場の記録の買いたい量と買えなかった量に
        入っている）。言い値の買い足し（FM-103）は、もう数えた使う分と備えの買いの一部なので足さない。"""
        seen = {}
        for good, book in sorted(books_by_good.items()):
            result = results.get(good)
            if result is None:
                continue
            asked: dict[int, int] = defaultdict(int)  # 施設 → 1 巡目に使う分として注文した量
            late: dict[int, int] = defaultdict(int)  # 施設 → 言い値で買い足した量（FM-103）
            for i, (order, party) in enumerate(book.buys):
                if party.kind != FACILITY or party.facility is None:
                    continue
                if party.at_ask:
                    late[party.facility.id] += result.bought[i]
                elif not party.fuel_reserve:
                    asked[party.facility.id] += order.quantity
            ordered = short = burned = 0
            for i, (order, party) in enumerate(book.buys):
                f = party.facility
                # 海運業が売れ残りから買う船の燃料（SH-08）は、発電所の備えではない
                if not party.fuel_reserve or f is None or not power_fuel.is_thermal(ctx.defs, f):
                    continue
                if party.at_ask:
                    continue
                # 2 巡目の前に手に入れた量（市場と国の倉庫から）
                got = power_fuel.acquired(f, good, ctx.turn) - result.bought[i] - late[f.id]
                missed = max(0, asked[f.id] - got)
                extra = max(0, order.quantity - missed)
                ordered += extra
                short += max(0, order.quantity - result.bought[i] - missed)
                burned += min(extra, max(0, party.fuel_use - asked[f.id]))
            if ordered:
                seen[good] = power_fuel.Reserves(ordered, short, burned)
        island.scratch[power_fuel.RESERVES] = seen

    @staticmethod
    def _imports_sold(
        books_by_good: dict[str, Book], results: dict[str, auction.Result]
    ) -> dict[str, int]:
        """船で国の倉庫に届いた腐る物の売りが、このターンに売れた量（財 → 量）。"""
        sold: dict[str, int] = {}
        for good, book in books_by_good.items():
            for i, (_, party) in enumerate(book.sells):
                if party.kind == STORE and party.layer == IMPORTED:
                    sold[good] = sold.get(good, 0) + results[good].sold[i]
        return sold

    @staticmethod
    def _foreign_supply(
        config: GameConfig, books_by_good: dict[str, Book], results: dict[str, auction.Result]
    ) -> dict[str, list[int]]:
        """財 → [島の外から来た売りの量, そのうち売れた量]。島の外から来た売りは、海外の商人の売りと
        商社の売り（輸入した物と、圏で売れ残って島に戻した輸出の荷）。商社が輸出の向きと狙う量を
        決めるとき、島の売りから除く（traders.FOREIGN_SUPPLY。試し遊び1回目）。"""
        out: dict[str, list[int]] = {}
        for good, book in sorted(books_by_good.items()):
            result = results.get(good)
            if result is None:
                continue
            for i, (order, party) in enumerate(book.sells):
                f = party.facility
                if party.kind == MERCHANT or (f is not None and trade.is_trader(config, f)):
                    entry = out.setdefault(good, [0, 0])
                    # 値引きの売り（FX-64）は、ふだんの売りに出した荷の出し直し（売れた量だけ）
                    if not party.clearance:
                        entry[0] += order.quantity
                    entry[1] += result.sold[i]
        return out

    @staticmethod
    def _trader_short(
        config: GameConfig, books_by_good: dict[str, Book], results: dict[str, auction.Result]
    ) -> dict[str, int]:
        """財 → 商社の輸出の買いのうち買えなかった量（traders.TRADER_SHORT）。島の行列（輸入が
        要るか）を数えるときに除く（計画経済の輸出の計画 PL-62: 除かないと、輸出の買いが届かない
        分が「輸入が要る」に数えられ、輸出の財を輸入の向きに変えていた）。"""
        out: dict[str, int] = {}
        for good, book in sorted(books_by_good.items()):
            result = results.get(good)
            if result is None:
                continue
            for i, (order, party) in enumerate(book.buys):
                f = party.facility
                if f is not None and trade.is_trader(config, f):
                    short = order.quantity - result.bought[i]
                    if short > 0:
                        out[good] = out.get(good, 0) + short
        return out

    @staticmethod
    def _trader_sales(
        island: IslandState,
        ctx: StageContext,
        books_by_good: dict[str, Book],
        results: dict[str, auction.Result],
    ) -> None:
        """商社の輸入した荷の売れ残り（FX-64）と、島の市場の本当の品不足（FX-65）を残す。

        売れ残りは、商社ごと・財ごとに、ふだんの指値で出した量と売れた量、値引き（アウトレット）で
        出した量と売れた量（傷みかけの指値なしの売りは数えない。traders.record_home_sales）。本当の
        品不足は、買いたい量 − 約定した量（市場の記録）から、指値が約定の値段より安くて買えなかった
        量と、商社の輸出の買い残しを除いた量（売り手の指値が高くて買わなかった分と、島の外の引き合いを
        品不足に数えない）。"""
        config = ctx.config
        records = {m.good: m for m in island.markets}
        short: dict[str, int] = {}
        for good, record in records.items():
            unmet = max(0, unmet_demand(island, config, record))
            book, result = books_by_good.get(good), results.get(good)
            if unmet > 0 and book is not None and result is not None:
                below = sum(
                    order.quantity - result.bought[i]
                    for i, (order, party) in enumerate(book.buys)
                    if not party.fuel_reserve
                    and not party.stockpile
                    and party.kind != MERCHANT
                    and result.bought[i] < order.quantity
                    and (
                        # 商社の輸出の買い残しは国内の品不足ではない（輸出する財を同じ島が輸入で
                        # 積み増さないように。値段によらず除く）
                        (party.facility is not None and trade.is_trader(config, party.facility))
                        or (
                            result.supply > 0
                            and auction.buy_limit(order, result.high) < result.price
                        )
                    )
                )
                unmet = max(0, unmet - below)
            if unmet > 0:
                short[good] = unmet
        island.scratch[traders.TRUE_SHORT] = short
        traders_ = trade.traders_of(island, config)
        if not traders_:
            return
        sales: dict[tuple[int, str], list[int]] = {}
        for good, book in books_by_good.items():
            result = results.get(good)
            if result is None:
                continue
            for i, (order, party) in enumerate(book.sells):
                f = party.facility
                if f is None or order.limit is None or not trade.is_trader(config, f):
                    continue
                entry = sales.setdefault((f.id, good), [0, 0, 0, 0])
                at = 2 if party.clearance else 0
                entry[at] += order.quantity
                entry[at + 1] += result.sold[i]
        for f in traders_:
            for good in sorted(traders.goods_of(f)):
                found = sales.get((f.id, good), [0, 0, 0, 0])
                traders.record_home_sales(
                    island, ctx.defs, config, f, good, (found[0], found[1], found[2], found[3])
                )

    @staticmethod
    def _imports_left(island: IslandState, sold: dict[str, int]) -> None:
        """市場に出す残りから売れた量を引く。傷んで捨てられ倉庫に残っていない分も除く。"""
        left = trade.to_market(island)
        for good in sorted(left):
            qty = min(left[good] - sold.get(good, 0), stock.total(island.warehouse, good))
            if qty > 0:
                left[good] = qty
            else:
                del left[good]
        if not left:
            island.ext.get(trade.KEY, {}).pop(trade.TO_MARKET, None)

    @staticmethod
    def _contract_sales(
        island: IslandState,
        ctx: StageContext,
        books_by_good: dict[str, Book],
        results: dict[str, auction.Result],
    ) -> None:
        """契約で届いて市場に出した傷まない荷の売れ行きの見込みと、持ちすぎのターンを数える（MK-66）。
        次のターンの値引き（contract_clearance）が読む。

        数え方は商社の輸入の荷（FX-64。traders.record_home_sales）に同じ: 売れ残り（ふだんの売りに
        出して、どちらの板寄せでも売れなかった量）が線（売れ行きの見込み × market.inventory_turns ×
        market.clearance_ratio。数え始めた後は、始めたときの線。market.clearance_line_rises が入
        なら、見込みが戻った分だけ上げる）を超えていれば数え、超えていなければ値引きをやめる。
        値引きで出した分が売れ残れば、止まりの値に着くまで、値下げの段を 1 つずつ進める。値引きで
        売れた分は見込みに入れない。値段の上限か下限のある財は値引きしない（MK-41 に同じ）。
        売り切った物の控えは消す。"""
        book = trade.market_book(island)
        if not book:
            return
        left = trade.to_market(island)
        for good in [g for g in book if g not in left]:
            del book[good]
        if not book:
            island.ext[trade.KEY].pop(trade.MARKET_BOOK)
            return
        settings = ctx.config.get("market")
        on = contract_clearance_on(island, ctx)
        for good, entry in sorted(book.items()):
            result = results.get(good)
            offered = sold = cut_offered = cut_sold = 0
            for i, (order, party) in enumerate(books_by_good[good].sells if result else ()):
                if party.kind != STORE or party.layer != IMPORTED:
                    continue
                if party.clearance:
                    cut_offered += order.quantity
                    cut_sold += result.sold[i]
                else:
                    offered += order.quantity
                    sold += result.sold[i]
            if offered <= 0:
                continue
            before = entry.get("expected", sold)
            change = round_money((sold - before) * settings["sales_smoothing"])
            entry["expected"] = expected = before + change
            line = entry.get("line")
            if line is None or settings["clearance_line_rises"]:
                normal = round(expected * inventory_turns(ctx, good))
                line = max(line or 0, round(normal * settings["clearance_ratio"]))
            stopped = not on or any(Market._controls(island, ctx, good))
            if stopped or offered - sold - cut_sold <= line:
                for key in ("line", "turns", "start", "steps"):
                    entry.pop(key, None)
                continue
            entry["line"], entry["turns"] = line, entry.get("turns", 0) + 1
            if cut_sold < cut_offered:
                cut, least = contract_asks(entry, settings)
                if cut > least:  # 止まりの値に着いたら、段を進めない（FX-64 に同じ）
                    entry["steps"] += 1

    @staticmethod
    def _spoil(island: IslandState, ctx: StageContext) -> None:
        """持ち越せる期間を過ぎた在庫を、施設・国の倉庫から捨てる。商社の荷は、持っている量と
        仕入れ値からも外す（回4。外さずにいて、傷んで無くなった食べ物を持っているつもりで輸入の
        注文を出さず、向きも替えられないまま飢饉になった島があった）。"""
        spoiled: dict[str, int] = {}
        for f in sorted(island.facilities, key=lambda f: f.id):
            for good, qty in stock.spoil(f.stock, ctx.turn, ctx.defs.goods).items():
                spoiled[good] = spoiled.get(good, 0) + qty
                if f.built and not is_public_service(ctx.defs, f):
                    books.stock_moved(island, f.id, good, -qty)
                if trade.is_trader(ctx.config, f) and good in traders.goods_of(f):
                    traders.take_cost(traders.goods_of(f)[good], qty)
        for good, qty in stock.spoil(island.warehouse, ctx.turn, ctx.defs.goods).items():
            spoiled[good] = spoiled.get(good, 0) + qty
        unused = services.good_of(ctx.config)  # 売れ残ったサービスは傷んだのでなく、使われなかった
        for good, qty in sorted(spoiled.items()):
            if good == unused:
                island.stats["services.unused"] = from_milli(qty)
                continue
            if good == producer_services.good_of(ctx.config):
                island.stats["producer_services.unused"] = from_milli(qty)
                continue
            island.log.append(LogEntry("goods_spoiled", {"good": good, "amount": from_milli(qty)}))

    @staticmethod
    def _out_of_money(book: Book | None, result: auction.Result) -> int:
        """海外の商人の買い注文のうち、指値が約定価格（気配）より安くて買えなかった量。島の需要には
        数えない（輸出の値段より高い島では商人は買わない。品切れ・値上げ・作り始めの見方に入れない）。"""
        if book is None:
            return 0
        return sum(
            order.quantity - result.bought[i]
            for i, (order, party) in enumerate(book.buys)
            if party.kind == MERCHANT and auction.buy_limit(order, result.high) < result.price
        )

    @staticmethod
    def _one_sided_quote(
        island: IslandState,
        ctx: StageContext,
        good: str,
        book: Book,
        result: auction.Result,
        demand: int,
    ) -> tuple[int | None, int | None]:
        """片側にだけ注文があったとき、受け入れやすい指値を次の基準の値段にする（W-290）。

        買いだけの月は、国庫直轄の買い（払い手が政府）を数えない。返すのは（気配, 国営の独立
        採算の施設の買いを除いた気配）。2 つが違えば、気配を上げたのは国営の施設の買い
        （W-333。_record が market.quote_without_state_firms で上げ過ぎを止める）。売りだけの月も
        国の売りは数えないが、契約で届いて市場に出している荷は、国が値札を決めた売りでなく島の今の
        値段の売りなので、MK-66 が入なら数える（数えないと、今の値段で売れ残っているのに、ほかの
        売り手の高い値札へ向けて値段が上がる）。契約の荷の控え（trade.market_book）の無い財は、
        今どおり数えない（閉じた施設から引き取った在庫だけのとき）。"""
        if result.volume > 0 or any(Market._controls(island, ctx, good)):
            return None, None
        private = None
        if demand > 0 and result.supply <= 0:
            limits = [
                (
                    order.limit,
                    party.facility is not None and owner_entity(party.facility) == ledger.GOV,
                )
                for order, party in book.buys
                if order.limit
                and order.quantity > 0
                and not party.fuel_reserve
                and party.payer.entity != ledger.GOV
                and (party.kind != MERCHANT or order.limit >= result.price)
            ]
            target = max((lim for lim, _ in limits), default=None)
            private = max((lim for lim, state in limits if not state), default=None)
        elif demand <= 0 and result.supply > 0:
            landed = contract_clearance_on(island, ctx) and good in trade.market_book(island)
            target = min(
                (
                    order.limit
                    for order, party in book.sells
                    if order.limit
                    and order.quantity > 0
                    and not party.clearance
                    and not party.expiring
                    and (
                        party.payer.entity != ledger.GOV
                        or (landed and party.kind == STORE and party.layer == IMPORTED)
                    )
                ),
                default=None,
            )
        else:
            return None, None
        if target is None:
            return None, None
        low, high = auction.band(
            island.economy.prices.get(good, 1), to_basis(ctx.config.get("market.band"))
        )
        if demand <= 0:
            private = target
        quote = min(max(target, low), high)
        return quote, (None if private is None else min(max(private, low), high))

    @staticmethod
    def _record(
        island: IslandState,
        ctx: StageContext,
        books_by_good: dict[str, Book],
        results: dict[str, auction.Result],
        bought: dict[str, int],
    ) -> None:
        supply = {}
        prices = island.economy.prices
        # W-290 の片側だけの気配（market.one_sided_quote）
        planned = planning.is_planned(island, ctx.defs)
        quote_one_side = (
            bool(ctx.config.get("market").get("one_sided_quote", False)) and not planned
        )
        if power_fuel.reserve_in_demand(ctx.config) and (
            not planned or power_fuel.reserve_in_plan(ctx.config)
        ):
            Market._keep_reserves(island, ctx, books_by_good, results)
        quoted = set()
        # W-333（MK-50）: 国営の独立採算の施設の買いが上げた気配は、売り手の候補がいて、前の値段が
        # 一番高い候補の値段の market.state_quote_candidate_ratio 倍より安いときだけ残す。
        # 財 → （気配の前の値段, 国営の施設を除いた気配, 記録）
        state_cap = bool(ctx.config.get("market").get("quote_without_state_firms", False))
        state_rising: dict[str, tuple[int, int | None, MarketRecord]] = {}
        wanted = dict(island.scratch.get(WANTED, {}))  # 売りに出ていなくて注文しなかった量
        # MK-69（W-470）: 安い指値の買いで気配が付いても、注文しなかった買い手もいるので上げ探りを
        # 続ける財 → 気配の前の値段
        past_bids = bool(ctx.config.get("market").get("search_past_bids", False))
        searching: dict[str, int] = {}
        for good in sorted(set(results) | set(wanted)):
            result = results.get(good)
            if result is None:  # 売りも買いの注文もなかったが、あれば買いたい人がいた
                carried = Market._within_controls(island, ctx, good, prices.get(good, 1))
                prices[good] = carried
                record = MarketRecord(good, carried, 0, wanted[good], 0, PRICE_CARRY)
                record.buyers = _with_left_out(island, good, {}, WANTED)
                island.markets.append(record)
                continue
            before = prices.get(good, 1)
            book = books_by_good.get(good)
            signal = Market._consumption_result(book, result)
            own = signal.demand - Market._out_of_money(book, result)
            demand = own + (wanted.get(good, 0) if result.supply <= 0 else 0)
            demand += island.scratch.get(UNPLACED, {}).get(good, 0)
            # 値引きの売りがあったときは、ふだんの板寄せ（1回目）の値段を市場の値段とする（MK-41。
            # _outlet。在庫処分の安値は相場に数えない）
            price = island.scratch.get(CLEARANCE, {}).get(good, result.price)
            if result.volume <= 0:  # 約定のない月の持ち越し・気配も、統制の値幅の外に残さない
                price = Market._within_controls(island, ctx, good, price)
            kind = _kind(result)
            if quote_one_side and book is not None:
                quote, private = Market._one_sided_quote(island, ctx, good, book, result, own)
                if quote is not None:
                    price, kind = quote, PRICE_QUOTE
                    quoted.add(good)
                    if past_bids and result.supply <= 0 and wanted.get(good, 0) > 0:
                        # 売りに出れば今の値段でも買いたい人がいるので、注文の指値へは下げない
                        searching[good] = before
                        if quote <= before:
                            price, kind = before, PRICE_CARRY
            record = MarketRecord(good, price, result.volume, demand, result.supply, kind)
            if state_cap and good in quoted and quote != private and price > before:
                state_rising[good] = (before, private, record)
            # 本当の買えなかった量（買い足しと備えの買いを除いた約定量で。unmet_demand）
            record.unmet = max(0, demand - signal.volume)
            island.scratch.setdefault(UNMET, {})[good] = (
                demand,
                result.volume,
                demand - signal.volume,
            )
            if book is not None:
                groups = _by_group(ctx.config, book.buys, result.bought, result)
                added = (WANTED, UNPLACED) if result.supply <= 0 else (UNPLACED,)
                record.buyers = _with_left_out(island, good, groups, *added)
                record.sellers = _by_group(ctx.config, book.sells, result.sold)
            island.markets.append(record)
            supply[good] = result.supply
            if good in quoted or (own > 0 and result.supply > 0):
                # 約定しなくても気配で値段が動く
                prices[good] = price
            elif own > 0:
                wanted[good] = wanted.get(good, 0) + own
        from hakoniwa_core.modules import firms  # firms は market を読むので、ここで

        # 買いたい人がいるのに売りに出なかった財は、島で作り始められる一番安い値段
        # （_supply_floors）が今の値段以上なら、値幅の上端まで上げる（作って採算が合う値段まで
        # 1ターンに値幅ずつ上がり、作り始める）。商社がいれば、輸入が引き合う値段も作る施設の
        # 変動費と同じに見る（フェーズ3-1）
        width = to_basis(ctx.config.get("market.band"))
        rates = freight_rates.facility_rates(island, ctx.defs, ctx.config)
        # 売りに出ているのに買い手のいなかった財（指値のある売りの一番安い指値。今夜捨てられる分の
        # 指値なしの売りは、売り手が付けた値段ではないので見ない）
        idle = {}
        for good, result in results.items():
            if good in quoted or result.supply <= 0 or good not in books_by_good:
                continue
            signal = Market._consumption_result(books_by_good[good], result)
            if signal.demand > Market._out_of_money(books_by_good[good], result):
                continue
            # 売り手が受け入れる一番安い値段は、指値でなく作る費用（unit_floor に運賃を足した額）。
            # 指値は前の値段の値幅の中に縛られるので、輸出が引き合う値段が島の値段の値幅の下端より
            # 安いと、作る費用で引き合う輸出があっても島の値段がいつまでも下がらなかった（造船所
            # の売れ残った船。島に買い手がなく、島の値段が費用の 2〜3 倍のまま 100 ターン以上
            # 止まった）
            # 値引きの売り（MK-41）は数えない（在庫処分の安値で輸出の値段まで下げない）
            asks = [
                _lowest_ask(ctx, island, o, party, good)
                for o, party in books_by_good[good].sells
                if o.limit is not None and not party.clearance and not party.expiring
            ]
            if asks:
                idle[good] = min(asks)
        found: dict[str, traders.Prospect] = {}
        if (wanted or idle) and traders.traders_of(island, ctx.config, ctx.turn):
            found = traders.prospects(island, ctx.defs, ctx.config)
        # 商社がいて、輸出が引き合う値段（Prospect.export_limit）が売りの一番安い指値以上なのに、
        # 島の値段がそれより高い財は、値幅の下端まで下げる（輸入の側と同じく1ターンに値幅ずつ。
        # 値段が輸出の値段まで下がると、商社が輸出する物を買い始める。フェーズ3-1。前は売りしか
        # ない財の値段が動かず、圏に買い手がいても輸出されなかった）
        for good, ask in sorted(idle.items()):
            p = found.get(good)
            price = prices.get(good, 1)
            if p is not None and p.export_bloc is not None and ask <= p.export_limit < price:
                # 下限（price_floor）より下では売れないので、下げる先は下限まで（不具合報告 #16）
                lowered = auction.band(price, width)[0]
                prices[good] = Market._within_controls(island, ctx, good, lowered)
        no_sellers: dict[str, int] = {}  # 上限が低くて売り手の候補がない財 → 一番安い候補の値段
        import_needs_order = bool(ctx.config.get("market").get("import_floor_needs_order", False))
        entry_supply = None

        def candidates(good: str, price: int, more: float = 0.0) -> list[int]:
            """売りに出なかった財 good を作り始める・輸入する・参入する売り手の候補の値段。more は、
            参入に見合う値段に足す割合（MK-69）。"""
            nonlocal entry_supply
            floors = Market._supply_floors(island, ctx, good, prices, rates)
            if good in found and found[good].import_floor > 0:
                landed = found[good].import_floor
                # W-200: 輸入が引き合う値段が今の値段より安くても、前のターンに島の商社が
                # 輸入しようとして、外貨・お金・扱える重さ・船などでどれも注文を出せなかった
                # 財では輸入は来ないので、上げ止めの候補にしない（外貨のない島で、肉の品切れの
                # 9 割前後が買えない輸入の値段で上げ止まり、新しい牧場の参入の値段まで
                # 上がらなかった。12-02 掲示板 #7814・#7826）。今の値段以上の候補は上げを
                # 止めないので、そのまま残す
                if not (
                    import_needs_order
                    and landed < price
                    and traders.import_blocked(island, ctx.config, good, ctx.turn)
                ):
                    floors.append(landed)
            # 新しく建つ施設が参入に見合う値段も、作り始める値段の候補にする（W-186 回2。島で
            # 作る施設がなくなった財も、参入が見合うまで1ターンに値幅ずつ上がる）
            # ここで動かすのは値段だけで、施設・輸入契約・工事は変わらない。
            # 差し替えた式が島を書き換える場合は、財ごとに調べ直す。
            if entry_supply is None and ctx.formulas.get("entry_return") is firms.entry_return:
                entry_supply = firms.EntrySupply(island, ctx)
            entering = firms.entry_price(island, ctx, good, entry_supply)
            if entering is not None:
                floors.append(round_money(entering * (1 + more)) if more else entering)
            return floors

        # W-333（MK-50）: 国営の独立採算の施設は足りない分を政府の出資で埋めてもらえるので、売り手が
        # 出てこない財でも値幅の上端で買い続け、気配だけで値段が毎月 1 割ずつ上がった（small 種 2 の
        # 島 2 の石炭 46.7 万 → 64 億、出資の国債を中央銀行が引き受けお金の量が 433 兆）。
        # 1 回目の形（国営の施設の買いを気配に全く数えない）は、化学品・アルミニウム・自動車など
        # 国営の施設だけが買う財の値段が上がらず、売り手を呼べずに品切れの崩れが増えた
        # （w333-1207）。上げを止めるのは、売り手の候補が 1 つもないか、どの候補の値段よりも
        # 十分高くなった後だけにする
        ratio = ctx.config.get("market").get("state_quote_candidate_ratio", 3)
        for good, (before, private, record) in sorted(state_rising.items()):
            found_at = candidates(good, before)
            if found_at and before < ratio * max(found_at):
                continue
            # 民営の買いの指値が前の値段より高ければ、そこまでは上げる（国営の施設がないときと同じ）
            if private is not None and private > before:
                prices[good] = record.price = private
            else:
                prices[good] = record.price = before
                record.kind = PRICE_CARRY
        onsite = producer_services.good_of(ctx.config)
        if onsite is not None and supply.get(onsite, 0) <= 0 and not planned:
            # 定価の財（設計書 17 PS-06）は、売り手がいなければ、新しい事業所の定価を値段にする。
            # 参入が引き合う値段まで上げて探ると、高い値段を見て建った事業所が定価でしか売れず、
            # 建ってはつぶれるのを繰り返す
            wanted.pop(onsite, None)
            price = producer_services.standing_quote(island, ctx.defs, ctx.config, ctx.turn)
            prices[onsite] = Market._within_controls(island, ctx, onsite, price)
        for good in sorted(wanted):
            if (good in quoted and good not in searching) or supply.get(good, 0) > 0:
                continue
            price = prices.get(good, 1)
            start = searching.get(good, price)  # 気配で上がった月も、合わせて値幅 1 つ分まで
            more = 0.0
            if past_bids and free_price(island, ctx, good):
                # 参入に見合う値段ちょうどでは、銀行の返済の余裕の審査に届かない（MK-69）
                more = ctx.config.get("market.initial_prices.markup")
            floors = candidates(good, start, more)
            if floors and min(floors) >= start:
                price = max(price, auction.band(start, width)[1])
            # 上限（price_cap）より上の値段は売り手が付けられないので、探る先は上限まで
            # （不具合報告 #16: 上限を見ずに1ターンに1割ずつ上がり、魚が上限の 800 を超えて
            # 1,065 まで上がった）。上限が売り手の候補の値段より低くて売り手が出てこないときは、
            # 品不足のまま上限で止まる（知らせる）
            prices[good] = Market._within_controls(island, ctx, good, price)
            cap, _ = Market._controls(island, ctx, good)
            if cap and floors and min(floors) > cap:
                no_sellers[good] = min(floors)
        Market._notice_no_sellers(island, no_sellers)
        Market._ship_quote(island, ctx, books_by_good)

    @staticmethod
    def _ship_quote(
        island: IslandState,
        ctx: StageContext,
        books_by_good: dict[str, Book],
    ) -> None:
        """輸送船の約定がなく、海運業の払う一番高い値段（FX-110。ships.most_to_pay）より高い買いも
        なかった月は、島の値段をそこまで一度に下ろす。

        買い手のいない高い値段は、前に付いた値札が残っているだけで、値幅ずつ下げて待つ理由がない。
        待つ間は、造船所と商社がその値段の値幅の中でしか売りに出せず、海運業は船を買えない（途中から
        入にした回し w330-midway-1222 で、初めの 12 ターンだけ外国の船に頼る島が 14% 増えた）。
        商社の輸出の買いのように、もっと高く買う人がいる月は動かさない。約定のあった月も同じ（値引きの
        売り（MK-41）だけで約定した月は、島の値段は1回目のまま残るが、売買はあった）。国の決めた値段の
        下限が一番高い値段より上なら、下ろすのは下限まで。"""
        top = ships.most_to_pay(island, ctx.defs, ctx.config)
        if top is None:
            return
        good = ctx.config.get("trade.ship_good")
        prices = island.economy.prices
        target = Market._within_controls(island, ctx, good, top)
        if prices.get(good, 0) <= max(top, target):
            return
        book = books_by_good.get(good)
        if book is not None and any(
            order.quantity > 0 and (order.limit is None or order.limit > top)
            for order, _ in book.buys
        ):
            return
        record = next((r for r in island.markets if r.good == good), None)
        if record is not None and record.volume > 0:
            return
        prices[good] = target
        if record is not None:
            record.price, record.kind = target, PRICE_QUOTE

    @staticmethod
    def _controls(island: IslandState, ctx: StageContext, good: str) -> tuple[int, int]:
        """財 good の値段の統制（上限, 下限。なければ 0）。板寄せの値幅（_band_and_allocator）と
        同じく、値段の統制のある体制（price_controls）の島だけ。公定価格の財は除く。"""
        if not politics.trait(island, ctx.defs, "price_controls", False):
            return 0, 0
        if planning.is_planned(island, ctx.defs) and good in planning.official(island):
            return 0, 0
        policy = island.policy
        return policy.price_cap.get(good) or 0, policy.price_floor.get(good) or 0

    @staticmethod
    def _within_controls(island: IslandState, ctx: StageContext, good: str, price: int) -> int:
        """売りの指値と同じく、値段を統制の上限と下限の間に収める（不具合報告 #16。約定のない月の
        値段の探りと持ち越しが、法律で付けられない値段に出ないように）。"""
        cap, floor = Market._controls(island, ctx, good)
        if cap:
            price = min(price, cap)
        if floor:
            price = max(price, floor)
        return price

    @staticmethod
    def _notice_no_sellers(island: IslandState, lowest: dict[str, int]) -> None:
        """上限が低く、今の試算で上限以下で採算の合う売り手の候補がない財を知らせる（続いている間は
        始まりの1度だけ）。lowest は上限で止める前の、一番安い候補の値段。"""
        before = island.economy.ext.get(NO_SELLERS, {})
        for good, price in sorted(lowest.items()):
            if good not in before:
                cap = island.policy.price_cap.get(good, 0)
                island.log.append(
                    LogEntry("price_cap_no_sellers", {"good": good, "cap": cap, "lowest": price})
                )
        if lowest:
            island.economy.ext[NO_SELLERS] = dict(lowest)
        else:
            island.economy.ext.pop(NO_SELLERS, None)

    @staticmethod
    def _adapt_usual(
        island: IslandState, ctx: StageContext, books_by_good: dict[str, Book]
    ) -> None:
        """家計が買う財の、売りの一番安い指値（店に並んだ値段）で、いつもの値段を値上がりに慣らす
        （economy/prices.py の adapt_usual。回7 後半）。指値なしの売りと、売れ残りの値引きの売り
        （MK-41。アウトレットの安値で、いつもの値段を引き下げない）は見ない。"""
        asks = {}
        for good in island.economy.bought_history:
            book = books_by_good.get(good)
            limits = (
                [
                    o.limit
                    for o, p in book.sells
                    if o.limit is not None and not p.clearance and not p.expiring
                ]
                if book
                else []
            )
            asks[good] = min(limits) if limits else 0
        adapt_usual(island, ctx.config, asks)

    @staticmethod
    def _adapt_materials(
        island: IslandState,
        ctx: StageContext,
        books_by_good: dict[str, Book],
        results: dict[str, auction.Result] | None = None,
    ) -> None:
        """工事・インフラ・設備の直し・公営住宅・建て直しが買いを出した財の、売り手（海外の商人を
        含む）の一番安い指値と約定した量で、工事の資材の値段を積算し直す（economy/prices.py の
        adapt_materials）。売れ残りの値引きの売り（MK-41）の指値は見ない（アウトレットの安値で資材の
        見積もりを引き下げない）。

        market.material_reprice_by_estimate が入なら、「工事が買えた」は積算の値段のままの指値で
        買えた量だけを数え（SITE_BOUGHT。民営の工事が上げた指値で買えても、役所の積算では買えて
        いない）、一番安い売りの指値は、売れ残りのあった売りの指値にする（どの売りも売り切れたら
        約定価格）。安い売りがほかの買い手に約定価格で売り切れた指値は、役所が買えた値段ではない。
        前は、品薄の建材を民営の工事が上げた指値で毎ターン少し買い、商社の安い輸入が約定価格で
        売り切れていたので、役所の工事の指値（12 ターンの平均 × 1.05）が相場をわずかに下回ったまま
        7 ターン積算し直されず、買い手のいない建材工場が作る量を 71% から 26% まで下げた（公開の
        世界の島 2、T217〜T224）。

        値札の近い売り手で分け合う形（MK-68）では、安い売り手にも売れ残りが出るが、その値札で買えた
        買い手はいない（みな約定価格で払った）ので、約定価格より低くは積算しない。低く積算すると、
        工事の指値が相場に届かないまま、ほかの買い手だけが買い続ける。"""
        bought = island.scratch.get(SITE_BOUGHT, {})
        available = reprice_by_estimate_on(ctx.config)
        asks = {}
        for good, book in sorted(books_by_good.items()):
            if not any(party.by_estimate for _, party in book.buys):
                continue
            result = (results or {}).get(good) if available else None
            offers = [
                (o.limit, result.sold[i] < o.quantity if result is not None else True)
                for i, (o, p) in enumerate(book.sells)
                if o.limit is not None and not p.clearance and not p.expiring
            ]
            limits = [limit for limit, _ in offers]
            if result is not None and offers:
                paid = result.price if result.volume > 0 else 0
                left = [limit for limit, unsold in offers if unsold]
                if near_ask_width(ctx.config) > 0:
                    left = [max(limit, paid) for limit in left]
                limits = left or ([paid] if paid else limits)
            asks[good] = min(limits) if limits else 0
        width = to_basis(ctx.config.get("market.band"))
        adapt_materials(island, ctx.config, width, asks, bought, island.scratch.get(WORKS_PAID, {}))
        # 積算し直した後の待ち時間を、実際に買いを出した工事ごとに表示する。
        for f in island.facilities:
            f.ext.pop("material_price_wait", None)
        turns = ctx.config.get("household.reprice_turns")
        table = island.economy.ext.get(SITE_USUAL, {})
        for good, book in sorted(books_by_good.items()):
            ask = asks.get(good, 0)
            # 指値なしの売りは、その工事の指値以下でも買える。
            if ask <= 0 or any(o.limit is None and o.quantity > 0 for o, _ in book.sells):
                continue
            for order, party in book.buys:
                f = party.facility
                if party.kind != SITE or f is None or order.limit is None or order.limit >= ask:
                    continue
                if stock.total(f.stock, good) >= fac.step_materials(ctx.defs, f).get(good, 0):
                    continue
                left = max(0, turns - table.get(good, {}).get("stall", 0))
                reach = material_limit(island, ctx.config, good, width)
                if party.payer.entity == ledger.GOV:
                    reach = max(reach, works_price_cap(island, ctx.config, good))
                if reach >= ask:
                    left = 0
                f.ext.setdefault("material_price_wait", {})[good] = left
                f.ext["waiting"] = sorted(
                    g
                    for g, qty in fac.step_materials(ctx.defs, f).items()
                    if stock.total(f.stock, g) < qty
                )

    @staticmethod
    def _supply_floors(
        island: IslandState,
        ctx: StageContext,
        good: str,
        prices: dict[str, int],
        rates: dict[int, int],
    ) -> list[int]:
        """島の施設が財 good を作り始める値段の候補（_record。買いたい人がいるのに売りに出なかった
        財）。

        今の作り方で good を作る施設は、1単位の変動費。作り方を替えれば作れる施設（綿を作っている
        農場の穀物など）は、その作り方の1単位の変動費。民営の施設は、さらに作り方の見直し
        （modules/firms）で替える値段（その作り方の変動費の利益が、今の作り方より
        firms.recipe_margin の割合だけ大きくなる値段）を下回らない（回4。前は今の作り方で作る
        施設だけを見たので、島で最後の穀物の農場が綿に替えると、穀物を作る施設がなくなって値段が
        上がらず、どの農場も穀物に戻らないまま島が飢えた）。
        """
        from hakoniwa_core.economy import engineer_pay

        defs, config = ctx.defs, ctx.config
        margin = to_basis(config.get("firms.recipe_margin"))
        floors = []
        for f in island.facilities:
            if not f.built or not fac.on_map(f):
                continue
            # 閉鎖の途中か、差し押さえて止めている施設は作らない（2026-11-02。差し押さえた漁港の
            # 変動費が
            # 値段のすぐ下にあると、作らないのに魚の値段が上がらず、飢えが続いた）。管財人が動かして
            # いる施設は作るので入れる（FM-59）。国が休止にした施設も作らない（FM-102）
            if is_shut(f):
                continue
            wage = f.economy.get("wage", 0)
            rate = rates.get(f.id, 0)
            if fac.recipe_of(defs, f)["outputs"].get(good):
                floors.append(unit_floor(defs, config, f, good, prices, wage, rate))
                continue
            now: int | None = None
            for name, recipe in sorted(defs.facilities[f.kind]["recipes"].items()):
                if not recipe["outputs"].get(good) or fac.switch_problem(defs, island, f, name):
                    continue
                probe = productivity.probe(
                    island, defs, config, f.kind, name, (f.x, f.y), fac.size_of(f), fac.part_of(f)
                )
                engineer_pay.copy_pay(island, defs, config, f, probe)
                floor = unit_floor(defs, config, probe, good, prices, wage, rate)
                if f.owner == OWNER_PRIVATE and is_self_supporting(f):
                    if now is None:
                        now = variable_profit(defs, config, f, prices, wage, rate)
                    goal = now + part(abs(now), margin)
                    price = Market._price_for(defs, config, probe, good, prices, wage, rate, goal)
                    floor = max(floor, price)
                floors.append(floor)
        return floors

    @staticmethod
    def _price_for(
        defs: Defs,
        config: GameConfig,
        probe: Facility,
        good: str,
        prices: dict[str, int],
        wage: int,
        rate: int,
        goal: int,
    ) -> int:
        """仮の施設 probe（作り方を替えた後）の変動費の利益が goal になる、財 good の値段（利益は
        good の値段について1次なので、今の値段と倍の値段の2点から解く）。"""
        price = max(1, prices.get(good, 1))
        low = variable_profit(defs, config, probe, prices, wage, rate)
        high = variable_profit(defs, config, probe, {**prices, good: price * 2}, wage, rate)
        if low >= goal or high <= low:
            return price
        return price + -(-(goal - low) * price // (high - low))

    @staticmethod
    def _stock_drawdowns(
        island: IslandState,
        ctx: StageContext,
        good: str,
        sold: Mapping[int, list[int]],
        late: Mapping[int, list[int]],
        absorb: bool,
        price: int,
        rates: Mapping[int, int],
    ) -> tuple[dict[int, int], float]:
        """財 good の売り手（作る施設）ごとの、ならした在庫の減り（施設の番号 → 量。増えていれば
        負）と、その合計 ÷ 売り手みなの 1 か月に売れる見込み（MK-71）。

        先月の売れ残りは、今月の売れ残りに、売れた量を足して作った量を引いた物。持ち越せずに
        出して売れた分も、投げ売りでなければ売れた量に数える（捨てた分は、減った量に入らない）。
        契約の荷に市場の前に渡した分も売れた量（W-303・W-307）。今月売りに出さなかった施設は、
        減りも増えもない月として、覚えた減りだけを同じ割合で小さくする。"""
        made_now = island.scratch.get(stock.MADE_NOW, {})
        band = ctx.config.get("market.band")
        fallen: dict[int, int] = {}
        usual = 0
        for f in sorted(island.facilities, key=lambda f: f.id):
            entry = sold.get(f.id)
            expected = f.economy.get("expected", {}).get(good, 0)
            keep = round(expected * inventory_turns(ctx, good))
            if entry is None or keep <= 0:
                if good in f.economy.get(DRAWDOWN, {}):
                    stock_drawdown(f, good, 0, 0, 0, ctx)
                continue
            offered, done, priced_out = entry
            if absorb:  # 取り分で止まった家計が買えた分だけの売れ残り（MK-54）
                done = max(done, offered - priced_out)
            gone = float(done)
            if f.id in late:
                floor = subsidized_floor(
                    island,
                    ctx.defs,
                    ctx.config,
                    f,
                    good,
                    island.economy.prices,
                    f.economy.get("wage", 0),
                    rates.get(f.id, 0),
                    ctx.turn,
                )
                gone += late[f.id][1] * late_weight(price, floor, band)
            gone += traders.contract_taken(f, good)
            gone += offtake.delivered_now(island, ctx.config, f, good)
            left = offered - done
            held = max(0.0, left + gone - made_now.get((f.id, good), 0))
            fallen[f.id] = stock_drawdown(f, good, held, left, keep, ctx)
            usual += expected
        return fallen, (sum(fallen.values()) / usual if usual else 0.0)

    def _update_prices(
        self,
        island: IslandState,
        ctx: StageContext,
        books_by_good: dict[str, Book],
        results: dict[str, auction.Result],
    ) -> None:
        """施設の売りの希望価格を見直す（買いの指値は注文のときに値幅と採算で決める。_bid）。

        値上げは、買えなかった買い手の一番高い指値まで（それより高く出すと誰も買わず、そのターンは
        1つも売れないまま次のターンに値下げし直すことになる。家計は消費財をいつもの値段の
        1.05 倍までしか買わない）。
        """
        update = ctx.formula("price_update")
        width = to_basis(ctx.config.get("market.band"))
        rates = freight_rates.facility_rates(island, ctx.defs, ctx.config)
        unplaced = island.scratch.get(UNPLACED, {})  # 売りに出ている量を超えて注文しなかった量
        onsite = producer_services.good_of(ctx.config)
        share_sold_out = food_share_sold_out_on(ctx.config)
        step_down = unsold_ask_falls_on(ctx.config)
        for good in sorted(results):
            book = books_by_good[good]
            result = self._consumption_result(book, results[good])
            extra = unplaced.get(good, 0)
            idle = self._out_of_money(book, result)  # 指値の安い海外の商人の買いは数えない
            demand = result.demand - idle + extra
            shortage = (result.unfilled_demand - idle + extra) / demand if demand else 0.0
            unfilled = [
                auction.buy_limit(order, result.high)
                for i, (order, party) in enumerate(book.buys)
                if result.bought[i] < order.quantity
                and not party.fuel_reserve
                and not party.stockpile
                and not (
                    party.kind == MERCHANT and auction.buy_limit(order, result.high) < result.price
                )
            ]
            # 取り分で止まって注文しなかった家計（MK-54）: 注文していれば付けた指値を値上げの上限に
            # 足す（売れ残りを売れたとみるかは、売り手ごとの売れ残りを数えてから決める）
            would = island.scratch.get(FOOD_UNPLACED_LIMIT, {}).get(good)
            if would is not None and extra > 0:
                unfilled.append(would)
            if good in island.scratch.get(ARMY_LEFT_OUT, ()):
                # 売りに出ている量で止めた軍の買い（MI-75）: 量を止めなければ買えなかった分の指値
                unfilled += [
                    auction.buy_limit(o, result.high)
                    for o, p in book.buys
                    if p.kind == STORE and (p.reach or p.estimate)
                ]
            ceiling = max(unfilled) if unfilled else None
            # 1 つも売れなかった値札を下げる先（MK-63）: 買えなかった買い手の一番高い指値。ふだんの
            # 売りが約定したターンは、その値段まで（残った安い指値の買い手に合わせて相場を割らない。
            # 値引きの 2 回目の板寄せだけで売れたターンの値段は、売りと買いの間の気配なので除く）
            goal = ceiling
            if step_down and ceiling:
                if any(result.sold[i] for i, (_, p) in enumerate(book.sells) if not p.clearance):
                    goal = max(ceiling, result.price)
            low, high = auction.band(island.economy.prices.get(good, 1), width)
            by_stock = ask_follows_stock(ctx.defs, ctx.config, good)  # MK-71
            # 値札が高くて売れ残った売り手が、それより下げない値段（MK-71）: ふだんの売りが約定した
            # 値段。だれも売れなかったターンは、下げ止まる目印が無いので止めない（今までの値下げ）
            traded = by_stock and any(
                result.sold[i] for i, (_, p) in enumerate(book.sells) if not p.clearance
            )
            bottom = result.price if traded else 0
            # 売りに出した量、売れた量、希望価格が約定価格より高くて売れなかった量。持ち越せずに
            # 指値なしで出した分は、どれにも数えない（傷みかけの物を捨て値で出したことで希望価格を
            # 下げない。傷みかけの物しかなかった施設は、売る物がなかったのと同じに扱う）。その分の
            # 出した量と売れた量は late_sales に別に残し、操業目標の見込みにだけ足す
            sold: dict[int, list[int]] = {}
            late: dict[int, list[int]] = {}
            for i, (order, party) in enumerate(book.sells):
                if party.facility is None:
                    continue
                if party.clearance:  # 値引きの売り（MK-41）は希望価格にも見込みにも数えない
                    entry = party.facility.economy.get(CLEARANCE, {}).get(good)
                    if entry is not None:
                        entry["offered"] = entry.get("offered", 0) + order.quantity
                        entry["sold"] = entry.get("sold", 0) + result.sold[i]
                    continue
                if self._late(order, party):
                    entry = late.setdefault(party.facility.id, [0, 0])
                    entry[0] += order.quantity
                    entry[1] += result.sold[i]
                    continue
                entry = sold.setdefault(party.facility.id, [0, 0, 0])
                entry[0] += order.quantity
                entry[1] += result.sold[i]
                if good == onsite:
                    continue  # 定価が高いと思う相手は注文しないので、値段で売れ残る分はない
                if order.limit is not None and order.limit > result.price:
                    entry[2] += order.quantity - result.sold[i]
            for fid, entry in sorted(late.items()):
                f = island.facility(fid)
                assert f is not None
                f.economy.setdefault("late_sales", {})[good] = entry
            # MK-54: 売れ残りが、取り分で止まった家計が買えた分（ほかの層の使い残し）の内なら、
            # 売り手みなが売り切れたとみる（施設の番号で一部の売り手だけを売れたとみない）
            leftover = sum(max(0, o - d - p) for o, d, p in sold.values())
            spare = island.scratch.get(FOOD_UNPLACED_SPARE, {}).get(good, 0)
            absorb = held_back_buys_leftover(would, result.price, leftover, spare)
            fallen: dict[int, int] = {}  # 売り手ごとの、ならした在庫の減り（MK-71）
            market_fell = 0.0  # その合計 ÷ 売り手みなの 1 か月に売れる見込み
            if by_stock:
                fallen, market_fell = self._stock_drawdowns(
                    island, ctx, good, sold, late, absorb, result.price, rates
                )
            for fid, entry in sorted(sold.items()):
                offered, done, priced_out = entry
                f = island.facility(fid)
                assert f is not None
                f.economy.setdefault("sales", {})[good] = entry
                if good == onsite:
                    continue  # 定価は費用だけで決まり、売れ行きで見直さない（設計書 17 PS-06）
                if absorb:  # MK-54（売れた量の記録は変えない）
                    seen = max(done, offered - priced_out)
                    if share_sold_out and seen > done:  # 操業目標の見直しでも（MK-60）
                        f.economy.setdefault(SOLD_OUT, []).append(good)
                    done = seen
                asks = f.economy.setdefault("ask", {})
                before = asks.get(good, result.price)
                expected = f.economy.get("expected", {}).get(good, 0)
                keep = round(expected * inventory_turns(ctx, good))
                beyond = offered_beyond_stock(offered, done, keep)
                ask = before if beyond is None else update(before, beyond, done, shortage, ctx)
                rate = rates.get(f.id, 0)
                wage = f.economy.get("wage", 0)
                floor = subsidized_floor(
                    island,
                    ctx.defs,
                    ctx.config,
                    f,
                    good,
                    island.economy.prices,
                    wage,
                    rate,
                    ctx.turn,
                )
                drawn = False  # 売れ残りのある売り手が、在庫の減りで上げた（MK-71）
                if fid in fallen:
                    # 売れ残り（目安まで）が減っていれば上げ、増えていれば下げる。ただし、ふだんの
                    # 売りの約定した値段（運賃を引く）を越えて動かすのは、島の売り手みなの在庫が
                    # 減った（増えた）割合の分だけ。売り手どうしで客を取り合っても、市場全体の在庫
                    # が同じなら、値札は約定した値段まで寄るだけで、互い違いに上げ下げし続けない
                    speed = ctx.config.get("market.price_speed")
                    deal = bottom * (BASIS - freight_on(rate, good)) // BASIS if traded else before
                    moved = stock_change_ask(ask, fallen[fid], expected, ctx)
                    if moved > ask:
                        top = scale_price(max(before, deal), 1 + speed * max(0.0, market_fell))
                        ask = max(ask, min(moved, top))
                    elif moved < ask:
                        low_end = scale_price(min(before, deal), 1 + speed * min(0.0, market_fell))
                        ask = min(ask, max(moved, low_end))
                    low_step, high_step = auction.band(before, width)  # 合わせて 1 ターンに値幅まで
                    ask = max(low_step, min(high_step, ask))
                    if priced_out:
                        # 値札が約定価格より高くて売れ残ったら、投げ売りや契約の荷で在庫が減っても
                        # 上げない。ほかの売り手が売れたターンは、下げるのも約定した値段（bottom）
                        # まで（目安を超えて余っていても。それでも売れ残れば、次のターンにまた）
                        net = bottom * (BASIS - freight_on(rate, good)) // BASIS
                        ask = min(before, max(ask, net))
                    drawn = ask > before and done < offered
                if ceiling is not None and ask > before and not drawn:
                    # 板寄せに出す指値（運賃を足した値段）が、買えなかった買い手の指値を超えない
                    net = ceiling * (BASIS - freight_on(rate, good)) // BASIS
                    ask = min(ask, max(before, net))
                elif step_down and goal and beyond is None and priced_out and not done:
                    # 値札が高くて 1 つも売れなかった（MK-63）: 売れ残りがふだん持つ在庫の内でも、
                    # goal（運賃を引いた値段）まで、1ターンに値幅まで下げる
                    net = goal * (BASIS - freight_on(rate, good)) // BASIS
                    ask = min(before, max(net, before - max(1, part(before, width))))
                ask = max(low, min(high, ask))
                asks[good] = max(ask, floor)


# --- 命令 -------------------------------------------------------------------------


def check_set_priority(island: IslandState, payload: dict[str, Any], defs: Defs) -> None:
    f = island.facility_at(payload["x"], payload["y"])
    if f is None or defs.facilities[f.kind].get("buildable") is False:
        raise OrderFailed("reason_no_facility")


def set_priority(island: IslandState, payload: dict[str, Any], ctx: StageContext) -> None:
    f = island.facility_at(payload["x"], payload["y"])
    assert f is not None
    f.priority = payload["priority"]
    island.log.append(
        LogEntry(
            "priority_changed",
            {**fac.where(f), "priority": payload["priority"]},
        )
    )


def check_warehouse_trade(island: IslandState, payload: dict[str, Any], defs: Defs) -> None:
    if payload["good"] not in defs.goods or defs.goods[payload["good"]].get("shelf_life") == 0:
        raise OrderFailed("reason_unknown_good")
    if payload["side"] == "sell" and stock.total(island.warehouse, payload["good"]) <= 0:
        raise OrderFailed("reason_not_in_warehouse", good=payload["good"])
    if payload["side"] == "buy" and payload.get("limit", 0) <= 0:
        raise OrderFailed("reason_limit_required")
    # 1 ターンに使えるのは年の予算の 12 分の 1 なので、それが 0 なら1つも買えない（建国のときは 0。
    # 同じターンの予算の命令が先なら、実行のときには通る）
    if payload["side"] == "buy" and island.policy.budget.get(WAREHOUSE_BUDGET, 0) // YEAR <= 0:
        raise OrderFailed("reason_warehouse_no_budget")


def warehouse_trade(island: IslandState, payload: dict[str, Any], ctx: StageContext) -> None:
    """国の倉庫の財を、このターンの市場で売る・買う（買うのは国の倉庫の買い入れの予算から）。"""
    orders = island.economy.ext.setdefault("warehouse_orders", [])
    orders.append(
        {
            "good": payload["good"],
            "side": payload["side"],
            "quantity": to_milli(payload["quantity"]),
            "limit": payload.get("limit", 0),
        }
    )
    island.log.append(
        LogEntry(
            f"warehouse_{payload['side']}_ordered",
            {"good": payload["good"], "amount": payload["quantity"]},
        )
    )


def set_warehouse_release(island: IslandState, payload: dict[str, Any], ctx: StageContext) -> None:
    """備蓄の放出の決まり（_release_orders）を始める・止める。"""
    island.policy.warehouse_release = bool(payload["auto"])
    kind = "warehouse_release_on" if payload["auto"] else "warehouse_release_off"
    island.log.append(LogEntry(kind, {}))


def check_price_cap(island: IslandState, payload: dict[str, Any], defs: Defs) -> None:
    if payload["good"] not in defs.goods:
        raise OrderFailed("reason_unknown_good")
    # 電気料金（ためておけない財）のほかは、混合経済だけ（体制の特色 price_controls。フェーズ3-4）
    utility = defs.goods[payload["good"]].get("shelf_life") == 0
    if not utility and not politics.trait(island, defs, "price_controls", False):
        raise OrderFailed("reason_price_controls_forbidden")
    # 下限より安い上限は出せない（両方あると下限が勝ち、上限が効かない。下限は modules/plan）。
    # 比べるのは下限が効くとき（混合経済の、電気料金でない財）だけ。体制を変えた後に残った下限や
    # 電気料金の下限は値段に効かないので、上限を止めない
    good, price = payload["good"], payload["price"]
    controlled = politics.trait(island, defs, "price_controls", False)
    floor = island.policy.price_floor.get(good) if controlled and not utility else None
    if price > 0 and floor and price < floor:
        raise OrderFailed("reason_cap_below_floor", good=good, price=price, floor=floor)


def set_price_cap(island: IslandState, payload: dict[str, Any], ctx: StageContext) -> None:
    """値段の上限。電気料金はどの体制でも（公共料金）、ほかの財は混合経済だけ（フェーズ3-4。
    下限は modules/plan の set_price_floor）。0 で上限をなくす。"""
    good, price = payload["good"], payload["price"]
    # ログの文: 電気料金は「公共料金の上限」、ほかの財は「値段の上限」
    head = "price_cap" if ctx.defs.goods[good].get("shelf_life") == 0 else "goods_price_cap"
    if price > 0:
        island.policy.price_cap[good] = price
        island.log.append(LogEntry(f"{head}_set", {"good": good, "price": price}))
    else:
        island.policy.price_cap.pop(good, None)
        island.log.append(LogEntry(f"{head}_cleared", {"good": good}))


def register(registry: Registry) -> None:
    registry.add_stage(Market())
    registry.add_formula("price_update", price_update)
    registry.add_formula("operating_target", operating_target)
    registry.add_formula("consumption", consumption)
    registry.add_order(OrderHandler("set_priority", execute=set_priority, check=check_set_priority))
    registry.add_order(
        OrderHandler("warehouse_trade", execute=warehouse_trade, check=check_warehouse_trade)
    )
    registry.add_order(OrderHandler("set_price_cap", execute=set_price_cap, check=check_price_cap))
    registry.add_order(OrderHandler("set_warehouse_release", execute=set_warehouse_release))
    registry.add_order(
        OrderHandler(
            "set_warehouse_standing",
            execute=standing.execute,
            check=standing.check,
            check_settings=standing.check_settings,
        )
    )
