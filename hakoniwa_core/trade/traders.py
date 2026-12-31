"""商社（フェーズ3-1）。

商社はオフィス街のマスに建つ施設で、島にいくつも置けます。財ごとに、輸出（島の市場で買い、貿易圏の
市場で売る）か輸入（圏で買い、届いた物を島の市場で売る）のどちらかをします。帳簿・税・配当はほかの
独立採算の施設と同じで、外貨は外貨の持ち高（money.py）に持ちます。荷は港の倉庫に置き、島の市場で
買う・売るときの島の中の運賃は港のマスから数えます（``economy["site"]`` と
``economy["freight_goods"]``。hakoniwa_core/economy/freight.py）。

島の市場（市場の段。前のターンの圏の値段とレートを見る）:
- 輸出: 圏の前の値段を為替で自国通貨に直し、取り分（trade.trader_cut）と港の使用料を引いて、輸出補助
  （フェーズ3-3）を足した値段まで買う（運賃は買い手の指値の中で払う）。
  量は「狙う量 − 手元の輸出の荷」。
- 輸入した物: 帳簿の値（手元の荷の平均の仕入れ値）と仕入れ直しの値（買う圏で前のターンに約定した
  値段 × 今のレート ＋ 関税・運賃・港の使用料）の安い方を下限に売る（低価法。FX-63）。手元の荷が
  「狙う量 × market.inventory_turns × market.clearance_ratio」を超えたまま trade.clearance_turns
  続いたら、超えた分だけをアウトレット（市場の段の2回目の板寄せ。MK-41）に出し、売れ残るターンごとに値幅ずつ
  下げる。止まりは下限の market.clearance_floor 倍と輸出し直して引き合う値の高い方で、そこでも
  trade.clearance_turns の 2 倍のターン売れ残れば、その分を輸出の荷に替えて圏で売る（FX-64）。
  trade.steady_import が入なら、持ちすぎの線までの荷は、この下限に取り分を乗せた値を下限に売る
  （FX-111。線を超えた荷は今までどおり取り分なしの下限）。取り分なしの下限でも売れない荷は、線の
  中でも値下げに回し、狙う量が 0 のまま長く残った荷は、アウトレットだけで値下げする。
- 輸出の荷が、指値を外しても圏で trade.clearance_turns の 2 倍のターン売れ残ったら、島の市場に戻して
  指値なしで売る。

貿易圏の市場（貿易の段。hakoniwa_core/modules/trade）:
- 輸出の荷を、仕入れ値に取り分と積む港の使用料を足した値段（決済通貨に直す）を指値に売る。
  trade.clearance_turns ターン売れ残ったら、指値を外す。
- 輸入: 島の市場の前の値段から、取り分・船の運賃（借りた船の運賃の直近の実績を含む。FX-63）・
  下ろす港の使用料を引き、関税（フェーズ3-3。圏内の関税をなくした圏ではかからない）の分を割り引いて
  決済通貨に直した値段を指値に買う。
  量は「狙う量 ＋（持つ量 − 手元と運ぶ途中の輸入の荷）× market.inventory_adjust」（FX-66）で、空いて
  いる船、持っている決済通貨、商社の扱える重さ（trade.trader_capacity）で頭打ちになる。決済通貨と
  扱える重さが足りなければ、財の名前の順でなく、1 単位のお金あたりの儲けの大きい財から配る
  （FX-67）。運賃の見込みは、圏の加盟国のうち近い半分までの平均の距離で見る。
- いくつもの圏に入っている島では、輸出は一番高く売れる圏（売れ残った荷があれば、その荷を出した圏）、
  輸入は前のターンに売りのあった圏のうち、払える・引き合いの大きい圏を選ぶ（prospects）。
  trade.fresh_bloc_choice が入なら、貿易の段の終わりに、書いたばかりの圏の様子で選び直す
  （choose_blocs。FX-107）。そのとき、どの加盟国とも禁輸で約定しない圏は後回しにする。
  trade.second_bloc_import も入なら、1 つ目の圏で買いきれないと見込んだ輸入の注文を、次の圏へ分ける
  （split_import。FX-108）。

島の市場で前のターンに買い手のいなかった物は輸入せず、島の売り手が売りに出していなかった物は輸出
しません。狙う量は島の市場の買いたい量（輸入）と、島の売り手の売りたい量（輸出）までです。島の売り手
は施設と国の倉庫で、海外の商人と商社の売り（輸入した物と、圏で売れ残って島に戻した輸出の荷）は数え
ません（home_supply。島で作っておらず在庫もない物を、海外の商人の売れ残りを見て輸出しようとして
いた。試し遊び1回目）。

狙う量（財ごと。1ターンに流れる量）は毎ターン、売れた量と足りない量の分け前に trade.target_speed の
割合だけ近づけます（荷が島と圏の間で行ったり来たりしないように）。輸出の足りない量は圏の市場の買え
なかった量を、輸入の足りない量は島の市場で約定の値段以上を付けたのに買えなかった量（本当の品不足。
FX-65）を、同じ財を扱う商社の数で分けたものです。輸入の荷が持ちすぎの線（FX-64）を超えている間は、
輸入の狙う量を据え置きます。値段の差があって、手元の荷を売り切ったときは、全力の 1 割ずつ多めに
狙います（始めのうちは売れた量も足りない量もないため。売れずに手元の荷がないだけのときは増やさ
ない）。島の値段が輸入の原価より高くても、島の市場の買いたい量より多めには狙いません（売りが余れば
売り値の下限 FX-63 まで商社の指値が下がるので。FX-66）。

輸入が引き合うかは、島の値段から取り分・運賃・使用料を引いて見ます。荷が足りている島では、商社の売りで
島の値段が下限（取り分なし）まで下がるので、売れているのに「引き合わない」となって仕入れが止まり、荷が
切れてから小さい量で立ち上げ直していました。trade.steady_import が入なら、取り分を乗せた値で売れて
いる財は、売れてから trade.clearance_turns ターンのうちは仕入れを続けます（FX-111。引き合うかと圏の
指値は取り分を引かずに見る。取り分が残るかは、仕入れを始めるときに見る）。狙う量は、直近
trade.clearance_turns ターンに売れた量の平均を下回らせません。当て方は 3 つの値で絞れます:
trade.steady_goods に書いた財だけにする、trade.steady_keep_cut で圏の指値からは取り分を引いたままに
する、trade.steady_home_cover で島の作り手の力が足りる財を外す（not_kept）。

輸入の荷は、手元と運ぶ途中を合わせて「狙う量（島の買いたい量まで）×（注文してから島で売れるまでの
ターン数 ＋ 在庫の目安）」まで持ちます（持つ量。FX-66）。かかるターン数は自社の荷の（着いたターン
− 積んだターン ＋ 1）の直近 trade.entry_turns 回の平均で、実績がないうちは 2 × 一番近い加盟国までの
片道 ＋ 1 です。

計画経済の島（フェーズ3-4。公定価格のある島）の商社は、値段の差ではなく、島の市場で買えなかった
量（行列）のある財を、圏の値段で一番安い圏から輸入し、島の売り手の売れ残った財を輸出します（貿易の
独占）。輸出する量は、市場経済の島の商社と同じく、圏で売れた量と圏の買えなかった量の分け前（売り
切ったら多めに）を狙い、島の売れ残りを輸出する商社で分けた分までです（売れ残りをぜんぶ狙うと、
圏に買い手のない物の島での買いに扱える重さと預金を使い切り、圏に買い手のいる物を輸出できなかった）。
島では
公定価格で売り買いし（輸入した物は仕入れ値によらず売り、輸出する物は公定価格で買う）、圏では輸出の
荷を指値なしで売り、輸入は圏の値幅の上端まで買います。trade.planned_import_cap が入なら価格をさらに
制限します。輸入に使えるのは商社が輸出で得て持っている外貨だけで（為替で外貨を買わない）、余った外貨は
売りません（modules/trade の為替）。

島で買い手がいるのに売りに出ていない物は、島で作る施設の変動費と同じように、輸入が引き合う値段
（Prospect.import_floor。前のターンに圏の市場に売りがあった財だけ）まで島の値段を1ターンに値幅
ずつ上げます（market.import_floor_needs_order が入のときは、前のターンに島の商社が輸入しようとして
どれも注文を出せなかった財では、輸入の値段で上げ止めない。W-200。import_blocked）。反対に、売りに出ているのに買い手の
いない物は、輸出が引き合う値段（Prospect.export_limit）が売りの一番安い指値以上なら、島の値段がそれを
下回るまで1ターンに値幅ずつ下げます（どちらも市場の段の値段の記録。hakoniwa_core/modules/market）。
"""

from __future__ import annotations

import math
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger, lots, stock, stops
from hakoniwa_core.config import GameConfig
from hakoniwa_core.defs import Defs
from hakoniwa_core.economy import (
    SEIZED,
    Payer,
    books,
    entity_of,
    facility_entity,
    funds,
    is_seized,
    is_self_supporting,
    needs,
    owner_entity,
    power_fuel,
)
from hakoniwa_core.economy import freight as freight_rates
from hakoniwa_core.market import auction
from hakoniwa_core.state import OWNER_PRIVATE, Facility, IslandState, LogEntry, MarketRecord
from hakoniwa_core.trade import (
    blocs,
    fx_priority,
    is_trader,
    island_state,
    lighter_rate,
    lighters,
    policy,
    port_of,
    ships,
    tradable_goods,
    traders_of,
    unit_weight,
)
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.trade import money as fxmoney
from hakoniwa_core.trade.merchant import BLOCKADE as BLOCKADE_KEY
from hakoniwa_core.units import (
    BASIS,
    QUANTITY_SCALE,
    from_milli,
    money_of,
    part,
    round_money,
    to_basis,
)

EXPORT = "x"
IMPORT = "m"
# 財の状態: 輸出の計画（PL-62）でこの商社が受け持つ量（計画経済の島。economy/export_plan.py）
PLAN_X = "px"
PROBE = 0.1  # 値段の差があって売り切ったときに、多めに狙う量（全力に対する割合）
# 商社の状態: 次のターンの1ターン分の輸入の見込み（決済通貨の番号の文字列 → 額。FX-61。貿易の段の
# 記録で書き、銀行の段の次の支払いの見込みが読む）
IMPORT_NEED = "import_need"
# island.scratch: 財 → 島の市場で約定の値段以上を付けたのに買えなかった量（本当の品不足。市場の段が
# 書く。FX-65）
TRUE_SHORT = "trade_true_short"
# 財の状態: 持ちすぎの分の値下げ（FX-64）。{"turns": 線を超えたターン数, "line": 線, "steps":
# 値下げの段, "start": 値下げを始めた指値, "stop": 止まりの値, "stuck": 止まりで売れ残ったターン数}
OUTLET = "outlet"
# 財の状態: 輸出の荷に替えて圏で売る量（FX-64。持ちすぎの分が止まりの値でも売れなかった）と、
# 売る圏、圏で売れ残ったターン数
REEXPORT = "reexport"
REEXPORT_BLOC = "reexport_bloc"
REEXPORT_AGE = "reexport_age"
# 財の状態: 向きを替えるために輸出し直す荷にした印（FX-121。trade.clear_leftover_cargo が入の
# ときだけ書く）。輸入だけがまた引き合えば、荷を島の売りに戻す
REEXPORT_TURN = "reexport_turn"
REEXPORT_KEYS = (REEXPORT, REEXPORT_BLOC, REEXPORT_AGE, REEXPORT_TURN)  # やめるときに消す欄
# 島の貿易の状態: (圏, 財) ごとの借りた船の運賃と買った量の直近 trade.cost_turns ターン分（FX-63）
CHARTER = "charter_seen"
# island.scratch: 財 → このターンに引き取り契約（W-307。trade/offtake.py）で商社に渡した量。島の
# 売り手の売りたい量に足す（契約で引き取った分は市場に出ないので、足さないと輸出をやめたと読む）
OFFTAKE_DELIVERED = "offtake_delivered"
# 財の状態: 頭打ちにする前の輸出の狙う量（W-307。島の売り手の売りたい量で抑えない。引き取り契約の
# 量の上限）
UNCAPPED_X = "xo"
# 財の状態: 前のターンに圏で売れた輸出の量（W-307。引き取り契約の量は、これが続いた分まで）
EXPORTED = "xs"
# 財の状態: 最後に輸入の注文を出そうとした貿易の段のターンと、出せた量 [ターン, 量]（W-200。
# modules/trade の _import_order が書き、市場の段の品切れの値段の探りが import_blocked で読む）
IMPORT_TRY = "mt"
# 財の状態: 圏の荷の 1 口（lots.parcel）に満たないので出さず、次のターンの輸入の注文に足す量
# （MK-53。modules/trade の _import_order が書く。trade.min_shipment が入のときだけ）
CARRY = "mc"
WHY_PRICE = "price"  # 島の値段では引き合わないか、計画経済の輸入価格の上限を超えた
WHY_BUYERS = "buyers"  # 圏の買いが足りないか、買いの指値が安い（輸出）
WHY_MONEY = "money"  # 払う決済通貨（外貨）が足りない
WHY_PRIORITY = "fx_priority"  # 計画経済の商社が、外貨を使う順で先の財に外貨を取り置いた（FX-76）
WHY_LOT = "lot"  # 圏の荷の 1 口（lots.parcel。MK-53）に満たないので、たまるのを待っている
# 財の状態: 次のターンの輸入の注文を分けて出す圏（FX-108）。よい順の [圏, 買えそうな量]。貿易の段の
# 終わりに modules/trade の _keep_sources が書く。引き合う圏が 1 つなら書かない（item["bm"] に全部）
SOURCES = "src"
# 差し押さえの記録（f.economy[SEIZED]）: 管財人が畳むと決め、運ぶ途中の荷が着くのを待ち始めたターン
# （FM-83。W-351。modules/firms の _foreclosures が書く。売れて差し押さえが終われば記録ごと消える）
AWAIT_CARGO = "await_cargo"
# 島の市場に買い手のいないまま輸入の荷を持っていたターン数（FX-105。trade.reexport_unsold_imports が
# 入のときだけ書く）
NO_BUYERS = "nb"
# 財の状態: 向きが替わる前に、次のターンの島の市場で値段を問わず売り切る荷の残り（FX-121。
# trade.clear_leftover_cargo が入のときだけ書く）
LEFTOVER = "leftover"
# 財の状態: 仕入れを続ける残りのターン数（FX-111。取り分を乗せた値で輸入の荷が売れたターンに
# trade.clearance_turns にする。trade.steady_import が入のときだけ書く）
STEADY = "steady"
# item: 仕入れ直しの値に届く値段で島に売れた量（直近 trade.clearance_turns ターンぶん。FX-111）
SALES = "sales"
# 商社の経済の欄（f.economy）: 直近 trade.entry_turns ターンの営業利益（W-308。会計の段が、
# trade.trader_expand が入のときだけ書く。融資の審査の記録 ebitda と同じく、差し押さえと持ち主の
# 替わりで消す）
MARGINS = "trade_margins"
# 財の状態: 取り分を乗せた値で 1 つも売れなかったターンの続いた数（FX-111）。
# trade.clearance_turns に届いたら、取り分なしの下限で売る
UNSOLD = "unsold"


def is_planned(island: IslandState) -> bool:
    """計画経済の島か（公定価格がある。フェーズ3-4。hakoniwa_core/economy/plan.py）。"""
    return bool(island.ext.get("plan", {}).get("prices"))


GOV_TRADE = "trade"  # 政府が貿易に払う項目（どの項目にも取り置いていない国庫から）
# 売りの二国間契約で国の倉庫に足りない分を政府が島の市場で買う項目（FX-24・FS-09。国債の利払い
# の次に取り置く。報告 #9: 取り置きの外の国庫から払うと、予算を大きく決めた国では残りがなく
# 買えなかった）
CONTRACT_SUPPLY = "contract_supply"


def contract_needs(island: IslandState) -> dict[str, int]:
    """売りの二国間契約の、このターンに届ける量（財 → 量）。"""
    needs: dict[str, int] = {}
    for c in island.ext.get("trade", {}).get("contracts", []):
        if c.get("side") == "sell" and c.get("active"):
            needs[c["good"]] = needs.get(c["good"], 0) + c["qty"]
    return needs


def contract_supply_plan(
    island: IslandState,
    config: GameConfig,
    goods_defs: Any = None,
    turn: int | None = None,
) -> dict[str, tuple[int, int]]:
    """売りの二国間契約のこのターンの量のうち、国の倉庫に足りない分（財 → (量, 指値の上限)）。

    上限は島の値段の値幅の上端（契約は外国との約束なので、国内の値段が契約の値段より高くても、
    損を出して買う。2026-11-12 に戻した。11-10 から 11-12 は契約の値段までで、国内が少しでも
    高いと売りが余っていても買えず、契約が届かなかった。掲示板 #31）。市場の段の買いと、予算の段の
    取り置きの見積もりの両方で使う。

    契約の分に取り分けた量（hold_for_contracts）は倉庫にあるのと同じに数える。turn（と財の定義
    goods_defs）を渡すと、そのターンの終わりに捨てられる組は数えない（契約を届ける貿易の段の前に、
    市場の段の終わりで捨てられるため。掲示板 #31/35）。"""
    width = to_basis(config.get("market.band"))
    prices = island.economy.prices
    held = island_state(island).get(CONTRACT_HOLD, {})
    plan = {}
    for good, qty in sorted(contract_needs(island).items()):
        have = stock.total(island.warehouse, good) + stock.total(held, good)
        if turn is not None and goods_defs is not None:
            have -= stock.expiring(island.warehouse, good, turn, goods_defs)
        missing = qty - have
        if missing > 0:
            plan[good] = (missing, auction.band(prices.get(good, 1), width)[1])
    return plan


# 島の貿易の状態: 売りの二国間契約のために国の倉庫から取り分けた在庫（財 → 組。掲示板 #31/35）。
# 市場の段で取り分け、貿易の段の初めに倉庫へ戻して契約で届ける
CONTRACT_HOLD = "contract_hold"


def hold_for_contracts(island: IslandState, defs: Any, config: GameConfig, turn: int) -> None:
    """trade.contract_hold: 売りの二国間契約のこのターンの量まで、国の倉庫の在庫を契約の分
    として取り分ける（輸出の荷揃え）。取り分けた物は、国の倉庫の売り（船で届いた腐る物の市場への
    売り、決まった売り、備蓄の放出）にも、国営の施設や工事への払い出しにも回さない。このターンの
    終わりに捨てられる組は取り分けない（貿易の段までに捨てられる）。

    前は契約の不足を「倉庫の在庫 − 契約の量」で数えた後、同じ在庫を市場の段で国内に売り、残りは
    傷んで捨てられ、貿易の段で倉庫が空になって契約が 1 トンも届かなかった（公開世界 T124・T223 の
    倭国の肉。契約で輸入した肉を倉庫に置いたまま、別の契約で輸出していた。掲示板 #31/35）。現実の
    国の商社でも、輸出の約束の分は国内に出さずに積み出しまで取っておく。

    市場の段の初め（作り手からの取り置きの後）と、板寄せの後（国内で買い足した分）の 2 回呼ぶ。
    戻すのは release_contract_hold。"""
    if not config.get("trade").get("contract_hold", False):
        return
    needs = contract_needs(island)
    if not needs:
        return
    held = island_state(island).setdefault(CONTRACT_HOLD, {})
    for good, need in sorted(needs.items()):
        want = need - stock.total(held, good)
        if want <= 0:
            continue
        usable = stock.total(island.warehouse, good) - stock.expiring(
            island.warehouse, good, turn, defs.goods
        )
        qty = min(want, usable)
        if qty <= 0:
            continue
        life = defs.goods[good].get("shelf_life")
        last = None if life is None else turn - life  # 今夜捨てられる組は取らない
        stock.put_batches(held, good, stock.take_batches(island.warehouse, good, qty, last))
    if not held:
        island_state(island).pop(CONTRACT_HOLD, None)


