"""貿易の段（フェーズ3-1。世界の段）と、貿易の確かめの段。

島と島をまたぐ処理は、市場の段の後の世界の段 trade で、島の番号・距離・圏と契約の番号の順に決めます
（島の順番は結果に効かない）。中身の部品は hakoniwa_core/trade/ にあります。

1. 届いた荷を買い手の港で下ろす（下ろす港の使用料。港の積み下ろしの余裕を超えた荷は次のターンへ）。
   国の倉庫に入る腐る物（契約で買った食品など）と、契約で「市場に出す」と決めた物は、次のターンからの
   市場の段が売りに出す
2. 海運業の船: 使えるターン数を過ぎた船を解体し、市場で買った船を船団に入れる
3. 圏の作成・加盟・設定、契約の申し込み・受け入れ・やめる（命令の段の申し送りを、島の番号の順に）
4. 為替の板寄せ（島の通貨と、その島が使う決済通貨の組ごと。hakoniwa_core/trade/fx.py）。外貨建ての
   契約で政府がこのターンに払う外貨は、板寄せの前に中央銀行が持っている外貨から先に政府へ回し、
   足りない分だけ板で買う。中央銀行の受け身の売りに足りない外貨は中央銀行どうしの融通で借り、
   全部の板の後に融通の利払いと返済をする（hakoniwa_core/trade/swap.py）
5. 二国間契約の履行（船と港の余裕は契約が先に使う）
6. 圏×財の板寄せ（値幅 trade.bloc_band）。約定は近い島の組から割り当て、代金はその場で決済通貨の
   島の帳簿の上で払う。荷は買い手の島の船で運び、往復の間（片道の 2 倍）船はほかに使えない。
   trade.bloc_average_buyers が入なら、加盟国の値段の平均はこのターンの島の市場に商社のほかの買い手
   のいた加盟国だけで出し、どの加盟国にもその買い手がなく、圏の市場にも買いの注文がない財には圏の
   値段をつけない（FX-101）
7. 抜けると決めた島を圏から外し、期間の終わった契約を終わりにする
8. 記録: 船の運賃と港の扱った量を見直し、商社の狙う量を見直し、次のターンの市場の段のために、圏の
   値段とレートを島に書く（``island.ext["trade"]["blocs"]``）。書いた様子で、次のターンに売り買いする圏を
   選び直す（FX-107・FX-108）

お金: 圏の市場の代金は仕訳の種類 trade、契約は contract、運賃は shipping_freight、港の使用料は
port_fee、為替は fx_exchange、融通は fx_swap と swap_interest（hakoniwa_core/trade/money.py）。

GDP: 輸出は売り手の島の商社の売上（契約は国の倉庫の売り渡し）、輸入は買い手の島の商社の仕入れ（契約
は国の倉庫の買い入れ）と同じ額を、貿易の部門の exports・imports に足します。運ぶ途中の荷は、買った
ときに買い手の商社の在庫に数えます（届いたときには数えない）。

貿易の確かめの段（trade_check。記録の段の後）は、外貨の持ち高と非居住者の預金の突き合わせと、運ぶ
途中の荷の数を確かめ、崩れていればそのターンを失敗にします。
"""

from __future__ import annotations

import math
from collections.abc import Collection, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from functools import partial
from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger, lots, stock, stops
from hakoniwa_core.allocation import by_priority
from hakoniwa_core.config import GameConfig
from hakoniwa_core.defs import Defs
from hakoniwa_core.defs.kinds import is_recycled, is_variant
from hakoniwa_core.diplomacy import treaties as diplomacy_treaties
from hakoniwa_core.diplomacy import war
from hakoniwa_core.economy import (
    SUBSIDIES,
    Payer,
    banks,
    books,
    count_subsidy,
    entity_of,
    export_plan,
    facility_entity,
    funds,
    is_shut,
)
from hakoniwa_core.market import auction
from hakoniwa_core.market.auction import Order
from hakoniwa_core.military import naval
from hakoniwa_core.modules.market import GROUP_MERCHANT, GROUP_PRIVATE, GROUP_STATE, GROUP_TRADER
from hakoniwa_core.modules.records import LedgerCheckFailed
from hakoniwa_core.modules.trade import carriage as carriage_stage
from hakoniwa_core.modules.trade import tenders as tender_stage
from hakoniwa_core.modules.trade.common import FOREIGN, ForeignCarrier, gov_payer
from hakoniwa_core.orders import defer, fail_deferred, take_deferred
from hakoniwa_core.registry import OrderFailed, OrderHandler, Registry, WorldStage
from hakoniwa_core.state import Facility, IslandState, LogEntry, WorldState
from hakoniwa_core.trade import (
    abroad,
    balance,
    blocs,
    caretaker,
    closed,
    contract_clearance_on,
    contracts,
    currency_label,
    fx_priority,
    is_trader,
    island_state,
    lighter_rate,
    lighters,
    merchant,
    next_id,
    one_way_turns,
    policy,
    port_of,
    ports_of,
    send_to_market,
    ship_exit,
    shipping_of,
    ships,
    started,
    swap,
    tradable,
    tradable_goods,
    traders,
    traders_of,
    unit_weight,
    weight,
    world_state,
)
from hakoniwa_core.trade import cells as route_cells
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.trade import money as fxmoney
from hakoniwa_core.trade import orders as ship_orders
from hakoniwa_core.turn.context import StageContext
from hakoniwa_core.turn.relief import PARTNER_REST
from hakoniwa_core.units import (
    BASIS,
    QUANTITY_SCALE,
    money_of,
    part,
    to_basis,
)

REQUESTS = "trade_requests"  # island.scratch: 命令の段が積んだ申し送り
REFUSE_CHANGE = "refuse_contract_change"  # ほかの契約の命令より先に片づける（FX-119）

# 商社が輸入の狙う量を圏で買えなかったわけ（商社の財の状態の why。貿易の画面に出す）
WHY_NO_PRICE = "no_price"  # 圏にまだ値段がない
WHY_PRICE = traders.WHY_PRICE
WHY_SHIPS = "ships"  # 空いている輸送船が足りない
WHY_CAPACITY = "capacity"  # 商社の1ターンに扱える重さの上限
WHY_MONEY = traders.WHY_MONEY
WHY_SELLERS = "sellers"  # 圏の売りが足りないか、売りの指値が高い
WHY_BUYERS = traders.WHY_BUYERS
WHY_FUNDS = "funds"  # 払うお金（商社の預金）が足りない（決済通貨が自国の通貨のとき）
WHY_QUOTA = "quota"  # 輸入の割り当て（フェーズ3-3）の上限まで買った
WHY_EXPORT_CAP = "export_cap"  # 輸出の上限（W-348・FS-31）まで売りに出した
WHY_BLOCKADE = "blockade"  # 封鎖で船出を断られた（MI-34。船が足りないのとは分ける。W-187）
WHY_PRIORITY = traders.WHY_PRIORITY
WHY_LOT = traders.WHY_LOT
# 板寄せの後のわけ（W-308 案 4a）。item["why"] は注文を出す前のわけ（扱える重さ・決済通貨など）で、
# 注文が板寄せで約定しきらなかったときは、そのわけを消さずに、板寄せの後のわけをここに残す
# （前は前のわけがあると約定しなかったことが書かれず、扱える重さで止まったように見えた）
MARKET_WHY = "why_market"


def request(island: IslandState, kind: str, payload: dict[str, Any]) -> None:
    """命令の段から、貿易の段への申し送りを積む。"""
    defer(island, REQUESTS, kind, payload)


@dataclass
class _Bid:
    """圏の市場の注文1つ。"""

    island: int
    facility: Facility
    entity: str  # 決済通貨の持ち手（traders.purse。運賃・使用料などの自国通貨は entity_of）
    good: str


@dataclass
class _ImportTerms:
    """圏で1つの財を輸入するときの指値と原価（_import_terms）。"""

    limit: int  # 指値（決済通貨。圏の値幅の上端まで）
    freight_unit: int  # 1 単位の運賃（自国通貨）
    fee_unit: int  # 1 単位の港の使用料（自国通貨）
    cost: int  # 1 単位の輸入の原価（自国通貨。圏の値段・関税・運賃・使用料）
    profit: int  # 島の値段 − 原価（自国通貨。FX-62 の取り逃した儲け）
    # 1 単位の借りた船の運賃の見込み（決済通貨。決済通貨で払うので、外貨の見込みと割り振りに足す）
    charter: int = 0
    # 前の圏の値段で儲けが残り、指値もその値段に届く（届かない注文は、圏の値段が下がらなければ
    # 約定しない。FX-111）
    reach: bool = True


@dataclass
class _Allocated:
    """商社の輸入の注文に割り振った量（FX-67。_allocate）。"""

    qty: int  # 割り振った量（船・割り当て・決済通貨・扱える重さで縮めた後）
    cut_capacity: int  # 1ターンに流れる分のうち、扱える重さで削った量（FX-62）
    cut_money: int  # 1ターンに流れる分のうち、決済通貨（自分のお金）で削った量（FX-62）
    why: str | None  # 縮めたわけ（扱える重さ・決済通貨）


@dataclass
class _ImportAsk:
    """商社・財・圏ごとの輸入の注文を割り振る途中の数（FX-67・FX-108。_allocate）。"""

    trader: Facility
    good: str
    bloc: int
    qty: int  # 船・割り当てで縮めた量。決済通貨を割り振った後は、縮めた後の量
    flow: int  # そのうち 1 ターンに流れる分
    unit: int  # 1 単位のお金（指値と、同じお金で払う運賃など）
    # 配る順: (約定する見込みがあるか（_allocate）, 儲けの割合（島の値段 − 原価）÷ 原価)
    rank: tuple[bool, float]
    cut_money: int = 0  # 流れる分のうち、決済通貨で削った量
    why: str | None = None  # 縮めたわけ


@dataclass
class _Split:
    """いくつもの圏に分けた、このターンの輸入の注文（FX-108）。"""

    parts: dict[int, tuple[int, int]]  # 圏 → (量, そのうち 1 ターンに流れる分)
    capped: bool  # 分ける前の合計を、輸入の割り当てで縮めた
    ordered: int | None = None  # 先に開いた圏へ出した量の和（まだどこにも出していなければ None）


@dataclass
class _IslandTurn:
    """このターンの島ごとの数（船・港・運賃の見直し）。"""

    port_used: int = 0
    landing: int = 0  # はしけの島へこのターンに積み出した重さ（1000 分の 1 トン。trade.lighters）
    # はしけの島へ前のターンまでに積み出し、まだ揚がっていない重さ（沖を運ぶ途中と浜で待つ荷。
    # 1000 分の 1 トン。初めて要った時に数える。None はまだ数えていない）
    afloat: int | None = None
    handled: int = 0
    carried: int = 0  # 運んだ量（トン × 区画。1000 分の 1）
    fuel_value: int = 0
    ships_used: int = 0  # このターンに出した船の重さ（1000 分の 1 トン）
    ship_short: bool = False  # 船が足りずに輸入を減らした
    # 載せられなかった荷を運ぶのに要った船の重さ（1000 分の 1 トン。船の前注文の隻数。FX-60）
    ship_short_load: int = 0
    exports: int = 0
    imports: int = 0
    unpaid: int = 0  # お金が足りずに払えなかった運賃と使用料
    import_share: float = 1.0  # 輸入の注文に回せる船の割合
    trips: int = 2  # 輸入の往復の見込みのターン数（燃料の見積もり）
    shipments: list[int] = field(default_factory=list)
    turnover: dict[int, int] = field(default_factory=dict)  # 通貨 → 島の主体が払い・受け取った額
    # (圏, 財) → [借りた船の運賃（決済通貨）, 買った量, そのうち借りた船で運んだ量]（次のターン
    # からの輸入の原価。FX-63）
    charter: dict[tuple[int, str], list[int]] = field(default_factory=dict)

    def settled(self, currency: int, amount: int) -> None:
        self.turnover[currency] = self.turnover.get(currency, 0) + amount


@dataclass
class _ContractFx:
    """このターンに政府が外貨建ての契約の払いに用意した外貨（島と通貨ごと。どれもその通貨の額）。
    払えなかった契約のログと契約の記録に出す。"""

    need: int = 0  # このターンに契約で払う額の合計
    had: int = 0  # 政府がターンの初めに持っていた分
    reserve: int = 0  # 中央銀行の外貨から受け取った分
    market: int = 0  # 為替の市場で買えた分

    def short(self) -> int:
        return max(0, self.need - self.had - self.reserve - self.market)

    def values(self) -> dict[str, int]:
        return {
            "need": self.need,
            "had": self.had,
            "reserve": self.reserve,
            "market": self.market,
            "short": self.short(),
        }


def _foreign_dues(rows: list[dict[str, Any]]) -> dict[int, dict[int, int]]:
    """契約 rows の代金のうち、買い手が外貨で払う 1 ターン分（買い手の島 → 通貨 → 額）。"""
    dues: dict[int, dict[int, int]] = {}
    for c in rows:
        buyer, currency = c["buyer"], c["currency"]
        if buyer != currency:
            due = dues.setdefault(buyer, {})
            due[currency] = due.get(currency, 0) + money_of(c["price"], c["qty"])
    return dues


@dataclass
class _PoolNeeds:
    """国庫直轄の商社が一緒に使う、国庫の貿易の分の為替の注文のもと（FX-115。_pool_needs）。"""

    floors: dict[int, int]  # 通貨 → 受け取ってよい一番低いレート
    needs: dict[int, list[tuple[int, int | None]]]  # 通貨 → [(要る額, 引き合う一番高いレート)]
    now: dict[int, list[int]]  # 通貨 → needs と同じ並びの、そのうちこのターンに払う分
    caps: dict[int, int]  # 通貨 → 買ってよい量


class Trade(WorldStage):
    name = "trade"
    requests = REQUESTS
    moves = True

    def refused_log(self, kind: str) -> str:
        return "tender_request_failed" if kind in tender_stage.ORDERS else "trade_request_failed"

    def collect(self, island: IslandState, ctx: StageContext) -> Any:
        return None

    def resolve(self, requests: dict[int, Any], ctx: StageContext) -> dict[int, Any]:
        assert ctx.before is not None
        _Round(ctx.before, ctx).run()
        return {}

    def apply(self, island: IslandState, result: Any, ctx: StageContext) -> None:
        return None


class _Round:
    """1ターン分の貿易の段の処理（世界全体を、決まった順で書き換える）。"""

    def __init__(self, world: WorldState, ctx: StageContext) -> None:
        self.world = world
        self.ctx = ctx
        self.defs: Defs = ctx.defs
        self.config: GameConfig = ctx.config
        self.turn = ctx.turn
        self.state = world_state(world)
        ready = [
            i
            for i in world.island_ids()
            if world.islands[i].has_economy and started(world.islands[i])
        ]
        # 計算し直しで貿易から外した国（GT-54。ふつうは空）。ほかの国とお金や荷をやり取りする
        # 口を閉じる
        self.out = ctx.relief.outside.intersection(ready)
        self.ids = [i for i in ready if i not in self.out]
        self.islands = {i: _IslandTurn() for i in self.ids}
        self.tenders = tender_stage.TenderRound(
            world, self.defs, self.config, self.turn, self.islands.keys(), self.out, ctx
        )
        self.quota_left: dict[tuple[int, str], int] = {}  # (島, 財) → 輸入の割り当ての残り
        # (島, 財) → 輸出の上限の残り（W-348。全部の圏の売り注文で使う）
        self.export_left: dict[tuple[int, str], int] = {}
        self.cargo = self.state.setdefault("cargo", {"loaded": {}, "unloaded": {}})
        # (島, 通貨) → このターンに政府が外貨建ての契約の払いに用意した外貨
        self.contract_fx: dict[tuple[int, int], _ContractFx] = {}
        # 島 → 財ごとの輸出と輸入の見込み（為替の段で読み、記録の段で読み直す）
        self.found: dict[int, dict[str, traders.Prospect]] = {}
        # (島, 主体) → 輸入に使わずに残すお金（賃金と輸出の仕入れの見込み。FX-61。島の通貨の圏の
        # 輸入にも残す）
        self.reserve: dict[tuple[int, str], int] = {}
        # (島, 商社, 額): このターンの銀行の段で払う利子など。貿易の段の終わりに戻す（FX-125）
        self.bills: list[tuple[int, Payer, int]] = []
        # 島 → 外貨を自分の使えるお金の分しか買えなかった商社（FX-62 で取り逃しに数える）
        self.fx_limited: dict[int, set[str]] = {}
        # (島, 商社) → 財 → (取り逃した量, 1 単位の儲け, 1 単位の原価)（FX-62）
        self.missed: dict[tuple[int, int], dict[str, tuple[int, int, int, int]]] = {}
        # (島, 主体, 通貨) → 財 → 計画経済の国営の商社が、その財のために取り置いている外貨（FX-76）
        self.fx_queue: dict[tuple[int, str, int], dict[str, int]] = {}
        # 国営の商社 → (圏, 財) → 燃料と主食の輸入に使う見込みの重さ（板寄せがまだの分。FX-131）と、
        # 今の板寄せの財の分
        self.weight_queue: dict[int, dict[tuple[int, str], int]] = {}
        self.weight_now: dict[int, int] = {}
        # (島, 主体, 通貨) → 計画経済の島の中央銀行がこのターンに融通で借りて国営の商社に渡した外貨
        # （外貨を使う順が borrow_rank より下の財には使わない。FX-86）
        self.plan_loan: dict[tuple[int, str, int], int] = {}
        # (島, 主体, 通貨) → 債務の支払い（FX-86 の案 2）で国営の商社に残した燃料と主食の注文の額
        # （支払いで回したターンだけ。外貨を使う順が borrow_rank より下の財には使わない）
        self.plan_kept: dict[tuple[int, str, int], int] = {}
        # (島, 商社, 財, 圏) → 輸入の注文に割り振った量（FX-67。圏の市場の前に _allocate が決める）
        self.alloc: dict[tuple[int, int, str, int], _Allocated] = {}
        # (島, 商社, 財) → いくつもの圏に分けた輸入の注文（FX-108。_allocate が決める）
        self.splits: dict[tuple[int, int, str], _Split] = {}
        # (島, 商社, 財) → 圏 → このターンの輸入の注文の出来（次のターンに圏へ分ける目安。
        # _keep_sources。FX-108 の切り替えが入のときだけ）
        self.fills: dict[tuple[int, int, str], dict[int, traders.Fill]] = {}
        self.second = traders.second_bloc(self.config)
        # (圏, 財) → 圏の荷の 1 口（MK-53）に足りない端を持って、たまるのを待つ売り手の数
        self.waiting: dict[tuple[int, str], int] = {}
        # (圏, 財) → 1 口に足りないので売りに出さなかった端（切なら出していた注文）
        self.tails: dict[tuple[int, str], list[tuple[Order, _Bid]]] = {}
        # 島 → 動いている港・海運業の施設（W-236 K-2。船と港の余裕を数える所が 1 ターンに何万回も
        # 探すので、この段の 1 回の中だけ、初めに探した施設への参照を持つ。貿易の段は施設を足さず、
        # 除かず、建った・閉鎖・差し押さえの印も書かないので、探し直しても同じ施設になる。持つのは
        # 参照だけで、船の空きや燃料は毎回その施設から数え直す）
        self._ports: dict[int, Facility | None] = {}
        self._shippings: dict[int, Facility | None] = {}
        # 圏の様子を記録するとき、加盟国に共通の価格の目安は圏ごとに一度だけ出す（W-329）。
        self._import_references: dict[int, dict[str, int]] = {}
        # FX-101（W-349）: 加盟国の値段の平均を、このターンの島の市場に商社のほかに買い手のいた
        # 加盟国だけで出す
        self.average_buyers = bool(self.config.get("trade.bloc_average_buyers"))
        # 島 → 商社のほかに買い手のいた財（market_buyers）。初めて要るときに数える
        self._buyers: dict[int, set[str]] = {}
        # 契約の荷の船（SH-01〜SH-07）。trade.contract_carriage が切なら None（前の形）
        self.carriage = (
            carriage_stage.ContractCarriage(self)
            if ships.contract_carriage_on(self.config)
            else None
        )
        # 圏の荷も、ほかの国の空いた船を運賃の安い順に使うか（SH-27）
        self.cheapest_ships = ships.bloc_cheapest_ships_on(self.config)
        # (島, 通貨) → 船を待つ契約の荷のために、政府が取り分けた外貨（SH-04。切ならいつも空）
        self.held_fx: dict[tuple[int, int], int] = {}
        # 見張りの艦隊と封鎖と、(買い手, 売り手, 船の国) → 沈む見込みと、沈める艦がいるか（SH-07。艦
        # も戦争も、この段の海の襲撃の後は変わらないので、運賃を数えるたびに数え直さない）
        self._sea: tuple[list[dict[str, Any]], dict[naval.Cell, dict[int, int]]] | None = None
        self._sink_risks: dict[tuple[int, int, int], float] = {}
        self._exposures: dict[tuple[int, int, int], bool] = {}
        # (船の国, 運賃の元の通貨の国, 払う通貨) → 運賃の高さ（SH-27。_hire_rate）
        self._hire_rates: dict[tuple[int, int, int], int] = {}
        # FX-114（W-363）: 値段のない財のうち、ほかの加盟国の島の市場に余っている物を圏の様子に書く
        self.shows_spare = self.average_buyers and bool(self.config.get("trade.plan_sees_spare"))
        self._spare_views: dict[int, dict[int, list[str]]] = {}  # FX-122。圏 → 島 → 財
        self._leftovers: dict[int, set[str]] = {}  # 島 → 余っていた財（market_leftovers）

    def run(self) -> None:
        for island in self.world.islands.values():  # 市場の段で契約の分に取り分けた在庫を倉庫へ戻す
            traders.release_contract_hold(island)
        self._intercept()
        self._unload()
        for i in self.ids:
            island = self.world.islands[i]
            ships.scrap(island, self.config, self.turn)
            ships.commission(island, self.defs, self.config, self.turn)
            ship_exit.exit_idle(island, self.defs, self.config, self.turn)  # W-298（既定は切）
        self.tenders.pay_penalties()
        self._requests()
        # 休止中・持ち主のいない国に届いた契約の申し込みに、留守を預かる政府が返事をする（FX-100）。
        # 島の順番によらないよう、全島の契約の命令を済ませた後に見る。受けた契約は次のターンから効く
        caretaker.reply(
            self.world,
            self.defs,
            self.config,
            self.turn,
            self.config.get("trade.contract_cancel_turns"),
            self.out,
        )
        self._fx()
        for i in self.ids:  # 計画経済の島が中央銀行に預けた外貨を戻す（FX-83）
            export_plan.withdraw_deposits(self.world, self.world.islands[i])
        for (i, currency), record in sorted(self.contract_fx.items()):  # 戻った分からも（FX-115）
            record.had += self._cover_due(self.world.islands[i], currency, record.need)
        self._contracts()
        bloc_unmet, bloc_sellers = self._blocs()
        if self.carriage is not None:  # 自分の船に載らなかった契約の荷を、空いた船に載せる
            self.carriage.finish()
        # 借りた船の運賃の記録は、抜ける国の片付けより先に書く（決済通貨の国が抜けると圏の通貨が
        # 替わり、記録も新しい通貨に直す。W-370）
        for i in self.ids:
            self._keep_charter(self.world.islands[i], self.islands[i])
        blocs.settle_leaves(self.world)
        contracts.close(self.world, self.turn)
        self.tenders.close()
        self._close(bloc_unmet, bloc_sellers)
        for i in self.ids:  # 輸出の稼ぎの直近 1 年（借りの再編の線。FX-92）
            island = self.world.islands[i]
            swap.keep_earned(island, books.sector(island, books.TRADE).get("exports", 0))
        for i, payer, kept in self.bills:
            funds.release(self.world.islands[i], payer, kept)
        for i in self.ids:  # 口座を閉じた施設の外貨の売り代金を、請求と持ち主に渡す（FX-116）
            closed.settle(self.world, self.world.islands[i], self.config)
        self._merchant_blockade()

    def _merchant_blockade(self) -> None:
        """港が封鎖された島に、次のターンに海外の商人が来なくなる割合（W-186 回4。封鎖の強さと
        同じ）。"""
        groups = naval.blockades(self.world, self.defs, self.config, self.turn)
        for i in self.ids:
            island = self.world.islands[i]
            ships_ = sum(groups.get((island.wx, island.wy), {}).values())
            state = island_state(island)
            if ships_ > 0:
                state[merchant.BLOCKADE] = to_basis(naval.blockade_share(self.config, ships_))
            else:
                state.pop(merchant.BLOCKADE, None)

    # --- 0. 海での襲撃と封鎖（フェーズ4-3 の②。MI-33・MI-34・MI-48・MI-56） ----------------

    def _intercept(self) -> None:
        """航海中の貿易の船が、見張りの区画や封鎖の区画で襲われるか。行きで沈めば船だけ、帰りで
        沈めば荷も失う。封鎖で追い返された中立の船は 1 ターン待つ。"""
        watchers = naval.hunters(self.world, self.defs, self.config)
        if not watchers and not naval.blockades(self.world, self.defs, self.config, self.turn):
            return
        gone: set[int] = set()
        for s in sorted(self.state["shipments"], key=lambda s: s["id"]):
            if s["to"] in self.out or s.get("carrier") in self.out:
                continue  # 外した国あての荷と、外した国の船が運ぶ荷は、この月は襲われない
            # 護衛が艦を沈めると封鎖が弱まることがあるので、船ごとに数え直す
            groups = naval.blockades(self.world, self.defs, self.config, self.turn)
            outcome = naval.shipment_outcome(
                self.world,
                self.defs,
                self.config,
                self.turn,
                s,
                watchers,
                groups,
                by_flag=self.carriage is not None,
            )
            if outcome is None:
                continue
            island = self.world.islands.get(s["to"])
            where = naval.position(self.world, s, self.turn)
            if island is None or where is None:
                continue
            carrier = self._carrier_of(s)
            if outcome == naval.TURNED:
                s["arrive"] += 1
                s["delay"] = s.get("delay", 0) + 1
                args = {"good": s["good"]}
                if carrier is not None and carrier.id != island.id:
                    # 借りた中立国の船は、戦っている国の艦にも沈められず追い返される
                    args["country"] = carrier.name
                    island.log.append(LogEntry(self._hired_log(s, "turned_back"), args))
                else:
                    island.log.append(LogEntry("cargo_turned_back", args))
            elif where[1]:
                self._sink_cargo(island, s)
                gone.add(s["id"])
            elif carrier is not None and shipping_of(carrier, self.config) is not None:
                self._sink_ship(island, s)
                s["arrive"] += s["oneway"]
                s["delay"] = s.get("delay", 0) + s["oneway"]
        if gone:
            self.state["shipments"] = [s for s in self.state["shipments"] if s["id"] not in gone]

    def _carrier_of(self, s: dict[str, Any]) -> IslandState | None:
        """S1: 荷を運んでいる船の島（ほかの国の船を借りた荷はその国。ほかは買い手の島。外国の船
        （FX-88）は None）。"""
        if s.get("foreign"):
            return None
        return self.world.islands.get(s.get("carrier", s["to"]))

    @staticmethod
    def _hired_log(s: dict[str, Any], what: str) -> str:
        """ほかの国の船に載った荷の知らせを、荷の買い手のログに書く文の種類: 買い手が借りた船
        （chartered）か、売り手が手配した船（arranged。SH-02）。"""
        return f"arranged_{what}" if "arranger" in s else f"chartered_{what}"

    def _log_lost_ship(
        self, owner: IslandState, island: IslandState, s: dict[str, Any], lost: float
    ) -> None:
        """買い手 island の荷を運んで沈んだ船の国 owner のログ: 貸した船か、自分で運んでいた船
        （SH-02。売り手が運ぶ契約と、送る国が運ぶ物の援助）。"""
        if s.get("arranger") == owner.id:
            owner.log.append(LogEntry("sent_ship_sunk", {"ships": lost, "country": island.name}))
            return
        hirer = self.world.islands.get(s.get("arranger", island.id), island)
        owner.log.append(LogEntry("lent_ship_sunk", {"ships": lost, "country": hirer.name}))

    def _lose_ships(self, island: IslandState, s: dict[str, Any], release: bool = True) -> int:
        """沈んだ船を船団から除き、傷みと同じ費用に数える（運賃に乗る）。除いた隻数（1000 分の 1）を
        返す。行きで沈んだときは release=False（代わりの船が同じ荷の分を使い続ける）。S1: 船は荷を
        運んでいた国の船団から除く。"""
        carrier = self._carrier_of(s)
        shipping = shipping_of(carrier, self.config) if carrier is not None else None
        if carrier is None or shipping is None:
            return 0
        if release:
            ships.release(shipping, s["id"])
        lost = max(1, ships.ships_of_load(self.config, s["load"]))
        return ships.lose_ships(carrier, self.config, shipping, lost)

    def _sink_ship(self, island: IslandState, s: dict[str, Any]) -> None:
        count = self._lose_ships(island, s, release=False)
        # 船を失ったのは運んでいた国（借りた船ならその国）
        owner = self._carrier_of(s) or island
        owner.stats["trade.ships_sunk"] = owner.stats.get("trade.ships_sunk", 0) + count
        ships_ = count / QUANTITY_SCALE
        if owner.id == island.id:
            owner.log.append(LogEntry("ship_sunk_out", {"ships": ships_}))
            return
        self._log_lost_ship(owner, island, s, ships_)
        kind = self._hired_log(s, "ship_sunk_out")
        island.log.append(LogEntry(kind, {"ships": ships_, "country": owner.name}))

    def _sink_cargo(self, island: IslandState, s: dict[str, Any]) -> None:
        """帰りの航海で沈んだ船の荷（沈んで失った荷として突き合わせに入れる）。"""
        good = s["good"]
        qty = sum(q for _, q in s["batches"])
        f = island.facility(s["facility"]) if s.get("facility") is not None else None
        if f is not None and is_trader(self.config, f):
            item = traders.entry(f, good)
            item["transit"] = max(0, item["transit"] - qty)
            books.stock_moved(island, f.id, good, -qty)  # 買ったときに入れた在庫の増えを消す
        count = self._lose_ships(island, s)
        unloaded = self.cargo["unloaded"]
        unloaded[good] = unloaded.get(good, 0) + qty
        owner = self._carrier_of(s) or island  # 船は運んでいた国の数、荷は買い手の数
        owner.stats["trade.ships_sunk"] = owner.stats.get("trade.ships_sunk", 0) + count
        stats = island.stats
        stats["trade.cargo_sunk"] = stats.get("trade.cargo_sunk", 0) + qty
        args = {"ships": count / QUANTITY_SCALE, "good": good, "amount": qty / QUANTITY_SCALE}
        if owner.id == island.id:
            island.log.append(LogEntry("ship_sunk_cargo", args))
            return
        self._log_lost_ship(owner, island, s, args["ships"])
        kind = self._hired_log(s, "ship_sunk_cargo")
        island.log.append(LogEntry(kind, {**args, "country": owner.name}))

    # --- 1. 荷下ろし -------------------------------------------------------------------

    def _unload(self) -> None:
        for i in self.ids:  # 無くなった荷は、着いた荷の使用料と関税が付く前に記録から外す（FX-106）
            traders.drop_lost_cargo(self.world.islands[i], self.config)
        waiting = []
        due = sorted(
            (
                s
                for s in self.state["shipments"]
                if s["arrive"] <= self.turn and s["to"] not in self.out
            ),
            key=lambda s: (s["arrive"], s["id"]),
        )
        for s in self.state["shipments"]:
            if s["arrive"] > self.turn or s["to"] in self.out:
                waiting.append(s)
        for s in due:
            island = self.world.islands.get(s["to"])
            if island is None or s["to"] not in self.islands:
                self._lost(s)
                continue
            here = self.islands[s["to"]]
            port = port_of(island, self.config)
            # 港がなくなった（戦争で失うなど）島には、混み具合を見ずに下ろす。はしけの島（港が
            # ない）は、はしけで下ろせる重さまで
            if port is not None or lighters(island, self.config):
                room = ships.island_capacity(island, self.config) * QUANTITY_SCALE - here.port_used
                if s["load"] > room and here.port_used > 0:
                    waiting.append(s)  # 港が混んでいる。次のターンに下ろす
                    continue
            self._deliver(island, s, port)
        self.state["shipments"] = sorted(waiting, key=lambda s: s["id"])

    def _cold_chain(self, s: dict[str, Any]) -> list[list[int]]:
        """傷みやすい荷の組の作られたターンを、船の上で傷みが進まなかった分だけ後ろへずらす
        （trade.transit_aging。冷蔵・冷凍の船で運ぶ間は、航海のターンのうちこの割合だけ持ち越せる
        期間を使う。1 で前と同じ、0 で船の上では傷まない）。前は片道 2 ターンの島から肉（持ち越し
        3 ターン）を買うと、往復 4 ターンの間に古くなり、着いた次の市場の段の終わりに残りを全部
        捨てていた（公開世界の倭国。契約で輸入した肉の多くを毎ターン捨てていた）。"""
        batches = s["batches"]
        if self.defs.goods[s["good"]].get("shelf_life") is None:
            return batches
        aging = self.config.get("trade").get("transit_aging", 1)
        voyage = max(0, self.turn - s.get("loaded", self.turn))
        shift = voyage - math.floor(voyage * aging + 1e-9)
        if shift <= 0:
            return batches
        moved: dict[str, list[list[int]]] = {}
        for made, qty in batches:
            stock.put_batches(moved, s["good"], [[min(made + shift, self.turn), qty]])
        return moved.get(s["good"], [])

    def _deliver(self, island: IslandState, s: dict[str, Any], port: Facility | None) -> None:
        here = self.islands[island.id]
        good, batches = s["good"], self._cold_chain(s)
        qty = sum(q for _, q in batches)
        f = island.facility(s["facility"]) if s.get("facility") is not None else None
        if f is not None and not is_trader(self.config, f):
            f = None
        fee = ships.fee_for(island, self.config, s["load"]) if port is not None else 0
        if f is not None:
            stock.put_batches(f.stock, good, batches)
            item = traders.entry(f, good)
            item["transit"] = max(0, item["transit"] - qty)
            # 注文（積んだターン）から島で売れる（次のターンの市場の段）までのターン数（FX-66）
            traders.keep_lead(self.config, item, self.turn - s.get("loaded", self.turn) + 1)
            paid = self._pay_fee(island, Payer(entity_of(self.config, f)), port, fee, f)
            tariff = self._tariff(island, s, f, qty)
            # 買った値段で数える間は、量の記録が消えた荷（止まった差し押さえの商社が売れた後に着いた
            # 便）には足さず、この月の費用で終わらせる（FX-106）
            if item["held"][0] > 0 or not traders.cargo_at_cost(self.config):
                traders.add_cost(f, good, paid)
                traders.add_cost(f, good, tariff)
        else:
            stock.put_batches(island.warehouse, good, batches)
            if s.get("facility") is not None:  # 買った商社がなくなった（倒産など）: 国の倉庫へ
                island.log.append(LogEntry("cargo_to_warehouse", {"good": good}))
            amount = qty / QUANTITY_SCALE
            if self.defs.goods[good].get("shelf_life"):  # 腐る物は、住民に回るよう市場に出す
                send_to_market(island, good, qty)
                island.log.append(LogEntry("cargo_to_market", {"good": good, "amount": amount}))
            elif s.get("kind") == "contract" and s.get("delivery", contracts.MARKET) == (
                contracts.MARKET
            ):  # 契約で「市場に出す」と決めた物は、島の市場の値段で売りに出す
                priced = contract_clearance_on(self.config)  # MK-66
                send_to_market(island, good, qty, s.get("cost") if priced else None)
                args = {"good": good, "amount": amount}
                island.log.append(LogEntry("cargo_to_market_contract", args))
            self._pay_fee(island, gov_payer(), port, fee, None)
        here.port_used += s["load"]
        here.handled += s["load"]
        carrier = self._carrier_of(s)  # S1: 借りた船は、運んだ国の船団に戻す
        shipping = shipping_of(carrier, self.config) if carrier is not None else None
        if shipping is not None:
            ships.release(shipping, s["id"])
        unloaded = self.cargo["unloaded"]
        unloaded[good] = unloaded.get(good, 0) + qty
        island.log.append(LogEntry("cargo_arrived", {"good": good, "amount": qty / QUANTITY_SCALE}))

    def _tariff(self, island: IslandState, s: dict[str, Any], f: Facility, qty: int) -> int:
        """関税（フェーズ3-3）: 商社が圏の市場で買った荷を下ろすとき、約定の値段 × 為替 × 率を国庫に
        払う（払えるだけ）。圏の代表が圏内の関税をなくしている圏の荷にはかからない。払った額を返す
        （仕入れ値に足す）。"""
        rate = policy.tariff_rate(island, s["good"])
        if rate <= 0 or s.get("kind") != "bloc" or s.get("price") is None:
            return 0
        bloc = blocs.find(self.world, s.get("ref", -1))
        # 圏内の関税をなくす決まりは加盟国の荷だけ（圏の外から買った荷にはかかる。W-324）
        if bloc is not None and blocs.no_tariff(bloc) and island.id in bloc["members"]:
            return 0
        value = money_of(s["price"], qty)
        if s["currency"] != island.id:
            value = fxrates.to_own(island, s["currency"], value)
        amount = part(value, rate)
        entity = entity_of(self.config, f)
        if entity != ledger.GOV:
            have = funds.available(island, Payer(entity))
            if have < amount:
                stats = island.stats
                stats["trade.tariff_unpaid"] = stats.get("trade.tariff_unpaid", 0) + amount - have
                amount = have
            funds.pay(island, Payer(entity), ledger.GOV, amount, "tariff")
        books.add(island, f.id, books.TARIFF, amount)
        island.stats["trade.tariffs"] = island.stats.get("trade.tariffs", 0) + amount
        return amount

    def _lost(self, s: dict[str, Any]) -> None:
        """届け先の島がなくなった荷（記録の上で、下ろしたことにして消す）。S1: 借りた船は、運んで
        いた国の船団に戻す（その国はまだある）。"""
        qty = sum(q for _, q in s["batches"])
        unloaded = self.cargo["unloaded"]
        unloaded[s["good"]] = unloaded.get(s["good"], 0) + qty
        carrier = self._carrier_of(s)
        shipping = shipping_of(carrier, self.config) if carrier is not None else None
        if shipping is not None:
            ships.release(shipping, s["id"])

    # --- 港の使用料と船の運賃 -----------------------------------------------------------

    def _fx_left(self, island: IslandState, entity: str, currency: int) -> int:
        """主体 entity が今使える外貨 currency の量。政府の持ち高のうち、船を待つ契約の荷のために
        取り分けた分（SH-04）は、ほかの買い物（国庫直轄の商社の輸入など）には使えない。"""
        have = fxmoney.holding(island, entity, currency)
        if entity != ledger.GOV or not self.held_fx:
            return have
        return max(0, have - self.held_fx.get((island.id, currency), 0))

    def _import_money(self, island: IslandState, entity: str, currency: int) -> int:
        """主体 entity が圏の輸入に今使える決済通貨 currency の額。島の通貨なら、賃金と輸出の仕入れ
        の見込みは残す（FX-61）。"""
        if island.id != currency:
            return self._fx_left(island, entity, currency)
        reserve = self.reserve.get((island.id, entity), 0)
        return max(0, funds.available(island, Payer(entity)) - reserve)

    def _pay_fee(
        self,
        island: IslandState,
        payer: Payer,
        port: Facility | None,
        amount: int,
        f: Facility | None,
    ) -> int:
        """港の使用料を払う（払えるだけ）。払った額を返す。政府が国庫直轄の港に払うときは、お金は
        動かず、帳簿（港の売上と政府の運賃）にだけ残す。港が 2 つあれば扱える量で分けて払う
        （W-310）。"""
        if port is None or amount <= 0:
            return 0
        ports = ports_of(island, self.config)
        if len(ports) > 1:
            paid = 0
            for each, share in ships.split_by_capacity(self.config, ports, amount):
                paid += self._pay_one_port(island, payer, each, share, f)
            return paid
        return self._pay_one_port(island, payer, port, amount, f)

    def _pay_one_port(
        self,
        island: IslandState,
        payer: Payer,
        port: Facility,
        amount: int,
        f: Facility | None,
    ) -> int:
        if amount <= 0:
            return 0
        payee = entity_of(self.config, port)
        if payer.entity != payee:
            have = funds.available(island, payer)
            if have < amount:
                self.islands[island.id].unpaid += amount - have
                amount = have
            funds.pay(island, payer, payee, amount, "port_fee")
        self._book_service(island, port, f, amount)
        return amount

    def _pay_freight(
        self,
        island: IslandState,
        payer: Payer,
        amount: int,
        f: Facility | None,
        sold: bool = False,
    ) -> int:
        """自国の海運業に船の運賃を払う（払えるだけ）。払った額を返す。"""
        shipping = shipping_of(island, self.config)
        if shipping is None or amount <= 0:
            return 0
        payee = entity_of(self.config, shipping)
        if payer.entity != payee:
            have = funds.available(island, payer)
            if have < amount:
                self.islands[island.id].unpaid += amount - have
                amount = have
            funds.pay(island, payer, payee, amount, "shipping_freight")
        self._book_service(island, shipping, f, amount, sold)
        return amount

    def _book_service(
        self,
        island: IslandState,
        provider: Facility,
        f: Facility | None,
        amount: int,
        sold: bool = False,
    ) -> None:
        """港と海運業の売上を、払った側の運賃（商社）か政府の運賃（契約）と同じ額で帳簿に残す。"""
        if amount <= 0:
            return
        books.add(island, provider.id, books.SALES, amount)
        self._book_freight(island, f, amount, sold)

    @staticmethod
    def _book_freight(
        island: IslandState, f: Facility | None, amount: int, sold: bool = False
    ) -> None:
        """払った運賃を帳簿に残す: 商社の運賃か、契約の荷なら政府の運賃（国の消費）。sold は、売り手
        が運ぶ契約で売り手の国が払った運賃（SH-02）: 値段に入れて売るので、国の倉庫の仕入れの費用に
        数える（運賃込みの代金は倉庫の売りと輸出で同じ額になる。運賃をどこにも数えないと、GDP の生産
        の側と支出の側が運賃の分だけずれる）。"""
        if f is not None:
            books.add(island, f.id, books.FREIGHT, amount)
        elif sold:
            books.add_sector(island, books.WAREHOUSE, "purchases", amount)
        else:
            books.add_sector(island, books.GOVERNMENT, "freight", amount)

    # --- 2. 申し送り ---------------------------------------------------------------------

    def _requests(self) -> None:
        cancel_wait = self.config.get("trade.contract_cancel_turns")
        # 契約の通貨に選べる決済通貨は、圏の命令を片づける前の様子で見る（FX-112）
        settled = contracts.settled_blocs(self.world, self.config)
        taken = {i: take_deferred(self.world.islands[i], REQUESTS) for i in self.world.island_ids()}
        self._refuse_changes(taken)
        voided = self._mutual_change_accepts(taken)
        self.tenders.before_requests(taken)
        for i, requests in taken.items():
            island = self.world.islands[i]
            policy.write_notes(self.world, island)
            for req, order_id in self.ctx.each_request(i, requests):
                kind = req["kind"]
                if kind in tender_stage.ORDERS:
                    if not tender_stage.is_withdrawal(req):
                        self.tenders.request(island, req, order_id)
                    continue
                if kind == REFUSE_CHANGE:
                    continue  # 先に片づけた（_refuse_changes）
                reason = None
                noted: dict[str, Any] | None = None  # 添え書き（note）を残す契約
                if i not in self.islands:
                    reason = "reason_trade_not_ready"
                elif kind == "send_aid":
                    reason = self._aid(island, req)
                elif kind == "create_bloc":
                    if blocs.find_by_name(blocs.blocs(self.world), req["name"]) is not None:
                        reason = "reason_bloc_name_taken"
                    else:
                        blocs.create(
                            self.world, island, req["name"], req.get("open", True), self.turn
                        )
                elif kind in ("propose_contract",):
                    if not tradable(self.defs, req["good"]):
                        reason = "reason_not_tradable"
                    elif req["partner"] not in self.islands:
                        reason = self._no_partner(req["partner"])
                    else:
                        reason = contracts.propose(self.world, island, req, self.turn, settled)
                        if reason is None:
                            noted = contracts.contracts(self.world)[-1]
                elif kind in ("accept_contract", "cancel_contract"):
                    c = contracts.find(self.world, req["contract"])
                    noted = c
                    if c is None:
                        reason = "reason_contract_unknown"
                    elif kind == "accept_contract":
                        reason = contracts.accept(
                            self.world, island, c, self.turn, req.get("delivery"), settled
                        )
                    else:
                        reason = contracts.cancel(self.world, island, c, self.turn, cancel_wait)
                        if reason is None:
                            self.tenders.note_cancel(c, i)
                elif kind == "set_contract_delivery":
                    c = contracts.find(self.world, req["contract"])
                    if c is None:
                        reason = "reason_contract_unknown"
                    else:
                        reason = contracts.set_delivery(self.world, island, c, req["delivery"])
                elif kind == "propose_contract_change":
                    c = contracts.find(self.world, req["contract"])
                    noted = c
                    if c is None:
                        reason = "reason_contract_unknown"
                    else:
                        reason = contracts.propose_change(self.world, island, c, req, self.turn)
                elif kind == "accept_contract_change":
                    ch = contracts.find_change(self.world, req["change"])
                    if ch is not None:
                        noted = contracts.find(self.world, ch["contract"])
                    if ch is None and req["change"] in voided:
                        pass  # 相手と受け合ったので、効かせず消えた（_mutual_change_accepts）
                    elif ch is None:
                        reason = "reason_contract_change_unknown"
                    elif ch["id"] in voided:
                        contracts.void_change(self.world, ch)
                    else:
                        reason = contracts.accept_change(self.world, island, ch, self.turn)
                else:
                    reason = self._bloc_request(island, kind, req)
                self._finish_request(island, req, order_id, reason, noted)
        self.tenders.finish_requests(cancel_wait)

    def _finish_request(
        self,
        island: IslandState,
        req: dict[str, Any],
        order_id: int | None,
        reason: str | None,
        noted: dict[str, Any] | None,
    ) -> None:
        """申し送り 1 つの終わり: 通れば添え書き（note）を契約 noted に残し、通らなければ（reason）
        命令を失敗に直す。"""
        if reason is not None:
            fail_deferred(island, order_id, reason)
            args = {"order": req["kind"], "reason": reason}
            island.log.append(LogEntry("trade_request_failed", args))
        elif noted is not None and req.get("note"):
            contracts.add_note(self.world, noted, island, self.turn, req["note"])

    def _refuse_changes(self, taken: dict[int, list[tuple[dict[str, Any], int | None]]]) -> None:
        """条件の変更の申し込みを断る命令（FX-119）は、全島の分をほかの契約の命令より先に片づける。
        同じターンに相手が出し直す・取り下げる・契約をやめる・受けるのと重なっても、島の順番で結果が
        変わらない（FX-01）: 断ったのは前に届いていた申し込みで、出し直した物は新しく残る。"""
        for i, requests in taken.items():
            island = self.world.islands[i]
            for req, order_id in self.ctx.each_request(i, requests):
                if req["kind"] != REFUSE_CHANGE:
                    continue
                ch = contracts.find_change(self.world, req["change"])
                noted = contracts.find(self.world, ch["contract"]) if ch is not None else None
                if i not in self.islands:
                    reason = "reason_trade_not_ready"
                elif ch is None:
                    reason = "reason_contract_change_unknown"
                else:
                    reason = contracts.refuse_change(self.world, island, ch)
                self._finish_request(island, req, order_id, reason, noted)

    def _no_partner(self, partner: Any) -> str:
        """契約や援助の相手にできないわけ。"""
        return PARTNER_REST if partner in self.out else "reason_contract_partner"

    def _mutual_change_accepts(
        self, taken: dict[int, list[tuple[dict[str, Any], int | None]]]
    ) -> set[int]:
        """同じターンに両方の国が相手の変更の申し込みを受けた契約では、どちらの申し込みも
        効かせない（FX-70。島の順番によらないよう、処理の前に申し送りを全部見る）。
        効かせない申し込みの番号の組を返す。"""
        accepts = []
        for i, requests in taken.items():
            for req, _ in self.ctx.each_request(i, requests):
                if req["kind"] != "accept_contract_change":
                    continue
                ch = contracts.find_change(self.world, req["change"])
                if ch is not None:
                    accepts.append((ch["contract"], i, ch["proposer"], ch["id"]))
        voided: set[int] = set()
        for contract_id, accepter, proposer, change_id in accepts:
            for other_contract, other_accepter, other_proposer, other_id in accepts:
                if (
                    other_contract == contract_id
                    and other_accepter == proposer
                    and other_proposer == accepter
                    and other_id != change_id
                ):
                    voided.update((change_id, other_id))
        return voided

    def _bloc_request(self, island: IslandState, kind: str, req: dict[str, Any]) -> str | None:
        bloc = blocs.find(self.world, req.get("bloc", -1))
        if bloc is None:
            return "reason_bloc_unknown"
        if kind == "join_bloc":
            return blocs.join(self.world, island, bloc)
        if kind == "leave_bloc":
            return blocs.leave(island, bloc)
        if kind == "take_over_bloc":
            return blocs.take_over(self.world, island, bloc, self.config)
        if bloc["rep"] != island.id:
            return "reason_bloc_not_rep"
        if kind == "bloc_settings":
            if req.get("approve") is not None:
                return blocs.approve(self.world, bloc, req["approve"])
            if req.get("no_tariff") is not None:
                blocs.set_no_tariff(self.world, bloc, req["no_tariff"])
            if req.get("fixed_good") is not None:
                good = req["fixed_good"]
                if not tradable(self.defs, good):
                    return "reason_not_tradable"
                blocs.set_fixed(self.world, bloc, good, req.get("fixed_price", 0))
            return blocs.settings(self.world, bloc, req.get("open"), req.get("currency"))
        if kind == "transfer_bloc":
            return blocs.transfer(self.world, bloc, req["to"])
        return "reason_invalid_payload"

    def _aid(self, island: IslandState, req: dict[str, Any]) -> str | None:
        """援助（フェーズ3-3）。お金の援助は政府から相手の政府へ、どちらかの国の通貨でその場で送る
        （仕訳の種類 aid。経常収支の移転）。物の援助は、値段 0 で相手の承諾の要らない片道の契約に
        して、次のターンから船で運ぶ（contracts.aid）。"""
        partner = req.get("partner")
        if partner not in self.islands or partner == island.id:
            return self._no_partner(partner)
        if policy.blocked(self.world, island.id, partner, req.get("good") or ""):
            return "reason_embargo"
        other = self.world.islands[partner]
        if req.get("good") is not None:
            if not tradable(self.defs, req["good"]):
                return "reason_not_tradable"
            contracts.aid(self.world, island, req, self.turn)
            return None
        currency = req.get("currency", island.id)
        if currency not in (island.id, partner):
            return "reason_contract_currency"
        amount = int(req["amount"])
        fxrates.ensure(self.world, other, currency)
        if currency == island.id:
            if funds.available(island, gov_payer()) < amount:
                return "reason_aid_money"
            value = amount
        else:
            if fxmoney.holding(island, ledger.GOV, currency) < amount:
                return "reason_aid_money"
            value = fxrates.to_own(island, currency, amount)
        received = amount if currency == partner else fxrates.to_own(other, currency, amount)
        fxmoney.transfer(
            self.world,
            currency,
            (island.id, ledger.GOV),
            (partner, ledger.GOV),
            amount,
            "aid",
            received,
            payer=gov_payer(),
            values={island.id: value, partner: received},
        )
        diplomacy_treaties.note_payment(self.world, island.id, partner, currency, amount, self.turn)
        args = {"amount": amount, "currency": currency_label(self.world, currency)}
        island.log.append(LogEntry("aid_sent", {**args, "country": other.name}))
        other.log.append(LogEntry("aid_received", {**args, "country": island.name}))
        island.stats["aid.sent"] = island.stats.get("aid.sent", 0) + value
        other.stats["aid.received"] = other.stats.get("aid.received", 0) + received
        return None

    # --- 3. 為替 --------------------------------------------------------------------------

    def _fx(self) -> None:
        """島ごと・決済通貨ごとに、商社と政府の為替の注文を板寄せする。商社は、次の fx.keep_turns
        ターンの輸入に要る分を、輸入が引き合う一番高いレートまで買い、余った分を、輸出が引き合う
        一番低いレートより安くは売らない（賃金を払う自国通貨が足りないときは、その分は値幅の下端まで
        売る）。政府は契約の支払いに要る分を、まず中央銀行が持っている外貨から受け取り（_from_reserve）、
        足りない分を値幅の上端まで買い（このターンに払う分は、段に分けずにほかの買いより先に）、
        受け取った分を下端まで売る。次のターンからの払いの分は、中央銀行に残っている外貨で足りない
        分だけを前もって買う。市場の厚みには、このターンに効く契約の代金を足す（fxrates.depth）。
        fx.import_due_bid（FX-102）なら、商社も輸入の外貨のうちこのターンに払う分を段に分けずに買い、
        賃金の自国通貨が足りないときに売るのは足りない分だけにする（_fx_orders）。
        fx.split_treasury_trade（FX-115）なら、国庫直轄の商社の外貨を政府のほかの外貨と分け
        （_split_treasury）、独立採算の商社と同じ決まりで注文する（_pool_needs）。"""
        width = fxrates.band_width(self.config)
        keep = self.config.get("fx.keep_turns")
        due_bid = bool(self.config.get("fx.import_due_bid"))
        pays_first = bool(self.config.get("trade.trader_keeps_payments"))
        active = contracts.active(self.world, self.turn)
        # 計算し直しで外した国（GT-54）との契約は、このターンは動かないので、払いの用意をしない。
        # 次のターンからの分は数える（数えないと、前もって買った外貨を余りとして売ってしまう）
        moving = [c for c in active if self.out.isdisjoint((c["seller"], c["buyer"]))]
        dues = _foreign_dues(moving)
        freights: dict[tuple[int, int], int] = {}  # (島, 通貨) → 契約の荷の運賃の見込み（SH-03）
        if self.carriage is not None:
            freights = self.carriage.add_freight_dues(moving, dues)
        monthly = {i: dict(row) for i, row in dues.items()}
        for i, row in _foreign_dues([c for c in active if c not in moving]).items():
            mine = monthly.setdefault(i, {})
            for currency, amount in row.items():
                mine[currency] = mine.get(currency, 0) + amount
        resting = self.ctx.relief.resting
        ids = sorted(self.ids)
        for i in ids:
            island = self.world.islands[i]
            # 国庫直轄への付け替え（FX-115）や為替の売りより先に、閉じた商社の融通を返す。
            closed.repay_loans(self.world, island)
            self._split_treasury(island, dues.get(i, {}), monthly.get(i, {}))
        # 全島で契約の支払いに使う外貨を先に確保し、残りから板寄せ中の融通の枠を決める。
        for i in ids:
            for currency, amount in sorted(dues.get(i, {}).items()):
                self._cover_due(self.world.islands[i], currency, amount)
                self.contract_fx[(i, currency)] = self._from_reserve(
                    self.world.islands[i], currency, amount
                )
        lending = swap.LendingLimits(self.world, self.config, self.out)
        # 貸し手の外貨や発行枠が競合したときは、島番号順に決済して枠から引く。
        for i in ids:
            island = self.world.islands[i]
            # 主体 → 通貨 → [(要る額, 払ってよい一番高いレート。None は値幅の上端)]
            needs: dict[str, dict[int, list[tuple[int, int | None]]]] = {}
            floors: dict[str, dict[int, int]] = {}  # 主体 → 通貨 → 受け取ってよい一番低いレート
            short: dict[str, int] = {}  # 主体 → 賃金に足りない自国通貨
            keep_all: set[str] = set()  # 余った外貨を売らない主体（計画経済の商社。フェーズ3-4）
            payers: dict[str, Payer] = {}
            found = traders.prospects(island, self.defs, self.config)
            wage = island.economy.average_wage or self.config.get("labor.initial_wage")
            caps: dict[str, dict[int, int]] = {}  # 主体 → 通貨 → 輸入のために買ってよい外貨
            # 主体 → 通貨 → needs と同じ並びの、そのうちこのターンに払う輸入の代金（FX-102。
            # fx.import_due_bid が入のときだけ）
            dues_now: dict[str, dict[int, list[int]]] = {}
            self.found[i] = found
            limited = self.fx_limited.setdefault(i, set())
            quota_used: dict[str, int] = {}
            # 主体 → (両替の間だけ取り置くお金, そのうち貿易の段の終わりまで取り置く分)（FX-125）
            set_aside: dict[str, tuple[int, int]] = {}
            pooled: list[Facility] = []  # 国庫の貿易の分を一緒に使う国庫直轄の商社（FX-115）
            for f in traders_of(island, self.config, self.turn):  # 止まった商社は両替しない
                entity = entity_of(self.config, f)
                if traders.fx_entity(self.config, f) != entity:
                    pooled.append(f)
                    continue
                payers[entity] = Payer(entity)
                cash = funds.available(island, payers[entity])
                floors[entity] = traders.export_floors(f, found)
                wages = traders.workers_wanted(self.config, self.defs, f) * wage * keep
                short[entity] = max(0, wages - cash)
                if traders.is_planned(island):  # 計画経済は外貨を売らず、買わない
                    keep_all.add(entity)
                    needs[entity] = {}
                    continue
                full, step, now = self._import_needs(island, f, quota_used)
                needs[entity] = full
                # 国庫直轄の商社はお金の主体が政府で、政府の needs は下で政府の要る分（契約と外国の
                # 国債）に置き換わる。並びの合わない商社の分を渡すと為替の段が止まる
                if due_bid and entity != ledger.GOV:
                    dues_now[entity] = now
                # 外貨を買うのは、賃金と輸出の仕入れの見込みを残したお金だけ（FX-61）。通貨ごとの
                # 見込みの比で分ける。このターンの賃金と仕入れは払った後で、次のターンの分は
                # 銀行の段が次の支払いの見込みで貸すので、残すのは fx.keep_turns ターン分の
                # 賃金か、そのうち次のターンより後の分の賃金と仕入れの大きいほう
                later = (wages // keep + traders.spend_estimate(f)) * (keep - 1)
                self.reserve[(i, entity)] = max(wages, later)
                spendable = max(0, cash - self.reserve[(i, entity)])
                if pays_first and entity != ledger.GOV:  # FX-125: 銀行の段で払う分も残す
                    bill = self._bank_bill(island, f, spendable)
                    # 足りない分は外貨を売って作る（売り値が下がる分も見て、値幅の下端で数える）
                    short[entity] = -(-max(0, wages + bill - cash) * BASIS // (BASIS - width))
                    spendable = max(0, spendable - bill)
                    set_aside[entity] = (cash - spendable, bill)
                    funds.commit(island, payers[entity], cash - spendable)
                caps[entity], short_of_money = self._fx_caps(island, entity, full, step, spendable)
                if short_of_money:
                    limited.add(entity)
            due = dues.get(i, {})
            gov_need: dict[int, list[tuple[int, int | None]]] = {}
            for currency, amount in sorted(monthly.get(i, {}).items()):
                ahead = self._contracts_ahead(island, currency, amount)
                gov_need[currency] = [(ahead, None)] if ahead > 0 else []
            needs[ledger.GOV] = gov_need
            payers[ledger.GOV] = gov_payer()
            self._capital_needs(island, needs, floors, payers, width)
            if pooled:
                pocket = fxmoney.GOV_POCKET
                payers[pocket] = gov_payer()
                needs[pocket] = {}
                if traders.is_planned(island):
                    keep_all.add(pocket)
                else:
                    cost = self._gov_fx_cost(island, due, needs[ledger.GOV], width)
                    pool = self._pool_needs(island, pooled, quota_used, cost)
                    floors[pocket], needs[pocket] = pool.floors, pool.needs
                    caps[pocket] = pool.caps
                    if due_bid:
                        dues_now[pocket] = pool.now
            currencies = set(blocs.currencies_of(self.world, i))
            for entity_needs in needs.values():
                currencies |= set(entity_needs)
            halted = {  # 止まっている商社は外貨を持ったまま、売りも買いもしない（W-159）
                traders.fx_entity(self.config, f)
                for f in traders_of(island, self.config)
                if f.ext.get("halted_until", 0) >= self.turn
            }
            for entity, held in fxmoney.holdings(island).items():
                currencies |= {int(k) for k, (amount, _) in held.items() if amount > 0}
                # 中央銀行の注文は fxrates.dealer_orders が出す
                if entity != ledger.CB and entity not in halted:
                    payers.setdefault(entity, Payer(entity))
            # 中央銀行の介入と固定相場の通貨（フェーズ3-3。注文は intervention_orders が出す）
            steered = {int(k) for k in island.policy.fx_intervention} | {
                int(k) for k in island.policy.fx_peg
            }
            currencies |= steered
            put_off = self._bonds_put_off(island)
            for currency in sorted(currencies - {i}):
                if currency not in self.world.islands:
                    continue
                fxrates.ensure(self.world, island, currency)
                scheduled = sum(  # このターンに効く契約で、この通貨で払い・受け取る額
                    money_of(c["price"], c["qty"])
                    for c in moving
                    if c["currency"] == currency and i in (c["buyer"], c["seller"])
                ) + freights.get((i, currency), 0)
                room = abroad.reserve_room(island, self.config)  # 受け身の注文の上限まで
                if room is not None:
                    room = fxrates.to_foreign(island, currency, room)
                book = fxrates.Book(
                    depth=fxrates.depth(island, currency, self.config, scheduled),
                    peg_band=fxrates.peg_band(self.config),
                    reserve_room=room,
                    meets_demand=bool(self.config.get("fx.dealer_meets_demand")),
                    by_size=bool(self.config.get("fx.rate_moves_by_size")),
                    # 受け身の売りに足りない分は、中央銀行どうしの融通で借りる（swap.py）
                    borrow_room=swap.available(
                        self.world, self.config, i, currency, limits=lending
                    ),
                    borrow=partial(swap.draw, self.world, self.config, i, currency, limits=lending),
                    deposits=export_plan.deposits_held(island, currency),
                )
                reference = fxrates.rate(island, currency)
                for entity in sorted(payers):
                    # ひと月休ませた国（GT-54）の国債を買うための外貨は、次の月まで売らない: 銀行は
                    # その通貨の全部、政府はこの月に買うはずだった額（put_off）まで
                    waits = currency in resting and ledger.is_bank(entity)
                    self._fx_orders(
                        island,
                        book,
                        entity,
                        payers[entity],
                        currency,
                        needs.get(entity, {}).get(currency, []),
                        floors.get(entity, {}).get(currency),
                        short.get(entity, 0),
                        reference,
                        width,
                        due.get(currency, 0) if entity == ledger.GOV else 0,
                        waits or entity in keep_all,
                        caps.get(entity, {}).get(currency),
                        dues_now.get(entity, {}).get(currency),
                        hold=put_off.get(currency, 0) if entity == ledger.GOV else 0,
                        at_once=entity in set_aside,
                    )
                    if short.get(entity, 0) > 0:  # 売る分は、次の通貨の分から引く
                        have = fxmoney.holding(island, entity, currency)
                        short[entity] = max(0, short[entity] - have * reference // BASIS)
                if not book.buys and not book.sells and currency not in steered:
                    continue
                before = fxmoney.holding(island, ledger.GOV, currency)
                price, volume, _, _ = fxrates.clear(self.world, island, currency, book, width)
                lending.use_reserves(i, currency, book.reserves_sold)
                island.stats[f"fx.volume.{currency}"] = volume
                record = self.contract_fx.get((i, currency))
                if record is not None:  # このターンの契約の払いのために、政府が板で買えた分
                    bought = fxmoney.holding(island, ledger.GOV, currency) - before
                    record.market = max(0, min(bought, record.need - record.had - record.reserve))
            for entity, (held, bill) in set_aside.items():
                funds.release(island, payers[entity], held)
                kept = min(bill, funds.available(island, payers[entity]))
                funds.commit(island, payers[entity], kept)
                self.bills.append((i, payers[entity], kept))
        self._plan_debt_service()  # 計画経済の借り手の債務の支払い（FX-86 の案 2）
        swap.service(self.world, self.config, self.out)  # 融通の利払いと返済

    def _import_plan(
        self,
        island: IslandState,
        f: Facility,
        quota_used: dict[str, int],
        ships_now: bool = True,
    ) -> list[tuple[int, int, int, int, int]]:
        """商社の輸入の見込み（FX-61）: 輸入している財ごとに (決済通貨, 1 ターン分の量,
        fx.keep_turns ターン分の量, 指値, 輸入が引き合う一番高いレート)。量は注文の量（FX-66）を
        狙う量までにしたものを、圏の市場の注文と同じ頭打ち（輸入の割り当ての残り・圏の船で運べる量・扱える
        重さの残り）で縮める。2 ターン目からは狙う量を、割り当てと扱える重さ（財の間で分ける）で
        縮めた分（空いた船の数は次のターンには変わるので見ない）。ships_now でなければ 1 ターン分も
        空いた船の数で縮めない（_import_room）。quota_used（財 → 島のほかの商社が見込んだ量）に、
        見込んだ量を足す。計画経済の商社は外貨を買わないので空。"""
        if traders.is_planned(island):
            return []
        keep = self.config.get("fx.keep_turns")
        found = self.found.get(island.id) or {}
        left = traders.capacity(self.config, f)
        for good, item in traders.goods_of(f).items():  # 輸出の荷も扱える重さを使う
            if item.get("dir") == traders.EXPORT:
                left -= weight(self.defs, good, stock.total(f.stock, good))
        rows = []  # (財, 決済通貨, 1 ターン目の量, 2 ターン目からの量, 指値, 引き合うレート)
        for good, item in sorted(traders.goods_of(f).items()):
            if item.get("dir") != traders.IMPORT or not item["m"] or item.get("bm") is None:
                continue
            p = found.get(good)
            if p is None or not traders.importable(p) or p.import_bloc != item["bm"]:
                continue
            quota = cap = policy.quota(island, good)
            if quota is not None:
                quota = max(0, quota - quota_used.get(good, 0))
            big = 10**18  # 扱える重さは下で財の間に割り振る（FX-67）
            asked = traders.import_want(self.config, item)
            # 圏の分け方は割り当ての全部で決め、1 ターン目の量だけを、島のほかの商社の残りで縮める
            for bloc_id, part_, flow in self._import_parts(good, item, asked, cap):
                bloc = blocs.find(self.world, bloc_id)
                rate = p.import_rate if bloc_id == p.import_bloc else p.sources.get(bloc_id)
                if bloc is None or rate is None:  # 引き合わなくなった 2 番目の圏（FX-108）
                    continue
                terms, _ = self._import_terms(island, good, bloc)
                if terms is None:
                    continue
                # 外貨は 1 ターンに流れる分（狙う量）までしか前もって買わない。持つ量を埋める分
                # （FX-66）は、持っている外貨の余りで買う（埋める分まで外貨を買うと、外貨の足りない
                # 島で埋まらないまま毎ターン自国通貨を売り続け、通貨が前の 2〜9 倍の速さで下がり、
                # 食料も輸入できなくなった。2026-11-12 の full と調べ 2・3）。流れが圏の荷の 1 口
                # （MK-53）に満たないときは、1 口の分まで
                least = lots.parcel(self.config, self.defs.goods, good).least
                want = min(part_, max(flow, least) if least > 1 else flow)
                first, _, _ = self._import_room(
                    island, good, bloc, want, big, quota, False, ships_now
                )
                if quota is not None:
                    quota = max(0, quota - first)
                # 2 ターン目からは 1 ターンに流れる分（狙う量）で数える（FX-66）
                each, _, _ = self._import_room(island, good, bloc, flow, big, cap, False, False)
                if first <= 0 and each <= 0:
                    continue
                # 外貨の見込みは、品物の代金に決済通貨で払う借りた船の運賃を足す
                price = terms.limit + terms.charter
                rank = terms.profit / max(1, terms.cost)
                rows.append((good, bloc["currency"], first, each, price, rate, flow, rank))
        units = [unit_weight(self.defs, r[0]) for r in rows]
        ranks = [r[7] for r in rows]
        firsts = traders.share_by_rank(
            [min(r[2], r[6]) for r in rows],
            [max(0, r[2] - r[6]) for r in rows],
            units,
            left,
            ranks,
        )
        eaches = traders.share_by_rank([r[3] for r in rows], [0] * len(rows), units, left, ranks)
        out = []
        for (good, currency, _, _, limit, rate, _, _), first, each in zip(
            rows, firsts, eaches, strict=True
        ):
            if first <= 0 and each <= 0:
                continue
            quota_used[good] = quota_used.get(good, 0) + first
            out.append((currency, first, first + each * (keep - 1), limit, rate))
        return out

    def _splits(self, item: dict[str, Any]) -> bool:
        """この財の輸入の注文を、いくつもの圏に分けるか（FX-108。切り替えを切に戻した最初のターンは、
        分ける圏が財に残っていても分けない）。"""
        return self.second and traders.SOURCES in item

    def _import_parts(
        self, good: str, item: dict[str, Any], want: int, quota: int | None
    ) -> list[tuple[int, int, int]]:
        """輸入の注文 want（traders.import_want）を、買う圏に分けた [(圏, 量, 1 ターンに流れる分)]。
        分ける圏（_splits。FX-108）がなければ、全部を item["bm"] に出す。輸入の割り当ては
        圏に分ける前の合計にかかる（残り quota までに縮めてから分ける）。流れる分は、圏ごとの量に
        比例して分ける（外貨を前もって買うのは流れる分だけなので、詰まった圏の様子見の分に先に
        当てると、次の圏で買える分の外貨が減る）。"""
        flow = item["m"]
        if not self._splits(item) or want <= 0 or (quota is not None and quota <= 0):
            return [(item["bm"], want, flow)]
        if quota is not None:
            want, flow = min(want, quota), min(flow, quota)
        parcel = lots.shipment(self.config, self.defs.goods, good)
        small = lots.parcel(self.config, self.defs.goods, good) != lots.ANY
        parts = traders.split_import(item, want, parcel, small)
        return [(bloc, qty, flow * qty // want) for bloc, qty in parts.items()]

    def _import_needs(
        self,
        island: IslandState,
        f: Facility,
        quota_used: dict[str, int],
        ships_now: bool = True,
    ) -> tuple[dict[int, list[tuple[int, int | None]]], dict[int, int], dict[int, list[int]]]:
        """外貨の見込み（FX-61）: 通貨ごとの [(fx.keep_turns ターン分の額, 引き合う一番高いレート)]
        と、通貨ごとの1ターン分の額（決済通貨）と、通貨ごとに 1 つ目と同じ並びの、そのうちこの
        ターンに払う分の額（FX-102）。島の通貨の圏の分も入れる（使えるお金を分ける比に使う。為替では
        買わない）。"""
        full: dict[int, list[tuple[int, int | None]]] = {}
        step: dict[int, int] = {}
        now: dict[int, list[int]] = {}
        for currency, first, total, limit, rate in self._import_plan(
            island, f, quota_used, ships_now
        ):
            full.setdefault(currency, []).append((money_of(limit, total), rate))
            step[currency] = step.get(currency, 0) + money_of(limit, first)
            now.setdefault(currency, []).append(money_of(limit, first))
        return full, step, now

    def _bank_bill(self, island: IslandState, f: Facility, spendable: int) -> int:
        """商社がこのターンの銀行の段で、借り換えずに払う額（FX-125）: 利子、運転資金のほかの借入の
        返す時期に入った元金と、運転資金の元金のうち借り換えの枠（担保の値打ち × loans.trade_ratio。
        BK-59）に入らない分。spendable は外貨の買いに使えるお金で、外貨に替われば担保になる。

        金利は銀行の段と同じ式で出し直す（借入の割合が上がると金利も上がり、前の金利で数えると少し
        足りない）。払うお金の分だけ担保も減る（外貨を売るか、買わずに残す）ので、枠に入らない分は
        1 − loans.trade_ratio で割って見積もる。"""
        entity = facility_entity(f.id)
        rate_of = self.ctx.formula("loan_rate")
        bill = working = rolled = 0
        for loan in banks.loans_by_borrower(island, entity):
            if loan.purpose == banks.RECEIVER:
                continue
            balance = banks.outstanding(island, loan)
            rate = max(loan.rate, rate_of(island, self.ctx, loan.lender, entity))
            bill += ledger.interest(balance, rate)
            principal = min(balance, loan.installment) if self.turn >= loan.repay_from else 0
            if loan.purpose == banks.WORKING:
                working += balance
                rolled += principal
            else:
                bill += principal
        if not self.config.get("loans.trade_rollover"):  # 借り換えはない（BK-59 が切）
            return bill + rolled
        ratio = to_basis(self.config.get("loans.trade_ratio"))
        cover = sum(traders.trade_collateral(island, f)) + spendable
        over = working - part(max(0, cover - bill), ratio)
        if over > 0:  # 1 でも足りなければ遅れに数えるので、端数は切り上げる
            bill += min(rolled, -(-over * BASIS // max(1, BASIS - ratio)))
        return bill

    @staticmethod
    def _fx_caps(
        island: IslandState,
        entity: str,
        full: dict[int, list[tuple[int, int | None]]],
        step: dict[int, int],
        spendable: int,
    ) -> tuple[dict[int, int], bool]:
        """通貨ごとに、このターンに輸入のために買ってよい外貨（FX-61）: 持ち高を fx.keep_turns
        ターン分の見込みへ 1 ターン分ずつ近づける分を、使えるお金 spendable（通貨ごとの見込みの比で
        分ける）までにする。使えるお金で頭打ちになった通貨があれば True も返す（FX-62）。"""
        wanted: dict[int, int] = {}
        for currency, items in full.items():
            total = sum(amount for amount, _ in items)
            have = fxmoney.holding(island, entity, currency) if currency != island.id else 0
            wanted[currency] = max(0, min(total - have, step.get(currency, 0)))
        values = {
            c: (amount if c == island.id else fxrates.to_own(island, c, amount))
            for c, amount in wanted.items()
        }
        total_value = sum(values.values())
        caps: dict[int, int] = {}
        limited = False
        for currency, amount in sorted(wanted.items()):
            if currency == island.id:
                continue
            share = spendable * values[currency] // total_value if total_value > 0 else 0
            cap = min(amount, fxrates.to_foreign(island, currency, share))
            limited = limited or cap < amount
            caps[currency] = cap
        return caps, limited

    def _note_missed(
        self,
        island: IslandState,
        f: Facility,
        entity: str,
        good: str,
        terms: _ImportTerms,
        cut_capacity: int,
        cut_money: int,
        currency: int,
    ) -> None:
        """取り逃した儲け（FX-62）: 引き合う輸入のうち、商社の扱える重さか自分のお金で買えなかった
        量を数える。お金の分は、前のターンの銀行の段で銀行の体力（自己資本比率・大口融資の規制）に
        断られた商社と、外貨の注文を出しきったのに為替で買えなかった分は数えない（新しい商社も同じ
        壁に当たるため）。船・割り当ても数えない。仕入れを続ける決まり（FX-111）が入なら、指値が圏の
        値段に届かない注文も数えない（重さやお金があっても買えなかった）。"""
        if traders.is_planned(island) or terms.profit <= 0:
            return
        if not terms.reach and traders.steady_import(island, self.config):
            return
        missed = cut_capacity
        if cut_money > 0 and traders.state_of(f).get("bank_wall") != self.turn - 1:
            if currency == island.id or entity in self.fx_limited.get(island.id, set()):
                missed += cut_money
        if missed > 0:
            goods = self.missed.setdefault((island.id, f.id), {})
            profit, cost = terms.profit, terms.cost
            if good in goods and (island.id, f.id, good) in self.splits:  # 先の圏の分（FX-108）
                qty, profit0, cost0, cut0 = goods[good]
                profit = (profit * missed + profit0 * qty) // (missed + qty)
                cost = (cost * missed + cost0 * qty) // (missed + qty)
                missed, cut_capacity = missed + qty, cut_capacity + cut0
            goods[good] = (
                missed,
                profit,
                cost,
                cut_capacity,  # そのうち扱える重さで削った量（商社の建て増しの根拠。W-308）
            )

    def _keep_import_needs(
        self, island: IslandState, found: dict[str, traders.Prospect] | None = None
    ) -> None:
        """次のターンの1ターン分の輸入の見込み（決済通貨ごと）を商社に書く（FX-61。銀行の段の
        次の支払いの見込みが読む。economy/start.py の next_payments）。記録の段で、狙う量と圏の
        値段を見直した後に出し直す（圏を選び直した時の見込み found があれば、それを使う）。"""
        if found is None:
            found = traders.prospects(island, self.defs, self.config)
        self._keep_sources(island, found)
        self.found[island.id] = found
        quota_used: dict[str, int] = {}
        working = {f.id for f in traders_of(island, self.config, self.turn)}
        for f in traders_of(island, self.config):
            state = traders.state_of(f)
            state.pop(traders.IMPORT_NEED, None)
            if f.id not in working:
                continue
            _, step, _ = self._import_needs(island, f, quota_used, ships_now=False)
            need = {str(c): amount for c, amount in sorted(step.items()) if amount > 0}
            if need:
                state[traders.IMPORT_NEED] = need

    def _keep_sources(self, island: IslandState, found: dict[str, traders.Prospect]) -> None:
        """FX-108: 次のターンの輸入の注文を分けて出す圏と、その圏で買えそうな量を財に書く
        （traders.SOURCES。traders.split_import が読む）。引き合う圏が 2 つ以上ある財だけ。

        買えそうな量は、このターンのその圏での買え方と、圏の売れ残りから見積もる
        （traders.likely_import）。"""
        split = traders.splits_imports(island, self.config)
        working = {f.id for f in traders_of(island, self.config, self.turn)} if split else set()
        for f in traders_of(island, self.config):
            for good, item in traders.goods_of(f).items():
                item.pop(traders.SOURCES, None)
                sources = found[good].sources if good in found else {}
                if len(sources) < 2 or f.id not in working or item.get("dir") != traders.IMPORT:
                    continue
                fills = self.fills.get((island.id, f.id, good), {})
                rows = []
                for bloc_id in sources:
                    bloc = blocs.find(self.world, bloc_id)
                    if bloc is None:
                        continue
                    left = max(0, bloc["supply"].get(good, 0) - bloc["volume"].get(good, 0))
                    alone = len(fills) == 1  # 全部をその圏に出した
                    rows.append([bloc_id, traders.likely_import(fills.get(bloc_id), left, alone)])
                item[traders.SOURCES] = rows

    def _keep_missed(self, island: IslandState) -> None:
        """このターンに取り逃した儲けと仕入れ（FX-62）を、財ごとに島の市場の本当の品不足（FX-65）までに
        縮めて商社に書く（商社ごとの多めの狙いで膨らまないように）。"""
        records = {m.good: m for m in island.markets}
        by_good: dict[str, int] = {}
        for (iid, _), goods in self.missed.items():
            if iid == island.id:
                for good, (qty, _, _, _) in goods.items():
                    by_good[good] = by_good.get(good, 0) + qty
        for f in traders_of(island, self.config):
            goods = self.missed.get((island.id, f.id), {})
            profit = cost = cap_profit = cap_cost = load = 0
            for good, (qty, unit_profit, unit_cost, cut) in sorted(goods.items()):
                # 島の市場の本当の品不足（約定の値段以上で買えなかった量。FX-65）までに縮める
                unmet = traders.true_shortage(island, records.get(good))
                shrunk = qty * min(unmet, by_good[good]) // max(1, by_good[good])
                profit += money_of(unit_profit, shrunk)
                cost += money_of(unit_cost, shrunk)
                # 扱える重さで削った分だけ（W-308。お金の分は建て増しても解けない）
                cut = shrunk * min(cut, qty) // max(1, qty)
                cap_profit += money_of(unit_profit, cut)
                cap_cost += money_of(unit_cost, cut)
                load += weight(self.defs, good, cut)
            if self.config.get("trade.trader_expand"):  # 建て増し 1 つで扱える分まで
                cap_profit, cap_cost = traders.one_more_size(
                    island, self.defs, self.config, f, load, cap_profit, cap_cost
                )
            turn = traders.state_of(f).setdefault("turn", {})
            turn["missed"] = [profit, cost]
            turn["missed_cap"] = [cap_profit, cap_cost]

    def _from_reserve(self, island: IslandState, currency: int, due: int) -> _ContractFx:
        """国の契約のこのターンの払いに要る外貨 due のうち、政府の手持ちで足りない分を、中央銀行が
        持っている外貨（為替介入で買った分や、受け身の買いで貯まった分）から先に受け取る（2026-10-20
        セビーリャさんの決定「国の契約だけ」。商社の輸入には回さない）。今のレートで、政府が自国通貨を
        中央銀行に払う（為替の市場で中央銀行から買うときと同じ仕訳の種類 fx_exchange。中央銀行の
        売りとして fx.dealt にも数える）。足りない分は、これまでどおり為替の市場で買う
        （_fx_orders）。介入で外貨を買っている通貨では中央銀行の受け身の売りが出ないので、前は政府が
        板で買えず、外貨を貯めている国でも契約が届かなかった（試し遊び1回目）。計画経済の国営の商社が
        中央銀行に預けている分（FX-83）は使わない（export_plan.own_reserves）。"""
        record = _ContractFx(need=due, had=fxmoney.holding(island, ledger.GOV, currency))
        e = fxrates.rate(island, currency)
        take = min(
            due - record.had,
            export_plan.own_reserves(island, currency),
            funds.available(island, gov_payer()) * BASIS // max(1, e),
        )
        own = fxrates.to_own(island, currency, take)
        if take <= 0 or own <= 0:
            return record
        funds.pay(island, gov_payer(), ledger.CB, own, "fx_exchange")
        fxmoney.transfer(
            self.world,
            currency,
            (island.id, ledger.CB),
            (island.id, ledger.GOV),
            take,
            "fx_exchange",
            own,
        )
        key = f"fx.dealt.{currency}"
        island.stats[key] = island.stats.get(key, 0) - take
        record.reserve = take
        return record

    def _capital_needs(
        self,
        island: IslandState,
        needs: dict[str, dict[int, list[tuple[int, int | None]]]],
        floors: dict[str, dict[int, int]],
        payers: dict[str, Payer],
        width: int,
    ) -> None:
        """外国の国債を買うための外貨（フェーズ3-3。hakoniwa_core/trade/abroad.py）。政府は命令
        set_foreign_bonds で毎ターン買う額面の分を値幅の上端まで買う。市中銀行は abroad.bank_needs
        の分を値幅の上側の半ばまでで買い、当てのない外貨は下側の半ばより安くは売らない。計算し直しで
        ひと月休ませた国（GT-54）の国債は、この月は買えないので数えない。"""
        gov_need = needs.setdefault(ledger.GOV, {})
        for currency, amount in self._bond_orders(island):
            gov_need.setdefault(currency, []).append((amount, None))
        resting = self.ctx.relief.resting
        wanted = abroad.bank_needs(self.world, self.defs, self.config, island, self.turn, resting)
        for bank in sorted(set(wanted) | set(fxmoney.holdings(island))):
            if not ledger.is_bank(bank):
                continue
            payers[bank] = Payer(bank)
            mine = needs.setdefault(bank, {})
            for currency, amount in sorted(wanted.get(bank, {}).items()):
                e = fxrates.rate(island, currency)
                low, high = auction.band(e, width)
                mine.setdefault(currency, []).append((amount, e + (high - e) // 2))
            for key in fxmoney.holdings(island).get(bank, {}):
                e = fxrates.rate(island, int(key))
                low, _ = auction.band(e, width)
                floors.setdefault(bank, {})[int(key)] = e - (e - low) // 2

    def _bond_orders(self, island: IslandState) -> list[tuple[int, int]]:
        """政府が命令 set_foreign_bonds でこのターンに買う外国の国債: [(国 = 通貨, 額面)]。
        計算し直しでひと月休ませた国（GT-54）の国債は、この月は買えないので入れない。"""
        out = []
        for key, amount in sorted(island.policy.foreign_bonds.get(ledger.GOV, {}).items()):
            other = self.world.islands.get(int(key))
            if amount > 0 and other is not None and other.id not in self.ctx.relief.resting:
                if abroad.may_buy(self.world, self.defs, island, ledger.GOV, other):
                    out.append((other.id, amount))
        return out

    def _bonds_put_off(self, island: IslandState) -> dict[int, int]:
        """計算し直しでひと月休ませた国（GT-54）の国債のうち、政府がこのターンに買うはずだった分:
        {国 = 通貨: 額面}。買うのは次の月になるので、そのための外貨は、新しく買わず、持っている分を
        売らずに持ち越す。休ませた国の状態は、そこでまたつまずかないように読まない（その国の側が国債を
        売らないと決めているときは、持ち越した外貨を次の月に売る）。"""
        resting = self.ctx.relief.resting
        if not resting or not policy.may_hold_foreign(island, self.defs, ledger.GOV):
            return {}
        orders = island.policy.foreign_bonds.get(ledger.GOV, {})
        return {
            issuer: orders[str(issuer)]
            for issuer in sorted(resting)
            if orders.get(str(issuer), 0) > 0 and not policy.embargoes(island, issuer, "")
        }

    def _contracts_ahead(self, island: IslandState, currency: int, due: int) -> int:
        """1 ターンの払いが due の国の契約の、次のターンから fx.keep_turns ターン目までの分として、
        政府が前もって持っておく外貨。その分も中央銀行の外貨から先に受け取る（_from_reserve）ので、
        中央銀行に残っている外貨で足りない分だけ。"""
        ahead = due * (self.config.get("fx.keep_turns") - 1)
        return max(0, ahead - export_plan.own_reserves(island, currency))

    def _split_treasury(
        self, island: IslandState, due: dict[int, int], monthly: dict[int, int]
    ) -> None:
        """FX-115（fx.split_treasury_trade）: 国庫直轄の商社のある島の政府の外貨を、貿易の分
        （fxmoney.GOV_POCKET）と、残り（契約の払いと外国の国債の分。ledger.GOV）に分ける。お金を持つ
        のはどちらも国庫で、FM-07 のとおり施設は口座を持たない。

        分け始めるターンに 1 度だけ、政府の外貨のうち、政府がこのターンに持っておく分（契約のこの
        ターンの払いと、次のターンからの分のうち中央銀行の外貨で足りない分、このターンに買う外国の
        国債、計算し直しで買うのが次の月になった国債）を超える分を貿易の分に移す（それまで商社の
        稼ぎを一緒に持っていた）。それより多く残すと、政府が余りとしてすぐ為替で売ってしまう。
        monthly は、計算し直しで外した国との契約も入れた 1 ターン分の払い（_fx。前もって持つ分は
        こちらで数える）。
        国庫直轄の商社がなくなったターンと、切り替えを切に戻したターンには、全部を政府に戻す。
        国庫直轄の商社が 1 つもない島（取り壊した、壊れて直している、独立採算や民営に替えた）では、
        政府が余りとして売る前に、商社のために中央銀行から借りた分を返し、返しきれない分のメモは
        消す（FX-86。切り替えが切でも同じ）。
        独立採算から国庫直轄に替わった商社が自分の名前で持っている外貨は、貿易の分に入れる。ただし、
        代金を国庫より先に渡す相手（口座を閉じたときに払いきれなかった請求など）がいる間は、今までどおり
        商社の名前のまま売って、代金をその相手に渡す（closed.owes・closed.settle。FX-116）。"""
        state = island_state(island)
        direct = [
            f for f in traders_of(island, self.config) if entity_of(self.config, f) == ledger.GOV
        ]
        if not direct:
            for entity in (fxmoney.GOV_POCKET, ledger.GOV):
                export_plan.close_loan(self.world, island, entity)
        if not direct or not self.config.get("fx.split_treasury_trade"):
            marked = state.pop(fxmoney.SPLIT, None) is not None
            if marked or fxmoney.GOV_POCKET in fxmoney.holdings(island):
                self._move_fx(island, fxmoney.GOV_POCKET, ledger.GOV, {})
            return
        if fxmoney.SPLIT not in state:
            state[fxmoney.SPLIT] = self.turn
            kept = {
                currency: due.get(currency, 0) + self._contracts_ahead(island, currency, amount)
                for currency, amount in monthly.items()
            }
            waiting = self._bonds_put_off(island).items()
            for currency, amount in (*self._bond_orders(island), *waiting):
                kept[currency] = kept.get(currency, 0) + amount
            self._move_fx(island, ledger.GOV, fxmoney.GOV_POCKET, kept)
        for f in direct:
            entity = facility_entity(f.id)
            if not closed.owes(island, entity):
                self._move_fx(island, entity, fxmoney.GOV_POCKET, {})

    def _move_fx(self, island: IslandState, source: str, target: str, kept: dict[int, int]) -> None:
        """島の中で、主体 source の外貨のうち kept（通貨 → 残す額）を超える分を、全部の通貨について
        target に移す（FX-115）。中央銀行に預けた外貨の請求なども付け替える。"""
        for key, (amount, _) in sorted(fxmoney.holdings(island).get(source, {}).items()):
            currency = int(key)
            if currency in self.world.islands:
                over = amount - kept.get(currency, 0)
                fxmoney.move(self.world, island, currency, source, target, over, "fx_treasury")
        export_plan.move_claims(island, source, target)

    def _cover_due(self, island: IslandState, currency: int, due: int) -> int:
        """FX-115: このターンの契約の払い due に、政府の外貨で足りない分を、国庫の貿易の分から回す
        （分ける前の順のまま。貿易の分がなければ何もしない）。回した額を返す。"""
        short = due - fxmoney.holding(island, ledger.GOV, currency)
        return fxmoney.move(
            self.world, island, currency, fxmoney.GOV_POCKET, ledger.GOV, short, "fx_treasury"
        )

    def _gov_fx_cost(
        self,
        island: IslandState,
        due: dict[int, int],
        needs: dict[int, list[tuple[int, int | None]]],
        width: int,
    ) -> int:
        """政府がこのターンに為替で買う外貨（契約の払い・前もっての分・外国の国債）の代金の見込み
        （自国通貨。値幅の上端で。FX-115）。"""
        cost = 0
        for currency, items in needs.items():
            want = due.get(currency, 0) + sum(amount for amount, _ in items)
            short = want - fxmoney.holding(island, ledger.GOV, currency)
            if short > 0:
                fxrates.ensure(self.world, island, currency)  # 初めて使う通貨のレートを置く
                _, high = auction.band(fxrates.rate(island, currency), width)
                cost += -(-short * high // BASIS)
        return cost

    def _pool_needs(
        self,
        island: IslandState,
        members: list[Facility],
        quota_used: dict[str, int],
        gov_cost: int,
    ) -> _PoolNeeds:
        """FX-115: 国庫直轄の商社 members が一緒に使う貿易の分の、為替の注文のもと。独立採算の
        商社と同じ決まり（FX-61・FX-102）を、商社の分を足した数に当てる。使えるお金は、国庫の取り
        置いていないお金から、政府がこのターンに買う外貨の代金 gov_cost（契約と外国の国債が先）と、
        賃金と輸出の仕入れの見込みを引いた残り。賃金は予算の項目から払うので、賃金のための外貨の
        売りはしない。"""
        keep = self.config.get("fx.keep_turns")
        wage = island.economy.average_wage or self.config.get("labor.initial_wage")
        found = self.found[island.id]
        floors: dict[int, int] = {}
        full: dict[int, list[tuple[int, int | None]]] = {}
        step: dict[int, int] = {}
        now: dict[int, list[int]] = {}
        reserve = 0
        for f in members:
            for currency, rate in traders.export_floors(f, found).items():
                floors[currency] = min(floors.get(currency, rate), rate)
            wages = traders.workers_wanted(self.config, self.defs, f) * wage * keep
            later = (wages // keep + traders.spend_estimate(f)) * (keep - 1)
            reserve += max(wages, later)
            mine, first, due_now = self._import_needs(island, f, quota_used)
            for currency, items in mine.items():
                full.setdefault(currency, []).extend(items)
                step[currency] = step.get(currency, 0) + first[currency]
                now.setdefault(currency, []).extend(due_now[currency])
        self.reserve[(island.id, ledger.GOV)] = reserve
        spendable = max(0, funds.available(island, gov_payer()) - gov_cost - reserve)
        caps, limited = self._fx_caps(island, fxmoney.GOV_POCKET, full, step, spendable)
        if limited:
            self.fx_limited[island.id].add(fxmoney.GOV_POCKET)
        return _PoolNeeds(floors, full, now, caps)

    @staticmethod
    def _fx_orders(
        island: IslandState,
        book: fxrates.Book,
        entity: str,
        payer: Payer,
        currency: int,
        needs: list[tuple[int, int | None]],
        floor: int | None,
        short: int,
        reference: int,
        width: int,
        due: int = 0,
        keep: bool = False,
        cap: int | None = None,
        now: list[int] | None = None,
        *,
        hold: int = 0,
        at_once: bool = False,
    ) -> None:
        """1つの主体の、1つの通貨の注文。持ち高をこのターンに払う代金 due（政府の契約）と引き合う
        輸入から順に当て、足りない分を買い、余った分を売る。due の足りない分は、値幅の上端の1つの
        指値で、ほかの買いより先に買う（fxrates.add_buy）。keep（計画経済の商社）なら、余った分を
        売らず、輸入のための外貨も買わない（輸入は持っている外貨の範囲。設計「計画経済（3-4）」）。
        cap は needs のために買ってよい量の上限（商社の1ターン分と使えるお金。FX-61）。hold は、
        余った分のうち売らずに持っておく額（足りなくても、そのためには買わない。_bonds_put_off）。

        now（FX-102。fx.import_due_bid が入のときの商社）は needs と同じ並びの、そのうちこのターンに
        払う輸入の代金: 持ち高を全部の財のこのターンの分へ先に当て、足りない分は段に分けず 1 つの
        指値で買う（次のターンからの分は今までどおり段に分ける）。賃金の自国通貨が足りないときに売る
        のも足りない分だけにし、残りは輸入の見込みまで持つ（買い足しはしない）。

        at_once（FX-125。trade.trader_keeps_payments が入のとき）は、その足りない分を段に分けず、
        値幅の下端の 1 つの指値で売る。"""
        have = fxmoney.holding(island, entity, currency)
        if short > 0 and have > 0:  # 賃金を払う自国通貨が足りない: 足りない分は値を選ばず売る
            urgent = min(have, -(-short * BASIS // max(1, reference)))
            fxrates.add_sell(book, entity, payer, urgent, reference, width, single=at_once)
            have -= urgent
            if now is None:
                needs = []
            else:  # FX-102: 輸入の見込みを超える分だけを下で余りとして売る。買い足しはしない
                cap = 0
        total = due + sum(amount for amount, _ in needs)
        if have > total:
            if not keep:
                over = have - total - hold
                fxrates.add_sell(book, entity, payer, over, reference, width, floor)
            return
        left = have - min(have, due)
        if due > have:
            fxrates.add_buy(island, book, entity, payer, due - have, reference, width, due=True)
        if keep:
            return
        if now is not None:
            _Round._fx_import_orders(
                island, book, entity, payer, needs, now, left, reference, width, cap
            )
            return
        for amount, limit in sorted(needs, key=lambda n: -(n[1] or 10**18)):
            cover = min(left, amount)
            left -= cover
            want = amount - cover if cap is None else min(amount - cover, cap)
            if want > 0 and (limit is None or limit > reference):
                fxrates.add_buy(island, book, entity, payer, want, reference, width, limit)
                if cap is not None:
                    cap -= want

    @staticmethod
    def _fx_import_orders(
        island: IslandState,
        book: fxrates.Book,
        entity: str,
        payer: Payer,
        needs: list[tuple[int, int | None]],
        now: list[int],
        left: int,
        reference: int,
        width: int,
        cap: int | None,
    ) -> None:
        """FX-102: 商社の輸入の外貨の買い（fx.import_due_bid）。持ち高 left と買ってよい量 cap を、
        まず全部の財のこのターンに払う分 now へ当て（引き合うレートの高い財から）、足りない分を段に
        分けず 1 つの指値で買う。次のターンからの分（needs の額 − now）は、残りを同じ順で当て、
        足りない分を今までどおり段に分けて買う（このターンの払いを先にそろえる。財ごとに次のターン
        からの分まで当てる形の試しでは、レートの高い財の先の分が持ち高と cap を先に使い、買い
        切れない件の減りが 6 割ほどに留まった。W-352）。"""
        order = sorted(range(len(needs)), key=lambda k: -(needs[k][1] or 10**18))
        for k in order:
            limit = needs[k][1]
            cover = min(left, now[k])
            left -= cover
            want = now[k] - cover if cap is None else min(now[k] - cover, cap)
            if want > 0 and (limit is None or limit > reference):
                got = fxrates.add_buy(
                    island, book, entity, payer, want, reference, width, limit, single=True
                )
                if cap is not None:
                    cap -= got
        for k in order:
            amount, limit = needs[k]
            ahead = max(0, amount - now[k])
            cover = min(left, ahead)
            left -= cover
            want = ahead - cover if cap is None else min(ahead - cover, cap)
            if want > 0 and (limit is None or limit > reference):
                got = fxrates.add_buy(island, book, entity, payer, want, reference, width, limit)
                if cap is not None:
                    cap -= got

    # --- 4. 契約 --------------------------------------------------------------------------

    def _contracts(self) -> None:
        for c, seller, buyer in self._deliverable():
            if self.carriage is None:
                self._fulfil(c, seller, buyer)
            else:  # 自分の船に載らない分は、圏の市場の後（carriage.finish）
                self.carriage.load_own(c, seller, buyer)

    def _deliverable(self) -> Iterator[tuple[dict[str, Any], IslandState, IslandState]]:
        """このターンに荷を届ける契約（番号の順）と、その売り手と買い手。禁輸で止まった契約は、不足を
        残して飛ばす。"""
        for c in contracts.active(self.world, self.turn):
            seller = self.world.islands.get(c["seller"])
            buyer = self.world.islands.get(c["buyer"])
            if seller is None or buyer is None or c["seller"] not in self.islands:
                continue
            if c["buyer"] not in self.islands:
                continue
            c.pop("fx", None)  # 外貨の用意の記録は、外貨が足りなかったターンだけ残す
            if policy.blocked(self.world, seller.id, buyer.id, c["good"]):
                # 禁輸（フェーズ3-3）: その国との契約は届けない（止まったターンに1度だけ知らせる）
                c["short"] = c["qty"]
                contracts.note_short(c, "embargo", self.turn)
                if c.get("tender"):
                    self.tenders.record_embargo(c)
                if not c.get("embargoed"):
                    c["embargoed"] = True
                    args = contracts.short_args(self.world, c, c["qty"], "embargo")
                    seller.log.append(LogEntry("contract_embargoed", args))
                    buyer.log.append(LogEntry("contract_embargoed", args))
                continue
            c.pop("embargoed", None)
            yield c, seller, buyer

    def _due_now(self, c: dict[str, Any]) -> tuple[int, int]:
        """契約 c がこのターンに届ける量と、その刻み（lot）。1 つずつ数える財（MK-52）は 1 単位の倍
        だけ届ける。1 ターン 0.5 隻の契約は端を持ち越し、2 ターンに 1 隻届ける。1 ターンに 1 度だけ
        呼ぶ（持ち越しを書き換える）。"""
        want = c["qty"]
        lot = lots.lot_of(self.config, self.defs.goods, c["good"])
        if lot > 1:
            total = want + c.get(lots.CARRY, 0)
            want = lots.floor(total, lot)
            if total > want:
                c[lots.CARRY] = total - want
            else:
                c.pop(lots.CARRY, None)
        return want, lot

    def _blockade(
        self, c: dict[str, Any], seller: IslandState, buyer: IslandState
    ) -> tuple[bool, int | None]:
        """契約の船出が封鎖に止められたか（MI-34・W-187）と、入札の契約ならその封鎖の持ち主（罰金の
        わけ）。契約の荷も物の援助の荷も船で運ぶので、封鎖の島の出入りは止まる。"""
        if c.get("tender"):
            owner = self.tenders.blockade_by(c)
            return owner is not None, owner
        stopped = naval.blocked(
            self.world, self.defs, self.config, self.turn, buyer.id, seller.id, c["good"]
        )
        return stopped, None

    def _fulfil(self, c: dict[str, Any], seller: IslandState, buyer: IslandState) -> None:
        good, price, currency = c["good"], c["price"], c["currency"]
        want, lot = self._due_now(c)
        # 1 つずつ数える財は、倉庫の端の 0.4 隻は送れない（MK-52）
        limits = {"goods": lots.floor(stock.total(seller.warehouse, good), lot)}
        if price > 0:
            own = funds.available(buyer, gov_payer())
            if buyer.id == currency:
                limits["money"] = own * QUANTITY_SCALE // price
            else:
                held = self._fx_left(buyer, ledger.GOV, currency) * QUANTITY_SCALE // price
                # 外貨が足りないとき、国庫の自国通貨なら足りるのは、外貨を買えなかったため（fx）
                spare = fxrates.to_foreign(buyer, currency, own) * QUANTITY_SCALE // price
                limits["fx" if held + spare >= want else "money"] = held
        # 封鎖に止められた船出は、船が足りないのと分けて数える（MI-34・W-187）
        blockade_by = None
        if unit_weight(self.defs, good) > 0:
            blocked, blockade_by = self._blockade(c, seller, buyer)
            if blocked:
                limits["blockade"] = 0
        limits["ships"] = self._ship_room(buyer, seller, good)
        own_room = self._own_room(buyer, seller, good) if self._foreign_on() else None
        limits["port"] = min(self._port_room(seller, good), self._landing_room(buyer, good))
        qty = min(want, *limits.values())
        qty = max(0, qty)
        qty = lots.floor(qty, lot)  # 1 つずつ数える財は 1 単位の倍だけ届ける（MK-52）
        if qty < want:
            why = min(limits, key=lambda k: limits[k])
            if why == "ships" and port_of(buyer, self.config) is not None:
                # S2: 船が足りずに荷を残した（海運業が船を買う見込みに入れる。港のない島は
                # 船では直らないので数えない）
                self.islands[buyer.id].ship_short = True
                self._short_load(buyer, seller, good, want - qty)
            self._note_short(c, seller, buyer, want - qty, why)
            if c.get("tender"):
                self.tenders.record_short(c, want, limits, blockade_by)
        c["short"] = want - qty
        if qty <= 0:
            return
        own = qty if own_room is None else lots.floor(min(qty, own_room), lot)
        if own < qty and port_of(buyer, self.config) is not None:
            # 外国の船に回した分も、自分の船が足りなかった分に数える（海運業の買う見込みは変えない）
            self.islands[buyer.id].ship_short = True
            self._short_load(buyer, seller, good, qty - own)
        loads = [
            (carrier, stock.take_batches(seller.warehouse, good, q))
            for carrier, q in ((buyer, own), (FOREIGN, qty - own))
            if q > 0
        ]
        self._settle_contract(c, seller, buyer, qty)
        for carrier, cargo in loads:
            self._ship(
                seller,
                buyer,
                good,
                cargo,
                None,
                ledger.GOV,
                "contract",
                c["id"],
                delivery=contracts.delivery_of(c),
                currency=currency,
                carrier=carrier,
            )

    def _note_short(
        self,
        c: dict[str, Any],
        seller: IslandState,
        buyer: IslandState,
        missing: int,
        why: str,
        payer: IslandState | None = None,
    ) -> None:
        """契約の届かなかった量 missing とわけを、両方の国のログと契約に残す。payer は、お金か船の
        足りなかった国（渡さなければ買い手。SH-02）。外貨が足りない（fx）ときは、その国が外貨をどこ
        からいくら用意できたかも残す（契約の画面に出す）。"""
        record = self.contract_fx.get(((payer or buyer).id, c["currency"])) if why == "fx" else None
        fx = record.values() if record is not None else None
        if fx is not None:
            c["fx"] = {"turn": self.turn, **fx}
        by = payer.id if payer is not None else None
        args = contracts.short_args(self.world, c, missing, why, fx, by)
        for island in (seller, buyer):
            shown = args
            if self.carriage is not None and fx is not None and island is not (payer or buyer):
                # 外貨をどこからいくら用意したかは、足りなかった国だけに見せる（契約の画面と同じ）
                shown = contracts.short_args(self.world, c, missing, why, None, by)
            island.log.append(LogEntry("contract_short", shown))
        contracts.note_short(c, why, self.turn, by)

    def _settle_contract(
        self, c: dict[str, Any], seller: IslandState, buyer: IslandState, qty: int
    ) -> None:
        """契約の荷 qty の代金を払い、輸出入・援助・届けた量を記録する（荷を出すのと船は呼
        ぶ側）。"""
        good, price, currency = c["good"], c["price"], c["currency"]
        amount = money_of(price, qty)
        value = amount if seller.id == currency else fxrates.to_own(seller, currency, amount)
        cost = fxmoney.transfer(
            self.world,
            currency,
            (buyer.id, ledger.GOV),
            (seller.id, ledger.GOV),
            amount,
            "contract",
            value,
            payer=gov_payer(),
        )
        books.add_sector(seller, books.WAREHOUSE, "sales", value)
        books.add_trade(seller, "exports", good, value)
        books.add_partner_trade(
            seller, str(buyer.id), "exports", good, value, route=books.ROUTE_CONTRACT
        )
        books.add_sector(buyer, books.WAREHOUSE, "purchases", cost)
        books.add_trade(buyer, "imports", good, cost)
        books.add_partner_trade(
            buyer, str(seller.id), "imports", good, cost, route=books.ROUTE_CONTRACT
        )
        self.islands[seller.id].exports += value
        self.islands[buyer.id].imports += cost
        self.islands[seller.id].settled(currency, amount)
        self.islands[buyer.id].settled(currency, amount)
        c["delivered"] += qty
        c["paid"] += amount
        if c.get("aid"):  # 物の援助: 送った国の島の値段で、経常収支の貿易と移転に入れる
            donor_value = money_of(seller.economy.prices.get(good, 0), qty)
            value = balance.value_of(self.world, buyer, seller.id, donor_value)
            balance.goods_aid(seller, buyer, donor_value, value)

    # --- 船と港の余裕 -------------------------------------------------------------------

    def _port(self, island: IslandState) -> Facility | None:
        """島の動いている港（port_of と同じ。この段の 1 回の中で 1 度だけ探す。W-236 K-2）。"""
        try:
            return self._ports[island.id]
        except KeyError:
            port = self._ports[island.id] = port_of(island, self.config)
            return port

    def _shipping(self, island: IslandState) -> Facility | None:
        """島の海運業（shipping_of と同じ。この段の 1 回の中で 1 度だけ探す。W-236 K-2）。"""
        try:
            return self._shippings[island.id]
        except KeyError:
            shipping = self._shippings[island.id] = shipping_of(island, self.config)
            return shipping

    def _foreign_on(self) -> bool:
        return bool(self.config.get("trade.foreign_carrier.enabled"))

    def _dock(self, island: IslandState) -> bool:
        """島に荷の出入り口がある（動いている港か、港がなくてもはしけ。trade.lighters）。"""
        return self._port(island) is not None or lighters(island, self.config)

    def _ship_room(self, buyer: IslandState, seller: IslandState, good: str) -> int:
        """seller から buyer へ運べる量（1000 分の 1 単位）。外国の船の受け皿（FX-88）があれば、港の
        ある島は船の数で止まらない。"""
        own = self._own_room(buyer, seller, good)
        if (
            self._foreign_on()
            and self._dock(buyer)
            and not naval.blocked(
                self.world, self.defs, self.config, self.turn, buyer.id, seller.id, good
            )
        ):
            return 10**15
        return own

    def _own_room(self, buyer: IslandState, seller: IslandState, good: str) -> int:
        """買い手の島の空いている船と燃料で、seller から運べる量（1000 分の 1 単位）。"""
        if unit_weight(self.defs, good) <= 0:
            return 10**15  # 船は自分で航海して届く
        if self._port(buyer) is None:
            return 0
        if naval.blocked(self.world, self.defs, self.config, self.turn, buyer.id, seller.id, good):
            return 0  # 封鎖に止められた（出入りする船を止める）
        return self._room_on(buyer, buyer, seller, good)

    def _room_on(
        self,
        carrier: IslandState,
        buyer: IslandState,
        seller: IslandState,
        good: str,
        used: tuple[int, int] = (0, 0),
        fueled: bool = False,
    ) -> int:
        """carrier の島の空いている船と燃料で、seller から buyer へ運べる量（1000 分の 1 単位）。
        S1: 出した船は ships.occupy で使っている重さに入るので、空きは ships.free だけで数える（前は
        このターンに出した重さをもう一度引いていた）。used は、まだ出していないが先に使うと決めた
        （船の重さ, 船の重さ × 航海のターン数。為替の段の見込み。SH-03）。fueled なら、燃料が足りて
        いたら運べた量（SH-05）。"""
        f = self._shipping(carrier)
        if f is None or self._port(carrier) is None:
            return 0
        oneway = one_way_turns(self.config, buyer, seller)
        trip = 2 * oneway
        room = ships.free(self.config, f) - used[0]
        if not fueled:
            room = min(room, ships.fuel_room(self.config, f, trip) - used[1] // trip)
        # 船は走る時間の分だけ使う（_ship）ので、運べる重さは、空いている船の重さ ×（片道の
        # ターン数 × 船の速さ ÷ 区画）。近い島へは、1ターンに何度も行き来できる
        room = room * oneway * self.config.get("trade.ship_speed") // route_cells(buyer, seller)
        return max(0, room) * QUANTITY_SCALE // unit_weight(self.defs, good)

    def _reach(self, buyer: IslandState, bloc: dict[str, Any], good: str) -> int:
        """買い手の島の船と、圏のほかの加盟国の空いた船の全部で運べる量の上限（板寄せの前の
        見込み。売り手はまだ決まらないので、一番近いほかの加盟国から運ぶとして数える。借りられない
        国（船を貸さない国、買い手と戦っている国、買い手との間でその財を禁輸している国）は除く）。"""
        if unit_weight(self.defs, good) <= 0:
            return 10**15
        if not self._dock(buyer):
            return 0
        source = self._nearest_member(buyer, bloc)
        if source is None:
            return 0
        landing = self._landing_room(buyer, good)
        if self._foreign_on():
            return landing  # 載らない分は外国の船が運ぶ（FX-88）
        others = [
            self.world.islands[m] for m in bloc["members"] if m in self.islands and m != buyer.id
        ]
        carriers = [buyer] + [
            o
            for o in others
            if o.policy.lend_ships
            and not war.fighting(self.world, o.id, buyer.id, self.turn)
            and not policy.blocked(self.world, o.id, buyer.id, good)
            and not (self.carriage is not None and self._exposed(o, buyer, source))
        ]
        return min(landing, sum(self._room_on(c, buyer, source, good) for c in carriers))

    def _nearest_member(self, buyer: IslandState, bloc: dict[str, Any]) -> IslandState | None:
        """圏のほかの加盟国のうち、buyer に一番近い国（なければ None）。"""
        others = [
            self.world.islands[m] for m in bloc["members"] if m in self.islands and m != buyer.id
        ]
        if not others:
            return None
        return min(others, key=lambda o: (route_cells(buyer, o), o.id))

    def _held_by(self, buyer: IslandState, seller: IslandState, load: int) -> int:
        """荷の重さ load を運ぶ往復の間、ふさぐ船の重さ（1000 分の 1 トン）。荷が着くのはターンの
        区切りだが、船（と船員・燃料）を使うのは実際に走る時間の分だけ（区画 ÷ 船の速さ。片道の
        ターン数に切り上げない）。運賃は荷 1 トン × 区画で払うので、近い島への航海の運賃が、船員の
        賃金と燃料より安くならない。"""
        oneway = one_way_turns(self.config, buyer, seller)
        span = route_cells(buyer, seller)
        return max(1, load * span // (oneway * self.config.get("trade.ship_speed")))

    def _short_load(
        self,
        buyer: IslandState,
        seller: IslandState,
        good: str,
        missing: int,
        owner: IslandState | None = None,
    ) -> int:
        """船が足りずに載せられなかった荷 missing（1000 分の 1 単位）を運ぶのに要った船の重さを足す
        （FX-60）。1ターンの船出は往復の間（片道の 2 倍）、荷の重さ × 区画 ÷（片道のターン数 × 船の
        速さ）の船をふさぐので、毎ターン同じだけ荷が出るなら、荷の重さ × 2 × 区画 ÷ 船の速さの船が
        要る。owner は船が足りない国（渡さなければ買い手。SH-05）。足した重さを返す。"""
        if missing <= 0:
            return 0
        load = weight(self.defs, good, missing)
        need = load * 2 * route_cells(buyer, seller) // max(1, self.config.get("trade.ship_speed"))
        self.islands[(owner or buyer).id].ship_short_load += need
        return need

    def _carriage(
        self, bloc: dict[str, Any], buyer: IslandState, seller: IslandState, good: str, qty: int
    ) -> list[tuple[IslandState, int]]:
        """S1: 圏の市場で約定した荷を運ぶ船を、買い手の島の船、売り手の島の船（積む港にいる）、圏の
        ほかの加盟国の船（売り手に近い順）の順に、空いている分から割り当てる（ほかの国の船は借りて、
        運賃を決済通貨で払う）。[(運ぶ国の島, 量)] を返す。どの船にも載らない分は入れない。どの船も
        1 口（lots.parcel。MK-53）から載せ、1 口に満たない端が残るときは、後の船に載せられれば
        1 口を残す。trade.bloc_cheapest_ships が入なら、借りる船（売り手の島の船も）は運賃の安い順に
        使い、外国の船より高い船は使わない（SH-27。_by_freight）。"""
        parcel = lots.parcel(self.config, self.defs.goods, good)
        if unit_weight(self.defs, good) <= 0:
            return [(buyer, qty)]  # 船は自分で航海して届く
        if not self._dock(buyer):
            return []
        qty = min(qty, self._landing_room(buyer, good))  # はしけの島は揚げられる重さまで
        # 売り手の船もほかの国の船も、貸す国（命令 set_ship_lending で止めていない国）のものだけ
        carriers = (
            [buyer] if seller.id == buyer.id or not seller.policy.lend_ships else [buyer, seller]
        )
        ends = (buyer.id, seller.id)
        others = [
            self.world.islands[m]
            for m in bloc["members"]
            if m in self.islands
            and m not in ends
            and self.world.islands[m].policy.lend_ships
            # 戦っている相手の港へは船を出さず、禁輸している相手の荷は運ばない
            and not any(war.fighting(self.world, m, x, self.turn) for x in ends)
            and not any(policy.blocked(self.world, m, x, good) for x in ends)
        ]
        others.sort(key=lambda o: (route_cells(o, seller), o.id))
        if self.carriage is not None:  # 沈められうる海へは、ほかの国の船を借りて出さない（SH-07）
            lent = [*carriers[1:], *others]
            others = [o for o in lent if not self._exposed(o, buyer, seller)]
            carriers = [buyer]
        if self.cheapest_ships:  # 自分の船に載らない残りは、運賃の安い船から（SH-27）
            others = self._by_freight(others, buyer, seller, bloc["currency"])
        parts: list[tuple[IslandState, int]] = []
        left = qty
        queue = [*carriers, *others]
        for k, carrier in enumerate(queue):
            if left <= 0:
                break
            take = parcel.fit(min(left, self._room_on(carrier, buyer, seller, good)))
            if 0 < left - take < parcel.least and (
                self._foreign_on()
                or any(
                    self._room_on(c, buyer, seller, good) >= parcel.least for c in queue[k + 1 :]
                )
            ):
                take = parcel.fit(left - parcel.least) or take
            if take > 0:
                parts.append((carrier, take))
                left -= take
        if left > 0 and self._foreign_on():
            parts.append((FOREIGN, left))  # 圏・条約の空きの後の残りは外国の船（FX-88）
        return parts

    def _by_freight(
        self, lent: list[IslandState], buyer: IslandState, seller: IslandState, currency: int
    ) -> list[IslandState]:
        """SH-27: 船を貸せる国 lent（積む港に近い順、島の番号の順）から、外国の船より高い国を除き、
        荷主の払う運賃の安い順に並べる（契約の荷の船と同じ選び方。ContractCarriage._hired）。運賃が
        同じなら前の順のまま。貸す船は沈められうる海へ出さないので、同じ荷の運賃が国ごとに違うのは、
        運賃の高さ（_hire_rate）の分だけになる。荷ごとに全部の国の運賃を数えると重いので、高さで比べる。
        """
        if self._foreign_on():
            foreign = self._hire_rate(FOREIGN, buyer, currency)
            ceiling = self._war_risk(foreign, buyer, seller, naval.NO_FLAG)
            lent = [o for o in lent if self._hire_rate(o, buyer, currency) <= ceiling]
        return sorted(lent, key=lambda o: self._hire_rate(o, buyer, currency))

    def _hire_rate(self, carrier: IslandState, buyer: IslandState, currency: int) -> int:
        """carrier の船（FOREIGN なら、買い手 buyer が頼む外国の船）が 1 トンを 1 区画運ぶ運賃を、
        払う通貨 currency に直した数（BASIS 倍。はしけと戦争の危険の分は入れない）。元になる運賃・
        値段・賃金・為替のレートは、圏の市場の間は変わらないので、1 度だけ数える。"""
        home = buyer if carrier is FOREIGN else carrier
        key = (carrier.id, home.id, currency)
        if key not in self._hire_rates:
            if carrier is FOREIGN:
                rate = ships.full_rate(buyer, self.defs, self.config)
                rate *= self.config.get("trade.foreign_carrier.rate")
            else:
                rate = ships.freight_rate(carrier, self.defs, self.config, self._shipping(carrier))
            self._hire_rates[key] = round(
                rate * BASIS * BASIS / max(1, fxrates.rate(home, currency))
            )
        return self._hire_rates[key]

    def _freight(
        self, carrier: IslandState, buyer: IslandState, seller: IslandState, load: int
    ) -> int:
        """carrier の島の船で seller から buyer へ重さ load を運ぶ運賃（carrier の通貨。戦争の危険の
        上乗せを含む）。"""
        shipping = shipping_of(carrier, self.config)
        rate = ships.freight_rate(carrier, self.defs, self.config, shipping)
        freight = rate * load * route_cells(buyer, seller) // QUANTITY_SCALE
        freight = round(freight * lighter_rate(self.config, buyer, seller))  # はしけの端
        return self._war_risk(freight, buyer, seller, carrier.id)

    def _foreign_carrier_freight(
        self,
        buyer: IslandState,
        seller: IslandState,
        load: int,
        arranger: IslandState | None = None,
    ) -> int:
        """外国の船（FX-88）で seller から buyer へ重さ load を運ぶ運賃（船を手配する国 arranger の
        通貨と費用。渡さなければ買い手）。"""
        rate = ships.full_rate(arranger or buyer, self.defs, self.config)
        freight = rate * load * route_cells(buyer, seller) // QUANTITY_SCALE
        freight = round(
            freight
            * self.config.get("trade.foreign_carrier.rate")
            * lighter_rate(self.config, buyer, seller)  # はしけの端（港のない島）
        )
        return self._war_risk(freight, buyer, seller, naval.NO_FLAG)

    def _freight_payer(self, entity: str) -> Payer:
        """借りた船の運賃を自国の通貨で払う支払い元。契約の荷の船（SH-02）が入なら、政府の払う分は、
        代金と自分の船の運賃と同じ貿易の項目に付ける。"""
        if self.carriage is not None and entity == ledger.GOV:
            return gov_payer()
        return Payer(entity)

    def _pay_foreign(
        self,
        buyer: IslandState,
        entity: str,
        f: Facility | None,
        freight: int,
        currency: int,
        route: str,
        sold: bool = False,
    ) -> int:
        """外国の船の運賃（freight は買い手の通貨）を決済通貨で払う（払えるだけ）。お金は島の外へ
        出る。払った額（買い手の自国通貨。外貨は帳簿の値打ち）を返す。売り手が運ぶ契約（SH-02）では、
        buyer は船を手配して運賃を払う売り手の国。"""
        if freight <= 0:
            return 0
        own = buyer.id == currency
        amount = freight if own else fxrates.to_foreign(buyer, currency, freight)
        payer = self._freight_payer(entity) if own else None
        have = funds.available(buyer, payer) if own else self._fx_left(buyer, entity, currency)
        if have < amount:
            short = amount - have
            self.islands[buyer.id].unpaid += (
                short if own else fxrates.to_own(buyer, currency, short)
            )
            amount = have
        if amount <= 0:
            return 0
        cost = fxmoney.spend_abroad(
            self.world, currency, (buyer.id, entity), amount, "foreign_freight", payer=payer
        )
        self._book_freight(buyer, f, cost, sold)
        if f is not None:
            traders.spent_abroad(f, currency, amount)
        books.add_trade(buyer, "imports", books.FREIGHT_ITEM, cost)
        books.add_partner_trade(
            buyer, books.PARTNER_FOREIGN_CARRIER, "imports", books.FREIGHT_ITEM, cost, route=route
        )
        buyer.stats["trade.foreign_freight"] = buyer.stats.get("trade.foreign_freight", 0) + cost
        self.islands[buyer.id].settled(currency, amount)
        return cost

    def _foreign_freight(
        self,
        carrier: IslandState,
        buyer: IslandState,
        seller: IslandState,
        good: str,
        qty: int,
        currency: int,
    ) -> int:
        """S1: ほかの国の船を借りて運ぶときに払う運賃（決済通貨）。買い手の島の船なら 0。"""
        if carrier.id == buyer.id or unit_weight(self.defs, good) <= 0:
            return 0
        if carrier is FOREIGN:
            freight = self._foreign_carrier_freight(buyer, seller, weight(self.defs, good, qty))
            if buyer.id == currency:
                return freight
            return fxrates.to_foreign(buyer, currency, freight)
        freight = self._freight(carrier, buyer, seller, weight(self.defs, good, qty))
        return freight if carrier.id == currency else fxrates.to_foreign(carrier, currency, freight)

    def _settle_cost(
        self,
        buyer: IslandState,
        seller: IslandState,
        good: str,
        qty: int,
        carrier: IslandState,
        price: int,
        currency: int,
        payer: Payer | None,
    ) -> int:
        """約定した qty を carrier の船で運ぶときに、決済通貨で払う額（品物の代金と、ほかの国の船の
        運賃。決済通貨の島（payer がある）は、自分の船の運賃も同じお金から払うので足す）。"""
        cost = money_of(price, qty)
        if carrier.id != buyer.id:
            return cost + self._foreign_freight(carrier, buyer, seller, good, qty, currency)
        if payer is not None and unit_weight(self.defs, good) > 0:
            return cost + self._freight(buyer, buyer, seller, weight(self.defs, good, qty))
        return cost

    def _pay_carrier(
        self,
        buyer: IslandState,
        carrier: IslandState,
        shipping: Facility,
        entity: str,
        f: Facility | None,
        freight: int,
        currency: int,
        route: str = books.ROUTE_BLOC,
        sold: bool = False,
    ) -> int:
        """S1: 借りたほかの国の船の運賃を、決済通貨で運んだ国の海運業に払う（払えるだけ。
        サービスの輸入と輸出。国際収支の shipping_freight）。払った額（買い手の自国通貨。外貨は
        帳簿の値打ち）を返す。相手ごとの内訳の経路は、呼び元の荷の経路（route）をそのまま使う
        （圏の市場の荷か二国間契約の荷かで内訳がずれないように。#6188）。売り手が運ぶ契約（SH-02）
        では、buyer は船を手配して運賃を払う売り手の国。"""
        if freight <= 0:
            return 0
        amount = freight
        if carrier.id != currency:
            amount = fxrates.to_foreign(carrier, currency, freight)
        payer = self._freight_payer(entity) if buyer.id == currency else None
        if payer is not None:
            have = funds.available(buyer, payer)
        else:
            have = self._fx_left(buyer, entity, currency)
        value = freight
        if have < amount:
            short = amount - have
            self.islands[buyer.id].unpaid += (
                short if buyer.id == currency else fxrates.to_own(buyer, currency, short)
            )
            value = freight * have // max(1, amount)
            amount = have
        if amount <= 0:
            return 0
        cost = fxmoney.transfer(
            self.world,
            currency,
            (buyer.id, entity),
            (carrier.id, entity_of(self.config, shipping)),
            amount,
            "shipping_freight",
            value,
            payer=payer,
        )
        books.add(carrier, shipping.id, books.SALES, value)
        books.add_trade(carrier, "exports", books.FREIGHT_ITEM, value)
        books.add_partner_trade(
            carrier, str(buyer.id), "exports", books.FREIGHT_ITEM, value, route=route
        )
        # 貸した船の運賃の収入（船の国の通貨）と、借りた船に払った運賃（買い手の通貨）
        carrier.stats["trade.charter_income"] = carrier.stats.get("trade.charter_income", 0) + value
        buyer.stats["trade.charter_paid"] = buyer.stats.get("trade.charter_paid", 0) + cost
        self._book_freight(buyer, f, cost, sold)
        if f is not None:
            traders.spent_abroad(f, currency, amount)
        books.add_trade(buyer, "imports", books.FREIGHT_ITEM, cost)
        books.add_partner_trade(
            buyer, str(carrier.id), "imports", books.FREIGHT_ITEM, cost, route=route
        )
        self.islands[carrier.id].settled(currency, amount)
        self.islands[buyer.id].settled(currency, amount)
        return cost

    def _landing_room(self, buyer: IslandState, good: str) -> int:
        """はしけの島（trade.lighters）へこのターンにまだ積み出せる量（1000 分の 1 単位）。はしけで
        揚げられる重さを超えて積み出すと、着いた荷が浜で待ち続けるので、積む時に止める。港のある島
        は止めない。"""
        unit = unit_weight(self.defs, good)
        if unit <= 0 or not lighters(buyer, self.config):
            return 10**15
        here = self.islands[buyer.id]
        capacity = ships.island_capacity(buyer, self.config) * QUANTITY_SCALE
        if here.afloat is None:
            here.afloat = sum(
                s["load"]
                for s in self.state["shipments"]
                if s["to"] == buyer.id and s["loaded"] < self.turn
            )
        # 1 ターンに揚げられる重さに加えて、まだ揚がっていない荷が backlog ターン分を超えない
        # ようにする（航海の長さの違う荷が同じターンに着き、浜で待つ荷が積み上がるのを防ぐ。
        # lighter-1206 で浜で待つ荷が最大 71.6 トン）
        backlog = capacity * self.config.get("trade.lighter.backlog_turns") - here.afloat
        room = min(capacity, backlog) - here.landing
        return max(0, room) * QUANTITY_SCALE // unit

    def _port_room(self, island: IslandState, good: str) -> int:
        """島の港でこのターンにまだ積める量（1000 分の 1 単位）。港がなければ 0。"""
        if not self._dock(island):
            return 0
        unit = unit_weight(self.defs, good)
        if unit <= 0:
            return 10**15
        room = ships.island_capacity(island, self.config) * QUANTITY_SCALE
        room -= self.islands[island.id].port_used
        return max(0, room) * QUANTITY_SCALE // unit

    # --- 船出 ------------------------------------------------------------------------------

    def _ship(
        self,
        seller: IslandState,
        buyer: IslandState,
        good: str,
        batches: list[list[int]],
        f: Facility | None,
        entity: str,
        kind: str,
        ref: int,
        seller_payer: Payer | None = None,
        seller_facility: Facility | None = None,
        delivery: str | None = None,
        price: int | None = None,
        currency: int | None = None,
        carrier: IslandState | ForeignCarrier | None = None,
        arranger: IslandState | None = None,
        sold: bool = False,
    ) -> int:
        """荷を買い手の島の船に積んで出す。積む港の使用料（売り手が払う）、船の運賃（買い手が自国の
        海運業に払う）、燃料を払い、運ぶ途中の荷を記録する（契約の荷は届いた物の行き先も）。S1:
        carrier を渡すと、その国の船に積み、運賃を決済通貨でその国の海運業に払う
        （_pay_carrier）。arranger は船を手配して運賃を払う国（渡さなければ買い手。SH-02）、sold は
        その運賃を売る荷の費用に数えるか（_book_freight）。払った運賃（arranger の自国通貨）を返
        す。"""
        carrier = carrier or buyer
        arranger = arranger or buyer
        foreign = carrier is FOREIGN
        qty = sum(q for _, q in batches)
        load = weight(self.defs, good, qty)
        oneway = one_way_turns(self.config, buyer, seller)
        span = route_cells(buyer, seller)
        shipment_id = next_id(self.state, "shipment")
        # 積む港の使用料（売り手）
        port = port_of(seller, self.config)
        fee = ships.fee_for(seller, self.config, load)
        self._pay_fee(seller, seller_payer or gov_payer(), port, fee, seller_facility)
        self.islands[seller.id].port_used += load
        self.islands[seller.id].handled += load
        if lighters(buyer, self.config):
            self.islands[buyer.id].landing += load
        # 船（重さのない財は、自分で航海して届く船など）
        shipping = None if foreign else shipping_of(carrier, self.config)
        arrive = self.turn + oneway
        paid = 0
        if foreign and load > 0:  # 外国の船（FX-88）: 島の船も燃料も使わず、運賃を島の外へ払う
            assert currency is not None
            arrive = self.turn + 2 * oneway
            route = books.ROUTE_CONTRACT if kind == "contract" else books.ROUTE_BLOC
            freight = self._foreign_carrier_freight(buyer, seller, load, arranger)
            paid = self._pay_foreign(arranger, entity, f, freight, currency, route, sold)
            if f is not None:
                traders.add_cost(f, good, paid)
            carried = arranger.stats.get("trade.foreign_load", 0)
            arranger.stats["trade.foreign_load"] = carried + load
        elif load > 0 and shipping is not None:
            arrive = self.turn + 2 * oneway
            held = self._held_by(buyer, seller, load)
            ships.occupy(shipping, shipment_id, held)
            here = self.islands[carrier.id]
            here.ships_used += held
            here.fuel_value += ships.burn(carrier, self.config, shipping, held, 2 * oneway)
            here.carried += load * span
            freight = self._freight(carrier, buyer, seller, load)
            if carrier.id == arranger.id:
                payer = Payer(entity_of(self.config, f)) if f is not None else gov_payer()
                paid = self._pay_freight(arranger, payer, freight, f, sold)
            else:
                assert currency is not None  # 借りた船の運賃は決済通貨で払う
                # 運賃の相手ごとの内訳の経路は、この荷の経路（圏の市場か二国間契約か）を渡す
                route = books.ROUTE_CONTRACT if kind == "contract" else books.ROUTE_BLOC
                paid = self._pay_carrier(
                    arranger, carrier, shipping, entity, f, freight, currency, route, sold
                )
            if f is not None:
                traders.add_cost(f, good, paid)
        cost = None
        if kind == "contract":
            cost = self._landed_cost(buyer, good, qty, ref, paid if arranger is buyer else 0)
        self.state["shipments"].append(
            {
                "id": shipment_id,
                "kind": kind,
                "ref": ref,
                "from": seller.id,
                "to": buyer.id,
                "facility": f.id if f is not None else None,
                "good": good,
                "batches": batches,
                "load": load,
                "loaded": self.turn,
                "arrive": arrive,
                "ship": load > 0 and (foreign or shipping is not None),
                "oneway": oneway,
                **({"foreign": True} if foreign else {}),
                **({"carrier": carrier.id} if not foreign and carrier.id != buyer.id else {}),
                # 買い手でない国が船を手配した荷（SH-02。海で襲われた時の知らせに使う）
                **({"arranger": arranger.id} if arranger.id != buyer.id else {}),
                **({"delivery": delivery} if delivery is not None else {}),
                # 圏の市場の約定の値段と決済通貨（荷を下ろすときの関税。フェーズ3-3）
                **({"price": price, "currency": currency} if price is not None else {}),
                # 契約の荷に買い手の国が払った額（市場に出して持ちすぎになったときの値引き。MK-66）
                **({"cost": cost} if cost is not None else {}),
            }
        )
        loaded = self.cargo["loaded"]
        loaded[good] = loaded.get(good, 0) + qty
        self.islands[buyer.id].shipments.append(shipment_id)
        return paid

    def _landed_cost(
        self, buyer: IslandState, good: str, qty: int, ref: int, freight: int
    ) -> int | None:
        """契約 ref の傷まない荷 qty に、買い手の国が払った額（自国通貨）。代金を今のレートで直した
        額と、買い手が払った運賃 freight の合計。市場に出して持ちすぎになったときの値引きの始まりと
        止まりに使う（MK-66）。切り替えが切のとき、傷みやすい物、値段 0 の援助は None。"""
        if not contract_clearance_on(self.config) or self.defs.goods[good].get("shelf_life"):
            return None
        c = contracts.find(self.world, ref)
        if c is None or c["price"] <= 0:
            return None
        amount = money_of(c["price"], qty)
        currency = c["currency"]
        value = amount if buyer.id == currency else fxrates.to_own(buyer, currency, amount)
        return value + freight

    def _war_risk(
        self, freight: int, buyer: IslandState, seller: IslandState, flag: int | None = None
    ) -> int:
        """戦争の危険の上乗せ（MI-35・MI-57）: 戦争の相手の見張りや封鎖のある区画を通る航海には、
        見込みの損失を運賃に足す（沈む見込み p のとき運賃 ÷ (1 − p)）。SH-07 では、船の国 flag の船
        を実際に沈める艦だけを数える（追い返すだけの艦を数えると、中立の国の船や外国の船の運賃が、
        沈まないのに上がる。ほかの国に貸す船は、沈められうる海へ出さないので上乗せがない）。"""
        if self.carriage is None:
            p = naval.risk(
                self.world,
                self.defs,
                self.config,
                self.turn,
                buyer.id,
                naval.route_cells(self.world, buyer.id, seller.id),
            )
        else:
            p = self._sink_risk(buyer, seller, buyer.id if flag is None else flag)
        return freight if p <= 0 else round(freight / (1 - min(p, 0.95)))

    def _warships(self) -> tuple[list[dict[str, Any]], dict[naval.Cell, dict[int, int]]]:
        """この段の海の襲撃の後の、見張りの艦隊と封鎖（1 度だけ数える。SH-07）。"""
        if self._sea is None:
            self._sea = (
                naval.hunters(self.world, self.defs, self.config),
                naval.blockades(self.world, self.defs, self.config, self.turn),
            )
        return self._sea

    def _sink_risk(self, buyer: IslandState, seller: IslandState, flag: int) -> float:
        """flag の国の船が、seller から buyer への荷を運ぶ航海で沈む見込み（SH-07）。"""
        watchers, groups = self._warships()
        if not watchers and not groups:
            return 0.0
        key = (buyer.id, seller.id, flag)
        if key not in self._sink_risks:
            cells = naval.route_cells(self.world, buyer.id, seller.id)
            self._sink_risks[key] = naval.risk(
                self.world,
                self.defs,
                self.config,
                self.turn,
                buyer.id,
                cells,
                watchers,
                groups,
                flag,
            )
        return self._sink_risks[key]

    def _exposed(self, carrier: IslandState, buyer: IslandState, seller: IslandState) -> bool:
        """carrier の国の船が、seller から buyer への荷を運ぶ航路で沈められうるか（SH-07）。"""
        watchers, groups = self._warships()
        if not watchers and not groups:
            return False
        key = (buyer.id, seller.id, carrier.id)
        if key not in self._exposures:
            cells = naval.route_cells(self.world, buyer.id, seller.id)
            self._exposures[key] = naval.exposed(
                self.world, self.turn, buyer.id, carrier.id, cells, watchers, groups
            )
        return self._exposures[key]

    # --- 5. 圏の市場 ------------------------------------------------------------------------

    def _bidders(self, bloc: dict[str, Any], good: str) -> list[int] | None:
        """FX-101（W-349）: 加盟国の値段の平均に入れる加盟国（このターンの島の市場に、商社のほかに
        その財の買い手のいた加盟国。売りも買いもない国の初値や古い値段を入れない）。
        trade.bloc_average_buyers が切なら None（全部の加盟国）。計算し直しで外した加盟国は入れない
        （GT-54）。"""
        if not self.average_buyers and not self.out:
            return None
        here = [m for m in bloc["members"] if m not in self.out]
        return [m for m in here if good in self._buyers_of(m)] if self.average_buyers else here

    def _wanted(self, bloc: dict[str, Any], good: str) -> bool:
        """FX-101: どこかの加盟国の島の市場に、このターン商社のほかにその財の買い手がいたか（平均に
        入れる加盟国と同じ数え方。商社の輸出の仕入れだけの国は数えない）。計算し直しで外した加盟国が
        いる月は、その国に買い手がいたかを見られないので、いたとみる（圏の値段を消さない。GT-54）。"""
        return any(m in self.out or good in self._buyers_of(m) for m in bloc["members"])

    def _buyers_of(self, island_id: int) -> set[str]:
        found = self._buyers.get(island_id)
        if found is None:
            island = self.world.islands.get(island_id)
            found = market_buyers(island) if island is not None else set()
            self._buyers[island_id] = found
        return found

    def _blocs(self) -> tuple[dict[tuple[int, str], int], dict[tuple[int, str], int]]:
        unmet: dict[tuple[int, str], int] = {}
        sellers: dict[tuple[int, str], int] = {}
        self._plan_imports()
        self._allocate()
        self._plan_borrow()
        self.weight_queue = self._plan_weights()  # 融通で借りた外貨も見込みに入れる（FX-131）
        width = to_basis(self.config.get("trade.bloc_band"))
        no_seller_hold = bool(self.config.get("trade.bloc_no_seller_hold"))
        frees = bool(self.config.get("trade").get("unsold_frees_capacity", False))  # FX-126
        budgets: dict[int, int] = {}  # 商社ごとの扱える重さの残り
        money_left: dict[tuple[int, str, int], int] = {}  # (島, 主体, 通貨) → 使える額の残り
        outside = self._far_buyers()
        for bloc in list(blocs.blocs(self.world)):
            members = [m for m in bloc["members"] if m in self.islands]
            # 圏の外から買う島（W-324）も買い注文を出す（売りは加盟国だけ）。このターンに入った島は
            # 加盟国の分だけにする（両方に数えると、同じ注文を 2 回出す。W-388）
            members += [m for m in outside.get(bloc["id"], []) if m not in bloc["members"]]
            self.fx_queue = self._plan_fx_queue(bloc, members)
            for good in tradable_goods(self.defs):
                key = (bloc["id"], good)
                for queue in self.fx_queue.values():  # この財の板寄せで、取り置きは要らなくなる
                    queue.pop(good, None)
                self._take_weights(key)  # 空けておいた重さも（FX-131）
                buys, sells, bids, asks = self._bloc_orders(
                    bloc, members, good, budgets, money_left
                )
                placed = list(zip(buys, bids, strict=True))  # 取り置きをした買い注文
                offered = self._offered(good, sells, asks) if frees else []  # FX-126
                fixed = blocs.fixed_price(bloc, good)
                bidders = self._bidders(bloc, good)
                reference = fixed or blocs.reference(self.world, bloc, good, bidders)
                if self.average_buyers and not fixed and not buys and not self._wanted(bloc, good):
                    # FX-101: どの加盟国にも商社のほかの買い手がなく、圏の市場にも買いの注文がない
                    # 財は、値段をつけない（相手がいないので値段がつかない。前の値段や初値が残ると、
                    # 商社が買い手のいない圏へ輸出して売れ残る。W-349）。売りに出した輸出の荷の
                    # 売れなかったわけは「圏の買いが足りない」（貿易の画面。ネオンの見直し #9512）
                    blocs.forget_price(bloc, good)
                    reference = None
                    for ask in asks:
                        item = traders.entry(ask.facility, good)
                        item[MARKET_WHY] = WHY_BUYERS
                        if "why" not in item:
                            item["why"] = WHY_BUYERS
                    self._idle_tails(key)
                if reference is None:
                    self._refund(bloc, good, placed, {}, 0, budgets, money_left)
                    self._free_unsold(good, offered, budgets)
                    self._keep_fills(bloc, good, placed, {})
                    continue
                tails = self.tails.get(key, [])
                buys, sells, bids, asks = self._drop_blocked(
                    good, buys, sells, bids, asks, {ask.island for _, ask in tails}
                )
                # 圏内の固定価格（フェーズ3-3）: 値幅 0 で板寄せし、余った側を量に比例して分ける
                parcel = lots.shipment(self.config, self.defs.goods, good)
                result = auction.clear(
                    buys,
                    sells,
                    reference,
                    0 if fixed else width,
                    # 1 口に満たない取り分は、順番に 1 口ずつ配る（MK-53）
                    allocate=lots.in_turns(by_priority, parcel.least // parcel.lot, self.turn),
                    lot=parcel.lot,  # MK-52
                )
                waiting = self.waiting.get(key, 0)
                price = bloc_price(
                    result,
                    buys,
                    sells,
                    reference,
                    fixed,
                    partial(blocs.home_average, self.world, bloc, good, bidders),
                    # 1 口たまるのを待つ売り手がいれば、売り手のいる市場とみて値段を上げる（MK-53）
                    no_seller_hold and not waiting,
                    [order for order, _ in tails],
                )
                self._idle_tails(key, buys, sells, reference, 0 if fixed else width)
                for order, bid, got in zip(buys, bids, result.bought, strict=True):
                    item = traders.entry(bid.facility, good)
                    if got < order.quantity:
                        item[MARKET_WHY] = WHY_SELLERS
                    if got < order.quantity and "why" not in item:
                        item["why"] = WHY_SELLERS
                    # 船のために減らした注文の「船が足りない」は、注文の前（_import_room）に
                    # 1 ターンに流れる分で数える（FX-57・FX-66）。ここで「全部約定したら数える」
                    # と足すと、持つ量を埋める分だけ船に収まらなかった注文まで数えてしまう
                    # （W-316。前の 2026-11-02 の形）
                for order, ask, got in zip(sells, asks, result.sold, strict=True):
                    item = traders.entry(ask.facility, good)
                    if got < order.quantity:
                        item[MARKET_WHY] = WHY_BUYERS
                    if got < order.quantity and "why" not in item:
                        item["why"] = WHY_BUYERS
                volume = 0
                settled: dict[int, int] = {}  # 買い注文の番号 → 払って船に積んだ量
                if result.volume > 0:
                    volume, settled = self._settle_bloc(
                        bloc, good, result.price, result, bids, asks
                    )
                # 取り置きは、払って積んだ量のほかを戻す（船や決済通貨で減らした分も戻す）
                got = {id(buys[b]): n for b, n in settled.items()}
                self._refund(bloc, good, placed, got, result.price, budgets, money_left)
                self._free_unsold(good, offered, budgets)
                self._keep_fills(bloc, good, placed, got)
                self._record_bloc(bloc, good, price, result, volume)
                unmet[key] = result.demand - volume
                sellers[key] = len({id(a.facility) for a in asks}) + waiting
        return unmet, sellers

    def _idle_tails(
        self,
        key: tuple[int, str],
        buys: Sequence[Order] = (),
        sells: Sequence[Order] = (),
        reference: int = 1,
        width: int = 0,
    ) -> None:
        """1 口に足りない端（MK-53）も一緒に売りに出した板寄せ（切と同じ形）をしてみて、全部は
        売れなかった端は、たまるのを待っているのでなく売れ残りとみる: わけを「圏の買いが足りない」に
        する（traders.update_targets が売れ残ったターンに数える）。買いの注文が 1 つもなければ、
        どの端も売れ残り。"""
        tails = self.tails.get(key, [])
        if not tails:
            return
        tried = auction.clear(buys, [*sells, *(order for order, _ in tails)], reference, width)
        for (order, ask), got in zip(tails, tried.sold[len(sells) :], strict=True):
            if got < order.quantity:
                item = traders.entry(ask.facility, key[1])
                item["why"] = item[MARKET_WHY] = WHY_BUYERS

    def _far_buyers(self) -> dict[int, list[int]]:
        """W-324: 圏 → その圏に入っていないのに、商社がその圏から輸入する島（番号の順）。
        trade.far_import が切なら空。"""
        if not self.config.get("trade.far_import"):
            return {}
        out: dict[int, list[int]] = {}
        for i in self.ids:
            island = self.world.islands[i]
            far = traders.far_views(island)
            if not far:
                continue
            wanted = {
                item["bm"]
                for f in traders_of(island, self.config, self.turn)
                for item in traders.goods_of(f).values()
                if item.get("dir") == traders.IMPORT
                and item.get("bm") is not None
                and traders.is_far(island, item["bm"])
            }
            for bloc_id in sorted(wanted):
                out.setdefault(bloc_id, []).append(i)
        return out

    def _drop_blocked(
        self,
        good: str,
        buys: list[Order],
        sells: list[Order],
        bids: list[_Bid],
        asks: list[_Bid],
        waiting: Collection[int] = (),
    ) -> tuple[list[Order], list[Order], list[_Bid], list[_Bid]]:
        """禁輸（フェーズ3-3）で、どの相手とも組めない注文を外す（値段を決める板に入れない）。
        waiting は、1 口に足りない端（MK-53）を持つ売り手の島（売り手と同じに見る）。"""
        sellers = {a.island for a in asks} | set(waiting)
        if not any(
            self.world.islands[i].policy.embargoes for i in {b.island for b in bids} | sellers
        ):
            return buys, sells, bids, asks
        buyers = {b.island for b in bids}

        def open_to(island_id: int, others: set[int]) -> bool:
            return any(not policy.blocked(self.world, island_id, o, good) for o in others)

        keep_b = [i for i, b in enumerate(bids) if open_to(b.island, sellers)]
        keep_s = [i for i, a in enumerate(asks) if open_to(a.island, buyers)]
        return (
            [buys[i] for i in keep_b],
            [sells[i] for i in keep_s],
            [bids[i] for i in keep_b],
            [asks[i] for i in keep_s],
        )

    def _plan_needs(
        self, top: int, queued: bool = False
    ) -> dict[tuple[int, str, int], dict[int, int]]:
        """FX-86: 計画経済の島の国営の商社の、外貨を使う順が top 段までの輸入の注文の額
        （_import_order と同じ量と指値。借りた船の運賃を含む）。(島, 主体, 通貨) → 段 → 額。
        queued なら、このターンの島の市場に行列のある財の分だけ（FX-123）。"""
        needs: dict[tuple[int, str, int], dict[int, int]] = {}
        for i in self.ids:
            island = self.world.islands[i]
            if not traders.is_planned(island):
                continue
            records = {m.good: m for m in island.markets}
            for f in traders_of(island, self.config, self.turn):
                entity = traders.fx_entity(self.config, f)
                for good, item in sorted(traders.goods_of(f).items()):
                    if item.get("dir") != traders.IMPORT or item.get("bm") is None:
                        continue
                    rank = fx_priority(self.defs, good)
                    if rank > top:
                        continue
                    if queued and traders.home_unmet(island, self.config, records.get(good)) <= 0:
                        continue
                    bloc = blocs.find(self.world, item["bm"])
                    if bloc is None or bloc["currency"] == i:
                        continue
                    terms, _ = self._import_terms(island, good, bloc)
                    if terms is None:
                        continue
                    want = traders.import_want(self.config, item, True)
                    if want <= 0:
                        continue
                    want, _, _ = self._import_room(
                        island, good, bloc, want, 10**18, policy.quota(island, good), False
                    )
                    if want <= 0:
                        continue
                    row = needs.setdefault((i, entity, bloc["currency"]), {})
                    row[rank] = row.get(rank, 0) + money_of(terms.limit + terms.charter, want)
        return needs

    def _plan_borrow(self) -> None:
        """FX-86: 計画経済の島の中央銀行が、国営の商社の優先する輸入（外貨を使う順が
        planning.export.borrow_rank 段まで。reserve_rank より上だけ）に足りない外貨を融通で借りて
        商社に渡す（export_plan.borrow_for_imports）。圏の市場の前、市場の島の融通（為替の段）の後。
        段ごとに、全部の計画の島で順 1 の分を先に借り、残りの枠で順 2 を借りる。足りない額は、その段
        までの注文の額（_plan_needs）の合計から商社の持ち高を引いた分。荷を頼み続ける島（FX-123）は、
        そのうち、このターンに行列のある財の注文の額まで（行列のない財の続きの注文のためには
        借りない。稼いだ外貨の範囲で頼む）。このターンに外貨を返済へ回した商社と通貨
        （self.plan_kept）は、足りない額も行列のある財の注文の額だけで数える（続きの注文の分まで
        足りないと数えると、返した分をすぐ借り戻し、1 年を超えた元本が新しい借りに替わる）。
        島の stats に、段ごとの借りたい額・借りた額・借りきれなかった額（自国通貨）と、止まった枠の
        種類（quota・supply）の回数を書く。"""
        self.plan_loan = {}
        guarded = self.config.get("planning.export.reserve_rank")
        top = min(int(self.config.get("planning.export.borrow_rank") or 0), guarded - 1)
        if top <= 0:
            return
        for i in self.ids:
            island = self.world.islands[i]
            if traders.is_planned(island):
                for key in [k for k in island.stats if k.startswith(export_plan.BORROW + ".")]:
                    if not key.startswith(export_plan.BORROW + ".service"):
                        del island.stats[key]
        needs = self._plan_needs(top)
        hold = traders.plan_hold_on(self.config)
        queued = self._plan_needs(top, queued=True) if hold else needs
        got_so_far: dict[tuple[int, str, int], int] = {}
        for rank in range(1, top + 1):
            for key, row in sorted(needs.items()):
                i, entity, currency = key
                island = self.world.islands[i]
                upto = sum(v for r, v in row.items() if r <= rank)
                have = self._fx_left(island, entity, currency)
                most = sum(v for r, v in queued.get(key, {}).items() if r <= rank)
                if hold and key in self.plan_kept:
                    upto = most  # 返済に回した外貨を、同じターンに借り戻さない
                # 借りた分は持ち高に入っているので、前の段までに借りた分は引かない
                need = max(0, upto - have)
                if hold:
                    need = min(need, most - got_so_far.get(key, 0))
                if need <= 0:
                    continue
                got, why = export_plan.borrow_for_imports(
                    self.world, island, self.config, entity, currency, need, self.out
                )
                got_so_far[key] = got_so_far.get(key, 0) + got
                self.plan_loan[key] = got_so_far[key]
                stats = island.stats
                for name, amount in (("want", need), ("got", got), ("short", need - got)):
                    k = f"{export_plan.BORROW}.{name}.{rank}"
                    stats[k] = stats.get(k, 0) + fxrates.to_own(island, currency, amount)
                if why is not None:
                    k = f"{export_plan.BORROW}.stop.{why}"
                    stats[k] = stats.get(k, 0) + 1

    def _plan_debt_service(self) -> None:
        """FX-86 の案 2（planning.export.debt_service）: 融通を借りている計画経済の島は、融通の
        利払いと返済（swap.service）の前に、国営の商社の外貨から、その通貨の燃料と主食の注文の額
        （外貨を使う順 1 段。_plan_needs。FX-123 では、行列のある財の分だけ）を残した分で、
        このターンの利子と 1 年を超えた元本
        （swap.overdue）に足りない分を中央銀行に回す。払う順は、燃料・主食の最低限 → 利子 →
        1 年を超えた元本 → 残り（外貨計画では債務の支払いが蓄えより先）。回した分は、まず中央銀行
        から渡された融通の外貨のメモを減らす。中央銀行は手元に置く分を残さずに返す（swap._repay）。
        島の stats に回した額（自国通貨）を書く。回した商社に残した燃料と主食の分は、財の名前の順で
        先に来る下の段の財（設備など）に使わない（self.plan_kept、_fx_ahead）。"""
        self.plan_kept = {}
        if not self.config.get("planning.export.debt_service"):
            return
        borrowers = [
            self.world.islands[i]
            for i in self.ids
            if traders.is_planned(self.world.islands[i]) and swap.owed(self.world.islands[i])
        ]
        if not borrowers:
            return
        needs = self._plan_needs(1, queued=traders.plan_hold_on(self.config))
        for island in borrowers:
            island.stats.pop(f"{export_plan.BORROW}.service", None)
            export_plan.withdraw_deposits(self.world, island)  # 借り手は融通の貸し手にならない
            for key, lenders in sorted(swap.owed(island).items(), key=lambda row: int(row[0])):
                currency = int(key)
                annual = swap.rate(self.world, self.config, currency)
                # 計算し直しで外した国（GT-54）には、このターンは払わない（swap.service と同じ）
                owed = [v for lender, v in lenders.items() if int(lender) not in self.out]
                due = sum(ledger.interest(v, annual) for v in owed)
                fund = max(
                    0,
                    due
                    + min(swap.overdue(self.world, island, currency), sum(owed))
                    - fxmoney.holding(island, ledger.CB, currency),
                )
                for entity in export_plan._entities(island, self.config, self.turn):
                    if fund <= 0:
                        break
                    minimum = needs.get((island.id, entity, currency), {}).get(1, 0)
                    free = fxmoney.holding(island, entity, currency) - minimum
                    pay = min(fund, max(0, free))
                    if pay <= 0:
                        continue
                    moved = export_plan.pay_to_central_bank(
                        self.world, island, entity, currency, pay
                    )
                    fund -= moved
                    self.plan_kept[(island.id, entity, currency)] = minimum
                    k = f"{export_plan.BORROW}.service"
                    island.stats[k] = island.stats.get(k, 0) + fxrates.to_own(
                        island, currency, moved
                    )

    def _plan_imports(self) -> None:
        """S1: 港のある島は、輸入の注文を船の数で前もって減らさない。圏の市場の荷は、約定した後に
        買い手・売り手・圏のほかの加盟国の空いている船に割り当て（_carriage）、どの船にも載らない分
        だけを減らす。S2: 船が足りないと数えるのも、そのとき（荷を残したとき）だけ。前は、空いている
        船の重さを商社の狙う量（実際に運ぶ量よりずっと多い）と比べ、ほとんどの島で毎ターン「船が
        足りない」になって、使わない船を買い続けていた。"""
        for i in self.ids:
            here = self.world.islands[i]
            dock = port_of(here, self.config) is not None or lighters(here, self.config)
            self.islands[i].import_share = 1.0 if dock else 0.0

    def _bloc_orders(
        self,
        bloc: dict[str, Any],
        members: list[int],
        good: str,
        budgets: dict[int, int],
        money_left: dict[tuple[int, str, int], int],
    ) -> tuple[list[Order], list[Order], list[_Bid], list[_Bid]]:
        currency = bloc["currency"]
        cut = to_basis(self.config.get("trade.trader_cut"))
        clearance = self.config.get("trade.clearance_turns")
        unit = unit_weight(self.defs, good)
        parcel = lots.parcel(self.config, self.defs.goods, good)
        buys: list[Order] = []
        sells: list[Order] = []
        bids: list[_Bid] = []
        asks: list[_Bid] = []
        inside = set(bloc["members"])  # 売るのは加盟国だけ（圏の外から買う島 W-324 は売らない）
        for m in members:
            island = self.world.islands[m]
            e = fxrates.rate(island, currency)
            fee_unit = ships.port_fee(island, self.config) * unit // QUANTITY_SCALE
            subsidy = policy.export_subsidy(island, good)
            cap_q = policy.quota(island, good)
            if cap_q is not None:
                self.quota_left.setdefault((m, good), cap_q)
            cap_x = policy.export_cap(island, good)
            if cap_x is not None:
                self.export_left.setdefault((m, good), cap_x)
            for f in traders_of(island, self.config, self.turn):  # 止まった商社は注文しない
                item = traders.goods_of(f).get(good)
                if item is None:
                    continue
                entity = traders.purse(island, self.config, f, currency)
                left = budgets.setdefault(f.id + m * 10**6, traders.capacity(self.config, f))
                if (
                    m in inside
                    and item.get("dir") == traders.EXPORT
                    and item.get("bx") == bloc["id"]
                ):
                    item.pop("why", None)
                    item.pop(MARKET_WHY, None)
                    qty = min(stock.total(f.stock, good), self._port_room(island, good))
                    if unit > 0:
                        qty = min(qty, left * QUANTITY_SCALE // unit)
                    # 1 口に満たない端は出さず、次のターンの荷に足す（MK-53）
                    ready = qty
                    qty, hit = self._under_export_cap(m, good, parcel.fit(qty))
                    qty = parcel.fit(qty)
                    if hit:  # 輸出の上限（W-348）を使い切った
                        item["why"] = WHY_EXPORT_CAP
                    # 1 口に足りない端だけがある（切なら売りに出す売り手）。輸出の上限（W-348）の
                    # 残りが 1 口に足りない島の売り手は、待っても出せない
                    least = parcel.least
                    tail = 0 < ready < least <= self.export_left.get((m, good), least)
                    if qty <= 0 and not tail:
                        continue
                    limit = None
                    if traders.is_planned(island):
                        # F8: 計画経済（フェーズ3-4）の国の商社は、売れ残った物を国内の値段に
                        # よらず輸出するが、圏の今の値段で売る（値段を受け入れる側。国内の値段との
                        # 差は国庫が持つ。FX-52）。指値なしの売りは、買いが値幅の上端にそろう圏で
                        # 売れる量を増やさず、値段だけを毎ターン値幅ずつ下げ、圏の石炭の値段が作る
                        # 費用の 1/15 まで崩れた
                        limit = blocs.fixed_price(bloc, good) or blocs.reference(
                            self.world, bloc, good, self._bidders(bloc, good)
                        )
                    elif item["age"] < clearance:
                        own = traders.unit_cost(f, good)
                        own = max(1, own + part(own, cut) + fee_unit - subsidy)  # 輸出補助を見込む
                        limit = max(1, -(-own * BASIS // max(1, e)))
                    if qty <= 0:
                        key = (bloc["id"], good)
                        self.tails.setdefault(key, []).append(
                            (Order(ready, limit), _Bid(m, f, entity, good))
                        )
                        if item["x"] or item.get(traders.PLAN_X):  # 1 口たまるのを待っている
                            self.waiting[key] = self.waiting.get(key, 0) + 1
                            item["why"] = WHY_LOT
                        continue
                    sells.append(Order(qty, limit))
                    asks.append(_Bid(m, f, entity, good))
                    budgets[f.id + m * 10**6] = left - weight(self.defs, good, qty)
                    self.islands[m].port_used += weight(self.defs, good, qty)  # 積む分を取っておく
                    continue
                if (
                    m in inside
                    and item.get("dir") == traders.IMPORT
                    and item.get(traders.REEXPORT_BLOC) == bloc["id"]
                ):
                    order = self._reexport_order(island, f, item, good, bloc, left)
                    if order is not None:  # 輸出の上限（W-348）は輸出し直す分にも
                        capped, _ = self._under_export_cap(m, good, order.quantity)
                        capped = parcel.fit(capped)
                        order = Order(capped, order.limit) if capped > 0 else None
                    if order is not None:  # 輸出の荷に替えた持ちすぎの分（FX-64）
                        sells.append(order)
                        asks.append(_Bid(m, f, entity, good))
                        left -= weight(self.defs, good, order.quantity)
                        budgets[f.id + m * 10**6] = left
                        self.islands[m].port_used += weight(self.defs, good, order.quantity)
                split = self.splits.get((m, f.id, good))  # いくつもの圏に分けた注文（FX-108）
                here = item.get("bm") == bloc["id"] if split is None else bloc["id"] in split.parts
                if item.get("dir") == traders.IMPORT and here:
                    order = self._import_order(
                        island, f, entity, item, good, bloc, left, money_left
                    )
                    if order is None:
                        continue
                    if (m, good) in self.quota_left:
                        self.quota_left[(m, good)] -= order.quantity
                    buys.append(order)
                    bids.append(_Bid(m, f, entity, good))
                    budgets[f.id + m * 10**6] = left - weight(self.defs, good, order.quantity)
        # 積む分に取っておいた港の余裕を戻す（約定した分だけ、船出のときに使う）
        for order, ask in zip(sells, asks, strict=True):
            self.islands[ask.island].port_used -= weight(self.defs, good, order.quantity)
        return buys, sells, bids, asks

    def _under_export_cap(self, m: int, good: str, qty: int) -> tuple[int, bool]:
        """輸出の上限（W-348・FS-31）の残りで売り注文の量を縮め、残りから引く。返すのは (量,
        上限を使い切ったか)。上限のない財はそのまま。"""
        key = (m, good)
        if key not in self.export_left or qty <= 0:
            return qty, False
        rest = max(0, self.export_left[key])
        hit = qty >= rest
        qty = min(qty, rest)
        self.export_left[key] = rest - qty
        return qty, hit

    def _reexport_order(
        self,
        island: IslandState,
        f: Facility,
        item: dict[str, Any],
        good: str,
        bloc: dict[str, Any],
        left: int,
    ) -> Order | None:
        """持ちすぎの分が止まりの値でも島で売れず、輸出の荷に替えた分（FX-64。item["reexport"]）の
        圏の市場の売り。荷を買った圏で、圏の今の値段を指値に売る（値段を受け入れる側。指値なしの
        売りは買いが値幅の上端にそろう圏で値段だけを下げるため。F8 と同じ）。"""
        qty = min(item.get(traders.REEXPORT, 0), stock.total(f.stock, good))
        qty = min(qty, self._port_room(island, good))
        unit = unit_weight(self.defs, good)
        if unit > 0:
            qty = min(qty, left * QUANTITY_SCALE // unit)
        qty = lots.parcel(self.config, self.defs.goods, good).fit(qty)  # MK-53
        if qty <= 0:
            return None
        price = blocs.fixed_price(bloc, good) or blocs.reference(
            self.world, bloc, good, self._bidders(bloc, good)
        )
        if not price:
            return None
        return Order(qty, price)

    def _allocate(self) -> None:
        """FX-67: 圏の市場の前に、商社ごとの輸入の注文を全部の圏・財について集め、決済通貨と扱える
        重さが足りなければ、財の名前の順でなく、儲けの割合（島の値段 − 原価）÷ 原価の大きい注文から
        配る（self.alloc。限られた元手は一番儲かる物に回す。割合で薄く配ると、外貨の足りない島で
        食料まで全部の財が細り、値段が何倍にもなった。2026-11-12 の full）。

        注文の量は FX-66 の量を、船（空いた船の全部で運べる量）と輸入の割り当てで縮めたもの。まず
        決済通貨（持ち主ごと・通貨ごとの使えるお金。_import_order と同じく、島の通貨なら賃金と輸出の
        仕入れの見込みを残した預金から運賃と使用料も払う）で、1 ターンに流れる分をその順に、余りを
        足りない分を埋める注文に同じ順に配る。外貨で縮んだ量のまま、扱える重さ（輸出の荷の分を引いた
        残り）を同じ形で割り振る。約定しなかった分の重さは、今どおり板寄せの後に戻す（_refund）。
        仕入れを続ける決まり（FX-111）が入なら、前の圏の値段では儲けの残らない財と、取り分を引いた
        指値がその値段に届かない財の注文は、1 ターンに流れる分も、引き合う財の足りない分を埋める
        注文の後に配る（約定しにくい注文が、引き合う財の枠を先に取らないように。ネオン #9763・
        #10045）。
        計画経済の島の商社は割り振らない（注文は前のまま）。"""
        self.alloc = {}
        self.splits = {}
        for i in self.ids:
            island = self.world.islands[i]
            if traders.is_planned(island):
                # 計画経済の島の商社は前のまま（儲けの順で配ると、公定価格が輸入の原価より安い原料・
                # 部品が後回しになり、化学品・自動車の工場が止まって品切れが増えた。2026-11-13 の
                # full と部分ごとに外した比べで、増えた品切れの半分が計画経済の島だった）
                continue
            groups: dict[tuple[str, int], list[_ImportAsk]] = {}  # 持ち主・通貨ごとの注文
            asks: dict[int, list[_ImportAsk]] = {}  # 商社ごと（財の名前の順）
            steady_on = traders.steady_import(island, self.config)
            for f in traders_of(island, self.config, self.turn):
                for good, item in sorted(traders.goods_of(f).items()):
                    if item.get("dir") != traders.IMPORT or item.get("bm") is None:
                        continue
                    asked = traders.import_want(self.config, item, traders.is_planned(island))
                    # 1 口に満たない端には、お金も扱える重さも配らない（MK-53。_import_order）
                    asked = lots.parcel(self.config, self.defs.goods, good).fit(asked)
                    if asked <= 0:
                        continue
                    quota = policy.quota(island, good)
                    parts = self._import_parts(good, item, asked, quota)
                    if self._splits(item):  # いくつもの圏に分けた（FX-108）
                        self.splits[(i, f.id, good)] = _Split(
                            {b: (qty, flow) for b, qty, flow in parts},
                            capped=quota is not None and quota < asked,
                        )
                    for bloc_id, want, flow in parts:
                        bloc = blocs.find(self.world, bloc_id)
                        if bloc is None:
                            continue
                        terms, _ = self._import_terms(island, good, bloc)
                        if terms is None:
                            continue
                        want, _, _ = self._import_room(
                            island, good, bloc, want, 10**18, quota, False
                        )
                        if want <= 0:
                            continue
                        currency = bloc["currency"]
                        unit = terms.limit
                        if currency == island.id:  # 運賃と使用料も同じお金から払う
                            unit += terms.freight_unit + terms.fee_unit
                        else:  # 借りた船の運賃は決済通貨で払う
                            unit += terms.charter
                        first = terms.reach or not steady_on
                        if not first:  # 流れる分も、埋める注文の中でも、後に配る（FX-111）
                            flow = 0
                        rank = (first, terms.profit / max(1, terms.cost))
                        ask = _ImportAsk(f, good, bloc_id, want, min(want, flow), unit, rank)
                        entity = traders.purse(island, self.config, f, currency)
                        groups.setdefault((entity, currency), []).append(ask)
                        asks.setdefault(f.id, []).append(ask)
            for (entity, currency), rows in sorted(groups.items()):
                money = self._import_money(island, entity, currency)
                got = traders.share_by_rank(
                    [ask.flow for ask in rows],
                    [ask.qty - ask.flow for ask in rows],
                    [ask.unit for ask in rows],
                    money,
                    [ask.rank for ask in rows],
                )
                why = WHY_FUNDS if currency == island.id else WHY_MONEY
                for ask, qty in zip(rows, got, strict=True):
                    ask.cut_money = max(0, ask.flow - qty)
                    ask.why = why if qty < ask.qty else None
                    ask.qty = qty
            for f in traders_of(island, self.config, self.turn):
                rows = asks.get(f.id)
                if not rows:
                    continue
                left = traders.capacity(self.config, f)
                for good, item in traders.goods_of(f).items():  # 輸出の荷も扱える重さを使う
                    if item.get("dir") == traders.EXPORT:
                        left -= weight(self.defs, good, stock.total(f.stock, good))
                flows = [min(ask.qty, ask.flow) for ask in rows]
                got = traders.share_by_rank(
                    flows,
                    [ask.qty - flow for ask, flow in zip(rows, flows, strict=True)],
                    [unit_weight(self.defs, ask.good) for ask in rows],
                    left,
                    [ask.rank for ask in rows],
                )
                for ask, flow, final in zip(rows, flows, got, strict=True):
                    self.alloc[(i, f.id, ask.good, ask.bloc)] = _Allocated(
                        final,
                        max(0, flow - final),
                        ask.cut_money,
                        WHY_CAPACITY if final < ask.qty else ask.why,
                    )

    def _import_terms(
        self, island: IslandState, good: str, bloc: dict[str, Any]
    ) -> tuple[_ImportTerms | None, str | None]:
        """圏 bloc で good を輸入するときの指値と原価（_import_order と外貨の見込み FX-61 で同じ）。
        値がつかない・引き合わないときは (None, わけ)。

        指値は島で売って引き合う一番高い値段を、圏の値幅の上端までにする（それより高くは約定しない
        ので、決済通貨をその分だけ取り置けばよい。島の値段が圏よりずっと高い財で、指値のぶん取り
        置いて外貨を使い切り、ほかの財の注文が出なくなっていた）。関税は、荷を下ろすときに払う分を
        見込んで指値を下げる。計画経済は W-329 の設定が入なら圏の値段を価格上限と比べる。"""
        # 入っている圏の様子か、圏の外から買う道の様子（W-324）
        view = traders.view_for(island, bloc["id"])
        if view is None:
            return None, None
        # 買う圏を選び直さなかった商社も、圏の外から買えるのは様子に値段のある財だけ（FX-89）。
        if good not in view.get("prices", {}) and traders.is_far(island, bloc["id"]):
            return None, WHY_NO_PRICE
        currency = bloc["currency"]
        price = bloc["prices"].get(good) or view.get("prices", {}).get(good)
        if not price:
            return None, WHY_NO_PRICE
        cut = to_basis(self.config.get("trade.trader_cut"))
        seen = self.found.get(island.id, {}).get(good)
        if seen is not None and seen.steady and not self.config.get("trade.steady_keep_cut"):
            # 続けている財は、取り分を削ってでも仕入れる（FX-111。traders.prospects と同じ見方）
            cut = 0
        unit = unit_weight(self.defs, good)
        home = island.economy.prices.get(good, 0)
        if good == self.config.get("trade.ship_good"):  # 海運業の払う一番高い値段まで（FX-110）
            home = ships.ship_value(island, self.defs, self.config)
        e = fxrates.rate(island, currency)
        freight = ships.freight_rate(island, self.defs, self.config)
        freight_unit = freight * unit * view.get("cells", 1) // QUANTITY_SCALE
        # 借りた船の運賃（戦争の割増を含む）の直近の実績の 1 単位あたり（FX-63。traders.prospects
        # と同じ。自国の船の運賃は自国の船で運んだ割合の分だけ）
        share = view.get("charter_share", {}).get(good, 0)
        freight_unit = freight_unit * (BASIS - share) // BASIS
        charter = view.get("charter", {}).get(good, 0)
        freight_unit += charter * e // BASIS
        fee_unit = ships.port_fee(island, self.config) * unit // QUANTITY_SCALE
        own = home - part(home, cut) - freight_unit - fee_unit
        member = island.id in bloc["members"]  # 圏の外の荷には関税がかかる（W-324）
        tariff = 0 if blocs.no_tariff(bloc) and member else policy.tariff_rate(island, good)
        duty_rate = policy.with_tariff(e, tariff)
        limit = own * BASIS // max(1, duty_rate)
        planned = traders.is_planned(island)
        if planned:
            limit = 10**15
        if limit <= 0:
            return None, WHY_PRICE
        fixed = blocs.fixed_price(bloc, good)
        bidders = self._bidders(bloc, good)
        reference = fixed or blocs.reference(self.world, bloc, good, bidders) or price
        width = to_basis(self.config.get("trade.bloc_band"))
        benchmark = None
        if planned and self.config.get("trade.planned_import_cap"):
            benchmark = blocs.planned_import_reference(self.world, bloc, good, bidders)
        if benchmark is not None and fixed:
            price, width = fixed, 0
        _, high = auction.band(reference, width)
        if benchmark is not None:
            margin = to_basis(self.config.get("trade.planned_import_margin"))
            limit = blocs.planned_import_limit(high, benchmark, margin)
            if price > limit:
                return None, WHY_PRICE
        # 1 単位の輸入の原価（自国通貨。圏の値段・関税・運賃・使用料）と、島の値段との差（FX-62）
        cost = price * duty_rate // BASIS + freight_unit + fee_unit
        limit = min(limit, high)
        profit = home - cost
        terms = _ImportTerms(
            limit, freight_unit, fee_unit, cost, profit, charter, profit > 0 and limit >= price
        )
        return terms, None

    def _import_room(
        self,
        island: IslandState,
        good: str,
        bloc: dict[str, Any],
        want: int,
        left: int,
        quota: int | None,
        effects: bool = True,
        ships_now: bool = True,
        flow: int | None = None,
    ) -> tuple[int, str | None, int]:
        """輸入の量 want を、船・扱える重さの残り left・輸入の割り当ての残り quota で縮める。
        (量, わけ, 扱える重さで削った量（割り当てでも買えない分は除く。FX-62）) を返す。effects
        なら、船が足りないことを海運業の見込みに書く（板寄せの前の注文のとき。外貨の見込み FX-61
        では書かない）。ships_now でなければ、空いた船の数では縮めない（港がなければ 0。出た船は
        次のターンの荷下ろしで戻るので、記録の段で次のターンの見込みを出すときと、何ターン分かの
        見込みのとき）。flow（1 ターンに流れる分）を渡すと、船の不足と扱える重さで削った量はその分
        までで数える（FX-66。持つ量を埋める分の注文で船を買い増さない）。"""
        why = None
        cut_capacity = 0
        unit = unit_weight(self.defs, good)
        counted = want if flow is None else min(want, flow)
        if unit > 0:
            if not self._dock(island):  # 港がない（はしけも使えない）
                want, why = 0, WHY_SHIPS
            # 板寄せの前に、自分の船と圏で借りられる空いた船の全部でも運べない分は注文しない
            # （載らない注文が板寄せに残って値段を上げないように）。それでも足りなければ、本当に
            # 船が足りない（S2）
            reach = self._reach(island, bloc, good) if ships_now else want
            if reach < want:
                if effects and self._port(island) is not None and reach < counted:
                    self.islands[island.id].ship_short = True
                    # 載せられなかった荷は、商社が扱える重さまで（それより多い分は船では直らない）
                    source = self._nearest_member(island, bloc)
                    room = left * QUANTITY_SCALE // unit
                    if source is not None:
                        self._short_load(island, source, good, min(counted, room) - reach)
                want, why = reach, WHY_SHIPS
                counted = min(counted, want)
            room = left * QUANTITY_SCALE // unit
            if room < want:
                cut_capacity = max(0, (counted if quota is None else min(counted, quota)) - room)
                want, why = room, WHY_CAPACITY
        if quota is not None and quota < want:
            want, why = max(0, quota), WHY_QUOTA
        return want, why, cut_capacity

    def _import_order(
        self,
        island: IslandState,
        f: Facility,
        entity: str,
        item: dict[str, Any],
        good: str,
        bloc: dict[str, Any],
        left: int,
        money_left: dict[tuple[int, str, int], int],
    ) -> Order | None:
        """輸入の買い注文（量は狙う量の残り、船、扱える重さ、持っている決済通貨、輸入の割り当ての
        残り self.quota_left で頭打ち。指値は _import_terms）。狙う量に届かなかったわけを
        item["why"] に書く（貿易の画面。届いたら消す）。商社が自分のお金か扱える重さで買えなかった
        引き合う量は、取り逃した儲けとして数える（FX-62。_note_missed）。

        注文は圏の荷の 1 口（lots.parcel。MK-53）から出す。1 口に満たない小さな注文は、持つ量その
        ものが 1 口に届かず、待っても 1 口にならないことがあるので、traders.CARRY にためて次に足す。
        ためた 1 口は、荷を買えるまで残す（_settle_bloc が消す。売り手かお金が足りなかったターンに、
        初めからため直さない）。"""
        parcel = lots.parcel(self.config, self.defs.goods, good)
        split = self.splits.get((island.id, f.id, good))
        if split is None:
            want = traders.import_want(self.config, item, traders.is_planned(island))  # FX-66
            flow = item["m"]
        else:  # いくつもの圏に分けた注文の、この圏の分（FX-108）
            want, flow = split.parts[bloc["id"]]
        if split is None or split.ordered is None:  # このターンの 1 つ目の注文
            item.pop("why", None)
            item.pop(MARKET_WHY, None)
        fill = None  # 注文の出来（次のターンに圏へ分ける目安。FX-108）
        whole = parcel.fit(want)
        if self.second and (whole > 0 or want <= 0):
            fill = traders.Fill(whole, min(whole, flow), room=whole)
            self.fills.setdefault((island.id, f.id, good), {})[bloc["id"]] = fill
        terms, why = self._import_terms(island, good, bloc)
        if terms is None:
            if why is not None:
                item["why"] = why
            if want > 0:  # 輸入しようとして出せなかった（W-200）
                self._keep_try(item, split, 0)
            return None
        currency = bloc["currency"]
        limit = terms.limit
        if want <= 0:
            return None
        if whole <= 0:  # 1 口たまるまで待つ
            item["why"] = WHY_LOT
            item[traders.CARRY] = want
            self._keep_try(item, split, want)
            return None
        carried = item.pop(traders.CARRY, 0)
        if carried and want - carried < parcel.least:  # ためて 1 口になった注文
            item[traders.CARRY] = parcel.least
        want = whole
        left = self._weight_share(island, f, good, want, left)  # FX-131
        flow = min(want, flow)  # 1 ターンに流れる分
        quota = self.quota_left.get((island.id, good))
        want, why, cut_capacity = self._import_room(
            island, good, bloc, want, left, quota, flow=flow
        )
        if why is None and split is not None and split.capped:
            why = WHY_QUOTA
        # 決済通貨と扱える重さは、圏の市場の前に財の間で儲けの大きい順に割り振った量まで（FX-67）
        plan = self.alloc.get((island.id, f.id, good, bloc["id"]))
        cut_money = 0
        if plan is not None and plan.qty < want:
            want = plan.qty
            why = plan.why or why
            cut_capacity = max(cut_capacity, plan.cut_capacity)
            cut_money = plan.cut_money
        if fill is not None:
            fill.room = self._shared_room(good, left, quota, plan)
        key = (island.id, entity, currency)
        if key not in money_left:
            money_left[key] = self._import_money(island, entity, currency)
        ahead = self._fx_ahead(key, good)
        money = max(0, money_left[key] - ahead)
        if island.id == currency:  # 運賃と使用料も同じお金から払う
            unit_extra = (terms.freight_unit + terms.fee_unit) * BASIS // max(1, limit)
            money = money * BASIS // (BASIS + unit_extra)
        elif terms.charter > 0:  # 借りた船の運賃も同じ外貨から払う（FX-63）
            money = money * BASIS // (BASIS + terms.charter * BASIS // max(1, limit))
        if money * QUANTITY_SCALE // limit < want:
            short = WHY_FUNDS if island.id == currency else WHY_MONEY
            if ahead > 0 and money_left[key] * QUANTITY_SCALE // limit >= want:
                short = WHY_PRIORITY  # 取り置きがなければ買えた（FX-76）
            cut_money += want - money * QUANTITY_SCALE // limit
            want, why = money * QUANTITY_SCALE // limit, short
        cut_capacity = min(cut_capacity, flow)
        cut_money = min(cut_money, max(0, flow - cut_capacity))
        self._note_missed(island, f, entity, good, terms, cut_capacity, cut_money, currency)
        if why is not None:
            item["why"] = why
        want = parcel.fit(max(0, want))
        self._keep_try(item, split, want)  # 1 口に届かなければ、出せなかったのと同じ（0）
        if want <= 0:
            return None
        money_left[key] -= money_of(limit, want)
        return Order(want, limit)

    def _shared_room(self, good: str, left: int, quota: int | None, plan: _Allocated | None) -> int:
        """扱える重さ（残り left と、財の間の割り振り plan）と輸入の割り当ての残り quota で頼める量
        （FX-108）。どの圏で買っても同じ島と商社の枠なので、圏の詰まり（決済通貨・船・禁輸・値段）
        と分けて数える（traders.likely_import）。"""
        unit = unit_weight(self.defs, good)
        room = left * QUANTITY_SCALE // unit if unit > 0 else 10**18
        if quota is not None:
            room = min(room, quota)
        if plan is not None and plan.why == WHY_CAPACITY:
            room = min(room, plan.qty)
        return max(0, room)

    def _keep_try(self, item: dict[str, Any], split: _Split | None, qty: int) -> None:
        """輸入しようとしたターンと出せた量を財に書く（W-200。市場の段の品切れの値段の探りが読む）。
        いくつもの圏に分けた注文は、圏の分を足す（FX-108）。"""
        if split is not None:
            split.ordered = qty = (split.ordered or 0) + qty
        item[traders.IMPORT_TRY] = [self.turn, qty]

    def _plan_fx_queue(
        self, bloc: dict[str, Any], members: list[int]
    ) -> dict[tuple[int, str, int], dict[str, int]]:
        """FX-76: 計画経済の島の国営の商社が、圏 bloc で財ごとに輸入に要る決済通貨の見込み。圏の
        市場は財の名前の順に回るので、名前の順で先に来る財を買うとき、外貨を使う順（goods.yaml の
        fx_priority）で先の財の分をこの見込みから取り置く（_fx_ahead）。市場経済・混合経済の島は
        数えない。

        見込みは、島・主体ごとに狙う量の残りを足し、前のターンに圏で売りに出た量と輸入の割り当てで
        縮め、空いた船と扱える重さで縮めて、圏の市場に出す指値（_import_terms）で値を付けた額。前の
        ターンに圏で約定がなかった財（売りの値段が値幅に入らない・船が出ないなど）と、前のターンに
        封鎖で船出を断られた財は数えない（入らない財のために外貨を寝かせない）。"""
        currency = bloc["currency"]
        supply = bloc.get("supply", {})
        volume = bloc.get("volume", {})
        wants: dict[tuple[int, str, int], dict[str, list[int]]] = {}  # 鍵 → 財 → [量, 扱える重さ]
        for m in members:
            island = self.world.islands[m]
            if not traders.is_planned(island):
                continue
            for f in traders_of(island, self.config, self.turn):
                entity = traders.purse(island, self.config, f, currency)
                for good, item in sorted(traders.goods_of(f).items()):
                    if item.get("dir") != traders.IMPORT or item.get("bm") != bloc["id"]:
                        continue
                    if item.get("why") == WHY_BLOCKADE or volume.get(good, 0) <= 0:
                        continue
                    want = traders.plan_flow(self.config, item)
                    if want > 0:
                        row = wants.setdefault((m, entity, currency), {}).setdefault(good, [0, 0])
                        row[0] += want
                        row[1] += traders.capacity(self.config, f)
        out: dict[tuple[int, str, int], dict[str, int]] = {}
        for key, goods in sorted(wants.items()):
            island = self.world.islands[key[0]]
            for good, (want, room) in sorted(goods.items()):
                terms, _ = self._import_terms(island, good, bloc)
                if terms is None:
                    continue
                quota = self.quota_left.get((key[0], good), policy.quota(island, good))
                want, _, _ = self._import_room(
                    island, good, bloc, min(want, supply.get(good, 0)), room, quota, effects=False
                )
                if want > 0:
                    out.setdefault(key, {})[good] = money_of(terms.limit, want)
        return out

    def _plan_weights(self) -> dict[int, dict[tuple[int, str], int]]:
        """FX-131（trade.plan_weight_share）: 計画経済の国営の商社が、このターンに燃料と主食（外貨を
        使う順の 1 段）の輸入に使う見込みの重さを、商社ごとに (圏, 財) → 重さ で数える。切なら空。
        財ごとの見込み（_likely_plan_import）の代金の和が、同じ主体の同じ通貨の使えるお金を超える
        ときは、どの財も同じ割合で縮める（同じお金を二重に数えず、板の順で分け方が変わらない）。

        圏の市場は圏と財の名前の順に回り、国営の商社の扱える重さは回って来た順に使う（市場経済・
        混合経済の商社は _allocate が先に割り振る。FX-67）。重さが足りないターンは、先に来る穀物や
        加工食品が使い切り、後の圏から買う石炭が 1 つも頼めない月が続いて、発電所が止まった。"""
        out: dict[int, dict[tuple[int, str], int]] = {}
        if not self.config.get("trade").get("plan_weight_share", False):
            return out
        boards = {bloc["id"]: bloc for bloc in blocs.blocs(self.world)}
        for i in self.ids:
            island = self.world.islands[i]
            if not traders.is_planned(island):
                continue
            # (主体, 通貨) → [(商社, (圏, 財), 重さ, 代金)]
            asked: dict[tuple[str, int], list[tuple[int, tuple[int, str], int, int]]] = {}
            for f in traders_of(island, self.config, self.turn):
                for good, item in sorted(traders.goods_of(f).items()):
                    if fx_priority(self.defs, good) != 1 or item.get("dir") != traders.IMPORT:
                        continue
                    bloc = boards.get(item.get("bm"))
                    if bloc is None or item.get("why") == WHY_BLOCKADE:
                        continue
                    currency = bloc["currency"]
                    key = (traders.purse(island, self.config, f, currency), currency)
                    money = self._import_money(island, *key)
                    qty, cost = self._likely_plan_import(island, f, item, good, bloc, money)
                    if qty > 0:
                        load = weight(self.defs, good, qty)
                        row = (f.id + i * 10**6, (bloc["id"], good), load, cost)
                        asked.setdefault(key, []).append(row)
            for key, rows in asked.items():
                money, cost = self._import_money(island, *key), sum(row[3] for row in rows)
                for slot, board, load, _ in rows:
                    fits = load if cost <= money else load * money // cost
                    out.setdefault(slot, {})[board] = fits
        return out

    def _likely_plan_import(
        self,
        island: IslandState,
        f: Facility,
        item: dict[str, Any],
        good: str,
        bloc: dict[str, Any],
        money: int,
    ) -> tuple[int, int]:
        """FX-131: 国営の商社が、このターンに圏で頼む見込みの輸入の (量, 代金)。頼む量（FX-66・
        FX-123）を、前のターンに圏で売りに出た量・輸入の割り当て・空いた船・商社の扱える重さと、
        今使える決済通貨 money で買える量で縮める。値段がつかない・引き合わない財は 0（入らない財の
        ために重さを空けない）。前のターンの約定は見ない（自分が重さで買えなかった財が、買い手の
        いない財に見えて、ずっと数えられなくなるため）。"""
        terms, _ = self._import_terms(island, good, bloc)
        if terms is None:
            return 0, 0
        want = traders.import_want(self.config, item, True)
        want = min(want, bloc.get("supply", {}).get(good, 0))
        quota = policy.quota(island, good)
        room = traders.capacity(self.config, f)
        want, _, _ = self._import_room(island, good, bloc, want, room, quota, effects=False)
        # 運賃と使用料も同じお金から払う（_import_order と同じ）
        own = island.id == bloc["currency"]
        extra = terms.freight_unit + terms.fee_unit if own else terms.charter
        price = max(1, terms.limit + extra)
        want = min(want, money * QUANTITY_SCALE // price)
        want = lots.parcel(self.config, self.defs.goods, good).fit(max(0, want))
        return want, money_of(price, want)

    def _take_weights(self, key: tuple[int, str]) -> None:
        """FX-131: key（圏, 財）の板寄せが来たので、空けておいた分を外し、その財の自分の見込みとして
        取っておく（_weight_share）。"""
        self.weight_now = {slot: row.pop(key, 0) for slot, row in self.weight_queue.items()}

    def _weight_share(
        self, island: IslandState, f: Facility, good: str, want: int, left: int
    ) -> int:
        """FX-131: 国営の商社が、財 good の量 want を頼むときに使ってよい重さ（残りの重さは left）。
        まだ板寄せの来ていない燃料と主食の輸入の見込み（_plan_weights）の分を先に空ける。good も
        燃料と主食で、全部に足りないときは、重さの割合で分ける。自分の重さも、後の財と同じ見込みで
        量る（頼む量で量ると、圏で売りに出ていない分まで取り、分け方が回る順で変わる）。買えずに
        戻った重さ（FX-53・FX-126）は、後の財が使う。"""
        slot = f.id + island.id * 10**6
        queue = self.weight_queue.get(slot)
        if not queue:  # 切・計画経済でない島・後に来る燃料と主食がない
            return left
        ahead = sum(queue.values())
        if fx_priority(self.defs, good) != 1:
            return max(0, left - ahead)
        mine = weight(self.defs, good, want)
        if self.weight_now.get(slot, 0) > 0:  # 見込みのない財（初めて売りに出た財など）は頼む量で
            mine = min(mine, self.weight_now[slot])
        if mine + ahead <= left:
            return left - ahead
        return left * mine // (mine + ahead)

    def _fx_ahead(self, key: tuple[int, str, int], good: str) -> int:
        """FX-76: 財 good を買う前に取り置く決済通貨（外貨を使う順で good より先で、まだ板寄せの来て
        いない財の見込みの和）。取り置くのは順が `trade.plan_fx_reserved` までの財だけ（設備の機械の
        ように、要る額が稼ぎの何十倍もある財まで取り置くと、原料が買えなくなった）。順が
        `planning.export.reserve_rank`（既定 3: 原料と部品・消費財）から下の財は、輸出の計画の外貨の
        蓄えの目標（PL-62、本人の B）の分も残す（蓄えは燃料と主食・設備の資材のためのもの。
        国営施設の設備に使う財は残さない）。"""
        queue = self.fx_queue.get(key) or {}
        rank = fx_priority(self.defs, good)
        kept = self.config.get("trade.plan_fx_reserved")
        ahead = sum(
            v
            for g, v in queue.items()
            if fx_priority(self.defs, g) < rank and fx_priority(self.defs, g) <= kept
        )
        island = self.world.islands[key[0]]
        guarded = self.config.get("planning.export.reserve_rank")
        # 設備の資材（木材など）は使える
        if rank >= guarded and not export_plan.essential(island, good):
            aside = self.held_fx.get((key[0], key[2]), 0)  # 契約の荷に取り分けた分（SH-04）
            reserve = export_plan.reserve_of(island, self.config, key[1], key[2], self.turn, aside)
            ahead = max(ahead, reserve)
        # 優先する輸入のために借りた外貨（FX-86）は、それより下の段の財に使わない。債務の支払い
        # （案 2）を入れたときは、このターンに借りた商社と、支払いで燃料と主食の分だけ残した商社は、
        # まだ板寄せの来ていない優先する輸入（燃料と主食）の見込みも取り置く（財の名前の順で先に
        # 来る設備などが、自分の持ち高の分を使ってしまい、借りた分だけでは燃料と主食が買えなく
        # ならないように。借りる額は持ち高を足して見込みに届く分なので。残した商社は借りた分と
        # 合わせて残した分まで）。案 2 を切れば前の形（借りた分だけ）に戻る
        top = int(self.config.get("planning.export.borrow_rank") or 0)
        if rank > top:
            extra = self.plan_loan.get(key, 0)
            serviced = bool(self.config.get("planning.export.debt_service"))
            if kept < top and (key in self.plan_kept or (serviced and extra > 0)):
                first = sum(v for g, v in queue.items() if kept < fx_priority(self.defs, g) <= top)
                if key in self.plan_kept:
                    first = min(first, self.plan_kept[key] + extra)
                extra = max(extra, first)
            ahead += extra
        return ahead

    def _refund(
        self,
        bloc: dict[str, Any],
        good: str,
        placed: list[tuple[Order, _Bid]],
        got: dict[int, int],
        price: int,
        budgets: dict[int, int],
        money_left: dict[tuple[int, str, int], int],
    ) -> None:
        """圏×財の板寄せと払いの後、買い注文ごとに、取り置いた額（指値 × 量。_import_order）
        から約定の値段 × 板寄せで割り当てた量を引いた分を money_left に、運ばなかった重さを budgets
        に戻す（約定しなかった買いは、買い手のお金を使わない）。払いは約定の値段 × 割り当てた量
        以下なので、取り置いた額より多くは戻らない。戻した後の残りは、今の手元（決済通貨が自国の
        通貨なら預金。運賃と使用料も同じお金から払った後。外貨なら持ち高）までにする。"""
        currency = bloc["currency"]
        touched = set()
        for order, bid in placed:
            bought = min(order.quantity, got.get(id(order), 0))
            key = (bid.island, bid.entity, currency)
            if key in money_left:
                back = money_of(order.limit or 0, order.quantity) - money_of(price, bought)
                money_left[key] += max(0, back)
                touched.add(key)
            slot = bid.facility.id + bid.island * 10**6
            if slot in budgets:
                unused = weight(self.defs, good, order.quantity) - weight(self.defs, good, bought)
                budgets[slot] += max(0, unused)
        for key in sorted(touched):
            island = self.world.islands[key[0]]
            if key[0] == currency:
                have = funds.available(island, Payer(key[1]))
            else:
                have = self._fx_left(island, key[1], currency)
            money_left[key] = min(money_left[key], have)

    def _offered(
        self, good: str, sells: list[Order], asks: list[_Bid]
    ) -> list[tuple[Order, _Bid, int]]:
        """FX-126: 計画経済の島の国営の商社の売り注文と、板寄せの前の荷の量。"""
        return [
            (order, ask, stock.total(ask.facility.stock, good))
            for order, ask in zip(sells, asks, strict=True)
            if traders.is_planned(self.world.islands[ask.island])
        ]

    def _free_unsold(
        self, good: str, offered: list[tuple[Order, _Bid, int]], budgets: dict[int, int]
    ) -> None:
        """FX-126: 圏×財の板寄せと払いの後、国営の商社が売りに出して売れなかった荷の、扱える重さを
        budgets に戻す（船に積まなかった荷は扱っていない。買いの分は FX-53 が戻す）。前は戻らず、
        売れ残りの輸出の荷をたくさん持つ商社では、財の名前の順で後に来る輸入（肉・鋼鉄など）の
        注文が、扱える重さが足りないとして出せなかった。"""
        for order, ask, before in offered:
            moved = max(0, before - stock.total(ask.facility.stock, good))
            unsold = weight(self.defs, good, order.quantity) - weight(self.defs, good, moved)
            slot = ask.facility.id + ask.island * 10**6
            if slot in budgets:
                budgets[slot] += max(0, unsold)

    def _keep_fills(
        self,
        bloc: dict[str, Any],
        good: str,
        placed: list[tuple[Order, _Bid]],
        got: dict[int, int],
    ) -> None:
        """FX-108: 圏×財の板寄せと払いの後、買い注文ごとに買えた量を self.fills に書く（次のターンに
        圏へ分ける目安）。いくつもの圏に分けた注文が使った輸入の割り当ては、買えなかった分を、同じ財を
        この後に開く圏で買えるように戻す。"""
        if not self.second:
            return
        for order, bid in placed:
            key = (bid.island, bid.facility.id, good)
            bought = got.get(id(order), 0)
            self.fills[key][bloc["id"]].got = bought
            if key in self.splits and (bid.island, good) in self.quota_left:
                self.quota_left[(bid.island, good)] += order.quantity - bought

    def _record_bloc(
        self, bloc: dict[str, Any], good: str, price: int, result: auction.Result, volume: int
    ) -> None:
        """圏の値段と、約定した量（禁輸で相手がいなかった分を除く）・買い・売りを残す。"""
        bloc["prices"][good] = price
        keep = self.config.get("trade.history_turns")
        history = bloc.setdefault("history", {}).setdefault(good, [])
        history.append(price)
        del history[:-keep]
        for name, value in (
            ("volume", volume),
            ("demand", result.demand),
            ("supply", result.supply),
        ):
            if value:
                bloc[name][good] = value
            else:
                bloc[name].pop(good, None)
        if waiting := self.waiting.get((bloc["id"], good)):
            bloc.setdefault(blocs.WAITING, {})[good] = waiting
        elif blocs.WAITING in bloc:
            bloc[blocs.WAITING].pop(good, None)

    def _settle_bloc(
        self,
        bloc: dict[str, Any],
        good: str,
        price: int,
        result: auction.Result,
        bids: list[_Bid],
        asks: list[_Bid],
    ) -> tuple[int, dict[int, int]]:
        """約定を、近い島の組から割り当てて払う（禁輸の組は割り当てない）。割り当てた量と、買い注文の
        番号ごとの払って船に積んだ量を返す。S1: 荷は _carriage で買い手・売り手・圏のほかの加盟国の
        空いている船に割り当て、どの船にも載らない分は買わない（S2: 買い手の島の「船が足りない」に
        数える）。ほかの国の船の運賃も決済通貨で払うので、払える分までにする。"""
        currency = bloc["currency"]
        matched = 0
        settled: dict[int, int] = {}

        def distance(b: int, s: int) -> int:
            here = self.world.islands[bids[b].island]
            there = self.world.islands[asks[s].island]
            return route_cells(here, there) if here.id != there.id else 0

        # 輸出し直す荷（FX-64。売り手の荷が輸入の向き）は、同じ島の輸入に戻さない
        resold = {
            k
            for k, a in enumerate(asks)
            if traders.goods_of(a.facility).get(good, {}).get("dir") == traders.IMPORT
        }

        def allowed(b: int, s: int) -> bool:
            if s in resold and bids[b].island == asks[s].island:
                return False
            return not policy.blocked(self.world, bids[b].island, asks[s].island, good)

        parcel = lots.shipment(self.config, self.defs.goods, good)
        for b, s, qty in auction.match_nearest(result.bought, result.sold, distance, allowed):
            if qty < parcel.least:  # 組に分けた端は積まず、次の荷に足す（MK-53）
                continue
            bid, ask = bids[b], asks[s]
            buyer = self.world.islands[bid.island]
            seller = self.world.islands[ask.island]
            payer = Payer(bid.entity) if buyer.id == currency else None
            if unit_weight(self.defs, good) > 0 and naval.blocked(
                self.world, self.defs, self.config, self.turn, buyer.id, seller.id, good
            ):  # 封鎖に止められた船出（MI-34）。船が足りないのとは分けて数える（W-187）
                traders.entry(bid.facility, good)["why"] = WHY_BLOCKADE
                continue
            parts = self._carriage(bloc, buyer, seller, good, qty)
            carried = sum(q for _, q in parts)
            domestic = sum(q for c, q in parts if c is not FOREIGN)
            # 決済通貨の島の商社は、運賃と使用料も同じお金から払う。注文のときの運賃は見込み
            # なので、前の約定の運賃（遠い売り手など）を払った後の残りまでにする。S1: ほかの国の
            # 船の運賃も決済通貨で払うので、品物の代金と合わせて払える分までにする（決済通貨の
            # 島は、自分の船の運賃も同じお金から払うので足す）
            if payer is not None:
                have = funds.available(buyer, payer)
            else:
                have = self._fx_left(buyer, bid.entity, currency)
            need = sum(
                self._settle_cost(buyer, seller, good, q, carrier, price, currency, payer)
                for carrier, q in parts
            )
            if need > have:
                parts = [(carrier, q * max(0, have) // need) for carrier, q in parts]
                why = WHY_FUNDS if payer is not None else WHY_MONEY
                traders.entry(bid.facility, good)["why"] = why
            elif domestic < qty:  # S2: 払えるのに、どの国の船にも載らない分があった
                if port_of(buyer, self.config) is not None:  # 港のない島は船では直らない
                    self.islands[buyer.id].ship_short = True
                    self._short_load(buyer, seller, good, qty - domestic)
                if carried < qty:  # 外国の船（FX-88）でも運べなかった分があった
                    traders.entry(bid.facility, good)["why"] = WHY_SHIPS
            # どの船にも 1 口に満たない端は積まない（1 つずつ数える財は 1 単位の倍。MK-52・MK-53）
            parts = [(carrier, parcel.fit(q)) for carrier, q in parts]
            parts = [(carrier, q) for carrier, q in parts if q > 0]
            qty = sum(q for _, q in parts)
            if qty <= 0:
                continue
            # 借りた船の運賃を、次のターンの外貨の見込みに入れる（1 単位あたりにして圏の様子へ）
            seen = self.islands[buyer.id].charter.setdefault((bloc["id"], good), [0, 0, 0])
            seen[0] += sum(
                self._foreign_freight(carrier, buyer, seller, good, q, currency)
                for carrier, q in parts
            )
            seen[1] += qty
            seen[2] += sum(q for carrier, q in parts if carrier.id != buyer.id)
            amount = money_of(price, qty)
            value = amount if seller.id == currency else fxrates.to_own(seller, currency, amount)
            cost = fxmoney.transfer(
                self.world,
                currency,
                (buyer.id, bid.entity),
                (seller.id, ask.entity),
                amount,
                "trade",
                value,
                payer=payer,
            )
            # 売り手: 港の倉庫から出し、売上と輸出に数える（S1: 運ぶ船の国ごとに分けて出す）
            sf, bf = ask.facility, bid.facility
            loads = [(carrier, stock.take_batches(sf.stock, good, q)) for carrier, q in parts]
            moved = sum(q for _, batches in loads for _, q in batches)
            settled[b] = settled.get(b, 0) + moved
            books.stock_moved(seller, sf.id, good, -moved)
            books.add(seller, sf.id, books.SALES, value)
            books.add_trade(seller, "exports", good, value)
            # 相手ごとの内訳は、清算で決まった実際の相手の島で記録する（#5605。計算は変えない）
            books.add_partner_trade(
                seller, str(buyer.id), "exports", good, value, route=books.ROUTE_BLOC
            )
            sold_item = traders.entry(sf, good)
            taken = traders.take_cost(sold_item, moved)
            exporter = entity_of(self.config, sf)  # 自国通貨の受け払いをする主体
            traders.cover_price_gap(seller, sf, exporter, taken, value)
            traders.note_disposal(seller, self.config, sf, good, taken, value)
            traders.exported(sf, good, moved, currency, money_of(price, moved))
            traders.add_volume(sf, weight(self.defs, good, moved))
            self.islands[seller.id].exports += value
            self.islands[seller.id].settled(currency, amount)
            if sold_item.get("dir") == traders.IMPORT:  # 輸出し直した持ちすぎの分（FX-64）
                left_over = sold_item.get(traders.REEXPORT, 0) - moved
                if left_over > 0:
                    sold_item[traders.REEXPORT] = left_over
                else:
                    sold_item.pop(traders.REEXPORT, None)
            else:  # 輸出補助は島の売り手から買って輸出した荷だけ（輸入した物の輸出し直しは除く）
                self._export_subsidy(seller, sf, exporter, good, moved)
            matched += moved
            # 買い手: 仕入れと輸入に数え、運ぶ途中の荷も在庫に数える
            books.add(buyer, bf.id, books.PURCHASES, cost)
            books.add_trade(buyer, "imports", good, cost)
            books.add_partner_trade(
                buyer, str(seller.id), "imports", good, cost, route=books.ROUTE_BLOC
            )
            books.stock_moved(buyer, bf.id, good, moved)
            item = traders.entry(bf, good)
            item["held"][0] += moved
            item["held"][1] += cost
            item["transit"] += moved
            item.pop(traders.CARRY, None)  # ためた 1 口（MK-53）を買えた
            traders.add_volume(bf, weight(self.defs, good, moved))
            traders.spent_abroad(bf, currency, amount)
            self.islands[buyer.id].imports += cost
            self.islands[buyer.id].settled(currency, amount)
            for carrier, batches in loads:
                if not batches:
                    continue
                self._ship(
                    seller,
                    buyer,
                    good,
                    batches,
                    bf,
                    bid.entity,
                    "bloc",
                    bloc["id"],
                    seller_payer=Payer(exporter),
                    seller_facility=sf,
                    price=price,
                    currency=currency,
                    carrier=carrier,
                )
        return matched, settled

    def _export_subsidy(
        self, island: IslandState, f: Facility, entity: str, good: str, qty: int
    ) -> None:
        """輸出補助（フェーズ3-3）: 圏の市場で売れた量 × 1 単位あたりの額を、国庫の補助金の予算から
        商社に払う（予算が足りなければ払える分だけ）。国庫直轄の商社は帳簿にだけ残す（補助金の予算を
        使わないので、補助金の予算の統計 subsidy.* にも数えない。UI-115）。"""
        rate = policy.export_subsidy(island, good)
        if rate <= 0 or qty <= 0:
            return
        amount = money_of(rate, qty)
        if entity != ledger.GOV:
            payer = Payer(ledger.GOV, SUBSIDIES)
            paid = min(amount, funds.available(island, payer))
            # 足りないとき、予算の上限と国庫のどちらで止まったかは払う前に見る（払うと市中銀行の
            # 準備が動き、国庫の引き出せる額が変わることがある。UI-115）
            capped = paid < amount and funds.limit_of(island, payer) == funds.BUDGET_LIMIT
            funds.pay(island, payer, entity, paid, "export_subsidy")
            if paid < amount:
                stats = island.stats
                stats["trade.subsidy_unpaid"] = stats.get("trade.subsidy_unpaid", 0) + amount - paid
            count_subsidy(island, amount, paid, capped)  # 生産補助などと同じ統計にも（UI-115）
            amount = paid
        books.add(island, f.id, books.SUBSIDY, amount)
        island.stats["trade.export_subsidies"] = (
            island.stats.get("trade.export_subsidies", 0) + amount
        )

    # --- 6. 記録 ------------------------------------------------------------------------------

    def _close(
        self, bloc_unmet: dict[tuple[int, str], int], bloc_sellers: dict[tuple[int, str], int]
    ) -> None:
        # 前のターンの輸出の計画（PL-62）
        planned_by_bloc = export_plan.shares(self.world, self.out)
        for i in self.ids:
            island = self.world.islands[i]
            here = self.islands[i]
            ships.close_turn(island, self.defs, self.config, here.carried, here.fuel_value)
            ships.close_port(island, self.config, here.handled)
            self._keep_missed(island)
            seen = export_plan.observe(island, self.config)
            traders.update_targets(
                island, self.defs, self.config, bloc_unmet, bloc_sellers, self.turn
            )
            fxrates.keep_turnover(island, self.config, here.turnover)
            state = island_state(island)
            before = set(traders.views(island))
            state["blocs"] = {
                str(b["id"]): self._view(b, i, here) for b in blocs.member_of(self.world, i)
            }
            traders.keep_price_average(island, self.config)  # 輸出の値段のならし（W-331）
            self._far_views(island, here)
            found = None
            if self.config.get("trade.fresh_bloc_choice"):  # FX-107: 次のターンに売る圏・買う圏
                found = traders.prospects(island, self.defs, self.config)
                gone = {int(k) for k in before - set(state["blocs"])}  # 抜けた圏・なくなった圏
                found = traders.choose_blocs(island, self.defs, self.config, found, self.turn, gone)
            # 計画経済の輸出の計画（PL-62）: 圏の様子を書いた後に、次のターンの量を決めて商社に
            # 分ける
            export_plan.update(
                self.world,
                island,
                self.defs,
                self.config,
                self.turn,
                seen,
                bloc_unmet,
                bloc_sellers,
                planned_by_bloc,
            )
            export_plan.deposit_surplus(self.world, island, self.config, self.turn)
            self._site(island)
            if traders.keeps_export_cash(island, self.config):  # FX-127
                traders.note_buying(island, self.defs, self.config, self.turn + 1)
            # 計画経済の見込みは、輸出の計画で稼ぐ決済通貨が替わるので、計画の後に出し直す
            self._keep_import_needs(island, None if traders.is_planned(island) else found)
            state["contracts"] = [
                {
                    **contract_view(c, i, self.turn),
                    # 申し込み中の条件の変更（FX-70。誰から・何を変えるか。画面・JSON・MCP で同じ）
                    "changes": [
                        {
                            "id": ch["id"],
                            "proposer": ch["proposer"],
                            "qty": ch["qty"],
                            "price": ch["price"],
                            "turns": ch["turns"],
                            "indefinite": ch["indefinite"],
                            "created": ch["created"],
                        }
                        for ch in contracts.changes_of(self.world, c["id"])
                        if ch.get("accepted") is None
                    ],
                }
                for c in contracts.of_island(self.world, i)
            ]
            shipping = shipping_of(island, self.config)
            if shipping is not None:
                keep = self.config.get("trade.cost_turns")
                history = [*shipping.economy.get("ships_short", []), int(here.ship_short)]
                shipping.economy["ships_short"] = history[-keep:]
                ship_exit.record_short(self.config, shipping, bool(here.ship_short))
                loads = [*shipping.economy.get(ship_orders.SHORT_LOAD, []), here.ship_short_load]
                shipping.economy[ship_orders.SHORT_LOAD] = loads[-keep:]
            if self.config.get("trade.shipping_reentry"):
                # 海運の再参入（W-308 の 2）の需要: このターンに船がなくて運べなかった荷（要る船の
                # 重さ。商社の需要から、自分の船・借りた船・外国の商人で運べた分を引いた残り）を
                # 残し、参入と撤退の段は前のターンの分で判定する。海運業がない島では施設の記録に
                # 残らないので、貿易の状態に書く
                state["reentry_short_prev"] = state.get("reentry_short_load", 0)
                state["reentry_short_load"] = here.ship_short_load
            self._stats(island, here)

    def _keep_charter(self, island: IslandState, here: _IslandTurn) -> None:
        """借りた船の運賃と買った量（圏・財ごと）を、直近 trade.cost_turns ターン分残す（FX-63。
        運賃と港の使用料を決めるのと同じターン数。買わなかったターンも 0 で数え、そのターン数の間に
        買わなければ消える。1 ターンだけ数えると、運賃で引き合わず買わなかった次のターンに運賃を
        忘れてまた買い、1 ターンおきに振れるため）。"""
        keep = self.config.get("trade.cost_turns")
        state = island_state(island)
        seen = state.get(traders.CHARTER, {})
        now = {f"{b}:{good}": row for (b, good), row in here.charter.items()}
        out = {}
        for key in sorted(set(seen) | set(now)):
            history = [*seen.get(key, []), list(now.get(key, [0, 0, 0]))][-keep:]
            if any(row[0] > 0 for row in history):
                out[key] = history
        if out:
            state[traders.CHARTER] = out
        else:
            state.pop(traders.CHARTER, None)

    def _view(self, bloc: dict[str, Any], island_id: int, here: _IslandTurn) -> dict[str, Any]:
        """圏の様子に、借りた船の運賃（財ごとに、直近 trade.cost_turns ターンに買った 1 単位あたりの
        決済通貨。戦争の割増を含み、自分の船で運んだ分も買った量に入れた平均）と、借りた船で運んだ
        割合を足す（次のターンの
        商社の原価。FX-63）。島がほかのどの加盟国とも禁輸で組めない財（embargoed。仕入れ直せない）
        も足す。"""
        view = blocs.view_of(self.world, bloc, island_id)
        island = self.world.islands[island_id]
        if self.config.get("trade.planned_import_cap") and traders.is_planned(island):
            key = bloc["id"]
            if key not in self._import_references:
                self._import_references[key] = {
                    good: price
                    for good in bloc["prices"]
                    if (
                        price := blocs.planned_import_reference(
                            self.world, bloc, good, self._bidders(bloc, good)
                        )
                    )
                    is not None
                }
            view[blocs.PLANNED_IMPORT_REFERENCES] = self._import_references[key]
        charter, share = {}, {}
        prefix = f"{bloc['id']}:"
        for key, history in sorted(island_state(island).get(traders.CHARTER, {}).items()):
            if not key.startswith(prefix):
                continue
            freight = sum(row[0] for row in history)
            qty = sum(row[1] for row in history)
            chartered = sum(row[2] if len(row) > 2 else 0 for row in history)
            if freight > 0 and qty > 0:
                good = key[len(prefix) :]
                charter[good] = freight * QUANTITY_SCALE // qty
                share[good] = min(BASIS, chartered * BASIS // qty)
        if charter:
            view["charter"] = charter
            # 借りた船で運んだ割合（1万分の1。自国の船の運賃の見込みをその分減らす）
            view["charter_share"] = share
        embargoed = self._embargoed(bloc, island_id)
        if embargoed:
            view["embargoed"] = embargoed
        # 圏の外から買う道の様子（_far_views）には書かない（標準の計画は入っている圏だけを見る）
        if self.shows_spare and island_id in bloc["members"]:
            spare = self._spare(bloc, island_id)
            if spare:
                view["spare"] = spare
        return view

    def _spare(self, bloc: dict[str, Any], island_id: int) -> list[str]:
        """圏に買い手がいなくて値段のない財（FX-101）のうち、ほかの加盟国の島の市場に余っている財
        （FX-114。標準の計画が、買い手が出れば貿易で手に入る物として見る）。禁輸で取引できない相手の
        島の分と、その島が輸出の上限を 0 にしている財（W-348）と、計算し直しで外した島の分（GT-54）
        は数えない。"""
        if self.shows_spare and self.config.get("trade.plan_spare_amount"):
            key = bloc["id"]
            if key not in self._spare_views:
                self._spare_views[key] = self._share_spare(bloc)
            return self._spare_views[key].get(island_id, [])
        return self._visible_spare(bloc, island_id)

    def _visible_spare(self, bloc: dict[str, Any], island_id: int) -> list[str]:
        goods = set()
        for m in bloc["members"]:
            if m == island_id or m not in self.world.islands or m in self.out:
                continue
            if m not in self._leftovers:
                island = self.world.islands[m]
                self._leftovers[m] = {
                    good
                    for good in market_leftovers(island)
                    if not policy.export_banned(island, good)
                }
            goods |= {
                good
                for good in self._leftovers[m]
                if good not in bloc["prices"] and not policy.blocked(self.world, island_id, m, good)
            }
        return sorted(goods.intersection(tradable_goods(self.defs)))

    def _share_spare(self, bloc: dict[str, Any]) -> dict[int, list[str]]:
        """FX-122。既存の使い手には残し、新しく使える軒数だけ毎月順番に見せる。"""
        members = sorted(
            m for m in bloc["members"] if m in self.world.islands and m not in self.out
        )
        visible: dict[str, list[int]] = {}
        for m in members:
            for good in self._visible_spare(bloc, m):
                visible.setdefault(good, []).append(m)
        if not visible:
            return {}

        # その財に関係のある施設だけを調べる。小さい作り方が一つ動けば、最初の買い手を募れる。
        sizes: dict[str, list[int]] = {g: [] for g in visible}
        kinds = set()
        for kind, spec in self.defs.facilities.items():
            for name, recipe in spec["recipes"].items():
                if visible.keys().isdisjoint(recipe["inputs"]) and visible.keys().isdisjoint(
                    recipe["outputs"]
                ):
                    continue
                kinds.add(kind)
                if (
                    spec.get("buildable") is False
                    or spec.get("urban_mine")
                    or is_variant(name, recipe)
                    or is_recycled(recipe)
                ):
                    continue
                for good, qty in recipe["inputs"].items():
                    if good in sizes and qty:
                        sizes[good].append(qty)

        total = dict.fromkeys(visible, 0)
        users: dict[str, set[int]] = {g: set() for g in visible}
        for m in members:
            self._add_spare(self.world.islands[m], kinds, total, users)

        views: dict[int, list[str]] = {}
        for good in sorted(visible):
            ring = []
            for m in visible[good]:
                if m in users[good]:
                    views.setdefault(m, []).append(good)
                else:
                    ring.append(m)
            if not ring or not sizes[good] or total[good] < min(sizes[good]):
                continue
            count = max(1, total[good] // max(sizes[good]))
            for offset in range(min(count, len(ring))):
                views.setdefault(ring[(self.turn + offset) % len(ring)], []).append(good)
        return views

    def _add_spare(
        self,
        island: IslandState,
        kinds: set[str],
        total: dict[str, int],
        users: dict[str, set[int]],
    ) -> None:
        """作れる量から工事中も含む全力の需要と施設以外の約定を引く。足りない分は必ず引く。"""
        from hakoniwa_core.autoplan import _waits_for_input

        power = self.config.get("power.good")
        net = dict.fromkeys(total, 0)
        targets = set()
        for f in island.facilities:
            if f.kind not in kinds or is_shut(f):
                continue
            recipe = fac.recipe_of(self.defs, fac.unmixed(self.defs, f))
            for good, qty in recipe["inputs"].items():
                if good in net and qty:
                    net[good] -= qty
                    users[good].add(island.id)
            if not f.built or _waits_for_input(self.config, f, power):
                continue
            for good, qty in recipe["outputs"].items():
                if good in net:
                    net[good] += qty * fac.equipment_cap(f) // fac.FULL
                    if stops.split(f.status)[0] == stops.TARGET:
                        targets.add(good)
        excluded = (GROUP_PRIVATE, GROUP_STATE, GROUP_TRADER, GROUP_MERCHANT)
        for market in island.markets:
            if market.good in net:
                net[market.good] -= sum(
                    row[1] for group, row in market.buyers.items() if group not in excluded
                )
        # _leftovers は輸出を禁じた財をすでに除いている。
        for good, amount in net.items():
            if (
                amount < 0
                or good in self._leftovers[island.id]
                or (good in targets and not policy.export_banned(island, good))
            ):
                total[good] += amount

    def _far_views(self, island: IslandState, here: _IslandTurn) -> None:
        """W-324（圏の外から買う道）: 島が入っていない圏のうち、島の入っている圏のどこにも売りが
        なかった財の売りがあった圏の様子を、その財に絞って書く（次のターンの商社が読む）。どの
        加盟国とも禁輸で買えない圏の売りは、売りに数えない（FX-107 が入のとき。traders.prospects と
        同じ。W-388）。圏の外の荷に圏内の関税をなくす決まりは効かないので no_tariff は書かない。圏に
        入っていない島・trade.far_import が切のときは書かない（前の分は消す）。"""
        state = island_state(island)
        state.pop(traders.FAR, None)
        mine = blocs.member_of(self.world, island.id)
        if not self.config.get("trade.far_import") or not mine:
            return
        skip_shut = self.config.get("trade.fresh_bloc_choice")
        seen = traders.views(island)
        home = {
            good
            for b in mine
            if len(b["members"]) >= 2
            for good in blocs.on_sale(b)
            if not (skip_shut and traders.shut_out(seen[str(b["id"])], good))
        }
        out: dict[str, dict[str, Any]] = {}
        for b in blocs.blocs(self.world):
            if island.id in b["members"] or not b["members"]:
                continue
            goods = {g for g in blocs.on_sale(b) if g not in home and b["prices"].get(g)}
            if not goods:
                continue
            view = self._view(b, island.id, here)
            view["prices"] = {g: p for g, p in view["prices"].items() if g in goods}
            view["fixed"] = {g: p for g, p in view.get("fixed", {}).items() if g in goods}
            if blocs.PLANNED_IMPORT_REFERENCES in view:
                view[blocs.PLANNED_IMPORT_REFERENCES] = {
                    g: p for g, p in view[blocs.PLANNED_IMPORT_REFERENCES].items() if g in goods
                }
            view["traded"] = [g for g in view.get("traded", []) if g in goods]
            view["supply"] = sorted(goods)
            view["short"] = [g for g in view.get("short", []) if g in goods]
            view["no_tariff"] = False
            if "embargoed" in view:
                view["embargoed"] = [g for g in view["embargoed"] if g in goods]
            if b["currency"] != island.id and b["currency"] in self.world.islands:
                fxrates.ensure(self.world, island, b["currency"])
            out[str(b["id"])] = view
        if out:
            state[traders.FAR] = out

    def _embargoed(self, bloc: dict[str, Any], island_id: int) -> list[str]:
        """島が、圏のほかのどの加盟国とも禁輸で取引できない財（FX-63）。"""
        others = [m for m in bloc["members"] if m != island_id and m in self.world.islands]
        key = str(island_id)
        if not others or not (
            self.world.islands[island_id].policy.embargoes
            or any(key in self.world.islands[m].policy.embargoes for m in others)
        ):
            return []
        return [
            good
            for good in tradable_goods(self.defs)
            if all(policy.blocked(self.world, island_id, m, good) for m in others)
        ]

    def _site(self, island: IslandState) -> None:
        """商社の島の中の運賃を、港のマスから、扱う財で数えるようにする（economy/freight.py）。"""
        ports = ports_of(island, self.config)
        for f in traders_of(island, self.config):
            if ports:
                f.economy["site"] = [ports[0].x, ports[0].y]
            else:
                f.economy.pop("site", None)
            # 港がいくつもあれば、島の中の運賃は取引の相手に一番近い港から数える（W-317）
            if len(ports) > 1:
                f.economy["sites"] = [[p.x, p.y] for p in ports]
            else:
                f.economy.pop("sites", None)
            goods = []
            for good, item in sorted(traders.goods_of(f).items()):
                load = item["x"] + item.get(traders.PLAN_X, 0)  # 輸出の計画の分も（PL-62）
                if item.get("dir") == traders.EXPORT and load > 0:
                    goods.append([good, load, False])
                elif item.get("dir") == traders.IMPORT and item["m"] > 0:
                    goods.append([good, item["m"], True])
            f.economy["freight_goods"] = goods

    def _stats(self, island: IslandState, here: _IslandTurn) -> None:
        stats = island.stats
        shipping = shipping_of(island, self.config)
        if shipping is not None:
            stats["ships"] = ships.fleet(shipping) / QUANTITY_SCALE
            stats["ships.busy"] = (
                ships.busy(shipping)
                / QUANTITY_SCALE
                / max(1, self.config.get("trade.ship_capacity"))
            )
            rate = ships.freight_rate(island, self.defs, self.config, shipping)
            stats["freight.ship_rate"] = rate
        stats["port.handled"] = here.handled / QUANTITY_SCALE
        stats["trade.unpaid"] = here.unpaid
        if fxrates.rates(island):
            # 為替の板の売りと買いの量（fx.offered・fx.wanted。0 は書かない）を記録したターンの印
            stats["fx.book"] = 1
        for key, e in sorted(fxrates.rates(island).items()):
            stats[f"fx.{key}"] = e / BASIS
            # 売り買いのなかったターンも 0 を残す（推移のグラフが途切れないように）
            stats.setdefault(f"fx.volume.{key}", 0)
            stats.setdefault(f"fx.dealt.{key}", 0)
        stats["fx.holdings"] = fxmoney.total_value(island, fxrates.rates(island))
        stats["fx.swap.borrowed"] = swap.debt_value(island)  # 融通で借りている額（自国通貨）
        stats["fx.swap.lent"] = swap.claims_value(island, foreign_only=False)
        stats["fx.swap.waived"] = swap.waived_value(island)  # 免除した利子の累計（貸し手。FX-82）
        # 借りの再編で帳消しにした額の累計（FX-92。貸し手として失った分と、借り手として消えた分）
        stats["fx.swap.relieved_lent"] = swap.relieved_value(island, as_lender=True)
        stats["fx.swap.relieved_owed"] = swap.relieved_value(island, as_lender=False)
        # 留守の国の通貨の融通を、ほかの外貨で受け取った・払った利子と元本の累計（FX-104）
        stats["fx.swap.repaid_other_lent"] = swap.repaid_other_value(island, as_lender=True)
        stats["fx.swap.repaid_other_owed"] = swap.repaid_other_value(island, as_lender=False)
        stats.setdefault("trade.merchant", 0)
        stats.setdefault("trade.merchant_sold", 0)
        stats.setdefault("trade.charter_income", 0)
        stats.setdefault("trade.charter_paid", 0)
        abroad.keep_rates(island)  # 外国の国債の求める利回りに使う値下がりの率（フェーズ3-3）


def bloc_price(
    result: Any,
    buys: list[Order],
    sells: list[Order],
    reference: int,
    fixed: int | None,
    home_average: Any,
    no_seller_hold: bool,
    tails: Iterable[Order] = (),
) -> int:
    """圏の市場の板寄せの後の値段。固定価格はその値段。片側だけの注文なら指値の方へ値幅の端まで
    動かす。買いも売りもない財は加盟国の値段の平均 home_average() へ寄せる。売りが 1 つもなく買い
    だけの財も、no_seller_hold（trade.bloc_no_seller_hold、FX-94）なら同じく寄せて値段を上げない
    （相手がいないので値段がつかない。上げていたときは、誰も売らない輸送船の値段が毎ターン値幅の
    上端まで上がり、300 ターンで 1 隻兆の桁になった。2026-12-03 W-273）。

    tails は、1 口に足りないので出さなかった端（MK-53）の、切なら付けていた指値。売りに出た荷がある
    のに買いが 1 つもないときの値下がりに数える（数えないと、圏の今の値段で売る計画経済の国〔F8〕の
    荷だけが残った圏で、値段が下がらず、買い手が戻らないまま取引が止まる）。"""
    if fixed:
        return fixed
    if result.demand > 0 and result.supply <= 0 and not no_seller_hold:
        return min(result.high, max(reference, max(o.limit or 0 for o in buys)))
    if result.supply <= 0:
        price = home_average() or reference
        return min(result.high, max(result.low, price))
    if result.demand <= 0:
        return max(result.low, min(o.limit or result.low for o in [*sells, *tails]))
    return result.price


def market_buyers(island: IslandState) -> set[str]:
    """島の市場に、このターン商社のほかにその財を買いたい人のいた財（FX-101。W-349）。買いの注文の
    ほか、売りに出ていなくて注文しなかった量（市場の記録の demand に入る）も数える。商社の買いは輸出
    する物の仕入れで、外国の需要を取り次ぐ派生の需要なので数えない（2026-12-20 のネオンの見直し
    #9512。前の版は、圏の値段の平均に入れる加盟国には商社の仕入れだけの国も数えていた）。"""
    users: set[str] = set()
    for r in island.markets:
        if r.demand - r.buyers.get(GROUP_TRADER, (0, 0))[0] > 0:
            users.add(r.good)
    return users


def market_leftovers(island: IslandState) -> set[str]:
    """島の市場で、このターン島の売り手（鉱山・工場・国の倉庫など）に売れ残りのあった財（FX-114。
    W-363）。商社の荷は、ほかの島から来て売れ残った物なので数えない。海外の商人の荷も数えない
    （どの島にも同じ物が来ていて、輸出の元になる産地ではなく、決まったターンで去る）。"""
    outside = (GROUP_TRADER, GROUP_MERCHANT)
    return {
        r.good
        for r in island.markets
        if any(offered > sold for g, (offered, sold) in r.sellers.items() if g not in outside)
    }


def contract_view(c: dict[str, Any], island_id: int, turn: int) -> dict[str, Any]:
    """島に見せる契約（次のターンの市場の段で、売る国の政府が足りない分を買う。画面にも出す）。"""
    selling = c["seller"] == island_id
    view = {
        "id": c["id"],
        "side": "sell" if selling else "buy",
        "partner": c["buyer"] if selling else c["seller"],
        "proposer": c["proposer"],
        "good": c["good"],
        "qty": c["qty"],
        "price": c["price"],
        "currency": c["currency"],
        "state": c["state"],
        "start": c["start"],
        "end": c["end"],  # 無期限で終わりの決まっていない契約は None（FX-68）
        "indefinite": bool(c.get("indefinite")),
        "active": contracts.running(c, turn + 1),
        "delivered": c["delivered"],
        "short": c["short"],
        "short_why": c.get("short_why") if c["short"] > 0 else None,  # 直近の不足のわけ
        "delivery": contracts.delivery_of(c),
        # 外貨が足りずに届かなかったターンに、払う国がその通貨をどこからいくら用意できたか（払う国に
        # だけ見せる。買い手か、売り手が運ぶ契約の運賃を払えなかった売り手。SH-02）
        "fx": c.get("fx") if island_id == (c.get("short_by") or c["buyer"]) else None,
    }
    if c.get("tender") is not None:
        view["tender"] = c["tender"]
    return view


# --- 貿易の確かめ ------------------------------------------------------------------------


class TradeCheck(WorldStage):
    """島をまたぐお金と、運ぶ途中の荷の確かめ（記録の段の後）。"""

    name = "trade_check"
    checks = True

    def collect(self, island: IslandState, ctx: StageContext) -> Any:
        return None

    def resolve(self, requests: dict[int, Any], ctx: StageContext) -> dict[int, Any]:
        assert ctx.before is not None
        problems = check(ctx.before)
        if problems:
            shown = " / ".join(problems[:5])
            more = f"（ほかに {len(problems) - 5} 件）" if len(problems) > 5 else ""
            raise LedgerCheckFailed(f"島をまたぐお金か荷が合いません: {shown}{more}")
        return {}

    def apply(self, island: IslandState, result: Any, ctx: StageContext) -> None:
        return None


def check(world: WorldState) -> list[str]:
    """世界の確かめ: 外貨の持ち高と非居住者の預金、外国の国債、融通の貸し借り、運ぶ途中の荷（積んだ
    量 − 下ろした量）。"""
    problems = fxmoney.reconcile(world) + abroad.reconcile(world) + swap.reconcile(world)
    state = world.ext.get("trade")
    if not state:
        return problems
    cargo = state.get("cargo", {"loaded": {}, "unloaded": {}})
    moving: dict[str, int] = {}
    for s in state.get("shipments", []):
        qty = sum(q for _, q in s["batches"])
        if qty <= 0 or any(q <= 0 for _, q in s["batches"]):
            problems.append(f"運ぶ途中の荷 {s['id']} の量がおかしい")
        moving[s["good"]] = moving.get(s["good"], 0) + qty
    goods = set(moving) | set(cargo["loaded"]) | set(cargo["unloaded"])
    for good in sorted(goods):
        expected = cargo["loaded"].get(good, 0) - cargo["unloaded"].get(good, 0)
        if moving.get(good, 0) != expected:
            problems.append(
                f"{good} の運ぶ途中の荷 {moving.get(good, 0)} が、積んだ量 − 下ろした量 "
                f"{expected} と合いません"
            )
    return problems


# --- 命令 ------------------------------------------------------------------------------


def _check_started(island: IslandState) -> None:
    if not island.has_economy:
        raise OrderFailed("reason_no_economy")


def check_create_bloc(island: IslandState, payload: dict[str, Any], defs: Defs) -> None:
    _check_started(island)
    if not str(payload.get("name", "")).strip():
        raise OrderFailed("reason_invalid_payload")


def check_bloc(island: IslandState, payload: dict[str, Any], defs: Defs) -> None:
    _check_started(island)
    if not isinstance(payload.get("bloc"), int):
        raise OrderFailed("reason_invalid_payload")


def check_contract(island: IslandState, payload: dict[str, Any], defs: Defs) -> None:
    _check_started(island)
    good = payload.get("good")
    if good not in defs.goods or "freight_weight" not in defs.goods[good]:
        raise OrderFailed("reason_not_tradable")
    if payload.get("partner") == island.id:
        raise OrderFailed("reason_contract_partner")
    if payload.get("side") not in ("sell", "buy"):
        raise OrderFailed("reason_invalid_payload")
    if payload.get("quantity", 0) <= 0:
        raise OrderFailed("reason_invalid_payload")
    # 期間か無期限（FX-68）のどちらか一方
    if payload.get("indefinite"):
        if "turns" in payload:
            raise OrderFailed("reason_invalid_payload")
    elif payload.get("turns", 0) <= 0:
        raise OrderFailed("reason_invalid_payload")
    if payload.get("price", -1) < 0:
        raise OrderFailed("reason_invalid_payload")
    delivery = payload.get("delivery")
    if delivery is not None and delivery not in contracts.DELIVERIES:
        raise OrderFailed("reason_invalid_payload")
    if delivery is not None and payload.get("side") == "sell":
        raise OrderFailed("reason_contract_delivery")
    if payload.get("carriage") not in (None, *contracts.CARRIAGES):
        raise OrderFailed("reason_invalid_payload")


def check_contract_ref(island: IslandState, payload: dict[str, Any], defs: Defs) -> None:
    _check_started(island)
    if not isinstance(payload.get("contract"), int):
        raise OrderFailed("reason_invalid_payload")
    delivery = payload.get("delivery")
    if delivery is not None and delivery not in contracts.DELIVERIES:
        raise OrderFailed("reason_invalid_payload")


def check_contract_delivery(island: IslandState, payload: dict[str, Any], defs: Defs) -> None:
    """受け取り方の切り替え（FX-69）: 契約の番号と行き先が要る。"""
    _check_started(island)
    if not isinstance(payload.get("contract"), int):
        raise OrderFailed("reason_invalid_payload")
    if payload.get("delivery") not in contracts.DELIVERIES:
        raise OrderFailed("reason_invalid_payload")


def check_contract_change(island: IslandState, payload: dict[str, Any], defs: Defs) -> None:
    """条件の変更の申し込み（FX-70）: 変える項目だけ書く。何も書かなければ取り下げ。
    期間は turns か indefinite のどちらか一方（propose_contract と同じ）。"""
    _check_started(island)
    if not isinstance(payload.get("contract"), int):
        raise OrderFailed("reason_invalid_payload")
    if payload.get("quantity") is not None and payload["quantity"] <= 0:
        raise OrderFailed("reason_invalid_payload")  # 量を 0 にする変更はできない
    if payload.get("price") is not None and payload["price"] < 0:
        raise OrderFailed("reason_invalid_payload")
    if payload.get("indefinite"):
        if "turns" in payload:
            raise OrderFailed("reason_invalid_payload")
    elif payload.get("turns") is not None and payload["turns"] <= 0:
        raise OrderFailed("reason_invalid_payload")
    if payload.get("carriage") not in (None, *contracts.CARRIAGES):
        raise OrderFailed("reason_invalid_payload")


def check_contract_change_ref(island: IslandState, payload: dict[str, Any], defs: Defs) -> None:
    _check_started(island)
    if not isinstance(payload.get("change"), int):
        raise OrderFailed("reason_invalid_payload")


def check_aid(island: IslandState, payload: dict[str, Any], defs: Defs) -> None:
    """援助（フェーズ3-3）: お金（amount と通貨）か物（good・quantity・turns）のどちらか。"""
    _check_started(island)
    if payload.get("partner") == island.id:
        raise OrderFailed("reason_contract_partner")
    goods = payload.get("good") is not None
    if goods == (payload.get("amount") is not None):
        raise OrderFailed("reason_invalid_payload")
    if goods:
        good = payload["good"]
        if good not in defs.goods or "freight_weight" not in defs.goods[good]:
            raise OrderFailed("reason_not_tradable")
        if payload.get("quantity", 0) <= 0 or payload.get("turns", 0) <= 0:
            raise OrderFailed("reason_invalid_payload")
    elif payload["amount"] <= 0:
        raise OrderFailed("reason_invalid_payload")


def check_carriage(
    island: IslandState, payload: dict[str, Any], defs: Defs, config: GameConfig
) -> None:
    """売り手が運ぶ契約と入札（SH-02）は、trade.contract_carriage が入の世界だけ。"""
    if payload.get("carriage") == contracts.BY_SELLER and not ships.contract_carriage_on(config):
        raise OrderFailed("reason_carriage_off")


def _forward(kind: str):
    def execute(island: IslandState, payload: dict[str, Any], ctx: StageContext) -> None:
        request(island, kind, dict(payload))
        if kind != "bid_tender":  # 札を入れたことも公開のログには残さない（FX-71）
            island.log.append(LogEntry("trade_request_sent", {"order": kind}))

    return execute


ORDERS = {
    "create_bloc": check_create_bloc,
    "join_bloc": check_bloc,
    "leave_bloc": check_bloc,
    "bloc_settings": check_bloc,
    "transfer_bloc": check_bloc,
    "take_over_bloc": check_bloc,
    "propose_contract": check_contract,
    "accept_contract": check_contract_ref,
    "cancel_contract": check_contract_ref,
    "set_contract_delivery": check_contract_delivery,
    "propose_contract_change": check_contract_change,
    "accept_contract_change": check_contract_change_ref,
    REFUSE_CHANGE: check_contract_change_ref,
    "send_aid": check_aid,
    **tender_stage.ORDERS,
}


# 船を手配する側（carriage）を選べる命令
CARRIAGE_ORDERS = ("propose_contract", "propose_contract_change", "open_tender")


def register(registry: Registry) -> None:
    registry.add_stage(Trade())
    registry.add_stage(TradeCheck())
    for kind, checker in ORDERS.items():
        settings = check_carriage if kind in CARRIAGE_ORDERS else None
        registry.add_order(
            OrderHandler(kind, execute=_forward(kind), check=checker, check_settings=settings)
        )
    for kind, (execute, checker) in policy.ORDERS.items():
        registry.add_order(OrderHandler(kind, execute=execute, check=checker))