def release_contract_hold(island: IslandState) -> None:
    """契約の分に取り分けた在庫を国の倉庫に戻す（貿易の段の初め。契約の履行は倉庫から出す）。"""
    held = island_state(island).pop(CONTRACT_HOLD, None)
    if held:
        stock.move_all(held, island.warehouse)


def contract_held(island: IslandState, good: str) -> int:
    """契約の分に取り分けている good の量。"""
    return stock.total(island_state(island).get(CONTRACT_HOLD, {}), good)


CONTRACT_RESERVED = "trade.contract_reserved"  # 統計: 作り手から倉庫へ取り置いた契約の量（1ターン）
CONTRACT_TAKEN = "contract_taken"  # f.economy: このターンに契約の分として取り置かれた量（財ごと）


def reserve_for_contracts(
    island: IslandState, defs: Any, config: GameConfig, turn: int | None = None
) -> None:
    """W-303（trade.contract_reserve）: 市場の段の板寄せの前に、売りの二国間契約の不足分を、その財
    を作る島の施設の在庫のうち国内に売る見込み（売れ行きの見込み expected）を超えた分から国の倉庫
    へ移す。
    国営の施設を先に、民営は後に。代金は今の島の値段（前のターンの値段）で、契約の項目から国が払う。

    前は不足の全量を、そのターンに優先順位付きで市場に買いに行き、売りの薄い島では約定の値段が
    値幅の上端に寄って、毎ターン値段が上がった（公開世界の肉。むぎの読み #7610）。現実の輸出の
    契約では、作り手が契約の分を取り置き、国内の市場では買い直さない。移しきれない分だけ、今まで
    どおり市場で買う（contract_supply_plan は倉庫の在庫を引いて不足を数えるので、移した分は買わ
    ない）。
    """
    if not config.get("trade").get("contract_reserve", False):
        return
    for f in island.facilities:  # 前のターンに取り置いた量は、このターンの分で置き換える
        f.economy.pop(CONTRACT_TAKEN, None)
    plan = contract_supply_plan(island, config, defs.goods if turn is not None else None, turn)
    if not plan:
        return
    from hakoniwa_core.economy import Payer, books, funds
    from hakoniwa_core.state import OWNER_STATE

    payer = Payer(ledger.GOV, CONTRACT_SUPPLY)
    prices = island.economy.prices
    moved_total = 0
    for good, (missing, _) in sorted(plan.items()):
        price = prices.get(good, 0)
        makers = [
            f
            for f in island.facilities
            if f.built and stock.total(f.stock, good) > 0 and good in fac.outputs_of(defs, f)
        ]
        makers.sort(key=lambda f: (f.owner != OWNER_STATE, f.id))
        for f in makers:
            if missing <= 0:
                break
            keep = f.economy.get("expected", {}).get(good, 0)  # 国内に売る見込みの分は残す
            spare = stock.total(f.stock, good) - keep
            qty = min(missing, spare)
            if price > 0:
                qty = min(qty, funds.available(island, payer) * QUANTITY_SCALE // price)
            if qty <= 0:
                continue
            batches = stock.take_batches(f.stock, good, qty)
            books.stock_moved(island, f.id, good, -qty)
            stock.put_batches(island.warehouse, good, batches)
            cost = money_of(price, qty)
            if cost > 0:
                # 国庫直轄の作り手は口座を持たないので、代金は国庫に残る（市場で買うときと同じ）
                funds.pay(island, payer, entity_of(config, f), cost, "contract_reserve")
                books.add(island, f.id, books.SALES, cost)  # 作り手には売上（市場で売ったのと同じ）
                books.add_sector(island, books.WAREHOUSE, "purchases", cost)
            taken = f.economy.setdefault(CONTRACT_TAKEN, {})
            taken[good] = taken.get(good, 0) + qty
            # 品目ごとの量（記録だけ。市場の画面で持ち主に見せる。W-346）
            key = f"{CONTRACT_RESERVED}.{good}"
            island.stats[key] = island.stats.get(key, 0) + from_milli(qty)
            missing -= qty
            moved_total += qty
    if moved_total:
        island.stats[CONTRACT_RESERVED] = island.stats.get(CONTRACT_RESERVED, 0) + moved_total


def contract_taken(f: Facility, good: str) -> int:
    """このターンに国が契約の分として f から取り置いた good の量（W-303）。作り手の操業目標に重み 1
    で足す（市場で売れた量には入らないので、足さないと契約の分を作り増さず、国内の市場に出る量が
    減ったまま値段が上がり続けた。引き取り契約の committed_extra と同じ扱い）。"""
    return f.economy.get(CONTRACT_TAKEN, {}).get(good, 0)


PRICE_GAPS = "trade.price_gap_subsidies"  # 統計: 政府が国営の商社に払った価格差の補給金（1ターン）
PRICE_GAP_SHORT = "price_gap_short"  # island.scratch: このターンに価格差の補給金を払いきれなかった


def cover_price_gap(
    island: IslandState, f: Facility, entity: str, cost: int, received: int
) -> None:
    """計画経済の島の国営の商社が、仕入れ値 cost の物を received（自国の通貨）で売った損を、政府が
    貿易の項目から価格差の補給金として埋める（払える分だけ）。輸入した物を公定価格で島に売った分
    （市場の段）と、公定価格で買った余りを圏の値段で輸出した分（貿易の段）の両方。国の貿易の独占で
    は、国内の値段と外国の値段の差は国庫が持つ（ソ連の対外貿易の価格差補填）。前は差を銀行の運転
    資金で借り続け、利子が積み上がって銀行が中央銀行から借り続けた（W-158。2026-11-01）。
    国庫直轄の商社（entity が政府）は国庫の中なので払わない。"""
    gap = cost - received
    if gap <= 0 or entity == ledger.GOV or not is_planned(island):
        return
    if owner_entity(f) != ledger.GOV:
        return
    payer = Payer(ledger.GOV, GOV_TRADE)
    paid = min(gap, funds.available(island, payer))
    if paid < gap:  # 払いきれなかった（輸出の計画は次のターンに稼ぐ額を上げない。PL-62）
        island.scratch[PRICE_GAP_SHORT] = True
    if paid <= 0:
        return
    funds.pay(island, payer, entity, paid, "price_gap_subsidy")
    books.add(island, f.id, books.SUBSIDY, paid)
    island.stats[PRICE_GAPS] = island.stats.get(PRICE_GAPS, 0) + paid


LOSS_COVERS = "trade.loss_subsidies"  # 統計: 政府が国営の商社に払った赤字の補給金（1ターン）


def cover_loss(island: IslandState, config: GameConfig, f: Facility, profit: int) -> int:
    """計画経済の島の国営の商社（独立採算）の、この月の決算の赤字（profit がマイナス。値段の差の
    補給金を受けた後で、運賃・賃金・利子・減価償却を引いた額）を、政府が貿易の項目から埋める
    （払える分だけ。FX-133、W-472、trade.planned_loss_cover）。払った額を返す。

    国の貿易の独占では、値段は公定、売り買いの量は計画で決まるので、商社は値段でも量でも赤字を減らせ
    ない。値段の差だけを埋めていた時（FX-52）は、残りの運賃・賃金と利子を国の銀行から借りて払い、その
    利子をまた借りて、稼ぎとかかりが釣り合っている商社でも借りがふくらみ続けた。借りた元のお金は減ら
    ない（荷と外貨に替わっているので、売れた時に商社が返す）。国庫直轄の商社は国庫の中なので払わない。"""
    if profit >= 0 or not config.get("trade").get("planned_loss_cover", False):
        return 0
    if not is_trader(config, f) or not is_planned(island) or owner_entity(f) != ledger.GOV:
        return 0
    entity = entity_of(config, f)
    if entity == ledger.GOV:
        return 0
    payer = Payer(ledger.GOV, GOV_TRADE)
    paid = min(-profit, funds.available(island, payer))
    if paid <= 0:
        return 0
    funds.pay(island, payer, entity, paid, "trade_loss_subsidy")
    island.stats[LOSS_COVERS] = island.stats.get(LOSS_COVERS, 0) + paid
    return paid


ANY_RATE = 10**15  # 計画経済の輸入: どのレートでも引き合う（外貨は持っている分だけ使い、買わない）
# island.scratch: 財 → [島の外から来た売り（海外の商人と商社）の量, そのうち売れた量]
# （市場の段が書く）
FOREIGN_SUPPLY = "foreign_supply"
# island.scratch: 財 → 商社の輸出の買いのうち買えなかった量（市場の段が書く。島の行列から除く）
TRADER_SHORT = "trader_short"


def unmet_of(config: GameConfig, record: MarketRecord) -> int:
    """市場の記録 record の、島の買い手が買えなかった量（貿易と国の返事の側の見方。W-378）。

    記録の需要（demand）は国の倉庫の備蓄の買い足しと発電所の燃料の備えの買いを除いた量なのに、
    約定量（volume）はそれを含むので、引き算では備えの買いが約定した分だけ小さく出て、0 にもなる。
    切り替え trade.unmet_without_stockpile が入なら、市場の段が記録に残した本当の量（unmet）を使う。
    量を残していない記録は、今までどおり引き算。"""
    if record.unmet is not None and config.get("trade").get("unmet_without_stockpile", False):
        return record.unmet
    return max(0, record.demand - record.volume)


def home_unmet(island: IslandState, config: GameConfig, record: MarketRecord | None) -> int:
    """島の市場で買えなかった量のうち、商社自身の輸出の買いを除いた分（輸入が要る量。PL-62）。"""
    if record is None:
        return 0
    own = island.scratch.get(TRADER_SHORT, {}).get(record.good, 0)
    return max(0, unmet_of(config, record) - own)


def plan_unmet(island: IslandState, config: GameConfig, record: MarketRecord | None) -> int:
    """計画経済の島の、国営の商社が輸入を始める・増やす合図にする量: 島で買えなかった量
    （home_unmet）と、発電所の燃料の備えの買いのうち買えなかった量（FM-105。切なら 0）。"""
    if record is None:
        return 0
    return home_unmet(island, config, record) + power_fuel.reserve_short(island, record.good)


@dataclass
class Prospect:
    """財ごとの、輸出と輸入の見込み（前のターンの値段とレートで）。"""

    good: str
    export_bloc: int | None = None
    export_currency: int | None = None
    export_limit: int = 0  # 島の市場で払える一番高い値段（自国通貨。運賃を含む）
    export_rate: int = 0  # 輸出が引き合う一番低いレート（今の島の値段で。× BASIS）
    import_bloc: int | None = None
    import_currency: int | None = None
    import_price: int = 0  # 圏の値段（決済通貨）
    import_limit: int = 0  # 圏で払える一番高い値段（決済通貨。続けている財は取り分なし。FX-111）
    import_start: int = 0  # 仕入れを始めるときの一番高い値段（決済通貨。取り分を残す。FX-111）
    steady: bool = False  # 島の商社のどれかが仕入れを続けている財（FX-111。取り分を引かずに見る）
    import_rate: int = 0  # 輸入が引き合う一番高いレート（× BASIS）
    import_floor: int = 0  # 輸入が引き合う一番安い島の値段（自国通貨。0 は圏に売りがない）
    import_price_capped: bool = False  # 売りはあったが、計画経済の輸入価格の上限を超えた圏がある
    # 輸入する圏の決済通貨を、島の商社が今払えるか（W-273。payable_currencies）
    import_payable: bool = True
    # 圏 → 1 単位を仕入れ直す値（自国通貨。前のターンに約定した値段 × 今のレート ＋ 関税・運賃・
    # 港の使用料。取り分は入れない。前のターンに約定した圏だけ。封鎖・禁輸の圏は除く。FX-63）
    restock: dict[int, int] = field(default_factory=dict)
    no_restock: set[int] = field(default_factory=set)  # 封鎖・禁輸で仕入れ直せない圏
    # 圏 → 輸入した荷をその圏で輸出し直して手元に残る 1 単位の値（自国通貨。圏の値段 × 今のレート −
    # 取り分 − 港の使用料。輸出補助は入れない。FX-64 の値下げの止まり）
    resale: dict[int, int] = field(default_factory=dict)
    # 前のターンに売りがあり、決済通貨を払え、輸入が引き合う入っている圏（よい順。1 つ目は
    # import_bloc）→ 引き合う一番高いレート（× BASIS）。注文を分ける島だけ（FX-108。splits_imports）
    sources: dict[int, int] = field(default_factory=dict)


def state_of(f: Facility) -> dict[str, Any]:
    """商社の状態（財ごとの狙う量・向き・仕入れ値など）。"""
    return f.economy.setdefault("trade", {"goods": {}})


def goods_of(f: Facility) -> dict[str, dict[str, Any]]:
    return state_of(f).setdefault("goods", {})


def entry(f: Facility, good: str) -> dict[str, Any]:
    """財の状態: dir（向き）、x・m（輸出と輸入の狙う量）、held（[持っている量（運ぶ途中を含む）,
    その仕入れ値]）、transit（運ぶ途中の量）、age（売れ残ったターン数）、bx・bm（使う圏）、hold（輸入の
    荷の持つ量。FX-66）、leads（注文から売れるまでのターン数の実績）、restock（最後の仕入れ直しの値。
    FX-63）、outlet・reexport（持ちすぎの分の値下げと輸出し直し。FX-64）、src（輸入の注文を分ける圏と
    買えそうな量。FX-108）、steady（仕入れを続ける残りのターン数。FX-111）、leftover（向きが替わる
    前に島で売り切る荷の残り。FX-121）。"""
    item = goods_of(f).setdefault(good, {})
    item.setdefault("x", 0)
    item.setdefault("m", 0)
    item.setdefault("held", [0, 0])
    item.setdefault("transit", 0)
    item.setdefault("age", 0)
    return item


def cargo_in_transit(f: Facility) -> int:
    """商社が圏の市場で買って、まだ着いていない荷の量（財をまたいだ 1000 分の 1 単位の和）。"""
    return sum(max(0, item.get("transit", 0)) for item in goods_of(f).values())


def capital_floor(island: IslandState, config: GameConfig, f: Facility) -> int:
    """商社が配当・納付で割り込まない元手（FX-124）: 持ち主が出した額と、開業のときに出す額の目安
    （今の平均賃金 × trade.trader_capital）の小さい方。出した額には建て増しの工事に使った分
    （W-308）も入っていて、それは設備に替わっているので、目安で頭を打つ。"""
    paid = -ledger.balance(island, ledger.issued(facility_entity(f.id), ledger.EQUITY))
    wage = island.economy.average_wage or config.get("labor.initial_wage")
    return max(0, min(paid, wage * config.get("trade.trader_capital")))


def out_of_money(island: IslandState, f: Facility) -> bool:
    """お金が尽きて動けない商社か（FX-124）: 独立採算の商社で、働く人がいなくて、手元のお金に、荷
    （運ぶ途中を含む）と外貨を売った分を足しても、1 人分の賃金に届かず、借入もない（借入があれば、
    返せずに倒産する道に任せる）。国庫直轄の商社は国庫のお金で動くので、自分の口座が空でも数えない。
    銀行が差し押さえた商社（管財人が動かしている物も）は、元の持ち主の手を離れているので数えない
    （売り出しと片付けに任せる）。"""
    from hakoniwa_core.economy import banks

    entity = facility_entity(f.id)
    if not is_self_supporting(f) or is_seized(f) or f.workers > 0:
        return False
    if banks.loans_by_borrower(island, entity):
        return False
    _, transit, abroad = trade_collateral(island, f)
    worth = ledger.money(island, entity) + banks.inventory_value(island, f) + transit + abroad
    return worth < max(1, f.economy.get("wage") or island.economy.average_wage)


def awaiting_cargo(f: Facility) -> bool:
    """管財人が畳むと決め、運ぶ途中の荷が着くのを待っている商社か（FM-83。W-351）。新しい仕入れをせず、
    狙う量を見直さず、商社の開き直し（FX-47）の数えでは動いている商社に入れない。"""
    seized = f.economy.get(SEIZED)
    return isinstance(seized, dict) and AWAIT_CARGO in seized


def stop_buying(f: Facility) -> None:
    """新しい仕入れを止める（FM-83）: 財ごとの輸出と輸入の狙う量、輸入の荷の持つ量（FX-66）、
    頭打ちにする前の輸出の狙う量（W-307）を 0 にし、輸出の計画の分（PL-62）を外す。向きは変えない
    ので、手元と着いた荷は今までのとおり、輸入の荷は島の市場で、輸出の荷は圏の市場で売る。"""
    for item in goods_of(f).values():
        item["x"] = 0
        item["m"] = 0
        if "hold" in item:
            item["hold"] = 0
        if UNCAPPED_X in item:
            item[UNCAPPED_X] = 0
        item.pop(PLAN_X, None)


# economy.ext: 国の穀物の備蓄を輸入で積む形（W-239。FS-25。modules/market の _reserve_limit）の
# 買い足しの指値
RESERVE_IMPORT = "reserve_import"


def home_price(island: IslandState, config: GameConfig, good: str) -> int:
    """商社が輸入・輸出を決めるときに見る島の値段。国の穀物の備蓄を輸入で積む形の間は、穀物は島の
    値段と倉庫の買い足しの指値の高いほう（W-239。政府の決まった買いがあれば、輸入業者はその値段で
    仕入れる。売りのない財の島の値段は作り始める値段の中で一番低いものまでしか上がらないので、農場の
    参入の値段が輸入の原価より安い島では、島の値段だけを見ると輸入されなかった）。"""
    home = island.economy.prices.get(good, 0)
    bid = island.economy.ext.get(RESERVE_IMPORT, 0)
    if bid and good == config.get("food_reserve.good"):
        return max(home, bid)
    return home


def resale_price(island: IslandState, defs: Defs, config: GameConfig, good: str) -> int:
    """商社が輸入した物を島で売れると見る値段: home_price。輸送船だけは、海運業の払う一番高い値段
    まで（FX-110。つり上がった島の値段では、輸入しても買い手がいない）。島で仕入れる値段（輸出の
    判断）には使わない（買い手の払う上限は、売り手の売る値段を下げない）。"""
    if good == config.get("trade.ship_good"):
        return ships.ship_value(island, defs, config)
    return home_price(island, config, good)


# island.ext["trade"]: 圏ごと・財ごとの圏の値段の指数平均（W-331。trade.export_price_smoothing）
PRICE_AVERAGE = "bloc_price_average"


def keep_price_average(island: IslandState, config: GameConfig) -> None:
    """貿易の段の終わりに、入っている圏の値段の指数平均を進める（W-331）。切り替えが切なら消す。"""
    state = island_state(island)
    spec = config.get("trade").get("export_price_smoothing") or {}
    if not spec.get("enabled"):
        state.pop(PRICE_AVERAGE, None)
        return
    turns = max(1, int(spec.get("turns", 1)))
    old = state.get(PRICE_AVERAGE, {})
    out: dict[str, dict[str, int]] = {}
    for key, view in views(island).items():
        before = old.get(key, {})
        out[key] = {
            good: price if good not in before else before[good] + (price - before[good]) // turns
            for good, price in view.get("prices", {}).items()
            if price and price > 0
        }
    state[PRICE_AVERAGE] = out


def export_price(island: IslandState, key: str, good: str, price: int) -> int:
    """輸出の引き合う値段に使う圏の値段（W-331）: ならしが入なら、今の値段と指数平均の高いほう
    （値上がりにはすぐ応じ、荷が着いた月の値下がりでは止めない）。なければ今の値段。"""
    average = island_state(island).get(PRICE_AVERAGE, {}).get(key, {}).get(good)
    return max(price, average) if average else price


def views(island: IslandState) -> dict[str, dict[str, Any]]:
    """島が入っている貿易圏の、前のターンの様子（貿易の段が書く。圏の番号の文字列 → 様子）。"""
    return island_state(island).get("blocs", {})


# island.ext["trade"]: 島が入っていない圏の、前のターンの様子（W-324。圏の外から買う道）。貿易の段が
# trade.far_import のときだけ書く。財は、島の入っている圏のどこにも売りがなく、その圏には売りが
# あった物だけ（値段・約定・売りの財をその財に絞る）
FAR = "far_blocs"


def far_views(island: IslandState) -> dict[str, dict[str, Any]]:
    """島が入っていない圏の、前のターンの様子（W-324。圏の番号の文字列 → 様子）。"""
    return island_state(island).get(FAR, {})


def view_for(island: IslandState, bloc_id: Any) -> dict[str, Any] | None:
    """圏 bloc_id の様子（入っている圏の様子、なければ圏の外の様子。どちらもなければ None）。"""
    key = str(bloc_id)
    view = views(island).get(key)
    if view is None:
        view = far_views(island).get(key)
    return view


def is_far(island: IslandState, bloc_id: Any) -> bool:
    """圏 bloc_id が、島の入っていない圏（圏の外から買う道。W-324）か。"""
    key = str(bloc_id)
    return key not in views(island) and key in far_views(island)


def capacity(config: GameConfig, f: Facility | None = None) -> int:
    """商社 f が 1 ターンに扱える重さ（1000 分の 1 トン。輸出と輸入の合計）。建て増した商社は規模の
    分だけ扱える（W-308。支店・倉庫と人を足した分）。f を渡さなければ規模 1 の商社の分。"""
    size = fac.size_of(f) if f is not None else 1
    return config.get("trade.trader_capacity") * QUANTITY_SCALE * size


def capacity_units(defs: Defs, config: GameConfig, good: str, f: Facility | None = None) -> int:
    """商社 f が1ターンに扱える量（財 good の 1000 分の 1 単位）。"""
    unit = unit_weight(defs, good)
    cap = capacity(config, f)
    if unit <= 0:
        return cap
    return cap * QUANTITY_SCALE // unit


def planned_import_quote(
    view: dict[str, Any], good: str, width: int, margin: int
) -> tuple[int, int]:
    """計画経済の輸入上限が入のときの圏の値段と指値（どちらも決済通貨）。"""
    price = view.get("prices", {}).get(good, 0)
    benchmark = view.get(blocs.PLANNED_IMPORT_REFERENCES, {}).get(good)
    fixed = view.get("fixed", {}).get(good)
    if benchmark is not None and fixed:
        price, width = fixed, 0
    high = auction.band(price, width)[1]
    return price, blocs.planned_import_limit(high, benchmark, margin)


def planned_import_available(view: dict[str, Any], good: str, width: int, margin: int) -> bool:
    """計画経済の島が、上限の範囲で圏の今の値段を払えるか。"""
    price, limit = planned_import_quote(view, good, width, margin)
    return 0 < price <= limit


def second_bloc(config: GameConfig) -> bool:
    """輸入の注文をいくつもの圏に分ける切り替え（FX-108）が効くか。買う圏を選び直す FX-107 と一緒の
    ときだけ。"""
    return bool(config.get("trade.second_bloc_import") and config.get("trade.fresh_bloc_choice"))


def splits_imports(island: IslandState, config: GameConfig) -> bool:
    """島の商社が、輸入の注文をいくつもの圏に分けるか（FX-108。計画経済の島は、外貨を財の順で使う
    （FX-76）ので分けない）。"""
    return second_bloc(config) and not is_planned(island)


def prospects(
    island: IslandState, defs: Defs, config: GameConfig, only: str | None = None
) -> dict[str, Prospect]:
    """財ごとの輸出と輸入の見込み。港がないか、圏に入っていなければ空。only を渡すとその財だけ。

    W-324（圏の外から買う道）: 入っている圏のどこにも前のターンに売りがなかった財だけ、島の入って
    いない圏（far_views）も輸入の候補にする。どの加盟国とも禁輸で買えない圏の売りは、売りに数えない
    （FX-107 が入のとき。W-388）。圏の外の荷には圏内の関税をなくす決まりが効かず（島の関税が
    かかる）、運賃は遠い圏の加盟国までの距離で数える。輸出と、輸入した荷の輸出し直しは入っている圏
    だけ。"""
    lighter = lighters(island, config)
    if (port_of(island, config) is None and not lighter) or not views(island):
        return {}
    far = far_views(island) if config.get("trade.far_import") else {}
    cut = to_basis(config.get("trade.trader_cut"))
    fee = ships.port_fee(island, config)
    freight = ships.freight_rate(island, defs, config)
    if lighter:
        # 港のない島（はしけ）: 使用料はなく、外国の船の満船の運賃 × 外国の船の倍率 × はしけの倍率
        fee = 0
        freight = round(
            ships.full_rate(island, defs, config)
            * config.get("trade.foreign_carrier.rate")
            * lighter_rate(config, island)
        )
    planned = is_planned(island)
    bloc_band = to_basis(config.get("trade.bloc_band"))
    plan_margin = (
        to_basis(config.get("trade.planned_import_margin"))
        if planned and config.get("trade.planned_import_cap")
        else None
    )
    listed = _listed_exports(island, defs, config)
    payable = payable_currencies(island, config)
    split = splits_imports(island, config)
    # 圏を選び直す決まり（FX-107）が入なら、どの加盟国とも禁輸の圏は、買うのも売るのも後回しにする
    skip_shut = bool(config.get("trade.fresh_bloc_choice"))
    # 港が封鎖されている島は、どの財も仕入れ直せない（FX-63。帳簿の値で売る）
    blockaded = bool(island_state(island).get(BLOCKADE_KEY))
    steady = steady_goods(island, config)
    out: dict[str, Prospect] = {}
    for good in [only] if only is not None else tradable_goods(defs):
        p = Prospect(good, steady=good in steady)
        # 輸出の圏の選び方（禁輸でないか, 荷を出した圏か, 指値）
        export_rank: tuple[bool, bool, int] | None = None
        unit = unit_weight(defs, good)
        fee_unit = fee * unit // QUANTITY_SCALE
        home = home_price(island, config, good)
        resale = resale_price(island, defs, config, good)
        subsidy = policy.export_subsidy(island, good)  # 輸出補助（フェーズ3-3）
        tariff = policy.tariff_rate(island, good)  # 関税（フェーズ3-3）
        # 輸出の上限が 0 の財は輸出の見込みを立てない（輸出の荷を買わず、輸出し直さない。W-348）
        banned = policy.export_banned(island, good)
        # 輸入の圏の選び方（禁輸でないか, 売りがあったか, 払えるか, 指値との開き）
        best: tuple[bool, bool, bool, float] | None = None
        sources: list[tuple[float, int, int]] = []  # (指値との開き, 圏, レート)（FX-108）
        # 計画経済の圏の選び方（禁輸でないか, 払えるか, −自国通貨に直した圏の値段）
        plan_best: tuple[bool, bool, int] = (False, False, 0)
        home_views = sorted(views(island).items(), key=lambda kv: int(kv[0]))
        seen = [(key, view, False) for key, view in home_views]
        if far and not any(
            _on_sale(view, good, 2) and not (skip_shut and shut_out(view, good))
            for _, view in home_views
        ):
            seen += [
                (key, view, True)
                for key, view in sorted(far.items(), key=lambda kv: int(kv[0]))
                if _on_sale(view, good, 1)
            ]
        for key, view, outside in seen:
            price = view.get("prices", {}).get(good)
            if not price or view.get("members", 0) < (1 if outside else 2):
                continue
            currency = view["currency"]
            e = fxrates.rate(island, currency)
            value = price * e // BASIS
            # 輸出の引き合う値段は、ならした圏の値段で見る（W-331。切なら今の値段）
            sell_price = export_price(island, key, good, price)
            sell_value = sell_price * e // BASIS
            limit = sell_value - part(sell_value, cut) - fee_unit + subsidy
            is_open = not (skip_shut and shut_out(view, good))
            # 輸出の荷が売れ残っている間は、その荷を売りに出した圏で売り続ける（買い手が荷のある圏
            # へ来る。輸入は売りのあった圏を選ぶので、輸出も前のターンの相手の圏へ移ると、両方が
            # 毎ターン入れ違い続ける。試し遊び1回目の見直し）。荷がなければ一番高く売れる圏
            rank = (is_open, listed.get(good) == int(key), limit)
            if (
                not outside
                and not banned
                and limit > 0
                and (export_rank is None or rank > export_rank)
            ):
                export_rank = rank
                p.export_bloc, p.export_currency, p.export_limit = int(key), currency, limit
                p.export_rate = -(
                    -max(0, home + fee_unit - subsidy)
                    * BASIS
                    * BASIS
                    // max(1, sell_price * (BASIS - cut))
                )
            # 運賃は自国の船の見込みに、借りた船の運賃（戦争の割増を含む）の直近の実績の 1 単位
            # あたりを足す（FX-63。CIF 建てで比べる。前は借りた船の運賃を数えずに買い、届いてから
            # 原価が島の値段を超えた荷を抱えた）
            # 自国の船の運賃は、自国の船で運んだ割合の分だけ（借りた船で運んだ分に重ねない）
            freight_unit = freight * unit * view.get("cells", 1) // QUANTITY_SCALE
            share = view.get("charter_share", {}).get(good, 0)
            freight_unit = freight_unit * (BASIS - share) // BASIS
            freight_unit += view.get("charter", {}).get(good, 0) * e // BASIS
            if not outside and not banned:  # 輸出し直すのは入っている圏だけ
                p.resale[int(key)] = max(0, value - part(value, cut) - fee_unit)
            import_price, planned_limit = price, 0
            if plan_margin is not None:
                import_price, planned_limit = planned_import_quote(
                    view, good, bloc_band, plan_margin
                )
                if import_price > planned_limit:
                    if good in view.get("supply", ()):
                        p.import_price_capped = True
                    p.no_restock.add(int(key))
                    continue
                value = import_price * e // BASIS
            # 圏内の関税をなくす決まりは加盟国どうしだけ（圏の外の荷には島の関税がかかる。W-324）
            rate = 0 if view.get("no_tariff") and not outside else tariff
            duty = policy.with_tariff(value, rate)  # 圏の値段に関税を足した値
            restock = duty + freight_unit + fee_unit  # 1 単位を仕入れ直す値（取り分なし）
            landed = restock * BASIS // max(1, BASIS - cut) + 1
            if blockaded or shut_out(view, good):
                p.no_restock.add(int(key))
            elif good in view.get("traded", ()):
                p.restock[int(key)] = restock
            # 輸入が引き合う値段は、前のターンに圏の市場に売りがあった財だけ（フェーズ3-2。誰も
            # 作っていない自動車で、島の値段と圏の買いの指値が互いを追いかけて上がり続けたため）
            on_sale = good in view.get("supply", ())
            if on_sale and (not p.import_floor or landed < p.import_floor):
                p.import_floor = landed
            can_pay = currency in payable  # W-273: 決済通貨の手持ちか稼ぎがある圏を先に選ぶ
            if planned:  # 計画経済: 売りのある圏のうち、払える圏、値段の一番安い圏から輸入する
                # 決済通貨の違う圏は今のレートで比べる（1 単位に満たない差も見分けるよう、割らずに）
                plan_rank = (is_open, can_pay, -import_price * e)
                if on_sale and (p.import_bloc is None or plan_rank > plan_best):
                    plan_best = plan_rank
                    p.import_bloc, p.import_currency = int(key), currency
                    p.import_price = import_price
                    p.import_limit = planned_limit or auction.band(price, bloc_band)[1]
                    benchmark = view.get(blocs.PLANNED_IMPORT_REFERENCES, {}).get(good)
                    # 上限を今の為替で自国通貨に直し、その額で圏の値段を買えるレートを出す。
                    p.import_rate = (
                        p.import_limit * e // import_price
                        if plan_margin is not None and benchmark is not None
                        else ANY_RATE
                    )
                    p.import_payable = can_pay
                continue
            own = resale - part(resale, cut) - freight_unit - fee_unit
            start = own * BASIS // max(1, policy.with_tariff(e, rate))
            if p.steady and not config.get("trade.steady_keep_cut"):
                # 続けている財は、取り分を削ってでも仕入れる（FX-111）
                own = resale - freight_unit - fee_unit
            bid = own * BASIS // max(1, policy.with_tariff(e, rate))
            # 前のターンに売りのあった圏を先に選ぶ（商社は取引の成り立つ市場に注文を出す。2 つの圏に
            # 入った国どうしで、売りと買いが別の圏に分かれ、どちらも約定しないままになっていた。試し
            # 遊び1回目）。どの圏にも売りがなければ、開きの一番大きい圏で買い注文を出して売りを待つ
            # 売りのある圏の中では、決済通貨の手持ちか稼ぎのある圏を先に選ぶ（W-273。外貨のない圏の
            # 注文は為替の板で外貨を買えず止まる）。どの加盟国とも禁輸の圏は、待っても約定しないので
            # 一番後にする（FX-107）
            rank = (is_open, on_sale, can_pay, (bid - price) / price)
            if bid > 0 and (best is None or rank > best):
                best = rank
                p.import_bloc, p.import_currency = int(key), currency
                p.import_price, p.import_limit, p.import_start = price, bid, start
                p.import_payable = can_pay
                p.import_rate = own * BASIS // max(1, policy.with_tariff(price, rate))
            if split and is_open and on_sale and can_pay and bid > price and not outside:
                import_rate = own * BASIS // max(1, policy.with_tariff(price, rate))
                sources.append((rank[-1], int(key), import_rate))
        if sources:  # 開きが同じなら番号の小さい圏が先（import_bloc の選び方と同じ）
            sources.sort(key=lambda s: -s[0])
            p.sources = {bloc: rate for _, bloc, rate in sources}
        out[good] = p
    return out


def _on_sale(view: dict[str, Any], good: str, members: int) -> bool:
    """前のターンに圏の市場に good の売りがあり、値段のある圏か（加盟国が members 以上）。"""
    return (
        good in view.get("supply", ())
        and bool(view.get("prices", {}).get(good))
        and view.get("members", 0) >= members
    )


def shut_out(view: dict[str, Any], good: str) -> bool:
    """島が、圏のほかのどの加盟国とも禁輸で good を売り買いできないか（圏の様子の embargoed）。"""
    return good in view.get("embargoed", ())


def _listed_exports(island: IslandState, defs: Defs, config: GameConfig) -> dict[str, int]:
    """財 → 島の商社が輸出の荷を売りに出している圏（売れ残った荷がある間。圏に出せない端
    （lots.parcel。MK-53）だけなら、荷がないのと同じ）。"""
    out: dict[str, int] = {}
    for f in traders_of(island, config):
        for good, item in goods_of(f).items():
            held = lots.parcel(config, defs.goods, good).fit(item.get("held", [0, 0])[0])
            if item.get("dir") == EXPORT and held > 0 and item.get("bx") is not None:
                out.setdefault(good, item["bx"])
    return out


def fx_entity(config: GameConfig, f: Facility) -> str:
    """商社の外貨の持ち手。独立採算の商社は自分、国庫直轄の商社は政府で、お金の主体（entity_of）と
    同じ。FX-115（fx.split_treasury_trade）が入なら、国庫直轄の商社の外貨は、政府のほかの外貨（契約の
    払いと外国の国債の分）と分けた貿易の分（fxmoney.GOV_POCKET）に持つ。島の国庫直轄の商社は
    同じ 1 つの分を一緒に使う。"""
    entity = entity_of(config, f)
    if entity == ledger.GOV and config.get("fx.split_treasury_trade"):
        return fxmoney.GOV_POCKET
    return entity


def purse(island: IslandState, config: GameConfig, f: Facility, currency: int) -> str:
    """商社が通貨 currency を払う・受け取るときの持ち手: 島の通貨はお金の主体（entity_of）、外貨は
    外貨の持ち手（fx_entity）。"""
    return entity_of(config, f) if currency == island.id else fx_entity(config, f)


def payable_currencies(island: IslandState, config: GameConfig) -> set[int]:
    """W-273: 島の商社が今払える決済通貨。島の通貨、島の商社か中央銀行が持っている通貨（中央銀行の
    受け身の売りで為替の板から買える）、島の商社が輸出の荷を売りに出している・輸出を狙っている圏の
    決済通貨（稼ぎの見込み）。現実の商社は、払う通貨の当てのない市場では仕入れず、先に輸出で稼ぐ
    （掲示板 #25 の 62 番、倭国さん）。"""
    out = {island.id}
    names = {fx_entity(config, f) for f in traders_of(island, config)} | {ledger.CB}
    for entity, held in fxmoney.holdings(island).items():
        if entity in names:
            out |= {int(k) for k, (amount, _) in held.items() if amount > 0}
    seen = views(island)  # 輸出で稼げるのは入っている圏だけ（FX-89）
    for f in traders_of(island, config):
        for item in goods_of(f).values():
            if (
                item.get("dir") == EXPORT
                and item.get("bx") is not None
                and (item.get("x", 0) > 0 or item.get("held", [0, 0])[0] > 0)
            ):
                view = seen.get(str(item["bx"]))
                if view is not None:
                    out.add(view["currency"])
    return out


def import_blocked(island: IslandState, config: GameConfig, good: str, turn: int) -> bool:
    """前のターン（turn − 1）の貿易の段で、島の動いている商社のうち good を輸入しようとした商社が
    あり、どれも注文を出せなかった（外貨・お金・扱える重さ・船・割り当てなどで量が 0）とき真
    （W-200。輸入が引き合う値段があっても、実際には輸入されない）。輸入しようとした商社がなければ
    偽（確かめようがないので、前のとおり輸入できるものと見る）。"""
    tried = False
    for f in traders_of(island, config, turn):
        item = goods_of(f).get(good)
        if not item or item.get("dir") != IMPORT:
            continue
        record = item.get(IMPORT_TRY)
        if not record or record[0] != turn - 1:
            continue
        if record[1] > 0:
            return False
        tried = True
    return tried


def exportable(p: Prospect | None, home: int) -> bool:
    return p is not None and p.export_bloc is not None and p.export_limit > home


def importable(p: Prospect | None) -> bool:
    return p is not None and p.import_bloc is not None and p.import_limit > p.import_price


# --- 売れている輸入の仕入れを続ける（FX-111） ----------------------------------------------


def steady_import(island: IslandState, config: GameConfig) -> bool:
    """売れている輸入の財の仕入れを続ける決まり（FX-111。trade.steady_import）が効く島か。値段でなく
    行列を見て輸入する計画経済の島は替えない。"""
    return bool(config.get("trade.steady_import")) and not is_planned(island)


# 作り手の力（not_kept）を全力で数える、施設の止まりのわけ: 全力で動いた・売れ行きに合わせて下げた・
# これから動く・原料が高くて採算が合わない（安い輸入に負けて止まった作り手を、力がないと見ない）
AT_FULL_POWER = frozenset({stops.NONE, stops.TARGET, stops.STARTING, stops.INPUT_PRICE})


def not_kept(island: IslandState, defs: Defs, config: GameConfig) -> set[str]:
    """仕入れを続ける決まり（FX-111）を当てない財: trade.steady_goods が空でなければ、そこに書いて
    いない財。さらに、島の作り手の力（閉鎖中と差し押さえ中を除いた施設の全力の産出）で、島の
    買いたい量の trade.steady_home_cover 倍に足りる財（0 なら見ない）。家計が買うのを後に回せる
    ぜいたく品と耐久財は、trade.steady_luxury_cover 倍に足りれば当てない（0 なら上と同じ倍率）。
    どれも、前のとおり引き合うときだけ買う。

    買いたい量は、直近 firms.price_turns ターンの平均（新しい工場の参入 FM-15 と同じ物）で見る。
    1 ターンの量で見ると、買い手の在庫が満ちて買いが途切れた月に、小さな作り手 1 つで足りる
    ことになり、続ける印が消えた（ネオンの見直し #10045）。"""
    if not steady_import(island, config):
        return set()
    listed = config.get("trade.steady_goods")
    left_out = {good for good in defs.goods if good not in listed} if listed else set()
    share = config.get("trade.steady_home_cover")
    luxury = config.get("trade.steady_luxury_cover") or share
    if not luxury:  # どちらの倍率も 0 なら、作り手の力は見ない
        return left_out
    can_wait = {*needs.goods_of(defs, needs.LUXURY), *needs.goods_of(defs, needs.DURABLE)}
    power: dict[str, int] = {}
    for f in island.facilities:
        if not f.built or "closing" in f.economy or "foreclosed" in f.economy:
            continue
        # 原料・電気・人・お金が足りない作り手や、災害と暴動で止まっている作り手は、動けた分だけ
        worn = fac.equipment_cap(f)
        if f.status.partition(":")[0] not in AT_FULL_POWER:
            worn = min(worn, f.operating_rate)
        for good, qty in fac.recipe_of(defs, f).get("outputs", {}).items():
            power[good] = power.get(good, 0) + fac.scale(qty, worn)
    # まだ記録のない財（建国したばかりの島）
    demand = {m.good: power_fuel.wanted(island, m) for m in island.markets}
    for good, history in island.economy.finance.get("demand", {}).items():
        if history:
            demand[good] = sum(history) // len(history)
    for good, qty in power.items():
        cover = luxury if good in can_wait else share
        if cover and qty > 0 and qty >= cover * demand.get(good, 0):
            left_out.add(good)
    return left_out


def is_steady(item: Mapping[str, Any] | None) -> bool:
    """商社が仕入れを続けている財か（取り分を乗せた値で売れてから trade.clearance_turns ターンの
    うち。_note_steady が書き、向きが輸入でなくなれば update_targets が消す）。買い手が 1 ターン
    来ずに狙う量が 0 に落ちた財も、その間は続ける。"""
    return item is not None and item.get(STEADY, 0) > 0


def steady_goods(island: IslandState, config: GameConfig) -> set[str]:
    """島の商社のどれかが仕入れを続けている財（FX-111）。輸入が引き合うかと圏の指値を、取り分を
    引かずに見る（prospects。modules/trade の _import_terms は Prospect.steady を見る）。管財人が
    荷を待って畳む商社（FM-83）は、もう仕入れないので数えない。"""
    if not steady_import(island, config):
        return set()
    return {
        good
        for f in traders_of(island, config)
        if not awaiting_cargo(f)
        for good, item in goods_of(f).items()
        if is_steady(item)
    }


def _keeps_importing(p: Prospect | None, item: Mapping[str, Any] | None) -> bool:
    """商社が財を輸入の向きで扱ってよいか（FX-111）: 仕入れを続けている財なら続け、扱っていない財や
    止めた財は、取り分を引いても引き合うときだけ始める。圏の値段が指値より高いターンも、続けている
    財の注文は約定しないだけで、狙う量と持つ量は落とさない。"""
    if p is None or p.import_bloc is None:
        return False
    return is_steady(item) or p.import_start > p.import_price


def _within_line(defs: Defs, config: GameConfig, good: str, item: dict[str, Any], qty: int) -> bool:
    """島で売る輸入の荷 qty が、持ちすぎの線（FX-64）までの、ふだんの在庫か。狙う量が 0 の財（やめる
    ところ）の荷は、ふだんの在庫に入れない。"""
    if item.get("m", 0) <= 0:
        return False
    ratio = config.get("market.clearance_ratio")
    return not ratio or qty <= _clearance_line(defs, config, good, item)


def _clearance_line(defs: Defs, config: GameConfig, good: str, item: dict[str, Any]) -> int:
    """持ちすぎの線（FX-64）: 狙う量 × market.inventory_turns（傷む物は短い）× clearance_ratio。
    値下げを始めた後は、始めたときの線。"""
    state = item.get(OUTLET)
    if state is not None:
        return state["line"]
    turns = stock.target_turns(config.get("market.inventory_turns"), defs.goods, good)
    return round_money(item["m"] * turns * config.get("market.clearance_ratio"))


def _pays_back(
    island: IslandState, defs: Defs, config: GameConfig, p: Prospect | None, good: str
) -> bool:
    """取り分を引かなければ、いまの圏の値段で仕入れ直しても、島の値段で引き合うか（FX-111）。"""
    if p is None or not p.import_floor:
        return False
    cut = to_basis(config.get("trade.trader_cut"))
    return resale_price(island, defs, config, good) >= p.import_floor * (BASIS - cut) // BASIS


def _note_sales(config: GameConfig, item: dict[str, Any], sold: int) -> None:
    """取り分なしの下限（仕入れ値と仕入れ直しの値の安い方）に届く値段で島に売れた量を、直近
    trade.clearance_turns ターンぶん残す（FX-111）。"""
    kept = [*item.get(SALES, []), sold][-config.get("trade.clearance_turns") :]
    if any(kept):
        item[SALES] = kept
    else:
        item.pop(SALES, None)


def _keep_flow(defs: Defs, config: GameConfig, good: str, item: dict[str, Any], cap: int) -> int:
    """売れている財の狙う量は、直近 trade.clearance_turns ターンに売れた量の平均を下回らせない
    （FX-111）。値下げを始めた後の持ちすぎの線も、その量で引いた線まで上げる。その平均（狙う量まで）を
    返す（update_targets が、持つ量も下回らせないのに使う）。

    狙う量は 1 ターンに trade.target_speed ずつしか動かないので、荷を売り減らす間に狙う量が落ちた
    （0 になった）財は、買い手が戻っても、持ちすぎの線（狙う量の何ターン分）が低いままで、荷がなく
    なるまで注文が出なかった。頼み直した荷が着くまでの何か月か、島は品切れになった。"""
    kept = item.get(SALES)
    if not kept:
        return 0
    usual = min(cap, sum(kept) // config.get("trade.clearance_turns"))
    item["m"] = max(item["m"], usual)
    state = item.get(OUTLET)
    if state is not None:
        turns = stock.target_turns(config.get("market.inventory_turns"), defs.goods, good)
        line = round_money(usual * turns * config.get("market.clearance_ratio"))
        state["line"] = max(state["line"], line)
    return usual


def _stuck_at_floor(island: IslandState, config: GameConfig, item: Mapping[str, Any]) -> bool:
    """取り分を乗せた値で trade.clearance_turns ターン、取り分なしの下限で同じだけ続けて、1 つも
    売れなかった輸入の荷か（FX-111）。"""
    if not steady_import(island, config) or item.get("dir") != IMPORT:
        return False
    return item.get(UNSOLD, 0) >= 2 * config.get("trade.clearance_turns")


def _with_cut(config: GameConfig, value: int) -> int:
    """売って取り分（trade.trader_cut）を引くと value が残る値段（切り上げ）。"""
    cut = to_basis(config.get("trade.trader_cut"))
    return value * BASIS // max(1, BASIS - cut) + 1


def _note_steady(
    island: IslandState,
    defs: Defs,
    config: GameConfig,
    f: Facility,
    good: str,
    item: dict[str, Any],
    offered: int,
    sold: int,
) -> None:
    """市場の段の後に、仕入れを続ける残りのターン数を見直す（FX-111）: 取り分を乗せた値で売りに
    出した荷（持ちすぎの線まで）が売れれば trade.clearance_turns に戻し、売れなければ 1 つ減らす。
    線を超えて取り分なしで出した荷が売れたターンは変えない（売れている物の仕入れは止めず、持ちすぎの
    間は伸ばしもしない）。売る荷がなく、運ぶ途中の荷が着くのを待つターンも変えず、運ぶ途中の荷も
    ないターン（圏の値段が高い、外貨がないなどで仕入れられていない）は 1 つ減らす（ネオン #9763。
    空のまま、続ける印だけが残らないように）。1 単位に届かない端数だけを出したターン（home_orders が
    アウトレットで売り切る）は、売る荷がないターンと同じに見る。

    取り分を乗せた値で売れないターン（UNSOLD）も数え、trade.clearance_turns 続けば取り分なしの下限で
    売る（home_orders）。そのまま売れても、島の値段から運賃を引いた手取りが取り分を乗せた値に届いて
    いなければ、続ける印は付けない。"""
    if not steady_import(island, config):
        return
    if good in not_kept(island, defs, config):
        for key in (STEADY, UNSOLD, SALES):
            item.pop(key, None)
        return
    if offered < QUANTITY_SCALE:
        offered = sold = 0
    limit = config.get("trade.clearance_turns")
    fair = True  # 取り分の残る値で売れたか
    costs = [x for x in (unit_cost(f, good), item.get("restock") or 0) if x > 0]
    floor = min(costs, default=0)
    price = island.economy.prices.get(good, 0)
    rate = freight_rates.facility_rates(island, defs, config).get(f.id, 0)
    net = price - part(price, rate)  # 売って運賃を引いた手取り
    if item.get(UNSOLD, 0) >= limit:
        fair = net >= _with_cut(config, floor)
    _note_sales(config, item, sold if net >= floor else 0)
    if offered <= 0 or (sold > 0 and fair):
        item.pop(UNSOLD, None)
    elif sold <= 0:
        item[UNSOLD] = item.get(UNSOLD, 0) + 1
    elif UNSOLD in item:  # 取り分なしの下限なら売れる: 値下げ（_stuck_at_floor）はやめ、下限で売る
        item[UNSOLD] = min(item[UNSOLD], limit)
    if offered <= 0 and item.get("transit", 0) > 0:
        return
    left = item.get(STEADY, 0) - 1
    if sold > 0 and fair:
        # 線を超えた荷が売れているターンは変えない（注文は持つ量までなので、足しすぎない）
        left = limit if _within_line(defs, config, good, item, offered) else left + 1
    if left > 0:
        item[STEADY] = left
    else:
        item.pop(STEADY, None)


# --- 島の市場 -------------------------------------------------------------------------


@dataclass
class HomeOrder:
    """商社が島の市場に出す注文。limit は買いなら運賃を含めて払える額、売りなら手元に残したい額
    （None は指値なし）。clearance はアウトレットに出す売り（持ちすぎの分の値下げ FX-64、狙う量が
    0 の荷の値下げ FX-20、1 単位に届かない端数 FX-111）。keeps は、指値なしでも今夜は傷まず、
    売れ残れば次のターンへ持ち越す売り（W-381）。"""

    facility: Facility
    good: str
    side: str
    qty: int
    limit: int | None
    plan: bool = False  # 計画経済の輸出の計画の分の買い（PL-62。配る順が国営施設と同じ）
    clearance: bool = False
    keeps: bool = False


def _dispose_price(config: GameConfig, item: dict[str, Any], price: int, held: int) -> int | None:
    """狙う量が 0 で売れ残り続ける荷の値下げの値段（trade.dispose。#25/119）。値下げを始めたときの
    島の値段を基準にする。値下げの段に届かなければ None。"""
    factor = None
    if held > 0 and not item.get("x") and not item.get("m"):
        for turns, value in config.get("trade.dispose"):
            if item.get("age", 0) >= turns:
                factor = value
    if factor is None:
        item.pop("dispose_ref", None)
        return None
    return max(1, round_money(item.setdefault("dispose_ref", price) * factor))


def home_orders(island: IslandState, defs: Defs, config: GameConfig, turn: int) -> list[HomeOrder]:
    """島の市場の段で、商社が出す注文（輸出する物を買う・輸入した物を売る）。止まっている商社は
    出さない（W-159）。"""
    traders = traders_of(island, config, turn)
    if not traders:
        return []
    found = prospects(island, defs, config)
    width = to_basis(config.get("market.band"))
    prices = island.economy.prices
    clearance = config.get("trade.clearance_turns")
    planned = is_planned(island)
    steady_on = steady_import(island, config)
    dropped = not_kept(island, defs, config)
    room_x = _export_cap_room(island, traders, clearance)
    # 商社ごとの (商社, 出す注文, 輸出に向けた買い, 扱える重さの残り)。注文の並びは商社ごとの
    # まま（売り・計画の分の買い・売れ残りの分の買い）
    per: list[tuple[Facility, list[HomeOrder], list[tuple[str, int, int, int]], list[int]]] = []
    for f in traders:
        out: list[HomeOrder] = []
        budget = capacity(config, f)  # 扱える重さの残り
        if (
            planned
        ):  # 輸出の荷より先に、1 段の財（燃料と主食）の輸入の見込みの重さを取り置く（FX-77）
            budget -= first_import_weight(island, defs, config, f)
        buys: list[tuple[str, int, int, int]] = []  # (財, 買う量, そのうち計画の分, 指値)
        for good, item in sorted(goods_of(f).items()):
            steady = steady_on and good not in dropped
            held = stock.total(f.stock, good)
            low, high = auction.band(prices.get(good, 1), width)
            cheap = None if planned else _dispose_price(config, item, prices.get(good, 1), held)
            banned = policy.export_banned(island, good)  # 輸出の上限が 0（W-348）
            # 輸出し直す分（FX-64）は港に置いて圏で売る。輸出しない財は島で売る
            reexport = 0 if banned else item.get(REEXPORT, 0)
            last = min(held, item.get(LEFTOVER, 0))
            spoiling = 0  # last のうち、今夜傷む分
            if last > 0:  # 向きが替わる前の荷の残り（FX-121）は、値段を問わず売り切る
                held -= last
                spoiling = min(last, stock.expiring(f.stock, good, turn, defs.goods))
                if spoiling > 0:
                    out.append(HomeOrder(f, good, "sell", spoiling, None))
                if last - spoiling > 0:
                    out.append(HomeOrder(f, good, "sell", last - spoiling, None, keeps=True))
                if held <= 0:
                    continue
            if cheap is not None and item.get("dir") != EXPORT:
                held -= min(held, reexport)
                if held > 0 and steady:  # 島の値段を引き下げない形（FX-111。W-381 と同じ）
                    price = prices.get(good, 1)
                    out.extend(_returned_orders(config, f, good, item, held, price, cheap))
                elif held > 0:  # ふだんの売り（値幅の下端まで）と、残りを値下げする売り
                    out.append(HomeOrder(f, good, "sell", held, low))
                    out.append(HomeOrder(f, good, "sell", held, min(low, cheap), clearance=True))
                continue
            if item.get("dir") == IMPORT:
                # 輸出の荷に替えた分（FX-64）は港に置いて圏で売る
                held -= min(held, reexport)
                if held <= 0:
                    continue
                expiring = stock.expiring(f.stock, good, turn, defs.goods) - spoiling
                expiring = min(expiring, held)
                if expiring:
                    out.append(HomeOrder(f, good, "sell", expiring, None))
                if held - expiring > 0:
                    if planned:  # 公定価格で売る（仕入れ値によらず）
                        out.append(HomeOrder(f, good, "sell", held - expiring, 0))
                        continue
                    parts = None  # いくつもの圏から買う財の、圏ごとの量（FX-108）
                    if SOURCES in item and second_bloc(config):
                        parts = split_import(
                            item,
                            item["m"],
                            lots.shipment(config, defs.goods, good),
                            lots.parcel(config, defs.goods, good) != lots.ANY,
                        )
                    floor = sell_floor(f, good, item, found.get(good), parts)
                    if (
                        steady
                        and item.get(UNSOLD, 0) < clearance
                        and _within_line(defs, config, good, item, held - expiring)
                    ):
                        # ふだんの在庫は、取り分を乗せた値を下限に売る（FX-111）
                        floor = _with_cut(config, floor)
                    limit = min(high, max(floor, low))
                    if steady and held - expiring < QUANTITY_SCALE:
                        # 1 単位に届かない端数は、ふだんの指値で売れ残れば、アウトレットで値段を
                        # 問わずに売り切る（FX-111。島の値段は動かさない）
                        cut = held - expiring, 1
                    else:
                        cut = _clearance_order(
                            config,
                            item,
                            found.get(good),
                            floor,
                            limit,
                            held - expiring,
                            views(island),
                        )
                    if cut is not None:
                        out.append(HomeOrder(f, good, "sell", cut[0], cut[1], clearance=True))
                    # 荷はみな、ふだんの指値でふだんの板寄せ（1回目）に出す。値下げの売りは、1回目で
                    # 売れ残った分のうち超えた分だけを2回目に出し直すもの（MK-41 と同じ）
                    out.append(HomeOrder(f, good, "sell", held - expiring, limit))
                continue
            if item.get("dir") == EXPORT and held > 0 and (item["age"] >= 2 * clearance or banned):
                # 圏で長く売れ残った輸出の荷は、島の市場に戻して売る（お金を寝かせないように）。
                # 輸出の上限を 0 にした財の荷も（W-348）
                if config.get("trade.returned_cargo_keeps"):  # 輸入の荷と同じ形で売る（W-381）
                    expiring = stock.expiring(f.stock, good, turn, defs.goods) - spoiling
                    expiring = min(held, expiring)
                    if expiring > 0:  # 今夜傷む分だけ指値なし
                        out.append(HomeOrder(f, good, "sell", expiring, None))
                    if held - expiring > 0 and planned:  # 公定価格で売る（仕入れ値によらず）
                        out.append(HomeOrder(f, good, "sell", held - expiring, None, keeps=True))
                    elif held - expiring > 0:
                        price = prices.get(good, 1)
                        out.extend(
                            _returned_orders(config, f, good, item, held - expiring, price, cheap)
                        )
                elif cheap is None:
                    out.append(HomeOrder(f, good, "sell", held, None))
                else:  # 狙う量が 0 で長く残る荷は値下げもする（アウトレットはふだんの指値が要る）
                    out.append(HomeOrder(f, good, "sell", held, low))
                    out.append(HomeOrder(f, good, "sell", held, min(low, cheap), clearance=True))
                continue
            p = found.get(good)
            if planned:  # 売れ残った物を公定価格で買って輸出する（値段の差によらず）
                if item.get("dir") != EXPORT or p is None or p.export_bloc is None:
                    continue
            elif item.get("dir") != EXPORT or item.get(LEFTOVER) or not exportable(p, low):
                continue  # 輸入に替わる前の財（FX-121）は、輸出の荷を買い足さない
            assert p is not None
            planned_x = item.get(PLAN_X, 0) if planned else 0
            room = capacity_units(defs, config, good, f)
            # 圏に出せない端（MK-53）は、狙う量から引かずに次の荷に足す
            held_x = lots.parcel(config, defs.goods, good).fit(item["held"][0])
            want = min(item["x"] + planned_x, room) - held_x
            if want <= 0:
                continue
            # 計画経済は値幅の上端（公定価格）に運賃の上限を足した額まで払う
            limit = (
                high + part(high, to_basis(config.get("freight.max_rate")))
                if planned
                else p.export_limit
            )
            buys.append((good, want, min(want, planned_x), limit))
        per.append((f, out, buys, [budget]))
    # 輸出の計画の分（PL-62）と売れ残りの分は、配る順が違うので別の注文にする（FX-77）。扱える
    # 重さは計画の分に先に充てる（財の名前の順で先の売れ残りの荷に取られないように）
    # 輸出の上限（W-348）のある財は、島全体の手元の輸出の荷と買う量の合計を上限までにする
    # （room_x）。全部の商社の計画の分を先に、売れ残りの分を後に、それぞれ商社の順に配る（1 社ずつ
    # 両方を配ると、前の商社の売れ残りの分が後の商社の計画の分より先に上限を使った。ネオンの見直し
    # #9575 の 2）
    rests: list[list[tuple[str, int, int]]] = []
    for f, out, buys, budget in per:
        rest: list[tuple[str, int, int]] = []
        for good, want, plan_qty, limit in buys:
            unit = unit_weight(defs, good)
            if good in room_x:
                plan_qty = min(plan_qty, room_x[good])
            if unit > 0:
                plan_qty = min(plan_qty, max(0, budget[0]) * QUANTITY_SCALE // unit)
            if plan_qty > 0:
                out.append(HomeOrder(f, good, "buy", plan_qty, limit, plan=True))
                budget[0] -= plan_qty * unit // QUANTITY_SCALE
                if good in room_x:
                    room_x[good] -= plan_qty
            rest.append((good, want - plan_qty, limit))
        rests.append(rest)
    for (f, out, _, budget), rest in zip(per, rests, strict=True):
        for good, qty, limit in rest:
            unit = unit_weight(defs, good)
            if good in room_x:
                qty = min(qty, room_x[good])
            if unit > 0:
                qty = min(qty, max(0, budget[0]) * QUANTITY_SCALE // unit)
            if qty > 0:
                out.append(HomeOrder(f, good, "buy", qty, limit))
                budget[0] -= qty * unit // QUANTITY_SCALE
                if good in room_x:
                    room_x[good] -= qty
    out = [o for _, mine, _, _ in per for o in mine]
    # 輸出の計画の分（PL-62）を先に出す: 市場の段は注文の順に商社のお金を取り置くので、後に回すと
    # 売れ残りの輸出の買いにお金を先に取られ、計画の分を買えなかった
    return sorted(out, key=lambda o: not o.plan)


def _export_cap_room(
    island: IslandState, traders: list[Facility], clearance: int
) -> dict[str, int]:
    """輸出の上限（W-348・FS-31）のある財ごとの、島の市場で輸出に向けて買える量の残り: 上限 −
    動いている商社の手元の輸出の荷（島の市場に戻す長く売れ残った荷を除く）と輸出し直す荷
    （FX-64）。0 を下回れば 0。"""
    caps = island.policy.export_caps
    if not caps:
        return {}
    room = dict(caps)
    for f in traders:
        for good, item in goods_of(f).items():
            if good not in room:
                continue
            held = stock.total(f.stock, good)
            if item.get("dir") == EXPORT and item.get("age", 0) < 2 * clearance:
                room[good] -= held
            elif item.get("dir") == IMPORT:
                room[good] -= min(held, item.get(REEXPORT, 0))
    return {good: max(0, value) for good, value in room.items()}


def first_import_weight(island: IslandState, defs: Defs, config: GameConfig, f: Facility) -> int:
    """商社が輸入している 1 段の財（外貨を使う順の 1。燃料と主食。FX-76）の、狙う量の残りの重さ
    （1000 分の 1 トン）。計画経済の島で輸出の荷より先に取り置く（FX-77。重くて安い鉄鉱石や石の
    輸出で扱える重さが埋まり、石炭が入らなくならないように）。外貨の圏の分は、商社の持つ外貨で
    買える量まで（買えない分の重さを取り置いて、外貨を稼ぐ輸出の荷を締め出さない）。国庫直轄の商社の
    外貨は、貿易の分を分けて持つとき（FX-115）だけ数える。"""
    entity = fx_entity(config, f)
    if entity == ledger.GOV:  # 分けないときは今までどおり、契約の分も混ざった政府の外貨は見ない
        entity = facility_entity(f.id)
    money: dict[int, int] = {}  # 通貨 → 残りの持ち高（同じ通貨の財で順に使う）
    total = 0
    for good, item in sorted(goods_of(f).items()):
        if item.get("dir") != IMPORT or fx_priority(defs, good) != 1:
            continue
        want = plan_flow(config, item)
        if want <= 0:
            continue
        view = view_for(island, item.get("bm")) or {}
        currency = view.get("currency")
        price = view.get("prices", {}).get(good, 0)
        if currency is not None and currency != island.id and price > 0:
            if currency not in money:
                money[currency] = fxmoney.holding(island, entity, currency)
            want = min(want, money[currency] * QUANTITY_SCALE // price)
            money[currency] -= money_of(price, want)
        if want > 0:
            total += want * unit_weight(defs, good) // QUANTITY_SCALE
    return total


def sell_floor(
    f: Facility,
    good: str,
    item: dict[str, Any],
    p: Prospect | None,
    parts: Mapping[int, int] | None = None,
) -> int:
    """輸入した荷を島で売る指値の下限（FX-63。低価法）: 帳簿の値（手元と運ぶ途中の荷の平均の仕入れ
    値）と、仕入れ直しの値の安い方。仕入れ直しの値は、買う圏（item["bm"]）で前のターンに約定して
    いればその値を荷ごとに残し、約定がない（買う圏がなくなったときも）ければ残した最後の値を使う。
    一度も値がなければ帳簿の値。いくつもの圏から買う財（parts は 圏 → 量。FX-108）は、圏ごとの値を
    量で平均する。
    封鎖・禁輸で仕入れ直せない財（買う圏のどれからも）と、港か圏がない島は帳簿の値（残した値も
    使わない）。"""
    book = unit_cost(f, good)
    if parts is None:
        parts = {} if item.get("bm") is None else {item["bm"]: 1}
    # 港も圏もない・封鎖・禁輸
    if p is None or (parts and not any(_can_restock(p, b) for b in parts)):
        item.pop("restock", None)
    else:
        known = [(max(1, qty), p.restock[b]) for b, qty in parts.items() if b in p.restock]
        if known:
            item["restock"] = sum(q * v for q, v in known) // sum(q for q, _ in known)
    restock = item.get("restock")
    if restock is None or restock <= 0:
        return book
    return min(book, restock) if book > 0 else restock


def _can_restock(p: Prospect, bloc: int) -> bool:
    """封鎖・禁輸で止まっていないか（圏で約定がなかっただけなら残した値を使う）。"""
    return bloc not in p.no_restock


def _clearance_order(
    config: GameConfig,
    item: dict[str, Any],
    p: Prospect | None,
    floor: int,
    limit: int,
    offer: int,
    members: Mapping[str, Any],
) -> tuple[int, int] | None:
    """持ちすぎの分の値下げの売り（FX-64）: (量, 指値)。出さなければ None。members は島の入って
    いる圏（views）。

    手元の荷が持ちすぎの線を超えたまま trade.clearance_turns 続いた（record_home_sales が数える）
    ら、線を超えた分を出す。指値はふだんの指値 limit（下限 floor。値幅の下端の方が高ければ下端）
    から始め、売れ残るターンごとに market.band ずつ下げ、「floor × market.clearance_floor」と輸出し
    直して手元に残る値（輸出し直す圏の Prospect.resale。輸出補助なし）の高い方で止める。"""
    state = item.get(OUTLET)
    if not state or state["turns"] < config.get("trade.clearance_turns"):
        return None
    qty = offer - state["line"]
    if qty <= 0:
        return None
    if "start" not in state:
        state["start"] = limit
        state["steps"] = 0
    stop = round_money(floor * config.get("market.clearance_floor"))
    bloc = resale_bloc(item, members)
    if p is not None and bloc is not None:
        stop = max(stop, p.resale.get(bloc, 0))
    price = round_money(state["start"] * (1 - config.get("market.band")) ** state["steps"])
    state["stop"] = stop
    return qty, max(1, stop, min(limit, price))


def _returned_orders(
    config: GameConfig,
    f: Facility,
    good: str,
    item: dict[str, Any],
    qty: int,
    price: int,
    cheap: int | None,
) -> list[HomeOrder]:
    """島の市場に戻した輸出の荷のうち、次のターンへ持ち越せる分の売り（FX-20。台帳 W-381。計画経済の
    島を除く）。輸入した荷（FX-63・FX-64）と同じ形にして、島の値段を引き下げないようにする。
    trade.steady_import が入なら、狙う量が 0 のまま長く残った輸入の荷も、この形で売る（FX-111）。

    ふだんの売りの指値は、仕入れ値と今の島の値段（仕入れ直しの値に当たる）の安い方（値幅の下端の方が
    高ければ下端）。前は指値なしか値幅の下端だったので、島の買い手より荷が多いと、値段が売り切れるまで
    毎ターン値幅ずつ下がり、売り切れた後は、作り手の指値に届くまで取引が止まった（公開世界の島 10 の
    銅で、14 ターンに 16,000 両から 4,462 両へ）。

    売れ残りが trade.clearance_turns ターン続いたら（record_home_sales が数える）、全部を
    アウトレットにも出す（_clearance_order。圏で売れなかった荷は輸出し直さないので、止まりは下限の
    market.clearance_floor 倍だけ）。狙う量が 0 のまま長く残った荷は、trade.dispose の値段 cheap
    まで下げる。"""
    low, _ = auction.band(price, to_basis(config.get("market.band")))
    book = unit_cost(f, good)
    floor = min(book, price) if book > 0 else price
    limit = max(floor, low)
    orders = [HomeOrder(f, good, "sell", qty, limit)]
    cut = _clearance_order(config, item, None, floor, limit, qty, {})
    if cut is not None or cheap is not None:
        outlet = min(value for value in (limit, cut and cut[1], cheap) if value is not None)
        orders.append(HomeOrder(f, good, "sell", qty, outlet, clearance=True))
    return orders


def record_home_sales(
    island: IslandState,
    defs: Defs,
    config: GameConfig,
    f: Facility,
    good: str,
    sales: tuple[int, int, int, int],
) -> None:
    """市場の段の後に、輸入した荷の売れ残りを数える（FX-64）。sales は (ふだんの指値で出した量,
    売れた量, 値下げで出した量, 売れた量)。傷みかけの指値なしの売りと、市場の段の後に着く荷は
    数えない。

    売れ残り（ふだんの指値で出して、どちらの板寄せでも売れなかった量）が持ちすぎの線（狙う量 ×
    market.inventory_turns × market.clearance_ratio。値下げを始めた後は始めたときの線）を超えて
    いれば数え、超えていなければ値下げをやめる。値下げで出した分が売れ残れば値下げの段を1つ進め、止まりの
    値で売れ残ったターンが trade.clearance_turns の 2 倍になれば、超えた分を輸出の荷に替える。
    clearance_ratio が 0 か計画経済の島なら値下げしない。

    trade.steady_import が入なら、取り分なしの下限でも売れない荷は、線を 0 にして全部をすぐ値下げに
    回す（_stuck_at_floor。FX-111）。

    trade.returned_cargo_keeps が入なら、島の市場に戻した輸出の荷（FX-20。W-381）も同じに数える。
    線は 0（島で売るために持つ荷ではないので、売れ残りの全部を値下げに回す）。もともと輸出の荷
    なので、輸出の荷に替える所は通らない。"""
    item = goods_of(f).get(good)
    if item is None:
        return
    offered, sold, cut_offered, cut_sold = sales
    returned = item.get("dir") == EXPORT and bool(config.get("trade.returned_cargo_keeps"))
    if item.get("dir") != IMPORT and not returned:
        return
    if returned and offered <= 0:  # 島に戻していない（圏で売れ始めた）
        item.pop(OUTLET, None)
        return
    if not returned:
        _note_steady(island, defs, config, f, good, item, offered, sold)
    ratio = config.get("market.clearance_ratio")
    state = item.get(OUTLET)
    if not ratio or is_planned(island):
        item.pop(OUTLET, None)
        return
    line = _clearance_line(defs, config, good, item)
    if returned and state is None:
        line = 0
    if _stuck_at_floor(island, config, item) and line > 0:
        # 取り分を捨てた下限でも売れない荷は、線の中でも全部を持ちすぎとみて、すぐ値下げに回す
        # （FX-111。線の中の荷は値下げしないので、買い手の値に届かないまま 1 年以上取引が止まった）
        # もう値下げを始めている荷は、始めた値と段をそのまま続ける（値が一度戻らないように）
        line = 0
        state = item.setdefault(OUTLET, {"turns": 0})
        state["line"] = 0
        state["turns"] = max(state["turns"], config.get("trade.clearance_turns") - 1)
    left = offered - sold - cut_sold
    if left <= line:
        item.pop(OUTLET, None)
        return
    if state is None:
        state = item[OUTLET] = {"turns": 0, "line": line}
    state["turns"] += 1
    if cut_offered > 0 and cut_sold < cut_offered and "start" in state:
        price = round_money(state["start"] * (1 - config.get("market.band")) ** state["steps"])
        if price <= state.get("stop", 0):  # 止まりの値で売れ残った
            state["stuck"] = state.get("stuck", 0) + 1
        else:
            state["steps"] += 1
    if state.get("stuck", 0) >= 2 * config.get("trade.clearance_turns") and not returned:
        bloc = resale_bloc(item, views(island))
        # 輸出し直す圏がないか、輸出の上限が 0（W-348）: 止まりの値で売りに出し続ける
        if bloc is None or policy.export_banned(island, good):
            return
        item[REEXPORT] = item.get(REEXPORT, 0) + left - line
        item[REEXPORT_BLOC] = bloc
        item[REEXPORT_AGE] = 0
        item.pop(OUTLET, None)


def resale_bloc(item: dict[str, Any], members: Mapping[str, Any]) -> int | None:
    """持ちすぎの分を輸出し直す圏（FX-64）: 島の入っている圏（members。views の圏）のうち、輸出し
    直している圏、なければ荷を買う圏、なければ輸出の見込みの一番よい圏。圏の外から買う道（W-324）の
    荷を買う圏と、抜けた圏は選ばない（圏の外の島は圏の市場で買うだけで売らない。W-388）。"""
    for key in (REEXPORT_BLOC, "bm", "bx"):
        if item.get(key) is not None and str(item[key]) in members:
            return item[key]
    return None


def keep_reexport(
    config: GameConfig,
    item: dict[str, Any],
    sold: int,
    held: int,
    members: Mapping[str, Any],
    parcel: lots.Parcel = lots.ANY,
) -> None:
    """輸出し直す荷の見直し（貿易の段の終わり）: 荷がなくなれば外す。輸出し直している圏を島が抜けて
    いれば、入っている圏（members）に替えて、圏で売れなかったターン数を数え直す（W-388）。替える圏が
    ないか、圏で trade.clearance_turns の 2 倍のターン 1 つも売れなければ、島の市場に戻す（輸出の
    荷が島に戻る決まりと同じ。荷が島でも圏でも売れないまま残らないように）。圏に出せない端（1 口
    parcel に満たない量。MK-53）だけになったときも外して、島の市場に戻す。"""
    if not item.get(REEXPORT):
        return
    bloc = member_resale_bloc(item, members)
    moved = bloc != item.get(REEXPORT_BLOC)
    item[REEXPORT] = min(item[REEXPORT], held)
    item[REEXPORT_BLOC] = bloc
    item[REEXPORT_AGE] = 0 if sold > 0 or moved else item.get(REEXPORT_AGE, 0) + 1
    unsold = item[REEXPORT_AGE] >= 2 * config.get("trade.clearance_turns")
    if parcel.fit(item[REEXPORT]) <= 0 or bloc is None or unsold:
        for key in REEXPORT_KEYS:
            item.pop(key, None)


def true_shortage(island: IslandState, record: MarketRecord | None) -> int:
    """島の市場の本当の品不足（FX-65）: 約定の値段以上を付けたのに買えなかった量（市場の段の
    TRUE_SHORT）。市場の段の記録がなければ、買いたい量 − 約定した量。発電所の燃料の備えの買いで、
    今の値段で買えなかった分も足す（FM-97。切なら 0）。"""
    if record is None:
        return 0
    reserves = power_fuel.reserve_short(island, record.good)
    found = island.scratch.get(TRUE_SHORT)
    if found is None:
        return max(0, record.demand - record.volume) + reserves
    return max(0, found.get(record.good, 0)) + reserves


def bought_home(f: Facility, good: str, qty: int, cost: int) -> None:
    """島の市場で輸出する物を買った（仕入れ値に足す）。"""
    item = entry(f, good)
    item["held"][0] += qty
    item["held"][1] += cost
    record = state_of(f).setdefault("turn", {})
    record["spent"] = record.get("spent", 0) + cost


def sold_home(f: Facility, good: str, qty: int) -> int:
    """島の市場で輸入した物を売った。売った分の仕入れ値を返す。"""
    item = entry(f, good)
    cost = take_cost(item, qty)
    sold = state_of(f).setdefault("turn", {}).setdefault("sold", {})
    sold[good] = sold.get(good, 0) + qty
    return cost


def take_cost(item: dict[str, Any], qty: int) -> int:
    """持っている量から qty を減らし、その分の仕入れ値（平均で）を返す。"""
    held = item["held"]
    if held[0] <= 0:
        return 0
    take = min(qty, held[0])
    cost = held[1] * take // held[0]
    held[0] -= take
    held[1] = held[1] - cost if held[0] > 0 else 0
    return cost


def add_cost(f: Facility, good: str, amount: int) -> None:
    """持っている荷の仕入れ値に、運賃や使用料を足す。"""
    if amount > 0:
        entry(f, good)["held"][1] += amount


def unit_cost(f: Facility, good: str) -> int:
    """持っている荷の 1 単位あたりの仕入れ値。"""
    qty, value = entry(f, good)["held"]
    return value * QUANTITY_SCALE // qty if qty > 0 else 0


# island.scratch: 市場の段の前の、商社ごとの荷の仕入れ値の合計（施設の番号 → 額。FX-106）
CARGO_OPENING = "trader_cargo_opening"
# island.scratch: このターンに、売れ残りの処分（値下げの売りと廃棄）で出た損（施設の番号 → 額。
# FX-106）
CARGO_DISPOSED = "trader_cargo_disposed"


def cargo_book(f: Facility) -> int:
    """持っている荷（運ぶ途中を含む）の仕入れ値の合計。無くなったのにまだ held から外していない
    分は、平均の仕入れ値で除く（_forget_lost と同じ数え方。ここでは記録を書き換えない）。"""
    total = 0
    for good, item in f.economy.get("trade", {}).get("goods", {}).items():
        qty, value = item.get("held", (0, 0))
        left = stock.total(f.stock, good) + item.get("transit", 0)
        total += value - value * (qty - left) // qty if qty > left else value
    return total


def cargo_at_cost(config: GameConfig) -> bool:
    """商社の荷を買った値段で数えるか（FX-106。GDP の分か損益の分のどちらかが入）。"""
    return any(config.get("trade.cargo_at_cost").values())


def open_cargo_book(island: IslandState, config: GameConfig) -> None:
    """市場の段の初めに、商社ごとの荷の仕入れ値の合計を覚える（決算の段が cargo_changes で増減を
    数える。FX-106。GDP の分も損益の分も切なら覚えない）。"""
    if cargo_at_cost(config):
        drop_lost_cargo(island, config)
        island.scratch[CARGO_OPENING] = {
            f.id: cargo_book(f) for f in island.facilities if is_trader(config, f)
        }


def drop_lost_cargo(island: IslandState, config: GameConfig) -> None:
    """荷下ろしの前に、沈んだ荷と、占領軍や反乱軍に取り立てられた荷を、仕入れ値の記録から外す
    （FX-106。GDP の分も損益の分も切なら、前のまま貿易の段の終わりの update_targets で外す）。

    後で外すと、同じ月に着いた便の使用料と関税や、新しく買った荷の代金の一部が、平均に混じって
    無くなった荷の損に入る。update_targets は止まっている商社と差し押さえられた商社の記録を
    見直さないので、ここでは全部の商社を見る（2026-12-22 のネオンの見直し #9717）。

    量のない荷に残った額も消す。残すと、次に同じ品を買った月に在庫の増えとして戻る（#9729）。
    切の間に付いた額が残っている世界を途中で入にする月もあるので、市場の段の初めにも呼ぶ。"""
    if cargo_at_cost(config):
        for f in island.facilities:
            if is_trader(config, f):
                _forget_lost(f)
                for item in goods_of(f).values():
                    if item["held"][0] <= 0:
                        item["held"][1] = 0


def note_disposal(
    island: IslandState,
    config: GameConfig,
    f: Facility,
    good: str,
    cost: int,
    received: int | None = None,
) -> None:
    """売れ残りの処分（FX-20）で出た損を覚える。GDP からは引かない分（cargo_changes。FX-106。GDP の
    分も損益の分も切なら覚えない）。廃棄した荷（received が None）は、仕入れ値 cost の全部。売れた
    荷は、値下げの段（trade.dispose）に入った荷だけ、受け取った額 received が cost に足りない分。
    ふだんの売りで仕入れ値を割った分は覚えない。"""
    if not cargo_at_cost(config):
        return
    if received is not None and (
        is_planned(island) or entry(f, good).get("dispose_ref") is None or received >= cost
    ):
        return
    lost = island.scratch.setdefault(CARGO_DISPOSED, {})
    lost[f.id] = lost.get(f.id, 0) + cost - (received or 0)


def cargo_changes(island: IslandState, config: GameConfig, disposed: bool = True) -> dict[int, int]:
    """商社ごとの、このターンの荷の仕入れ値の増減（施設の番号 → 額。FX-106）。市場の段で覚えて
    いなければ空。

    disposed=False なら、売れ残りの処分で出た損（note_disposal）を引かない。GDP はこちらで数える:
    処分の荷のその月の値打ちは、処分で受け取った額（廃棄なら 0）と見る。買った値段との差は、売れ
    残っている間に無くなった値打ちで、その月の生産が減った分ではない。損益では、その月の損にする。"""
    opening = island.scratch.get(CARGO_OPENING)
    if opening is None:
        return {}
    kept = {} if disposed else island.scratch.get(CARGO_DISPOSED, {})
    return {
        f.id: cargo_book(f) - opening.get(f.id, 0) + kept.get(f.id, 0)
        for f in island.facilities
        if is_trader(config, f)
    }


def cargo_gain(island: IslandState, config: GameConfig, f: Facility) -> int:
    """決算の段で商社 f の損益に入る、このターンの荷の増減（決算の前に法人税を見込むのに使う。
    FX-127）。入れないと、荷を買い足した月は仕入れの全部が損に、売り減らした月は売上の全部が
    もうけに見える。"""
    if config.get("trade.cargo_at_cost.profit"):
        return cargo_changes(island, config).get(f.id, 0)
    return books.inventory_changes(island, island.economy.prices).get(f.id, 0)


# --- 狙う量と向き ------------------------------------------------------------------


def update_targets(
    island: IslandState,
    defs: Defs,
    config: GameConfig,
    bloc_unmet: dict[tuple[int, str], int],
    bloc_sellers: dict[tuple[int, str], int],
    turn: int | None = None,
) -> None:
    """貿易の段の終わりに、商社ごと・財ごとの向きと狙う量を見直す。

    bloc_unmet は (圏, 財) ごとの圏の買えなかった量、bloc_sellers は (圏, 財) ごとの売りに出した商社
    の数。このターンに圏で売った量（輸出）と島の市場で売った量（輸入）は、商社の
    state_of(f)["turn"]。止まっている商社（turn を渡したとき）は、扱った量の記録だけ残して狙う量は
    見直さない（注文を出していないので、売れなかった分で狙う量を下げない。W-159）。管財人が運ぶ途中の
    荷を待って畳む商社（FM-83）も見直さず、狙う量は 0 のまま（足りない分を分ける商社にも数えない）。
    """
    traders = traders_of(island, config)
    working = {f.id for f in traders_of(island, config, turn) if not awaiting_cargo(f)}
    if not traders:
        return
    found = prospects(island, defs, config)
    speed = config.get("trade.target_speed")
    records = {m.good: m for m in island.markets}
    importers: dict[str, int] = {}
    for f in traders:  # 足りない分は動いている商社で分ける（荷が余っている商社は除く。FX-65）
        if f.id not in working:
            continue
        for good, item in goods_of(f).items():
            if item.get("dir") == IMPORT and not surplus(item):
                importers[good] = importers.get(good, 0) + 1
    planned = is_planned(island)
    capped = planned and config.get("trade.planned_import_cap")
    # 島に買い手のいない輸入の荷を全部輸出し直す（FX-105。計画経済の島は替えない）。輸出し直す圏は
    # 島の入っている圏だけ（#9659）
    unsold_on = not planned and bool(config.get("trade.reexport_unsold_imports"))
    leftover_on = not planned and bool(config.get("trade.clear_leftover_cargo"))  # FX-121
    steady_on = steady_import(island, config)
    dropped = not_kept(island, defs, config)
    members = views(island)
    offtake_on = not planned and bool(config.get("trade.offtake.enabled"))
    delivered = island.scratch.get(OFFTAKE_DELIVERED, {})
    exporters: dict[str, int] = {}
    for f in traders:
        if f.id not in working:
            continue
        for good, item in goods_of(f).items():
            if item.get("dir") == EXPORT:
                exporters[good] = exporters.get(good, 0) + 1
    now = turn  # 下の turn は商社のこのターンの記録（dict）に書き換わるので、ターン番号を取っておく
    changing: dict[str, list[tuple[Facility, dict[str, Any]]]] = {}  # 向きの替わる財の荷（FX-121）
    for f in traders:
        for item in goods_of(f).values():
            item.pop(LEFTOVER, None)  # 前のターンに決めた量。向きの替わる財は、終わりに決め直す
        turn = state_of(f).pop("turn", {})
        sold_bloc = turn.get("exported", {})
        sold_home_ = turn.get("sold", {})
        _keep_history(config, f, turn)
        _forget_lost(f)
        if f.id not in working:
            continue
        for good in tradable_goods(defs):
            p = found.get(good)
            home = home_price(island, config, good)
            record = records.get(good)
            # 島の買いたい量（発電所の燃料の備えの買いも足す。FM-97）
            wanted = 0 if record is None else power_fuel.wanted(island, record)
            supply, left_over = home_supply(island, record)
            supply += delivered.get(good, 0)  # 引き取り契約で受け取った分（W-307）
            # 計画経済の島は、売れ残った物を値段によらず輸出する。公定価格は圏の値段より高いことが
            # 多く、値段で見ると初めて扱う物を輸出できず、国内に買い手のない物（ボーキサイトと
            # アルミ）を作る施設が動かなかった（フェーズ3-4）
            unsold = planned and p is not None and p.export_bloc is not None and left_over > 0
            # 計画経済は、圏の値段が上限と同じときも買える（W-329）。
            viable_import = p is not None and p.import_bloc is not None if capped else importable(p)
            if steady_on:  # 当てない財は、続ける印が残っていても、始めるときと同じに見る
                own = None if good in dropped else goods_of(f).get(good)
                viable_import = _keeps_importing(p, own)
            # このターンの貿易の段で輸入の注文を出せた財は、前の圏の様子（値段）が上限を超えていても
            # 止めない（固定価格が下がった直後など、今の注文の方が新しい）
            tried = goods_of(f).get(good, {}).get(IMPORT_TRY) or [None, 0]
            price_blocked = (
                capped
                and p is not None
                and p.import_price_capped
                and not viable_import
                and plan_unmet(island, config, record) > 0
                and not (now is not None and tried[0] == now and tried[1] > 0)
            )
            if (
                good not in goods_of(f)
                and not unsold
                and not exportable(p, home)
                and not viable_import
                and not price_blocked
            ):
                continue
            item = entry(f, good)
            cap = capacity_units(defs, config, good, f)
            probe = round_money(cap * PROBE)
            held = item["held"][0]
            parcel = lots.parcel(config, defs.goods, good)
            # 島で買い手のいない物は輸入せず、島の売り手が売りに出していない物は輸出しない（海外の
            # 商人の売れ残りや、商社が輸入した物を輸出し直さない）
            can_export = exportable(p, home) and supply > 0
            can_import = viable_import and record is not None and wanted > 0
            if planned:  # 計画経済: 行列のある物を輸入し、島の売り手の売れ残った物を輸出する
                can_export = unsold
                # 商社自身の輸出の買いは除く（PL-62）
                queue = plan_unmet(island, config, record) > 0
                if not queue and plan_hold_on(config):
                    # 着いた荷で行列が消えた月も、島の売り手に売れ残りがなく、輸入の荷が売れていれば
                    # 続ける（FX-123。持つ量を 0 に戻すと、荷が切れて行列ができてから頼み直す）
                    queue = left_over <= 0 and sold_home_.get(good, 0) > 0
                can_import = p is not None and p.import_bloc is not None and queue
            direction = item.get("dir")
            # 荷が残っている間は向きを変えない（売り切ってから）。輸出の荷の、圏に出せない端
            # （MK-53）だけなら、引き合う向きがあれば変える
            tail = direction == EXPORT and parcel.fit(held) <= 0
            if held <= 0 or (tail and (can_import or can_export)):
                if can_import and can_export:
                    assert p is not None
                    # 輸入する圏の決済通貨の手持ちも稼ぎもないときは、先に輸出して稼ぐ（W-273）
                    better = planned or (
                        p.import_payable and _import_margin(p) > _export_margin(p, home)
                    )
                    direction = IMPORT if better else EXPORT
                elif can_import:
                    direction = IMPORT
                elif can_export:
                    direction = EXPORT
                else:
                    direction = None
            if direction != EXPORT and item.get("dir") == EXPORT:
                item.pop(OUTLET, None)  # 島に戻した荷の値下げの数え（W-381）を持ち越さない
            item["dir"] = direction
            if item.get(REEXPORT_TURN) and can_import and not can_export:
                # 向きを替えるつもりの荷（FX-121）は、輸入だけがまた引き合えば島の売りに戻す
                for key in REEXPORT_KEYS:
                    item.pop(key, None)
            if direction != IMPORT or not steady_on or good in dropped:
                item.pop(STEADY, None)
                item.pop(UNSOLD, None)
                item.pop(SALES, None)
            if price_blocked and direction != EXPORT:
                item["why"] = WHY_PRICE
            elif (
                planned and item.get("why") == WHY_PRICE and item.get(IMPORT_TRY, [None])[0] != now
            ):
                item.pop("why")
            if p is not None:
                item["bx"], item["bm"] = p.export_bloc, p.import_bloc
            want_x = want_m = uncapped = 0
            # 輸出の上限（W-348）は、輸出する商社で分けた分を狙う量の天井にする（上限を置いたら
            # すぐ下げ、0 へ落とす目安の 1% もこの天井で見る。全力の 1% のままだと、上限の小さな
            # 財が 1 ターン引き合わないだけで狙う量が 0 に落ち、立ち上げ直しに 10 ターンかかった）
            cap_x = policy.export_cap(island, good)
            xcap = cap
            if cap_x is not None:
                split = cap_x // max(1, exporters.get(good, 1))
                if cap_x > 0:  # 小さな上限を輸出する商社で分けて 0 に切り捨てない（#9575 の補足）
                    split = max(1, split)
                xcap = min(cap, split)
            if direction == EXPORT and can_export:
                assert p is not None
                key = (p.export_bloc, good)
                share = bloc_unmet.get(key, 0) // max(1, bloc_sellers.get(key, 0))
                sold_x, left = sold_bloc.get(good, 0), stock.total(f.stock, good)
                waits = left > 0 and parcel.fit(left) <= 0
                if waits and now is not None and supply < parcel.least:
                    # 島の売り手の量が 1 口に満たず、端が次の貿易の段の前に傷む（次のターンの市場の
                    # 段の終わりに捨てる）なら、待っても 1 口にならない。島に売り手がいるのに端しか
                    # 買えなかったターンは、海外に売れなかったのではないので、狙う量を下げない
                    waits = stock.expiring(f.stock, good, now + 1, defs.goods) <= 0
                if waits and item.get("why") == WHY_BUYERS and sold_x <= 0:
                    # 売りに出していても売れなかった端（圏の買いが足りないか、指値が高い）: 少し
                    # 待ち（小さな買い手も、1 口たまるまで注文を出さない）、続くなら売れ残りとみて
                    # 狙う量を下げる
                    waits = item["age"] < config.get("trade.clearance_turns")
                sold = sold_x  # 次は多めに狙うかを見る、売れた量
                if waits:
                    # 圏に出せない端（MK-53）だけが残った: 売り切ったとみて、端も売れた量に入れる。
                    # 1 口たまるのを待っているターンは、狙う量を下げない（売りに出していれば全部
                    # 売れた端なので、次は多めに狙うのも切と同じ）
                    if sold_x <= 0 and item.get("why") == WHY_LOT:
                        sold = left
                    sold_x = sold_x + left if sold_x > 0 else item["x"]
                    left = 0
                want_x = sold_x + share
                if _probing(item["x"], sold, left):
                    want_x = max(want_x, item["x"] + probe)
                uncapped = want_x
                want_x = min(want_x, supply)
                if planned:  # 圏で売れる量まで。売れ残りを輸出する商社で分けた分を超えない
                    # 圏で売れた量のうち輸出の計画の分（PL-62）は、売れ残りの狙う量に入れない
                    sold_unsold = max(0, sold_x - item.get(PLAN_X, 0))
                    plan_x = sold_unsold + left_over // max(1, exporters.get(good, 1))
                    want_x = min(want_x, plan_x)
            frozen = False
            if direction == IMPORT and can_import and not planned and surplus(item):
                # 荷が持ちすぎの線を超えている間は、狙う量を据え置く（下げも積み増しもしない。
                # FX-65。売れ残りを品不足と読んで借りてまで積み増さず、売り切ってから 1 割ずつ
                # 立ち上げ直して振れもしない）
                frozen = True
            elif direction == IMPORT and can_import:
                assert record is not None
                if planned:  # 商社自身の輸出の買いの届かない分は除く（PL-62）
                    unmet = plan_unmet(island, config, record)
                else:
                    # 足りない量は、約定の値段以上を付けたのに買えなかった量（本当の品不足。FX-65。
                    # 自分の売りの指値が高くて買われなかった分を品不足に数えない）
                    unmet = true_shortage(island, record)
                share = unmet // max(1, importers.get(good, 1))
                want_m = sold_home_.get(good, 0) + share
                left = stock.total(f.stock, good) + item["transit"]
                if _probing(item["m"], sold_home_.get(good, 0), left):
                    want_m = max(want_m, item["m"] + probe)
                want_m = min(want_m, wanted)
                # 島の値段が輸入の原価より高くても、買いたい量より多めには入れない（前は売りを
                # 増やして値段を下げるため多めに狙ったが、売り値の下限を仕入れ直しの値にした
                # （FX-63）ので、売りが余れば商社の指値が値幅ずつ下がる。多めに入れると、島の製油所
                # の燃料が売れ残る島で燃料を買いたい量の 8 倍まで積み、燃料の値段が崩れて製油所が
                # 原油を買えず取引が止まった。2026-11-13 の 5〜7 回目の full と調べ 4。FX-66）
            item["x"] = _approach(item["x"], min(xcap, want_x), speed, xcap)
            if offtake_on:  # 頭打ちにする前の狙う量と圏で売れた量（W-307。引き取り契約の量）
                goal = uncapped if direction == EXPORT and can_export else 0
                item[UNCAPPED_X] = _approach(
                    item.get(UNCAPPED_X, item["x"]), min(xcap, goal), speed, xcap
                )
                item[EXPORTED] = sold_bloc.get(good, 0)
            if not frozen:
                item["m"] = _approach(item["m"], min(cap, want_m), speed, cap)
            usual = 0  # 直近に売れた量の平均（FX-111。切なら 0）
            # 続ける印が切れて、取り分なしでも仕入れ直しの引き合わない財は、前のとおり狙う量を下げる
            if (
                steady_on
                and direction == IMPORT
                and (viable_import or _pays_back(island, defs, config, p, good))
            ):
                usual = _keep_flow(defs, config, good, item, cap)
            # 輸入の荷の持つ量（FX-66）: 狙う量 ×（注文してから島で売れるまで ＋ 在庫の目安）。
            # 引き合わなくなったらすぐ 0。売れている財は、買い手の在庫が満ちて買いが途切れたターンも
            # 0 にしない（FX-111）
            if direction == IMPORT and (can_import or frozen or (viable_import and usual > 0)):
                turns = holding_turns(island, defs, config, item, good)
                # 流れる分は、狙う量と島の買いたい量の少ない方（買いたい量より多い分は何ターン分も
                # 持たない。持つ量が島の買いたい量の 8 倍を超え、荷がまとめて着いて値段が崩れた）。
                # 買いたい量が減ったターンも、直近に売れた量の平均までは持つ（FX-111）
                flow = item["m"] if record is None else min(item["m"], max(wanted, usual))
                item["hold"] = round_money(flow * turns)
            elif direction == IMPORT:
                item["hold"] = 0
            else:
                item.pop("hold", None)
            if policy.export_banned(island, good):  # 輸出しない財は輸出し直さない（W-348）
                for key in REEXPORT_KEYS:
                    item.pop(key, None)
            keep_reexport(
                config, item, sold_bloc.get(good, 0), stock.total(f.stock, good), members, parcel
            )
            # 売れ残ったターン数: 荷があるのにこのターンに1つも売れなかったら数え、売れたら 0 に戻す
            # （荷が続けて入っても、売れている間は値を選ばずに売り急がない）
            sold_now = (sold_bloc if direction == EXPORT else sold_home_).get(good, 0)
            total = stock.total(f.stock, good)
            if direction == EXPORT and item["x"] and item.get("why") != WHY_BUYERS:
                total = parcel.fit(total)  # 1 口たまるのを待つ端（MK-53）は数えない
            if total > 0 and sold_now <= 0:
                item["age"] += 1
            else:
                item["age"] = 0
            # 今の向きは引き合わず、逆の向きが引き合う: 残りの荷を売り切って向きを替える（FX-121）
            pays = {EXPORT: can_export, IMPORT: can_import}
            other = {EXPORT: IMPORT, IMPORT: EXPORT}.get(direction)
            turning = leftover_on and other is not None and pays[other] and not pays[direction]
            if turning:
                changing.setdefault(good, []).append((f, item))
            if unsold_on:
                total = stock.total(f.stock, good)
                reexport_unsold(config, item, wanted, total, supply, members, parcel, turning)
            if direction != IMPORT or not item["m"]:
                item.pop(CARRY, None)
            if not planned and _write_off(island, config, f, good, item):
                held = 0
            if (
                not item["x"]
                and not item["m"]
                and held <= 0
                and item["transit"] <= 0
                and not (capped and item.get("why") == WHY_PRICE)
            ):
                goods_of(f).pop(good, None)
    for good, rows in changing.items():
        _sell_leftovers(island, config, records.get(good), rows)


def choose_blocs(
    island: IslandState,
    defs: Defs,
    config: GameConfig,
    found: dict[str, Prospect],
    turn: int | None = None,
    gone: Collection[int] = (),
) -> dict[str, Prospect]:
    """FX-107: 貿易の段の終わりに、書いたばかりの圏の様子で見た見込み found（prospects）から、次の
    ターンに売る圏（輸出）と買う圏（輸入）を選び直し、選び直した後の見込みを返す。

    update_targets は圏の様子を書く前に走るので、そこで選ぶ圏は前のターンの様子で見たものになる。
    そのままだと、次のターンの注文は 2 つ前のターンの様子で選んだ圏に出て、もう売りのない圏に買いを
    出し続け、為替の段の外貨の見込みは圏の食い違う財を飛ばす。選ぶ順は prospects のまま（輸出は荷を
    出している圏・一番高く売れる圏、輸入は売りのあった圏・払える圏・引き合いの大きい圏）で、向きと
    狙う量は変えない。売る圏が替わると稼ぐ決済通貨、つまり払える圏（W-273）も替わるので、売る圏を
    先に決め、見込みを出し直してから買う圏を決める。止まっている商社（turn を渡したとき）と、選べる
    圏が 1 つの島では、抜けた圏・なくなった圏が残っているときだけ直す。

    gone はこのターンに抜けた圏・なくなった圏。選べる圏のない財（最後の圏を抜けて見込みが空の島も）
    にも、使っていない向きの欄にも残さない（持ちすぎの荷を輸出し直す圏は、両方の欄から選ぶ。
    resale_bloc）。圏の外の圏（W-324）として見込みが選んだ財の、買う圏にだけ残る。"""
    none = Prospect("")  # 見込みのない財
    working = {f.id for f in traders_of(island, config, turn)}
    items = [
        (good, item, f.id in working)
        for f in traders_of(island, config)
        for good, item in goods_of(f).items()
    ]
    known = {None, *map(int, views(island)), *map(int, far_views(island))}
    if (
        len(known) <= 2
        and not gone
        and all(  # None と、1 つの圏
            item.get("bx" if item.get("dir") == EXPORT else "bm") in known for _, item, _ in items
        )
    ):
        return found
    moved = False
    for good, item, works in items:
        bloc, export = found.get(good, none).export_bloc, item.get("dir") == EXPORT
        if item.get("bx") in gone or (works and export and bloc not in (None, item.get("bx"))):
            item["bx"] = bloc
            moved = moved or export
    if moved:
        found = prospects(island, defs, config)
    for good, item, works in items:
        bloc = found.get(good, none).import_bloc
        if item.get("bm") in gone or (works and item.get("dir") == IMPORT and bloc is not None):
            item["bm"] = bloc
    return found


def home_demand(island: IslandState, record: MarketRecord | None) -> int:
    """島の買い手の買いたい量: 運ぶ側の見る量（power_fuel.wanted）から、商社の輸出の買いを引く
    （輸出の買いは、向きを替えれば出なくなる。modules/trade の market_buyers と同じ見方）。"""
    from hakoniwa_core.modules.market import GROUP_TRADER  # market は traders を読むので、ここで

    if record is None:
        return 0
    own = record.buyers.get(GROUP_TRADER, [0])[0]
    return max(0, power_fuel.wanted(island, record) - own)


def _sell_leftovers(
    island: IslandState,
    config: GameConfig,
    record: MarketRecord | None,
    rows: list[tuple[Facility, dict[str, Any]]],
) -> None:
    """向きが替わる前の荷の残りのうち、次のターンの島の市場で値段を問わず売り切る量を決める
    （FX-121。台帳 W-438。trade.clear_leftover_cargo）。rows は、1 つの財の向きを替える商社と、その
    財の状態。

    商社は財ごとに輸入か輸出の 1 つの向きで、荷が残っている間は向きを変えない。島の値段が下がって
    輸入が引き合わなくなると、残りの荷は仕入れ値を下限に島の作り手の安い売りの後ろに並ぶので売れず、
    扱える量の数 % の残りが、島の売れ残りの輸出を何ターンも塞いでいた（公開世界の島 2 の機械
    1.5 台）。逆に、島の値段が上がって輸入が引き合う財の輸出の荷は、圏より高く売れる島の市場へ
    戻るまで `2 × trade.clearance_turns` ターンかかり、足りない物の輸入を塞いでいた。

    出すのは、商社みなの分を合わせて、島の買い手のこのターンの買いたい量（home_demand）の
    trade.leftover_share 倍まで。買いたい量より少なければ、約定の値段は島の売り手の指値で決まり、
    この荷が島の値段を値幅の下端へ引き下げない。枠は荷の少ない商社から、残りの商社の数で等分して
    充てる（使い切らない分は、荷の多い商社に回る。わずかな残りの商社が先に向きを替えられる）。枠を
    超える荷と、島で売れなかった荷は、次のターンの貿易の段で圏に出す（輸入の荷は輸出し直す。
    reexport_unsold）。"""
    room = round_money(home_demand(island, record) * config.get("trade.leftover_share"))
    good = record.good if record is not None else ""
    held = sorted((stock.total(f.stock, good), f.id, k) for k, (f, _) in enumerate(rows))
    for done, (total, _, k) in enumerate(held):
        qty = min(total, room // (len(held) - done))
        if qty > 0:
            rows[k][1][LEFTOVER] = qty
            room -= qty


def reexport_unsold(
    config: GameConfig,
    item: dict[str, Any],
    wanted: int,
    total: int,
    supply: int,
    members: Mapping[str, Any],
    parcel: lots.Parcel = lots.ANY,
    turning: bool = False,
) -> None:
    """島に買い手のいない輸入の荷を、全部輸出し直す荷に替える（FX-105。台帳 C4。
    trade.reexport_unsold_imports）。貿易の段の終わり（update_targets）に、向きを決めた後の財ごとに呼ぶ。

    持ちすぎの値下げと輸出し直し（FX-64）は、持ちすぎの線（狙う量 × 在庫の目安）を超えた分だけを
    輸出し直し、線の内の分は島で売るつもりで残す。島の買い手が去る（綿の繊維工場が化学の作り方へ
    替えた・倒れた）と線の内の分も売れず、狙う量が 0 のまま 12 ターンたつと値下げの段
    （trade.dispose）が先に立って 2 回目の輸出し直しも始まらず、36 ターンの廃棄まで荷が残る。荷が
    残っている間は向きを変えないので、その間は島の売り手の余りを輸出に買えず、島の値段が売りだけで
    毎ターン値幅ずつ下がった（記録だけの回し cotton-crash-1220）。

    島の市場に買いたい量（wanted。発電所の燃料の備えの買いも足す。FM-97）がなく（ほかの商社の輸出の
    買いも買い手に数える）、島の売り手（施設と国の倉庫。supply は home_supply の量）が売りに出して
    いる（島の余りが向きの鍵で輸出に出られない）ターンが、輸入の向きの荷を手元に持ったまま
    trade.clearance_turns 続いたら、手元の荷を全部、
    輸出し直す荷（REEXPORT。FX-64 と同じく、圏の今の値段を指値に圏で売る。輸出補助は付かない）に
    する。続く間は毎ターン手元の全部に合わせる（後から着いた荷も足す。keep_reexport が圏で売れずに
    外した荷も、同じターンのうちに替え直す）。買い手が出るか島の売り手がいなくなれば数え直す（替えた
    荷は FX-64 と同じく、売り切るか keep_reexport が島に戻すまで輸出し直す荷のまま）。島の売り手の
    いない財は替えない（買い手の来ない月もある機械や鋼材の荷を、次の買い手の前に圏へ出して積み直す
    行ったり来たりをしない。売れ残りは前のまま FX-20 の値下げと廃棄）。輸出し直す圏がなければ
    替えない。輸出の向きの荷（島で買った輸出の荷）は替えない。荷がなくなれば、向きはいつもの決まりで
    見直す（島の売り手の余りを輸出して引き合えば輸出へ）。

    輸出し直す圏は島の入っている圏（members。views の圏）だけから選ぶ（member_resale_bloc。#9659。
    圏の外の島は圏の市場で買うだけで売らない決まりで、圏の外から買った荷の買う圏は選ばない）。圏を
    替えたら、圏で売れなかったターン数を数え直す。圏で売り切ると、圏の段（_settle_bloc）は REEXPORT
    だけを外し、輸出し直す圏と圏で売れなかったターン数が残る。入のときは、ここで消す（残った古い圏を
    FX-64 の resale_bloc が先に拾わないように）。

    turning（輸出は引き合い、輸入は引き合わない財。trade.clear_leftover_cargo が入のときだけ。
    FX-121）なら、島に買い手がいても、ターンを数えずにすぐ替える。次のターンの島の市場で売り切る分
    （_sell_leftovers）も替え、島で売れなかった分がそのまま圏へ出るようにする。値段の揺れで替えた
    荷が港に残って次の輸入を止めないように、印（REEXPORT_TURN）を付け、輸入だけがまた引き合った
    ターンに島の売りへ戻す（update_targets）。turning の間も、買い手のいるターンは数えない。"""
    if not item.get(REEXPORT):
        for key in REEXPORT_KEYS:
            item.pop(key, None)
    if (
        item.get("dir") != IMPORT
        or parcel.fit(total) <= 0  # 圏に出せない端（MK-53）だけなら替えない
        or supply <= 0
        or (wanted > 0 and not turning)
    ):
        item.pop(NO_BUYERS, None)
        return
    if wanted > 0:
        item.pop(NO_BUYERS, None)
    else:
        item[NO_BUYERS] = item.get(NO_BUYERS, 0) + 1
    if not turning and item[NO_BUYERS] < config.get("trade.clearance_turns"):
        return
    bloc = member_resale_bloc(item, members)
    if bloc is None:
        return
    if not item.get(REEXPORT) or item.get(REEXPORT_BLOC) != bloc:
        item[REEXPORT_AGE] = 0
    item[REEXPORT] = total
    item[REEXPORT_BLOC] = bloc
    if turning:
        item[REEXPORT_TURN] = True
    item.pop(OUTLET, None)


def member_resale_bloc(item: dict[str, Any], members: Mapping[str, Any]) -> int | None:
    """島に買い手のいない輸入の荷を輸出し直す圏（FX-105。#9659）と、輸出し直している圏を抜けた
    ときに替える圏（FX-64）: 島の入っている圏（members）のうち、輸出し直している圏、なければ輸出の
    見込みの一番よい圏（bx。入っている圏の中で一番高く売れる圏）、なければ荷を買う圏（bm）。持ちすぎの
    分を初めて輸出し直すとき（FX-64 の resale_bloc）は、荷を買う圏を先に選ぶ。"""
    current = item.get(REEXPORT_BLOC)
    if item.get(REEXPORT) and current is not None and str(current) in members:
        return current
    for key in ("bx", "bm"):
        bloc = item.get(key)
        if bloc is not None and str(bloc) in members:
            return bloc
    return None


def _write_off(
    island: IslandState, config: GameConfig, f: Facility, good: str, item: dict[str, Any]
) -> bool:
    """狙う量が 0 のまま trade.dispose_write_off ターン売れ残った荷は廃棄して、帳簿の損にする
    （棚卸資産の除却。値下げしても買い手のない品が、扱う重さと向きの見直しを塞がないように。
    #25/119）。廃棄したら True。"""
    total = stock.total(f.stock, good)
    if (
        total <= 0
        or item["x"]
        or item["m"]
        or item["transit"] > 0
        or item["age"] < config.get("trade.dispose_write_off")
    ):
        return False
    amount = stock.take(f.stock, good, total)
    books.stock_moved(island, f.id, good, -amount)
    note_disposal(island, config, f, good, item["held"][1])
    item.update(held=[0, 0], age=0)
    item.pop("dispose_ref", None)
    island.log.append(LogEntry("trader_written_off", {"good": good, "amount": from_milli(amount)}))
    return True


def surplus(item: dict[str, Any]) -> bool:
    """輸入の荷が持ちすぎの線を超えている（値下げを数えている）か、輸出し直す荷がある（FX-64・
    FX-65）。"""
    return bool(item.get(OUTLET)) or item.get(REEXPORT, 0) > 0


def lead_turns(
    island: IslandState, config: GameConfig, item: dict[str, Any], weightless: bool = False
) -> float:
    """輸入の注文から島で売れるまでのターン数の見込み（FX-66）: 自社の荷の（着いたターン − 積んだ
    ターン ＋ 1）の直近の平均（item["leads"]。貿易の段の荷下ろしが書く）。実績がないうちは、使う圏
    の一番近いほかの加盟国まで、船は往復（2 × 片道 ＋ 1）、重さのない財は片道 ＋ 1。"""
    leads = item.get("leads")
    if leads:
        return sum(leads) / len(leads)
    view = view_for(island, item.get("bm")) or {}
    oneway = max(1, math.ceil(view.get("near", 1) / config.get("trade.ship_speed") - 1e-9))
    return float(oneway + 1 if weightless else 2 * oneway + 1)


def holding_turns(
    island: IslandState, defs: Defs, config: GameConfig, item: dict[str, Any], good: str
) -> float:
    """輸入の荷の持つ量が、1ターンに流れる量の何ターン分か（FX-66）: 注文から島で売れるまでの
    ターン数 ＋ 在庫の目安（施設と同じ market.inventory_turns。傷む物は短い）。"""
    weightless = unit_weight(defs, good) <= 0
    shelf = stock.target_turns(config.get("market.inventory_turns"), defs.goods, good)
    return lead_turns(island, config, item, weightless) + shelf


def plan_hold_on(config: GameConfig) -> bool:
    """計画経済の島の国営の商社も、輸入の荷を、着くまでの分と在庫の目安の分（持つ量。FX-66）まで
    続けて頼む切り替え（FX-123・W-445、trade.plan_import_hold）。古い設定では切。"""
    return bool(config.get("trade").get("plan_import_hold", False))


def import_want(config: GameConfig, item: dict[str, Any], planned: bool = False) -> int:
    """輸入の注文の量（FX-66）: 狙う量 ＋（持つ量 − 手元と運ぶ途中の荷）× market.inventory_adjust
    （施設の操業目標と同じ形。足りない分を一度に埋めない）。0 より少なくはしない。手元の荷が持ちすぎ
    の線を超えている間（surplus）は注文しない（売れない物を追加で仕入れない。FX-64・FX-65）。
    計画経済の島（planned）の商社は、trade.plan_import_hold（FX-123）が切なら「狙う量 − 手元と運ぶ
    途中の荷」（着くまで数か月かかる荷も 1 か月分しか持たないので、毎月着くのは狙う量の数分の 1）。
    入なら同じ式の、狙う量まで（持つ量に届くまで、毎ターン狙う量を頼む。足りない分をまとめて埋めは
    しない）。圏の荷の 1 口に満たずに出せなかった前のターンまでの注文（CARRY。MK-53）は、この
    ターンの量に足す。"""
    m = item.get("m", 0)
    if planned and not plan_hold_on(config):
        want = m - item["held"][0]
    elif m <= 0 or surplus(item):
        return 0
    else:
        hold = item.get("hold", m)
        gap = hold - item["held"][0]
        want = m + round_money(gap * config.get("market.inventory_adjust"))
        if planned:
            want = min(want, m)
    return want + item.get(CARRY, 0) if want > 0 else 0


def plan_flow(config: GameConfig, item: dict[str, Any]) -> int:
    """計画経済の島の商社の輸入のために、先に取り置く量（扱える重さ FX-77・外貨 FX-76）。
    trade.plan_import_hold（FX-123）が切なら「狙う量 − 手元と運ぶ途中の荷」、入なら頼む量。"""
    if not plan_hold_on(config):
        return item["m"] - item["held"][0]
    return import_want(config, item, True)


@dataclass
class Fill:
    """1 つの圏に出した、このターンの輸入の注文の出来（FX-108）。"""

    asked: int  # その圏で買いたかった量
    flow: int  # そのうち 1 ターンに流れる分（外貨を前もって買うのはこの分だけ。FX-66）
    room: int  # 扱える重さと輸入の割り当てで、頼めた量（どの圏で買っても同じ枠）
    got: int = 0  # 買えた量


def likely_import(fill: Fill | None, left: int, alone: bool) -> int:
    """次のターンに圏で買えそうな量（FX-108）。fill はこのターンのその圏の注文の出来（注文して
    いなければ None）、left は圏の売れ残り、alone は注文の全部をその圏に出したとき真。

    - 注文しなかった圏: 売れ残り。
    - 詰まった圏（1 ターンに流れる分から様子見の PROBE を引いた量も買えなかった。売れ残りが
      あっても、決済通貨・船・禁輸・値段のどれかで買えない）: 買えた量。
    - 扱える重さか輸入の割り当てで注文が縮み、縮んだ分は買えた圏: 縮む前の量。どの圏で買っても同じ
      枠なので、圏の詰まりに数えない（数えると、少ない枠を次の圏の高い荷に回してしまう）。
    - 売り切れた圏: 買えた量。
    - 全部を出して買えた圏: 買えた量 ＋ 売れ残り（分けなくてよい）。
    - 分けて出した分が買えた圏: 出した量。split_import が毎ターン PROBE だけ多めに出すので、詰まりが
      解ければ 1 割ずつ元の圏へ戻る（一度に全部を戻すと、また詰まって行ったり来たりする）。"""
    if fill is None:
        return left
    if fill.got < min(fill.flow, fill.room) * (1 - PROBE):
        return fill.got
    if fill.room < fill.asked and fill.got >= fill.room * (1 - PROBE):
        return max(fill.asked, fill.got + left) if alone else fill.asked
    if left <= 0:
        return fill.got
    return fill.got + left if alone else fill.asked


def split_import(
    item: dict[str, Any], want: int, parcel: lots.Parcel = lots.ANY, small: bool = False
) -> dict[int, int]:
    """輸入の注文 want を、買う圏に分ける（FX-108）: 圏 → 量。分ける圏（SOURCES）がなければ全部を
    item["bm"] に出す。

    よい圏から順に「買えそうな量 ＋ want × PROBE」まで出し、残りを次の圏へ出す。どの圏にも収まらない
    分は 1 つ目の圏に足す（品不足が売り手に伝わるように。圏が 1 つのときと同じ）。圏ごとの量は、圏の
    市場の荷の 1 口 parcel（lots.shipment）に出せる量にし、端は 1 つ目の圏に足す。様子見の分が
    1 口に届かない小さな注文は分けない（様子見を出せないターンに詰まりを忘れて、2 つの圏の間を
    行ったり来たりするため）。small が真（荷の最低の量を決める MK-53 が入）なら、様子見を必ず
    1 口出して、2 口からの注文を分ける。"""
    rows = item.get(SOURCES)
    step = round_money(want * PROBE)
    if small and want >= 2 * parcel.least:
        step = max(step, parcel.least)
    if not rows or step < parcel.least:
        return {item["bm"]: want}
    out: dict[int, int] = {}
    left = want
    for bloc, likely in rows:
        take = parcel.fit(min(left, likely + step))
        if take > 0:
            out[bloc] = take
            left -= take
    if left > 0:
        out[rows[0][0]] = out.get(rows[0][0], 0) + left
    return out


def share_by_rank(
    flows: list[int],
    fills: list[int],
    units: list[int],
    budget: int,
    ranks: Sequence[float | tuple[bool, float]],
) -> list[int]:
    """足りない budget を、儲けの大きい注文から配る（FX-67）: まず 1 ターンに流れる分 flows を
    ranks（1 単位のお金あたりの儲け。圏の値段に届くかとの組なら、届く注文が先）の大きい順に、余りを
    足りない分を埋める注文 fills に同じ順に。同じ値の注文は並びの順。足りていればそのまま。割り
    振った量を返す。"""
    budget = max(0, budget)
    got = [0] * len(flows)
    order = sorted(range(len(flows)), key=lambda k: ranks[k], reverse=True)
    for qty in (flows, fills):
        for k in order:
            if qty[k] <= 0 or budget <= 0:
                continue
            need = qty[k] * units[k] // QUANTITY_SCALE
            if need <= budget:
                got[k] += qty[k]
                budget -= need
            else:
                part_qty = budget * QUANTITY_SCALE // max(1, units[k])
                got[k] += part_qty
                budget = 0
    return got


def keep_lead(config: GameConfig, item: dict[str, Any], turns: int) -> None:
    """届いた輸入の荷の、注文から島で売れるまでのターン数を残す（直近 trade.entry_turns 回）。"""
    keep = config.get("trade.entry_turns")
    item["leads"] = [*item.get("leads", []), max(1, turns)][-keep:]


def home_supply(island: IslandState, record: MarketRecord | None) -> tuple[int, int]:
    """このターンの島の市場で、島の売り手（施設と国の倉庫）が売りに出した量と、その売れ残り。海外の
    商人の売りと商社の売り（FOREIGN_SUPPLY）は、島で作った物でも島にある物でもないので除く（輸出の
    向きと狙う量は、これで決める）。"""
    if record is None:
        return 0, 0
    offered, sold = island.scratch.get(FOREIGN_SUPPLY, {}).get(record.good, (0, 0))
    supply = max(0, record.supply - offered)
    unsold = max(0, record.supply - record.volume - (offered - sold))
    return supply, unsold


def _forget_lost(f: Facility) -> None:
    """持っているつもりの量（held。運ぶ途中を含む）が、手元と運ぶ途中の荷より多ければ、無くなった
    分を仕入れ値ごと外す（回4。傷んだ荷を外していなかった前の版の世界の分）。"""
    for good, item in goods_of(f).items():
        actual = stock.total(f.stock, good) + item.get("transit", 0)
        if item["held"][0] > actual:
            take_cost(item, item["held"][0] - actual)


def _probing(target: int, sold: int, left: int) -> bool:
    """多めに狙うか: 始めたばかり（狙う量が 0）か、このターンに売れて手元の荷がなくなったとき。"""
    return left <= 0 and (target <= 0 or sold > 0)


def _import_margin(p: Prospect) -> float:
    return (p.import_limit - p.import_price) / max(1, p.import_price)


def _export_margin(p: Prospect, home: int) -> float:
    return (p.export_limit - home) / max(1, home)


def _approach(value: int, goal: int, speed: float, cap: int) -> int:
    """value を goal へ speed の割合だけ近づける（少なくとも 1 動かす。0 へは全力の 1% を
    切ったら）。"""
    if goal == value:
        return value
    step = round_money(abs(goal - value) * speed) or 1
    new = value + step if goal > value else value - step
    new = max(0, min(cap, new))
    if goal == 0 and new < cap // 100:
        return 0
    return new


def _keep_history(config: GameConfig, f: Facility, turn: dict[str, Any]) -> None:
    """直近 trade.entry_turns ターンの扱った重さ・島の市場で使った額を残す（雇う人数・開業・
    手元に残すお金の見込み）。"""
    keep = config.get("trade.entry_turns")
    state = state_of(f)
    state["volume"] = [*state.get("volume", []), turn.get("volume", 0)][-keep:]
    state["spent"] = [*state.get("spent", []), turn.get("spent", 0)][-keep:]
    # 取り逃した輸入の儲けと仕入れ（FX-62。貿易の段の _keep_missed）
    state["missed"] = [*state.get("missed", []), turn.get("missed", [0, 0])][-keep:]
    # そのうち扱える重さで取り逃した分（商社の建て増しの根拠。W-308）
    state["missed_cap"] = [*state.get("missed_cap", []), turn.get("missed_cap", [0, 0])][-keep:]
    abroad = state.setdefault("abroad", {})
    spent = turn.get("abroad", {})
    for key in sorted(set(abroad) | set(spent)):
        abroad[key] = [*abroad.get(key, []), spent.get(key, 0)][-keep:]
        if not any(abroad[key]):
            del abroad[key]


def spent_abroad(f: Facility, currency: int, amount: int) -> None:
    """このターンに圏の市場で輸入に払った額（決済通貨）を足す（持っておく外貨の見込みに使う）。"""
    record = state_of(f).setdefault("turn", {}).setdefault("abroad", {})
    record[str(currency)] = record.get(str(currency), 0) + amount


def abroad_average(f: Facility, currency: int) -> int:
    """直近 trade.entry_turns ターンに圏の市場で輸入に払った額の平均（決済通貨）。"""
    history = state_of(f).get("abroad", {}).get(str(currency), [])
    return sum(history) // len(history) if history else 0


def add_volume(f: Facility, load: int) -> None:
    """このターンに扱った重さ（1000 分の 1 トン）を足す。"""
    record = state_of(f).setdefault("turn", {})
    record["volume"] = record.get("volume", 0) + load


def exported(
    f: Facility, good: str, qty: int, currency: int | None = None, amount: int = 0
) -> None:
    """このターンに圏で売った量を足す（狙う量の見直しに使う）。currency と amount は受け取った決済
    通貨と額（計画経済の輸出の計画が、売れ残りの輸出の稼ぎを数えるのに使う。PL-62）。"""
    turn = state_of(f).setdefault("turn", {})
    record = turn.setdefault("exported", {})
    record[good] = record.get(good, 0) + qty
    if currency is not None and amount > 0:
        got = turn.setdefault("proceeds", {}).setdefault(good, {})
        got[str(currency)] = got.get(str(currency), 0) + amount


def volume_share(config: GameConfig, f: Facility) -> float:
    """直近の扱った重さの平均の、扱える重さに対する割合。"""
    history = state_of(f).get("volume", [])
    if not history:
        return 0.0
    return sum(history) / len(history) / capacity(config, f)


def missed_average(f: Facility) -> tuple[int, int]:
    """直近 trade.entry_turns ターンに取り逃した輸入の儲けと仕入れの平均（自国通貨。FX-62）。"""
    history = state_of(f).get("missed", [])
    if not history:
        return 0, 0
    return (
        sum(p for p, _ in history) // len(history),
        sum(c for _, c in history) // len(history),
    )


def missed_capacity(f: Facility) -> list[tuple[int, int]]:
    """直近 trade.entry_turns ターンの、扱える重さで取り逃した輸入の儲けと仕入れ（自国通貨。
    W-308）。"""
    return [(p, c) for p, c in state_of(f).get("missed_cap", [])]


def one_more_size(
    island: IslandState,
    defs: Defs,
    config: GameConfig,
    f: Facility,
    load: int,
    profit: int,
    cost: int,
) -> tuple[int, int]:
    """扱える重さで取り逃した輸入（重さ load・儲け profit・仕入れ cost）のうち、建て増し 1 つで
    扱えるようになる分の (儲け, 仕入れ)（W-308）。増えるのは 1 社分の力なので、それより多く取り
    逃していればその割合に縮める。儲けからは、増える人手の賃金を引く（人は扱う重さに合わせて増える。
    workers_wanted）。残らなければ (0, 0)。"""
    room = capacity(config)
    if load > room:
        profit, cost, load = profit * room // load, cost * room // load, room
    wage = f.economy.get("wage") or island.economy.average_wage
    profit -= defs.facilities[f.kind]["workers"] * wage * load // max(1, room)
    return (profit, cost) if profit > 0 else (0, 0)


def keep_margin(island: IslandState, config: GameConfig, f: Facility, margin: int) -> None:
    """商社の営業利益（決算の値。荷は買った値で数え、利子を引く前）を、直近 trade.entry_turns
    ターン残す（W-308。trade.trader_expand が入のときだけ）。建て増しの融資の審査で、取り逃した
    儲けに足す今の稼ぎ。現金収支の記録（ebitda）は、荷を積み増したターンに大きく減るので使わない
    （ネオン #9857）。

    国営の商社と計画経済の島の商社は残さず、前の記録も消す: 民営化や体制の変更の後の審査に、
    公定価格や国の下での稼ぎを混ぜない（ネオン #10053）。"""
    if not config.get("trade.trader_expand") or not is_trader(config, f):
        return
    if f.owner != OWNER_PRIVATE or is_planned(island):
        f.economy.pop(MARGINS, None)
    else:
        keep = config.get("trade.entry_turns")
        f.economy[MARGINS] = [*f.economy.get(MARGINS, []), margin][-keep:]


def margin_average(config: GameConfig, f: Facility) -> int | None:
    """直近 trade.entry_turns ターンの営業利益の平均（keep_margin。記録がそろわなければ None）。"""
    history = f.economy.get(MARGINS, [])
    if len(history) < config.get("trade.entry_turns"):
        return None
    return sum(history) // len(history)


def plan_spend(island: IslandState, f: Facility) -> int:
    """輸出の計画（PL-62）でこの商社が受け持つ量を、島の今の値段（公定価格）で買う代金（自国通貨）。
    手元の輸出の荷は除く。"""
    prices = island.economy.prices
    total = 0
    for good, item in goods_of(f).items():
        want = item.get(PLAN_X, 0) + item.get("x", 0) - item.get("held", [0, 0])[0]
        if item.get(PLAN_X, 0) > 0 and want > 0:
            total += want * prices.get(good, 0) // QUANTITY_SCALE
    return total


BUYING = "buying"  # state_of の印: 次のターンに島の市場で輸出に買いたい物の代金（FX-127）


def keeps_export_cash(island: IslandState, config: GameConfig) -> bool:
    """計画経済の島の国営の商社が、輸出する物を買う自国のお金を切らさない形か（FX-127、W-459）。"""
    return is_planned(island) and bool(config.get("trade").get("planned_export_cash", False))


def note_buying(island: IslandState, defs: Defs, config: GameConfig, turn: int) -> None:
    """次のターン turn に島の市場で輸出に買いたい物（home_orders の買い。扱える重さと輸出の上限
    まで）の代金を、商社ごとに、今の値段（公定価格）と島の中の運賃で書き残す（FX-127）。市場の段が
    取り置く額と同じ数え方。貿易の段の終わり、輸出の計画を商社に分け、蓄えを超えた外貨を預けた
    後（次のターンの市場の段で見る外貨の残りと同じ）に呼ぶ。運賃の率は、このターンの市場の段で
    数えて残してある表（facility_rates）でなく、運ぶ財を書き直した今の様子から数え直す。

    前は、次の支払いの見込みに、買えた額の直近の平均（計画の財は計画の量）を入れていた。お金が足りず
    に買えなかった月は平均も小さくなるので、借りる額も小さいままで、買えない月が続いた。"""
    prices = island.economy.prices
    rates = freight_rates.rates_of(island, defs, config, traders_of(island, config))
    want: dict[int, int] = {}
    for order in home_orders(island, defs, config, turn):
        if order.side == "buy":
            cost = money_of(prices.get(order.good, 0), order.qty)
            cost += freight_rates.fee(cost, rates.get(order.facility.id, 0), order.good)
            want[order.facility.id] = want.get(order.facility.id, 0) + cost
    for f in traders_of(island, config):
        state_of(f)[BUYING] = want.get(f.id, 0)


def spend_estimate(f: Facility) -> int:
    """次のターンに島の市場で輸出する物に使う見込み（直近の平均）。"""
    history = state_of(f).get("spent", [])
    return sum(history) // len(history) if history else 0


def workers_wanted(config: GameConfig, defs: Defs, f: Facility) -> int:
    """商社が雇いたい人数: 定義の人数 × 直近の扱った重さの割合（少なくとも trade.staff_floor。荷が
    ないまま圏にも入れない商社が、定義の人数の 1 割の賃金を払い続けて赤字だった。W-157）。"""
    # 建て増した商社は規模の分の人数（W-308）
    full = defs.facilities[f.kind]["workers"] * fac.size_of(f)
    share = max(config.get("trade.staff_floor"), min(1.0, volume_share(config, f)))
    return max(1, round_money(full * share + 0.5))


def import_need_own(island: IslandState, f: Facility) -> int:
    """次のターンの1ターン分の輸入の見込みのうち、持っている外貨で足りない分（自国通貨。今の
    レートで直す。FX-61・BK-51）。島の通貨の圏の分はそのまま足す。"""
    entity = facility_entity(f.id)
    total = 0
    for key, amount in sorted(state_of(f).get(IMPORT_NEED, {}).items()):
        currency = int(key)
        if currency == island.id:
            total += amount
            continue
        missing = amount - fxmoney.holding(island, entity, currency)
        if missing > 0:
            total += fxrates.to_own(island, currency, missing)
    return total


def trade_collateral(island: IslandState, f: Facility) -> tuple[int, int, int]:
    """商社の荷と外貨の値打ち（自国通貨。BK-51）: (手元の輸入の荷, 運ぶ途中の荷, 外貨の持ち高)。
    荷は仕入れ値と島の値段の低い方（足りない島の高い値段で担保を膨らませない）、外貨は今の
    レートと買ったときのレート（帳簿の値打ち）の低い方で見る。"""
    prices = island.economy.prices
    held = transit = 0
    for good, item in sorted(goods_of(f).items()):
        if item.get("dir") != IMPORT:
            continue
        cost = unit_cost(f, good)
        price = prices.get(good, 0)
        unit = min(cost, price) if cost > 0 else price
        held += unit * stock.total(f.stock, good) // QUANTITY_SCALE
        transit += unit * item.get("transit", 0) // QUANTITY_SCALE
    entity = facility_entity(f.id)
    fx_value = 0
    for key, (amount, book) in sorted(fxmoney.holdings(island).get(entity, {}).items()):
        if amount > 0:
            fx_value += min(fxrates.to_own(island, int(key), amount), max(0, book))
    return held, transit, fx_value


def export_floors(f: Facility, found: dict[str, Prospect]) -> dict[int, int]:
    """輸出している財のうち一番引き合うものの、輸出が引き合う一番低いレート（通貨ごと）。稼いだ
    決済通貨は、これより安くは売らない（売るより持っておき、輸出を控える）。"""
    out: dict[int, int] = {}
    for good, item in goods_of(f).items():
        p = found.get(good)
        if item.get("dir") != EXPORT or p is None or p.export_currency is None:
            continue
        if p.export_rate > 0:
            c = p.export_currency
            out[c] = min(out.get(c, p.export_rate), p.export_rate)
    return out


def short_of_fx(island: IslandState, config: GameConfig) -> bool:
    """商社に、外貨が足りずに頼んだ量を買えなかった輸入があるか。"""
    return any(
        item.get("dir") == IMPORT and item.get("why") in (WHY_MONEY, WHY_PRIORITY)
        for f in traders_of(island, config)
        for item in goods_of(f).values()
    )


def imported(island: IslandState, config: GameConfig, *, buying: bool = False) -> set[str]:
    """商社が輸入している財（狙う量があるか、手元か運ぶ途中に荷がある）。buying なら、これからも
    仕入れる財だけ（狙う量が 0 で、残った荷を売り切るだけの財を除く）。"""
    capped = is_planned(island) and config.get("trade.planned_import_cap")
    width = to_basis(config.get("trade.bloc_band")) if capped else 0
    margin = to_basis(config.get("trade.planned_import_margin")) if capped else 0
    out = set()
    for f in traders_of(island, config):
        for good, item in goods_of(f).items():
            has = item["m"] > 0 or (item["held"][0] > 0 and not buying)
            if item.get("dir") == IMPORT and has:
                if capped:
                    view = view_for(island, item.get("bm"))
                    if view is None or not planned_import_available(view, good, width, margin):
                        continue
                out.add(good)
    return out
